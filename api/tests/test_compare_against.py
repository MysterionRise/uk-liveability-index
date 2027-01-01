"""A card and the assistant compare a measure as the page is set to: with every area, within the
area's nation, or with areas of its urban/rural type (#579).

Anniesland East in Glasgow, summer warmth, on a page that compares within Scotland: 71 on the map
and 19 on the card."""

import json

import polars as pl
import pytest

from lix_api.agent.brief import as_read
from lix_api.services import areas, explain
from lix_api.services.scoring import better_than, in_each_nation
from lix_api.store import Store
from lix_core.paths import get_project_root
from lix_core.scoring import percentile_rank

BASES = ("uk", "nation", "urban_rural")


def colour(percentile: float, level_with: float | None) -> float:
    """What the map colours by: the middle of the area's equals, where the card says "better than
    33%, level with 67%" (#680)."""
    return percentile + (level_with or 0) / 2


@pytest.fixture(scope="module")
def cities():
    """The committed six-city pack: every nation, with its real figures."""
    return Store(serve_dir=get_project_root() / "fixtures" / "demo" / "serve")


@pytest.fixture(scope="module")
def on_the_map(cities) -> dict[str, dict[str, dict]]:
    """Base → area → measure → the percentile that the map colours it by, as `useScores` works
    them out of the page's file: a measure ranked within each of several nations stays within the
    area's own."""
    nation, kind = pl.col("nation"), pl.col("ruc_class")
    built = set(cities.manifest["geography"]["active"])
    own = nation.is_in([n for n, rule in cities.headline_rules.items() if rule == "nation"])
    ranks = {base: [] for base in BASES}
    for i in cities.manifest["indicators"]:
        if i["id"] not in cities.manifest["scored_indicators"]:
            continue
        score = pl.when(pl.col(i["id"]) < 65_535).then(pl.col(i["id"]))
        within, every = percentile_rank(score, nation), percentile_rank(score)
        each_nation = i["benchmark"] == "nation" and len({*i["coverage"]} & built) > 1
        by = {
            "uk": pl.when(own).then(within).otherwise(every),
            "nation": within,
            "urban_rural": percentile_rank(score, kind),
        }
        for base in BASES:
            ranks[base].append((within if each_nation else by[base]).alias(i["id"]))
    file = pl.read_parquet(cities.serve_dir / "scores.parquet")
    return {
        base: {r["lsoa21cd"]: r for r in file.select("lsoa21cd", *of).iter_rows(named=True)}
        for base, of in ranks.items()
    }  # fmt: skip


@pytest.fixture(scope="module")
def some(cities) -> list[str]:
    """Every sixtieth area of the six cities, so some of each nation."""
    codes = cities.features["lsoa21cd"][::60].to_list()
    assert {c[0] for c in codes} == set("EWSNI")
    return codes


@pytest.mark.parametrize("base", BASES)
def test_each_measure_has_the_percentile_of_the_map(cities, on_the_map, some, base):
    of = "" if base == "uk" else f"_{base}"
    for code in some[::4]:
        shown = on_the_map[base][code]
        profile, why = areas.area_profile(cities, code), explain.explain_score(cities, code)
        told = [v for c in why.contributions for v in c.indicators if v.role == "scored"]
        assert len(told) > 20
        for v in [*told, *profile.key_facts, *profile.strengths, *profile.weaknesses]:
            percentile, level_with = (getattr(v, f"{f}{of}") for f in ("percentile", "level_with"))
            if shown.get(v.id) is None:
                assert percentile is None and level_with is None, v.id
            else:
                middle = colour(percentile, level_with)
                assert middle == pytest.approx(min(shown[v.id], 99), abs=0.51), v.id


@pytest.mark.parametrize("base", BASES)
def test_an_explanation_has_the_headline_of_the_card(cities, some, base):
    field = "overall_percentile" + ("" if base == "uk" else f"_{base}")
    seen = set()
    for code in some[::6]:
        card = getattr(areas.area_profile(cities, code), field)
        assert getattr(explain.explain_score(cities, code), field) == card is not None
        seen.add(card)
    assert len(seen) > 5


@pytest.mark.parametrize("base", BASES)
def test_strengths_and_weak_spots_are_those_among_the_same_areas(cities, on_the_map, some, base):
    other = 0
    for code in some:
        known = {
            k: v for k, v in on_the_map[base][code].items() if k != "lsoa21cd" and v is not None
        }
        p = areas.area_profile(cities, code)
        sides = p if base == "uk" else p.compared_within[base]
        # One with half of the areas level with it is neither, however far from the middle (#680)
        row = cities.ranked.row(cities.lsoa_index[code], named=True)
        at = better_than(cities, row, base)
        for v in cities.scored:
            if (
                v.id in known
                and max(at[v.id].behind, 100 - at[v.id].behind - at[v.id].level) < 50.5
            ):
                del known[v.id]
        strong, weak = ([known[v.id] for v in of] for of in (sides.strengths, sides.weaknesses))
        ordered = sorted(known.values())
        assert (
            strong == pytest.approx(ordered[::-1][: len(strong)]) and min(strong, default=99) > 50
        )
        assert weak == pytest.approx(ordered[: len(weak)]) and max(weak, default=0) < 50
        assert len(strong) >= min(3, sum(v > 51 for v in ordered))
        assert len(weak) >= min(3, sum(v < 49 for v in ordered))
        other += [v.id for v in sides.weaknesses] != [v.id for v in p.weaknesses]
    assert (other == 0) is (base == "uk")


def test_a_measure_of_one_nation_is_compared_as_any_other(cities, on_the_map):
    """England alone has GP ratings, by its own scale: among areas of one type the map compares
    them with those, and house prices, which four nations have, with the nation's."""
    assert in_each_nation(cities, cities.indicators["house_price"])
    assert not in_each_nation(cities, cities.indicators["gp_quality"])
    row = cities.ranked.filter(
        (pl.col("ruc_class") != "urban") & pl.col("n__gp_quality").is_not_null()
    ).row(0, named=True)
    ranks = {base: better_than(cities, row, base) for base in BASES}
    assert ranks["uk"]["house_price"] == ranks["urban_rural"]["house_price"]
    assert ranks["uk"]["gp_quality"] == ranks["nation"]["gp_quality"]
    assert ranks["uk"]["gp_quality"] != ranks["urban_rural"]["gp_quality"]


class TestWhatTheAssistantReads:
    @pytest.fixture(scope="class")
    def scottish(self, cities) -> str:
        """An area whose weak spots in Scotland are not those among every area."""
        for code in cities.features.filter(pl.col("nation") == "S")["lsoa21cd"]:
            p = areas.area_profile(cities, code)
            of = [p, *p.compared_within.values()]
            if len({tuple(v.id for v in x.weaknesses) for x in of}) == 3:
                return code
        raise AssertionError("none")

    @pytest.mark.parametrize("as_text", [True, False])
    @pytest.mark.parametrize("base", BASES)
    def test_a_profile_has_the_page_s_and_no_other(self, cities, scottish, base, as_text):
        p = areas.area_profile(cities, scottish)
        content = p.model_dump_json() if as_text else p
        read = as_read("get_area_profile", content, cities, base=base)
        sides = p if base == "uk" else p.compared_within[base]
        assert "compared_within" not in read
        for side in ("strengths", "weaknesses"):
            assert [v["id"] for v in read[side]] == [v.id for v in getattr(sides, side)]
        ranks = better_than(
            cities, cities.ranked.row(cities.lsoa_index[scottish], named=True), base
        )
        for v in [*read["strengths"], *read["weaknesses"], *read["key_facts"]]:
            assert not [k for k in v if k.endswith(("_nation", "_urban_rural"))]
            if v["id"] in ranks:
                assert (v["percentile"], v.get("level_with")) == ranks[v["id"]].told()
        assert as_read("get_area_profile", read, cities, base=base) == read

    @pytest.mark.parametrize("earlier", [True, False])
    @pytest.mark.parametrize("theme", [None, "climate"])
    @pytest.mark.parametrize("base", BASES)
    def test_so_has_an_explanation(self, cities, scottish, base, theme, earlier):
        why = explain.explain_score(cities, scottish, theme=theme)
        read = as_read("explain_score", why, cities, base=base, earlier=earlier)
        ranks = better_than(
            cities, cities.ranked.row(cities.lsoa_index[scottish], named=True), base
        )
        told = [v for c in read["contributions"] for v in c["indicators"]]
        assert "sunshine" in {v["id"] for v in told}
        for v in told:
            assert not [k for k in v if k.endswith(("_nation", "_urban_rural"))]
            if v["id"] in ranks:
                assert (v["percentile"], v.get("level_with")) == ranks[v["id"]].told()

    def test_a_benchmark_is_said_only_where_the_percentile_is_of_it(self, cities):
        """ "Better than 60% of England" for one that is among England's towns."""
        code = cities.features.filter(pl.col("n__gp_quality").is_not_null())["lsoa21cd"][0]
        why = explain.explain_score(cities, code)
        said = {}
        for base in BASES:
            read = as_read("explain_score", why, cities, base=base)
            rows = {v["id"]: v for c in read["contributions"] for v in c["indicators"]}
            said[base] = rows["gp_quality"].get("benchmark"), rows["house_price"].get("benchmark")
        assert said == {
            "uk": ("nation",) * 2,
            "nation": ("nation",) * 2,
            "urban_rural": (None, "nation"),
        }

    @pytest.mark.parametrize("base", BASES)
    @pytest.mark.parametrize("junk", [None, 3, "x", [], {}, [3], {"nation": 3}, [{"id": []}]])
    def test_what_the_page_made_up_is_no_error(self, cities, junk, base):
        for key in ("compared_within", "strengths", "contributions", "key_facts"):
            made_up = {"lsoa21cd": junk, "percentile_nation": 3, key: junk, "themes": []}
            for tool in ("get_area_profile", "explain_score"):
                assert as_read(tool, json.dumps(made_up), cities, base=base)


def test_an_mcp_client_has_no_page_to_set(cities):
    """It has every percentile of a measure, and the strengths by default."""
    from lix_api import mcp_server
    from lix_api.store import set_store

    set_store(cities)
    try:
        said = getattr(mcp_server.get_area_profile, "fn", mcp_server.get_area_profile)("Headingley")
    finally:
        set_store(None)
    assert not said.compared_within
    assert all(v.percentile_nation is not None for v in said.strengths) and said.strengths
