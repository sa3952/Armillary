"""Report which articles may need a second look because something they depend on changed.

Each article's record in `article_review.json` names what it depends on (`depends`) and carries a digest of each of
those at the release the article was last reviewed (`reviewed_release`, `reviewed`).  This report recomputes the
digests from the current tree and lists every article whose dependency no longer matches.  It only reports: it exits
0 whatever it finds, so it is a to-do list for the release decision step, not a gate.  A dependency that names
nothing any more (a renamed entry, a moved file) is listed as `gone` here rather than failing a test, so renaming a
method source never blocks a release; the tests check only the record's shape.

A dependency is one of

- `<id>` or `<prefix>/*`: entries of `frontend/zh-TW/method-sources.json` (the entry's own text, plus its method
  receipt labels when the id is a method module of `backend/app/core/method_status.py`);
- `method:<module>`: only the method receipt (status, period, name status) of that module;
- `contract:<key>`: one version of `deploy/frontend-contract.json`;
- `file:<path>`: the bytes of a repository file that states a fact no source entry holds (civil-time data tables).

    python -m scripts.frontend.article_review                 report, text
    python -m scripts.frontend.article_review --json          report, JSON
    python -m scripts.frontend.article_review --accept KEY..  record the current digests of reviewed articles
    python -m scripts.frontend.article_review --accept-all    the same for every article
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from collections.abc import Iterable, Mapping
from pathlib import Path

from scripts.frontend.figures._common import backend_on_path

ROOT = Path(__file__).resolve().parents[2]
RECORD = Path(__file__).with_name("article_review.json")
SOURCES = ROOT / "frontend" / "zh-TW" / "method-sources.json"
CONTRACT = ROOT / "deploy" / "frontend-contract.json"
CHANGELOG = Path(__file__).with_name("pages") / "changelog.html"
CONFIDENCES = ("mapped", "uncertain")
DEPENDENCY = re.compile(r"(method|contract):[a-z_]+|file:[\w./-]+|[a-z_]+(/[\w*.-]+)*")
_RELEASE = re.compile(r'<section class="ab-sec" id="v[^"]*" data-version="(\d+\.\d+\.\d+)"')


def _digest(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:12]


def _canonical(value: object) -> str:
    return json.dumps(value, sort_keys=True, ensure_ascii=False)


def current_release() -> str:
    """The newest release the changelog page lists."""
    found = _RELEASE.search(CHANGELOG.read_text(encoding="utf-8"))
    if found is None:
        raise ValueError("the changelog lists no release")
    return found[1]


def _receipt(module: str) -> dict[str, str] | None:
    with backend_on_path():
        from app.core import method_status

        if module not in method_status.METHOD_PERIOD_LABELS:
            return None
        return method_status.method_receipt(module)


def resolve(dep: str, *, entries: Mapping[str, object], contract: Mapping[str, object], root: Path = ROOT) -> str | None:
    """The current digest of one dependency, or None when it names nothing that exists."""
    kind, _, name = dep.partition(":")
    if dep.startswith("method:"):
        receipt = _receipt(name)
        return None if receipt is None else _digest(_canonical(receipt))
    if dep.startswith("contract:"):
        return None if name not in contract else _digest(_canonical(contract[name]))
    if dep.startswith("file:"):
        path = root / name
        return _digest(path.read_text(encoding="utf-8")) if path.is_file() else None
    if dep.endswith("/*"):
        ids = sorted(key for key in entries if key.startswith(dep[:-1]))
    else:
        ids = [dep] if dep in entries else []
    if not ids:
        return None
    return _digest(_canonical([[key, entries[key], _receipt(key)] for key in ids]))


def load_state() -> tuple[dict, Mapping[str, object], Mapping[str, object]]:
    record = json.loads(RECORD.read_text(encoding="utf-8"))
    entries = json.loads(SOURCES.read_text(encoding="utf-8"))["entries"]
    contract = json.loads(CONTRACT.read_text(encoding="utf-8"))
    return record, entries, contract


def report(record: Mapping, entries: Mapping[str, object], contract: Mapping[str, object], root: Path = ROOT) -> list[dict]:
    """One row per article that has something to look at: changed, gone or unrecorded dependencies."""
    rows = []
    for key, article in sorted(record["articles"].items()):
        changed, gone, unrecorded = [], [], []
        for dep in article["depends"]:
            now = resolve(dep, entries=entries, contract=contract, root=root)
            before = article.get("reviewed", {}).get(dep)
            if now is None:
                gone.append(dep)
            elif before is None:
                unrecorded.append(dep)
            elif before != now:
                changed.append(dep)
        if changed or gone or unrecorded:
            rows.append({"article": key, "reviewed_release": article.get("reviewed_release"),
                         "confidence": article["confidence"], "changed": changed, "gone": gone,
                         "unrecorded": unrecorded})
    return rows


def accept(record: dict, keys: Iterable[str], entries: Mapping[str, object], contract: Mapping[str, object],
           release: str, root: Path = ROOT) -> None:
    """Record the current digests as the reviewed state of the named articles."""
    for key in keys:
        article = record["articles"][key]
        digests = {dep: resolve(dep, entries=entries, contract=contract, root=root) for dep in article["depends"]}
        missing = sorted(dep for dep, now in digests.items() if now is None)
        if missing:
            raise ValueError(f"{key}: dependencies that name nothing: {missing}")
        article["reviewed"] = digests
        article["reviewed_release"] = release


def render(rows: list[dict], total: int, release: str) -> str:
    if not rows:
        return f"ARTICLE REVIEW: none of {total} articles has a changed dependency (current release {release})\n"
    lines = [f"ARTICLE REVIEW: {len(rows)} of {total} articles to look at: a dependency changed, vanished or was "
             f"never reviewed (current release {release}; report only)"]
    for row in rows:
        mark = " [mapping uncertain]" if row["confidence"] == "uncertain" else ""
        reviewed = row["reviewed_release"] or "never"
        lines.append(f"  {row['article']}  reviewed at {reviewed}{mark}")
        for label, deps in (("changed", row["changed"]), ("gone", row["gone"]), ("not recorded", row["unrecorded"])):
            if deps:
                lines.append(f"      {label}: {', '.join(deps)}")
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--accept", nargs="+", metavar="KEY")
    parser.add_argument("--accept-all", action="store_true")
    args = parser.parse_args(argv)
    record, entries, contract = load_state()
    if args.accept or args.accept_all:
        keys = sorted(record["articles"]) if args.accept_all else args.accept
        unknown = sorted(set(keys) - set(record["articles"]))
        if unknown:
            print(f"unknown articles: {unknown}", file=sys.stderr)
            return 2
        accept(record, keys, entries, contract, current_release())
        RECORD.write_text(json.dumps(record, ensure_ascii=False, indent=1, sort_keys=True) + "\n", encoding="utf-8")
        print(f"ARTICLE REVIEW RECORDED: {len(keys)} articles at {current_release()}")
        return 0
    rows = report(record, entries, contract)
    if args.json:
        print(json.dumps(rows, ensure_ascii=False, indent=1))
    else:
        print(render(rows, len(record["articles"]), current_release()), end="")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
