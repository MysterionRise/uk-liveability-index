"""A neighbourhood has a card of its own (#256). Who asked for Headingley got one small area of it:
in 42 of 186 towns the card named a strength or a weak spot that is on the other side of the middle
for the whole neighbourhood, and the comparison beside it had other figures."""

import json
from pathlib import Path

import polars as pl
import pytest

from lix_api.agent.brief import as_read
from lix_api.services import areas, compare, explain, ranking, search
from lix_api.services.scoring import percentile, resolve_weights, scores_for
from lix_api.services.whole import neighbourhoods
from lix_api.store import Store
from lix_core.scoring import percentile_rank

ROOT = Path(__file__).resolve().parents[2]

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

    def test_it_is_all_of_its_people(self, cities, ref):
        card = areas.area_profile(cities, ref)
        inside = cities.features.filter(pl.col("msoa21cd") == card.code)
        assert inside.height > 1 and card.population == inside["population"].sum()
        assert card.bbox == areas.box_of(cities, [card.code])


class TestItIsComparedWithTheOtherNeighbourhoods:
    @pytest.fixture(scope="class")
    def ranked(self, cities):
        """Each neighbourhood's percentiles, worked out here for all of them at once."""
        _, themes, multipliers = resolve_weights(cities)
        small = scores_for(cities, themes, multipliers)
        scores = ["overall", *(f"theme__{t}" for t in cities.themes)]
        measures = [f"n__{i.id}" for i in cities.scored]
        own = ["msoa21cd", "population", "nation", "ruc21cd", "ruc_class"]
        people = pl.col("population")
        every = pl.concat(
            [cities.features.select(*own, *measures), small.select(scores)], how="horizontal"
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
        for code in codes:
            card = areas.area_profile(cities, code)
            assert card.code == code
            among = {base: rows[code] for base, rows in ranked.items()}

            def same(shown, base, column, among=among):
                assert shown == percentile(among[base][column]), (code, base, column)

            same(card.overall_percentile_all, "all", "overall")
            same(card.overall_percentile_nation, "nation", "overall")
            same(card.overall_percentile_urban_rural, "type", "overall")
            for t in card.themes:
                same(t.percentile_nation, "nation", f"theme__{t.theme}")
                same(t.percentile_urban_rural, "type", f"theme__{t.theme}")
            own = cities.headline_rules.get(card.nation) == "nation"
            for v in (*card.strengths, *card.weaknesses):
                base = "nation" if own or v.benchmark == "nation" else "all"
                same(v.percentile, base, f"n__{v.id}")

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

    def test_it_is_in_the_middle_of_the_place_that_was_asked_for(self, cities):
        """Not of the neighbourhood, where the two differ."""
        place, whole = (
            areas.area_profile(cities, ref) for ref in ("Wester Hailes, Edinburgh", "S02002685")
        )
        assert place.centre_part.code != whole.centre_part.code
        assert place.code == whole.code and place.overall == whole.overall
        assert place.resolved_from.name == "Wester Hailes"

    def test_the_page_asks_for_the_one_that_a_village_is_in(self, cities):
        """It holds the neighbourhood's code, and knows the small area from the search."""
        place = areas.area_profile(cities, "Wester Hailes, Edinburgh")
        whole = areas.area_profile(cities, place.code, part=place.centre_part.code)
        assert whole.centre_part == place.centre_part
        assert (whole.lsoa21cd, whole.lsoa_name) == (place.lsoa21cd, place.lsoa_name)
        assert whole.overall == place.overall and whole.resolved_from is None

    def test_a_small_area_of_somewhere_else_is_passed_over(self, cities):
        whole = areas.area_profile(cities, "S02002685")
        elsewhere = areas.area_profile(cities, OTHER).centre_part.code
        for part in (elsewhere, "E01999999", "", whole.code):
            assert areas.area_profile(cities, "S02002685", part=part) == whole
        small = whole.centre_part.code
        assert areas.area_profile(cities, small, part=elsewhere).lsoa21cd == small

    def test_it_can_be_asked_for_over_the_api(self, cities):
        from fastapi.testclient import TestClient

        from lix_api import main
        from lix_api.store import set_store

        place = areas.area_profile(cities, "Wester Hailes, Edinburgh")
        set_store(cities)
        try:
            with TestClient(main.app) as client:
                url = f"/api/v1/areas/{place.code}"
                r = client.get(url, params={"part": place.centre_part.code}).json()
                long = client.get(url, params={"part": "E" * 2_000})
        finally:
            set_store(None)
        assert r["centre_part"]["code"] == place.centre_part.code
        assert long.status_code == 422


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

