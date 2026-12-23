#!/usr/bin/env python3
"""The link-preview cards (og:image) of the articles, one per article, from their one source.

A card is the article's own heading on the site's paper inside a double frame: its first whole thought (`heading`)
large, the rest smaller under it.  Without a drawing the title fills the card (`title_block`).  An article that owns one of the explanatory plates shows that plate's
drawing beside the heading (figures/plates.py; no plate draws a chart).  Nothing on a card comes from a visitor.

`--render` has a local headless Chromium photograph every card into frontend/zh-TW/og/<article>.png and removes the
image of an article that no longer exists.  As with the shared card (og_card.py) the fonts are the machine's own, none
is fetched or embedded, and the PNGs are committed with a render record: `python -m scripts.frontend.build_pages
--check` fails when a card's source, the renderer or a PNG is not the recorded one, or when the images are not exactly
the articles' (`render_record_errors`).
"""

from __future__ import annotations

import argparse
import hashlib
import html
import json
import os
from pathlib import Path
import re
import sys
import tempfile
from typing import Iterable

from scripts.frontend import build_pages, og_card, stylesheets
from scripts.frontend.figures import _fx, blocks_in, plates

ROOT = Path(__file__).resolve().parents[2]
CARD_DIRECTORY = "zh-TW/og"
CARDS_PATH = ROOT / "frontend" / CARD_DIRECTORY
RENDER_RECORD = ROOT / "scripts" / "frontend" / "og_article_render.json"
RENDERER = ROOT / "scripts" / "frontend" / "render_og_articles.cjs"
TOKENS = ROOT / "scripts" / "frontend" / "styles" / "tokens.css"
FIGURES = ROOT / "scripts" / "frontend" / "styles" / "figures.css"
WIDTH, HEIGHT = og_card.WIDTH, og_card.HEIGHT
RENDER_COMMAND = "python -m scripts.frontend.og_article --render"

SECTION = "文章"
TAGLINE = "可驗證的古典西洋占星排盤計算器"

MARGIN = 72  # the text's distance from the card's left and right edge
TITLE_SIZE_BESIDE_PLATE, SUBTITLE_SIZE_BESIDE_PLATE = 54, 32
# Without a plate the title takes the largest of these steps that fits between the hairline and the foot line.  A
# share preview on a phone shows the card about 500px wide, where the subtitle is still 18px.
TITLE_STEPS, SUBTITLE_SIZE = (148, 124, 116, 104, 96, 88), 44
TITLE_LINE, SUBTITLE_LINE, SUBTITLE_GAP = 1.15, 1.35, 20
WELL_TOP, WELL_BOTTOM = 120, 504
PLATE_WIDTH, PLATE_GAP = 500, 32

# --- the heading, set in lines ---------------------------------------------------

_H1 = re.compile(r"<h1\b[^>]*>(.*?)</h1>", re.DOTALL)
# After these a line may end; before these none may start.  <br> and <wbr> in the heading add a place to break.
_BREAK_AFTER = "，、：？。；！"
_WBR = "\u200b"
_THOUGHT_ENDS = "：？。！"
# A large title also breaks between phrases: before the question it asks (「怎麼…」「是什麼」「差多少」「要不要」), after a
# connective, and before a parenthesis, never inside one.
_PHRASE_BREAK = re.compile(r"(?=為什麼|是什麼|怎麼|[^，、：？。；！\s](?:在哪|多少)|(.)不\1)|(?<=[的與和])(?!.?[：？])|(?=（)")
_PARENTHESIS = re.compile(r"（[^）]*）")


def heading(fragment: str) -> tuple[str, str]:
    """The article's h1 as the card sets it: its first whole thought, and the rest.

    A thought ends at 「？」, 「：」, 「。」 or 「！」, wherever the page breaks its lines; a heading with none is one thought.
    """
    found = _H1.findall(fragment)
    if len(found) != 1:
        raise ValueError("an article has exactly one h1")
    text = html.unescape(re.sub(r"<[^<>]+>", "", re.sub(r"\s*<br\s*/?>\s*|<wbr\s*/?>", _WBR, found[0]))).strip()
    end = re.search(f"[{_THOUGHT_ENDS}]", text)
    cut = end.end() if end else len(text)
    return text[:cut], text[cut:].strip(_WBR)


def with_phrase_breaks(text: str) -> str:
    """`text` with a place to break at every phrase boundary outside a parenthesis."""
    inside = [found.span() for found in _PARENTHESIS.finditer(text)]
    places = {found.start() for found in _PHRASE_BREAK.finditer(text)}
    return "".join((_WBR if at in places and not any(start < at < end for start, end in inside) else "") + sign
                   for at, sign in enumerate(text))


def set_lines(text: str, size: float, width: float) -> list[str]:
    """`text` in the fewest lines that fit `width`, the most even of those, broken only at punctuation or a <wbr>.

    A heading that cannot be set so is refused: it needs a <wbr> where its author would break it.
    """
    if not text:
        return []
    pieces = [piece for piece in re.split(f"(?<=[{_BREAK_AFTER}])(?![{_BREAK_AFTER}」』）])|{_WBR}", text) if piece]
    best: dict[int, tuple[int, float, list[str]]] = {0: (0, 0.0, [])}
    for end in range(1, len(pieces) + 1):
        for start in range(end):
            line = "".join(pieces[start:end]).strip()
            used = _fx.text_width(line, size)
            if start in best and used <= width:
                count, slack, lines = best[start]
                candidate = (count + 1, slack + (width - used) ** 2, [*lines, line])
                if end not in best or candidate[:2] < best[end][:2]:
                    best[end] = candidate
    if len(pieces) not in best:
        raise ValueError(f"the heading needs a <wbr> to fit its card: {text.replace(_WBR, '')!r}")
    return best[len(pieces)][2]


def title_block(title: str, subtitle: str, width: float) -> tuple[int, list[str], list[str], int]:
    """The largest title step whose block fits the card, its lines, the subtitle's lines and the block's top edge."""
    under = set_lines(subtitle, SUBTITLE_SIZE, width)
    foot = SUBTITLE_GAP + len(under) * SUBTITLE_SIZE * SUBTITLE_LINE if under else 0
    for size in TITLE_STEPS:
        try:
            lines = set_lines(with_phrase_breaks(title), size, width)
        except ValueError:
            continue
        height = len(lines) * size * TITLE_LINE + foot
        if height <= WELL_BOTTOM - WELL_TOP:
            return size, lines, under, round((WELL_TOP + WELL_BOTTOM - height) / 2)
    raise ValueError(f"the heading needs a <wbr> to fit its card: {title.replace(_WBR, '')!r}")


# The CJK serif sets these signs a full em wide, which tears 「2′」 and 「10–11」 apart.
_NARROW_SIGNS = re.compile(r"[0-9]*[′″°–][0-9′″°–]*")


def _line_markup(line: str) -> str:
    return "<span>" + _NARROW_SIGNS.sub(lambda match: f"<i>{match[0]}</i>", html.escape(line)) + "</span>"


# --- the card --------------------------------------------------------------------

def articles() -> list[dict]:
    return [item for item in build_pages.load_surface_manifest()["surfaces"] if build_pages.is_article(item)]


def slug(item: dict) -> str:
    return item["surface"].rsplit("/", 1)[1]


def card_asset(item: dict) -> str:
    return f"{CARD_DIRECTORY}/{slug(item)}.png"


def card_alt(headline: str) -> str:
    return f"{build_pages.SITE_NAME} {SECTION}〈{headline}〉"


def _fragment(item: dict) -> str:
    return (build_pages.PAGES / f"{item['fragment']}.html").read_text(encoding="utf-8")


def plate_of(fragment: str) -> str | None:
    owned = [name for name in blocks_in(fragment) if name in plates.PLATES]
    if len(owned) > 1:
        raise ValueError(f"a card has room for one plate, the article owns {owned}")
    return owned[0] if owned else None


def _tokens() -> dict[str, str]:
    """The custom properties of tokens.css in the light scheme: the card is one fixed drawing."""
    values: dict[str, str] = {}
    for item in stylesheets.parse(TOKENS.read_text(encoding="utf-8")):
        if item.kind == "rule" and item.prelude == ":root":
            body = re.sub(r"/\*.*?\*/", "", item.text, flags=re.DOTALL)
            values.update((name, " ".join(value.split())) for name, value in re.findall(r"(--[\w-]+):([^;]+);", body))
    return values


def _resolved(css: str) -> str:
    """`css` with every var() replaced by its value, so a card's source names exactly the values it is drawn with."""
    tokens = _tokens()
    while "var(" in css:
        css = re.sub(r"var\((--[\w-]+)\)", lambda match: tokens[match[1]], css)
    return css


def _drawing_rules(drawing: str) -> str:
    """The rules of figures.css that a drawing's own classes can match."""
    present = stylesheets.names_in_markup(drawing) | {".fx"}
    kept = []
    for item in stylesheets.parse(FIGURES.read_text(encoding="utf-8")):
        if item.kind == "rule":
            selectors = [selector for selector in stylesheets.split_selector_list(item.prelude)
                         if selector.startswith((".fx ", ".fx-wide "))
                         and stylesheets.required_names(selector) <= present]
            if selectors:
                kept.append(", ".join(selectors) + item.text[item.text.index("{"):])
    return "\n".join(kept)


def _plate_markup(name: str) -> tuple[str, str]:
    """The plate's drawing with its glyphs inline (the page's shared glyph file is not beside the card), and its CSS."""
    drawing = plates.drawing(name)
    keys = set(re.findall(r'#fx-gl-([a-z_]+)"', drawing))
    drawing = re.sub(r'href="[^"#]*#fx-gl-', 'href="#fx-gl-', drawing)
    drawing = drawing.replace(">", f"><defs>{_fx.glyph_symbols(keys)}</defs>", 1)
    # The enlargement's dashed guides cross the age ruler's figures at this size, so a card leaves them out.
    return f'<div class="pl fx">{drawing}</div>', f""".pl{{position:absolute;right:{MARGIN - 14}px;top:128px;width:{PLATE_WIDTH}px;height:440px}}
.pl svg{{display:block;width:100%;height:100%}}
{_drawing_rules(drawing)}
.pl .fx-curve-dim{{display:none}}"""


def card_html(item: dict) -> str:
    fragment = _fragment(item)
    title, subtitle = heading(fragment)
    plate = plate_of(fragment)
    art, art_css = _plate_markup(plate) if plate else ("", "")
    room = WIDTH - 2 * MARGIN - (PLATE_WIDTH + PLATE_GAP if plate else 0)
    if plate:
        size, small, top, leading, gap, small_leading = TITLE_SIZE_BESIDE_PLATE, SUBTITLE_SIZE_BESIDE_PLATE, 150, 1.3, 18, 1.45
        large, under = set_lines(title, size, room), set_lines(subtitle, small, room)
    else:
        small, leading, gap, small_leading = SUBTITLE_SIZE, TITLE_LINE, SUBTITLE_GAP, SUBTITLE_LINE
        size, large, under, top = title_block(title, subtitle, room)

    def spans(lines: list[str]) -> str:
        return "".join(map(_line_markup, lines))

    css = _resolved(f"""html,body{{margin:0}}
body{{position:relative;width:{WIDTH}px;height:{HEIGHT}px;overflow:hidden;background:var(--paper);color:var(--ink);font-family:var(--zh-serif)}}
.f1{{position:absolute;inset:22px;border:2.5px solid var(--ink)}}
.f2{{position:absolute;inset:31px;border:.8px solid var(--ink)}}
.ey{{position:absolute;left:{MARGIN}px;top:68px;font-size:22px;letter-spacing:.06em;color:var(--ink-3)}}
.ey b{{color:var(--ink);font-weight:600;letter-spacing:.1em}}
.rule{{position:absolute;left:{MARGIN}px;right:{MARGIN}px;top:112px;border-top:.8px solid var(--ink-3)}}
.tx{{position:absolute;left:{MARGIN}px;top:{top}px;width:{room}px}}
.tx span{{display:block;width:max-content;white-space:nowrap}}
.tx i{{font-style:normal;font-family:var(--latin)}}
h1{{margin:0;font-weight:500;font-size:{size}px;line-height:{leading}}}
.tx p{{margin:{gap}px 0 0;font-size:{small}px;line-height:{small_leading};color:var(--ink-2)}}
.ft{{position:absolute;left:{MARGIN}px;bottom:62px;font-size:20px;letter-spacing:.04em;color:var(--ink-3)}}
{art_css}""")
    rest = f"<p>{spans(under)}</p>" if under else ""
    return f"""<!doctype html><html lang="zh-TW"><head><meta charset="utf-8">
<style>{css}</style>
</head><body><div class="f1"></div><div class="f2"></div>
<div class="ey"><b>{og_card.BRAND} {og_card.BRAND_LATIN}</b>　·　{SECTION}</div><div class="rule"></div>
{art}<div class="tx"><h1>{spans(large)}</h1>{rest}</div>
<div class="ft">{og_card.DOMAIN}　·　{TAGLINE}</div>
</body></html>
"""


# --- the render and its record -----------------------------------------------------

def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


_DIGEST = re.compile(r"[0-9a-f]{64}")


def _record_is_valid(record: object) -> bool:
    if not isinstance(record, dict) or set(record) != {"schema_version", "directory", "renderer_script_sha256",
                                                        "renderer", "width", "height", "cards"}:
        return False
    cards = record["cards"]
    return (record["schema_version"] == 1 and record["directory"] == CARD_DIRECTORY
            and isinstance(cards, dict) and all(
                isinstance(card, dict) and set(card) == {"source_html_sha256", "png_sha256"}
                and all(isinstance(value, str) and _DIGEST.fullmatch(value) for value in card.values())
                for card in cards.values()))


def render_record_errors(record_path: Path | None = None, cards_path: Path | None = None,
                         items: Iterable[dict] | None = None) -> list[str]:
    record_path = RENDER_RECORD if record_path is None else record_path
    cards_path = CARDS_PATH if cards_path is None else cards_path
    items = articles() if items is None else list(items)
    if not record_path.is_file():
        return [f"article card render record is missing: {record_path.name}"]
    try:
        record = json.loads(record_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return ["article card render record is not JSON"]
    if not _record_is_valid(record):
        return ["article card render record is invalid"]
    errors = []
    if record["renderer_script_sha256"] != _sha256(RENDERER.read_bytes()):
        errors.append(f"article card renderer script changed since the cards were rendered; re-run: {RENDER_COMMAND}")
    if (record["width"], record["height"]) != (WIDTH, HEIGHT):
        errors.append("article card render record names the wrong size")
    wanted = {slug(item): item for item in items}
    shipped = {path.name for path in cards_path.iterdir()} if cards_path.is_dir() else set()
    for name in sorted(shipped ^ {f"{key}.png" for key in wanted}):
        errors.append(f"article card {name} " + ("belongs to no article" if name in shipped else "is missing")
                      + f"; re-run: {RENDER_COMMAND}")
    for key in sorted(set(record["cards"]) ^ set(wanted)):
        errors.append(f"article card render record and the articles disagree on {key}; re-run: {RENDER_COMMAND}")
    for key in sorted(set(record["cards"]) & set(wanted)):
        card = record["cards"][key]
        if card["source_html_sha256"] != _sha256(card_html(wanted[key]).encode("utf-8")):
            errors.append(f"article card source changed since {key} was rendered; re-run: {RENDER_COMMAND}")
        path = cards_path / f"{key}.png"
        if path.is_file() and card["png_sha256"] != _sha256(path.read_bytes()):
            errors.append(f"article card PNG {key} is not the one the render record names")
    return errors


def render() -> dict:
    """Photograph every article's card in one local headless Chromium; write the PNGs and their record."""
    sources = {slug(item): card_html(item) for item in articles()}
    with tempfile.TemporaryDirectory(prefix="armillary-og-articles-") as scratch:
        for key, source in sources.items():
            (Path(scratch) / f"{key}.html").write_text(source, encoding="utf-8")
        report = og_card.run_renderer(RENDERER, scratch, WIDTH, HEIGHT, timeout=300, what="render the article cards")
        if report["overflow"]:
            raise RuntimeError(f"text or drawing leaves its place on a card: {report['overflow']}")
        images = {key: (Path(scratch) / f"{key}.png").read_bytes() for key in sources}
    CARDS_PATH.mkdir(exist_ok=True)
    for stale in CARDS_PATH.glob("*.png"):
        if stale.stem not in images:
            stale.unlink()
    for key, png in images.items():
        (CARDS_PATH / f"{key}.png").write_bytes(png)
    record = {"schema_version": 1, "directory": CARD_DIRECTORY, "renderer": report["renderer"],
              "renderer_script_sha256": _sha256(RENDERER.read_bytes()), "width": WIDTH, "height": HEIGHT,
              "cards": {key: {"source_html_sha256": _sha256(sources[key].encode("utf-8")), "png_sha256": _sha256(png)}
                        for key, png in images.items()}}
    RENDER_RECORD.write_text(json.dumps(record, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return record


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n", 1)[0])
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--render", action="store_true", help="photograph every card and write the record")
    group.add_argument("--check", action="store_true", help="fail if a card is not current")
    args = parser.parse_args()
    if args.render:
        record = render()
        print(f"ARTICLE CARDS RENDERED: {len(record['cards'])} ({record['renderer']})")
        return 0
    errors = render_record_errors()
    for error in errors:
        print(error, file=sys.stderr)
    if not errors:
        print(f"ARTICLE CARDS CURRENT: {CARD_DIRECTORY}")
    return 1 if errors else 0


if __name__ == "__main__":
    os.umask(0o022)
    raise SystemExit(main())
