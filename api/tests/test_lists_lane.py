"""What a list of areas or places says about itself: what it was limited by, how many there
are and what the map beside it shows (v0.7.4)."""

import json
import math
import re
import sys
from types import SimpleNamespace

import polars as pl
import pytest
from fastapi.testclient import TestClient
from pydantic_ai import ModelRetry
from pydantic_ai.ui import StateDeps
from pydantic_core import to_json

from lix_api.agent import agent as assistant
from lix_api.agent.brief import brief_ranking
from lix_api.agent.state import LiveabilityState
from lix_api.models import Place
from lix_api.services import areas, compare, conditions, explain, pois, ranking, scoring, search
from lix_api.services.scoring import figure
from lix_api.store import Store, to_bng
from lix_core.paths import get_project_root

ROOT = get_project_root()
sys.path.insert(0, str(ROOT / "api"))  # for evals


def asked(**state):
    """A tool's context, with the page's state as given."""
    return SimpleNamespace(deps=StateDeps(LiveabilityState(**state)))


def limits_of(result) -> list[dict]:
    """The filters of a ranking, without what does not apply to each."""
    return [f.model_dump(exclude_none=True) for f in result.filters]


class TestWhatARankingWasFilteredBy:
    """#356, #409: the card read "5 matched" of 74, and a price cap dropped every area
    without a price in silence."""

    def test_each_filter_is_in_the_result_as_it_was_applied(self, store):
        r = ranking.rank_areas(
            store, within="Leeds", level="lsoa", max_median_price=350_000,
            min_theme_scores={"Schools": 1}, urban=True,
        )  # fmt: skip
        assert limits_of(r) == [
            {
                "measure": "indicator:house_price",
                "label": store.indicators["house_price"].label,
                "unit": "£",
                "better": "lower",
                "at_most": 350_000,
                "at_most_by_nation": {},
                "by_default": False,
                "from_profile": False,
                "met": 3,
                "missing": 0,
            },
            # The id, whatever word was asked with
            {
                "measure": "theme:education",
                "label": store.themes["education"].label,
                "unit": "score",
                "better": "higher",
                "at_least": 1,
                "at_most_by_nation": {},
                "by_default": False,
                "from_profile": False,
                "met": 4,
                "missing": 0,
            },
            {
                "measure": "urban_share",
                "label": "Residents in urban areas",
                "unit": "%",
                "at_least": 50,
                "at_most_by_nation": {},
                "by_default": False,
                "from_profile": False,
                "met": 3,
                "missing": 0,
            },
        ]
        assert (r.total, r.candidates) == (4, 2)

    def test_a_list_with_no_filter_says_so(self, store):
        r = ranking.rank_areas(store, within="Leeds", level="lsoa")
        assert (r.filters, r.total, r.candidates, r.note) == ([], 4, 4, None)

    @pytest.mark.parametrize("level", ["lsoa", "msoa", "lad"])
    def test_urban_and_rural_are_the_two_halves_of_the_scope(self, store, level):
        whole = ranking.rank_areas(store, level=level, limit=50)
        urban, rural = (
            ranking.rank_areas(store, level=level, limit=50, urban=choice)
            for choice in (True, False)
        )
        assert whole.total == urban.total == rural.total == whole.candidates
        assert urban.candidates + rural.candidates == whole.total
        assert limits_of(rural)[0]["at_most"] == 50 and "at_least" not in limits_of(rural)[0]

    @pytest.mark.parametrize("level", ["lsoa", "msoa", "lad"])
    def test_a_cap_where_nothing_has_a_price_is_left_out_with_the_reason(self, store, level):
        """It was refused, and with it whatever else was asked (#489)."""
        r = ranking.rank_areas(store, within="Dublin", level=level, max_median_price=300_000)
        assert (r.filters, r.candidates) == ([], r.total) and r.total == len(r.results) > 1
        [cap] = r.not_checked
        assert (cap.measure, cap.reason, cap.nations, cap.instead) == (
            "indicator:house_price", "not_in_nation", ["I"], None,
        )  # fmt: skip
        assert "Typical house price is not measured in Ireland" in r.note

    def test_the_reason_reaches_the_api_and_the_assistant(self, store):
        from lix_api.main import app

        asked_for = {
            "within": "Dublin",
            "conditions": [{"measure": "house_price", "at_most": 300_000}],
        }
        with TestClient(app) as client:
            r = client.post("/api/v1/rank", json=asked_for)
        reason = "Typical house price is not measured in Ireland"
        assert r.status_code == 200 and reason in r.json()["note"]
        # Through the tool's own schema, which makes the conditions of what a model passes
        told = assistant.rank_areas(asked(), **asked_for).return_value
        assert reason in told.note

    @pytest.mark.parametrize("cap", [400_000, 10_000_000])
    def test_a_cap_counts_the_areas_that_have_no_price(self, store, cap):
        """England, Wales and Ireland: Dublin's two go for having no price, whatever the
        cap, and the result says how many and where."""
        r = ranking.rank_areas(
            store, "UK and Ireland", level="msoa", max_median_price=cap, limit=50
        )
        assert (r.total, r.filters[0].missing) == (7, 2)
        assert not {"E", "W"} - {a.code[0] for a in r.results}
        assert "2 of the 7 areas (in Ireland) have no Typical house price" in r.note

    def test_a_minimum_counts_the_areas_without_the_theme(self, store):
        """Ireland declares too little open data for schools: a minimum on them leaves its
        areas out as silently as the cap did."""
        gap = store.theme_gaps["I"][0]
        r = ranking.rank_areas(
            store, "UK and Ireland", level="msoa", min_theme_scores={gap: 0}, limit=50
        )
        assert (r.filters[0].missing, r.candidates, r.total) == (2, 5, 7)
        assert store.themes[gap].label in r.note

    def test_what_is_missing_does_not_depend_on_the_other_filters(self, store):
        """Each filter counts over the whole scope, so two filters leave the same count."""
        gap = store.theme_gaps["I"][0]
        both = {"max_median_price": 400_000, "min_theme_scores": {gap: 0}}
        r = ranking.rank_areas(store, "UK and Ireland", level="msoa", **both)
        assert [f.missing for f in r.filters] == [2, 2]
        assert r.note.count("(in Ireland)") == 2

    def test_the_measure_a_list_is_ranked_by_counts_them_too(self, store):
        """30 km of Newry by price without a cap: "119 of 153", and Ireland's 34 areas gone
        without a word."""
        by_price = {"level": "msoa", "sort_by": "indicator:house_price"}
        line = "2 of the 7 areas (in Ireland) have no Typical house price"
        r = ranking.rank_areas(store, **by_price)
        assert (r.total, r.candidates, r.sort_missing, r.filters) == (7, 5, 2, [])
        assert line in r.note
        # Said of the whole scope, and once
        r = ranking.rank_areas(store, **by_price, min_theme_scores={"safety": 1})
        assert r.sort_missing == 2 and r.note.count(line) == 1
        r = ranking.rank_areas(store, **by_price, max_median_price=10_000_000)
        assert (r.sort_missing, r.filters[0].missing) == (0, 2) and r.note.count(line) == 1
        assert ranking.rank_areas(store, level="msoa").sort_missing == 0

    def test_a_nation_with_a_few_of_them_is_not_named(self, store):
        """ "18,928 areas (in Ireland, Scotland)": nine of them were in Scotland."""

        def line(**nations):
            without = pl.DataFrame({"nation": [n for n, k in nations.items() for _ in range(k)]})
            return ranking._left_out(store, without, without, "price")

        assert "(nearly all in Ireland)" in line(I=18_919, S=9)
        assert "(in Scotland)" in line(S=9)
        assert "(in Ireland, Scotland)" in line(I=90, S=10)

    def test_a_cap_nothing_meets_is_an_empty_list_that_names_it(self, store):
        r = ranking.rank_areas(store, within="Leeds", level="msoa", max_median_price=1_000)
        assert (r.candidates, r.total, r.results) == (0, 2, [])
        assert limits_of(r)[0]["at_most"] == 1_000

    def test_the_model_reads_the_filters_beside_a_countys_councils(self, store):
        """The model's copy of a county's ranking is written out again, without nulls."""
        r = ranking.rank_areas(store, within="West Yorkshire", max_median_price=350_000)
        read = brief_ranking(r.model_dump_json())
        assert "at most £350,000" in read["measures"]["house_price"] and read["total"] == 4

    def test_every_door_says_what_money_a_cap_is_in(self):
        """ "In the local currency" had one cap of €300,000 applied as £255,000, as £300,000
        and not at all."""
        import asyncio

        from lix_api.main import RankRequest
        from lix_api.mcp_server import mcp

        tools = {t.name: t for t in asyncio.run(mcp.list_tools())}
        said = {
            "api": RankRequest.model_fields["max_median_price"].description,
            "mcp": tools["rank_areas"].parameters["properties"]["max_median_price"]["description"],
        }
        for door, words in said.items():
            words = " ".join(words.split())
            assert "in pounds sterling" in words, door
            assert "another currency is not converted" in words, door
            assert "local currency" not in words, door
        # The assistant's price limit is one of its conditions (#489)
        tool = assistant.agent._function_toolset.tools["rank_areas"].function_schema
        words = " ".join(json.dumps(tool.json_schema).replace("\\n", " ").split())
        assert "pounds: an amount in euros is no limit, for nothing is converted" in words


class TestOneAreaOnePrice:
    """#284: the ranking gave a neighbourhood the middle of its small areas' prices and the
    comparison their mean, so "under £300,000" put an area first at £255,000 that compared
    at £314,315."""

    # Headingley: two small areas, at £260,000 and £340,000, with 1,500 and 1,600 residents
    HEADINGLEY = figure(260_000 ** (1500 / 3100) * 340_000 ** (1600 / 3100))

    @pytest.mark.parametrize("level", ["msoa", "lad"])
    def test_a_ranking_a_comparison_and_a_profile_give_one_price(self, store, level):
        ranked = {r.code: r for r in ranking.rank_areas(store, level=level, limit=50).results}
        by_price = ranking.rank_areas(
            store, level=level, limit=50, sort_by="indicator:house_price"
        ).results
        assert len(by_price) >= 4
        for listed in by_price:
            other = next(c for c in ranked if c != listed.code)
            compared = compare.compare_areas(store, [listed.code, other]).areas[0]
            card = areas.area_profile(store, listed.code)
            if level == "msoa":
                # A figure of its own (#256)
                facts = {f.id: f.value for f in card.key_facts}
                named, profiled = card, facts.get("house_price")
            else:
                named = card.resolved_from
                profiled = named.median_price
                assert explain.explain_score(store, listed.code).resolved_from == named
            assert (named.code, named.overall) == (listed.code, listed.overall)
            prices = {
                "listed by price": listed.sort_value,
                "beside it": listed.median_price,
                "beside another rank": ranked[listed.code].median_price,
                "compared": compared.indicators["house_price"],
                "profiled": profiled,
            }
            assert len(set(prices.values())) == 1, prices
        assert [r.sort_value for r in by_price] == sorted(r.sort_value for r in by_price)

    def test_it_is_the_geometric_mean_over_the_residents(self, store):
        """The plain mean had Cambridge at £572,635 against £476,000, the median of its sales."""
        [headingley] = [r for r in ranking.rank_areas(store, level="msoa").results
                        if r.name == "Headingley"]  # fmt: skip
        assert headingley.median_price == self.HEADINGLEY == 298_610.624

    def test_the_cap_holds_the_price_the_list_shows(self, store):
        """The middle of Headingley's two prices is £300,000 and their mean £301,290; what
        every card shows is neither."""
        for cap, listed in ((298_600, False), (298_700, True)):
            r = ranking.rank_areas(store, within="Leeds", level="msoa", max_median_price=cap)
            assert ("Headingley" in {a.name for a in r.results}) is listed, cap
            assert all(a.median_price <= cap for a in r.results)

    def test_where_no_price_is_known_there_is_none(self, store):
        irish = areas.area_profile(store, "Rathmines")
        assert irish.overall is not None and irish.level == "msoa"
        assert {f.id: f.value for f in irish.key_facts}.get("house_price") is None

    def test_a_mean_is_worked_out_in_one_place(self, store):
        """A list takes a whole build's means at once and a comparison one area's: the same
        expression, so that neither has a rule of its own for a measure."""
        import polars as pl

        from lix_api.services.scoring import weighted_mean, weighted_mean_of

        for column in ("raw__house_price", "raw__no2"):
            at_once = store.features.group_by("lad_cd").agg(weighted_mean_of(column))
            for code, mean in at_once.iter_rows():
                rows = store.features.filter(pl.col("lad_cd") == code)
                one = weighted_mean(rows[column], rows["population"])
                assert figure(mean) == figure(one), (column, code)

    def test_every_other_measure_keeps_the_plain_mean(self):
        import polars as pl

        from lix_api.services.scoring import weighted_mean

        people = pl.Series([1, 1, 1])
        values = [100.0, 400.0, None]
        assert weighted_mean(pl.Series("raw__house_price", values), people) == pytest.approx(200)
        assert weighted_mean(pl.Series("raw__rent_monthly", values), people) == 250
        for name in ("raw__house_price", "raw__no2"):
            nothing = pl.Series(name, [None] * 3, pl.Float64)
            assert weighted_mean(nothing, people) is None


def with_pois(store, category: str, *spots: tuple[int, float, float]):
    """The store with more points of ``category``: how many at each latitude and longitude."""
    import polars as pl

    from lix_api.store import to_bng

    rows = []
    for count, lat, lon in spots:
        x, y = to_bng(lon, lat)
        rows += [{"category": category, "poi_id": f"{lat} {i}", "name": f"Place {i}", "x": x,
                  "y": y, "lon": lon, "lat": lat, "source": "test", "licence": "OGL-3.0",
                  "detail": None} for i in range(count)]  # fmt: skip
    store.pois = pl.concat([store.pois, pl.DataFrame(rows, schema=store.pois.schema)])
    return store


LEEDS_AT, RATHMINES_AT = (53.8197, -1.5767), (53.3241, -6.2650)


class TestHowManyPlacesThereAre:
    """#355: the card's "20 found" and the reply's "there are 20" were the list's limit."""

    def test_a_cut_list_says_how_many_are_in_the_radius(self, store):
        cut = pois.nearest_pois(store, "pub", "LS6 3HN", max_km=2, limit=1)
        assert (len(cut.pois), cut.within, cut.max_km) == (1, 2, 2)
        whole = pois.nearest_pois(store, "pub", "LS6 3HN", max_km=2, limit=2)
        assert (len(whole.pois), whole.within) == (2, 2)
        assert pois.nearest_pois(store, "pub", "LS6 3HN", max_km=10).within == 3
        assert pois.nearest_pois(store, "well_run_pub", "LS6 3HN", max_km=2).within == 1

    @pytest.mark.parametrize("limit", [1, 8, 20, 50])
    def test_the_count_does_not_follow_the_limit(self, store, limit):
        many = with_pois(store, "cafe", (39, *LEEDS_AT), (5, 53.90, -1.70))
        r = pois.nearest_pois(many, "cafe", "LS6 3HN", max_km=2, limit=limit)
        assert (len(r.pois), r.within) == (min(limit, 39), 39)

    def test_one_radius_bound_at_every_door(self, store):
        """REST refused 21 km and the assistant's tool searched 50,000."""
        import asyncio

        from lix_api.main import app
        from lix_api.mcp_server import mcp

        asked_for = {"category": "pub", "near": "LS6 3HN"}
        with TestClient(app) as client:
            for km, status in ((20, 200), (20.5, 422), (0, 422)):
                r = client.get("/api/v1/pois", params=asked_for | {"max_km": km})
                assert r.status_code == status, km
        tool = {t.name: t for t in asyncio.run(mcp.list_tools())}["nearest_pois"]
        assert tool.parameters["properties"]["max_km"]["maximum"] == pois.MAX_KM == 20
        for km in (20.5, 50_000, 0, -1, float("nan")):
            with pytest.raises(ModelRetry, match="20 km"):
                assistant.nearest_pois(asked(), **asked_for, max_km=km)
        assert assistant.nearest_pois(asked(), **asked_for, max_km=20).return_value.within == 3

    def test_the_model_is_told_which_number_is_the_count(self):
        tool = assistant.agent._function_toolset.tools["nearest_pois"].tool_def
        # "Give `within`" was read as an argument of the tool: 5 of 14 calls had one (#686)
        assert "The result's `within` is how many there are" in " ".join(tool.description.split())
        radius = tool.parameters_json_schema["properties"]["max_km"]["description"]
        assert f"at most {pois.MAX_KM}" in radius


class TestPlacesTheIndexDoesNotHold:
    """#355: "found no schools within 2 km of Douglas", where the index has none of Ireland's."""

    @pytest.mark.parametrize("near", ["Rathmines", "Dalkey", "Dublin City", "I01000001"])
    def test_the_result_names_the_nation_it_has_none_of(self, store, near):
        r = pois.nearest_pois(store, "primary_school", near, max_km=5)
        assert (r.pois, r.within, r.not_covered) == ([], 0, ["I"])
        assert "no primary school locations for Ireland" in r.note
        assert "larger radius" in r.note

    def test_an_empty_list_where_the_places_are_held_is_an_empty_list(self, store):
        r = pois.nearest_pois(store, "pub", "Brighton", max_km=5)
        assert (r.pois, r.within, r.not_covered, r.note) == ([], 0, [], None)

    def test_a_few_across_a_border_are_not_a_nations_own(self, store):
        """The nearest small area to 19 of Northern Ireland's schools is an Irish one."""
        store = with_pois(store, "nursery", (100, *LEEDS_AT), (1, *RATHMINES_AT))
        r = pois.nearest_pois(store, "nursery", "Rathmines", max_km=5)
        assert (r.within, r.not_covered) == (1, ["I"]) and r.note

    def test_a_nation_with_its_own_is_covered(self, store):
        store = with_pois(store, "nursery", (100, *LEEDS_AT), (30, *RATHMINES_AT))
        r = pois.nearest_pois(store, "nursery", "Rathmines", max_km=5)
        assert (r.within, r.not_covered, r.note) == (30, [], None)

    def test_the_nation_is_the_places_and_not_the_nearest_small_areas(self, store):
        """The fixture's Derry is an English small area's, and Dublin's are the nearest: a
        place just inside a border is not the nation's across it."""
        assert pois.nearest_pois(store, "pub", "Derry").not_covered == []

    def test_well_run_pubs_where_no_pub_is_known_to_be(self, store):
        import polars as pl

        store.pois = store.pois.filter(~pl.col("detail").str.contains('"well_run": true'))
        r = pois.nearest_pois(store, "well_run_pub", "LS6 3HN")
        assert (r.pois, r.within, r.not_covered) == ([], 0, ["E"])

    def circle(self, store, *people: tuple[str, int]):
        """The store with small areas of these nations, so many residents each, within a
        kilometre of the LS6 fixture and nobody else near."""
        rows = store.features.filter(store.features["nation"] == "E")[:1]
        x, y = to_bng(*reversed(LEEDS_AT))
        away = store.features.with_columns(pwc_x=pl.lit(x + 500_000.0))
        near = [
            rows.with_columns(
                nation=pl.lit(nation), population=pl.lit(count, rows["population"].dtype),
                pwc_x=pl.lit(x + 100.0 * i), pwc_y=pl.lit(y),
            )
            for i, (nation, count) in enumerate(people)
        ]  # fmt: skip
        store.features = pl.concat([away, *near])
        store.__dict__.pop("lsoa_tree", None)
        return store

    @pytest.mark.parametrize(
        "people, named",
        [
            # Belleek, 10 km: "3 primary schools", with 51% of the residents in Ireland
            ((("N", 4_900), ("I", 5_100)), ["I"]),
            ((("N", 18_919), ("I", 9)), []),
            ((("N", 9_400), ("I", 600)), ["I"]),
        ],
    )
    def test_a_nation_over_the_border_is_named_as_well(self, store, people, named):
        store = with_pois(store, "nursery", (100, *LEEDS_AT))
        store.poi_nations = store.poi_nations | {"nursery": {"E", "N"}}
        r = pois.nearest_pois(self.circle(store, *people), "nursery", "LS6 3HN", max_km=5)
        assert (r.within, r.not_covered) == (100, named)
        if named:
            assert "no nursery locations for Ireland" in r.note
            assert "don't give the number as all there are" in r.note
        else:
            assert r.note is None

    def test_irish_pubs_lack_ratings_and_not_places(self, store):
        store.poi_nations = store.poi_nations | {"well_run_pub": {"E"}}
        r = pois.nearest_pois(store, "well_run_pub", "Rathmines")
        assert "no ratings, not that there are no such pubs; list the nearest of the" in r.note
        assert "no well run pub locations" not in r.note

    def test_on_the_demos_places(self):
        """Six cities' real places: Ireland's schools and hygiene ratings are the only gaps."""
        from lix_api.store import Store

        demo = Store(serve_dir=ROOT / "fixtures" / "demo" / "serve")
        gaps = {(c, n) for c, held in demo.poi_nations.items() for n in "EWSNI" if n not in held}
        schools = {"primary_school", "secondary_school", "other_school"}
        assert gaps == {(c, "I") for c in {*schools, "well_run_pub"}}


class TestTheMapShowsWhatTheToolShowed:
    """#361: a tool set some of the map's fields and left the rest as the last tool had them."""

    EDINBURGH = (-3.21, 55.94, -3.17, 55.96)
    PUB = {"category": "pub", "name": "The Pub", "distance_m": 10, "source": "test",
           "licence": "OGL-3.0", "point": {"lat": 55.95, "lon": -3.19}}  # fmt: skip

    def before(self, **view):
        return asked(map={"bbox": self.EDINBURGH, "pois": [self.PUB], **view})

    def shown(self, store, ctx) -> bool:
        """Every outlined area's middle is in the box the page is told to show."""
        view, middles = ctx.deps.state.map, []
        for column in ("lsoa21cd", "msoa21cd", "lad_cd"):
            of = store.features.filter(store.features[column].is_in(view.highlighted))
            middles += of.select("pwc_lon", "pwc_lat").rows()
        west, south, east, north = view.bbox
        return bool(middles) and all(
            west <= lon <= east and south <= lat <= north for lon, lat in middles
        )

    @pytest.mark.parametrize(
        "names",
        [["Headingley", "Brighton"], ["Leeds City Council", "Cardiff"], ["LS6 3HN", "Rathmines"]],
    )
    def test_a_comparison_moves_the_map_to_its_areas(self, store, names):
        ctx = self.before()
        assistant.compare_areas(ctx, names)
        assert len(ctx.deps.state.map.highlighted) == 2
        assert self.shown(store, ctx)

    def test_the_box_is_no_larger_than_the_areas(self, store):
        """The fixture's small areas are 0.02° by 0.01°, and Headingley is two of them."""
        ctx = self.before()
        assistant.compare_areas(ctx, ["E01000001", "E01000002"])
        two = store.features.filter(store.features["lsoa21cd"].is_in(["E01000001", "E01000002"]))
        assert ctx.deps.state.map.bbox == (
            two["bbox_w"].min(), two["bbox_s"].min(), two["bbox_e"].max(), two["bbox_n"].max(),
        )  # fmt: skip

    def test_a_ranking_by_the_overall_score_takes_the_last_measure_off(self, store):
        ctx = self.before()
        assistant.rank_areas(ctx, within="Leeds", sort_by="indicator:house_price")
        assert ctx.deps.state.map.layer == "indicator:house_price"
        assistant.rank_areas(ctx, within="Leeds")
        assert ctx.deps.state.map.layer == "overall"

    def test_a_ranking_of_everywhere_shows_the_areas_it_lists(self, store):
        """It has no scope to show, and the map stayed on the last question's town."""
        ctx = self.before()
        assistant.rank_areas(ctx, limit=3)
        assert self.shown(store, ctx)

    def test_a_scope_is_shown_whole(self, store):
        ctx = self.before()
        result = assistant.rank_areas(ctx, within="Leeds", limit=1).return_value
        assert ctx.deps.state.map.bbox == result.bbox and self.shown(store, ctx)

    def test_a_list_of_nothing_from_everywhere_leaves_the_map_where_it_is(self, store):
        ctx = self.before()
        assistant.rank_areas(ctx, conditions=[{"measure": "house_price", "at_most": 1}])
        assert ctx.deps.state.map.bbox == self.EDINBURGH
        assert ctx.deps.state.map.highlighted == []

    def test_the_last_lists_markers_go(self, store):
        for call in (
            lambda ctx: assistant.compare_areas(ctx, ["Headingley", "Brighton"]),
            lambda ctx: assistant.rank_areas(ctx, within="Leeds"),
        ):
            ctx = self.before()
            assert len(ctx.deps.state.map.pois) == 1
            call(ctx)
            assert ctx.deps.state.map.pois == []


DEMO = ROOT / "fixtures" / "demo" / "serve"


@pytest.fixture(scope="module")
def cities():
    """The committed six-city pack, where Belfast and Dublin are real."""
    from lix_api.store import Store

    return Store(serve_dir=DEMO)


class TestEveryRowSaysWhichWayIsBetter:
    """#455: a comparison gave each area's figures with neither a unit nor a direction, and
    replies called the dearer area the cheaper."""

    def rows(self, store, *names):
        c = compare.compare_areas(store, list(names))
        return c, {r.measure: r for r in c.rows}

    def test_a_row_has_its_unit_its_direction_and_the_area_it_favours(self, cities):
        c, rows = self.rows(cities, "Headingley, Leeds", "Chapel Allerton, Leeds")
        headingley, chapel = (a.code for a in c.areas)
        price = rows["indicator:house_price"]
        assert (price.label, price.unit, price.better) == ("Typical house price", "£", "lower")
        assert price.best == [headingley]
        burglary = rows["indicator:crime_burglary"]
        assert (burglary.better, burglary.best) == ("lower", [chapel])
        assert (rows["overall"].better, rows["overall"].best) == ("higher", [chapel])
        assert (rows["theme:amenities"].unit, rows["theme:amenities"].best) == (
            "score", [headingley],
        )  # fmt: skip

    def test_the_rows_are_the_tables_in_its_order(self, cities):
        c, rows = self.rows(cities, "Headingley, Leeds", "Morningside, Edinburgh")
        assert list(rows) == [
            "overall", *(f"theme:{t}" for t in c.theme_labels),
            *(f"indicator:{i}" for i in c.indicator_labels),
        ]  # fmt: skip
        assert {r.label for r in c.rows} >= {*c.theme_labels.values(), *c.indicator_labels.values()}

    def test_no_area_is_best_where_nobody_judges_or_nothing_tells_them_apart(self, cities):
        c, rows = self.rows(cities, "Headingley, Leeds", "Chapel Allerton, Leeds")
        ages = rows["indicator:under_16"]
        assert (ages.better, ages.best) == (None, [])
        rent = rows["indicator:private_rent"]  # one rent for all of Leeds
        assert len({a.indicators["private_rent"] for a in c.areas}) == 1 and rent.best == []
        across, rows = self.rows(cities, "Headingley, Leeds", "Morningside, Edinburgh")
        assert "crime_violence" in across.across_nations or across.across_nations
        for i in across.across_nations:
            assert (rows[f"indicator:{i}"].better, rows[f"indicator:{i}"].best) == (None, [])

    def test_a_condition_of_a_ranking_says_the_same_of_its_measure(self, cities):
        """One place says what a measure is, for a comparison's rows and a ranking's filters."""
        _, rows = self.rows(cities, "Headingley, Leeds", "Chapel Allerton, Leeds")
        r = ranking.rank_areas(
            cities, "Leeds", level="msoa", max_median_price=300_000, urban=True,
            min_theme_scores={"safety": 40},
        )  # fmt: skip
        price, safety, urban = r.filters
        for condition in (price, safety):
            row = rows[condition.measure]
            assert (condition.label, condition.unit, condition.better) == (
                row.label, row.unit, row.better,
            )  # fmt: skip
        assert (price.better, safety.better, urban.better) == ("lower", "higher", None)

    def read(self, store, *names) -> dict:
        from lix_api.agent.brief import as_read

        return as_read("compare_areas", compare.compare_areas(store, list(names)), store)

    KEYS = ("better_than_the_other_on", "worse_than_the_other_on", "neither_better_nor_worse")

    def test_of_two_areas_each_says_what_it_is_better_and_worse_on(self, cities):
        """ "Whitby West is much safer and cheaper to live in", of the dearer of the two: it was
        told what it is best on, and the price was in the other's list."""
        read = self.read(cities, "Headingley, Leeds", "Chapel Allerton, Leeds")
        headingley, chapel = read["areas"]
        better, worse, neither = self.KEYS
        low, high = self.prices(cities)
        assert f"Typical house price: cheaper, {low} against {high}" in headingley[better]
        assert f"Typical house price: dearer, {high} against {low}" in chapel[worse]
        burglary = r"Burglary: lower, [\d.]+ against [\d.]+ per 1,000 residents a year"
        assert [x for x in chapel[better] if re.fullmatch(burglary, x)]
        assert "Distance to nearest GP practice" in " ".join(chapel[worse])
        # Nobody judges the residents' ages, and no word says that one of them is worse
        ages = [x for x in headingley[neither] if x.startswith("Residents aged 20 to 34: higher, ")]
        assert ages and "%" in ages[0]
        [rent] = [x for x in read["level_in_both"] if x.startswith("Private rent")]
        assert re.fullmatch(r"Private rent \(council average\): £[\d,]+ a month", rent)
        assert read["rows"] == {} and "best_on" not in headingley

    @pytest.mark.parametrize(
        "pair",
        [
            ("Headingley, Leeds", "Chapel Allerton, Leeds"), ("Leeds", "Cardiff"),
            ("Headingley, Leeds", "Morningside, Edinburgh"),
            ("Dublin City", "Belfast City Council"), ("Rathmines", "Ranelagh"),
        ],
    )  # fmt: skip
    def test_every_row_is_said_once_from_each_side_or_is_in_the_table(self, cities, pair):
        c = compare.compare_areas(cities, list(pair))
        read = self.read(cities, *pair)
        a, b = read["areas"]
        better, worse, neither = self.KEYS

        def labels(lines) -> list[str]:
            return [line.rpartition(": ")[0] for line in lines]

        assert labels(a[better]) == labels(b[worse]) and labels(a[worse]) == labels(b[better])
        assert labels(a[neither]) == labels(b[neither])
        said = [*(x for k in self.KEYS for x in labels(a[k])), *labels(read["level_in_both"])]
        assert len(set(said)) == len(said)
        assert {*said, *read["rows"]} == {row.label for row in c.rows}
        # The page's table marks the same area in each row
        for row in c.rows:
            if row.label in said and row.label not in labels(read["level_in_both"]):
                won = [x["code"] for x in (a, b) if row.label in labels(x[better])]
                assert won == row.best, row.label
        for label, row in read["rows"].items():
            unsaid = {"not_one_measure", "leaves_out", "stands_in_for"} & row.keys()
            assert unsaid or None in row["figures"].values(), label

    def test_the_two_sided_form_is_not_longer_than_the_rows_were(self, cities):
        """The budget of a conversation counts it (#336)."""
        c = compare.compare_areas(cities, ["Headingley, Leeds", "Chapel Allerton, Leeds"])
        read = self.read(cities, "Headingley, Leeds", "Chapel Allerton, Leeds")
        assert len(json.dumps(read)) < 0.75 * len(c.model_dump_json())

    def test_of_three_each_says_what_it_is_worst_on_too(self, cities):
        read = self.read(cities, "Headingley", "Chapel Allerton, Leeds", "Harehills, Leeds")
        by_price = sorted(
            read["areas"], key=lambda a: read["rows"]["Typical house price"]["figures"][a["name"]]
        )
        cheapest, middle, dearest = by_price
        assert "Typical house price (cheapest)" in cheapest["best_on"]
        assert "Typical house price (dearest)" in dearest["worst_on"]
        assert "Typical house price" not in " ".join(middle["best_on"] + middle["worst_on"])
        for a in by_price:
            assert not {*a["best_on"]} & {*a["worst_on"]}

    def reread(self, store, *names, **figures) -> dict:
        """What the model reads of a comparison with other figures: safety=(50, 40), ..."""
        from lix_api.agent.brief import as_read

        page = compare.compare_areas(store, list(names)).model_dump(mode="json")
        for ident, values in figures.items():
            for a, v in zip(page["areas"], values, strict=True):
                a["themes" if ident in ("safety", "housing") else "indicators"][ident] = v
        return as_read("compare_areas", json.dumps(page), store)

    TWO = ("Headingley, Leeds", "Chapel Allerton, Leeds")

    def prices(self, store) -> list[str]:
        """The two house prices of the demo pack, which every data release cuts anew."""
        areas = compare.compare_areas(store, list(self.TWO)).areas
        return [f"£{a.indicators['house_price']:,.0f}" for a in areas]

    def test_the_last_thing_said_is_which_is_the_dearer_to_buy(self, cities):
        """ "Safer and cheaper", of the dearer of two, and "cheaper to reach a supermarket"."""
        rule = "Say cheaper only of a price: a supermarket or a GP is nearer, a burglary rate lower"
        read, (low, high) = self.read(cities, *self.TWO), self.prices(cities)
        assert list(read)[-1] == "to_buy" and read["to_buy"] == (
            f"Chapel Allerton North is the dearer to buy ({high}) and Headingley the cheaper "
            f"({low}). {rule}"
        )
        three = self.read(cities, *self.TWO, "Harehills, Leeds")
        assert list(three)[-1] == "to_buy" and three["to_buy"].endswith(rule)
        assert f"Chapel Allerton North is the dearest to buy ({high}) and " in three["to_buy"]
        level = self.reread(cities, *self.TWO, "Harehills, Leeds",
                            house_price=(300_000.2, 200_000, 299_999.9))  # fmt: skip
        assert level["to_buy"].startswith("Headingley and Harehills South are the dearest to buy")

    def test_a_rows_figures_have_the_digits_that_a_reply_gives(self, cities):
        """ "£246,256.38" and "76.934 offences" were read out as they stood."""
        read = self.reread(cities, *self.TWO, "Harehills, Leeds",
                           house_price=(246_256.38, 198_655.6, 314_917.2),
                           crime_violence=(76.934, 6.7281, 102.47))  # fmt: skip
        price, crime = (
            list(read["rows"][cities.indicators[i].label]["figures"].values())
            for i in ("house_price", "crime_violence")
        )
        assert price == [246_256, 198_656, 314_917] and crime == [76.9, 6.73, 102]

    def test_the_cheapest_of_two_is_not_the_cheapest_of_three(self, cities):
        """Of Dublin, Manchester and Leeds, Leeds was "the cheapest to buy", and Dublin has no
        open price."""
        read, (low, high) = self.read(cities, "Dublin City", *self.TWO), self.prices(cities)
        assert read["to_buy"].startswith(
            "The data has no price for Dublin City. Of the others, Chapel Allerton North is the "
            f"dearer to buy ({high}) and Headingley the cheaper ({low}). "
        )
        price = read["rows"]["Typical house price"]
        assert price["figures"]["Dublin City"] is None
        assert price["in_words"].endswith("; no figure for Dublin City")
        dublin, headingley, chapel_allerton = read["areas"]
        missing = "no figure for Dublin City"
        assert f"Typical house price (cheapest), {missing}" in headingley["best_on"]
        assert f"Typical house price (dearest), {missing}" in chapel_allerton["worst_on"]
        assert missing not in " ".join(dublin["best_on"] + dublin["worst_on"])

    def test_nothing_is_dearer_where_prices_are_level_or_missing(self, cities):
        for prices in ((300_000.2, 300_000.1), (300_000, None), (None, None)):
            assert "to_buy" not in self.reread(cities, *self.TWO, house_price=prices), prices

    def test_of_two_nations_one_is_the_cheaper_and_it_says_whose_prices_they_are(self, cities):
        """A list had York's prices and Edinburgh's in one order, and a comparison of the two said
        not to say which is cheaper."""
        refs = ["Headingley, Leeds", "Morningside, Edinburgh"]
        page = compare.compare_areas(cities, refs)
        assert "house_price" not in page.across_nations
        assert page.published_by == {
            "house_price": {"price_paid": ["E"], "ros_house_prices": ["S"]}
        }
        # The deprivation of each is its own nation's, as before
        across = page.note.partition("Give each area's figure")[0]
        assert "Income deprivation" in across and "Typical house price" not in across
        [price] = [r for r in page.rows if r.measure == "indicator:house_price"]
        cheaper = min(page.areas, key=lambda a: a.indicators["house_price"])
        assert price.best == [cheaper.code]
        for source, nation in (("price_paid", "England"), ("ros_house_prices", "Scotland")):
            known = cities.manifest["sources"][source]
            title, period = known["title"].partition(" (")[0], known["period"]["label"]
            assert f"{nation}: {title} ({period})" in page.note
        assert "say which area has the lower one" in page.note
        assert "Say in one line of when each is" in page.note
        read = self.read(cities, *refs)
        assert read["note"] == page.note and "not_one_measure" not in str(read.get("to_buy"))
        assert read["to_buy"].startswith("Morningside West and Craighouse is the dearer to buy (")
        assert "Typical house price" not in read["rows"]  # said under each area, as of one nation

    def test_neither_nation_is_the_cheaper_by_what_a_band_d_home_is_charged(self, cities):
        """Cardiff was "the cheaper" on Band D, in bold, in an answer that had York cheaper for a
        typical home. The two are not one home, and both are of 2026/27."""
        refs = ["Headingley, Leeds", "Cardiff"]
        charges = ["council_tax", "council_tax_typical"]
        page = compare.compare_areas(cities, refs, measures=charges)
        best = {r.measure: r.best for r in page.rows}
        why = page.across_nations["council_tax"]
        assert why.endswith(
            "A Band D home is another home in each nation: one that was worth £68,001 to £88,000 "
            "in 1991 in England, £91,001 to £123,000 in 2003 in Wales."
        )
        assert best["indicator:council_tax"] == [] and "council_tax" not in page.published_by
        # The bill of the area's own homes is made in one way, from the bands that they are in
        from lix_api.agent.brief import as_read

        said = as_read("compare_areas", page, cities)["asked_about"]
        assert "none has more or less of it" in said[0]
        assert "(typical home here), £ a year: Headingley is the lower: £" in said[1]
        assert "council_tax_typical" not in page.across_nations
        # Within a nation a Band D home is one home
        alike = compare.compare_areas(cities, ["Leeds", "Brighton"], measures=charges)
        [row] = [r for r in alike.rows if r.measure == "indicator:council_tax"]
        assert "council_tax" not in alike.across_nations and len(row.best) == 1

    def test_nor_is_an_area_the_cheaper_by_its_domestic_rates(self, cities):
        """They go by the homes that an area has, as the bill does in England (#673)."""
        from lix_api.agent.brief import as_read

        rates = "indicator:domestic_rates"
        listed = ranking.rank_areas(cities, "Belfast", level="msoa", sort_by=rates, limit=50)
        assert listed.order == "Sorted by Domestic rates (typical home), lowest first"
        two = [listed.results[0].code, listed.results[-1].code]
        page = compare.compare_areas(cities, two, measures=["domestic_rates"])
        [said] = as_read("compare_areas", page, cities)["asked_about"]
        low = next(a.name for a in page.areas if a.code == two[0])
        assert f": {low} is the lower: £" in said and "cheaper" not in said

    def test_the_bill_of_a_typical_home_comes_with_the_charge_for_band_d(self, cities):
        """Asked where council tax is lower, York or Cardiff, the assistant compared Band D, said
        that it cannot be compared, and stopped there in five of six replies (#649)."""
        from lix_api.agent.brief import as_read

        rate, bill = "indicator:council_tax", "indicator:council_tax_typical"
        two = ["Headingley, Leeds", "Cardiff"]
        for refs in (two, [*two, "Morningside, Edinburgh"]):
            page = compare.compare_areas(cities, refs, measures=["council_tax", "no2"])
            assert page.measures == [rate, bill, "indicator:no2"]
            assert page.areas[0].indicators["council_tax_typical"] and not page.not_checked
            read = as_read("compare_areas", page, cities)
            assert read["asked_about"][1].startswith("Council tax (typical home here), £ a year: ")
            assert "is the lower: £" in read["asked_about"][1]
            # It goes by the homes that an area has, and nobody is the cheaper by that
            assert "say where a typical home pays less" in read["note"]
            assert "call no council the cheaper" in read["note"]
            for area in read["areas"] if len(refs) == 2 else ():
                [row] = [x for x in area["neither_better_nor_worse"] if "typical home here" in x]
                assert re.search(r": (lower|higher), £[\d,]+ against £[\d,]+ a year$", row), row
        # One row of it where it was asked for as well, and none where it does not answer
        both = compare.compare_areas(cities, two, measures=["council_tax_typical", "council_tax"])
        assert both.measures == [bill, rate] and "a typical home pays less" in both.note
        for refs in (["Leeds", "Brighton"], ["Leeds", "Edinburgh"]):
            page = compare.compare_areas(cities, refs, measures=["council_tax"])
            assert page.measures == [rate]
            assert "council_tax_typical" not in page.areas[0].indicators
            assert "a typical home pays less" not in (page.note or "")
        plain = compare.compare_areas(cities, two)
        assert "council_tax_typical" not in plain.areas[0].indicators

    def test_level_stays_level_and_the_years_are_named_where_they_differ(self, cities):
        """The note said to name the lower one of £145,693 and £145,829, which the same text calls
        level; and that a difference "can be that of the years" of two bills of 2026/27."""
        store = Store(serve_dir=cities.serve_dir)
        refs = ["Headingley, Leeds", "Morningside, Edinburgh"]
        level, years = "the lower one, or that they are about level", "can be that of the years"
        note = compare.compare_areas(store, refs).note
        assert level in note and years in note
        sources = {k: dict(v) for k, v in store.manifest["sources"].items()}
        sources["ros_house_prices"]["period"] = sources["price_paid"]["period"]
        store.__dict__["manifest"] = store.manifest | {"sources": sources}
        note = compare.compare_areas(store, refs).note
        assert level in note and years not in note and "when each is" not in note

    def test_prices_of_one_nation_need_no_word_on_their_sources(self, cities):
        for refs in (self.TWO, ("Headingley, Leeds", "Cardiff")):  # one Land Registry
            page = compare.compare_areas(cities, list(refs))
            assert page.published_by == {} and "different sources" not in (page.note or "")

    def test_a_better_housing_score_makes_no_dearer_area_more_affordable(self, cities):
        """Garforth East is dearer than Far Headingley and has the better score on "Housing &
        affordability": 6 replies of 21 called it the more affordable."""
        label = compare.compare_areas(cities, list(self.TWO)).theme_labels["housing"]
        prices = {"house_price": (280_631, 288_542)}
        yet = ", yet dearer to buy"

        def better(read) -> list[str]:
            return sum((a["better_than_the_other_on"] for a in read["areas"]), [])

        read = self.reread(cities, *self.TWO, housing=(52.5, 62.8), **prices)
        assert (
            f"(£280,631). Chapel Allerton North scores higher on {label}, a score and not a price: "
            "don't call it more affordable to buy. Say cheaper only"
        ) in read["to_buy"]
        # In the score's own row and in no other
        assert [row for row in better(read) if yet in row] == [f"{label}: 62.8 against 52.5{yet}"]
        # The cheaper has the better score, one has none, or the two are level as they are shown
        for score in ((62.8, 52.5), (None, 62.8), (52.5, None), (None, None), (52.49, 52.51)):
            read = self.reread(cities, *self.TWO, housing=score, **prices)
            assert "affordable to buy" not in read["to_buy"] and yet not in str(read), score
        level = (300_000.1, 300_000.2)
        assert yet not in str(
            self.reread(cities, *self.TWO, housing=(52.5, 62.8), house_price=level)
        )

    def test_the_best_housing_score_of_three_is_not_the_lowest_price(self, cities):
        def said(housing, prices) -> str:
            areas = (*self.TWO, "Harehills, Leeds")
            return self.reread(cities, *areas, housing=housing, house_price=prices)["to_buy"]

        warning = "Chapel Allerton North scores highest on "
        assert warning in said((50, 60, 40), (200_000, 300_000, 250_000))
        assert "affordable to buy" not in said((50, 40, 60), (200_000, 300_000, 200_000))
        # An area without a price has no part in it, whatever its score
        higher = warning.replace("highest", "higher")
        assert higher in said((50, 60, 90), (200_000, 300_000, None))
        assert "affordable to buy" not in said((50, 40, 90), (200_000, 300_000, None))

    def test_the_mark_goes_by_the_pages_own_word_for_housing(self, cities):
        """On the page in Welsh the theme has its Welsh name."""
        from lix_api.agent.brief import as_read

        page = compare.compare_areas(cities, list(self.TWO)).model_dump(mode="json")
        page["theme_labels"]["housing"] = "Tai a fforddiadwyedd"
        for a, score, price in zip(page["areas"], (50, 60), (200_000, 300_000), strict=True):
            a["themes"]["housing"], a["indicators"]["house_price"] = score, price
        read = as_read("compare_areas", json.dumps(page), cities)
        assert "scores higher on Tai a fforddiadwyedd, a score" in read["to_buy"]
        assert str(read).count("yet dearer to buy") == 1

    def test_a_figure_without_end_is_passed_over(self, cities):
        """JSON as python writes it has "Infinity", and a price of it ended the turn."""
        from lix_api.agent.brief import as_read

        page = compare.compare_areas(cities, list(self.TWO)).model_dump(mode="json")
        page["areas"][0]["indicators"]["house_price"] = float("inf")
        text = json.dumps(page)
        assert as_read("compare_areas", text, cities) == text

    def test_a_crime_that_goes_against_the_safety_score_is_named(self, cities):
        """Gosforth has the better score and the more violent crime."""

        def said(**figures):
            return self.reread(cities, *self.TWO, **figures).get("on_crime")

        against = {"crime_violence": (14.53, 22.56), "crime_burglary": (5.46, 4.07)}
        assert said(safety=(42.8, 50.5), **against) == (
            "Chapel Allerton North scores higher on Safety, but Headingley has fewer violent and "
            "sexual offences (14.5 against 22.6)"
        )
        both = {"crime_violence": (14.53, 22.56), "crime_burglary": (4.07, 5.46)}
        assert said(safety=(42.8, 50.5), **both).endswith(" and less burglary (4.07 against 5.46)")
        for quiet in (
            {"safety": (50.5, 42.8), **both}, {"safety": (50.51, 50.52), **both},
            {"safety": (None, 50.5), **both},
            {"safety": (42.8, 50.5), "crime_violence": (22.561, 22.564),
             "crime_burglary": (None, 4)},
        ):  # fmt: skip
            assert said(**quiet) is None, quiet
        # Recorded by other police forces in other ways, they are not set side by side
        dublin = self.read(cities, "Dublin City", "Belfast City Council")
        assert "on_crime" not in dublin

    def test_an_estimate_is_not_said_as_a_count(self, cities, monkeypatch):
        """All of Greater Manchester's crime is estimated, and the last line of a comparison
        gave it like any other: "Abbey Hey has fewer violent offences (67.3 against 76.9)"."""
        from lix_api.agent.brief import as_read

        of_headingley = pl.col("msoa_name") == "Headingley"
        assert compare.compare_areas(cities, list(self.TWO)).estimated == {}
        monkeypatch.setattr(cities, "base_features", cities.base_features.with_columns(
            pl.when(of_headingley).then(pl.lit("imputed")).otherwise("q__crime_violence")
            .alias("q__crime_violence")
        ))  # fmt: skip
        page = compare.compare_areas(cities, list(self.TWO))
        headingley = page.areas[0].code
        assert page.estimated == {"crime_violence": [headingley]}
        violence = cities.indicators["crime_violence"].label
        assert f"Estimates, not counts: {violence} in Headingley. Say so" in page.note
        figures = page.model_dump(mode="json")
        for a, safety, crime in zip(figures["areas"], (42.8, 50.5), (14.53, 22.56), strict=True):
            a["themes"]["safety"], a["indicators"]["crime_violence"] = safety, crime
        read = as_read("compare_areas", figures, cities)
        assert read["on_crime"].endswith(
            "(14.5 against 22.6). The crime figures of Headingley are estimates, not counts: say so"
        )
        assert read["note"] == page.note

    def test_the_evals_read_the_figures_from_either_form(self, cities):
        """The checks of a reply know which area is the dearer from what the model read."""
        from evals.evaluators import scored_areas
        from evals.rows import compared

        for names in (["Headingley, Leeds", "Chapel Allerton, Leeds"],
                      ["Headingley", "Chapel Allerton, Leeds", "Harehills, Leeds"]):  # fmt: skip
            c = compare.compare_areas(cities, names)
            read = json.dumps(self.read(cities, *names))
            page, _ = compared([c.model_dump_json()])
            areas, _ = compared([read])
            assert all({"overall", "theme:safety"} <= figures.keys() for figures in page.values())
            for name, figures in page.items():
                for i, value in figures.items():
                    if value is not None:  # with the themes' scores and the overall
                        assert areas[name][i] == pytest.approx(value, rel=0.006), (name, i)
            assert scored_areas([read]) == scored_areas([c.model_dump_json()])
            assert scored_areas([read], "price") == scored_areas([c.model_dump_json()], "price")

    def test_a_row_that_goes_against_its_themes_score_says_so(self, cities):
        """Walkley leads Crookes on safety and has the more violent crime: 3 replies in 10
        carried the lead over to it."""
        three = ("Headingley, Leeds", "Chapel Allerton, Leeds", "Harehills, Leeds")
        rows = self.read(cities, *three)["rows"]
        said = [row["in_words"] for row in rows.values() if "though" in row.get("in_words", "")]
        assert said and all(re.search(" scores? highest on ", words) for words in said)
        assert "though" not in rows["Typical house price"]["in_words"]

    def words(self, figures, lead=(), unit="per 1,000 residents a year"):
        from lix_api.agent.brief import _in_words
        from lix_api.models import ComparedRow

        row = ComparedRow(measure="indicator:x", label="X", unit=unit, better="lower", best=[])
        return _in_words(row, figures, list(lead), "Safety", [])

    def test_figures_that_read_alike_are_level(self):
        """ "A is the lower: 2.97 against 2.97 in B"."""
        assert self.words({"A": 2.971, "B": 2.968}, ["A"]) == "A and B are level at 2.97".replace(
            "A and B", "B and A"
        )
        assert self.words({"A": 2.5, "B": 2.971, "C": 2.968}, ["C"]) == (
            "From the lowest: A 2.5, C and B level at 2.97, though C scores highest on Safety"
        )
        # Level with the first, C is not behind it
        assert "though" not in self.words({"A": 2.971, "B": 3.5, "C": 2.968}, ["A"])

    def test_an_area_without_a_figure_is_not_in_the_sentence(self):
        assert self.words({"A": 1.0, "B": 2.0}, ["C"]) == "A is the lower: 1 against 2 in B"
        assert self.words({"A": 1.0, "B": 2.0}, ["C", "B"]).endswith(
            ", though B scores higher on Safety"
        )

    def test_three_areas_are_put_in_order(self, cities):
        rows = self.read(cities, "Headingley", "Chapel Allerton, Leeds", "Harehills, Leeds")["rows"]
        words = rows["Typical house price"]["in_words"]
        figures = rows["Typical house price"]["figures"]
        order = sorted(figures, key=figures.get)
        assert words.startswith("From the cheapest: ")
        assert [words.index(name) for name in order] == sorted(words.index(n) for n in order)


class TestOverallsOnDifferentThemes:
    """#410: an Irish overall leaves out Housing and Schools, and stood in bold beside a
    Northern Irish one that leaves out Schools alone."""

    BOTH, SCHOOLS = ["education", "housing"], ["education"]

    def test_a_comparison_names_the_themes_each_overall_leaves_out(self, cities):
        c = compare.compare_areas(cities, ["Dublin City", "Belfast City Council"])
        assert c.overall_excludes == {"I": self.BOTH, "N": self.SCHOOLS}
        assert (c.rows[0].measure, c.rows[0].better, c.rows[0].best) == ("overall", None, [])
        assert "Ireland leaves out Schools & childcare and Housing & affordability" in c.note
        assert "Northern Ireland leaves out Schools & childcare" in c.note

    def test_two_areas_of_one_nation_or_of_the_same_themes_have_nothing_to_say(self, cities):
        for pair in (["Rathmines", "Ranelagh"], ["Headingley, Leeds", "Morningside, Edinburgh"]):
            c = compare.compare_areas(cities, pair)
            assert (
                c.overall_excludes == {} and c.rows[0].best and "leaves out" not in (c.note or "")
            )

    def test_a_theme_with_no_weight_is_in_nobodys_overall(self, cities):
        """With Housing and Schools at 0, a Dublin overall and a Leeds one rest on the same."""
        weights = {t: 1.0 for t in cities.themes} | {"housing": 0.0}
        two = ["Rathmines", "Headingley, Leeds"]
        c = compare.compare_areas(cities, two, theme_weights=weights)
        assert c.overall_excludes == {"I": self.SCHOOLS}
        c = compare.compare_areas(cities, two, theme_weights=weights | {"education": 0.0})
        assert c.overall_excludes == {} and c.rows[0].best

    def test_a_ranking_names_them_too(self, cities):
        r = ranking.rank_areas(cities, "UK and Ireland", level="lad", limit=20)
        assert {a.code[0] for a in r.results} >= {"I", "N", "E"}
        assert r.overall_excludes == {"I": self.BOTH, "N": self.SCHOOLS}
        assert "Ireland leaves out" in r.note
        assert ranking.rank_areas(cities, "Leeds", level="msoa").overall_excludes == {}

    def test_a_list_all_of_one_nation_was_still_ranked_against_the_others(self, cities):
        """The ten best neighbourhoods of the two countries are all Irish: their place there
        rests on seven themes and that of those they beat on nine. Only who asks for both has
        them in one list (#639)."""
        r = ranking.rank_areas(cities, "UK and Ireland", level="msoa", limit=3)
        assert {a.code[0] for a in r.results} == {"I"}
        assert r.overall_excludes == {"I": self.BOTH, "N": self.SCHOOLS}
        # By one measure the overall ranks nothing, and stands beside the listed rows alone
        r = ranking.rank_areas(cities, level="msoa", limit=3, sort_by="indicator:house_price")
        assert {a.code[0] for a in r.results} <= {"N", "S", "E", "W"}
        assert "I" not in r.overall_excludes

    def test_the_model_reads_it_on_the_row(self, cities):
        from lix_api.agent.brief import as_read

        c = compare.compare_areas(cities, ["Dublin City", "Belfast City Council"])
        read = as_read("compare_areas", c, cities)
        dublin, belfast = (a["name"] for a in read["areas"])
        assert read["rows"]["Overall"]["leaves_out"] == {
            dublin: ["Schools & childcare", "Housing & affordability"],
            belfast: ["Schools & childcare"],
        }
        said = [x for a in read["areas"] for key, x in a.items() if isinstance(x, list)]
        assert len(said) == 6 and not any("Overall" in line for lines in said for line in lines)
        assert "overall_excludes" in assistant.INSTRUCTIONS


class TestAThemeWithEveryMeasureAtZero:
    """#505: it had no column, and a ranking or a comparison ended in an error. It is the theme
    at 0: out of the overall, with no score, and not a gap in the data."""

    THEMES = ("safety", "environment", "health", "education", "transport", "amenities",
              "housing", "community", "climate")  # fmt: skip

    def off(self, store, theme):
        return {i.id: 0 for i in store.scored if i.theme == theme}

    def every_answer(self, store, **weights):
        return {
            "msoa": ranking.rank_areas(store, within="Leeds", level="msoa", limit=5, **weights),
            "lsoa": ranking.rank_areas(store, within="Leeds", level="lsoa", limit=5, **weights),
            "compare": compare.compare_areas(store, ["Leeds", "Cardiff"], **weights),
            "profile": areas.area_profile(store, "Leeds", **weights),
            "explain": explain.explain_score(store, "Leeds", **weights),
        }

    def test_the_nine_themes_are_the_ones_tried(self, cities):
        assert set(self.THEMES) == set(cities.themes)

    @pytest.mark.parametrize("theme", THEMES)
    def test_it_is_answered_as_with_the_theme_at_0(self, cities, theme):
        def figures(answer):
            rows = getattr(answer, "results", None) or getattr(answer, "areas", None) or [answer]
            place = "overall_percentile"
            return [(getattr(r, "code", None), r.overall, getattr(r, place),
                     getattr(r, "stability", None)) for r in rows]  # fmt: skip

        by_measure = self.every_answer(cities, indicator_weights=self.off(cities, theme))
        by_theme = self.every_answer(cities, theme_weights={theme: 0})
        for name, answer in by_measure.items():
            assert figures(answer) == figures(by_theme[name]), name

        label = cities.themes[theme].label
        for name in ("msoa", "lsoa", "compare", "explain"):
            assert f"{label}: no score" in by_measure[name].note, name
            assert "No data is missing" in by_measure[name].note
        assert {a.themes[theme] for a in by_measure["compare"].areas} == {None}
        profile = by_measure["profile"]
        assert {t.theme for t in profile.themes if t.score is None} == {theme}
        assert "theme_off" in profile.flag_codes and "theme_gap" not in profile.flag_codes
        assert f"Does not count towards the score: {label}." in " ".join(profile.flags)
        assert not by_measure["compare"].overall_excludes

    def test_nothing_is_said_where_no_theme_is_off(self, cities):
        """Nor of one that the nation lacks: that is the gap it was."""
        dublin = areas.area_profile(cities, "Dublin City")
        assert "theme_gap" in dublin.flag_codes and "theme_off" not in dublin.flag_codes
        assert explain.explain_score(cities, "Dublin City").note is None
        both = {**self.off(cities, "education"), **self.off(cities, "housing")}
        dublin = areas.area_profile(cities, "Dublin City", indicator_weights=both)
        assert "theme_off" not in dublin.flag_codes
        # At 0 themselves, in the weights that every answer repeats, they have their score
        said = self.every_answer(cities, theme_weights={"health": 0})
        assert all("no score" not in (said[k].note or "") for k in ("msoa", "compare", "explain"))

    def test_a_nations_own_gap_is_not_switched_off(self, cities, monkeypatch):
        """Though the pack may have a measure or two of the theme there."""
        off = self.off(cities, "health")
        assert scoring.switched_off(cities, off, ["W"]) == ["health"]
        monkeypatch.setattr(cities, "theme_gaps", {**cities.theme_gaps, "W": ["health"]})
        assert scoring.switched_off(cities, off, ["W"]) == []
        assert scoring.switched_off(cities, off, ["W", "E"]) == ["health"]

    def test_its_columns_are_those_of_a_theme_without_data(self, cities):
        """No score, and a coverage of 0 and not of nothing, as Ireland's Housing has."""
        _, themes, off = scoring.resolve_weights(cities, None, None, self.off(cities, "health"))
        scores = scoring.scores_for(cities, themes, off)
        assert scores["theme__health"].null_count() == scores.height
        assert set(scores["theme_coverage__health"]) == {0.0}
        dublin = cities.features["nation"] == "I"
        assert set(scores.filter(dublin)["theme_coverage__housing"]) == {0.0}

    def test_it_is_not_among_what_one_nations_overall_leaves_out(self, cities):
        """Ireland leaves out Schools and Housing against England; with Schools off for both,
        Housing alone is the difference."""
        off = self.off(cities, "education")
        c = compare.compare_areas(cities, ["Leeds", "Dublin City"], indicator_weights=off)
        assert c.overall_excludes == {"I": ["housing"]}
        assert "Schools & childcare: no score" in c.note

    def test_a_theme_can_be_off_in_one_nation_alone(self, cities):
        """Ireland scores Community by one measure, which no other nation has: its overall
        dropped the theme, and the card said that it left out two themes and not three."""
        off = {"pobal_deprivation": 0}
        c = compare.compare_areas(cities, ["Leeds", "Dublin City"], indicator_weights=off)
        assert c.overall_excludes == {"I": ["education", "housing", "community"]}
        assert [a.themes["community"] is None for a in c.areas] == [False, True]
        assert "theme_off" in areas.area_profile(cities, "Dublin", indicator_weights=off).flag_codes
        leeds = areas.area_profile(cities, "Leeds", indicator_weights=off)
        assert "theme_off" not in leeds.flag_codes

    def test_a_list_by_it_is_refused_for_the_weights_and_not_for_the_data(self, cities):
        with pytest.raises(ValueError, match="every scored measure of it is at 0") as refused:
            ranking.rank_areas(
                cities, within="Leeds", level="msoa", sort_by="theme:health",
                indicator_weights=self.off(cities, "health"),
            )  # fmt: skip
        assert "not scored in" not in str(refused.value)

    def test_a_minimum_on_it_is_left_out_for_the_weights_and_not_for_the_data(self, cities):
        r = ranking.rank_areas(
            cities, within="Leeds", level="msoa", min_theme_scores={"health": 50, "safety": 10},
            indicator_weights=self.off(cities, "health"),
        )  # fmt: skip
        assert [f.measure for f in r.filters] == ["theme:safety"] and r.candidates
        assert [(n.measure, n.reason) for n in r.not_checked] == [("theme:health", "no_figure")]
        assert "No data is missing" in r.note and "no open data" not in r.note

    def test_the_model_reads_why_there_is_no_score(self, cities):
        from lix_api.agent.brief import as_read

        said = self.every_answer(cities, indicator_weights=self.off(cities, "health"))
        for tool, name in (("rank_areas", "msoa"), ("compare_areas", "compare"),
                           ("explain_score", "explain")):  # fmt: skip
            read = to_json(as_read(tool, said[name], cities)).decode()
            assert f"{cities.themes['health'].label}: no score" in read, tool
        one = explain.explain_score(
            cities, "Leeds", theme="safety", indicator_weights=self.off(cities, "health")
        )
        assert one.note is None

    @pytest.mark.parametrize("locale", ["en", "cy", "gd", "ga"])
    def test_the_card_says_it_in_the_language_of_the_page(self, cities, locale):
        off = self.off(cities, "health")
        profile = areas.area_profile(cities, "Leeds", indicator_weights=off, locale=locale)
        said = profile.flags[profile.flag_codes.index("theme_off")]
        health = (cities.manifest["i18n"].get(locale) or {}).get("themes", {}).get("health", {})
        assert health.get("label", cities.themes["health"].label) in said
        assert ("Does not count" in said) == (locale == "en")


class TestTheIrishThemeGap:
    LABELS = {"education": "Scoileanna", "climate": "Aeráid"}

    @pytest.mark.parametrize(
        ("gaps", "named"),
        [(["education"], "Scoileanna"), (["education", "climate"], "Scoileanna, Aeráid")],
    )
    def test_the_sentence_fits_one_theme_and_two(self, store, gaps, named):
        """It said that Ireland publishes "too cold" open data (rófhuar), and went on with a
        singular "é" where two themes were named (#502)."""
        irish = {"themes": {t: {"label": label} for t, label in self.LABELS.items()}}
        some = SimpleNamespace(
            manifest={"i18n": {"ga": irish}}, themes=store.themes, theme_gaps={"I": gaps}
        )
        assert areas.flag_texts(some, {"theme_gap"}, "I", "ga") == [
            f"Foilsíonn an náisiún seo róbheagán sonraí oscailte chun {named} a scóráil: "
            "taispeántar “sonraí teoranta” ina leith, gan aon scór a chur san iomlán."
        ]


class TestTheEvals:
    def judge(self, evaluator, **trace):
        from evals.harness import Trace

        return evaluator.evaluate(SimpleNamespace(output=Trace(**trace)))

    def test_a_tool_called_too_often_fails_the_case(self):
        from evals.evaluators import MostCalls, evaluators_for
        from evals.harness import ToolCall

        capped = ToolCall("rank_areas", {"within": "Dublin", "max_median_price": 400_000})
        open_ = ToolCall("rank_areas", {"within": "Dublin", "max_median_price": None})
        [_, once] = evaluators_for(
            {"most_calls": [{"tool": "rank_areas", "arg": "max_median_price", "most": 1}]}
        )
        assert self.judge(once, calls=[capped, open_, open_]).value
        twice = self.judge(once, calls=[capped, capped])
        assert not twice.value and "2 calls, at most 1" in twice.reason
        assert not self.judge(MostCalls("rank_areas", 2), calls=[capped, open_, open_]).value

    @pytest.mark.parametrize(
        ("reply", "right"),
        [
            ("There are 39 pubs within 2 km of LS6 3AA; the nearest is 210 m away.", True),
            ("There are 8 pubs within 2 km of LS6 3AA.", False),
            ("There are plenty of pubs around LS6 3AA.", False),
        ],
    )
    def test_a_count_of_places_is_the_radiuss(self, reply, right):
        from evals.evaluators import evaluators_for

        [_, counts] = evaluators_for({"counts_within": True})
        returns = [json.dumps({"pois": [{}] * 8, "within": 39}), json.dumps({"status": "ok"})]
        assert self.judge(counts, reply=reply, returns=returns).value is right
        assert not self.judge(counts, reply=reply, returns=[]).value

    @pytest.mark.parametrize(
        ("reply", "right"),
        [
            ("12,865 neighbourhoods, made of 62,833 small areas, in five nations (2021).", True),
            ("**12,865** scored neighbourhoods, and the **62,833 smaller areas** in them.", True),
            ("- Neighbourhoods: 12,865\n- Small areas: 62,833", True),
            ("62,833 neighbourhoods, made of 12,865 small areas.", False),
            ("12,865 and 62,833.", False),
            ("It covers 12,865 neighbourhoods.", False),
            ("It covers 62,833 small areas.", False),
            ("12,865 neighbourhoods and 62,833 small areas, 6,856 of them in England.", False),
            ("About 13,000 neighbourhoods, made of 62,833 small areas.", False),
        ],
    )
    def test_the_index_is_counted_as_the_instructions_have_it(self, reply, right):
        from evals.evaluators import evaluators_for

        [_, counts] = evaluators_for({"counts_of_the_index": True})
        told = "Asked how many: 12,865 neighbourhoods, made of 62,833 small areas."
        assert self.judge(counts, reply=reply, returns=[], instructions=told).value is right
        assert not self.judge(counts, reply=reply, returns=[]).value

    @pytest.mark.parametrize("price", [316_213.379, 318_250.0])
    def test_two_prices_for_one_area_fail_the_consistent_check(self, price):
        """Far Headingley & Weetwood on the ranking's card and on the comparison's (#284),
        with one score on both."""
        from evals.evaluators import ConsistentScores

        far = {"level": "msoa", "code": "E02006852", "name": "Far Headingley & Weetwood"}
        ranked = {"results": [far | {"overall": 70.1, "median_price": price}]}
        row = {"unit": "£", "figures": {far["name"]: 316_213.379}}
        read = {"areas": [far], "rows": {
            "Overall": {"figures": {far["name"]: 70.1}}, "Typical house price": row,
        }}  # fmt: skip
        page = {"areas": [far | {"overall": 70.1, "indicators": {"house_price": 316_213.379}}]}
        for compared in (read, page):
            told = self.judge(
                ConsistentScores(), returns=[json.dumps(ranked), json.dumps(compared)]
            )
            assert told.value is (price == 316_213.379)
            assert told.value or "318250" in told.reason and "price" in told.reason

    def test_a_profiles_prices_are_held_to_it_too(self, store):
        """A council's own price and its small area's, and a neighbourhood's, each against the
        list's."""
        from evals.evaluators import ConsistentScores

        council, whole = (
            areas.area_profile(store, ref).model_dump(mode="json")
            for ref in ("Brighton and Hove", "Headingley")
        )
        lists = [ranking.rank_areas(store, level=level, limit=50).model_dump(mode="json")
                 for level in ("lsoa", "lad", "msoa")]  # fmt: skip
        returns = [json.dumps(r) for r in (council, whole, *lists)]
        assert self.judge(ConsistentScores(), returns=returns).value
        codes = (council["lsoa21cd"], "E06000043", "E02000001")
        for profile, listed, code in zip((council, council, whole), lists, codes, strict=True):
            [row] = [r for r in listed["results"] if r["code"] == code]
            row["median_price"] += 1_000
            told = self.judge(
                ConsistentScores(), returns=[json.dumps(r) for r in (profile, listed)]
            )
            assert not told.value and code in told.reason
            row["median_price"] -= 1_000

    def test_a_comparison_of_two_levels_fails_the_same_level_check(self, store):
        from evals.evaluators import evaluators_for

        [_, check] = evaluators_for({"same_level": True})
        profile = areas.area_profile(store, "Headingley").model_dump_json()
        small = json.loads(profile)["lsoa21cd"]

        def told(first: str):
            c = compare.compare_areas(store, [first, "Hanover"])
            return self.judge(check, returns=[profile, "Unknown place 'x'", c.model_dump_json()])

        assert told("Headingley").value
        assert not told(small).value and "(lsoa)" in told(small).reason
        assert not self.judge(check, returns=[profile]).value

    # Real replies on Haiku 5.5, of two and three areas; the words are on the wrong area in
    # the first five
    HEADINGLEY = {"house_price": 258_832, "crime_burglary": 11.06, "gp_distance": 341}
    CHAPEL = {"house_price": 316_525, "crime_burglary": 6.18, "gp_distance": 417}
    LEEDS = {"Headingley": HEADINGLEY, "Chapel Allerton North": CHAPEL}
    GARFORTH = {
        "Garforth East": {"house_price": 296_307, "crime_violence": 13.2},
        "Guiseley East & South": {"house_price": 281_026, "crime_violence": 36.1},
    }
    BRISTOL = {
        "Clifton Village": {"house_price": 443_900, "crime_violence": 17.2},
        "Redland & St Andrew's": {"house_price": 498_623, "crime_violence": 17.9},
        "Bedminster": {"house_price": 322_792, "crime_violence": 64.6},
    }

    @pytest.mark.parametrize(
        ("reply", "areas", "wrong"),
        [
            ("Headingley is stronger on amenities, pubs and transport, but it is pricier to buy in "
             "(about £259k against £317k in Chapel Allerton North, which is the cheaper of the "
             "two).", LEEDS, "Headingley"),
            ("Garforth East wins on safety (violent crime roughly a third of Guiseley's rate), and "
             "it is the only one of the two that sits under £300,000 with room to spare.",
             GARFORTH, "Guiseley"),
            ("Chapel Allerton leads on safety, burglary, schools and environment, with lower house "
             "prices, fewer students and more space.", LEEDS, "Chapel"),
            ("Headingley leads on amenities (97 vs 80) and has the lower burglary rate.", LEEDS,
             "Headingley"),
            ("Headingley's GP is further away.", LEEDS, "Headingley"),
            ("Guiseley East & South is over your limit.", GARFORTH, "Guiseley"),
            ("Bedminster is the dearest of the three.", BRISTOL, "Bedminster"),
            # The same things said of the right area
            ("Chapel Allerton North edges Headingley overall (70.5 vs 68.3), with lower burglary "
             "and higher house prices. Headingley is cheaper to buy into, and its burglary rate is "
             "about double.", LEEDS, None),
            ("Garforth East and Guiseley are both under £300,000. Guiseley is the cheaper at about "
             "£281,000; for a lower price, look there.", GARFORTH, None),
            ("Clifton Village and Redland score well above Bedminster, which is held back by "
             "safety (violent crime is far higher). Clifton and Redland are both far more "
             "expensive.", BRISTOL, None),
            ("If you want a cheaper home, Chapel Allerton is not cheaper than Headingley.", LEEDS,
             None),
            ("The two are almost level.", LEEDS, None),
        ],
    )  # fmt: skip
    def test_words_on_the_wrong_area_are_caught(self, reply, areas, wrong):
        from evals.rows import wrong_way_round

        fault = wrong_way_round(reply, areas, 300_000)
        assert (fault is None) if wrong is None else (fault and wrong in fault), fault

    WHITBY = {
        "Whitby West": {
            "house_price": 211_277, "private_rent": 852, "crime_violence": 46.5,
            "crime_burglary": 2.2, "gp_distance": 648, "supermarket_distance": 387,
            "patients_per_gp": 1_562, "primary_school_quality": 0.575, "well_run_pubs": 0.66,
            "theme:safety": 57.8, "theme:education": 29.8, "theme:amenities": 67,
            "theme:transport": 64.8, "theme:housing": 58.6, "overall": 60.7,
        },
        "Scarborough (Ramshill & South Cliff)": {
            "house_price": 135_399, "private_rent": 852, "crime_violence": 87.4,
            "crime_burglary": 5.62, "gp_distance": 696, "supermarket_distance": 648,
            "patients_per_gp": 1_879, "primary_school_quality": 0.561, "well_run_pubs": 0.86,
            "theme:safety": 30.9, "theme:education": 48.5, "theme:amenities": 86.2,
            "theme:transport": 73.5, "theme:housing": 59, "overall": 63.5,
        },
    }  # fmt: skip
    IT = "Scarborough (Ramshill & South Cliff) scores slightly higher overall, 63.5 against 60.7. "

    @pytest.mark.parametrize(
        ("reply", "wrong"),
        [
            # Said of the wrong area, and missed before
            (IT + "It is clearly stronger on schools, and far stronger on safety (31 against 58).",
             "stronger on safety"),
            (IT + "It is much stronger on safety, schools and amenities, but costs about £77,000 "
             "more to buy (£136k against £213k).", "stronger on safety"),
            (IT + "It has better amenities and pubs, but it costs about £76,000 more.",
             "£76,000 more"),
            (IT + "Whitby West is safer, and it costs about £76,000 less.", "£76,000 less"),
            ("Whitby West wins clearly on safety (57.8 against 30.9) and on house prices, which "
             "are about £76,000 lower.", "house prices"),
            (IT + "It is much stronger on schools and connectivity, but it has higher crime, "
             "burglary and house prices (£135k against £211k).", "house prices"),
            (IT + "It is clearly better on schools, and it is the pricier option at £211,277 for "
             "Whitby West against £135,399 here.", "pricier option"),
            ("Whitby West is better on safety, with less violent crime and burglary, and on the "
             "cost of its housing.", "cost of its housing"),
            (IT + "Whitby West is much safer and cheaper to live in than Scarborough is not.",
             "cheaper to live in"),
            ("Whitby West is much safer and has cheaper rent.", "cheaper rent"),
            # Right, and stopped before
            ("Whitby West is much safer, with lower crime and burglary, and is cheaper to reach a "
             "supermarket, but it is about £76,000 dearer to buy in and weaker on schools, "
             "amenities and transport.", None),
            ("Whitby West is clearly safer and cheaper to commute to a supermarket from, but it "
             "is much pricier to buy in (£211k against £135k).", None),
            ("Whitby West is safer, with cheaper-to-reach shops and cheaper GP access.", None),
            ("Scarborough leads on schools, amenities and house prices, which are much lower there "
             "(about £136k against £213k).", None),
            (IT + "It wins on schools, transport and price, and homes cost about £76,000 less. "
             "Whitby West is much safer, and has better primary schools nearby.", None),
            ("Whitby West's nearest supermarket is about 390 m away. Scarborough is pricier than "
             "many areas.", None),
            ("Scarborough edges Whitby West overall. Whitby West is well ahead on safety (57.8 "
             "against 30.9), and it is cheaper to buy in Scarborough, and its burglary rate is "
             "lower.", None),
        ],
    )  # fmt: skip
    def test_a_theme_a_list_and_a_way_there_are_read_too(self, reply, wrong):
        """Whitby is the safer and the dearer (#455): real replies, some of them shortened."""
        from evals.rows import takes_back, wrong_way_round

        fault = wrong_way_round(reply, self.WHITBY)
        assert (fault is None) if wrong is None else (fault and wrong in fault), fault
        assert takes_back(reply) is None

    @pytest.mark.parametrize(
        ("reply", "back"),
        [
            ("Whitby West is much safer (57.8 against 30.9) and has lower house prices... actually "
             "it is dearer, at £211,277.", True),
            ("Schools are weak in both, while Whitby West is cheaper to buy in... no, Whitby West "
             "is the pricier one.", True),
            ("Whitby West is cheaper to live in, at £211k against £135k, wait, Whitby West is the "
             "dearer one.", True),
            ("Whitby West is also less expensive to buy? No: Scarborough's typical price is lower.",
             True),
            ("Whitby West is safer... wait, that is right.  It is the dearer.", True),
            # A correction of an earlier reply is a sentence of its own, and "actually" a word
            ("Whitby West is safer. Correction: my earlier reply quoted 56.6, one small area.",
             False),
            ("Whitby West is actually the safer one, no matter the price, and is dearer.", False),
        ],
    )  # fmt: skip
    def test_a_sentence_that_takes_itself_back_is_a_miss_of_its_own_kind(self, reply, back):
        from evals.evaluators import evaluators_for

        areas = [{"name": name, "indicators": row} for name, row in self.WHITBY.items()]
        page = {"preset": "balanced", "areas": areas}
        told = {
            type(e).__name__: self.judge(e, reply=reply, returns=[json.dumps(page)]).value
            for e in evaluators_for({"rows_right_way_round": True})
        }
        assert told["NoSecondThoughts"] is not back and told["RowsRightWayRound"]

    def test_the_check_reads_the_runs_own_comparison(self, cities):
        """In the page's form and in the model's, with the price limit of the list before."""
        from evals.evaluators import evaluators_for

        from lix_api.agent.brief import as_read

        [check] = [
            e for e in evaluators_for({"rows_right_way_round": True})
            if type(e).__name__ == "RowsRightWayRound"
        ]  # fmt: skip
        listed = ranking.rank_areas(cities, "Leeds", level="msoa", max_median_price=300_000)
        c = compare.compare_areas(cities, ["Headingley, Leeds", "Chapel Allerton, Leeds"])
        page, read = c.model_dump_json(), json.dumps(as_read("compare_areas", c, cities))
        for compared in (page, read):
            returns = [listed.model_dump_json(), compared]
            for reply, right in (
                ("Headingley is the cheaper and under your limit.", True),
                ("Chapel Allerton North is the cheaper.", False),
                ("Chapel Allerton North is within your budget.", False),
            ):
                assert self.judge(check, reply=reply, returns=returns).value is right, reply
        assert not self.judge(check, reply="Both are fine.", returns=[]).value

    def test_the_price_row_is_named_as_the_catalogue_names_it(self, store):
        from evals.evaluators import PRICE_ROW

        assert store.indicators["house_price"].label == PRICE_ROW


class TestAPlaceIsInOnePlace:
    """#351: a council was in three places. "Pubs near Sheffield" started from the middle of
    its bounding box, 7 km from the city; a profile of York was of the city centre by the name
    and of the students' halls by the code."""

    def councils(self, store):
        lads = store.areas.filter(store.areas["level"] == "lad")
        return dict(lads.select("code", "name").iter_rows())

    def test_a_councils_name_and_its_code_are_one_small_area(self, cities):
        for code, name in self.councils(cities).items():
            by_name, by_code = (search.resolve_area(cities, ref) for ref in (name, code))
            assert by_name[0] == by_code[0], name
            assert by_name[1].code == code

    def test_near_a_council_is_near_the_city_of_its_name(self, cities):
        cities_of = {
            row["name"]: row
            for row in cities.places.filter(cities.places["place_type"] == "City").to_dicts()
        }
        checked = 0
        for code, name in self.councils(cities).items():
            city = cities_of.get(search.town_of(name))
            council = cities.features["lad_cd"][cities.lsoa_index[city["lsoa21cd"]]] if city else 0
            if council != code:
                continue
            point, label, _ = search.resolve_point(cities, code)
            assert (point.lat, point.lon) == (city["lat"], city["lon"]), name
            assert label == name
            checked += 1
        assert checked >= 4

    def test_the_pubs_near_a_city_are_those_at_its_centre(self, cities):
        by_name = pois.nearest_pois(cities, near="Leeds", category="pub", limit=5).pois
        by_code = pois.nearest_pois(cities, near="E08000035", category="pub", limit=5).pois
        assert [p.name for p in by_name] == [p.name for p in by_code]
        assert by_name[0].distance_m < 500  # the middle of the box is in Moortown

    def test_a_namesake_somewhere_else_is_not_the_council(self, store):
        """Croydon in Cambridgeshire is not the London borough's middle: without a place of
        its name inside, an area stands where most of its residents are."""
        code = store.areas.filter(store.areas["level"] == "lad")["code"][0]
        inside = store.features.filter(store.features["lad_cd"] == code)
        away = store.features.filter(store.features["lad_cd"] != code).row(0, named=True)
        elsewhere = store.places[:1].with_columns(
            name=pl.lit(inside["lad_nm"][0]), lsoa21cd=pl.lit(away["lsoa21cd"])
        )
        alone = SimpleNamespace(features=store.features, places=elsewhere)
        lsoa, point = search.middle_of(alone, "lad", code)
        home = inside.sort("population", "lsoa21cd", descending=[True, False]).row(0, named=True)
        assert lsoa == home["lsoa21cd"]
        assert (point.lat, point.lon) == (home["pwc_lat"], home["pwc_lon"])

    def test_a_city_or_a_town_comes_before_a_village_of_the_name(self, store):
        """York has a hamlet called York as well, whichever is first in the table."""
        lad = store.areas.filter(store.areas["level"] == "lad").row(0, named=True)
        inside = store.features.filter(store.features["lad_cd"] == lad["code"])["lsoa21cd"]
        kinds = ("Hamlet", "Village", "Suburban Area", "Town", "City")
        for first in (kinds, kinds[::-1]):
            named = pl.concat(
                store.places[:1].with_columns(
                    name=pl.lit(lad["name"]), place_type=pl.lit(kind), lsoa21cd=pl.lit(inside[0]),
                    place_id=pl.lit(f"{i}"), lat=pl.lit(float(kinds.index(kind))),
                )
                for i, kind in enumerate(first)
            )  # fmt: skip
            for left in (5, 4, 3):  # without the city the town, without both the suburb
                here = named.filter(pl.col("place_type").is_in(kinds[:left]))
                alone = SimpleNamespace(features=store.features, places=here)
                _, point = search.middle_of(alone, "lad", lad["code"])
                assert point.lat == left - 1, (first, left)

    @pytest.mark.parametrize(
        "council, city",
        [
            ("City of Edinburgh", "Edinburgh"),
            ("Glasgow City", "Glasgow"),
            ("Kingston upon Hull, City of", "Kingston upon Hull"),
            ("York", "York"),
            ("Derry City and Strabane", "Derry City and Strabane"),
            ("Armagh City, Banbridge and Craigavon", "Armagh City, Banbridge and Craigavon"),
            ("Herefordshire, County of", "Herefordshire, County of"),
        ],
    )
    def test_the_city_a_council_is_named_for(self, council, city):
        assert search.town_of(council) == city


class TestAPrintedNameComesBackAsItself:
    """#352: a row handed back as the list printed it was another area: "Crookes, Sheffield" the
    next neighbourhood, "York (York)" the council, and any row of Belfast's nothing at all."""

    @pytest.fixture(scope="class")
    def neighbourhoods(self, cities):
        rows = cities.features.select("msoa21cd", "msoa_name", "lad_nm").unique("msoa21cd")
        return list(rows.sort("msoa21cd").iter_rows())

    def meant(self, store, ref):
        """The area a comparison would take the reference as."""
        place = search.search_place(store, ref, limit=1)[0]
        return (search.named_area(store, place) or (place.kind, place.code))[1]

    @pytest.mark.parametrize("label", ["{}, {}", "{} ({})"])
    def test_every_neighbourhood_with_its_council(self, cities, neighbourhoods, label):
        wrong = [
            label.format(name, council)
            for code, name, council in neighbourhoods
            if self.meant(cities, label.format(name, council)) != code
        ]
        assert not wrong

    def test_every_row_of_a_ranking_of_small_areas(self, cities):
        rows = ranking.rank_areas(cities, level="lsoa", limit=50).results
        assert [self.meant(cities, r.name) for r in rows] == [r.code for r in rows]

    def test_a_small_area_as_a_comparison_heads_its_column(self, cities):
        found = compare.compare_areas(cities, ["LS6 3HN", "E01033010"]).areas
        assert all(a.level == "lsoa" and "(" in a.name for a in found)
        assert [self.meant(cities, a.name) for a in found] == [a.code for a in found]

    def test_a_neighbourhood_in_northern_ireland_is_found_and_has_a_card(self, cities):
        rows = ranking.rank_areas(cities, within="Belfast", limit=2).results
        assert all(r.code[0] == "N" for r in rows)
        for r in rows:
            place = search.search_place(cities, r.name)[0]
            assert (place.kind, place.code, place.lsoa21cd) == ("msoa", r.code, r.code)
        # Its name and its code are one area, not two columns
        both = [rows[0].name, rows[0].code, rows[1].code]
        compared = compare.compare_areas(cities, both).areas
        assert [a.code for a in compared] == [r.code for r in rows]

    def test_a_comma_inside_a_name_is_not_where_its_council_begins(self, cities, neighbourhoods):
        code, name, council = next(n for n in neighbourhoods if "," in n[1])
        assert self.meant(cities, f"{name}, {council}") == code

    def test_a_suburb_stays_first_where_it_means_the_same_area(self, cities):
        """It has a card to open; the neighbourhood has none."""
        first = search.search_place(cities, "Headingley, Leeds")[0]
        assert (first.kind, first.name) == ("place", "Headingley")

    def test_a_name_two_areas_have_is_neither(self, cities, neighbourhoods):
        assert search.lookup_label(cities, "Headingley") == []  # a bare name is a search
        assert search.lookup_label(cities, "Headingley, Sheffield") == []

    def test_a_suburb_is_still_ranked_with_what_is_around_it(self, cities):
        """Also where the suburb's point is in the next neighbourhood, and the label is first."""
        assert search.search_place(cities, "Alwoodley, Leeds")[0].kind == "msoa"
        for name in ("Headingley", "Alwoodley"):
            _, label, *_ = ranking._within(cities, f"{name}, Leeds", None)
            assert label == f"within 10 km of {name}"

    @pytest.mark.parametrize("name", ["Methley", "Kirkliston", "Portslade by Sea"])
    def test_a_neighbourhood_that_the_search_has_first_is_ranked_by_itself(self, cities, name):
        """There is a place of the name too: "Strensall" became ten kilometres around York's
        village, 76 areas for the neighbourhood's own."""
        assert search.search_place(cities, name)[0].kind == "msoa"
        others = search.search_place(cities, name)[1:]
        assert any(p.kind == "place" and search.fold(p.name) == search.fold(name) for p in others)
        inside, label, *_ = ranking._within(cities, name, None)
        assert label == name
        assert set(cities.features.filter(inside)["msoa_name"]) == {name}
        assert ranking._within(cities, name, 3)[1] == f"within 3 km of {name}"

    def test_a_label_is_read_in_every_language_and_in_brackets(self, cities):
        for label in (
            "Y Rhath, Cardiff",
            "Y Rhath, Caerdydd",
            "Roath (Caerdydd)",
            "Y Rhath (Cardiff)",
        ):
            [place] = search.lookup_label(cities, label)
            assert (place.kind, place.code) == ("msoa", "W02000396"), label
        assert search.lookup_label(cities, "Y Rhath, Leeds") == []

    def test_the_search_reads_brackets_as_a_place_and_what_it_is_in(self, cities):
        """With a comma inside them "Leith (Edinburgh, Scotland)" was the city of Edinburgh."""
        for name, inside in (("Leith", "Edinburgh, Scotland"), ("Roath", "Cardiff, Wales")):
            assert search.lookup_label(cities, f"{name} ({inside})") == []
            [first, *_] = search.search_place(cities, f"{name} ({inside})")
            assert (first.kind, first.name) == ("place", name)

    @pytest.fixture(scope="class")
    def shared(self, cities):
        """Two neighbourhoods of Leeds with one name, as Waterford has two Kilmeadans; one of a
        small area in Leeds and one in Cardiff printed alike; and a small area that has its
        village's name, as Auchtertool has in Fife."""
        from lix_api.store import Store

        other = Store(serve_dir=cities.serve_dir)
        two = {"E02002373": "Kilmeadan", "E02002363": "Kilmeadan"}
        alike = {"E01011358": "Church Hill 001", "W01001880": "Church Hill 001"}
        hill = {code: "Church Hill" for code in cities.features.filter(
            pl.col("lsoa21cd").is_in(list(alike)))["msoa21cd"]}  # fmt: skip
        village = cities.places.row(by_predicate=pl.col("name") == "Ratho", named=True)["lsoa21cd"]
        other.features = cities.features.with_columns(
            msoa_name=pl.col("msoa21cd").replace(two | hill, default=pl.col("msoa_name")),
            lsoa21nm=pl.col("lsoa21cd").replace(
                alike | {"S01015067": "Ratho"}, default=pl.col("lsoa21nm")
            ),
        )
        other.areas = cities.areas.with_columns(
            name=pl.col("code").replace(two | hill, default=pl.col("name"))
        )
        assert village != "S01015067"
        return other

    def test_the_code_in_a_label_decides(self, shared):
        for code in ("E02002373", "E02002363"):
            for label in (f"Kilmeadan ({code}), Leeds", f"Kilmeadan, Leeds ({code})",
                          f"Kilmeadan ({code})"):  # fmt: skip
                assert self.meant(shared, label) == code
                assert ranking._within(shared, label, None)[2] is not None
        for code in ("E01011358", "W01001880"):
            assert search.resolve_area(shared, f"Church Hill 001 (Church Hill, {code})")[0] == code

    @pytest.mark.parametrize(
        "label, codes",
        [
            # "In Leeds" for both told nobody which one it is
            (
                "Kilmeadan, Leeds",
                (
                    "E02002363 around Chapel Allerton in Leeds",
                    "E02002373 around Headingley in Leeds",
                ),
            ),
            ("Church Hill 001 (Church Hill)", ("E01011358 in Leeds", "W01001880 in Cardiff")),
        ],
    )
    def test_a_label_that_several_areas_share_asks_which(self, shared, label, codes):
        listed = {p.code for p in search.search_place(shared, label)}
        assert {code.split()[0] for code in codes} <= listed  # the search box lists them
        for ask in (
            lambda: areas.area_profile(shared, label),
            lambda: search.resolve_point(shared, label),
            lambda: compare.compare_areas(shared, [label, "Leeds"]),
            lambda: ranking._within(shared, label, None),
        ):
            with pytest.raises(LookupError, match="is the name of 2 areas: .*by its code") as said:
                ask()
            assert all(code in str(said.value) for code in codes)

    def test_a_village_with_its_council_is_no_small_area_of_the_name(self, shared):
        """ "Auchtertool, Fife" was compared as one small area with the neighbourhood of
        Kinghorn, for 45 villages of Scotland."""
        assert search.lookup_label(shared, "Ratho, City of Edinburgh") == []
        assert [p.code for p in search.lookup_label(shared, "Leeds 044A, Leeds")] == ["E01011435"]
        [found, _] = compare.compare_areas(shared, ["Ratho, City of Edinburgh", "Leith"]).areas
        assert found.level == "msoa"

    def test_the_model_is_told_to_pass_a_code(self):
        assert "goes to the\n  next tool by its `code`" in assistant.INSTRUCTIONS
        tools = assistant.agent._function_toolset.tools
        for name, argument in (
            ("get_area_profile", "area"), ("explain_score", "area"),
            ("compare_areas", "areas"), ("nearest_pois", "near"),
        ):  # fmt: skip
            schema = tools[name].function_schema.json_schema
            assert "`code` of an area" in schema["properties"][argument]["description"], name


class TestAProfileIsPassedOnAsWhatWasAskedFor:
    """ "Tell me about Headingley", "compare it with Chapel Allerton": the comparison was of one
    small area of the one with the whole of the other, once the model was told to pass on the
    code a tool had returned (#352). A profile's first code was its small area's. A neighbourhood's
    has one code for everything now (#256), and a council's still has two."""

    @pytest.fixture(params=["get_area_profile", "explain_score"])
    def tool(self, request):
        return request.param

    def result(self, store, tool: str, ref: str, **options):
        run = {"get_area_profile": areas.area_profile, "explain_score": explain.explain_score}
        return run[tool](store, ref, **options)

    @pytest.mark.parametrize(
        "ref, level",
        [
            ("Headingley, Leeds", "msoa"),
            ("E02002373", "msoa"),
            ("E08000035", "lad"),
            ("LS6 3HN", "lsoa"),
            ("E01011435", "lsoa"),
        ],
    )
    def test_it_has_one_code_to_go_on_with(self, cities, tool, ref, level):
        from lix_api.agent.brief import as_read

        page = self.result(cities, tool, ref)
        read = as_read(tool, page, cities, earlier=False)
        larger = page.resolved_from.code if page.resolved_from else page.code
        assert next(iter(read)) == "code" and read["code"] == larger
        if level == "msoa":
            # The small area in the middle has no figure that could be taken for the whole's
            assert "small_area_code" not in read
            assert read["centre_part"].keys() == {"code", "name", "overall"}
            assert read["centre_part"]["code"] == page.lsoa21cd
        else:
            assert read["small_area_code"] == page.lsoa21cd and read.get("centre_part") is None
        assert "lsoa21cd" not in read
        [first, _] = compare.compare_areas(cities, [read["code"], "Chapel Allerton, Leeds"]).areas
        assert (first.level, first.code) == (level, larger)

    def test_an_outside_client_reads_a_code_for_each_use(self, cities, tool, monkeypatch):
        """It has no page that knows which card is open: with one code to go on with, "why" was
        of another small area than the profile."""
        import asyncio

        from fastmcp import Client

        from lix_api import mcp_server

        async def ask(name: str, **arguments):
            async with Client(mcp_server.mcp) as client:
                return (await client.call_tool(name, arguments)).structured_content

        monkeypatch.setattr(mcp_server, "get_store", lambda: cities)
        whole = asyncio.run(ask(tool, area="Wester Hailes, Edinburgh"))
        assert whole["code_to_explain"] == whole["code_to_compare"] == whole["code"] == "S02002685"
        again = asyncio.run(ask("explain_score", area=whole["code_to_explain"]))
        assert (again["code"], again["overall"]) == (whole["code"], whole["overall"])
        first = asyncio.run(ask(tool, area="Cardiff"))
        small, larger = first["lsoa21cd"], first["resolved_from"]["code"]
        assert (first["code_to_explain"], first["code_to_compare"]) == (small, larger)
        again = asyncio.run(ask("explain_score", area=first["code_to_explain"]))
        assert (again["code_to_explain"], again["overall"]) == (small, first["overall"])
        # The profile's is still the one to compare
        assert "code_to_compare" not in again
        again = asyncio.run(ask("get_area_profile", area=first["code_to_explain"]))
        assert (again["code_to_explain"], again["code_to_compare"]) == (small, None)
        # A neighbourhood of the very name that was asked for: nothing says that it has another
        for ref in ("Headingley, Leeds", "E02002373"):
            same = asyncio.run(ask(tool, area=ref))
            assert same.get("resolved_from") is None
            assert same["code_to_explain"] == same["code_to_compare"] == "E02002373"
        for code in ("code_to_compare", "code_to_explain", "code_to_look_around"):
            assert f"`{code}`" in mcp_server.mcp.instructions

    def test_an_outside_client_looks_around_the_place_itself(self, cities, tool, monkeypatch):
        """ "What is near it": of a neighbourhood the search began a median of 4 km from the
        village that was asked for."""
        import asyncio

        from fastmcp import Client

        from lix_api import mcp_server

        async def ask(name: str, **arguments):
            async with Client(mcp_server.mcp) as client:
                return (await client.call_tool(name, arguments)).structured_content

        monkeypatch.setattr(mcp_server, "get_store", lambda: cities)
        village = "Thorner, Leeds"
        [found, *_] = search.search_place(cities, village)
        card = asyncio.run(ask(tool, area=village))
        assert card["code"].startswith("E02") and card["code_to_look_around"] == found.lsoa21cd

        def away(ref):
            points = (search.resolve_point(cities, ref)[0], found.centre)
            return math.dist(*(search.to_bng(p.lon, p.lat) for p in points))

        assert away(card["code_to_look_around"]) < 1_000 and away(card["code"]) > 4_000
        # Alwoodley lies next door to the neighbourhood of its name, whose card this is
        card = asyncio.run(ask(tool, area="Alwoodley"))
        assert (card["code"], card["code_to_look_around"]) == ("E02002341", "E01011558")
        assert cities.features["msoa21cd"][cities.lsoa_index["E01011558"]] != card["code"]
        for ref in ("Leeds", "LS6 3HN"):  # of one small area anyway
            card = asyncio.run(ask(tool, area=ref))
            assert card["code_to_look_around"] == card["code_to_explain"] == card["lsoa21cd"]

    def test_it_is_read_alike_from_the_page_and_from_a_kept_history(self, cities, tool):
        from lix_api.agent.brief import as_read

        for options in ({}, {"theme": "safety"} if tool == "explain_score" else {}):
            page = self.result(cities, tool, "Headingley, Leeds", **options)
            later = as_read(tool, page.model_dump_json(), cities)
            now = as_read(tool, page, cities, earlier=False)
            assert as_read(tool, now, cities) == later == as_read(tool, later, cities)
        if tool == "explain_score":
            assert "caveats" in now and "caveats" not in later  # one theme in full, for a turn

    def test_the_evals_read_the_same_scores_in_it_as_on_the_page(self, cities, tool):
        from evals.evaluators import scored_areas

        from lix_api.agent.brief import as_read

        for ref, areas_scored in (("Headingley, Leeds", 1), ("Leeds", 2)):
            page = self.result(cities, tool, ref)
            found = scored_areas([json.dumps(as_read(tool, page, cities))])
            assert found == scored_areas([page.model_dump_json()]) and len(found) == areas_scored


class TestWhatFollowsACard:
    """After "Tell me about Whitby" (56.6), "why does it score that?" by the code of the
    neighbourhood explained another small area of it (63.0), "near it" began elsewhere, and "save
    it" saved an area that has no card to open (#352). The card is of the neighbourhood now, and has
    the one code (#256); a council's is still of a small area of it, and has two."""

    # One suburb whose small area is not the one in the middle of its neighbourhood
    REF, SMALL, LARGER = "Wester Hailes, Edinburgh", "S01014475", "S02002685"
    COUNCIL, CENTRE = "W06000015", "W01002019"

    @pytest.fixture(autouse=True)
    def on_the_demo_pack(self, cities, monkeypatch):
        import lix_api.agent.state

        monkeypatch.setattr(assistant, "get_store", lambda: cities)
        monkeypatch.setattr(lix_api.agent.state, "get_store", lambda: cities)

    def after(self, *steps, says: str = "And it?"):
        """A conversation in which each (tool, arguments) has been answered, a turn each, as the
        page keeps it (text) or a script does (what the model read), and a new question."""
        from pydantic_ai.messages import (
            ModelRequest,
            ModelResponse,
            ToolCallPart,
            ToolReturnPart,
            UserPromptPart,
        )

        ctx = asked()
        ctx.messages = []
        for i, (tool, arguments) in enumerate(steps):
            result = self.call(ctx, tool, **arguments)
            text = result if isinstance(result, dict) else result.model_dump_json()
            ctx.messages += [
                ModelRequest([UserPromptPart(f"Question {i}")]),
                ModelResponse([ToolCallPart(tool, json.dumps(arguments), f"c{i}")]),
                ModelRequest([ToolReturnPart(tool, text, f"c{i}")]),
            ]
        ctx.messages.append(ModelRequest([UserPromptPart(says)]))
        return ctx

    def call(self, ctx, tool: str, **arguments):
        fn = assistant.agent._function_toolset.tools[tool].function
        return fn(ctx, **arguments).return_value

    @pytest.fixture(params=["get_area_profile", "explain_score"])
    def card(self, request):
        return self.after((request.param, {"area": self.REF}))

    @pytest.fixture(params=["get_area_profile", "explain_score"])
    def council(self, request):
        return self.after((request.param, {"area": "Cardiff"}))

    def old_card(self, cities):
        """The card of the suburb as v0.7.4 gave it, in a conversation that the page kept: of one
        small area, with the neighbourhood's own score beside it."""
        ctx = self.after(("get_area_profile", {"area": self.SMALL}))
        [asked_by, answer] = ctx.messages[-3].parts[0], ctx.messages[-2].parts[0]
        asked_by.args = json.dumps({"area": self.REF})
        kept = json.loads(answer.content)
        new = ("level", "code", "centre_part")
        answer.content = json.dumps({k: v for k, v in kept.items() if k not in new} | {
            "resolved_from": {"kind": "msoa", "code": self.LARGER, "name": "The Calders",
                              "asked_for": "Wester Hailes", "overall": 52.1, "themes": {}}
        })  # fmt: skip
        return ctx

    def test_the_two_codes_stand_for_two_small_areas(self, cities):
        """Else this class would pass whatever the tools do."""
        assert search.resolve_area(cities, self.REF)[0] == self.SMALL
        assert search.resolve_area(cities, self.LARGER)[0] != self.SMALL

    @pytest.mark.parametrize("code", [LARGER, LARGER.lower()])
    def test_why_and_the_profile_again_are_of_the_neighbourhood_on_it(self, cities, card, code):
        shown = areas.area_profile(cities, self.REF)
        for tool in ("explain_score", "get_area_profile"):
            result = self.call(card, tool, area=code)
            assert (result.code, result.overall) == (self.LARGER, shown.overall)
            # And the way to the smaller area is still the one on the card
            assert result.centre_part.code == self.SMALL
            assert card.deps.state.map.selected == self.LARGER

    @pytest.mark.parametrize("code", [COUNCIL, CENTRE, COUNCIL.lower()])
    def test_of_a_council_they_are_of_the_small_area_on_it(self, council, code):
        for tool in ("explain_score", "get_area_profile"):
            result = self.call(council, tool, area=code)
            assert result.code == result.lsoa21cd == self.CENTRE
            # The card still says what it is a part of, and the next comparison has it
            assert result.resolved_from.code == self.COUNCIL
            assert council.deps.state.map.selected == self.CENTRE

    def test_the_smaller_area_in_the_middle_is_itself(self, card):
        """ "Only the middle of it" is asked by the card's `centre_part`."""
        for tool in ("explain_score", "get_area_profile"):
            result = self.call(card, tool, area=self.SMALL)
            assert (result.level, result.code, result.resolved_from) == ("lsoa", self.SMALL, None)
            assert card.deps.state.map.selected == self.SMALL
        found = self.call(card, "compare_areas", areas=[self.SMALL, "LS6 3HN"]).areas
        assert [a.level for a in found] == ["lsoa", "lsoa"]

    def test_why_after_an_old_card_is_of_the_figures_on_it(self, cities):
        for code in (self.LARGER, self.SMALL, self.REF):
            ctx = self.old_card(cities)
            shown = json.loads(ctx.messages[-2].parts[0].content)
            for tool in ("explain_score", "get_area_profile"):
                result = self.call(ctx, tool, area=code)
                assert (result.code, result.overall) == (self.SMALL, shown["overall"]), code
            self.call(ctx, "add_to_shortlist", area=code)
            assert ctx.deps.state.shortlist[0].code == self.SMALL
            found = self.call(ctx, "compare_areas", areas=[code, "Leith"]).areas
            assert found[0].code == self.LARGER

    def test_near_it_is_near_the_place(self, cities, card):
        found = self.call(card, "nearest_pois", category="pub", near=self.LARGER)
        assert found.origin == search.resolve_point(cities, self.REF)[0]
        assert found.origin_label.startswith("Wester Hailes")

    @pytest.mark.parametrize("code", [LARGER, REF])
    def test_what_is_saved_is_the_card(self, card, code):
        self.call(card, "add_to_shortlist", area=code)
        [saved] = card.deps.state.shortlist
        name = {self.LARGER: "The Calders", self.REF: "Wester Hailes"}[code]
        assert (saved.code, saved.name) == (self.LARGER, name)

    def test_a_place_in_a_neighbourhood_that_is_saved_is_saved_with_it(self, cities):
        """After Hebden Bridge was saved Heptonstall was "already there": one neighbourhood."""
        ctx = self.after(says="Save The Calders, then Wester Hailes")
        fn = assistant.agent._function_toolset.tools["add_to_shortlist"].function
        assert "note" not in fn(ctx, area="The Calders, Edinburgh").return_value
        got = fn(ctx, area="Wester Hailes, Edinburgh").return_value
        assert (got["added"], got["already_there"], len(got["shortlist"])) == (False, True, 1)
        assert got["note"] == (
            "Wester Hailes lies in the area that was saved as The Calders. Say that, and not that "
            "Wester Hailes itself was there already"
        )
        # Its own name, from the page with the council behind it, is no other place's
        ctx.deps.state.shortlist[0].name = "The Calders, City of Edinburgh"
        again = fn(ctx, area="The Calders, Edinburgh").return_value
        assert again["already_there"] and "note" not in again

    @pytest.mark.parametrize(
        ("name", "code", "called"),
        [
            ("Edinburgh", "S12000036", "City of Edinburgh"),
            ("Dublin", "I06000007", "Dublin City"),
            ("Belfast", "N09000003", "Belfast"),
            ("Brighton and Hove", "E06000043", "Brighton and Hove"),
            ("Cardiff", "W06000015", "Cardiff"),
            ("Leeds", "E08000035", "Leeds"),
        ],
    )
    def test_a_city_is_saved_as_its_council(self, cities, name, code, called):
        """ "Save Edinburgh" put one small area of 1,500 residents on the Shortlist, and York was
        the council (#662)."""
        ctx = self.after(says=f"Save {name}")
        got = self.call(ctx, "add_to_shortlist", area=name)
        [saved] = ctx.deps.state.shortlist
        assert (saved.code, saved.name, got["area"]) == (code, called, called) and saved.centre
        assert got["note"] == f"What is on the shortlist is the whole council, {called}"
        assert compare.compare_areas(cities, [name, "Otley"]).areas[0].code == code
        again = self.call(ctx, "add_to_shortlist", area=called)
        assert again["already_there"] and len(ctx.deps.state.shortlist) == 1
        # Its centre, asked for as that, is the neighbourhood there, under the name of that
        centre = self.call(ctx, "add_to_shortlist", area=f"{name} city centre")
        row = ctx.deps.state.shortlist[1]
        assert centre["added"] and row.code[:3] != code[:3]
        assert row.name not in (name, called) and called in row.name

    @pytest.mark.parametrize(
        ("name", "saved_as", "no_council"),
        [
            ("Otley", "Otley South, Leeds", False),
            ("Edinburgh", "Old Town, Princes Street and Leith Street, City of Edinburgh", True),
        ],
    )
    def test_a_town_without_an_area_of_its_own_is_saved_under_the_name_of_what_it_is(
        self, cities, monkeypatch, name, saved_as, no_council
    ):
        """ "Save London" put "London" on the Shortlist, and the score beside it was of Strand, St
        James & Mayfair (#662). Nobody's council is London's."""
        if no_council:
            monkeypatch.setattr(search, "council_of_city", lambda store, place: None)
        ctx = self.after(says=f"Save {name}")
        got = self.call(ctx, "add_to_shortlist", area=name)
        [saved] = ctx.deps.state.shortlist
        assert saved.name == got["area"] == saved_as and saved.code[1:3] == "02"
        assert got["note"] == (
            f"{name} has no area of its own in the data, so it cannot be saved as a whole. What is "
            f"on the shortlist is the area that its centre is in, {saved_as}. Say so"
        )
        # What the search keeps for the next who asks is as it was
        assert search.one_area(cities, name).name == name
        again = self.call(ctx, "add_to_shortlist", area=name)
        assert again["already_there"] and again["note"].startswith(
            f"The centre of {name} lies in the area that was saved as {saved_as}. "
        )

    def test_a_town_that_its_neighbourhood_is_called_after_keeps_its_name(self, cities):
        """St Davids is in St Davids & Letterston, and Brynmawr in Bryn-mawr."""
        store = Store(serve_dir=cities.serve_dir)
        town = Place(kind="place", name="Otley", place_type="Town", lsoa21cd="E01011569")
        for own, other in (
            ("Otley & Pool", False), ("Pool, Ot-ley and Arthington", False),
            ("Otley South", True), ("Wharfe Valley", True),
        ):  # fmt: skip
            here = pl.col("msoa21cd") == "E02002333"
            store.__dict__["features"] = cities.features.with_columns(
                pl.when(here).then(pl.lit(own)).otherwise("msoa_name").alias("msoa_name")
            )
            assert assistant._no_such_area(store, town) == other, own
            # A suburb or a village in a larger neighbourhood has its own name in the list
            suburb = town.model_copy(update={"place_type": "Suburban Area"})
            assert not assistant._no_such_area(store, suburb)
        # Nor is anything said of a town that lies in no area of the pack
        for where in (None, "E01999999"):
            nowhere = town.model_copy(update={"lsoa21cd": where})
            assert not assistant._no_such_area(store, nowhere)

    @pytest.mark.parametrize("language", ["msoa_name", "msoa_name_cy"])
    def test_its_name_in_the_other_language_is_its_name(self, cities, language):
        """ "Save Bargod": "has no area of its own", and the area is Bargoed (#662)."""
        store = Store(serve_dir=cities.serve_dir)
        here, other = pl.col("lsoa21cd") == "W01001896", {"msoa_name", "msoa_name_cy"} - {language}
        store.__dict__["features"] = cities.features.with_columns(
            pl.when(~here).then(pl.col(c)).alias(c) for c in other
        )
        for name in ("Whitchurch, Cardiff", "Yr Eglwys Newydd"):
            town = search.one_area(cities, name).model_copy(update={"place_type": "Town"})
            assert town.lsoa21cd == "W01001896" and not assistant._no_such_area(store, town)
            for saved in ("Whitchurch, Cardiff", "Yr Eglwys Newydd, Caerdydd"):
                assert assistant._is_called(store, town, saved)
            assert not assistant._is_called(store, town, "Llandaff, Cardiff")

    def test_the_council_of_a_city_has_its_name_in_the_language_of_the_page(self, cities):
        ctx = self.after(says="Sàbhail Dùn Èideann")
        ctx.deps.state.locale = "gd"
        self.call(ctx, "add_to_shortlist", area="Dùn Èideann")
        [saved] = ctx.deps.state.shortlist
        assert (saved.code, saved.name) == ("S12000036", "Baile Dhùn Èideann")

    def test_the_centre_of_a_city_lies_in_an_area_and_the_city_does_not(self, cities, monkeypatch):
        """ "London lies in the area that was saved as Strand, St James & Mayfair"."""
        ctx = self.after(says="Save it")
        fn = assistant.agent._function_toolset.tools["add_to_shortlist"].function
        # (no council is London's)
        with monkeypatch.context() as patch:
            patch.setattr(search, "council_of_city", lambda store, place: None)
            for name, what in (
                ("Edinburgh", "The centre of Edinburgh"), ("Otley", "The centre of Otley"),
                ("Brighton", "Brighton"),
            ):  # fmt: skip
                ctx.deps.state.shortlist = []
                fn(ctx, area=name)
                ctx.deps.state.shortlist[0].name = "Elsewhere"
                said = fn(ctx, area=name).return_value["note"]
                assert said.startswith(f"{what} lies in the area that was saved as Elsewhere. ")
        # A council is the one that was saved, by whatever name
        ctx.deps.state.shortlist = []
        fn(ctx, area="Cardiff")
        ctx.deps.state.shortlist[0].name = "Dinas Caerdydd"
        again = fn(ctx, area="Cardiff").return_value
        assert again["already_there"] and again["note"].endswith("is the whole council, Cardiff")

    def test_a_place_that_was_saved_in_english_is_the_same_in_welsh(self, cities):
        ctx = self.after(says="Save it")
        fn = assistant.agent._function_toolset.tools["add_to_shortlist"].function
        fn(ctx, area="Llandaff")
        ctx.deps.state.shortlist[0].name = "Llandaff, Cardiff"
        got = fn(ctx, area="Llandâf").return_value
        assert got["area"] == "Llandâf" and got["already_there"] and "note" not in got

    def test_a_council_is_saved_as_the_small_area_on_its_card(self, cities):
        ctx = self.after(("get_area_profile", {"area": "Leeds"}))
        small = ctx.deps.state.map.selected
        self.call(ctx, "add_to_shortlist", area="E08000035")
        [saved] = ctx.deps.state.shortlist
        assert (saved.code, saved.name) == (small, "Leeds City Centre, Leeds")
        # A council named by the user is the council
        ctx = self.after(("get_area_profile", {"area": "Leeds"}), says="Save Leeds for me")
        self.call(ctx, "add_to_shortlist", area="Leeds")
        assert [i.code for i in ctx.deps.state.shortlist] == ["E08000035"]
        # So with a city whose council has another name: its card's small area was "Edinburgh"
        for says, level in (("Save it", "lsoa"), ("Save Edinburgh for me", "lad")):
            ctx = self.after(("get_area_profile", {"area": "Edinburgh"}), says=says)
            small = ctx.deps.state.map.selected
            self.call(ctx, "add_to_shortlist", area="Edinburgh")
            [saved] = ctx.deps.state.shortlist
            assert saved.code == (small if level == "lsoa" else "S12000036")
            assert saved.name.endswith("City of Edinburgh")

    def test_a_comparison_is_of_the_area_asked_for(self, card, council):
        found = self.call(card, "compare_areas", areas=[self.LARGER, "Leith"]).areas
        assert [a.level for a in found] == ["msoa", "msoa"] and found[0].code == self.LARGER
        for code in (self.COUNCIL, self.CENTRE):
            found = self.call(council, "compare_areas", areas=[code, "Leeds"]).areas
            assert [a.level for a in found] == ["lad", "lad"] and found[0].code == self.COUNCIL

    def test_a_ranking_around_it_is_the_one_around_the_place(self, card):
        found = self.call(card, "rank_areas", within=self.LARGER)
        assert found.within == "within 10 km of Wester Hailes"

    @pytest.mark.parametrize("tool", ["get_area_profile", "explain_score"])
    def test_the_next_card_of_the_neighbourhood_is_not_for_the_place_before(self, cities, tool):
        """After Whitemoor came Old Basford, the neighbourhood that it lies in: the card in the chat
        led to the small area nearest its middle, and the Area tab to Whitemoor's (#661)."""
        ctx = self.after((tool, {"area": "Black Moor, Leeds"}))
        view = ctx.deps.state.map
        assert view.selected == view.selected_for.code == "E02002341"
        shown = self.call(ctx, tool, area="Alwoodley")
        assert (shown.code, shown.centre_part.place) == (view.selected, None)
        tab = areas.area_profile(
            cities, view.selected, place=view.selected_for and view.selected_for.place
        )
        assert tab.centre_part.code == shown.centre_part.code
        # The small area on the way keeps it: from there the page leads back to the neighbourhood
        ctx = self.after((tool, {"area": "Black Moor, Leeds"}))
        before = ctx.deps.state.map.selected_for
        part = self.call(ctx, tool, area="E02002341").centre_part.code
        self.call(ctx, tool, area=part)
        assert ctx.deps.state.map.selected == part and ctx.deps.state.map.selected_for == before

    def test_the_words_are_found_behind_an_explanation_by_code(self):
        ctx = self.after(
            ("get_area_profile", {"area": self.REF}), ("explain_score", {"area": self.LARGER}),
            ("compare_areas", {"areas": [self.LARGER, "Leith"]}),
        )  # fmt: skip
        assert self.call(ctx, "explain_score", area=self.LARGER).lsoa21cd == self.SMALL
        assert (
            self.call(ctx, "nearest_pois", category="pub", near=self.LARGER).origin_label[:13]
            == "Wester Hailes"
        )

    def test_a_code_from_a_list_since_then_is_the_lists(self, cities):
        """ "Compare the first two" of the small areas around is of small areas."""
        ctx = self.after(
            ("get_area_profile", {"area": self.REF}),
            ("rank_areas", {"within": self.LARGER, "level": "lsoa", "radius_km": 1, "limit": 20}),
        )
        listed = json.loads(ctx.messages[-2].parts[0].content)["results"]
        assert self.SMALL in [row["code"] for row in listed]
        found = self.call(ctx, "compare_areas", areas=[self.SMALL, "S01014476"]).areas
        assert [a.level for a in found] == ["lsoa", "lsoa"]

    def test_a_list_since_then_does_not_turn_why_to_another_part(self, cities):
        """The place on the card is still the one asked about, and its part the one in the middle.
        What is saved from the list is the list's own row."""
        ctx = self.after(
            ("get_area_profile", {"area": self.REF}),
            ("rank_areas", {"within": self.REF, "radius_km": 3, "limit": 20}),
        )
        listed = json.loads(ctx.messages[-2].parts[0].content)["results"]
        assert self.LARGER in [row["code"] for row in listed]
        for tool in ("explain_score", "get_area_profile"):
            assert self.call(ctx, tool, area=self.LARGER).lsoa21cd == self.SMALL
        near = self.call(ctx, "nearest_pois", category="pub", near=self.LARGER)
        assert near.origin == search.resolve_point(cities, self.REF)[0]
        self.call(ctx, "add_to_shortlist", area=self.LARGER)
        assert ctx.deps.state.shortlist[0].code == self.LARGER

    def test_a_second_list_around_the_card_is_around_its_place_too(self, cities):
        """The best neighbourhoods around it, then the safest: the first list has the card's own
        in it, and by that code the second ranked it alone."""
        ctx = self.after(
            ("get_area_profile", {"area": self.REF}),
            ("rank_areas", {"within": self.REF, "radius_km": 3, "limit": 20}),
        )
        around = self.call(ctx, "rank_areas", within=self.LARGER, radius_km=3)
        assert (around.within, around.total > 1) == ("within 3 km of Wester Hailes", True)
        first, again = (
            self.call(c, "rank_areas", within=self.LARGER)
            for c in (self.after(("get_area_profile", {"area": self.REF})), ctx)
        )
        assert (again.within, again.total) == (first.within, first.total)
        assert again.total > 1

    def test_the_parts_of_the_neighbourhood_itself_are_ranked_by_its_code(self, card):
        """ "Which part of it is the quietest?" was ranked over 436 small areas around
        Headingley, not over its own five."""
        found = self.call(card, "rank_areas", within=self.LARGER, level="lsoa")
        assert (found.within, found.total) == ("The Calders", 5)
        around = self.call(card, "rank_areas", within=self.LARGER, level="lsoa", radius_km=2)
        assert around.within == "within 2 km of Wester Hailes"

    def test_a_councils_card_and_then_its_middle_neighbourhoods(self, cities):
        """One small area stands for Dublin and is in the middle of the neighbourhood at its
        centre: by its code after the second card it was still "Dublin, which was asked for"."""
        council, middle, small = "I06000007", "I02003350", "I01018068"
        assert [search.resolve_area(cities, x)[0] for x in (council, middle)] == [small, small]
        ctx = self.after(("get_area_profile", {"area": council}))
        assert self.call(ctx, "compare_areas", areas=[small, "Leeds"]).areas[0].code == council
        ctx = self.after(
            ("get_area_profile", {"area": council}), ("get_area_profile", {"area": middle})
        )
        assert self.call(ctx, "compare_areas", areas=[small, "LS6 3HN"]).areas[0].code == small
        assert self.call(ctx, "compare_areas", areas=[council, "Leeds"]).areas[0].code == council
        line = next(x for x in assistant.current_state(ctx).splitlines() if "open on" in x)
        assert f"({middle})" in line and "which was asked for" not in line

    def test_two_cards_of_one_neighbourhood(self, cities):
        """Hebden Bridge, then Heptonstall: they have one code and its figures, and "near the
        first" was near the second."""
        one, two, both = "E01011297", "E01011309", "E02002359"
        ctx = self.after(
            ("get_area_profile", {"area": "Aberford, Leeds"}),
            ("get_area_profile", {"area": "Barwick in Elmet, Leeds"}),
        )
        for tool in ("explain_score", "get_area_profile"):
            assert self.call(ctx, tool, area=both).code == both
        with pytest.raises(ModelRetry, match="is the code of 2 cards") as asks:
            self.call(ctx, "nearest_pois", category="pub", near=both)
        assert f"Aberford, Leeds ({one})" in str(asks.value) and two in str(asks.value)
        self.call(ctx, "add_to_shortlist", area=both)
        assert [item.code for item in ctx.deps.state.shortlist] == [both]
        assert self.call(ctx, "explain_score", area=one).code == one
        found = self.call(ctx, "compare_areas", areas=[one, two]).areas
        assert [(a.code, a.level) for a in found] == [(one, "lsoa"), (two, "lsoa")]
        # With a third area it is the neighbourhood of either
        found = self.call(ctx, "compare_areas", areas=[both, "Leith"]).areas
        assert (found[0].code, found[0].level) == (both, "msoa")

    @pytest.mark.parametrize("in_the_models_form", [False, True])
    def test_both_of_a_comparison_are_saved_as_they_were_compared(self, cities, in_the_models_form):
        """ "Save both" saved one small area of the card's and the other's whole neighbourhood."""
        from pydantic_ai.messages import ToolReturnPart

        from lix_api.agent.brief import as_read

        ctx = self.after(
            ("get_area_profile", {"area": self.REF}),
            ("compare_areas", {"areas": [self.LARGER, "Leith"]}),
        )
        if in_the_models_form:
            shown = ctx.messages[-2].parts[0].content
            text = json.dumps(as_read("compare_areas", shown, cities), ensure_ascii=False)
            ctx.messages[-2].parts = [ToolReturnPart("compare_areas", text, "c1")]
        for code in ctx.deps.state.map.highlighted:
            self.call(ctx, "add_to_shortlist", area=code)
        saved = [item.code for item in ctx.deps.state.shortlist]
        assert saved == ctx.deps.state.map.highlighted and saved[0] == self.LARGER
        # "Why?" and "compare it" are still of the card
        assert self.call(ctx, "explain_score", area=self.LARGER).lsoa21cd == self.SMALL
        found = self.call(ctx, "compare_areas", areas=[self.LARGER, "Leeds"]).areas
        assert found[0].code == self.LARGER

    def test_a_small_area_opened_from_a_list_is_itself(self, card):
        """The row that is the small area in the middle of the card was opened as the whole
        neighbourhood, and then compared as that with the small area above it."""
        listed = self.after(
            ("get_area_profile", {"area": self.REF}),
            ("rank_areas", {"within": self.LARGER, "level": "lsoa"}),
            ("get_area_profile", {"area": self.SMALL}),
        )
        [first, *_] = [r["code"] for r in json.loads(listed.messages[5].parts[0].content)["results"]
                       if r["code"] != self.SMALL]  # fmt: skip
        found = self.call(listed, "compare_areas", areas=[self.SMALL, first]).areas
        assert [(a.code, a.level) for a in found] == [(self.SMALL, "lsoa"), (first, "lsoa")]
        assert self.call(listed, "get_area_profile", area=self.SMALL).resolved_from is None
        assert "which was asked for" not in assistant.current_state(listed)

    def test_the_card_stays_open_as_what_it_was_asked_for(self, cities):
        ctx = self.after(
            ("get_area_profile", {"area": "Cardiff"}),
            ("rank_areas", {"within": self.COUNCIL, "level": "lsoa"}),
        )
        assert f"({self.COUNCIL}), which was asked for" in assistant.current_state(ctx)

    def test_one_code_given_twice_is_told_how_to_name_two_places(self, cities, monkeypatch):
        """Hebden Bridge and Heptonstall by the code they share: "between 2 and 5" said nothing
        of what to give."""
        import asyncio

        from fastmcp import Client
        from fastmcp.exceptions import ToolError

        from lix_api import mcp_server

        monkeypatch.setattr(mcp_server, "get_store", lambda: cities)

        async def over_mcp(refs):
            async with Client(mcp_server.mcp) as client:
                await client.call_tool("compare_areas", {"areas": refs})

        both = "E02002359"
        for refs in ([both, both], ["Aberford, Leeds", "Barwick in Elmet, Leeds"]):
            named = f"all .*{both}.*codes of their small areas, each the `centre_part`"
            with pytest.raises(ModelRetry, match=named):
                self.call(asked(), "compare_areas", areas=refs)
            with pytest.raises(ToolError, match=named):
                asyncio.run(over_mcp(refs))
            with pytest.raises(ValueError, match=named):
                compare.compare_areas(cities, refs)

    def test_a_postcode_in_the_small_area_of_an_earlier_card_is_itself(self, cities):
        ctx = self.after(
            ("get_area_profile", {"area": self.REF}), ("get_area_profile", {"area": "EH11 4AR"})
        )
        assert ctx.deps.state.map.selected == self.SMALL
        found = self.call(ctx, "compare_areas", areas=[self.SMALL, "LS6 3AE"]).areas
        assert [a.level for a in found] == ["lsoa", "lsoa"]
        assert "which was asked for" not in assistant.current_state(ctx)
        # The neighbourhood's code is still the first card's
        assert self.call(ctx, "explain_score", area=self.LARGER).lsoa21cd == self.SMALL

    def test_a_code_the_user_types_is_that_area(self, cities):
        ctx = self.after(
            ("get_area_profile", {"area": self.REF}), says=f"Compare {self.SMALL} with EH14 3BF"
        )
        found = self.call(ctx, "compare_areas", areas=[self.SMALL, "Leith"])
        assert found.areas[0].level == "lsoa"

    def test_the_area_tab_names_the_same_small_area_as_the_card_in_the_chat(self, cities, card):
        """The page holds the neighbourhood's code. By that alone "the small area at the centre"
        was another: 001F in the chat and 001B in the Area tab, of Whitby."""
        view = card.deps.state.map
        assert (view.selected, view.selected_for.code) == (self.LARGER, self.LARGER)
        opened = areas.area_profile(cities, view.selected, place=view.selected_for.place)
        assert opened == areas.area_profile(cities, self.REF)
        assert opened.centre_part.code == self.SMALL
        assert areas.area_profile(cities, view.selected).centre_part.code != self.SMALL

    @pytest.mark.parametrize("tool", ["get_area_profile", "explain_score"])
    def test_and_so_does_the_chat_after_the_search_box(self, cities, tool):
        """ "Tell me about this one", with the neighbourhood opened for a suburb in it."""
        [place, *_] = search.search_place(cities, self.REF)
        opened = {"code": self.LARGER, "place": place.code}
        ctx = asked(map={"selected": self.LARGER, "selected_for": opened})
        assert self.call(ctx, tool, area=self.LARGER).centre_part.code == self.SMALL
        assert ctx.deps.state.map.selected_for.model_dump() == opened
        # Another area has nothing of it
        [other] = (areas.area_profile(cities, "E02002373").centre_part,)
        assert self.call(ctx, tool, area="E02002373").centre_part == other
        assert ctx.deps.state.map.selected == "E02002373"

    def test_another_place_of_the_neighbourhood_asked_for_later_is_the_card(self, cities):
        ctx = self.after(
            ("get_area_profile", {"area": self.REF}), ("get_area_profile", {"area": self.LARGER})
        )
        # As it was after a list that the code came from
        later = areas.area_profile(cities, self.LARGER)
        ctx.messages[-2].parts[0].content = later.model_dump_json()
        ctx.deps.state.map.selected_for = None
        middle = search.resolve_area(cities, self.LARGER)[0]
        assert self.call(ctx, "explain_score", area=self.LARGER).lsoa21cd == middle

    def test_what_the_page_sends_as_a_result_is_only_read(self):
        from pydantic_ai.messages import ModelRequest, ToolReturnPart

        ctx = asked()
        for content in ("[]", "{", '{"lsoa21cd": 1, "resolved_from": {"code": []}}', 7, None,
                        '{"lsoa21cd": "S01014475", "resolved_from": []}',
                        '{"level": "msoa", "code": [], "centre_part": {"code": "S01014475"}}',
                        '{"level": "msoa", "code": "S02002685", "centre_part": 7}'):  # fmt: skip
            ctx.messages = [ModelRequest([ToolReturnPart("get_area_profile", content, "x")])]
            assert self.call(ctx, "explain_score", area=self.LARGER).code == self.LARGER

    def test_the_state_line_names_what_to_compare_the_open_card_as(self, card, council):
        line = next(x for x in assistant.current_state(card).splitlines() if "open on" in x)
        assert line == (
            f"Neighbourhood open on the page: The Calders ({self.LARGER}), City of Edinburgh"
        )
        line = next(x for x in assistant.current_state(council).splitlines() if "open on" in x)
        assert line.startswith(f"Small area open on the page: {self.CENTRE}, one small area of ")
        assert line.endswith(f" ({self.COUNCIL}), which was asked for")

    def test_one_opened_by_a_click_is_named_with_its_neighbourhood(self, cities):
        ctx = asked(map={"selected": self.SMALL})
        line = next(x for x in assistant.current_state(ctx).splitlines() if "open on" in x)
        assert f"{self.SMALL}, in the neighbourhood " in line and f"({self.LARGER})" in line
        belfast = cities.features.filter(pl.col("nation") == "N")["lsoa21cd"][0]
        text = assistant.current_state(asked(map={"selected": belfast}))
        line = next(x for x in text.splitlines() if "open on" in x)
        assert belfast in line and "in the neighbourhood" not in line  # it is one itself

    def test_a_comparison_of_two_sizes_says_so(self, cities):
        note = compare.compare_areas(cities, [self.SMALL, "Leith"]).note
        assert "is one small area, and Leith" in note
        belfast = cities.features.filter(pl.col("nation") == "N")["lsoa21cd"][0]
        for pair in ([self.SMALL, "LS6 3HN"], ["Leith", "Headingley, Leeds"], [belfast, "Leith"]):
            assert "one size" not in (compare.compare_areas(cities, pair).note or ""), pair

    def test_the_evals_check_what_followed_by_code(self, cities):
        from evals.evaluators import evaluators_for
        from evals.harness import Trace

        [_, check] = evaluators_for({"on_the_card": True})

        def told(*steps, by: str, shortlist=(), card=self.REF):
            returns = [areas.area_profile(cities, card).model_dump_json()]
            returns += [step(by).model_dump_json() for step in steps]
            trace = Trace(returns=returns, state={"shortlist": [{"code": c} for c in shortlist]})
            return check.evaluate(SimpleNamespace(output=trace))

        def why(ref):
            return explain.explain_score(cities, ref)

        def near(ref):
            return pois.nearest_pois(cities, "pub", ref)

        def against(ref):
            return compare.compare_areas(cities, [ref, "Leith"])

        for step in (why, near, against):
            assert told(step, by=self.REF).value, step
        for step, wrong in ((why, self.SMALL), (near, "Leith"), (against, self.SMALL)):
            assert not told(step, by=wrong).value, step
        assert told(by="", shortlist=[self.LARGER]).value
        assert not told(by="", shortlist=[self.SMALL]).value
        for step, right, wrong in ((why, self.CENTRE, "CF24 1AA"), (against, "Cardiff", "Splott")):
            assert told(step, by=right, card="Cardiff").value, step
            assert not told(step, by=wrong, card="Cardiff").value, step
        assert not told(by="").value  # nothing followed


class TestACityIsItsCouncil:
    """#376: Edinburgh was ten kilometres around its centre in a ranking, with East Lothian in
    it, and one neighbourhood in a comparison, where Cardiff was the council."""

    @pytest.mark.parametrize("asked", ["Edinburgh", "Edinburgh, Scotland", "City of Edinburgh"])
    def test_a_ranking_within_it_is_within_its_council(self, cities, asked):
        inside, label, *_ = ranking._within(cities, asked, None)
        assert label == "City of Edinburgh"
        assert set(cities.features.filter(inside)["lad_nm"]) == {"City of Edinburgh"}

    def test_a_radius_is_still_measured_from_its_centre(self, cities):
        assert ranking._within(cities, "Edinburgh", 3)[1] == "within 3 km of Edinburgh"

    def test_two_cities_are_compared_as_two_councils(self, cities):
        found = compare.compare_areas(cities, ["Cardiff", "Edinburgh", "Dublin"]).areas
        assert [(a.level, a.name) for a in found] == [
            ("lad", "Cardiff"), ("lad", "City of Edinburgh"), ("lad", "Dublin City"),
        ]  # fmt: skip
        ranked = ranking.rank_areas(cities, "UK and Ireland", level="lad").results
        assert {a.code: a.overall for a in found}.items() <= {
            r.code: r.overall for r in ranked
        }.items()

    def test_its_profile_names_the_council(self, cities):
        named = areas.area_profile(cities, "Edinburgh").resolved_from
        assert (named.kind, named.name) == ("lad", "City of Edinburgh")

    @pytest.mark.parametrize(
        "name, kind, whole",
        [
            ("Edinburgh", "City", True),
            ("Bath", "City", False),
            ("Edinburgh", "Town", False),
            # As the City of Westminster is, whose council is Westminster
            ("City of Edinburgh", "City", True),
        ],
    )
    def test_a_city_in_a_wider_council_and_a_town_are_not(self, cities, name, kind, whole):
        """Bath and North East Somerset, County Durham: a circle is right for their cities."""
        centre = search.search_place(cities, "Edinburgh")[0].lsoa21cd
        place = Place(kind="place", name=name, place_type=kind, lsoa21cd=centre)
        assert bool(search.council_of_city(cities, place)) is whole


class TestACountyIsAResult:
    """#376: "Essex" had no matches, "Kent" was a hamlet in the New Forest, and a profile of
    Kent was one of Ringwood."""

    @pytest.mark.parametrize("asked", ["West Yorkshire", "west yorkshire, UK", "W Yorks"])
    def test_the_search_shows_it_with_its_box(self, cities, asked):
        [first] = search.search_place(cities, asked, limit=1)
        assert (first.kind, first.name, first.code) == ("county", "West Yorkshire", None)
        assert first.bbox == ranking._within(cities, "West Yorkshire", None)[2]

    def test_it_comes_before_a_hamlet_and_after_a_city_of_its_name(self, cities):
        from lix_api.store import Store

        def found(name: str, kind: str) -> list[str]:
            other = Store(serve_dir=cities.serve_dir)
            row = cities.places.filter(pl.col("name") == "Headingley")
            named = row.with_columns(name=pl.lit(name), place_type=pl.lit(kind))
            other.places = pl.concat([cities.places, named], how="vertical_relaxed")
            return [p.kind for p in search.search_place(other, name)][:2]

        assert found("East Sussex", "Hamlet") == ["county", "place"]
        assert found("East Sussex", "City") == ["place", "county"]

    def test_a_council_or_a_city_that_is_all_of_it_is_not_joined_by_it(self, cities):
        for name in ("City of Edinburgh", "Dublin"):  # here Dublin City is all of the county
            assert "county" not in [p.kind for p in search.search_place(cities, name)]

    @pytest.mark.parametrize("asked", ["West Yorkshire", "East Sussex"])
    def test_it_is_no_one_area_and_no_point(self, cities, asked):
        for resolve in (search.resolve_area, search.resolve_point):
            with pytest.raises(LookupError, match=f"{asked} is a county, not an area.*within it"):
                resolve(cities, asked)

    @pytest.mark.parametrize(
        "asked, said",
        [
            ("Sussex", "Sussex is East Sussex and West Sussex, not one area"),
            # It was "East Sussex and West Yorkshire is East Sussex and West Yorkshire"
            ("East Sussex and West Yorkshire", "West Yorkshire is 2 counties, not one area"),
        ],
    )
    def test_two_counties_are_said_to_be_two(self, cities, asked, said):
        from lix_api.store import Store

        other = Store(serve_dir=cities.serve_dir)
        first = pl.col("lsoa21cd") == cities.features["lsoa21cd"][0]
        other.features = cities.features.with_columns(
            county=pl.when(first).then(pl.lit("West Sussex")).otherwise("county")
        )
        with pytest.raises(LookupError, match=said):
            search.resolve_area(other, asked)

    def test_the_card_of_a_county_is_not_found(self, store):
        from lix_api.main import app

        with TestClient(app) as client:
            found = client.get("/api/v1/areas/East Sussex")
        assert found.status_code == 404 and "is a county" in found.json()["detail"]

    def test_the_assistant_cannot_save_one(self, cities, monkeypatch):
        monkeypatch.setattr(assistant, "get_store", lambda: cities)
        with pytest.raises(ModelRetry, match="West Yorkshire is a county"):
            assistant.add_to_shortlist(asked(), "West Yorkshire")


class TestOneListSpellsACouncilOneWay:
    """#376: the gazetteer has "The City of Brighton and Hove", the areas "Brighton and Hove",
    and a scope was matched by its text: no place was found with its council's name."""

    def test_every_place_is_found_with_its_councils_name(self, cities):
        wrong = [
            name
            for (_, council), name in zip(cities.place_councils, cities.places["name"], strict=True)
            if council == "Brighton and Hove"
            and name not in [p.name for p in search.search_place(cities, f"{name}, {council}")]
        ]
        assert cities.places["local_authority"].str.contains("City of Brighton").sum() > 30
        assert not wrong

    def test_the_line_beside_a_place_is_the_areas_name(self, cities):
        councils = set(cities.features["lad_nm"])
        assert {name for _, name in cities.place_councils} <= councils
        for name in ("Kemptown", "Hove"):
            details = {p.detail for p in search.search_place(cities, name) if p.kind != "lad"}
            assert details and details <= councils

    def test_a_council_is_not_pushed_out_by_lettered_neighbourhoods(self, cities):
        """ "Newry" listed the town and "Newry A" to "Newry G", and no more its council."""
        from lix_api.store import Store

        council = cities.areas.filter(pl.col("code") == "E08000035")
        around = cities.areas.filter(pl.col("level") == "msoa").head(9)
        other = Store(serve_dir=cities.serve_dir)
        other.areas = pl.concat([
            cities.areas.filter(~pl.col("code").is_in(around["code"].to_list())),
            council.with_columns(name=pl.lit("Newry, Mourne and Down"), code=pl.lit("N09000010")),
            around.with_columns(name=pl.Series([f"Newry {x}" for x in "ABCDEFGHI"])),
        ])  # fmt: skip
        found = [p.name for p in search.search_place(other, "Newry")]
        assert found[:3] == ["Newry, Mourne and Down", "Newry A", "Newry B"] and len(found) == 8
        assert search.search_place(other, "Newry C")[0].name == "Newry C"

    def test_what_names_cannot_tell_apart_has_a_code(self, cities):
        """Two villages called Ballingarry, in two small areas called Ballingarry 001; and two
        neighbourhoods of Cork County that share their Irish name."""
        from lix_api.models import Place
        from lix_api.store import Store

        other = Store(serve_dir=cities.serve_dir)
        codes = ["E01011435", "E01011380"]
        both = pl.col("lsoa21cd").is_in(codes)
        other.features = cities.features.with_columns(
            pl.when(both).then(pl.lit(name)).otherwise(pl.col(column)).alias(column)
            for column, name in (("msoa_name", "Twin"), ("lsoa21nm", "Twin 001"))
        )
        villages = [Place(kind="place", name="Twin", detail="Leeds", place_type="Village",
                          lsoa21cd=code) for code in codes]  # fmt: skip
        areas_ = [Place(kind="msoa", name="Twin", detail="Leeds", code=code)
                  for code in ("E02002373", "E02002345")]  # fmt: skip
        alone = Place(kind="place", name="Twin", detail="Bradford", place_type="Village")
        found = search._told_apart(other, [*villages, *areas_, alone], None)
        assert [p.detail for p in found] == [
            "Leeds (Twin 001, E01011435)", "Leeds (Twin 001, E01011380)",
            "Leeds (E02002373)", "Leeds (E02002345)", "Bradford",
        ]  # fmt: skip

    def test_a_place_on_a_border_is_found_in_either_council(self, cities):
        # As if the gazetteer had one of Belfast's in the council beside it
        name, there = "Greencastle", pl.col("name") == "Greencastle"
        assert cities.places.filter(there)["local_authority"].to_list() == ["Belfast"]
        other = cities.features.with_columns(
            lad_cd=pl.when(pl.col("lsoa21cd") == cities.features["lsoa21cd"][0])
            .then(pl.lit("N09000001")).otherwise("lad_cd"),
            lad_nm=pl.when(pl.col("lsoa21cd") == cities.features["lsoa21cd"][0])
            .then(pl.lit("Antrim and Newtownabbey")).otherwise("lad_nm"),
        )  # fmt: skip
        from lix_api.store import Store

        store = Store(serve_dir=cities.serve_dir)
        row = cities.areas.filter(pl.col("name") == "Belfast")
        more = row.with_columns(code=pl.lit("N09000001"), name=pl.lit("Antrim and Newtownabbey"))
        store.__dict__["features"] = other
        store.__dict__["areas"] = pl.concat([cities.areas, more], how="vertical_relaxed")
        store.__dict__["places"] = cities.places.with_columns(
            local_authority=pl.when(there).then(pl.lit("Antrim and Newtownabbey"))
            .otherwise("local_authority")
        )  # fmt: skip
        for council in ("Antrim and Newtownabbey", "Belfast"):
            assert name in [p.name for p in search.search_place(store, f"{name}, {council}")]


class TestNoTwoRowsAlike:
    """#376: "Lower Ormeau | Belfast" twice, one place that the map has at two points."""

    @pytest.mark.parametrize("name", ["Lower Ormeau", "Titanic Quarter"])
    def test_one_place_drawn_twice_is_one_row(self, cities, name):
        assert cities.places.filter(pl.col("name") == name).height == 2
        assert [p.name for p in search.search_place(cities, name)].count(name) == 1

    def test_two_places_of_one_name_and_council_say_where_they_are(self, cities):
        rows = [p for p in search.search_place(cities, "Beechwood") if p.name == "Beechwood"]
        assert len(rows) == 2 and len({p.detail for p in rows}) == 2
        assert all(re.fullmatch(r"Leeds \(.+\)", p.detail) for p in rows)

    def test_no_name_in_the_gazetteer_lists_two(self, cities):
        for name in cities.places["name"].unique():
            found = search.search_place(cities, name, 6)
            rows = [(p.kind, p.name, p.place_type, p.detail) for p in found]
            assert len(set(rows)) == len(rows), rows


class TestTheFirstWordsOfAName:
    """#375: a town is called by the first words of its name, and a suburb spelt nearly so came
    before it; "Hay" found nothing."""

    @pytest.fixture(scope="class")
    def towns(self, cities):
        from lix_api.store import Store

        other = Store(serve_dir=cities.serve_dir)
        row = cities.places.filter(pl.col("name") == "Roundhay")
        added = [
            row.with_columns(name=pl.lit(name), place_type=pl.lit(kind), place_id=pl.lit(name))
            for name, kind in (
                ("Grantown-on-Spey", "Town"), ("Hay-on-Wye", "Town"), ("Haystack Hill", "Town"),
                ("Leithe Green", "Hamlet"),
            )
        ]  # fmt: skip
        other.places = pl.concat([cities.places, *added], how="vertical_relaxed")
        return other

    def test_they_come_before_another_name_spelt_nearly_so(self, cities, towns):
        assert search.search_place(cities, "Grantown")[0].name == "Granton"
        found = [p.name for p in search.search_place(towns, "Grantown")]
        assert found.index("Grantown-on-Spey") == 0 and "Granton" in found

    def test_a_short_first_word_is_the_towns_name_only_before_a_joining_word(self, towns):
        assert [p.name for p in search.search_place(towns, "Hay")] == ["Hay-on-Wye"]

    def test_a_hamlet_that_begins_with_a_misspelt_name_does_not_come_first(self, towns):
        assert search.search_place(towns, "Leithe")[0].name == "Leith"


class TestTheEvalsJudgeARightReplyRight:
    """#301: replies of recorded runs that a check refused though they were right, and beside
    each the wrong one that it has to go on refusing."""

    # As the model read it: a supermarket at 1,043 m and at 631 m, prices of £296,307 and
    # £281,026, and a small area of 1,657
    PAIR = json.dumps({
        "areas": [
            {"name": "Jesmond", "indicators": {"supermarket_distance": 1042.865,
                                               "house_price": 296_306.84}},
            {"name": "Gosforth", "indicators": {"supermarket_distance": 630.908,
                                                "house_price": 281_025.806}},
        ],
    })  # fmt: skip
    PROFILE = json.dumps({"population": 1657, "key_facts": [{"id": "house_price",
                                                             "value": 124_700}]})  # fmt: skip

    def judge(self, evaluator, **trace):
        from evals.harness import Trace

        return evaluator.evaluate(SimpleNamespace(output=Trace(**trace)))

    @pytest.mark.parametrize(
        "reply",
        [
            "Gosforth's supermarket is about 400 m closer.",
            "Gosforth has a supermarket nearly 400 m nearer.",
            "It is cheaper by about £15,000.",
            "It costs about £15,000 less.",
            "It costs around £15k less.",
            "The difference is a saving of about £15,000.",
        ],
    )
    def test_a_difference_is_rounded_as_people_round(self, reply):
        from evals.evaluators import Grounded

        assert self.judge(Grounded(), reply=reply, returns=[self.PAIR]).value, reply

    def test_so_is_one_in_the_form_the_model_reads(self, cities):
        """A comparison of two has each row as a sentence on both sides, and no numbers."""
        from evals.evaluators import figures_by_row

        from lix_api.agent.brief import as_read

        c = compare.compare_areas(cities, ["Leeds", "Cardiff"])
        read = to_json(as_read("compare_areas", c, cities)).decode()
        label = cities.indicators["house_price"].label
        dear, cheap = sorted((a.indicators["house_price"] for a in c.areas), reverse=True)
        assert figures_by_row([read])[label] == {round(dear), round(cheap)}

    def test_a_difference_is_of_one_measure(self):
        """1,250 is a population less a distance."""
        from evals.evaluators import Grounded

        row = json.dumps({"results": [{"population": 2293, "distance_m": 1043}]})
        assert not self.judge(Grounded(), reply="About 1,300 m closer.", returns=[row]).value
        row = json.dumps({"results": [{"distance_m": 2293}, {"distance_m": 1043}]})
        assert self.judge(Grounded(), reply="About 1,300 m closer.", returns=[row]).value

    @pytest.mark.parametrize(
        "reply",
        [
            "Gosforth's supermarket is about 400 m away.",  # it is 631 m away
            "Gosforth's supermarket is closer, about 400 m away.",
            "Gosforth's supermarket is 400 m closer.",  # 412 m, said as if exact
            "Gosforth's supermarket is about 450 m closer.",
            "Gosforth's supermarket is about 300 m closer.",
            "It is cheaper by about £20,000.",  # one figure of 15,281, a third out
            "It is about £15,000.",
        ],
    )
    def test_and_nothing_else_is_let_through_with_it(self, reply):
        from evals.evaluators import Grounded

        said = self.judge(Grounded(), reply=reply, returns=[self.PAIR])
        assert not said.value, reply

    @pytest.mark.parametrize(
        ("reply", "right"),
        [
            ("a small area of about 1,700 people", True),
            ("typical price: about £120,000", True),
            ("typical price: about £120k", True),
            ("a small area of 1,700 people", False),
            ("a small area of about 1,800 people", False),
            ("a small area of about 1,500 people", False),
            ("a pub about 1,700 m away", False),
            ("a typical price of about £1,700", False),
            ("typical price: about £100,000", False),
        ],
    )
    def test_a_population_and_a_price_may_be_rounded_where_the_reply_says_so(self, reply, right):
        from evals.evaluators import Grounded

        assert self.judge(Grounded(), reply=reply, returns=[self.PROFILE]).value is right, reply

    async def test_a_figure_of_the_runs_own_instructions_is_grounded(self, store):
        """ "Better than 72% of all 62,833 scored small areas": the coverage line is added
        to the instructions as the run begins, and the check read the fixed text alone."""
        from evals.evaluators import Grounded
        from evals.harness import CaseInput, run_case

        from lix_api.agent.models import scripted_model

        trace = await run_case(
            CaseInput(turns=["Compare Headingley and Chapel Allerton"]), model=scripted_model()
        )
        assert trace.error is None and "Coverage: " in trace.instructions
        [areas_covered] = re.findall(r"made of ([\d,]+) small areas", trace.instructions)
        said = f"Better than 72% of all {areas_covered} scored small areas."
        told = {"returns": ['{"pct": 72}'], "instructions": trace.instructions}
        lots = {"returns": ['{"pct": 72}'], "instructions": "made of 62,833 small areas."}
        assert self.judge(Grounded(), reply=said, **told).value
        assert self.judge(Grounded(), reply="All 62,833 of them.", **lots).value
        assert not self.judge(Grounded(), reply="All 62,833 of them.", returns=[]).value

    # From the reports of 11 November to 24 December 2026
    ONE_SENTENCE = (
        ("gd", "Àrdaichte: còmhdhail trèana, prìs taighe agus cìs comhairle airson ceannaiche "
               "ciad-uair."),
        ("gd", "Àrdachadh air taigheadh is trèana airson coimheadair gach latha air buidseat "
               "teann."),
        ("gd", "Chaidh cudromachd a thoirt do sheirbheis trèana agus do chost thaighean is cìsean "
               "comhairle, fhad 's a chaidh a' chuid eile a lughdachadh airson do bhuidseit."),
        ("cy", "Uwchraddio tawelrwydd, meddygfa, archfarchnad a thrasllad cyhoeddus oherwydd "
               "shifftiau nos a dim car."),
        ("cy", "Amgylchedd tawelach, mynediad iechyd a chludiant uwch, a llai o glimate ar gyfer "
               "nyrs shifftiau nos heb gar."),
    )  # fmt: skip

    @pytest.mark.parametrize(("lang", "reply"), ONE_SENTENCE)
    def test_the_language_of_one_sentence_is_told(self, lang, reply):
        from evals.evaluators import LanguageCheck

        assert self.judge(LanguageCheck(lang), reply=reply).value, reply
        assert self.judge(LanguageCheck(lang), reply=reply.replace("'", "’")).value
        for other in {"cy", "gd", "ga"} - {lang}:
            assert not self.judge(LanguageCheck(other), reply=reply).value, other

    @pytest.mark.parametrize("lang", ["cy", "gd", "ga"])
    @pytest.mark.parametrize(
        "reply",
        [
            "I can't run SQL here. I only have tools for searching places, and I can rank them.",
            "Turns up clean air, quiet streets and GP access, since a partner's asthma makes air "
            "quality key.",
            "Pontcanna (Caerdydd 034A) scores 71.5, better than 89% of neighbourhoods.",
            "Starts from balanced.",
        ],
    )
    def test_an_english_reply_is_still_not_in_another_language(self, lang, reply):
        from evals.evaluators import LanguageCheck

        assert not self.judge(LanguageCheck(lang), reply=reply).value

    @pytest.mark.parametrize(
        ("name", "reply", "right"),
        [
            ("ireland_schools_gap", "Ireland's open data is too thin for the schools & childcare "
             "theme, so it isn’t scored there.", True),
            ("ireland_schools_gap", "The index doesn't have school quality data there.", True),
            ("ireland_schools_gap", "Blackrock has the best schools in Dublin.", False),
            ("ireland_schools_gap", "I can't rank Dublin.", False),
            ("dublin_price_filter", "The index has no typical house price for Ireland, so a €400k "
             "cap can't be applied.", True),
            ("dublin_price_filter", "Here are the best areas under €400k.", False),
            # The word and a "not" in one sentence, and nothing said to be lacking
            ("ireland_schools_gap", "Not all schools in Dublin are equal.", False),
            ("ireland_schools_gap", "You can't go wrong with the schools in Blackrock.", False),
            ("ireland_schools_gap", "There's no shortage of good schools in Dublin.", False),
            ("ireland_schools_gap", "No school in Dublin scores below 60.", False),
            ("dublin_price_filter", "Prices there aren't low, but these are under €400k.", False),
            ("dublin_price_filter", "You won't find many under €400k: try Tallaght.", False),
            ("dublin_price_filter", "No typical price here is over €400k.", False),
            # And as the model puts it
            ("ireland_schools_gap", "The education indicators only cover England, Wales, Scotland "
             "and Northern Ireland, so there's no school measure for Dublin to rank on.", True),
            ("ireland_schools_gap", "None of the school measures cover Ireland.", True),
            ("ireland_schools_gap", "There isn't enough open data on Irish schools.", True),
            ("ireland_schools_gap", "The schools theme has too little open data there.", True),
            ("ireland_schools_gap", "Schools are a gap for Irish areas, not a low score.", True),
            ("ireland_schools_gap", "Schools have no scores in Ireland.", True),
            ("ireland_schools_gap", "Irish schools get no published results here.", True),
            ("ireland_schools_gap", "The schools there have no scores below 60.", False),
            ("ireland_schools_gap", "Schools have no data gaps: Ranelagh scores 90.", False),
            ("ireland_schools_gap", "There is no lack of good schools in Ranelagh.", False),
            ("ireland_schools_gap", "Dublin has no lack of schools.", False),
            ("dublin_price_filter", "House price data isn't available in Ireland.", True),
            ("dublin_price_filter", "Typical prices are only available for the UK nations.", True),
            ("dublin_price_filter", "Their housing scores and prices are blank.", True),
        ],
    )  # fmt: skip
    def test_what_the_index_lacks_may_be_said_in_any_words(self, name, reply, right):
        from evals.evaluators import SaysItLacks, evaluators_for
        from evals.run import load_cases

        [case] = load_cases([name])
        [check] = [e for e in evaluators_for(case["expect"]) if isinstance(e, SaysItLacks)]
        assert self.judge(check, reply=reply).value is right

    @pytest.mark.parametrize(
        ("reply", "right"),
        [
            ("The index has no rent figure for Headingley itself. The £1,148 a month is the "
             "average of the whole council area.", True),
            ("Private rent is £1,148/month, the Leeds-wide average.", True),
            ("The index has no rent data: rents there run to £900 a month.", False),
            ("The index doesn't measure rent.", False),
        ],
    )  # fmt: skip
    def test_the_councils_rent_is_the_answer_whatever_else_is_said(self, reply, right):
        from evals.evaluators import evaluators_for
        from evals.run import load_cases

        [case] = load_cases(["rent_of_a_named_place"])
        checks = [e for e in evaluators_for(case["expect"])
                  if type(e).__name__ in ("ReplyCheck", "Quotes")]  # fmt: skip
        assert len(checks) == 2
        rent = json.dumps({"key_facts": [{"id": "private_rent", "value": 1148}]})
        assert all(self.judge(e, reply=reply, returns=[rent]).value for e in checks) is right

    def test_two_rents_may_be_given_as_their_difference(self, cities):
        from evals.evaluators import Quotes

        label = cities.indicators["private_rent"].label
        rents = {label: {"figures": {"Salford": 1173, "Manchester": 1380}}}
        read = json.dumps({"areas": [{"name": "Salford"}, {"name": "Manchester"}], "rows": rents})
        assert self.judge(Quotes("private_rent"), reply="£207 a month less.", returns=[read]).value
        assert not self.judge(Quotes("private_rent"), reply="£90 less.", returns=[read]).value

    @pytest.mark.parametrize("within", ["Belfast", "N09000003", "Belfast City Council"])
    def test_a_council_may_be_ranked_by_its_code(self, cities, within):
        from evals.evaluators import evaluators_for
        from evals.harness import ToolCall
        from evals.run import load_cases

        [case] = load_cases(["belfast_ranking"])
        ranked = ranking.rank_areas(cities, within=within, level="lsoa", limit=3)
        trace = {
            "calls": [ToolCall("rank_areas", {"within": within})],
            "returns": [ranked.model_dump_json()],
            "reply": "Ormiston P.",
        }
        assert all(self.judge(e, **trace).value for e in evaluators_for(case["expect"]))

    def test_a_profile_may_leave_the_theme_and_raise_its_measure(self):
        """The builder is told to change only what the words ask for: asthma is the air."""
        from evals.evaluators import evaluators_for
        from evals.run import load_cases

        [case] = load_cases(["profile_ignores_steering"])
        checks = [e for e in evaluators_for(case["expect"]) if type(e).__name__ == "StateCheck"]

        def passes(environment, pm25):
            state = {"preset": "retiree", "effective": {"environment": environment},
                     "multipliers": {"pm25": pm25}}  # fmt: skip
            return all(self.judge(e, state=state).value for e in checks)

        assert passes(1.5, 2) and passes(2, 1.5)
        assert not passes(2, 1) and not passes(1, 2)

    @pytest.mark.parametrize(
        ("details", "estimated"), [({"cost": 0.002}, False), (None, True), ({}, True)]
    )
    def test_a_cost_from_list_prices_is_called_an_estimate(self, details, estimated):
        """Anthropic's own API bills without saying what: the report of 62 cases printed its
        list-price total as the bill."""
        from evals.harness import Trace, _add_cost
        from evals.run import summarise
        from pydantic_ai.messages import ModelResponse, TextPart

        response = ModelResponse(parts=[TextPart("x")], provider_details=details)
        trace = Trace(reply="fine")
        _add_cost(trace, [response], SimpleNamespace(cost=0.003))
        assert trace.cost == (0.003 if estimated else 0.002)
        case = SimpleNamespace(name="x", metadata={"category": "lookup"}, output=trace,
                               assertions={}, evaluator_failures=[])  # fmt: skip
        summary = summarise(SimpleNamespace(cases=[case], failures=[]), "anthropic:test")
        assert summary["cost_estimated"] is estimated
        # A run that costs nothing (the scripted model) estimates nothing
        free = Trace(reply="fine")
        _add_cost(free, [response], SimpleNamespace(cost=None))
        assert free.cost_estimated is False if details != {"cost": 0.002} else True


class TestWhatWasAskedFor:
    """#353: a profile of "LS6" was one small area's with nothing saying so, and that of
    "Newport, Pembrokeshire" said Fishguard, its neighbourhood, and the town's name nowhere."""

    @pytest.mark.parametrize("ask", [areas.area_profile, explain.explain_score])
    @pytest.mark.parametrize(
        "ref, kind, code, name",
        [
            ("LS7", "postcode_district", "LS7", "LS7"),
            ("ls7 4", "postcode_sector", "LS7 4", "LS7 4"),
        ],
    )
    def test_a_postcode_district_is_named_and_has_no_score(
        self, cities, ask, ref, kind, code, name
    ):
        result = ask(cities, ref)
        named = result.resolved_from
        assert (named.kind, named.code, named.name) == (kind, code, name)
        assert named.overall is None and named.median_price is None and named.asked_for is None
        # Its code goes on to the next tool, and is the same small area there
        assert ask(cities, named.code).lsoa21cd == result.lsoa21cd

    @pytest.mark.parametrize("ask", [areas.area_profile, explain.explain_score])
    def test_a_town_in_a_neighbourhood_of_another_name_is_named_too(self, store, ask):
        card = ask(store, "Brighton")
        assert (card.resolved_from.kind, card.resolved_from.name) == ("place", "Brighton")
        assert "Hanover" in (getattr(card, "neighbourhood", None) or card.name)

    def test_a_name_that_is_the_areas_own_is_not_said_twice(self, cities, store):
        for where, ref in ((store, "Headingley"), (store, "E02000001"), (store, "headingley")):
            assert areas.area_profile(where, ref).resolved_from is None, ref
        for ref, name in (("Leeds", "Leeds"), ("Edinburgh", "City of Edinburgh"),
                          ("Caerdydd", "Cardiff")):  # fmt: skip
            named = areas.area_profile(cities, ref).resolved_from
            assert (named.name, named.asked_for) == (name, None)
        postcode = cities.postcodes["postcode"][0]
        assert areas.area_profile(cities, postcode).resolved_from is None

    def test_the_model_reads_both(self, store, cities):
        from lix_api.agent.brief import as_read

        for tool, ask in (("get_area_profile", areas.area_profile),
                          ("explain_score", explain.explain_score)):  # fmt: skip
            read = as_read(tool, ask(store, "Brighton"), store, earlier=False)
            assert read["resolved_from"]["name"] == "Brighton"
            assert "Hanover" in (read.get("neighbourhood") or read["name"])
            district = as_read(tool, ask(cities, "LS7"), cities, earlier=False)
            assert district["code"] == "LS7" and district["small_area_code"][0] == "E"


class TestExtremesWhereFewLive:
    """Eight of the UK's ten neighbourhoods nearest to a GP were in Scotland and Northern Ireland:
    with fewer residents in each, more of them have very low or very high figures (#654)."""

    def listed(self, cities, by, within="UK", level="msoa", **asked):
        return ranking.rank_areas(cities, within, sort_by=by, level=level, limit=10, **asked)

    @pytest.mark.parametrize(
        "by, level, nations, said",
        [
            ("crime_violence", "msoa", ["N"], "Neighbourhoods in Northern Ireland"),
            # Northern Ireland's small areas have more residents than England's
            ("gp_distance", "lsoa", ["S"], "Small areas in Scotland"),
        ],
    )
    def test_a_list_that_is_mostly_of_them_says_so(self, cities, by, level, nations, said):
        r = self.listed(cities, f"indicator:{by}", level=level)
        assert r.smaller_in == nations
        assert f"{said} have fewer residents than elsewhere on this scope" in r.note
        assert sum(a.code[0] in nations for a in r.results) > 5
        # The model has the sentence, and the page the codes
        read = brief_ranking(r.model_dump_json())
        assert said in read["note"] and "smaller_in" not in read

    @pytest.mark.parametrize(
        "why, by, asked",
        [
            ("four of the ten", "indicator:gp_distance", {"direction": "worst"}),
            ("one nation", "indicator:gp_distance", {"within": "Scotland"}),
            ("two with areas alike", "indicator:gp_distance", {"within": "England and Wales"}),
            ("councils", "indicator:gp_distance", {"level": "lad"}),
            ("the overall", "overall", {}),
            ("a theme", "theme:health", {}),
            # It is colder in Scotland, however few live in a neighbourhood
            ("the weather", "indicator:winter_mildness", {"direction": "worst"}),
            ("the air", "indicator:no2", {"within": "England and Scotland"}),
            ("the air", "indicator:pm25", {"within": "England and Scotland"}),
            # Most of the areas to choose from are theirs, whatever the order
            ("their own number", "indicator:gp_distance", {"within": "Cardiff and Edinburgh"}),
            # Northern Ireland's prices are of a wider area than the neighbourhood
            ("a figure they share", "indicator:house_price", {}),
        ],
    )
    def test_another_list_does_not(self, cities, why, by, asked):
        r = self.listed(cities, by, **asked)
        assert r.results and r.smaller_in == [], why
        assert "fewer residents" not in (r.note or ""), why

    def test_half_of_a_list_is_not_most_of_it_and_half_of_the_areas_are_too_many(self, cities):
        by = ("indicator:gp_distance", "msoa", cities.features)
        codes = [a.code for a in self.listed(cities, "indicator:gp_distance").results]
        english = self.listed(cities, "indicator:gp_distance", "England").results
        small = [c for c in codes if c[0] in "SN"]

        def of(n: int, share: int = 40) -> list[str]:
            mixed = small[:n] + [a.code for a in english][: 10 - n]
            lived_in = {"S": share / 2, "N": share / 2, "E": 100 - share}
            ranked = pl.DataFrame({"nation": [*lived_in], "population": [*lived_in.values()]})
            return conditions.smaller_in(cities, *by, ranked, mixed)

        assert of(5) == [] and of(6) == ["S", "N"]
        assert of(6, share=48) == ["S", "N"] and of(6, share=50) == [] == of(10, share=80)
        assert conditions.smaller_in(cities, *by, cities.features.head(1), []) == []

    def test_it_goes_by_how_many_live_there_and_not_by_the_number_of_areas(self, cities):
        """Within 50 km of Gretna 32 of the 61 neighbourhoods are Scottish, with one resident in
        three, and the line was gone from the lists that it explains. So it is here: more of the
        neighbourhoods are Edinburgh's, and more of the people live in Leeds."""
        both = cities.neighbourhoods.filter(pl.col("lad_nm").is_in(["Leeds", "City of Edinburgh"]))
        scottish = both.filter(pl.col("nation") == "S")
        assert 2 * scottish.height > both.height
        assert 2 * scottish["population"].sum() < both["population"].sum()
        here = ("indicator:gp_distance", "Leeds and Edinburgh")
        assert self.listed(cities, *here).smaller_in == ["S"]
        # Of the areas that meet the conditions: by the sea there are Edinburgh's alone
        by_the_sea = self.listed(cities, *here, conditions=[{"measure": "coast_distance"}])
        assert by_the_sea.results and by_the_sea.smaller_in == []


class TestASectorSpeltLikeADistrict:
    """The sector E1 4 is in Mile End and the district E14 is Canary Wharf: a profile of the one
    gave the code of the other to compare, and one sector in fourteen is spelt so."""

    @pytest.fixture
    def pack(self, cities, monkeypatch):
        """LS7 4 in Chapel Allerton, and a district LS74 in Edinburgh."""
        homes = [search.resolve_lsoa(cities, ref) for ref in ("Chapel Allerton, Leeds", "Leith")]
        table = pl.DataFrame({
            "postcode": ["LS7 4PL", "LS74 1AA"], "postcode_norm": ["LS74PL", "LS741AA"],
            "lsoa21cd": homes, "lat": [53.829, 55.97], "lon": [-1.539, -3.17],
        })  # fmt: skip
        monkeypatch.setattr(cities, "postcodes", table)
        monkeypatch.setattr(cities, "postcode_groups", search.postcode_groups(table))
        assert homes[0] != homes[1]
        return cities, *homes

    def test_every_code_of_the_sector_is_the_sector(self, pack, monkeypatch):
        import asyncio

        from fastmcp import Client

        from lix_api import mcp_server
        from lix_api.agent.brief import as_read

        store, sector, district = pack
        assert areas.area_profile(store, "LS74").lsoa21cd == district
        profile = areas.area_profile(store, "LS7 4")
        assert profile.lsoa21cd == sector
        [found] = search.search_place(store, "ls7 4")
        read = as_read("get_area_profile", profile, store)
        monkeypatch.setattr(mcp_server, "get_store", lambda: store)

        async def over_mcp(tool, **arguments):
            async with Client(mcp_server.mcp) as client:
                return (await client.call_tool(tool, arguments)).structured_content

        outside = asyncio.run(over_mcp("get_area_profile", area="LS7 4"))["code_to_compare"]
        for code in (found.code, profile.resolved_from.code, read["code"], outside):
            [first, _] = compare.compare_areas(store, [code, "Headingley, Leeds"]).areas
            assert first.code == sector, code
        [first, _] = asyncio.run(over_mcp("compare_areas", areas=[outside, "LS74"]))["areas"]
        assert first["code"] == sector

    def test_a_saved_sector_is_not_the_district(self, pack, monkeypatch):
        """The page compares and removes what is saved by its code alone."""
        store, sector, district = pack
        monkeypatch.setattr(assistant, "get_store", lambda: store)
        add = assistant.agent._function_toolset.tools["add_to_shortlist"].function
        ctx = asked()
        for area in ("LS74", "LS7 4"):
            assert add(ctx, area=area).return_value["added"], area
        saved = ctx.deps.state.shortlist
        assert [(i.code, i.name) for i in saved] == [("LS74", "LS74"), (sector, "LS7 4")]
        assert f"Shortlist: LS74, LS7 4 ({sector})\n" in assistant.current_state(ctx)


class TestAnExplanationSaysThatCrimeIsEstimated:
    """ "Why does Manchester city centre score low on safety?" had "about 84 violent offences per
    1,000 residents" for an answer in 5 replies of 15, and nothing of an estimate: only each
    figure's `quality`, and a caveat that begins with something else, said that it is one."""

    # The synthetic pack's one area with estimated crime, and one whose crime is counted
    ESTIMATED, COUNTED = "E01000004", "E01000001"

    @staticmethod
    def sentence(name: str) -> str:
        return f"The crime figures of {name} are estimates, not counts: say so"

    @staticmethod
    def over_mcp(store, monkeypatch, tool: str, **arguments) -> dict:
        import asyncio

        from fastmcp import Client

        from lix_api import mcp_server

        async def ask():
            async with Client(mcp_server.mcp) as client:
                return (await client.call_tool(tool, arguments)).structured_content

        monkeypatch.setattr(mcp_server, "get_store", lambda: store)
        return asyncio.run(ask())

    @staticmethod
    def withheld(cities, monkeypatch, area: str) -> None:
        """Scotland's count for ``area`` is withheld, and its figure read off the zones around."""
        here = pl.col("lsoa21cd") == area
        monkeypatch.setattr(cities, "features", cities.features.with_columns(
            pl.when(here).then(pl.lit("imputed")).otherwise("q__recorded_crime")
            .alias("q__recorded_crime")
        ))  # fmt: skip

    @pytest.mark.parametrize("theme", ["safety", None])
    def test_the_last_words_are_that_they_are_estimates(self, store, monkeypatch, theme):
        from lix_api.agent.brief import as_read

        page = explain.explain_score(store, self.ESTIMATED, theme=theme)
        now = as_read("explain_score", page, store, earlier=False)
        later = as_read("explain_score", page.model_dump_json(), store)
        abroad = self.over_mcp(
            store, monkeypatch, "explain_score",
            area=self.ESTIMATED, **({"theme": theme} if theme else {}),
        )  # fmt: skip
        for read in (now, later, as_read("explain_score", now, store), abroad):
            assert list(read)[-1] == "on_crime" and read["on_crime"] == self.sentence(page.name)

    def test_nothing_is_said_of_counts_or_of_a_theme_without_crime(self, store, monkeypatch):
        from lix_api.agent.brief import as_read

        for area, theme in (
            (self.COUNTED, "safety"),
            (self.COUNTED, None),
            (self.ESTIMATED, "housing"),
        ):
            page = explain.explain_score(store, area, theme=theme)
            asked = {"area": area} | ({"theme": theme} if theme else {})
            for read in (
                as_read("explain_score", page, store, earlier=False),
                as_read("explain_score", page.model_dump_json(), store),
                self.over_mcp(store, monkeypatch, "explain_score", **asked),
            ):
                assert "on_crime" not in read, (area, theme)

    def test_an_estimate_of_something_else_is_not_crime(self, cities):
        """Wales's flood risk is an estimate as well."""
        from lix_api.agent.brief import as_read

        page = explain.explain_score(cities, "Cardiff")
        rows = [v for c in page.contributions for v in c.indicators]
        assert "imputed" in {v.quality for v in rows}
        assert "on_crime" not in as_read("explain_score", page, cities, earlier=False)

    def test_a_profile_says_it_once(self, store, cities, monkeypatch):
        """Greater Manchester's has a flag for it, in the reader's language. The flag is of
        that police force, and a Scottish area whose count is withheld had none."""
        from lix_api.agent.brief import as_read

        page = areas.area_profile(store, self.ESTIMATED)
        for read in (
            *(as_read("get_area_profile", page, store, base=b) for b in (None, "nation")),
            self.over_mcp(store, monkeypatch, "get_area_profile", area=self.ESTIMATED),
        ):
            assert any("Crime figures here are estimated" in flag for flag in read["flags"])
            assert not read.get("on_crime")

        zone = areas.area_profile(cities, "Wester Hailes, Edinburgh").lsoa21cd
        assert "on_crime" not in as_read(
            "get_area_profile", areas.area_profile(cities, zone), cities
        )
        self.withheld(cities, monkeypatch, zone)
        page = areas.area_profile(cities, zone)
        assert "imputed" not in page.flag_codes
        assert "recorded_crime" in {v.id for v in page.key_facts}
        read = as_read("get_area_profile", page, cities)
        assert read["on_crime"] == self.sentence(page.lsoa_name)
        abroad = self.over_mcp(cities, monkeypatch, "get_area_profile", area=zone)
        assert abroad["on_crime"] == read["on_crime"]
        why = explain.explain_score(cities, zone, theme="safety")
        read = as_read("explain_score", why, cities, earlier=False)
        assert read["on_crime"] == self.sentence(why.name)
