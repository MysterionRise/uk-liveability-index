"""Areas with the same score share the middle of their places, and the map has one colour for
them. That is no "better than" (#680): for nitrogen dioxide two neighbourhoods in three have the
full score, and each was "better than 66%" of them with 33% behind it. What is counted here is
counted from the page's own file, and not by the functions of the API."""

import math
from types import SimpleNamespace

import polars as pl
import pytest

from lix_api.agent.brief import as_read, brief_explanation
from lix_api.services import areas, explain
from lix_api.services.scoring import Standing, better_than, in_each_nation
from lix_api.store import Store
from lix_core.paths import get_project_root

BASES = ("uk", "nation", "urban_rural")


@pytest.fixture(scope="module")
def cities():
    """The committed six-city pack: every nation, with its real figures."""
    return Store(serve_dir=get_project_root() / "fixtures" / "demo" / "serve")


def shares(table: pl.DataFrame, cities: Store, base: str) -> dict[str, dict[str, tuple]]:
    """Code → measure → the % of the areas compared that have less, and that have more."""
    own = pl.col("nation").is_in([n for n, r in cities.headline_rules.items() if r == "nation"])
    columns = {}
    for spec in cities.scored:
        score = pl.col(spec.id)
        known = score.is_not_null()
        less, upto, n = score.rank("min") - 1, score.rank("max"), score.count()
        sides = {"less": less, "more": n.cast(pl.Int64) - upto.cast(pl.Int64), "others": n - 1}

        def among(group, sides=sides):
            e = {k: v if group is None else v.over(group) for k, v in sides.items()}
            return e["less"] / e["others"] * 100, e["more"] / e["others"] * 100

        nation = among("nation")
        if base == "urban_rural":
            pair = nation if in_each_nation(cities, spec) else among("ruc_class")
        elif base == "nation" or spec.benchmark == "nation":
            pair = nation
        else:
            pair = [pl.when(own).then(a).otherwise(b) for a, b in zip(nation, among(None))]
        columns[spec.id] = pl.when(known).then(pl.concat_list(pair))
    return {row.pop("code"): row for row in table.select("code", **columns).iter_rows(named=True)}


@pytest.fixture(scope="module")
def small(cities) -> pl.DataFrame:
    """The page's file: a row for each small area."""
    file = pl.read_parquet(cities.serve_dir / "scores.parquet")
    scored = [pl.when(pl.col(i.id) < 65_535).then(pl.col(i.id)).alias(i.id) for i in cities.scored]
    return file.select("nation", "ruc_class", *scored, code="lsoa21cd")


@pytest.fixture(scope="module")
def whole(cities, small) -> pl.DataFrame:
    """A row for each neighbourhood: the means of its residents, in hundredths."""
    inside = cities.features.select("msoa21cd", "population")
    people = pl.col("population")
    mean = {
        i.id: (pl.col(i.id) * people).sum() / people.filter(pl.col(i.id).is_not_null()).sum()
        for i in cities.scored
    }
    table = pl.concat([small.drop("code", "ruc_class"), inside], how="horizontal")
    means = table.group_by("msoa21cd").agg(pl.col("nation").first(), **mean)
    means = means.with_columns(
        pl.col(i.id).fill_nan(None).round(5).round(mode="half_away_from_zero")
        for i in cities.scored
    )
    kinds = cities.neighbourhoods.select("msoa21cd", "ruc_class")
    return means.join(kinds, on="msoa21cd").rename({"msoa21cd": "code"})


@pytest.fixture(scope="module", params=["small areas", "neighbourhoods"])
def level(request, cities, small, whole):
    """Every seventh area of the kind, and the shares of all of them on each base."""
    table = small if request.param == "small areas" else whole
    codes = [c for c in table["code"] if table is small or c not in cities.lsoa_index]
    step = 7 if table is whole else 60
    return codes[::step], {base: shares(table, cities, base) for base in BASES}


def whole_figures(less: float, more: float) -> tuple[float, float | None, float | None]:
    """The middle of the equals, and "better than N%" and "level with N%" where that is more than a
    tenth."""
    middle = min(99, math.floor((less + 100 - more) / 2 + 0.5))
    behind, level = min(99, math.floor(less + 0.5)), math.floor(100 - more + 0.5)
    return (middle, behind, level - behind) if level - behind > 10 else (middle, None, None)


def test_a_strength_has_more_than_half_behind_it_and_a_weak_spot_more_than_half_ahead(
    cities, level
):
    codes, shares = level
    spared = dict.fromkeys(BASES, 0)
    for code in codes:
        card = areas.area_profile(cities, code)
        for base in BASES:
            at, sides = shares[base][code], card if base == "uk" else card.compared_within[base]
            for v in sides.strengths:
                assert at[v.id][0] > 50, (code, base, v.id)
            for v in sides.weaknesses:
                assert at[v.id][1] > 50, (code, base, v.id)
            # By the middle of its equals it would have been one
            named = {v.id for v in (*sides.strengths, *sides.weaknesses)}
            for i, pair in at.items():
                if pair and i not in named and max(pair) <= 50:
                    spared[base] += abs(pair[0] - pair[1]) > 2
    assert min(spared.values()) > 10


@pytest.mark.parametrize(
    ("behind", "level", "side"),
    [
        (32.7, 67.3, None),  # the best there is, and two thirds have it
        (51, 49, "strong"),
        (0, 57.2, None),  # no restaurant near, as 57% of the neighbourhoods
        (0, 48, "weak"),
        (20, 31, None),
        (50.4, 20, None),  # "better than 50%" is the middle, and no strength
    ],
)
def test_equals_are_on_neither_side(behind, level, side):
    v = SimpleNamespace(id="no2", score=50.0)
    strong, weak = areas.strong_and_weak({"no2": Standing(behind, level)}, [v])
    assert (strong, weak) == ([v] if side == "strong" else [], [v] if side == "weak" else [])


def test_the_card_and_the_explanation_say_how_many_are_level(cities, level):
    codes, shares = level
    told = dict.fromkeys(BASES, 0)
    for code in codes[::3]:
        card, why = areas.area_profile(cities, code), explain.explain_score(cities, code)
        explained = [v for c in why.contributions for v in c.indicators if v.role == "scored"]
        for v in (*card.strengths, *card.weaknesses, *explained):
            for base in BASES:
                if (pair := shares[base][code][v.id]) is None:
                    continue
                of = "" if base == "uk" else f"_{base}"
                fields = ("percentile", "better_than", "level_with")
                for name, right in zip(fields, whole_figures(*pair)):
                    said, at = getattr(v, name + of), (code, base, v.id, name)
                    assert (said is None) is (right is None), at
                    # Half a percent can fall on either side of the last digit of a sum
                    if right is not None:
                        assert said == pytest.approx(right, abs=pair_at_a_half(pair)), at
                        told[base] += name == "level_with"
    assert min(told.values()) > 100


def pair_at_a_half(pair: tuple[float, float]) -> float:
    return any(abs(x * 2 % 2 - 1) < 1e-6 for x in (*pair, (pair[0] - pair[1]) / 2))


def test_the_assistant_reads_it_too(cities):
    """By what the page compares with, without the figures of the other bases, and as one
    percentile: the share that is behind."""
    code, v = next(
        (code, v)
        for code in cities.features["lsoa21cd"][::60]
        for v in explained(cities, code).values()
        if v.level_with and v.level_with_urban_rural and v.level_with_nation is None
    )
    for base, said in (
        ("uk", (v.better_than, v.level_with)),
        ("nation", (v.percentile_nation, None)),
        ("urban_rural", (v.better_than_urban_rural, v.level_with_urban_rural)),
    ):
        for earlier in (True, False):
            why = explain.explain_score(cities, code)
            read = as_read("explain_score", why, cities, base=base, earlier=earlier)
            rows = {m["id"]: m for c in read["contributions"] for m in c["indicators"]}
            assert (rows[v.id]["percentile"], rows[v.id].get("level_with")) == said
            assert "level_with" not in rows[v.id] or said[1]
            assert "better_than" not in rows[v.id]
            assert not [k for k in rows[v.id] if k.endswith(("_nation", "_urban_rural"))]
    # A script that asks over MCP gets the percentile that it always had, and the two shares
    brief = brief_explanation(explain.explain_score(cities, code), one_theme=False, sources=True)
    row = {m["id"]: m for c in brief["contributions"] for m in c["indicators"]}[v.id]
    assert [row[k] for k in ("percentile", "better_than", "level_with")] == [
        v.percentile, v.better_than, v.level_with,
    ]  # fmt: skip
    assert row["better_than"] < row["percentile"] < row["better_than"] + row["level_with"]


def explained(cities, code) -> dict:
    why = explain.explain_score(cities, code)
    return {v.id: v for c in why.contributions for v in c.indicators}


@pytest.mark.parametrize(
    ("behind", "level", "said"),
    [
        (32.7, 67.3, (66, 33, 67)),  # Petersfield's nitrogen dioxide, among the neighbourhoods
        (32.5, 67.5, (66, 33, 67)),  # never more than 100 together
        (40.4, 10.2, (46, 40, 11)),
        (40.0, 10.4, (45, None, None)),  # "level with 10%" is not more than a tenth
        (72.3, 0.1, (72, None, None)),
        (0, 55.2, (28, 0, 55)),
        (99.9, 0, (99, None, None)),
    ],
)
def test_the_words_are_whole_figures(behind, level, said):
    assert Standing(behind, level).told() == said


def test_a_score_that_nobody_has_is_level_with_none():
    """It had one fewer than none for its equals, which a count without a sign cannot hold."""
    kept = SimpleNamespace(
        ranked=pl.DataFrame({"nation": ["E"] * 3, "ruc_class": "urban", "n__no2": [1.0, 2.0, 3.0]}),
        scored=[SimpleNamespace(id="no2", benchmark=None)],
        headline_rules={"E": "all"},
    )
    at = better_than(kept, {"nation": "E", "ruc_class": "urban", "n__no2": 1.5})["no2"]
    assert at == (50, 0)
