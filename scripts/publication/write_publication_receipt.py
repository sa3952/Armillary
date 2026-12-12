#!/usr/bin/env python3
"""Write the Corresponding Source publication receipt from an anonymous readback.

``write`` reads the published revision back as a stranger would (no
credentials, cookies, proxy, Git system/global configuration or credential
helper) and writes a receipt only when

1. the source archive served at ``source_archive_url`` holds exactly the
   exported candidate's files (bytes and executable bit),
2. an anonymous ``git clone`` checked out at the revision, which must be
   reachable from the default branch, holds exactly the same files, and
3. both the candidate and that clone carry the tree digest
   verify_publication_candidate printed (``--verified-tree-sha256``), which
   names every file's path, bytes and Git executable bit: the push is
   irreversible, so a candidate changed between verification and push is
   refused rather than receipted against its new contents.

``compare`` runs before the push (the local commit equals the candidate) and
``verify`` re-checks a receipt.  The consumer is scripts/deployment/frontend_release.py;
the repository and URLs come from its constants, so this producer cannot write
a receipt the consumer would refuse for its identity.  Release records
(``releases/<version>/frontend-release.json``) are the only additions a public
tree may hold beyond the candidate.
"""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import gzip
import hashlib
import io
import os
import json
from pathlib import Path, PurePosixPath
import re
import shutil
import stat
import subprocess
import sys
import tarfile
import tempfile
from urllib.error import HTTPError, URLError
from urllib.parse import urlparse

from scripts.deployment import frontend_release as consumer
from scripts.tools.output_confinement import external_output_path
from scripts.tools.source_tree_identity import (
    archive_environment,
    git_executable,
    is_public_release_record,
    observe_publication_tree,
    sha256_file,
)


PROJECT_ROOT = Path(__file__).resolve().parents[2]
PUBLIC_ORIGIN = "https://github.com"
INVENTORY_NAME = "PUBLICATION_FILES.json"
RECEIPT_NAME = "publication-receipt.json"
EVIDENCE_NAME = "publication-evidence.json"
EVIDENCE_SCHEMA = "corresponding-source-publication-evidence-v3"
MAX_EVIDENCE_BYTES = 32 * 1024
# The only identity a public commit or release tag may carry (no personal address).
# GitHub's noreply forms (id+login, or the older bare login), and the Actions bot by name.
NOREPLY_EMAIL = re.compile(
    r"(?:\d+\+)?[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})@users\.noreply\.github\.com"
    r"|41898282\+github-actions\[bot\]@users\.noreply\.github\.com",
    re.IGNORECASE,
)
# GitHub commits a change made in its web interface as this committer; the author is still the account's own address.
WEB_COMMITTER_EMAIL = "noreply@github.com"
REVISION_RE = re.compile(r"^[0-9a-f]{40}$")
MAX_ARCHIVE_EXPANDED_BYTES = 2 * 1024 * 1024 * 1024
_scrubbed_git_environment = consumer.anonymous_git_environment

# path -> (size, sha256, Git executable bit)
Inventory = dict[str, tuple[int, str, bool]]


class ReceiptRefusal(RuntimeError):
    """The published revision does not demonstrably equal the candidate."""


def accepted_repository() -> str:
    """`owner/name` of the only repository the receipt consumer accepts."""

    prefix = urlparse(consumer.SOURCE_URL_PREFIX)
    parts = PurePosixPath(prefix.path).parts
    if f"{prefix.scheme}://{prefix.hostname}" != PUBLIC_ORIGIN or len(parts) != 4 or parts[3] != "tree":
        raise ReceiptRefusal("receipt consumer source URL prefix is not a GitHub tree URL")
    return f"{parts[1]}/{parts[2]}"


def canonical_urls(revision: str) -> dict[str, str]:
    return {
        "source_url": f"{consumer.SOURCE_URL_PREFIX}{revision}",
        "source_archive_url": f"{consumer.SOURCE_ARCHIVE_URL_PREFIX}{revision}.tar.gz",
        "clone_url": f"{PUBLIC_ORIGIN}/{accepted_repository()}.git",
    }


def require_repository_url(raw: str) -> str:
    parsed = urlparse(raw.strip())
    named = parsed.path.removesuffix("/").removesuffix(".git").lstrip("/")
    accepted = accepted_repository()
    if (
        parsed.scheme != "https" or parsed.hostname != "github.com"
        or parsed.username is not None or parsed.password is not None
        or parsed.port is not None or parsed.query or parsed.fragment
        or named != accepted
    ):
        raise ReceiptRefusal(
            f"repository {raw!r} is not the public source repository the receipt consumer "
            f"accepts (https://github.com/{accepted})"
        )
    return accepted


def tree_inventory(root: Path) -> Inventory:
    """Every regular file under `root` outside `.git`; anything else is refused."""

    observed: Inventory = {}
    for path in sorted(root.rglob("*")):
        relative = path.relative_to(root)
        if relative.parts[0] == ".git":
            continue
        mode = path.lstat().st_mode
        if stat.S_ISDIR(mode):
            continue
        if not stat.S_ISREG(mode):
            raise ReceiptRefusal(f"non-regular file in tree: {relative.as_posix()}")
        observed[relative.as_posix()] = (path.stat().st_size, sha256_file(path), git_executable(mode))
    return observed


def _load_inventory_declaration(path: Path) -> Inventory:
    try:
        entries = json.loads(path.read_text(encoding="utf-8"))["files"]
        declared = {
            entry["path"]: (int(entry["size_bytes"]), str(entry["sha256"]), entry["executable"])
            for entry in entries
        }
        if any(type(executable) is not bool for _size, _digest, executable in declared.values()):
            raise ValueError("an entry does not declare its executable bit")
        return declared
    except (OSError, UnicodeError, ValueError, KeyError, TypeError) as error:
        raise ReceiptRefusal(f"{path.name} is not a publication inventory: {error}") from None


def candidate_inventory(candidate: Path) -> tuple[Inventory, str]:
    """The exported candidate, proven equal to its own closed inventory."""

    try:
        identity = observe_publication_tree(candidate)
    except (OSError, RuntimeError) as error:
        raise ReceiptRefusal(f"candidate differs from its own inventory: {error}") from None
    return tree_inventory(candidate), identity.index_sha256


def compare_inventories(role: str, expected: Inventory, observed: Inventory) -> None:
    missing = sorted(set(expected) - set(observed))
    unexpected = sorted(p for p in set(observed) - set(expected) if not is_public_release_record(p))
    changed = sorted(p for p in set(expected) & set(observed) if expected[p] != observed[p])
    if missing or unexpected or changed:
        raise ReceiptRefusal(
            f"{role} differs from the exported candidate: missing={missing[:20]} "
            f"unexpected={unexpected[:20]} changed={changed[:20]}"
        )


def archive_inventory(payload: bytes, *, repository: str, revision: str) -> Inventory:
    """Regular files of a GitHub-style source archive, under its one top directory."""

    prefix = f"{repository.split('/', 1)[1]}-{revision}"
    observed: Inventory = {}
    expanded = 0
    try:
        with tarfile.open(fileobj=io.BytesIO(payload), mode="r:gz") as archive:
            if archive.pax_headers.get("comment") != revision:
                raise ReceiptRefusal("source archive does not declare the receipt revision")
            for member in archive:
                parts = PurePosixPath(member.name).parts
                if not parts or parts[0] != prefix or ".." in parts:
                    raise ReceiptRefusal(f"source archive member outside {prefix}/: {member.name!r}")
                if member.isdir():
                    continue
                expanded += member.size
                handle = archive.extractfile(member) if member.isreg() else None
                relative = PurePosixPath(*parts[1:]).as_posix()
                if handle is None or relative in observed or expanded > MAX_ARCHIVE_EXPANDED_BYTES:
                    raise ReceiptRefusal(f"source archive member is not acceptable: {member.name!r}")
                content = handle.read()
                observed[relative] = (
                    len(content), hashlib.sha256(content).hexdigest(), git_executable(member.mode)
                )
    except (tarfile.TarError, gzip.BadGzipFile, EOFError, OSError) as error:
        raise ReceiptRefusal(f"source archive is not a readable tar.gz: {error}") from None
    return observed


ANONYMOUS_CLONE_TIMEOUT_SECONDS = 900


def anonymous_clone(clone_url: str, destination: Path, revision: str,
                    timeout: int = ANONYMOUS_CLONE_TIMEOUT_SECONDS) -> str:
    """Clone anonymously, check out `revision`, return the default-branch tip.
    `timeout` bounds each git step; a slow link to GitHub needs a longer one."""

    try:
        config = consumer.anonymous_git_config(clone_url)
    except ValueError as error:
        raise ReceiptRefusal(str(error)) from None
    with tempfile.TemporaryDirectory(prefix="anonymous-home-") as raw_home:
        environment = _scrubbed_git_environment(Path(raw_home))

        def git(*arguments: str, cwd: Path | None = None) -> str:
            try:
                completed = subprocess.run(
                    ["git", *config, *arguments], cwd=cwd, env=environment,
                    stdin=subprocess.DEVNULL, capture_output=True, text=True,
                    timeout=timeout, check=False,
                )
            except (OSError, subprocess.TimeoutExpired) as error:
                raise ReceiptRefusal(f"anonymous git {arguments[0]} failed: {error}") from None
            if completed.returncode:
                raise ReceiptRefusal(f"anonymous git {arguments[0]} failed: {completed.stderr[-2000:]}")
            return completed.stdout.strip()

        # Tags come along: Gate F verifies the release tag in this checkout.
        git("clone", "--quiet", "--no-checkout", clone_url, str(destination))
        try:
            git("checkout", "--quiet", "--detach", revision, cwd=destination)
        except ReceiptRefusal:
            raise ReceiptRefusal(f"revision {revision} is not in the anonymous clone") from None
        if git("rev-parse", "HEAD", cwd=destination) != revision:
            raise ReceiptRefusal("anonymous checkout HEAD is not the receipt revision")
        tip = git("rev-parse", "refs/remotes/origin/HEAD", cwd=destination)
        try:
            git("merge-base", "--is-ancestor", revision, tip, cwd=destination)
        except ReceiptRefusal:
            raise ReceiptRefusal(consumer.not_on_default_branch(revision)) from None
        return tip


def _canonical_json(value: object) -> bytes:
    return json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True).encode("utf-8") + b"\n"


def produce_receipt(
    *,
    revision: str,
    candidate: Path,
    verified_tree_sha256: str,
    release_version: str,
    output_dir: Path,
    checkout_dir: Path | None = None,
    origin: str = PUBLIC_ORIGIN,
    clone_timeout: int = ANONYMOUS_CLONE_TIMEOUT_SECONDS,
) -> dict[str, str]:
    """`origin` replaces the transport only; recorded URLs stay canonical."""

    fetch = consumer._anonymous_fetch
    if not REVISION_RE.fullmatch(revision):
        raise ReceiptRefusal("revision must be a full lowercase 40-hex commit")
    if not re.fullmatch(r"[0-9a-f]{64}", verified_tree_sha256):
        raise ReceiptRefusal("verified tree sha256 must be the 64-hex digest the candidate verifier printed")
    if not consumer.RELEASE_VERSION_RE.fullmatch(release_version):
        raise ReceiptRefusal(f"release version is invalid: {release_version!r}")
    try:
        output_dir = external_output_path(output_dir, source_root=PROJECT_ROOT, role="receipt output")
        if checkout_dir is not None:
            checkout_dir = external_output_path(checkout_dir, source_root=PROJECT_ROOT, role="checkout")
    except ValueError as error:
        raise ReceiptRefusal(str(error)) from None
    if any(path is not None and (path.exists() or path.is_symlink()) for path in (output_dir, checkout_dir)):
        raise ReceiptRefusal("output already exists, refusing to overwrite")
    expected, inventory_sha256 = candidate_inventory(candidate.resolve())
    if inventory_sha256 != verified_tree_sha256:
        raise ReceiptRefusal("candidate changed after verification: its tree digest is not the verified one")
    repository, urls = accepted_repository(), canonical_urls(revision)

    def transported(url: str) -> str:
        return origin + url[len(PUBLIC_ORIGIN):]

    try:
        archive = fetch(transported(urls["source_archive_url"]))
    except (HTTPError, URLError, OSError, TimeoutError) as error:
        raise ReceiptRefusal(f"source archive is not anonymously reachable: {error}") from None
    compare_inventories(
        "anonymously fetched source archive", expected,
        archive_inventory(archive, repository=repository, revision=revision),
    )
    with tempfile.TemporaryDirectory(prefix="anonymous-clone-") as raw_clone:
        clone = Path(raw_clone) / "checkout"
        tip = anonymous_clone(transported(urls["clone_url"]), clone, revision, clone_timeout)
        compare_inventories("anonymous checkout", expected, tree_inventory(clone))
        try:
            checkout_sha256 = observe_publication_tree(clone).index_sha256
        except (OSError, RuntimeError) as error:
            raise ReceiptRefusal(f"anonymous checkout differs from its own inventory: {error}") from None
        if checkout_sha256 != verified_tree_sha256:
            raise ReceiptRefusal("anonymous checkout tree digest is not the verified candidate's")
        output_dir.mkdir(parents=True)
        if checkout_dir is not None:
            checkout_dir.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(clone), str(checkout_dir))

    observed_at = datetime.now(timezone.utc).astimezone(timezone.utc)
    evidence = {
        "schema_version": EVIDENCE_SCHEMA,
        "observed_at_utc": observed_at.isoformat(timespec="seconds"),
        "public_repository": repository,
        "public_source_revision": revision,
        "default_branch_tip": tip,
        **{key: urls[key] for key in ("source_url", "source_archive_url", "clone_url")},
        "source_archive_sha256": hashlib.sha256(archive).hexdigest(),
        "publication_files_sha256": verified_tree_sha256,
        "public_file_count": len(expected),
        "archive_tree_equals_candidate": True,
        "anonymous_checkout_equals_candidate": True,
    }
    evidence_bytes = _canonical_json(evidence)
    (output_dir / EVIDENCE_NAME).write_bytes(evidence_bytes)
    receipt = {
        "schema_version": "corresponding-source-publication-receipt-v1",
        "status": "published_anonymously_reachable",
        "effective_date": observed_at.date().isoformat(),
        "release_version": release_version,
        "public_source_revision": revision,
        "source_url": urls["source_url"],
        "source_archive_url": urls["source_archive_url"],
        "source_archive_sha256": evidence["source_archive_sha256"],
        "anonymous_checkout_sha256": checkout_sha256,
        "evidence_sha256": hashlib.sha256(evidence_bytes).hexdigest(),
    }
    # The producer's output must satisfy the consumer's own offline validator.
    consumer_view = consumer.validate_publication_evidence(receipt, expected_revision=revision)
    (output_dir / RECEIPT_NAME).write_bytes(_canonical_json(receipt))
    return consumer_view


def _verify_evidence_content(evidence_path: Path, receipt: dict[str, str], checkout: Path) -> None:
    """Every field of the evidence the producer wrote, against the receipt it is
    bound to, the canonical URLs and the checkout it describes."""

    try:
        if evidence_path.is_symlink() or evidence_path.stat().st_size > MAX_EVIDENCE_BYTES:
            raise ValueError("not a bounded regular file")
        evidence = json.loads(evidence_path.read_text(encoding="utf-8"))
        observed_date = datetime.fromisoformat(str(evidence["observed_at_utc"])).date().isoformat()
    except (OSError, UnicodeError, ValueError, KeyError, TypeError) as error:
        raise ReceiptRefusal(f"publication evidence is unreadable: {error}") from None
    revision = receipt["public_source_revision"]
    tip = evidence.get("default_branch_tip")
    expected = {
        "schema_version": EVIDENCE_SCHEMA,
        "public_repository": accepted_repository(),
        "public_source_revision": revision,
        **canonical_urls(revision),
        "source_archive_sha256": receipt["source_archive_sha256"],
        "publication_files_sha256": receipt["anonymous_checkout_sha256"],
        # The checkout's inventory lists every candidate file but itself.
        "public_file_count": len(_load_inventory_declaration(checkout / INVENTORY_NAME)) + 1,
        "archive_tree_equals_candidate": True,
        "anonymous_checkout_equals_candidate": True,
    }
    # Checked below: the observation time against the receipt date, the tip in the checkout.
    observed_fields = {"observed_at_utc", "default_branch_tip"}
    differing = sorted(
        key for key in (set(evidence) | set(expected)) - observed_fields
        if key not in expected or evidence.get(key) != expected[key]
        or type(evidence.get(key)) is not type(expected[key])
    )
    if observed_date != receipt["effective_date"]:
        differing.append("observed_at_utc")
    if not isinstance(tip, str) or not REVISION_RE.fullmatch(tip) or subprocess.run(
        ["git", "merge-base", "--is-ancestor", revision, tip],
        cwd=checkout, capture_output=True, check=False,
    ).returncode != 0:
        differing.append("default_branch_tip")
    if differing:
        raise ReceiptRefusal(f"publication evidence differs from the receipt and checkout in: {differing}")


def verify_receipt(
    *, receipt_path: Path, revision: str, evidence_path: Path | None = None, checkout: Path | None = None,
) -> dict[str, str]:
    """Re-check a receipt: consumer readback, evidence bytes and fields, and checkout identity."""

    if evidence_path is not None and checkout is None:
        raise ReceiptRefusal("publication evidence is verified against the checkout it describes: "
                             "pass the checkout too")
    try:
        evidence = consumer.validate_publication_receipt(receipt_path, expected_revision=revision)
    except (OSError, ValueError) as error:
        raise ReceiptRefusal(str(error)) from None
    if evidence_path is not None and sha256_file(evidence_path) != evidence["evidence_sha256"]:
        raise ReceiptRefusal("publication evidence bytes differ from evidence_sha256")
    if checkout is not None:
        checkout = checkout.resolve()
        try:
            head = subprocess.run(
                ["git", "rev-parse", "HEAD"], cwd=checkout, capture_output=True, text=True, check=False
            )
        except OSError as error:
            raise ReceiptRefusal(f"checkout cannot be read: {error}") from None
        if head.returncode or head.stdout.strip() != revision:
            raise ReceiptRefusal("checkout HEAD is not the receipt revision")
        observed = tree_inventory(checkout)
        observed.pop(INVENTORY_NAME, None)
        compare_inventories("checkout", _load_inventory_declaration(checkout / INVENTORY_NAME), observed)
        try:
            # The closed inventory itself: non-empty, its directories and its own mode.
            observe_publication_tree(checkout)
        except (OSError, RuntimeError) as error:
            raise ReceiptRefusal(f"checkout differs from its own inventory: {error}") from None
        if sha256_file(checkout / INVENTORY_NAME) != evidence["anonymous_checkout_sha256"]:
            raise ReceiptRefusal("checkout inventory differs from anonymous_checkout_sha256")
        if evidence_path is not None:
            _verify_evidence_content(evidence_path, evidence, checkout)
    return evidence


def public_identity(role: str, email: str) -> bool:
    """A public commit's author or committer address: GitHub noreply, or GitHub's own web committer."""
    return NOREPLY_EMAIL.fullmatch(email) is not None or (role == "committer" and email == WEB_COMMITTER_EMAIL)


def require_noreply_identities(checkout: Path, *revisions: str) -> int:
    """Every commit `git log REVISIONS` lists in `checkout` names a GitHub noreply
    author and committer; the number of commits read.  Raw metadata, not mailmap:
    what is checked is what each commit stores."""
    with tempfile.TemporaryDirectory(prefix="identities-home-") as raw_home:
        try:
            listed = subprocess.run(
                ["git", "log", "-z", "--no-show-signature", "--format=%H%x00%ae%x00%ce", *revisions, "--"],
                cwd=checkout, capture_output=True, text=True, check=True,
                env=_scrubbed_git_environment(Path(raw_home)),
            ).stdout
        except (OSError, subprocess.CalledProcessError) as error:
            raise ReceiptRefusal(f"cannot read the commits of {checkout}: {error}") from None
    fields = listed.split("\0")
    if fields[-1:] != [""] or (len(fields) - 1) % 3:
        raise ReceiptRefusal("cannot parse commit identities")
    fields.pop()
    for offset in range(0, len(fields), 3):
        commit, author, committer = (field.strip() for field in fields[offset:offset + 3])
        for role, email in (("author", author), ("committer", committer)):
            if not public_identity(role, email):
                raise ReceiptRefusal(f"public commit {commit} {role} must use a GitHub noreply identity")
    return len(fields) // 3


def public_remote_exclusion(checkout: Path, environment: dict[str, str] | None = None) -> list[str]:
    """The `git log` arguments that leave out what the public repository already holds.

    Only commits the public repository itself holds count as already public:
    its branch and tag tips are read from it with `git ls-remote`, never from
    the local `refs/remotes/origin/*`, whose content says nothing about where it
    came from (a private remote's fetch refspec, or a hand-made ref, can write
    there).  A tip this checkout lacks leaves nothing out.  Without an `origin`
    nothing is left out; an `origin` elsewhere refuses; an unreadable public
    repository refuses.
    """

    completed = _git(["remote", "get-url", "origin"], f"cannot read the remotes of {checkout}",
                     cwd=checkout, environment=environment, check=False)
    if completed.returncode:
        if "No such remote" in completed.stderr:
            return []
        raise ReceiptRefusal(f"cannot read the origin of {checkout}: {completed.stderr[-2000:]}")
    clone_url = canonical_urls("")["clone_url"]
    if completed.stdout.strip() not in (clone_url, clone_url.removesuffix(".git")):
        raise ReceiptRefusal(f"origin of {checkout} is not {clone_url}: only the public repository counts as published")
    # Run outside the checkout (in the scrubbed home): its local config (insteadOf) cannot redirect the listing.
    listed = _git(["-c", "credential.helper=", "-c", "core.askPass=", "ls-remote",
                   _public_listing_transport(clone_url, checkout), "refs/heads/*", "refs/tags/*"],
                  f"cannot list what {clone_url} publishes", timeout=300, stdin=subprocess.DEVNULL).stdout
    tips = sorted({line.split("\t", 1)[0] for line in listed.splitlines() if line.strip()})
    if any(not REVISION_RE.fullmatch(tip) for tip in tips):
        raise ReceiptRefusal(f"cannot parse what {clone_url} publishes")
    if not tips:
        return []
    present = _git(["cat-file", "--batch-check=%(objectname) %(objecttype)"], f"cannot read the objects of {checkout}",
                   cwd=checkout, environment=environment, input="".join(f"{tip}\n" for tip in tips)).stdout.splitlines()
    held = [line.split()[0] for line in present if line.split()[-1] in ("commit", "tag")]
    return ["--not", *held] if held else []


def _git(arguments: list[str], refusal: str, *, cwd: Path | None = None,
         environment: dict[str, str] | None = None, check: bool = True, **options) -> subprocess.CompletedProcess:
    """Git in a scrubbed throwaway home (the caller's environment when given); a failure to run is `refusal`.
    Without `cwd` it runs in that home, outside any checkout."""
    with tempfile.TemporaryDirectory(prefix="git-home-") as raw_home:
        try:
            return subprocess.run(["git", *arguments], cwd=cwd or raw_home, capture_output=True, text=True, check=check,
                                  env=environment or _scrubbed_git_environment(Path(raw_home)), **options)
        except (OSError, subprocess.CalledProcessError, subprocess.TimeoutExpired) as error:
            raise ReceiptRefusal(f"{refusal}: {error}") from None


def _public_listing_transport(clone_url: str, checkout: Path) -> str:
    """The address `git ls-remote` reads the public repository at; tests point it at a local stand-in."""
    return clone_url


def _approved_release_record(release: Path, *, checkout: Path) -> tuple[str, tuple[int, str, bool]]:
    """The public path and inventory entry of the record in `release`, proven the
    frontend release producer's own output for this checkout's contract."""

    try:
        verified = consumer.verify_release(release, authority_root=checkout)
        consumer.require_published(verified)
        publication = verified["source_publication"]
        if not isinstance(publication, dict):
            raise ValueError("its source publication is not a record")
        version = publication["release_version"]
        record = release / consumer.MANIFEST_NAME
        entry = (record.stat().st_size, sha256_file(record), False)
    except (OSError, ValueError, KeyError, TypeError) as error:
        raise ReceiptRefusal(f"the approved frontend release {release} is not a published release: {error}") from None
    path = f"releases/{version}/{consumer.MANIFEST_NAME}"
    if not is_public_release_record(path):
        raise ReceiptRefusal(f"the approved frontend release names no public record path: {path!r}")
    return path, entry


def compare_commit(*, candidate: Path, checkout: Path, approved_release: Path | None = None) -> str:
    """Before any push: the commit at `checkout` HEAD holds exactly the candidate,
    and every commit the push would add (reachable from HEAD, on no
    branch of the public `origin`) carries only its subject line: no body, so no
    co-author, generator or other trailer reaches the public history.

    The commit is read through `git archive`, so a file the public `.gitignore`
    kept out of the commit is seen as missing; the operator's Git configuration
    cannot change the bytes compared.

    `approved_release` is the one frontend release whose record this push may
    add (runbook P8): bit-identical to that release's own record, at the path
    it names, and on no branch of the public `origin` yet.
    """

    expected, _ = candidate_inventory(candidate.resolve())
    approved_record = None
    if approved_release is not None:
        approved_record, entry = _approved_release_record(approved_release, checkout=checkout)
        expected[approved_record] = entry
    name = accepted_repository().split("/", 1)[1]
    try:
        with tempfile.TemporaryDirectory(prefix="compare-home-") as raw_home:
            environment = archive_environment(checkout, _scrubbed_git_environment(Path(raw_home)))
            public = public_remote_exclusion(checkout, environment)
            revision = subprocess.run(
                ["git", "rev-parse", "HEAD"], cwd=checkout, capture_output=True,
                text=True, check=True, env=environment,
            ).stdout.strip()
            archive = subprocess.run(
                ["git", "-c", f"core.attributesFile={os.devnull}", "archive", "--format=tar.gz", f"--prefix={name}-{revision}/", "HEAD"],
                cwd=checkout, capture_output=True, check=True, env=environment,
            ).stdout
            published_record = approved_record is not None and bool(public) and subprocess.run(
                ["git", "log", "-1", "--format=%H", *public[1:], "--", approved_record],
                cwd=checkout, capture_output=True, text=True, check=True, env=environment,
            ).stdout.strip()
            # Raw metadata ignores mailmap aliases: privacy is about the bytes
            # actually stored in each commit that would become public.
            added = subprocess.run(
                ["git", "log", "-z", "--no-show-signature", "--format=%H%x00%ae%x00%ce%x00%B", "HEAD", *public],
                cwd=checkout, capture_output=True, text=True, check=True, env=environment,
            ).stdout.split("\0")
            touched = subprocess.run(
                ["git", "log", "-m", "-z", "--no-renames", "--no-abbrev", "--format=", "--raw", "HEAD", *public],
                cwd=checkout, capture_output=True, text=True, check=True, env=environment,
            ).stdout.split("\0")
            tip_entries = subprocess.run(
                ["git", "ls-tree", "-r", "-z", "HEAD"],
                cwd=checkout, capture_output=True, text=True, check=True, env=environment,
            ).stdout.split("\0")
    except (OSError, RuntimeError, subprocess.CalledProcessError) as error:
        raise ReceiptRefusal(f"cannot read the commit to be published: {error}") from None
    if published_record:
        raise ReceiptRefusal(f"the approved release record {approved_record} is already published")
    if added[-1:] != [""] or (len(added) - 1) % 4:
        raise ReceiptRefusal("cannot parse publication commit metadata")
    added.pop()
    for offset in range(0, len(added), 4):
        commit, author, committer, message = added[offset:offset + 4]
        if not REVISION_RE.fullmatch(commit):
            raise ReceiptRefusal("cannot parse publication commit identity")
        for role, email in (("author", author), ("committer", committer)):
            if not public_identity(role, email):
                raise ReceiptRefusal(f"commit to be published {commit} {role} must use a GitHub noreply identity")
        if "\n" in message.strip():
            raise ReceiptRefusal(
                f"commit to be published {commit.strip()} must carry only its subject line"
            )
    # Records may stay at the public tip (compare_inventories), but this push adds none
    # except the one the operator approved by naming its release.
    changes = list(zip(touched[0::2], touched[1::2]))
    if touched[-1:] != [""] or any(not change.startswith(":") or len(change.split()) != 5 for change, _path in changes):
        raise ReceiptRefusal("cannot parse publication commit changes")
    names = {path for _change, path in changes}
    added_records = sorted(path for path in names - set(expected) if is_public_release_record(path))
    if added_records:
        raise ReceiptRefusal(f"the commit to be published changes release records the approved candidate does "
                             f"not hold: {added_records[:20]}")
    compare_inventories(
        "commit to be published", expected,
        archive_inventory(archive, repository=accepted_repository(), revision=revision),
    )
    # The tip now equals the approved set, but a push publishes every commit: bytes
    # that only an earlier commit holds would become public without being approved.
    tip_blobs = {entry.split("\t", 1)[1]: entry.split("\t", 1)[0].split()[2] for entry in tip_entries if entry}
    unapproved = sorted({path for change, path in changes
                         if not change.endswith(" D") and tip_blobs.get(path) != change.split()[3]})
    if unapproved:
        raise ReceiptRefusal(f"an earlier commit to be published holds bytes the tip does not hold: {unapproved[:20]}; "
                             "publish one commit, or fetch what is already public")
    return revision


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    commands = parser.add_subparsers(dest="command", required=True)
    write = commands.add_parser("write", help="read the published revision back and write the receipt")
    write.add_argument("--repository-url", required=True)
    write.add_argument("--revision", required=True)
    write.add_argument("--candidate", type=Path, required=True)
    write.add_argument("--verified-tree-sha256", required=True,
                       help="the tree digest verify_publication_candidate printed for this candidate")
    write.add_argument("--release-version", required=True)
    write.add_argument("--output-dir", type=Path, required=True)
    write.add_argument("--checkout-dir", type=Path)
    write.add_argument("--clone-timeout", type=int, default=ANONYMOUS_CLONE_TIMEOUT_SECONDS,
                       help="seconds each anonymous git step may take (default %(default)s)")
    compare = commands.add_parser("compare", help="before pushing: the local commit equals the candidate")
    compare.add_argument("--candidate", type=Path, required=True)
    compare.add_argument("--checkout", type=Path, required=True)
    compare.add_argument("--approved-release", type=Path,
                         help="the frontend release directory whose record this push adds (runbook P8)")
    identities = commands.add_parser(
        "identities", help="before pushing: every commit not yet on a remote names a GitHub noreply identity")
    identities.add_argument("--checkout", type=Path, required=True)
    verify = commands.add_parser("verify", help="re-check a receipt anonymously")
    verify.add_argument("--receipt", type=Path, required=True)
    verify.add_argument("--revision", required=True)
    verify.add_argument("--evidence", type=Path)
    verify.add_argument("--checkout", type=Path)
    arguments = parser.parse_args(argv)
    try:
        if arguments.command == "write":
            require_repository_url(arguments.repository_url)
            result = produce_receipt(
                revision=arguments.revision, candidate=arguments.candidate,
                verified_tree_sha256=arguments.verified_tree_sha256,
                release_version=arguments.release_version, output_dir=arguments.output_dir,
                checkout_dir=arguments.checkout_dir, clone_timeout=arguments.clone_timeout,
            )
            print(f"PUBLICATION RECEIPT WRITTEN: {arguments.output_dir / RECEIPT_NAME}")
        elif arguments.command == "compare":
            revision = compare_commit(candidate=arguments.candidate, checkout=arguments.checkout,
                                      approved_release=arguments.approved_release)
            print(f"COMMIT EQUALS CANDIDATE: {revision}")
            return 0
        elif arguments.command == "identities":
            count = require_noreply_identities(
                arguments.checkout, "HEAD", *public_remote_exclusion(arguments.checkout))
            print(f"PUBLIC COMMIT IDENTITIES NOREPLY: {count} unpushed commit(s)")
            return 0
        else:
            result = verify_receipt(
                receipt_path=arguments.receipt, revision=arguments.revision,
                evidence_path=arguments.evidence, checkout=arguments.checkout,
            )
            print("PUBLICATION RECEIPT VERIFIED")
    except ReceiptRefusal as error:
        print(f"PUBLICATION RECEIPT REFUSED: {error}", file=sys.stderr)
        return 1
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
