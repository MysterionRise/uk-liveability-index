"""What a card is made of: one small area, or a whole neighbourhood with figures of its own.

Who asks for Headingley means the neighbourhood, and the card was of one of its small areas: in
42 of 186 towns it named a strength or a weak spot that is on the other side of the middle for the
whole (#256). A list and a comparison average a neighbourhood's small areas by their residents. Here
a card does the same, and compares the result with the other neighbourhoods."""

from dataclasses import dataclass
from typing import Literal

import polars as pl

from lix_api.models import Place
from lix_api.services.scoring import (
    ThemeWeights,
    percentile_of_one,
    scores_for,
    weighted_mean_of,
)
from lix_api.services.search import named_area
from lix_api.store import Store
from lix_core.scoring import RANKED_DIGITS
from lix_core.uncertainty import interval_of

# What is said of a figure. One that was copied down from the neighbourhood is its own here, but
# for recorded crime in Ireland: it is by Garda sub-district, and most hold several neighbourhoods
SAID = ("imputed", "low_n", "broadcast_lad", "capped")
# What the residents' majority decides where a neighbourhood has more than one: the class that it
# is compared within, and then the finer one in it
_CLASS = ("ruc_class", "ruc21cd", "ruc21nm", "urban")


def _quality(features: pl.DataFrame, ident: str) -> pl.Expr:
    """The quality of a neighbourhood's figure: what holds for more than half of its residents, as
    `estimated` has it. Without a figure, whether its nation has the measure at all."""
    people, own = pl.col("population").cast(pl.Float64), pl.col(f"q__{ident}")
    has = set(features[f"q__{ident}"].unique().cast(pl.String).to_list())

    def most(level: str) -> pl.Expr:
        return people.filter(own == level).sum() * 2 > people.sum()

    lacks = pl.lit("missing")
    if "not_available" in has:
        lacks = pl.when(most("not_available")).then(pl.lit("not_available")).otherwise(lacks)
    said = pl.when(pl.col(f"raw__{ident}").is_null().all()).then(lacks)
    for level in SAID:
        if level in has:
            said = said.when(most(level)).then(pl.lit(level))
    if ident.startswith("crime_") and "broadcast_msoa" in has:
        wider = (pl.col("nation").first() == "I") & most("broadcast_msoa")
        said = said.when(wider).then(pl.lit("broadcast_msoa"))
    return said.otherwise(pl.lit("ok")).alias(f"q__{ident}")


def neighbourhoods(features: pl.DataFrame) -> pl.DataFrame:
    """A row for each neighbourhood with the columns that a small area has, in the order of its
    first small area. Each figure is the one that a list and a comparison give
    (``weighted_mean_of``); its urban/rural class is that of most residents."""
    people = pl.col("population").cast(pl.Float64)
    figures = [c for c in features.columns if c.startswith(("raw__", "n__"))]
    measured = [c for c in features.columns if c.startswith("q__")]
    same = ("msoa_name", "lad_cd", "lad_nm", "rgn_", "nation", "ctry_cd")
    same = [c for c in features.columns if c.startswith(same)]  # no council divides one
    kinds = [c for c in _CLASS if c in features.columns]
    homes = (
        features.group_by("msoa21cd", *kinds)
        .agg(pl.col("population").sum().alias("__people"))
        .with_columns(
            pl.col("__people").sum().over("msoa21cd", *kinds[:1]).alias("__alike")
        )
        .sort(
            "__alike", *kinds[:1], "__people", *kinds[1:],
            descending=[True, False, True, *(False for _ in kinds[1:])], nulls_last=True,
        )
        .unique("msoa21cd", keep="first", maintain_order=True)
        .drop("__people", "__alike")
    )  # fmt: skip
    return (
        features.group_by("msoa21cd", maintain_order=True)
        .agg(
            pl.col(same).first(),
            pl.col("population").sum(),
            *(((pl.col(c) * people).sum() / people.sum()).alias(c) for c in ("pwc_lat", "pwc_lon")),
            pl.col("bbox_w", "bbox_s").min(),
            pl.col("bbox_e", "bbox_n").max(),
            *(weighted_mean_of(c).alias(c) for c in figures),
            *(_quality(features, c.removeprefix("q__")) for c in measured),
        )
        .join(homes, on="msoa21cd", how="left", maintain_order="left")
    )


@dataclass(frozen=True)
class Card:
    """One area as its card needs it, among the others of its level."""

    level: Literal["lsoa", "msoa"]
    code: str
    at: int  # its row in `areas` and in `every`
    row: dict  # its figures, under the names of the features' columns
    scores: dict  # its scores and percentiles, under those of `scores_for`
    areas: pl.DataFrame  # the features of every area of the level
    every: pl.DataFrame  # and their scores, in the same order
    ranked: pl.DataFrame  # and what `better_than` ranks a measure in
    parts: pl.DataFrame  # the features of its small areas
    part_scores: pl.DataFrame  # and their scores
    small: pl.DataFrame  # the scores of every small area

    def range_by(self, preset: str, themes: ThemeWeights) -> tuple[float | None, float | None]:
        """How far its percentile goes when the weights of a preset are nudged. The pack has that
        of every small area."""
        if self.level == "lsoa":
            return self.row.get(f"pct_lo__{preset}"), self.row.get(f"pct_hi__{preset}")
        scores = {t: self.every[f"theme__{t}"].to_numpy() for t, w in themes.items() if w > 0}
        return interval_of(scores, themes, self.at)

    def shares(self, themes: ThemeWeights) -> dict[str, tuple[float, float | None]]:
        """Theme → its share of the weight, and the points that it gives the overall. Of a
        neighbourhood both are the means over its residents, as its overall is, so the points add
        up to that: a small area without a figure for a theme has the others weigh more."""
        scored = {t: f"theme__{t}" for t in themes if f"theme__{t}" in self.part_scores.columns}
        parts = self.part_scores.select("overall", *scored.values()).with_columns(
            self.parts["population"].alias("__people")
        )
        if self.level == "msoa":
            parts = parts.filter(pl.col("overall").is_not_null())
        sums, gave, people = dict.fromkeys(themes, 0.0), dict.fromkeys(themes, 0.0), 0.0
        for r in parts.iter_rows(named=True):
            weight = {t: max(themes[t], 0.0) for t, c in scored.items() if r[c] is not None}
            total = sum(weight.values()) or 1.0
            people += r["__people"]
            for t, w in weight.items():
                sums[t] += w / total * r["__people"]
                gave[t] += w / total * r[scored[t]] * r["__people"]
        known = {t: self.scores.get(f"theme__{t}") is not None for t in themes}
        people = people or 1.0
        return {t: (sums[t] / people, gave[t] / people if known[t] else None) for t in themes}


def neighbourhood_meant(store: Store, code: str, named: Place | None) -> str | None:
    """The neighbourhood that a reference means, by its name, its code or the name of a place in
    it; None for a small area, a postcode, a council, and where the small area ``code`` is the
    whole of it (Northern Ireland's)."""
    area = named_area(store, named) if named else None
    return area[1] if area and area[0] == "msoa" and area[1] != code else None


def _means(store: Store, small: pl.DataFrame, scores: list[str]) -> pl.DataFrame:
    """Those scores of each neighbourhood, in the order of ``Store.neighbourhoods``: what
    `weighted_mean_of` has but for the last digits, which no percentile goes by, in a tenth of
    the time."""
    people = store.features["population"].cast(pl.Float64)
    known = [pl.when(pl.col(c).is_not_null()).then(pl.col("__people")) for c in scores]
    sums = (
        small.select(pl.col(scores).cast(pl.Float64))
        .with_columns(people.alias("__people"), store.neighbourhood_of.alias("__at"))
        .with_columns(
            *((pl.col(c) * pl.col("__people")).alias(f"v__{c}") for c in scores),
            *(k.alias(f"p__{c}") for c, k in zip(scores, known, strict=True)),
        )
        .group_by("__at")
        .agg(pl.col("^(v|p)__.*$").sum())
        .sort("__at")
    )
    return sums.select(
        pl.when(pl.col(f"p__{c}") > 0).then(pl.col(f"v__{c}") / pl.col(f"p__{c}")).alias(c)
        for c in scores
    )


def neighbourhoods_ranked(store: Store) -> pl.DataFrame:
    """``Store.ranked`` of the neighbourhoods: the means of what their small areas have there, in
    whole hundredths again, as the page works them out (``neighbourhoodMeans``). 67% of them have
    100 for nitrogen dioxide. Petersfield has 99.9998: 66 on the map, and 33 by its card (#668)."""
    scores = [c for c in store.ranked.columns if c.startswith("n__")]
    # To seven decimals first, for the last digits of a sum can lie on either side of a half
    hundredths = (pl.col(scores) * 1e7).round() / 1e5
    means = _means(store, store.ranked, scores).select(
        (hundredths.round(mode="half_away_from_zero") / 100).round_sig_figs(RANKED_DIGITS)
    )
    return pl.concat([store.neighbourhoods.select("nation", "ruc_class"), means], how="horizontal")


def _standing(store: Store, row: dict, areas: pl.DataFrame, every: pl.DataFrame, i: int) -> dict:
    """The scores of a neighbourhood (``row``, the one at ``i``) with its percentiles among the
    others, each under the name that `scores_for` has for it. Of one area, without ranking them
    all."""
    at = areas.row(i, named=True)
    own = store.headline_rules.get(at["nation"]) == "nation"
    among = every.select(
        pl.all().round_sig_figs(RANKED_DIGITS), areas["nation"], areas["ruc_class"]
    )
    found = {}
    for score in (c for c in every.columns if c == "overall" or c.startswith("theme__")):
        name = "overall_pct{}" if score == "overall" else f"theme_pct{{}}__{score[7:]}"
        for base, inside in (
            ("_all", pl.lit(True)),
            ("_nation", pl.col("nation") == at["nation"]),
            ("_ruc_class", pl.col("ruc_class") == at["ruc_class"]),
        ):
            if row[score] is not None:
                found[name.format(base)] = percentile_of_one(
                    row[score], pl.col(score).filter(inside)
                )
        if row[score] is not None:
            found[name.format("")] = found[name.format("_nation" if own else "_all")]
    ranks = among.select(**found).row(0, named=True) if found else {}
    return row | ranks | {"headline_within": "nation" if own else "all"}


def card_of(
    store: Store,
    code: str,
    named: Place | None,
    themes: ThemeWeights,
    multipliers: dict[str, float],
) -> Card:
    """What a reference has its card of (``search.resolve_area`` gives ``code`` and ``named``), by
    these weights."""
    small = scores_for(store, themes, multipliers)
    whole = neighbourhood_meant(store, code, named)
    if whole is None:
        i = store.lsoa_index[code]
        return Card(
            "lsoa", code, i, store.features.row(i, named=True), small.row(i, named=True),
            store.features, small, store.ranked, store.features[i], small[i], small,
        )  # fmt: skip
    areas, i = store.neighbourhoods, store.neighbourhood_index[whole]
    scored = ["overall", "coverage", *(f"theme__{t}" for t in store.themes)]
    every = _means(store, small, scored)
    inside = store.features["msoa21cd"] == whole
    parts, part_scores = store.features.filter(inside), small.filter(inside)
    means = (weighted_mean_of(c).alias(c) for c in scored)
    row = part_scores.select(scored).with_columns(parts["population"]).select(*means)
    return Card(
        "msoa", whole, i, areas.row(i, named=True),
        _standing(store, row.row(0, named=True), areas, every, i), areas, every,
        store.neighbourhoods_ranked, parts, part_scores, small,
    )  # fmt: skip
