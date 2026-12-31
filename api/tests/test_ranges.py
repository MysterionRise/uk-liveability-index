"""A range that a ranking is held to, and whose its two ends are (#616)."""

import pytest

from lix_api.agent.brief import brief_ranking
from lix_api.models import RankFilter
from lix_api.services import conditions as conds
from lix_api.services import ranking
from lix_api.store import Store
from lix_core.paths import get_project_root

HILLS = [{"measure": "hills"}, {"measure": "hilliness", "at_most": 15}]


@pytest.fixture(scope="module")
def cities():
    """The committed six-city pack: every nation, with its real figures."""
    return Store(serve_dir=get_project_root() / "fixtures" / "demo" / "serve")


def rank(store, *conditions, **how):
    asked = [{"measure": c} if isinstance(c, str) else c for c in conditions]
    how = {"within": "City of Edinburgh", "level": "msoa", "limit": 5} | how
    return ranking.rank_areas(store, conditions=asked, **how)


class TestWhoseAnEndIs:
    @pytest.mark.parametrize("asked", [HILLS, HILLS[::-1]])
    def test_hills_but_at_most_15(self, cities, asked):
        """The card said "8% – 15% · our choice", and 15% was the visitor's own."""
        r = rank(cities, *asked)
        [f] = r.filters
        assert (f.at_least, f.at_most, f.by_default, f.default_end) == (8, 15, False, "at_least")
        read = brief_ranking(r, cities)
        assert (
            "at least 8% slope (your own choice) and at most 15% slope;"
            in read["measures"]["hilliness"]
        )
        ours = "Nobody gave one for Hilliness around homes (at least 8% slope): it is your own"
        assert ours in read["note"]
        assert '"I took it to mean at least 8% slope"' in read["note"]

    @pytest.mark.parametrize(
        ("asked", "expected"),
        [
            (
                [{"measure": "hilliness", "at_least": 2}, "flat"],
                ("at_most", "at least 2% slope and "),
            ),
            (["hills", "flat"], (None, "")),  # both are ours
            (["hills"], (None, "")),
            ([{"measure": "hilliness", "at_least": 2, "at_most": 4}], (None, "")),
        ],
    )
    def test_any_other(self, cities, asked, expected):
        [f] = rank(cities, *asked).filters
        assert (f.default_end, f.by_default) == (expected[0], "hills" in asked)
        said = conds.limit_in_words(f, whose=True)
        assert said.startswith(expected[1])
        assert ("(your own choice)" in said) is (f.default_end is not None)
        assert said.endswith(", your own choice") is f.by_default

    def test_a_budget_and_our_own_choice(self, cities):
        r = rank(cities, "expensive", budget=[{"measure": "house_price", "at_most": 900_000}])
        [f] = r.filters
        assert (f.from_profile, f.default_end) == (True, "at_least")
        assert conds.limit_in_words(f, whose=True) == (
            "at least £300,000 (your own choice) and at most £900,000 (the user's budget)"
        )

    def test_the_words_of_one_limit_are_as_they_were(self, cities):
        facts = {"measure": "x", "label": "X", "unit": "%", "missing": 0, "at_most": 5}
        for more, words in (
            ({}, "at most 5%"),
            ({"by_default": True}, "at most 5%, your own choice"),
            ({"from_profile": True}, "at most 5%, the user's budget"),
        ):
            assert conds.limit_in_words(RankFilter(**facts, **more), whose=True) == words
            assert conds.limit_in_words(RankFilter(**facts, **more)) == "at most 5%"
