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

from lix_api.models import (
    ComparedRow,
    Comparison,
    Explanation,
    IndicatorValue,
    RankResult,
    ResolvedFrom,
)
from lix_api.services.measures import compared_rows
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


# How a row is said of the lower and of the higher area. The unit tells: a price is cheaper and
# a distance nearer, and "lower" of either is one step more for a reader to go wrong in
WORDS = {"£": ("cheaper", "dearer"), "metres": ("nearer", "further")}
PLAIN_WORDS = ("lower", "higher")


def _said(value: float, unit: str) -> str:
    """A figure as a reply would print it. The row gives the unit; only money and metres are
    read with theirs ("0.07 rate" is not)."""
    size = f"{value:,.0f}" if abs(value) >= 100 else f"{value:.3g}"
    return f"£{size}" if unit.startswith("£") else f"{size} m" if unit == "metres" else size


def _in_words(
    row: ComparedRow, figures: dict[str, float], lead: list[str], theme: str
) -> str | None:
    """A row said out loud, with the area it favours first. ``figures``: by the areas' names;
    ``lead``: the areas with the best score on the measure's ``theme``. None where every
    figure is the same."""
    if len(figures) < 2 or len(set(figures.values())) < 2:
        return None
    low, high = WORDS.get(row.unit[:1], WORDS.get(row.unit, PLAIN_WORDS))
    order = sorted(figures, key=figures.get, reverse=row.better == "higher")
    word = high if row.better == "higher" else low
    said = {name: _said(figures[name], row.unit) for name in order}
    # "2.97 against 2.97" is no difference to a reader
    level: dict[str, list[str]] = {}
    for name in order:
        level.setdefault(said[name], []).append(name)
    if len(level) == 1:
        return f"{_and(order)} are level at {said[order[0]]}"
    if len(order) == 2:
        words = f"{order[0]} is the {word}: {said[order[0]]} against {said[order[1]]} in {order[1]}"
    else:
        most = word.removesuffix("er") + "est" if word != "further" else "furthest"
        words = f"From the {most}: " + ", ".join(
            f"{_and(names)} level at {figure}" if names[1:] else f"{names[0]} {figure}"
            for figure, names in level.items()
        )
    # Walkley leads Crookes on safety and has the more violent crime: a reply that knows the
    # one says the other of it. An area with no figure in the row is not part of it
    lead = [name for name in lead if name in figures]
    if lead and said[order[0]] not in [said[name] for name in lead]:
        verb = "score" if len(lead) > 1 else "scores"
        words += f", though {_and(lead)} {verb} {'higher' if len(order) == 2 else 'highest'}"
        words += f" on {theme}"
    return words


def _and(names: list[str]) -> str:
    return " and ".join([", ".join(names[:-1]), names[-1]] if names[1:] else names)


def brief_comparison(content: object, specs: Mapping[str, IndicatorSpec]) -> dict | None:
    """A comparison row by row, as its card shows it, and for each area the rows it leads.

    From the object, which gives every area's figures in a block of its own, Haiku named the
    wrong area as the best for schools, or as the one with less crime, in about one
    comparison in three (#455). A reply goes area by area ("Walkley leads on ..."), and so
    does ``best_on``; the single figures it still turned round (the dearer of two called the
    cheaper) are said in words. None for anything that is not a comparison."""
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
    name_of = {a.code: name for name, a in zip(called, content.areas, strict=True)}
    best: dict[str, list[str]] = {name: [] for name in called}
    highest: dict[str, list[str]] = {name: [] for name in called}
    rows: dict[str, dict] = {}
    leads: dict[str, list[str]] = {}  # theme → the areas that score best on it
    # Worked out from the figures again and not read from ``content.rows``: an earlier turn's
    # result comes back from the page
    for r in compared_rows(content, specs):
        kind, _, ident = r.measure.partition(":")
        spec = specs.get(ident) if kind == "indicator" else None
        label = content.indicator_labels.get(ident, r.label) if kind == "indicator" else r.label

        def value(a, kind=kind, ident=ident) -> float | None:
            if kind == "overall":
                return a.overall
            return (a.themes if kind == "theme" else a.indicators).get(ident)

        figures = {name: value(a) for name, a in zip(called, content.areas, strict=True)}
        known = {name: v for name, v in figures.items() if v is not None}
        unit = (r.unit or None) if kind == "indicator" else "score, 0 to 100"
        row = rows[label] = {"unit": unit, "figures": figures}
        first = [name_of[code] for code in r.best]
        if kind == "theme":
            leads[ident] = first
        if r.better:
            row["better"] = r.better
        for name in first:
            # "Best on violent offences" reads like having the most of them
            best[name].append(f"{label} (lower)" if r.better == "lower" else label)
        if why := content.across_nations.get(ident) if kind == "indicator" else None:
            row["not_one_measure"] = why
        elif spec and spec.role == "context" and len(set(known.values())) > 1:
            # Nobody judges it (the residents' ages): it has a highest and no best
            for name, v in known.items():
                if v == max(known.values()):
                    highest[name].append(label)
        # A rent is nobody's score, and is cheaper in one of them all the same
        if spec and not why and (r.better or r.unit.startswith("£")):
            theme = content.theme_labels.get(spec.theme, spec.theme)
            if words := _in_words(r, known, leads.get(spec.theme, []) if r.better else [], theme):
                row["in_words"] = words
        if kind == "indicator" and (usual := content.stand_ins.get(ident)):
            row["stands_in_for"] = specs[usual].label if usual in specs else usual
    if content.overall_excludes:
        rows["Overall"]["leaves_out"] = {
            name: [content.theme_labels.get(t, t) for t in content.overall_excludes[code[:1]]]
            for code, name in name_of.items()
            if code[:1] in content.overall_excludes
        }
    kept = {"code", "level", "overall_percentile", "percentile_within"}
    areas = [
        {"name": name}
        | a.model_dump(mode="json", include=kept, exclude_none=True)
        | {"best_on": best[name], "highest_on": highest[name]}
        for name, a in zip(called, content.areas, strict=True)
    ]
    brief = {"preset": content.preset, "areas": areas, "rows": rows}
    return brief | ({"note": content.note} if content.note else {})


def as_object(content: object) -> dict | None:
    """A tool's result, given as the object, a dictionary or JSON text, as a dictionary."""
    if isinstance(content, str):
        try:
            content = json.loads(content)
        except ValueError:
            return None
    elif isinstance(content, BaseModel):
        content = content.model_dump(mode="json")
    return content if isinstance(content, dict) else None


def with_its_code(content: object) -> dict | None:
    """A profile or an explanation with one ``code`` to go on with, the one of the area that
    was asked for, and its small area's named for what it is.

    The page's form begins with the small area's, and the larger area's is inside
    ``resolved_from``. "Tell me about Headingley", then "compare it with Chapel Allerton", set
    one small area of Headingley against the whole of Chapel Allerton North in 21 of 24 runs
    on Haiku, told to pass on the code a tool had returned. None for anything else."""
    content = as_object(content)
    if content is None or not isinstance(small := content.get("lsoa21cd"), str):
        return None
    named = content.get("resolved_from")
    code = named.get("code") if isinstance(named, dict) else None
    rest = {k: v for k, v in content.items() if k != "lsoa21cd"}
    return {"code": code or small, "small_area_code": small} | rest


def _as_returned(content: object) -> object:
    """What `with_its_code` made, back in the form the tool gave: a script that keeps the
    history (the evals do) sends an earlier turn's results as the model read them."""
    if isinstance(content, dict) and "lsoa21cd" not in content and "small_area_code" in content:
        rest = {k: v for k, v in content.items() if k not in ("code", "small_area_code")}
        return {"lsoa21cd": content["small_area_code"]} | rest
    return content


# The tools whose results have a small number of areas with a score for each theme
THEME_SCORES = ("get_area_profile", "explain_score", "compare_areas")


def what_is_left_out(content: object, specs: Mapping[str, IndicatorSpec]) -> str | None:
    """What to say of a theme's score that is without one of the theme's measures, in a
    profile, an explanation or a comparison; None where every score has all of its own.

    Health is 100 in Portlaoise, where no GP practice is on the map: the score is the mean of
    the distances to a pharmacy, a dentist and an emergency department, and a model that reads
    the score alone cannot say so (#524)."""
    content = as_object(content) or {}

    def dicts(listed: object) -> list[dict]:
        return [r for r in listed if isinstance(r, dict)] if isinstance(listed, list) else []

    without: list[tuple[str, object, str]] = []  # whose score, the measures, for how many
    for th in dicts(content.get("themes")):
        without.append((str(th.get("label")), th.get("left_out"), ""))
    for c in dicts(content.get("contributions")):
        # A short form has no roles: only what is scored is in it
        gone = [
            v.get("id")
            for v in dicts(c.get("indicators"))
            if v.get("quality") == "missing" and v.get("role", "scored") == "scored"
        ]
        without.append((str(c.get("label")), gone if c.get("score") is not None else None, ""))
    themes = content.get("theme_labels")
    for area in dicts(content.get("areas")) if isinstance(themes, dict) else []:
        shares = area.get("left_out")
        for i, share in shares.items() if isinstance(shares, dict) else []:
            theme = themes.get(specs[i].theme) if i in specs else None
            some = f" for {share:.0%} of its residents" if share < 1 else ""
            without.append((f"{theme} in {area.get('name')}", [i], some))
    said = [
        f"The score for {of} is without {_and(labels)}{some}"
        for of, gone, some in without
        if isinstance(gone, list) and (labels := [specs[i].label for i in gone if i in specs])
    ]
    return f"{'; '.join(said)}: no figure there. Say so where you give it." if said else None


def with_the_town(content: object, town_parts: Mapping[str, tuple[str, list[str]]]) -> dict | None:
    """A profile or an explanation that says it is of one part of a town, where it is.

    Asked "is Exmouth prone to flooding?" after a ranking with Exmouth Brixington in it, Haiku
    answered for Brixington, at 1.9% the driest of the town's five parts, and did not say so
    (6 of 6; the town's centre is at 22%). None for a result about anywhere else."""
    content = as_object(content)
    if content is None or not isinstance(content.get("resolved_from"), dict):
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
        if tool in THEME_SCORES and (said := what_is_left_out(content, store.indicators)):
            # Last, where a reply still has it in mind
            brief = (as_object(content) if brief is None else brief) | {"left_out": said}
            to_json(brief)
    except (TypeError, ValueError, RecursionError):
        return content
    return content if brief is None else brief


def _other_form(tool: str | None, content: object, store: "Store", earlier: bool) -> dict | None:
    if tool == "rank_areas":
        return brief_ranking(content)
    if tool == "compare_areas":
        return brief_comparison(content, store.indicators)
    if tool in ("explain_score", "get_area_profile"):
        read = _as_returned(content)
        if tool == "explain_score":
            read = brief_explanation(read, one_theme=earlier) or read
        coded = with_its_code(read)
        return with_the_town(coded or read, store.town_parts) or coded
    return None
