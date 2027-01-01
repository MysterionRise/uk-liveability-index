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
from collections import Counter, defaultdict
from collections.abc import Callable, Collection, Mapping
from functools import partial
from typing import TYPE_CHECKING, Literal

from pydantic import BaseModel, Field, ValidationError
from pydantic_core import to_json

from lix_api.models import (
    CentrePart,
    ComparedRow,
    Comparison,
    Explanation,
    IndicatorValue,
    Measured,
    RankedArea,
    RankFilter,
    RankResult,
    ResolvedFrom,
)
from lix_api.services.conditions import (
    FEW,
    NO_PRICES,
    NOT_CONDITIONS,
    TYPICAL_BILL,
    end_wanted,
    ends_of,
    limit_in_words,
    spread_of,
)
from lix_api.services.measures import SCORE, URBAN, compared_rows, in_unit, measured
from lix_api.services.names import told_apart
from lix_api.services.ranking import the_place_itself
from lix_api.services.scoring import in_each_nation, resolve_weights
from lix_core.config import IndicatorSpec

if TYPE_CHECKING:
    from lix_api.agent.state import LiveabilityState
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
# What rank_areas gives at most: the areas it lists, and the measures it shows, more than a call
# can ask for
MAX_LISTED, MAX_SHOWN = 20, 24


class BriefIndicator(BaseModel):
    """A scored measure; what is not said (a value where there is none) is left out."""

    id: str
    label: str
    unit: str
    value: float | None = None
    score: float | None = None
    percentile: float | None = Field(
        None,
        description="Better than this % of areas. Where `better_than` is given, say that and "
        "`level_with` instead: this is then the middle of the areas with the same score",
    )
    better_than: float | None = Field(
        None, description="The % of areas with a lower score, where more than a tenth are level"
    )
    level_with: float | None = Field(
        None, description="The % of areas with the same score, where that is more than a tenth"
    )
    percentile_nation: float | None = None
    better_than_nation: float | None = None
    level_with_nation: float | None = None
    percentile_urban_rural: float | None = None
    better_than_urban_rural: float | None = None
    level_with_urban_rural: float | None = None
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
    level: Literal["lsoa", "msoa"] = "lsoa"
    code: str | None = None
    centre_part: CentrePart | None = None
    lsoa21cd: str
    name: str
    resolved_from: ResolvedFrom | None = None
    preset: str
    overall: float | None
    overall_percentile: float | None
    percentile_within: Literal["all", "nation"] | None = None
    overall_percentile_nation: float | None = None
    overall_percentile_urban_rural: float | None = None
    contributions: list[BriefContribution]
    note: str
    source_ids: list[str] | None = Field(
        None, description="The sources behind it; /api/v1/sources has their attributions"
    )


# What the page can be set to compare with besides every area, and how a measure stands there
PAGE_BASES = ("nation", "urban_rural")
STANDING = ("percentile", "better_than", "level_with")
OF_A_BASE = {f"{name}_{base}" for name in STANDING for base in PAGE_BASES}


def _row(v: IndicatorValue, every_base: bool) -> dict:
    kept = {"id", "label", "unit", "value", "score", *STANDING, "quality"}
    row = v.model_dump(include=kept | (OF_A_BASE if every_base else set()))
    row["stands_in_for"] = v.stands_in_for
    row["benchmark"] = "nation" if v.benchmark == "nation" else None
    row["caveats"] = None if v.quality in PLAIN_QUALITIES else v.caveats
    return {k: value for k, value in row.items() if value is not None}


def _brief(e: Explanation, sources: bool, every_base: bool) -> dict:
    left_out = {"contributions", "caveats", "sources", "note"}
    left_out |= set() if every_base else {f"overall_{name}" for name in OF_A_BASE}
    brief = BriefExplanation(
        **e.model_dump(exclude=left_out, exclude_none=True)
        | {"overall": e.overall, "overall_percentile": e.overall_percentile},
        contributions=[
            {
                **c.model_dump(exclude={"indicators"}),
                # A substitute is a context measure that stands where a scored one is missing
                "indicators": [
                    _row(v, every_base)
                    for v in c.indicators
                    if v.role == "scored" or v.stands_in_for
                ],
            }
            for c in e.contributions
        ],
        note=f"{e.note}. {NOTE}" if e.note else NOTE,
        **({"source_ids": [s.id for s in e.sources]} if sources else {}),
    )
    return brief.model_dump(mode="json", exclude_unset=True)


def brief_explanation(
    content: object, *, one_theme: bool = True, sources: bool = False, every_base: bool = False
) -> dict | None:
    """The short form of an explanation, given as the object, a dictionary or JSON text
    (the page sends an earlier turn's results back as text); None for anything else, a
    short form included. ``one_theme`` False leaves an explanation of a single theme alone:
    somebody asked for it in full. ``sources`` adds the sources' ids, for a reader without
    the page's card. ``every_base`` keeps the percentiles that `on_the_pages_base` picks from."""
    try:
        if isinstance(content, str):
            content = Explanation.model_validate_json(content)
        elif not isinstance(content, Explanation):
            content = Explanation.model_validate(content)
    except ValidationError:
        return None
    if len(content.contributions) < 2 and not one_theme:
        return None
    return _brief(content, sources, every_base)


# What a reader of a ranking's words has no use for: a box and points for the map, and what the
# words say (`_shown_in_words`, and the note for the rest)
_FOR_THE_PAGE = {
    "bbox",
    "filters",
    "not_checked",
    "shown",
    "near_misses",
    "hardest",
    "contradictory",
    "one_nation",
    "counted_in",
    "own_in_each",
    "published_by",
    "smaller_in",
}


def _the_place_itself(r: RankResult, store: "Store") -> dict | None:
    """The place a circle was drawn around, with its own figures for what the list is limited by,
    shows and is sorted by. "Drier than here": the list had every other area's rain, and the reply
    said that it could not tell, or told it from nothing. Asked for again from the ranking, which
    the page sends back, so nothing is added to that."""
    if r.radius_km is None or not r.place or len(r.place) > MAX_NAME or not r.bbox:
        return None
    west, south, east, north = r.bbox
    # A theme's score is by the weights of its measures, which only a preset's name tells
    preset = r.preset if r.preset in store.presets else None
    asked = dict.fromkeys([*(m.measure for m in r.shown), r.sort_by])
    measures = [m for m in asked if m != "overall" and (preset or not m.startswith("theme:"))]
    if not measures:
        return None
    point = round((west + east) / 2, 9), round((south + north) / 2, 9)
    try:
        area = the_place_itself(store, r.place, *point, tuple(measures[:MAX_SHOWN]), preset)
    except (LookupError, ValueError):
        return None
    if not area:
        return None
    units = {m.measure: m.unit for m in r.shown} | {r.sort_by: r.sort_unit or ""}
    return {
        "name": r.place,
        **({"neighbourhood": area.name} if area.name != r.place else {}),
        "measures": {
            _short_id(m): "no figure"
            if f.value is None
            else _figure(f.value, units.get(m, "")) + AN_ESTIMATE * (m in area.estimated)
            for m, f in area.measures.items()
        },
        "use": 'what "than here" compares with',
    }


def with_people_marked(content: object) -> list | None:
    """The list of measures with a mark on those about the residents: found there, one was asked
    for beside each area and the areas were picked by it. None where nothing is to mark."""
    if isinstance(content, str):
        content = json.loads(content)
    if not isinstance(content, list):
        return None
    rows = [i.model_dump(mode="json") if isinstance(i, BaseModel) else i for i in content]
    marked = [
        row | {"about_residents": "no reason to pick or leave out an area"}
        if isinstance(row, dict)
        and NOT_CONDITIONS.get(f"indicator:{row.get('id')}") == "about_people"
        else row
        for row in rows
    ]
    return marked if marked != rows else None


def _no_ranking_of_ours(r: RankResult) -> bool:
    """Whether a ranking has more areas, measures or near misses than a call gives, or a name
    longer than any."""
    names = [r.sort_by, r.sort_label, r.sort_unit]
    names += [x for m in (*r.shown, *r.filters) for x in (m.measure, m.label, m.unit)]
    names += [x for a in (*r.results, *r.near_misses) for x in (a.code, a.name, a.local_authority)]
    return (
        len(r.results) > MAX_LISTED
        or len(r.near_misses) > FEW
        or max(len(some) for some in (r.shown, r.filters, *(n.misses for n in r.near_misses)))
        > MAX_SHOWN
        or any(x and len(x) > MAX_NAME for x in names)
    )


def brief_ranking(
    content: object, store: "Store | None" = None, *, around: bool = True
) -> dict | None:
    """A ranking, given in any of those forms, as a list to answer from: without what is empty
    (the ``"part": null`` of each council wholly inside a county was a third of the Midlands'
    65, #413) or for the map, and with the conditions said once, in words, under the names that
    each row's figures have. The note, which says how many areas meet them and what could not
    be checked, comes last. None for anything else, and for one that has this form already: a
    list that nothing meets has no row that tells them apart, and its words would go.
    ``around``: with the figures of the place that a circle was drawn around, which are looked
    up again (`_the_place_itself`)."""
    try:
        if isinstance(content, str):
            content = json.loads(content)
        if isinstance(content, Mapping) and "measures" in content:
            return None
        if not isinstance(content, RankResult):
            content = RankResult.model_validate(content)
    except (ValueError, RecursionError):  # neither JSON nor a ranking
        return None
    if _no_ranking_of_ours(content):
        return None
    said = content.model_dump(mode="json", exclude=_FOR_THE_PAGE)
    note, order = said.pop("note"), said.pop("order")
    shown = content.shown
    # What the list is sorted by has its name and unit beside each figure, like the rest. As a
    # bare `sort_value` it was not taken for the rain, and the reply said that it was not shown
    if content.sort_by != "overall":
        said.pop("sort_label"), said.pop("sort_unit")
        if all(m.measure != content.sort_by for m in shown):
            label, unit = content.sort_label or content.sort_by, content.sort_unit or ""
            facts = measured(content.sort_by, store.indicators, {}) if store else {}
            facts |= {"measure": content.sort_by, "label": label, "unit": unit}
            shown = [*shown, Measured(**facts)]
    either = {f.measure for f in content.filters if f.or_else}
    rows = [_ranked_row(a, shown, content.sort_by, either) for a in content.results]
    if content.covers:
        said["covers"] = [c.model_dump(mode="json", exclude_none=True) for c in content.covers]
    said = {k: v for k, v in said.items() if v not in (None, [], {}) and k != "results"}
    if not content.sort_missing:
        said.pop("sort_missing", None)
    if shown:
        said["measures"] = _shown_in_words(content, shown, store)
    said["results"] = rows
    if content.near_misses:
        labels = {m.measure: m for m in content.shown}
        said["near_misses"] = [
            f"{n.name} ({n.code}), {n.local_authority}: misses "
            + " and ".join(
                f"{labels[m.measure].label if m.measure in labels else m.measure} with "
                f"{_missed(m.value, content, m.measure)}{AN_ESTIMATE * (m.measure in n.estimated)}"
                for m in n.misses
            )
            for n in content.near_misses
        ]
    if around and store and (itself := _the_place_itself(content, store)):
        said["place_itself"] = itself
    return said | {k: v for k, v in (("order", order), ("note", note)) if v}


def _short_id(measure: str) -> str:
    return measure.removeprefix("indicator:")


def _shown_in_words(r: RankResult, shown: list[Measured], store: "Store | None") -> dict[str, str]:
    """Each measure whose figure stands beside the areas: its name, its limit where it has one or
    its unit, whether the list is in its order, and which of the areas listed is first in it."""
    limits = {f.measure: f for f in r.filters}
    out = {}
    for m in shown:
        if f := limits.get(m.measure):
            words = f"{m.label}: {limit_in_words(f, whose=True)}"
            if f.or_else:
                other = next((o.label for o in r.filters if o.measure == f.or_else), f.or_else)
                words += f", or else {other}"
            if f.met is not None:
                words += f"; {f.met:,} of {r.total:,} areas meet it"
        else:
            words = f"{m.label}, {m.unit}"
        words += "; the list is in this order" * (m.measure == r.sort_by)
        ends = _ends_of_the_list(r, m, f, store)
        out[_short_id(m.measure)] = "; ".join([words, *ends])
    return out


def _ends_of_the_list(
    r: RankResult, m: Measured, limit: RankFilter | None, store: "Store | None"
) -> list[str]:
    """Which of the areas listed is the nearest, the cheapest, the lowest or the highest, with its
    figure. Read off ten rows, "the closest GP" was 947 m with 802 m on the list, and one place
    was "drier still" with more rain. Said of the end that is asked for: where the list begins,
    where its limit points, and the better one; both where nobody judges the measure and nothing
    was asked of it. Those level as printed are named together, or counted from three on.

    Nothing of who lives there, for no area is picked by it; of figures that each nation makes its
    own way, where the areas are of several; or where all areas have the same."""
    if NOT_CONDITIONS.get(m.measure) == "about_people":
        return []
    spec = store.indicators.get(_short_id(m.measure)) if store else None
    several = len({a.code[:1] for a in r.results}) > 1
    if several and (store is None or (spec and spec.benchmark == "nation")):
        return []
    figures: dict[str, tuple[float, str]] = {}
    guessed = set()
    called = Counter(a.name for a in r.results)
    for a in r.results:
        known = a.measures.get(m.measure)
        value = known.value if known else a.sort_value if m.measure == r.sort_by else None
        if value is not None:
            name = a.name if called[a.name] == 1 else f"{a.name} ({a.local_authority})"
            figures[name] = value, _figure(value, m.unit)
            guessed |= {name} if m.measure in a.estimated else set()
    ordered = [value for value, _ in figures.values()]
    if len({printed for _, printed in figures.values()}) < 2:
        return []
    wanted = set()
    if m.measure == r.sort_by:
        wanted.add(min if ordered[0] < ordered[-1] else max)
    if limit:
        wanted |= {min} if limit.at_most is not None else set()
        wanted |= {max} if limit.at_least is not None else set()
    if good := {"lower": "low", "higher": "high"}.get(m.better) or end_wanted(m.measure):
        wanted.add(min if good == "low" else max)
    out = []
    for word, end in zip(ends_of(m.measure, m.unit), (min, max), strict=True):
        if wanted and end not in wanted:
            continue
        printed = figures[end(figures, key=lambda name: figures[name][0])][1]
        names = [name for name, (_, said) in figures.items() if said == printed]
        who = _and(names) if len(names) < 3 else f"{len(names)} areas"
        out.append(
            f"{word} on this list: {who}, {printed}{AN_ESTIMATE * (not guessed.isdisjoint(names))}"
        )
    return out


AN_ESTIMATE = ", an estimate"  # after a figure that is no count


def _ranked_row(
    a: RankedArea, shown: list[Measured], sort_by: str, either: Collection[str] = ()
) -> dict:
    """An area of a ranking. A theme without a score and an area without a price keep their
    null: that is a gap in the data. Where not every small area of it meets a limit, the figure
    says how many do. ``either``: the price and the rent of somebody who would buy or rent, of
    which a row says which one is within the budget."""
    for_the_page = {"centre", "measures", "sort_value", "sort_score", "estimated", "meets"}
    row = a.model_dump(mode="json", exclude=for_the_page)
    row = {k: v for k, v in row.items() if v not in (None, {}) or k == "median_price"}
    units = {m.measure: m.unit for m in shown}
    figures = {}
    for measure, f in a.measures.items():
        words = "no figure" if f.value is None else _figure(f.value, units.get(measure, ""))
        words += AN_ESTIMATE * (measure in a.estimated)
        if measure in either and f.value is not None:
            words += ", within the budget" if measure in a.meets else ", over the budget"
        if f.parts_met is not None and f.parts_met < f.parts:
            words += f"; {f.parts_met} of {f.parts} parts meet it"
        figures[_short_id(measure)] = words
    if a.sort_value is not None:
        words = _figure(a.sort_value, units.get(sort_by, "")) + AN_ESTIMATE * (
            sort_by in a.estimated
        )
        figures.setdefault(_short_id(sort_by), words)
    return row | ({"measures": figures} if figures else {})


def _figure(value: float, unit: str) -> str:
    """As `_said` prints it. "3.37 km" beside "271 m" has its unit too."""
    return f"{_said(value, unit)}{' km' * (unit == 'km')}"


def _missed(value: float, r: RankResult, measure: str) -> str:
    """The figure of a near miss, with the decimals that tell it from the limit."""
    unit = next((m.unit for m in r.shown if m.measure == measure), "")
    limits = [
        v
        for f in r.filters
        if f.measure == measure
        for v in (f.at_most, f.at_least, *f.at_most_by_nation.values())
    ]
    said = _figure(value, unit)
    level = said in [_figure(v, unit) for v in limits if v is not None]
    return in_unit(value, unit) if level else said


# How a row is said of the lower and of the higher area. The unit tells: a price is cheaper and
# a distance nearer, and "lower" of either is one step more for a reader to go wrong in
CHEAPER, NEARER = ("cheaper", "dearer"), ("nearer", "further")
PLAIN_WORDS = ("lower", "higher")


def _said(value: float, unit: str) -> str:
    """A figure as a reply would print it, with its unit where that is a sign."""
    size = f"{value:,.0f}" if abs(value) >= 100 else f"{value:.3g}"
    if unit.startswith("£"):
        return f"£{size}"
    return f"{size} m" if unit == "metres" else f"{size}%" if unit.startswith("%") else size


def _short(value: float | None) -> float | None:
    """A figure with the digits that `_said` prints."""
    if value is None:
        return None
    return round(value) if abs(value) >= 100 else float(f"{value:.3g}")


def _rest_of(unit: str) -> str:
    """What `_said` leaves out of a unit: "£ a month" is " a month"."""
    rest = unit.removeprefix("£").removeprefix("%").strip()
    return "" if rest == "metres" else f" {rest}".rstrip()


def _comparatives(row: ComparedRow) -> tuple[str, str]:
    """The height above the sea is in metres and is no way to go, and an income in pounds is
    nothing to buy: both came into a comparison with ``Comparison.measures``. Nor is an area the
    cheaper where a typical home pays less council tax: it can have the smaller homes (#649)."""
    if row.measure.endswith("_distance"):
        return NEARER
    bought = row.unit.startswith("£") and row.measure not in NO_PRICES
    return CHEAPER if bought else PLAIN_WORDS


def _is_score(row: ComparedRow) -> bool:
    return row.measure == "overall" or row.measure.startswith("theme:")


def _most(word: str) -> str:
    return "furthest" if word == "further" else word.removesuffix("er") + "est"


# Two figures no further apart than this are level: 3% of the measure's spread over the small areas
# of all nations (from the 5th percentile to the 95th), and 2% of the figure itself. "A much better
# primary-school score" was said of 0.652 against 0.659 (#633).
# From the neighbourhoods of each council, two by two, in the releases of November and December
# 2026: of those this close on a measure that had new figures, 23% were the other way round in the
# release before (42% on the results of primary schools, 28% on prices), and of those a little
# further apart 15%. Of two in one council, two rows of 27 are level by it. Either alone is too
# wide: by the first £140,000 and £155,000 are level, for prices go up to millions, and by the
# second 1,500 and 1,530 hours of sun. £280,631 and £288,542 are not level: the dearer of those two
# was called the more affordable
LEVEL_OF_SPREAD, LEVEL_OF_FIGURE = 0.03, 0.02
Close = Callable[[float, float], bool]


def _closer_than(spread: float) -> Close:
    """Whether two figures of a measure that has this ``spread`` are level."""

    def close(a: float, b: float) -> bool:
        gap = abs(a - b)
        return gap <= LEVEL_OF_SPREAD * spread and gap <= LEVEL_OF_FIGURE * max(abs(a), abs(b))

    return close


def _as_printed(a: float, b: float) -> bool:
    """Of a measure whose spread is not known, those are level that read alike (`_level`)."""
    return False


def _in_words(
    row: ComparedRow, figures: dict[str, float], lead: list[str], theme: str, without: list[str],
    close: Close = _as_printed,
) -> str | None:  # fmt: skip
    """A row said out loud, with the area it favours first. ``figures``: by the areas' names;
    ``lead``: the areas with the best score on the measure's ``theme``; ``without``: those
    that have no figure. None where every figure is the same."""
    if len(figures) < 2 or len(set(figures.values())) < 2:
        return None
    low, high = _comparatives(row)
    # What nobody judges goes from the highest: the oldest residents, the most rain. A bill does not
    plain = low == PLAIN_WORDS[0] and row.measure != TYPICAL_BILL
    down = row.better == "higher" or (row.better is None and plain)
    order = sorted(figures, key=figures.get, reverse=down)
    word = high if down else low
    said = {name: _said(figures[name], row.unit) for name in order}
    level = _level(order, figures, said, close)
    if len(level) == 1:
        return f"{_and(order)} are {_level_at(order, said)}"
    if len(order) == 2:
        words = f"{order[0]} is the {word}: {said[order[0]]} against {said[order[1]]} in {order[1]}"
    else:
        words = f"From the {_most(word)}: {', '.join(_places(level, said))}"
    # Walkley leads Crookes on safety and has the more violent crime: a reply that knows the
    # one says the other of it. An area with no figure in the row is not part of it
    lead = [name for name in lead if name in figures]
    if lead and not {*level[0]} & {*lead}:
        verb = "score" if len(lead) > 1 else "scores"
        words += f", though {_and(lead)} {verb} {'higher' if len(order) == 2 else 'highest'}"
        words += f" on {theme}"
    return f"{words}; {_no_figure(without)}" if without else words


def _level(
    order: list[str], figures: dict[str, float], said: dict[str, str], close: Close
) -> list[list[str]]:
    """The areas of a row, those together that are level with the first of them: "2.97 against
    2.97" is no difference to a reader, and 0.652 against 0.659 says next to nothing."""
    level: list[list[str]] = []
    for name in order:
        first = level[-1][0] if level else None
        if first and (said[first] == said[name] or close(figures[first], figures[name])):
            level[-1].append(name)
        else:
            level.append([name])
    return level


def _in_levels(
    figures: dict[str, float], close: Close, unit: str = SCORE, *, up: bool = False
) -> list[list[str]]:
    """The areas from the highest figure, or ``up`` from the lowest, those together that are
    level."""
    order = sorted(figures, key=figures.get, reverse=not up)
    return _level(order, figures, {name: _said(v, unit) for name, v in figures.items()}, close)


def _printed(names: list[str], said: dict[str, str]) -> str:
    """The figures of areas that are level, each once: "74 and 73.5"."""
    return _and(list(dict.fromkeys(said[name] for name in names)))


def _level_at(names: list[str], said: dict[str, str]) -> str:
    printed = _printed(names, said)
    return f"{'level' if printed == said[names[0]] else 'about level'} at {printed}"


def _places(level: list[list[str]], said: dict[str, str]) -> list[str]:
    return [
        f"{_and(names)} {_level_at(names, said)}" if names[1:] else f"{names[0]} {said[names[0]]}"
        for names in level
    ]


def _best_and_worst(
    figures: dict[str, float], without: list[str], close: Close = _as_printed
) -> str | None:
    """A row of scores with the best area and the worst named. ``without`` as in ``_in_words``.
    None where they read alike or fewer than two have one."""
    order = sorted(figures, key=figures.get, reverse=True)
    said = {name: _said(v, SCORE) for name, v in figures.items()}
    level = _level(order, figures, said, close)
    if len({*said.values()}) < 2:
        return None
    if len(level) == 1:
        words = f"{_and(order)} are {_level_at(order, said)}"
    elif len(order) == 2:
        words = f"{order[0]} is the better: {said[order[0]]} against {said[order[1]]} in {order[1]}"
    else:
        best, *between, worst = _places(level, said)
        words = ", ".join([f"Best {best}", *(f"then {p}" for p in between), f"worst {worst}"])
    return f"{words}; {_no_figure(without)}" if without else words


def _asked_about(
    row: ComparedRow, label: str, figures: dict[str, float], words: str | None,
    without: list[str], why: str | None,
) -> str:  # fmt: skip
    """A measure that the comparison was asked about, with the answer in words: ``words``, the
    row's own, or its bare ``figures`` where no area is to be put before another."""
    if not words:
        said = {name: _said(v, row.unit) for name, v in figures.items()}
        words = _and(_places(_level([*figures], figures, said, _as_printed), said))
        words += f"; {_no_figure(without)}" if without else ""
    if why:
        words += "; not one measure in all of them, so none has more or less of it"
    unit = "" if _is_score(row) or row.unit in ("£", "%", "metres") else f", {row.unit}"
    return f"{label}{unit}: {words}"


def _no_figure(names: list[str]) -> str:
    return f"no figure for {_and(names)}"


def _and(names: list[str]) -> str:
    return " and ".join([", ".join(names[:-1]), names[-1]] if names[1:] else names)


# What each of two areas has: the rows it wins, those it loses, and those nobody judges (the
# residents' ages), which are higher in one of them and no better
BETTER, WORSE = "better_than_the_other_on", "worse_than_the_other_on"
UNJUDGED = "neither_better_nor_worse"
SCORES = (
    "Overall and the themes are scores from 0 to 100, higher is better. A theme's score does not "
    "speak for each of its measures: go by the measure's own row"
)


class _Sides:
    """A comparison of two areas, each with what it is better and what it is worse on.

    ``best_on`` told a reader what an area leads on and nothing of the rest: a sentence that
    began with the safer of two went on "and cheaper", for the dearer one, in 9 of 24 replies
    (#455). Here every row is said from each side with both figures, a price as dearer or
    cheaper, so nothing has to be turned round, and nothing is left for the table of rows but
    what cannot be said this way."""

    def __init__(self, names: list[str]):
        self.names = names
        self.of = {name: {key: [] for key in (BETTER, WORSE, UNJUDGED)} for name in names}
        self.level: list[str] = []

    def add(self, row: ComparedRow, label: str, figures: dict[str, float], close: Close) -> None:
        said = {name: _said(v, row.unit) for name, v in figures.items()}
        score = _is_score(row)
        rest = "" if score else _rest_of(row.unit)
        if len(set(said.values())) == 1:
            self.level.append(f"{label}: {said[self.names[0]]}{rest}")
            return
        if close(*figures.values()):
            each = _and([f"{said[name]} in {name}" for name in self.names])
            self.level.append(f"{label}: {each}{rest and f',{rest}'}")
            return
        low, high = _comparatives(row)
        for name, other in (self.names, self.names[::-1]):
            lower = figures[name] < figures[other]
            word = "" if score else f"{low if lower else high}, "
            key = UNJUDGED
            if row.better:
                key = BETTER if lower == (row.better == "lower") else WORSE
            self.of[name][key].append(f"{label}: {word}{said[name]} against {said[other]}{rest}")


def brief_comparison(
    content: object,
    specs: Mapping[str, IndicatorSpec],
    nations: Mapping[str, dict] | None = None,
    spread: Callable[[str], float] | None = None,
) -> dict | None:
    """A comparison as a reply goes through it, area by area: of two, what each is better and
    worse on (``_Sides``); of more, the rows each is best and worst on, and the rows with
    their figures and their order in words.

    From the object, which gives every area's figures in a block of its own, Haiku named the
    wrong area as the best for schools, or as the one with less crime, in about one
    comparison in three (#455). The rows that a reply still turned round are said once more
    at the end. ``nations``: the geography's, whose levels tell two areas of one name
    apart. ``spread``: how far a measure's figures lie apart, for what is level
    (``LEVEL_OF_SPREAD``). None for anything that is not a comparison."""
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
    called = told_apart(content.areas, nations or {})
    name_of = {a.code: name for name, a in zip(called, content.areas, strict=True)}
    sides = _Sides(called) if len(called) == 2 else None
    stands: dict[str, dict[str, list[str]]] = {
        name: {"best_on": [], "worst_on": [], "highest_on": []} for name in called
    }
    rows: dict[str, dict] = {}
    asked: list[str] = []
    alike: dict[str, dict[str, float]] = {}  # the figures of rows that can be set side by side
    # Worked out from the figures again and not read from ``content.rows``: an earlier turn's
    # result comes back from the page
    table = compared_rows(content, specs)
    near: dict[str, Close] = defaultdict(lambda: _as_printed)
    if spread:
        near |= {r.measure: _closer_than(spread(r.measure)) for r in table}
    leads: dict[str, list[str]] = {}  # theme → the areas that score best on it
    for r in table:
        if r.measure.startswith("theme:") and r.best:
            theme = r.measure.partition(":")[2]
            level = _in_levels(
                {n: s for n, a in zip(called, content.areas, strict=True)
                 if (s := a.themes.get(theme)) is not None}, near[r.measure],
            )  # fmt: skip
            leads[theme] = level[0] if len(level) > 1 else []
    for r in table:
        kind, _, ident = r.measure.partition(":")
        spec = specs.get(ident) if kind == "indicator" else None
        label = content.indicator_labels.get(ident, r.label) if kind == "indicator" else r.label

        def value(a, kind=kind, ident=ident) -> float | None:
            if kind in ("overall", URBAN):
                return a.overall if kind == "overall" else a.urban_share
            return (a.themes if kind == "theme" else a.indicators).get(ident)

        figures = {name: value(a) for name, a in zip(called, content.areas, strict=True)}
        known = {name: v for name, v in figures.items() if v is not None}
        without = [name for name in figures if name not in known]
        row = {"figures": figures}  # ``SCORES`` gives the unit of a score
        if not _is_score(r):
            row = {"unit": r.unit or None, "figures": {n: _short(v) for n, v in figures.items()}}
        first = [name_of[code] for code in r.best]
        why = content.across_nations.get(ident) if kind == "indicator" else None
        if why:
            row["not_one_measure"] = why
        else:
            alike[ident] = known
        if kind == "indicator" and (usual := content.stand_ins.get(ident)):
            row["stands_in_for"] = specs[usual].label if usual in specs else usual
        if kind == "overall" and content.overall_excludes:
            row["leaves_out"] = {
                name: [content.theme_labels.get(t, t) for t in content.overall_excludes[code[:1]]]
                for code, name in name_of.items()
                if code[:1] in content.overall_excludes
            }
        # A rent is nobody's score, and is cheaper in one of them all the same
        words, about = None, r.measure in content.measures
        if _is_score(r):
            words = _best_and_worst(known, without, near[r.measure]) if r.better else None
        elif not why and (about or r.better or r.unit.startswith("£")):
            theme = spec and content.theme_labels.get(spec.theme, spec.theme)
            lead = leads.get(spec.theme, []) if spec and r.better else []
            words = _in_words(r, known, lead, theme, without, near[r.measure])
        if about:
            asked.append(_asked_about(r, label, known, words, without, why))
        if sides:
            unlike = {"not_one_measure", "leaves_out"} & row.keys()
            if len(known) == 2 and not unlike:
                sides.add(r, label, known, near[r.measure])
            if len(known) < 2 or unlike or "stands_in_for" in row:
                rows[label] = row
            continue
        rows[label] = row | ({"in_words": words} if words and not about else {})
        if not why:
            _stand(stands, r, label, known, first, without, near[r.measure])
    kept = {"code", "level", "overall_percentile", "percentile_within"}
    kept |= {"overall"} if sides else set()  # of more areas it is a row, with its decimals
    areas = [
        {"name": name}
        | a.model_dump(mode="json", include=kept, exclude_none=True)
        | (sides.of if sides else stands)[name]
        for name, a in zip(called, content.areas, strict=True)
    ]
    brief = {"preset": content.preset, "scores": SCORES}
    brief |= ({"asked_about": asked} if asked else {}) | {"areas": areas}
    brief |= {"level_in_both": sides.level} if sides else {}
    brief |= {"rows": rows} | ({"note": content.note} if content.note else {})
    # Last, where a reply still has them in mind
    estimated = {i: [name_of.get(c) for c in codes] for i, codes in content.estimated.items()}
    if sides and (split := _split_on_crime(alike, estimated, near)):
        brief["on_crime"] = split
    # Two nations' crimes are not one count, and the note says to call nobody safer by them
    unlike = {*CRIMES} & {*content.across_nations, *content.stand_ins.values()}
    if not (sides or unlike) and (safest := _on_safety(alike, near["theme:safety"])):
        brief["on_safety"] = safest
    prices, housing = alike.get("house_price") or {}, content.theme_labels.get("housing", "housing")
    if sides and (dearer := _no_cheaper(prices, alike.get("housing") or {}, near)):
        better = sides.of[dearer][BETTER]
        better[:] = [
            f"{x}, yet dearer to buy" if x.startswith(f"{housing}: ") else x for x in better
        ]
    if to_buy := _to_buy(prices, called, near, alike.get("housing"), housing):
        brief["to_buy"] = to_buy
    return brief


# The rows of the Safety theme, said of the area with the lower figure
CRIMES = {"crime_violence": "fewer violent and sexual offences", "crime_burglary": "less burglary"}


def _split_on_crime(
    figures: dict[str, dict[str, float]],
    estimated: dict[str, list[str | None]],
    near: Mapping[str, Close],
) -> str | None:
    """Of two areas, the crime that is lower in the one with the worse Safety score. Gosforth
    has the better score and the more violent crime, and one reply in seven gave it "fewer
    violent offences" too. ``figures``: Safety's under "safety" and each crime's by its id;
    ``estimated``: the areas whose figure is no count, likewise; ``near``: what is level in a
    row, by its measure."""
    score = figures.get("safety") or {}
    if len(_in_levels(score, near["theme:safety"])) < 2:
        return None
    safer, other = sorted(score, key=score.get, reverse=True)
    against, guessed = [], set()
    for ident, words in CRIMES.items():
        crime = figures.get(ident) or {}
        if len(crime) == 2 and crime[other] < crime[safer]:
            here, there = _said(crime[other], ""), _said(crime[safer], "")
            if here != there and not near[f"indicator:{ident}"](*crime.values()):
                against.append(f"{words} ({here} against {there})")
                guessed |= {*estimated.get(ident, [])}
    if not against:
        return None
    split = f"{safer} scores higher on Safety, but {other} has {_and(against)}"
    if guessed:
        split += f". {_no_counts([name for name in (safer, other) if name in guessed])}"
    return split


def _on_safety(figures: dict[str, dict[str, float]], close: Close) -> str | None:
    """Which of three areas or more is the safest, and what may be said of one in between. Of
    Brighton (5), Bristol (33) and Bath (28) two replies of three gave safety to Bath, which is
    safer than the one that the sentence before was about (#573). ``figures`` as in
    ``_split_on_crime``."""
    score = figures.get("safety") or {}
    level = _in_levels(score, close)
    if len(level) < 2:
        return None
    safest, *middle, least = level
    said = {name: _said(v, SCORE) for name, v in score.items()}
    words = (
        f"{_and(safest)} {'are' if safest[1:] else 'is'} the safest (Safety "
        f"{_printed(safest, said)}) and {_and(least)} the least safe ({_printed(least, said)})"
    )
    between = [name for names in middle for name in names]
    if not between:
        return words
    fewest = {min(of, key=of.get) for i in CRIMES if (of := figures.get(i))}
    crime = "" if fewest & {*between} else " or crime"
    if between[1:]:
        return (
            f"{words}. {_and(between)} are in between: say than which place one of them is safer, "
            f"and not that it leads on safety{crime}"
        )
    return (
        f"{words}. {between[0]} is in between, safer than {_and(least)} alone: say than which, "
        f"and not that it leads on safety{crime}"
    )


def _no_counts(names: list[str]) -> str:
    return f"The crime figures of {_and(names)} are estimates, not counts: say so"


def estimated_crime(content: object) -> str | None:
    """What to say of the crime in an explanation or a profile where it is estimated: all of
    Greater Manchester's is, and Scotland's where the count is withheld.

    An explanation had it in each figure's `quality` and in a caveat that begins with something
    else. Asked why Manchester's centre scores low on safety, Haiku passed on the caveat's first
    half and left the estimate out in 5 replies of 15; the same words at the end of a comparison
    were followed. None where the figures are counts or there are none (a theme without crime),
    and for a profile whose flags say it already: Greater Manchester's do, Scotland's do not."""
    content = as_object(content)
    if content is None or "imputed" in (content.get("flag_codes") or []):
        return None
    of = [c.get("indicators") for c in content.get("contributions") or [] if isinstance(c, dict)]
    of += [content.get(key) for key in ("strengths", "weaknesses", "key_facts")]
    name = content.get("name") or content.get("lsoa_name")
    if isinstance(name, str) and any(
        # `recorded_crime` is Scotland's; Wales's flood risk is "imputed" too
        v.get("quality") == "imputed" and "crime" in str(v.get("id"))
        for rows in of if isinstance(rows, list)
        for v in rows if isinstance(v, dict)
    ):  # fmt: skip
        return _no_counts([name])
    return None


def _no_cheaper(
    prices: dict[str, float], score: dict[str, float], near: Mapping[str, Close]
) -> str | None:
    """The area that has the best score on housing without being the cheapest to buy, if one has:
    the score counts the homes' condition and the tax too. Of Garforth East, dearer than Far
    Headingley by £8,000 and with the better score on "Housing & affordability", 6 replies of 21
    said "more affordable"."""
    scored = {name: v for name, v in score.items() if name in prices}
    if not scored:
        return None
    cheapest = {*_in_levels(prices, near["indicator:house_price"], "£", up=True)[0]}
    best = _in_levels(scored, near["theme:housing"])[0]
    return None if cheapest & {*best} or not cheapest <= scored.keys() else best[0]


def _to_buy(
    prices: dict[str, float],
    areas: list[str],
    near: Mapping[str, Close],
    score: dict[str, float] | None = None,
    label: str = "",
) -> str | None:
    """Which area is the dearer, said once more. With this as its last words a comparison no
    longer ended in "safer and cheaper", said of the dearer of two, nor in "cheaper to reach a
    supermarket". An area without a price is named: of Dublin, Manchester and Leeds, Leeds was
    "the cheapest", and the data has no price for Dublin. Where two are about level at an end of
    the row, both are named, as in the row.
    ``score``: housing's, called ``label`` (``_no_cheaper``)."""
    said = {name: _said(v, "£") for name, v in prices.items()}
    level = _in_levels(prices, near["indicator:house_price"], "£", up=True)
    if len(level) < 2:
        return None
    # In the order that they were asked in
    cheap, *_, dear = ([name for name in prices if name in names] for names in level)
    dearer, cheaper = ("dearest", "cheapest") if len(prices) > 2 else ("dearer", "cheaper")
    without = [name for name in areas if name not in prices]
    of_these = f"The data has no price for {_and(without)}. Of the others, " if without else ""
    split = ""
    if first := _no_cheaper(prices, score or {}, near):
        higher = "highest" if len(prices) > 2 else "higher"
        split = (
            f"{first} scores {higher} on {label}, a score and not a price: don't call it more "
            "affordable to buy. "
        )
    return (
        f"{of_these}{_and(dear)} {'are' if dear[1:] else 'is'} the {dearer} to buy "
        f"({_printed(dear, said)}) and "
        f"{_and(cheap)} the {cheaper} ({_printed(cheap, said)}). {split}Say cheaper only of a "
        "price: a supermarket or a GP is nearer, a burglary rate lower"
    )


def _stand(
    stands: dict[str, dict[str, list[str]]],
    row: ComparedRow,
    label: str,
    known: dict[str, float],
    best: list[str],
    without: list[str],
    close: Close,
) -> None:
    """Add a row of three or more areas to those it is the best and the worst of. "Best on
    violent offences" reads like having the most of them: it says the lowest. ``without``: the
    areas that have no figure, for the best of two is not the best of three. With the best and
    the worst stand those that are level with it; where all are, no area is either."""
    of = f", {_no_figure(without)}" if without else ""
    indicator = not _is_score(row)
    if len(_in_levels(known, close, row.unit)) < 2:
        return

    def beside(name: str) -> str:
        level = [n for n, v in known.items() if v != known[name] and close(v, known[name])]
        return f", about level with {_and(level)}" if level else ""

    if indicator and not row.better:
        # Nobody judges it (the residents' ages): it has a highest and no best
        for name, v in known.items():
            if v == max(known.values()):
                stands[name]["highest_on"].append(label + beside(name) + of)
        return
    if not best:
        return
    low, high = _comparatives(row)
    top, bottom = (low, high) if row.better == "lower" else (high, low)
    last = (max if row.better == "lower" else min)(known.values())
    for name, v in known.items():
        if name in best:
            shown = f"{label} ({_most(top)})" if indicator and row.better == "lower" else label
            stands[name]["best_on"].append(shown + beside(name) + of)
        elif v == last:
            shown = f"{label} ({_most(bottom)})" if indicator else label
            stands[name]["worst_on"].append(shown + beside(name) + of)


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


def weights_set(content: object) -> dict | None:
    """A result that set the weights, as a dictionary; None for a call that was refused."""
    try:
        return as_object(content)
    except RecursionError:  # the page sends the conversation, and that can be anything
        return None


def weights_changed(
    was: dict, state: "LiveabilityState", store: "Store", *, themes_only: bool = False
) -> bool:
    """Whether the page has other weights now than the result ``was`` set. ``themes_only``: than
    a ranking was made with, which gives its themes' and not its measures'."""

    def weights(preset, themes, measures) -> tuple[dict, dict]:
        _, by_theme, by_measure = resolve_weights(store, preset, themes, measures)
        return by_theme, {i: m for i, m in by_measure.items() if m != 1}

    try:
        # `set_weights` names a preset with changes on it "family (adjusted)", and gives them all
        preset = str(was["preset"]).removesuffix(" (adjusted)")
        then = weights(preset, was.get("theme_weights"), was.get("indicator_weights"))
        now = weights(state.preset, state.theme_weights, state.indicator_weights)
        return then[0] != now[0] if themes_only else then != now
    except (LookupError, ValueError, TypeError, AttributeError, RecursionError):
        return False


def with_the_change(content: object, since: str | None, ranking: bool = False) -> object:
    """A result that set the weights with what to say ``since`` they were changed, and without
    what a history kept of an earlier turn. A ``ranking`` made with others loses them too: a
    reply took them for the page's, whatever stood beside them."""
    try:
        said = as_object(content)
        if said is None or not (since or "since_then" in said):
            return content
        gone = {"since_then", "theme_weights"} if since and ranking else {"since_then"}
        said = {k: v for k, v in said.items() if k not in gone}
        if since:
            said["since_then"] = since  # last, where a reply still has it in mind
        to_json(said)  # as in `as_read`
    except (TypeError, ValueError, RecursionError):
        return content
    return said


def with_its_code(content: object) -> dict | None:
    """A profile or an explanation with one ``code`` to go on with, the one of the area that
    was asked for, and its small area's named for what it is.

    The page's form has both, and "tell me about Headingley", then "compare it with Chapel
    Allerton", set one small area of Headingley against the whole of Chapel Allerton North in 21
    of 24 runs on Haiku, told to pass on the code a tool had returned. Of a neighbourhood the
    small area in its middle stands last, by its name and overall alone: no other figure of it is
    there to be taken for the neighbourhood's. None for anything else."""
    content = as_object(content)
    if content is None or not isinstance(small := content.get("lsoa21cd"), str):
        return None
    rest = {k: v for k, v in content.items() if k not in ("lsoa21cd", "code", "centre_part")}
    part = content.get("centre_part")
    rest.pop("neighbourhood_parts", None)
    if content.get("level") == "msoa":
        rest = {k: v for k, v in rest.items() if k not in ("lsoa_name", "msoa21cd")}
        if isinstance(part, dict):  # None of one that is no larger than a small area
            rest["centre_part"] = {k: part.get(k) for k in ("code", "name", "overall")}
        return {"code": content.get("code")} | rest
    named = content.get("resolved_from")
    code = named.get("code") if isinstance(named, dict) else None
    return {"code": code or small, "small_area_code": small} | rest


def _as_returned(content: object) -> object:
    """What `with_its_code` made, back in the form the tool gave: a script that keeps the
    history (the evals do) sends an earlier turn's results as the model read them."""
    if not isinstance(content, dict) or "lsoa21cd" in content:
        return content
    if "small_area_code" in content:
        rest = {k: v for k, v in content.items() if k not in ("code", "small_area_code")}
        return {"lsoa21cd": content["small_area_code"]} | rest
    if content.get("level") == "msoa":
        part = content.get("centre_part")
        small = part if isinstance(part, dict) else content
        return {"lsoa21cd": small.get("code")} | content
    return content


# The tools whose results have the scores of themes, or are ranked by them
THEME_SCORES = ("get_area_profile", "explain_score", "compare_areas", "rank_areas")


def what_is_left_out(content: object, specs: Mapping[str, IndicatorSpec]) -> str | None:
    """What to say of a theme's score that is without one of the theme's measures, in a
    profile, an explanation, a comparison or a ranking; None where every score has all of its
    own. Of a ranking it is one line for each measure, with the number of rows (#536).

    Health is 100 in Portlaoise, where no GP practice is on the map: the score is the mean of
    the distances to a pharmacy, a dentist and an emergency department, and a model that reads
    the score alone cannot say so (#524)."""
    content = as_object(content) or {}

    def dicts(listed: object) -> list[dict]:
        return [r for r in listed if isinstance(r, dict)] if isinstance(listed, list) else []

    without: list[tuple[str, object, str]] = []  # whose score, the measures, for how many
    for th in dicts(content.get("themes")) + dicts(content.get("contributions")):
        without.append((str(th.get("label")), th.get("left_out"), ""))
        some = th.get("left_out_in_part")
        for i, share in some.items() if isinstance(some, dict) else []:
            without.append((str(th.get("label")), [i], f" for {share:.0%} of its residents"))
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
    # A row that is without nothing counts as a row too: read once, it has no `left_out`
    ranked = [r.get("left_out") for r in dicts(content.get("results"))]
    ranked = [gone if isinstance(gone, dict) else {} for gone in ranked]
    for i in dict.fromkeys(i for gone in ranked for i in gone if i in specs):
        shares = [gone[i] for gone in ranked if i in gone]
        part = "" if min(shares) >= 1 else " for the share of the residents in its `left_out`"
        said.append(
            f"Of the {len(ranked)} areas listed, {len(shares)} "
            f"{'is' if len(shares) == 1 else 'are'} ranked without {specs[i].label}{part}"
        )
    return f"{'; '.join(said)}: no figure there. Say so where you give it." if said else None


def with_the_town(content: object, town_parts: Mapping[str, tuple[str, list[str]]]) -> dict | None:
    """A profile or an explanation that says it is of one part of a town, where it is.

    Asked "is Exmouth prone to flooding?" after a ranking with Exmouth Brixington in it, Haiku
    answered for Brixington, at 1.9% the driest of the town's five parts, and did not say so
    (6 of 6; the town's centre is at 22%). None for a result about anywhere else."""
    content = as_object(content)
    if content is None:
        return None
    named = content.get("resolved_from")
    if whole := content.get("level") == "msoa":
        named = {"code": content.get("code"), "name": content.get("neighbourhood")}
    if not isinstance(named, dict) or named.get("code") not in town_parts:
        return None
    town, others = town_parts[named["code"]]
    # A town in Northern Ireland is named there, and its part is the small area itself
    small = content.get("lsoa_name") or content.get("name")
    itself = named.get("kind") == "place" or (whole and not named["name"])
    part = small if itself else named.get("name")
    also = ", ".join(others[:8]) + (" and more" if len(others) > 8 else "")
    return {
        "one_part_of_a_town": f"{part} is only one part of {town}, and the "
        f"figures differ across the town. Asked about {town}, say which part this is and that "
        f"the rest may differ. Other parts: {also}."
    } | content


def _measures_on(values: object, base: str | None, store: "Store") -> object:
    """Measures with the one `percentile`, and the one `level_with`, that go by the page's base.
    Where many areas are level the percentile is the share that is behind, and not the middle:
    the assistant reads one number, and the other readers of a profile both (#680)."""
    if not isinstance(values, list):
        return values
    read = []
    for v in values:
        if not isinstance(v, dict) or not OF_A_BASE & v.keys():
            read.append(v)
            continue
        own = v.get(f"percentile_{base}")
        if own is not None:
            v = v | {name: v.get(f"{name}_{base}") for name in STANDING}
        kept = {k: x for k, x in v.items() if k not in OF_A_BASE}
        behind = kept.pop("better_than", None)
        if behind is not None:
            kept["percentile"] = behind
        if kept.get("level_with") is None:
            kept.pop("level_with", None)
        if own is not None:
            spec = store.indicators.get(str(v.get("id")))
            # Said of the nation where it is not: only England has GP ratings, and these are
            # among its areas of one type
            if base == "urban_rural" and spec and not in_each_nation(store, spec):
                kept.pop("benchmark", None)
        read.append(kept)
    return read


def _with_measures_on(content: dict, base: str | None, store: "Store") -> dict:
    """A profile or an explanation, its measures compared as the page is set to, and the
    strengths and weak spots those among the same areas: the assistant called Anniesland East's
    rain a weak spot of Glasgow's, on a page that compares Scotland's areas (#579)."""
    read = {k: v for k, v in content.items() if k != "compared_within"}
    within = content.get("compared_within")
    sides = within.get(base) if isinstance(within, dict) else None
    if isinstance(sides, dict):
        read |= {k: sides[k] for k in ("strengths", "weaknesses") if k in sides}
    for listed in ("strengths", "weaknesses", "key_facts"):
        if listed in read:
            read[listed] = _measures_on(read[listed], base, store)
    if isinstance(read.get("contributions"), list):
        read["contributions"] = [
            c | {"indicators": _measures_on(c.get("indicators"), base, store)}
            if isinstance(c, dict)
            else c
            for c in read["contributions"]
        ]
    return read


def _explained_on(content: dict, base: str | None, store: "Store") -> dict:
    """An explanation whose headline is the percentile that the profile's card shows. One from
    before it had the others has that among every area alone, and it is called so."""
    shown = content.get(f"overall_percentile_{base}")
    among_all = content.get("percentile_within") == "all"  # Ireland's is within Ireland
    read = {k: v for k, v in content.items() if k.removeprefix("overall_") not in OF_A_BASE}
    if base not in PAGE_BASES or (shown is None and not among_all):
        return read
    if shown is None:
        name = "overall_percentile"
        return {f"{name}_all" if k == name else k: v for k, v in read.items()}
    areas, index, code = store.features, store.lsoa_index, content.get("lsoa21cd")
    if content.get("level") == "msoa":
        areas, index = store.neighbourhoods, store.neighbourhood_index
        code = content.get("code")
    at = index.get(str(code))
    row = {} if at is None else areas.row(at, named=True)
    within = store.nation_names.get(row.get("nation"), "its nation")
    if base == "urban_rural":
        within = f"areas of the same type: {row.get('ruc21nm')}"
    every = {"overall_percentile_all": read.get("overall_percentile")} if among_all else {}
    return read | {"overall_percentile": shown, "percentile_within": within} | every


def on_the_pages_base(content: object, base: str | None, store: "Store") -> dict | None:
    """A profile or an explanation by what the page compares with: its measures
    (`_with_measures_on`), and as its headline the percentile that the card shows, where that is
    within each nation or each urban/rural type.

    A profile has three percentiles, and `overall_percentile` was the one among every area
    whatever the page compares with. An instruction said which to give, and "how good a place to
    live is Dundee?" was still answered with "better than 34% of the UK and Ireland", alone or
    first, in 3 replies of 5 on Haiku, beside a card that says 49% (#417). Here
    `overall_percentile`, and a theme's `percentile`, are the page's, `percentile_within` names
    their base in words, and they stand first. The one among every area keeps its name that ends
    in `_all`; the band and the range go by it, and say so. None for anything else."""
    content = as_object(content)
    if content is None:
        return None
    content = _with_measures_on(content, base, store)
    if "contributions" in content:
        return _explained_on(content, base, store)
    shown, themes = content.get(f"overall_percentile_{base}"), content.get("themes")
    if base not in PAGE_BASES or shown is None or not isinstance(themes, list):
        return content
    within = content.get("nation_name")
    if base == "urban_rural":
        kind = content.get("urban_rural_label") or content.get("urban_rural")
        within = f"areas of the same type: {kind}"
    first = {
        "overall": content.get("overall"),
        "overall_percentile": shown,
        "percentile_within": within,
    }
    rest = {
        "overall_percentile_all_range" if k == "overall_percentile_range" else k: v
        for k, v in content.items()
        if k not in first
    }
    # A script that keeps the history sends back what was read, with the band's base in it
    rest["band_within"] = content.get("band_within") or content.get("percentile_within")
    rest["themes"] = [
        th | {"percentile": th.get(f"percentile_{base}")} if isinstance(th, dict) else th
        for th in themes
    ]
    return first | rest


def as_read(
    tool: str | None,
    content: object,
    store: "Store",
    *,
    earlier: bool = True,
    base: str | None = None,
    around: bool = False,
) -> object:
    """A tool's result as the model reads it: ``content`` itself where it has no other form.
    ``earlier``: it is from an earlier turn of the conversation. ``base``: what the page compares
    with now, its `compare_within`. ``around``: as `brief_ranking` has it. One function for what
    is sent (`agent.as_the_model_reads_it`) and what is counted (`limits.conversation_chars`). A
    text that cannot be read as that tool's result is given as it came."""
    try:
        brief = _other_form(tool, content, store, earlier, base, around)
        to_json(brief)  # half a character, or lists too deep, cannot be written out again
        if tool in THEME_SCORES and (said := what_is_left_out(content, store.indicators)):
            # Last, where a reply still has it in mind
            brief = (as_object(content) if brief is None else brief) | {"left_out": said}
            to_json(brief)
    except (TypeError, ValueError, OverflowError, RecursionError):
        return content
    return content if brief is None else brief


def _other_form(
    tool: str | None,
    content: object,
    store: "Store",
    earlier: bool,
    base: str | None,
    around: bool,
) -> dict | list | None:
    if tool == "rank_areas":
        return brief_ranking(content, store, around=around)
    if tool == "set_profile" and earlier:
        # The page's state says what is held to now: the budget can have been taken off since
        said = as_object(content) or {}
        return {k: v for k, v in said.items() if k != "budget"} if "budget" in said else None
    if tool == "list_indicators":
        return with_people_marked(content)
    if tool == "compare_areas":
        nations = store.geography["nations"]
        return brief_comparison(content, store.indicators, nations, partial(spread_of, store))
    if tool in ("explain_score", "get_area_profile"):
        read = _as_returned(content)
        if tool == "explain_score":
            read = brief_explanation(read, one_theme=earlier, every_base=True) or read
        read = on_the_pages_base(read, base, store) or read
        if said := estimated_crime(read):
            read = as_object(read) | {"on_crime": said}  # last, as in a comparison
        coded = with_its_code(read)
        return with_the_town(coded or read, store.town_parts) or coded
    return None
