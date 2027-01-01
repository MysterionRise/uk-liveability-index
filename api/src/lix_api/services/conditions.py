"""What a ranking can be limited by, and where the limit lies when nobody gave one (#489).

``DEFAULTS`` is the one table of what "near", "quiet" or "leafy" means: the assistant, the API,
MCP and the page (through ``/api/v1/indicators`` and ``/api/v1/presets``) all take a limit from
it. Every measure of the catalogue is in it or in ``NOT_CONDITIONS``, and a test fails when a
new one is in neither.
"""

import re
import unicodedata
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from functools import lru_cache
from typing import Literal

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
    OneSide,
    RankFilter,
)
from lix_api.services.budget import PRIVATE_RENT
from lix_api.services.measures import SCORE, URBAN, in_unit, measured, on_a_scale
from lix_api.services.scoring import (
    ESTIMATED_NOTE,
    INDICATOR_WORDS,
    THEME_WORDS,
    ThemeWeights,
    _plain,
    area_score,
    estimated,
    figure,
    figure_of,
    match_theme,
    overall_excludes,
)
from lix_api.store import Store


@dataclass(frozen=True)
class Default:
    """A limit for a measure without one. ``why``: what a person means by it. ``by_nation``:
    the figure for a ranking inside one nation, where the general one would pass every area
    of it or none. ``beside_ireland``: Northern Ireland's own in a list of it and Ireland
    alone, where each is held to a limit of its own, for they count crime in two ways
    (``COUNTED_APART``)."""

    why: str
    at_most: float | None = None
    at_least: float | None = None
    by_nation: Mapping[str, float] = field(default_factory=dict)
    beside_ireland: float | None = None


# "Near", for what people walk to: the 1.2 km in a straight line that `everyday_services`
# takes for a walk of 15 minutes
WALK_M = 1200
WALK = "a walk of about 15 minutes"

# An index from 0 to 1 is log(1 + n) / log(1 + cap), where n counts the places around, each
# worth 1 at the door and 0.14 at the edge of the circle: the limits below say what n is
DEFAULTS: dict[str, Default] = {
    "overall": Default("above the middle of the build, 59", at_least=60),
    URBAN: Default("in a town or a city: half its people or more", at_least=50),
    # Safety
    "theme:safety": Default("above the middle of every nation but Ireland", at_least=60),
    "indicator:crime_violence": Default(
        "low for England and Wales, whose middle is 28 and 34; Ireland's stations count another "
        "way, and its middle is 3", at_most=20, by_nation={"I": 3}, beside_ireland=11,
    ),
    "indicator:crime_burglary": Default("two thirds of England's middle, 3.2; of Ireland's, 1.4",
                                        at_most=2, by_nation={"I": 1}, beside_ireland=0.7),
    "indicator:crime_asb": Default("two thirds of England's middle, 12; of Ireland's, 3.6, three "
                                   "quarters", at_most=8, by_nation={"I": 3}, beside_ireland=12),
    "indicator:crime_theft": Default("half of England's middle, 6, and of Ireland's, 11",
                                     at_most=3, by_nation={"I": 5}, beside_ireland=0.6),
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

# The measures of crime that are not one measure on the two sides of the Irish border. Around Newry
# a limit of 20 violent offences let 83 of 119 areas in Northern Ireland through and all 34 in
# Ireland (#612). Ireland's own limits are met by about as many of its small areas as the general
# ones by the UK's: 33% and 36%, 33% and 32%, 40% and 39%, 32% and 29%
COUNTED_APART = tuple(f"indicator:crime_{of}" for of in ("violence", "burglary", "asb", "theft"))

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

# The nations' deprivation indexes and their parts: each ranks or scores its own areas, and a place
# in one says nothing about a place in another (#644). The community score is made of them
OWN_INDEXES = frozenset(
    {"theme:community"}
    | {
        f"indicator:{of}"
        for of in (
            "imd", "income_deprivation", "employment_deprivation", "health_deprivation",
            "access_deprivation", *_NO_SHARED_SCALE,
        )
    }
)  # fmt: skip
# Nor does a list put two nations into one order by the charge for a Band D home, which is another
# home in each (``BAND_D``), nor by how prices have changed, which is over other years (#655), nor
# by what each judges by itself: the UK's ten best for secondary schools were all in Wales, and so
# were its ten worst, for every school of a council has one figure there (#666)
JUDGED_APART = frozenset(
    {"indicator:secondary_school_quality", "indicator:school_choice", "indicator:nursery_access"}
)
BAND_D_RATE, TYPICAL_BILL = "indicator:council_tax", "indicator:council_tax_typical"
PRICE_CHANGE = "indicator:price_change"
# What a budget is for, to buy or to rent
PRICES = ("indicator:house_price", PRIVATE_RENT)
# Why a list goes without the budget of the user's profile, or a part of it
OF_THE_BUDGET = {
    "budget_set_aside": "they ask for expensive places",
    "budget_not_asked": "they ask for something else",
    "budget_any_price": "it has places at any price",
}
# In pounds, and nobody is the cheaper by them: what the homes that an area has are charged, which
# are smaller in one than in another, and what people earn
NO_PRICES = frozenset({TYPICAL_BILL, "indicator:domestic_rates", "indicator:household_income"})
WITHIN_ONE = OWN_INDEXES | JUDGED_APART | {BAND_D_RATE, PRICE_CHANGE}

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

# What a word means as a condition, where a weighting takes it for something else or for nothing.
# There "station" is how busy the trains are and "bus" the connectivity score, for only scored
# measures have a weight; "near a station" is a distance, and buses are counted in every nation.
# "Rain" is the wet days there, and the rainfall here: Ireland has no count of wet days. Only a
# whole entry counts, see `match_measure`
WORDS = {
    **dict.fromkeys(("train", "trains", "rail", "railway", "station", "train station",
                     "railway station", "tram", "metro", "subway", "tube", "underground"),
                    "station_distance"),
    **dict.fromkeys(("bus", "buses", "bus service", "bus stop", "public transport"),
                    "bus_frequency"),
    **dict.fromkeys(("sea", "seaside", "coast"), "coast_distance"),
    **dict.fromkeys(("beach", "beaches"), "bathing_water_distance"),
    "wind": "wind_speed",
    "rain": "rainfall",
    "a and e": "hospital_ae_distance",
    **dict.fromkeys(("rent", "rents", "renting", "cheap rent"), "private_rent"),
    **dict.fromkeys(("price", "prices"), "house_price"),
    **dict.fromkeys(("cycling", "cycle lanes", "cycle paths", "bike lanes"),
                    "cycle_infrastructure"),
    **dict.fromkeys(("walkable", "walkability"), "everyday_services"),
    **dict.fromkeys(("playground", "playgrounds"), "play_spaces"),
    **dict.fromkeys(("allotment", "allotments"), "allotment_distance"),
    **dict.fromkeys(("library", "libraries"), "library_distance"),
    "post office": "post_office_distance",
    "swimming pool": "swimming_pool_distance",
    **dict.fromkeys(("gp surgery", "health centre", "medical centre"), "gp_distance"),
    **dict.fromkeys(("shop", "food shop"), "supermarket_distance"),
    **dict.fromkeys(("bars", "coffee shops"), "food_and_drink"),
    **dict.fromkeys(("busy roads", "traffic", "traffic noise"), "noise_exposure"),
    "pollution": "pm25",
    **dict.fromkeys(("takeaway", "takeaways"), "fast_food"),
    "betting shops": "gambling",
    **dict.fromkeys(("planes", "aircraft", "flight path"), "aircraft_noise"),
    "snow": "snow_days",
    **dict.fromkeys(("dark skies", "dark sky", "stars", "stargazing"), "light_pollution"),
    "radon": "radon_potential",
}  # fmt: skip
# Asked for, and no condition: the reply is that, and not that there is no such measure
PEOPLE = {
    **dict.fromkeys(("students", "student"), "students_share"),
    **dict.fromkeys(("children", "families", "kids"), "households_with_children"),
    **dict.fromkeys(("elderly", "pensioners", "retired", "retirees", "retired people",
                     "older people"), "aged_65_plus"),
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
        ("urban", "city", "cities"), ("rural", "countryside"),
        Default("in the country or a village: half its people or more", at_most=50),
    ),
    "indicator:hilliness": Ends(
        ("flat",), ("hilly", "hill", "hills", "steep", "mountains"),
        Default("proper hills: a slope of 1 in 12, which one neighbourhood in ten has, and "
                "nearly half of them in Wales", at_least=8),
    ),
    "indicator:noise_exposure": Ends(
        ("quiet", "peaceful"), ("noisy", "loud"),
        Default("one home in five on a loud road or line", at_least=20),
    ),
    "indicator:rainfall": Ends(
        ("dry", "drier", "dry weather"), ("wet", "wetter", "rainy"),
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
_MEANS = {w: f"indicator:{i}" for w, i in (INDICATOR_WORDS | WORDS | PEOPLE).items()}
_MEANS |= {w: m for w, (m, _) in _ENDED.items()}
_THEMES = {w: f"theme:{t}" for w, t in THEME_WORDS.items()}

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


def _fold(name: str) -> str:
    """A name to look up: in small letters, without accents, with one space between words. What
    else stands around a word stays, for it can turn the word round."""
    name = unicodedata.normalize("NFKD", name.replace("&", " and ").casefold())
    name = "".join(c for c in name if not unicodedata.combining(c))
    return re.sub(r"(?<=[^\W_])[\s_-]+(?=[^\W_])", " ", name.strip())


def _singular(name: str) -> str:
    for end, one in (("ies", "y"), ("ches", "ch"), ("shes", "sh"), ("ses", "s"), ("s", "")):
        if name.endswith(end) and len(name) > 3:
            return name if name.endswith(("ss", "us")) else name.removesuffix(end) + one
    return name


@lru_cache(maxsize=4)
def _names(store: Store) -> tuple[dict[str, str], dict[str, str]]:
    """The themes and the measures by the folded id and label, and by the label's words alone,
    as a model writes an id it has not seen ("schools_childcare", #337)."""
    return tuple(
        {
            name: f"{kind}:{ident}"
            for ident, spec in specs.items()
            for name in (_plain(_fold(spec.label)), _fold(spec.label), _fold(ident))
        }
        for kind, specs in (("theme", store.themes), ("indicator", store.indicators))
    )


def match_measure(store: Store, asked: str) -> str | None:
    """ "indicator:<id>", "theme:<id>" or "overall" for what a caller calls it: the id, the
    label, or one whole entry of the tables of words. "Quiet" is one and "quiet too" is none:
    each way of reading more than that turned some sentences round ("a few hills", "more rain"),
    and whoever reads sentences can give the id. A word that is a theme's and one measure's as
    well is the measure: "flooding" has a figure and a limit in it, and the environment's score
    says nothing of either."""
    kind, name = _kind_and_name(asked)
    name = _fold(name)
    if name in ("overall", "score", "overall score"):
        return "overall"
    if name in ("urban share", "residents in urban areas"):
        return URBAN
    themes, indicators = _names(store)
    tables = [indicators, _MEANS, themes, _THEMES]
    if kind != "indicator":
        tables = [themes, *([_THEMES] if kind else []), *tables]
    known = {URBAN, *themes.values(), *indicators.values()}
    for table in tables:
        if (found := table.get(name)) in known:
            return found
    # "Beach" and "beaches" are one word, but "flats" are homes and no flat ground
    one = _singular(name)
    for table in tables:
        for word, found in table.items():
            if word not in _ENDED and _singular(word) == one and found in known:
                return found
    return None


def _names_an_end(asked: str) -> bool:
    """Whether a condition is a word for one end of a measure, "cheap" or "hilly", and not a
    name of the measure. "Cheap rent" is the one of them that has no word for its other end."""
    return _fold(_kind_and_name(asked)[1]) in (*_ENDED, "cheap rent")


def _means_the_other_end(asked: str, measure: str | None) -> bool:
    """Whether a condition without a limit names the end that the usual limit is not for:
    "hills" and "flat" are both about the slope."""
    return _ENDED.get(_fold(_kind_and_name(asked)[1])) == (measure, True)


def end_wanted(measure: str) -> Literal["low", "high"] | None:
    """The end of a measure that people look for though nobody judges it: the nearer station and
    the more frequent bus. None where some want the one and some the other (hills, or none)."""
    limit = DEFAULTS.get(measure)
    if limit is None or measure in (*ENDS, "indicator:elevation", "indicator:population_density"):
        return None
    return "low" if limit.at_most is not None else "high"


def ends_of(measure: str, unit: str) -> tuple[str, str]:
    """How the lowest and the highest of a list of its figures are said."""
    if unit.startswith("£") and _named(measure) not in NO_PRICES:
        return "cheapest", "dearest"
    # A height is in metres too, and is no distance
    return ("nearest", "furthest") if measure.endswith("_distance") else ("lowest", "highest")


def what_to_sort_by(store: Store, asked: str) -> str | None:
    """What to sort by for a word that is a condition's and no measure's name, and what each
    direction lists first. "Hilly" itself is not taken: with "best" it came back as the flattest
    places, and with "worst" as the steepest. Of who lives there no measure is named: "wealthy"
    was answered with the one that lists the highest incomes first."""
    kind, _, ident = (match_measure(store, asked) or "").partition(":")
    if kind != "indicator":
        return None
    if NOT_CONDITIONS.get(f"{kind}:{ident}") == "about_people":
        return (
            f'"{asked.strip()[:MAX_NAME]}" is about who lives there, which is no reason to pick an '
            'area or to put one first: say so, and sort by "overall". Only for a question about '
            "the figure itself, with no other wish in it, take its id from list_indicators"
        )
    spec = store.indicators[ident]
    low, high = ends_of(ident, spec.unit)
    if (ends := ENDS.get(f"{kind}:{ident}")) and low == "lowest":
        low, high = (f"{end} ({words[0]})" if words else end
                     for end, words in ((low, ends.usual), (high, ends.other)))  # fmt: skip
    best, worst = (high, low) if spec.direction == "higher_better" else (low, high)
    return (
        f'"{asked.strip()[:MAX_NAME]}" is no name to sort by. Its measure is {kind}:{ident} '
        f'({spec.label}, {spec.unit}): direction "worst" lists the {worst} first, and "best" the '
        f"{best}"
    )


def column_of(measure: str) -> str:
    """The column of a small area's own figure."""
    kind, _, ident = measure.partition(":")
    return {"theme": f"theme__{ident}", "indicator": f"raw__{ident}"}.get(kind, kind)


# Its column, which a pack has as a yes or no of each small area
URBAN_COLUMN = (100 * pl.col("urban").cast(pl.Float64)).alias(URBAN)


def _facts(store: Store, measure: str) -> dict:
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


def _across_the_border(store: Store, measure: str, nations: set[str]) -> list[str]:
    """Of a measure of crime, and of the score that is made of them: the nations of ``nations``
    that have it, where Ireland is one of several. Empty for any other measure and scope."""
    if measure not in (*COUNTED_APART, "theme:safety"):
        return []
    here = _nations_with(store, measure) & nations
    return sorted(here) if "I" in here and len(here) > 1 else []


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
    that means one, and "gp_distnace" is a slip. It is only named, for the caller to set a limit
    on: which end "nowhere too hilly" means is not known here."""

    def usable(measure: str) -> bool:
        return _exists(store, measure) and bool(_nations_with(store, measure) & nations)

    asked = _plain(asked)
    words = _THEMES | _MEANS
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
    from_profile: bool = False  # the budget in how the user described themselves
    either: bool = False  # one of a budget to buy or to rent, of which an area needs one


def with_the_budget(
    store: Store, asked: Sequence[Asked], budget: Iterable[Condition | dict]
) -> list[Asked]:
    """``asked`` with the budget of the user's profile before it, so that every part of the answer
    names it first. A figure for the same measure in the question holds for that list, in place of
    the budget; "cheap" without one means what they can pay. Who would buy or rent has two, and an
    area needs one of them (#621); a question about one of the two is about that one alone. The
    budget's own figure, repeated as a condition, is the budget and nothing that was asked beside
    it: Leeds was held to the price and to the rent, and had no area left. Beside another figure
    for the other of the two it is still one of them: the price was dropped there without a word,
    and Kent had 14 areas by the rent alone, where 87 meet one or the other (#634). So are two new
    figures: "£250,000 or £1,200" had none of Manchester's 59, and 37 by the price alone."""
    own = read(store, budget, None)
    theirs = {(a.measure, a.at_most, a.at_least) for a in own}
    two = {a.measure for a in own}
    limited = [a for a in asked if a.limited]
    others = [a for a in limited if (a.measure, a.at_most, a.at_least) not in theirs]
    given = {a.measure for a in others if a.at_most is not None or a.at_least is not None}
    # With another figure for the same measure, the two are a range, or the tighter one holds
    repeated = {a.measure for a in limited if a not in others} - given
    if named := {a.measure for a in others} & two:
        named |= repeated
    own = [a for a in own if a.measure not in given and (not named or a.measure in named)]
    either = len(two) == 2 and named in (set(), two)
    asked = [a for a in asked if not (a.limited and a.measure in repeated and a not in others)]
    asked = [replace(a, either=either and a.measure in two) if a.limited else a for a in asked]
    return [replace(a, from_profile=True, either=either) for a in own] + asked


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
        measure = match_measure(store, c.measure)
        other_end = _means_the_other_end(c.measure, measure)
        out.append(Asked(c.measure, measure, True, c.at_most, c.at_least, other_end))
    return out + [Asked(name, match_measure(store, name), False) for name in also_show or ()]


def with_the_order(
    store: Store, asked: list[Asked], budget: Iterable[Condition | dict], sort_by: str
) -> tuple[list[Asked], bool]:
    """``asked`` with the budget of the user's profile, and whether the list is to be in the order
    of ``sort_by``. By who lives there it is only where the call has no condition: "where do
    most students live?" is about the figure, and what the user can pay has no part in it. With
    one it is a choice of places. "Near a station, under £250,000, without too many students" was
    in the order of the fewest students, who were no condition and so were not refused: the order
    is refused as a condition is, and stands with what was not checked."""
    measure = match_measure(store, sort_by)
    if NOT_CONDITIONS.get(measure) != "about_people":
        return with_the_budget(store, asked, budget), True
    if not any(a.limited for a in asked):
        return asked, True
    return [*with_the_budget(store, asked, budget), Asked(sort_by, measure, True)], False


def not_to_pick_by(
    store: Store,
    conditions: Sequence[Condition | dict],
    also_show: Iterable[str] | None,
    sort_by: str,
) -> list[str]:
    """``also_show`` without what the same call is refused as a condition or an order, for being
    about who lives there. With the figures beside the areas the assistant held them to it all the
    same: the one with the lowest share of students was recommended for that."""
    asked = [Condition.model_validate(c).measure for c in conditions]
    wishes = {match_measure(store, name) for name in (*asked, *([sort_by] if asked else ()))}
    refused = {m for m in wishes if NOT_CONDITIONS.get(m) == "about_people"}
    return [name for name in also_show or () if match_measure(store, name) not in refused]


@dataclass
class Checked:
    """What a ranking holds its areas against: the filters that can be applied, the measures to
    show beside each area, and what could not be."""

    filters: list[RankFilter]
    shown: list[Measured]
    not_checked: list[NotChecked]
    nations: set[str]  # of the areas in the scope
    # For a usual limit that no area meets, the figure that comes closest to it
    closest: dict[str, float] = field(default_factory=dict)
    either: int = 0  # the areas that meet one of the two filters that have `or_else`
    # The parts of the user's budget that have no figure here, by measure, for ``account`` to name
    lacking: dict[str, NotChecked] = field(default_factory=dict)
    # Why no area here has a figure for a part of it, whether this list was to be held to it or not
    blank: dict[str, NotCheckedReason] = field(default_factory=dict)
    apart: set[str] = field(default_factory=set)  # the parts that the question goes without

    def needs(self) -> list[list[RankFilter]]:
        """The filters by need: each is one by itself, but for the two that will do in place of
        each other."""
        out: dict[str, list[RankFilter]] = {}
        for f in self.filters:
            out.setdefault(min(f.measure, f.or_else or f.measure), []).append(f)
        return list(out.values())

    def met(self, need: list[RankFilter]) -> int:
        """How many areas meet a need, whatever the others do."""
        return self.either if need[1:] else need[0].met or 0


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


def one_side(
    store: Store, asked: Sequence[Asked], nations: set[str], home: str | None
) -> OneSide | None:
    """The side of the Irish border that a list is of, where somebody gave a number for a crime
    and the scope has areas on both. Each side counts crime its own way, and one number is of one
    of the counts. "Fewer than 10 violent crimes per 1,000 residents" was held to nobody, and the
    list had nothing to do with the wish (#626). ``home``: the nation of the place that a circle
    is drawn around. The number is in the terms of its side, and without a place in those of the
    UK's police."""
    for a in asked:
        given = a.at_most is not None or a.at_least is not None
        if given and a.measure in COUNTED_APART and _across_the_border(store, a.measure, nations):
            return OneSide(of="ireland" if home == "I" else "uk", why="crime")
    return None


def side_of_the_order(
    store: Store,
    sort_by: str,
    nations: set[str],
    weights: ThemeWeights,
    multipliers: dict[str, float],
) -> OneSide | None:
    """``one_side`` of a list without a place, for what it is sorted by. All of "the ten best
    neighbourhoods in the UK" were in Ireland, whose overall score leaves out schools and housing
    (#639). Ireland is ranked by itself wherever its score is made in another way; a list by
    the rain or the coast has all the nations."""
    if "I" not in nations or nations == {"I"}:
        return None
    if _across_the_border(store, sort_by, nations):
        return OneSide(of="uk", why="crime")
    if sort_by == "overall":
        without = overall_excludes(store, weights, multipliers, nations).get("I", [])
        return OneSide(of="uk", why="score", leaves_out=without)
    kind, _, theme = sort_by.partition(":")
    if kind == "theme" and _made_apart(store, theme, nations - {"I"}, multipliers):
        return OneSide(of="uk", why="score")
    return None


def _made_of(store: Store, theme: str, nation: str, multipliers: dict[str, float]) -> list[str]:
    """The measures that a nation's score for a theme is made of under these weights."""
    if theme in store.theme_gaps.get(nation, []):
        return []
    return [
        i.id
        for i in store.scored
        if i.theme == theme
        and nation in store.applicable.get(i.id, [])
        and multipliers.get(i.id, 1) > 0
    ]


def _made_apart(store: Store, theme: str, uk: set[str], multipliers: dict[str, float]) -> bool:
    """Whether Ireland makes a theme's score, if it has one, from other figures than any of the
    nations ``uk``. Its health score is made of four distances, as Wales's is, and England's of
    those and of two figures about the doctors: the ten best were all in Ireland."""
    here = _made_of(store, theme, "I", multipliers)
    return bool(here) and any(here != _made_of(store, theme, n, multipliers) for n in uk)


def not_in_every_nation(
    store: Store, sort_by: str, nations: Iterable[str], multipliers: dict[str, float]
) -> dict[str, list[str]]:
    """Of a list by a theme's score that is of several nations: the measures that not every one of
    them has in it, with the nations that do. The ten best in the UK for health were all in
    Northern Ireland, whose score has no figure about the doctors, and England's has two (#644)."""
    kind, _, theme = sort_by.partition(":")
    if kind != "theme":
        return {}
    made = {n: of for n in nations if (of := _made_of(store, theme, n, multipliers))}
    counted: dict[str, list[str]] = {}
    for nation, of in made.items():
        for measure in of:
            counted.setdefault(measure, []).append(nation)
    ids = [i.id for i in store.scored if i.id in counted]
    return {f"indicator:{i}": counted[i] for i in ids if len(counted[i]) < len(made)}


def own_in_each(
    store: Store, sort_by: str, nations: Iterable[str], multipliers: dict[str, float]
) -> list[str]:
    """Of such a list: the measures that every one of them has in the score, each made or judged
    in its own way. Housing over Great Britain has three indexes of the condition of the homes, and
    nothing said so (#655). Nor was it said of the schools: of England and Wales the ten best by
    that score were in England, and the ten worst in Wales (#672)."""
    kind, _, theme = sort_by.partition(":")
    if kind != "theme":
        return []
    made = [of for n in nations if (of := _made_of(store, theme, n, multipliers))]
    return [
        f"indicator:{i.id}"
        for i in store.scored
        if len(made) > 1
        and f"indicator:{i.id}" in OWN_INDEXES | JUDGED_APART
        and all(i.id in of for of in made)
    ]


def not_alike_note(
    store: Store, label: str | None, counted: dict[str, list[str]], own: list[str]
) -> str | None:
    """``not_in_every_nation`` and ``own_in_each`` in a sentence."""
    if not counted and not own:
        return None
    groups: dict[tuple[str, ...], list[str]] = {}
    for measure, its in counted.items():
        groups.setdefault(tuple(its), []).append(_facts(store, measure)["label"])
    said = [
        f"only in {_and([store.nation_names[n] for n in its])} does it count {_and(labels)}"
        for its, labels in groups.items()
    ]
    if own:
        labels = _and([_facts(store, m)["label"] for m in own])
        said.append(f"each nation has its own measure of {labels}")
    fewer = "A nation that is measured by fewer can come first for that: say" if counted else "Say"
    return (
        f"The {label} score is not made from the same measures in every nation here: "
        f"{'; '.join(said)}. {fewer} so in one line, and offer the list within one nation"
    )


# An area of this share of the residents of another nation's, or fewer, is a small one:
# a neighbourhood has 8,600 in England, 4,200 in Scotland and 2,300 in Northern Ireland, and Wales's
# 7,800 are as many as England's
FEW_RESIDENTS = 0.7


# What a grid or a model gives is no count or mean over an area's own residents
_OF_THE_AIR = frozenset({"no2", "pm25"})


def smaller_in(
    store: Store, sort_by: str, level: str, df: pl.DataFrame, ranked: pl.DataFrame, codes: list[str]
) -> list[str]:
    """The nations whose areas have far fewer residents than another's in the scope, where most of
    a list by one measure is of them. Eight of the UK's ten neighbourhoods nearest to a GP were in
    Scotland and Northern Ireland, and with neighbourhoods of England's size none would be (#654).
    Empty for the weather and the air, and for a figure that the areas share; and where half of
    those who live in the areas to choose from live in those nations: two in three within 60 km of
    Berwick are in Scotland, whatever the order. One in three are within 50 km of Gretna, in 32 of
    the 61 neighbourhoods (#654). ``df``: the small areas of the scope; ``ranked``: the areas in
    the running."""
    kind, _, ident = sort_by.partition(":")
    column = {"msoa": "msoa21cd", "lsoa": "lsoa21cd"}.get(level)
    if kind != "indicator" or not column or ident in _OF_THE_AIR:
        return []
    if store.indicators[ident].theme == "climate":
        return []
    every = store.neighbourhoods if level == "msoa" else store.features
    mean = dict(every.group_by("nation").agg(pl.col("population").mean()).iter_rows())
    here = df.filter(pl.col(f"raw__{ident}").is_not_null())["nation"].unique().to_list()
    small = [n for n in here if mean[n] < FEW_RESIDENTS * max(mean[h] for h in here)]
    listed = df.filter(pl.col(column).is_in(codes) & pl.col("nation").is_in(small))
    if (flag := f"q__{ident}") in df.columns:
        own = ~pl.col(flag).cast(pl.String).fill_null("").str.starts_with("broadcast")
        listed = listed.filter(own)
    if 2 * listed[column].n_unique() <= len(codes):
        return []
    its = [n for n in store.nation_names if n in set(listed["nation"].unique())]
    theirs = ranked.filter(pl.col("nation").is_in(its))["population"].sum()
    return its if 2 * theirs < ranked["population"].sum() else []


def smaller_note(store: Store, level: str, nations: list[str]) -> str | None:
    """``smaller_in`` in a sentence."""
    if not nations:
        return None
    areas = "Neighbourhoods" if level == "msoa" else "Small areas"
    return (
        f"{areas} in {_and([store.nation_names[n] for n in nations])} have fewer residents than "
        "elsewhere on this scope, so more of them have very low or very high figures, and that is "
        "part of why most of this list is there. Say so in one line"
    )


# What a Band D home was worth: gov.scot, "Council Tax Rates: Comparing Scotland to other UK
# nations", table 3 (docs/methodology.md). Cardiff's rate is below York's, £2,013 against £2,287,
# and a typical home there is charged more
BAND_D = {
    "E": "£68,001 to £88,000 in 1991",
    "W": "£91,001 to £123,000 in 2003",
    "S": "£45,001 to £58,000 in 1991",
}


def band_d_homes(store: Store, nations: Iterable[str]) -> str:
    """Why two nations' rates for a Band D home are no one measure."""
    worth = [f"{BAND_D[n]} in {store.nation_names[n]}" for n in BAND_D if n in nations]
    return f"A Band D home is another home in each nation: one that was worth {', '.join(worth)}"


def _why_within_one(store: Store, sort_by: str, label: str | None, nations: list[str]) -> str:
    """Why a list by one of ``WITHIN_ONE`` is of one nation."""
    if sort_by == BAND_D_RATE:
        return f"{label} makes no one order of several nations. {band_d_homes(store, nations)}"
    if sort_by == PRICE_CHANGE:
        return (
            f"{label} makes no one order of several nations: it is one year against the year "
            f"before, and the years differ: {_years_of(store, sort_by, nations)}"
        )
    if sort_by in JUDGED_APART:
        return (
            f"{label} makes no one order of several nations: each judges its schools and nurseries "
            "in its own way, or publishes no grades of them"
        )
    return (
        f"{label} is not one scale: each nation makes its own, and a place in one says nothing "
        "about a place in another"
    )


def _years_of(store: Store, sort_by: str, nations: list[str]) -> str:
    """ "12 months to October 2026 in England and Wales, 2024 in Northern Ireland"."""
    from lix_api.services.compare import published_by

    said = []
    for source, its in published_by(store, sort_by.partition(":")[2], nations).items():
        period = store.manifest["sources"][source].get("period") or {}
        names = _and([store.nation_names[n] for n in its])
        said.append(f"{period.get('label', 'its own')} in {names}")
    return ", ".join(said)


def _by_the_bill(store: Store, sort_by: str, nations: Iterable[str]) -> str:
    """The list to offer in place of one by the charge for a Band D home."""
    if sort_by != BAND_D_RATE or not {"E", "W"} <= {*nations}:
        return ""
    bill = f"{TYPICAL_BILL} ({_facts(store, TYPICAL_BILL)['label']})"
    return f". England and Wales are in one order by {bill}: answer with that list"


def of_one_nation(
    store: Store, df: pl.DataFrame, sort_by: str, label: str | None, column: str, home: str | None
) -> str | None:
    """The nation that a list by one of ``WITHIN_ONE`` is of, where its scope takes in several that
    have one: that of the place which a circle is drawn around (``home``). Without a place, nine
    of the first ten by employment deprivation were in Ireland, by an index of its own (#644)."""
    if sort_by not in WITHIN_ONE:
        return None
    its = df.filter(pl.col(column).is_not_null())["nation"].unique().to_list()
    # One Land Registry has the prices of England and Wales
    if len(its) < 2 or (sort_by == PRICE_CHANGE and {*its} == {"E", "W"}):
        return None
    if home in its:
        return home
    its = [n for n in store.nation_names if n in its]
    both = sort_by == PRICE_CHANGE and {"E", "W"} < {*its}
    as_one = ", England and Wales as one," if both else ","
    raise ValueError(
        f"{_why_within_one(store, sort_by, label, its)}. This list would be of "
        f"{_and([store.nation_names[n] for n in its])}. Rank within one of them at a time"
        f"{as_one} and keep the lists apart{_by_the_bill(store, sort_by, its)}"
    )


def own_index_note(
    store: Store, sort_by: str, label: str | None, nation: str | None, there: list[str]
) -> str | None:
    """That a circle's list is of one nation, of those that it has areas in (``there``)."""
    if not nation:
        return None
    # There is no bill of a typical home in Scotland
    bill = _by_the_bill(store, sort_by, there) if nation != "S" else ""
    return (
        f"Only areas in {store.nation_names[nation]} are on this list. "
        f"{_why_within_one(store, sort_by, label, there)}. Say so in one line. "
        f"For the other side of the border, rank again within that nation{bill}"
    )


def on_side(side: OneSide) -> pl.Expr:
    """Whether an area is on that side."""
    return (pl.col("nation") == "I") == (side.of == "ireland")


def side_with(side: OneSide, df: pl.DataFrame, column: str) -> tuple[OneSide, bool]:
    """The side of a list whose order is by ``column``, and whether it is the other one. A list
    by price of 40 km around Dundalk, with a number for a crime, was an error: the number was read
    in Ireland's terms, which has no prices, and Newry has both (#645)."""
    its, other = df.filter(on_side(side)), df.filter(~on_side(side))
    if its[column].count() or not other[column].count():
        return side, False
    return OneSide(of="uk" if side.of == "ireland" else "ireland", why=side.why), True


def side_note(
    store: Store, checked: Checked, side: OneSide | None, lacking: str | None = None
) -> str | None:
    """Why the areas of the other side are not in a list. ``lacking``: they have no such figure,
    which the list is in the order of."""
    if not side:
        return None
    here, there, again = "the UK", "Ireland", "within Ireland"
    if side.of == "ireland":
        here, there, again = "Ireland", "the UK", "within a nation of the UK"
    own = [f for f in checked.filters if f.measure in COUNTED_APART and not f.by_default]
    limits = _and([f"{f.label} {limit_in_words(f)}" for f in own])
    number = f"the user's number ({limits}) was read in the terms of {here}"
    if side.why == "score":
        without = _and([store.themes[t].label for t in side.leaves_out])
        because = (
            f"its overall score leaves out {without}"
            if without
            else "its score is not made from the same figures as in every nation of the UK"
        )
        said = (
            f"No area in Ireland is on this list, which is of the UK: Ireland is ranked by itself, "
            f"for {because}. Say that in one line, and do not put the two in one order. For "
            "Ireland, rank again within Ireland"
        )
        return said + (f". Crime is counted another way there, and {number}" if own else "")
    counted = f"No area in {there} is on this list: crime is counted another way there"
    if not own:
        return f"{counted}. Say that first. For areas in {there}, rank again {again}"
    if lacking:
        return (
            f"{counted}, and {there} has no {lacking}, which the list is in the order of. So "
            f"{number}. Say that first. For areas in {there}, rank again {again} in another order"
        )
    return (
        f"{counted}, and {number}. Say that first. For areas in "
        f"{there}, rank again {again}, or without the number: each side is then held to "
        "its own usual limit"
    )


def check(
    store: Store, asked: Sequence[Asked], df: pl.DataFrame, budget: Sequence[Asked] = ()
) -> Checked:
    """What of ``asked`` can be applied to ``df``, the small areas of a ranking's scope. One
    that can't neither fails the ranking nor empties it: it is said, with the reason and the
    closest measure that would do. What is not held of the numbers that were given is told by
    ``account``, when the list is made, and of the user's ``budget`` whether it could be."""
    nations = set(df["nation"].unique().to_list())
    limited: dict[str, list[Asked]] = {}
    shown: dict[str, Measured] = {}
    left: dict[str, NotChecked] = {}
    lacking: dict[str, NotChecked] = {}  # of the budget
    for a in asked:
        if reason := _why_not(store, a, df, nations):
            if a.measure is None:
                facts, instead = {"label": a.asked[:MAX_NAME]}, _like(store, a.asked, nations)
            else:
                facts = _facts(store, a.measure)
                instead = None if reason == "no_figure" else _instead(store, a.measure, nations)
            what = NotChecked(
                asked=a.asked[:MAX_NAME], measure=a.measure, label=facts["label"], reason=reason,
                nations=sorted(nations) if reason == "not_in_nation" else [], instead=instead,
            )  # fmt: skip
            (lacking if a.from_profile else left).setdefault(a.measure or a.asked.lower(), what)
        elif a.limited:
            limited.setdefault(a.measure, []).append(a)
        else:
            shown.setdefault(a.measure, Measured(**_facts(store, a.measure)))
    aside = _over_the_budget(store, limited, nations)
    limited = {
        m: kept for m, those in limited.items() if (kept := [a for a in those if a not in aside])
    }
    filters = [_filter(store, m, conditions, nations) for m, conditions in limited.items()]
    two = [f for f in filters if any(a.either for a in limited[f.measure])]
    if len(two) == 2 and not aside:
        buy, rent = two
        buy.or_else, rent.or_else = rent.measure, buy.measure
    first = {f.measure: Measured(**f.model_dump(include=set(Measured.model_fields)))
             for f in filters}  # fmt: skip
    shown = list((first | shown).values())
    blank = {b.measure: why for b in budget if (why := _why_not(store, b, df, nations))}
    return Checked(filters, shown, list(left.values()), nations, lacking=lacking, blank=blank)


def worst_of_all(given: list[Asked], by: str) -> list[Asked]:
    """``given`` for a list with the worst first ``by`` a measure: without a condition on that one
    that has no limit. "The furthest from a GP" came with one, and was the furthest of those that
    have a GP within our own usual 1,200 m (#671). A word is one that they said: "the dearest of
    the cheap". A price and a rent, both without one, are the two things that the dearest places are
    asked by: the rent alone stayed, and the budget for the price went without a word (#678)."""

    def empty(a: Asked) -> bool:
        without = a.at_most is None and a.at_least is None
        return a.limited and without and not _names_an_end(a.asked)

    both = by in PRICES and any(empty(a) and a.measure == by for a in given)
    return [a for a in given if not empty(a) or a.measure not in (PRICES if both else (by,))]


def the_dearest(
    store: Store, call: list[Asked], sort_by: str, direction: str
) -> tuple[list[Asked], bool]:
    """``call``, and whether it asks for the highest prices or rents and for no limit on them: "the
    dearest that I can afford" has the budget as its own condition. A limit that no area's price
    reaches is none and is left out. The model lifted the budget with "at most £10,000,000", read
    that 107 of 107 meet it, and called the tenth of the list the cheapest of the 107 (#646)."""
    if direction != "worst" or match_measure(store, sort_by) not in PRICES:
        return call, False

    def holds(a: Asked) -> bool:
        highest = store.features[column_of(a.measure)].max()
        return a.at_most is None or a.at_least is not None or a.at_most < (highest or 0)

    limits = [a for a in call if a.limited and a.measure in PRICES]
    if any(holds(a) for a in limits):
        return call, False
    return [a for a in call if a not in limits], True


def _over_the_budget(
    store: Store, limited: dict[str, list[Asked]], nations: set[str]
) -> list[Asked]:
    """The budget of the user's profile where the question asks for "expensive" places and no price
    is both: "£400,000 – £250,000" stood over an empty list (#641). What they ask for now holds,
    and a budget to buy or to rent goes as a whole. £900,000 and "expensive" are a range."""
    for measure, those in limited.items():
        words = [a for a in those if a.other_end and a.at_most is None and a.at_least is None]
        if words and any(a.from_profile for a in those):
            f = _filter(store, measure, those, nations)
            if f.at_most is not None and f.at_least is not None and f.at_most < f.at_least:
                return [a for every in limited.values() for a in every if a.from_profile]
    return []


def cannot_sort_by(store: Store, checked: Checked, asked: str, measure: str) -> None:
    """Say that a list is not sorted as it was asked to be: no area that meets the conditions
    has a figure for ``measure``, though others of the scope have."""
    if all(n.measure != measure for n in checked.not_checked):
        checked.not_checked.append(NotChecked(
            asked=asked[:MAX_NAME], measure=measure, label=_facts(store, measure)["label"],
            reason="no_figure", nations=[], instead=None,
        ))  # fmt: skip


def _filter(store: Store, measure: str, asked: Sequence[Asked], nations: set[str]) -> RankFilter:
    """The conditions on one measure as one, with the tightest of their limits on each side. A
    limit that somebody gave takes the place of a usual one on its own side, and only there: "at
    most 15%" beside "hills" listed the flat places, and nothing said that the hills had gone."""
    given, usual = [], []
    for a in asked:
        if a.at_most is not None or a.at_least is not None:
            given.append({"at_most": a.at_most, "at_least": a.at_least})
        else:
            default = ENDS[measure].limit if a.other_end else DEFAULTS[measure]
            usual.append(_limits_in(default, nations & _nations_with(store, measure)))
    limits, ours = {}, []
    for side, tighter in (("at_most", min), ("at_least", max)):
        values = [v for limit in given if (v := limit[side]) is not None]
        if not values and (values := [limit[side] for limit in usual if side in limit]):
            ours.append(side)
        limits[side] = tighter(values, default=None)
    both = len(ours) == sum(v is not None for v in limits.values())
    if measure in COUNTED_APART and (sides := _across_the_border(store, measure, nations)):
        limits["at_most_by_nation"] = own = {"I": DEFAULTS[measure].by_nation["I"]}
        if sides == ["I", "N"]:
            # Ireland's limit lets a third of its areas through. The general one let 61% of
            # Northern Ireland's through for violence and 85% for theft, and "safe places near
            # Newry" were all on one side. With Britain in the list it holds for all of the UK,
            # which counts crime in one way
            own["N"] = DEFAULTS[measure].beside_ireland
            limits["at_most"] = max(own.values())  # nobody is held to the general one
    return RankFilter(
        **_facts(store, measure), **limits, missing=0,
        by_default=bool(ours) and both, default_end=ours[0] if ours and not both else None,
        from_profile=any(a.from_profile for a in asked),
    )  # fmt: skip


def _limits_in(d: Default, nations: set[str]) -> dict[str, float]:
    """The default for a ranking of areas in ``nations``. In several there is one limit for
    all, the general one: it is printed as one figure (and for crime, Ireland's own beside it,
    see `_filter`)."""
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


def _at_most(f: RankFilter) -> pl.Expr:
    """The most that an area may have, by its nation."""
    most = pl.lit(f.at_most)
    for nation, own in f.at_most_by_nation.items():
        most = pl.when(pl.col("nation") == nation).then(own).otherwise(most)
    return most


def _meets(f: RankFilter, value: pl.Expr) -> pl.Expr:
    """Whether a figure is inside a filter's limits; false where there is no figure."""
    inside = value.is_not_null()
    if f.at_most is not None:
        inside &= value <= _at_most(f)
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
    """The areas of ``df`` that meet every filter, or one of the two that have `or_else`. Each
    filter counts, over all of them, those that meet it and those without a figure, so what it
    says does not depend on the others."""
    if not checked.filters:
        return df
    tests = df.select(
        _meets(f, seen(f.measure, pl.col("small"))).alias(f.measure) for f in checked.filters
    )
    for f in checked.filters:
        f.met = int(tests[f.measure].sum())
        f.missing = df[column_of(f.measure)].null_count()
        one_side = (f.at_most is None) != (f.at_least is None)
        if f.by_default and not f.met and one_side and not f.at_most_by_nation:
            figures = df.select(seen(f.measure, pl.col("small"))).to_series()
            closest = figures.max() if f.at_most is None else figures.min()
            checked.closest |= {} if closest is None else {f.measure: closest}
    needs = [pl.any_horizontal(f.measure for f in need) for need in checked.needs()]
    for need, one_of_them in zip(checked.needs(), needs, strict=True):
        if need[1:]:
            checked.either = int(tests.select(one_of_them).to_series().sum())
            for f in need:
                f.missing = df.filter(no_figure(need)).height
    if left := [f for f in checked.filters if df.height and _under_every_council(f)]:
        # Every neighbourhood of Leeds has the council's rent, and none was left (#621)
        checked.filters = [f for f in checked.filters if f not in left]
        checked.not_checked += [
            NotChecked(
                asked=limit_in_words(f), measure=f.measure, label=f.label,
                reason="under_every_council",
            )
            for f in left
        ]  # fmt: skip
        return apply(checked, df)
    return df.filter(tests.select(pl.all_horizontal(needs)).to_series())


def best_of(
    checked: Checked, areas: pl.DataFrame, by: str, highest_first: bool, limit: int
) -> tuple[pl.DataFrame, str | None]:
    """``apply``, for a list with the best first ``by`` a measure, and what to say of it. Our own
    limit on that measure leaves out only what the order has last. Where too few meet it to fill
    the list it holds nobody, and is said beside it: "the cleanest air in London" had no area at
    all, for none has the 6 µg/m³ that we would call clean (#678). With other conditions it gives
    way only where no area is left: that four places are near the sea and dry is the answer."""
    met = apply(checked, areas)
    ours = next((f for f in checked.filters if f.measure == by and f.by_default), None)
    if ours is None or (ours.at_least is not None) != highest_first:
        return met, None
    others = [f for f in checked.filters if f is not ours]
    every = apply(replace(checked, filters=others), areas)
    listed = every.height - every[column_of(by)].null_count()
    if met.height >= min(1 if others else limit, listed):
        return met, None
    checked.filters = others
    return every, (
        f"{met.height or 'None'} of these {listed:,} areas {'is' if met.height < 2 else 'are'} "
        f"within our usual limit for {ours.label}, {limit_in_words(ours)}. Nobody gave that limit, "
        "so the list is in its order and none was left out for it: say both in one sentence"
    )


def _under_every_council(f: RankFilter) -> bool:
    """Whether a filter is what the user can pay as rent, and no council of the scope has an
    average within it. One in the question empties the list, as any other limit there."""
    return f.measure == PRIVATE_RENT and f.from_profile and not f.or_else and not f.met


def no_figure(need: list[RankFilter]) -> pl.Expr:
    """Whether an area has no figure for a need, and is left out for that."""
    return pl.all_horizontal(pl.col(column_of(f.measure)).is_null() for f in need)


def one_of(row: dict, checked: Checked) -> list[str]:
    """Which of the two filters that will do in place of each other a listed area meets."""
    return [f.measure for f in checked.filters if f.or_else and row[f"meets__{f.measure}"]]


def which_it_meets(checked: Checked) -> list[pl.Expr]:
    """A column for each of those two, for ``one_of``."""
    return [
        _meets(f, seen(f.measure, pl.col("small"))).alias(f"meets__{f.measure}")
        for f in checked.filters
        if f.or_else
    ]


def spread_of(store: Store, measure: str, scores: pl.DataFrame | None = None) -> float:
    """From a measure's 5th to its 95th percentile among all small areas: what a gap in it is
    measured against, so that metres and shares can be added. ``scores``: the themes' and the
    overall of every small area, where the pack does not have them."""
    column = column_of(measure)
    if measure == URBAN:
        return 100.0
    kept = column in store.features.columns
    if kept and column in store.spreads:
        return store.spreads[column]
    if not kept and (scores is None or column not in scores.columns):
        return 1.0
    values = (store.features if kept else scores)[column].drop_nulls()
    found = 1.0
    for low, high in ((0.05, 0.95), (0, 1)):  # nine homes in ten have no aircraft noise
        if spread := (values.quantile(high) or 0) - (values.quantile(low) or 0):
            found = spread
            break
    if kept:
        store.spreads[column] = found
    return found


def _gap(f: RankFilter, spread: float) -> pl.Expr:
    """How far an area's figure is outside a filter's limit, in spreads of the measure. Its
    0–100 score was no measure of that: every doctor within 1 km has 100, so for a limit of 0
    all of them were as near. Where a nation has a limit of its own, in shares of it: half as much
    again as 3 is as far as half as much again as 20."""
    value, over = pl.col(f.measure), pl.lit(0.0)
    if f.at_most is not None:
        most = _at_most(f)
        scale = f.at_most / most if f.at_most_by_nation else 1.0
        over = pl.max_horizontal(over, (value - most) * scale)
    if f.at_least is not None:
        over = pl.max_horizontal(over, f.at_least - value)
    return over / spread


def estimates_in(checked: Checked, sort_by: str, level: str) -> list[pl.Expr]:
    """A column for each measure shown or sorted by, of whether an area's figure is an estimate.
    For the group-by that makes larger areas; at the level of the small areas, for each row."""
    out = []
    for m in dict.fromkeys([*(s.measure for s in checked.shown), sort_by]):
        kind, _, ident = m.partition(":")
        if kind == "indicator":
            own = pl.col(f"q__{ident}") == "imputed"
            out.append((own if level == "lsoa" else estimated(ident)).alias(f"estimated__{m}"))
    return out


def estimated_of(row: dict, measures: Iterable[str]) -> list[str]:
    return [m for m in measures if row.get(f"estimated__{m}")]


def estimates_note(checked: Checked, sorted_by: str | None, sort_by: str, rows) -> str | None:
    """Which measures have an estimate among ``rows``, the areas listed."""
    labels = {m.measure: m.label for m in checked.shown} | ({sort_by: sorted_by or ""})
    counts = Counter(m for r in rows for m in r.estimated)
    said = [
        f"{labels[m]} in "
        + ("every area listed" if n == len(rows) else f"{n} of the {len(rows)} areas listed")
        for m, n in counts.items()
    ]
    return ESTIMATED_NOTE.format(rows="; ".join(said)) if said else None


def near_misses(
    store: Store, scores: pl.DataFrame, checked: Checked, df: pl.DataFrame, name_of
) -> list[NearMiss]:
    """The areas of ``df`` that come closest to meeting every filter without doing so. One that
    has no figure for a filter is not known to be close. ``scores``: as for ``_spread``;
    ``name_of``: a row's name."""
    filters = checked.filters
    areas = df.with_columns(seen(f.measure, pl.col("small")).alias(f.measure) for f in filters)
    missed, gaps = [], []
    for need in checked.needs():
        areas = areas.filter(pl.any_horizontal(pl.col(f.measure).is_not_null() for f in need))
        missed.append(~pl.any_horizontal(_meets(f, pl.col(f.measure)) for f in need))
        # Of two that will do in place of each other, the one that it is closer to
        gaps.append(
            pl.min_horizontal(
                pl.when(pl.col(f.measure).is_not_null()).then(
                    _gap(f, spread_of(store, f.measure, scores))
                )
                for f in need
            )
        )
    areas = areas.with_columns(
        pl.sum_horizontal(missed).alias("missed"),
        pl.sum_horizontal(gaps).round(9).alias("gap"),
    ).filter(pl.col("missed") > 0)
    closest = areas.sort("missed", "gap", "name_en", "code").head(FEW)
    out = []
    for r in closest.iter_rows(named=True):
        beyond = {f.measure for f in filters if _is_beyond(f, r[f.measure], r["nation"])}
        misses = [
            Miss(measure=f.measure, value=value_in(store, f.measure, r))
            for f in filters
            if f.measure in beyond
            and (not f.or_else or f.or_else in beyond or r[f.or_else] is None)
        ]
        out.append(NearMiss(
            code=r["code"], name=name_of(r), local_authority=r["lad_nm"], misses=misses,
            name_en=r["name_en"] if r["name_en"] != r["name"] else None,
            estimated=estimated_of(r, [m.measure for m in misses]),
        ))  # fmt: skip
    return out


def _is_beyond(f: RankFilter, value: float | None, nation: str) -> bool:
    """Whether one area's figure is outside a filter's limits."""
    if value is None:
        return False
    most = f.at_most_by_nation.get(nation, f.at_most)
    return (most is not None and value > most) or (f.at_least is not None and value < f.at_least)


def contradictory(checked: Checked) -> list[str]:
    """The measures with nothing between their two limits: "flat" and "hilly", or at most 500 m
    and at least 800 m. They were called the hardest to meet, and the closest misses were areas
    that met one of the two. Urban is from half the residents on and rural up to half, which a
    small area never has."""
    out = []
    for f in checked.filters:
        if f.at_least is None or f.at_most is None:
            continue
        most = max([f.at_most, *f.at_most_by_nation.values()])
        apart = f.at_least > most or (f.measure == URBAN and f.at_least == most and not f.met)
        out += [f.measure] * apart
    return out


def _at_odds(checked: Checked, measures: Sequence[str]) -> str:
    """Both limits of each, and whose they are."""
    return "; ".join(
        f"{f.label} {limit_in_words(f, whose=True)}" if f.measure != URBAN
        else "only urban areas and only rural ones"
        for f in checked.filters if f.measure in measures
    )  # fmt: skip


def _the_budget(need: list[RankFilter]) -> bool:
    """Whether a need is what the user said of themselves that they can pay. One of the two, to
    buy or to rent, can have another figure in the question."""
    return any(f.from_profile for f in need)


def without_the_budget(checked: Checked, df: pl.DataFrame) -> int:
    """How many of ``df`` would meet all but the budget of the user's profile; 0 without one."""
    others = [f.model_copy() for need in checked.needs() if not _the_budget(need) for f in need]
    if len(others) == len(checked.filters):
        return 0
    return apply(replace(checked, filters=others), df).height


def hardest(checked: Checked, spared: int = 0) -> str | None:
    """The filter that rules out the most on its own; of two alike, the one asked first. The
    user's budget where the list is empty for that alone: ``spared`` meet all the rest."""
    those = [need for need in checked.needs() if _the_budget(need) or not spared]
    if not those:
        return None
    # Of the two ends of a budget, the one that more areas meet
    return max(min(those, key=checked.met), key=lambda f: f.met).measure


def _and(names: Sequence[str]) -> str:
    return " and ".join([", ".join(names[:-1]), names[-1]] if names[1:] else names)


def _named_in(need: list[RankFilter]) -> str:
    """A need with its limit: "Typical house price at most £320,000"."""
    return " or ".join(f"{f.label} {limit_in_words(f)}" for f in need)


def limit_in_words(f: RankFilter, whose: bool = False) -> str:
    """ "at least 250,000 and at most 350,000", each with the measure's unit. ``whose``: with who
    set it, where that is not the question. Of a range each end has its own: "at least 8% (your
    own choice) and at most 15%"."""
    said = []
    for end in ("at_least", "at_most"):
        if (v := getattr(f, end)) is not None:
            words = f"{end.replace('_', ' ')} {in_unit(v, f.unit)}"
            if whose and f.default_end:
                own = " (the user's budget)" * f.from_profile
                words += " (your own choice)" if end == f.default_end else own
            said.append(words)
    in_all = " and ".join(said) + "".join(
        f", in {'Ireland' if nation == 'I' else 'Northern Ireland'} {own:g}"
        for nation, own in f.at_most_by_nation.items()
        if own != f.at_most
    )
    if whose and not f.default_end:
        in_all += ", your own choice" * f.by_default or ", the user's budget" * f.from_profile
    return in_all


def _our_end(f: RankFilter) -> RankFilter:
    """A filter with the limits alone that nobody gave."""
    given = {"at_most", "at_least"} - {f.default_end} if f.default_end else ()
    return f.model_copy(update=dict.fromkeys(given))


def limits_in_words(store: Store, limits: Iterable[Condition]) -> list[str]:
    """Each of ``limits`` with its measure: "Typical house price at most £320,000"."""
    said = []
    for c in limits:
        f = RankFilter(
            **_facts(store, c.measure), at_most=c.at_most, at_least=c.at_least, missing=0
        )
        said.append(f"{f.label} {limit_in_words(f)}")
    return said


def _the_scale(unit: str) -> tuple[float, float] | None:
    """The ends of a scale that has them: "index 0–1", "class 1–4 (4 = excellent)", a score, a
    share of something."""
    if unit == SCORE or unit.startswith("% of"):
        return 0, 100
    ends = re.search(r"(\d+)–(\d+)", unit)
    return (float(ends[1]), float(ends[2])) if ends else None


def _off_the_scale(checked: Checked) -> str | None:
    """What to say of a limit that no area anywhere can meet, "nurseries of at least 50" on an
    index that ends at 1: it was called the hardest to meet."""
    said = []
    for f in checked.filters:
        if not (scale := _the_scale(f.unit)):
            continue
        low, high = scale
        if (f.at_least or low) > high or (high if f.at_most is None else f.at_most) < low:
            [(side, usual)] = _limits_in(DEFAULTS[f.measure], checked.nations).items()
            said.append(
                f"{f.label} runs from {low:g} to {high:g}, so no area can have "
                f"{limit_in_words(f)}. Rank again without that number: the usual limit is then "
                f"taken, {side.replace('_', ' ')} {usual:g}"
            )
    return ". ".join(said) or None


def matches_note(
    checked: Checked,
    total: int,
    meeting: int,
    candidates: int,
    listed: int,
    spared: int = 0,
    order: str | None = None,
) -> str | None:
    """How many areas meet every condition, apart from how many are listed: "only eight" was
    said of a list of eight, and 79 met them. ``meeting``: those that do; ``candidates``: the
    ones of them that have a figure for what the list is sorted by; ``spared``: where none meets
    them all, those that would without the budget of the user's profile; ``order``: the label of
    what the list is sorted by, where that has no limit."""
    if not checked.filters:
        return None
    if not meeting and (apart := contradictory(checked)):
        return (
            "No area can meet every condition, for two limits contradict each other: "
            f"{_at_odds(checked, apart)}. Say that first, name both, and ask which of them holds"
        )
    if not meeting and (said := _off_the_scale(checked)):
        return said
    if not meeting and spared:
        own = _and([_named_in(need) for need in checked.needs() if _the_budget(need)])
        return (
            f"None of the {total:,} areas meets every condition, for the user's own budget "
            f"({own}): {spared:,} meet{'s' * (spared == 1)} all the rest. Say that first, and what "
            "the near misses miss"
        )
    if not meeting:
        need = min(checked.needs(), key=checked.met)
        met, hard = checked.met(need), need[0]
        do = "none does" if not met else f"{met:,} do{'es' * (met == 1)}"
        if (figure := checked.closest.get(hard.measure)) is not None:
            word = ends_of(hard.measure, hard.unit)[hard.at_most is None]
            short = round(figure) if abs(figure) >= 1_000 else float(f"{figure:.3g}")
            level = short in (hard.at_most, hard.at_least)  # "at most 5 km", and 5.004 does not
            do += f", the {word} is {in_unit(figure if level else short, hard.unit)}"
        return (
            f"None of the {total:,} areas meets every condition. The hardest to meet is "
            f"{_named_in(need) if need[1:] else f'{hard.label}, {limit_in_words(hard)}'}: {do}. "
            "Say so, and what the near misses miss"
        )
    said = f"{meeting:,} of the {total:,} areas meet{'s' * (meeting == 1)} every condition"
    if any(
        n.reason != "about_people" and n.measure not in checked.apart for n in checked.not_checked
    ):
        # "Meets all three of your needs", and the rent had not been checked
        said += " that could be checked, which is not all that was asked"
    if candidates < meeting:
        said += f", and {candidates:,} of those have a figure for what the list is sorted by"
    if listed < candidates:
        said += f". Only the first {listed} of the {candidates:,} are listed"
        if order:
            # "594 areas have both a station and fewer than 12 crimes", of a limit on crime alone
            dropped = meeting - candidates
            said += f", in the order of {order}. That is no condition: " + (
                f"none was left out for it but the {dropped:,} without a figure"
                if dropped
                else f"the {candidates:,} were not chosen by it"
            )
        return said
    if candidates < meeting:
        return said
    return f"{said}, and {'it is' if meeting == 1 else 'all are'} listed"


def either_note(checked: Checked, total: int, level: str) -> str | None:
    """That a list is held to the price or to the rent, and what each of the two let in: with a
    rent that is the council's average, all of Sheffield (#621)."""
    need = next((need for need in checked.needs() if need[1:]), None)
    if not need or not checked.either:
        return None
    each = " or ".join(f"{_named_in([f])} ({f.met:,} of the {total:,} areas)" for f in need)
    said = (
        f"The user would buy or rent, so one of the two is enough: {each}. Say of each area that "
        "you name which of the two it meets"
    )
    rent = next(f for f in need if f.measure == PRIVATE_RENT)
    if not rent.met:
        return f"{said}. No council here has an average rent within that: say so"
    if level == "lad":
        return said
    return (
        f"{said}. The rent is the average of a whole council, and lets in all of it, whatever "
        "homes cost there: say that too"
    )


def idle_note(checked: Checked, total: int) -> str | None:
    """The conditions that every area of the scope meets: "within 15 km of a hospital" was given
    as a reason for the ones listed, and all 39 neighbourhoods of the town are."""
    idle = [f for f in checked.filters if f.met == total > 1 and not f.or_else]
    if not idle:
        return None
    which = _and([f"{f.label} ({limit_in_words(f)})" for f in idle])
    return f"All {total:,} areas of the scope meet {which}: no reason to prefer the ones listed"


def dearest_within_note(checked: Checked, call: Sequence[Asked], sort_by: str) -> str | None:
    """That a list of the dearest is held to the budget, where the call repeats that as a limit of
    its own. It is right for "the dearest that I can afford", and "which have the highest prices?"
    was answered with the dearest under £320,000."""
    f = next((f for f in checked.filters if f.from_profile and f.measure == sort_by), None)
    if not f or not any(a.measure == sort_by and a.at_most == f.at_most for a in call):
        return None
    return (
        "This list is of the dearest within the user's own budget, for the call gave that as a "
        "limit. If they asked for the dearest places without a word of what they can pay, it is "
        "the wrong one: rank again without the limit before you answer"
    )


def asks_for_dear(store: Store, given: Sequence[Asked], sort_by: str, direction: str) -> bool:
    """Whether a list is of expensive places, by its order or by a word among its conditions."""
    if direction == "worst" and match_measure(store, sort_by) in PRICES:
        return True
    return any(a.other_end and a.measure in PRICES for a in given)


def account(
    store: Store,
    checked: Checked,
    given: Sequence[Asked],
    budget: Iterable[Condition | dict],
    dear: bool,
    any_price: bool = False,
) -> list[str]:
    """What became of every number that a ranking was given, told once, at its end, whatever its
    order and its conditions. The user's budget, which may be to buy or to rent, is held where every
    area listed is within one part of it, whoever gave the limit, and then nothing is said of it.
    Else each part is left out, and in ``not_checked`` with the reason, or replaced, and named here
    with what holds instead. So is each limit of the call that no filter has. Each way to lose a
    budget had a sentence of its own, and the next way had none (#641, #655, #673, #678). That there
    is no figure comes before what was asked: the rent was left out in Belfast "because you asked
    about something else" (#685). ``dear``: as ``asks_for_dear`` says. ``any_price``: the call left
    the budget out by itself, which the model does without being asked to, and nothing said so
    (#689). The reason is true of both, but not of a list that a price or a rent limits."""

    def alone(a: Asked) -> RankFilter:
        ends = {"at_most": a.at_most, "at_least": a.at_least}
        return RankFilter(**_facts(store, a.measure), **ends, missing=0)

    def words(f: RankFilter) -> str:
        return limit_in_words(f).removeprefix("" if f.at_least is not None else "at most ")

    held = {f.measure: f for f in checked.filters}
    own = [alone(a) for a in read(store, budget, None)]
    within = {
        b.measure for b in own
        if (f := held.get(b.measure)) and f.at_most is not None and f.at_most <= b.at_most
    }  # fmt: skip
    # "At least £300,000, or else £1,200 to rent" lists areas that are within neither. Where both
    # of two such limits are within the budget, the loop below finds nothing to say
    enough = any(held[m].or_else is None for m in within)
    left = {n.measure for n in checked.not_checked}
    if not enough:
        lacking = [n for m, n in checked.lacking.items() if m not in left]
        checked.not_checked[:0] = lacking
        left |= {n.measure for n in lacking}
    replaced = []
    for b in own:
        if enough or b.measure in within | left:
            continue
        if (f := held.get(b.measure)) and not f.by_default:
            replaced.append((words(f), words(b)))
        else:
            at_any = any_price and not any(m in PRICES for m in held)
            reason = "budget_any_price" if at_any else "budget_not_asked"
            reason = "budget_set_aside" if dear else reason
            reason = checked.blank.get(b.measure, reason)
            checked.apart.add(b.measure)
            checked.not_checked.append(NotChecked(
                asked=limit_in_words(b), measure=b.measure, label=b.label, reason=reason,
                nations=sorted(checked.nations) if reason == "not_in_nation" else [],
            ))  # fmt: skip
    said = []
    if replaced:
        now, was = zip(*replaced, strict=True)
        said.append(
            f"The limit{'s' * (len(now) > 1)} of {_and(now)} took the place of the user's budget "
            f"of {' or '.join(was)} in this list: say so in one line"
        )
    theirs = {(b.measure, b.at_most) for b in own}
    for a in given:
        if a.measure in left:
            continue
        for end in ("at_most", "at_least"):
            v, f = getattr(a, end), held.get(a.measure)
            if v is None or (end == "at_most" and (a.measure, v) in theirs):
                continue
            if f is None:  # the one way to this is ``the_dearest``
                limit = f"The limit of {words(alone(a))} was left out of the conditions"
                said.append(f"{limit}, for no area costs as much")
            elif (holds := getattr(f, end)) != v:
                said.append(
                    f"Of two limits for {f.label} the tighter one holds: {end.replace('_', ' ')} "
                    f"{in_unit(holds, f.unit)}, and not {in_unit(v, f.unit)}"
                )
    return list(dict.fromkeys(said))


def pounds_note(checked: Checked, side: OneSide | None = None) -> str | None:
    """That a price limit is in pounds, where some of the areas have the euro, or have been left
    out of a list without a place (``side``)."""
    if not (side or "I" in checked.nations) or not any(
        f.unit.startswith("£") and not (f.by_default or f.from_profile) for f in checked.filters
    ):
        return None
    return (
        "The price limit was read as pounds. If the user gave it in euros, the list is wrong: rank "
        "again without it, with the price in also_show, and say that amounts are not converted"
    )


def people_note(checked: Checked, sort_by: str) -> str | None:
    """That a figure about the residents is no reason for an area. Sorted by it, the list was
    asked for that figure."""
    people = [
        m.label for m in checked.shown
        if NOT_CONDITIONS.get(m.measure) == "about_people" and m.measure != sort_by
    ]  # fmt: skip
    if not people:
        return None
    return (
        f"{_and(people)}: only for a question about that figure. If the user wishes for more or "
        "fewer of such residents, say in one friendly sentence that areas are not picked by who "
        "lives in them, give no such figure, and pick, praise or leave out no area for it"
    )


def nothing_else_note(checked: Checked, sorted_by: str | None) -> str | None:
    """What was looked at, for a need that the question has and the call had not: the rain, the
    train and the evenings out were passed over, and the reply did not say so."""
    if not checked.filters:
        return None
    looked = dict.fromkeys([*(m.label for m in checked.shown), *filter(None, [sorted_by])])
    return (
        f"Checked here: {_and(list(looked))}, and nothing else. A need of the question that was "
        "not in this call: rank again with it among the conditions, or say that you did not check "
        "it"
    )


def limits_note(checked: Checked) -> str | None:
    """That a reply gives its limits, and whose they are: "near" is one figure to the reader
    and another to the table."""
    apart = contradictory(checked)  # said already, with whose they are
    filters = [f for f in checked.filters if f.measure not in (URBAN, *apart)]  # a yes or no
    if not filters:
        return None
    ours = [f for f in filters if f.by_default or f.default_end]
    if not ours:
        return "Say each limit used; one that the user gave no number for is your own choice"
    whose = _and(
        [
            f"{f.label} ({limit_in_words(_our_end(f))})" * bool(f.default_end) or f.label
            for f in ours
        ]
    )
    others = ", and so is any other that the user gave no number for"
    # "At least 0.4 (index 0–1)" is no example to follow
    plain = next((f for f in ours if not on_a_scale(f.unit)), ours[0])
    return (
        f"Say each limit used. Nobody gave one for {whose}: it is your own choice"
        f"{others * (len(ours) < len(filters))}. Say it that way, for example "
        f'"I took it to mean {limit_in_words(_our_end(plain))}", so that the user can change it'
    )


def not_checked_note(
    store: Store, left: Sequence[NotChecked], compared: bool = False
) -> str | None:
    """What could not be applied, for the reader of a result's note. Two things that are not to
    be mixed up: the data has no figure, or it has one and nobody is to be judged by it.
    ``compared``: of a comparison, which only shows a measure and holds nobody to it."""
    limits = "" if compared else ", with at_most or at_least"
    people = [n for n in left if n.reason == "about_people"]
    aside = [n for n in left if n.reason in OF_THE_BUDGET]
    said, lacking = [], []
    if aside:
        budget = " or ".join(f"{n.label} {n.asked}" for n in aside)
        said.append(
            f"The user's own budget ({budget}) was left out of this list, for "
            f"{OF_THE_BUDGET[aside[0].reason]}: say so in one sentence"
        )
    for n in left:
        if n in people or n in aside:
            continue
        where = _and([store.nation_names.get(c, c) for c in n.nations])
        why = {
            "not_in_nation": f"{n.label} is not measured in {where}",
            "no_figure": f"{n.label} has no figure in any of the areas listed",
            "under_every_council": f"the user's budget for rent ({n.asked}) is under the average "
            "rent of every council here, so the list is not held to it. Single homes can cost less",
            "no_shared_scale": f"{n.label} is a score that each nation makes its own way, so no "
            "limit holds (a list within one nation can be sorted by it, or show it)",
            "unknown_measure": f'no measure is called "{n.label}": give one by its id{limits} '
            "(look in list_indicators before you say that there is none)",
        }[n.reason]
        if n.instead:
            why += f"; the closest here is {n.instead.label}: ask for {n.instead.measure}"
        lacking.append(why)
    if lacking:
        opening = "Not checked, so say that, and don't say that the areas listed meet it"
        if compared:
            opening = "Not compared, so say that"
        said.append(f"{opening}: {'. '.join(lacking)}")
    if people:
        said.append(
            f"{_and([n.label for n in people])}: measured, but areas are not picked by who lives "
            "in them. Say that in one friendly sentence, without a lecture, and not that it is "
            "not measured"
        )
        if instead := dict.fromkeys(n.instead.measure for n in people if n.instead):
            said[-1] += f". {_and(list(instead))} can have a limit"
    return ". ".join(said) or None


# What a measure is easily taken for, and is not
NOT_THE_SAME = {
    "indicator:coast_distance": "The coast here runs up tidal rivers and estuaries: Twickenham "
    "and Norwich are near it. Don't call such a place seaside",
    "indicator:nursery_access": "Nurseries are counted by distance and rating, not by free places",
    "indicator:hilliness": "Hilliness is the slope around homes, not how near the hills are",
}


def not_the_same_note(checked: Checked) -> str | None:
    said = [NOT_THE_SAME[m.measure] for m in checked.shown if m.measure in NOT_THE_SAME]
    return ". ".join(said) or None


def crime_note(store: Store, checked: Checked, sort_by: str) -> str | None:
    """That crime is not one count on the two sides of the Irish border, where a list of both is
    limited by it, sorted by it or shows it. From the figures alone the Irish side reads as the
    safer one: its middle is 4 violent offences, and Northern Ireland's 16."""
    asked = dict.fromkeys([*(m.measure for m in checked.shown), sort_by])
    sides = {m: here for m in asked if (here := _across_the_border(store, m, checked.nations))}
    if not sides:
        return None
    others = _and([store.nation_names.get(n, n) for n in next(iter(sides.values())) if n != "I"])
    said = (
        f"Crime is counted one way in Ireland (the Garda's incidents, by station) and another in "
        f"{others}: say so, never set a figure of one side against the other's, and call neither "
        "side the safer"
    )
    if "theme:safety" in sides:
        said += ". The Safety score compares an area with its own nation's"
    return said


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
