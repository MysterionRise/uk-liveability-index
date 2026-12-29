"""What the assistant's answers rest on: which neighbourhood a name means, how a measure
compares with other areas, and what the whole of a place scores (v0.7.4)."""

import sys
from types import SimpleNamespace

import polars as pl
import pytest
from pydantic_ai.ui import StateDeps

from lix_api.agent import agent as assistant
from lix_api.agent.state import LiveabilityState
from lix_api.services import areas, compare, explain, ranking, search
from lix_api.store import NAMESAKE_M, Store
from lix_core.paths import get_project_root

ROOT = get_project_root()
sys.path.insert(0, str(ROOT / "api"))  # for evals


@pytest.fixture(scope="module")
def cities():
    """The committed six-city pack, where Leeds, Cardiff and Edinburgh are real."""
    return Store(serve_dir=ROOT / "fixtures" / "demo" / "serve")


def asked(**state):
    """A tool's context, with the page's state as given."""
    return SimpleNamespace(deps=StateDeps(LiveabilityState(**state)))


class TestASuburbIsTheNeighbourhoodOfItsName:
    """#565: "Dalkeith" was Eskbank and Newbattle, which its point on the map lies in, and
    "Dalkeith, Midlothian" was Dalkeith. 248 of 334 such places had two answers."""

    # The place, its council and the neighbourhood that its point lies in
    NEXT_DOOR = [
        ("Alwoodley", "Leeds", "Moor Allerton"),
        ("Hyde Park", "Leeds", "Woodhouse & Little London"),
        ("Roath", "Cardiff", "Pen-y-lan South"),
        ("Splott", "Cardiff", "Adamsdown"),
        ("Craigmillar", "City of Edinburgh", "Greendykes"),
        ("Bruntsfield", "City of Edinburgh", "The Grange"),
    ]

    @pytest.mark.parametrize("name, council, next_door", NEXT_DOOR)
    def test_with_and_without_its_council_it_is_one_area(self, cities, name, council, next_door):
        [place] = [p for p in search.search_place(cities, name) if p.name == name][:1]
        row = cities.features.row(cities.lsoa_index[place.lsoa21cd], named=True)
        assert row["msoa_name"] == next_door  # or the case is none
        asked_as = (name, f"{name}, {council}")
        found = [compare.compare_areas(cities, [ref, "Belfast"]).areas[0] for ref in asked_as]
        assert found[0] == found[1]
        assert (found[0].level, found[0].name) == ("msoa", name)
        # The card is of the same neighbourhood, and an explanation of the card's small area
        cards = [areas.area_profile(cities, ref) for ref in asked_as]
        assert cards[0] == cards[1]
        assert cards[0].msoa21cd == cards[0].resolved_from.code == found[0].code
        assert cards[0].resolved_from.overall == found[0].overall
        assert explain.explain_score(cities, name).lsoa21cd == cards[0].lsoa21cd

    def test_the_assistant_saves_the_small_area_that_its_card_shows(self, cities, monkeypatch):
        monkeypatch.setattr(assistant, "get_store", lambda: cities)
        ctx = asked()
        ctx.messages = []
        assistant.add_to_shortlist(ctx, "Alwoodley")
        [saved] = ctx.deps.state.shortlist
        assert saved.code == areas.area_profile(cities, "Alwoodley").lsoa21cd

    def test_a_list_around_it_is_the_same_too(self, cities):
        one, other = (
            ranking.rank_areas(cities, within=ref, radius_km=2, limit=5)
            for ref in ("Roath", "Roath, Cardiff")
        )
        assert one.within == other.within
        assert one.results == other.results

    @pytest.mark.parametrize(
        "name, level, meant",
        [
            ("Headingley", "msoa", "Headingley"),  # its point is in it
            ("Chapel Allerton", "msoa", "Chapel Allerton North"),  # none has exactly its name
            ("Leeds", "lad", "Leeds"),  # a city that has a council to itself
            ("Edinburgh", "lad", "City of Edinburgh"),
        ],
    )
    def test_any_other_place_keeps_its_answer(self, cities, name, level, meant):
        area = compare.compare_areas(cities, [name, "Belfast"]).areas[0]
        assert (area.level, area.name) == (level, meant)

    def moved(self, cities, name, km=0.0, **columns) -> dict[str, str]:
        """The rule's answer with one place ``km`` farther to the north."""
        there = pl.col("name") == name
        places = cities.places.with_columns(
            pl.when(there).then(pl.col("lat") + km / 111.2).otherwise(pl.col("lat")).alias("lat"),
            *(
                pl.when(there).then(pl.lit(v)).otherwise(pl.col(k)).alias(k)
                for k, v in columns.items()
            ),
        )
        store = Store(serve_dir=cities.serve_dir)
        store.__dict__["features"] = cities.features
        store.__dict__["places"] = places
        ids = dict(places.select("place_id", "name").iter_rows())
        return {ids[place]: area for place, area in store.own_neighbourhoods.items()}

    def test_a_far_neighbourhood_of_the_name_is_another_places(self, cities):
        """Newbiggin near Corbridge is not Newbiggin-by-the-Sea, 52 km off in the same council."""
        assert "Alwoodley" in self.moved(cities, "Alwoodley")
        far = self.moved(cities, "Alwoodley", km=2 * NAMESAKE_M / 1000 + 2)
        assert "Alwoodley" not in far and "Hyde Park" in far

    def test_a_neighbourhood_of_the_name_in_another_council_is_another_places(self, cities):
        in_cardiff = cities.features.filter(pl.col("lad_nm") == "Cardiff")["lsoa21cd"][0]
        assert "Alwoodley" not in self.moved(cities, "Alwoodley", lsoa21cd=in_cardiff)

    def test_two_neighbourhoods_of_the_name_are_none(self, cities):
        """Waterford has two called Kilmeadan: the point says which is meant, not the name."""
        other = cities.features.filter(pl.col("msoa_name") == "Moor Allerton")["msoa21cd"][0]
        two = cities.features.with_columns(
            pl.when(pl.col("msoa21cd") == other)
            .then(pl.lit("Roath"))
            .otherwise(pl.col("msoa_name"))
            .alias("msoa_name"),
            pl.when(pl.col("msoa21cd") == other)
            .then(pl.lit("W06000015"))
            .otherwise(pl.col("lad_cd"))
            .alias("lad_cd"),
        )
        store = Store(serve_dir=cities.serve_dir)
        store.__dict__["features"] = two
        roath = cities.places.filter(pl.col("name") == "Roath")["place_id"][0]
        assert roath in cities.own_neighbourhoods
        assert roath not in store.own_neighbourhoods

    def test_the_centre_of_a_city_is_where_its_point_lies(self, cities):
        """The place at the centre has no type (`_at_the_centre`), and is no suburb to look up."""
        [place] = search.search_place(cities, "Alwoodley", limit=1)
        centre = place.model_copy(update={"place_type": None})
        assert search.named_area(cities, centre) == search.named_area(cities, place, by_name=False)
        assert search.named_area(cities, centre) != search.named_area(cities, place)

    def test_it_is_worked_out_before_the_first_visitor(self, serve_dir):
        assert "own_neighbourhoods" in Store(serve_dir=serve_dir).warm().__dict__
