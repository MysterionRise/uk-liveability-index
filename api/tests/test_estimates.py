"""A figure of a larger area is an estimate where more than half of its residents live in small
areas that have one (#598). One small area of a hundred made it one: every council of Scotland had
its recorded crime called an estimate, for the 496 of 7,392 zones whose count is withheld. A
ranking said nothing of estimates, Greater Manchester's crime included."""

from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import polars as pl
import pytest
from pydantic_ai.ui import StateDeps

from lix_api.agent import agent as assistant
from lix_api.agent.brief import as_read, brief_ranking
from lix_api.agent.state import LiveabilityState
from lix_api.models import RankResult
from lix_api.services import areas, compare, ranking
from lix_api.store import Store, set_store
from lix_core.paths import get_project_root

VIOLENCE = "indicator:crime_violence"


@pytest.fixture(scope="module")
def cities():
    """The committed six-city pack: every nation, with its real figures."""
    return Store(serve_dir=get_project_root() / "fixtures" / "demo" / "serve")


@pytest.fixture
def estimated_in(cities, monkeypatch):
    """Violent crime is an estimate in the small areas given, as in Greater Manchester."""

    def mark(where: pl.Expr) -> Store:
        flag = pl.when(where).then(pl.lit("imputed")).otherwise("q__crime_violence")
        for table in ("features", "base_features"):
            marked = getattr(cities, table).with_columns(flag.alias("q__crime_violence"))
            monkeypatch.setattr(cities, table, marked)
        return cities

    return mark


def of_leeds(cities, share: float) -> pl.Expr:
    """Small areas of Leeds in which just that share of its residents lives, or a little less."""
    leeds = cities.features.filter(pl.col("lad_nm") == "Leeds").sort("population")
    known = leeds["population"].cum_sum() <= share * leeds["population"].sum()
    return pl.col("lsoa21cd").is_in(leeds.filter(known)["lsoa21cd"].to_list())


class TestAComparison:
    @pytest.mark.parametrize(("share", "marked"), [(0.01, False), (0.5, False), (0.52, True)])
    def test_a_council_goes_by_most_of_its_residents(self, cities, estimated_in, share, marked):
        store = estimated_in(of_leeds(cities, share))
        r = compare.compare_areas(store, ["Leeds", "Brighton and Hove"])
        assert ("crime_violence" in r.estimated) is marked
        assert ("Estimates, not counts" in (r.note or "")) is marked
        assert ("Estimates, not counts" in as_read("compare_areas", r, store).get("note", "")) is (
            marked
        )

    def test_it_is_the_residents_that_count_and_not_the_areas(self, cities, estimated_in):
        """The smallest half of the small areas have less than half of the people."""
        leeds = cities.features.filter(pl.col("lad_nm") == "Leeds").sort("population")
        small = leeds.head(leeds.height // 2 + 1)["lsoa21cd"].to_list()
        store = estimated_in(pl.col("lsoa21cd").is_in(small))
        assert compare.compare_areas(store, ["Leeds", "Brighton and Hove"]).estimated == {}

    def test_an_estimate_throughout_is_said_everywhere(self, estimated_in):
        store = estimated_in(pl.col("lad_nm") == "Leeds")
        r = compare.compare_areas(store, ["Leeds", "Brighton and Hove"])
        assert r.estimated == {"crime_violence": ["E08000035"]}
        said = "Estimates, not counts: Violent and sexual offences in Leeds. Say so where you give"
        assert said in r.note and said in as_read("compare_areas", r, store)["note"]


class TestARanking:
    def test_each_level_goes_by_the_same_rule(self, estimated_in):
        """A neighbourhood is marked in the list where it is marked in a comparison, and a small
        area where its own card says it."""
        store = estimated_in(pl.col("lsoa21cd").str.contains("[02468]$"))
        listed = ranking.rank_areas(
            store, within="Leeds", level="msoa", sort_by=VIOLENCE, limit=200
        ).results
        assert {bool(a.estimated) for a in listed} == {True, False}
        some = [a for a in listed if a.estimated][:2] + [a for a in listed if not a.estimated][:2]
        compared = compare.compare_areas(store, [a.code for a in some])
        assert compared.estimated["crime_violence"] == [a.code for a in some if a.estimated]
        for a in ranking.rank_areas(store, within="Leeds", sort_by=VIOLENCE, limit=6).results:
            card = areas.area_profile(store, a.code)
            assert (a.estimated == [VIOLENCE]) is ("imputed" in card.flag_codes)

    def test_the_assistant_reads_it_beside_the_figure_and_in_the_note(self, estimated_in):
        set_store(estimated_in(pl.col("msoa_name") == "Headingley"))
        try:
            ctx = SimpleNamespace(deps=StateDeps(LiveabilityState()))
            whole = assistant.rank_areas(
                ctx, within="Leeds", sort_by=VIOLENCE, direction="worst", limit=20,
                also_show=["station_distance"],
            ).return_value  # fmt: skip
            other = assistant.rank_areas(ctx, within="Headingley", radius_km=3, limit=4,
                                         also_show=["crime_violence"]).return_value  # fmt: skip
        finally:
            set_store(None)
        read = brief_ranking(whole)
        words = {r["name"]: r["measures"] for r in read["results"]}
        marked = [n for n, m in words.items() if m["crime_violence"].endswith(", an estimate")]
        assert (
            marked
            == [a.name for a in whole.results if a.estimated]
            == (["Headingley"] if "Headingley" in words else [])
        )
        assert not any("estimate" in m["station_distance"] for m in words.values())
        assert "estimated" not in read["results"][0]
        [here] = [a for a in other.results if a.name == "Headingley"] or [None]
        assert here is None or here.estimated == [VIOLENCE]

    def test_the_first_of_the_list_too(self, estimated_in):
        """The head names who has the least crime: where that is no count, it says so."""
        store = estimated_in(pl.col("lad_nm") == "Leeds")
        for city, said in (("Leeds", True), ("Brighton and Hove", False)):
            r = ranking.rank_areas(store, city, level="msoa", limit=5, also_show=["crime_violence"])
            [head] = brief_ranking(r, store)["measures"].values()
            assert " on this list: " in head
            assert head.endswith(", an estimate") is said

    def test_the_note_counts_them(self, estimated_in):
        store = estimated_in(pl.col("msoa_name") == "Headingley")
        code = store.features.filter(pl.col("msoa_name") == "Headingley")["msoa21cd"][0]
        one = ranking.rank_areas(store, within=code, level="msoa", also_show=["crime_violence"])
        assert "Violent and sexual offences in every area listed. Say so" in one.note
        every = ranking.rank_areas(
            store, within="Leeds", level="msoa", also_show=["crime_violence"], limit=200
        )
        assert f"offences in 1 of the {len(every.results)} areas listed. Say so" in every.note

    def test_a_near_miss_has_it_too(self, estimated_in):
        store = estimated_in(pl.col("lad_nm") == "Leeds")
        limit = [{"measure": "crime_violence", "at_most": 0.1}]
        r = ranking.rank_areas(store, within="Leeds", level="msoa", conditions=limit)
        assert not r.results and all(n.estimated == [VIOLENCE] for n in r.near_misses)
        assert "Violent and sexual offences in every area listed" in r.note
        assert all(n.endswith(", an estimate") for n in brief_ranking(r)["near_misses"])

    def test_counts_are_not_called_estimates(self, cities):
        r = ranking.rank_areas(cities, within="Leeds", level="msoa", sort_by=VIOLENCE,
                               conditions=[{"measure": "station_distance"}])  # fmt: skip
        assert not any(a.estimated for a in r.results)
        assert "stimate" not in (r.note or "") + str(brief_ranking(r))

    def test_a_page_of_the_version_before_is_still_read(self, cities):
        """The page sends a ranking back, and one from before has no such field."""
        r = ranking.rank_areas(cities, within="Leeds", level="msoa", sort_by=VIOLENCE, limit=3)
        old = r.model_dump(mode="json")
        for row in old["results"]:
            del row["estimated"]
        assert brief_ranking(old) == brief_ranking(RankResult.model_validate(old))

    def test_many_ask_at_once(self, estimated_in):
        store = estimated_in(pl.col("lsoa21cd").str.contains("[02468]$"))

        def ask(level):
            r = ranking.rank_areas(store, within="Leeds", level=level, sort_by=VIOLENCE, limit=50)
            return [(a.code, a.estimated) for a in r.results]

        alone = {level: ask(level) for level in ("lsoa", "msoa", "lad")}
        with ThreadPoolExecutor(24) as pool:
            many = list(pool.map(lambda level: (level, ask(level)), [*alone] * 8))
        assert all(got == alone[level] for level, got in many)
