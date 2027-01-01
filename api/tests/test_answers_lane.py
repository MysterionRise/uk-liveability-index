"""What the assistant's answers rest on: which neighbourhood a name means, how a measure
compares with other areas, and what the whole of a place scores (v0.7.4)."""

import sys
from types import SimpleNamespace

import polars as pl
import pytest
from fastapi.testclient import TestClient
from pydantic_ai.ui import StateDeps

from lix_api import main, mcp_server
from lix_api.agent import agent as assistant
from lix_api.agent import state as page_state
from lix_api.agent.brief import brief_explanation
from lix_api.agent.state import LiveabilityState
from lix_api.models import AreaProfile, Place
from lix_api.services import areas, compare, explain, ranking, search
from lix_api.services.scoring import Standing, better_than
from lix_api.store import Store, to_bng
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
    """Each scored measure's percentile as the map has it, a row for each area: of the page's own
    file, which has the scores in hundredths (#668)."""
    file = pl.read_parquet(cities.serve_dir / "scores.parquet")
    ruled = pl.col("nation").is_in([n for n, r in cities.headline_rules.items() if r == "nation"])
    columns = {}
    for spec in cities.scored:
        score = pl.when(pl.col(spec.id) < 65_535).then(pl.col(spec.id))
        own, every = percentile_rank(score).over("nation"), percentile_rank(score)
        columns[spec.id] = (
            own if spec.benchmark == "nation" else pl.when(ruled).then(own).otherwise(every)
        )
    return file.select("lsoa21cd", "nation", **columns)


@pytest.fixture
def served(cities, monkeypatch):
    """The six cities, at every door."""
    for door in (main, mcp_server, assistant, page_state):
        monkeypatch.setattr(door, "get_store", lambda: cities)
    return cities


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
        # The card is of the same neighbourhood, and an explanation of the card's
        cards = [areas.area_profile(cities, ref) for ref in asked_as]
        assert cards[0] == cards[1]
        assert cards[0].msoa21cd == cards[0].code == found[0].code
        assert cards[0].overall == found[0].overall
        explained = explain.explain_score(cities, name)
        assert (explained.code, explained.lsoa21cd) == (cards[0].code, cards[0].lsoa21cd)

    def test_the_assistant_saves_the_area_that_its_card_shows(self, cities, monkeypatch):
        monkeypatch.setattr(assistant, "get_store", lambda: cities)
        ctx = asked()
        ctx.messages = []
        assistant.add_to_shortlist(ctx, "Alwoodley")
        [saved] = ctx.deps.state.shortlist
        assert saved.code == areas.area_profile(cities, "Alwoodley").code

    def test_search_and_every_answer_are_of_one_neighbourhood(self, cities, served):
        """The page's search opened Moor Allerton for "Alwoodley" (safety 24), and the assistant
        and /areas had Alwoodley (81)."""
        page = TestClient(main.app)

        def opened(ref: str) -> AreaProfile:
            return AreaProfile.model_validate(page.get(f"/api/v1/areas/{ref}").json())

        names = dict(cities.places.select("place_id", "name").iter_rows())
        moved = {names[place] for place in cities.own_neighbourhoods}
        assert len(moved) >= 13
        area_of = dict(cities.features.select("lsoa21cd", "msoa21cd").iter_rows())
        for name in sorted(moved | {"Headingley", "Chapel Allerton", "Adamsdown"}):
            ctx = asked()
            ctx.messages = []
            searches = [
                [Place(**p) for p in page.get("/api/v1/search", params={"q": name}).json()],
                mcp_server.search_place(name),
                assistant.search_place(ctx, name),
            ]
            card = opened(name)
            for places in searches:
                # (The neighbourhood Portslade by Sea comes before the place of the name)
                found = next(p for p in places if p.kind == "place")
                assert found.name == name
                assert found.lsoa21cd == card.lsoa21cd, name
                assert found.next_door == (name in moved)
                if found.next_door:  # the map goes to the small area whose card opens
                    assert search.nearest_lsoa(cities, found.centre) == card.lsoa21cd, name
                if places is searches[0]:  # the page outlines the neighbourhood of the name
                    raw = page.get("/api/v1/search", params={"q": name}).json()
                    [around] = [p["neighbourhood"] for p in raw if p["code"] == found.code]
                    assert around == card.code, name
                # By its code, as a model goes on with it
                assert opened(found.lsoa21cd).neighbourhood == card.neighbourhood
            compared = compare.compare_areas(cities, [name, "Belfast"]).areas[0]
            assert compared.code == card.msoa21cd == area_of[card.lsoa21cd], name
            assistant.get_area_profile(ctx, name)
            assert ctx.deps.state.map.selected == card.code == card.msoa21cd, name

    def test_two_of_a_name_are_told_apart_by_what_they_open(self, cities):
        """Perth has two called Muirton: the one that opens Muirton said "(North Muirton)"."""
        [one] = cities.places.filter(pl.col("name") == "Alwoodley").iter_rows(named=True)
        far = cities.places.filter(pl.col("name") == "Headingley").row(0, named=True)
        other = one | {"place_id": "x1", **{k: far[k] for k in ("lon", "lat", "lsoa21cd")}}
        store = Store(serve_dir=cities.serve_dir)
        store.__dict__["features"] = cities.features
        store.__dict__["places"] = pl.concat(
            [cities.places, pl.DataFrame([other], schema=cities.places.schema)]
        )
        found = [p for p in search.search_place(store, "Alwoodley") if p.name == "Alwoodley"]
        assert {p.detail for p in found if p.kind == "place"} == {
            "Leeds (Alwoodley)",
            "Leeds (Headingley)",
        }

    def test_near_it_is_measured_from_its_own_point(self, cities):
        """Not from the middle of the neighbourhood: "pubs near Alwoodley" are where it is."""
        [row] = cities.places.filter(pl.col("name") == "Alwoodley").iter_rows(named=True)
        point, *_ = search.resolve_point(cities, "Alwoodley")
        assert (point.lat, point.lon) == (row["lat"], row["lon"])
        box = ranking.rank_areas(cities, within="Alwoodley", radius_km=2).bbox
        assert (box[1] + box[3]) / 2 == pytest.approx(row["lat"])

    def test_the_map_and_the_shortlist_go_to_it(self, cities, served):
        card = areas.area_profile(cities, "Alwoodley")
        ctx = asked()
        ctx.messages = []
        assistant.add_to_shortlist(ctx, "Alwoodley")
        [saved] = ctx.deps.state.shortlist
        assert saved.code == card.code
        assert search.nearest_lsoa(cities, saved.centre) == card.lsoa21cd
        assistant.show_on_map(ctx, "Alwoodley")
        west, south, east, north = ctx.deps.state.map.bbox
        middle = saved.centre.model_copy(
            update={"lon": (west + east) / 2, "lat": (south + north) / 2}
        )
        assert search.nearest_lsoa(cities, middle) == card.lsoa21cd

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

    def moved(self, cities, name, **columns) -> dict[str, str]:
        """The rule's answer with one place's row changed."""
        there = pl.col("name") == name
        places = cities.places.with_columns(
            pl.when(there).then(pl.lit(v)).otherwise(pl.col(k)).alias(k) for k, v in columns.items()
        )
        store = Store(serve_dir=cities.serve_dir)
        store.__dict__["features"] = cities.features
        store.__dict__["places"] = places
        ids = dict(places.select("place_id", "name").iter_rows())
        return {ids[place]: area for place, area in store.own_neighbourhoods.items()}

    @pytest.mark.parametrize("metres, is_its_own", [(1_800, True), (1_900, False), (52_000, False)])
    def test_a_far_neighbourhood_of_the_name_is_another_places(self, cities, metres, is_its_own):
        """Tipton's is 1.80 km off and right, and Bishopstown's in Cork 1.90 and not: figures of
        the data, not of the rule. Newbiggin near Corbridge is 52 km from Newbiggin-by-the-Sea."""
        [place] = cities.places.filter(pl.col("name") == "Alwoodley").iter_rows(named=True)
        x, y = to_bng(place["lon"], place["lat"])
        its = pl.col("msoa_name") == "Alwoodley"
        store = Store(serve_dir=cities.serve_dir)
        # Its small areas in a row to the north, the first of them that far from the place
        store.__dict__["features"] = cities.features.with_columns(
            pl.when(its).then(x).otherwise("pwc_x").alias("pwc_x"),
            pl.when(its)
            .then(y + metres + 300 * pl.int_range(pl.len()).over("msoa_name"))
            .otherwise("pwc_y")
            .alias("pwc_y"),
        )
        assert (place["place_id"] in store.own_neighbourhoods) == is_its_own

    def test_a_neighbourhood_of_the_name_in_another_council_is_another_places(self, cities):
        in_cardiff = cities.features.filter(pl.col("lad_nm") == "Cardiff")["lsoa21cd"][0]
        assert "Alwoodley" not in self.moved(cities, "Alwoodley", lsoa21cd=in_cardiff)

    @pytest.mark.parametrize(
        "around, stays",
        [
            ("Walgrave & Alwoodley", True),  # as Moulton is in "Walgrave & Moulton"
            ("Sunnyside and Alwoodley", True),
            ("Moor Allerton, Alwoodley & Wike", True),
            ("Alwoodley Park & Wike", False),  # a part of it, as Selsdon Park is of Selsdon
            ("North Alwoodley", False),
        ],
    )
    def test_a_place_that_its_own_neighbourhood_names_stays_there(self, cities, around, stays):
        """Moulton lies in "Walgrave & Moulton", and got "Moulton", which is Moulton Park,
        Moulton Leys and Parklands on the edge of Northampton."""
        renamed = cities.features.with_columns(
            pl.col("msoa_name").replace({"Moor Allerton": around})
        )
        store = Store(serve_dir=cities.serve_dir)
        store.__dict__["features"] = renamed
        alwoodley = cities.places.filter(pl.col("name") == "Alwoodley")["place_id"][0]
        assert (alwoodley not in store.own_neighbourhoods) == stays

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
            assert all(v.percentile + (v.level_with or 0) < 50 for v in p.weaknesses), p.lsoa_name

    def test_they_are_the_furthest_from_the_middle(self, cities, cards, ranks):
        by_code = {r["lsoa21cd"]: r for r in ranks.iter_rows(named=True)}
        for p in cards:
            row = dict(by_code[p.lsoa21cd])
            # Level with half of the areas is no side of the middle (#680, test_level_with)
            at = better_than(cities, cities.ranked.row(cities.lsoa_index[p.lsoa21cd], named=True))
            for i, s in at.items():
                if max(s.behind, 100 - s.behind - s.level) < 50.5:
                    del row[i]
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
                    middle = v.percentile + (v.level_with or 0) / 2
                    assert middle == pytest.approx(min(row[v.id], 99), abs=0.51), v.id
                else:
                    assert v.percentile is None, v.id  # a context measure is not judged

    def test_the_assistant_reads_it_beside_the_score(self, cities):
        read = brief_explanation(explain.explain_score(cities, "Headingley, Leeds"))
        rows = [i for c in read["contributions"] for i in c["indicators"] if "score" in i]
        assert rows and all("percentile" in i for i in rows)

    def test_an_area_in_the_middle_of_everything_has_neither(self):
        """The card then has no heading for them (StrongAndWeak.test.ts)."""
        values = [SimpleNamespace(id=str(i), score=float(i), percentile=50.0) for i in range(4)]
        middle = Standing(50.2, 0)
        assert areas.strong_and_weak({v.id: middle for v in values}, values) == ([], [])
        ranks = {str(i): Standing(at, 0) for i, at in enumerate((49.0, 50.0, 50.0, 51.0))}
        assert areas.strong_and_weak(ranks, values) == ([values[3]], [values[0]])

    def test_the_prompt_says_how_to_judge_and_what_near_a_station_is(self):
        prompt = " ".join(assistant.INSTRUCTIONS.split())
        assert 'sort_by="indicator:station_distance"' in prompt
        assert "goes by its `percentile`" in prompt


class TestAPlacesOwnThemeScores:
    """#256, the first step: "Is York a safe place to live?" was answered from one small area in
    the centre, at 1.4 of 100, where the council has 56."""

    @pytest.mark.parametrize("ref", ["Leeds", "Cardiff"])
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
        assert "is answered with its own figure first, from `resolved_from`" in prompt
