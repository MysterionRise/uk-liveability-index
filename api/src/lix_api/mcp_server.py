"""MCP server: the index's read-only tools for any MCP client (Claude Desktop, IDEs, ...).

Mounted at /mcp (streamable HTTP). Same services as the web assistant, without the
page state: weights are passed explicitly instead. Arguments carry the REST API's
bounds, so a client gets a validation error rather than a traceback or an unbounded
query, and every tool is annotated read-only so clients need not ask before each call.
"""

from importlib.metadata import version
from typing import Annotated, Literal

from fastmcp import FastMCP
from pydantic import BaseModel, Field, TypeAdapter

from lix_api.agent.brief import BriefExplanation, brief_explanation, estimated_crime
from lix_api.models import (
    MAX_ALSO_SHOW,
    MAX_CONDITIONS,
    AreaProfile,
    Comparison,
    Condition,
    Explanation,
    IndicatorBrief,
    IndicatorInfo,
    Level,
    MeasureName,
    Place,
    PoiResult,
    RankResult,
    ThemeWeightMap,
)
from lix_api.services import areas, catalogue, compare, explain, pois, ranking, search
from lix_api.store import get_store

READ_ONLY = {
    "readOnlyHint": True,
    "destructiveHint": False,
    "idempotentHint": True,
    "openWorldHint": False,
}
Ref = Annotated[str, Field(min_length=1, max_length=search.MAX_REF)]
Preset = Annotated[str, Field(max_length=40)] | None
# The model on the client's side reads every character of a reply, and the catalogue's
# longest caveats run past 500: the detail cards carry the start of each (REST's
# /indicators has them whole)
MAX_CAVEAT_CHARS = 300

mcp = FastMCP(
    "UK Liveability Index",
    version=version("lix-api"),
    instructions=(
        "Scores for neighbourhoods of the UK and Ireland across nine themes, built from open data; "
        "the data pack says which nations are covered (see get_area_profile.nation_name). "
        "Scores are 0–100, higher is better, with country-wide and within-nation "
        "percentiles; how good an area is in one measure is that measure's percentile, for each "
        "is scored on a scale of its own. Where a measure has `better_than`, many areas have the "
        'same score: quote that and `level_with` ("better than 33%, level with 67%"), and not '
        "the percentile. Use search_place to resolve names, then profile, rank, "
        "compare or explain areas. Refer to an area a tool has returned by its code: its name "
        "can be another area's. A profile or an explanation of a town or a neighbourhood is of "
        "the whole neighbourhood; one of a council or a postcode district is of one small area of "
        "it. Each has a code for each use: `code_to_compare`, the area asked for, goes to "
        "compare_areas; `code_to_explain`, the area the figures are of, goes to explain_score "
        "and get_area_profile; `code_to_look_around`, where the place itself is, goes to "
        "nearest_pois."
    ),
)


class CodeToExplain(BaseModel):
    code_to_explain: str = Field(
        description="The area these figures are of: for explain_score and another "
        "get_area_profile. By the other codes they may take another area"
    )


class Codes(CodeToExplain):
    """What a client goes on with. The page's assistant is told which card a code is from; a
    client over MCP has no page, and with one code either the comparison or the explanation
    was of another area than the one it had just read about."""

    code_to_compare: str | None = Field(
        default=None,
        description="The neighbourhood or council that was asked for: for compare_areas. None "
        "where a small area was asked for: compare that by `code_to_explain`, or, where the code "
        "is from an earlier profile, by the `code_to_compare` of that profile",
    )
    code_to_look_around: str | None = Field(
        default=None,
        description="The small area that has the centre of the place asked for: for nearest_pois. "
        "From the middle of the neighbourhood a village can be kilometres away",
    )


OnCrime = Annotated[
    str | None,
    Field(description="Set where the crime figures are estimates and not counts: what to say of "
          "them. A profile that has the code `imputed` says it in its `flags`"),
]  # fmt: skip


class ProfileWithCodes(AreaProfile, Codes):
    on_crime: OnCrime = None


class BesideAnExplanation(Codes):
    on_crime: OnCrime = None


def _codes(result: AreaProfile | Explanation, area: str) -> dict[str, str]:
    """Asked by the small area's own code after a profile, the code to compare is the first
    profile's, and one of the small area would take its place. ``area``: the reference. A place
    that lies next door to the neighbourhood of its name has its centre outside the card (#661)."""
    store, named = get_store(), result.resolved_from
    place = search.resolve_area(store, area)[1]
    its_own = place.lsoa21cd if place and place.kind == "place" else None
    codes = {
        "code_to_explain": result.code,
        "code_to_look_around": its_own if its_own in store.lsoa_index else result.lsoa21cd,
    }
    if result.level == "msoa":
        return codes | {"code_to_compare": result.code}
    return codes | ({"code_to_compare": named.code} if named else {})


@mcp.tool(annotations=READ_ONLY)
def search_place(query: Ref) -> list[Place]:
    """Find places matching a name, postcode or area code (best first)."""
    store = get_store()
    return [search.as_shown(store, p) for p in search.search_place(store, query, limit=6)]


@mcp.tool(annotations=READ_ONLY)
def get_area_profile(area: Ref, preset: Preset = None) -> ProfileWithCodes:
    """Profile a neighbourhood: overall and theme scores, strengths, weaknesses, key facts.

    preset: balanced (default), family, young_professional, retiree or commuter.
    """
    profile = areas.area_profile(get_store(), area, preset=preset)
    profile.compared_within = {}  # for a page that is set to it; each measure has its percentiles
    return ProfileWithCodes(
        **dict(profile), **_codes(profile, area), on_crime=estimated_crime(profile)
    )


@mcp.tool(annotations=READ_ONLY)
def rank_areas(
    within: Annotated[
        str | None, Field(max_length=search.MAX_REF, description=ranking.WITHIN_DOC)
    ] = None,
    radius_km: Annotated[float, Field(gt=0, le=200)] | None = None,
    level: Level = "msoa",
    preset: Preset = None,
    theme_weights: ThemeWeightMap | None = None,
    max_median_price: Annotated[
        float | None, Field(ge=0, description=ranking.PRICE_CAP_DOC)
    ] = None,
    limit: Annotated[int, Field(ge=1, le=25)] = 10,
    sort_by: Annotated[str, Field(max_length=80)] = "overall",
    direction: Literal["best", "worst"] = "best",
    conditions: Annotated[
        list[Condition] | None,
        Field(max_length=MAX_CONDITIONS, description=ranking.CONDITIONS_DOC),
    ] = None,
    also_show: Annotated[
        list[MeasureName] | None,
        Field(max_length=MAX_ALSO_SHOW, description=ranking.ALSO_SHOW_DOC),
    ] = None,
) -> RankResult:
    """Rank areas best first (or worst first), optionally within a place/area and under a
    house price; a county as ``within`` ("Devon", "Yorkshire") covers every council in it
    and the result's ``within`` names what was used. ``sort_by`` ("theme:<id>" or
    "indicator:<id>") ranks by one measure instead: deprivation is "indicator:imd", one
    nation at a time, and not a low overall score. ``level``: lsoa (small area), msoa
    (neighbourhood, the default), lad (council), region or nation. ``theme_weights``: theme
    id → 0–3, over the preset. A question with several needs ("near the sea, no flooding, a
    doctor without the car") is one call with ``conditions``; the result's ``not_checked`` names
    what could not be applied, and ``candidates`` is how many areas meet all the others."""
    return ranking.rank_areas(
        get_store(), within=within, radius_km=radius_km, level=level, preset=preset,
        theme_weights=theme_weights, max_median_price=max_median_price,
        limit=limit, sort_by=sort_by, direction=direction, conditions=conditions,
        also_show=also_show,
    )  # fmt: skip


@mcp.tool(annotations=READ_ONLY)
def compare_areas(
    areas: Annotated[list[Ref], Field(min_length=2, max_length=5)],
    preset: Preset = None,
    measures: Annotated[
        list[MeasureName] | None,
        Field(max_length=MAX_ALSO_SHOW, description=compare.MEASURES_DOC),
    ] = None,
) -> Comparison:
    """Compare 2–5 areas side by side."""
    return compare.compare_areas(get_store(), areas, preset=preset, measures=measures)


@mcp.tool(annotations=READ_ONLY)
def nearest_pois(
    category: Annotated[str, Field(min_length=1, max_length=50)],
    near: Ref,
    max_km: Annotated[float, Field(gt=0, le=pois.MAX_KM)] = 2.0,
    limit: Annotated[int, Field(ge=1, le=25)] = 10,
) -> PoiResult:
    """Nearest places of a category (well_run_pub, gp, primary_school, supermarket, ...).
    A well-run pub has a food hygiene rating of 4 or 5; in Scotland it passed, and there is
    no number; Ireland publishes no ratings, so there are none.
    `within` is how many there are in the radius; `pois` lists only the nearest of them. For
    the category pub, `ratings` counts the well-run ones, of all and of those listed."""
    return pois.nearest_pois(get_store(), category, near, max_km, limit)


# Either form is the result itself: a union as the return type would wrap both in
# {"result": ...}, and move what a client already reads
EXPLANATION_SCHEMA = {
    **BesideAnExplanation.model_json_schema(mode="serialization"),
    **TypeAdapter(BriefExplanation | Explanation).json_schema(mode="serialization"),
    "required": ["code_to_explain"],
}


@mcp.tool(annotations=READ_ONLY, output_schema=EXPLANATION_SCHEMA)
def explain_score(
    area: Ref, theme: Annotated[str, Field(max_length=40)] | None = None, preset: Preset = None
):
    """Why an area scores what it does, theme by theme: each theme's share and its scored
    indicators, with the ids of the sources. With a ``theme`` (safety, transport, ...), that
    theme in full: its context measures, caveats and sources too."""
    explanation = explain.explain_score(get_store(), area, theme=theme, preset=preset)
    brief = brief_explanation(explanation, one_theme=False, sources=True)
    said = estimated_crime(explanation)
    return (
        _codes(explanation, area)
        | (brief or explanation.model_dump(mode="json"))
        | ({"on_crime": said} if said else {})
    )


@mcp.tool(annotations=READ_ONLY)
def list_indicators(
    theme: Annotated[str, Field(max_length=40)] | None = None, detail: bool = False
) -> list[IndicatorBrief] | list[IndicatorInfo]:
    """What the index measures: each indicator's id, label, theme, unit, role and the
    nations it covers; ``theme`` (safety, transport, ...) limits the list to one theme.

    ``detail`` adds descriptions, sources and caveats (a long caveat is cut short and
    ends "…") and needs a ``theme``: the whole catalogue in detail is about 70,000
    characters, more than a question is worth.
    """
    store = get_store()
    if detail and theme is None:
        # Cutting the caveats saved 2,000 characters of 70,000; a theme at a time is 4,000
        # to 20,000 (#230). REST's /indicators still gives everything at once
        raise ValueError(
            "detail needs a theme: list_indicators(theme=..., detail=true) with one of "
            + ", ".join(store.themes)
        )
    return catalogue.list_indicators(store, theme, detail=detail, max_caveat=MAX_CAVEAT_CHARS)
