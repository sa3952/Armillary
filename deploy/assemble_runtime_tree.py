#!/usr/bin/env python3
"""Copy into an empty directory only what the service runs on.

The runtime image is that directory on `FROM scratch`.  Debian packages are
copied together with their dpkg records (a status file holding only their
stanzas, and their .list and .md5sums files): without the records a scanner
would see no libc at all and report a clean image for that reason alone.
"""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import shutil


# Nothing here runs a program from a package, and iconv's converters are loaded
# only for charsets the service never names (C.UTF-8 needs none).
LEFT_OUT = ("/usr/bin/", "/usr/sbin/", "/usr/share/man/", "/usr/share/lintian/", "/usr/share/doc-base/")
LEFT_OUT_PARTS = ("gconv",)
PYTHON_TREES_LEFT_OUT = frozenset({"ensurepip", "idlelib", "site-packages", "test", "tkinter", "turtledemo"})
PYTHON_COMMANDS = ("python", "python3", "python3.15")
PYTHON_LIBRARY = "libpython3.15.so.1.0"
ACCOUNTS = {
    "/etc/passwd": "root:x:0:0:root:/nonexistent:/nonexistent\nastrology:x:10001:10001::/nonexistent:/nonexistent\n",
    "/etc/group": "root:x:0:\nastrology:x:10001:\n",
}


class AssemblyFailure(RuntimeError):
    pass


def _inside(root: Path, path: str) -> Path:
    return root / path.lstrip("/")


def _copy_entry(source_root: Path, destination_root: Path, path: str) -> None:
    """One file or symlink, its parent directories keeping their modes."""
    source = _inside(source_root, path)
    target = _inside(destination_root, path)
    missing = []
    parent = target.parent
    while not parent.exists() and parent != destination_root:
        missing.append(parent)
        parent = parent.parent
    for directory in reversed(missing):
        directory.mkdir()
        shutil.copystat(_inside(source_root, "/" + str(directory.relative_to(destination_root))), directory)
    shutil.copy2(source, target, follow_symlinks=False)


def package_stanzas(status: str) -> dict[str, str]:
    """Each package's stanza of a dpkg status file, installed packages only."""
    stanzas = {}
    for stanza in status.split("\n\n"):
        fields = dict(line.split(": ", 1) for line in stanza.splitlines() if ": " in line and line[0] != " ")
        if fields.get("Status") == "install ok installed" and "Package" in fields:
            stanzas[fields["Package"]] = stanza.strip("\n")
    return stanzas


def _record(info: Path, package: str, suffix: str) -> Path:
    for name in (f"{package}{suffix}", *(path.name for path in info.glob(f"{package}:*{suffix}"))):
        if (info / name).is_file():
            return info / name
    raise AssemblyFailure(f"package {package} has no {suffix} record")


def _kept_package_file(path: str, package: str) -> bool:
    if path.startswith("/usr/share/doc/"):
        return path == f"/usr/share/doc/{package}/copyright"
    return not path.startswith(LEFT_OUT) and not set(LEFT_OUT_PARTS) & set(path.split("/"))


def copy_packages(source: Path, destination: Path, packages: dict[str, dict[str, list[str]]]) -> None:
    info = source / "var/lib/dpkg/info"
    stanzas = package_stanzas((source / "var/lib/dpkg/status").read_text(encoding="utf-8"))
    absent = sorted(set(packages) - set(stanzas))
    if absent:
        raise AssemblyFailure(f"packages are not installed in the base: {absent}")
    (destination / "var/lib/dpkg/info").mkdir(parents=True)
    (destination / "var/lib/dpkg/status").write_text(
        "\n\n".join(stanzas[name] for name in sorted(packages)) + "\n", encoding="utf-8")
    for package, rules in sorted(packages.items()):
        listed = _record(info, package, ".list")
        shutil.copy2(listed, destination / "var/lib/dpkg/info" / listed.name)
        sums = _record(info, package, ".md5sums")
        shutil.copy2(sums, destination / "var/lib/dpkg/info" / sums.name)
        only = rules.get("only")
        for path in listed.read_text(encoding="utf-8").splitlines():
            entry = _inside(source, path)
            if entry.is_dir() and not entry.is_symlink():
                continue
            if only is not None and path not in only and path != f"/usr/share/doc/{package}/copyright":
                continue
            if _kept_package_file(path, package):
                if not entry.is_symlink() and not entry.exists():
                    raise AssemblyFailure(f"{package} lists {path}, which the base does not hold")
                _copy_entry(source, destination, path)
        for path in only or ():
            if not os.path.lexists(_inside(destination, path)):
                raise AssemblyFailure(f"{package} does not provide {path}")


def copy_python(source: Path, destination: Path, extensions_left_out: set[str]) -> None:
    for command in PYTHON_COMMANDS:
        _copy_entry(source, destination, f"/usr/local/bin/{command}")
    _copy_entry(source, destination, f"/usr/local/lib/{PYTHON_LIBRARY}")
    library = source / "usr/local/lib/python3.15"
    for directory, subdirectories, files in os.walk(library):
        relative = Path(directory).relative_to(library)
        if relative == Path("."):
            subdirectories[:] = [name for name in subdirectories
                                 if name not in PYTHON_TREES_LEFT_OUT and not name.startswith("config-")]
        for name in files:
            if Path(directory).name == "lib-dynload" and name.split(".", 1)[0] in extensions_left_out:
                continue
            _copy_entry(source, destination, f"/usr/local/lib/python3.15/{relative / name}")
    for tree in ("/opt/venv", "/opt/pycache"):
        shutil.copytree(_inside(source, tree), _inside(destination, tree), symlinks=True)
        shutil.copystat(_inside(source, "/opt"), destination / "opt")


def assemble(source: Path, destination: Path, manifest: dict) -> None:
    if destination.exists() and any(destination.iterdir()):
        raise AssemblyFailure(f"{destination} is not empty")
    destination.mkdir(parents=True, exist_ok=True)
    # /lib64 holds the path every dynamic executable names for its loader.
    for link in ("bin", "lib", "lib64", "sbin"):
        if not (source / link).is_symlink():
            raise AssemblyFailure(f"/{link} of the base is not the merged-/usr link")
        os.symlink(os.readlink(source / link), destination / link)
    copy_packages(source, destination, manifest["packages"])
    copy_python(source, destination, set(manifest["python_extensions_left_out"]))
    (destination / "etc").mkdir(exist_ok=True)
    for path, content in ACCOUNTS.items():
        _inside(destination, path).write_text(content, encoding="utf-8")
        _inside(destination, path).chmod(0o644)
    for path in ("tmp", "var/tmp"):
        (destination / path).mkdir(parents=True, exist_ok=True)
        (destination / path).chmod(0o1777)
    for directory, _subdirectories, files in os.walk(destination):
        for name in files:
            path = Path(directory) / name
            if not path.is_symlink() and path.stat().st_mode & 0o6000:
                raise AssemblyFailure(f"setuid or setgid file in the runtime tree: {path}")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--source", type=Path, default=Path("/"))
    parser.add_argument("--destination", type=Path, required=True)
    parser.add_argument("--manifest", type=Path, required=True)
    args = parser.parse_args()
    assemble(args.source, args.destination, json.loads(args.manifest.read_text(encoding="utf-8")))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
