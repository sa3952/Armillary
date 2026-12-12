#!/usr/bin/env python3
"""List the UTC-offset changes between two tz database builds for the zones charts use.

Report-only maintainer tool: it exits 0 whatever it finds (1 only for bad input)
and is wired into no gate.  Run it when the tz database is updated, with the
previous and the new zoneinfo directory (each holding compiled TZif files, e.g.
``/usr/share/zoneinfo`` or an unpacked ``tzdata/zoneinfo``).

The zones compared are derived from the shipped place catalogue, not invented:
every zone of Taiwan, Hong Kong and Macau, plus every zone carried by the
``--top-places`` most populous catalogue rows (the common birthplaces).
``--zone`` adds more.  Asia/Taipei always comes first.

For each zone the offset, DST flag and abbreviation are sampled daily from 1900
to ten years ahead and every change is recorded; a change present in only one
build, or present in both with another offset, flag or abbreviation, is printed
as ``zone  instant(UTC)  old -> new``.  A zone missing from one build is listed.
Two changes closer than a day are not told apart, which no tz rule produces.

The first output line says ``HOME ZONES DIFFER: ...`` naming the Taiwan, Hong Kong
or Macau zones with a difference, or ``home zones unchanged``; a release reader
looks at that line first.

``--ignore-dst-flag`` compares the UTC offset only (flag and abbreviation are
dropped, as abbreviations follow the same notation choices), so builds that
spell the same civil time differently, such as the rearguard and vanguard
negative-DST notation of Europe/Dublin, show no difference.

``--old-image`` and ``--new-image`` take image IDs and copy each image's
``/usr/share/zoneinfo`` out of a created, never started container (the same code
Gate D uses) instead of ``--old``/``--new``.
"""

from __future__ import annotations

import argparse
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
from typing import cast
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[2]
CATALOG = ROOT / "backend" / "place_data" / "places.sqlite3"
FIRST_ZONE = "Asia/Taipei"
HOME_COUNTRIES = ("TW", "HK", "MO")
START = datetime(1900, 1, 1, tzinfo=timezone.utc)

State = tuple[int, bool, str]  # utc offset seconds, dst, abbreviation


def catalog_zones(catalog: Path, top_places: int) -> list[str]:
    with sqlite3.connect(f"file:{catalog}?mode=ro", uri=True) as db:
        zones = set()
        for country in HOME_COUNTRIES:
            rows = db.execute("SELECT DISTINCT timezone FROM places WHERE country_code = ?", (country,))
            zones |= {row[0] for row in rows}
        rows = db.execute(
            "SELECT DISTINCT timezone FROM (SELECT timezone FROM places ORDER BY population DESC, rowid LIMIT ?)",
            (top_places,))
        zones |= {row[0] for row in rows}
    return [FIRST_ZONE] + sorted(zones - {FIRST_ZONE})


_IGNORE_DST_FLAG = False


def _state(zone: ZoneInfo, instant: datetime) -> State:
    # An aware instant in a ZoneInfo always has an offset.
    offset = cast(timedelta, zone.utcoffset(instant))
    if _IGNORE_DST_FLAG:
        return (int(offset.total_seconds()), False, "")
    return (int(offset.total_seconds()), bool(zone.dst(instant)), zone.tzname(instant) or "")


def _refine(zone: ZoneInfo, low: datetime, high: datetime, before: State) -> datetime:
    """The first whole second in (low, high] whose state differs from ``before``."""
    while (high - low).total_seconds() > 1:
        middle = low + (high - low) / 2
        middle = middle.replace(microsecond=0)
        if middle <= low:
            break
        if _state(zone, middle) == before:
            low = middle
        else:
            high = middle
    return high


def changes(zone: ZoneInfo, until: datetime) -> dict[datetime, tuple[State, State]]:
    found: dict[datetime, tuple[State, State]] = {}
    previous_time, previous = START, _state(zone, START)
    found[START] = (previous, previous)  # the 1900 state itself, so a changed LMT shows
    day = START
    while day < until:
        day += timedelta(days=1)
        current = _state(zone, day)
        if current != previous:
            found[_refine(zone, previous_time, day, previous)] = (previous, current)
        previous_time, previous = day, current
    return found


def _fmt(state: State | None) -> str:
    if state is None:
        return "(none)"
    offset, dst, abbreviation = state
    sign = "+" if offset >= 0 else "-"
    hours, rest = divmod(abs(offset), 3600)
    clock = f"{sign}{hours:02d}:{rest // 60:02d}" + (f":{rest % 60:02d}" if rest % 60 else "")
    return f"{clock} {abbreviation}{' DST' if dst else ''}".rstrip()


def load(directory: Path, name: str) -> ZoneInfo | None:
    path = directory / name
    if not path.is_file():
        return None
    with path.open("rb") as handle:
        return ZoneInfo.from_file(handle, key=name)


def compare(old_dir: Path, new_dir: Path, zones: list[str], until: datetime,
            ignore_dst_flag: bool = False) -> tuple[list[str], list[str]]:
    """(lines of differences, names of zones that differ)."""
    global _IGNORE_DST_FLAG
    _IGNORE_DST_FLAG = ignore_dst_flag
    try:
        return _compare(old_dir, new_dir, zones, until)
    finally:
        _IGNORE_DST_FLAG = False


def home_zones(catalog: Path) -> set[str]:
    with sqlite3.connect(f"file:{catalog}?mode=ro", uri=True) as db:
        zones = {FIRST_ZONE}
        for country in HOME_COUNTRIES:
            rows = db.execute("SELECT DISTINCT timezone FROM places WHERE country_code = ?", (country,))
            zones |= {row[0] for row in rows}
        return zones


def home_line(differing: list[str], home: set[str]) -> str:
    hit = [name for name in differing if name in home]
    return f"HOME ZONES DIFFER: {', '.join(hit)}" if hit else "home zones unchanged"


def _compare(old_dir: Path, new_dir: Path, zones: list[str], until: datetime) -> tuple[list[str], list[str]]:
    lines: list[str] = []
    differing: list[str] = []
    for name in zones:
        old_zone, new_zone = load(old_dir, name), load(new_dir, name)
        if old_zone is None or new_zone is None:
            lines.append(f"{name}  missing from {'old' if old_zone is None else 'new'} build")
            differing.append(name)
            continue
        old, new = changes(old_zone, until), changes(new_zone, until)
        rows = []
        for instant in sorted(old.keys() | new.keys()):
            before = old[instant][1] if instant in old else None
            after = new[instant][1] if instant in new else None
            if before != after:
                rows.append(f"{name}  {instant:%Y-%m-%d %H:%M:%S}Z  {_fmt(before)} -> {_fmt(after)}")
        if rows:
            differing.append(name)
            lines.extend(rows)
    return lines, differing


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--old", type=Path, help="zoneinfo directory of the previous tz database")
    parser.add_argument("--new", type=Path,
                        help="zoneinfo directory of the new tz database (default: the system one)")
    parser.add_argument("--old-image", help="image ID whose /usr/share/zoneinfo is the previous database (needs --new-image)")
    parser.add_argument("--new-image", help="image ID whose /usr/share/zoneinfo is the new database (needs --old-image)")
    parser.add_argument("--platform", default="linux/amd64", help="platform of the images (default linux/amd64)")
    parser.add_argument("--ignore-dst-flag", action="store_true",
                        help="compare the UTC offset only (no DST flag, no abbreviation)")
    parser.add_argument("--output", type=Path, help="also write the report to this file")
    parser.add_argument("--catalog", type=Path, default=CATALOG)
    parser.add_argument("--top-places", type=int, default=2000, help="most populous catalogue rows whose zones are compared")
    parser.add_argument("--zone", action="append", default=[], help="an extra zone to compare (repeatable)")
    parser.add_argument("--years-ahead", type=int, default=10)
    arguments = parser.parse_args(argv)
    if bool(arguments.old_image) != bool(arguments.new_image):
        print("--old-image and --new-image go together", file=sys.stderr)
        return 1
    if arguments.old_image and (arguments.old or arguments.new):
        print("use either --old/--new or --old-image/--new-image", file=sys.stderr)
        return 1
    if not arguments.old_image and arguments.old is None:
        print("give --old, or --old-image and --new-image", file=sys.stderr)
        return 1
    if arguments.old_image:
        with tempfile.TemporaryDirectory(prefix="tzdata-compare-") as workdir:
            old_root, new_root = Path(workdir, "old"), Path(workdir, "new")
            old_root.mkdir()
            new_root.mkdir()
            old_dir = image_zoneinfo(arguments.old_image, arguments.platform, old_root)
            new_dir = image_zoneinfo(arguments.new_image, arguments.platform, new_root)
            return _report(arguments, old_dir, new_dir, f"old image: {arguments.old_image}  new image: {arguments.new_image}")
    new = arguments.new or Path("/usr/share/zoneinfo")
    return _report(arguments, arguments.old, new, f"old: {arguments.old}  new: {new}")


IMAGE_ZONEINFO = "/usr/share/zoneinfo"


def image_zoneinfo(image_id: str, platform: str, destination: Path) -> Path:
    """Copy an image's tz database out of a created, never started, container (as Gate F reads it; this
    published tool keeps its own copy because the release gate's module is not published)."""
    created = subprocess.run(
        ["docker", "create", "--platform", platform, "--network", "none", "--entrypoint", "/bin/true", image_id],
        capture_output=True, text=True, timeout=120, check=False)
    container = created.stdout.strip()
    if created.returncode != 0 or not container:
        raise SystemExit(f"cannot create a container of {image_id}: {created.stderr.strip()[-1000:]}")
    try:
        copied = subprocess.run(["docker", "cp", "--quiet", f"{container}:{IMAGE_ZONEINFO}", str(destination / "zoneinfo")],
                                capture_output=True, text=True, timeout=300, check=False)
    finally:
        subprocess.run(["docker", "rm", "--force", container], capture_output=True, timeout=120, check=False)
    database = destination / "zoneinfo"
    if copied.returncode != 0 or not (database / FIRST_ZONE).is_file():
        raise SystemExit(f"{image_id}: {IMAGE_ZONEINFO} could not be read: {copied.stderr.strip()[-1000:]}")
    return database


def _report(arguments: argparse.Namespace, old_dir: Path, new_dir: Path, heading: str) -> int:
    for directory in (old_dir, new_dir):
        if not (directory / FIRST_ZONE).is_file():
            print(f"{directory} is not a zoneinfo directory ({FIRST_ZONE} not found)", file=sys.stderr)
            return 1
    zones = catalog_zones(arguments.catalog, arguments.top_places)
    zones += [zone for zone in arguments.zone if zone not in zones]
    until = datetime.combine(date.today(), datetime.min.time(), timezone.utc).replace(year=date.today().year + arguments.years_ahead)
    lines, differing = compare(old_dir, new_dir, zones, until, arguments.ignore_dst_flag)
    report = [home_line(differing, home_zones(arguments.catalog)), heading,
              f"zones compared: {len(zones)}; range 1900-01-01 to {until:%Y-%m-%d}; zones with differences: {len(differing)}"
              + ("; offsets only (DST flag and abbreviation ignored)" if arguments.ignore_dst_flag else ""),
              *(lines or ["no differences"])]
    print("\n".join(report))
    if arguments.output:
        arguments.output.write_text("\n".join(report) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
