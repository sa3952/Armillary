"""單步守護行星表：七政所在星座的廟主，以及廟主自己落在哪個星座。

欄位叫廟主，不叫處置者：中世紀文獻（Māshāʾallāh, De receptione；Bonatti, De astronomia,
Tr.3 Pt.2 Cap. XIII）的 dispositio 指接合時由尊貴主交付，這裡只是靜態查表。不輸出鏈、
終點與迴圈。出處見方法登記 `domicile_lords`。
"""

from .aspects import _whole_sign_configuration
from .dignity_tables import DOMICILE_SIGNS, SIGNS
from .essential_dignities import _base_object
from .method_status import method_head
from .module_state import PRODUCT_FORMULA_SOURCE, computed_receipt
from .source_reading import ORIGINAL_LANGUAGE_READ, TRANSLATION_READ, cited, reference_only
from .trace import Trace

SIGN_TO_DOMICILE_LORD = {
    sign: planet for planet, signs in DOMICILE_SIGNS.items() for sign in signs
}


def compute_domicile_lords(bodies: list[dict], trace: Trace) -> dict:
    """``bodies``: the seven classical planets, each with key and longitude."""

    placed = {body["key"]: body for body in bodies}
    rows = []
    for body in bodies:
        base = _base_object(body)
        lord = SIGN_TO_DOMICILE_LORD[base["sign"]]
        lord_body = placed[lord]
        rows.append({
            "key": base["key"],
            "sign": base["sign"],
            "domicile_lord": lord,
            "domicile_lord_is_self": lord == base["key"],
            "domicile_lord_sign": _base_object(lord_body)["sign"],
            "whole_sign_relation": _whole_sign_configuration(body["longitude"], lord_body["longitude"]),
        })
    trace.add("單步守護行星表", note="查七政的廟（domicile）表；不輸出鏈、終點與迴圈。", result={"列數": len(rows)})
    return {
        **method_head("traditional_seven_domicile_lord_lookup_v1", "domicile_lords", source_ref="domicile_lords"),
        **computed_receipt(PRODUCT_FORMULA_SOURCE),
        "participant_scope": "classical_seven_planets_only",
        "rows": rows,
        "interpretation": None,
        "score": None,
    }


METHOD_SOURCE_ENTRIES: dict[str, dict] = {
    "domicile_lords": {
        "applies_to": "derived_methods.domicile_lords",
        "definition": (
            "For each classical planet: the lord of the domicile of the sign it is in, the sign that lord is "
            "in, and the whole-sign relation between the two. One step of a table lookup; no chain, end point "
            "or loop is written."
        ),
        "naming": (
            "Named domicile lord, not dispositor: in the medieval texts dispositio is the handing over of "
            "a planet's matter at a joining, a different technique."
        ),
        "sources": (
            cited("Dorotheus, Carmen Astrologicum I.12 §4 and I.27 §2, trans. Dykes 2017, pp.77, 107",
                  "the earliest explicit uses read of looking to the lord of the sign a planet is in",
                  TRANSLATION_READ, "read at the printed pages of Dykes's English translation"),
            reference_only(
                "Vettius Valens, Anthologies II.2 and IV.16",
                "the single step is implied in the two-step rule, the lord of the lord; the chapter numbers "
                "are those of the research notes and the edition's numbering is not checked",
            ),
            cited("Māshāʾallāh, De receptione, Venice 1519",
                  "dispositio is the handing over at a joining, to the point where no joining remains",
                  TRANSLATION_READ, ("read at the printed folios of the Latin translation by John of Seville (medieval "
                                       "transmission), Venice 1519; incipit f.130va, ch.1 f.130vb")),
            cited("Bonatti, De astronomia, Tr.3 Pt.2 Cap. XIII, Basel 1550, cols.142-143",
                  "dispositio in the same sense of a handing over at a joining",
                  ORIGINAL_LANGUAGE_READ, "read at the printed columns of the 1550 print"),
        ),
    },
}
