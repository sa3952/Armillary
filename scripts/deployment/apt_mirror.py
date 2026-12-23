#!/usr/bin/env python3
"""A local partial mirror of the pinned apt snapshots, for builds while the snapshot sites are down.

deploy/Dockerfile installs from snapshot.debian.org (``DEBIAN_SNAPSHOT``) and
the private Linux gate image from snapshot.ubuntu.com (``UBUNTU_SNAPSHOT``).
Each apt RUN bind-mounts the stage ``apt-mirror`` at ``/apt-mirror``; that
stage is an empty ``scratch`` unless the build names a context for it
(``--build-context apt-mirror=<mirror>``).  When ``/apt-mirror/<host>`` exists
the RUN points the sources at ``file:/apt-mirror/<host>/`` for its apt calls
and puts the https URI back before the layer is committed, so the sources
file, the apt command lines and the installed files are the same either way.
apt still checks the original InRelease against the Signed-By keyring, and the
Valid-Until handling is the Dockerfile's own (its command line is unchanged).

How the mirror is made: ``capture`` reads an apt state export - ``lists/``
(apt's /var/lib/apt/lists: the InRelease verbatim, the indexes as fetched) and
``archives/`` (the .deb files) - which ``docker buildx build --target
apt-capture --output type=local,dest=<dir>`` writes from the Dockerfile's
capture stage.  That stage repeats the stage's sources rewrite and runs the
same installs with ``--download-only``, so apt resolves the same package set
from the same base and keeps what it fetched.  Capturing what apt itself
fetched is simpler and safer than re-resolving the package set here: nothing
re-implements apt's resolver, and every file is apt's own download, placed
back at the URL path it came from (apt's list file names are those paths with
``/`` written as ``_``; a .deb goes to the ``Filename`` its Packages entry
names, found by SHA-256).  Capturing inside the release stages instead would
change the image (apt logs, the build history) and the base images' docker-clean
deletes the .deb files after an install.

``MANIFEST.json`` records the SHA-256 and size of every file; ``verify``
refuses a mirror whose files differ from it, an index whose hash is not the
one its InRelease lists, or a .deb no Packages index names at that path.
The manifest protects the copy; apt's signature check stays the trust anchor.

Usage:
    apt_mirror.py capture --export DIR --mirror DIR
    apt_mirror.py verify --mirror DIR
"""
from __future__ import annotations

import argparse
import bz2
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
import gzip
import hashlib
import json
import lzma
from pathlib import Path
import re
import shutil
import sys
from urllib.parse import unquote

MANIFEST = "MANIFEST.json"
SCHEMA = "armillary-apt-mirror-v1"
SNAPSHOT_HOSTS = ("snapshot.debian.org", "snapshot.ubuntu.com")
_DECOMPRESS = {".gz": gzip.decompress, ".xz": lzma.decompress, ".bz2": bz2.decompress, "": lambda data: data}
_RELEASE_NAMES = ("InRelease", "Release", "Release.gpg")


class MirrorRefusal(Exception):
    """The export or the mirror is not a faithful copy of what apt fetched."""


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def list_path(name: str) -> str:
    """The URL path (host first) an apt list file was fetched from."""
    return unquote(name.replace("_", "/"))


def split_dists(url_path: str) -> tuple[str, str, str]:
    """(archive base, suite, path within the suite) of a dists/ URL path."""
    base, sep, rest = url_path.partition("/dists/")
    suite, _, inner = rest.partition("/")
    if not sep or not suite or not inner:
        raise MirrorRefusal(f"not a dists/ path: {url_path}")
    return base, suite, inner


def release_body(text: str) -> str:
    """The signed text of an InRelease (or a plain Release) - not verified here; apt does that."""
    if text.startswith("-----BEGIN PGP SIGNED MESSAGE-----"):
        body = text.split("\n\n", 1)[1].split("-----BEGIN PGP SIGNATURE-----", 1)[0]
        return "\n".join(line[2:] if line.startswith("- ") else line for line in body.splitlines())
    return text


def release_sha256(text: str) -> dict[str, tuple[str, int]]:
    """path -> (sha256, size) from a Release's SHA256 field."""
    entries: dict[str, tuple[str, int]] = {}
    in_field = False
    for line in release_body(text).splitlines():
        if not line.startswith(" "):
            in_field = line.strip() == "SHA256:"
            continue
        if in_field:
            digest, size, path = line.split()
            entries[path] = (digest, int(size))
    return entries


def valid_until(text: str) -> str | None:
    match = re.search(r"^Valid-Until: (.+)$", release_body(text), re.M)
    return match.group(1).strip() if match else None


def packages_filenames(data: bytes) -> dict[str, str]:
    """sha256 -> Filename from a Packages index."""
    found: dict[str, str] = {}
    for paragraph in data.decode("utf-8").split("\n\n"):
        fields = dict(re.findall(r"^(Filename|SHA256): (\S+)$", paragraph, re.M))
        if "Filename" in fields and "SHA256" in fields:
            found[fields["SHA256"]] = fields["Filename"]
    return found


def _index_kind(inner: str) -> tuple[str, str] | None:
    """('Packages', extension) for a Packages index path, else None."""
    match = re.fullmatch(r"(?:.*/)?Packages(\.gz|\.xz|\.bz2|)", inner)
    return ("Packages", match.group(1)) if match else None


def _inside(mirror: Path, relative: str) -> Path:
    """`mirror`/`relative`, refused when the path would leave the mirror."""
    parts = relative.split("/")
    if relative.startswith("/") or any(part in ("", ".", "..") for part in parts):
        raise MirrorRefusal(f"unsafe mirror path: {relative}")
    target = mirror / relative
    if not target.resolve().is_relative_to(mirror.resolve()):
        raise MirrorRefusal(f"unsafe mirror path: {relative}")
    return target


_SNAPSHOT_STAMP = re.compile(r"/(\d{8}T\d{6}Z)/")


def check_release_date(relative: str, text: str) -> None:
    """A snapshot's InRelease cannot be dated after the snapshot it sits under.

    This catches a newer archive state placed under an older snapshot path;
    an older one under a newer path is only caught by the manifest digest the
    build receipt records."""
    stamp = _SNAPSHOT_STAMP.search("/" + relative)
    match = re.search(r"^Date: (.+)$", release_body(text), re.M)
    if stamp is None or match is None:
        raise MirrorRefusal(f"{relative}: no snapshot date in the path or no Date in the release file")
    snapshot = datetime.strptime(stamp.group(1), "%Y%m%dT%H%M%SZ").replace(tzinfo=timezone.utc)
    try:
        dated = parsedate_to_datetime(match.group(1).strip())
    except (TypeError, ValueError):
        raise MirrorRefusal(f"{relative}: unreadable Date") from None
    if dated.tzinfo is None or dated > snapshot:
        raise MirrorRefusal(f"{relative} is dated {match.group(1).strip()}, after its snapshot {stamp.group(1)}")


def _place(source: Path, mirror: Path, relative: str) -> None:
    target = _inside(mirror, relative)
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists() and sha256(target) != sha256(source):
        raise MirrorRefusal(f"two different files for {relative}")
    shutil.copyfile(source, target)


def capture(export: Path, mirror: Path) -> dict:
    """Lay the export out as a partial mirror of the snapshot paths and write its manifest."""
    lists, archives = export / "lists", export / "archives"
    if not lists.is_dir() or not archives.is_dir():
        raise MirrorRefusal("the export has no lists/ or archives/")
    files = {path.name: path for path in lists.iterdir() if path.is_file() and "_dists_" in path.name}
    releases: dict[tuple[str, str], dict[str, tuple[str, int]]] = {}
    valid: dict[str, str | None] = {}
    for name, path in sorted(files.items()):
        base, suite, inner = split_dists(list_path(name))
        if base.split("/", 1)[0] not in SNAPSHOT_HOSTS:
            raise MirrorRefusal(f"{name} is not from a snapshot site")
        if inner in _RELEASE_NAMES:
            _place(path, mirror, f"{base}/dists/{suite}/{inner}")
            if inner != "Release.gpg":
                text = path.read_text(encoding="utf-8")
                check_release_date(f"{base}/dists/{suite}/{inner}", text)
                releases[(base, suite)] = release_sha256(text)
                valid[f"{base}/dists/{suite}"] = valid_until(text)
    debs: dict[str, tuple[str, str]] = {}
    for name, path in sorted(files.items()):
        base, suite, inner = split_dists(list_path(name))
        if inner in _RELEASE_NAMES:
            continue
        listed = releases.get((base, suite), {})
        digest = sha256(path)
        if listed.get(inner, (None,))[0] != digest:
            raise MirrorRefusal(f"{name} is not the index its InRelease lists (recompressed or altered)")
        _place(path, mirror, f"{base}/dists/{suite}/{inner}")
        # Releases with Acquire-By-Hash are read by hash first.
        _place(path, mirror, f"{base}/dists/{suite}/{inner.rsplit('/', 1)[0]}/by-hash/SHA256/{digest}"
               if "/" in inner else f"{base}/dists/{suite}/by-hash/SHA256/{digest}")
        kind = _index_kind(inner)
        if kind:
            for deb_digest, filename in packages_filenames(_DECOMPRESS[kind[1]](path.read_bytes())).items():
                debs[deb_digest] = (base, filename)
    for path in sorted(archives.glob("*.deb")):
        digest = sha256(path)
        if digest not in debs:
            raise MirrorRefusal(f"{path.name} is in no captured Packages index")
        base, filename = debs[digest]
        _place(path, mirror, f"{base}/{filename}")
    manifest = {
        "schema": SCHEMA,
        "valid_until": valid,
        "files": {
            path.relative_to(mirror).as_posix(): {"sha256": sha256(path), "size": path.stat().st_size}
            for path in sorted(mirror.rglob("*")) if path.is_file() and path.name != MANIFEST
        },
    }
    (mirror / MANIFEST).write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    verify(mirror)
    return manifest


def verify(mirror: Path) -> dict:
    """Refuse a mirror that differs from its manifest or whose chain InRelease -> index -> .deb breaks."""
    try:
        manifest = json.loads((mirror / MANIFEST).read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise MirrorRefusal(f"no readable {MANIFEST}: {error}") from None
    if manifest.get("schema") != SCHEMA:
        raise MirrorRefusal("unknown manifest schema")
    recorded: dict[str, dict] = manifest["files"]
    if any(path.is_symlink() for path in mirror.rglob("*")):
        raise MirrorRefusal("the mirror holds a symbolic link")
    for relative in recorded:
        _inside(mirror, relative)
        if not ("/dists/" in relative or relative.endswith(".deb")):
            raise MirrorRefusal(f"{relative} is neither a dists/ file nor a package")
    present = {path.relative_to(mirror).as_posix() for path in mirror.rglob("*")
               if path.is_file() and path.name != MANIFEST}
    if present != set(recorded):
        raise MirrorRefusal(f"files differ from the manifest: {sorted(present ^ set(recorded))}")
    for relative, entry in recorded.items():
        path = mirror / relative
        if sha256(path) != entry["sha256"] or path.stat().st_size != entry["size"]:
            raise MirrorRefusal(f"{relative} does not match the manifest")
    releases: dict[tuple[str, str], dict[str, tuple[str, int]]] = {}
    for relative in recorded:
        if relative.endswith(("/InRelease", "/Release")) and "/dists/" in relative:
            base, suite, _ = split_dists(relative)
            text = (mirror / relative).read_text(encoding="utf-8")
            check_release_date(relative, text)
            releases[(base, suite)] = release_sha256(text)
    debs: dict[str, str] = {}
    for relative, entry in recorded.items():
        if "/dists/" not in relative:
            continue
        base, suite, inner = split_dists(relative)
        if inner in _RELEASE_NAMES:
            continue
        listed = releases.get((base, suite), {})
        if "/by-hash/SHA256/" in inner:
            if inner.rsplit("/", 1)[1] != entry["sha256"] or entry["sha256"] not in {d for d, _ in listed.values()}:
                raise MirrorRefusal(f"{relative} is not an index its InRelease lists")
            continue
        if listed.get(inner, (None,))[0] != entry["sha256"]:
            raise MirrorRefusal(f"{relative} is not the index its InRelease lists")
        kind = _index_kind(inner)
        if kind:
            for digest, filename in packages_filenames(_DECOMPRESS[kind[1]]((mirror / relative).read_bytes())).items():
                debs[f"{base}/{filename}"] = digest
    for relative, entry in recorded.items():
        if relative.endswith(".deb") and debs.get(relative) != entry["sha256"]:
            raise MirrorRefusal(f"{relative} is not the package its Packages index names")
    return manifest


def manifest_digest(mirror: Path) -> str:
    """The SHA-256 of a verified mirror's manifest, for build evidence."""
    verify(mirror)
    return sha256(mirror / MANIFEST)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    commands = parser.add_subparsers(dest="command", required=True)
    capturing = commands.add_parser("capture", help="lay an apt-capture export out as a mirror")
    capturing.add_argument("--export", type=Path, required=True)
    capturing.add_argument("--mirror", type=Path, required=True)
    checking = commands.add_parser("verify", help="check a mirror against its manifest and InRelease")
    checking.add_argument("--mirror", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        if args.command == "capture":
            if args.mirror.exists() and any(args.mirror.iterdir()):
                raise MirrorRefusal("the mirror directory is not empty")
            manifest = capture(args.export, args.mirror)
        else:
            manifest = verify(args.mirror)
    except (MirrorRefusal, OSError, ValueError, KeyError) as error:
        print(f"APT MIRROR REFUSED: {error}", file=sys.stderr)
        return 1
    print(f"APT MIRROR OK files={len(manifest['files'])} manifest_sha256={sha256(args.mirror / MANIFEST)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
