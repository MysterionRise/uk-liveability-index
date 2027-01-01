"""Response models shared by the REST API, the agent's tools and the MCP server.

These are the contract with the front end: `make schemas` exports them as JSON Schema
and TypeScript types, so the UI renders exactly what the tools return.
"""

from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

Level = Literal["lsoa", "msoa", "lad", "region", "nation"]
Locale = Literal["en", "cy", "gd", "ga"]
Weight = Annotated[float, Field(ge=0, le=3, allow_inf_nan=False)]
# A request's sliders and multipliers: finite, in the sliders' range, keyed by id or label.
# No map needs more keys than there are things to weight: nine themes, and a catalogue of
# a couple of hundred indicators (the bounds leave room for both to grow)
MAX_THEME_WEIGHTS = 32
MAX_INDICATOR_WEIGHTS = 512
ThemeWeightMap = Annotated[dict[str, Weight], Field(max_length=MAX_THEME_WEIGHTS)]
IndicatorWeightMap = Annotated[dict[str, Weight], Field(max_length=MAX_INDICATOR_WEIGHTS)]
Multiplier = Annotated[float, Field(ge=0.25, le=3, allow_inf_nan=False)]
# What a ranking can be asked: that many conditions, that many measures more to show, and a
# name no longer than the longest label
MAX_CONDITIONS = 8
MAX_ALSO_SHOW = 8
MeasureName = Annotated[str, Field(min_length=1, max_length=80)]
Limit = Annotated[float, Field(allow_inf_nan=False)]
ProfileEngine = Literal["model", "rules"]
EngineReason = Literal["free_model", "no_key", "budget", "model_error"]
PlaceKind = Literal[
    "postcode",
    "postcode_district",
    "postcode_sector",
    "place",
    "lsoa",
    "msoa",
    "lad",
    "county",
    "region",
    "nation",
]


class Point(BaseModel):
    lat: float
    lon: float


class Place(BaseModel):
    """A search result: something a user might mean by a name, postcode or code."""

    kind: PlaceKind
    name: str = Field(description="The form that matched (Welsh or Gaelic when the query was)")
    name_en: str | None = Field(
        None, description="The English name when `name` is another language's"
    )
    detail: str | None = Field(None, description="Disambiguation, e.g. the local authority")
    place_type: str | None = Field(
        None,
        description="A place's settlement type as the gazetteer words it (City, Town, Village…)",
    )
    around: str | None = Field(
        None,
        description="From /search, for a neighbourhood or a small area whose council has another "
        "of its name: the named place nearest to it (English)",
    )
    code: str | None = None
    lsoa21cd: str | None = None
    centre: Point | None = None
    bbox: tuple[float, float, float, float] | None = Field(
        None, description="west, south, east, north"
    )
    next_door: bool = Field(
        False,
        description="A place whose own point lies beside the neighbourhood of its name: "
        "`lsoa21cd` and `centre` are in that neighbourhood, and not where the point is",
    )


class FoundPlace(Place):
    """A result of /search, for the page's search box."""

    neighbourhood: str | None = Field(
        None,
        description="Code of the neighbourhood that a place (a town, a suburb, a village) is "
        "opened as. None where its small area is no part of a larger one (Northern Ireland)",
    )


class ThemeScore(BaseModel):
    theme: str
    label: str
    score: float | None = Field(None, description="0–100, higher is better")
    percentile: float | None = Field(
        None,
        description="Better than this % of the areas of its kind (small areas, or neighbourhoods) "
        "that the headline compares against (see percentile_within)",
    )
    percentile_nation: float | None = Field(
        None, description="Better than this % of the areas of its kind in the same nation"
    )
    percentile_urban_rural: float | None = Field(
        None,
        description="Better than this % of the areas of its kind in the same urban/rural class",
    )
    percentile_all: float | None = Field(
        None,
        description="Better than this % of the areas of its kind in the build, whatever the "
        "nation's headline rule (equals `percentile` unless the nation compares within itself)",
    )
    left_out: list[str] = Field(
        default_factory=list,
        description="The scored measures of the theme that the score is without: the area has no "
        "figure for them, though its nation has the measure. The score is the mean of the others",
    )
    left_out_in_part: dict[str, float] = Field(
        default_factory=dict,
        description="Of a neighbourhood: those that the score is without for some of its residents "
        "(indicator id → their share, 0–1, whose small area has no figure); under a tenth is not "
        "said",
    )
    country_median: float | None = Field(None, description="Median score across the build")
    nation_median: float | None = Field(None, description="Median score across the nation")
    local_median: float | None = Field(None, description="Median score in the local authority")


class IndicatorValue(BaseModel):
    id: str
    label: str
    theme: str
    unit: str
    unit_code: str = Field("", description="The unit's code, for formatting and translation")
    value: float | None = Field(None, description="Raw value in `unit`")
    score: float | None = Field(
        None,
        description="0–100, higher is better, on the measure's own scale: the middle of all areas "
        "is at 3 for rail service and at 97 for gigabit broadband",
    )
    percentile: float | None = Field(
        None,
        description="Of a scored measure in a profile or an explanation: its place among the "
        "areas, as the map colours it. The % of them that are behind, and half of those with the "
        "same score. Of every area in the build, or of those in the area's nation where "
        "`benchmark` is nation or the nation compares its areas among themselves "
        "(`percentile_within`). Where `better_than` is given, say that and `level_with` instead",
    )
    better_than: float | None = Field(
        None,
        description="The % of the same areas that are truly behind, with a lower score. Given "
        "with `level_with`, where more than a tenth are level",
    )
    level_with: float | None = Field(
        None,
        description="The % of the same areas that have the same score, where that is more than a "
        "tenth: the area is better than `better_than`% and level with this %, and the rest are "
        "ahead",
    )
    percentile_nation: float | None = Field(
        None, description="`percentile` among the areas of its nation"
    )
    better_than_nation: float | None = Field(None, description="`better_than` among those")
    level_with_nation: float | None = Field(None, description="`level_with` among those")
    percentile_urban_rural: float | None = Field(
        None,
        description="`percentile` among the areas of its urban/rural class; among those of its "
        "nation where `benchmark` is nation and several nations have the measure",
    )
    better_than_urban_rural: float | None = Field(None, description="`better_than` among those")
    level_with_urban_rural: float | None = Field(None, description="`level_with` among those")
    quality: str = "ok"
    role: str = "scored"
    benchmark: Literal["uk", "nation"] = Field(
        "uk",
        description="uk: ranked against every area in the build (the UK and Ireland) · "
        "nation: within its nation",
    )
    stands_in_for: str | None = Field(
        None,
        description="The indicator this one replaces here: a substitute shown because the "
        "nation lacks the usual one (the SIMD crime rate for police.uk crime in Scotland)",
    )
    caveats: str | None = Field(
        None,
        description="What to keep in mind when reading this figure (English): what it "
        "counts, what it is an average of, where the nations differ. Say what matters "
        "of it when the figure is quoted, and judge high or low by the percentile, or "
        "without one by the score, not by the size of the figure",
    )


class ResolvedFrom(BaseModel):
    """What a reference named, where a profile or an explanation is not simply of that: a council
    or a postcode district, of which it shows one small area, or a `place` (a town, a suburb, a
    village), of which it shows the neighbourhood that is of another name. A city that has no
    council to itself is such a place: the neighbourhood is the one at its centre, not the
    city. Of one that has, the neighbourhood at its centre is shown with the council here, where
    the page has opened it for the city."""

    kind: Literal["msoa", "lad", "postcode_district", "postcode_sector", "place"]
    code: str = Field(
        description="The area's code; a `place` has none, and this is the code of the area that "
        "the figures are of"
    )
    name: str = Field(description="The area's own name, in the locale asked for")
    asked_for: str | None = Field(
        None,
        description="Not used any more: the name of a place that was asked for is `name`",
    )
    overall: float | None = Field(
        None,
        description="Its own overall score under the same weighting: the population-weighted "
        "mean of its small areas, the figure compare_areas and rank_areas give for it. A "
        "postcode district or sector and a `place` have none",
    )
    themes: dict[str, float | None] = Field(
        default_factory=dict,
        description="Its own score in each theme (theme id → 0–100), made as its overall is: the "
        "figures compare_areas gives for it. Empty where it has no overall",
    )
    median_price: float | None = Field(
        None,
        description="Its own typical house price, which those two give for it as well: the "
        "small area's is among the profile's `key_facts`",
    )


class StrongAndWeak(BaseModel):
    """What an area does best and worst in, as on AreaProfile, among other areas than there."""

    strengths: list[IndicatorValue]
    weaknesses: list[IndicatorValue]


class AskedPlace(BaseModel):
    """A place of the gazetteer that an area was asked for by."""

    id: str = Field(description="For `place` of /areas, beside the neighbourhood's code")
    name: str


class CentrePart(BaseModel):
    """A small area in the middle of a neighbourhood, by the same weighting. It has a profile of
    its own, by its code."""

    place: AskedPlace | None = Field(
        None,
        description="The town, the suburb or the village asked for, which has its centre in this "
        "small area. None where the neighbourhood itself was asked for, and where the place's "
        "centre lies beside it: this is then the one nearest to where the residents live",
    )
    code: str
    name: str = Field(description="In the locale asked for")
    overall: float | None
    themes: dict[str, float | None] = Field({}, description="Theme id → 0–100")


OF_LEVEL = Field(
    "lsoa",
    description="What the figures are of: one small area (lsoa), or a whole neighbourhood (msoa), "
    "where the reference named one or a town, a suburb or a village in it. A neighbourhood's are "
    "the means of its small areas by their residents, as compare_areas and rank_areas give them, "
    "and its percentiles are among the neighbourhoods",
)
OF_CODE = Field(None, description="The code of the area that the figures are of (see `level`)")
ITS_CENTRE = Field(
    None,
    description="Of a neighbourhood: the small area in the middle of the place asked for, or of "
    "the neighbourhood. None where that is no larger than one small area",
)


class AreaProfile(BaseModel):
    level: Literal["lsoa", "msoa"] = OF_LEVEL
    code: str | None = OF_CODE
    centre_part: CentrePart | None = ITS_CENTRE
    lsoa21cd: str = Field(
        description="The small area of the profile, or of a neighbourhood the one in the middle"
    )
    lsoa_name: str = Field(description="That small area's name")
    resolved_from: ResolvedFrom | None = Field(
        None,
        description="Set when the reference named something else than the area of the profile: a "
        "council or a postcode district, of which this is one small area, or a town or a village "
        "in this neighbourhood that has another name",
    )
    neighbourhood: str | None = Field(
        None, description="Friendly mid-area name, in the locale asked for"
    )
    neighbourhood_en: str | None = Field(
        None, description="Its English name when `neighbourhood` is another language's"
    )
    msoa21cd: str
    neighbourhood_parts: int | None = Field(
        None, description="How many small areas the neighbourhood has"
    )
    local_authority: str = Field(description="In the locale asked for")
    local_authority_en: str | None = Field(None, description="Its English name when it differs")
    region: str
    nation: str = Field(description="Nation code: E, W, S, N or I (Ireland)")
    nation_name: str
    urban_rural: str
    urban_rural_label: str | None = Field(
        None, description="The urban/rural class in the requested locale (English when none)"
    )
    population: int
    overall: float | None
    overall_percentile: float | None
    overall_percentile_nation: float | None = Field(
        None, description="Percentile among the areas of its kind in the same nation"
    )
    overall_percentile_urban_rural: float | None = Field(
        None, description="Percentile among the areas of its kind in the same urban/rural class"
    )
    band: int | None = Field(
        None, description="1 (bottom fifth of the headline's base, see percentile_within) … 5 (top)"
    )
    percentile_within: Literal["all", "nation"] | None = Field(
        None,
        description="What overall_percentile and band compare against: every area of its kind "
        "(small areas, or neighbourhoods: `level`) in the build, or the area's own "
        "nation where that nation's data is thinner (headline_within in the manifest); None with "
        "no percentile",
    )
    overall_percentile_all: float | None = Field(
        None, description="Percentile among the areas of its kind in the build, whatever the rule"
    )
    overall_percentile_range: list[float] | None = Field(
        None,
        min_length=2,
        max_length=2,
        description="5–95% range of the build-wide percentile when each theme weight is "
        "nudged by about a quarter (for presets; None with custom weights)",
    )
    coverage: float | None
    preset: str
    themes: list[ThemeScore]
    strengths: list[IndicatorValue] = Field(
        description="Up to three scored measures in which it is furthest above the middle of the "
        "areas it is compared with, the best first: more than half of them are behind it"
    )
    weaknesses: list[IndicatorValue] = Field(
        description="Up to three in which it is furthest below the middle, the worst first: more "
        "than half of them are ahead of it"
    )
    compared_within: dict[Literal["nation", "urban_rural"], StrongAndWeak] = Field(
        default_factory=dict,
        description="`strengths` and `weaknesses` among the areas of its nation, and among those "
        "of its urban/rural class (by `percentile_nation` and `percentile_urban_rural`)",
    )
    key_facts: list[IndicatorValue]
    flags: list[str] = Field(default_factory=list, description="Caveats that apply to this area")
    flag_codes: list[str] = Field(
        default_factory=list,
        description="The caveats' codes (imputed, low_n, broadcast_lad, not_available, theme_gap, "
        "theme_off)",
    )
    centre: Point
    bbox: tuple[float, float, float, float]


class AreaFigure(BaseModel):
    """An area's figure for a measure that a ranking was asked about."""

    value: float | None = Field(
        None, description="In the measure's unit, as a profile and a comparison give it"
    )
    parts_met: int | None = Field(
        None,
        description="How many of the `parts` meet the limit on their own; null where the measure "
        "has no limit and for a small area",
    )
    parts: int = Field(
        1, description="The small areas with a figure that the value is the average of"
    )


class RankedArea(BaseModel):
    rank: int
    level: Level
    code: str
    name: str = Field(description="In the locale asked for")
    name_en: str | None = Field(
        None, description="The English name when `name` is another language's"
    )
    local_authority: str
    overall: float | None
    overall_percentile: float | None
    percentile_within: Literal["all", "nation"] | None = Field(
        None, description="What overall_percentile compares against (see AreaProfile)"
    )
    themes: dict[str, float | None]
    median_price: float | None = Field(
        None,
        description="Typical house price: a small area's is the median of its sales, a larger "
        "area's their geometric mean by residents, as a comparison gives it",
    )
    population: int
    centre: Point
    sort_value: float | None = Field(
        None, description="The ranked-by measure: the indicator's raw value or the theme score"
    )
    sort_score: float | None = Field(None, description="That measure as a 0–100 score")
    stability: float | None = Field(
        None,
        description="Share of plausible weightings (each theme weight nudged by about a "
        "quarter) under which this area stays in these top results, 0–1",
    )
    left_out: dict[str, float] = Field(
        default_factory=dict,
        description="Ranked by the overall or by a theme: the scored measures that this score is "
        "without, as in ComparedArea. A small area has 1 for each",
    )
    measures: dict[str, AreaFigure] = Field(
        default_factory=dict,
        description="Its figure for every measure in the result's `shown`, by the measure",
    )
    meets: list[str] = Field(
        default_factory=list,
        description="Of two filters that will do in place of each other (`or_else`), the "
        "measures of those that this area meets: one or both. Empty where there are no such two",
    )
    estimated: list[str] = Field(
        default_factory=list,
        description="The measures in `measures` and the one ranked by whose figure here is an "
        "estimate and no count, as in Comparison",
    )


class CouncilPart(BaseModel):
    """The two sides of a council that the edge of a ranking's scope divides."""

    inside: list[str] = Field(description="The counties of the scope that hold its part inside")
    outside: list[str] = Field(description="The counties that hold the rest of it")


class CoveredCouncil(BaseModel):
    """A council with small areas inside the county, or counties, a ranking covers."""

    name: str = Field(
        description="The council's name in the locale asked for, as a row's `local_authority`"
    )
    part: CouncilPart | None = Field(
        None,
        description="Set when only a part of the council is inside the scope (Stockton-on-Tees "
        "lies in County Durham and in North Yorkshire): a list of small areas has that part "
        "alone; null when all of the council is inside",
    )


class Measured(BaseModel):
    """A measure wherever a result lists one: a row of a comparison, a condition of a
    ranking (``services.measures``)."""

    measure: str = Field(description='"overall", "theme:<id>" or "indicator:<id>", as in `sort_by`')
    label: str = Field(description="The measure's label (English)")
    unit: str = Field(description='The unit of its figures; "score" for a 0–100 score')
    better: Literal["higher", "lower"] | None = Field(
        None,
        description="Which way is better; null where nobody judges it (the residents' ages) "
        "or the areas' figures are not like for like",
    )


# What `overall_excludes` says on a comparison and on a ranking alike
OVERALL_EXCLUDES = (
    "Set when the overall scores do not all rest on the same themes: nation (E, W, S, N or I) "
    "→ the ids of the themes with a weight that its areas' overall leaves out, for want of "
    "open data. A nation that leaves none out is not in it"
)


class Condition(BaseModel):
    """What every area of a ranking has to meet, in the measure's own unit. With neither limit
    given, the measure's usual one is taken (its `condition` in the catalogue)."""

    model_config = ConfigDict(extra="forbid")

    measure: MeasureName = Field(
        description='"indicator:<id>" or "theme:<id>"; an id, a label or one word ("flat", '
        '"hills") is matched too, a phrase ("not too hilly") is not'
    )
    at_most: Limit | None = None
    at_least: Limit | None = None

    @model_validator(mode="before")
    @classmethod
    def _knows_its_fields(cls, given: Any) -> Any:
        """A limit called "max" was passed over, and the default one held in its place."""
        if isinstance(given, dict) and (unknown := [k for k in given if k not in cls.model_fields]):
            said = ", ".join(repr(str(k)[:40]) for k in unknown[:3])
            raise ValueError(
                f"A condition has a measure and its limits at_most and at_least, and no {said}"
            )
        return given


class DefaultLimit(BaseModel):
    """The limit of a condition for which nobody gave one: what "near" or "quiet" means.
    One of the two is set."""

    at_most: float | None = None
    at_least: float | None = None
    by_nation: dict[str, float] = Field(
        default_factory=dict,
        description="Nation code → the figure that takes its place where a ranking's areas are "
        "all in that nation: Scotland's council tax is lower. Ireland counts crime another way, "
        "and there its own figure holds beside other nations' too",
    )


class RankFilter(Measured):
    """One condition a ranking was limited by, as it was applied: a measure and the figure
    it had to stay under or reach. ``measure`` can also be "urban_share", for the choice of
    urban or rural areas: at_least 50 is urban, at_most 50 rural."""

    at_most: float | None = Field(None, description="Areas above this are left out")
    at_least: float | None = Field(None, description="Areas below this are left out")
    at_most_by_nation: dict[str, float] = Field(
        default_factory=dict,
        description="Nation code → the figure that areas there are held to in place of `at_most`: "
        "for crime in a scope with Ireland and other nations, which count it another way. With "
        "Northern Ireland alone beside it both have one, each of which lets as large a share of "
        "its areas through, and `at_most` is the higher of them",
    )
    by_default: bool = Field(
        False,
        description="Nobody gave the limit: it is the measure's own default, at both ends if it "
        "has two",
    )
    default_end: Literal["at_most", "at_least"] | None = Field(
        None,
        description="Of a range with one end that somebody gave, the other one, which is the "
        'measure\'s own default: `at_least` for "hills, but at most 15%"',
    )
    from_profile: bool = Field(
        False, description="The limit is the budget of the user's profile, not of the question"
    )
    or_else: str | None = Field(
        None,
        description="The measure of the one other filter that will do in place of this one. Each "
        "of the two names the other, and a listed area meets at least one of them: who would pay "
        "£320,000 to buy or £1,000 a month to rent needs no area that has both",
    )
    met: int | None = Field(
        None, description="How many of the `total` areas meet this one, whatever the others do"
    )
    missing: int = Field(
        description="Of the `total` areas, how many have no figure for the measure: they are "
        "left out too, whatever their figure would have been. Each filter counts them over "
        "the whole scope, so the same area can be missing from two. Of two that have `or_else`, "
        "those without a figure for either",
    )


Side = Literal["uk", "ireland"]
NotCheckedReason = Literal[
    "not_in_nation",
    "unknown_measure",
    "about_people",
    "no_shared_scale",
    "no_figure",
    "under_every_council",
    "budget_set_aside",
    "budget_not_asked",
    "budget_any_price",
]


class NotChecked(BaseModel):
    """A condition, or a measure to show, that a ranking could not apply (the areas listed may
    or may not meet it), or a measure that a comparison has no figure for."""

    asked: str = Field(description="What was asked for, in the caller's words")
    measure: str | None = Field(None, description="The measure it means; null where none is")
    label: str = Field(description="The measure's label (English), or the caller's words")
    reason: NotCheckedReason = Field(
        description="not_in_nation: the nations in `nations` have no open data for it · "
        "unknown_measure: the index has no measure of that name · about_people: it describes "
        "who lives there, which is no condition for a place, and where there is any condition no "
        "order of the list either (it is by the overall score) · no_shared_scale: each nation "
        "makes this score its own way, so no limit "
        "holds in two · no_figure: the measure "
        "exists, but no area listed has a figure for it (one that the list was to be sorted by "
        "stands here too, and the list is by the overall score) · under_every_council: the rent "
        "in the user's profile is under the average of every council in the scope, and would "
        "have left no area · budget_set_aside: what the user's profile says that they can pay, "
        "where the question asks for expensive places · budget_not_asked: the same, where it asks "
        "about something else, such as a rent above theirs or where most students live · "
        "budget_any_price: the same, where the call asked for places at any price. None of the "
        "three where the list is within one part of a budget to buy or to rent"
    )
    nations: list[str] = Field(
        default_factory=list, description="The nations (E, W, S, N, I) here that lack it"
    )
    instead: Measured | None = Field(
        None, description="The closest measure that can be a condition here, if there is one"
    )


class Miss(BaseModel):
    measure: str = Field(description="As in `filters`, which has its limit")
    value: float = Field(description="The area's figure")


class NearMiss(BaseModel):
    """An area that comes closest to meeting every condition of a ranking."""

    code: str
    name: str = Field(description="In the locale asked for")
    name_en: str | None = Field(
        None, description="The English name when `name` is another language's"
    )
    local_authority: str
    misses: list[Miss] = Field(description="The conditions it does not meet")
    estimated: list[str] = Field(
        default_factory=list,
        description="The measures in `misses` whose figure here is an estimate and no count, as in "
        "Comparison",
    )


class OneSide(BaseModel):
    of: Side
    why: Literal["crime", "score"] = Field(
        description="crime: each side counts crime its own way, and the list is sorted by it, or "
        "somebody gave a number for one. The number is of one count: that of the place a circle "
        "is drawn around, else the UK's · score: no place was given, and the list is in the "
        "order of a score that Ireland does not make from the same figures as every nation of "
        'the UK. Ireland is ranked by itself, with `within` "Ireland"'
    )
    leaves_out: list[str] = Field(
        default_factory=list,
        description="Of a list by the overall score: the themes that Ireland's leaves out, for "
        "want of open data",
    )


class RankResult(BaseModel):
    level: Level
    within: str | None = Field(
        None,
        description="The area or place the ranking was limited to; a county's name (or "
        'several) when the scope was a county, which covers every council in it; "the UK" and '
        '"Great Britain" with their nations',
    )
    preset: str
    theme_weights: dict[str, float]
    sort_by: str = Field(
        "overall",
        description='"overall", "theme:<id>" or "indicator:<id>": what the list is ranked by',
    )
    sort_label: str | None = Field(None, description="Label of that measure (English)")
    sort_unit: str | None = Field(None, description="Unit of sort_value for an indicator")
    sort_missing: int = Field(
        0,
        description="How many areas of the scope are not ranked because they have no figure for "
        "that measure; 0 as well where a filter on the same measure counts them (`missing`)",
    )
    direction: Literal["best", "worst"] = Field(
        "best", description="best: highest first · worst: lowest first"
    )
    place: str | None = Field(
        None, description="The area or place the ranking was limited to, named on its own"
    )
    radius_km: float | None = Field(
        None, description="Set when the scope is a radius around `place` rather than an area"
    )
    covers: list[CoveredCouncil] | None = Field(
        None,
        description="When the scope is a county (or several): every council it takes in, "
        "however many. All of them are inside the scope named in `within`, including any "
        "that share the county's name with it (the council County Durham is one of four in "
        "the county County Durham); one that is only partly inside has its `part` set",
    )
    filters: list[RankFilter] = Field(
        default_factory=list,
        description="What the list was limited by, beside its scope: empty when by nothing. "
        "Every listed area meets all of them, and of two that have `or_else` at least one. With "
        "the worst first, a condition without a number on the measure of the order is none; with "
        "the best first, none where too few areas meet it to fill the list (the `note` has how "
        "many do)",
    )
    not_checked: list[NotChecked] = Field(
        default_factory=list,
        description="What was asked for and could not be applied. The list was made without it",
    )
    shown: list[Measured] = Field(
        default_factory=list,
        description="The measures whose figures stand beside each area (its `measures`): the "
        "filters', then the others asked for",
    )
    side: OneSide | None = Field(
        None,
        description="Where the scope has areas on both sides of the Irish border and the list is "
        "of one: which, and why. Areas on the other side are neither listed nor in `total`. "
        "None for a list of both, and where the scope is on one side anyway",
    )
    nations: list[str] = Field(
        default_factory=list,
        description='Where the list is of whole countries (no `within`, or "the UK", "Great '
        'Britain"): the codes of the nations that it covers',
    )
    one_nation: str | None = Field(
        None,
        description="The nation that the list is of, where it is in the order of an index that "
        "each nation makes for itself and the circle around `place` takes in more than one",
    )
    counted_in: dict[str, list[str]] = Field(
        default_factory=dict,
        description="Of a list of several nations by a theme's score: each measure that not all of "
        "them have in it → the nations that do. Who is measured by fewer can come first for that",
    )
    own_in_each: list[str] = Field(
        default_factory=list,
        description="Of a list of several nations by a theme's score: the measures in it that each "
        "nation makes or judges in its own way, such as an index of deprivation or its schools",
    )
    published_by: dict[str, list[str]] = Field(
        default_factory=dict,
        description="Of a list of several nations in the order of one figure that they do not all "
        "publish together (a price): the source → the nations that it is of",
    )
    smaller_in: list[str] = Field(
        default_factory=list,
        description="Of a list of several nations by one measure, where most of it comes from "
        "those whose areas have far fewer residents, and less than half of the areas that it is "
        "chosen from does: these nations. The fewer live in an area, the more often its figure is "
        "very low or very high",
    )
    total: int = Field(description="Areas in the scope before any filter, at this level")
    candidates: int = Field(
        description="How many of the `total` passed the filters and have the measure ranked by; "
        "`results` has only the first of them"
    )
    overall_excludes: dict[str, list[str]] = Field(
        default_factory=dict,
        description=f"{OVERALL_EXCLUDES}. Ranked by the overall, it is of all the candidates: "
        "a list of one nation's areas was still ranked against the others'",
    )
    order: str | None = Field(
        None, description="What the list is sorted by and which end is first (English)"
    )
    results: list[RankedArea]
    near_misses: list[NearMiss] = Field(
        default_factory=list,
        description="Where fewer than three areas pass the filters: up to three that miss by the "
        "least, the closest first. By how many filters they miss, then by how far on each "
        "measure's 0–100 score",
    )
    hardest: str | None = Field(
        None,
        description="Where no area passes: the measure of the filter that the fewest meet; null "
        "where two limits contradict each other",
    )
    contradictory: list[str] = Field(
        default_factory=list,
        description="The measures of which two limits were asked for that no area can meet at once "
        '("flat" and "hilly"): their filter has `at_least` above `at_most`. No area passes then, '
        "and there are no `near_misses`",
    )
    tied_with_last: int | None = Field(
        None,
        description="Ranked by one measure: how many of the candidates have exactly the last "
        "listed row's figure, compared before rounding; set when the list leaves some off",
    )
    tied_listed: int | None = Field(None, description="How many of those are listed")
    note: str | None = Field(
        None,
        description="How to speak of the councils in `covers`, of what is in `not_checked`, of the "
        "areas a filter found no figure for, of a council's one figure in all of its areas, of "
        "overalls that rest on different themes, of themes the weights switch "
        "off and of a list that leaves tied areas off (English)",
    )
    bbox: tuple[float, float, float, float] | None = None


class ComparedArea(BaseModel):
    code: str
    name: str
    level: Level
    overall: float | None = Field(
        description="One decimal for a small area, as its profile gives it; two for an "
        "average of several, as a ranking gives it. The theme scores likewise"
    )
    overall_percentile: float | None
    percentile_within: Literal["all", "nation"] | None = Field(
        None, description="What overall_percentile compares against (see AreaProfile)"
    )
    themes: dict[str, float | None]
    left_out: dict[str, float] = Field(
        default_factory=dict,
        description="The scored measures that the theme scores are without, though the area's "
        "nation has them (indicator id → the share of its residents, 0–1, whose small area has "
        "no figure); under a tenth is not said",
    )
    indicators: dict[str, float | None] = Field(
        description="Raw indicator values, to the digits a profile and a ranking give"
    )
    urban_share: float | None = Field(
        None, description="The % of its residents in urban areas; set when it was asked about"
    )


class ComparedRow(Measured):
    """One row of the table. The figures are the areas' own (``overall``, ``themes``,
    ``indicators``, ``urban_share``)."""

    best: list[str] = Field(
        default_factory=list,
        description="The codes of the areas with the best figure, more than one when they "
        "are level; empty when all are, or when `better` is null",
    )


class Comparison(BaseModel):
    preset: str
    theme_weights: dict[str, float] = Field(
        default_factory=dict, description="The weight of each theme in these scores"
    )
    indicator_weights: dict[str, float] = Field(
        default_factory=dict,
        description="Multipliers on single indicators' weights in these scores; 1 where not named",
    )
    areas: list[ComparedArea]
    rows: list[ComparedRow] = Field(
        default_factory=list,
        description="The table row by row: what was asked about (`measures`), the overall, each "
        "theme, each indicator. Which area a row favours is said here, so nobody need work out "
        "whether more is better",
    )
    measures: list[str] = Field(
        default_factory=list,
        description="The rows that were asked about, in that order, as `rows` has them "
        '("theme:safety", "indicator:coast_distance"). A measure that the areas\' nation has '
        "under another name is given by that one (`stand_ins`)",
    )
    not_checked: list[NotChecked] = Field(
        default_factory=list,
        title="Not Compared",  # the page's types are named by it, and "Not Checked" is an entry's
        description="What was asked about and has no row: no area here has a figure for it, or "
        "no measure has that name",
    )
    indicator_labels: dict[str, str]
    theme_labels: dict[str, str]
    stand_ins: dict[str, str] = Field(
        default_factory=dict,
        description="Substitute indicator → the usual indicator it stands in for, where an "
        "area's nation lacks the usual one",
    )
    across_nations: dict[str, str] = Field(
        default_factory=dict,
        description="Set when the areas are in different nations: the rows, of those with "
        "a figure in both, that the nations measure from different sources (indicator id → "
        "why, in English). A row in pounds is not among them (`published_by`)",
    )
    published_by: dict[str, dict[str, list[str]]] = Field(
        default_factory=dict,
        description="The rows in pounds whose figures come from different publishers in the "
        "areas' nations: indicator id → source → the nations it is of. They are one order",
    )
    estimated: dict[str, list[str]] = Field(
        default_factory=dict,
        description="Indicator id → the codes of the areas whose figure is an estimate from "
        "another source and no count (Greater Manchester's crime): more than half of its "
        "residents live where it is one",
    )
    overall_excludes: dict[str, list[str]] = Field(
        default_factory=dict, description=OVERALL_EXCLUDES
    )
    note: str | None = Field(
        None,
        description="How to speak of the rows in across_nations (English): each area's "
        "figure as its own nation's, never one against the other; of whose figures those of "
        "`published_by` are, and of when; of estimated figures; of "
        "overalls that rest on different themes; of themes the weights switch off; and of the "
        "measures asked about, those that are not here (`not_checked`) too",
    )


class Poi(BaseModel):
    category: str
    name: str | None
    distance_m: float
    point: Point
    source: str
    licence: str
    detail: dict = Field(default_factory=dict)


class HygieneCounts(BaseModel):
    """How many pubs are of each kind, by the last food hygiene result that is known."""

    well_run: int = Field(description="Rated 4 or 5, or in Scotland passed: no number there")
    rated_lower: int = Field(description="Rated 0 to 3, or in Scotland not passed")
    no_rating: int = Field(description="No result is known for sure, which says nothing of the pub")


class PubRatings(BaseModel):
    all_within: HygieneCounts = Field(description="Of all that `within` counts")
    listed: HygieneCounts = Field(description="Of those in `pois` alone")


class PoiResult(BaseModel):
    category: str
    origin: Point
    origin_label: str
    max_km: float = Field(description="The radius searched, in km (straight-line)")
    within: int = Field(
        description="How many there are within max_km. `pois` has only the nearest of them, up "
        "to the limit asked for: its length is not a count of what is there"
    )
    ratings: PubRatings | None = Field(
        None,
        description="Of the category `pub`: how many are well run, rated lower or without a "
        "rating. Give these, each with what it is of, and count nothing in `pois`",
    )
    not_covered: list[str] = Field(
        default_factory=list,
        description="The nations (E, W, S, N, I) that the radius takes in and the index holds "
        "no places of this category for: neither `pois` nor `within` counts any there",
    )
    note: str | None = Field(
        None,
        description="How to speak of not_covered, or of pubs none of which has a rating (English)",
    )
    pois: list[Poi]


class Contribution(BaseModel):
    theme: str
    label: str
    weight_share: float = Field(description="Share of the overall weight, 0–1")
    score: float | None
    contribution: float | None = Field(None, description="weight_share × score")
    left_out: list[str] = Field(
        default_factory=list, description="As in ThemeScore: the measures the score is without"
    )
    left_out_in_part: dict[str, float] = Field(default_factory=dict, description="As there")
    indicators: list[IndicatorValue]


class SourcePeriod(BaseModel):
    """The period a source's data describes (not when it was downloaded)."""

    label: str = Field(description="English wording, e.g. 'September 2023 to August 2026'")
    start: str | None = Field(None, description="First day of the period (ISO date)")
    end: str | None = Field(None, description="Last day of the period (ISO date)")
    kind: Literal["year", "month", "day", "range", "text"] = Field(
        "text", description="How to print the dates; 'text' means show the label"
    )


class SourceRef(BaseModel):
    id: str
    title: str
    licence: str
    attribution: str
    version: str | None = Field(None, description="The upstream version the build used")
    fetched_at: str | None = Field(None, description="When the build downloaded it (ISO 8601)")
    period: SourcePeriod | None = Field(None, description="What period the data is for")
    stale: bool = Field(False, description="The data may be out of date (see stale_reason)")
    stale_reason: Literal["newer_edition", "older_than_cadence", "none"] = Field(
        "none",
        description="A newer edition is published, or the download is older than the "
        "source's publishing cadence allows",
    )


class Explanation(BaseModel):
    level: Literal["lsoa", "msoa"] = OF_LEVEL
    code: str | None = OF_CODE
    centre_part: CentrePart | None = ITS_CENTRE
    lsoa21cd: str = Field(
        description="The small area explained, or of a neighbourhood the one in the middle"
    )
    name: str
    resolved_from: ResolvedFrom | None = Field(
        None, description="As on AreaProfile: what the reference named, if something else"
    )
    preset: str
    overall: float | None
    overall_percentile: float | None
    percentile_within: Literal["all", "nation"] | None = Field(
        None, description="What overall_percentile compares against (see AreaProfile)"
    )
    overall_percentile_nation: float | None = Field(None, description="As on AreaProfile")
    overall_percentile_urban_rural: float | None = Field(None, description="As on AreaProfile")
    contributions: list[Contribution]
    caveats: list[str]
    sources: list[SourceRef]
    note: str | None = Field(
        None,
        description="Which themes the weights switch off, so that they have no score (English)",
    )


class IndicatorBrief(BaseModel):
    """An indicator's name card: enough to pick a sort_by or a theme."""

    id: str
    theme: str
    label: str
    unit: str
    role: str
    coverage: list[str] = Field(default_factory=list, description="Nation codes it is built for")


class IndicatorInfo(BaseModel):
    id: str
    theme: str
    label: str
    description: str
    unit: str
    direction: str
    role: str
    normalise: str
    weight: float
    unit_code: str = ""
    benchmark: Literal["uk", "nation"] = "uk"
    coverage: list[str] = Field(default_factory=list, description="Nation codes it is built for")
    caveats: str | None = None
    condition: DefaultLimit | None = Field(
        None,
        description="The limit of a ranking's condition on this measure when none is given; "
        "null where it cannot be a condition",
    )
    sources: list[str]


class ProfileDraft(BaseModel):
    """What the model returns for a description of the user; checked against the
    catalogue afterwards (ids, bounds, lengths), never trusted as is."""

    preset: str = Field(description="The closest base preset: one of the preset ids listed")
    # Both maps are required, so the output schema asks for them: with a default an
    # economical model omitted them and described changes it had not made
    theme_weights: dict[str, float] = Field(
        description="Overrides 0–3 on the base preset, only for the themes the description "
        "changes (2 means twice as important as 1; 0 ignores a theme); {} for none",
    )
    indicator_weights: dict[str, float] = Field(
        description="Multipliers 0.25–3 on single scored indicators the description singles "
        "out (2 means twice as important within its theme); {} for none",
    )
    name: str = Field(description="A short name for this profile, at most 40 characters")
    rationale: str = Field(
        description="One sentence, at most 200 characters, with no numbers, saying what was "
        "turned up or down and why"
    )


class WeightProfile(BaseModel):
    """A named weighting built from a description of the user: a base preset plus
    overrides, never a new preset of its own."""

    preset: str = Field(description="Base preset id")
    theme_weights: dict[str, Weight] = Field(
        default_factory=dict, description="Overrides on the preset's theme weights"
    )
    indicator_weights: dict[str, Multiplier] = Field(
        default_factory=dict, description="Multipliers on scored indicators"
    )
    conditions: list[Condition] = Field(
        default_factory=list,
        description="The budget that the description gives, as limits that the assistant holds "
        "every ranking to: a home's price, a month's rent, or one of the two where it has both",
    )
    name: str = Field(max_length=40)
    rationale: str = Field(max_length=200)
    locale: Locale = "en"
    engine: ProfileEngine = Field(description="model: the configured model · rules: word matching")
    engine_reason: EngineReason | None = Field(
        None, description="Why the rules engine was used instead of the model"
    )
