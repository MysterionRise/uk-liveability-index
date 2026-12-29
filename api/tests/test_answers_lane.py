"""What the assistant's answers rest on: which neighbourhood a name means, how a measure
compares with other areas, and what the whole of a place scores (v0.7.4)."""

import sys
from types import SimpleNamespace

import polars as pl
import pytest
from pydantic_ai.ui import StateDeps

from lix_api.agent import agent as assistant
from lix_api.agent.brief import brief_explanation
from lix_api.agent.state import LiveabilityState
from lix_api.services import areas, compare, explain, ranking, search
from lix_api.store import NAMESAKE_M, Store
from lix_core.paths import get_project_root
from lix_core.scoring import percentile_rank

ROOT = get_project_root()
sys.path.insert(0, str(ROOT / "api"))  # for evals


@pytest.fixture(scope="module")
def cities():
    """The committed six-city pack, where Leeds, Cardiff and Edinburgh are real."""
    return Store(serve_dir=ROOT / "fixtures" / "demo" / "serve")


@pytest.fixture(scope="module")
def ranks(cities) -> pl.DataFrame:
    """Each scored measure's percentile as the map has it, a row for each area."""
    f = cities.features
    ruled = pl.col("nation").is_in([n for n, r in cities.headline_rules.items() if r == "nation"])
    columns = {}
    for spec in cities.scored:
        score = pl.col(f"n__{spec.id}")
        own, every = percentile_rank(score).over("nation"), percentile_rank(score)
        columns[spec.id] = (
            own if spec.benchmark == "nation" else pl.when(ruled).then(own).otherwise(every)
        )
    return f.select("lsoa21cd", "nation", **columns)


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


class TestStrongAndWeakGoByTheOtherAreas:
    """#566: the card had rail service under "Weaker spots" where the map said "better than 72%
    of areas", and the assistant called 79% gigabit broadband strong where it beats 13%."""

    @pytest.fixture(scope="class")
    def cards(self, cities):
        """Every sixtieth area of the six cities, so some of each nation."""
        return [areas.area_profile(cities, code) for code in cities.features["lsoa21cd"][::60]]

    def test_no_strength_is_below_the_middle_and_no_weak_spot_above(self, cards):
        assert len({p.nation for p in cards}) > 3 and len(cards) > 40
        for p in cards:
            assert all(v.percentile > 50 for v in p.strengths), p.lsoa_name
            assert all(v.percentile < 50 for v in p.weaknesses), p.lsoa_name

    def test_they_are_the_furthest_from_the_middle(self, cards, ranks):
        by_code = {r["lsoa21cd"]: r for r in ranks.iter_rows(named=True)}
        for p in cards:
            row = by_code[p.lsoa21cd]
            known = sorted(
                v for k, v in row.items() if k not in ("lsoa21cd", "nation") and v is not None
            )
            above, below = [v for v in known if v > 51], [v for v in known if v < 49]
            assert len(p.strengths) >= min(3, len(above)), p.lsoa_name
            assert len(p.weaknesses) >= min(3, len(below)), p.lsoa_name
            assert [row[v.id] for v in p.strengths] == pytest.approx(
                known[::-1][: len(p.strengths)]
            )
            assert [row[v.id] for v in p.weaknesses] == pytest.approx(known[: len(p.weaknesses)])

    def test_each_scored_measure_has_the_percentile_the_map_gives_it(self, cities, cards, ranks):
        by_code = {r["lsoa21cd"]: r for r in ranks.iter_rows(named=True)}
        for p in cards[::6]:
            row = by_code[p.lsoa21cd]
            explained = explain.explain_score(cities, p.lsoa21cd)
            told = [v for c in explained.contributions for v in c.indicators]
            assert {v.id for v in told if v.percentile is not None} >= {
                v.id for v in p.strengths + p.weaknesses
            }
            for v in told + p.key_facts + p.strengths + p.weaknesses:
                if v.id in cities.indicators and row.get(v.id) is not None:
                    assert v.percentile == pytest.approx(min(row[v.id], 99), abs=0.51), v.id
                else:
                    assert v.percentile is None, v.id  # a context measure is not judged

    def test_the_assistant_reads_it_beside_the_score(self, cities):
        read = brief_explanation(explain.explain_score(cities, "Headingley, Leeds"))
        rows = [i for c in read["contributions"] for i in c["indicators"] if "score" in i]
        assert rows and all("percentile" in i for i in rows)

    def test_an_area_in_the_middle_of_everything_has_neither(self):
        """The card then has no heading for them (StrongAndWeak.test.ts)."""
        values = [SimpleNamespace(id=str(i), score=float(i), percentile=50.0) for i in range(4)]
        assert areas.strong_and_weak({v.id: 50.2 for v in values}, values) == ([], [])
        values[0].percentile, values[3].percentile = 49.0, 51.0
        ranks = {"0": 49.0, "1": 50.0, "2": 50.0, "3": 51.0}
        assert areas.strong_and_weak(ranks, values) == ([values[3]], [values[0]])

    def test_the_prompt_says_how_to_judge_and_what_near_a_station_is(self):
        prompt = " ".join(assistant.INSTRUCTIONS.split())
        assert 'sort_by="indicator:station_distance"' in prompt
        assert "goes by its `percentile`" in prompt


class TestAPlacesOwnThemeScores:
    """#256, the first step: "Is York a safe place to live?" was answered from one small area in
    the centre, at 1.4 of 100, where the council has 56."""

    # Two councils and two neighbourhoods, one of them asked for as the suburb of its name
    PLACES = ["Leeds", "Cardiff", "Headingley", "Alwoodley"]

    @pytest.mark.parametrize("ref", PLACES)
    @pytest.mark.parametrize("weights", [{}, {"indicator_weights": {"crime_violence": 0}}])
    def test_are_those_a_comparison_gives_it(self, cities, ref, weights):
        whole = areas.area_profile(cities, ref, **weights).resolved_from
        compared = compare.compare_areas(cities, [ref, "Belfast"], **weights).areas[0]
        assert (whole.code, whole.overall) == (compared.code, compared.overall)
        assert whole.themes == compared.themes and set(whole.themes) == set(cities.themes)
        assert explain.explain_score(cities, ref, **weights).resolved_from == whole

    def test_are_not_the_small_areas(self, cities):
        card = areas.area_profile(cities, "Leeds")
        centre = {t.theme: t.score for t in card.themes}
        assert card.resolved_from.themes["safety"] > centre["safety"] + 15

    def test_a_place_with_no_overall_has_none(self, cities):
        district = areas.area_profile(cities, "LS6").resolved_from
        assert (district.kind, district.overall, district.themes) == ("postcode_district", None, {})

    def test_the_assistant_reads_them_and_is_told_to_give_them_first(self, cities):
        read = brief_explanation(explain.explain_score(cities, "Leeds"))
        assert read["resolved_from"]["themes"]["safety"] > 0
        prompt = " ".join(assistant.INSTRUCTIONS.split())
        assert "answered with the place's own figure first, from `resolved_from`" in prompt
