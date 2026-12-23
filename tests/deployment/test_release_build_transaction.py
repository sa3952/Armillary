"""The image build binds one exact revision to the image it produces.
Published with the source, so it uses no shared test fixture."""

from __future__ import annotations

import json

import pytest

from scripts.verification import build_release_image as module


def test_a_release_build_requires_a_publication_receipt_and_a_clean_checkout(tmp_path):
    assert module.publication_status_for_build(
        purpose="diagnostic", publication_receipt=None, revision="a" * 40) == "provisional_unpublished"
    with pytest.raises(module.BuildTransactionFailure, match="publication receipt"):
        module.publication_status_for_build(purpose="release-candidate", publication_receipt=None,
                                            revision="a" * 40)
    provisional = tmp_path / "SOURCE_EXPORT.json"
    provisional.write_text(json.dumps({"schema_version": 1, "private_source_revision": "a" * 40,
                                       "status": "public_revision_intentionally_out_of_band"}))
    with pytest.raises(module.BuildTransactionFailure, match="key set"):
        module.publication_status_for_build(purpose="release-candidate", publication_receipt=provisional,
                                            revision="a" * 40)
    for purpose, requested, required in (("diagnostic", False, False), ("diagnostic", True, True),
                                         ("release-candidate", False, True)):
        assert module.clean_checkout_required(purpose=purpose, requested=requested) is required


def test_platform_contract_accepts_only_the_production_vocabulary():
    assert module.platform_contract("linux/amd64") == ("linux", "amd64")
    assert module.platform_contract("linux/arm64/v8") == ("linux", "arm64")
    assert module.platform_args(None) == []
    for platform in ("linux/riscv64", "darwin/arm64", "amd64"):
        with pytest.raises(ValueError):
            module.platform_contract(platform)


def _fake_build(monkeypatch, module, *, revision: str, labels: dict, architecture="amd64"):
    commands = []

    def run(command, **kwargs):
        commands.append((command, kwargs.get("cwd")))
        stdout = ""
        if command[:2] == ["git", "show"]:
            stdout = "1761700000\n"
            run.environments.append(None)
        elif command[:3] == ["docker", "buildx", "build"]:
            run.environments.append(kwargs.get("env"))
        if command[:2] == ["git", "rev-parse"]:
            stdout = revision if command[2] == "HEAD" else "d" * 40
        elif command[:3] == ["docker", "image", "inspect"]:
            stdout = json.dumps([{
                "Id": "sha256:" + "b" * 64, "Os": "linux", "Architecture": architecture,
                "Config": {"Labels": labels},
            }])
        return type("Completed", (), {"stdout": stdout, "stderr": "", "returncode": 0})()

    run.environments = []
    monkeypatch.setattr(module, "_run", run)
    monkeypatch.setattr(
        module, "materialize_git_snapshot",
        lambda _root, _revision, destination: destination.mkdir(parents=True) or destination,
    )
    monkeypatch.setattr(module, "verify_context", lambda _root: {})
    monkeypatch.setattr(module, "prepare_wheelhouse", lambda _context, _platform: {"a.whl": "e" * 64})
    return commands


def test_a_build_is_bound_to_its_revision_snapshot_and_image(tmp_path, monkeypatch):
    revision = "a" * 40
    commands = _fake_build(monkeypatch, module, revision=revision, labels={
        "org.opencontainers.image.revision": revision,
        "org.projectarmillary.publication.status": "provisional_unpublished",
    })
    receipt = module.build_image(
        source_root=tmp_path / "source", image="fixture:latest", platform="linux/amd64",
        purpose="diagnostic", publication_receipt=None, evidence_dir=tmp_path / "evidence",
        require_clean=False,
    )
    assert receipt["source_revision"] == revision
    assert receipt["context_git_tree"] == "d" * 40
    assert receipt["image_id"] == "sha256:" + "b" * 64
    assert receipt["builder_isolation"] == "diagnostic_default_builder"
    [(build, context)] = [(c, cwd) for c, cwd in commands if c[:3] == ["docker", "buildx", "build"]]
    # The build runs in the Git snapshot, never in the working tree.
    assert context.name == "context" and context != tmp_path / "source"
    assert f"VCS_REF={revision}" in build
    saved = json.loads((tmp_path / "evidence" / "build-transaction.json").read_text(encoding="utf-8"))
    assert saved == receipt
    # Beside it, the unsigned build provenance of exactly this image and revision.
    provenance = json.loads((tmp_path / "evidence" / "provenance.intoto.json").read_text(encoding="utf-8"))
    assert provenance["subject"] == [{"name": "fixture:latest", "digest": {"sha256": "b" * 64}}]
    source = provenance["predicate"]["buildDefinition"]["externalParameters"]["source"]
    assert source["digest"] == {"gitCommit": revision}


@pytest.mark.parametrize(
    ("labels", "architecture"),
    [
        ({"org.opencontainers.image.revision": "c" * 40,
          "org.projectarmillary.publication.status": "provisional_unpublished"}, "amd64"),
        ({"org.opencontainers.image.revision": "a" * 40,
          "org.projectarmillary.publication.status": "published_anonymously_reachable"}, "amd64"),
        ({"org.opencontainers.image.revision": "a" * 40,
          "org.projectarmillary.publication.status": "provisional_unpublished"}, "arm64"),
    ],
)
def test_an_image_that_is_not_this_builds_is_refused(tmp_path, monkeypatch, labels, architecture):
    _fake_build(monkeypatch, module, revision="a" * 40, labels=labels, architecture=architecture)
    with pytest.raises(module.BuildTransactionFailure, match="not this build's"):
        module.build_image(
            source_root=tmp_path / "source", image="fixture:latest", platform="linux/amd64",
            purpose="diagnostic", publication_receipt=None, evidence_dir=tmp_path / "evidence",
            require_clean=False,
        )
    assert not (tmp_path / "evidence").exists()


def test_a_release_candidate_uses_an_ephemeral_pinned_builder_without_cache(tmp_path, monkeypatch):
    revision = "a" * 40
    commands = _fake_build(monkeypatch, module, revision=revision, labels={
        "org.opencontainers.image.revision": revision,
        "org.projectarmillary.publication.status": "published_anonymously_reachable",
    })
    monkeypatch.setattr(
        module, "publication_status_for_build",
        lambda **_kwargs: "published_anonymously_reachable",
    )
    receipt = module.build_image(
        source_root=tmp_path / "source", image="fixture:latest", platform="linux/amd64",
        purpose="release-candidate", publication_receipt=tmp_path / "receipt.json",
        evidence_dir=tmp_path / "evidence",
    )
    names = [command for command, _ in commands]
    create = next(c for c in names if c[:3] == ["docker", "buildx", "create"])
    build = next(c for c in names if c[:3] == ["docker", "buildx", "build"])
    assert f"image={module.BUILDKIT_IMAGE}" in create
    # An isolated builder container, not the daemon's shared default builder.
    assert create[create.index("--driver") + 1] == "docker-container"
    assert "--no-cache" in build and build[build.index("--builder") + 1] == create[4]
    assert any(c[:3] == ["docker", "buildx", "rm"] for c in names)
    assert receipt["builder_isolation"] == "ephemeral_docker_container_builder_no_cache"


# --- the offline wheelhouse -----------------------------------------------------------

def _sha256(data: bytes) -> str:
    import hashlib

    return hashlib.sha256(data).hexdigest()


WHEELS = {
    "alpha-1.0-py3-none-any.whl": b"alpha wheel",
    "setuptools-84.0.0-py3-none-any.whl": b"setuptools wheel",
    "wheel-0.48.0-py3-none-any.whl": b"wheel wheel",
}


def _wheelhouse_context(tmp_path):
    """A build context with the real Dockerfile and two small locks."""
    from pathlib import Path

    root = Path(__file__).resolve().parents[2]
    context = tmp_path / "context"
    (context / "deploy").mkdir(parents=True)
    (context / "deploy/Dockerfile").write_text((root / "deploy/Dockerfile").read_text(encoding="utf-8"),
                                               encoding="utf-8")
    (context / "deploy/requirements.lock").write_text(
        f"alpha==1.0 \\\n    --hash=sha256:{_sha256(WHEELS['alpha-1.0-py3-none-any.whl'])}\n"
        f"pyswisseph==2.10.3.2 \\\n    --hash=sha256:{'5' * 64}\n", encoding="utf-8")
    (context / "deploy/build-requirements.lock").write_text(
        f"other==1.0 \\\n    --hash=sha256:{'6' * 64}\n"
        f"wheel==0.48.0 \\\n    --hash=sha256:{_sha256(WHEELS['wheel-0.48.0-py3-none-any.whl'])}\n"
        f"setuptools==84.0.0 \\\n    --hash=sha256:{_sha256(WHEELS['setuptools-84.0.0-py3-none-any.whl'])}\n",
        encoding="utf-8")
    return context


def _fake_download(monkeypatch, wheels: dict):
    downloads = []

    def run(command, **_kwargs):
        downloads.append(command)
        destination = command[command.index("--dest") + 1]
        from pathlib import Path

        for name, data in wheels.items():
            (Path(destination) / name).write_bytes(data)
        return type("Completed", (), {"stdout": "", "stderr": "", "returncode": 0})()

    monkeypatch.setattr(module, "_run", run)
    return downloads


def test_the_wheelhouse_holds_one_hash_checked_wheel_per_locked_binary_and_the_build_backend(
        tmp_path, monkeypatch):
    """pip in the image installs only from this directory (`--no-index`); it is
    downloaded on the host for the image's platform, Python and glibc, never
    pyswisseph (built from its vendored sdist) and nothing else of the build lock."""
    context = _wheelhouse_context(tmp_path)
    downloads = _fake_download(monkeypatch, WHEELS)
    wheelhouse = module.prepare_wheelhouse(context, "linux/amd64")
    assert wheelhouse == {name: _sha256(data) for name, data in WHEELS.items()}
    [download] = downloads
    assert download[download.index("--dest") + 1] == str(context / module.WHEELHOUSE)
    for flag in ("--require-hashes", "--no-deps", "--only-binary=:all:"):
        assert flag in download
    platforms = [download[index + 1] for index, word in enumerate(download) if word == "--platform"]
    assert platforms == [f"manylinux_2_{minor}_x86_64" for minor in range(41, 4, -1)]
    assert download[download.index("--python-version") + 1] == "3.15"
    assert download[download.index("--abi") + 1] == "cp315"
    requested = (context / module.WHEELHOUSE).parent
    assert not any(path.suffix == ".lock" for path in requested.iterdir())


def test_a_wheelhouse_wheel_outside_the_lock_or_a_missing_one_fails_the_build(tmp_path, monkeypatch):
    context = _wheelhouse_context(tmp_path)
    _fake_download(monkeypatch, {**WHEELS, "alpha-1.0-py3-none-any.whl": b"substituted"})
    import pytest as _pytest

    with _pytest.raises(module.BuildTransactionFailure, match="not authorized"):
        module.prepare_wheelhouse(context, "linux/amd64")
    context = _wheelhouse_context(tmp_path / "second")
    _fake_download(monkeypatch, {name: data for name, data in WHEELS.items() if not name.startswith("wheel-")})
    with _pytest.raises(module.BuildTransactionFailure, match="one wheel per"):
        module.prepare_wheelhouse(context, "linux/amd64")


def test_the_build_prepares_the_wheelhouse_in_the_snapshot_before_the_context_check(tmp_path, monkeypatch):
    revision = "a" * 40
    commands = _fake_build(monkeypatch, module, revision=revision, labels={
        "org.opencontainers.image.revision": revision,
        "org.projectarmillary.publication.status": "provisional_unpublished",
    })
    order = []
    monkeypatch.setattr(module, "prepare_wheelhouse",
                        lambda context, platform: order.append(("wheelhouse", context.name, platform))
                        or {"a.whl": "e" * 64})
    monkeypatch.setattr(module, "verify_context", lambda root: order.append(("context", root.name)) or {})
    receipt = module.build_image(
        source_root=tmp_path / "source", image="fixture:latest", platform="linux/amd64",
        purpose="diagnostic", publication_receipt=None, evidence_dir=tmp_path / "evidence",
        require_clean=False,
    )
    assert order == [("wheelhouse", "context", "linux/amd64"), ("context", "context")]
    assert receipt["wheelhouse_sha256"] == {"a.whl": "e" * 64}
    assert any(command[:3] == ["docker", "buildx", "build"] for command, _ in commands)


def test_every_pip_in_the_image_build_is_offline():
    """The builder's pip reads the wheelhouse only (`--no-index`), and the RUN
    that calls it has no network at all, so a missing wheel fails the build
    rather than reaching PyPI."""
    from pathlib import Path
    import shlex

    from scripts.verification.verify_docker_context import dockerfile_logical_lines

    root = Path(__file__).resolve().parents[2]
    lines = dockerfile_logical_lines((root / "deploy/Dockerfile").read_text(encoding="utf-8"))
    fetching = 0
    for line in (line for line in lines if line.startswith("RUN ")):
        words = shlex.split(line)
        flags = []
        for word in words[1:]:
            if not word.startswith("--"):
                break
            flags.append(word)
        for index, word in enumerate(words[:-1]):
            if word == "pip" and words[index + 1] in ("install", "wheel", "download"):
                fetching += 1
                command = words[index:words.index("&&", index) if "&&" in words[index:] else None]
                assert "--no-index" in command, command
                assert "--network=none" in flags, line[:120]
    assert fetching >= 3
    assert ("COPY", module.WHEELHOUSE) in {(line.split()[0], line.split()[1].rstrip("/")) for line in lines
                                           if line.startswith("COPY ")}


def test_the_image_timestamps_come_from_the_revisions_commit_time(tmp_path, monkeypatch):
    revision = "a" * 40
    commands = _fake_build(monkeypatch, module, revision=revision, labels={
        "org.opencontainers.image.revision": revision,
        "org.projectarmillary.publication.status": "provisional_unpublished",
    })
    # A caller's own epoch must not reach the build.
    monkeypatch.setenv("SOURCE_DATE_EPOCH", "1")
    module.build_image(
        source_root=tmp_path / "source", image="fixture:latest", platform="linux/amd64",
        purpose="diagnostic", publication_receipt=None, evidence_dir=tmp_path / "evidence",
        require_clean=False,
    )
    [show] = [c for c, _cwd in commands if c[:2] == ["git", "show"]]
    assert revision in show
    [build] = [c for c, _cwd in commands if c[:3] == ["docker", "buildx", "build"]]
    assert "SOURCE_DATE_EPOCH=1761700000" in build
    assert build[build.index("--output") + 1] == "type=docker,rewrite-timestamp=true"
    assert "--load" not in build
    assert module._run.environments[-1]["SOURCE_DATE_EPOCH"] == "1761700000"


@pytest.mark.parametrize("epoch", ("", "invalid"))
def test_an_unreadable_commit_time_stops_before_materializing_or_building(tmp_path, monkeypatch, epoch):
    commands = _fake_build(monkeypatch, module, revision="a" * 40, labels={})
    original = module._run

    def run(command, **kwargs):
        result = original(command, **kwargs)
        if command[:2] == ["git", "show"]:
            result.stdout = epoch
        return result

    monkeypatch.setattr(module, "_run", run)
    materialized = []
    monkeypatch.setattr(module, "materialize_git_snapshot", lambda *args: materialized.append(args))
    with pytest.raises(module.BuildTransactionFailure, match="cannot read the revision's commit time"):
        module.build_image(
            source_root=tmp_path / "source", image="fixture:latest", platform="linux/amd64",
            purpose="diagnostic", publication_receipt=None, evidence_dir=tmp_path / "evidence",
            require_clean=False,
        )
    assert materialized == []
    assert all(command[0] == "git" for command, _cwd in commands)
    assert not (tmp_path / "evidence").exists()


@pytest.mark.parametrize("platform", ("linux", "linux/amd64/v8/x", "linux//v8", "/amd64", "linux/"))
def test_platform_contract_names_a_malformed_platform_syntax(platform):
    with pytest.raises(ValueError, match="unsupported Docker platform syntax"):
        module.platform_contract(platform)


def _run_revision(monkeypatch, *, head, status):
    def run(command, **kwargs):
        return type("Completed", (), {"stdout": head if command[1] == "rev-parse" else status})()

    monkeypatch.setattr(module, "_run", run)


@pytest.mark.parametrize(("head", "status", "require_clean", "refusal"), (
    ("a" * 40 + "\n", "", True, None),
    ("a" * 40 + "\n", " M file\n", False, None),
    ("a" * 40 + "\n", " M file\n", True, "clean checkout"),
    ("a" * 39 + "\n", "", False, "exact Git revision"),
    ("A" * 40 + "\n", "", False, "exact Git revision"),
    ("\n", "", False, "exact Git revision"),
))
def test_a_release_capable_build_needs_an_exact_revision_and_a_clean_checkout(
    tmp_path, monkeypatch, head, status, require_clean, refusal,
):
    _run_revision(monkeypatch, head=head, status=status)
    if refusal is None:
        assert module._revision(tmp_path, require_clean) == "a" * 40
    else:
        with pytest.raises(module.BuildTransactionFailure, match=refusal):
            module._revision(tmp_path, require_clean)


def test_the_builder_resolves_the_repository_it_lives_in_and_describes_itself(monkeypatch, capsys):
    import sys

    assert (module.PROJECT_ROOT / "deploy/Dockerfile").is_file()
    monkeypatch.setattr(sys, "argv", ["build_release_image.py", "--help"])
    with pytest.raises(SystemExit) as stop:
        module.main()
    assert stop.value.code == 0
    assert module.__doc__.split("\n\n")[0].replace("\n", " ") in " ".join(capsys.readouterr().out.split())


def test_the_command_exits_one_with_the_failure_and_zero_with_the_receipt(tmp_path, monkeypatch, capsys):
    import sys

    arguments = ["build_release_image.py", "--image", "fixture:latest", "--platform", "linux/amd64",
                 "--purpose", "diagnostic", "--evidence-dir", str(tmp_path / "evidence")]
    monkeypatch.setattr(sys, "argv", arguments)

    def refuse(**kwargs):
        raise module.BuildTransactionFailure("no")

    monkeypatch.setattr(module, "build_image", refuse)
    assert module.main() == 1 and "RELEASE BUILD FAILED: no" in capsys.readouterr().err
    monkeypatch.setattr(module, "build_image", lambda **kwargs: {
        "source_revision": "a" * 40, "purpose": "diagnostic", "image_id": "sha256:" + "b" * 64})
    assert module.main() == 0 and "RELEASE BUILD COMPLETE revision=" + "a" * 40 in capsys.readouterr().out


def test_the_command_run_as_a_script_exits_non_zero_when_the_build_is_refused(tmp_path):
    import subprocess
    import sys

    completed = subprocess.run(
        [sys.executable, "-m", "scripts.verification.build_release_image", "--image", "fixture:latest",
         "--platform", "linux/riscv64", "--purpose", "diagnostic", "--evidence-dir", str(tmp_path / "evidence")],
        cwd=module.PROJECT_ROOT, capture_output=True, text=True, check=False, timeout=60)
    assert completed.returncode == 1 and "RELEASE BUILD FAILED" in completed.stderr, completed


def _diagnostic_build(tmp_path):
    return module.build_image(
        source_root=tmp_path / "source", image="fixture:latest", platform="linux/amd64",
        purpose="diagnostic", publication_receipt=None, evidence_dir=tmp_path / "evidence",
        require_clean=False)


def test_a_build_refuses_an_existing_evidence_directory_and_an_unverifiable_context(tmp_path, monkeypatch):
    revision = "a" * 40
    _fake_build(monkeypatch, module, revision=revision, labels={
        "org.opencontainers.image.revision": revision,
        "org.projectarmillary.publication.status": "provisional_unpublished"})
    (tmp_path / "evidence").mkdir()
    with pytest.raises(module.BuildTransactionFailure, match="evidence destination already exists"):
        _diagnostic_build(tmp_path)
    (tmp_path / "evidence").rmdir()

    def broken(_root):
        raise module.DockerContextFailure("sensitive path admitted")

    monkeypatch.setattr(module, "verify_context", broken)
    with pytest.raises(module.BuildTransactionFailure, match="build context: sensitive path admitted"):
        _diagnostic_build(tmp_path)


@pytest.mark.parametrize(("inspection", "refusal"), (
    ("[]", "cannot bind the build to the built image"),
    ('[{"Config": {"Labels": null}}]', "cannot bind the build to the built image"),
    ('[{"Id": "sha256:' + "b" * 64 + '", "Config": {"Labels": null}}]', "not this build's"),
))
def test_an_image_that_cannot_be_inspected_or_carries_no_labels_is_refused_by_name(
    tmp_path, monkeypatch, inspection, refusal,
):
    revision = "a" * 40
    commands = _fake_build(monkeypatch, module, revision=revision, labels={})
    fake_run = module._run

    def run(command, **kwargs):
        completed = fake_run(command, **kwargs)
        if command[:3] == ["docker", "image", "inspect"]:
            completed.stdout = inspection
        return completed

    monkeypatch.setattr(module, "_run", run)
    with pytest.raises(module.BuildTransactionFailure, match=refusal):
        _diagnostic_build(tmp_path)
    assert commands


def test_the_isolated_release_builder_has_a_random_name_and_must_be_removed(tmp_path, monkeypatch):
    revision = "a" * 40
    commands = _fake_build(monkeypatch, module, revision=revision, labels={
        "org.opencontainers.image.revision": revision,
        "org.projectarmillary.publication.status": "published_anonymously_reachable"})
    monkeypatch.setattr(module, "publication_status_for_build", lambda **_kwargs: "published_anonymously_reachable")
    fake_run = module._run

    def run(command, **kwargs):
        completed = fake_run(command, **kwargs)
        if command[:3] == ["docker", "buildx", "rm"]:
            completed.returncode = 1
        return completed

    monkeypatch.setattr(module, "_run", run)
    with pytest.raises(module.BuildTransactionFailure, match="cannot remove isolated builder armillary-release-"):
        module.build_image(
            source_root=tmp_path / "source", image="fixture:latest", platform="linux/amd64",
            purpose="release-candidate", publication_receipt=tmp_path / "receipt.json",
            evidence_dir=tmp_path / "evidence")
    create = next(command for command, _ in commands if command[:3] == ["docker", "buildx", "create"])
    assert len(create[create.index("--name") + 1]) == len("armillary-release-") + 16


def test_the_wheelhouse_is_refused_for_an_unsupported_base_a_broken_lock_or_a_missing_backend(tmp_path, monkeypatch):
    _fake_download(monkeypatch, WHEELS)
    for dockerfile in ("FROM scratch\n", "FROM python:3.15.2-slim-bookworm@sha256:" + "a" * 64 + "\n"):
        context = _wheelhouse_context(tmp_path / str(abs(hash(dockerfile))))
        (context / "deploy/Dockerfile").write_text(dockerfile, encoding="utf-8")
        with pytest.raises(module.BuildTransactionFailure, match="no supported pinned Python base"):
            module.prepare_wheelhouse(context, "linux/amd64")
    context = _wheelhouse_context(tmp_path / "unpinned")
    (context / "deploy/requirements.lock").write_text("alpha>=1.0\n", encoding="utf-8")
    with pytest.raises(module.BuildTransactionFailure):
        module.prepare_wheelhouse(context, "linux/amd64")
    context = _wheelhouse_context(tmp_path / "no-wheel")
    lock = context / "deploy/build-requirements.lock"
    lock.write_text("".join(line for line in lock.read_text(encoding="utf-8").splitlines(keepends=True)
                            if not line.startswith("wheel==") and "wheel" not in line.split("--hash")[0]),
                    encoding="utf-8")
    with pytest.raises(module.BuildTransactionFailure, match="exactly one setuptools and one wheel"):
        module.prepare_wheelhouse(context, "linux/amd64")


def test_two_wheels_of_one_locked_entry_do_not_stand_in_for_a_missing_one(tmp_path, monkeypatch):
    context = _wheelhouse_context(tmp_path)
    twin = b"alpha twin wheel"
    lock = context / "deploy/requirements.lock"
    alpha = f"--hash=sha256:{_sha256(WHEELS['alpha-1.0-py3-none-any.whl'])}"
    lock.write_text(lock.read_text(encoding="utf-8").replace(
        alpha, f"{alpha} \\\n    --hash=sha256:{_sha256(twin)}"), encoding="utf-8")
    # Three files for three locked entries, but the wheel is missing and alpha is there twice.
    _fake_download(monkeypatch, {"alpha-1.0-py3-none-any.whl": WHEELS["alpha-1.0-py3-none-any.whl"],
                                 "alpha-1.0-py2.py3-none-any.whl": twin,
                                 "setuptools-84.0.0-py3-none-any.whl": WHEELS["setuptools-84.0.0-py3-none-any.whl"]})
    with pytest.raises(module.BuildTransactionFailure, match="exactly one wheel per locked entry"):
        module.prepare_wheelhouse(context, "linux/amd64")


def test_an_apt_mirror_that_changes_while_it_is_copied_is_refused(tmp_path, monkeypatch):
    revision = "a" * 40
    commands = _fake_build(monkeypatch, module, revision=revision, labels={})
    mirror = tmp_path / "mirror"
    mirror.mkdir()
    (mirror / "MANIFEST.json").write_text("{}")
    digests = iter(("1" * 64, "2" * 64))  # the recorded manifest, then the copy's
    monkeypatch.setattr(module, "manifest_digest", lambda _path: next(digests))
    with pytest.raises(module.BuildTransactionFailure, match="apt mirror changed while it was copied"):
        module.build_image(
            source_root=tmp_path / "source", image="fixture:latest", platform="linux/amd64",
            purpose="diagnostic", publication_receipt=None, evidence_dir=tmp_path / "evidence",
            require_clean=False, apt_mirror=mirror)
    assert not any(command[:3] == ["docker", "buildx", "build"] for command, _cwd in commands)
