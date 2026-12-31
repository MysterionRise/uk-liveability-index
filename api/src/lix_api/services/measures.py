"""What a measure is: its name, its unit and which way is better, said in one place.

A comparison's rows, a ranking's conditions and what the assistant's model reads of either
take it from here, so that no two of them can differ on whether £258,832 is the better of two
prices (#455)."""

from collections.abc import Mapping
from typing import Literal

from lix_api.models import ComparedRow, Comparison
from lix_core.config import IndicatorSpec

SCORE = "score"  # the unit of a theme and of the overall: 0 to 100, higher is better
# The share of an area's people who live in small areas that count as urban
URBAN = "urban_share"


def measured(
    measure: str, specs: Mapping[str, IndicatorSpec], themes: Mapping[str, str]
) -> dict[str, str | None]:
    """The ``label``, ``unit`` and ``better`` of "overall", "theme:<id>", "indicator:<id>" or
    ``URBAN``.
    ``themes``: theme id → its label. Nobody judges a context measure (the residents' ages):
    its ``better`` is None."""
    kind, _, ident = measure.partition(":")
    if measure == URBAN:
        return {"measure": URBAN, "label": "Residents in urban areas", "unit": "%", "better": None}
    if kind != "indicator":
        label = "Overall" if kind == "overall" else themes.get(ident, ident)
        return {"measure": measure, "label": label, "unit": SCORE, "better": "higher"}
    spec = specs.get(ident)
    better: Literal["higher", "lower"] | None = None
    if spec and spec.role != "context":
        better = "lower" if spec.direction == "lower_better" else "higher"
    return {
        "measure": measure,
        "label": spec.label if spec else ident,
        "unit": spec.unit if spec else "",
        "better": better,
    }


def on_a_scale(unit: str) -> bool:
    """Whether a figure in ``unit`` is a mark on a scale of the index's own or a register's."""
    return unit.startswith((SCORE, "index", "quality", "rating", "class"))


def in_unit(value: float, unit: str) -> str:
    """A limit with its unit, as a sentence has it: "1,200 metres", "£1,000 a month", "5% of
    homes", "0.5 (index 0–1)"."""
    number = f"{value:,.6f}".rstrip("0").rstrip(".")
    if unit[:1] in ("£", "%"):
        return f"£{number}{unit[1:]}" if unit[0] == "£" else f"{number}{unit}"
    if unit == SCORE:
        return f"{number} of 100"
    return f"{number} ({unit})" if on_a_scale(unit) else f"{number} {unit}"


def compared_rows(c: Comparison, specs: Mapping[str, IndicatorSpec]) -> list[ComparedRow]:
    """Every row of a comparison in its card's order, the measures it was asked about first
    (``Comparison.measures``), each with the areas it favours: none
    where nobody judges the measure, where fewer than two areas have it or all are level, and
    where the figures are not like for like. That is a row the areas' nations measure from
    different sources (#332), and an overall that rests on other themes in one of them (#410)."""
    values = {"overall": [a.overall for a in c.areas]}
    values |= {f"theme:{t}": [a.themes.get(t) for a in c.areas] for t in c.theme_labels}
    values |= {f"indicator:{i}": [a.indicators.get(i) for a in c.areas] for i in c.indicator_labels}
    if URBAN in c.measures:
        values[URBAN] = [a.urban_share for a in c.areas]
    asked = {m: values[m] for m in c.measures if m in values}
    values = asked | values  # keeps the place of a key that both have
    unlike = {f"indicator:{i}" for i in c.across_nations} | (
        {"overall"} if c.overall_excludes else set()
    )
    rows = []
    for measure, figures in values.items():
        facts = measured(measure, specs, c.theme_labels)
        if measure in unlike:
            facts["better"] = None
        known = {a.code: v for a, v in zip(c.areas, figures, strict=True) if v is not None}
        best: list[str] = []
        if facts["better"] and len(known) > 1:
            top = (min if facts["better"] == "lower" else max)(known.values())
            first = [code for code, v in known.items() if v == top]
            best = first if len(first) < len(known) else []
        rows.append(ComparedRow(**facts, best=best))
    return rows
