"""The production runtime contract: the container health check, the startup
verifiers, the image gate's environment, inventory and log checks, and the
build-input bounds the image depends on.  Published with the source, so it
uses no shared test fixture."""

from __future__ import annotations

import ast
import hashlib
import importlib.util
import io
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tarfile
from types import SimpleNamespace

import pytest


ROOT = Path(__file__).resolve().parents[2]
CONTAINER_GATE = "scripts/verification/verify_container_runtime.py"


def _load_script(name: str, relative: str):
    spec = importlib.util.spec_from_file_location(name, ROOT / relative)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def _healthcheck(monkeypatch, tmp_path):
    module = _load_script("container_healthcheck", "deploy/container_healthcheck.py")
    monkeypatch.setattr(module, "STATE", tmp_path / "health.json")
    return module


def test_container_healthcheck_uses_the_declared_host_and_checks_status_and_flag_only(
        monkeypatch, tmp_path):
    module = _healthcheck(monkeypatch, tmp_path)
    observed = []
    answers = {
        "/api/health": {"status": "ok", "ready": True, "readiness_scope": "process_liveness_only"},
        "/api/health/ready": {"status": "ready", "readiness_scope": "ephemeris_manifest"},
        "/api/chart": {"calculation_dossier": {"provenance": {
            "all_core_calculation_sources_used_full_ephemeris": True}}},
        "/api/places/search": {"results": []},
    }

    class Response:
        status = 200

        def __init__(self, path):
            self.path = path

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return None

        def read(self, _limit):
            return json.dumps(answers[self.path]).encode()

    def open_request(request, *, timeout):
        path = request.full_url.removeprefix("http://127.0.0.1:8000")
        observed.append((request.get_method(), path, request.get_header("Host"), timeout))
        return Response(path)

    monkeypatch.setenv("CLASSICAL_ASTROLOGY_EXPECTED_HOST", "projectarmillary.com")
    monkeypatch.setattr(module, "_DIRECT_OPENER", SimpleNamespace(open=open_request))

    assert module.main() == 0                               # the first run is deep
    # 3.5 s: one lost SYN (the 1 s first retransmission, then 2 s) still answers in time.
    assert observed == [("GET", "/api/health", "projectarmillary.com", 3.5),
                        ("GET", "/api/health/ready", "projectarmillary.com", 3.5),
                        ("POST", "/api/chart", "projectarmillary.com", 25.0),
                        ("POST", "/api/places/search", "projectarmillary.com", 8.0)]
    observed.clear()
    assert module.main() == 0                               # then liveness only
    assert [path for _method, path, _host, _timeout in observed] == ["/api/health", "/api/health/ready"]
    answers["/api/chart"]["calculation_dossier"]["provenance"][
        "all_core_calculation_sources_used_full_ephemeris"] = False
    assert module.check(deep=True) == module.FAILED         # the flag is the only chart value read


def test_container_healthcheck_restarts_only_after_three_failures_of_a_once_healthy_container(
        monkeypatch, tmp_path):
    module = _healthcheck(monkeypatch, tmp_path)
    signals, deep_runs = [], []
    monkeypatch.setattr(module, "_pid1_is_container_init", lambda: True)
    monkeypatch.setattr(module.os, "kill", lambda pid, number: signals.append((pid, number)))

    def run(results):
        for healthy in results:
            outcome = module.HEALTHY if healthy else module.FAILED
            monkeypatch.setattr(module, "check", lambda deep, outcome=outcome: (
                deep_runs.append(deep), outcome)[1])
            module.main()

    run([False] * 6)                                        # never healthy: left to the deploy wait
    assert signals == [] and all(deep_runs)
    run([True])
    run([True] * 8)
    # The first pass (run 7) is deep, then every tenth run (run 10); a failure makes the next run deep.
    assert deep_runs[6:] == [True, False, False, True, False, False, False, False, False]
    run([False, False])
    assert signals == []
    run([False])
    assert signals == [(1, module.signal.SIGTERM)]
    run([False, False])
    assert signals[-1] == (-1, module.signal.SIGKILL)
    run([True])
    assert module._read_state()["failures"] == 0


def test_container_healthcheck_marks_long_saturation_unhealthy_but_never_restarts_for_it(monkeypatch, tmp_path):
    """A 503 busy refusal neither fails nor resets.  Ten minutes of nothing else marks the
    container unhealthy (exit 1) for as long as it lasts, but is never a failure toward a
    restart: load is not a fault, and restarting under a flood only drops the requests in flight."""
    module = _healthcheck(monkeypatch, tmp_path)
    signals, deep_runs, clock = [], [], [1000]
    monkeypatch.setattr(module, "_pid1_is_container_init", lambda: True)
    monkeypatch.setattr(module.os, "kill", lambda pid, number: signals.append((pid, number)))
    monkeypatch.setattr(module.time, "monotonic", lambda: clock[0])

    def run(outcome, *, advance=30):
        monkeypatch.setattr(module, "check", lambda deep: (deep_runs.append(deep), outcome)[1])
        clock[0] += advance
        return module.main()

    assert run(module.HEALTHY) == 0                         # healthy once
    assert run(module.FAILED) == 1
    assert run(module.SATURATED) == 0                       # neither a failure ...
    assert module._read_state()["failures"] == 1            # ... nor a reset
    for _ in range(18):                                     # 9 more minutes of busy refusals
        assert run(module.SATURATED) == 0
    assert all(deep_runs[2:]) and signals == []             # every run after the failure is deep
    assert run(module.SATURATED, advance=59) == 0           # 599 s: not yet ten minutes
    assert run(module.SATURATED, advance=1) == 1            # 600 s of busy refusals: unhealthy
    for _ in range(120):                                    # an hour more of it: still only marked
        assert run(module.SATURATED) == 1
    assert module._read_state()["failures"] == 1 and signals == []
    assert run(module.FAILED) == 1                          # real failures still count from where they were
    assert run(module.FAILED) == 1
    assert signals == [(1, module.signal.SIGTERM)]
    assert run(module.HEALTHY) == 0
    assert module._read_state()["failures"] == 0 and module._read_state()["saturated_since"] == 0


def test_container_healthcheck_reads_only_busy_503s_as_saturation(monkeypatch, tmp_path):
    module = _healthcheck(monkeypatch, tmp_path)

    class Health:
        status = 200

        def __init__(self, body):
            self.body = body

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return None

        def read(self, _limit):
            return json.dumps(self.body).encode()

    for status, code, expected in (
        (503, "compute_capacity_exhausted", module.SATURATED),
        (503, "request_capacity_exhausted", module.SATURATED),
        (503, "place_search_timeout", module.SATURATED),
        (503, "place_catalog_unavailable", module.FAILED),
        (500, "compute_capacity_exhausted", module.FAILED),
    ):
        def open_request(request, *, timeout, status=status, code=code):
            if request.full_url.endswith("/api/health"):
                return Health(module.LIVENESS)
            if request.full_url.endswith("/api/health/ready"):
                return Health(module.READINESS)
            body = json.dumps({"detail": {"code": code, "message": "x"}}).encode()
            raise module.HTTPError(request.full_url, status, "refused", {}, io.BytesIO(body))

        monkeypatch.setattr(module, "_DIRECT_OPENER", SimpleNamespace(open=open_request))
        assert module.check(deep=True) == expected, (status, code)


def test_container_healthcheck_fails_when_the_place_search_is_refused(monkeypatch, tmp_path):
    """The place search answers last and its body is not read: only its status can fail the probe."""
    module = _healthcheck(monkeypatch, tmp_path)
    chart = {"calculation_dossier": {"provenance": {"all_core_calculation_sources_used_full_ephemeris": True}}}

    class Answer:
        status = 200

        def __init__(self, body):
            self.body = body

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return None

        def read(self, _limit):
            return json.dumps(self.body).encode()

    def open_request(request, *, timeout):
        for suffix, body in (("/api/health", module.LIVENESS), ("/api/health/ready", module.READINESS),
                             ("/api/chart", chart)):
            if request.full_url.endswith(suffix):
                return Answer(body)
        refusal = json.dumps({"detail": {"code": "place_catalog_unavailable", "message": "x"}}).encode()
        raise module.HTTPError(request.full_url, 503, "refused", {}, io.BytesIO(refusal))

    monkeypatch.setattr(module, "_DIRECT_OPENER", SimpleNamespace(open=open_request))
    assert module.check(deep=True) == module.FAILED
    assert module.check(deep=False) == module.HEALTHY


def test_container_healthcheck_fails_when_readiness_answers_not_ready(monkeypatch, tmp_path):
    """A live process whose ephemeris is missing or altered is not healthy, even on a shallow run."""
    module = _healthcheck(monkeypatch, tmp_path)

    class Live:
        status = 200

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return None

        def read(self, _limit):
            return json.dumps(module.LIVENESS).encode()

    def open_request(request, *, timeout):
        if request.full_url.endswith("/api/health"):
            return Live()
        body = json.dumps({"status": "not_ready", "readiness_scope": "ephemeris_manifest"}).encode()
        raise module.HTTPError(request.full_url, 503, "not ready", {}, io.BytesIO(body))

    monkeypatch.setattr(module, "_DIRECT_OPENER", SimpleNamespace(open=open_request))
    assert module.check(deep=False) == module.FAILED
    assert module.check(deep=True) == module.FAILED


def test_container_healthcheck_signals_nothing_outside_a_container(monkeypatch, tmp_path):
    module = _healthcheck(monkeypatch, tmp_path)
    monkeypatch.setattr(module.os, "kill", lambda *_args: pytest.fail("signalled outside a container"))
    monkeypatch.setattr(module, "_pid1_is_container_init", lambda: False)
    module.restart(10)


def test_container_healthcheck_does_not_follow_an_ambient_proxy(monkeypatch, tmp_path):
    """A proxy answering the expected body must not make a dead listener healthy."""
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    import socket
    import threading

    requests: list[str] = []

    class Proxy(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802 - http.server naming
            requests.append(self.path)
            body = json.dumps({
                "status": "ok", "ready": True, "readiness_scope": "process_liveness_only",
            }).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *_args):
            return None

    server = ThreadingHTTPServer(("127.0.0.1", 0), Proxy)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        proxy = f"http://127.0.0.1:{server.server_address[1]}"
        for name in ("http_proxy", "HTTP_PROXY", "all_proxy", "ALL_PROXY"):
            monkeypatch.setenv(name, proxy)
        for name in ("no_proxy", "NO_PROXY"):
            monkeypatch.delenv(name, raising=False)
        healthcheck = _healthcheck(monkeypatch, tmp_path)
        result = healthcheck.main()
    finally:
        server.shutdown()
        server.server_close()

    assert requests == [], "the loopback health request was routed through a proxy"
    with socket.socket() as probe:
        listener_present = probe.connect_ex(("127.0.0.1", 8000)) == 0
    if not listener_present:
        assert result == 1


def test_the_ephemeris_verifier_rejects_a_changed_digest_and_an_extra_input(tmp_path, monkeypatch):
    """The committed manifest is held against the committed ephemeris files here,
    in `make check`; before, only the image entrypoint and Gate D compared them."""
    module = _load_script("verify_ephemeris_integrity", "scripts/verification/verify_ephemeris_integrity.py")
    assert module.verify(ROOT / "deploy/ephemeris.sha256") == []
    lines = (ROOT / "deploy/ephemeris.sha256").read_text(encoding="utf-8").splitlines()
    digest, relative_path = lines[0].split(maxsplit=1)
    lines[0] = f"{'0' if digest[0] != '0' else '1'}{digest[1:]}  {relative_path}"
    (tmp_path / "tampered.sha256").write_text("\n".join(lines) + "\n", encoding="utf-8")
    assert module.verify(tmp_path / "tampered.sha256") == [f"digest mismatch: {relative_path}"]

    monkeypatch.setattr(module, "PROJECT_ROOT", tmp_path)
    for path in module.EXPECTED_PATHS:
        (tmp_path / path).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / path).write_bytes(b"known ephemeris input")
    (tmp_path / "backend/ephe/unexpected.se1").write_bytes(b"unexpected")
    (tmp_path / "ephemeris.sha256").write_text("".join(
        f"{hashlib.sha256(b'known ephemeris input').hexdigest()}  {path}\n"
        for path in sorted(module.EXPECTED_PATHS)), encoding="utf-8")
    assert module.verify(tmp_path / "ephemeris.sha256") == [
        "unexpected ephemeris input: backend/ephe/unexpected.se1"]
    (tmp_path / "backend/ephe/unexpected.se1").unlink()
    changed = sorted(module.EXPECTED_PATHS)[0]
    (tmp_path / changed).write_bytes(b"replaced ephemeris input")
    assert module.verify(tmp_path / "ephemeris.sha256") == [f"digest mismatch: {changed}"]


def test_the_ephemeris_verifier_names_each_malformed_manifest_line_by_its_number(tmp_path, monkeypatch):
    """A manifest line that is not `<sha256> <relative path>` is refused at its own
    line, comments and blank lines still count towards the number, and a path with
    a space is one path (a split on every space would call it malformed instead)."""
    module = _load_script("verify_ephemeris_integrity", "scripts/verification/verify_ephemeris_integrity.py")
    monkeypatch.setattr(module, "PROJECT_ROOT", tmp_path)
    (tmp_path / "backend/ephe").mkdir(parents=True)
    digest = "a" * 64
    # Joined at run time so the export's path scan does not read these made-up files as repository paths.
    ephe = "/".join(("backend", "ephe"))
    manifest = tmp_path / "ephemeris.sha256"
    manifest.write_text("\n".join((
        "# a comment", "", digest,
        f"{digest[:-1]}  {ephe}/short.se1",
        f"{digest}  ../{ephe}/up.se1",
        f"{digest}  /{ephe}/absolute.se1",
        f"{digest}  ./{ephe}/dot.se1",
        f"{digest}  {ephe}/with space.se1",
    )) + "\n", encoding="utf-8")
    errors = module.verify(manifest)
    assert [error for error in errors if "line" in error] == [
        "invalid manifest line 3", "invalid manifest line 4",
        "unsafe manifest path at line 5", "unsafe manifest path at line 6",
        "unsafe manifest path at line 7",
    ]
    assert f"unexpected manifest entry: {ephe}/with space.se1" in errors
    assert not any("invalid manifest line 8" in error for error in errors)


def test_the_ephemeris_verifier_command_the_entrypoint_runs_exits_non_zero_on_a_mismatch(tmp_path):
    """deploy/entrypoint.py runs the script by path and relies on its exit
    status alone; verify() returning errors is not enough if main() exits 0."""
    script = ROOT / "scripts/verification/verify_ephemeris_integrity.py"
    lines = (ROOT / "deploy/ephemeris.sha256").read_text(encoding="utf-8").splitlines()
    digest, relative_path = lines[0].split(maxsplit=1)
    lines[0] = f"{'0' if digest[0] != '0' else '1'}{digest[1:]}  {relative_path}"
    (tmp_path / "tampered.sha256").write_text("\n".join(lines) + "\n", encoding="utf-8")
    for manifest, status in ((ROOT / "deploy/ephemeris.sha256", 0), (tmp_path / "tampered.sha256", 1)):
        completed = subprocess.run([sys.executable, str(script), "--check", "--manifest", str(manifest)],
                                   capture_output=True, text=True, check=False)
        assert completed.returncode == status, completed.stderr


@pytest.mark.parametrize("replacement", ["symlink_to_same_bytes", "directory", "absent"])
def test_the_ephemeris_verifier_refuses_an_input_that_is_not_a_regular_file(
    tmp_path, monkeypatch, replacement
):
    """Only a regular file is a verified input, whatever its bytes hash to.

    A symlink to identical bytes passes a digest check, and a directory or a
    missing file passes an existence check; each must be refused by name.
    """
    module = _load_script("verify_ephemeris_integrity", "scripts/verification/verify_ephemeris_integrity.py")
    root = tmp_path / "root"
    monkeypatch.setattr(module, "PROJECT_ROOT", root)
    content = b"known ephemeris input"
    for path in module.EXPECTED_PATHS:
        (root / path).parent.mkdir(parents=True, exist_ok=True)
        (root / path).write_bytes(content)
    manifest = tmp_path / "ephemeris.sha256"
    manifest.write_text("".join(
        f"{hashlib.sha256(content).hexdigest()}  {path}\n"
        for path in sorted(module.EXPECTED_PATHS)), encoding="utf-8")
    assert module.verify(manifest) == []

    target = sorted(module.EXPECTED_PATHS)[0]
    (root / target).unlink()
    if replacement == "symlink_to_same_bytes":
        outside = tmp_path / "outside.bin"
        outside.write_bytes(content)
        (root / target).symlink_to(outside)
    elif replacement == "directory":
        (root / target).mkdir()
    assert module.verify(manifest) == [f"missing or non-regular input: {target}"]


def test_image_environment_holds_the_application_contract(monkeypatch):
    module = _load_script("verify_image_environment_contract", CONTAINER_GATE)
    revision = "a" * 40
    environment = [
        "PATH=/opt/venv/bin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin", "LANG=C.UTF-8",
        "PYTHON_VERSION=3.15.3", "CLASSICAL_ASTROLOGY_REQUIRE_FRONTEND_RELEASE=1",
        f"CLASSICAL_ASTROLOGY_SOURCE_REVISION={revision}", "PYTHONFAULTHANDLER=1",
        "PYTHONUNBUFFERED=1", "PYTHONDONTWRITEBYTECODE=1", "PYTHON_SHA256=" + "d" * 64,
        "PYTHONPYCACHEPREFIX=/opt/pycache",
    ]

    source = "https://github.com/sa3952/Armillary"

    def inspect_with(items, user="10001:10001", labels=None):
        payload = [{"Id": "sha256:" + "c" * 64, "Os": "linux", "Architecture": "amd64", "Config": {
            "User": user, "Env": items, "Labels": {**{"org.opencontainers.image.revision": revision,
                                                      "org.opencontainers.image.source": source}, **(labels or {})},
            "Healthcheck": {"Test": ["CMD", "container_healthcheck.py"]}}}]
        monkeypatch.setattr(module, "_run", lambda *_args, **_kwargs: SimpleNamespace(stdout=json.dumps(payload)))
        return module._inspect_image("fixture", "linux/amd64")

    assert inspect_with(environment)["revision"] == revision
    with pytest.raises(module.GateFailure, match="application contract"):
        inspect_with(["PATH=/tmp/attacker", *environment[1:]])
    with pytest.raises(module.GateFailure, match="CLASSICAL_ASTROLOGY_SOURCE_REVISION"):
        inspect_with([*environment[:5], "CLASSICAL_ASTROLOGY_SOURCE_REVISION=" + "b" * 40,
                      *environment[6:]])
    with pytest.raises(module.GateFailure, match="repeated"):
        inspect_with([*environment, "LANG=C"])
    # The environment is closed: an extra debug, proxy, secret or interpreter
    # control variable fails even though every contract value still holds.
    for extra in ("HTTPS_PROXY=http://proxy.invalid", "PYTHONPATH=/tmp", "DEBUG=1",
                  "CLASSICAL_ASTROLOGY_TOKEN=x", "PYTHON_GIL=0"):
        with pytest.raises(module.GateFailure, match="outside the application and base set"):
            inspect_with([*environment, extra])
    with pytest.raises(module.GateFailure, match="unexpected image user"):
        inspect_with(environment, user="0:0")
    # The OCI source annotation is the URL of the public repository, not prose.
    for wrong in ("public Git exact revision and release source archive", "https://github.com/someone/fork", None):
        with pytest.raises(module.GateFailure, match="org.opencontainers.image.source"):
            inspect_with(environment, labels={"org.opencontainers.image.source": wrong})
    # The platform vocabulary is build_release_image's; the gate refuses in its own terms.
    assert module._platform_contract("linux/arm64/v8") == ("linux", "arm64")
    with pytest.raises(module.GateFailure):
        module._platform_contract("linux/riscv64")


def test_exact_image_gate_owns_one_bounded_worst_options_observation(monkeypatch):
    module = _load_script("verify_image_worst_options", CONTAINER_GATE)
    from app.schema_chart import ChartRequest

    payload = module._worst_options_payload()
    request = ChartRequest.model_validate(payload)
    assert request.options.include_aspect_perfection is True
    assert request.options.include_eclipses is True
    assert request.options.include_rise_set_transits is True
    assert request.options.triplicity_include_research_comparison is True
    assert module.MAX_BENCHMARK_RESPONSE_BYTES == 512 * 1024

    sample = {"a": {"bisection_iterations": 3}, "b": [{"bisection_iterations": 5}, {"other": 1}]}
    assert module._count_named_fields(sample, "bisection_iterations") == 2
    metrics = iter(({"cpu_usage_usec": 100, "memory_current": 200, "memory_peak": 300},
                    {"cpu_usage_usec": 175, "memory_current": 240, "memory_peak": 340}))
    monkeypatch.setattr(module, "_cgroup_metrics", lambda _container: next(metrics))
    monkeypatch.setattr(module, "_timed_chart", lambda *_args: {"status": 200})
    observation = module._worst_options_observation("container", "http://fixture")
    assert observation["resources"] == {
        "cpu_usage_usec_delta": 75, "memory_current_before": 200, "memory_current_after": 240,
        "memory_peak_after": 340}
    # The heaviest precision is not the exact one, so every precision is timed.
    assert tuple(observation["precisions"]) == ("exact", "approximate_hour", "date_only")
    assert len({case["payload_sha256"] for case in observation["precisions"].values()}) == 3
    for precision in module.WORST_OPTIONS_PRECISIONS:
        request = ChartRequest.model_validate(module._worst_options_payload(precision))
        assert request.birth_time_precision == precision
        assert request.options.include_moon_application_sequence is True


def test_image_inventory_rejects_setid_regular_files():
    module = _load_script("verify_container_setid", CONTAINER_GATE)
    member = tarfile.TarInfo("app/payload")
    member.type = tarfile.REGTYPE
    member.mode = 0o4755
    with pytest.raises(module.GateFailure, match="setuid/setgid"):
        module._assert_safe_regular_mode(member, "/app/payload")

    member.mode = 0o755
    module._assert_safe_regular_mode(member, "/app/payload")


def test_container_log_gate_accepts_only_closed_chart_telemetry_and_canaries_from_the_payload():
    module = _load_script("verify_container_runtime_log_contract", CONTAINER_GATE)
    # Built from the emitter's own declaration rather than typed again here: a
    # copy written when the schema had ten fields made the image fail its own check.
    from app import privacy_logging as emitter

    values = {
        "event_schema_version": emitter.EVENT_SCHEMA_VERSION, "event": "http_request_completed",
        "request_id": "0" * 32, "route": "/api/chart", "method": "POST", "status_code": 200,
        "duration_bucket": "lt_1s", "request_size_bucket": "1_to_1024b", "outcome": "success",
        "error_code": None, "failure_class": None,
    }
    assert set(values) == set(emitter.ALLOWED_EVENT_FIELDS), "this fixture omits a field the emitter declares"
    safe_event = json.dumps({name: values[name] for name in emitter.ALLOWED_EVENT_FIELDS}, separators=(",", ":"))
    canaries = module._privacy_canaries([{"datetime": {"year": 1990},
                                          "location": {"latitude": 22.9908, "longitude": 120.2133}}])
    assert canaries == frozenset({"1990", "22.9908", "120.2133"})
    with pytest.raises(module.GateFailure, match="complete privacy canary"):
        module._privacy_canaries([{"datetime": {"year": 1990}}])

    result = module._verify_container_logs("PRIVACY_EVENT " + safe_event, canaries)
    assert result["chart_status_only_event_present"] is True and result["raw_chart_access_log_absent"] is True
    with pytest.raises(module.GateFailure, match="disclosed"):
        module._verify_container_logs('"POST /api/chart HTTP/1.1" 200\nPRIVACY_EVENT ' + safe_event, canaries)
    with pytest.raises(module.GateFailure, match="closed schema"):
        module._verify_container_logs("PRIVACY_EVENT " + safe_event[:-1] + ',"unexpected":"x"}', canaries)

    # A random request id can hold the four digits of the birth year; the id is not request data.
    lucky_id = safe_event.replace('"request_id":"' + "0" * 32, '"request_id":"' + "ab1990" + "0" * 26)
    assert '"request_id":"ab1990' in lucky_id
    assert module._verify_container_logs("PRIVACY_EVENT " + lucky_id, canaries)["privacy_event_count"] == 1
    # The same digits anywhere else, or in a value that is not an emitted id, are still a disclosure.
    for leaked in ("year 1990\nPRIVACY_EVENT " + safe_event,
                   "PRIVACY_EVENT " + safe_event.replace('"lt_1s"', '"lt_1990s"'),
                   "PRIVACY_EVENT " + lucky_id.replace('"request_id":"ab1990', '"request_id":"AB1990'),
                   "PRIVACY_EVENT " + lucky_id.replace('"request_id":"ab1990', '"request_id":"ab19900'),
                   "PRIVACY_EVENT " + safe_event + "\n22.9908"):
        with pytest.raises(module.GateFailure, match="disclosed"):
            module._verify_container_logs(leaked, canaries)


def test_place_catalog_startup_verifier_rejects_a_corrupted_catalog(tmp_path, monkeypatch):
    module = _load_script("verify_place_catalog", "scripts/verification/verify_place_catalog.py")
    for name in ("catalog_manifest.json", "places.sqlite3"):
        shutil.copy2(ROOT / "backend/place_data" / name, tmp_path / name)
    with (tmp_path / "places.sqlite3").open("r+b") as handle:
        first = handle.read(1)
        handle.seek(0)
        handle.write(bytes([first[0] ^ 0xFF]))
    monkeypatch.setattr(module, "DATA_DIR", tmp_path)
    monkeypatch.setattr(module, "MANIFEST_PATH", tmp_path / "catalog_manifest.json")
    with pytest.raises(SystemExit, match="SHA-256"):
        module.verify()


def test_place_catalog_identity_only_rejects_a_corrupted_catalog_without_opening_it(tmp_path, monkeypatch):
    """Container start checks only the bytes; SQLite is never opened there."""

    module = _load_script("verify_place_catalog_identity", "scripts/verification/verify_place_catalog.py")
    for name in ("catalog_manifest.json", "places.sqlite3"):
        shutil.copy2(ROOT / "backend/place_data" / name, tmp_path / name)
    monkeypatch.setattr(module, "DATA_DIR", tmp_path)
    monkeypatch.setattr(module, "MANIFEST_PATH", tmp_path / "catalog_manifest.json")

    def no_open(*_args, **_kwargs):
        raise AssertionError("identity-only opened the catalogue")

    monkeypatch.setattr(module.sqlite3, "connect", no_open)
    module.verify(installed_image=True, identity_only=True)
    with (tmp_path / "places.sqlite3").open("r+b") as handle:
        handle.seek(-1, os.SEEK_END)
        last = handle.read(1)
        handle.seek(-1, os.SEEK_END)
        handle.write(bytes([last[0] ^ 0x01]))
    with pytest.raises(SystemExit, match="SHA-256"):
        module.verify(installed_image=True, identity_only=True)
    (tmp_path / "places.sqlite3-wal").write_bytes(b"")
    shutil.copy2(ROOT / "backend/place_data/places.sqlite3", tmp_path / "places.sqlite3")
    with pytest.raises(SystemExit, match="sidecar"):
        module.verify(installed_image=True, identity_only=True)


def test_place_catalog_identity_only_needs_the_installed_image_flag():
    completed = subprocess.run(
        [sys.executable, str(ROOT / "scripts/verification/verify_place_catalog.py"), "--check", "--identity-only"],
        capture_output=True, text=True, timeout=60, cwd=ROOT)
    assert completed.returncode == 2 and "--installed-image" in completed.stderr


def test_the_image_build_runs_the_full_place_catalog_check_and_start_only_its_identity():
    """The integrity check and row read-back moved from container start to the
    app-tree stage, which both the full and the reuse-system-layer builds run."""

    instructions = dockerfile_instructions((ROOT / "deploy/Dockerfile").read_text(encoding="utf-8"))
    stage = None
    full_checks = []
    for keyword, arguments in instructions:
        if keyword == "FROM":
            stage = arguments.split()[-1]
        elif keyword == "RUN" and "verify_place_catalog.py --check" in arguments:
            full_checks.append((stage, arguments))
    assert full_checks == [("app-tree", "--network=none python /app/scripts/verification/verify_place_catalog.py "
                                        "--check --installed-image")]
    entrypoint = _load_script("entrypoint_checks", "deploy/entrypoint.py")
    assert ("/app/scripts/verification/verify_place_catalog.py", "--check", "--installed-image",
            "--identity-only") in entrypoint.CHECKS


def dockerfile_instructions(text: str) -> list[tuple[str, str]]:
    """(INSTRUCTION, arguments) per the Dockerfile reference: parser directives
    (escape), comment lines, line continuations, case-insensitive keywords."""

    escape = "\\"
    lines = text.splitlines()
    for line in lines:
        directive = re.fullmatch(r"#\s*([A-Za-z]+)\s*=\s*(\S+)\s*", line)
        if directive is None:
            break
        if directive.group(1).lower() == "escape":
            escape = directive.group(2)
    instructions: list[tuple[str, str]] = []
    current: str | None = None
    for raw in lines:
        stripped = raw.strip()
        if not stripped or stripped.startswith("#"):
            continue  # also inside a continued instruction, where the reference removes them
        line = raw.rstrip()
        if line.endswith(escape):
            current = (current or "") + line[: -len(escape)]
            continue
        logical = ((current or "") + line).strip()
        current = None
        keyword, _, arguments = logical.partition(" ")
        instructions.append((keyword.upper(), arguments.strip()))
    assert current is None, "the Dockerfile ends inside a continued instruction"
    return instructions


def image_command() -> list[str]:
    """The final stage's CMD, which deploy/entrypoint.py execs: exec form is JSON."""

    instructions = dockerfile_instructions((ROOT / "deploy/Dockerfile").read_text(encoding="utf-8"))
    last_from = max(index for index, (keyword, _) in enumerate(instructions) if keyword == "FROM")
    commands = [arguments for keyword, arguments in instructions[last_from:] if keyword == "CMD"]
    assert commands, "the final stage has no CMD"
    command = json.loads(commands[-1])
    assert isinstance(command, list) and all(isinstance(word, str) for word in command), command
    return command


def uvicorn_options(argv) -> dict:
    """The options uvicorn's own command-line parser reads from `python -m uvicorn ARGS`
    or from the image's `python -c "<run app.worker_supervisor.main>" ARGS`."""

    argv = list(argv)
    start = next(index for index in range(len(argv) - 1)
                 if argv[index:index + 2] == ["-m", "uvicorn"]
                 or (argv[index] == "-c" and "app.worker_supervisor" in argv[index + 1]))
    cli = importlib.import_module("uvicorn.main").main
    return cli.make_context("uvicorn", argv[start + 2:]).params


# Placeholders for the variables the release override requires; the values
# are never used, the model is read for its runtime settings.
_COMPOSE_INTERPOLATION = {
    "BACKEND_IMAGE_ID": "sha256:" + "0" * 64, "STAGING_SERVER_NAME": "example.invalid",
    "FRONTEND_RELEASE_DIGEST": "0" * 64, "COMBINED_RELEASE_ID": "placeholder",
    "FRONTEND_RELEASE_DIR": "/nonexistent-frontend-release",
}


# The compose files the host's deploy and rollback start the service from, in
# order (tests/deployment/test_staging_release.py binds this to the command
# staging_release runs).
PRODUCTION_COMPOSE_FILES = (
    "deploy/compose.yaml", "deploy/staging/compose.staging.yaml", "deploy/compose.frontend-release.yaml",
)


def production_compose_service() -> dict:
    """The production service as Docker Compose itself resolves the files the
    host runs (`docker compose config`)."""

    docker = shutil.which("docker")
    if docker is None:
        pytest.skip("Docker (compose) is unavailable")
    import subprocess

    command = [docker, "compose"]
    for name in PRODUCTION_COMPOSE_FILES:
        command += ["--file", str(ROOT / name)]
    environment = {key: value for key, value in os.environ.items()
                   if not key.startswith("COMPOSE_") and key not in _COMPOSE_INTERPOLATION}
    completed = subprocess.run([*command, "config", "--format", "json"], capture_output=True, text=True,
                               env={**environment, **_COMPOSE_INTERPOLATION}, check=False, timeout=60)
    assert completed.returncode == 0, completed.stderr
    return json.loads(completed.stdout)["services"]["armillary-app"]


def duration_seconds(text: str) -> float:
    """A Go duration as Compose prints it (`30s`, `1m30s`)."""

    parts = re.findall(r"(\d+(?:\.\d+)?)(h|ms|m|s|us|ns)", text)
    assert parts and "".join(number + unit for number, unit in parts) == text, text
    scale = {"h": 3600, "m": 60, "s": 1, "ms": 1e-3, "us": 1e-6, "ns": 1e-9}
    return sum(float(number) * scale[unit] for number, unit in parts)


def test_graceful_shutdown_lets_a_queued_chart_finish_before_the_container_is_killed():
    """Queue wait + compute < graceful window < stop grace.  The window is
    what uvicorn's parser reads from the image's CMD and from the command Gate D
    runs; the grace is what Compose resolves from the production files."""

    from app import main

    graceful = uvicorn_options(image_command())["timeout_graceful_shutdown"]
    runtime = _load_script("container_runtime_gate", CONTAINER_GATE)
    assert uvicorn_options(runtime.SINGLE_WORKER_COMMAND)["timeout_graceful_shutdown"] == graceful
    # The wait budget is derived in request_limits, so read the value
    # the process runs with rather than a literal in the source.
    queue_wait = main._COMPUTE_LOCK_WAIT_TIMEOUT_SECONDS
    service = production_compose_service()
    stop_grace = duration_seconds(service["stop_grace_period"])
    assert graceful is not None and queue_wait < graceful < stop_grace
    # A crash, and the health probe's own SIGTERM to PID 1, bring the service
    # back only through the restart policy of the files production runs.
    assert service.get("restart") == "unless-stopped"


def test_the_dockerfile_reader_follows_the_reference():
    """The reader under the CMD above: continuations, comments inside them, the
    escape directive, a lower-case keyword and the last CMD of the last stage."""

    text = ("# escape=`\nFROM a AS b\nCMD [\"x\"]\nfrom c\n# comment\nRUN one `\n# inside\n  two\n"
            "cmd [\"/opt/venv/bin/python\", \"-m\", \"uvicorn\", \"m:app\", \"--workers\", \"3\"]\n")
    assert dockerfile_instructions(text) == [
        ("FROM", "a AS b"), ("CMD", '["x"]'), ("FROM", "c"), ("RUN", "one   two"),
        ("CMD", '["/opt/venv/bin/python", "-m", "uvicorn", "m:app", "--workers", "3"]')]
    assert uvicorn_options(json.loads(dockerfile_instructions(text)[-1][1]))["workers"] == 3


# The overflow is reachable only through the old fixed-star API; with the same
# crafted catalogue fixstar2_ut only answers "not found".  The product must keep
# calling the new API alone, so every reference to the old names is refused.
_OLD_FIXED_STAR_API = frozenset({"fixstar", "fixstar_ut", "fixstar_mag"})


def _old_fixed_star_api_uses(source: str, filename: str) -> list[str]:
    uses = []
    for node in ast.walk(ast.parse(source, filename=filename)):
        if isinstance(node, ast.Attribute) and node.attr in _OLD_FIXED_STAR_API:
            uses.append(f"{filename}:{node.lineno} .{node.attr}")
        elif isinstance(node, ast.ImportFrom):
            uses.extend(
                f"{filename}:{node.lineno} import {alias.name}"
                for alias in node.names
                if alias.name in _OLD_FIXED_STAR_API
            )
        elif isinstance(node, ast.Constant) and node.value in _OLD_FIXED_STAR_API:
            uses.append(f"{filename}:{node.lineno} '{node.value}'")
    return uses


def test_the_product_reaches_swiss_fixed_stars_only_through_fixstar2():
    """The fixed-star loader's oversized copy is accepted permanently on this
    premise (the product calls only fixstar2_ut and fixstar2_mag); an AST scan of the
    backend replaces the grep that used to be its only evidence."""
    uses, fixstar2_calls = [], 0
    for path in sorted((ROOT / "backend/app").rglob("*.py")):
        source = path.read_text(encoding="utf-8")
        relative = path.relative_to(ROOT).as_posix()
        uses.extend(_old_fixed_star_api_uses(source, relative))
        fixstar2_calls += sum(
            isinstance(node, ast.Attribute) and node.attr in {"fixstar2_ut", "fixstar2_mag"}
            for node in ast.walk(ast.parse(source, filename=relative))
        )
    assert uses == []
    assert fixstar2_calls > 0  # the scan reads the code that really queries stars
    # The scan itself: each old spelling is caught.
    for probe in (
        "import swisseph as swe\nswe.fixstar_ut('Algol', 0.0, 0)",
        "from swisseph import fixstar",
        "import swisseph\ngetattr(swisseph, 'fixstar_mag')('Algol')",
    ):
        assert _old_fixed_star_api_uses(probe, "probe.py"), probe


def test_bundled_star_catalogue_fits_the_fixed_star_name_buffer():
    """libswe copies up to SE_MAX_STNAME (256) bytes of a catalogue name into
    a SWI_STAR_LENGTH + 1 buffer.  The bundled, hash-verified catalogue must never
    reach that path with a longer field."""
    archive = ROOT / "third_party/pyswisseph/pyswisseph-2.10.3.2.tar.gz"
    with tarfile.open(archive, "r:gz") as source:
        header = source.extractfile("pyswisseph-2.10.3.2/libswe/sweph.h").read().decode()
    limit = int(re.search(r"#define SWI_STAR_LENGTH (\d+)", header).group(1))
    assert limit == 40
    catalogue = ROOT / "backend/ephe/sefstars.txt"
    longest = max(
        len(line.split(",", 1)[0])
        for line in catalogue.read_text(encoding="latin-1").splitlines()
        if line and not line.startswith("#") and "," in line
    )
    assert longest <= limit, longest
    pinned = (ROOT / "deploy/ephemeris.sha256").read_text(encoding="utf-8")
    assert "sefstars.txt" in pinned


def test_the_image_recycles_each_worker_after_a_bounded_number_of_requests():
    """A worker keeps recent requests' fragments in its memory until the
    process ends.  The image's CMD ends each worker after a bounded, jittered
    number of requests, and runs more than one worker, so uvicorn's supervisor
    starts a fresh process in its place instead of the service stopping."""

    options = uvicorn_options(image_command())
    assert options["workers"] > 1
    assert 0 < options["limit_max_requests"] <= 2000
    assert 0 < options["limit_max_requests_jitter"] < options["limit_max_requests"]


def test_the_image_and_gate_d_trust_no_forwarding_header():
    """uvicorn rewrites the client address from X-Forwarded-For when the peer is
    in --forwarded-allow-ips (loopback by default).  The edge blanks those
    headers, and the readiness route trusts the loopback peer, so the server
    must take the address from the socket only: proxy headers are off in the
    image's CMD and in the command Gate D runs."""

    runtime = _load_script("container_runtime_gate", CONTAINER_GATE)
    for command in (image_command(), runtime.SINGLE_WORKER_COMMAND):
        assert uvicorn_options(command)["proxy_headers"] is False


def test_a_recycled_worker_is_replaced_within_five_seconds():
    """While the supervisor waits on a recycled worker the other carries the
    site; two workers out at once stalled everything for the 20 s timeout
   .   The image waits 5 s (a fresh worker is ready in about
    2.5 s).  Gate D runs a single worker on a busy CPU and keeps 20 s."""

    runtime = _load_script("container_runtime_gate", CONTAINER_GATE)
    assert uvicorn_options(image_command())["timeout_worker_healthcheck"] == 5
    assert uvicorn_options(runtime.SINGLE_WORKER_COMMAND)["timeout_worker_healthcheck"] >= 20
    assert uvicorn_options(image_command())["server_header"] is False


def test_a_full_tmp_restarts_a_once_healthy_container(monkeypatch, tmp_path):
    """The probe keeps its state on the /tmp tmpfs; filling /tmp made every
    write fail, every run a first run, and the self-restart never fired.  A
    once-healthy container whose probe cannot record its state now asks for a
    restart, which also empties the tmpfs."""
    module = _healthcheck(monkeypatch, tmp_path)
    signals = []
    monkeypatch.setattr(module, "_pid1_is_container_init", lambda: True)
    monkeypatch.setattr(module.os, "kill", lambda pid, number: signals.append((pid, number)))
    monkeypatch.setattr(module, "check", lambda deep: module.HEALTHY)
    assert module.main() == 0 and signals == []

    def full(*_args, **_kwargs):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(module.Path, "write_text", full)
    assert module.main() == 1
    assert signals == [(1, module.signal.SIGTERM)]


def test_the_dockerfile_labels_the_image_with_the_public_repository_url():
    """OCI image-spec: org.opencontainers.image.source is the URL of the source.  The
    Dockerfile's value is the one public repository the application itself names."""
    from app.frontend_release import PUBLIC_REPOSITORY_URL
    from scripts.verification.verify_docker_context import dockerfile_logical_lines
    import shlex

    labels = {}
    for line in dockerfile_logical_lines((ROOT / "deploy/Dockerfile").read_text(encoding="utf-8")):
        words = shlex.split(line)
        if words[0].upper() == "LABEL":
            labels.update(word.split("=", 1) for word in words[1:])
    assert labels["org.opencontainers.image.source"] == PUBLIC_REPOSITORY_URL


# The runtime image is an assembled tree on the empty base.
ASSEMBLER = ROOT / "deploy/assemble_runtime_tree.py"
ENTRYPOINT = ROOT / "deploy/entrypoint.py"


def _stand_in_base(root):
    """A Debian-shaped tree: `kept` is in the manifest, `dropped` is not."""
    def put(path, content="x", mode=0o644):
        target = root / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
        target.chmod(mode)
    root.mkdir()
    for link, destination in (("bin", "usr/bin"), ("lib", "usr/lib"), ("lib64", "usr/lib64"), ("sbin", "usr/sbin")):
        (root / link).symlink_to(destination)
    (root / "var/lib/dpkg/info").mkdir(parents=True)
    put("var/lib/dpkg/status",
        "Package: kept\nStatus: install ok installed\nVersion: 1\n\n"
        "Package: dropped\nStatus: install ok installed\nVersion: 2\n\n"
        "Package: only-one\nStatus: install ok installed\nVersion: 3\n")
    put("var/lib/dpkg/info/kept:amd64.list", "/usr/lib\n/usr/lib/libkept.so\n/usr/bin/kept-tool\n"
        "/usr/lib/gconv/IBM.so\n/usr/share/doc/kept/copyright\n/usr/share/doc/kept/changelog.gz\n")
    put("var/lib/dpkg/info/kept:amd64.md5sums", "aa  usr/lib/libkept.so\n")
    put("var/lib/dpkg/info/dropped.list", "/usr/lib/libdropped.so\n")
    put("var/lib/dpkg/info/dropped.md5sums", "bb  usr/lib/libdropped.so\n")
    put("var/lib/dpkg/info/only-one.list", "/etc/os-release\n/etc/other\n")
    put("var/lib/dpkg/info/only-one.md5sums", "cc  etc/other\n")
    for path in ("usr/lib/libkept.so", "usr/lib/gconv/IBM.so", "usr/share/doc/kept/copyright",
                 "usr/share/doc/kept/changelog.gz", "usr/lib/libdropped.so", "etc/os-release", "etc/other"):
        put(path)
    put("usr/bin/kept-tool", mode=0o755)
    put("usr/bin/sh", mode=0o755)
    for path in ("usr/local/bin/python", "usr/local/bin/python3", "usr/local/bin/python3.15",
                 "usr/local/bin/idle", "usr/local/lib/libpython3.15.so.1.0", "usr/local/lib/libpython3.15.so",
                 "usr/local/lib/python3.15/os.py", "usr/local/lib/python3.15/ensurepip/__init__.py",
                 "usr/local/lib/python3.15/site-packages/pip/x.py",
                 "usr/local/lib/python3.15/config-3.15-x86_64-linux-gnu/libpython3.15.a",
                 "usr/local/lib/python3.15/lib-dynload/_ssl.cpython-315-x86_64-linux-gnu.so",
                 "usr/local/lib/python3.15/lib-dynload/_curses.cpython-315-x86_64-linux-gnu.so",
                 "opt/venv/bin/python", "opt/pycache/usr/os.pyc"):
        put(path)
    return {"packages": {"kept": {}, "only-one": {"only": ["/etc/os-release"]}},
            "python_extensions_left_out": ["_curses"]}


def _tree(root):
    return {path.relative_to(root).as_posix() for path in root.rglob("*") if not path.is_dir() or path.is_symlink()}


def test_the_runtime_tree_holds_the_chosen_packages_with_their_records_and_nothing_else(tmp_path):
    assembler = _load_script("assemble_runtime_tree", "deploy/assemble_runtime_tree.py")
    source, destination = tmp_path / "base", tmp_path / "tree"
    manifest = _stand_in_base(source)
    assembler.assemble(source, destination, manifest)
    assert _tree(destination) == {
        "bin", "lib", "lib64", "sbin", "etc/passwd", "etc/group", "etc/os-release",
        "usr/lib/libkept.so", "usr/share/doc/kept/copyright",
        "var/lib/dpkg/status", "var/lib/dpkg/info/kept:amd64.list", "var/lib/dpkg/info/kept:amd64.md5sums",
        "var/lib/dpkg/info/only-one.list", "var/lib/dpkg/info/only-one.md5sums",
        "usr/local/bin/python", "usr/local/bin/python3", "usr/local/bin/python3.15",
        "usr/local/lib/libpython3.15.so.1.0", "usr/local/lib/python3.15/os.py",
        "usr/local/lib/python3.15/lib-dynload/_ssl.cpython-315-x86_64-linux-gnu.so",
        "opt/venv/bin/python", "opt/pycache/usr/os.pyc",
    }
    status = (destination / "var/lib/dpkg/status").read_text(encoding="utf-8")
    assert "Package: kept\n" in status and "Package: only-one\n" in status and "dropped" not in status
    # The control probe needs a directory the runtime user may write if the mount allowed it.
    assert (destination / "var/tmp").stat().st_mode & 0o7777 == 0o1777
    assert "10001:10001" in (destination / "etc/passwd").read_text(encoding="utf-8")


@pytest.mark.parametrize("change", ("not installed", "record gone", "listed file gone", "setuid", "only path gone"))
def test_the_runtime_tree_refuses_a_base_that_does_not_match_the_manifest(tmp_path, change):
    assembler = _load_script("assemble_runtime_tree", "deploy/assemble_runtime_tree.py")
    source, destination = tmp_path / "base", tmp_path / "tree"
    manifest = _stand_in_base(source)
    if change == "not installed":
        manifest["packages"]["absent"] = {}
    elif change == "record gone":
        (source / "var/lib/dpkg/info/kept:amd64.md5sums").unlink()
    elif change == "listed file gone":
        (source / "usr/lib/libkept.so").unlink()
    elif change == "setuid":
        (source / "usr/local/lib/python3.15/os.py").chmod(0o4755)
    else:
        (source / "etc/os-release").unlink()
    with pytest.raises(assembler.AssemblyFailure):
        assembler.assemble(source, destination, manifest)


def test_the_runtime_tree_is_built_only_into_an_empty_directory_from_a_merged_usr_base(tmp_path):
    assembler = _load_script("assemble_runtime_tree", "deploy/assemble_runtime_tree.py")
    source, destination = tmp_path / "base", tmp_path / "tree"
    manifest = _stand_in_base(source)
    destination.mkdir()
    (destination / "left-over").write_text("x", encoding="utf-8")
    with pytest.raises(assembler.AssemblyFailure, match="is not empty"):
        assembler.assemble(source, destination, manifest)
    (destination / "left-over").unlink()
    (source / "lib64").unlink()
    (source / "lib64").mkdir()
    with pytest.raises(assembler.AssemblyFailure, match="/lib64 of the base is not the merged-/usr link"):
        assembler.assemble(source, destination, manifest)


def test_a_path_the_manifest_asks_for_that_the_package_does_not_list_is_refused(tmp_path):
    assembler = _load_script("assemble_runtime_tree", "deploy/assemble_runtime_tree.py")
    source, destination = tmp_path / "base", tmp_path / "tree"
    manifest = _stand_in_base(source)
    manifest["packages"]["only-one"] = {"only": ["/etc/os-release", "/etc/not-listed"]}
    with pytest.raises(assembler.AssemblyFailure, match="only-one does not provide /etc/not-listed"):
        assembler.assemble(source, destination, manifest)


def test_only_installed_packages_with_a_name_are_taken_from_the_status_file():
    assembler = _load_script("assemble_runtime_tree", "deploy/assemble_runtime_tree.py")
    status = "\n\n".join((
        "Package: kept\nStatus: install ok installed\nDescription: a: b\n continued: line\nConffiles:\n /etc/kept.conf abc",
        "Package: removed\nStatus: deinstall ok config-files",
        "Status: install ok installed\nDescription: nameless",
        "Package: unpacked\nStatus: install ok unpacked",
    ))
    assert assembler.package_stanzas(status) == {"kept": status.split("\n\n")[0]}


def test_the_entrypoint_refuses_to_start_without_a_command(capsys):
    entrypoint = _load_script("entrypoint", "deploy/entrypoint.py")
    assert entrypoint.main([]) == 2
    assert "no command given" in capsys.readouterr().err


def _entrypoint_run(tmp_path, statuses):
    """Run the entrypoint with its checks replaced by scripts that record and exit."""
    import subprocess

    checks = []
    for index, status in enumerate(statuses):
        check = tmp_path / f"check{index}.py"
        check.write_text(f"open({str(tmp_path / 'order')!r}, 'a').write('{index}\\n'); raise SystemExit({status})\n",
                         encoding="utf-8")
        checks.append((str(check),))
    program = ("import runpy, sys; g = runpy.run_path(sys.argv[1], run_name='entry'); "
               f"g['main'].__globals__['CHECKS'] = {checks!r}; sys.exit(g['main'](sys.argv[2:]))")
    marker = tmp_path / "started"
    return subprocess.run([sys.executable, "-c", program, str(ENTRYPOINT), sys.executable, "-c",
                           f"open({str(marker)!r}, 'w').write('yes')"],
                          capture_output=True, text=True, timeout=30), marker


def test_the_entrypoint_runs_its_checks_then_becomes_the_command(tmp_path):
    completed, marker = _entrypoint_run(tmp_path, (0, 0))
    assert completed.returncode == 0, completed.stderr
    assert marker.read_text() == "yes"
    assert (tmp_path / "order").read_text().split() == ["0", "1"]


@pytest.mark.parametrize("statuses", ((3, 0), (0, 4)))
def test_a_failed_check_keeps_the_listener_from_starting(tmp_path, statuses):
    completed, marker = _entrypoint_run(tmp_path, statuses)
    assert completed.returncode == next(status for status in statuses if status)
    assert not marker.exists()


def test_the_entrypoint_script_hands_its_own_arguments_to_main(monkeypatch, capsys):
    """Started as a program, the command is what follows the script name, all of it."""
    import runpy

    monkeypatch.setattr(sys, "argv", [str(ENTRYPOINT), "/bin/true"])
    with pytest.raises(SystemExit) as stopped:
        runpy.run_path(str(ENTRYPOINT), run_name="__main__")
    assert "no command given" not in capsys.readouterr().err
    assert stopped.value.code != 0                      # the stand-in checks at /app do not exist here


def test_the_assembler_script_builds_the_tree_it_is_asked_for(tmp_path):
    import subprocess

    source, destination = tmp_path / "base", tmp_path / "tree"
    manifest = tmp_path / "manifest.json"
    manifest.write_text(json.dumps(_stand_in_base(source)), encoding="utf-8")
    completed = subprocess.run([sys.executable, str(ASSEMBLER), "--source", str(source),
                                "--destination", str(destination), "--manifest", str(manifest)],
                               capture_output=True, text=True, timeout=60)
    assert completed.returncode == 0, completed.stderr
    assert (destination / "var/lib/dpkg/status").is_file() and (destination / "etc/passwd").is_file()


def test_the_entrypoint_runs_the_shipped_verifiers():
    text = ENTRYPOINT.read_text(encoding="utf-8")
    for path in ("scripts/verification/verify_ephemeris_integrity.py", "scripts/verification/verify_place_catalog.py"):
        assert (ROOT / path).is_file() and f"/app/{path}" in text


def test_the_final_stage_is_the_empty_base_and_has_no_shell_to_run():
    instructions = dockerfile_instructions((ROOT / "deploy/Dockerfile").read_text(encoding="utf-8"))
    last_from = max(index for index, (keyword, _) in enumerate(instructions) if keyword == "FROM")
    final = instructions[last_from:]
    assert final[0] == ("FROM", "scratch")
    keywords = {keyword for keyword, _ in final}
    assert "RUN" not in keywords and "SHELL" not in keywords
    for keyword, arguments in final:
        if keyword in ("ENTRYPOINT", "CMD"):
            assert json.loads(arguments)[0] == "/opt/venv/bin/python"
        if keyword == "HEALTHCHECK":
            assert 'CMD ["/opt/venv/bin/python"' in arguments
    allowed = json.loads((ROOT / "deploy/image-executables.json").read_text(encoding="utf-8"))["paths"]
    assert all(path.rsplit("/", 1)[1].startswith("python") for path in allowed)
