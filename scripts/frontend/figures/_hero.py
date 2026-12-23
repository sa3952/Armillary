"""The home hero's chart wheel and time ruler: the demonstration chart (`_demo`) and its hundred profected years as the
product answers them, drawn as static markup. The markup alone is the finished picture; `scripts/frontend/scripts/hero.js`
only moves the sector and the cursor to the visitor's date.
"""
from __future__ import annotations

import datetime as dt
import math

from . import _demo
from ._common import SIGNS, product_client

# The year drawn without a script, so that the committed page does not change with the build's date.
AGE = 36
SIGN_KEYS = ("aries", "taurus", "gemini", "cancer", "leo", "virgo", "libra", "scorpio", "sagittarius", "capricorn",
             "aquarius", "pisces")
GLYPH = {"sun": "日", "moon": "月", "mercury": "水", "venus": "金", "mars": "火", "jupiter": "木", "saturn": "土"}
LORD = {key: text + ("星" if key in ("mercury", "venus", "mars", "jupiter", "saturn") else "")
        for key, text in GLYPH.items()} | {"sun": "太陽", "moon": "月亮"}
RULER = (1990, 2070)
OUT, SIGN_R, HOUSE_R, BODY_R, ASPECT_R = 495, 375, 310, 252, 198
SEPARATION = 17.0

def _years() -> list[dict]:
    demo = _demo.DEMO
    payload = {key: demo[key] for key in ("datetime", "location", "timezone")}
    payload["annual"] = {"target_kind": "completed_years", "target_value": AGE, "include_profection": True,
                         "include_year_boundaries": True}
    with product_client(annual=True) as post:
        return post("/api/chart/annual?projection=detailed", payload)["year_boundaries"]["years"]

def _cycle(years: list[dict]) -> list[tuple[str, str]]:
    """The twelve (sign, lord) pairs; refused unless the hundred years repeat them."""
    cycle = [(year["profection_sign"], year["year_lord"]) for year in years[:12]]
    birth = _demo.DEMO["datetime"]["year"]
    for age, year in enumerate(years):
        if (year["completed_years"], year["profection_sign"], year["year_lord"]) != (age, *cycle[age % 12]) or \
                not year["start"]["local_date"].startswith(f"{birth + age}-"):
            raise RuntimeError(f"the profected years do not repeat every twelve at age {age}")
    return cycle

def _point(longitude: float, radius: float, asc: float) -> tuple[float, float]:
    angle = math.pi + math.radians(longitude - asc)
    return radius * math.cos(angle), -radius * math.sin(angle)

def _xy(longitude: float, radius: float, asc: float) -> str:
    x, y = _point(longitude, radius, asc)
    return f"{x:.1f} {y:.1f}"

def _spread(longitudes: dict[str, float]) -> dict[str, float]:
    keys = sorted(longitudes, key=longitudes.__getitem__)
    shown = [longitudes[key] for key in keys]
    for _ in range(40):
        for i in range(len(shown)):
            j = (i + 1) % len(shown)
            gap = (shown[j] - shown[i]) % 360
            if gap < SEPARATION:
                shown[i] -= (SEPARATION - gap) / 2
                shown[j] += (SEPARATION - gap) / 2
    return dict(zip(keys, shown))

def _text(x: float, y: float, text: str, name: str) -> str:
    return f'<text class="{name}" x="{x:.1f}" y="{y:.1f}" text-anchor="middle" dominant-baseline="central">{text}</text>'

def _circle(radius: int, name: str) -> str:
    return f'<circle class="{name}" r="{radius}" pathLength="1"/>'

def _wheel(chart: dict, lord: str) -> str:
    data = chart["astronomical_data"]
    asc, mc = data["angles"]["asc"], data["angles"]["mc"]
    first = int(asc // 30)
    lon = {body["key"]: body["longitude"] for body in data["bodies"] if body["key"] in GLYPH}
    out = ['<svg class="hw-wheel" viewBox="-600 -560 1200 1120" focusable="false">',
           _circle(OUT, "hw-ring hw-d0"), _circle(SIGN_R, "hw-ring hw-d1"), _circle(HOUSE_R, "hw-ring hw-soft hw-d2"),
           _circle(ASPECT_R, "hw-ring hw-soft hw-d3")]
    start = first * 30
    sector = (f"M{_xy(start, OUT, asc)}A{OUT} {OUT} 0 0 0 {_xy(start + 30, OUT, asc)}L{_xy(start + 30, SIGN_R, asc)}"
              f"A{SIGN_R} {SIGN_R} 0 0 1 {_xy(start, SIGN_R, asc)}Z")
    out.append(f'<g class="hw-judge"><path class="hw-sector" d="{sector}"/></g>')
    out.append('<g class="hw-signs">')
    for i in range(12):
        out.append(f'<path class="hw-div" d="M{_xy(i * 30, SIGN_R, asc)}L{_xy(i * 30, OUT, asc)}"/>')
        out.append(_text(*_point(i * 30 + 15, (SIGN_R + OUT) / 2, asc), SIGNS[i], "hw-sign"))
        house = (i - first) % 12 + 1
        out.append(_text(*_point(i * 30 + 15, (HOUSE_R + SIGN_R) / 2, asc), str(house), "hw-house"))
    out.append("</g>")
    for longitude, label in ((asc, "上升"), (mc, "天頂")):
        out.append(f'<path class="hw-axis hw-d4" pathLength="1" d="M{_xy(longitude, ASPECT_R, asc)}'
                   f'L{_xy(longitude, OUT + 8, asc)}"/>')
    out.append('<g class="hw-labels">')
    out.append(_text(-OUT - 66, _point(asc, OUT, asc)[1], "上升", "hw-angle"))
    out.append(_text(_point(mc, OUT + 45, asc)[0], _point(mc, OUT + 45, asc)[1], "天頂", "hw-angle"))
    out.append("</g>")
    for pair in chart["derived_methods"]["aspects"]["pairs"]:
        a, b = pair["body_a"], pair["body_b"]
        kinds = pair.get("aspects_in_orb") or []
        if a in lon and b in lon and kinds and kinds[0] != "conjunction":
            hard = " hw-hard" if kinds[0] in ("square", "opposition") else ""
            out.append(f'<path class="hw-aspect{hard}" d="M{_xy(lon[a], ASPECT_R, asc)}L{_xy(lon[b], ASPECT_R, asc)}"/>')
    shown = _spread(lon)
    out.append('<g class="hw-bodies">')
    for key in lon:
        x, y = _point(shown[key], BODY_R, asc)
        mark = " is-lord" if key == lord else ""
        out.append(f'<g class="hw-body{mark}" data-body="{key}">'
                   f'<path class="hw-mark" d="M{_xy(lon[key], SIGN_R, asc)}L{_xy(lon[key], SIGN_R - 20, asc)}"/>'
                   f'<circle cx="{x:.1f}" cy="{y:.1f}" r="38"/>{_text(x, y, GLYPH[key], "hw-glyph")}</g>')
    out.append("</g></svg>")
    return "".join(out)

def _ruler(years: list[dict]) -> str:
    first, last = RULER
    span = last - first
    today = dt.date.fromisoformat(years[AGE]["start"]["local_date"])
    x = 1000 * (today - dt.date(first, 1, 1)).days / (dt.date(last, 1, 1) - dt.date(first, 1, 1)).days
    ticks = "".join(f"M{1000 * i / span:g} {8 if i % 10 == 0 else 16}V28" for i in range(span + 1))
    labels = "".join(f"<span>{year}</span>" for year in range(first, last + 1, 20))
    return ('<div class="hw-ruler"><svg viewBox="0 0 1000 32" preserveAspectRatio="none" focusable="false">'
            f'<path class="hw-tick" d="M0 28H1000{ticks}"/>'
            f'<g class="hw-cursor" transform="translate({x:.1f} 0)"><path d="M0 0V32"/></g></svg>'
            f'<div class="hw-years">{labels}</div></div>')

def markup() -> str:
    chart, years = _demo.answers()["chart"], _years()
    cycle = _cycle(years)
    sign, lord = cycle[AGE % 12]
    sign_name = SIGNS[SIGN_KEYS.index(sign)]
    when, where = _demo.DEMO["datetime"], "臺北"
    born = f"{when['year']}-{when['month']:02d}-{when['day']:02d}"
    starts = ",".join(year["start"]["local_date"][5:].replace("-", "") for year in years)
    turns = ",".join(f"{SIGNS[SIGN_KEYS.index(s)]}:{key}:{LORD[key]}" for s, key in cycle)
    label = (f"合成範例盤（{born} {when['hour']}:{when['minute']:02d} {where}）與它的年度小限時間尺："
             f"{AGE} 歲那年小限在{sign_name}，年主星{LORD[lord]}。")
    readout = (f'<p class="hw-read"><span class="keep"><span class="hw-when">範例</span> <b class="hw-age">{AGE} 歲</b></span> · '
               f'<span class="keep">年度小限 <b class="hw-signname">{sign_name}</b></span> · '
               f'<span class="keep">年主星 <b class="hw-lordname">{LORD[lord]}</b></span></p>')
    return (f'    <figure class="hw" data-born="{born}" data-starts="{starts}" data-turns="{turns}">\n'
            f'      <div class="hw-art" role="img" aria-label="{label}">\n'
            f'        {_wheel(chart, lord)}\n'
            f'        <div class="hw-time">{_ruler(years)}{readout}</div>\n'
            f'      </div>\n'
            f'      <figcaption>合成範例，不是任何人的盤：{born} {when["hour"]}:{when["minute"]:02d} {where}，整宮制。'
            f'朱紅是那一年輪到的星座；「今天」取自你的裝置時鐘，不會送出。</figcaption>\n'
            f'    </figure>')
