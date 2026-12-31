"""What a ranking can be limited by, and where the limit lies when nobody gave one (#489).

``DEFAULTS`` is the one table of what "near", "quiet" or "leafy" means: the assistant, the API,
MCP and the page (through ``/api/v1/indicators`` and ``/api/v1/presets``) all take a limit from
it. Every measure of the catalogue is in it or in ``NOT_CONDITIONS``, and a test fails when a
new one is in neither.
"""

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field

import numpy as np
import polars as pl
from rapidfuzz import fuzz

from lix_api.models import (
    Condition,
    DefaultLimit,
    Measured,
    Miss,
    NearMiss,
    NotChecked,
    NotCheckedReason,
    RankFilter,
)
from lix_api.services.measures import measured
from lix_api.services.scoring import (
    INDICATOR_WORDS,
    THEME_WORDS,
    _match,
    _plain,
    area_score,
    figure,
    figure_of,
    match_theme,
)
from lix_api.store import Store


@dataclass(frozen=True)
class Default:
    """A limit for a measure without one. ``why``: what a person means by it. ``by_nation``:
    the figure for a ranking inside one nation, where the general one would pass every area
    of it or none."""

    why: str
    at_most: float | None = None
    at_least: float | None = None
    by_nation: Mapping[str, float] = field(default_factory=dict)


# "Near", for what people walk to: the 1.2 km in a straight line that `everyday_services`
# takes for a walk of 15 minutes
WALK_M = 1200
WALK = "a walk of about 15 minutes"
# The share of an area's people who live in small areas that count as urban
URBAN = "urban_share"

# An index from 0 to 1 is log(1 + n) / log(1 + cap), where n counts the places around, each
# worth 1 at the door and 0.14 at the edge of the circle: the limits below say what n is
DEFAULTS: dict[str, Default] = {
    "overall": Default("above the middle of the build, 59", at_least=60),
    URBAN: Default("in a town or a city: half its people or more", at_least=50),
    # Safety
    "theme:safety": Default("above the middle of every nation but Ireland", at_least=60),
    "indicator:crime_violence": Default(
        "low for England and Wales, whose middle is 28 and 34; Ireland's stations count another "
        "way, and its middle is 3", at_most=20, by_nation={"I": 3},
    ),
    "indicator:crime_burglary": Default("two thirds of England's middle, 3.2", at_most=2),
    "indicator:crime_asb": Default("two thirds of England's middle, 12", at_most=8),
    "indicator:crime_theft": Default("half of England's middle, 6", at_most=3),
    "indicator:crime_damage_disorder": Default("three quarters of England's, 11", at_most=8),
    "indicator:road_danger": Default("a serious collision every other year or fewer", at_most=0.5),
    "indicator:recorded_crime": Default("under Scotland's middle, 23", at_most=20),
    # Environment
    "theme:environment": Default("most areas have 65 or more: 75 is a clean and green one",
                                 at_least=75),
    "indicator:no2": Default("the WHO's guideline for a year", at_most=10),
    "indicator:pm25": Default(
        "the WHO's guideline for a year; under 3% of England meets it, so 6 there",
        at_most=5, by_nation={"E": 6},
    ),
    "indicator:green_space_access": Default("two park entrances near the door", at_least=0.5),
    "indicator:play_spaces": Default("a play area near the door", at_least=0.4),
    "indicator:allotment_distance": Default(WALK, at_most=WALK_M),
    "indicator:radon_potential": Default("next to no home in a radon area", at_most=1),
    "indicator:flood_risk": Default(
        "one home in 20, the middle of England; Scotland's maps take in rarer floods, and its "
        "middle is 11", at_most=5, by_nation={"S": 10},
    ),
    "indicator:flood_rivers_sea": Default("one home in 100", at_most=1),
    "indicator:noise_exposure": Default("one home in ten on a loud road or line", at_most=10),
    "indicator:road_rail_noise": Default("one home in ten", at_most=10),
    "indicator:aircraft_noise": Default("no home under a flight path", at_most=0),
    "indicator:industrial_noise": Default("no home beside a loud works", at_most=0),
    "indicator:night_noise": Default("one home in ten", at_most=10),
    "indicator:coast_distance": Default("near the sea: a short drive or a cycle ride", at_most=5),
    "indicator:sealed_surface": Default("less than a third built over", at_most=30),
    "indicator:protected_nature": Default("a reserve of 20 hectares in reach", at_least=20),
    "indicator:hilliness": Default("flat: a slope of 1 in 20 is where a path becomes a ramp",
                                   at_most=5),
    "indicator:elevation": Default("low ground", at_most=100),
    "indicator:storm_overflow_spills": Default("a day of the year in all", at_most=24),
    "indicator:bathing_water_distance": Default("near a beach: a drive of a quarter of an hour",
                                                at_most=10),
    "indicator:bathing_water_class": Default("3 is Good", at_least=3),
    "indicator:river_status": Default("4 is Good, and most homes have a Good one", at_least=3.5),
    "indicator:tree_canopy": Default("leafy: the middle of England", at_least=30),
    "indicator:light_pollution": Default("the darkest tenth of England", at_most=2),
    # Health
    "theme:health": Default("the middle of England", at_least=80),
    "indicator:hospital_ae_distance": Default("a drive of about 20 minutes", at_most=10_000),
    "indicator:hospital_distance": Default("a drive of about ten minutes", at_most=5_000),
    "indicator:gp_distance": Default(WALK, at_most=WALK_M),
    "indicator:patients_per_gp": Default("a quarter of England has so few", at_most=2_000),
    "indicator:gp_list_size": Default("the middle of Scotland", at_most=8_000),
    "indicator:gp_quality": Default("0.75 is Good", at_least=0.75),
    "indicator:care_homes": Default("a choice of them: half of England has it", at_least=0.95),
    "indicator:pharmacy_distance": Default(WALK, at_most=WALK_M),
    "indicator:dentist_distance": Default(WALK, at_most=WALK_M),
    # Education
    "theme:education": Default("above the middle of every nation that is scored", at_least=60),
    "indicator:primary_school_quality": Default("rated Good (0.7), with middling results",
                                                at_least=0.62),
    "indicator:secondary_school_quality": Default(
        "in England rated Good (0.7), with middling results; in Scotland and Wales, which have "
        "no ratings, results better than those of 60% of the schools or of the councils",
        at_least=0.62, by_nation={"S": 0.6, "W": 0.6},
    ),
    "indicator:school_choice": Default("as good as two schools of each kind near the door",
                                       at_least=0.7),
    "indicator:primary_results": Default("above the middle of England, 63", at_least=65),
    "indicator:secondary_results": Default("a strong pass (grade 5) in every subject on average",
                                           at_least=50),
    "indicator:nursery_access": Default("one rated Good near the door", at_least=0.4),
    # Transport
    "theme:transport": Default("between the middles of England and Scotland", at_least=65),
    "indicator:connectivity_overall": Default("above the middle of England, 67", at_least=70),
    "indicator:connectivity_public_transport": Default("above the middle of England, 68",
                                                       at_least=70),
    "indicator:connectivity_walking": Default("above the middle of England, 64", at_least=65),
    "indicator:connectivity_cycling": Default("the middle of England", at_least=70),
    "indicator:cycle_infrastructure": Default("a kilometre in every square kilometre", at_least=1),
    "indicator:street_connectivity": Default("between the middles of England and Wales",
                                             at_least=150),
    "indicator:access_deprivation": Default("the better half of its nation", at_most=50),
    "indicator:station_distance": Default(WALK, at_most=WALK_M),
    "indicator:ev_charging": Default("one, and another when it is taken", at_least=2),
    "indicator:rail_service": Default("a station in use by some 300,000 a year near the door",
                                      at_least=0.1),
    "indicator:bus_frequency": Default("one every 15 minutes", at_least=4),
    "indicator:bus_access": Default("one every 15 minutes", at_least=4),
    "indicator:gigabit_broadband": Default("whichever home it is, as good as sure", at_least=95),
    "indicator:slow_broadband": Default("no home without", at_most=0),
    # Amenities
    "theme:amenities": Default("above the middle of every nation", at_least=60),
    "indicator:well_run_pubs": Default("one near the door", at_least=0.5),
    "indicator:food_and_drink": Default("one near the door, or a few within ten minutes",
                                        at_least=0.4),
    "indicator:supermarket_distance": Default(WALK, at_most=WALK_M),
    "indicator:everyday_services": Default("six of the seven for the typical home", at_least=85),
    "indicator:library_distance": Default(WALK, at_most=WALK_M),
    "indicator:post_office_distance": Default(WALK, at_most=WALK_M),
    "indicator:shops": Default("a parade of five near the door", at_least=0.5),
    "indicator:leisure": Default("one near the door", at_least=0.3),
    "indicator:leisure_facilities": Default("nearly the most that the index gives: two thirds of "
                                            "England has it", at_least=0.95),
    "indicator:swimming_pool_distance": Default("a cycle ride of ten minutes", at_most=2_000),
    "indicator:culture": Default("one near the door", at_least=0.5),
    "indicator:listed_buildings": Default("an old town's centre or a historic village",
                                          at_least=10),
    "indicator:fast_food": Default("less than one near the door", at_most=0.2),
    "indicator:gambling": Default("next to none within 800 m", at_most=0.05),
    # Housing
    "theme:housing": Default("above the middle of every nation", at_least=60),
    "indicator:house_price": Default("under the middle of the UK's neighbourhoods, £255,000",
                                     at_most=250_000),
    "indicator:price_change": Default("rising by more than the noise of a year's sales",
                                      at_least=3),
    "indicator:council_tax": Default(
        "under the middle of England, 2,441; Scotland's dearest is 1,816, so its own middle",
        at_most=2_300, by_nation={"S": 1_650},
    ),
    "indicator:domestic_rates": Default("under the middle of Northern Ireland, 1,117",
                                        at_most=1_000),
    "indicator:council_tax_typical": Default("under the middle of England, 2,173", at_most=2_000),
    "indicator:private_rent": Default("under the middle of England, £1,101", at_most=1_000),
    "indicator:new_builds": Default("one home in five", at_least=20),
    "indicator:period_homes": Default("nearly one home in three", at_least=30),
    "indicator:lower_band_homes": Default("half of the homes", at_least=50),
    # How many live there, which is about the place; who they are is not to be asked
    "indicator:population_density": Default("a village or a town's edge", at_most=2_000),
    # Climate
    "theme:climate": Default("milder and drier than most of Scotland and Northern Ireland",
                             at_least=60),
    "indicator:sunshine": Default(
        "over four hours a day; the sunnier quarter of Scotland has 1,400", at_least=1_500,
        by_nation={"S": 1_400, "N": 1_400},
    ),
    "indicator:wet_days": Default("under three days a week", at_most=150),
    "indicator:summer_warmth": Default(
        "an ordinary summer's day of 20 °C, which only England and Wales have; so 19 elsewhere",
        at_least=20, by_nation={"S": 19, "N": 19, "I": 19},
    ),
    "indicator:winter_mildness": Default("a night that rarely freezes", at_least=2),
    "indicator:rainfall_total": Default("the drier third of Ireland", at_most=1_000),
    "indicator:rainfall": Default("under the middle of Scotland, Wales and Ireland",
                                  at_most=1_000),
    "indicator:air_frost_days": Default("five weeks in all", at_most=35),
    "indicator:summer_days": Default(
        "ten days over 25 °C; the most in Scotland is 7 and in Northern Ireland 4",
        at_least=10, by_nation={"S": 3, "N": 2},
    ),
    "indicator:wind_speed": Default("a gentle breeze, below the middle of every nation but England",
                                    at_most=4),
    "indicator:snow_days": Default("a week in all", at_most=7),
    "indicator:future_hot_days": Default(
        "three days over 30 °C; no more than two are expected anywhere in Scotland", at_most=3,
        by_nation={"S": 0},
    ),
}  # fmt: skip

# Who lives in a place is no condition for it, whatever the question. Sorting by these and
# showing them stay as they are
_ABOUT_PEOPLE = (
    "theme:community", "income_deprivation", "employment_deprivation", "claimant_rate",
    "household_income", "pobal_deprivation", "health_deprivation", "life_expectancy",
    "good_health", "imd", "households_with_children", "aged_65_plus", "aged_20_34", "under_16",
    "students_share", "owner_occupied", "no_car", "sustainable_commute",
    "overcrowded_households", "persons_per_room", "price_to_income", "rent_to_income",
)  # fmt: skip
# Parts of the nations' deprivation indexes that are about the place. Each nation makes the
# score its own way (England's middle is 0, Scotland's 46), so a figure means nothing in two
_NO_SHARED_SCALE = ("iod_crime", "iod_outdoors", "housing_condition")
NOT_CONDITIONS: dict[str, NotCheckedReason] = {
    m if ":" in m else f"indicator:{m}": reason
    for measures, reason in ((_ABOUT_PEOPLE, "about_people"), (_NO_SHARED_SCALE, "no_shared_scale"))
    for m in measures
}

# Where a nation lacks a measure, what is closest to it, in this order. What the catalogue
# calls a substitute comes after these
INSTEAD: dict[str, tuple[str, ...]] = {
    "crime_damage_disorder": ("recorded_crime", "crime_violence"),
    "recorded_crime": ("crime_violence",),
    "iod_crime": ("theme:safety",),
    "iod_outdoors": ("pm25",),
    "road_rail_noise": ("noise_exposure",),
    "aircraft_noise": ("noise_exposure",),
    "industrial_noise": ("noise_exposure",),
    "storm_overflow_spills": ("river_status",),
    "patients_per_gp": ("gp_list_size", "gp_distance"),
    "gp_list_size": ("gp_distance",),
    "gp_quality": ("gp_distance",),
    "primary_school_quality": ("school_choice",),
    "secondary_school_quality": ("school_choice",),
    "primary_results": ("school_choice",),
    "secondary_results": ("secondary_school_quality", "school_choice"),
    "theme:education": ("school_choice",),
    "connectivity_public_transport": ("bus_frequency",),
    "connectivity_walking": ("everyday_services",),
    "connectivity_cycling": ("cycle_infrastructure",),
    "rail_service": ("station_distance",),
    # Buses are asked about, and the connectivity score is no answer about buses
    "bus_access": ("bus_frequency",),
    "slow_broadband": ("gigabit_broadband",),
    "leisure_facilities": ("leisure",),
    "swimming_pool_distance": ("leisure",),
    "council_tax_typical": ("council_tax", "domestic_rates"),
    "private_rent": ("house_price",),
    "period_homes": ("listed_buildings",),
    "lower_band_homes": ("house_price",),
    "price_to_income": ("house_price",),
    "rent_to_income": ("private_rent", "house_price"),
    "population_density": ("sealed_surface",),
    "rainfall_total": ("rainfall",),
    "air_frost_days": ("winter_mildness",),
    "snow_days": ("winter_mildness",),
    "summer_days": ("summer_warmth",),
}

# What a word means as a condition. In a weighting "station" is how busy the trains are and
# "bus" the connectivity score, for only scored measures have a weight; "near a station" is a
# distance, and buses are counted in every nation
WORDS = {
    **dict.fromkeys(("train", "trains", "rail", "railway", "station", "train station",
                     "railway station", "tram", "metro"), "station_distance"),
    **dict.fromkeys(("bus", "buses", "bus service", "bus stop", "public transport"),
                    "bus_frequency"),
    **dict.fromkeys(("sea", "the sea", "seaside", "coast", "the coast"), "coast_distance"),
    **dict.fromkeys(("beach", "beaches"), "bathing_water_distance"),
    **dict.fromkeys(("slope", "slopes"), "hilliness"),
    "wind": "wind_speed",
    # In every nation, which the wet days are not
    "rain": "rainfall",
    **dict.fromkeys(("rent", "rents", "renting"), "private_rent"),
    **dict.fromkeys(("price", "prices"), "house_price"),
    **dict.fromkeys(("cycling", "cycle lanes", "cycle paths", "bike lanes"),
                    "cycle_infrastructure"),
    **dict.fromkeys(("walkable", "walkability"), "everyday_services"),
    **dict.fromkeys(("playground", "playgrounds"), "play_spaces"),
    **dict.fromkeys(("allotment", "allotments"), "allotment_distance"),
    **dict.fromkeys(("library", "libraries"), "library_distance"),
    "post office": "post_office_distance",
    "swimming pool": "swimming_pool_distance",
    **dict.fromkeys(("planes", "aircraft", "flight path"), "aircraft_noise"),
    "snow": "snow_days",
    **dict.fromkeys(("dark skies", "stars"), "light_pollution"),
    "radon": "radon_potential",
    # Asked for, and no condition: the reply is that, and not that there is no such measure
    **dict.fromkeys(("students", "student"), "students_share"),
    **dict.fromkeys(("children", "families", "kids"), "households_with_children"),
    **dict.fromkeys(("elderly", "pensioners", "retired people", "older people"), "aged_65_plus"),
    **dict.fromkeys(("young people", "young professionals"), "aged_20_34"),
    **dict.fromkeys(("income", "wealthy", "affluent", "rich"), "household_income"),
    **dict.fromkeys(("unemployment", "benefits"), "claimant_rate"),
    "deprivation": "imd",
}  # fmt: skip


@dataclass(frozen=True)
class Ends:
    """The words for the two ends of a measure. "Hills" took the limit for "flat", at most 5%,
    and listed flat places. ``usual``: the end that ``DEFAULTS`` has a limit for; ``other``:
    the opposite one, with ``limit``."""

    usual: tuple[str, ...]
    other: tuple[str, ...]
    limit: Default


ENDS: dict[str, Ends] = {
    URBAN: Ends(
        ("urban", "city", "cities"), ("rural", "countryside", "the countryside"),
        Default("in the country or a village: half its people or more", at_most=50),
    ),
    "indicator:hilliness": Ends(
        ("flat",), ("hilly", "hills", "steep"),
        Default("proper hills: a slope of 1 in 12, which one neighbourhood in ten has, and "
                "nearly half of them in Wales", at_least=8),
    ),
    "indicator:noise_exposure": Ends(
        ("quiet", "peaceful"), ("noisy", "loud"),
        Default("one home in five on a loud road or line", at_least=20),
    ),
    "indicator:rainfall": Ends(
        ("dry", "drier"), ("wet", "wetter", "rainy"),
        Default("a fifth of Scotland and half of Wales have it; a sixth of England has 900",
                at_least=1_200, by_nation={"E": 900}),
    ),
    "indicator:wind_speed": Ends(
        ("sheltered", "calm"), ("windy", "windswept"),
        Default("a tenth of England's neighbourhoods and three in ten of Scotland's", at_least=5),
    ),
    "indicator:snow_days": Ends(
        (), ("snowy",), Default("a tenth of England and two fifths of Scotland", at_least=10),
    ),
    "indicator:house_price": Ends(
        ("cheap", "cheaper", "affordable", "budget"), ("expensive", "pricey"),
        Default("the dearer quarter of England, and the dearest tenth of the other nations",
                at_least=400_000, by_nation={"S": 300_000, "W": 320_000, "N": 230_000}),
    ),
}  # fmt: skip
_ENDED = {w: (m, False) for m, e in ENDS.items() for w in e.usual}
_ENDED |= {w: (m, True) for m, e in ENDS.items() for w in e.other}
# What a word on its own means as a condition
_MEANS = {w: f"indicator:{i}" for w, i in (INDICATOR_WORDS | WORDS).items()}
_MEANS |= {w: m for w, (m, _) in _ENDED.items()}

# Around such a word in "proper hills nearby" and "nowhere too hilly"
_CLOSE = frozenset("near nearby close by to around".split())
_ROUND_IT = _CLOSE | frozenset(
    "a an the in of some more very really proper quite fairly pretty reasonably good decent "
    "somewhere area areas place places".split()
)
_NOT = frozenset("no not nowhere never without too less low little few fewer".split())

# How much of a name that is no measure's is said back
MAX_NAME = 80
# How like an unknown name a measure's name has to be, 0 to 100, to be offered in its place
LIKE_ENOUGH = 85
# Fewer areas than this meet every condition: the nearest misses are given, as many at most
FEW = 3


def _named(measure: str) -> str:
    return measure if ":" in measure else f"indicator:{measure}"


def default_limit(measure: str) -> DefaultLimit | None:
    """The default for a measure ("indicator:<id>" or "theme:<id>") as the catalogue gives it."""
    d = DEFAULTS.get(measure)
    return d and DefaultLimit(at_most=d.at_most, at_least=d.at_least, by_nation=dict(d.by_nation))


def _kind_and_name(asked: str) -> tuple[str, str]:
    kind, _, ident = asked.partition(":")
    kind = kind.strip().lower()
    return (kind, ident.strip()) if kind in ("theme", "indicator") else ("", asked.strip())


def match_measure(store: Store, asked: str) -> str | None:
    """ "indicator:<id>", "theme:<id>" or "overall" for what a caller calls it: as ``sort_by`` is
    matched, but for a word that is a theme's and one measure's as well. "Flooding" has a figure
    and a limit in it, and the environment's score says nothing of either."""
    kind, ident = _kind_and_name(asked)
    plain = _plain(ident)
    if plain in ("overall", "score", "overall score"):
        return "overall"
    if plain in ("urban share", "residents in urban areas") or _MEANS.get(plain) == URBAN:
        return URBAN
    labels = {t: spec.label for t, spec in store.themes.items()}
    theme = match_theme(store, ident)
    if theme and (kind == "theme" or (not kind and _match(ident, store.themes, {}, labels))):
        return f"theme:{theme}"
    labels = {i: spec.label for i, spec in store.indicators.items()}
    words = {w: m.partition(":")[2] for w, m in _MEANS.items()}
    if found := _match(ident, store.indicators, words, labels):
        return f"indicator:{found}"
    return theme and f"theme:{theme}"


def meant(store: Store, asked: str) -> tuple[str | None, bool]:
    """The measure of a condition, and whether the other end of it is meant than the one with
    the usual limit: "hills" and "flat" are both about the slope. The words come from people,
    so "proper hills nearby" and "nowhere too hilly" are read too."""
    name = _plain(_kind_and_name(asked)[1])
    if found := match_measure(store, asked):
        return found, _ENDED.get(name, (None, False)) == (found, True)
    said = name.split()
    word = " ".join(w for w in said if w not in _ROUND_IT | _NOT)
    found = match_measure(store, word)
    measure, other = _ENDED.get(word, (None, False))
    # "Near a city" is another wish than one for the city
    if not found or (found == URBAN and not _CLOSE.isdisjoint(said)):
        return None, False
    if _NOT.isdisjoint(said):
        return found, other
    if measure:
        return found, not other
    # "No flooding" and "less noise" ask for what the usual limit gives; "no station" does not
    d = DEFAULTS.get(found)
    distance = found.startswith("indicator:") and _facts(store, found)["unit"] in ("metres", "km")
    avoided = word == "crime" or (d and d.at_most is not None and not distance)
    return (found, False) if avoided else (None, False)


def column_of(measure: str) -> str:
    """The column of a small area's own figure."""
    kind, _, ident = measure.partition(":")
    return {"theme": f"theme__{ident}", "indicator": f"raw__{ident}"}.get(kind, kind)


def _facts(store: Store, measure: str) -> dict:
    if measure == URBAN:
        return {"measure": URBAN, "label": "Residents in urban areas", "unit": "%"}
    return measured(measure, store.indicators, {t: s.label for t, s in store.themes.items()})


def _nations_with(store: Store, measure: str) -> set[str]:
    """The nations that have open data for a measure, context ones too."""
    active = set(store.geography.get("active") or store.nation_names)
    kind, _, ident = measure.partition(":")
    if kind == "theme":
        return {n for n in active if ident not in store.theme_gaps.get(n, [])}
    if kind == "indicator":
        return active & set(store.indicators[ident].coverage or [])
    return active


def _exists(store: Store, measure: str) -> bool:
    """Whether the pack has the measure, and it can be a condition."""
    kind, _, ident = measure.partition(":")
    known = {"theme": store.themes, "indicator": store.indicators}.get(kind, {})
    return measure in DEFAULTS and ident in known


def _instead(store: Store, measure: str, nations: set[str]) -> Measured | None:
    """The closest measure to one that ``nations`` lack, or that is no condition."""
    kind, _, ident = measure.partition(":")
    substitutes = [
        s.id
        for s in store.scored
        if kind == "indicator"
        and (ident in s.substitute_for or s.id in store.indicators[ident].substitute_for)
    ]
    short = ident if kind == "indicator" else measure
    chain = [_named(m) for m in (*INSTEAD.get(short, ()), *substitutes)]
    has = {m: _nations_with(store, m) & nations for m in chain if _exists(store, m)}
    # One that all of them have, before one that some have
    best = max(has, key=lambda m: len(has[m]), default=None)
    return Measured(**_facts(store, best)) if best and has[best] else None


def _like(store: Store, asked: str, nations: set[str]) -> Measured | None:
    """The closest measure to a name that is none: "distance to the station" has a word in it
    that means one, and "gp_distnace" is a slip."""

    def usable(measure: str) -> bool:
        return _exists(store, measure) and bool(_nations_with(store, measure) & nations)

    asked = _plain(asked)
    # Not one that means the other end: the measure alone would be taken for its usual one
    words = {w: f"theme:{t}" for w, t in THEME_WORDS.items()} | _MEANS
    words = {w: m for w, m in words.items() if not _ENDED.get(w, (m, False))[1]}
    said = [w for w, m in words.items() if f" {w} " in f" {asked} " and usable(m)]
    if said:
        # "Cheap rent" is about the rent
        word = max(said, key=lambda w: (w not in _ENDED, len(w)))
        return Measured(**_facts(store, words[word]))
    names = (
        (fuzz.ratio(asked, _plain(name)), measure)
        for measure in DEFAULTS
        if usable(measure)
        for name in (measure.partition(":")[2], _facts(store, measure)["label"])
    )
    score, measure = max(names, default=(0, ""))
    return Measured(**_facts(store, measure)) if score >= LIKE_ENOUGH else None


@dataclass
class Asked:
    """One thing that a ranking was asked to hold its areas against, or only to show."""

    asked: str
    measure: str | None
    limited: bool
    at_most: float | None = None
    at_least: float | None = None
    # Without a limit: the one for the measure's other end is meant ("hills", not "flat")
    other_end: bool = False


def read(
    store: Store,
    conditions: Iterable[Condition | dict] | None,
    also_show: Iterable[str] | None,
    max_price: float | None = None,
    minimums: Mapping[str, float] | None = None,
    urban: bool | None = None,
) -> list[Asked]:
    """What a ranking was asked, with the measure each name means. The three older ways to
    limit one (a price cap, minimum theme scores, urban or rural) are conditions like the
    others."""
    out = []
    if max_price is not None:
        out.append(Asked("max_median_price", "indicator:house_price", True, at_most=max_price))
    for theme, minimum in (minimums or {}).items():
        found = match_theme(store, theme)
        out.append(Asked(theme, found and f"theme:{found}", True, at_least=float(minimum)))
    if urban is not None:
        # An area is urban as a whole when half its people live in urban small areas; a
        # small area is all of it one or the other
        half = {"at_least": 50} if urban else {"at_most": 50}
        out.append(Asked("urban", URBAN, True, **half))
    for given in conditions or ():
        c = Condition.model_validate(given)
        measure, other_end = meant(store, c.measure)
        out.append(Asked(c.measure, measure, True, c.at_most, c.at_least, other_end))
    return out + [Asked(name, match_measure(store, name), False) for name in also_show or ()]


@dataclass
class Checked:
    """What a ranking holds its areas against: the filters that can be applied, the measures to
    show beside each area, and what could not be."""

    filters: list[RankFilter]
    shown: list[Measured]
    not_checked: list[NotChecked]


def _why_not(
    store: Store, a: Asked, df: pl.DataFrame, nations: set[str]
) -> NotCheckedReason | None:
    if a.measure is None:
        return "unknown_measure"
    if a.limited and a.measure not in DEFAULTS:
        # A measure of a newer pack, which this release knows no limit for
        return NOT_CONDITIONS.get(a.measure, "unknown_measure")
    if df.height and df[column_of(a.measure)].null_count() == df.height:
        return "no_figure" if _nations_with(store, a.measure) & nations else "not_in_nation"
    return None


def check(store: Store, asked: Sequence[Asked], df: pl.DataFrame) -> Checked:
    """What of ``asked`` can be applied to ``df``, the small areas of a ranking's scope. One
    that can't neither fails the ranking nor empties it: it is said, with the reason and the
    closest measure that would do."""
    nations = set(df["nation"].unique().to_list())
    filters: dict[str, RankFilter] = {}
    shown: dict[str, Measured] = {}
    left: dict[str, NotChecked] = {}
    for a in asked:
        if reason := _why_not(store, a, df, nations):
            if a.measure is None:
                facts, instead = {"label": a.asked[:MAX_NAME]}, _like(store, a.asked, nations)
            else:
                facts = _facts(store, a.measure)
                instead = _instead(store, a.measure, nations) if reason != "no_figure" else None
            left.setdefault(a.measure or a.asked.lower(), NotChecked(
                asked=a.asked[:MAX_NAME], measure=a.measure, label=facts["label"], reason=reason,
                nations=sorted(nations) if reason == "not_in_nation" else [], instead=instead,
            ))  # fmt: skip
        elif a.limited:
            _add(store, filters, a, nations)
        else:
            shown.setdefault(a.measure, Measured(**_facts(store, a.measure)))
    first = {m: Measured(**f.model_dump(include=set(Measured.model_fields)))
             for m, f in filters.items()}  # fmt: skip
    return Checked(list(filters.values()), list((first | shown).values()), list(left.values()))


def _add(store: Store, filters: dict[str, RankFilter], a: Asked, nations: set[str]) -> None:
    """Two conditions on one measure are one, with the tighter of their limits; a limit that
    somebody gave takes the place of the default."""
    given = a.at_most is not None or a.at_least is not None
    f = filters.get(a.measure)
    if f and not given and not f.by_default:
        return
    limits = {"at_most": a.at_most, "at_least": a.at_least}
    if not given:
        default = ENDS[a.measure].limit if a.other_end else DEFAULTS[a.measure]
        limits = _limits_in(default, nations & _nations_with(store, a.measure))
    if not f or (f.by_default and given):
        filters[a.measure] = RankFilter(
            **_facts(store, a.measure), **limits, by_default=not given, missing=0
        )
        return
    for side, tighter in (("at_most", min), ("at_least", max)):
        both = [v for v in (getattr(f, side), limits.get(side)) if v is not None]
        setattr(f, side, tighter(both) if both else None)


def _limits_in(d: Default, nations: set[str]) -> dict[str, float]:
    """The default for a ranking of areas in ``nations``. In several there is one limit for
    all, the general one: it is printed as one figure."""
    side = "at_most" if d.at_most is not None else "at_least"
    general = getattr(d, side)
    here = {d.by_nation.get(n, general) for n in nations}
    return {side: here.pop() if len(here) == 1 else general}


def seen(measure: str, small: bool | pl.Expr) -> pl.Expr:
    """An area's figure for a measure as a result prints it (``figure``, ``area_score``), so
    that what is listed under a limit reads as under it. ``small``: it is one small area."""
    column = pl.col(column_of(measure)).cast(pl.Float64)
    if measure.startswith("indicator:"):
        return figure_of(column)
    return pl.when(small).then(column.round(1)).otherwise(column.round(2))


def value_in(store: Store, measure: str, row: dict) -> float | None:
    """The same figure of one row."""
    v = row[column_of(measure)]
    return figure(v) if measure.startswith("indicator:") else area_score(store, row["code"], v)


def _meets(f: RankFilter, value: pl.Expr) -> pl.Expr:
    """Whether a figure is inside a filter's limits; false where there is no figure."""
    inside = value.is_not_null()
    if f.at_most is not None:
        inside &= value <= f.at_most
    if f.at_least is not None:
        inside &= value >= f.at_least
    return inside.fill_null(False)


def of_the_parts(checked: Checked) -> list[pl.Expr]:
    """For the group-by that makes larger areas: of each measure shown, the small areas with a
    figure and those that meet its limit."""
    limits = {f.measure: f for f in checked.filters}
    out = []
    for m in (s.measure for s in checked.shown):
        out.append(pl.col(column_of(m)).is_not_null().sum().alias(f"parts__{m}"))
        if m in limits:
            out.append(_meets(limits[m], seen(m, True)).sum().alias(f"parts_met__{m}"))
    return out


def apply(checked: Checked, df: pl.DataFrame) -> pl.DataFrame:
    """The areas of ``df`` that meet every filter. Each filter counts, over all of them, those
    that meet it and those without a figure, so what it says does not depend on the others."""
    if not checked.filters:
        return df
    tests = df.select(
        _meets(f, seen(f.measure, pl.col("small"))).alias(f.measure) for f in checked.filters
    )
    for f in checked.filters:
        f.met = int(tests[f.measure].sum())
        f.missing = df[column_of(f.measure)].null_count()
    return df.filter(tests.select(pl.all_horizontal(pl.all())).to_series())


def _score_at(store: Store, measure: str, values: np.ndarray, nation: str | None) -> np.ndarray:
    """Figures of a measure on its own 0–100 score, read off the small areas' pairs of the
    two. ``nation``: of a measure that is ranked within one."""
    kind, _, ident = measure.partition(":")
    if kind != "indicator":
        return values
    raw, score = f"raw__{ident}", f"n__{ident}"
    pairs = store.features.lazy()
    if nation:
        pairs = pairs.filter(pl.col("nation") == nation)
    pairs = pairs.select(raw, score).drop_nulls().sort(raw).collect()
    return np.interp(values, pairs[raw].to_numpy(), pairs[score].to_numpy())


def _gaps(store: Store, f: RankFilter, areas: pl.DataFrame) -> tuple[np.ndarray, np.ndarray]:
    """How far each area is outside a filter's limit: on the measure's 0–100 score, and as a
    share of the figures, for where the score is level (every doctor within 1 km has 100)."""
    values = areas[f.measure].to_numpy()
    score, share = np.zeros(len(values)), np.zeros(len(values))
    kind, _, ident = f.measure.partition(":")
    own_scale = kind == "indicator" and store.indicators[ident].benchmark == "nation"
    nation = areas["nation"].to_numpy()
    for limit, outside in ((f.at_most, np.greater), (f.at_least, np.less)):
        if limit is None:
            continue
        for n in sorted(set(nation)) if own_scale else [None]:
            these = outside(values, limit) & ((nation == n) if n else True)
            if not these.any():
                continue
            at = _score_at(store, f.measure, np.append(values[these], limit), n)
            score[these] = np.abs(at[:-1] - at[-1])
            share[these] = np.abs(values[these] - limit) / (np.abs(values[these]) + abs(limit))
    return score, share


def near_misses(store: Store, checked: Checked, df: pl.DataFrame, name_of) -> list[NearMiss]:
    """The areas of ``df`` that come closest to meeting every filter without doing so. One that
    has no figure for a filter is not known to be close. ``name_of``: a row's name."""
    filters = checked.filters
    areas = df.with_columns(seen(f.measure, pl.col("small")).alias(f.measure) for f in filters)
    areas = areas.drop_nulls([f.measure for f in filters])
    outside = areas.select((~_meets(f, pl.col(f.measure))).alias(f.measure) for f in filters)
    missed = outside.select(pl.sum_horizontal(pl.all())).to_series()
    gaps = [_gaps(store, f, areas) for f in filters]
    areas = areas.with_columns(
        missed.alias("missed"),
        pl.Series("gap", np.sum([g for g, _ in gaps], axis=0)),
        pl.Series("share", np.sum([s for _, s in gaps], axis=0)),
    ).filter(pl.col("missed") > 0)
    closest = areas.sort("missed", pl.col("gap").round(6), "share", "code").head(FEW)
    out = []
    for r in closest.iter_rows(named=True):
        misses = [
            Miss(measure=f.measure, value=value_in(store, f.measure, r))
            for f in filters
            if (f.at_most is not None and r[f.measure] > f.at_most)
            or (f.at_least is not None and r[f.measure] < f.at_least)
        ]
        out.append(NearMiss(
            code=r["code"], name=name_of(r), local_authority=r["lad_nm"], misses=misses,
            name_en=r["name_en"] if r["name_en"] != r["name"] else None,
        ))  # fmt: skip
    return out


def hardest(checked: Checked) -> str | None:
    """The filter that rules out the most on its own; of two alike, the one asked first."""
    return min(checked.filters, key=lambda f: f.met).measure if checked.filters else None


def not_checked_note(store: Store, left: Sequence[NotChecked]) -> str | None:
    """What could not be applied, for the reader of a result's note."""
    if not left:
        return None
    why = {
        "unknown_measure": "no measure has that name",
        "about_people": "it describes who lives there, which is no condition for a place; a list "
        "can be sorted by it, or show it",
        "no_shared_scale": "each nation makes this score its own way, so no limit holds; a list "
        "can be sorted by it, or show it",
        "no_figure": "no area here has a figure for it",
    }
    said = []
    for n in left:
        where = ", ".join(store.nation_names.get(c, c) for c in n.nations)
        because = why.get(n.reason) or f"no open data for it in {where}"
        close = (
            f"; the closest here is {n.instead.label} ({n.instead.measure})" if n.instead else ""
        )
        said.append(f"{n.label}: {because}{close}")
    return (
        f"Asked for and not checked, so the areas listed may or may not have it: say so. "
        f"{'. '.join(said)}"
    )


def council_note(store: Store, checked: Checked, df: pl.DataFrame, level: str) -> str | None:
    """Which of the measures shown are a council's one figure in every area of it. ``df``: the
    small areas."""
    if level == "lad":
        return None
    said = []
    for m in checked.shown:
        kind, _, ident = m.measure.partition(":")
        flag = f"q__{ident}"
        if kind != "indicator" or flag not in df.columns:
            continue
        # Of most areas of a nation: a few in Northern Ireland have their council's price for
        # want of sales of their own
        shares = df.filter(pl.col(f"raw__{ident}").is_not_null()).group_by("nation").agg(
            (pl.col(flag) == "broadcast_lad").mean().alias("whole")
        )  # fmt: skip
        whole = shares.filter(pl.col("whole") > 0.5)["nation"].sort().to_list()
        if whole:
            names = ", ".join(store.nation_names.get(n, n) for n in whole)
            said.append(m.label if len(whole) == shares.height else f"{m.label} (in {names})")
    if not said:
        return None
    return (
        f"Published for whole councils, so each area has its council's figure and not one of its "
        f"own: {'; '.join(said)}. Say so where you give it"
    )
