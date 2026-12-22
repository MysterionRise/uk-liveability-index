"""An explanation of a score as a model is given it.

The page's card opens every theme on every measure, caveat and source: 69,000 to 87,000
characters for one area. A model that was handed the same object carried it in each later
request of the conversation, and the next question that took two steps ran into the run's
token limit (#336). A model gets the themes' shares and the scored measures instead, about
a tenth of it, and can ask for one theme in full. The page, and REST, keep the whole object.
"""

from typing import Literal

from pydantic import BaseModel, Field, ValidationError

from lix_api.models import Explanation, IndicatorValue, RankResult, ResolvedFrom

NOTE = (
    "The scored measures only: explain_score with a theme gives that theme's context "
    "measures, caveats and sources too"
)
# A figure with one of these stands as it is; any other quality is an estimate of some
# kind, and its caveat goes with it
PLAIN_QUALITIES = {"ok", "not_available", "missing"}


class BriefIndicator(BaseModel):
    """A scored measure; what is not said (a value where there is none) is left out."""

    id: str
    label: str
    unit: str
    value: float | None = None
    score: float | None = None
    quality: str
    benchmark: Literal["uk", "nation"] | None = Field(
        None, description="nation: its score is a rank within the area's own nation"
    )
    stands_in_for: str | None = None
    caveats: str | None = Field(None, description="Given where the figure is an estimate")


class BriefContribution(BaseModel):
    theme: str
    label: str
    weight_share: float
    score: float | None
    contribution: float | None
    indicators: list[BriefIndicator]


class BriefExplanation(BaseModel):
    lsoa21cd: str
    name: str
    resolved_from: ResolvedFrom | None = None
    preset: str
    overall: float | None
    overall_percentile: float | None
    percentile_within: Literal["all", "nation"] | None = None
    contributions: list[BriefContribution]
    note: str
    source_ids: list[str] | None = Field(
        None, description="The sources behind it; /api/v1/sources has their attributions"
    )


def _row(v: IndicatorValue) -> dict:
    row = v.model_dump(include={"id", "label", "unit", "value", "score", "quality"})
    row["stands_in_for"] = v.stands_in_for
    row["benchmark"] = "nation" if v.benchmark == "nation" else None
    row["caveats"] = None if v.quality in PLAIN_QUALITIES else v.caveats
    return {k: value for k, value in row.items() if value is not None}


def _brief(e: Explanation, sources: bool) -> dict:
    brief = BriefExplanation(
        **e.model_dump(exclude={"contributions", "caveats", "sources"}, exclude_none=True)
        | {"overall": e.overall, "overall_percentile": e.overall_percentile},
        contributions=[
            {
                **c.model_dump(exclude={"indicators"}),
                # A substitute is a context measure that stands where a scored one is missing
                "indicators": [
                    _row(v) for v in c.indicators if v.role == "scored" or v.stands_in_for
                ],
            }
            for c in e.contributions
        ],
        note=NOTE,
        **({"source_ids": [s.id for s in e.sources]} if sources else {}),
    )
    return brief.model_dump(mode="json", exclude_unset=True)


def brief_explanation(
    content: object, *, one_theme: bool = True, sources: bool = False
) -> dict | None:
    """The short form of an explanation, given as the object, a dictionary or JSON text
    (the page sends an earlier turn's results back as text); None for anything else, a
    short form included. ``one_theme`` False leaves an explanation of a single theme alone:
    somebody asked for it in full. ``sources`` adds the sources' ids, for a reader without
    the page's card."""
    try:
        if isinstance(content, str):
            content = Explanation.model_validate_json(content)
        elif not isinstance(content, Explanation):
            content = Explanation.model_validate(content)
    except ValidationError:
        return None
    if len(content.contributions) < 2 and not one_theme:
        return None
    return _brief(content, sources)


def brief_ranking(content: object) -> dict | None:
    """A ranking, given in any of those forms, without the ``"part": null`` of each council
    that is wholly inside the county: a third of the Midlands' 65 (#413). None when there is
    none to leave out."""
    try:
        if isinstance(content, str):
            content = RankResult.model_validate_json(content)
        elif not isinstance(content, RankResult):
            content = RankResult.model_validate(content)
    except ValidationError:
        return None
    if not content.covers or all(c.part for c in content.covers):
        return None
    covers = [c.model_dump(mode="json", exclude_none=True) for c in content.covers]
    return content.model_dump(mode="json") | {"covers": covers}
