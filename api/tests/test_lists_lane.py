"""What a list of areas or places says about itself: what it was limited by, how many there
are and what the map beside it shows (v0.7.4)."""

import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from pydantic_ai import ModelRetry
from pydantic_ai.ui import StateDeps

from lix_api.agent import agent as assistant
from lix_api.agent.state import LiveabilityState
from lix_api.services import areas, compare, explain, ranking
from lix_api.services.scoring import figure

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # for evals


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
                "at_most": 350_000,
                "missing": 0,
            },
            # The id, whatever word was asked with
            {
                "measure": "theme:education",
                "label": store.themes["education"].label,
                "unit": "score",
                "at_least": 1,
                "missing": 0,
            },
            {
                "measure": "urban_share",
                "label": "Residents in urban areas",
                "unit": "%",
                "at_least": 50,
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
    def test_a_cap_where_nothing_has_a_price_is_refused_with_the_reason(self, store, level):
        with pytest.raises(ValueError, match="not available in Ireland, so a price limit"):
            ranking.rank_areas(store, within="Dublin", level=level, max_median_price=300_000)

    def test_the_refusal_reaches_the_api_and_the_assistant(self, store):
        from lix_api.main import app

        asked_for = {"within": "Dublin", "max_median_price": 300_000}
        with TestClient(app) as client:
            r = client.post("/api/v1/rank", json=asked_for)
        assert r.status_code == 400 and "not available in Ireland" in r.json()["detail"]
        with pytest.raises(ModelRetry, match="not available in Ireland"):
            assistant.rank_areas(asked(), **asked_for)

    @pytest.mark.parametrize("cap", [400_000, 10_000_000])
    def test_a_cap_counts_the_areas_that_have_no_price(self, store, cap):
        """England, Wales and Ireland: Dublin's two go for having no price, whatever the
        cap, and the result says how many and where."""
        r = ranking.rank_areas(store, level="msoa", max_median_price=cap, limit=50)
        assert (r.total, r.filters[0].missing) == (7, 2)
        assert not {"E", "W"} - {a.code[0] for a in r.results}
        assert "2 of the 7 areas (in Ireland) have no Typical house price" in r.note

    def test_a_minimum_counts_the_areas_without_the_theme(self, store):
        """Ireland declares too little open data for schools: a minimum on them leaves its
        areas out as silently as the cap did."""
        gap = store.theme_gaps["I"][0]
        r = ranking.rank_areas(store, level="msoa", min_theme_scores={gap: 0}, limit=50)
        assert (r.filters[0].missing, r.candidates, r.total) == (2, 5, 7)
        assert store.themes[gap].label in r.note

    def test_what_is_missing_does_not_depend_on_the_other_filters(self, store):
        """Each filter counts over the whole scope, so two filters leave the same count."""
        gap = store.theme_gaps["I"][0]
        both = {"max_median_price": 400_000, "min_theme_scores": {gap: 0}}
        r = ranking.rank_areas(store, level="msoa", **both)
        assert [f.missing for f in r.filters] == [2, 2]
        assert r.note.count("(in Ireland)") == 2

    def test_a_cap_nothing_meets_is_an_empty_list_that_names_it(self, store):
        r = ranking.rank_areas(store, within="Leeds", level="msoa", max_median_price=1_000)
        assert (r.candidates, r.total, r.results) == (0, 2, [])
        assert limits_of(r)[0]["at_most"] == 1_000

    def test_the_model_reads_the_filters_beside_a_countys_councils(self, store):
        """The model's copy of a county's ranking is written out again, without nulls."""
        from lix_api.agent.brief import brief_ranking

        r = ranking.rank_areas(store, within="West Yorkshire", max_median_price=350_000)
        read = brief_ranking(r.model_dump_json())
        assert read["filters"][0]["at_most"] == 350_000 and read["total"] == 4

    def test_every_door_says_what_money_a_cap_is_in(self):
        """ "In the local currency" had one cap of €300,000 applied as £255,000, as £300,000
        and not at all."""
        import asyncio

        from lix_api.main import RankRequest
        from lix_api.mcp_server import mcp

        tools = {t.name: t for t in asyncio.run(mcp.list_tools())}
        said = {
            "assistant": assistant.agent._function_toolset.tools[
                "rank_areas"
            ].function_schema.json_schema["properties"]["max_median_price"]["description"],
            "api": RankRequest.model_fields["max_median_price"].description,
            "mcp": tools["rank_areas"].parameters["properties"]["max_median_price"]["description"],
        }
        for door, words in said.items():
            words = " ".join(words.split())
            assert "in pounds sterling" in words, door
            assert "another currency is not converted" in words, door
            assert "local currency" not in words, door


class TestOneAreaOnePrice:
    """#284: the ranking gave a neighbourhood the middle of its small areas' prices and the
    comparison their mean, so "under £300,000" put an area first at £255,000 that compared
    at £314,315."""

    # Headingley: two small areas, at £260,000 and £340,000, with 1,500 and 1,600 residents
    HEADINGLEY = figure((260_000 * 1500 + 340_000 * 1600) / 3100)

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
            named = areas.area_profile(store, listed.code).resolved_from
            assert (named.kind, named.code) == (level, listed.code)
            assert explain.explain_score(store, listed.code).resolved_from == named
            prices = {
                "listed by price": listed.sort_value,
                "beside it": listed.median_price,
                "beside another rank": ranked[listed.code].median_price,
                "compared": compared.indicators["house_price"],
                "profiled": named.median_price,
            }
            assert len(set(prices.values())) == 1, prices
        assert [r.sort_value for r in by_price] == sorted(r.sort_value for r in by_price)

    def test_it_is_the_mean_over_the_residents_as_for_every_other_measure(self, store):
        [headingley] = [r for r in ranking.rank_areas(store, level="msoa").results
                        if r.name == "Headingley"]  # fmt: skip
        assert headingley.median_price == self.HEADINGLEY == 301_290.323

    def test_the_cap_holds_the_price_the_list_shows(self, store):
        """The middle of Headingley's two prices is £300,000; what every card shows is not."""
        for cap, listed in ((301_000, False), (302_000, True)):
            r = ranking.rank_areas(store, within="Leeds", level="msoa", max_median_price=cap)
            assert ("Headingley" in {a.name for a in r.results}) is listed, cap
            assert all(a.median_price <= cap for a in r.results)

    def test_where_no_price_is_known_there_is_none(self, store):
        irish = areas.area_profile(store, "Rathmines").resolved_from
        assert irish.overall is not None and irish.median_price is None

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
        """The neighbourhood's own price and its small area's, each against the list's."""
        from evals.evaluators import ConsistentScores

        profile = areas.area_profile(store, "Headingley").model_dump(mode="json")
        lists = [ranking.rank_areas(store, level=level, limit=50).model_dump(mode="json")
                 for level in ("lsoa", "msoa")]  # fmt: skip
        returns = [json.dumps(r) for r in (profile, *lists)]
        assert self.judge(ConsistentScores(), returns=returns).value
        for listed, code in zip(lists, (profile["lsoa21cd"], "E02000001"), strict=True):
            [row] = [r for r in listed["results"] if r["code"] == code]
            row["median_price"] += 1_000
            told = self.judge(
                ConsistentScores(), returns=[json.dumps(r) for r in (profile, listed)]
            )
            assert not told.value and code in told.reason
            row["median_price"] -= 1_000

    def test_the_price_row_is_named_as_the_catalogue_names_it(self, store):
        from evals.evaluators import PRICE_ROW

        assert store.indicators["house_price"].label == PRICE_ROW
