"""Tool results as a model is given them, where the page's card needs another form.

The page's card opens every theme on every measure, caveat and source: 69,000 to 87,000
characters for one area. A model that was handed the same object carried it in each later
request of the conversation, and the next question that took two steps ran into the run's
token limit (#336). A model gets the themes' shares and the scored measures instead, about
a tenth of it, and can ask for one theme in full. The page, and REST, keep the whole object.

A comparison goes the other way: the page's table marks the best area in each score's row, and
the object holds each area's figures apart, without units or which way is better (#455).
"""

import json
from collections.abc import Mapping
from typing import TYPE_CHECKING, Literal

from pydantic import BaseModel, Field, ValidationError
from pydantic_core import to_json

from lix_api.models import Comparison, Explanation, IndicatorValue, RankResult, ResolvedFrom
from lix_core.config import IndicatorSpec

if TYPE_CHECKING:
    from lix_api.store import Store

NOTE = (
    "The scored measures only: explain_score with a theme gives that theme's context "
    "measures, caveats and sources too"
)
# A figure with one of these stands as it is; any other quality is an estimate of some
# kind, and its caveat goes with it
PLAIN_QUALITIES = {"ok", "not_available", "missing"}
# What compare_areas gives at most: the areas it takes, and the length of an area's name.
# Each row of the table repeats every name
MAX_COMPARED, MAX_NAME = 5, 200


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


def brief_comparison(content: object, specs: Mapping[str, IndicatorSpec]) -> dict | None:
    """A comparison row by row, as its card shows it, and for each area the rows it leads.

    From the object, which gives every area's figures in a block of its own, Haiku named the
    wrong area as the best for schools, or as the one with less crime, in about one
    comparison in three (#455). A reply goes area by area ("Walkley leads on ..."), and so
    does ``best_on``. None for anything that is not a comparison."""
    try:
        if isinstance(content, str):
            content = Comparison.model_validate_json(content)
        elif not isinstance(content, Comparison):
            content = Comparison.model_validate(content)
    except ValidationError:
        return None
    if (
        len(content.areas) > MAX_COMPARED
        or any(len(a.name) + len(a.code) > MAX_NAME for a in content.areas)
        or len(content.indicator_labels) + len(content.theme_labels) > 2 * len(specs)
    ):
        return None  # no comparison of ours
    names = [a.name for a in content.areas]
    called = [a.name if names.count(a.name) == 1 else f"{a.name} ({a.code})" for a in content.areas]
    best: dict[str, list[str]] = {name: [] for name in called}
    highest: dict[str, list[str]] = {name: [] for name in called}
    rows: dict[str, dict] = {}

    def add(label: str, unit: str | None, value, better: str | None, into: dict | None) -> None:
        figures = {name: value(a) for name, a in zip(called, content.areas, strict=True)}
        rows[label] = {"unit": unit, "figures": figures}
        if better:
            rows[label]["better"] = better
        known = {name: v for name, v in figures.items() if v is not None}
        if into is None or len(known) < 2:
            return
        top = (min if better == "lower" else max)(known.values())
        first = [name for name, v in known.items() if v == top]
        for name in first if len(first) < len(known) else []:
            # "Best on violent offences" reads like having the most of them
            into[name].append(f"{label} (lower)" if better == "lower" else label)

    score = "score, 0 to 100"
    add("Overall", score, lambda a: a.overall, "higher", best)
    for theme, label in content.theme_labels.items():
        add(label, score, lambda a, t=theme: a.themes.get(t), "higher", best)
    for i, label in content.indicator_labels.items():
        spec = specs.get(i)
        if spec is None or i in content.across_nations:
            # Not one measure in these nations: no area has the better figure (#332)
            better, into = None, None
        elif spec.role == "context":
            # Nobody judges it (the residents' ages): it has a highest and no best
            better, into = None, highest
        else:
            better, into = spec.direction.removesuffix("_better"), best
        add(label, spec.unit if spec else None, lambda a, i=i: a.indicators.get(i), better, into)
        if usual := content.stand_ins.get(i):
            rows[label]["stands_in_for"] = specs[usual].label if usual in specs else usual
        if why := content.across_nations.get(i):
            rows[label]["not_one_measure"] = why
    kept = {"code", "level", "overall_percentile", "percentile_within"}
    areas = [
        {"name": name}
        | a.model_dump(mode="json", include=kept, exclude_none=True)
        | {"best_on": best[name], "highest_on": highest[name]}
        for name, a in zip(called, content.areas, strict=True)
    ]
    brief = {"preset": content.preset, "areas": areas, "rows": rows}
    return brief | ({"note": content.note} if content.note else {})


def with_the_town(content: object, town_parts: Mapping[str, tuple[str, list[str]]]) -> dict | None:
    """A profile or an explanation that says it is of one part of a town, where it is.

    Asked "is Exmouth prone to flooding?" after a ranking with Exmouth Brixington in it, Haiku
    answered for Brixington, at 1.9% the driest of the town's five parts, and did not say so
    (6 of 6; the town's centre is at 22%). None for a result about anywhere else."""
    if isinstance(content, str):
        try:
            content = json.loads(content)
        except ValueError:
            return None
    elif isinstance(content, BaseModel):
        content = content.model_dump(mode="json")
    if not isinstance(content, dict) or not isinstance(content.get("resolved_from"), dict):
        return None
    named = content["resolved_from"]
    if named.get("code") not in town_parts:
        return None
    town, others = town_parts[named["code"]]
    also = ", ".join(others[:8]) + (" and more" if len(others) > 8 else "")
    return {
        "one_part_of_a_town": f"{named.get('name')} is only one part of {town}, and the "
        f"figures differ across the town. Asked about {town}, say which part this is and that "
        f"the rest may differ. Other parts: {also}."
    } | content


def as_read(tool: str | None, content: object, store: "Store", *, earlier: bool = True) -> object:
    """A tool's result as the model reads it: ``content`` itself where it has no other form.
    ``earlier``: it is from an earlier turn of the conversation. One function for what is sent
    (`agent.as_the_model_reads_it`) and what is counted (`limits.conversation_chars`). A text
    that cannot be read as that tool's result is given as it came."""
    try:
        brief = _other_form(tool, content, store, earlier)
        to_json(brief)  # half a character, or lists too deep, cannot be written out again
    except (TypeError, ValueError, RecursionError):
        return content
    return content if brief is None else brief


def _other_form(tool: str | None, content: object, store: "Store", earlier: bool) -> dict | None:
    if tool == "rank_areas":
        return brief_ranking(content)
    if tool == "compare_areas":
        return brief_comparison(content, store.indicators)
    if tool in ("explain_score", "get_area_profile"):
        brief = brief_explanation(content, one_theme=earlier) if tool == "explain_score" else None
        return with_the_town(content if brief is None else brief, store.town_parts) or brief
    return None
