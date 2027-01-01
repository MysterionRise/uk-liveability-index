"""How many pubs of a list are well run is counted by the tool and not by its reader (#686).

Of the nearest 20 pubs of LS6 3AA 12 have a hygiene rating of 4 or 5, and replies said 10, 11, 12
and 15; of all 40 within 2 km it is 26, and they said 12 and 23."""

import asyncio
import json
import sys
from types import SimpleNamespace

import polars as pl
import pytest

from lix_api import mcp_server
from lix_api.agent import agent as assistant
from lix_api.services import pois
from lix_api.store import to_bng
from lix_core.paths import get_project_root

sys.path.insert(0, str(get_project_root() / "api"))

LEEDS, RATHMINES = ("LS6 3HN", 53.8197, -1.5767), ("Rathmines", 53.3241, -6.2650)
FIVE, FOUR, THREE = (
    {"well_run": n >= 4, "rating": n, "rating_date": "2026-05-01"} for n in (5, 4, 3)
)
# Scotland's scheme has a pass and no number
PASS, NO_PASS = ({"well_run": ok, "rating_date": "2026-05-01"} for ok in (True, False))
NEW = {}  # not inspected yet
# A pack built before #570 gave the mark of a bad pub to a 5 of four years ago. In one that has
# any such pub, a "false" without a number may be an old pass, or a pub that waits
OLD_FIVE = {"well_run": False, "rating": 5, "rating_date": "2022-01-01"}


def with_pubs(store, place, *details: dict | None):
    """The store with these pubs alone, each 50 m farther from ``place`` than the last."""
    _, lat, lon = place
    x, y = to_bng(lon, lat)
    rows = [{"category": "pub", "poi_id": str(i), "name": f"Pub {i}", "x": x + 50.0 * i, "y": y,
             "lon": lon, "lat": lat, "source": "test", "licence": "OGL-3.0",
             "detail": d if d is None else json.dumps(d)}
            for i, d in enumerate(details)]  # fmt: skip
    others = store.pois.filter(pl.col("category") != "pub")
    store.pois = pl.concat([others, pl.DataFrame(rows, schema=store.pois.schema)])
    return store


def counts(c) -> tuple[int, int, int]:
    return c.well_run, c.rated_lower, c.no_rating


@pytest.mark.parametrize(
    ("details", "of_all", "of_three"),
    [
        ([FIVE, THREE, NEW, FOUR, FIVE], (3, 1, 1), (1, 1, 1)),
        ([PASS, NO_PASS, NEW, PASS, NO_PASS], (2, 2, 1), (1, 1, 1)),
        ([PASS, NO_PASS, OLD_FIVE, NO_PASS, PASS, THREE], (3, 1, 2), (2, 0, 1)),
        ([None, FOUR, None, None], (1, 0, 3), (1, 0, 2)),
        ([FIVE, FOUR], (2, 0, 0), (2, 0, 0)),  # the list has them all
    ],
)
def test_the_tool_counts_all_in_the_radius_and_those_listed(store, details, of_all, of_three):
    r = pois.nearest_pois(with_pubs(store, LEEDS, *details), "pub", LEEDS[0], limit=3)
    assert counts(r.ratings.all_within) == of_all and counts(r.ratings.listed) == of_three
    assert sum(of_all) == r.within == len(details) and sum(of_three) == len(r.pois)
    assert r.note is None


def test_a_pub_outside_the_radius_is_in_neither(store):
    r = pois.nearest_pois(with_pubs(store, LEEDS, *[FIVE] * 10), "pub", LEEDS[0], max_km=0.26)
    assert counts(r.ratings.all_within) == counts(r.ratings.listed) == (r.within, 0, 0)
    assert 0 < r.within < 10


@pytest.mark.parametrize("place", [LEEDS, RATHMINES])
def test_where_no_rating_is_known_none_is_called_badly_run(store, place):
    """Ireland publishes none, and a few pubs of a village may have none either."""
    r = pois.nearest_pois(with_pubs(store, place, *[NEW] * 5), "pub", place[0], limit=3)
    assert counts(r.ratings.all_within) == (0, 0, 5) and counts(r.ratings.listed) == (0, 0, 3)
    assert r.not_covered == [] and "No food hygiene rating is known for any" in r.note
    assert "not that none of them is well run" in r.note


@pytest.mark.parametrize("old", [True, False])
def test_each_row_has_the_mark_of_the_counts(store, old):
    """On an old pack a 5 stood in the list with the mark of a bad pub."""
    store = with_pubs(store, LEEDS, FIVE, PASS, NO_PASS, THREE, NEW, *([OLD_FIVE] * old))
    every = pois.nearest_pois(store, "pub", LEEDS[0], limit=20)
    marks = [True, True, None if old else False, False, None, *([True] * old)]
    assert [p.detail.get("well_run") for p in every.pois] == marks


@pytest.mark.parametrize("old", [True, False])
def test_the_category_of_well_run_pubs_goes_by_the_same_rule(store, old):
    """LS6 3AA had 17 in the category and 26 on the card of its pubs."""
    store = with_pubs(store, LEEDS, FIVE, PASS, NO_PASS, THREE, NEW, *([OLD_FIVE] * old))
    well, every = (pois.nearest_pois(store, c, LEEDS[0], limit=20) for c in ("well_run_pub", "pub"))
    assert well.within == every.ratings.all_within.well_run == 2 + old
    assert all(p.detail["well_run"] is True for p in well.pois)


def test_no_other_list_has_such_counts(store):
    """All of `well_run_pub` are, and `within` is their number."""
    store = with_pubs(store, LEEDS, FIVE, THREE)
    for category in ("well_run_pub", "gp", "primary_school"):
        r = pois.nearest_pois(store, category, LEEDS[0], max_km=5)
        assert (r.ratings, r.note) == (None, None)
    nothing = pois.nearest_pois(store, "pub", "Brighton")
    assert (nothing.within, nothing.ratings, nothing.note) == (0, None, None)


def test_every_client_is_told_to_give_them_and_to_count_nothing():
    tool = assistant.agent._function_toolset.tools["nearest_pois"].tool_def
    said = " ".join(tool.description.split())
    assert "`ratings` is how many are well run" in said and "never count `pois`" in said
    [mcp] = [t for t in asyncio.run(mcp_server.mcp.list_tools()) if t.name == "nearest_pois"]
    assert "`ratings` counts the well-run ones, of all and of those listed" in " ".join(
        mcp.description.split()
    )
    assert "count nothing in `pois`" in json.dumps(mcp.output_schema)


class TestTheCheckOfTheReply:
    """26 of all 40 are well run, 1 is rated lower and 13 have no rating; of the 20 listed 12, 0
    and 8."""

    def judge(self, reply: str, **ratings):
        from evals.evaluators import evaluators_for
        from evals.harness import Trace

        kinds = ("well_run", "rated_lower", "no_rating")
        given = {"all_within": (26, 1, 13), "listed": (12, 0, 8)}
        ratings = {scope: dict(zip(kinds, n, strict=True)) for scope, n in given.items()}
        names = ["BOX Headingley", "The 1865", *["The Skyrack"] * 18]
        found = {"within": 40, "pois": [{"name": n} for n in names], "ratings": ratings}
        [_, check] = evaluators_for({"counts_well_run": True})
        returns = [json.dumps(found), json.dumps({"status": "ok"})]
        return check.evaluate(SimpleNamespace(output=Trace(reply=reply, returns=returns)))

    @pytest.mark.parametrize(
        "reply",
        [
            "There are **40 pubs** within 2 km of LS6 3AA. Of the nearest 20, 12 carry a food "
            "hygiene rating of 4 or 5.",
            "The map shows the nearest 20, out to about 1.2 km. Of those 20, 12 have a 4 or 5 for "
            "food hygiene.",
            "There are 40 pubs within 2 km, 26 of them well run (rated 4–5), 1 rated lower and 13 "
            "without a rating. Of the 20 listed, 12 are well run and 8 have no rating.",
            "Twenty-six of the 40 pubs are well run.",
            "- Well run (rated 4 or 5): 26\n- Rated lower: 1\n- No rating: 13",
            "There are 40, and the list has the nearest 20. 26 of the 40 passed their last one.",
            # No count of them, or none at all
            "There are 40 pubs within 2 km. The nearest 20 are listed, some of them well run.",
            "The nearest are BOX Headingley (30 m, rated 5) and The 1865, 71 m away with a rating "
            "of 4 in 2026.",
            "Of the 40, those with a food hygiene rating of 4–5 are well run.",
            "Of the nearest 20, 7 serve real ale.",
            "Of the 40, some have a hygiene rating of 4 or 5, and 26 of the",  # cut short
            # What the 40 or the 20 are told by
            "There are 40 pubs. Of these, 26 are well run, 1 is rated lower and the other 13 are "
            "unrated.",
            "There are 40 pubs. I list the 20 nearest: 12 are well run and 8 have no rating.",
            "There are 40 pubs, and I list the nearest 20 (12 well run, 8 that aren't rated).",
            "40 pubs, of which 26 (65%) have a 4 or 5 and 13 (33%) have no rating.",
            "On the map are the nearest 20; 12 of these 20 are well run, and 26 across all 40.",
            "40 pubs. If you want only those with a rating of 4 or more, there are 26 of them.",
            "| | All 40 | Nearest 20 |\n|---|---|---|\n| Well run | 26 | 12 |\n| None | 13 | 8 |",
            "| | Well run | No rating |\n|---|---|---|\n| All 40 | 26 | 13 |\n| Listed | 12 | 8 |",
            "Of the nearest 20 none is rated lower, and of all 40 one is.",
            # A few of them, by name or as the closest
            "There are 40 pubs. The five closest with a rating all have a 5.",
            "The 3 closest are within 200 m, and all three are rated 5.",
            "Two of the nearest are BOX Headingley and The Skyrack, both rated 5.",
            "There are 40 pubs, and 5 of the nearest are on Otley Road. All have been rated.",
            "Of the 40 pubs the five closest are all well run.",
            "Of the 20 listed, all but 8 are well run.",
            "Of the 20 listed, 7 are in Headingley and none of them is rated lower.",
            "All 40 are on the map with their rating.",
            "Almost none of the 40 is rated lower.",
            "Well run: 26, rated lower: 1, no rating: 13.",
        ],
    )
    def test_the_tools_own_numbers_pass(self, reply):
        told = self.judge(reply)
        assert told.value, told.reason

    @pytest.mark.parametrize(
        ("reply", "why"),
        [
            # Of the 20, said of the 40, and the other way round
            ("Of the 40, 12 are rated 4–5 by the food hygiene scheme (well run).", "it is 26"),
            ("Of the 40, 26 of the nearest 20 carry a rating of 4 or 5.", "it is 12"),
            ("The map shows the nearest 20, and 26 of those have a 4 or 5 for hygiene.", "is 12"),
            # By eye
            ("I have ratings only for the 20 listed, where 11 are well run.", "it is 12 of 20"),
            ("The map shows the nearest 20, and 23 of the 40 are rated 4 or 5.", "it is 26"),
            ("The map shows the nearest 20, and about 11 of those hold a rating of 4–5.", "is 12"),
            ("Of those 20, nine are rated 5 and three are rated 4.", "9 well_run"),
            ("All 20 listed are rated 4 or 5.", "20 well_run, and it is 12"),
            ("Of the 40, 26 are well run and 14 have no rating.", "14 no_rating, and it is 13"),
            ("Of the 40, 26 are well run and 13 are rated lower.", "13 rated_lower, and it is 1"),
            ("- Well run: 13\n- No rating: 26", "13 well_run"),
            # A bare number is of all
            ("There are 40 pubs within 2 km. 12 are well run.", "12 well_run, and it is 26 of 40"),
            ("There are 40 pubs; 12 scored 4 or a 5.", "it is 26 of 40"),
            ("There are 40 pubs, 12 of them well run.", "it is 26 of 40"),
            ("There are 40 pubs in the radius, including 12 well-run ones.", "it is 26 of 40"),
            ("The list shows 20: 26 well run, 13 without a rating.", "26 well_run, and it is 12"),
            ("- Well run – 24\n- No rating – 16", "24 well_run"),
            ("| Rating | Pubs |\n|---|---|\n| 4 or 5 | 24 |\n| None | 16 |", "16 no_rating"),
            ("| | Well run |\n|---|---|\n| All 40 | 12 |\n| Listed | 26 |", "it is 26 of 40; 26"),
            ("If you want those with a rating of 4 or more, there are 24 of them.", "24 well_run"),
            # Without a number of their own
            ("There are 40 pubs, and all of them are well run.", "40 well_run, and it is 26"),
            ("Every one of the 20 listed has a rating of 4 or 5.", "20 well_run, and it is 12"),
            ("All 20 on the list have a rating of 4 or 5.", "20 well_run, and it is 12"),
            ("There are 40 pubs, none of them rated 4 or 5.", "0 well_run, and it is 26"),
            ("Nearly all of the 40 are well run.", "well_run, and it is 26"),
            ("There are 40 pubs. 70% of them are well run.", "70% well_run, and it is 26"),
        ],
    )
    def test_any_other_fails_and_so_does_one_of_the_other_list(self, reply, why):
        told = self.judge(reply)
        assert not told.value and why in told.reason

    def test_a_list_without_the_counts_fails(self):
        from evals.harness import Trace
        from evals.pubs import CountsWellRun

        for returns in ([], [json.dumps({"pois": [], "within": 40, "ratings": None})]):
            trace = Trace(reply="There are 40 pubs.", returns=returns)
            assert not CountsWellRun().evaluate(SimpleNamespace(output=trace)).value


def test_two_kilometres_are_two_however_they_are_written():
    """The case failed for a radius of 2.0, where 2 was wanted."""
    from evals.evaluators import ArgCheck
    from evals.harness import ToolCall, Trace

    wanted = ArgCheck("nearest_pois", "max_km", "eq", 2)
    for km, right in ((2, True), (2.0, True), ("2", True), (2.5, False), (None, False)):
        calls = [ToolCall("nearest_pois", {"max_km": km})] * 2
        assert wanted.evaluate(SimpleNamespace(output=Trace(calls=calls))).value is right
