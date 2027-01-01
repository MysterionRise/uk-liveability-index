"""A neighbourhood has a card of its own (#256). Who asked for Headingley got one small area of it:
in 42 of 186 towns the card named a strength or a weak spot that is on the other side of the middle
for the whole neighbourhood, and the comparison beside it had other figures."""

import json
import re
import sys
from pathlib import Path

import polars as pl
import pytest

from lix_api.agent.brief import as_read
from lix_api.models import AreaProfile, ThemeScore
from lix_api.services import areas, compare, explain, ranking, search
from lix_api.services.scoring import percentile, resolve_weights, scores_for
from lix_api.services.whole import neighbourhoods
from lix_api.store import Store
from lix_core.scoring import percentile_rank

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "api"))  # for evals

# A suburb, a place in a neighbourhood of another name, and one by its code
REFS = ["Headingley, Leeds", "Wester Hailes, Edinburgh", "S02002685", "Rathmines, Dublin"]
OTHER = "Chapel Allerton, Leeds"
WEIGHTS = [{}, {"preset": "retiree"}, {"theme_weights": {"safety": 3, "climate": 0}}]


@pytest.fixture(scope="module")
def cities():
    """The committed six-city pack, where neighbourhoods have several small areas."""
    return Store(serve_dir=ROOT / "fixtures" / "demo" / "serve")


@pytest.fixture(params=REFS)
def ref(request, cities):
    if not search.search_place(cities, request.param):
        pytest.skip("not in the demo pack")
    return request.param


class TestItHasTheFiguresOfEveryOtherAnswer:
    @pytest.mark.parametrize("weights", WEIGHTS)
    def test_scores_are_those_of_a_comparison_and_a_list(self, cities, ref, weights):
        card = areas.area_profile(cities, ref, **weights)
        assert (card.level, card.code) == ("msoa", card.msoa21cd)
        compared = compare.compare_areas(cities, [ref, OTHER], **weights).areas[0]
        assert (card.code, card.overall) == (compared.code, compared.overall)
        assert {t.theme: t.score for t in card.themes} == compared.themes
        listed = ranking.rank_areas(
            cities, within=card.local_authority, level="msoa", limit=500, **weights
        ).results
        [row] = [r for r in listed if r.code == card.code]
        assert row.overall == card.overall

    def test_every_measure_is_that_of_a_comparison(self, cities, ref):
        explained = explain.explain_score(cities, ref)
        compared = compare.compare_areas(cities, [ref, OTHER]).areas[0]
        own = {v.id: v.value for c in explained.contributions for v in c.indicators}
        shared = own.keys() & compared.indicators.keys()
        assert len(shared) > 15
        assert {i: own[i] for i in shared} == {i: compared.indicators[i] for i in shared}

    @pytest.mark.parametrize("weights", WEIGHTS)
    def test_an_explanation_is_of_the_same_and_its_points_add_up(self, cities, ref, weights):
        card = areas.area_profile(cities, ref, **weights)
        why = explain.explain_score(cities, ref, **weights)
        assert (why.level, why.code, why.overall) == ("msoa", card.code, card.overall)
        assert why.overall_percentile == card.overall_percentile
        assert why.centre_part == card.centre_part
        points = [c.contribution for c in why.contributions if c.contribution is not None]
        assert sum(points) == pytest.approx(why.overall, abs=0.05 * len(points) + 0.01)
        assert sum(c.weight_share for c in why.contributions) == pytest.approx(1, abs=0.01)

    def test_its_points_add_up_where_a_small_area_has_no_score(self, cities):
        """Its overall is that of the others, and so are its points."""
        inside = cities.features.filter(pl.col("msoa21cd") == "E02002373")
        store = Store(serve_dir=cities.serve_dir)
        gone = pl.when(pl.col("lsoa21cd") != inside["lsoa21cd"][0])
        store.__dict__["features"] = cities.features.with_columns(
            gone.then(pl.col(c)).alias(c) for c in cities.features.columns if c.startswith("n__")
        )
        why = explain.explain_score(store, "E02002373")
        assert why.overall != explain.explain_score(cities, "E02002373").overall
        points = [c.contribution for c in why.contributions if c.contribution is not None]
        assert sum(points) == pytest.approx(why.overall, abs=0.05 * len(points) + 0.01)
        assert sum(c.weight_share for c in why.contributions) == pytest.approx(1, abs=0.01)

    def test_it_is_all_of_its_people(self, cities, ref):
        card = areas.area_profile(cities, ref)
        inside = cities.features.filter(pl.col("msoa21cd") == card.code)
        assert inside.height > 1 and card.population == inside["population"].sum()
        assert card.bbox == areas.box_of(cities, [card.code])


class TestItIsComparedWithTheOtherNeighbourhoods:
    @pytest.fixture(scope="class")
    def ranked(self, cities):
        """Each neighbourhood's percentiles, worked out here for all of them at once: the measures
        from the page's file, in whole hundredths as the map ranks them (#668)."""
        _, themes, multipliers = resolve_weights(cities)
        small = scores_for(cities, themes, multipliers)
        scores = ["overall", *(f"theme__{t}" for t in cities.themes)]
        measures = [f"n__{i.id}" for i in cities.scored]
        own = ["msoa21cd", "population", "nation", "ruc21cd", "ruc_class"]
        people = pl.col("population")
        known = {i.id: pl.when(pl.col(i.id) < 65_535).then(pl.col(i.id)) for i in cities.scored}
        file = pl.read_parquet(cities.serve_dir / "scores.parquet")
        measured = file.select(known[i.id].alias(f"n__{i.id}") for i in cities.scored)
        every = pl.concat(
            [cities.features.select(*own), measured, small.select(scores)], how="horizontal"
        )
        most = (
            every.group_by("msoa21cd", "ruc_class")
            .agg(people.sum())
            .sort("population", descending=True)
            .unique("msoa21cd", keep="first", maintain_order=True)
        )
        mean = [
            (pl.col(c) * people).sum() / people.filter(pl.col(c).is_not_null()).sum()
            for c in (*scores, *measures)
        ]
        whole = every.group_by("msoa21cd").agg(pl.col("nation").first(), *mean)
        whole = whole.with_columns(pl.exclude("msoa21cd", "nation").fill_nan(None))
        whole = whole.with_columns(pl.col(measures).round(5).round(mode="half_away_from_zero"))
        whole = whole.join(most.drop("population"), on="msoa21cd")
        groups = {"all": None, "nation": pl.col("nation"), "type": pl.col("ruc_class")}
        columns = (*scores, *measures)
        return {
            base: {
                r["msoa21cd"]: r
                for r in whole.select(
                    "msoa21cd", "nation", *(percentile_rank(pl.col(c), by) for c in columns)
                ).iter_rows(named=True)
            }
            for base, by in groups.items()
        }

    def test_each_percentile_is_among_them(self, cities, ranked):
        codes = [c for c in ranked["all"] if c not in cities.lsoa_index][::7]
        assert len(codes) > 30
        seen = set()
        for code in codes:
            card = areas.area_profile(cities, code)
            assert card.code == code
            among = {base: rows[code] for base, rows in ranked.items()}

            def same(shown, base, column, among=among):
                assert shown == percentile(among[base][column]), (code, base, column)

            # Of a measure, the middle of the areas that are level with it (#680)
            def middle(v, base, among=among):
                shown = v.percentile + (v.level_with or 0) / 2
                assert shown == pytest.approx(min(among[base][f"n__{v.id}"], 99), abs=0.51), v.id

            same(card.overall_percentile_all, "all", "overall")
            same(card.overall_percentile_nation, "nation", "overall")
            same(card.overall_percentile_urban_rural, "type", "overall")
            for t in card.themes:
                same(t.percentile_nation, "nation", f"theme__{t.theme}")
                same(t.percentile_urban_rural, "type", f"theme__{t.theme}")
            own = cities.headline_rules.get(card.nation) == "nation"
            # The headline's: Ireland's is within Ireland
            headline = "nation" if own else "all"
            assert card.percentile_within == headline
            same(card.overall_percentile, headline, "overall")
            for t in card.themes:
                same(t.percentile, headline, f"theme__{t.theme}")
            seen.add(headline)
            for v in (*card.strengths, *card.weaknesses):
                base = "nation" if own or v.benchmark == "nation" else "all"
                middle(v, base)
        assert seen == {"nation", "all"}

    def test_no_strength_is_below_the_middle_of_them(self, cities, ranked):
        """For the whole neighbourhood: this is what was untrue in 42 of 186 towns."""
        seen = 0
        for code in [c for c in ranked["all"] if c not in cities.lsoa_index]:
            card = areas.area_profile(cities, code)
            own = cities.headline_rules.get(card.nation) == "nation"
            for listed, above in ((card.strengths, True), (card.weaknesses, False)):
                for v in listed:
                    base = "nation" if own or v.benchmark == "nation" else "all"
                    percentile = ranked[base][code][f"n__{v.id}"]
                    assert (percentile > 50) is above, (code, v.id, percentile)
                    seen += 1
        assert seen > 1_000

    def test_the_range_has_the_percentile_in_it(self, cities, ref):
        card = areas.area_profile(cities, ref)
        low, high = card.overall_percentile_range
        assert low <= card.overall_percentile_all <= high
        # As before, weights of the visitor's own have none
        own = areas.area_profile(cities, ref, theme_weights={"safety": 2})
        assert own.overall_percentile_range is None


class TestWhatIsNoNeighbourhoodIsAsBefore:
    def test_a_postcode_and_a_small_area_are_themselves(self, cities):
        for ref in ("LS6 3HN", "E01011435"):
            card = areas.area_profile(cities, ref)
            assert (card.level, card.code, card.centre_part) == ("lsoa", card.lsoa21cd, None)
            assert card.resolved_from is None

    def test_a_council_is_still_of_one_small_area_of_it(self, cities):
        card = areas.area_profile(cities, "Leeds")
        assert (card.level, card.code, card.centre_part) == ("lsoa", card.lsoa21cd, None)
        assert card.resolved_from.kind == "lad"

    def test_northern_ireland_has_small_areas_that_are_neighbourhoods(self, cities):
        code = next(c for c in cities.features["lsoa21cd"] if c.startswith("N"))
        card = areas.area_profile(cities, code)
        assert (card.level, card.code, card.centre_part) == ("lsoa", code, None)


class TestTheWayToTheSmallerArea:
    def test_it_is_one_code_away(self, cities, ref):
        card = areas.area_profile(cities, ref)
        part = areas.area_profile(cities, card.centre_part.code)
        assert (part.level, part.code) == ("lsoa", card.centre_part.code)
        assert part.msoa21cd == card.code
        assert card.centre_part.name == part.lsoa_name
        assert card.centre_part.overall == part.overall
        assert card.centre_part.themes == {t.theme: t.score for t in part.themes}

    def test_it_has_the_centre_of_the_place_that_was_asked_for(self, cities):
        """And says which place that is."""
        for ref in ("Wester Hailes, Edinburgh", "Headingley, Leeds"):
            [found, *_] = search.search_place(cities, ref)
            card = areas.area_profile(cities, ref)
            assert found.kind == "place" and found.lsoa21cd == card.centre_part.code
            assert card.centre_part.place.model_dump() == {"id": found.code, "name": found.name}

    def test_of_the_neighbourhood_itself_it_is_the_nearest_to_where_its_residents_live(
        self, cities
    ):
        """It was the one with the most residents, and called "the small area at the centre": in
        14% of them it is the farthest from that middle."""
        most_people = 0
        for code in [c for c in cities.neighbourhood_index if c not in cities.lsoa_index]:
            inside = cities.features.filter(pl.col("msoa21cd") == code)
            people = inside["population"]
            east, north = ((inside[c] * people).sum() / people.sum() for c in ("pwc_x", "pwc_y"))
            away = (inside["pwc_x"] - east) ** 2 + (inside["pwc_y"] - north) ** 2
            card = areas.area_profile(cities, code)
            assert card.centre_part.place is None
            assert card.centre_part.code == inside["lsoa21cd"][away.arg_min()], code
            most_people += people[away.arg_min()] == people.max()
        assert 0 < most_people < len(cities.neighbourhood_index) / 2

    def test_by_its_name_it_is_the_same_as_by_its_code(self, cities):
        by_name = search.resolve_area(cities, "The Calders, Edinburgh")
        assert by_name[1].kind == "msoa"
        assert by_name[0] == search.resolve_area(cities, by_name[1].code)[0]

    @pytest.mark.parametrize("place", ["Wester Hailes, Edinburgh", "Headingley, Leeds", "Roath"])
    def test_the_page_has_the_card_of_the_place_by_the_neighbourhoods_code(self, cities, place):
        """It holds that code, and with it the id of the place: Whitby's card named one small area
        in the chat and another in the Area tab."""
        card = areas.area_profile(cities, place)
        opened_for = card.centre_part.place.id if card.centre_part.place else None
        if opened_for is None:  # its centre lies beside the neighbourhood of its name
            [opened_for] = [p.code for p in search.search_place(cities, place)[:1]]
        assert areas.area_profile(cities, card.code, place=opened_for) == card
        explained = explain.explain_score(cities, card.code, place=opened_for)
        assert explained == explain.explain_score(cities, place)

    def test_a_city_has_its_centre_in_a_neighbourhood_too(self, cities):
        """Edinburgh is a council, and the search box opens the neighbourhood at its centre: its
        card led to "the small area nearest its middle"."""
        [city, *_] = search.search_place(cities, "Edinburgh")
        around = cities.features["msoa21cd"][cities.lsoa_index[city.lsoa21cd]]
        card = areas.area_profile(cities, around, place=city.code)
        assert (card.code, card.centre_part.code) == (around, city.lsoa21cd)
        assert card.centre_part.place.name == "Edinburgh"
        # The chat speaks of the council: its own scores are on this card too, and on both the
        # way to the other (#653)
        council = compare.compare_areas(cities, ["Edinburgh", "Leeds"]).areas[0]
        beside, by_name = card.resolved_from, areas.area_profile(cities, "Edinburgh")
        assert (beside.kind, beside.code, beside.name) == ("lad", "S12000036", "City of Edinburgh")
        assert (beside.overall, beside.themes) == (council.overall, council.themes)
        assert beside == by_name.resolved_from and by_name.msoa21cd == card.code
        assert areas.area_profile(cities, OTHER, place=city.code) == areas.area_profile(
            cities, OTHER
        )
        assert areas.area_profile(cities, "Edinburgh").level == "lsoa"  # by name, as before

    def test_a_place_of_somewhere_else_is_passed_over(self, cities):
        whole = areas.area_profile(cities, "S02002685")
        elsewhere = areas.area_profile(cities, OTHER).centre_part.place.id
        for place in (elsewhere, "osgb0", "", whole.code):
            assert areas.area_profile(cities, "S02002685", place=place) == whole
        here = areas.area_profile(cities, "Wester Hailes, Edinburgh").centre_part.place.id
        for ref in (whole.centre_part.code, "Leeds", "LS6"):
            assert areas.area_profile(cities, ref, place=here) == areas.area_profile(cities, ref)

    def test_it_can_be_asked_for_over_the_api(self, cities):
        from fastapi.testclient import TestClient

        from lix_api import main
        from lix_api.store import set_store

        card = areas.area_profile(cities, "Wester Hailes, Edinburgh")
        set_store(cities)
        try:
            with TestClient(main.app) as client:
                url = f"/api/v1/areas/{card.code}"
                r = client.get(url, params={"place": card.centre_part.place.id}).json()
                long = client.get(url, params={"place": "E" * 2_000})
        finally:
            set_store(None)
        assert r == json.loads(card.model_dump_json())
        assert long.status_code == 422

    def test_a_place_that_lies_beside_its_neighbourhood_has_no_centre_in_it(self, cities):
        """Alwoodley's point is in Moor Allerton, and its name is the neighbourhood's (#565). In
        Welsh and Irish the two names can differ: "The centre of Splott is in this neighbourhood"
        was said of Y Sblot, which it is not in."""
        for name, locale in (("Alwoodley", "en"), ("Splott", "en"), ("Splott", "cy")):
            [found, *_] = search.search_place(cities, name)
            card = areas.area_profile(cities, name, locale=locale)
            assert cities.own_neighbourhoods[found.code] == card.code
            assert found.lsoa21cd != card.centre_part.code
            assert card.resolved_from is None and card.centre_part.place is None
            assert (
                card.centre_part == areas.area_profile(cities, card.code, locale=locale).centre_part
            )
            page = areas.area_profile(cities, card.code, locale=locale, place=found.code)
            assert page == card

    def test_nor_where_the_neighbourhood_has_another_name_in_that_language(self, cities):
        """Y Coed Duon's point is beside the neighbourhood of Blackwood, which is Coed-duon in
        Welsh: "The centre of Y Coed Duon is in this neighbourhood" was untrue."""
        store = Store(serve_dir=cities.serve_dir)
        welsh = pl.when(pl.col("msoa_name") == "Roath").then(pl.lit("Y Rhath Isaf"))
        store.__dict__["features"] = cities.features.with_columns(
            welsh.otherwise(pl.col("msoa_name_cy")).alias("msoa_name_cy")
        )
        [roath] = [p for p, its in store.own_neighbourhoods.items() if its == "W02000396"]
        card = areas.area_profile(store, "W02000396", locale="cy", place=roath)
        assert search.resolve_area(store, card.code, roath, "cy")[1].name == "Y Rhath"
        assert card.neighbourhood == "Y Rhath Isaf" and card.resolved_from is None
        assert card.centre_part.place is None

    def test_belfast_from_the_search_box_has_the_citys_own_scores(self, cities):
        """Its centre is in a small area that is its own neighbourhood, and the card of that had
        nothing of Belfast's 62: York's and Edinburgh's had (#653)."""
        [city] = [p for p in search.search_place(cities, "Belfast") if p.place_type == "City"]
        card = areas.area_profile(cities, city.lsoa21cd, place=city.code)
        assert card == areas.area_profile(cities, "Belfast")
        named = card.resolved_from
        assert (named.kind, named.code, named.name) == ("lad", "N09000003", "Belfast")
        # A suburb there, a city elsewhere, and a small area of a larger neighbourhood have not
        [dublin] = [p for p in search.search_place(cities, "Dublin") if p.place_type == "City"]
        [suburb] = [p for p in search.search_place(cities, "Finaghy") if p.kind == "place"]
        for code, place in (
            (suburb.lsoa21cd, suburb.code), (suburb.lsoa21cd, city.code),
            (city.lsoa21cd, dublin.code), ("E01011435", city.code),
        ):  # fmt: skip
            plain = areas.area_profile(cities, code)
            assert areas.area_profile(cities, code, place=place) == plain
            assert plain.resolved_from is None

    def test_a_city_that_is_one_neighbourhood_is_not_set_beside_itself(self, cities):
        """The City of London: one council, one neighbourhood."""
        [leeds] = [p for p in search.search_place(cities, "Leeds") if p.place_type == "City"]
        centre = search.as_found(cities, leeds).neighbourhood
        assert areas.area_profile(cities, centre, place=leeds.code).resolved_from.name == "Leeds"
        store = Store(serve_dir=cities.serve_dir)
        gone = (pl.col("lad_nm") == "Leeds") & (pl.col("msoa21cd") != centre)
        store.__dict__["features"] = cities.features.filter(~gone)
        card = areas.area_profile(store, centre, place=leeds.code)
        assert card.level == "msoa" and card.resolved_from is None

    def test_a_city_has_its_own_scores_beside_a_neighbourhood_of_its_name(self, cities):
        """Lancaster's centre could be called Lancaster: the city is the council all the same."""
        [leeds] = [p for p in search.search_place(cities, "Leeds") if p.place_type == "City"]
        centre = search.as_found(cities, leeds).neighbourhood
        store = Store(serve_dir=cities.serve_dir)
        here = pl.col("msoa21cd") == centre
        store.__dict__["features"] = cities.features.with_columns(
            pl.when(here).then(pl.lit("Leeds")).otherwise("msoa_name").alias("msoa_name")
        )
        card = areas.area_profile(store, centre, place=leeds.code)
        assert card.neighbourhood == "Leeds" and card.resolved_from.kind == "lad"
        assert card.resolved_from.overall is not None

    def test_the_search_names_no_neighbourhood_that_is_the_small_area_itself(self, cities):
        """In Northern Ireland the two are one, by one code: the page opens the small area."""
        [suburb] = [p for p in search.search_place(cities, "Finaghy") if p.kind == "place"]
        assert suburb.lsoa21cd in set(cities.neighbourhoods["msoa21cd"])
        assert search.as_found(cities, suburb).neighbourhood is None

    def test_its_own_name_in_another_language_is_no_other_name(self, cities):
        """Yr Eglwys Newydd is Whitchurch, also to a page that is in Welsh."""
        card = areas.area_profile(cities, "Whitchurch, Cardiff")
        for locale, name in (("en", "Whitchurch"), ("cy", "Yr Eglwys Newydd")):
            page = areas.area_profile(
                cities, card.code, locale=locale, place=card.centre_part.place.id
            )
            assert (page.neighbourhood, page.centre_part.place.name) == (name, name)
            assert page.resolved_from is None and page.centre_part.code == card.centre_part.code


@pytest.fixture(scope="module")
def alone(cities):
    """Headingley with one small area only, as 868 neighbourhoods of Ireland are."""
    store = Store(serve_dir=cities.serve_dir)
    gone = (pl.col("msoa21cd") == "E02002373") & (pl.col("lsoa21cd") != "E01011435")
    store.__dict__["features"] = cities.features.filter(~gone)
    return store


class TestOneThatIsNoLargerThanASmallArea:
    """ "Look closer" led from Rathclooney (better than 69%) to the same ground (33%)."""

    def test_it_has_nothing_smaller_in_it(self, alone):
        for ref in ("E02002373", "Headingley, Leeds"):
            card, why = areas.area_profile(alone, ref), explain.explain_score(alone, ref)
            assert (card.level, card.code, card.neighbourhood_parts) == ("msoa", "E02002373", 1)
            assert card.centre_part is None and why.centre_part is None
            assert (card.lsoa21cd, card.lsoa_name) == ("E01011435", "Leeds 044A")

    def test_every_card_says_how_many_it_has(self, alone, cities):
        assert areas.area_profile(alone, "E01011435").neighbourhood_parts == 1
        inside = cities.features.filter(pl.col("msoa21cd") == "E02002373").height
        for ref in ("E01011435", "Headingley, Leeds"):
            assert areas.area_profile(cities, ref).neighbourhood_parts == inside > 1

    def test_the_model_reads_it_as_any_other(self, alone):
        for tool, ask in (
            ("get_area_profile", areas.area_profile), ("explain_score", explain.explain_score),
        ):  # fmt: skip
            read = as_read(tool, ask(alone, "Headingley, Leeds"), alone, earlier=False)
            assert next(iter(read)) == "code" and read["code"] == "E02002373"
            assert not {"centre_part", "small_area_code", "lsoa_name", "msoa21cd"} & read.keys()
            assert as_read(tool, read, alone, earlier=False) == read

    def test_it_is_a_card_of_the_conversation(self, alone):
        from lix_api.agent.cards import _card

        card = areas.area_profile(alone, "Headingley, Leeds")
        found = _card(card.model_dump_json(), "Headingley, Leeds")
        assert (found.larger, found.small_area, found.part) == ("E02002373",) * 3

    def test_the_evals_read_it_as_the_whole(self, alone):
        from evals.evaluators import card_codes

        card = areas.area_profile(alone, "Headingley, Leeds")
        for form in (json.loads(card.model_dump_json()), as_read("get_area_profile", card, alone)):
            assert card_codes(form) == ("E02002373", "E02002373")


class TestAMeasureThatSomeOfItsPeopleLack:
    """A comparison says so of a neighbourhood with the share (#536). "Left out, no data here" on
    its card would be untrue: there is a figure, of the others."""

    @pytest.fixture
    def gap(self, cities):
        """Headingley with no GP distance for one of its small areas."""
        inside = cities.features.filter(pl.col("msoa_name") == "Headingley")
        one = inside["lsoa21cd"][0]
        store = Store(serve_dir=cities.serve_dir)
        gone = pl.when(pl.col("lsoa21cd") != one)
        store.__dict__["features"] = cities.features.with_columns(
            gone.then(pl.col(c)).alias(c) for c in ("raw__gp_distance", "n__gp_distance")
        )
        return store, one, inside["population"][0] / inside["population"].sum()

    @pytest.mark.parametrize(
        "tool, ask",
        [("get_area_profile", areas.area_profile), ("explain_score", explain.explain_score)],
    )
    def test_is_named_with_their_share(self, gap, tool, ask):
        store, one, share = gap
        card = ask(store, "Headingley, Leeds")
        themes = card.themes if tool == "get_area_profile" else card.contributions
        [health] = [t for t in themes if t.theme == "health"]
        assert health.left_out == [] and set(health.left_out_in_part) == {"gp_distance"}
        assert health.left_out_in_part["gp_distance"] == pytest.approx(share, abs=0.006)
        read = as_read(tool, card, store, earlier=False)
        label = store.indicators["gp_distance"].label
        assert f"without {label} for {share:.0%} of its residents" in read["left_out"]
        # Of the small area itself it is the whole, as before
        themes = getattr(
            ask(store, one), "themes" if tool == "get_area_profile" else "contributions"
        )
        [health] = [t for t in themes if t.theme == "health"]
        assert (health.left_out, health.left_out_in_part) == (["gp_distance"], {})


class TestWhatItSaysOfItsFigures:
    """What holds for most of its residents."""

    def tier(self, **columns):
        rows = {
            "msoa21cd": ["M1", "M1", "M2"],
            "msoa_name": ["One", "One", "Two"],
            "nation": ["E"] * 3,
            "population": [3_000, 1_000, 2_000],
            "ruc_class": ["rural", "urban", "urban"],
            "urban": [False, True, True],
            **{c: [0.0, 1.0, 2.0] for c in ("pwc_lat", "pwc_lon")},
            **{c: [0.0, 1.0, 2.0] for c in ("bbox_w", "bbox_s", "bbox_e", "bbox_n")},
            **columns,
        }
        return {r["msoa21cd"]: r for r in neighbourhoods(pl.DataFrame(rows)).iter_rows(named=True)}

    def test_an_estimate_is_one_where_most_people_live_with_it(self):
        raw = {"raw__x": [1.0, 2.0, 3.0]}
        rows = self.tier(**raw, q__x=["imputed", "ok", "ok"])
        assert [rows[m]["q__x"] for m in ("M1", "M2")] == ["imputed", "ok"]
        rows = self.tier(**raw, q__x=["ok", "imputed", "imputed"])
        assert [rows[m]["q__x"] for m in ("M1", "M2")] == ["ok", "imputed"]

    @pytest.mark.parametrize("level", ["low_n", "capped", "broadcast_lad"])
    def test_so_is_what_else_is_said_of_a_figure(self, level):
        rows = self.tier(raw__x=[1.0, 2.0, 3.0], q__x=[level, "ok", "ok"])
        assert [rows[m]["q__x"] for m in ("M1", "M2")] == [level, "ok"]

    def test_crime_in_ireland_is_of_a_wider_area(self):
        """A rate is of a Garda sub-district, which most often holds several neighbourhoods. In
        Britain a rate that was copied down is the neighbourhood's own."""
        copied = {"raw__crime_theft": [1.0] * 3, "q__crime_theft": ["broadcast_msoa"] * 3}
        for nation, said in (("I", "broadcast_msoa"), ("E", "ok")):
            rows = self.tier(**{**copied, "nation": [nation] * 3})
            assert {rows[m]["q__crime_theft"] for m in ("M1", "M2")} == {said}
        other = {"raw__imd": [1.0] * 3, "q__imd": ["broadcast_msoa"] * 3}
        assert self.tier(**other, nation=["I"] * 3)["M1"]["q__imd"] == "ok"

    def test_and_its_card_says_so(self, cities):
        card = areas.area_profile(cities, "Rathmines, Dublin")
        small = areas.area_profile(cities, card.centre_part.code)
        for of in (card, small):
            [theft] = [v for c in explain.explain_score(cities, of.code).contributions
                       for v in c.indicators if v.id == "crime_theft"]  # fmt: skip
            assert theft.quality == "broadcast_msoa", of.level

    def test_a_figure_that_was_its_own_is_no_copy_here(self):
        rows = self.tier(raw__x=[1.0, 1.0, 3.0], q__x=["broadcast_msoa", "broadcast_msoa", "ok"])
        assert rows["M1"]["q__x"] == "ok"

    def test_no_figure_at_all(self):
        rows = self.tier(raw__x=[None, None, 3.0], q__x=["not_available", "not_available", "ok"])
        assert (rows["M1"]["raw__x"], rows["M1"]["q__x"]) == (None, "not_available")
        rows = self.tier(raw__x=[None, None, 3.0], q__x=["missing", "missing", "ok"])
        assert rows["M1"]["q__x"] == "missing"

    def test_urban_or_rural_by_where_most_live(self):
        rows = self.tier()
        assert (rows["M1"]["ruc_class"], rows["M1"]["urban"]) == ("rural", False)
        assert (rows["M1"]["population"], rows["M1"]["pwc_lat"]) == (4_000, 0.25)
        assert [rows["M1"][c] for c in ("bbox_w", "bbox_e")] == [0, 1]

    def test_and_not_by_the_largest_of_the_finer_classes(self):
        """Bromyard & Bishop's Frome: 4,815 residents in the one class of towns, and 6,250 in the
        two of the country. It was compared with towns (#651)."""
        finer = {
            "ruc21cd": ["RLN1", "RSF1", "RSN1"],
            "ruc21nm": ["Larger rural", "Smaller, further", "Smaller, nearer"],
        }
        rows = self.tier(
            msoa21cd=["M1"] * 3, msoa_name=["One"] * 3, population=[4_815, 1_489, 4_761],
            ruc_class=["town", "rural", "rural"], **finer,
        )  # fmt: skip
        assert [rows["M1"][c] for c in ("ruc_class", "ruc21nm")] == ["rural", "Smaller, nearer"]

    @pytest.mark.parametrize("kinds", [["rural", "urban"], ["urban", "rural"]])
    def test_of_two_equal_halves_it_is_the_first_by_its_letters(self, kinds):
        """Whichever small area comes first: the page, which colours by the class, has it so
        (``neighbourhoodsIn``)."""
        rows = self.tier(
            population=[1_500, 1_500, 2_000], ruc_class=[*kinds, "urban"],
            urban=[k == "urban" for k in [*kinds, "urban"]],
        )  # fmt: skip
        assert (rows["M1"]["ruc_class"], rows["M1"]["urban"]) == ("rural", False)


class TestANeighbourhoodIsNoSmallArea:
    """The index has 62,833 small areas, and the assistant and the API called them neighbourhoods,
    which are the larger areas that they lie in (#651)."""

    def test_the_assistant_counts_small_areas(self, cities):
        from lix_api.agent.agent import INSTRUCTIONS, coverage_note

        small, whole = cities.features.height, cities.neighbourhoods.height
        assert small > whole
        first, *_, last = coverage_note(cities).split(". ")
        # The kinds without a number, and the numbers as the last sentence
        assert first.endswith("(neighbourhoods, and the small areas in them)")
        assert not re.search(r"\d", first)
        assert last == f"Asked how many: {whole:,} neighbourhoods, made of {small:,} small areas."
        assert "every scored neighbourhood" not in INSTRUCTIONS

    def test_the_count_comes_last_after_what_is_not_covered(self, store):
        from lix_api.agent.agent import coverage_note

        missing, last = coverage_note(store).split(" Not covered: ")[1].rsplit(". ", 1)
        assert "Northern Ireland" in missing and last.startswith("Asked how many: ")

    def test_a_pack_without_neighbourhoods_has_one_kind(self, cities, monkeypatch):
        from lix_api.agent.agent import coverage_note

        none = cities.features.with_columns(msoa21cd=pl.lit(None, pl.String))
        monkeypatch.setattr(cities, "features", none)
        note = coverage_note(cities)
        assert "neighbourhoods" not in note and "(small areas)." in note
        assert note.endswith(f"Asked how many: {none.height:,} small areas.")

    def test_a_percentile_is_among_the_areas_of_its_kind(self):
        """Of a card that is a small area's or a whole neighbourhood's."""
        for model in (AreaProfile, ThemeScore):
            for name, field in model.model_fields.items():
                if "percentile" in name and (says := field.description):
                    among = says.replace("(small areas, or neighbourhoods", "")
                    assert "neighbourhood" not in among, name
        for name in ("overall_percentile_all", "overall_percentile_nation"):
            assert "areas of its kind" in AreaProfile.model_fields[name].description

    def test_a_level_has_one_name_in_every_tool(self):
        from lix_api.mcp_server import rank_areas

        says = " ".join(rank_areas.__doc__.split())
        assert "lsoa (small area), msoa (neighbourhood, the default)" in says


class TestTheModelReadsIt:
    @pytest.mark.parametrize("tool", ["get_area_profile", "explain_score"])
    @pytest.mark.parametrize("base", [None, "nation", "urban_rural"])
    def test_by_what_the_page_compares_with(self, cities, tool, base):
        card = areas.area_profile(cities, "Headingley, Leeds")
        why = explain.explain_score(cities, "Headingley, Leeds")
        result = card if tool == "get_area_profile" else why
        read = as_read(tool, result, cities, earlier=False, base=base)
        shown = card.overall_percentile
        if base:
            shown = getattr(card, f"overall_percentile_{base}")
        assert read["overall_percentile"] == shown
        if base == "urban_rural" and tool == "explain_score":
            kind = cities.neighbourhoods["ruc21nm"][cities.neighbourhood_index[card.code]]
            assert read["percentile_within"] == f"areas of the same type: {kind}"

    def test_by_the_type_of_the_whole_and_not_of_its_middle(self, cities):
        """Of one in which the two differ."""
        kind = dict(zip(cities.features["lsoa21cd"], cities.features["ruc21nm"], strict=True))
        whole = zip(
            cities.neighbourhoods["msoa21cd"], cities.neighbourhoods["ruc21nm"], strict=True
        )
        seen = 0
        for code, of_most in whole:
            why = explain.explain_score(cities, code) if code not in cities.lsoa_index else None
            if why is None or kind[why.centre_part.code] == of_most:
                continue
            read = as_read("explain_score", why, cities, earlier=False, base="urban_rural")
            assert read["percentile_within"] == f"areas of the same type: {of_most}"
            seen += 1
        assert seen

    def test_one_part_of_a_town_is_still_said(self, cities, monkeypatch):
        card = areas.area_profile(cities, "Headingley, Leeds")
        parts = {card.code: ("Headingley", ["Headingley North", "Headingley South"])}
        monkeypatch.setitem(cities.__dict__, "town_parts", parts)
        read = as_read("get_area_profile", card, cities, earlier=False)
        assert read["one_part_of_a_town"].startswith("Headingley is only one part of Headingley,")

    def test_an_old_result_is_read_as_it_was(self, cities):
        """A saved chat has results without the new fields: of one small area, with the
        neighbourhood's own score beside it."""
        small = areas.area_profile(cities, "E01011435")
        why = explain.explain_score(cities, "E01011435")
        named = {"kind": "msoa", "code": small.msoa21cd, "name": "Headingley", "overall": 68.5,
                 "asked_for": None, "themes": {"safety": 50.0}, "median_price": None}  # fmt: skip
        for tool, now in (("get_area_profile", small), ("explain_score", why)):
            new = ("level", "code", "centre_part")
            old = {k: v for k, v in json.loads(now.model_dump_json()).items() if k not in new}
            read = as_read(tool, json.dumps(old | {"resolved_from": named}), cities)
            assert read["code"] == small.msoa21cd and read["small_area_code"] == "E01011435"
            assert read["resolved_from"]["overall"] == 68.5 and read["overall"] == small.overall
            assert read.get("centre_part") is None
