"""One area's profile: scores, strengths, weaknesses, key facts and caveats."""

from typing import get_args

import polars as pl

from lix_api.models import (
    AreaProfile,
    AskedPlace,
    CentrePart,
    IndicatorValue,
    Place,
    Point,
    ResolvedFrom,
    StrongAndWeak,
    ThemeScore,
)
from lix_api.services.names import base_locale, english_if_different, localised, ruc_label
from lix_api.services.scoring import (
    Base,
    Standing,
    ThemeWeights,
    area_score,
    better_than,
    figure,
    percentile,
    resolve_weights,
    switched_off,
    weighted_mean,
)
from lix_api.services.search import (
    _by_code,
    council_of_city,
    distinct_name,
    landmark,
    named_area,
    place_of_id,
    resolve_area,
)
from lix_api.services.text import fold
from lix_api.services.whole import Card, card_of
from lix_api.store import Store
from lix_core.scoring import band_of


def _covered(store: Store, values: list[IndicatorValue]) -> set[str]:
    """Indicators absent here but stood in for: a substitute with a value covers the
    indicators it replaces, and a replaced indicator with a value covers its substitute
    (the SIMD crime rate for the police.uk crimes in Scotland, and the reverse elsewhere)."""
    present = {v.id for v in values if v.quality != "not_available"}
    covered: set[str] = set()
    for spec in store.scored:
        for target in spec.substitute_for:
            if spec.id in present:
                covered.add(target)
            if target in present:
                covered.add(spec.id)
    return covered


def stand_in(store: Store, row: dict, indicator_id: str) -> str | None:
    """The indicator to show for ``indicator_id`` in this area: itself where its nation
    has it, else a scored substitute (either way round) the nation has, else None."""

    def available(i: str) -> bool:
        return row.get(f"q__{i}") != "not_available"

    if available(indicator_id):
        return indicator_id
    spec = store.indicators[indicator_id]
    for other in store.scored:
        pair = indicator_id in other.substitute_for or other.id in spec.substitute_for
        if pair and other.id != indicator_id and available(other.id):
            return other.id
    return None


def fact(store: Store, row: dict, indicator_id: str, caveats: bool = False) -> IndicatorValue:
    """``indicator_id``'s value here, or its substitute's marked as standing in."""
    shown = stand_in(store, row, indicator_id) or indicator_id
    value = indicator_value(store, row, shown, caveats=caveats)
    if shown != indicator_id:
        value.stands_in_for = indicator_id
    return value


def with_substitutes(store: Store, row: dict, values: list[IndicatorValue]) -> list[IndicatorValue]:
    """A list of an area's indicator values with the substitutes resolved: a value the
    nation lacks is dropped when its substitute (either way round) is in the list, and
    a substitute says what it stands in for."""
    covered = _covered(store, values)
    out = []
    for v in values:
        if v.quality == "not_available" and v.id in covered:
            continue
        if v.quality != "not_available":
            replaced = [
                t for t in store.indicators[v.id].substitute_for
                if row.get(f"q__{t}") == "not_available"
            ]  # fmt: skip
            if replaced:
                v = v.model_copy(update={"stands_in_for": replaced[0]})
        out.append(v)
    return out


# The card's facts; v0.7.0 adds the four context measures its issues asked to see there
# (the classes read as words: "Excellent (3.8)"); v0.7.3 adds rent, crowding, students
# and the residents' ages, which a profile and a comparison did not carry at first: asked
# about rents in a named place, or children in Craigavon, the assistant said the index has
# no figure (23 of 62 runs, and 6 of 6, in the release's test pass)
KEY_FACTS = ["house_price", "private_rent", "council_tax", "crime_violence", "no2",
             "noise_exposure", "flood_risk", "tree_canopy", "sunshine", "gp_distance",
             "station_distance", "everyday_services", "gigabit_broadband", "well_run_pubs",
             "households_with_children", "under_16", "students_share", "aged_20_34",
             "aged_65_plus", "overcrowded_households", "hilliness", "protected_nature",
             "bathing_water_class", "river_status"]  # fmt: skip

# A fact with nothing to say for many areas, and what the card shows instead: two thirds
# of areas have no bathing water within 10 km, so the class would read "no data" there;
# Ireland's census counts rooms, not an occupancy rating
KEY_FACT_FALLBACK = {
    "bathing_water_class": "bathing_water_distance",
    "overcrowded_households": "persons_per_room",
}
# Facts left off the card where the nation publishes nothing for them, rather than shown
# as a row of "not available" in three nations of five. Northern Ireland and Ireland count
# no households with children: the share of residents under 16, above, answers there
OPTIONAL_FACTS = frozenset(
    {"private_rent", "households_with_children", "students_share", "overcrowded_households"}
)


def key_facts(store: Store, row: dict) -> list[IndicatorValue]:
    out = []
    for i in KEY_FACTS:
        if i not in store.indicators:
            continue
        value = fact(store, row, i, caveats=True)
        other = KEY_FACT_FALLBACK.get(i)
        if value.value is None and other in store.indicators:
            value = fact(store, row, other, caveats=True)
        if i in OPTIONAL_FACTS and value.quality == "not_available":
            continue
        out.append(value)
    return out


# The flags an area can carry, worded in agent.messages (four languages)
FLAG_CODES = ("imputed", "low_n", "broadcast_lad", "not_available", "theme_gap", "theme_off")


def flag_texts(
    store: Store, codes: set[str], nation: str, locale: str | None, off: list[str] | None = None
) -> list[str]:
    """The flags' texts in the interface language. Two name themes: those the nation lacks,
    and those the weights switch off (``off``)."""
    from lix_api.agent.messages import message

    lang = base_locale(locale)
    labels = ((store.manifest.get("i18n") or {}).get(lang) or {}).get("themes") or {}

    def named(themes: list[str]) -> str:
        return ", ".join(
            (labels.get(t) or {}).get("label") or store.themes[t].label
            for t in themes
            if t in store.themes
        )

    gaps = named(store.theme_gaps.get(nation, [])) or "a theme"
    out = []
    for code in FLAG_CODES:
        if code not in codes:
            continue
        themes = named(off or []) if code == "theme_off" else gaps
        out.append(message(f"flag_{code}", lang, themes=themes))
    return out


def nation_name_in(store: Store, nation: str, locale: str | None) -> str:
    """The nation's name in the interface language where the pack carries it."""
    lang = base_locale(locale)
    names = (store.geography["nations"].get(nation) or {}).get("names") or {}
    return names.get(lang) or store.nation_names.get(nation, nation)


def told_apart(store: Store, places: list[Place]) -> list[Place]:
    """Search results, with what each area lies around where its council has two of the name:
    Waterford has two neighbourhoods called Kilmeadan, and the search box had only their codes to
    choose by (#375). A reader who names such a neighbourhood to the assistant is asked with the
    same words (``refuse_shared``)."""

    def around(p: Place) -> str | None:
        if p.kind not in ("lsoa", "msoa") or not (found := _by_code(store, p.code or "")):
            return None
        row = store.features.row(found[1], named=True)
        name = row["lsoa21nm" if p.kind == "lsoa" else "msoa_name"]
        shared = (p.kind, fold(name), row["lad_nm"]) in store.repeated_areas
        return landmark(store, p.kind, row) if shared else None

    # Copies: the results are the search's own, kept for the next one who asks
    return [p.model_copy(update={"around": place}) if (place := around(p)) else p for p in places]


# The least share of a larger area's residents that a measure has to be missing for to be named.
# With the few of a city's small areas that have no GP rating, its health is scored as it was
MIN_LEFT_OUT = 0.1


def _shares_without(store: Store, multipliers: dict[str, float]) -> dict[str, pl.Expr]:
    """For each scored measure with a weight: the share of the residents of some small areas
    whose nation has the measure and who have no figure for it."""
    found = {}
    people = pl.col("population")
    for spec in store.scored:
        if spec.weight * multipliers.get(spec.id, 1.0) <= 0:
            continue
        without = pl.col(f"n__{spec.id}").is_null() & pl.col("nation").is_in(
            store.applicable[spec.id]
        )
        found[spec.id] = people.filter(without).sum() / people.sum()
    return found


def _by_theme(store: Store, shares: dict[str, float]) -> dict[str, dict[str, float]]:
    out: dict[str, dict[str, float]] = {}
    for spec in store.scored:
        if (share := shares.get(spec.id) or 0) >= MIN_LEFT_OUT:
            out.setdefault(spec.theme, {})[spec.id] = round(share, 2)
    return out


def left_out(
    store: Store, rows: pl.DataFrame, multipliers: dict[str, float]
) -> dict[str, dict[str, float]]:
    """Theme → the scored measures that its score is without in an area, given as the ``rows``
    of its small areas, each with the share of the residents it is missing for.

    A theme's score is the mean of the measures there are. OpenStreetMap has no GP practice in
    Portlaoise, and its health was 100 with nothing beside it to say what of (#524). Only a
    measure that the area's nation has is left out in this sense: what a whole nation lacks is
    in none of its scores, and the flags say it (``not_available``, ``theme_gap``)."""
    return _by_theme(store, rows.select(**_shares_without(store, multipliers)).row(0, named=True))


def told_as_left_out(row: dict, gone: dict[str, float] | None) -> dict:
    """What a card says of a theme's ``left_out``: the measures that the area has no figure for,
    and those that some of a neighbourhood's small areas have none for."""
    gone = gone or {}
    none = [i for i in gone if row.get(f"n__{i}") is None]
    return {
        "left_out": none,
        "left_out_in_part": {i: share for i, share in gone.items() if i not in none},
    }


def left_out_of_each(
    store: Store, column: str, codes: list[str], multipliers: dict[str, float]
) -> dict[str, dict[str, dict[str, float]]]:
    """`left_out` of each of many areas, by its code in ``column``, in one pass over the small
    areas: a list has up to a hundred."""
    rows = store.features.filter(pl.col(column).is_in(codes))
    shares = rows.group_by(column).agg(**_shares_without(store, multipliers))
    return {row[column]: _by_theme(store, row) for row in shares.iter_rows(named=True)}


def _round(v: float | None, digits: int = 1) -> float | None:
    return None if v is None else round(v, digits)


_pct = percentile


def indicator_value(
    store: Store, row: dict, indicator_id: str, caveats: bool = False
) -> IndicatorValue:
    """``caveats``: carry the catalogue's caveat beside the figure. A caveat used to be
    reachable only through ``list_indicators(detail=True)``, which a model asked about
    one place never called (0 of 132 turns in the v0.7.3 test pass), so rent to income
    was given as what renters pay and Ireland's students were set against Britain's."""
    spec = store.indicators[indicator_id]
    return IndicatorValue(
        id=spec.id, label=spec.label, theme=spec.theme, unit=spec.unit,
        value=figure(row.get(f"raw__{spec.id}")), score=_round(row.get(f"n__{spec.id}")),
        quality=str(row.get(f"q__{spec.id}") or "ok"), role=spec.role, benchmark=spec.benchmark,
        unit_code=spec.unit_code, caveats=spec.caveats if caveats else None,
    )  # fmt: skip


Ranks = dict[Base, dict[str, Standing]]


def ranks_of(store: Store, card: Card) -> Ranks:
    """``better_than`` for each base that the page can be set to: of the area's scores as they are
    ranked (``Store.ranked``), for its own figure has more digits than those."""
    row = card.ranked.row(card.at, named=True)
    return {base: better_than(store, row, base, card.ranked) for base in get_args(Base)}


def compared(ranks: Ranks, values: list[IndicatorValue]) -> list[IndicatorValue]:
    """The values, each with how the area compares in it (``better_than``): the score alone
    says nothing of whether it is a good one."""
    for v in values:
        if v.id in ranks["uk"]:
            uk, nation, alike = (ranks[b][v.id].told() for b in ("uk", "nation", "urban_rural"))
            v.percentile, v.better_than, v.level_with = uk
            v.percentile_nation, v.better_than_nation, v.level_with_nation = nation
            v.percentile_urban_rural, v.better_than_urban_rural, v.level_with_urban_rural = alike
    return values


# "Better than 50%" is the middle: no strength of an area, and no weak spot
MIDDLE = 50
MOST_NAMED = 3


def strong_and_weak(
    ranks: dict[str, Standing], values: list[IndicatorValue]
) -> tuple[list[IndicatorValue], list[IndicatorValue]]:
    """What an area does best and worst in among other areas, the furthest from the middle
    first: up to three above it and up to three below. By the scores, rail service was a weaker
    spot of 91 areas of 120 in Leeds, also where it beat most of the country (#566). A strength
    has most of them behind it and a weak spot most of them ahead, and its equals are neither:
    the air of two neighbourhoods in three was a strength of each (#680). ``ranks``: for one
    base."""
    known = sorted(
        (v for v in values if v.id in ranks), key=lambda v: (ranks[v.id].percentile, v.score)
    )
    strong = [v for v in reversed(known) if _pct(ranks[v.id].behind) > MIDDLE]
    weak = [v for v in known if _pct(ranks[v.id].behind + ranks[v.id].level) < MIDDLE]
    return strong[:MOST_NAMED], weak[:MOST_NAMED]


def box_of(store: Store, codes: list[str]) -> tuple[float, float, float, float] | None:
    """West, south, east and north of the areas, of any level, taken together."""
    inside = [pl.col(column).is_in(codes) for column in ("lsoa21cd", "msoa21cd", "lad_cd")]
    of = store.features.filter(pl.any_horizontal(inside))
    if of.is_empty():
        return None
    return (of["bbox_w"].min(), of["bbox_s"].min(), of["bbox_e"].max(), of["bbox_n"].max())


def _small_area_name(store: Store, code: str, card: Card, locale: str | None) -> str | None:
    """The name of the small area ``code`` that a card is of, or has in the middle."""
    row = card.parts.row(by_predicate=pl.col("lsoa21cd") == code, named=True)
    name = localised(row, "lsoa21nm", locale)
    return distinct_name(store, "lsoa", name, row.get("lad_nm"), code, row.get("lsoa21nm"))


def centre_part(
    store: Store, code: str, card: Card, named: Place | None, locale: str | None = None
) -> CentrePart | None:
    """The small area ``code`` in the middle of a neighbourhood's card, with its scores, and the
    place ``named`` whose centre it has. None for the card of a small area, and for that of a
    neighbourhood that is one small area: "look closer" led to the same ground, with a percentile
    among other areas (#256)."""
    if card.level != "msoa" or card.parts.height < 2:
        return None
    scores = card.part_scores.row(by_predicate=pl.col("lsoa21cd") == code, named=True)
    # (the centre of a place can lie beside the neighbourhood that is called by its name)
    has_its_centre = named and named.kind == "place" and named.code and named.lsoa21cd == code
    return CentrePart(
        place=AskedPlace(id=named.code, name=named.name) if has_its_centre else None,
        code=code,
        name=_small_area_name(store, code, card, locale),
        overall=area_score(store, code, scores.get("overall")),
        themes={t: area_score(store, code, scores.get(f"theme__{t}")) for t in store.themes},
    )


def _called(row: dict, column: str, name: str) -> bool:
    """Whether an area has ``name`` in one of its languages."""
    forms = [row.get(column), *(row.get(f"{column}_{lang}") for lang in ("cy", "gd", "ga"))]
    return fold(name) in {fold(n) for n in forms if n}


def resolved_from(
    store: Store, named: Place | None, code: str, card: Card, locale: str | None = None
) -> ResolvedFrom | None:
    """What the reference ``named``, where a card is not simply of that. Of a neighbourhood's
    card, the town or the village that has another name: Newport's was all about Fishguard
    (#353). Of a small area's, the larger area with its own overall under the same weighting. A
    postcode district has no score of its own, and its name alone is given. So it is of a town in
    Northern Ireland, where a small area is its own neighbourhood: Holywood has several, and the
    card of one did not say that it is one (#294). A village there is often smaller than its
    area, and nothing is said of it. None when the reference named the area of the card."""
    if named and named.kind in ("postcode_district", "postcode_sector"):
        return ResolvedFrom(kind=named.kind, code=named.code, name=named.name)
    if card.level == "msoa":
        # A place can lie beside the neighbourhood of its name: in Welsh and Irish the two names
        # can differ, and "the centre of Blackwood is in this neighbourhood" was untrue (#565)
        inside = named.lsoa21cd in set(card.parts["lsoa21cd"])
        if named.kind != "place" or not inside:
            return None
        # York is a council to the chat, and the search box opens the neighbourhood at its centre:
        # the card of that has York's own scores beside it as well (#653)
        if not (council := council_of_city(store, place_of_id(store, named.code))):
            if _called(card.row, "msoa_name", named.name):
                return None
            return ResolvedFrom(kind="place", code=card.code, name=named.name)
    else:
        area = named_area(store, named) if named else None
        if area == ("msoa", code) and named.place_type in ("City", "Town"):
            return ResolvedFrom(kind="place", code=code, name=named.name)
        if area is None or area[0] != "lad":
            return None
        council = area[1]
    inside = store.features["lad_cd"] == council
    members, scores = store.features.filter(inside), card.small.filter(inside)
    # "One small area of X" is said only of a small area that is in X; and the City of London is one
    # neighbourhood, which has nothing larger to be set beside
    if code not in set(members["lsoa21cd"]):
        return None
    if card.level == "msoa" and members.height == card.parts.height:
        return None

    def whole(column: str) -> float | None:
        return area_score(store, council, weighted_mean(scores[column], members["population"]))

    return ResolvedFrom(
        kind="lad",
        code=council,
        # The council's own name, whatever it was asked by
        name=localised(members.row(0, named=True), "lad_nm", locale) or named.name,
        overall=whole("overall"),
        # York's centre has 1 for safety and York 56: with the small area's alone, 11 of 12
        # answers about a city's safety were of its centre (#256)
        themes={t: whole(f"theme__{t}") for t in store.themes},
        median_price=figure(weighted_mean(members["raw__house_price"], members["population"])),
    )


def area_profile(
    store: Store,
    ref: str,
    preset: str | None = None,
    theme_weights: ThemeWeights | None = None,
    locale: str | None = None,
    indicator_weights: dict[str, float] | None = None,
    place: str | None = None,
) -> AreaProfile:
    """What an area is like: a whole neighbourhood where the reference names one or a place in
    it, and else one small area (``whole.card_of``). ``place``: see ``resolve_area``."""
    code, named = resolve_area(store, ref, place, locale)
    name, themes, multipliers = resolve_weights(store, preset, theme_weights, indicator_weights)
    card = card_of(store, code, named, themes, multipliers)
    row, scores, every = card.row, card.scores, card.every
    local = every.filter(card.areas["lad_cd"] == row["lad_cd"])
    nation = every.filter(card.areas["nation"] == row["nation"])

    gaps = left_out(store, card.parts, multipliers)

    def median(df: pl.DataFrame, col: str) -> float | None:
        return _round(df[col].median()) if col in df.columns else None

    theme_scores = [
        ThemeScore(
            theme=t,
            label=spec.label,
            score=area_score(store, card.code, scores.get(f"theme__{t}")),
            percentile=_pct(scores.get(f"theme_pct__{t}")),
            percentile_nation=_pct(scores.get(f"theme_pct_nation__{t}")),
            percentile_urban_rural=_pct(scores.get(f"theme_pct_ruc_class__{t}")),
            percentile_all=_pct(scores.get(f"theme_pct_all__{t}", scores.get(f"theme_pct__{t}"))),
            **told_as_left_out(row, gaps.get(t) if scores.get(f"theme__{t}") is not None else None),
            country_median=median(every, f"theme__{t}"),
            nation_median=median(nation, f"theme__{t}"),
            local_median=median(local, f"theme__{t}"),
        )  # fmt: skip
        for t, spec in store.themes.items()
    ]
    ranks = ranks_of(store, card)
    scored = compared(ranks, [indicator_value(store, row, i.id) for i in store.scored])
    strengths, weaknesses = strong_and_weak(ranks["uk"], scored)
    within = {}
    for base in ("nation", "urban_rural"):
        strong, weak = strong_and_weak(ranks[base], scored)
        within[base] = StrongAndWeak(strengths=strong, weaknesses=weak)
    unavailable = [
        v for v in scored if v.quality == "not_available" and v.id not in _covered(store, scored)
    ]
    off = switched_off(store, multipliers, [row["nation"]])
    # Each caveat is tied to the indicator it is about: council tax is council-wide
    # everywhere by nature and needs no caveat, Welsh school quality does
    flag_codes = sorted(
        (
            {"imputed"}
            if any(v.quality == "imputed" and v.id.startswith("crime_") for v in scored)
            else set()
        )
        | ({"low_n"} if row.get("q__house_price") == "low_n" else set())
        | (
            {"broadcast_lad"}
            if row.get("q__secondary_school_quality") == "broadcast_lad"
            else set()
        )
        | ({"not_available"} if unavailable else set())
        | (
            {"theme_gap"}
            if any(
                scores.get(f"theme__{t}") is None for t in store.theme_gaps.get(row["nation"], [])
            )
            else set()
        )
        | ({"theme_off"} if off else set())
    )
    flags = flag_texts(store, flag_codes, row["nation"], locale, off)
    pct = scores.get("overall_pct")
    lo, hi = (None, None) if theme_weights or indicator_weights else card.range_by(name, themes)
    return AreaProfile(
        level=card.level,
        code=card.code,
        centre_part=centre_part(store, code, card, named, locale),
        lsoa21cd=code,
        resolved_from=resolved_from(store, named, code, card, locale),
        lsoa_name=_small_area_name(store, code, card, locale),
        # A nation whose small areas are their own mid tier (Northern Ireland) has no
        # separate neighbourhood to name
        neighbourhood=distinct_name(
            store,
            "msoa",
            localised(row, "msoa_name", locale),
            row.get("lad_nm"),
            row["msoa21cd"],
            row.get("msoa_name"),
        )
        if row["msoa21cd"] != code
        else None,  # fmt: skip
        neighbourhood_en=english_if_different(row, "msoa_name", locale)
        if row["msoa21cd"] != code
        else None,
        msoa21cd=row["msoa21cd"],
        neighbourhood_parts=(store.features["msoa21cd"] == row["msoa21cd"]).sum(),
        local_authority=localised(row, "lad_nm", locale),
        local_authority_en=english_if_different(row, "lad_nm", locale),
        region=row["rgn_nm"],
        nation=row["nation"],
        nation_name=nation_name_in(store, row["nation"], locale),
        urban_rural=row["ruc21nm"],
        urban_rural_label=ruc_label(store, row, locale),
        population=row["population"],
        overall=area_score(store, card.code, scores.get("overall")),
        overall_percentile=_pct(pct),
        overall_percentile_nation=_pct(scores.get("overall_pct_nation")),
        overall_percentile_urban_rural=_pct(scores.get("overall_pct_ruc_class")),
        overall_percentile_all=_pct(scores.get("overall_pct_all", pct)),
        percentile_within=None if pct is None else scores.get("headline_within") or "all",
        band=band_of(pct),
        overall_percentile_range=None if lo is None or hi is None else [_pct(lo), _pct(hi)],
        coverage=_round(scores.get("coverage"), 2),
        preset=name,
        themes=theme_scores,
        strengths=strengths,
        weaknesses=weaknesses,
        compared_within=within,
        key_facts=compared(ranks, key_facts(store, row)),
        flags=flags,
        flag_codes=flag_codes,
        centre=Point(lat=row["pwc_lat"], lon=row["pwc_lon"]),
        bbox=(row["bbox_w"], row["bbox_s"], row["bbox_e"], row["bbox_n"]),
    )


def lsoas_in(store: Store, level: str, code: str) -> pl.Series:
    column = {
        "msoa": "msoa21cd", "lad": "lad_cd", "region": "rgn_cd", "nation": "ctry_cd",
        "lsoa": "lsoa21cd",
    }[level]  # fmt: skip
    return store.features.filter(pl.col(column) == code)["lsoa21cd"]
