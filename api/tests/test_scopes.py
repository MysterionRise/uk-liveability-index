"""What a ranking's "within" covers when the words are more than one area, or an area that the
data has no border for (#466): each was one of the two, or the nearest name to it, and nothing
said so.

On a small country of real councils, two neighbourhoods each unless their names matter."""

import json
from pathlib import Path
from types import SimpleNamespace

import polars as pl
import pytest
from fastapi.testclient import TestClient
from pydantic_ai import ModelRetry
from pydantic_ai.ui import StateDeps

from lix_api.agent import agent as assistant
from lix_api.agent.state import LiveabilityState
from lix_api.services import compare, ranking, search
from lix_api.services.text import fold
from lix_api.store import Store, to_bng

# council, code, county, region, neighbourhoods
COUNCILS = [
    ("Leeds", "E08000035", "West Yorkshire", "Yorkshire and The Humber",
     ["Leeds City Centre", "Headingley"]),
    ("Bradford", "E08000032", "West Yorkshire", "Yorkshire and The Humber", []),
    ("York", "E06000014", "North Yorkshire", "Yorkshire and The Humber", []),
    ("Kingston upon Hull, City of", "E06000010", "East Riding of Yorkshire",
     "Yorkshire and The Humber", []),
    ("Maidstone", "E07000110", "Kent", "South East", ["Ash & Wingham", "St Paul's East"]),
    ("Medway", "E06000035", "Kent", "South East", []),
    ("Swale", "E07000113", "Kent", "South East", ["Sheppey East", "Faversham"]),
    ("Brighton and Hove", "E06000043", "East Sussex", "South East", []),
    ("Hackney", "E09000012", "Greater London", "London", []),
    ("Islington", "E09000019", "Greater London", "London", []),
    ("Camden", "E09000007", "Greater London", "London", []),
    ("Lewisham", "E09000023", "Greater London", "London", []),
    ("Southwark", "E09000028", "Greater London", "London", []),
    ("North Lincolnshire", "E06000013", "Lincolnshire", "Yorkshire and The Humber", []),
    ("Lincoln", "E07000138", "Lincolnshire", "East Midlands", []),
    ("Bath and North East Somerset", "E06000022", "Somerset", "South West", []),
    ("Bristol, City of", "E06000023", "Bristol", "South West", []),
    ("North Somerset", "E06000024", "Somerset", "South West", []),
    ("South Gloucestershire", "E06000025", "Gloucestershire", "South West", []),
    ("Stroud", "E07000082", "Gloucestershire", "South West", []),
    ("Gateshead", "E08000037", "Tyne and Wear", "North East", []),
    ("Newcastle upon Tyne", "E08000021", "Tyne and Wear", "North East", []),
    ("North Tyneside", "E08000022", "Tyne and Wear", "North East", []),
    ("South Tyneside", "E08000023", "Tyne and Wear", "North East", []),
    ("Sunderland", "E08000024", "Tyne and Wear", "North East", []),
    ("Westmorland and Furness", "E06000064", "Cumbria", "North West", []),
    ("Cumberland", "E06000063", "Cumbria", "North West", []),
    ("Isle of Anglesey", "W06000001", "Gwynedd", "Wales", []),
    ("Blaenau Gwent", "W06000019", "Gwent", "Wales", []),
    ("Caerphilly", "W06000018", "Gwent", "Wales", []),
    ("Merthyr Tydfil", "W06000024", "Mid Glamorgan", "Wales", []),
    ("Rhondda Cynon Taf", "W06000016", "Mid Glamorgan", "Wales", []),
    ("Torfaen", "W06000020", "Gwent", "Wales", []),
    ("Cardiff", "W06000015", "South Glamorgan", "Wales", []),
    ("Highland", "S12000017", "Inverness-shire", "Scotland",
     ["Skye North East", "Skye North West", "Skye South", "Lochaber"]),
    ("Na h-Eileanan Siar", "S12000013", "Western Isles", "Scotland",
     ["Northwest Lewis", "South Lewis", "Barra and South Uist"]),
    ("North Ayrshire", "S12000021", "Ayrshire and Arran", "Scotland", ["Arran", "Irvine"]),
    ("Argyll and Bute", "S12000035", "Argyll and Bute", "Scotland",
     ["Coll, Mull and Tiree", "Oban"]),
    ("Dundee City", "S12000042", "City of Dundee", "Scotland", []),
    ("Angus", "S12000041", "Angus", "Scotland", []),
    ("Perth and Kinross", "S12000048", "Perth and Kinross", "Scotland", []),
    ("City of Edinburgh", "S12000036", "City of Edinburgh", "Scotland", []),
    ("Mid Ulster", "N09000009", None, "Northern Ireland", ["Mid Tyrone A"]),
    ("Antrim and Newtownabbey", "N09000001", None, "Northern Ireland", []),
    ("Dublin City", "I06000007", "Dublin", "Ireland", []),
    ("Fingal", "I06000009", "Dublin", "Ireland", ["Airport", "Swords"]),
    ("Cavan", "I06000002", "Cavan", "Ireland", []),
    ("Donegal", "I06000006", "Donegal", "Ireland", []),
    ("Monaghan", "I06000021", "Monaghan", "Ireland", []),
    ("Clare", "I06000003", "Clare", "Ireland", []),
    ("Cork City", "I06000004", "Cork", "Ireland", []),
    ("Cork County", "I06000005", "Cork", "Ireland", []),
    ("Kerry", "I06000012", "Kerry", "Ireland", []),
    ("Limerick", "I06000017", "Limerick", "Ireland", []),
    ("Tipperary", "I06000025", "Tipperary", "Ireland", []),
    ("Waterford", "I06000026", "Waterford", "Ireland", []),
]  # fmt: skip
# The names that the scopes were taken for, and those that people join and shorten
PLACES = [
    ("Leeds", "City", "Leeds"), ("Headingley", "Suburban Area", "Leeds"),
    ("Hyde Park", "Suburban Area", "Leeds"), ("Bath", "City", "Bath and North East Somerset"),
    ("Newcastle upon Tyne", "City", "Newcastle upon Tyne"), ("Dublin", "City", "Dublin City"),
    ("Edinburgh", "City", "City of Edinburgh"), ("London", "City", "Southwark"),
    ("Mullingar", "Town", "Cavan"), ("Ayside", "Hamlet", "Westmorland and Furness"),
    ("Avon", "Hamlet", "Stroud"), ("Munster", "Hamlet", "Monaghan"),
    ("Valley", "Village", "Isle of Anglesey"), ("North Lees", "Suburban Area", "Bradford"),
    ("Ireland", "Hamlet", "Leeds"), ("Portree", "Town", "Highland"),
    ("Westmoreland", "Suburban Area", "Bath and North East Somerset"),
    ("Coll", "Hamlet", "Argyll and Bute"),
    ("Antrim", "Town", "Antrim and Newtownabbey"), ("St Paul's", "Suburban Area", "Maidstone"),
    ("Sutton", "Town", "Islington"),
]  # fmt: skip


@pytest.fixture(scope="module")
def country(serve_dir, tmp_path_factory) -> Store:
    path = tmp_path_factory.mktemp("country")
    manifest = json.loads((serve_dir / "manifest.json").read_text())
    manifest["geography"]["active"] = ["E", "W", "S", "N", "I"]
    (path / "manifest.json").write_text(json.dumps(manifest))
    nations = {code: n["name"] for code, n in manifest["geography"]["nations"].items()}
    rows = []
    for n, (council, code, county, region, names) in enumerate(COUNCILS):
        for i, name in enumerate(names or [f"{council} One", f"{council} Two"]):
            lat, lon = 50.5 + n * 0.2, -4.0 + i * 0.02
            x, y = to_bng(lon, lat)
            rows.append({
                "lsoa21cd": f"{code[0]}01{n:03d}{i:03d}", "lsoa21nm": f"{council} {i + 1:03d}",
                "msoa21cd": f"{code[0]}02{n:03d}{i:03d}", "msoa_name": name, "lad_cd": code,
                "lad_nm": council, "rgn_cd": f"{code[0]}12-{region}", "rgn_nm": region,
                "nation": code[0], "ctry_cd": f"{code[0]}92000000", "county": county,
                "nation_name": nations[code[0]], "population": 1500,
                "pwc_lat": lat, "pwc_lon": lon, "pwc_x": x, "pwc_y": y,
                "bbox_w": lon - 0.01, "bbox_e": lon + 0.01, "bbox_s": lat - 0.01,
                "bbox_n": lat + 0.01,
            })  # fmt: skip
    features = pl.DataFrame(rows, infer_schema_length=None)
    features.write_parquet(path / "lsoa_features.parquet")
    box = [pl.col("bbox_w").min(), pl.col("bbox_s").min(), pl.col("bbox_e").max(),
           pl.col("bbox_n").max()]  # fmt: skip
    levels = [
        features.filter(pl.col("nation") == "E" if level == "region" else pl.lit(True))
        .group_by(code, maintain_order=True)
        .agg(pl.col(name).first().alias("name"), pl.col("lad_nm", "nation").first(), *box)
        .rename({code: "code"})
        .with_columns(level=pl.lit(level))
        for level, code, name in (
            ("msoa", "msoa21cd", "msoa_name"), ("lad", "lad_cd", "lad_nm"),
            ("region", "rgn_cd", "rgn_nm"), ("nation", "ctry_cd", "nation_name"),
        )
    ]  # fmt: skip
    called = {"Cardiff": "Caerdydd", "Na h-Eileanan Siar": "Na h-Eileanan an Iar"}
    other = pl.col("name").replace_strict(called, default=None)
    pl.concat(levels, how="diagonal_relaxed").with_columns(
        name_cy=pl.when(pl.col("nation") == "W").then(other),
        name_gd=pl.when(pl.col("nation") == "S").then(other),
    ).write_parquet(path / "areas.parquet")
    home = {r["lad_nm"]: r for r in reversed(rows)}
    pl.DataFrame([
        {"place_id": f"p{k}", "name": name, "place_type": kind, "local_authority": council,
         "lsoa21cd": home[council]["lsoa21cd"], "lat": home[council]["pwc_lat"],
         "lon": home[council]["pwc_lon"], "postcode_district": None}
        for k, (name, kind, council) in enumerate(PLACES)
    ]).write_parquet(path / "places.parquet")  # fmt: skip
    pl.DataFrame({"poi_id": [], "category": [], "name": [], "x": [], "y": [], "detail": []}).cast(
        {"poi_id": pl.String, "category": pl.String, "name": pl.String, "x": pl.Float64,
         "y": pl.Float64, "detail": pl.String}
    ).write_parquet(path / "pois.parquet")  # fmt: skip
    pl.DataFrame({
        "postcode": ["LS1 1AA"], "postcode_norm": ["LS11AA"], "lat": [50.5], "lon": [-4.0],
        "lsoa21cd": [rows[0]["lsoa21cd"]],
    }).write_parquet(path / "postcodes.parquet")  # fmt: skip
    return Store(serve_dir=path)


def ranked(store: Store, words: str, km: float | None = None, lang: str = "en"):
    """A ranking within the words: the label, the councils its areas are in, and the note."""
    where, label, *_, note = ranking._within(store, words, km, lang)
    return label, set(store.features.filter(where)["lad_nm"]), note


VALLEYS = {"Blaenau Gwent", "Caerphilly", "Merthyr Tydfil", "Rhondda Cynon Taf", "Torfaen"}
MUNSTER = {
    "Clare", "Cork City", "Cork County", "Kerry", "Limerick", "Tipperary", "Waterford",
}  # fmt: skip


class TestSeveralAreas:
    @pytest.mark.parametrize(
        "words, label, councils",
        [
            ("Leeds and Bradford", "Leeds and Bradford", {"Leeds", "Bradford"}),
            ("Bradford & Leeds", "Bradford and Leeds", {"Leeds", "Bradford"}),
            ("Leeds or York", "Leeds and York", {"Leeds", "York"}),
            # Medway is in Kent already
            ("Kent and Medway", "Kent and Medway", {"Maidstone", "Medway", "Swale"}),
            ("Hackney and Islington", "Hackney and Islington", {"Hackney", "Islington"}),
            ("Hackney, Islington and Camden", "Hackney, Islington and Camden",
             {"Hackney", "Islington", "Camden"}),
            ("Newcastle and Gateshead", "Newcastle upon Tyne and Gateshead",
             {"Newcastle upon Tyne", "Gateshead"}),
            ("Hull and Leeds", "Kingston upon Hull and Leeds",
             {"Kingston upon Hull, City of", "Leeds"}),
        ],
    )  # fmt: skip
    def test_two_councils_or_counties_are_both_ranked(self, country, words, label, councils):
        assert ranked(country, words) == (label, councils, None)

    def test_two_nations_too_and_the_councils_are_named_in_the_language(self, country):
        label, councils, _ = ranked(country, "Scotland and Wales")
        assert label == "Scotland and Wales" and {"Highland", "Cardiff"} <= councils
        assert ranked(country, "Cardiff and Leeds", lang="cy")[0] == "Caerdydd and Leeds"

    def test_a_name_with_and_in_it_is_one_name(self, country):
        for words in ("Brighton and Hove", "Perth and Kinross", "Tyne and Wear"):
            assert ranked(country, words)[0] == words
        assert ranked(country, "York, Yorkshire and The Humber")[1] == {"York"}
        # The comma was lost with the "&", and the neighbourhood with it
        assert ranked(country, "Ash & Wingham, Maidstone")[0] == "Ash & Wingham"
        # A name with commas in it was the first of the places in it, Coll
        for words in ("Coll, Mull and Tiree", "Coll, Mull and Tiree, Argyll and Bute"):
            assert ranked(country, words)[0] == "Coll, Mull and Tiree"

    @pytest.mark.parametrize(
        "words, neither",
        [("Headingley and Hyde Park", "Headingley and Hyde Park"), ("Bath and Leeds", "Bath")],
    )
    def test_places_that_are_no_councils_are_not_ranked_as_one_of_them(
        self, country, words, neither
    ):
        with pytest.raises(LookupError, match=f"can't be ranked as one.*not {neither}: rank"):
            ranked(country, words)

    def test_the_list_of_councils_and_the_box_are_of_both(self, country):
        *_, box, _, _, covers, _ = ranking._within(country, "Kent and Hackney", None)
        assert [c.name for c in covers] == ["Hackney", "Maidstone", "Medway", "Swale"]
        assert not any(c.part for c in covers)
        inside = country.features.filter(pl.col("lad_nm").is_in(["Maidstone", "Hackney"]))
        assert (box[1], box[3]) == (inside["bbox_s"].min(), inside["bbox_n"].max())

    def test_two_areas_are_no_place_to_measure_from(self, country):
        with pytest.raises(ValueError, match="Leeds and Bradford is not one place to measure 5"):
            ranked(country, "Leeds and Bradford", 5)


class TestAnAreaWithoutABorder:
    @pytest.mark.parametrize(
        "words, held_by, councils",
        [
            ("Ulster", "Cavan, Donegal, Monaghan and Northern Ireland",
             {"Cavan", "Donegal", "Monaghan", "Mid Ulster", "Antrim and Newtownabbey"}),
            ("Munster", "Clare, Cork, Kerry, Limerick, Tipperary and Waterford", MUNSTER),
            ("Tayside", "Dundee, Angus and Perth and Kinross",
             {"Dundee City", "Angus", "Perth and Kinross"}),
            ("Avon", "Bath and North East Somerset, Bristol, North Somerset and South "
             "Gloucestershire",
             {"Bath and North East Somerset", "Bristol, City of", "North Somerset",
              "South Gloucestershire"}),
            ("Tyneside", "Gateshead, Newcastle upon Tyne, North Tyneside and South Tyneside",
             {"Gateshead", "Newcastle upon Tyne", "North Tyneside", "South Tyneside"}),
            ("the Valleys", "Blaenau Gwent, Caerphilly, Merthyr Tydfil, Rhondda Cynon Taf and "
             "Torfaen", VALLEYS),
        ],
    )  # fmt: skip
    def test_it_is_the_counties_or_councils_that_hold_it_by_name(
        self, country, words, held_by, councils
    ):
        label, found, note = ranked(country, words)
        assert label == f"{words} ({held_by})" and found == councils
        assert note == f"The data has no border for {words}: this is all of {held_by}"
        # The words as somebody types them
        assert fold(ranked(country, words.lower())[0]) == fold(label)

    def test_the_note_reaches_the_result(self, country, store, monkeypatch):
        monkeypatch.setattr(ranking, "_within", lambda *a: (
            pl.lit(True), "Avon (Bristol)", None, "Avon (Bristol)", None, None, "No border."
        ))  # fmt: skip
        assert ranking.rank_areas(store, within="Avon").note.startswith("No border.")

    def test_a_council_that_the_name_is_nearly_or_begins_is_closer_to_it(self, country):
        assert ranked(country, "the Highlands") == ("Highland", {"Highland"}, None)
        assert ranked(country, "Westmorland")[1] == {"Westmorland and Furness"}

    @pytest.mark.parametrize(
        "words, council, parts",
        [
            ("Skye", "Highland", ", or within Skye North East, Skye North West and Skye South"),
            ("Isle of Skye", "Highland", ", or within Skye"),
            ("Lewis", "Na h-Eileanan Siar", ", or within Northwest Lewis and South Lewis"),
            ("Harris", "Na h-Eileanan Siar", ", or name a town"),
            ("Sheppey", "Kent", ", or within Sheppey East"),
        ],
    )
    def test_an_island_in_parts_is_refused_with_the_council_it_is_in(
        self, country, words, council, parts
    ):
        with pytest.raises(LookupError, match=f"'{words}' as an.*part of {council}.*{parts}"):
            ranked(country, words)

    def test_an_island_that_one_neighbourhood_has_whole_is_that(self, country):
        for words, name in (("Arran", "Arran"), ("Isle of Mull", "Coll, Mull and Tiree")):
            assert ranked(country, words)[0] == name

    @pytest.mark.parametrize(
        "words, council, parts",
        [
            ("Lewis", "Na h-Eileanan Siar", "Northwest Lewis and South Lewis"),  # was Lewisham
            ("Isle of Lewis", "Na h-Eileanan Siar", "Northwest Lewis and South Lewis"),
            ("Skye", "Highland", "Skye North East, Skye North West and Skye South"),
            ("Harris", "Na h-Eileanan Siar", None),
        ],
    )
    def test_an_island_in_parts_is_no_one_area_either(
        self, country, words, council, parts, monkeypatch
    ):
        """Asked for a profile, what is near it, or a comparison (v0.7.4)."""
        # A comparison scores before it reads the names, and this pack has no measures
        monkeypatch.setattr(compare, "scores_for", lambda *_: country.features[["lsoa21cd"]])
        asks = (
            lambda: search.resolve_area(country, words),
            lambda: search.resolve_point(country, words),
            lambda: compare.compare_areas(country, [words, "York"]),
        )
        for ask in asks:
            with pytest.raises(LookupError, match=f"'{words}' is an island in {council}") as told:
                ask()
            by_name = f"Give one of its neighbourhoods by name ({parts}), a town"
            assert (by_name if parts else "Give a town on it or a postcode") in str(told.value)

    def test_an_island_that_is_one_neighbourhood_has_a_profile_by_either_name(self, country):
        arran = search.resolve_area(country, "Arran")
        assert arran[1].name == "Arran"
        assert search.resolve_area(country, "Isle of Arran") == arran  # was not found
        assert search.resolve_area(country, "Isle of Mull")[1].name == "Coll, Mull and Tiree"

    def test_the_map_and_the_shortlist_do_not_take_lewisham_for_it(self, country, monkeypatch):
        monkeypatch.setattr(assistant, "get_store", lambda: country)
        for tool in ("show_on_map", "add_to_shortlist"):
            ctx = SimpleNamespace(deps=StateDeps(LiveabilityState()), messages=[])
            call = assistant.agent._function_toolset.tools[tool].function
            with pytest.raises(ModelRetry, match="'Lewis' is an island in Na h-Eileanan Siar"):
                call(ctx, area="Lewis")
            assert ctx.deps.state == LiveabilityState()

    def test_what_has_the_very_name_of_an_island_comes_first(self, country):
        """A small area of Lewis is called Coll, and a list prints it so."""
        assert search.resolve_area(country, "Coll")[1].kind == "place"
        assert search.resolve_area(country, "Isle of Coll")[1].name == "Coll, Mull and Tiree"
        assert search.search_place(country, "Lewis")[0].name == "Lewisham"  # one being typed

    def test_northern_irelands_counties_are_not_a_neighbourhood_with_the_name(self, country):
        for words in ("Tyrone", "County Tyrone", "Co. Antrim", "Down"):
            with pytest.raises(LookupError, match="by its councils, not by its counties"):
                ranked(country, words)
        assert ranked(country, "Antrim")[0] == "within 10 km of Antrim"

    def test_every_name_in_the_tables_is_a_council_or_a_county(self):
        """Against the names of data-2026-11.1: one that is spelt another way answers nothing,
        and most rows had no test."""
        names = json.loads((Path(__file__).parent / "councils_and_counties.json").read_text())
        known = {fold(n) for n in (*names["councils"], *names["counties"], "Northern Ireland")}
        held_by = {n for row in search.INFORMAL.values() for n in row} | set(search.ISLANDS)
        assert {n for n in held_by if fold(n) not in known} == set()


class TestWordsThatNothingAnswers:
    @pytest.mark.parametrize(
        "words, whole",
        [
            ("South Lincolnshire", "Lincolnshire"),  # was North Lincolnshire
            ("North Leeds", "Leeds"),  # was North Lees, in Bradford
            ("South London", "London"),
            ("Outer London", "London"),
            ("East Kent", "Kent"),
            ("South East Kent", "Kent"),
            ("Dublin north", "Dublin"),
        ],
    )
    def test_a_part_that_has_no_border_is_refused_with_the_whole(self, country, words, whole):
        with pytest.raises(LookupError) as refused:
            ranked(country, words)
        assert str(refused.value) == (
            f"The data has no border for '{words}': rank within {whole}, or within a council or a "
            "place in it"
        )

    def test_the_south_is_not_southwark_and_a_region_is_itself(self, country):
        with pytest.raises(LookupError, match="'the South': rank within a region, a county"):
            ranked(country, "the South")
        for words in ("South West", "the South West", "South West, North Somerset"):
            assert "North Somerset" in ranked(country, words)[1]
        for words in ("North Tyneside", "South Tyneside, England", "Mid Ulster", "Skye South"):
            assert ranked(country, words)[0] == words.split(",")[0]
        assert ranked(country, "South Wark")[1] == {"Southwark"}

    def test_the_number_of_a_postal_district_is_said_to_be_missing(self, country):
        for words in ("Dublin 6", "Dublin 6W"):
            assert ranked(country, words) == (
                "Dublin", {"Dublin City", "Fingal"}, f"{words} is not in the data: this is Dublin",
            )  # fmt: skip
        assert ranked(country, "Dublin 6", 3)[0] == "within 3 km of Dublin"

    def test_a_station_and_a_centre_are_the_town_and_the_note_says_so(self, country):
        for words in ("Edinburgh Airport", "Edinburgh station", "Edinburgh city centre"):
            label, _, note = ranked(country, words)
            assert label == "City of Edinburgh"
            assert note == f"The data has nothing for '{words}' by itself: this is {label}"
        # A circle's centre is what it is measured from, and Leeds has a neighbourhood so named
        assert ranked(country, "Edinburgh city centre", 5)[2] is None
        assert ranked(country, "Leeds city centre")[::2] == ("Leeds City Centre", None)

    def test_a_town_next_door_is_said_to_be_outside(self, country, monkeypatch):
        sutton = search.search_place(country, "Sutton")
        monkeypatch.setattr(ranking, "search_place", lambda *_: sutton)
        label, _, note = ranked(country, "Sutton, Lewisham")
        assert note == f"Sutton is beside Lewisham and not in it: this is {label}"

    def test_a_name_that_only_begins_with_the_word_is_no_answer(self, country, monkeypatch):
        found = search.search_place(country, "Lewisham")
        monkeypatch.setattr(ranking, "search_place", lambda *_: found)
        with pytest.raises(LookupError, match="'Lewi'. The nearest name is Lewisham.*'lewi'"):
            ranked(country, "Lewi")

    def test_what_the_pack_has_is_ranked_by_name_and_by_code(self, country):
        """Nothing that a list prints may be refused, nor a spelling that is nearly right."""
        f = country.features
        refs = [f"{n}, {c}" for n, c in f.select("msoa_name", "lad_nm").unique().iter_rows()]
        refs += [c for column in ("lsoa21cd", "msoa21cd", "lad_cd") for c in f[column].unique()]
        refs += [name for name, *_ in COUNCILS]
        for words in (*refs, "Bradfrd", "Leeds, West Yorkshire", "Leeds West Yorkshire",
                      "City of Leeds", "London Borough of Hackney", "LS1 1AA"):  # fmt: skip
            assert ranked(country, words)[2] is None, words

    def test_the_api_and_the_assistant_give_the_reason(self, store):
        from lix_api.main import app

        reason = "The data has no border for 'South Leeds': rank within Leeds"
        with TestClient(app) as client:
            r = client.post("/api/v1/rank", json={"within": "South Leeds"})
        assert r.status_code == 404 and r.json()["detail"].startswith(reason)
        ctx = SimpleNamespace(deps=StateDeps(LiveabilityState()))
        with pytest.raises(ModelRetry, match=reason):
            assistant.rank_areas(ctx, within="South Leeds")


class TestAlsoInASearch:
    """What the same review found in the search box and after a town's name."""

    def names(self, store: Store, words: str) -> list[tuple[str, str | None]]:
        return [(p.name, p.detail) for p in search.search_place(store, words, 1)]

    @pytest.mark.parametrize(
        "county, council",
        [("City of Dundee", "Dundee City"), ("Western Isles", "Na h-Eileanan Siar")],
    )
    def test_a_county_that_is_one_council_is_that_council(self, country, county, council):
        """ "Tell me about Orkney" was refused: "a county, not an area: name a council"."""
        [first, *others] = search.search_place(country, county)
        assert (first.kind, first.name) == ("lad", council)
        assert first.code not in [p.code for p in others]
        assert search.resolve_area(country, county)[1].name == council
        assert ranked(country, county)[1] == {council}
        # Of a county that is more than one council, or a part of one, it is still said
        with pytest.raises(LookupError, match="Kent is a county, not an area"):
            search.resolve_area(country, "Kent")
        assert "cavan" in country.county_council and "dublin" not in country.county_council

    def test_an_airport_is_the_town_it_is_named_for(self, country):
        assert self.names(country, "Edinburgh Airport")[0][0] == "Edinburgh"
        assert self.names(country, "Heathrow Airport") != [("Airport", "Fingal")]

    def test_the_short_name_of_a_region_after_a_place(self, country):
        assert self.names(country, "Medway, SE") == [("Medway", None)]
        assert self.names(country, "Medway, NW") == []

    @pytest.mark.parametrize(
        "words",
        [
            "Leeds, Pennines", "Medway, Home Counties", "Bath, West Country",
            "Oban, Cairngorms", "Swords, Leinster", "Medway, South East Kent",
        ],
    )  # fmt: skip
    def test_an_informal_area_after_a_place(self, country, words):
        place, scope = words.split(", ")
        found = self.names(country, words)
        if words == "Oban, Cairngorms":  # known, and Oban is not in it
            assert found == [] and "in 'Cairngorms'" in str(search.not_found(country, words))
        else:
            assert found[0][0] == place

    def test_the_error_does_not_blame_the_end_of_a_councils_name(self, country):
        """It said "Couldn't find 'City of'"."""
        said = str(search.not_found(country, "Headingley, Bristol, City of"))
        assert said == "Couldn't find 'Headingley' in 'Bristol'. There is a Headingley in Leeds."
