"""Rank areas for a weighting, within a place or radius, with optional filters."""

import math
from collections.abc import Sequence
from dataclasses import dataclass
from functools import lru_cache
from typing import Literal

import numpy as np
import polars as pl

from lix_api.models import (
    AreaFigure,
    Condition,
    CouncilPart,
    CoveredCouncil,
    Level,
    Point,
    RankedArea,
    RankResult,
)
from lix_api.services import compare, scopes
from lix_api.services import conditions as conds
from lix_api.services.areas import left_out_of_each
from lix_api.services.names import base_locale, main_nations
from lix_api.services.scoring import (
    ThemeWeights,
    area_score,
    excludes_note,
    figure,
    match_indicator,
    match_theme,
    overall_excludes,
    percentile,
    resolve_weights,
    scores_for,
    switched_off,
    switched_off_note,
    weighted_mean_of,
)
from lix_api.services.search import (
    bare_scope,
    council_of_city,
    county_scope,
    lookup_code,
    named_area,
    refuse_shared,
    search_place,
    unlabelled,
)
from lix_api.services.text import fold
from lix_api.store import Store, names_in
from lix_core.config import IndicatorSpec
from lix_core.uncertainty import top_share

DEFAULT_RADIUS_KM = 10.0
Direction = Literal["best", "worst"]
# Levels a ranking can be made at above the small areas: each is a population-weighted
# mean of its small areas (code column, name column). Regions and nations are too few
# and too varied to rank.
AGGREGATE_LEVELS: dict[str, tuple[str, str]] = {
    "msoa": ("msoa21cd", "msoa_name"),
    "lad": ("lad_cd", "lad_nm"),
}
RANK_LEVELS = ("lsoa", *AGGREGATE_LEVELS)
# A price cap's description for the API and MCP; the assistant's tool says the same. "In the
# local currency" had one cap of €300,000 applied as £255,000, as £300,000 and not at all (#409)
PRICE_CAP_DOC = (
    "Only areas whose typical house price is at most this, in pounds sterling (only the UK's "
    "nations have open prices). An amount in another currency is not converted: apply no cap "
    "and say why, or ask"
)
CONDITIONS_DOC = (
    "What every listed area has to meet, on any measure: a limit in the measure's own unit, or "
    "none for the measure's default (a station within 1,200 metres). The measure that the list is "
    "sorted by needs none: there the default holds only with the best first, and only where enough "
    "areas meet it to fill the list. A word is taken at the end "
    "it means: flat or hilly, quiet or noisy, urban or rural; a phrase is not read. One that "
    "cannot be applied is left out and named in `not_checked`"
)
ALSO_SHOW_DOC = "Further measures whose figure to give beside each area, named as in `conditions`"

WITHIN_DOC = (
    'A council, county, region, neighbourhood, place, nation or several of them. "The UK" is '
    'England, Scotland, Wales and Northern Ireland, and "Great Britain" the first three. '
    '"The island of Ireland" is Ireland and Northern Ireland. Without it, a list by a score that '
    "Ireland does not make from the same figures as every nation of the UK (the overall score, and "
    'a theme\'s as a rule) is of the UK, and `side` says why: ask for "Ireland" by itself. A '
    "list by one measure that is counted alike everywhere, such as the rain, has every nation"
)

# A list of the councils of two nations is no help to a reader
MAX_COVERED = 100


def _covered(
    store: Store, inside: pl.Expr, councils: frozenset[str], lang: str
) -> list[CoveredCouncil]:
    """Every council with a small area in the scope, by name. One the scope's edge divides
    carries the counties of its two parts, for the page to word in its own language."""
    county = pl.col("county") if "county" in store.features.columns else pl.lit(None)
    other = f"lad_nm_{lang}"
    name = pl.coalesce(other, "lad_nm") if other in store.features.columns else pl.col("lad_nm")
    rows = (
        store.features.filter(pl.col("lad_cd").is_in(list(councils)))
        .group_by("lad_cd")
        .agg(
            name.first().alias("name"),
            county.filter(inside).unique().sort().alias("inside"),
            county.filter(~inside).unique().sort().alias("outside"),
        )
        .sort("name")
    )
    return [
        CoveredCouncil(
            name=c["name"],
            part=CouncilPart(inside=c["inside"], outside=c["outside"]) if c["outside"] else None,
        )
        for c in rows.iter_rows(named=True)
    ]


def _whole(store: Store, area: scopes.Area, lang: str) -> tuple:
    """`_within`'s answer for every small area of one or several councils, counties or
    regions."""
    boxes = store.features.filter(area.inside)
    bbox = (
        boxes["bbox_w"].min(), boxes["bbox_s"].min(),
        boxes["bbox_e"].max(), boxes["bbox_n"].max(),
    )  # fmt: skip
    few = len(area.councils) <= MAX_COVERED
    covers = _covered(store, area.inside, area.councils, lang) if few else None
    return area.inside, area.label, bbox, area.label, None, covers, None, area.note


def _plainly(store: Store, within: str | None) -> str | None:
    """``within`` without the words that only say that all of a place is meant, wherever there is
    such a place: "the whole UK" was ten kilometres around a hamlet called Hole, and "all of
    Scotland" was not found (#639)."""
    if not within or not (name := scopes.all_of(store, within)):
        return within
    try:
        *_, note = _within(store, name, None)
    except (LookupError, ValueError):
        return within
    # A near spelling of what is left is a guess on top of a guess: "All Hallows" was Hallow
    return within if (note or "").startswith(scopes.GUESSED) else name


def _within(store: Store, within: str | None, radius_km: float | None, lang: str = "en"):
    """Filter expression and label for "within" (an area or a place + radius), with the nation of
    a place that a circle is drawn around, and a note where a part of the words has no answer; the
    label names an area in the locale asked for where the pack has that form."""
    if not within:
        return pl.lit(True), None, None, None, None, None, None, None
    asked, itself, area = within, scopes.printed(store, within), None
    if not itself:
        within = bare_scope(store, within)
        if area := scopes.country(store, asked, lang):
            pass
        elif wide := county_scope(store, within):
            # Every small area of the county (or counties) the words name, not the one
            # district that search puts first
            inside = pl.col(wide.column).is_in(list(wide.values))
            area = scopes.Area(wide.label, inside, wide.councils)
        else:
            area = scopes.without_a_border(store, within, lang)
        if not area:
            scopes.refuse_ni_county(store, asked, within)
            area = scopes.several(store, asked, within, lang)
    if area and radius_km is not None:
        # A circle needs a middle: "Kent" was measured from a hamlet in the New Forest
        towns = [p for p in search_place(store, within) if p.place_type in ("City", "Town")]
        if not any(fold(within) in (fold(p.name), fold(p.name_en or "")) for p in towns):
            raise ValueError(
                f"{area.label} is not one place to measure {radius_km:g} km from: leave the "
                "radius out to rank within all of it, or name a town or a postcode"
            )
    elif area:
        *whole, note = _whole(store, area, lang)
        if not note and len(area.councils) == 1:  # "Newport", one of four
            [code] = area.councils
            note = scopes.shared_name(store, within, lookup_code(store, code))
        return *whole, note
    if not itself and (city := scopes.postal_district(store, within)):
        *found, _ = _within(store, city, radius_km, lang)
        return *found, f"{asked} is not in the data: this is {found[1]}"
    own = itself or scopes.island(store, asked, within)
    places = [own] if own else search_place(store, within)
    if radius_km is None and fold(within) in store.region_councils:
        # A region's own name is the region, not the city that shares it: "London" is its
        # 33 boroughs, not ten kilometres around Charing Cross
        places = [p for p in places if p.kind == "region"] or places
    place = places[0] if places else None
    left: list[str] = []
    if not itself:
        if place:
            refuse_shared(store, asked, place)
        scopes.refuse_part(store, asked, within, place)
        left = scopes.unread(store, within, place) if place else []
        if not place or not scopes.only_about_it(left):
            if meant := scopes.meant_by(store, within, places):
                place, left = meant[0], scopes.unread(store, within, meant[0])
        if not place or not scopes.only_about_it(left):
            raise scopes.not_understood(store, asked, left, place)
    if place.kind == "msoa":
        # "Crookes, Sheffield" is how a list prints the neighbourhood; to rank within, it is
        # the suburb and what is around it, where the search has the suburb first without the
        # label. "Strensall" it has as the neighbourhood, and that is ranked by itself
        suburb = (unlabelled(store, within, limit=1) or [place])[0]
        if (suburb.kind, fold(suburb.name)) == ("place", fold(place.name)):
            place = suburb
    if radius_km is None and (council := council_of_city(store, place)):
        # Ten kilometres around Edinburgh took in East Lothian and Midlothian
        place = lookup_code(store, council)
    if place.kind in ("lad", "region", "nation", "msoa") and radius_km is None:
        column = {"lad": "lad_cd", "region": "rgn_cd", "nation": "ctry_cd", "msoa": "msoa21cd"}[
            place.kind
        ]
        label = place.name
        if lang != "en":
            # The features carry each council's and neighbourhood's other-language name
            name_col = {"lad": "lad_nm", "msoa": "msoa_name"}.get(place.kind)
            if name_col and f"{name_col}_{lang}" in store.features.columns:
                row = store.features.filter(pl.col(column) == place.code)
                if row.height and row[f"{name_col}_{lang}"][0]:
                    label = row[f"{name_col}_{lang}"][0]
            elif f"name_{lang}" in store.areas.columns:
                row = store.areas.filter(pl.col("code") == place.code)
                if row.height and row[f"name_{lang}"][0]:
                    label = row[f"name_{lang}"][0]
        note = None if itself else scopes.note(store, asked, within, left, place, label)
        note = note or scopes.shared_name(store, within, place)
        return pl.col(column) == place.code, label, place.bbox, label, None, None, None, note
    centre = place.centre
    km = radius_km or DEFAULT_RADIUS_KM
    dlat = km / 111.0
    dlon = km / (111.0 * math.cos(math.radians(centre.lat)))
    dist_km = (
        ((pl.col("pwc_lat") - centre.lat) * 111.0) ** 2
        + ((pl.col("pwc_lon") - centre.lon) * 111.0 * math.cos(math.radians(centre.lat))) ** 2
    ).sqrt()
    bbox = (centre.lon - dlon, centre.lat - dlat, centre.lon + dlon, centre.lat + dlat)
    label = f"within {km:g} km of {place.name}"
    note = None if itself else scopes.note(store, asked, within, left, place, label)
    note = note or scopes.shared_name(store, within, place)
    nation = (place.lsoa21cd or place.code or "")[:1] or None
    return dist_km <= km, label, bbox, place.name, km, None, nation, note


@lru_cache(maxsize=256)
def the_place_itself(
    store: Store, name: str, lon: float, lat: float, measures: tuple[str, ...], preset: str | None
) -> RankedArea | None:
    """The neighbourhood that a circle was drawn around, with its own figures for ``measures``:
    "drier than here" was answered without what it is here. ``name`` and the point are the
    place's, as the ranking has them. None for a town or a city of several neighbourhoods, and
    for one that no neighbourhood is called after: no single one is the place."""
    for place in search_place(store, name, limit=20):
        centre = place.centre
        if not centre or math.hypot(centre.lon - lon, centre.lat - lat) > 1e-6:
            continue
        level, code = named_area(store, place) or ("msoa", None)
        if level != "msoa" or code in store.town_parts:
            return None
        if not code and place.lsoa21cd in store.lsoa_index:  # a postcode
            code = store.features["msoa21cd"][store.lsoa_index[place.lsoa21cd]]
        [area] = rank_areas(
            store, within=code, level="msoa", preset=preset, limit=1, also_show=measures
        ).results
        town = place.place_type in ("City", "Town")
        return None if town and fold(name) not in names_in(area.name) else area
    return None


@dataclass(frozen=True)
class Measure:
    """What a ranking is sorted by: the weighted overall, a theme's score or an indicator."""

    sort_by: str
    score_column: str
    feature_columns: tuple[str, ...]
    label: str | None = None
    unit: str | None = None
    raw_column: str | None = None
    raw_higher_better: bool = True

    def value(self, store: Store, row: dict) -> float | None:
        """The figure to show beside the rank: the indicator's raw value, or the theme's
        score, each as the area's card and a comparison give it."""
        if self.sort_by == "overall":
            return None
        if self.raw_column:
            return figure(row.get(self.raw_column))
        return area_score(store, row["code"], row.get(self.score_column))


def _one_value(values: pl.Series) -> bool:
    """Whether a column holds one figure throughout. A council's one rate, averaged over
    the small areas of each neighbourhood, comes out as three floats 4e-13 apart (#334)."""
    lo, hi = values.min(), values.max()
    return lo is not None and hi - lo <= 1e-9 * max(1.0, abs(hi))


def _in_the_alphabet(column: str) -> pl.Expr:
    """A name to sort by: with its accents Áth Cliath would be after the last of them."""
    plain = pl.col(column).str.normalize("NFD").str.replace_all(r"\p{M}", "")
    return plain.str.to_lowercase()


def _key(column: str) -> pl.Expr:
    """Two figures are the same if they agree to seven figures, or to three decimals from
    10,000 up. Some sources hold 32-bit floats, whose noise reaches the eighth figure (88
    areas at the NO₂ floor of 0.05 came out as 79 and nine others), and prices six pence
    apart are two prices. The noise a mean leaves goes first, at twelve figures, or it would
    put equal areas on two sides of a rounding edge."""
    v = pl.col(column).round_sig_figs(12)
    return pl.when(v.abs() < 10_000).then(v.round_sig_figs(7)).otherwise(v.round(3))


# A model told a reader that its first Yorkshire row was "outside Yorkshire", and three of
# County Durham's councils outside it with the list of them in hand (#413)
COVERS_NOTE = (
    "Every council in `covers` is inside the place asked for, in part where it has a `part`: "
    "do not call one, or an area on this list, outside it"
)


def _order_of_equals(tied: pl.DataFrame, score: str, best: bool) -> str:
    """In what order those with one ``score`` are listed: by what it would be without its limits
    where that tells them apart (``_beyond_enough``). The ten worst of Ireland for health began
    with the one furthest from a doctor, called "the furthest past what the score counts as good
    enough"."""
    names = "by their names"
    if BEYOND not in tied.columns:
        return names
    uncut, [figure, *_] = (
        tied.select(_key(BEYOND)).to_series(),
        tied.select(_key(score)).to_series(),
    )
    if uncut.n_unique() < 2:
        return names
    past, short = (uncut >= figure).all(), (uncut <= figure).all()
    if past or short:
        end = ("furthest past" if past else "furthest short of") if past == best else "nearest to"
        by = f"the {end} what the score counts as good enough first"
    else:
        by = f"by the figures behind the score, the {'better' if best else 'worse'} first"
    return f"{by}, then {names}"


def _tied_at_the_end(measure: Measure, df: pl.DataFrame, limit: int, direction: Direction) -> dict:
    """How many areas have exactly the last listed row's figure, how many of them are
    listed and a line that says so, when the list leaves some of them off (#334). By the
    figure before any rounding: eight areas that read 99 in education may be eight
    different scores, and the reader sees only the 99. ``df`` is in the list's order."""
    if measure.sort_by == "overall" or df.height <= limit:
        return {}
    figures = df.select(_key(measure.raw_column or measure.score_column)).to_series()
    if figures[limit - 1] is None:
        return {}
    same = figures == figures[limit - 1]
    tied, listed = int(same.sum()), int(same[:limit].sum())
    if tied == listed:
        return {}
    how = _order_of_equals(df.filter(same), measure.score_column, direction == "best")
    return {
        "tied_with_last": tied,
        "tied_listed": listed,
        "note": f"Before rounding, {tied} of the {df.height} areas have exactly the same figure "
        f"as the last one listed; {listed} of them {'is' if listed == 1 else 'are'} on this "
        f"list, {how}. Say so, and do not present the ones listed as the only ones",
    }


def sort_measure(store: Store, sort_by: str | None) -> Measure:
    """Resolve ``"overall"``, ``"theme:<id>"`` or ``"indicator:<id>"`` against the catalogue.

    Theme and indicator names are matched leniently (an id, its label or an everyday
    word: "theme:schools" is education); a bare name without a kind is tried as a theme
    first, then as an indicator.
    """
    sort_by = (sort_by or "overall").strip()
    if sort_by.lower() in ("overall", "score", ""):
        return Measure("overall", "overall", ())
    kind, _, ident = sort_by.partition(":")
    kind, ident = kind.strip().lower(), ident.strip()
    if not ident:
        kind, ident = "", kind
    theme = match_theme(store, ident) if kind in ("theme", "") else None
    if theme:
        return Measure(
            f"theme:{theme}", f"theme__{theme}", (), label=store.themes[theme].label, unit="score"
        )
    iid = match_indicator(store, ident) if kind in ("indicator", "") else None
    if iid:
        spec = store.indicators[iid]
        score, raw = f"n__{iid}", f"raw__{iid}"
        columns = tuple(c for c in (score, raw) if c in store.features.columns)
        if score in columns:
            return Measure(
                f"indicator:{iid}",
                score,
                columns,
                label=spec.label,
                unit=spec.unit,
                raw_column=raw if raw in columns else None,
                raw_higher_better=spec.direction == "higher_better",
            )
    if hint := conds.what_to_sort_by(store, sort_by):
        raise ValueError(hint)
    themes = ", ".join(f"theme:{t}" for t in store.themes)
    raise ValueError(
        f'Unknown sort_by {sort_by!r}: use "overall", one of {themes}, or "indicator:<id>" '
        "with an id from list_indicators"
    )


# The theme's score as it would be if none of its measures stopped counting at "good enough"
BEYOND = "beyond_enough"


def _cut_off(store: Store, measure: Measure, multipliers: dict[str, float]) -> list[IndicatorSpec]:
    """The measures of the theme that a list is in the order of, where one of them has full marks
    from "good enough" on. 189 neighbourhoods of Scotland have a GP, a pharmacy, a dentist and a
    hospital near enough for 100 in health, and were listed by their codes (#644)."""
    kind, _, theme = measure.sort_by.partition(":")
    of = [
        i for i in store.scored
        if kind == "theme" and i.theme == theme and multipliers.get(i.id, 1) > 0
    ]  # fmt: skip
    return of if any(i.normalise == "threshold" for i in of) else []


def _beyond_enough(of: list[IndicatorSpec], multipliers: dict[str, float]) -> list[pl.Expr]:
    """That score, which tells those with an equal one apart: the nearer doctor comes first."""
    if not of:
        return []

    def uncut(i: IndicatorSpec) -> pl.Expr:
        score = pl.col(f"n__{i.id}").cast(pl.Float64)
        if i.normalise != "threshold":
            return score
        value, good, bad = pl.col(f"raw__{i.id}").cast(pl.Float64), i.good, i.bad
        if i.log1p:
            value, good, bad = value.log1p(), math.log1p(good), math.log1p(bad)
        return pl.when(score.is_not_null()).then((value - bad) / (good - bad) * 100)

    weighed = [(uncut(i), i.weight * multipliers.get(i.id, 1)) for i in of]
    there = pl.sum_horizontal(v.is_not_null() * w for v, w in weighed)
    whole = pl.sum_horizontal(v * w for v, w in weighed)
    return [pl.when(there > 0).then(whole / there).alias(BEYOND)]


def _nations_in(store: Store, df: pl.DataFrame) -> str:
    return ", ".join(store.nation_names.get(n, n) for n in sorted(df["nation"].unique().to_list()))


def _left_out(store: Store, df: pl.DataFrame, without: pl.DataFrame, label: str) -> str:
    """The line for the areas of the scope ``df`` that have no figure for a measure."""
    counts = dict(without["nation"].value_counts().iter_rows())
    where = ", ".join(store.nation_names.get(n, n) for n in main_nations(counts))
    mostly = "" if set(main_nations(counts)) == set(counts) else "nearly all "
    return (
        f"{without.height} of the {df.height} areas ({mostly}in {where}) have no {label} and are "
        "left out for that, not for their figure: say so"
    )


def _published_note(store: Store, label: str | None, published: dict[str, list[str]]) -> str | None:
    """Whose figures a list goes by, where the nations on it each have their own, and of when:
    Scotland's prices are two years older than England's."""
    if not published:
        return None
    return (
        f"{label} is in one order here, and the figures come from different sources: "
        f"{compare.whose_figures(store, published)}. Say in one line that they are "
        "not all published in the same way"
    )


def _refuse_switched_off(measure: str, label: str, off: list[str]) -> None:
    """A list by a theme that these weights switch off is refused for that and not as one the
    nation lacks (#505)."""
    if measure.removeprefix("theme:") in off:
        raise ValueError(
            f"{label} has no score under these weights: every scored measure of it is at 0. "
            "No data is missing. Rank by one of its measures (indicator:<id>), or give one a "
            "weight above 0"
        )


def _stand_in(store: Store, indicator_id: str, nations: set[str]) -> str | None:
    """A scored substitute for ``indicator_id`` built in every one of ``nations``."""
    for spec in store.scored:
        pair = (
            indicator_id in spec.substitute_for
            or spec.id in store.indicators[indicator_id].substitute_for
        )
        if pair and nations <= set(store.applicable.get(spec.id, [])):
            return spec.id
    return None


class NotMeasuredHere(ValueError):
    """No area of the scope has a figure for ``measure``, which it was to be ranked by."""

    def __init__(self, measure: str, said: str):
        super().__init__(said)
        self.measure = measure


def _check_available(store: Store, measure: Measure, df: pl.DataFrame) -> None:
    """An indicator or theme ranking over areas that all lack it is a wrong question,
    not an empty list: say where it is available and what stands in for it."""
    if not df.height or df[measure.score_column].null_count() < df.height:
        return
    if measure.sort_by.startswith("theme:"):
        raise NotMeasuredHere(
            measure.sort_by,
            f"{measure.label} is not scored in {_nations_in(store, df)}: the nation declares it "
            "has too little open data for the theme (shown as limited data)",
        )
    if measure.sort_by.startswith("indicator:"):
        iid = measure.sort_by.split(":", 1)[1]
        nations = set(df["nation"].unique().to_list())
        here = _nations_in(store, df)
        # Any indicator's coverage, context ones too: "applicable" holds the scored only,
        # so an England-only context measure said "it has no values" (v0.7.0 pass)
        coverage = next(
            (i.get("coverage") or [] for i in store.manifest["indicators"] if i["id"] == iid), []
        )
        covered = [store.nation_names.get(n, n) for n in coverage]
        where = f"it is built for {', '.join(covered)}" if covered else "it has no values"
        stand_in = _stand_in(store, iid, nations)
        hint = (
            f' Rank by "indicator:{stand_in}" ({store.indicators[stand_in].label}) instead.'
            if stand_in
            else ""
        )
        said = f"{measure.label} is not available in {here}: {where}.{hint}"
        raise NotMeasuredHere(measure.sort_by, said)


def rank_areas(
    store: Store,
    within: str | None = None,
    radius_km: float | None = None,
    level: Level = "lsoa",
    preset: str | None = None,
    theme_weights: ThemeWeights | None = None,
    indicator_weights: dict[str, float] | None = None,
    max_median_price: float | None = None,
    min_theme_scores: dict[str, float] | None = None,
    urban: bool | None = None,
    limit: int = 10,
    sort_by: str = "overall",
    direction: Direction = "best",
    locale: str | None = None,
    conditions: Sequence[Condition | dict] | None = None,
    also_show: Sequence[str] | None = None,
    budget: Sequence[Condition] = (),
    any_price: bool = False,
) -> RankResult:
    """Best areas first (or worst, with ``direction="worst"``). Above the small areas
    (``msoa``, ``lad``), scores are population-weighted means of the small areas.

    ``sort_by`` ranks by one measure instead of the weighted overall: ``theme:<id>`` by a
    theme's score, ``indicator:<id>`` by an indicator's figure, the better end first (the lowest
    of a "lower is better" one), or by its 0–100 score over nations that do not take it alike
    (``compare.in_one_order``); the weights still give the overall shown beside it. Areas
    without the measure are left out rather than sorted first.

    Every listed area meets all of ``conditions``, and has its figure for each of them and of
    ``also_show`` beside it (``services.conditions``). Without a place, a list by a score that
    Ireland does not make from the figures of every nation of the UK, the overall one too, is of
    the UK alone (``side`` in the result). ``budget``: what the user's profile says that they can
    pay, a condition of every list that has no figure of its own for it and is not
    in the order of a figure about residents. ``any_price`` holds no area to it, and the result
    names it as left out.
    """
    if level not in RANK_LEVELS:
        raise ValueError(
            f"Rankings are made at {', '.join(repr(lv) for lv in RANK_LEVELS)} level, not {level!r}"
        )
    limit = max(1, int(limit))
    name, themes, multipliers = resolve_weights(store, preset, theme_weights, indicator_weights)
    given = conds.read(store, conditions, also_show, max_median_price, min_theme_scores, urban)
    # What is no condition is still named, and is at times no order either (``with_the_order``)
    if direction == "worst" and conds.match_measure(store, sort_by) not in conds.NOT_CONDITIONS:
        given = conds.worst_of_all(given, sort_measure(store, sort_by).sort_by)
    call, no_budget = conds.the_dearest(store, given, sort_by, direction)
    held_to = () if no_budget or any_price else budget
    asked, in_order = conds.with_the_order(store, call, held_to, sort_by)
    dear = conds.asks_for_dear(store, given, sort_by, direction)
    if not in_order:
        sort_by, direction = "overall", "best"
    measure = sort_measure(store, sort_by)
    cut_off = _cut_off(store, measure, multipliers)
    told = conds.read(store, budget, None)  # its figures, for what of it there is none here
    named = [m for a in (*asked, *told) if (m := a.measure) and m.startswith("indicator:")]
    scores = scores_for(store, themes, multipliers)
    lang = base_locale(locale)
    # Every scope column _within() may filter on (ctry_cd for a nation), the names in
    # the locale asked for where the pack has them, and each feature column once: a
    # sort by house_price names raw__house_price itself
    columns = list(
        dict.fromkeys(
            [
                "lsoa21cd",
                "lsoa21nm",
                "msoa21cd",
                "msoa_name",
                "lad_cd",
                "rgn_cd",
                "rgn_nm",
                *(["county"] if "county" in store.features.columns else []),
                "ctry_cd",
                "nation",
                "lad_nm",
                "population",
                "pwc_lat",
                "pwc_lon",
                "urban",
                "raw__house_price",
                *measure.feature_columns,
                *(f"{form}__{i.id}" for i in cut_off for form in ("raw", "n")),
                *(conds.column_of(m) for m in named),
                *(
                    f"q__{m.partition(':')[2]}"
                    for m in [*named, measure.sort_by]
                    if m.startswith("indicator:")
                ),
                *(
                    f"{c}_{lang}"
                    for c in ("lsoa21nm", "msoa_name", "lad_nm")
                    if lang != "en" and f"{c}_{lang}" in store.features.columns
                ),
            ]
        )
    )
    df = pl.concat(
        [store.features.select(columns), scores.drop("lsoa21cd")],
        how="horizontal",
    )
    within = _plainly(store, within)
    where, label, bbox, place_name, radius, covers, nation, unanswered = _within(
        store, within, radius_km, lang
    )
    if level in AGGREGATE_LEVELS:
        # A row is the neighbourhood's or the council's own score, the one its card and
        # a comparison give it. The scope says which of them are listed, not which of
        # their small areas count: a circle that took in one small area of a
        # neighbourhood ranked it by that one alone (and "urban" by its urban part)
        touched = df.filter(where).select(AGGREGATE_LEVELS[level][0]).unique()
        df = df.join(touched, on=AGGREGATE_LEVELS[level][0], how="semi")
    else:
        df = df.filter(where)
    there = [n for n in store.nation_names if n in set(df["nation"].unique())]
    own = conds.of_one_nation(
        store, df, measure.sort_by, measure.label, measure.score_column, nation
    )
    of_one = conds.own_index_note(store, measure.sort_by, measure.label, own, there)
    if own:
        df = df.filter(pl.col("nation") == own)
    here = set(df["nation"].unique())
    side = None
    if not within:
        side = conds.side_of_the_order(store, measure.sort_by, here, themes, multipliers)
    turned = False
    if side := side or conds.one_side(store, asked, here, nation):
        side, turned = conds.side_with(side, df, measure.score_column)
        df = df.filter(conds.on_side(side))
    countries = []
    called = scopes.nations_called(store, within) if within else []
    if not within or (called and "I" not in called):  # the island's label names both of its own
        listed_of = set(df["nation"].unique())
        countries = [n for n in store.nation_names if n in listed_of]
    made_in = (
        store, measure.sort_by,
        [n for n in store.nation_names if n in set(df["nation"].unique())], multipliers,
    )  # fmt: skip
    counted_in, own_in_each = conds.not_in_every_nation(*made_in), conds.own_in_each(*made_in)
    if df["nation"].n_unique() > 1:
        cut_off = []  # a neighbourhood of 2,000 in Belfast is nearer to all than one of 8,000
    small_areas = df = df.with_columns(conds.URBAN_COLUMN, *_beyond_enough(cut_off, multipliers))
    checked = conds.check(store, asked, df, told)

    theme_cols = [f"theme__{t}" for t in store.themes]
    numeric = list(
        dict.fromkeys(
            ["overall", *theme_cols, "raw__house_price", "urban_share", *measure.feature_columns,
             *([BEYOND] if cut_off else []),
             *(conds.column_of(m.measure) for m in checked.shown)]
        )
    )  # fmt: skip

    def in_locale(column: str) -> pl.Expr:
        """The column in the locale asked for where the row has that form."""
        other = f"{column}_{lang}"
        if lang != "en" and other in df.columns:
            return pl.coalesce(other, column)
        return pl.col(column)

    if level in AGGREGATE_LEVELS:
        code_col, name_col = AGGREGATE_LEVELS[level]
        w = pl.col("population")
        df = df.group_by(code_col).agg(
            in_locale(name_col).first().alias("name"),
            pl.col(name_col).first().alias("name_en"),
            in_locale("lad_nm").first().alias("lad_nm"),
            # The council's English name keys the repeated-name check (#210)
            pl.col("lad_nm").first().alias("lad_nm_en"),
            pl.col("nation").first(),
            w.sum().alias("population"),
            # Among them the share of its people in urban small areas: urban or rural as a whole
            *[weighted_mean_of(c).alias(c) for c in numeric],
            *conds.of_the_parts(checked),
            *conds.estimates_in(checked, measure.sort_by, level),
            # Northern Ireland's neighbourhoods are its small areas, by the one code
            (pl.col("lsoa21cd") == pl.col(code_col)).any().alias("small"),
            ((pl.col("pwc_lat") * w).sum() / w.sum()).alias("pwc_lat"),
            ((pl.col("pwc_lon") * w).sum() / w.sum()).alias("pwc_lon"),
        ).rename({code_col: "code"})  # fmt: skip
        # Percentiles among the areas in the result set would mislead; use the small
        # areas' scale
        df = df.with_columns(pl.lit(None, pl.Float64).alias("overall_pct"))
    else:
        # "Area (neighbourhood)", or the area alone where it is its own tier
        own_tier = pl.col("msoa21cd") == pl.col("code")
        df = df.rename({"lsoa21cd": "code"}).with_columns(
            pl.when(own_tier)
            .then(in_locale("lsoa21nm"))
            .otherwise(
                pl.concat_str(
                    in_locale("lsoa21nm"), pl.lit(" ("), in_locale("msoa_name"), pl.lit(")")
                )
            )
            .alias("name"),
            pl.when(own_tier)
            .then(pl.col("lsoa21nm"))
            .otherwise(
                pl.concat_str(pl.col("lsoa21nm"), pl.lit(" ("), pl.col("msoa_name"), pl.lit(")"))
            )
            .alias("name_en"),
            in_locale("lad_nm").alias("lad_nm"),
            pl.col("lad_nm").alias("lad_nm_en"),
            pl.lit(True).alias("small"),
            *conds.estimates_in(checked, measure.sort_by, level),
        )

    total = df.height
    off = switched_off(store, multipliers, df["nation"].to_list())
    _refuse_switched_off(measure.sort_by, measure.label, off)
    _check_available(store, measure, df)
    unfiltered, usual = df, None
    if direction == "best":
        by = (measure.sort_by, measure.raw_higher_better, limit)
        df, usual = conds.best_of(checked, df, *by)
    else:
        df = conds.apply(checked, df)
    meeting = df.height
    if df.height and df[measure.score_column].null_count() == df.height:
        # 1,007 areas of Ireland met a limit on the rain, and an empty list of them was given:
        # it was to be by price, which Ireland has none of
        conds.cannot_sort_by(store, checked, sort_by, measure.sort_by)
        # The best first: "the dearest" is not the place with the lowest score
        measure, direction = sort_measure(store, "overall"), "best"
    # Of the whole scope, as a filter's; one on the same measure has counted them already
    unranked = unfiltered.filter(pl.col(measure.score_column).is_null())
    if any(f.measure == measure.sort_by and not f.or_else for f in checked.filters):
        unranked = unranked.clear()
    # A cap of ten million took 34 Irish neighbourhoods out of a circle around Newry in
    # silence (#409)
    left_out = [
        _left_out(
            store, unfiltered, unfiltered.filter(conds.no_figure(need)),
            " or ".join(f.label for f in need),
        )
        for need in checked.needs()
        if need[0].missing
    ]  # fmt: skip
    if unranked.height:
        label_of = measure.label or "overall score"
        left_out.append(_left_out(store, unfiltered, unranked, label_of))
    near, apart = [], conds.contradictory(checked)
    if checked.filters and df.height < conds.FEW and not apart:
        near = conds.near_misses(
            store, scores, checked, unfiltered, lambda r: _ranked_name(store, level, r)
        )
    spared = 0 if df.height else conds.without_the_budget(checked, unfiltered)
    hardest = None if df.height or apart else conds.hardest(checked, spared)
    df = df.filter(pl.col(measure.score_column).is_not_null())
    candidates = df.height
    # A list ranked by one measure is ordered by the figure it shows: a neighbourhood's
    # score and value are each averaged over its small areas, and for a skewed measure
    # the two orders differ ("the most protected land" put 148 ha fourth behind 109 ha,
    # v0.7.0 release pass). A measure that two nations do not take alike (the share of
    # students) keeps the score across them; a threshold score saturates, so the raw value
    # breaks its ties.
    best = direction == "best"
    raw_desc = best if measure.raw_higher_better else not best
    if (
        measure.raw_column
        and candidates > 1
        # Of the scope and not of what the filters leave: every quiet area with no noise at
        # all is a tie, and none of them a council's figure
        and _one_value(unfiltered[measure.raw_column])
    ):
        # A figure published for a whole council is the same in every neighbourhood of
        # it: 107 Leeds neighbourhoods at £1,148 a month came back in an order that
        # changed from call to call, eight of them highlighted
        same = measure.value(store, df.row(0, named=True))
        its = unfiltered.filter(pl.col(measure.raw_column).is_not_null())
        where = label if radius_km and label else f"in {label or 'this scope'}"
        # Within 60 km of Berwick it was said of the 8 areas in England, and nothing of the 36 in
        # Scotland (#649)
        if {*its["nation"].unique()} != {*there}:
            named = [store.nation_names[n] for n in there if n in set(its["nation"].unique())]
            where += f" that are in {' and '.join(named)}"
        said = [
            f"Every one of the {its.height} areas {where} has the same {measure.label} ({same} "
            f"{measure.unit}): it is published for the area they share (a council), so it cannot "
            'rank the areas inside it. Rank councils instead (level="lad") over a county, a region '
            "or a nation, or say that the figure is one for the whole area",
            of_one, conds.side_note(store, checked, side), *left_out,
        ]  # fmt: skip
        raise ValueError(". ".join(s for s in said if s))
    # It means the same in every area of one nation, so there too the list follows the
    # figure it shows (Leeds's neighbourhoods by their student share put 57% seventh,
    # behind 42% and 34%, and the model disowned the list)
    ident = measure.sort_by.partition(":")[2]
    ranked_in = [n for n in store.nation_names if n in set(df["nation"].unique())]
    by_figure = bool(measure.raw_column) and compare.in_one_order(store, ident, ranked_in)
    published = {}
    if by_figure:
        by, descending = [measure.raw_column, measure.score_column], [raw_desc, best]
        if len(ranked_in) > 1 and store.indicators[ident].benchmark == "nation":
            # One price in two nations has two scores, and is a tie all the same
            by, descending = by[:1], descending[:1]
            published = compare.published_by(store, ident, ranked_in)
            published = published if len(published) > 1 else {}
    else:
        by, descending = [measure.score_column], [best]
        if measure.raw_column:
            by.append(measure.raw_column)
            descending.append(raw_desc)
    if cut_off:
        by, descending = [*by, BEYOND], [*descending, best]
    # Areas that tie still are listed by name: by their codes, 182 of Northern Ireland came before
    # those of Scotland and Wales in "the best in the UK for health" (#644). Without an order of
    # their own the group-by's decided which eight of Edinburgh's greenest were shown, and changed
    # from call to call (#334)
    df = df.sort(
        *(_key(c) for c in by),
        # By the names that are shown: a Welsh list had equals in the order of the English (#655)
        "name_en" if lang == "en" else _in_the_alphabet("name"),
        "code",
        descending=[*descending, False, False],
        nulls_last=True,
    )
    # How robust the top results are to the exact weights (lix_core.uncertainty); a list
    # ranked by one measure does not depend on the weights. The worst-first list is the
    # best-first list of the scores' complements.
    present = [t for t in store.themes if t not in off and themes.get(t, 0) > 0]
    if measure.sort_by != "overall":
        shares = np.full(df.height, np.nan)
    elif df.height > limit and present:
        theme_scores = {
            t: (df[f"theme__{t}"].to_numpy().astype(float) if direction == "best"
                else 100.0 - df[f"theme__{t}"].to_numpy().astype(float))
            for t in present
        }  # fmt: skip
        shares = top_share(theme_scores, {t: themes[t] for t in present}, top_n=limit)
    else:
        shares = np.ones(df.height)
    top = df.head(limit).with_columns(
        pl.Series("stability", shares[:limit]), *conds.which_it_meets(checked)
    )
    without = _without(store, measure, level, top, present, multipliers)
    held = {f.measure for f in checked.filters}
    results = [
        RankedArea(
            rank=i + 1,
            level=level,
            code=r["code"],
            name=_ranked_name(store, level, r),
            name_en=r["name_en"] if r["name_en"] != r["name"] else None,
            local_authority=r["lad_nm"],
            # Rounded as a comparison and a profile round it: each card then prints the
            # same figure
            overall=area_score(store, r["code"], r["overall"]),
            overall_percentile=percentile(r["overall_pct"]),
            # A percentile and what it is within go together: an average of small areas
            # has neither (its rows said "better than all scored areas", #332)
            percentile_within=None
            if r["overall_pct"] is None
            else r.get("headline_within") or "all",
            themes={t: area_score(store, r["code"], r[f"theme__{t}"]) for t in store.themes},
            median_price=figure(r["raw__house_price"]),
            population=int(r["population"]),
            centre=Point(lat=r["pwc_lat"], lon=r["pwc_lon"]),
            sort_value=measure.value(store, r),
            sort_score=None
            if measure.sort_by == "overall" or r[measure.score_column] is None
            else round(r[measure.score_column], 1),
            stability=None if np.isnan(r["stability"]) else round(float(r["stability"]), 2),
            left_out=without.get(r["code"], {}),
            measures={
                m.measure: AreaFigure(
                    value=conds.value_in(store, m.measure, r),
                    parts=r.get(f"parts__{m.measure}", 1),
                    parts_met=r.get(f"parts_met__{m.measure}") if m.measure in held else None,
                )
                for m in checked.shown
            },
            meets=conds.one_of(r, checked),
            estimated=conds.estimated_of(
                r, dict.fromkeys([*(m.measure for m in checked.shown), measure.sort_by])
            ),
        )  # fmt: skip
        for i, r in enumerate(top.iter_rows(named=True))
    ]
    smaller = conds.smaller_in(
        store, measure.sort_by, level, small_areas, df, [r.code for r in results]
    )
    tie = _tied_at_the_end(measure, df, limit, direction)
    # Ranked by the overall, every candidate's was set against the others'; ranked by one
    # measure, the overall only stands beside the rows listed
    among = df if measure.sort_by == "overall" else top
    excludes = overall_excludes(store, themes, multipliers, among["nation"].to_list())
    numbers = conds.account(store, checked, given, budget, dear, any_price)
    notes = [
        unanswered, conds.side_note(store, checked, side, measure.label if turned else None),
        of_one,
        COVERS_NOTE if covers else None,
        conds.matches_note(
            checked, total, meeting, candidates, len(results), spared,
            None if measure.sort_by == "overall" or measure.sort_by in held else measure.label,
        ),
        usual, conds.either_note(checked, total, level),
        conds.idle_note(checked, total), *numbers, *left_out,
        conds.dearest_within_note(checked, call, measure.sort_by) if direction == "worst" else None,
        conds.pounds_note(checked, side),
        conds.council_note(store, checked, small_areas, level),
        conds.not_alike_note(store, measure.label, counted_in, own_in_each),
        _published_note(store, measure.label, published),
        conds.smaller_note(store, level, smaller),
        conds.not_the_same_note(checked), conds.crime_note(store, checked, measure.sort_by),
        excludes_note(store, excludes),
        conds.estimates_note(checked, measure.label, measure.sort_by, results or near),
        switched_off_note(store, off), tie.pop("note", None),
        # Last, where a reply still has them in mind
        conds.not_checked_note(store, checked.not_checked),
        conds.people_note(checked, measure.sort_by), conds.limits_note(checked),
        conds.nothing_else_note(checked, measure.label),
    ]  # fmt: skip
    return RankResult(
        level=level, within=label, preset=name, theme_weights=themes,
        sort_by=measure.sort_by, sort_label=measure.label, sort_unit=measure.unit,
        sort_missing=unranked.height,
        direction=direction, place=place_name, radius_km=radius,
        filters=checked.filters, not_checked=checked.not_checked, shown=checked.shown,
        total=total, candidates=candidates, near_misses=near, hardest=hardest,
        contradictory=apart, side=side, one_nation=own, nations=countries, counted_in=counted_in,
        own_in_each=own_in_each, published_by=published, smaller_in=smaller,
        order=_order(measure, direction, by_figure, checked.shown),
        results=results, overall_excludes=excludes, **tie,
        note=". ".join(n for n in notes if n) or None,
        bbox=bbox, covers=covers,
    )  # fmt: skip


def _order(measure: Measure, direction: Direction, by_figure: bool, shown: list) -> str:
    """What the list is sorted by and which end is first. A place on a list sorted by the
    overall score was called "the closest to a station" and "the lowest" (#489)."""
    label = "the overall score under these weights" if not measure.label else measure.label
    best = direction == "best"
    if not measure.raw_column:
        what = label if measure.sort_by == "overall" else f"the {label} score"
        said = f"Sorted by {what}, {'highest' if best else 'lowest'} first"
    else:
        low, high = conds.ends_of(measure.sort_by, measure.unit)
        first = high if best == measure.raw_higher_better else low
        said = f"Sorted by {label}, {first} first"
        if not by_figure:
            said += " within each nation (by its 0–100 score there, not across nations)"
    if any(m.measure != measure.sort_by for m in shown):
        said += (
            ", and not by the other measures shown: do not call the first area the best in those"
        )
    if measure.sort_by == "overall" and not best:
        # The remote Highlands stood for "the most deprived in the UK", with "the index has no
        # direct deprivation measure" (#644)
        said += ". This is no order of deprivation: that is indicator:imd, within one nation"
    return said


def _without(
    store: Store,
    measure: Measure,
    level: str,
    top: pl.DataFrame,
    present: list[str],
    multipliers: dict[str, float],
) -> dict[str, dict[str, float]]:
    """Each listed area → the measures that the score it is ranked by is without (as in a
    comparison). A blank raises a score as a rule, and all ten best of Laois for health had one
    (#536). Ranked by the overall, that is any theme with a weight (``present``); ranked by one
    measure, no area on the list is without it."""
    kind, _, theme = measure.sort_by.partition(":")
    themes = {"overall": present, "theme": [theme]}.get(kind)
    if not themes:
        return {}
    column = AGGREGATE_LEVELS[level][0] if level in AGGREGATE_LEVELS else "lsoa21cd"
    gaps = left_out_of_each(store, column, top["code"].to_list(), multipliers)
    out: dict[str, dict[str, float]] = {}
    for row in top.iter_rows(named=True):
        for t, gone in gaps[row["code"]].items():
            # A theme without a score is said to be one, and is in no overall
            if t in themes and row[f"theme__{t}"] is not None:
                out.setdefault(row["code"], {}).update(gone)
    return out


def _ranked_name(store, level: str, r: dict) -> str:
    """A ranked row's label, with the code beside a name its council repeats (#210)."""
    from lix_api.services.search import distinct_name

    if level == "lsoa":
        from lix_api.services.search import small_area_label

        own = r.get("lsoa21nm")
        if not own:
            return r["name"]
        shown, rest = (r["name"].split(" (", 1) + [""])[:2]
        neighbourhood = rest[:-1] if rest.endswith(")") else None
        return small_area_label(
            store, shown, own, r.get("lad_nm_en") or r.get("lad_nm"), r["code"], neighbourhood
        )
    return distinct_name(
        store, level, r["name"], r.get("lad_nm_en") or r.get("lad_nm"), r["code"], r.get("name_en")
    )
