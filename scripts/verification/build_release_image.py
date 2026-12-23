#!/usr/bin/env python3
"""Build the production image from one exact Git revision (Gate D input).

The build context is a `git archive` snapshot of HEAD, never the working tree,
plus a `wheelhouse/` of the locked wheels, downloaded here with their lock
hashes checked, from which the builder's pip installs with `--no-index` in a
RUN step without network; then the `.dockerignore` whitelist check.  A release candidate is built by an
ephemeral BuildKit container (pinned image, no cache) and needs a verified
Corresponding Source publication receipt for its revision; a diagnostic build
uses the default builder and is labelled provisional.  The receipt written to
--evidence-dir binds the image ID to the revision, the context tree and the
publication status.

--reuse-system-layer (emergency builds whose fix is only in application code)
builds just the data and code layers, with no apt, and puts the previous
release image's first layer under them; the build fails unless the loaded image
carries that layer's diff_id unchanged.
"""

from __future__ import annotations

import argparse
import functools
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import subprocess
import sys
import tempfile
import time
from typing import Any

from scripts.deployment.apt_mirror import MirrorRefusal, manifest_digest
from scripts.deployment.frontend_release import validate_publication_receipt
from scripts.publication.prepare_third_party_sources import SourcePreparationError, parse_lock
from scripts.tools.commands import run_checked
from scripts.tools.output_confinement import external_output_path
from scripts.tools.source_tree_identity import materialize_git_snapshot, sha256_file
from scripts.verification.build_provenance import write as write_provenance
from scripts.verification.reuse_system_layer import (
    ReuseFailure, compose_archive, read_saved_image, verify_loaded,
)
from scripts.verification.verify_docker_context import DockerContextFailure, verify as verify_context


PROJECT_ROOT = Path(__file__).resolve().parents[2]
# The buildx-stable-1 index (BuildKit 0.35.1) read anonymously 2026-12-09, pinned by digest.
BUILDKIT_IMAGE = (
    "moby/buildkit:buildx-stable-1@sha256:"
    "baf6138eb8c37644800c7c913fba051e840ebb9ba13eaf92d92ef9a1712d0b4c"
)
BUILD_PURPOSES = ("diagnostic", "release-candidate")


class BuildTransactionFailure(RuntimeError):
    pass


# Written into the snapshot; deploy/Dockerfile copies it and installs from it only.
WHEELHOUSE = "wheelhouse"
# Built in the image from the vendored source deploy/Dockerfile copies, so no wheel is downloaded for it.
SOURCE_BUILT_PACKAGES = frozenset({"pyswisseph"})
# The two entries of the build lock the image build installs: pyswisseph's backend.
BUILD_BACKEND = ("setuptools", "wheel")
# glibc (2.N) of the Debian release the pinned base image names.  pip download
# matches only the platform tags it is given, so every manylinux_2_N down to
# 2_5 is given, newest first: the order of preference pip in the image has.
BASE_GLIBC_MINOR = {"trixie": 41}
WHEEL_ARCHITECTURES = {"amd64": "x86_64", "arm64": "aarch64"}
_BASE_IMAGE = re.compile(r"^FROM python:(\d+)\.(\d+)\.\d+-slim-([a-z]+)@sha256:[0-9a-f]{64}", re.M)


def prepare_wheelhouse(context: Path, platform: str) -> dict[str, str]:
    """Download into `context`/wheelhouse exactly one wheel for every entry of
    deploy/requirements.lock that is not built from source, and the build
    lock's setuptools and wheel, for the base image's CPython, glibc and
    `platform`; pip checks each against the lock hashes, and so does this.
    Returns {wheel filename: sha256}."""

    _os, architecture = platform_contract(platform)
    base = _BASE_IMAGE.search((context / "deploy/Dockerfile").read_text(encoding="utf-8"))
    if base is None or base.group(3) not in BASE_GLIBC_MINOR:
        raise BuildTransactionFailure("deploy/Dockerfile names no supported pinned Python base")
    major, minor, release = base.groups()
    try:
        packages = [
            package for package in parse_lock(context / "deploy/requirements.lock", "production")
            if package["name"].lower() not in SOURCE_BUILT_PACKAGES
        ] + [
            package for package in parse_lock(context / "deploy/build-requirements.lock", "build")
            if package["name"].lower() in BUILD_BACKEND
        ]
    except SourcePreparationError as error:
        raise BuildTransactionFailure(str(error)) from None
    if sorted(package["name"].lower() for package in packages if package["name"].lower() in BUILD_BACKEND) \
            != sorted(BUILD_BACKEND):
        raise BuildTransactionFailure("the build lock does not pin exactly one setuptools and one wheel")
    wheelhouse = context / WHEELHOUSE
    wheelhouse.mkdir()
    requested = context.parent / "wheelhouse.lock"
    requested.write_text("".join(
        f"{package['name']}=={package['version']} "
        + " ".join(f"--hash=sha256:{digest}" for digest in package["allowed_sha256"]) + "\n"
        for package in packages
    ), encoding="utf-8")
    try:
        _run([
            sys.executable, "-m", "pip", "download", "--disable-pip-version-check", "--no-cache-dir",
            "--no-deps", "--require-hashes", "--only-binary=:all:",
            *(word for glibc in range(BASE_GLIBC_MINOR[release], 4, -1)
              for word in ("--platform", f"manylinux_2_{glibc}_{WHEEL_ARCHITECTURES[architecture]}")),
            "--implementation", "cp", "--python-version", f"{major}.{minor}", "--abi", f"cp{major}{minor}",
            "--dest", str(wheelhouse), "--requirement", str(requested),
        ], timeout=900)
    finally:
        requested.unlink(missing_ok=True)
    from packaging.utils import InvalidWheelFilename, canonicalize_name, parse_wheel_filename

    allowed: dict[tuple[str, str], set[str]] = {
        (str(canonicalize_name(package["name"])), str(package["version"])): set(package["allowed_sha256"])
        for package in packages
    }
    downloaded: dict[str, str] = {}
    found: set[tuple[str, str]] = set()
    for path in sorted(wheelhouse.iterdir()):
        try:
            name, version, _build, _tags = parse_wheel_filename(path.name)
        except InvalidWheelFilename:
            name, version = canonicalize_name(path.name), None
        key = (str(name), str(version))
        if not path.is_file() or sha256_file(path) not in allowed.get(key, set()):
            raise BuildTransactionFailure(f"wheelhouse file is not authorized by the locks: {path.name}")
        found.add(key)
        downloaded[path.name] = sha256_file(path)
    if found != set(allowed) or len(downloaded) != len(allowed):
        raise BuildTransactionFailure(
            "the wheelhouse does not hold exactly one wheel per locked entry: "
            f"missing={sorted(set(allowed) - found)}"
        )
    return downloaded


def platform_args(platform: str | None) -> list[str]:
    """Docker CLI arguments for `platform`, without normalizing it."""

    return ["--platform", platform] if platform else []


def platform_contract(platform: str) -> tuple[str, str]:
    """(os, architecture) of a production platform: linux/amd64 or linux/arm64[/variant]."""

    parts = platform.split("/")
    if len(parts) not in (2, 3) or not all(parts[:2]):
        raise ValueError(f"unsupported Docker platform syntax: {platform}")
    if parts[0] != "linux" or parts[1] not in {"amd64", "arm64"}:
        raise ValueError(f"unsupported production platform: {platform}")
    return parts[0], parts[1]


def clean_checkout_required(*, purpose: str, requested: bool) -> bool:
    """Release builds are clean-tree operations by definition."""

    if purpose not in BUILD_PURPOSES:
        raise BuildTransactionFailure(f"unknown build purpose: {purpose}")
    return requested or purpose != "diagnostic"


def publication_status_for_build(
    *, purpose: str, publication_receipt: Path | None, revision: str
) -> str:
    if purpose not in BUILD_PURPOSES:
        raise BuildTransactionFailure(f"unknown build purpose: {purpose}")
    if publication_receipt is None:
        if purpose != "diagnostic":
            raise BuildTransactionFailure(f"{purpose} requires a verified publication receipt")
        return "provisional_unpublished"
    try:
        validate_publication_receipt(publication_receipt, expected_revision=revision)
    except (OSError, ValueError) as error:
        raise BuildTransactionFailure(str(error)) from None
    return "published_anonymously_reachable"


_run = functools.partial(run_checked, error=BuildTransactionFailure, timeout=1800)

_IMAGE_ID = re.compile(r"sha256:[0-9a-f]{64}")
_PINNED_REFERENCE = re.compile(r".+@sha256:[0-9a-f]{64}")


def _previous_release(reference: str, platform: str) -> dict[str, Any]:
    """Inspection of the previous release image, which must already be local:
    named by its full image ID or pinned by digest, never by a tag, and never pulled."""
    if not (_IMAGE_ID.fullmatch(reference) or _PINNED_REFERENCE.fullmatch(reference)):
        raise BuildTransactionFailure(
            "--reuse-system-layer needs a full sha256 image ID or a reference pinned with @sha256, not a tag"
        )
    completed = _run(["docker", "image", "inspect", reference], check=False)
    try:
        if completed.returncode:
            raise ValueError
        inspection = json.loads(completed.stdout)[0]
        layers = inspection["RootFS"]["Layers"]
        if (not _IMAGE_ID.fullmatch(str(inspection["Id"])) or not layers
                or (inspection["Os"], inspection["Architecture"]) != platform_contract(platform)):
            raise ValueError
    except (ValueError, IndexError, KeyError, TypeError):
        raise BuildTransactionFailure(
            f"the previous release image {reference} is not present locally for {platform} (it is never pulled)"
        ) from None
    if _IMAGE_ID.fullmatch(reference) and inspection["Id"] != reference:
        raise BuildTransactionFailure("the previous release image's ID is not the one named")
    return inspection


def _compose_with_previous_layer(
    *, previous: dict[str, Any], app_image: str, image: str, epoch: int, workdir: Path
) -> list[str]:
    """Load `image`: the previous image's first layer under `app_image`'s layers."""
    _run(["docker", "save", "--output", str(workdir / "app.tar"), app_image])
    _run(["docker", "save", "--output", str(workdir / "previous.tar"), previous["Id"]])
    try:
        diff_ids = compose_archive(
            read_saved_image(workdir / "previous.tar", workdir / "previous"),
            read_saved_image(workdir / "app.tar", workdir / "app"),
            tag=image, destination=workdir / "composed.tar", epoch=epoch,
        )
        _run(["docker", "load", "--input", str(workdir / "composed.tar")])
        loaded = json.loads(_run(["docker", "image", "inspect", image]).stdout)[0]
        verify_loaded(previous, loaded, diff_ids)
    except (ReuseFailure, OSError, IndexError, json.JSONDecodeError) as error:
        raise BuildTransactionFailure(f"reusing the system layer: {error}") from error
    return diff_ids


def _revision(root: Path, require_clean: bool) -> str:
    revision = _run(["git", "rev-parse", "HEAD"], cwd=root).stdout.strip()
    if not re.fullmatch(r"[0-9a-f]{40}", revision):
        raise BuildTransactionFailure("build requires an exact Git revision")
    status = _run(["git", "status", "--porcelain=v1", "--untracked-files=all"], cwd=root).stdout
    if require_clean and status:
        raise BuildTransactionFailure("release-capable build requires a clean checkout")
    return revision


def build_image(
    *,
    source_root: Path,
    image: str,
    platform: str,
    purpose: str,
    publication_receipt: Path | None,
    evidence_dir: Path,
    require_clean: bool = True,
    apt_mirror: Path | None = None,
    reuse_system_layer: str | None = None,
) -> dict[str, Any]:
    if reuse_system_layer is not None and apt_mirror is not None:
        raise BuildTransactionFailure("--reuse-system-layer and --apt-mirror cannot be combined")
    source_root = source_root.resolve()
    evidence_dir = external_output_path(evidence_dir, source_root=source_root, role="build evidence")
    if evidence_dir.exists():
        raise BuildTransactionFailure("build evidence destination already exists")
    platform_contract(platform)
    require_clean = clean_checkout_required(purpose=purpose, requested=require_clean)
    revision = _revision(source_root, require_clean)
    publication_status = publication_status_for_build(
        purpose=purpose, publication_receipt=publication_receipt, revision=revision
    )
    context_tree = _run(["git", "rev-parse", f"{revision}^{{tree}}"], cwd=source_root).stdout.strip()
    # The image's timestamps come from the archived revision's commit time, not
    # from the clock or the caller's SOURCE_DATE_EPOCH: the explicit build
    # argument wins over BuildKit's environment propagation, and the exporter
    # rewrites the layer file times to it.
    source_date_epoch = _run(
        ["git", "show", "--no-patch", "--format=%ct", revision], cwd=source_root
    ).stdout.strip()
    if not source_date_epoch.isdigit():
        raise BuildTransactionFailure("cannot read the revision's commit time")
    command = [
        "docker", "buildx", "build", "--output", "type=docker,rewrite-timestamp=true", "--progress=plain",
        "--platform", platform, "--file", "deploy/Dockerfile", "--tag", image,
        "--build-arg", f"SOURCE_DATE_EPOCH={source_date_epoch}",
        "--build-arg", f"VCS_REF={revision}",
        "--build-arg", f"PUBLICATION_STATUS={publication_status}",
    ]
    # A verified local mirror of the pinned snapshot replaces
    # snapshot.debian.org for the apt RUNs; the image is meant to be the same.
    apt_source: dict[str, str] = {"kind": "snapshot_site", "host": "snapshot.debian.org"}
    system_layer_source: dict[str, str] = {"kind": "snapshot_build"}
    previous: dict[str, Any] | None = None
    app_image = f"armillary-app-layers:{secrets.token_hex(8)}"
    if reuse_system_layer is not None:
        # Only the application layers are built (no apt, no snapshot site); the
        # system layer is the previous release's, put under them below.
        previous = _previous_release(reuse_system_layer, platform)
        apt_source = {"kind": "none"}
        system_layer_source = {
            "kind": "previous_release", "image_id": previous["Id"], "diff_id": previous["RootFS"]["Layers"][0],
        }
        command[command.index("--tag") + 1] = app_image
        command += ["--target", "app-image"]
    if apt_mirror is not None:
        try:
            apt_source = {"kind": "local_mirror", "manifest_sha256": manifest_digest(apt_mirror.resolve())}
        except MirrorRefusal as error:
            raise BuildTransactionFailure(f"apt mirror: {error}") from None
    builder: str | None = None
    started = time.time()
    with tempfile.TemporaryDirectory(prefix="armillary-build-") as raw:
        if apt_mirror is not None:
            # BuildKit reads a private copy, verified after copying, so the
            # recorded manifest is the one of the files the build reads.
            copied = Path(raw) / "apt-mirror"
            shutil.copytree(apt_mirror.resolve(), copied, symlinks=True)
            try:
                copied_digest = manifest_digest(copied)
            except MirrorRefusal as error:
                raise BuildTransactionFailure(f"apt mirror copy: {error}") from None
            if copied_digest != apt_source["manifest_sha256"]:
                raise BuildTransactionFailure("the apt mirror changed while it was copied")
            command += ["--build-context", f"apt-mirror={copied}"]
        context = materialize_git_snapshot(source_root, revision, Path(raw) / "context")
        wheelhouse = prepare_wheelhouse(context, platform)
        try:
            verify_context(context)
        except DockerContextFailure as error:
            raise BuildTransactionFailure(f"build context: {error}") from None
        if purpose == "release-candidate":
            builder = "armillary-release-" + secrets.token_hex(8)
            _run([
                "docker", "buildx", "create", "--name", builder,
                "--driver", "docker-container", "--driver-opt", f"image={BUILDKIT_IMAGE}",
            ], timeout=300)
        try:
            completed = _run(
                [*command, *(("--builder", builder, "--no-cache") if builder else ()), "."],
                cwd=context, env={**os.environ, "SOURCE_DATE_EPOCH": source_date_epoch},
            )
        finally:
            if builder is not None and _run(
                ["docker", "buildx", "rm", "--force", builder], timeout=300, check=False
            ).returncode:
                raise BuildTransactionFailure(f"cannot remove isolated builder {builder}")
    if previous is not None:
        with tempfile.TemporaryDirectory(prefix="armillary-reuse-") as raw:
            try:
                _compose_with_previous_layer(
                    previous=previous, app_image=app_image, image=image,
                    epoch=int(source_date_epoch), workdir=Path(raw),
                )
            finally:
                _run(["docker", "image", "rm", app_image], check=False)
    try:
        inspection = json.loads(_run(["docker", "image", "inspect", image]).stdout)[0]
        image_id, labels = inspection["Id"], inspection["Config"]["Labels"] or {}
    except (IndexError, KeyError, TypeError, json.JSONDecodeError) as error:
        raise BuildTransactionFailure("cannot bind the build to the built image") from error
    if (
        not re.fullmatch(r"sha256:[0-9a-f]{64}", str(image_id))
        or labels.get("org.opencontainers.image.revision") != revision
        or labels.get("org.projectarmillary.publication.status") != publication_status
        or (inspection.get("Os"), inspection.get("Architecture")) != platform_contract(platform)
    ):
        raise BuildTransactionFailure("built image identity, labels or platform are not this build's")
    receipt = {
        "schema_version": "release-build-transaction-v3",
        "source_revision": revision,
        "context_git_tree": context_tree,
        "image": image,
        "image_id": image_id,
        "platform": platform,
        "purpose": purpose,
        "publication_status": publication_status,
        "wheelhouse_sha256": wheelhouse,
        "apt_source": apt_source,
        "system_layer_source": system_layer_source,
        "builder_isolation": (
            "ephemeral_docker_container_builder_no_cache" if builder else "diagnostic_default_builder"
        ),
        "started_unix": started,
        "finished_unix": time.time(),
        "command": [*command, *(("--builder", "<ephemeral>", "--no-cache") if builder else ()), "."],
    }
    evidence_dir.mkdir(parents=True)
    (evidence_dir / "build.stdout.txt").write_text(completed.stdout, encoding="utf-8")
    (evidence_dir / "build.stderr.txt").write_text(completed.stderr, encoding="utf-8")
    (evidence_dir / "build-transaction.json").write_text(
        json.dumps(receipt, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    write_provenance(evidence_dir, receipt)
    return receipt


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--source-root", type=Path, default=PROJECT_ROOT)
    parser.add_argument("--image", required=True)
    parser.add_argument("--platform", required=True)
    parser.add_argument("--purpose", choices=BUILD_PURPOSES, required=True)
    parser.add_argument("--publication-receipt", type=Path)
    parser.add_argument("--evidence-dir", type=Path, required=True)
    parser.add_argument("--require-clean", action="store_true")
    parser.add_argument("--reuse-system-layer", metavar="IMAGE_REF",
                        help="emergency build for a fix only in application code: keep this local previous "
                             "release image's system layer (full sha256 image ID or @sha256 reference); no apt")
    parser.add_argument("--apt-mirror", type=Path,
                        help="local pinned-package mirror (scripts/deployment/apt_mirror.py) instead of the snapshot site")
    args = parser.parse_args()
    try:
        receipt = build_image(
            source_root=args.source_root, image=args.image, platform=args.platform,
            purpose=args.purpose, publication_receipt=args.publication_receipt,
            evidence_dir=args.evidence_dir, require_clean=args.require_clean,
            apt_mirror=args.apt_mirror, reuse_system_layer=args.reuse_system_layer,
        )
    except (BuildTransactionFailure, OSError, subprocess.TimeoutExpired, ValueError) as error:
        print(f"RELEASE BUILD FAILED: {error}", file=sys.stderr)
        return 1
    print(
        "RELEASE BUILD COMPLETE "
        f"revision={receipt['source_revision']} purpose={receipt['purpose']} image={receipt['image_id']}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
