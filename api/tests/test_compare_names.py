"""Two areas of one name in a comparison (#619): Donegal is a council and an electoral division
in it, and Botanic A is in Belfast and in Dublin. Both columns had the bare name."""

import json

import polars as pl
import pytest

from lix_api.agent.brief import as_read
from lix_api.services import compare
from lix_api.store import Store, set_store
from lix_core.paths import get_project_root

DEMO = get_project_root() / "fixtures" / "demo" / "serve"
BOTANIC = ["Botanic A, Belfast", "Botanic A, Dublin"]


@pytest.fixture(scope="module")
def cities():
    """The committed six-city pack."""
    return Store(serve_dir=DEMO)


@pytest.fixture(autouse=True)
def _served(cities):
    set_store(cities)
    yield
    set_store(None)


def names(c) -> list[str]:
    return [a.name for a in c.areas]


class TestOneNameInTwoCouncils:
    def test_each_has_its_council(self, cities):
        c = compare.compare_areas(cities, BOTANIC)
        assert names(c) == ["Botanic A, Belfast", "Botanic A, Dublin City"]
        assert [a["name"] for a in as_read("compare_areas", c, cities)["areas"]] == names(c)

    def test_it_goes_by_the_names_in_the_language_of_the_page(self, cities):
        c = compare.compare_areas(cities, BOTANIC, locale="ga")
        assert names(c) == ["Botanic A", "Garraithe na Lus A"]

    def test_a_name_that_one_of_them_has_stands_alone(self, cities):
        c = compare.compare_areas(cities, [BOTANIC[0], "Botanic B, Dublin", "Leeds City Council"])
        assert names(c) == ["Botanic A", "Botanic B", "Leeds"]


class TestACouncilAndAnAreaInItOfItsName:
    """The full data has seven such pairs, the demo none: one is made of Leeds and Headingley."""

    def read(self, store, areas, called) -> dict:
        page = compare.compare_areas(store, areas).model_dump(mode="json")
        for a, name in zip(page["areas"], called, strict=True):
            a["name"] = name
        return as_read("compare_areas", json.dumps(page), store)

    @pytest.mark.parametrize(
        ("areas", "council", "part"),
        [
            (["Leeds City Council", "Headingley, Leeds"], "council", "neighbourhood"),
            (["Dublin City", "Drumcondra, Dublin"], "council", "electoral division"),
        ],
    )
    def test_the_assistant_reads_which_is_the_council(self, cities, areas, council, part):
        read = self.read(cities, areas, ["Donegal", "Donegal"])
        assert [a["name"] for a in read["areas"]] == [f"Donegal ({council})", f"Donegal ({part})"]
        assert "Donegal (E" not in str(read) and "Donegal (I" not in str(read)

    def test_beside_a_third_area_its_rows_say_it_too(self, cities):
        areas = ["Leeds City Council", "Headingley, Leeds", "Harehills, Leeds"]
        read = self.read(cities, areas, ["Donegal", "Donegal", "Letterkenny"])
        assert [*read["rows"]["Safety"]["figures"]] == [
            "Donegal (council)", "Donegal (neighbourhood)", "Letterkenny",
        ]  # fmt: skip
        assert "Donegal (council)" in read["rows"]["Safety"]["in_words"]

    def test_two_of_one_level_keep_their_codes(self, cities):
        """An earlier result, from before each had its council."""
        areas = ["Headingley, Leeds", "Harehills, Leeds"]
        read = self.read(cities, areas, ["Newtown", "Newtown"])
        assert [a["name"] for a in read["areas"]] == [
            f"Newtown ({a['code']})" for a in read["areas"]
        ]

    def test_an_area_of_no_nation_is_no_crash(self, cities):
        page = compare.compare_areas(cities, ["Leeds City Council", "Headingley, Leeds"])
        page = page.model_dump(mode="json")
        for a, code in zip(page["areas"], ("", "?1"), strict=True):
            a |= {"name": "Donegal", "code": code}
        assert len({a["name"] for a in as_read("compare_areas", page, cities)["areas"]}) == 2


class TestTheNotesOfTheAssistant:
    """Beside the card it read "Donegal and Donegal", and "in City of Edinburgh and City of
    Edinburgh and Aberdeen City and Aberdeen City" (#628)."""

    COUNCIL, NEIGHBOURHOOD, SMALL = "E08000035", "E02002373", "E01011350"

    @pytest.fixture
    def served(self, cities, monkeypatch):
        """The pack with other values in some columns."""

        def change(*columns) -> Store:
            for table in ("features", "base_features"):
                changed = getattr(cities, table).with_columns(*columns)
                monkeypatch.setattr(cities, table, changed)
            return cities

        return change

    @staticmethod
    def one_name():
        """Leeds goes by the name of a neighbourhood in it, as Donegal does."""
        return pl.col("lad_nm").replace("Leeds", "Headingley")

    @staticmethod
    def guessed(measure, council):
        q = f"q__{measure}"
        guess = pl.when(pl.col("lad_cd") == council).then(pl.lit("imputed"))
        return guess.otherwise(pl.col(q)).alias(q)

    def test_areas_of_two_sizes_are_told_apart(self, served):
        store = served(self.one_name())
        c = compare.compare_areas(store, [self.COUNCIL, self.NEIGHBOURHOOD, self.SMALL])
        assert names(c)[:2] == ["Headingley", "Headingley"]
        assert (
            "is one small area, and Headingley (council) and Headingley (neighbourhood) a whole "
            "neighbourhood or council."
        ) in c.note

    def test_so_are_areas_with_an_estimate(self, served):
        store = served(self.one_name(), self.guessed("crime_burglary", self.COUNCIL))
        c = compare.compare_areas(store, [self.COUNCIL, self.NEIGHBOURHOOD])
        assert "Burglary in Headingley (council) and Headingley (neighbourhood)." in c.note

    def test_an_area_with_an_estimate_is_named_once(self, served):
        """Scotland has one figure of recorded crime, in place of violence and of burglary."""
        edinburgh = "S12000036"
        store = served(self.guessed("recorded_crime", edinburgh))
        c = compare.compare_areas(store, [edinburgh, self.COUNCIL])
        assert c.estimated == {"recorded_crime": [edinburgh]}
        assert "Estimates, not counts: Recorded crime (SIMD) in City of Edinburgh." in c.note
