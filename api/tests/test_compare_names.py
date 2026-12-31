"""Two areas of one name in a comparison (#619): Donegal is a council and an electoral division
in it, and Botanic A is in Belfast and in Dublin. Both columns had the bare name."""

import json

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
