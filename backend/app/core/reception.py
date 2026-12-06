"""接納：事實層加具名條件層。事實是每個有序對（placed、lord）lord 在 placed 所在持有哪些尊貴、兩星有何接觸。

事實不隨作者改變；具名條件並列，不選一派。不輸出分數、強弱或判語；Lilly 1647 p.115 的互容分數不進入。
"""

from typing import Any

from .source_reading import ORIGINAL_LANGUAGE_READ, TRANSLATION_READ, cited
from .aspects import APPLYING_STATES, _whole_sign_configuration
from .dignity_tables import (
    CHALDEAN_ORDER,
    DETRIMENT_SIGNS,
    DOMICILE_SIGNS,
    DOROTHEAN,
    ELEMENTS,
    EXALTATION_SIGNS,
    FALL_SIGNS,
    LILLY_COMPACT,
    SIGNS,
    TRIPLICITY_IDS,
)
from .essential_dignities import (
    _base_object,
    _bounds_profile,
    _decan_profile,
    _triplicity_profile,
)
from .method_status import method_head
from .module_state import PRODUCT_FORMULA_SOURCE, computed_receipt
from .trace import Trace

_DEGREE_CONTACT_STATES = {APPLYING_STATES[0], APPLYING_STATES[1]}
_UNREAD_STATES = {APPLYING_STATES[3], None}


def _bounds_fact(lord: str, place: dict, profile: str, sect_is_day: bool | None) -> dict:
    ruler = _bounds_profile(profile, [place], sect_is_day)["objects"][0]["ruler"]
    return {"table_profile": profile, "held": None if ruler is None else ruler == lord}


def _face_fact(lord: str, place: dict, profile: str) -> dict:
    face = _decan_profile(profile, [place])["objects"][0]
    return {"table_profile": profile, "held": None if face["ruler_type"] != "planet" else face["ruler"] == lord}


def _triplicity_fact(lord: str, place: dict, profile: str, sect_is_day: bool | None) -> dict:
    rulers = _triplicity_profile(profile, [place], sect_is_day)["objects"][0]["selected_rulers"]
    return {"table_profile": profile, "held": None if rulers is None else lord in rulers}


def _lord_holds(lord: str, place: dict, tables: dict, sect_is_day: bool | None) -> dict:
    """What ``lord`` holds at ``place``, one item per chosen table; held None where the sect is unknown."""

    sign = _base_object(place)["sign"]
    return {
        "domicile": sign in DOMICILE_SIGNS[lord],
        "exaltation": sign == EXALTATION_SIGNS[lord],
        "triplicity": [_triplicity_fact(lord, place, profile, sect_is_day) for profile in tables["triplicity"]],
        "bounds": [_bounds_fact(lord, place, profile, sect_is_day) for profile in tables["bounds"]],
        "face": [_face_fact(lord, place, profile) for profile in tables["face"]],
    }


def _pair_index(aspects: dict | None) -> dict[frozenset[str], dict] | None:
    if not aspects or aspects.get("executed") is not True:
        return None
    return {frozenset((pair["body_a"], pair["body_b"])): pair for pair in aspects["pairs"]}


def _contact(placed: dict, lord: dict, pairs: dict[frozenset[str], dict] | None) -> dict:
    whole_sign = _whole_sign_configuration(placed["longitude"], lord["longitude"])
    if pairs is None:
        return {"whole_sign": whole_sign, "degree_contact": None, "degree_contact_aspects": None}
    pair = pairs.get(frozenset((placed["key"], lord["key"])))
    in_orb = [] if pair is None else [target for target in pair["aspect_targets"] if target["in_orb"]]
    targets = [
        {"key": target["key"], "applying": target["applying"]}
        for target in in_orb
        if target["applying"] in _DEGREE_CONTACT_STATES
    ]
    # An in-orb target whose motion cannot be read (a station, or no state) may be applying: unknown, not false.
    unknown = any(target["applying"] in _UNREAD_STATES for target in in_orb)
    degree_contact = True if targets else (None if unknown else False)
    return {"whole_sign": whole_sign, "degree_contact": degree_contact, "degree_contact_aspects": targets}


NOT_EVALUABLE = "not_evaluable"
DOROTHEAN_TABLE, LILLY_TABLE = TRIPLICITY_IDS[0], TRIPLICITY_IDS[2]
# Lilly's own bounds and faces (the set his peregrine test uses, p.104 and p.112).
LILLY_BOUNDS_PROFILE = "lilly_received_bounds_1647_v1"
LILLY_FACE_PROFILE = "chaldean_planetary_faces_firmicus_ii_4_v1"

CONDITIONS: dict[str, dict[str, Any]] = {
    "masha_allah_on_reception_ch1_v1": {
        "rule": "domicile_or_exaltation_with_joining",
        "locked_triplicity_table": None,
        "sources": (cited(
            "Māshāʾallāh, De receptione, ch.1-12, Venice 1519, f.130v-135v", None, TRANSLATION_READ,
            "read at the printed folios of the Latin translation by John of Seville (medieval transmission), the whole"
            " book, incipit f.130va and ch.1 f.130vb; only domicile and exaltation receive (ch.1 'tantum'); terms, triplicities"
            " and decans first appear in ch.11, for the releaser, not as a reception condition",
        ),),
    },
    "sahl_introductorium_f113_v1": {
        "rule": "domicile_or_exaltation_or_two_minor_dignities_with_joining",
        "fall_rule": "placed_planet_in_the_lords_fall_received_by_two_minors_f113rb_refused_f113va_so_not_evaluable",
        # f.113rb 28-30 receives and f.113va 5-12 refuses the same case; per Dykes both sets of examples are additions of the 1493 Latin text.
        "fall_rule_basis": "contradiction_within_the_text_both_example_sets_latin_additions_per_dykes",
        "fall_rule_scope": "moon_or_lord_of_ascendant",
        # f.113va: the six examples put the Moon in the fall of the planet she applies to ("as from an enemy's house"),
        # which is the row's placed planet in the fall of its lord. Only the fall vetoes: no detriment, retrogradation,
        # combustion or cadent house.
        "fall_rule_direction": "placed_planet_sits_in_the_fall_of_the_lord_it_applies_to",
        "locked_triplicity_table": DOROTHEAN_TABLE,
        "triplicity_table_basis": "not_named_in_the_passage_examples_fit_dorothean_and_ptolemaic_dorothean_is_this_sites_choice",
        "not_modelled": [
            "joining_through_a_planet_joined_to_the_lord_f113rb_35_37",
            "void_moon_passing_into_the_next_sign_f113rb_38_41",
            "signifier_in_its_own_fall_applying_to_a_planet_with_no_domicile_or_exaltation_where_it_stands_f113va",
            "applied_to_planet_or_pusher_in_fall_receives_less_f113va",
        ],
        "sources": (cited("Sahl, Introductorium, De receptione planetarum, Venice 1519, f.113rb-va", None, TRANSLATION_READ,
                          "read at the printed folios of the Latin translation by John of Seville in the 1519 print (medieval"
                          " transmission), f.113rb-va"),),
    },
    "bonatti_tr3_pt2_cap13_v1": {
        "rule": "domicile_or_exaltation_or_two_minor_dignities_with_joining_by_body_or_aspect",
        "locked_triplicity_table": DOROTHEAN_TABLE,
        # Inference: Tr.2 Cap.XI defines day, night and partner lords; only the examples read all three regardless of sect.
        "triplicity_table_basis": "inferred_from_aries_examples_counting_jupiter_and_saturn_both_as_lords",
        "not_modelled": ["alchabitius_any_one_dignity_reported_and_neither_adopted_nor_rejected"],
        "sources": (cited("Bonatti, De astronomia, Tr.3 Pt.2 Cap. XIII (end), Basel 1550, cols.142-143", None,
                          ORIGINAL_LANGUAGE_READ, "read at the printed columns of the 1550 print, Cap. XIII; Cap. XIV (on returning virtue) read too, it adds no reception condition"),),
    },
    "lilly_1647_p112_mutual_v1": {
        "rule": "mutual_any_dignity_without_contact",
        "locked_triplicity_table": LILLY_TABLE,
        # Bounds and faces are Lilly's own, whatever tables were chosen, as in his peregrine test (p.112).
        "fixed_bounds_profile": LILLY_BOUNDS_PROFILE,
        "fixed_face_profile": LILLY_FACE_PROFILE,
        "sources": (cited("Lilly, Christian Astrology, 1647, p.112", None, ORIGINAL_LANGUAGE_READ,
                          "read at the printed page of the 1647 print, p.112"),),
    },
    "abu_mashar_great_introduction_vii_5_30a_v1": {
        "rule": "complete_reception_domicile_or_exaltation_or_two_minor_dignities_with_application",
        "locked_triplicity_table": None,
        # Every triplicity lord counts, by day and by night, whatever triplicity table was chosen.
        "fixed_triplicity_table": DOROTHEAN_TABLE,
        "triplicity_basis": "sect_free_every_triplicity_lord_counts",
        # 5.30a: one minor dignity alone is weak reception; two together, or domicile or exaltation, are complete.
        "single_minor_dignity": "weak_per_source_not_counted_as_complete",
        "not_modelled": [
            "reception_by_aspect_without_application_5_30b",
            "reception_by_agreement_of_signs_5_30b",
            "benefics_receive_each_other_mars_saturn_only_by_conjunction_sextile_trine_5_30b",
            "sun_receives_moon_from_all_signs_5_31",
            "mercury_from_virgo_strong_5_31",
            "strong_middling_weak_grades_5_31",
        ],
        "notes": [
            "al-Qabisi III[17]-[19] counts any dignity, with no pairing of minor dignities: see al_qabisi_introduction_iii_17_19_v1",
            "Ibn Ezra Reshit Hokhmah 7.28-30 follows this definition and adds mutual domicile or exaltation without a joining",
        ],
        "sources": (cited("Abū Maʿshar, Great Introduction, VII.5.30-31, trans. Yamamoto and Burnett 2019, p.785", None,
                          TRANSLATION_READ, "read at the printed page of the English translation"),),
    },
    "al_biruni_tafhim_507_v1": {
        "rule": "lower_planet_in_a_dignity_of_a_higher_planet",
        "locked_triplicity_table": None,
        # Every triplicity lord counts, by day and by night, whatever triplicity table was chosen.
        "fixed_triplicity_table": DOROTHEAN_TABLE,
        "triplicity_basis": "sect_free_every_triplicity_lord_counts",
        # Section 507 says superior and inferior without listing them; §489 lists the planets in that order
        # with the same words and §508 refers back to §§489-506, as do §§392 and 449: read across sections.
        "order_basis": "septenary_saturn_to_moon_read_across_sections_489_392_449",
        "order": CHALDEAN_ORDER,
        "sources": (cited("al-Bīrūnī, Tafhīm, §§392, 449, 489, 507, trans. Wright 1934", None, TRANSLATION_READ,
                          "§507 at the printed page of Wright's translation; §§392, 449 and 489 in OCR text"),),
    },
    "al_qabisi_introduction_iii_17_19_v1": {
        "rule": "any_dignity_domicile_exaltation_triplicity_bound_or_face_with_application",
        "locked_triplicity_table": None,
        # Every triplicity lord counts, by day and by night, whatever triplicity table was chosen.
        "fixed_triplicity_table": DOROTHEAN_TABLE,
        "triplicity_basis": "sect_free_every_triplicity_lord_counts",
        "single_minor_dignity": "counts_no_pairing_of_minor_dignities",
        "not_modelled": [
            "which_planet_of_the_pair_is_the_applying_one_the_pair_is_read_as_applying_as_in_the_other_conditions",
        ],
        "sources": (cited("al-Qabīṣī, Introduction to Astrology, III[17]-[19], trans. Burnett, Yamamoto and Yano 2004, p.99",
                          None, TRANSLATION_READ, "read at the printed page of the English translation"),),
    },
}


def _any3(values: list) -> bool | None:
    """True if any is true, False only when all are known and false, else None."""
    if any(value is True for value in values):
        return True
    return None if any(value is None for value in values) else False


def _and3(left, right):
    if left is False or right is False:
        return False
    return None if left is None or right is None else True


def _shown(value: bool | None) -> bool | str:
    return NOT_EVALUABLE if value is None else value


def _locked_triplicity(table: str, lord: str, place: dict, sect_is_day: bool | None) -> bool | None:
    element = ELEMENTS[SIGNS.index(_base_object(place)["sign"]) % 4]
    if table == DOROTHEAN_TABLE:
        # Bonatti counts Jupiter and Saturn both as lords of Aries: all three rulers, by day or night.
        return lord in DOROTHEAN[element]
    if sect_is_day is None:
        return None
    return lord in LILLY_COMPACT[element]["day" if sect_is_day else "night"]


def _table_held(items: list[dict]) -> bool | None:
    """One table was chosen: its answer. None chosen, or several: the condition cannot name one."""
    return items[0]["held"] if len(items) == 1 else None


def _minors(lord: str, place: dict, holds: dict, table: str | None, sect_is_day: bool | None) -> list:
    """The three minor dignities; ``table`` names the triplicity table the condition itself uses, if it names one."""
    triplicity = _locked_triplicity(table, lord, place, sect_is_day) if table else _table_held(holds["triplicity"])
    return [triplicity, _table_held(holds["bounds"]), _table_held(holds["face"])]


def _lilly_minors(lord: str, place: dict, sect_is_day: bool | None) -> list:
    """Lilly's triplicity, bounds and faces, whatever tables were chosen."""
    return [
        _locked_triplicity(LILLY_TABLE, lord, place, sect_is_day),
        _bounds_fact(lord, place, LILLY_BOUNDS_PROFILE, sect_is_day)["held"],
        _face_fact(lord, place, LILLY_FACE_PROFILE)["held"],
    ]


def _at_least_two(values: list) -> bool | None:
    known = sum(value is True for value in values)
    if known >= 2:
        return True
    return None if known + sum(value is None for value in values) >= 2 else False


def _condition(
    key: str, row: dict, placed: dict, lord: dict, tables: dict, sect_is_day: bool | None, ascendant_lord: str | None,
    houses_computed: bool = True,
) -> dict:
    spec = CONDITIONS[key]
    locked = spec["locked_triplicity_table"]
    table = locked or spec.get("fixed_triplicity_table")
    if locked and tables["triplicity"] and tables["triplicity"] != [locked]:
        return {"meets_by_sign": NOT_EVALUABLE, "meets_by_degree": NOT_EVALUABLE,
                "failed_conditions": ["another_triplicity_table_chosen"]}
    holds, back = row["lord_holds"], row["reciprocal"]
    major = holds["domicile"] or holds["exaltation"]
    by_sign_contact = row["contact"]["whole_sign"]["in_aspect"]
    by_degree_contact = row["contact"]["degree_contact"]
    contact_needed = True
    failed = []
    if key == "masha_allah_on_reception_ch1_v1":
        dignity: bool | None = major
    elif key in ("sahl_introductorium_f113_v1", "bonatti_tr3_pt2_cap13_v1", "abu_mashar_great_introduction_vii_5_30a_v1"):
        dignity = True if major else _at_least_two(_minors(row["lord"], placed, holds, table, sect_is_day))
        if key == "sahl_introductorium_f113_v1" and row["lord_fall_here"] and dignity is not False:
            # f.113rb 28-30 receives the Moon in Virgo in Venus's term; f.113va 5-12 refuses the Moon in Virgo joined
            # to Venus. The passage says both, so we do not pick. The refusal names the Moon or the ascendant's lord.
            if row["placed"] == "moon" or (ascendant_lord is not None and row["placed"] == ascendant_lord):
                dignity = None
                failed.append("source_says_both_two_minor_dignities_and_lord_in_fall")
            elif ascendant_lord is None:
                # Whether the placed planet is the ascendant's lord is unknown; without houses that is all we can say.
                dignity = None
                failed.append("source_says_both_two_minor_dignities_and_lord_in_fall" if houses_computed
                              else "ascendant_lord_unknown_houses_not_computed")
    elif key == "lilly_1647_p112_mutual_v1":
        forward = _any3([major, *_lilly_minors(row["lord"], placed, sect_is_day)])
        reverse = _any3([back["domicile"] or back["exaltation"], *_lilly_minors(row["placed"], lord, sect_is_day)])
        dignity = _and3(forward, reverse)
        contact_needed = False
    else:
        dignity = _any3([major, *_minors(row["lord"], placed, holds, table, sect_is_day)])
        if key == "al_biruni_tafhim_507_v1" and CHALDEAN_ORDER.index(row["placed"]) < CHALDEAN_ORDER.index(row["lord"]):
            dignity = False
            failed.append("placed_is_not_below_lord")
    if dignity is False and not failed:
        failed.append("dignity")
    if contact_needed and not by_sign_contact:
        failed.append("no_whole_sign_joining")
    return {
        "meets_by_sign": _shown(_and3(dignity, by_sign_contact if contact_needed else True)),
        "meets_by_degree": _shown(_and3(dignity, by_degree_contact if contact_needed else True)),
        "failed_conditions": failed,
    }


def compute_reception(
    bodies: list[dict], tables: dict, sect_is_day: bool | None, aspects: dict | None, trace: Trace,
    ascendant_lord: str | None = None, houses_computed: bool = True,
) -> dict:
    """``tables``: the chosen profile ids, a list each, under bounds, face and triplicity.

    ``houses_computed`` False says an unknown ``ascendant_lord`` is unknown because no houses were computed.
    """

    pairs = _pair_index(aspects)
    by_key = {body["key"]: body for body in bodies}
    rows = []
    for placed in bodies:
        sign = _base_object(placed)["sign"]
        for lord_key in CHALDEAN_ORDER:
            if lord_key == placed["key"]:
                continue
            lord = by_key[lord_key]
            rows.append({
                "placed": placed["key"],
                "lord": lord_key,
                "placed_sign": sign,
                "lord_holds": _lord_holds(lord_key, placed, tables, sect_is_day),
                "reciprocal": _lord_holds(placed["key"], lord, tables, sect_is_day),
                "lord_fall_here": sign == FALL_SIGNS[lord_key],
                "lord_detriment_here": sign in DETRIMENT_SIGNS[lord_key],
                "contact": _contact(placed, lord, pairs),
            })
    for row in rows:
        row["conditions"] = {
            key: _condition(key, row, by_key[row["placed"]], by_key[row["lord"]], tables, sect_is_day, ascendant_lord,
                            houses_computed)
            for key in CONDITIONS
        }
    trace.add("接納", note="事實層查尊貴表與相位結果；具名條件各依其出處並列，不代選。", result={"有序對": len(rows)})
    return {
        **method_head("reception_facts_ordered_pairs_v1", "reception", source_ref="reception"),
        **computed_receipt(PRODUCT_FORMULA_SOURCE),
        "participant_scope": "classical_seven_planets_only",
        "sect_is_day": sect_is_day,
        "conditions": CONDITIONS,
        "rows": rows,
        "interpretation": None,
        "score": None,
    }


METHOD_SOURCE_ENTRIES: dict[str, dict] = {
    "reception": {
        "applies_to": "derived_methods.reception",
        "definition": (
            "The fact layer has one row per ordered pair of classical planets (placed, lord): what the lord "
            "holds at the placed planet's position, what the placed planet holds at the lord's, and the "
            "whole-sign and degree contact between them. The named conditions beside it each follow one "
            "author; none is chosen for the reader, and no score, ranking or verdict is written."
        ),
        "triplicity_and_sect": (
            "Sahl, Bonatti, Abū Maʿshar, al-Qabīṣī and al-Bīrūnī count every triplicity lord, by day and by "
            "night, whatever triplicity table was chosen; Sahl and Bonatti are not evaluated when another "
            "table is chosen. Lilly's condition uses his own triplicity table by sect (not evaluated when another "
            "triplicity table is chosen), and his own bounds and faces as his peregrine test does, whatever "
            "bounds and face tables were chosen. Bounds and faces "
            "in the other conditions follow the one table chosen; several or none leave them unknown."
        ),
        "conditions": {
            key: {
                "rule": spec["rule"],
                **({"not_modelled": spec["not_modelled"]} if "not_modelled" in spec else {}),
                "sources": spec["sources"],
            }
            for key, spec in CONDITIONS.items()
        },
    },
}
