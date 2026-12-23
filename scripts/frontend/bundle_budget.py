"""前端體積預算：已出貨的 JS／CSS 與每頁總量超過 `bundle_budget.json` 就讓閘門失敗。

只讀 `frontend/zh-TW/` 裡 build_pages 已寫好的檔案，不重新建置。量兩個數字：原始位元組，
與 gzip（等級 6，和 `backend/app/runtime_static.py` 的 GZIP_LEVEL 相同）後的位元組。

- 每個出貨的 `*.js`（頁面目錄）與 `style/*.css` 各有 raw 與 gzip 上限；沒列在預算裡的新檔案算失敗，
  逼人明確決定它的上限。預算裡有、磁碟上沒有的檔案也算失敗，避免預算悄悄過期。
- 每頁（每個 `*.html`，含內嵌的 `<style>`）的總量 = 該頁 gzip 後的 HTML，加上它引用的每個 `/zh-TW/*.js`
  （含 `data-*` 屬性裡延後載入的那些）各自 gzip 後的大小；每頁有 gzip 上限。

預算 = 當時量到的值加約 10% 餘裕，進位到 100 位元組。刻意放大體積時，用 `--suggest` 印出新的數字，
人工檢查後寫回 JSON；不要為了讓閘門過而無理由地放寬。
"""

from __future__ import annotations

import argparse
import gzip
import json
import math
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SITE = ROOT / "frontend" / "zh-TW"
BUDGET = Path(__file__).with_name("bundle_budget.json")
GZIP_LEVEL = 6
HEADROOM = 1.10
SCRIPT_REFERENCE = re.compile(r"/zh-TW/([A-Za-z0-9._-]+\.js)")


def _gzip_size(data: bytes) -> int:
    # mtime=0：結果只取決於內容
    return len(gzip.compress(data, GZIP_LEVEL, mtime=0))


def measure(site: Path = SITE) -> dict:
    """量出貨檔案與各頁：{"files": {名稱: [raw, gzip]}, "pages": {頁: gzip 總量}}。"""
    files: dict[str, list[int]] = {}
    for path in sorted([*site.glob("*.js"), *site.glob("style/*.css")]):
        data = path.read_bytes()
        files[path.relative_to(site).as_posix()] = [len(data), _gzip_size(data)]
    pages: dict[str, int] = {}
    for path in sorted(site.rglob("*.html")):
        text = path.read_text(encoding="utf-8")
        scripts = set(SCRIPT_REFERENCE.findall(text))
        pages[path.relative_to(site).as_posix()] = _gzip_size(text.encode()) + sum(
            files[script][1] for script in scripts if script in files)
    return {"files": files, "pages": pages}


def _round_up(value: int) -> int:
    return math.ceil(value * HEADROOM / 100) * 100


def suggest(measured: dict) -> dict:
    return {
        "files": {name: {"raw": _round_up(raw), "gzip": _round_up(zipped)}
                  for name, (raw, zipped) in measured["files"].items()},
        "pages": {name: _round_up(size) for name, size in measured["pages"].items()},
    }


def violations(measured: dict, budget: dict) -> list[str]:
    problems: list[str] = []
    files, limits = measured["files"], budget["files"]
    for name in sorted(files.keys() - limits.keys()):
        problems.append(f"{name}: 沒有預算（新檔案要先在 bundle_budget.json 決定上限）")
    for name in sorted(limits.keys() - files.keys()):
        problems.append(f"{name}: 預算裡有，出貨檔案沒有（刪掉過期的預算）")
    for name in sorted(files.keys() & limits.keys()):
        raw, zipped = files[name]
        for label, value, limit in (("raw", raw, limits[name]["raw"]),
                                    ("gzip", zipped, limits[name]["gzip"])):
            if value > limit:
                problems.append(f"{name}: {label} {value} 位元組超過預算 {limit}")
    pages, page_limits = measured["pages"], budget["pages"]
    for name in sorted(pages.keys() - page_limits.keys()):
        problems.append(f"{name}: 沒有每頁預算")
    for name in sorted(page_limits.keys() - pages.keys()):
        problems.append(f"{name}: 每頁預算裡有，頁面沒有")
    for name in sorted(pages.keys() & page_limits.keys()):
        if pages[name] > page_limits[name]:
            problems.append(f"{name}: 整頁 gzip {pages[name]} 位元組超過預算 {page_limits[name]}")
    return problems


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--site", type=Path, default=SITE)
    parser.add_argument("--budget", type=Path, default=BUDGET)
    parser.add_argument("--suggest", action="store_true", help="印出依目前體積算出的預算 JSON")
    args = parser.parse_args(argv)
    measured = measure(args.site)
    if args.suggest:
        print(json.dumps(suggest(measured), ensure_ascii=False, indent=1, sort_keys=True))
        return 0
    problems = violations(measured, json.loads(args.budget.read_text(encoding="utf-8")))
    for problem in problems:
        print(f"bundle-budget: {problem}", file=sys.stderr)
    if problems:
        return 1
    print(f"bundle-budget: {len(measured['files'])} 個檔案、{len(measured['pages'])} 頁都在預算內")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
