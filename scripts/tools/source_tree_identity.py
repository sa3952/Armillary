"""Source-tree identity for the delivery and publication tools.

`observe_source_tree` digests a tree: in a Git checkout its maintained paths
(tracked plus untracked, not ignored) with their bytes, symlink targets and
executable bits, and the index; in a checkout without `.git`, the published
tree against its PUBLICATION_FILES.json (`observe_publication_tree`).  The
public tree's verify_delivery is its consumer.

The mutation gate (`make mutation`, private) does not use that
identity: it takes only the path list, `maintained_source_paths`, and copies
those paths from the working tree as it is, dirty or not; only its `--receipt`
mode requires a clean checkout and names its revision.
"""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import tarfile
import tempfile

from scripts.tools.git import git


# A public release record, `releases/<release version>/frontend-release.json`,
# is committed to the public repository after the source revision it describes
# (runbook: the frontend release receipt is published with every release).  It
# is never part of an exported candidate and so never in PUBLICATION_FILES.json.
# Every comparison of a public tree against that inventory accepts these paths
# as additions, and only these, so the records of earlier releases stay at the
# tip of the default branch.  The version segment is the receipt consumer's
# RELEASE_VERSION_RE (scripts/deployment/frontend_release.py); a test keeps them equal.
PUBLIC_RELEASE_RECORD = re.compile(r"releases/[A-Za-z0-9][A-Za-z0-9._-]{0,63}/frontend-release\.json")


def is_public_release_record(relative: str) -> bool:
    return PUBLIC_RELEASE_RECORD.fullmatch(relative) is not None


@dataclass(frozen=True)
class SourceTreeIdentity:
    paths: tuple[str, ...]
    content_sha256: str
    index_sha256: str


# PUBLICATION_FILES.json format: every published file's path, size, SHA-256 and
# Git executable bit.  Its own SHA-256 is the candidate digest an operator
# approves, so it names everything Git publishes for a file and nothing Git
# drops (other permission bits, directories).
PUBLICATION_INVENTORY_SCHEMA = 2


def git_executable(mode: int) -> bool:
    """The executable bit as Git records it (100755 when the owner may execute)."""
    return bool(mode & stat.S_IXUSR)


def sha256_file(path: Path) -> str:
    with path.open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


def maintained_source_paths(root: Path) -> tuple[str, ...]:
    output = git(root, "ls-files", "-z", "--cached", "--others", "--exclude-standard", text=False)
    paths = tuple(sorted(raw.decode("utf-8") for raw in output.split(b"\0") if raw))
    if not paths:
        raise RuntimeError("maintained source universe is empty")
    return paths


def _is_bytecode_cache(relative: Path, mode: int) -> bool:
    """A `__pycache__` directory, or a compiled module directly inside one.

    CPython writes these into the checkout a reader verifies (the documented
    `python -m scripts.deployment.frontend_release recompute` imports its
    modules from there); they are never published, so they are not part of the
    published file set.  Anything else, a stray `.pyc` beside the sources or
    another file inside `__pycache__` included, still is.
    """
    if relative.name == "__pycache__" and stat.S_ISDIR(mode):
        return True
    return (
        stat.S_ISREG(mode)
        and relative.parent.name == "__pycache__"
        and relative.suffix == ".pyc"
    )


def observe_publication_tree(root: Path) -> SourceTreeIdentity:
    manifest_path = root / "PUBLICATION_FILES.json"
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise RuntimeError(f"cannot read publication identity: {error}") from None
    entries = manifest.get("files") if isinstance(manifest, dict) else None
    if (
        not isinstance(manifest, dict)
        or manifest.get("schema_version") != PUBLICATION_INVENTORY_SCHEMA
        or manifest.get("hash_algorithm") != "sha256"
        or not isinstance(entries, list)
        or not entries
    ):
        raise RuntimeError("invalid publication identity")
    # The inventory names every other file's executable bit; its own is fixed.
    if git_executable(manifest_path.lstat().st_mode):
        raise RuntimeError("publication file mode changed: PUBLICATION_FILES.json")
    expected: dict[str, tuple[int, str, bool]] = {}
    for entry in entries:
        relative = Path(str(entry.get("path", ""))) if isinstance(entry, dict) else Path()
        size = entry.get("size_bytes") if isinstance(entry, dict) else None
        digest = entry.get("sha256") if isinstance(entry, dict) else None
        executable = entry.get("executable") if isinstance(entry, dict) else None
        rendered = relative.as_posix()
        if (
            relative.is_absolute()
            or ".." in relative.parts
            or not relative.parts
            or rendered in expected
            or type(size) is not int
            or size < 0
            or not isinstance(digest, str)
            or len(digest) != 64
            or any(character not in "0123456789abcdef" for character in digest)
            or type(executable) is not bool
        ):
            raise RuntimeError("invalid publication file entry")
        expected[rendered] = (size, digest, executable)
    actual: dict[str, Path] = {}
    directories: set[str] = set()
    release_records: set[str] = set()
    for path in root.rglob("*"):
        relative = path.relative_to(root)
        if relative.parts[0] == ".git" or path == manifest_path:
            continue
        mode = path.lstat().st_mode
        rendered = relative.as_posix()
        if _is_bytecode_cache(relative, mode):
            continue
        if stat.S_ISDIR(mode):
            directories.add(rendered)
        elif stat.S_ISREG(mode):
            if rendered not in expected and is_public_release_record(rendered):
                release_records.add(rendered)
                continue
            actual[rendered] = path
        else:
            raise RuntimeError(f"unsupported publication object: {rendered}")

    def parents(names: set[str] | dict[str, Path]) -> set[str]:
        return {
            parent.as_posix()
            for relative_name in names
            for parent in Path(relative_name).parents
            if parent != Path(".")
        }

    implied_directories = parents(actual)
    if directories != implied_directories | parents(release_records):
        raise RuntimeError("publication directory identity changed")
    # Release records and the directories only they imply stay outside the
    # identity: it names the published source, not the records added after it.
    directories = implied_directories
    if set(actual) != set(expected):
        raise RuntimeError("publication file set changed")
    content = hashlib.sha256()
    for relative_name in sorted(directories):
        target = root / relative_name
        content.update(relative_name.encode("utf-8"))
        content.update(b"\0directory\0")
        content.update(f"{stat.S_IMODE(target.lstat().st_mode):04o}".encode("ascii"))
        content.update(b"\0")
    for relative_name in sorted(expected):
        target = actual[relative_name]
        size, digest, executable = expected[relative_name]
        observed = hashlib.sha256(target.read_bytes()).hexdigest()
        if target.stat().st_size != size or observed != digest:
            raise RuntimeError(f"publication file changed: {relative_name}")
        if git_executable(target.lstat().st_mode) is not executable:
            raise RuntimeError(f"publication file mode changed: {relative_name}")
        content.update(relative_name.encode("utf-8"))
        content.update(b"\0")
        content.update(b"file\0")
        content.update(f"{stat.S_IMODE(target.lstat().st_mode):04o}".encode("ascii"))
        content.update(b"\0")
        content.update(bytes.fromhex(observed))
    paths = tuple(sorted({*directories, *actual, manifest_path.name}))
    return SourceTreeIdentity(
        paths, content.hexdigest(), hashlib.sha256(manifest_path.read_bytes()).hexdigest()
    )


def observe_source_tree(root: Path) -> SourceTreeIdentity:
    if not (root / ".git").exists():
        return observe_publication_tree(root)
    indexed_paths = maintained_source_paths(root)
    paths = tuple(
        relative for relative in indexed_paths if (root / relative).exists() or (root / relative).is_symlink()
    )
    content = hashlib.sha256()
    for relative in paths:
        relative_path = Path(relative)
        if relative_path.is_absolute() or ".." in relative_path.parts:
            raise RuntimeError(f"unsafe maintained source path: {relative!r}")
        source = root / relative_path
        mode = source.lstat().st_mode
        content.update(relative.encode("utf-8"))
        content.update(b"\0")
        if stat.S_ISLNK(mode):
            content.update(b"symlink\0")
            content.update(os.readlink(source).encode("utf-8"))
        elif stat.S_ISREG(mode):
            content.update(b"executable\0" if git_executable(mode) else b"regular\0")
            content.update(source.read_bytes())
        else:
            raise RuntimeError(f"unsupported maintained source type: {relative!r}")
        content.update(b"\n")
    index = hashlib.sha256(git(root, "ls-files", "-s", "-z", text=False)).hexdigest()
    return SourceTreeIdentity(paths, content.hexdigest(), index)


def archive_environment(root: Path, environment: dict[str, str] | None = None) -> dict[str, str]:
    """Use committed attributes only, refusing unrecorded repository overrides."""
    from scripts.tools.child_environment import without_tool_control
    inherited = without_tool_control(environment)
    inherited.pop("GIT_ATTR_SOURCE", None)
    inherited.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull,
                     GIT_ATTR_NOSYSTEM="1", GIT_NO_REPLACE_OBJECTS="1")
    raw = git(root, "rev-parse", "--git-path", "info/attributes", env=inherited).strip()
    attributes = Path(raw)
    if not attributes.is_absolute():
        attributes = root / attributes
    if attributes.exists() or attributes.is_symlink():
        if not attributes.is_file() or attributes.is_symlink():
            raise RuntimeError("repository-local archive attributes are not a regular file")
        try:
            lines = attributes.read_text(encoding="utf-8").splitlines()
        except (OSError, UnicodeError):
            raise RuntimeError("repository-local archive attributes cannot be read") from None
        if any(line.strip(" \t\r\n") and not line.lstrip(" \t").startswith("#") for line in lines):
            raise RuntimeError("repository-local archive attributes must be removed before publication")
    return inherited


def materialize_git_snapshot(
    root: Path, revision: str, destination: Path, paths: tuple[str, ...] = ()
) -> Path:
    """Extract `revision` (optionally only `paths` of it) from Git's object store."""
    environment = archive_environment(root)
    destination.mkdir(parents=True)
    # Git's own error goes to a file, not a pipe: nothing reads it while the archive streams, so a
    # pipe could fill and stall git.  It is kept so a failure says why git stopped.
    with tempfile.TemporaryFile() as errors:
        process = subprocess.Popen(
            ["git", "-c", f"core.attributesFile={os.devnull}", "archive", "--format=tar", revision, *(("--", *paths) if paths else ())],
            cwd=root,
            env=environment,
            stdout=subprocess.PIPE,
            stderr=errors,
        )
        if process.stdout is None:
            raise RuntimeError("cannot read Git archive")
        try:
            with tarfile.open(fileobj=process.stdout, mode="r|") as archive:
                archive.extractall(destination, filter="data")
        finally:
            process.stdout.close()
        status = process.wait()
        if status != 0:
            errors.seek(0)
            detail = errors.read(4096).decode("utf-8", "replace").strip()
            raise RuntimeError(f"cannot materialize exact Git snapshot (git archive exit {status}): {detail}")
    return destination
