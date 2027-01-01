"""Scores for any weighting: preset, custom theme weights and indicator multipliers."""

import math
import re
from functools import lru_cache
from typing import Literal, NamedTuple

import polars as pl

from lix_api.store import Store
from lix_core.config import IndicatorSpec
from lix_core.scoring import (
    RANKED_DIGITS,
    headline_within,
    score_lsoas,
    shown_percentile_of,
)

ThemeWeights = dict[str, float]
# What the page can be set to compare an area with ("Compare against"; `compare_within`)
Base = Literal["uk", "nation", "urban_rural"]
# Weightings kept: a conversation reuses a handful, and each is about 13 MB of float32
MAX_CACHED = 16


# Everyday words for themes and presets (lower case) → ids
THEME_WORDS = {
    "crime": "safety", "safe": "safety", "security": "safety",
    "air": "environment", "air quality": "environment", "green space": "environment",
    "parks": "environment", "nature": "environment", "flooding": "environment",
    "health": "health", "nhs": "health", "gp": "health", "gps": "health", "doctors": "health",
    "schools": "education", "school": "education", "childcare": "education",
    "nurseries": "education", "transport": "transport", "connectivity": "transport",
    "commute": "transport", "commuting": "transport", "broadband": "transport",
    "amenities": "amenities", "nightlife": "amenities", "pubs": "amenities",
    "shops": "amenities", "affordability": "housing", "prices": "housing",
    "house prices": "housing", "cost": "housing", "wellbeing": "community",
    "healthy community": "community",
    "weather": "climate", "sunshine": "climate", "sunny": "climate", "sun": "climate",
    "rain": "climate", "rainfall": "climate", "warm": "climate", "mild": "climate",
}  # fmt: skip
# Everyday words for single scored indicators (lower case) → ids, for lenient multiplier
# keys and the rules engine behind generated profiles
INDICATOR_WORDS = {
    "broadband": "gigabit_broadband", "wifi": "gigabit_broadband",
    "internet": "gigabit_broadband",
    "gigabit": "gigabit_broadband", "fibre": "gigabit_broadband",
    "noise": "noise_exposure", "noisy": "noise_exposure", "quiet": "noise_exposure",
    "sun": "sunshine", "sunny": "sunshine", "sunshine": "sunshine",
    "rain": "wet_days", "rainy": "wet_days", "wet": "wet_days",
    "warm summer": "summer_warmth", "warm summers": "summer_warmth", "hot summers": "summer_warmth",
    "mild winter": "winter_mildness", "mild winters": "winter_mildness", "frost": "winter_mildness",
    "no2": "no2", "traffic fumes": "no2", "exhaust": "no2",
    "pm2.5": "pm25", "particulates": "pm25", "smog": "pm25", "clean air": "pm25",
    "air quality": "pm25", "air pollution": "pm25",
    "park": "green_space_access", "parks": "green_space_access",
    "green space": "green_space_access",
    "green spaces": "green_space_access", "playing fields": "green_space_access",
    "trees": "tree_canopy", "tree cover": "tree_canopy", "leafy": "tree_canopy",
    "flood": "flood_risk", "flooding": "flood_risk", "floods": "flood_risk",
    "burglary": "crime_burglary", "burglaries": "crime_burglary",
    "violence": "crime_violence", "violent crime": "crime_violence",
    "antisocial": "crime_asb", "anti social": "crime_asb", "asb": "crime_asb",
    "theft": "crime_theft", "car crime": "crime_theft",
    "road safety": "road_danger", "cycling": "road_danger", "cyclist": "road_danger",
    "a e": "hospital_ae_distance", "hospital": "hospital_ae_distance",
    "gp": "gp_distance", "doctor": "gp_distance", "doctors": "gp_distance",
    "surgery": "gp_distance",
    "pharmacy": "pharmacy_distance", "chemist": "pharmacy_distance",
    "dentist": "dentist_distance", "dentists": "dentist_distance",
    "primary school": "primary_school_quality", "primary schools": "primary_school_quality",
    "secondary school": "secondary_school_quality", "secondary schools": "secondary_school_quality",
    "gcse": "secondary_school_quality", "gcses": "secondary_school_quality",
    "nursery": "nursery_access", "nurseries": "nursery_access", "childcare": "nursery_access",
    "toddler": "nursery_access", "toddlers": "nursery_access",
    "school choice": "school_choice",
    "train": "rail_service", "trains": "rail_service", "rail": "rail_service",
    "station": "rail_service",
    "bus": "connectivity_overall", "buses": "connectivity_overall",
    "public transport": "connectivity_overall",
    "pub": "well_run_pubs", "pubs": "well_run_pubs",
    "restaurants": "food_and_drink", "cafes": "food_and_drink", "foodie": "food_and_drink",
    "eating out": "food_and_drink",
    "supermarket": "supermarket_distance", "groceries": "supermarket_distance",
    "gym": "leisure", "swimming": "leisure", "sports": "leisure", "sport": "leisure",
    "theatre": "culture", "museum": "culture", "museums": "culture", "gigs": "culture",
    "live music": "culture", "arts": "culture", "cinema": "culture",
    "house prices": "house_price", "cheap": "house_price", "affordable": "house_price",
    "budget": "house_price", "expensive": "house_price",
    "council tax": "council_tax", "damp": "housing_condition",
    "deprivation": "income_deprivation",
}  # fmt: skip
PRESET_WORDS = {
    # A household with children starts from the family preset ("no kids" is a rule, matched
    # first); "young professional" and the rest name a preset outright
    "kids": "family", "kid": "family", "children": "family", "child": "family",
    "default": "balanced", "families": "family", "retired": "retiree", "retirees": "retiree",
    "retirement": "retiree", "retiring": "retiree", "retire": "retiree",
    "pensioner": "retiree", "pensioners": "retiree", "commuters": "commuter",
    "commuting": "commuter", "commute": "commuter", "young professionals": "young_professional",
}  # fmt: skip


@lru_cache(maxsize=1024)
def _plain(name: str) -> str:
    """A name's words alone: "Schools & childcare", "schools_childcare" and "Schools and
    childcare" are one name."""
    return " ".join(w for w in re.split(r"[\W_]+", name.lower()) if w and w != "and")


def _match(
    key: str, ids, words: dict[str, str], labels: dict[str, str] | None = None
) -> str | None:
    """An id for a name given as the id, its label or an everyday word (any case)."""
    k = key.strip().lower()
    by_label = {v.lower(): i for i, v in (labels or {}).items()}
    for candidate in (k, k.replace(" ", "_"), by_label.get(k), words.get(k)):
        if candidate in ids:
            return candidate
    # A label in snake case, as a model writes an id it has not seen (#337)
    if plain := _plain(key):
        found = {_plain(v): i for i, v in (labels or {}).items()}.get(plain) or words.get(plain)
        return found if found in ids else None
    return None


def match_theme(store: Store, key: str) -> str | None:
    """A theme id for its id, label or an everyday word ("schools" is education)."""
    labels = {t: getattr(spec, "label", t) for t, spec in store.themes.items()}
    return _match(key, store.themes, THEME_WORDS, labels)


def match_indicator(store: Store, key: str) -> str | None:
    """An indicator id for its id, label or an everyday word ("broadband")."""
    labels = {i: spec.label for i, spec in store.indicators.items()}
    return _match(key, store.indicators, INDICATOR_WORDS, labels)


def scored_ids(store: Store) -> set[str]:
    """The indicator ids a multiplier can act on (the rest are context or diagnostic)."""
    return {i.id for i in store.scored}


def percentile(v: float | None) -> float | None:
    """A percentile for "better than N% of…": whole, and the top area is 99, never 100
    (``lix_core.scoring.shown_percentile_of``, the one rounding the band also follows)."""
    return shown_percentile_of(v)


def in_each_nation(store: Store, spec: IndicatorSpec) -> bool:
    """Whether a measure is ranked within each of several nations, whatever the page compares
    with. One that a single nation has is compared as any other: England's GP ratings are among
    areas of one urban/rural class where the page is set to that (``layerReading``)."""
    built = store.geography.get("active") or store.geography["nations"]
    return spec.benchmark == "nation" and len({*store.applicable[spec.id]} & {*built}) > 1


def _below_and_level(value: float, scores: pl.Expr) -> tuple[pl.Expr, pl.Expr]:
    """How many of ``scores`` (rounded to ``RANKED_DIGITS``) are below one of them, and how many
    others are the same. Never fewer than none, for a ``value`` that is not one of them."""
    value = pl.lit(value).round_sig_figs(RANKED_DIGITS)
    same = (scores == value).sum().cast(pl.Int64)
    return (scores < value).sum(), (same - 1).clip(0)


def percentile_of_one(value: float, scores: pl.Expr) -> pl.Expr:
    """`lix_core.scoring.percentile_rank` for one value of ``scores``, ties averaged: without
    sorting forty measures of every area for each card."""
    below, level = _below_and_level(value, scores)
    return pl.when(scores.count() > 1).then(
        (below + level / 2) / (scores.count() - 1) * 100
    ).otherwise(50.0)  # fmt: skip


# Equals are told of where more than this % of the other areas are (``MANY_LEVEL`` of the page)
MANY_LEVEL = 10


class Standing(NamedTuple):
    """Where an area stands in one measure: the % of the areas it is compared with that are
    behind it, and the % that are level with it. The rest are ahead. The map colours an area by
    the middle of its equals (`percentile`), and that is no "better than": 67% of the
    neighbourhoods have the full score for nitrogen dioxide, and each was "better than 66%",
    with 33% behind it (#680)."""

    behind: float
    level: float

    @property
    def percentile(self) -> float:
        return self.behind + self.level / 2

    def told(self) -> tuple[float, float | None, float | None]:
        """The percentile, and where more than a tenth are level, "better than N%" and "level with
        N%": whole figures, which with the share ahead make 100. (``told`` of the page's
        ``lib/layerWording``.)"""
        behind = percentile(self.behind)
        level = math.floor(self.behind + self.level + 0.5) - behind
        many = level > MANY_LEVEL
        return percentile(self.percentile), behind if many else None, level if many else None


def better_than(
    store: Store, row: dict, base: Base = "uk", among: pl.DataFrame | None = None
) -> dict[str, Standing]:
    """Each scored measure that a small area (``row`` of ``Store.ranked``) has a figure for → where
    it stands in it, as the map says it when it is coloured by that measure ("better than 72% of
    areas"): among every area of the build, or those of its nation where the measure is ranked
    there or the nation compares its areas among themselves (``hoverWording``, #147).
    With another ``base``, among those of its nation or of its urban/rural class, as the map has
    it then (``in_each_nation``, #579). ``among``: the areas of the row's level
    (``Store.ranked``), where it is no small area.

    A score is on the measure's own scale. The middle of all areas has 3 of 100 for rail
    service and 97 for gigabit broadband, so a rail score of 16 was called weak where it beats
    72% of areas, and 79 for broadband strong where it beats 13% (#566)."""
    here = pl.col("nation") == row["nation"]
    alike = pl.col("ruc_class") == row.get("ruc_class")
    own_rule = store.headline_rules.get(row["nation"]) == "nation"
    ranks = {}
    for spec in store.scored:
        if (value := row.get(f"n__{spec.id}")) is None:
            continue
        scores = pl.col(f"n__{spec.id}")
        if base == "urban_rural":
            scores = scores.filter(here if in_each_nation(store, spec) else alike)
        elif base == "nation" or own_rule or spec.benchmark == "nation":
            scores = scores.filter(here)
        below, level = _below_and_level(value, scores)
        others = scores.count() - 1
        ranks[spec.id] = pl.struct(
            behind=pl.when(others > 0).then(below / others * 100).otherwise(50.0),
            level=pl.when(others > 0).then(level / others * 100).otherwise(0.0),
        )
    among = store.ranked if among is None else among
    if not ranks:
        return {}
    return {i: Standing(**s) for i, s in among.select(**ranks).row(0, named=True).items()}


def figure(v: float | None) -> float | None:
    """An indicator's raw value as every result gives it: six significant figures (three
    decimals at least, six at most), more than any print of it needs, so that the reader's
    rounding is the only one that decides a digit. Cut to three decimals in a profile and
    to two in a comparison or a ranking, 0.7545 people per room was printed as 0.76 on one
    card and 0.75 on the next (#354)."""
    if v is None:
        return None
    v = float(v)
    if not math.isfinite(v):
        return None
    size = math.floor(math.log10(abs(v))) if v else 0
    # A tiny negative left by the build's arithmetic is 0.0, not -0.0
    return round(v, min(6, max(3, 5 - size))) + 0.0


def figure_of(value: pl.Expr) -> pl.Expr:
    """``figure`` for a whole column: what is held against a limit is the figure that the
    reader sees. A mean of three ratings of 0.75 came out as 0.7499999, and was under 0.75."""
    size, v = value.abs(), value.cast(pl.Float64)
    return (
        pl.when(size >= 100).then(v.round(3)).when(size >= 10).then(v.round(4))
        .when(size >= 1).then(v.round(5)).otherwise(v.round(6))
    )  # fmt: skip


def area_score(store: Store, code: str, v: float | None) -> float | None:
    """A 0–100 score of the area ``code`` as every result gives it: one decimal for a small
    area, two for an average of several. Rounded here and nowhere before (#354)."""
    if v is None:
        return None
    return round(float(v), 1 if code in store.lsoa_index else 2)


# The one column that `weighted_mean_of` averages another way
PRICE = "raw__house_price"


def weighted_mean_of(column: str) -> pl.Expr:
    """The figure an area larger than one small area has for ``column``, from the rows of its
    small areas: their mean by residents, null where none has a value. It is the one rule for
    every score and measure in every result (a ranking and its filters, a comparison, the
    larger area a profile names): a ranking that gave the middle of the small areas' prices
    put an area under a budget that the comparison beside it had over (#284). Not rounded:
    ``area_score`` and ``figure`` do that once.

    A house price's mean is the geometric one, for a few dear streets pull the plain one up.
    Against the median of a year's sales it is typically 2.7% out for a neighbourhood and 2.8%
    for a council, and over 10% too high for 5.3% and 0.9% of them (plain: 8.2% and 13.9%)."""
    value, people = pl.col(column).cast(pl.Float64), pl.col("population").cast(pl.Float64)
    known = value.is_not_null()
    share = people / people.filter(known).sum()
    mean = (value.log() * share).sum().exp() if column == PRICE else (value * share).sum()
    # Of one value, the value itself: times and over the residents can end a digit away
    return pl.when(known.sum() == 1).then(value.max()).when(known.any()).then(mean)


def weighted_mean(values: pl.Series, weights: pl.Series) -> float | None:
    """``weighted_mean_of`` for one area: a column of its small areas, by its own name, and
    their residents."""
    rows = pl.DataFrame({values.name: values, "population": weights})
    return rows.select(weighted_mean_of(values.name)).item()


# Greater Manchester's crime is estimated from its deprivation ranks: "Abbey Hey has fewer
# violent offences (67.3 against 76.9)" was said as if somebody had counted them
ESTIMATED_NOTE = "Estimates, not counts: {rows}. Say so where you give one"


def estimated(indicator_id: str) -> pl.Expr:
    """Whether an area's figure is an estimate, from the rows of its small areas: more than half
    of its residents live where it is one. One small area of a hundred made it one, and every
    council of Scotland had its recorded crime called an estimate (#598)."""
    people = pl.col("population").cast(pl.Float64)
    return people.filter(pl.col(f"q__{indicator_id}") == "imputed").sum() * 2 > people.sum()


def switched_off(store: Store, multipliers: dict[str, float], nations) -> list[str]:
    """The themes ``nations`` are scored on in which these multipliers put every measure at 0:
    they have no score and are in no overall, though no data is missing (#505). A theme that a
    nation lacks anyway is not one of them. Ireland scores Community by one measure, so it can
    be off there and count elsewhere."""

    def scored_by(mult: dict[str, float]) -> set[str]:
        return {
            i.theme
            for i in store.scored
            if i.weight * mult.get(i.id, 1.0) > 0
            for n in set(nations)
            if n in store.applicable[i.id] and i.theme not in store.theme_gaps.get(n, [])
        }

    off = scored_by({}) - scored_by(multipliers)
    return [t for t in store.themes if t in off]


def switched_off_note(store: Store, off: list[str]) -> str | None:
    """``switched_off`` in words, for the reader of a result's note."""
    if not off:
        return None
    return (
        f"{' and '.join(store.themes[t].label for t in off)}: no score and no part in the "
        "overall, because these weights put every scored measure of it at 0. No data is missing"
    )


def overall_excludes(
    store: Store, weights: ThemeWeights, multipliers: dict[str, float], nations
) -> dict[str, list[str]]:
    """The themes each nation's overall leaves out though they have a weight, or nothing where
    every one of ``nations`` leaves out the same: only then are their overalls like for like.
    Ireland's rests on seven themes of nine; without Housing for Newry too, Dundalk's lead of
    3.6 points is 1.1 (#410). What is switched off in all of them has no weight."""
    off = switched_off(store, multipliers, nations)
    out = {}
    for n in sorted(set(nations)):
        without = store.theme_gaps.get(n, []) + switched_off(store, multipliers, [n])
        out[n] = [t for t in store.themes if t in without and t not in off and weights.get(t, 0)]
    if len({tuple(themes) for themes in out.values()}) < 2:
        return {}
    return {n: themes for n, themes in out.items() if themes}


def excludes_note(store: Store, excludes: dict[str, list[str]]) -> str | None:
    """``overall_excludes`` in words, for the reader of a result's note."""
    if not excludes:
        return None
    said = [
        f"{store.nation_names.get(n, n)} leaves out "
        f"{' and '.join(store.themes[t].label for t in themes)}"
        for n, themes in excludes.items()
    ]
    return (
        f"The overall scores do not rest on the same themes: {'; '.join(said)}. Name what is "
        "left out whenever you set one nation's overall against another's"
    )


def match_preset(store: Store, preset: str) -> str:
    name = _match(preset, store.presets, PRESET_WORDS)
    if name is None:
        raise ValueError(f"Unknown preset {preset!r}; choose from {sorted(store.presets)}")
    return name


def match_themes(store: Store, theme_weights: ThemeWeights | None) -> ThemeWeights:
    """Theme weights keyed by theme id (unknown names are kept, for the caller to report)."""
    labels = {t: getattr(spec, "label", t) for t, spec in store.themes.items()}
    return {
        _match(k, store.themes, THEME_WORDS, labels) or k: v
        for k, v in (theme_weights or {}).items()
    }


def resolve_weights(
    store: Store,
    preset: str | None = None,
    theme_weights: ThemeWeights | None = None,
    indicator_weights: dict[str, float] | None = None,
) -> tuple[str, ThemeWeights, dict[str, float]]:
    """Start from a preset, then apply any custom theme weights and indicator multipliers.

    Preset and theme names are matched leniently (case, labels like "Schools & childcare",
    common words like "crime" or "nightlife"), since models don't always use the ids.
    """
    name = match_preset(store, preset) if preset else store.default_preset
    base = store.presets[name]
    themes = {**base.themes, **match_themes(store, theme_weights)}
    unknown = set(themes) - set(store.themes)
    if unknown:
        raise ValueError(f"Unknown themes {sorted(unknown)}; themes are {sorted(store.themes)}")
    given: dict[str, float] = {}
    for key, mult in (indicator_weights or {}).items():
        ind = match_indicator(store, key)
        if ind is None:
            raise ValueError(f"Unknown indicator {key!r}; the ids are listed at /api/v1/indicators")
        if ind not in scored_ids(store):
            raise ValueError(
                f"{ind} is a context measure, not a scored indicator: it has no weight"
            )
        given[ind] = mult
    multipliers = {**base.indicators, **given}
    if theme_weights or indicator_weights:
        name = f"{name} (adjusted)"
    return name, themes, multipliers


def scores_for(store: Store, themes: ThemeWeights, multipliers: dict[str, float]) -> pl.DataFrame:
    """Per-LSOA theme scores, overall and percentiles (across the build, within the
    nation and within the urban/rural class) for these weights.

    Computing every LSOA takes a few milliseconds; results are cached on the store per
    weighting, since a conversation reuses the same few.
    """
    key = (tuple(sorted(themes.items())), tuple(sorted(multipliers.items())))
    cache = store.score_cache
    if key in cache:
        cache[key] = cache.pop(key)  # most recently used last
        return cache[key]
    while len(cache) >= MAX_CACHED:
        cache.pop(next(iter(cache)))
    scored = [(i.id, i.theme, i.weight) for i in store.scored]
    out = score_lsoas(
        store.features,
        scored,
        themes,
        multipliers,
        group=["nation", "ruc_class"],
        applicable=store.applicable,
        theme_gaps=store.theme_gaps,
    )
    # It makes no column for a theme without a weighted measure, and a ranking and a comparison
    # read every theme's (#505): empty then, as where a nation lacks the theme
    out = out.with_columns(
        pl.lit(0.0 if part == "theme_coverage" else None, dtype=pl.Float64).alias(f"{part}__{t}")
        for t in store.themes
        if f"theme__{t}" not in out.columns
        for part in ("theme", "theme_pct", "theme_pct_nation", "theme_pct_ruc_class",
                     "theme_coverage")
    )  # fmt: skip
    # A nation whose data is thinner compares its areas among themselves (#147)
    out = headline_within(out, store.features["nation"], store.headline_rules)
    # Float32 halves the cache: scores are read to one decimal, percentiles to a whole number
    out = out.with_columns(pl.col(pl.Float64).cast(pl.Float32))
    cache[key] = pl.concat([store.features.select("lsoa21cd"), out], how="horizontal")
    return cache[key]
