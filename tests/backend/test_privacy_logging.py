"""Executable privacy controls, checked with recognizable canaries.

Passing requires more than "no body logger today": the application emits only a
closed structured event schema, and successful, rejected, malformed and
unexpected-error paths never leak the canaries.
"""

from __future__ import annotations

import asyncio
import builtins
import functools
import hashlib
import io
import json
import math
import os
from pathlib import Path
import sqlite3
import subprocess
import sys

from fastapi.testclient import TestClient
import pytest
import swisseph as swe

from app import main as app_main, privacy_logging, request_limits
from app.main import create_app
from app.privacy_logging import ALLOWED_EVENT_FIELDS, PrivacyBoundaryMiddleware, build_request_event
from app.refusals import REFUSALS
from app.request_limits import MAX_HOSTED_HEADER_BYTES, RequestCapacityBoundary
from app.settings import AppSettings
from scripts.verification.verify_container_runtime import _worst_options_payload
from tests.backend import http_request as _request
from tests.backend import minimal_chart_payload
from tests.backend import real_uvicorn_probe as _real_uvicorn_probe
from tests.backend.privacy_event_oracle import assert_events_hold_no


ROOT = Path(__file__).resolve().parents[2]
BACKEND_ROOT = ROOT / "backend"
CANARY_TEXT = "PRIVACY_CANARY_DO_NOT_LOG_6C_734991"
CANARY_LATITUDE = 23.456789
CANARY_LONGITUDE = 123.456789

EXPECTED_EVENT_FIELDS = {
    "event_schema_version", "event", "request_id", "route", "method",
    "status_code", "duration_bucket", "request_size_bucket", "outcome",
    "error_code", "failure_class",
}
HEALTH_SCOPE = {"type": "http", "method": "GET", "path": "/api/health", "headers": []}


def _payload() -> dict:
    return minimal_chart_payload(
        year=1997, month=8, day=17, hour=9, minute=42,
        latitude=CANARY_LATITUDE, longitude=CANARY_LONGITUDE, altitude_m=87,
    )


def _recorder() -> tuple[list[dict], object]:
    """A list and an event emitter that appends to it."""
    events: list[dict] = []
    return events, lambda event: events.append(event) or True


def _event(**overrides) -> dict:
    return build_request_event(**{
        "request_id": "0123456789abcdef0123456789abcdef", "method": "POST",
        "path": "/api/chart", "status_code": 200, "duration_ms": 10.0,
        "content_length": "512", "error_code": None, **overrides,
    })


async def _empty_request():
    return {"type": "http.request", "body": b"", "more_body": False}


async def _ignore_send(_message):
    return None


async def _no_content_app(_scope, _receive, send):
    await send({"type": "http.response.start", "status": 204, "headers": []})
    await send({"type": "http.response.body", "body": b""})


def _run(middleware, scope=None, send=_ignore_send) -> None:
    asyncio.run(middleware(scope or {**HEALTH_SCOPE, "headers": []}, _empty_request, send))


def _logged_lines(monkeypatch) -> list[tuple[str, dict]]:
    """Capture what the real emitters write to the privacy logger, in order."""
    lines: list[tuple[str, dict]] = []

    def capture(template, payload):
        lines.append((template.split()[0], json.loads(payload)))

    monkeypatch.setattr(privacy_logging._SECURITY_LOGGER, "info", capture)
    return lines


def _responding(status, *, disconnect=False):
    """An application that answers `status`, or leaves without answering."""
    async def app(scope, _receive, send):
        if disconnect:
            request_limits.mark_client_disconnected(scope)
            return
        await send({"type": "http.response.start", "status": status, "headers": []})
        await send({"type": "http.response.body", "body": b""})

    return app


def _request_through_middleware(monkeypatch, method, path, headers, app):
    """One request through the real middleware and the real emitter; returns the
    single event written without its request id and duration bucket (both are
    random or timing-dependent), or None when nothing was written."""
    lines = _logged_lines(monkeypatch)
    scope = {"type": "http", "method": method, "path": path, "headers": headers, "state": {}}
    _run(PrivacyBoundaryMiddleware(app), scope=scope)
    assert len(lines) <= 1, lines
    if not lines:
        return None
    template, event = lines[0]
    assert template == "PRIVACY_EVENT"
    assert len(event["request_id"]) == 32 and int(event["request_id"], 16) >= 0
    assert event["duration_bucket"] == "lt_1s"
    return {key: value for key, value in event.items() if key not in ("request_id", "duration_bucket")}


def _expected(route, method, status, size, outcome, error_code):
    return {
        "event_schema_version": "privacy-request-event-v3", "event": "http_request_completed",
        "route": route, "method": method, "status_code": status, "request_size_bucket": size,
        "outcome": outcome, "error_code": error_code, "failure_class": None,
    }


def _length(value: bytes):
    return [(b"host", b"armillary.test"), (b"content-length", value)]


_CHART = "/api/chart"
# (request, application answer, the whole event).  Size buckets are the closed
# set of the event schema (tests/backend/privacy_event_oracle.py); a status
# outside 100-599 is recorded as 0 and means no response was classified.
_REQUEST_EVENT_CASES = {
    "health_probe_without_length": (
        ("GET", "/api/health", []), 204, _expected("/api/health", "GET", 204, "absent", "success", None)),
    "zero_bytes_is_empty": (
        ("POST", _CHART, _length(b"0")), 204, _expected(_CHART, "POST", 204, "empty", "success", None)),
    "one_byte": (
        ("POST", _CHART, _length(b"1")), 204, _expected(_CHART, "POST", 204, "1_to_1024b", "success", None)),
    "1024_bytes": (
        ("POST", _CHART, _length(b"1024")), 204, _expected(_CHART, "POST", 204, "1_to_1024b", "success", None)),
    "1025_bytes": (
        ("POST", _CHART, _length(b"1025")), 204,
        _expected(_CHART, "POST", 204, "1025_to_16384b", "success", None)),
    "16384_bytes": (
        ("POST", _CHART, _length(b"16384")), 204,
        _expected(_CHART, "POST", 204, "1025_to_16384b", "success", None)),
    "16385_bytes": (
        ("POST", _CHART, _length(b"16385")), 204,
        _expected(_CHART, "POST", 204, "16385_to_131072b", "success", None)),
    "131072_bytes": (
        ("POST", _CHART, _length(b"131072")), 204,
        _expected(_CHART, "POST", 204, "16385_to_131072b", "success", None)),
    "131073_bytes": (
        ("POST", _CHART, _length(b"131073")), 204,
        _expected(_CHART, "POST", 204, "gt_131072b", "success", None)),
    "negative_length_is_invalid": (
        ("POST", _CHART, _length(b"-1")), 204, _expected(_CHART, "POST", 204, "invalid", "success", None)),
    "letters_are_not_a_length": (
        ("POST", _CHART, _length(b"a")), 204, _expected(_CHART, "POST", 204, "invalid", "success", None)),
    "length_is_read_from_its_own_header_not_the_first": (
        ("POST", _CHART, [(b"x-before", b"7"), (b"content-length", b"2000")]), 204,
        _expected(_CHART, "POST", 204, "1025_to_16384b", "success", None)),
    "status_100": (
        ("GET", "/api/health", []), 100, _expected("/api/health", "GET", 100, "absent", "unknown", None)),
    "status_99_is_no_status": (
        ("GET", "/api/health", []), 99, _expected("/api/health", "GET", 0, "absent", "unknown", None)),
    "status_600_is_no_status": (
        ("GET", "/api/health", []), 600, _expected("/api/health", "GET", 0, "absent", "unknown", None)),
    "status_399_is_success": (
        ("GET", "/api/health", []), 399, _expected("/api/health", "GET", 399, "absent", "success", None)),
    "status_400_is_a_rejection": (
        ("GET", "/api/health", []),
        400, _expected("/api/health", "GET", 400, "absent", "rejected", "request_rejected")),
    "status_499_is_a_rejection": (
        ("GET", "/api/health", []),
        499, _expected("/api/health", "GET", 499, "absent", "rejected", "request_rejected")),
    "status_500_is_a_server_error": (
        ("GET", "/api/health", []),
        500, _expected("/api/health", "GET", 500, "absent", "error", "server_error")),
    "status_501_is_a_server_error": (
        ("GET", "/api/health", []),
        501, _expected("/api/health", "GET", 501, "absent", "error", "server_error")),
    "status_599_is_a_server_error": (
        ("GET", "/api/health", []),
        599, _expected("/api/health", "GET", 599, "absent", "error", "server_error")),
    "client_gone_before_any_response_is_status_zero": (
        ("POST", _CHART, _length(b"300")), None,
        _expected(_CHART, "POST", 0, "1_to_1024b", "unknown", "client_disconnected")),
    "an_ordinary_page_is_not_logged": (("GET", "/zh-TW/calculate", []), 200, None),
}


@pytest.mark.parametrize("case", sorted(_REQUEST_EVENT_CASES))
def test_each_request_is_written_as_exactly_its_one_event(monkeypatch, case):
    (method, path, headers), status, expected = _REQUEST_EVENT_CASES[case]
    app = _responding(status, disconnect=status is None)
    assert _request_through_middleware(monkeypatch, method, path, headers, app) == expected


@pytest.mark.parametrize(("status", "recorded", "outcome"), (
    (99, 0, "unknown"), (100, 100, "unknown"), (199, 199, "unknown"), (200, 200, "success"),
    (399, 399, "success"), (400, 400, "rejected"), (499, 499, "rejected"),
    (500, 500, "error"), (501, 501, "error"), (599, 599, "error"), (600, 0, "unknown"),
))
def test_the_outcome_of_a_status_without_an_error_code(status, recorded, outcome):
    """The status classes by themselves: 2xx and 3xx succeeded, 4xx was refused,
    5xx failed, and a status outside 100-599 is recorded as 0 and unclassified."""
    event = _event(status_code=status, error_code=None)
    assert (event["status_code"], event["outcome"], event["error_code"]) == (recorded, outcome, None)


def test_refusal_totals_are_flushed_by_a_later_ordinary_request_before_its_event(monkeypatch):
    """Refused requests write no line of their own; the next request completing
    in a later second writes their totals, ahead of its own event, and a second
    without refusals writes none."""
    lines = _logged_lines(monkeypatch)
    clock = [100.2]
    totals = privacy_logging.RefusalTotals(clock=lambda: clock[0])
    pools = RequestCapacityBoundary(_responding(204), max_concurrent=0, max_compute_concurrent=0)
    middleware = PrivacyBoundaryMiddleware(pools, refusal_totals=totals)

    def call(method, path):
        scope = {"type": "http", "method": method, "path": path, "headers": [], "state": {}}
        asyncio.run(middleware(scope, _empty_request, _ignore_send))

    call("GET", "/zh-TW/calculate")
    call("GET", "/zh-TW/calculate")
    call("GET", _CHART)
    assert lines == []                        # same second: nothing written yet
    clock[0] = 101.5
    call("GET", "/api/health")                # exempt from the pools: an ordinary 204
    flushed, event = lines[0], lines[1]
    assert flushed == ("PRIVACY_REFUSALS", {
        "event": "admission_refusals", "second_utc": "1970-01-01T00:01:40",
        "totals": [
            {"route": "/api/chart", "error_code": "compute_capacity_exhausted", "count": 1},
            {"route": "frontend_or_unmatched", "error_code": "request_capacity_exhausted", "count": 2},
        ],
    })
    assert event[0] == "PRIVACY_EVENT"
    assert {key: value for key, value in event[1].items() if key not in ("request_id", "duration_bucket")} == \
        _expected("/api/health", "GET", 204, "absent", "success", None)
    assert len(lines) == 2
    clock[0] = 103.0
    call("GET", "/api/health")
    assert [template for template, _ in lines] == ["PRIVACY_REFUSALS", "PRIVACY_EVENT", "PRIVACY_EVENT"]


def test_structured_event_schema_is_closed_and_discards_attacker_controlled_text():
    event = _event(
        request_id=f"server-generated-{CANARY_TEXT}", method=f"POST\r\n{CANARY_TEXT}", path=f"/attacker/{CANARY_TEXT}",
        status_code=422, duration_ms=731.0, content_length=f"invalid-{CANARY_TEXT}", error_code="request_rejected",
    )
    encoded = json.dumps(event, ensure_ascii=False)

    assert set(event) == EXPECTED_EVENT_FIELDS
    assert set(event) == set(ALLOWED_EVENT_FIELDS)
    assert event["method"] == "OTHER"
    assert event["route"] == "frontend_or_unmatched"
    assert event["request_id"] == "invalid"
    assert event["request_size_bucket"] == "invalid"
    assert CANARY_TEXT not in encoded
    for forbidden_field in (
        "request_body", "response_body", "query_string", "client_ip", "user_agent",
        "headers", "exception", "latitude", "longitude", "datetime",
    ):
        assert forbidden_field not in event
    # An error code outside the closed vocabulary is reduced, never echoed.
    unfamiliar = _event(
        request_id="r", status_code=422, duration_ms=1.0, content_length="10", error_code=f"attacker-{CANARY_TEXT}",
    )
    assert unfamiliar["error_code"] == "unclassified"
    assert CANARY_TEXT not in json.dumps(unfamiliar, ensure_ascii=False)

    # Place search is logged under its fixed route label, never with the query;
    # so is the time-conversion helper, never with the birth time it was asked
    # about; the annual route has its own label, not the page fetches' bucket.
    for path, content_length, absent in (
        ("/api/places/search", "72", {"query"}),
        ("/api/time/convert", "120", {"datetime", "timezone"}),
        ("/api/chart/annual", "300", {"annual", "datetime"}),
    ):
        labelled = _event(path=path, content_length=content_length)
        assert labelled["route"] == path
        assert not absent & set(labelled), path


@pytest.mark.parametrize("enabled", (True, False))
def test_the_annual_route_is_logged_under_its_own_label_with_or_without_its_flag(
        enabled, relocation_offered):
    """Through the real application: a computed annual answer (flag on) and the
    unknown-path refusal the same path gets with the flag off are both events of
    the annual label, carrying no input; a child path the application never
    declares stays unmatched."""
    events, emitter = _recorder()
    application = create_app(AppSettings(enable_annual_route=enabled), event_emitter=emitter)
    payload = minimal_chart_payload(year=1987, minute=41)
    payload["annual"] = {
        "target_kind": "completed_years", "target_value": 3, "include_solar_return_chart": True,
        "solar_return_location": {"latitude": 47.3769, "longitude": 8.5417,
                                  "place_label": "sr-location-canary"},
    }
    with TestClient(application, raise_server_exceptions=False) as client:
        answered = client.post("/api/chart/annual", json=payload)
        undeclared = client.post("/api/chart/annual/next", json=payload)
    assert answered.status_code == (200 if enabled else 404), answered.text[:200]
    assert undeclared.status_code == 404
    annual, other = events
    assert annual["route"] == "/api/chart/annual" and annual["method"] == "POST"
    assert annual["status_code"] == answered.status_code
    assert annual["error_code"] == (None if enabled else "unknown_api_path")
    assert other["route"] == "frontend_or_unmatched"
    # Field by field: the random request ID may hold "1987" by chance.
    assert_events_hold_no(events, ["1987", "121.56", "47.37", "8.54", "canary"])


def test_status_400_without_an_error_code_is_a_rejection():
    assert _event(status_code=400)["outcome"] == "rejected"


def test_duration_bucket_rejects_non_finite_values():
    for duration, bucket in (
        (math.nan, "invalid"), (math.inf, "invalid"), (-math.inf, "invalid"),
        (0.0, "lt_1s"), (999.9, "lt_1s"), (1_000.0, "1_to_9s"), (9_999.9, "1_to_9s"),
        (10_000.0, "gte_10s"),
    ):
        assert _event(duration_ms=duration)["duration_bucket"] == bucket, duration


def test_status_code_and_duration_reduce_malformed_values_to_the_closed_fallbacks():
    """A bool, a string or an out-of-range integer is never a status code, and a
    bool is never a duration; each reaches the event as its fixed fallback."""
    safe = privacy_logging._safe_status_code
    for value in (99, 600, 0, -200, True, False, "200", 200.0, None):
        assert safe(value) == 0, value
    assert (safe(100), safe(200), safe(599)) == (100, 200, 599)
    assert privacy_logging._duration_bucket(True) == "invalid"
    assert privacy_logging._duration_bucket(False) == "invalid"
    assert privacy_logging._duration_bucket("5") == "invalid"
    assert _event(status_code=600)["status_code"] == 0


def test_an_unsupported_response_cache_policy_is_refused_at_construction():
    with pytest.raises(ValueError, match="unsupported response cache policy"):
        PrivacyBoundaryMiddleware(_no_content_app, cache_policy="public")
    PrivacyBoundaryMiddleware(_no_content_app, cache_policy="no_store")
    PrivacyBoundaryMiddleware(_no_content_app, cache_policy="public_split")


def test_a_query_on_a_static_suffix_is_never_stored_without_a_version_source():
    """No `asset_content_version` means no byte-bound digest to compare with:
    the query is answered `no-store` rather than failing on the missing source."""
    async def inner(_scope, _receive, send):
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b""})

    middleware = PrivacyBoundaryMiddleware(inner, cache_policy="public_split")
    sent: list[dict] = []

    async def send(message):
        sent.append(message)

    scope = {
        "type": "http", "method": "GET", "path": "/zh-TW/style/home.css",
        "query_string": b"v=0123456789abcdef", "headers": [], "state": {},
    }
    asyncio.run(middleware(scope, _empty_request, send))
    assert [message["type"] for message in sent] == ["http.response.start", "http.response.body"]
    headers = {k.lower(): v for k, v in sent[0]["headers"]}
    assert headers[b"cache-control"] == b"no-store"


def test_a_failure_after_the_response_is_complete_sends_nothing_more(monkeypatch):
    """Once the final body chunk went out, a later exception must not append a
    second empty body; while the body is still open it is closed exactly once."""
    _logged_lines(monkeypatch)

    def failing(*, more_body):
        async def app(_scope, _receive, send):
            await send({"type": "http.response.start", "status": 200, "headers": []})
            await send({"type": "http.response.body", "body": b"x", "more_body": more_body})
            raise RuntimeError("late failure")
        return app

    for more_body, bodies in ((False, 1), (True, 2)):
        sent: list[dict] = []

        async def send(message):
            sent.append(message)

        _run(PrivacyBoundaryMiddleware(failing(more_body=more_body)), send=send)
        assert [m["type"] for m in sent].count("http.response.body") == bodies, more_body


def test_the_duration_bucket_does_not_tell_how_precise_the_birth_time_was():
    """A chart with an exact time takes about 10-30 ms, an approximate hour or a
    date only about 50 ms and more; finer buckets put the two on either side
    of a bound, so a 7-day journal line said whether the person knew their
    birth time.  Every ordinary chart duration now falls in one bucket."""
    buckets = {_event(duration_ms=ms)["duration_bucket"] for ms in (8.0, 13.0, 26.0, 50.0, 120.0, 900.0)}
    assert buckets == {"lt_1s"}


def test_completion_event_failures_do_not_escape_the_asgi_boundary(monkeypatch):
    class CompletionProbe(BaseException):
        pass

    def fail_builder(**_kwargs):
        raise CompletionProbe("completion-event-canary")

    monkeypatch.setattr(privacy_logging, "build_request_event", fail_builder)
    sent = []

    async def send(message):
        sent.append(message)

    _run(PrivacyBoundaryMiddleware(_no_content_app), send=send)
    assert sent[0]["status"] == 204


def test_capacity_rejection_stays_inside_headers_and_telemetry_boundary():
    async def exercise():
        release, all_entered = asyncio.Event(), asyncio.Event()
        entered = 0
        events, emitter = _recorder()

        async def held_app(_scope, _receive, send):
            nonlocal entered
            entered += 1
            if entered == 2:
                all_entered.set()
            await release.wait()
            await _no_content_app(_scope, _receive, send)

        totals_lines: list[dict] = []
        totals = privacy_logging.RefusalTotals(emit=totals_lines.append)
        boundary = PrivacyBoundaryMiddleware(
            RequestCapacityBoundary(held_app, max_concurrent=2), event_emitter=emitter, refusal_totals=totals,
        )

        async def call():
            messages = []

            async def send(message):
                messages.append(message)

            # A page is general traffic; `/api/health` is never charged to a pool.
            scope = {"type": "http", "method": "GET", "path": "/zh-TW/calculate", "headers": []}
            await boundary(scope, _empty_request, send)
            return messages

        accepted = [asyncio.create_task(call()) for _ in range(2)]
        await asyncio.wait_for(all_entered.wait(), timeout=2)
        rejected = await call()
        release.set()
        await asyncio.gather(*accepted)
        totals.flush()
        return rejected, events, totals_lines

    rejected, events, totals_lines = asyncio.run(exercise())
    start = rejected[0]
    assert start["status"] == 503
    headers = {name.decode().lower(): value.decode() for name, value in start["headers"]}
    assert "content-security-policy" in headers
    assert headers["x-content-type-options"] == "nosniff"
    assert headers["x-request-id"]
    # A busy refusal is not one event per request: a flood would write one line per refusal
    # (about 350 B each, thousands a second).  It joins its second's totals instead.
    assert [event for event in events if event["status_code"] == 503] == []
    (line,) = totals_lines
    assert tuple(line) == privacy_logging.REFUSAL_TOTALS_FIELDS
    assert line["event"] == "admission_refusals"
    assert line["totals"] == [{"route": "frontend_or_unmatched", "error_code": "request_capacity_exhausted", "count": 1}]


def test_busy_refusals_are_written_once_per_second_with_their_counts():
    clock = [1_700_000_000.2]
    lines: list[dict] = []
    totals = privacy_logging.RefusalTotals(emit=lines.append, clock=lambda: clock[0])
    for _ in range(500):
        totals.count("/api/chart", "compute_capacity_exhausted")
    totals.count("/api/places/search", "request_capacity_exhausted")
    totals.tick()
    assert lines == []                                   # the second is not over
    clock[0] += 1.0
    totals.tick()                                        # any later request closes it
    assert lines == [{
        "event": "admission_refusals", "second_utc": "2023-11-14T22:13:20",
        "totals": [
            {"route": "/api/chart", "error_code": "compute_capacity_exhausted", "count": 500},
            {"route": "/api/places/search", "error_code": "request_capacity_exhausted", "count": 1},
        ],
    }]
    totals.flush()
    assert len(lines) == 1, "a second without refusals writes nothing"
    totals.count("/api/chart", "compute_capacity_exhausted")
    totals.flush()                                       # the worker stopping writes the open second
    assert lines[-1]["totals"] == [{"route": "/api/chart", "error_code": "compute_capacity_exhausted", "count": 1}]
    with pytest.raises(ValueError):
        totals.count("/api/chart", "internal_server_error")


def test_boundary_reason_producer_and_privacy_consumer_are_closed():
    for reason in sorted(request_limits.BOUNDARY_REASON_CODES):
        scope = {"type": "http", "state": {}}
        request_limits._mark_boundary_reason(scope, reason)
        assert privacy_logging._boundary_reason(scope) == reason
        event = _event(
            request_id="a" * 32, status_code=503 if "capacity" in reason else 400,
            duration_ms=1, content_length="1",
            error_code=privacy_logging._boundary_reason(scope),
        )
        assert event["error_code"] == reason
        assert event["outcome"] == "rejected"

    assert privacy_logging._boundary_reason({
        "type": "http",
        "state": {request_limits.BOUNDARY_REASON_STATE_KEY: "attacker_text"},
    }) is None

    domain_scope = {
        "type": "http",
        "state": {privacy_logging.DOMAIN_ERROR_STATE_KEY: "full_ephemeris_required"},
    }
    # The event keeps the category, not the code that says the instant is outside the ephemeris.
    assert privacy_logging._domain_error_reason(domain_scope) == "domain_failed"
    domain_event = _event(
        request_id="b" * 32, status_code=503, duration_ms=1, content_length="1",
        error_code=privacy_logging._domain_error_reason(domain_scope),
    )
    assert domain_event["outcome"] == "error"

    # Single assignment: the first producer's reason survives a second marker.
    scope = {"type": "http", "state": {}}
    request_limits._mark_boundary_reason(scope, "request_body_too_large")
    with pytest.raises(RuntimeError, match="already assigned"):
        request_limits._mark_boundary_reason(scope, "compute_capacity_exhausted")
    assert privacy_logging._boundary_reason(scope) == "request_body_too_large"


def test_each_request_rejection_reaches_telemetry_under_its_own_code():
    """Through the real application, the wire code and the event code are the
    same closed value for every in-process rejection, and no two share one."""
    events, emitter = _recorder()
    application = create_app(AppSettings(expected_host="armillary.test"), event_emitter=emitter)
    json_type = (b"content-type", b"application/json")

    def headers(*extra, body=b"", host=b"armillary.test", content_type=json_type):
        base = [(b"host", host)]
        if content_type is not None:
            base.append(content_type)
        if not any(name == b"content-length" for name, _ in extra):
            base.append((b"content-length", str(len(body)).encode()))
        return base + list(extra)

    padding = (b"x-padding", b"a" * (MAX_HOSTED_HEADER_BYTES + 1))
    cases = {
        "undeclared_host": ("GET", "/api/health", headers(host=b"elsewhere.test", content_type=None), b""),
        "unknown_api_path": ("POST", "/api/not-a-route", headers(body=b"{}"), b"{}"),
        "unsupported_method": ("GET", "/api/chart", headers(content_type=None), b""),
        "unsupported_media_type": (
            "POST", "/api/chart", headers(body=b"{}", content_type=(b"content-type", b"text/plain")), b"{}",
        ),
        "conflicting_request_framing": (
            "POST", "/api/chart", headers((b"transfer-encoding", b"chunked"), body=b"{}"), b"{}",
        ),
        "invalid_content_length": ("POST", "/api/chart", headers((b"content-length", b"two")), b"{}"),
        "request_body_too_large": ("POST", "/api/chart", headers((b"content-length", b"999999999")), b"{}"),
        "empty_request_body": ("POST", "/api/chart", headers(body=b""), b""),
        "request_headers_too_large": ("POST", "/api/chart", headers(padding, body=b"{}"), b"{}"),
        "json_invalid": ("POST", "/api/chart", headers(body=b"{"), b"{"),
        "request_validation_failed": ("POST", "/api/chart", headers(body=b"{}"), b"{}"),
    }

    async def request(method, path, raw_headers, body):
        sent: list[dict] = []
        delivered = False

        async def receive():
            nonlocal delivered
            if delivered:
                return {"type": "http.disconnect"}
            delivered = True
            return {"type": "http.request", "body": body, "more_body": False}

        async def send(message):
            sent.append(message)

        await application(
            {
                "type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1",
                "method": method, "scheme": "http", "path": path,
                "raw_path": path.encode(), "query_string": b"", "root_path": "",
                "headers": raw_headers, "client": ("127.0.0.1", 50000),
                "server": ("armillary.test", 80), "state": {},
            },
            receive,
            send,
        )
        payload = b"".join(m.get("body", b"") for m in sent if m["type"] == "http.response.body")
        return json.loads(payload)["detail"]["code"]

    observed = {}
    for expected, (method, path, raw_headers, body) in cases.items():
        before = len(events)
        assert asyncio.run(request(method, path, raw_headers, body)) == expected
        assert len(events) == before + 1, expected
        observed[expected] = events[-1]["error_code"]

    assert observed == {code: code for code in cases}


def test_hostile_scope_header_iterator_is_reduced_without_escaping():
    class HeaderProbe(BaseException):
        pass

    class HostileHeaders:
        def __iter__(self):
            raise HeaderProbe("header-iterator-canary")

    captured_events, emitter = _recorder()
    middleware = PrivacyBoundaryMiddleware(_no_content_app, event_emitter=emitter)
    _run(middleware, {**HEALTH_SCOPE, "headers": HostileHeaders()})
    assert captured_events[-1]["request_size_bucket"] == "absent"


def test_process_control_base_exceptions_remain_propagating():
    class PrivacyProbe(BaseException):
        pass

    for error in (
        asyncio.CancelledError(), KeyboardInterrupt(), SystemExit(), GeneratorExit(),
        BaseExceptionGroup("cancelled task group", [asyncio.CancelledError()]),
    ):
        assert privacy_logging._is_process_control_exception(error), error
    for error in (PrivacyProbe(), BaseExceptionGroup("non-control task group", [PrivacyProbe()])):
        assert not privacy_logging._is_process_control_exception(error), error


@pytest.mark.parametrize(
    ("source", "control_error"),
    [
        ("app", asyncio.CancelledError("middleware-cancellation-canary")),
        ("app", BaseExceptionGroup("cancelled task group", [asyncio.CancelledError()])),
        ("event_emitter", asyncio.CancelledError("event-emitter-cancellation-canary")),
    ],
    ids=["app_cancelled", "app_cancelled_group", "event_emitter_cancelled"],
)
def test_process_control_exceptions_propagate_through_middleware(source, control_error):
    captured_events = []

    async def failing_app(_scope, _receive, _send):
        raise control_error

    def emitter(event):
        if source == "event_emitter":
            raise control_error
        captured_events.append(event)
        return True

    with pytest.raises(BaseException) as captured:
        _run(PrivacyBoundaryMiddleware(failing_app if source == "app" else _no_content_app, event_emitter=emitter))

    if isinstance(control_error, BaseExceptionGroup):
        assert privacy_logging._is_process_control_exception(captured.value)
        assert len(captured.value.exceptions) == 1
    else:
        # asyncio.run may re-raise a fresh CancelledError; what matters is that
        # cancellation stays process control and is neither swallowed nor a 500.
        assert isinstance(captured.value, asyncio.CancelledError)
    assert captured_events == []


def test_mixed_exception_group_propagates_only_process_control_subgroup():
    class PrivacyProbe(BaseException):
        pass

    sensitive_canary = "MIXED_BASE_EXCEPTION_PRIVACY_CANARY"
    mixed_error = BaseExceptionGroup("mixed task group", [asyncio.CancelledError(), PrivacyProbe(sensitive_canary)])

    async def app(_scope, _receive, _send):
        raise mixed_error

    with pytest.raises(BaseExceptionGroup) as captured:
        _run(PrivacyBoundaryMiddleware(app))

    assert privacy_logging._is_process_control_exception(captured.value)
    assert sensitive_canary not in repr(captured.value)
    assert all(not isinstance(nested, PrivacyProbe) for nested in captured.value.exceptions)


def test_emitter_refuses_unsafe_events_and_survives_a_failing_sink(capsys, monkeypatch):
    """The emitter is the last gate before the log: every field's closed domain,
    the exact field set, and a failing sink all end in `False`, never a leak."""
    event = _event()
    assert privacy_logging.emit_security_event(dict(event)) is True
    capsys.readouterr()

    hostile_route = {**event, "route": f"/api/chart?private={CANARY_TEXT}"}
    assert privacy_logging.emit_security_event(hostile_route) is False
    assert CANARY_TEXT not in capsys.readouterr().err
    # The universe is the declared field tuple, so a later field is covered too.
    for field in privacy_logging.ALLOWED_EVENT_FIELDS:
        assert privacy_logging.emit_security_event({**event, field: CANARY_TEXT}) is False, field
        assert CANARY_TEXT not in capsys.readouterr().err, field

    assert privacy_logging.emit_security_event({**event, "future_field": "apparently harmless"}) is False
    missing = {key: value for key, value in event.items() if key != "failure_class"}
    assert privacy_logging.emit_security_event(missing) is False

    def fail_sink(*_args, **_kwargs):
        raise OSError("simulated unavailable logging sink")

    monkeypatch.setattr(privacy_logging._SECURITY_LOGGER, "info", fail_sink)
    assert privacy_logging.emit_security_event(event) is False


def test_caller_supplied_request_id_is_ignored(monkeypatch):
    captured_events, emitter = _recorder()
    monkeypatch.setattr(app_main, "emit_security_event", emitter)

    with TestClient(app_main.app) as client:
        response = client.get("/api/health", headers={"X-Request-ID": CANARY_TEXT})

    assert response.status_code == 200
    assert response.headers["X-Request-ID"] != CANARY_TEXT
    assert response.headers["Content-Security-Policy"] == (
        "default-src 'self'; base-uri 'none'; object-src 'none'; frame-ancestors 'none'; "
        "script-src 'self'; style-src 'self'; connect-src 'self'; form-action 'self'; "
        "require-trusted-types-for 'script'; trusted-types 'none'"
    )
    for name, value in {
        "X-Content-Type-Options": "nosniff",
        "Referrer-Policy": "no-referrer",
        "Permissions-Policy": "camera=(), microphone=(), geolocation=()",
        "Cross-Origin-Opener-Policy": "same-origin",
        "Cross-Origin-Embedder-Policy": "require-corp",
        "Cross-Origin-Resource-Policy": "same-origin",
        "Cache-Control": "no-store",
    }.items():
        assert response.headers[name] == value, name
    assert captured_events[-1]["request_id"] == response.headers["X-Request-ID"]
    assert_events_hold_no(captured_events, [CANARY_TEXT, CANARY_LATITUDE, CANARY_LONGITUDE])


def test_public_cache_policy_separates_api_html_and_versioned_assets():
    """Only the exact content digest of the served bytes earns the one-year
    immutable entry; any other `?v=` (or other query) is not stored at all."""
    # Independent oracle for the `?v=` token: SHA-256 prefix of the served bytes.
    page_css, tokens_css = (
        hashlib.sha256((ROOT / "frontend/zh-TW" / name).read_bytes()).hexdigest()[:16]
        for name in ("style/home.css", "style/calculate.css")
    )
    immutable = "public, max-age=31536000, immutable"
    expected = {
        "/api/health": "no-store",
        "/zh-TW/features": "no-cache",
        f"/zh-TW/style/home.css?v={page_css}": immutable,
        "/zh-TW/favicon.svg": "public, max-age=300",
        f"/missing.css?v={page_css}": "no-store",
    }
    not_stored = (
        f"/zh-TW/style/home.css?preview={page_css}",
        "/zh-TW/style/home.css?v=",
        "/zh-TW/style/home.css?v=release-test",
        "/zh-TW/style/home.css?v=0.16.6",
        f"/zh-TW/style/home.css?v={tokens_css}",
        f"/zh-TW/style/home.css?v={page_css[:-1]}",
        f"/zh-TW/style/home.css?v={page_css.upper()}",
        f"/zh-TW/style/home.css?v={page_css}&v=release-test",
    )
    with TestClient(create_app(AppSettings())) as client:
        for url, cache_control in expected.items():
            assert client.get(url).headers["cache-control"] == cache_control, url
        for url in not_stored:
            response = client.get(url)
            assert response.status_code == 200, url
            assert response.headers["cache-control"] == "no-store", url
        exact = client.get(f"/zh-TW/style/home.css?v={page_css}")
        exact_head = client.head(f"/zh-TW/style/home.css?v={page_css}")
    assert exact.status_code == 200
    assert exact_head.headers["cache-control"] == immutable


@pytest.mark.parametrize(
    ("path", "status_code", "expected_cache_control"),
    [
        ("/zh-TW/favicon.svg", 200, "public, max-age=300"),
        ("/zh-TW/favicon.svg", 304, "public, max-age=300"),
        ("/zh-TW/favicon.svg", 400, "no-store"),
        ("/zh-TW/favicon.svg", 401, "no-store"),
        ("/zh-TW/features", 400, "no-store"),
        ("/zh-TW/style/home.css", 400, "no-store"),
    ],
)
def test_error_responses_on_static_paths_are_never_stored(path, status_code, expected_cache_control):
    async def inner(scope, receive, send):
        await send({"type": "http.response.start", "status": status_code, "headers": []})
        await send({"type": "http.response.body", "body": b"", "more_body": False})

    middleware = PrivacyBoundaryMiddleware(inner, cache_policy="public_split")
    sent: list[dict] = []

    async def send(message):
        sent.append(message)

    scope = {
        "type": "http",
        "method": "GET",
        "path": path,
        "query_string": b"",
        "headers": [],
    }
    asyncio.run(middleware(scope, _empty_request, send))
    headers = {k.lower(): v for k, v in sent[0]["headers"]}
    assert headers[b"cache-control"].decode("ascii") == expected_cache_control


def _all_modules_payload(precision: str) -> dict:
    """Every module on, with the widest option values the container gate uses."""
    payload = _payload()
    payload["birth_time_precision"] = precision
    if precision == "date_only":
        payload["datetime"].update(hour=0, minute=0, second=0)
    elif precision == "approximate_hour":
        payload["datetime"].update(minute=0, second=0)
    payload["options"] = _worst_options_payload()["options"]
    return payload


def _raise_unexpected(_request):
    raise RuntimeError(CANARY_TEXT)


def _convert(zone: str) -> dict:
    return {"datetime": {"year": 1974, "month": 9, "day": 30, "hour": 23, "minute": 30},
            "timezone": {"mode": "iana", "iana_name": zone}}


# The published privacy pages promise that a write during request handling fails
# a test, on every route and outcome class.  (method, path, body, compute
# override, expected status)
_WRITE_GUARD_CASES = {
    "chart_default": ("POST", "/api/chart", _payload, None, 200),
    **{
        f"chart_all_modules_{precision}": ("POST", "/api/chart", functools.partial(_all_modules_payload, precision),
                                           None, 200)
        for precision in ("exact", "approximate_hour", "date_only")
    },
    "chart_detailed_projection": ("POST", "/api/chart?projection=detailed", _payload, None, 200),
    "chart_validation_refusal": (
        "POST", "/api/chart", lambda: {**_payload(), "location": {"latitude": 999}}, None, 422,
    ),
    "chart_nonexistent_local_time_refusal": (
        "POST", "/api/chart",
        lambda: minimal_chart_payload(
            year=2021, month=3, day=14, hour=2, minute=30,
            latitude=CANARY_LATITUDE, longitude=CANARY_LONGITUDE,
            timezone={"mode": "iana", "iana_name": "America/New_York", "fold": 0},
        ),
        None, 422,
    ),
    "chart_malformed_body": ("POST", "/api/chart", b"{not json", None, 400),
    "chart_unexpected_error": ("POST", "/api/chart", _payload, _raise_unexpected, 500),
    "place_search": ("POST", "/api/places/search", {"query": "Tainan"}, None, 200),
    "place_search_refusal": ("POST", "/api/places/search", {"query": CANARY_TEXT * 10}, None, 422),
    "time_convert": ("POST", "/api/time/convert", _convert("Asia/Taipei"), None, 200),
    "time_convert_refusal": ("POST", "/api/time/convert", _convert("Europe/London"), None, 422),
    "health": ("GET", "/api/health", None, None, 200),
    "static_page": ("GET", "/zh-TW/calculate", None, None, 200),
    "static_asset": ("GET", "/zh-TW/calculate.js", None, None, 200),
    "not_found_page": ("GET", "/zh-TW/no-such-page", None, None, 404),
}


@pytest.mark.parametrize("case", sorted(_WRITE_GUARD_CASES))
def test_request_handling_does_not_use_python_file_write_apis(monkeypatch, case):
    method, path, body, compute_override, expected_status = _WRITE_GUARD_CASES[case]
    if callable(body):
        body = body()
    if compute_override is not None:
        monkeypatch.setattr(app_main, "_compute_chart_locked", compute_override)

    observed_writes: list[str] = []
    original_os_open = os.open
    original_sqlite_connect = sqlite3.connect

    def guarded_stream_open(original):
        def open_without_writes(file, mode="r", *args, **kwargs):
            if any(flag in str(mode) for flag in ("w", "a", "x", "+")):
                observed_writes.append(str(file))
                raise AssertionError(f"request attempted file persistence: {file}")
            return original(file, mode, *args, **kwargs)

        return open_without_writes

    def guarded_os_open(path, flags, *args, **kwargs):
        if flags & (os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC | os.O_APPEND):
            observed_writes.append(str(path))
            raise AssertionError(f"request attempted os.open persistence: {path}")
        return original_os_open(path, flags, *args, **kwargs)

    def guarded_sqlite_connect(database, *args, **kwargs):
        # SQLite opens files below os.open; the bundled place catalog is the
        # only database and must be opened read-only and immutable.
        target = str(database)
        if not (kwargs.get("uri") is True and "mode=ro" in target and "immutable=1" in target):
            observed_writes.append(target)
            raise AssertionError(f"request opened a writable database: {target}")
        return original_sqlite_connect(database, *args, **kwargs)

    application = app_main.create_app(AppSettings())
    with TestClient(application, raise_server_exceptions=False) as client:
        # Guards go in after startup so they cover request handling only.
        monkeypatch.setattr(builtins, "open", guarded_stream_open(builtins.open))
        monkeypatch.setattr(io, "open", guarded_stream_open(io.open))
        monkeypatch.setattr(os, "open", guarded_os_open)
        monkeypatch.setattr(sqlite3, "connect", guarded_sqlite_connect)
        if isinstance(body, bytes):
            response = client.request(method, path, content=body, headers={"Content-Type": "application/json"})
        else:
            response = client.request(method, path, **({} if body is None else {"json": body}))

    assert observed_writes == [], case
    # Each case reached the outcome it names, so the guard watched that path.
    assert response.status_code == expected_status, (case, response.status_code)


def test_backend_has_no_third_party_telemetry_or_persistence_dependency():
    completed = subprocess.run(
        [sys.executable, "-m", "scripts.verification.verify_privacy_dependencies", "--check"],
        cwd=ROOT, check=False, capture_output=True, text=True, timeout=20,
    )

    assert completed.returncode == 0, completed.stdout + completed.stderr
    assert "PRIVACY DEPENDENCY CHECK PASSED" in completed.stdout


@pytest.mark.parametrize(
    ("error_type", "code"),
    [(RuntimeError, "internal_server_error"), (swe.Error, "swiss_ephemeris_error")],
    ids=["unexpected_exception", "swisseph_error"],
)
def test_chart_failure_returns_closed_refusal_and_logs_no_exception_text(monkeypatch, error_type, code):
    captured_events, emitter = _recorder()

    def fail_with_sensitive_exception(_request):
        raise error_type(f"{CANARY_TEXT}:{CANARY_LATITUDE}:{CANARY_LONGITUDE}")

    monkeypatch.setattr(app_main, "_compute_chart_locked", fail_with_sensitive_exception)
    monkeypatch.setattr(app_main, "emit_security_event", emitter)

    with TestClient(app_main.app, raise_server_exceptions=False) as client:
        response = client.post("/api/chart", json=_payload())

    assert response.status_code == 500
    assert response.json() == {"detail": {"code": code, "message": REFUSALS[code].message}}
    if code == "internal_server_error":
        assert REFUSALS[code].message == "伺服器無法完成本次計算。請重新嘗試；若持續發生，請回報 request ID。"
    for canary in (CANARY_TEXT, str(CANARY_LATITUDE), str(CANARY_LONGITUDE)):
        assert canary not in response.text
    # The user is told which failure it was; the event keeps its category.
    assert captured_events[-1]["error_code"] == privacy_logging.telemetry_error_code(code)
    assert_events_hold_no(captured_events, [CANARY_TEXT, CANARY_LATITUDE, CANARY_LONGITUDE])


def test_real_uvicorn_unexpected_errors_emit_no_traceback_or_canary():
    """One real server: a chart failure, a non-control BaseException, and
    failures after the response started (stream, background task)."""
    base_canary = "PRIVACY_BASE_EXCEPTION_CANARY_6C_734991"
    stream_canary = "PRIVACY_STREAM_CANARY_6C_734991"
    background_canary = "PRIVACY_BACKGROUND_CANARY_6C_734991"
    with _real_uvicorn_probe(
        "unexpected-error",
        "from fastapi.responses import PlainTextResponse, StreamingResponse",
        "from starlette.background import BackgroundTask",
        "from starlette.routing import Route",
        "from app import main",
        "def fail(_request):",
        f"    raise RuntimeError({CANARY_TEXT!r})",
        "main._compute_chart_locked = fail",
        "class PrivacyProbe(BaseException): pass",
        "async def base_fail(_request):",
        f"    raise PrivacyProbe({base_canary!r})",
        "async def broken_stream():",
        "    yield b'ok'",
        f"    raise RuntimeError({stream_canary!r})",
        "async def stream_route(_request): return StreamingResponse(broken_stream())",
        "def broken_background():",
        f"    raise RuntimeError({background_canary!r})",
        "async def background_route(_request):",
        "    return PlainTextResponse(b'ok', background=BackgroundTask(broken_background))",
        "main.app.router.routes.insert(0, Route('/__privacy_base_exception', base_fail))",
        "main.app.router.routes.insert(0, Route('/__privacy_stream', stream_route))",
        "main.app.router.routes.insert(0, Route('/__privacy_background', background_route))",
    ) as probe:
        status, body = _request(probe.base_url + "/api/chart", json.dumps(_payload()).encode())
        assert status == 500
        assert json.loads(body)["detail"]["code"] == "internal_server_error"
        status, body = _request(probe.base_url + "/__privacy_base_exception")
        assert status == 500
        assert json.loads(body)["detail"]["code"] == "internal_server_error"
        assert _request(probe.base_url + "/__privacy_stream") == (200, b"ok")
        assert _request(probe.base_url + "/__privacy_background") == (200, b"ok")
    output = probe.output
    for canary in (CANARY_TEXT, base_canary, stream_canary, background_canary):
        assert canary not in output
    assert "Traceback (most recent call last)" not in output
    # An unexpected failure may carry its exception class name from a closed
    # allowlist and nothing else; an undeclared class becomes `unclassified`.
    assert '"failure_class":"RuntimeError"' in output
    assert '"failure_class":"unclassified"' in output
    assert "PrivacyProbe" not in output
    assert "RuntimeError" not in output.replace('"failure_class":"RuntimeError"', "")

    marker = "PRIVACY_EVENT "
    records = [json.loads(line.split(marker, 1)[1]) for line in output.splitlines() if marker in line]
    unmatched_failures = [
        record for record in records
        if record["route"] == "frontend_or_unmatched" and record["error_code"] == "internal_server_error"
    ]
    # Base exception (500) plus the two post-start failures (status already 200).
    assert sorted(record["status_code"] for record in unmatched_failures) == [200, 200, 500]
    assert all(record["outcome"] == "error" for record in unmatched_failures)
    # The stream and background failures are RuntimeErrors too, so the chart
    # path's own classification is read from its own record.
    chart_failures = [
        record for record in records
        if record["route"] == "/api/chart" and record["error_code"] == "internal_server_error"
    ]
    assert [record["failure_class"] for record in chart_failures] == ["RuntimeError"]


def test_real_uvicorn_event_emitter_failure_is_isolated():
    emitter_canary = "PRIVACY_EMITTER_FAILURE_CANARY_6C_734991"
    with _real_uvicorn_probe(
        "emitter-failure",
        "from app import main",
        "def fail_emitter(_event):",
        f"    raise OSError({emitter_canary!r})",
        "main.emit_security_event = fail_emitter",
    ) as probe:
        status, body = _request(probe.base_url + "/api/health")
        assert status == 200
        assert json.loads(body)["status"] == "ok"
    output = probe.output
    assert emitter_canary not in output
    assert "Traceback (most recent call last)" not in output
    assert "OSError" not in output


@pytest.mark.parametrize("launch", ("cli_without_flag", "run_with_access_log_true"))
def test_real_uvicorn_started_without_access_log_flag_logs_no_url(launch):
    """The app itself turns the access log off; a launch that forgets
    `--no-access-log` (or passes access_log=True) still writes no URL."""
    query_canary = "PRIVACY_ACCESS_LOG_CANARY_6C_734991"
    if launch == "cli_without_flag":
        command = [sys.executable, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--http", "h11"]
    else:
        command = [sys.executable, "-c", "\n".join((
            "import sys, uvicorn",
            "from app import main",
            "uvicorn.run(main.app, host='127.0.0.1', port=int(sys.argv[2]),"
            " access_log=True, http='h11')",
        ))]
    with _real_uvicorn_probe(f"access-log-{launch}", command=command) as probe:
        assert _request(probe.base_url + f"/zh-TW/calculate?birth={query_canary}")[0] == 200
        status, _body = _request(probe.base_url + f"/api/chart?dob={query_canary}", json.dumps(_payload()).encode())
        assert status == 422
    output = probe.output
    assert query_canary not in output
    assert "/zh-TW/calculate" not in output
    assert '"GET /api/health' not in output


def test_fault_handler_dump_names_frames_but_carries_no_values():
    """The image sets PYTHONFAULTHANDLER=1, so a fatal signal writes every
    thread's stack to stderr, which the host journal keeps.  The dump names
    files, lines and functions; an argument or local holding birth data does
    not appear.  `dump_traceback` is the writer the fatal handler uses,
    without crashing the test process into the host's crash reporter."""
    script = "\n".join((
        "import faulthandler, sys",
        "def chart_frame(latitude, place):",
        f"    held = {CANARY_TEXT!r} + place",
        "    faulthandler.dump_traceback(file=sys.stderr, all_threads=True)",
        f"chart_frame({CANARY_LATITUDE!r}, {str(CANARY_LONGITUDE)!r})",
    ))
    completed = subprocess.run(
        [sys.executable, "-c", script],
        env={**os.environ, "PYTHONFAULTHANDLER": "1"},
        capture_output=True, text=True, timeout=30, check=True,
    )
    output = completed.stdout + completed.stderr
    assert "chart_frame" in output and "line 4" in output
    for canary in (CANARY_TEXT, str(CANARY_LATITUDE), str(CANARY_LONGITUDE)):
        assert canary not in output


def test_real_uvicorn_solar_return_place_reaches_no_log_on_any_path(monkeypatch):
    """Privacy 1.2.0: the solar return's other place 「不保存、不寫進日誌」.

    One real server, the annual route on: a computed answer (the place is
    echoed in the response's calculation trace, as the policy says), a 422
    on the place itself, a 500 raised from inside the solar return chart with
    the place in the exception text, and a query string naming the place.
    The server's whole output holds none of it."""
    monkeypatch.setenv("ARMILLARY_ENABLE_ANNUAL_ROUTE", "1")
    label = "PRIVACY_SR_PLACE_CANARY_6C_734991"
    latitude, longitude, failing_latitude = 47.123456, 8.654321, 47.111111

    def payload(lat: float) -> bytes:
        body = minimal_chart_payload(year=1987, minute=41)
        body["annual"] = {
            "target_kind": "completed_years", "target_value": 3, "include_solar_return_chart": True,
            "solar_return_location": {"latitude": lat, "longitude": longitude, "place_label": label},
        }
        return json.dumps(body).encode()

    with _real_uvicorn_probe(
        "solar-return-place",
        "from app import main",
        "from app import annual_pipeline",
        "computed = annual_pipeline.compute_chart_response",
        "def fail_at_canary(request, **kwargs):",
        f"    if request.location.latitude == {failing_latitude}:",
        "        raise RuntimeError(f'solar return at {request.location!r}')",
        "    return computed(request, **kwargs)",
        "annual_pipeline.compute_chart_response = fail_at_canary",
    ) as probe:
        status, body = _request(probe.base_url + "/api/chart/annual", payload(latitude))
        assert status == 200
        answer = json.loads(body)["solar_return_chart"]
        assert answer["status"] == "computed"
        assert answer["location"]["source"] == "solar_return_location"
        assert answer["location"]["place_label"] == label
        status, body = _request(probe.base_url + "/api/chart/annual", payload(91.123456))
        assert status == 422 and label.encode() not in body and b"91.12" not in body
        status, body = _request(probe.base_url + "/api/chart/annual", payload(failing_latitude))
        assert status == 500 and json.loads(body)["detail"]["code"] == "internal_server_error"
        assert label.encode() not in body and b"47.11" not in body
        status, _body = _request(probe.base_url + f"/api/chart/annual?sr={label}", payload(latitude))
        assert status == 422
    output = probe.output
    assert '"route":"/api/chart/annual"' in output
    for canary in (label, "47.12", "8.65", "91.12", "47.11", "Traceback"):
        assert canary not in output, canary


def test_the_server_error_log_drops_records_below_warning_whatever_the_launch_flags():
    """With --log-level trace uvicorn's error logger writes the client address
    and the full request line below WARNING.  The app keeps only WARNING and
    above there, so the silence does not depend on how the server was started."""
    import logging

    from app.main import create_app

    create_app()
    server_log = logging.getLogger("uvicorn.error")
    server_log.setLevel(1)
    seen: list[logging.LogRecord] = []

    class Capture(logging.Handler):
        def emit(self, record):
            seen.append(record)

    handler = Capture(level=1)
    server_log.addHandler(handler)
    try:
        server_log.log(5, "%s - HTTP connection made", "203.0.113.7:51000")
        server_log.info('%s - "GET /api/places/search?q=canary HTTP/1.1"', "203.0.113.7:51000")
        server_log.warning("Invalid HTTP request received.")
        asgi_log = logging.getLogger("uvicorn.asgi")
        asgi_log.setLevel(1)
        asgi_log.addHandler(handler)
        asgi_log.log(5, "%s - ASGI [1] Started scope=%s", "203.0.113.7:51000", {"query_string": b"lat=24.9"})
    finally:
        server_log.removeHandler(handler)
        logging.getLogger("uvicorn.asgi").removeHandler(handler)
    assert [record.levelno for record in seen] == [logging.WARNING]


def test_a_static_file_request_emits_no_event_unless_the_server_failed():
    """After launch, requests for pages and assets are not logged.  An
    API path, matched or not, still emits its event, and so does a server
    failure on any path (the one thing an operator must see)."""
    from fastapi.testclient import TestClient

    from app.main import create_app
    from app.settings import AppSettings

    events: list[dict] = []
    application = create_app(AppSettings(), event_emitter=events.append)
    with TestClient(application, raise_server_exceptions=False) as client:
        client.get("/zh-TW/")
        client.get("/zh-TW/style/page.css")
        client.get("/zh-TW/no-such-page")
        client.get("/api/health")
        client.get("/api/chartography")
    assert [event["route"] for event in events] == ["/api/health", "frontend_or_unmatched"]


def test_the_application_never_receives_a_client_address_or_identity_header():
    """The edge strips the forwarding headers it knows by name, a denylist; a
    proxy on the client's side can add others (X-Client-IP, True-Client-IP,
    CF-Connecting-IP).  The innermost layer passes the routes only the request
    headers they read, so no address or identity header reaches them; the
    real application wires it in innermost."""
    seen: list[set[bytes]] = []

    async def inner(scope, receive, send):
        seen.append({name for name, _value in scope["headers"]})
        await _no_content_app(scope, receive, send)

    from app.privacy_logging import ApplicationHeaderAllowlist

    boundary = ApplicationHeaderAllowlist(inner)
    sent = [(name.encode(), b"203.0.113.7") for name in (
        "x-client-ip", "true-client-ip", "cf-connecting-ip", "x-forwarded-for", "x-real-ip", "forwarded",
        "x-cluster-client-ip", "fastly-client-ip", "client-ip", "via")]
    sent += [(b"cookie", b"a=b"), (b"user-agent", b"probe"), (b"referer", b"https://example.test/?lat=1"),
             (b"host", b"armillary.test"), (b"content-type", b"application/json"), (b"accept-encoding", b"gzip"),
             (b"range", b"bytes=0-1"), (b"if-none-match", b'"x"')]

    async def run():
        async def send(_message):
            return None
        scope = {"type": "http", "method": "GET", "path": "/api/health", "headers": sent}
        await boundary(scope, _empty_request, send)

    asyncio.run(run())
    assert seen == [{b"host", b"content-type", b"accept-encoding", b"range", b"if-none-match"}]


def test_the_real_application_stacks_every_boundary_in_one_order():
    """Outermost first: privacy contains every failure below it; the host,
    header and body boundary refuses before admission charges a pool; the
    method boundary answers before a route; compression and the header
    allowlist sit next to the routes.  Moving any one fails this."""

    from app.main import create_app
    from app.privacy_logging import ApplicationHeaderAllowlist, PrivacyBoundaryMiddleware
    from app.request_limits import ApiMethodBoundary, ChartRequestBoundary, RequestCapacityBoundary
    from app.runtime_static import ChartResultCompression

    assert [entry.cls for entry in create_app().user_middleware] == [
        PrivacyBoundaryMiddleware,
        ChartRequestBoundary,
        RequestCapacityBoundary,
        ApiMethodBoundary,
        ChartResultCompression,
        ApplicationHeaderAllowlist,
    ]


def test_the_real_application_puts_the_header_allowlist_innermost():
    from app.main import create_app
    from app.privacy_logging import ApplicationHeaderAllowlist, PrivacyBoundaryMiddleware

    stack = [entry.cls for entry in create_app().user_middleware]
    assert stack[0] is PrivacyBoundaryMiddleware and stack[-1] is ApplicationHeaderAllowlist

def test_real_server_error_records_reduce_private_messages_and_tracebacks():
    marker = "PRIVATE_SERVER_ERROR_PROBE_783195"
    with _real_uvicorn_probe(
        "server-log-reduction",
        "from app import main",
        "import logging",
        "from starlette.responses import PlainTextResponse",
        "from starlette.routing import Route",
        "async def log_failure(_request):",
        "    try:",
        f"        raise RuntimeError({marker!r})",
        "    except RuntimeError:",
        f"        logging.getLogger('uvicorn.error').exception('server failure %s', {marker!r})",
        "    return PlainTextResponse('ok')",
        "main.app.router.routes.insert(0, Route('/__log_failure', log_failure))",
    ) as probe:
        assert _request(probe.base_url + "/__log_failure") == (200, b"ok")
    assert marker not in probe.output
    assert "Traceback (most recent call last)" not in probe.output


def test_a_real_chart_and_place_search_export_nothing_even_with_otel_configured(monkeypatch):
    """FastAPI carries the OpenTelemetry API; with no SDK installed, operator-style
    OTEL_* settings must still leave no-op providers and no outbound connection."""
    import socket
    import sys

    from opentelemetry import metrics, trace

    from tests.backend import minimal_chart_payload

    connections = []
    monkeypatch.setattr(socket.socket, "connect", lambda _self, address: connections.append(address))
    monkeypatch.setattr(socket, "getaddrinfo", lambda *args, **_kw: connections.append(args) or [])
    monkeypatch.setenv("OTEL_EXPORTER_OTLP_ENDPOINT", "http://203.0.113.9:4318")
    monkeypatch.setenv("OTEL_TRACES_EXPORTER", "otlp")
    monkeypatch.setenv("OTEL_METRICS_EXPORTER", "otlp")
    with TestClient(create_app()) as client:
        chart = client.post("/api/chart", json=minimal_chart_payload(year=1990, month=6, day=15, hour=14, minute=30))
        places = client.post("/api/places/search", json={"query": "Taipei"})
    assert (chart.status_code, places.status_code) == (200, 200)
    assert connections == []
    assert type(trace.get_tracer_provider()).__name__ == "ProxyTracerProvider"
    assert type(metrics.get_meter_provider()).__name__ == "_ProxyMeterProvider"
    assert not [name for name in sys.modules
                if name.startswith(("opentelemetry.sdk", "opentelemetry.exporter", "opentelemetry.instrumentation"))]
