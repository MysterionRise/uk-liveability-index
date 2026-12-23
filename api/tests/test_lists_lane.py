"""What a list of areas or places says about itself: what it was limited by, how many there
are and what the map beside it shows (v0.7.4)."""

import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from pydantic_ai import ModelRetry
from pydantic_ai.ui import StateDeps

from lix_api.agent import agent as assistant
from lix_api.agent.state import LiveabilityState
from lix_api.services import ranking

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
