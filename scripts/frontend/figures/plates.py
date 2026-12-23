"""The four explanatory plates: house systems, time lords, dignities and aspects.

A plate is an anatomical drawing: one generic object in the armillary line style, each part marked by a lettered tag
on a leader line, and a key beside it (wide) or under it (narrow) that names the part and says in one line what it
is.  A plate draws no chart: no instant, no place, no body at a computed position.  The house plate's angles and
cusps are schematic and say so in the caption.

The tables the plates draw (the diurnal firdaria order and its years, the domicile and exaltation signs, the fire
triplicity, the Egyptian bounds and Chaldean faces of Aries, the Ptolemaic aspects) are read from the product's own
modules, so a plate cannot disagree with the calculator.
"""
from __future__ import annotations

from typing import cast

from . import _fx
from ._common import backend_on_path

SIGN_KEYS = ("aries", "taurus", "gemini", "cancer", "leo", "virgo", "libra", "scorpio", "sagittarius", "capricorn",
             "aquarius", "pisces")
BODY_ZH = {"sun": "太陽", "moon": "月亮", "mercury": "水星", "venus": "金星", "mars": "火星", "jupiter": "木星",
           "saturn": "土星", "north_node": "北交點", "south_node": "南交點"}


def _tables() -> dict:
    with backend_on_path():
        from app.core import aspect_profiles, dignity_tables, firdaria
        return {
            "firdaria": [(key, firdaria.PERIOD_YEARS[key]) for key in firdaria.DIURNAL_SEQUENCE],
            "domicile": {s: p for p, signs in dignity_tables.DOMICILE_SIGNS.items() for s in signs},
            "exaltation": {s: p for p, s in dignity_tables.EXALTATION_SIGNS.items()},
            "fire": dignity_tables.DOROTHEAN["fire"],
            "bounds": dignity_tables.EGYPTIAN_BOUNDS[0],
            "faces": dignity_tables.CHALDEAN_FACES[0],
            "aspects": [(a["key"], a["zh"], int(cast(float, a["angle"])), a["sign_distance"]) for a in aspect_profiles.PTOLEMAIC_ASPECTS],
        }


# --- shared plate furniture ------------------------------------------------------

def _wrap(text: str, width: float, size: float) -> list[str]:
    lines, current = [], ""
    for ch in text:
        if _fx.text_width(current + ch, size) > width and current and ch not in "。，；、）：":
            lines.append(current)
            current = ""
        current += ch
    return [*lines, current] if current else lines


def _tag(x: float, y: float, letter: str, layout: str) -> str:
    r = 11 if layout == "fx-wide" else 9
    return (_fx.circle(x, y, r, "fx-pl-tag") + _fx.text(x, y + (5 if layout == "fx-wide" else 4), letter,
            "fx-small fx-pl-tag-t", "middle"))


def _callout(ax: float, ay: float, tx: float, ty: float, letter: str, layout: str) -> str:
    return (_fx.circle(ax, ay, 2.4, "fx-pl-pin") + _fx.line(ax, ay, tx, ty, "fx-leader") + _tag(tx, ty, letter, layout))


def _key(x: float, y: float, width: float, items: list[tuple[str, str, str]], layout: str) -> tuple[str, float]:
    """The plate's key: a tag, the part's name, then its one-line gloss wrapped to `width`."""
    wide = layout == "fx-wide"
    term_size, gloss_size = (17, 15) if wide else (13.5, 12)
    gap, lead = (14, 21) if wide else (10, 16)
    out = []
    for letter, term, gloss in items:
        out.append(_tag(x + (11 if wide else 9), y - (5 if wide else 4), letter, layout))
        tx = x + (30 if wide else 24)
        out.append(_fx.text(tx, y, term, "fx-t fx-pl-term"))
        for i, part in enumerate(_wrap(gloss, width - (tx - x), gloss_size)):
            out.append(_fx.text(tx, y + lead * (i + 1), part, "fx-small fx-dim"))
            last = i + 1
        y += lead * (last + 1) + gap
    return "".join(out), y


def _hatch_rect(x: float, y: float, w: float, h: float, step: float = 5) -> str:
    """Engraved 45° hatching inside a rectangle, as line segments (no clip path, no pattern id)."""
    segs = []
    k = step
    while k < w + h:
        x1, y1 = x + min(k, w), y + max(0, k - w)
        x2, y2 = x + max(0, k - h), y + min(k, h)
        segs.append(f"M{_fx.f(x1)} {_fx.f(y1)}L{_fx.f(x2)} {_fx.f(y2)}")
        k += step
    return _fx.path("".join(segs), "fx-pl-hatch") if segs else ""


def _arc(cx: float, cy: float, r: float, a0: float, a1: float) -> str:
    x0, y0 = _fx.wheel_point(cx, cy, r, a0)
    x1, y1 = _fx.wheel_point(cx, cy, r, a1)
    large = 1 if abs(a1 - a0) > 180 else 0
    sweep = 0 if a1 > a0 else 1
    return f"M{_fx.f(x0)} {_fx.f(y0)}A{_fx.f(r)} {_fx.f(r)} 0 {large} {sweep} {_fx.f(x1)} {_fx.f(y1)}"


def _sector(cx: float, cy: float, r0: float, r1: float, a0: float, a1: float) -> str:
    """An annular sector between radii r0 < r1 and screen angles a0..a1."""
    xa, ya = _fx.wheel_point(cx, cy, r1, a1)
    back = _arc(cx, cy, r1, a1, a0)
    return f"{_arc(cx, cy, r0, a0, a1)}L{_fx.f(xa)} {_fx.f(ya)}{back[back.index('A'):]}Z"


def _compose(layout: str, fid: str, art_w: float, art_h: float, draw, items, narrow_h: float | None = None) -> str:
    """Wide: the drawing on the left, the key on the right.  Narrow: the drawing above, the key below."""
    if layout == "fx-wide":
        width = _fx.WIDE
        art, callouts = draw(layout, 24, 24, art_w, art_h)
        key, end = _key(art_w + 56, 62, width - art_w - 84, items, layout)
        height = max(art_h + 48, end + 10)
    else:
        width = _fx.NARROW
        w = width - 32
        h = narrow_h or art_h * w / art_w
        art, callouts = draw(layout, 16, 18, w, h)
        key, end = _key(18, h + 54, width - 36, items, layout)
        height = end + 6
    return (_fx.svg_open(layout, width, height, fid) + _fx.plate(width, height) + art + callouts + key + "</svg>")


# --- plate 1: the anatomy of a house division -------------------------------------

def _houses(bound: _fx.Bound):
    # Schematic quadrant cusps (screen angle, counter-clockwise from the right); 1 = Ascendant at the left.
    cusps = (180, 211, 245, 282, 316, 349, 360, 31, 65, 102, 136, 169)
    first_sign = 162  # the Ascendant drawn eighteen degrees into the first sign

    def draw(layout, x, y, w, h):
        cx, cy = x + w / 2, y + h / 2
        R = min(w, h) / 2 - (30 if layout == "fx-wide" else 22)
        r_sign, r_house, r_hub = R * .8, R * .56, R * .2
        out = [_fx.circle(cx, cy, R, "fx-wh-ring"), _fx.circle(cx, cy, r_sign, "fx-wh-line"),
               _fx.circle(cx, cy, r_house, "fx-wh-line"), _fx.circle(cx, cy, r_hub, "fx-wh-hub")]
        # degree ticks on the outer ring, every 5°, longer every 10°
        ticks = []
        for d in range(0, 360, 5):
            a = first_sign + d
            l = .06 if d % 10 == 0 else .035
            x1, y1 = _fx.wheel_point(cx, cy, R, a)
            x2, y2 = _fx.wheel_point(cx, cy, R * (1 - l), a)
            ticks.append(f"M{_fx.f(x1)} {_fx.f(y1)}L{_fx.f(x2)} {_fx.f(y2)}")
        out.append(_fx.path("".join(ticks), "fx-hair"))
        for k in range(12):
            a = first_sign + 30 * k
            out.append(_fx.line(*_fx.wheel_point(cx, cy, R, a), *_fx.wheel_point(cx, cy, r_hub, a), "fx-wh-whole"))
            gx, gy = _fx.wheel_point(cx, cy, (R * .94 + r_sign) / 2, a + 15)
            out.append(_fx.glyph(SIGN_KEYS[k], gx, gy, R * .11, "fx-mk-gl"))
            hx, hy = _fx.wheel_point(cx, cy, (r_house + r_hub) / 2, a + 15)
            out.append(_fx.text(hx, hy + 5, bound.scale(str(k + 1)), "fx-small fx-num", "middle"))
        for i, a in enumerate(cusps):
            if i in (0, 3, 6, 9):
                continue
            out.append(_fx.line(*_fx.wheel_point(cx, cy, r_sign, a), *_fx.wheel_point(cx, cy, r_house, a), "fx-wh-cusp"))
        for a in (180, 102):
            out.append(_fx.line(*_fx.wheel_point(cx, cy, R * 1.08, a), *_fx.wheel_point(cx, cy, R * 1.08, a + 180),
                                "fx-wh-axis"))
        art = "".join(out)
        tag = (lambda a, r: _fx.wheel_point(cx, cy, r, a))
        far = R * 1.0 + (22 if layout == "fx-wide" else 16)
        calls = "".join([
            _callout(*_fx.wheel_point(cx, cy, R * 1.04, 180), *tag(196, far), "A", layout),
            _callout(*_fx.wheel_point(cx, cy, R * 1.04, 102), *tag(84, far), "B", layout),
            _callout(*_fx.wheel_point(cx, cy, (R + r_sign) / 2, first_sign + 30 * 4 + 8), *tag(272, far), "C", layout),
            _callout(*_fx.wheel_point(cx, cy, (r_sign + r_house) / 2, first_sign + 30 * 10), *tag(130, far), "D", layout),
            _callout(*_fx.wheel_point(cx, cy, (r_sign + r_house) / 2, 316), *tag(322, far), "E", layout),
            _callout(*_fx.wheel_point(cx, cy, (r_house + r_hub) / 2 + 4, 225), *tag(232, far), "F", layout),
        ])
        return art, calls

    items = [
        ("A", "上升點", "東方地平線與黃道的交點；橫貫全圖的粗線是地平。"),
        ("B", "中天", "子午圈與黃道在地平上方的交點；不一定與上升點相差九十度。"),
        ("C", "黃道帶", "十二星座各三十度，外圈刻度每五度一格。"),
        ("D", "整宮制的宮界", "實線，就是星座交界：上升點所在的整個星座是第一宮。"),
        ("E", "四分宮制的宮頭", "虛線，從上升點、中天切出四段再各分三份；切法各家不同。"),
        ("F", "宮號", "從上升點起逆時針數；這裡寫的是整宮制的宮號。"),
    ]
    return draw, items


# --- plate 2: the anatomy of a time-lord sequence ---------------------------------

def _time_lords(bound: _fx.Bound, tables: dict):
    seq = tables["firdaria"]
    total = sum(years for _, years in seq)

    def draw(layout, x, y, w, h):
        wide = layout == "fx-wide"
        band_y, band_h = y + h * .18, h * .14
        scale = w / total
        out, xs = [], [x]
        for key, years in seq:
            xs.append(xs[-1] + years * scale)
        for i, (key, years) in enumerate(seq):
            x0, x1 = xs[i], xs[i + 1]
            out.append(_fx.rect(x0, band_y, x1 - x0, band_h, "fx-cell"))
            if i % 2:
                out.append(_hatch_rect(x0, band_y, x1 - x0, band_h, 6 if wide else 5))
            # every lord is drawn; a short period gets a smaller glyph, never none
            gs = min(band_h * .5, (x1 - x0) * .7)
            out.append(_fx.rect((x0 + x1) / 2 - gs * .64, band_y + band_h / 2 - gs * .64, gs * 1.28, gs * 1.28,
                                "fx-pl-glyph-bg"))
            out.append(_fx.glyph(key, (x0 + x1) / 2, band_y + band_h / 2, gs, "fx-mk-gl"))
        # age ruler
        ry = band_y + band_h + (14 if wide else 10)
        out.append(_fx.line(x, ry, x + w, ry, "fx-axis"))
        for age in range(0, total + 1, 5):
            tx = x + age * scale
            long = age % 10 == 0
            out.append(_fx.line(tx, ry, tx, ry + (8 if long else 4), "fx-axis"))
            if long and (wide or age % 20 == 0):
                out.append(_fx.text(tx, ry + (26 if wide else 22), bound.scale(str(age)), "fx-small fx-num", "middle"))
        # enlargement of the first period into its seven sub-periods
        ey, eh = y + h * .62, h * .14
        x0, x1 = xs[0], xs[1]
        out.append(_fx.path(f"M{_fx.f(x0)} {_fx.f(band_y + band_h)}L{_fx.f(x)} {_fx.f(ey)}"
                            f"M{_fx.f(x1)} {_fx.f(band_y + band_h)}L{_fx.f(x + w * .62)} {_fx.f(ey)}", "fx-curve-dim"))
        sub_w = w * .62 / 7
        lords = [k for k, _ in seq[:7]]
        for j in range(7):
            sx = x + j * sub_w
            out.append(_fx.rect(sx, ey, sub_w, eh, "fx-cell"))
            out.append(_fx.glyph(lords[j], sx + sub_w / 2, ey + eh / 2, eh * .5, "fx-mk-gl"))
        out.append(_fx.rect(x - 4, ey - 4, w * .62 + 8, eh + 8, "fx-inset-frame"))
        # profection: one house a year
        pcx, pcy, pr = x + w * .84, ey + eh / 2, min(w * .12, h * .2)
        out.append(_fx.circle(pcx, pcy, pr, "fx-wh-ring"))
        out.append(_fx.circle(pcx, pcy, pr * .45, "fx-wh-hub"))
        for k in range(12):
            out.append(_fx.line(*_fx.wheel_point(pcx, pcy, pr, 180 + 30 * k),
                                *_fx.wheel_point(pcx, pcy, pr * .45, 180 + 30 * k), "fx-wh-whole"))
        arcs = "".join(_arc(pcx, pcy, pr * .73, 180 + 30 * k + 6, 180 + 30 * k + 24) for k in range(3))
        out.append(_fx.path(arcs, "fx-pl-step"))
        for k in range(3):
            ax, ay = _fx.wheel_point(pcx, pcy, pr * .73, 180 + 30 * k + 24)
            out.append(_fx.circle(ax, ay, 2.6, "fx-wh-dot"))
        calls = "".join([
            _callout((xs[2] + xs[3]) / 2, band_y, (xs[2] + xs[3]) / 2, y + 4, "A", layout),
            _callout(xs[4], band_y, xs[4] + (26 if wide else 18), y + 4, "B", layout),
            _callout(x + w * .46, ry, x + w * .46, ry + (44 if wide else 34), "C", layout),
            _callout(x + sub_w * 2.5, ey + eh, x + sub_w * 2.5, ey + eh + (30 if wide else 24), "D", layout),
            _callout(*_fx.wheel_point(pcx, pcy, pr * .73, 222), pcx - pr * 1.25, ey + eh + (30 if wide else 24), "E", layout),
        ])
        return "".join(out), calls

    names = "、".join(BODY_ZH[k] for k, _ in seq)
    items = [
        ("A", "大段（主時間主星）", f"人生切成依序輪值的長段；這條是日生盤的法達，順序是{names}。"),
        ("B", "交接點", "一段結束、下一段的主星接手的那一刻；算到日，不是整年。"),
        ("C", "年齡尺", "從出生量起的實際年數，每格五年。"),
        ("D", "小段（副時間主星）", "放大框：一個大段再平分給七顆星，從大段主星自己起輪。"),
        ("E", "小限", "另一種時間主星：從上升星座起，一年走一個星座。"),
    ]
    return draw, items


# --- plate 3: the anatomy of a sign's dignities ------------------------------------

def _dignities(bound: _fx.Bound, tables: dict):
    sign = "aries"
    ruler = tables["domicile"][sign]
    exalted = tables["exaltation"][sign]
    rows = [("廟", [(ruler, 30)]), ("旺", [(exalted, 30)]), ("三分性", [(p, 10) for p in tables["fire"]]),
            ("界", list(tables["bounds"])), ("面", [(p, 10) for p in tables["faces"]])]

    def draw(layout, x, y, w, h):
        wide = layout == "fx-wide"
        out = []
        # the zodiac, with the dissected sign drawn out of it
        R = h * .3 if wide else min(h * .2, w * .22)
        cx, cy = x + R + 4, y + R + 6
        out += [_fx.circle(cx, cy, R, "fx-wh-ring"), _fx.circle(cx, cy, R * .62, "fx-wh-line")]
        for k in range(12):
            out.append(_fx.line(*_fx.wheel_point(cx, cy, R, 180 + 30 * k), *_fx.wheel_point(cx, cy, R * .62, 180 + 30 * k),
                                "fx-wh-whole"))
            gx, gy = _fx.wheel_point(cx, cy, R * .81, 180 + 30 * k + 15)
            out.append(_fx.glyph(SIGN_KEYS[k], gx, gy, R * .2, "fx-mk-gl"))
        out.append(_fx.path(_sector(cx, cy, R * .62, R, 180, 210), "fx-pl-cut"))
        # the ruler: thirty degrees across, one row per dignity
        lx = x + (R * 2 + 96 if wide else 74)
        lw = x + w - lx
        top = y + (14 if wide else R * 2 + 40)
        rh = (h - (top - y) - 40) / len(rows)
        for a, yy in ((210, top), (180, top + rh * len(rows))):
            out.append(_fx.line(*_fx.wheel_point(cx, cy, R, a), lx, yy, "fx-curve-dim"))
        for i, (label, segs) in enumerate(rows):
            ry = top + i * rh
            out.append(_fx.text(lx - 10, ry + rh / 2 + 5, label, "fx-small", "end"))
            pos = 0
            for planet, deg in segs:
                sx, sw = lx + pos * lw / 30, deg * lw / 30
                out.append(_fx.rect(sx, ry + 3, sw, rh - 6, "fx-cell"))
                out.append(_fx.glyph(planet, sx + sw / 2, ry + rh / 2, min(rh * .5, sw * .6), "fx-mk-gl"))
                pos += deg
        by = top + rh * len(rows)
        out.append(_fx.line(lx, by + 6, lx + lw, by + 6, "fx-axis"))
        for d in range(0, 31, 5):
            tx = lx + d * lw / 30
            out.append(_fx.line(tx, by + 6, tx, by + (14 if d % 10 == 0 else 10), "fx-axis"))
            if d % 10 == 0:
                out.append(_fx.text(tx, by + (32 if wide else 28), bound.scale(f"{d}°"), "fx-small fx-num", "end" if d == 30 else "middle"))
        calls = "".join(_tag(lx - (82 if wide else 62), top + i * rh + rh / 2, letter, layout)
                        for i, letter in enumerate("ABCDE"))
        calls += _callout(*_fx.wheel_point(cx, cy, R * .95, 195), cx - R * .2, cy + R + (24 if wide else 18), "F", layout)
        return "".join(out), calls

    fire = "、".join(BODY_ZH[p] for p in tables["fire"])
    items = [
        ("A", "廟", f"星座的主人；牡羊的主人是{BODY_ZH[ruler]}。正對面的天秤是它的陷。"),
        ("B", "旺", f"在這個星座特別有力的星；牡羊是{BODY_ZH[exalted]}。正對面是弱。"),
        ("C", "三分性", f"火象三宮共用的三位主星：{fire}（Dorotheus 的日、夜、共主）。"),
        ("D", "界", "星座內長短不一的五段；這裡畫的是埃及界，本站另有三套並列。"),
        ("E", "面", "每十度一段，照迦勒底順序輪替。"),
        ("F", "取出的星座", "從黃道帶拉出牡羊，攤平成三十度的尺。"),
    ]
    return draw, items


# --- plate 4: the anatomy of an aspect ----------------------------------------------

def _aspects(bound: _fx.Bound, tables: dict):
    aspects = tables["aspects"]

    def draw(layout, x, y, w, h):
        wide = layout == "fx-wide"
        cx, cy = x + w / 2, y + h / 2
        R = min(w, h) / 2 - (24 if wide else 18)
        start = 180  # the reference point on the left
        out = [_fx.circle(cx, cy, R, "fx-wh-ring"), _fx.circle(cx, cy, R * .86, "fx-wh-line")]
        for k in range(12):
            out.append(_fx.line(*_fx.wheel_point(cx, cy, R, start - 15 + 30 * k),
                                *_fx.wheel_point(cx, cy, R * .86, start - 15 + 30 * k), "fx-wh-whole"))
        px, py = _fx.wheel_point(cx, cy, R * .86, start)
        letters = {}
        for key, zh, angle, distance in aspects:
            if angle == 0:
                continue
            a = start - angle  # the upper half
            ex, ey = _fx.wheel_point(cx, cy, R * .86, a)
            out.append(_fx.line(px, py, ex, ey, "fx-pl-chord" if angle != 120 else "fx-pl-chord-on"))
            out.append(_fx.circle(ex, ey, 4, "fx-mk"))
            lx, ly = _fx.wheel_point(cx, cy, R * .86 + (34 if wide else 26), a)
            out.append(_fx.text(lx, ly + 5, bound.scale(f"{angle}°"), "fx-small fx-num", "middle"))
            letters[key] = (ex, ey, a)
        # orb: the band around the trine where the aspect still counts
        out.append(_fx.path(_sector(cx, cy, R * .72, R * .86, start - 128, start - 112), "fx-pl-orb"))
        # sign count for the whole-sign layer: numbered cells from the reference sign
        for k in range(5):
            gx, gy = _fx.wheel_point(cx, cy, R * .93, start - 30 * k)
            out.append(_fx.text(gx, gy + 5, bound.scale(str(k + 1)), "fx-small fx-num", "middle"))
        out.append(_fx.circle(px, py, 6, "fx-mk-on"))
        far = R + (30 if wide else 22)
        tag = lambda a: _fx.wheel_point(cx, cy, far, a)
        calls = [_callout(px, py, *tag(start + 14), "A", layout)]
        for letter, key in zip("BCDE", ("sextile", "square", "trine", "opposition")):
            ex, ey, a = letters[key]
            calls.append(_callout(ex, ey, *tag(a - 12 if key != "opposition" else a + 14), letter, layout))
        calls.append(_callout(*_fx.wheel_point(cx, cy, R * .72, start - 120), *_fx.wheel_point(cx, cy, R * .42, start - 120),
                              "F", layout))
        calls.append(_callout(*_fx.wheel_point(cx, cy, R * .93, start - 45), *tag(start - 45), "G", layout))
        return "".join(out), "".join(calls)

    name = {key: zh for key, zh, _, _ in aspects}
    count = {key: d for key, _, _, d in aspects}
    items = [
        ("A", "起點", "任一顆星；合（同一位置）不另畫。"),
        *[(letter, name[key], f"相隔 {bound.scale(str(count[key]))} 個星座，或黃經相差這個角度。")
          for letter, key in zip("BCDE", ("sextile", "square", "trine", "opposition"))],
        ("F", "容許度", "度數相位的寬限（拱兩側的框）：角度差在這個範圍內仍算成立；寬度各家不同。"),
        ("G", "星座相位", "只數星座、不看度數：外圈的數字就是從起點的星座數過去。"),
    ]
    return draw, items


PLATES = {
    "plate-houses": ("宮位制的構造", "houses", (440, 440), None),
    "plate-time-lords": ("時間主星的構造", "time_lords", (460, 380), None),
    "plate-dignities": ("尊貴的構造", "dignities", (480, 340), 400),
    "plate-aspects": ("相位的構造", "aspects", (440, 440), None),
}

# Room around a drawing for the tags that stand outside it.
_DRAWING_MARGIN = 24

CAPTIONS = {
    "plate-houses": "宮位制的構造。示意圖，不是任何一張盤：軸點與宮頭的位置是為了說明而畫的。",
    "plate-time-lords": "時間主星的構造。大段的長短照本站的法達表依比例畫，小段只畫順序、不照比例。",
    "plate-dignities": "一個星座的尊貴，以牡羊為例。只看整個星座的層（廟、旺）畫成整條，分段的層照度數畫。",
    "plate-aspects": "相位的構造。上半圈從起點量出四種傳統相位；下半圈對稱，沒有重畫。",
}


def _maker(fid: str, bound: _fx.Bound, tables: dict):
    kind = PLATES[fid][1]
    return {"houses": lambda: _houses(bound), "time_lords": lambda: _time_lords(bound, tables),
            "dignities": lambda: _dignities(bound, tables), "aspects": lambda: _aspects(bound, tables)}[kind]()


def drawing(fid: str, tables: dict | None = None) -> str:
    """The plate's drawing with its lettered parts, whole, and without the frame, key and caption: for a surface that
    has its own frame and no room for the key."""
    width, height = PLATES[fid][2]
    draw, _ = _maker(fid, _fx.Bound(), _tables() if tables is None else tables)
    art, callouts = draw("fx-wide", _DRAWING_MARGIN, _DRAWING_MARGIN, width, height)
    return (f'<svg class="fx-wide" viewBox="0 0 {width + 2 * _DRAWING_MARGIN} {height + 2 * _DRAWING_MARGIN}" '
            f'xmlns="http://www.w3.org/2000/svg">{art}{callouts}</svg>')


def plate(fid: str, number: str, tables: dict | None = None) -> str:
    tables = _tables() if tables is None else tables
    bound = _fx.Bound()
    title, _, (aw, ah), nh = PLATES[fid]
    draw, items = _maker(fid, bound, tables)
    wide = _compose("fx-wide", fid, aw, ah, draw, items)
    narrow = _compose("fx-narrow", fid, aw, ah, draw, items, nh)
    alt = title + "。" + "；".join(f"{letter}，{term}：{gloss}" for letter, term, gloss in items)
    caption = f"<b>{bound.label(number)}</b>{CAPTIONS[fid]}"
    return _fx.figure(fid=fid, title=alt, caption=caption, art=_fx.FigureArt(wide, narrow, [], ""), bound=bound)
