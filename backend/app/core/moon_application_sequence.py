"""月亮入相序列：到界線之前，月亮依序與哪些行星完成相位，以及上一個分離的相位。

「序列」是本站的組織方式，原典沒有這個術語。界線依選項：換座（sign_exit）或再走 30°
（next_30_degrees）。只列天文事實，不判截斷、阻擋、禁止或挫敗，也不判月空亡。
出處見方法登記 `moon_application_sequence`。
"""

from .bodies import memoized_longitudes
from .dignity_tables import SIGNS
from .formatting import normalize_longitude
from .method_status import method_head
from .module_state import Applicability, PRODUCT_FORMULA_SOURCE, computed_receipt, frame_table_refusal
from .moon import (
    BODY_ID_BY_KEY,
    DEFAULT_VOC_METHOD,
    VOC_HELLENISTIC_30_METHOD,
    _EXACT_NOW_ROOT_TOLERANCE_DAYS,
    _VOC_OTHER_BODY_KEYS,
    _find_aspect_perfections,
    find_voc_candidates,
)
from .source_reading import ORIGINAL_LANGUAGE_READ, TRANSLATION_READ, cited
from .time_utils import jd_ut_to_iso_utc
from .trace import Trace

SOURCE_REF = "moon_application_sequence"
ASPECT_KEY_BY_ANGLE = {0: "conjunction", 60: "sextile", 90: "square", 120: "trine", 180: "opposition"}
HORIZON_METHOD = {"sign_exit": DEFAULT_VOC_METHOD, "next_30_degrees": VOC_HELLENISTIC_30_METHOD}
# Saturn's eight Ptolemaic aspect points split the circle into arcs of at most 60 degrees. The Moon gains on
# Saturn by at least about 11.57 degrees a day (slowest Moon 11.7 minus fastest direct Saturn 0.134), so she
# perfects some aspect to Saturn at least every 60 / 11.57 = 5.19 days; 6 days always reaches the last one.
LAST_SEPARATION_WINDOW_DAYS = 6.0


def _sign(longitude: float) -> str:
    return SIGNS[int(normalize_longitude(longitude) // 30.0) % 12]


def _event(kind: str, source: dict | None, time_days: float, jd_ut: float, longitude_at, now: dict) -> dict:
    moment = jd_ut + time_days
    moon = longitude_at(BODY_ID_BY_KEY["moon"], moment)
    item = {
        "kind": kind,
        "time_days": time_days,
        "time_utc": jd_ut_to_iso_utc(moment),
        "moon_longitude_at_event": normalize_longitude(moon),
        "moon_sign_at_event": _sign(moon),
    }
    if source is None:
        return item
    other = longitude_at(BODY_ID_BY_KEY[source["body_key"]], moment)
    other_sign = _sign(other)
    return {
        **item,
        "body_key": source["body_key"],
        "aspect_key": ASPECT_KEY_BY_ANGLE[source["aspect_angle"]],
        "aspect_angle": source["aspect_angle"],
        "other_longitude_at_event": normalize_longitude(other),
        "other_sign_at_event": other_sign,
        "other_sign_differs_at_event": other_sign != now[source["body_key"]],
        "solver_evidence": source["solver_evidence"],
    }


def _real_axis_evidence(evidence: dict) -> dict:
    """Mirrored time s is real offset -s, and the separation there is the same value, so the bracket's ends swap."""
    bracket = evidence["bracket"]
    return {
        **evidence,
        "bracket": {
            "low_days": 0.0 - bracket["high_days"],
            "high_days": 0.0 - bracket["low_days"],
            "low_offset_degrees": bracket["high_offset_degrees"],
            "high_offset_degrees": bracket["low_offset_degrees"],
        },
    }


def _last_separation(others: list[dict], jd_ut: float, longitude_at, now: dict) -> dict | None:
    """The latest perfection strictly before the moment: the same search run on mirrored time.

    A root found exact at the moment may lie a few seconds behind it; the mirrored search returns it among the
    present roots, so those with mirrored time above the solver's tolerance count too. A root at the moment is
    not past.
    """

    def mirrored(body_id: int, moment: float) -> float:
        return longitude_at(body_id, 2.0 * jd_ut - moment)

    past: list[dict] = []
    for body in others:
        present, future = _find_aspect_perfections(
            BODY_ID_BY_KEY["moon"], body, jd_ut, mirrored, LAST_SEPARATION_WINDOW_DAYS)
        past.extend(event for event in present if event["time_days"] > _EXACT_NOW_ROOT_TOLERANCE_DAYS)
        past.extend(future)
    if not past:
        return None
    latest = min(past, key=lambda event: event["time_days"])
    source = {**latest, "solver_evidence": _real_axis_evidence(latest["solver_evidence"])}
    return _event("perfection", source, -latest["time_days"], jd_ut, longitude_at, now)


def compute_moon_application_sequence(
    bodies: list[dict], trace: Trace, *, jd_ut: float, longitude_at, horizon: str = "sign_exit"
) -> dict:
    moon = next(body for body in bodies if body["key"] == "moon")
    # One cache for the forward and the mirrored search, kept for this call only.
    longitude_at = memoized_longitudes(longitude_at)
    others = [{**body, "body_id": BODY_ID_BY_KEY[body["key"]]} for body in bodies if body["key"] in _VOC_OTHER_BODY_KEYS]
    now = {body["key"]: _sign(body["longitude"]) for body in others}
    found = find_voc_candidates(
        moon, others, trace, jd_ut=jd_ut, longitude_at=longitude_at,
        moon_id=BODY_ID_BY_KEY["moon"], method=HORIZON_METHOD[horizon],
    )
    head = {
        **method_head("moon_application_sequence_v1", "moon_application_sequence", source_ref=SOURCE_REF),
        **computed_receipt(PRODUCT_FORMULA_SOURCE),
        "horizon": horizon,
        "event_kind": "exact_perfection",
        "last_separation_search_window_days": LAST_SEPARATION_WINDOW_DAYS,
        "interpretation": None,
        "score": None,
    }
    solver_status = found.get("solver_status")
    if solver_status != "converged":
        return {**head, "solver_status": solver_status, "events": [], "exact_at_chart_moment": [],
                "simultaneous_boundary_events": [], "last_separation": None, "empty_sequence_reason": solver_status}
    timeline = [("perfection", event) for event in found["candidates"]]
    events = [_event(kind, event, event["time_days"], jd_ut, longitude_at, now) for kind, event in timeline]
    exit_days = found["time_to_sign_exit_hours"] / 24.0
    if horizon == "sign_exit" or exit_days <= found["search_horizon"]["time_hours"] / 24.0:
        events.append(_event("sign_exit", None, exit_days, jd_ut, longitude_at, now))
    events.sort(key=lambda event: event["time_days"])
    for position, event in enumerate(events, start=1):
        event["sequence_position"] = position
    trace.add("月亮入相序列", note="完成相位與換座事件依時間排序；不判截斷或阻擋。", result={"事件數": len(events)})
    return {
        **head,
        "solver_status": solver_status,
        "events": events,
        "exact_at_chart_moment": [
            _event("perfection", event, event["time_days"], jd_ut, longitude_at, now)
            for event in found["exact_at_chart_moment"]
        ],
        "simultaneous_boundary_events": [
            _event("perfection", event, event["time_days"], jd_ut, longitude_at, now)
            for event in found["simultaneous_boundary_events"]
        ],
        "last_separation": _last_separation(others, jd_ut, longitude_at, now),
        "empty_sequence_reason": None if timeline else "no_perfection_before_horizon",
    }


def moon_application_sequence_not_applicable(state: Applicability, trace: Trace, horizon: str = "sign_exit") -> dict:
    return {
        **method_head("moon_application_sequence_v1", "moon_application_sequence", source_ref=SOURCE_REF),
        **frame_table_refusal(state, trace, "月亮入相序列", "座標框不適用，未搜尋。"),
        "horizon": horizon,
        "events": [],
        "last_separation": None,
    }


METHOD_SOURCE_ENTRIES: dict[str, dict] = {
    SOURCE_REF: {
        "applies_to": "derived_methods.moon_application_sequence",
        "definition": (
            "The Moon's exact perfections of the conjunction and the four traditional aspects with the other "
            "classical planets, and her sign exit, in time order up to a horizon: the sign exit (default) or "
            "the next 30 degrees of her longitude. Each event states both bodies' positions and signs at the "
            "event and whether the other body's sign at the event differs from its sign at the chart moment. `last_separation` is the latest "
            "perfection within the stated window behind the chart moment; the window is an upper bound "
            "on the gap between the Moon's perfections with Saturn, whose eight aspect points leave arcs of at "
            "most 60 degrees, and it changes no void-of-course verdict. No source states this procedure "
            "whole: the sequence is this site's arrangement of facts the sources use one at a time."
        ),
        "not_modelled": (
            "Blocking, cutting off, prohibition and frustration are not judged; a perfection by an aspect "
            "reached only after the other body changes sign is listed with that fact, not removed."
        ),
        "sources": (
            cited("Firmicus Maternus, Mathesis IV, ed. Kroll and Skutsch 1897, Fasc. I, pp.209-231",
                  "the Moon's separation and application as pairs, leaving one planet and going to another, "
                  "each with a branch for no application; the sequence for the void course follows at IV.15, "
                  "to p.233",
                  ORIGINAL_LANGUAGE_READ, "read at the printed pages of the Latin edition"),
            cited("Māshāʾallāh, On Reception ch.2, trans. Dykes 2008, p.446",
                  "when the Moon is void, the next sign is looked at for the first planet she joins; the "
                  "default horizon here stops at the sign exit",
                  TRANSLATION_READ, "read at the printed page of Dykes's English translation"),
            cited("Dorotheus, Carmen Astrologicum IV.2 §62-66, trans. Dykes 2017 (2nd ed.), p.213, notes 74-80",
                  "an application shows what is to come and a separation what is past",
                  TRANSLATION_READ, "read at the printed page of Dykes's English translation, 2nd edition"),
            cited("Sahl, Fifty Judgments 7-8, trans. Dykes 2008, p.53",
                  "an application shows what is to come and a separation what is past",
                  TRANSLATION_READ,
                  "read in Dykes's English translation; the page number is inferred from the text layer and "
                  "the book's index"),
        ),
    },
}
