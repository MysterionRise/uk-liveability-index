"""What a ranking's "within" covers when the words are more than one area, or an area that the
data has no border for (#466): each was one of the two, or the nearest name to it, and nothing
said so.

On a small country of real councils, two neighbourhoods each unless their names matter."""

import contextlib
import json
import random
import re
import warnings
from pathlib import Path
from types import SimpleNamespace

import polars as pl
import pytest
from fastapi.testclient import TestClient
from pydantic_ai import ModelRetry
from pydantic_ai.ui import StateDeps

from lix_api.agent import agent as assistant
from lix_api.agent.state import LiveabilityState
from lix_api.services import compare, ranking, scopes, search
from lix_api.services.text import fold
from lix_api.store import Store, to_bng
from lix_core.paths import get_project_root

DEMO = get_project_root() / "fixtures/demo/serve"
# council, code, county, region, neighbourhoods
COUNCILS = [
    ("Leeds", "E08000035", "West Yorkshire", "Yorkshire and The Humber",
     ["Leeds City Centre", "Headingley"]),
    ("Bradford", "E08000032", "West Yorkshire", "Yorkshire and The Humber", []),
    ("York", "E06000014", "North Yorkshire", "Yorkshire and The Humber", []),
    ("North Yorkshire", "E06000065", "North Yorkshire", "Yorkshire and The Humber",
     ["Sherburn in Elmet & South Milford"]),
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
    ("Richmond upon Thames", "E09000027", "Greater London", "London", []),
    ("Southwark", "E09000028", "Greater London", "London", []),
    ("North Lincolnshire", "E06000013", "Lincolnshire", "Yorkshire and The Humber", []),
    ("Lincoln", "E07000138", "Lincolnshire", "East Midlands", ["Abbey", "Boultham", "Birchwood"]),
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
    ("Angus", "S12000041", "Perth and Kinross", "Scotland", ["Monifieth"]),
    ("Perth and Kinross", "S12000048", "Perth and Kinross", "Scotland", []),
    ("City of Edinburgh", "S12000036", "City of Edinburgh", "Scotland", []),
    ("East Lothian", "S12000010", "East Lothian", "Scotland", []),
    ("West Lothian", "S12000040", "West Lothian", "Scotland", []),
    ("Midlothian", "S12000019", "Midlothian", "Scotland", []),
    ("East Ayrshire", "S12000008", "Ayrshire and Arran", "Scotland", []),
    ("South Ribble", "E07000126", "Lancashire", "North West", []),
    ("Moray", "S12000020", "Moray", "Scotland", []),
    ("Orkney Islands", "S12000023", "Orkney", "Scotland", []),
    ("Shetland Islands", "S12000027", "Shetland", "Scotland", []),
    ("Manchester", "E08000003", "Greater Manchester", "North West",
     ["Ancoats North & West", "Worsley Park East"]),
    ("Trafford", "E08000009", "Greater Manchester", "North West", []),
    ("North West Leicestershire", "E07000134", "Leicestershire", "East Midlands", []),
    ("North East Derbyshire", "E07000038", "Derbyshire", "East Midlands", []),
    ("West Berkshire", "E06000037", "Berkshire", "South East", []),
    ("Test Valley", "E07000093", "Hampshire", "South East", []),
    ("Oxford", "E07000178", "Oxfordshire", "South East",
     ["Osney, Jericho & Port Meadow", "Oxford Central & South"]),
    ("Stockton-on-Tees", "E06000004", "County Durham", "North East", []),
    ("King's Lynn and West Norfolk", "E07000146", "Norfolk", "East of England", []),
    ("Bournemouth, Christchurch and Poole", "E06000058", "Dorset", "South West", []),
    ("Shropshire", "E06000051", "Shropshire", "West Midlands", []),
    ("Telford and Wrekin", "E06000020", "Shropshire", "West Midlands", ["Telford"]),
    ("Herefordshire, County of", "E06000019", "Herefordshire", "West Midlands", []),
    ("North Hertfordshire", "E07000099", "Hertfordshire", "East of England",
     ["Royston South, West & East", "Royston North", "Royston, Leeds, Ash & Mourne"]),
    ("East Riding of Yorkshire", "E06000011", "East Riding of Yorkshire",
     "Yorkshire and The Humber", []),
    ("City of London", "E09000001", "Greater London", "London", []),
    ("Barking and Dagenham", "E09000002", "Greater London", "London", []),
    ("Wrexham", "W06000006", "Clwyd", "Wales", ["Town North, University & Rhos-ddu"]),
    ("Gwynedd", "W06000002", "Gwynedd", "Wales", []),
    ("Newark and Sherwood", "E07000175", "Nottinghamshire", "East Midlands", []),
    ("Isles of Scilly", "E06000053", "Cornwall", "South West", []),
    ("Mid Ulster", "N09000009", None, "Northern Ireland", ["Mid Tyrone A"]),
    ("Newry, Mourne and Down", "N09000010", None, "Northern Ireland", []),
    ("Armagh City, Banbridge and Craigavon", "N09000002", None, "Northern Ireland", []),
    ("Antrim and Newtownabbey", "N09000001", None, "Northern Ireland", []),
    ("Mid and East Antrim", "N09000008", None, "Northern Ireland", []),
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
    ("Waterford", "I06000026", "Waterford", "Ireland", ["Tramore A", "Tramore B"]),
    ("Highland", "S12000017", "Nairnshire", "Scotland", ["Nairn"]),
    ("Birmingham", "E08000025", "West Midlands", "West Midlands", []),
    ("Aberdeenshire", "S12000034", "Aberdeenshire", "Scotland", []),
    ("Aberdeenshire", "S12000034", "Kincardineshire", "Scotland", ["Stonehaven"]),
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
    ("Sutton", "Town", "Islington"), ("Newry", "City", "Newry, Mourne and Down"),
    ("Armagh", "City", "Armagh City, Banbridge and Craigavon"),
    ("Bournemouth", "Town", "Bournemouth, Christchurch and Poole"),
    ("Manchester", "City", "Manchester"), ("Weston-super-Mare", "Town", "North Somerset"),
    ("Frome", "Town", "Bath and North East Somerset"), ("Ledgemoor", "Hamlet", "Stroud"),
    ("Denton", "Village", "York"), ("Eastleigh", "Town", "Test Valley"),
    ("West Park", "Suburban Area", "Leeds"), ("Osney", "Suburban Area", "Oxford"),
    ("Richmond", "Town", "York"), ("Richmond", "Town", "Richmond upon Thames"),
    ("Brighton", "Other Settlement", "Brighton and Hove"),
    ("Dagenham", "Other Settlement", "Barking and Dagenham"),
    ("Newark-on-Trent", "Town", "Newark and Sherwood"),
    ("Barnes", "Suburban Area", "Richmond upon Thames"), ("Trá Mhór", "Town", "Waterford"),
    ("Clare", "Village", "Cork County"),
    ("Poole", "Town", "Bournemouth, Christchurch and Poole"), ("Strond", "Village", "Highland"),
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
    called = {"Cardiff": "Caerdydd", "Na h-Eileanan Siar": "Na h-Eileanan an Iar",
              "Coll, Mull and Tiree": "Cola, Muile agus Tiriodh",
              "North Ayrshire": "Siorrachd Àir a Tuath",
              "Argyll and Bute": "Earra-Ghàidheal is Bòd",
              "Tramore A": "An Trá Mhór A", "Tramore B": "An Trá Mhór B"}  # fmt: skip
    other = pl.col("name").replace_strict(called, default=None)
    pl.concat(levels, how="diagonal_relaxed").with_columns(
        name_cy=pl.when(pl.col("nation") == "W").then(other),
        name_gd=pl.when(pl.col("nation") == "S").then(other),
        name_ga=pl.when(pl.col("nation") == "I").then(other),
    ).write_parquet(path / "areas.parquet")
    home = {r["lad_nm"]: r for r in reversed(rows)}
    pl.DataFrame([
        {"place_id": f"p{k}", "name": name, "place_type": kind, "local_authority": council,
         "lsoa21cd": home[council]["lsoa21cd"], "lat": home[council]["pwc_lat"],
         "lon": home[council]["pwc_lon"], "postcode_district": None}
        for k, (name, kind, council) in enumerate(PLACES)
    ], schema_overrides={"postcode_district": pl.String}).write_parquet(
        path / "places.parquet"
    )  # fmt: skip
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


def within_region(*regions: str) -> set[str]:
    return {council for council, _, _, region, _ in COUNCILS if region in regions}


VALLEYS = {"Blaenau Gwent", "Caerphilly", "Merthyr Tydfil", "Rhondda Cynon Taf", "Torfaen"}
LOTHIAN = {"City of Edinburgh", "East Lothian", "Midlothian", "West Lothian"}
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
            # Was North West Leicestershire and North East Derbyshire
            ("the North West and the North East", "North West and North East",
             within_region("North West", "North East")),
            ("London and the South East", "London and South East",  # was refused
             within_region("London", "South East")),
            ("Medway, Wales and the East Midlands", "Medway, Wales and East Midlands",
             {"Medway"} | within_region("Wales", "East Midlands")),
            # Was Dublin and the county of Cork
            ("Dublin city and county", "Dublin", {"Dublin City", "Fingal"}),
            ("Cork City & County", "Cork", {"Cork City", "Cork County"}),
            ("Limerick City and County", "Limerick", {"Limerick"}),
            ("Dundee city and county", "City of Dundee", {"Dundee City"}),
            ("Oxford city and county", "Oxfordshire", {"Oxford"}),
            ("Newcastle upon Tine and Gateshead", "Newcastle upon Tyne and Gateshead",
             {"Newcastle upon Tyne", "Gateshead"}),
            ("Bradfrd and Leeds", "Bradford and Leeds", {"Bradford", "Leeds"}),
            # Names that have an "and" or a comma of their own
            ("Brighton and Hove and the East Midlands", "Brighton and Hove and East Midlands",
             {"Brighton and Hove"} | within_region("East Midlands")),
            ("Leeds and Perth and Kinross", "Leeds and Perth and Kinross",
             {"Leeds", "Perth and Kinross"}),
            ("London and Yorkshire and the Humber", "London and Yorkshire and The Humber",
             within_region("London", "Yorkshire and The Humber")),
            ("Newry, Mourne and Down, Leeds and Brighton & Hove",
             "Newry, Mourne and Down, Leeds and Brighton and Hove",
             {"Newry, Mourne and Down", "Leeds", "Brighton and Hove"}),
            ("Antriim and Newtownabbey and Leeds", "Antrim and Newtownabbey and Leeds",
             {"Antrim and Newtownabbey", "Leeds"}),
            ("Orkney and Shetland", "Orkney and Shetland", {"Orkney Islands", "Shetland Islands"}),
            # "London" is said of many a place in it: it was Leeds alone
            ("Leeds and London", "Leeds and London", {"Leeds"} | within_region("London")),
            # By one of the names that a council joins, or before its "of"
            ("Cumberland and Westmorland", "Cumberland and Westmorland and Furness",
             {"Cumberland", "Westmorland and Furness"}),
            ("Dagenham and Hackney", "Barking and Dagenham and Hackney",
             {"Barking and Dagenham", "Hackney"}),
            ("Brighton and Medway", "Brighton and Hove and Medway",
             {"Brighton and Hove", "Medway"}),
            ("Hull and the East Riding", "Kingston upon Hull and East Riding of Yorkshire",
             {"Kingston upon Hull, City of", "East Riding of Yorkshire"}),
            ("City of London and Hackney", "City of London and Hackney",
             {"City of London", "Hackney"}),
        ],
    )  # fmt: skip
    def test_two_councils_or_counties_are_both_ranked(self, country, words, label, councils):
        assert ranked(country, words) == (label, councils, None)

    @pytest.mark.parametrize(
        "words, label",
        [
            ("Leeds and Bradford, England", "Leeds and Bradford"),
            ("Leeds and Bradford, West Yorkshire", "Leeds and Bradford"),
            ("Leeds and Bradford, West Yorkshire, UK", "Leeds and Bradford"),
            ("Leeds and Bradford in Yorkshire", "Leeds and Bradford"),
            ("Leeds and Bradford in the UK", "Leeds and Bradford"),
            ("Kent and Medway in the South East", "Kent and Medway"),
            ("Kent and Medway in the South East of England", "Kent and Medway"),
            ("Leeds, Bradford (West Yorkshire)", "Leeds and Bradford"),
            ("Leeds, Bradford and York, Yorkshire", "Leeds, Bradford and York"),
            ("Dublin and Kerry, Ireland", "Dublin and Kerry"),
            ("Cork and Kerry, Munster", "Cork and Kerry"),
            ("Hackney and Islington, North London", "Hackney and Islington"),
            ("Cardiff and Bristol, England", "Cardiff and Bristol"),  # where Bristol is
            ("England and Wales, Scotland", "England, Wales and Scotland"),
        ],
    )  # fmt: skip
    def test_what_holds_them_is_where_they_are(self, country, words, label):
        """ "Leeds and Bradford, England" ranked the whole of England."""
        assert ranked(country, words)[::2] == (label, None)

    def test_a_nation_that_they_are_not_in_is_none_of_them(self, country):
        for words in ("Leeds and York, Scotland", "Leeds, York, Scotland"):
            with pytest.raises(LookupError, match="Couldn't find 'York' in 'Scotland': leave"):
                ranked(country, words)
        with pytest.raises(LookupError, match="Couldn't find 'York' in 'Scotland': leave"):
            ranked(country, "York, Scotland")

    @pytest.mark.parametrize(
        "words, label, councils",
        [
            ("Shropshire, Telford and Wrekin", "Shropshire and Telford and Wrekin",
             {"Shropshire", "Telford and Wrekin"}),
            ("Bristol, Bath and North East Somerset", "Bristol and Bath and North East Somerset",
             {"Bristol, City of", "Bath and North East Somerset"}),
            ("Moray, Argyll and Bute", "Moray and Argyll and Bute", {"Moray", "Argyll and Bute"}),
            ("Cumberland, Westmorland & Furness", "Cumberland and Westmorland and Furness",
             {"Cumberland", "Westmorland and Furness"}),
            ("Leeds, Bradford, York", "Leeds, Bradford and York", {"Leeds", "Bradford", "York"}),
            ("Cavan, Cork", "Cavan and Cork", {"Cavan", "Cork City", "Cork County"}),
            ("Leeds, Oxford", "Leeds and Oxford", {"Leeds", "Oxford"}),  # far from each other
            ("Dundee, Perth and Kinross", "City of Dundee and Perth and Kinross",
             {"Dundee City", "Perth and Kinross"}),  # a county too, and no wider than Dundee
            # The search has "Royston, Leeds, Ash & Mourne" for it, which is not called Leeds
            ("Leeds, North Hertfordshire", "Leeds and North Hertfordshire",
             {"Leeds", "North Hertfordshire"}),
        ],
    )  # fmt: skip
    def test_commas_alone_join_too(self, country, monkeypatch, words, label, councils):
        """ "Shropshire, Telford and Wrekin" was Shropshire, and nothing said so."""
        monkeypatch.setattr(search, "NEXT_DOOR_KM", 30)  # the councils here are 22 km apart
        assert ranked(country, words) == (label, councils, None)

    @pytest.mark.parametrize(
        "words, councils",
        [
            ("Leeds, Bradford, York", {"Leeds", "Bradford", "York"}),
            ("Leeds, Bradford, West Yorkshire", {"Leeds", "Bradford"}),
            ("Leeds, West Yorkshire, Bradford", {"Leeds", "Bradford"}),
            ("Leeds, Bradford", {"Leeds"}),
        ],
    )
    def test_a_place_and_the_one_next_door_are_no_list_by_themselves(
        self, country, monkeypatch, words, councils
    ):
        """With a third, or with what they are in, "Leeds, Bradford" is not an address."""
        monkeypatch.setattr(search, "NEXT_DOOR_KM", 60)  # so that York is next door too
        assert ranked(country, words)[1] == councils

    def test_a_place_of_the_name_next_door_is_not_the_county(self, country, monkeypatch):
        """ "Leitrim, Limerick" was a neighbourhood called Leitrim, in County Cork."""
        monkeypatch.setattr(search, "NEXT_DOOR_KM", 30)
        [village, *_] = search.search_place(country, "Clare, Kerry")
        assert (village.name, village.detail) == ("Clare", "Cork County")
        assert ranked(country, "Clare, Kerry")[1:] == ({"Clare", "Kerry"}, None)
        # In it, it is an address, and the note says which Clare that is
        for words in ("Clare, Cork", "Clare, Cork County", "Clare in Cork"):
            label, _, note = ranked(country, words)
            assert label == "within 10 km of Clare"
            assert note == f"Clare is read as the one in Cork County: this is {label}"

    def test_nothing_is_next_door_to_a_region(self, country, monkeypatch):
        monkeypatch.setattr(search, "NEXT_DOOR_KM", 30)
        with pytest.raises(LookupError, match="Couldn't find 'Hull' in 'South East'"):
            ranked(country, "Hull, South East")

    def test_but_a_town_around_london_is_written_with_it(self, country, monkeypatch):
        """ "Watford, London" was Watford, with a note, until lists were read."""
        monkeypatch.setattr(search, "NEXT_DOOR_KM", 30)
        beside, note = "North Lincolnshire", "is beside London and not in it: this is"
        assert ranked(country, f"{beside}, London") == (
            beside, {beside}, f"{beside} {note} {beside}"
        )  # fmt: skip
        with pytest.raises(LookupError, match="Couldn't find 'Leeds' in 'London': leave"):
            ranked(country, "Leeds, London")

    def test_a_place_and_its_address_are_one(self, country, monkeypatch):
        monkeypatch.setattr(search, "NEXT_DOOR_KM", 30)
        for words, label in (
            ("York, Yorkshire and The Humber", "York"), ("Leeds, West Yorkshire", "Leeds"),
            ("Headingley, Leeds, West Yorkshire", "within 10 km of Headingley"),
            ("London, Hackney", "Hackney"), ("Hackney, North London", "Hackney"),
        ):  # fmt: skip
            assert ranked(country, words)[::2] == (label, None)
        # A council next door is an address too, and what is not ranked is said
        note = "Leeds is beside Bradford and not in it: this is Leeds"
        assert ranked(country, "Leeds, Bradford") == ("Leeds", {"Leeds"}, note)
        # "Manchester" after a town's name is Greater Manchester, which would hold them both
        note = "Trafford is beside Manchester and not in it: this is Trafford"
        for words in ("Trafford, Manchester", "Trafford, Manchester (UK)"):
            assert ranked(country, words) == ("Trafford", {"Trafford"}, note)
        assert ranked(country, "York, North Yorkshire")[2] is None  # a council too, and the county
        for words in ("Oxford, Kent", "Yorkshire, Leeds"):  # nobody asked for all of the county
            with pytest.raises(LookupError, match="Couldn't find"):
                ranked(country, words)

    def test_two_nations_too_and_the_councils_are_named_in_the_language(self, country):
        label, councils, _ = ranked(country, "Scotland and Wales")
        assert label == "Scotland and Wales" and {"Highland", "Cardiff"} <= councils
        assert ranked(country, "Cardiff and Leeds", lang="cy")[0] == "Caerdydd and Leeds"

    def test_a_name_with_and_in_it_is_one_name(self, country):
        for words in ("Brighton and Hove", "Perth and Kinross", "Tyne and Wear"):
            assert ranked(country, words)[0] == words
        assert ranked(country, "York, Yorkshire and The Humber")[1] == {"York"}
        # and what stands before it is said to be unread
        label, _, note = ranked(country, "central Brighton and Hove")
        assert label == "Brighton and Hove" and "nothing for 'central Brighton and Hove'" in note
        # The comma was lost with the "&", and the neighbourhood with it
        assert ranked(country, "Ash & Wingham, Maidstone")[0] == "Ash & Wingham"
        # A name with commas in it was the first of the places in it, Coll
        for words in ("Coll, Mull and Tiree", "Coll, Mull and Tiree, Argyll and Bute"):
            assert ranked(country, words)[0] == "Coll, Mull and Tiree"

    @pytest.mark.parametrize(
        "words, neither",
        [
            ("Headingley and Hyde Park", "Headingley and Hyde Park"),
            # Only the beginning of North Tyneside, and the end of Orkney Islands
            ("North Tyne and Leeds", "North Tyne"),
            ("Highland and Islands", "Islands"),
            ("Medway and the South", "the South"),  # it is in the South East
            # North Ayrshire is in the county of Ayrshire and Arran, and so was South Ayrshire
            ("Irvine and Arran", "Irvine and Arran"),
            ("Down and Leeds", "Down"),  # Newry, Mourne and Down is not the county
            ("Mid and Leeds", "Mid"),
            ("Headingley and Leeds, England", "Headingley"),
            ("Leeds and Headingley, England", "Headingley"),
        ],
    )
    def test_places_that_are_no_councils_are_not_ranked_as_one_of_them(
        self, country, words, neither
    ):
        with pytest.raises(LookupError, match=f"can't be ranked as one.*not {neither}: rank"):
            ranked(country, words)

    def test_a_name_is_no_council_for_a_word_that_many_have(self, country, monkeypatch):
        """ "Argyll and the Isles" had the Isles of Scilly in it."""
        assert scopes._by_one_name(country, "the East Riding", "en")
        for words in ("the Isles", "Isle", "City", "East", "Down"):
            assert scopes._by_one_name(country, words, "en") is None
        # The Vale of Glamorgan and that of White Horse
        two = pl.concat([country.areas.filter(pl.col("name") == "Barking and Dagenham")] * 2)
        two = two.with_columns(code=pl.Series(["E09000002", "E09000092"]))
        monkeypatch.setattr(country, "areas", two)
        assert scopes._by_one_name(country, "Dagenham", "en") is None

    @pytest.mark.parametrize(
        "council",
        [
            "Newry, Mourne and Down",
            "Armagh City, Banbridge and Craigavon",
            "Bournemouth, Christchurch and Poole",
            "Brighton and Hove",
        ],
    )
    def test_a_councils_ampersand_is_its_and(self, country, council):
        """ "Newry, Mourne & Down" was ten kilometres around Newry."""
        written = council.replace(" and ", " & ")
        for words in (council, written, council.replace(" City", ""), written.replace(" City", "")):
            assert ranked(country, words) == (council, {council}, None)
            assert search.named_area(country, search.one_area(country, words))[0] == "lad"

    def test_a_neighbourhoods_ampersand_is_not_read_as_a_word(self, country):
        """Three thousand have one, and with an "and" for each their names were three letters
        further from what is asked: the centre was the whole of Winchester."""
        assert ranked(country, "Central Oxford")[::2] == ("Oxford Central & South", None)
        for words in ("Newry, Mourne & Down", "Kilkeel, newry mourne&down"):
            assert "and Down" in search._reference(country, words).replace("down", "Down")
        assert search._reference(country, "Ash & Wingham, Leeds") == "Ash & Wingham, Leeds"

    def test_a_city_and_a_county_that_is_not_of_its_name(self, country):
        """It was Leeds and County Cork, whose council is Cork County."""
        with pytest.raises(LookupError, match="no county called after Leeds. Rank within Leeds,"):
            ranked(country, "Leeds city and county")
        assert ranked(country, "Cardiff city and county") == ("Cardiff", {"Cardiff"}, None)

    def test_a_county_has_no_code_to_look_up(self, country):
        [kent] = search.search_place(country, "Kent", 1)
        with warnings.catch_warnings():
            warnings.simplefilter("error")
            assert (kent.kind, scopes._own_names(country, kent)) == ("county", ["Kent"])

    def test_a_long_list_of_councils_is_no_help(self, country, monkeypatch):
        """Two nations have two hundred, and the card printed them all."""
        covers = [c.name for c in ranking._within(country, "Leeds and York", None)[5]]
        assert covers == ["Leeds", "York"]
        monkeypatch.setattr(ranking, "MAX_COVERED", 1)
        assert ranking._within(country, "Leeds and York", None)[5] is None

    def test_the_list_of_councils_and_the_box_are_of_both(self, country):
        _, _, box, _, _, covers, *_ = ranking._within(country, "Kent and Hackney", None)
        assert [c.name for c in covers] == ["Hackney", "Maidstone", "Medway", "Swale"]
        assert not any(c.part for c in covers)
        inside = country.features.filter(pl.col("lad_nm").is_in(["Maidstone", "Hackney"]))
        assert (box[1], box[3]) == (inside["bbox_s"].min(), inside["bbox_n"].max())

    def test_two_areas_are_no_place_to_measure_from(self, country):
        with pytest.raises(ValueError, match="Leeds and Bradford is not one place to measure 5"):
            ranked(country, "Leeds and Bradford", 5)


class TestWhereEachOfThemIs:
    """An outer area after any name of a list says where that one is: "Hackney, London and
    Islington, London" ranked all of London."""

    @pytest.mark.parametrize(
        "words, councils",
        [
            ("Hackney, London and Islington, London", {"Hackney", "Islington"}),
            ("Hackney, London and Islington", {"Hackney", "Islington"}),
            ("Hackney, London, and Leeds, West Yorkshire", {"Hackney", "Leeds"}),
            ("Leeds, England and Bradford, England", {"Leeds", "Bradford"}),
            ("Leeds, England and Cardiff, Wales", {"Leeds", "Cardiff"}),
            ("Leeds, England, Cardiff, Wales", {"Leeds", "Cardiff"}),
            ("Leeds, England, Bradford, England", {"Leeds", "Bradford"}),
            ("Leeds, England; Bradford", {"Leeds", "Bradford"}),
            ("Leeds (England) and Bradford (Yorkshire, UK)", {"Leeds", "Bradford"}),
            ("Greater London (UK); Barking and Dagenham", within_region("London")),
            ("Leeds (UK)/Telford and Wrekin", {"Leeds", "Telford and Wrekin"}),
            ("Leeds in England and Cardiff in Wales", {"Leeds", "Cardiff"}),
            ("Perth and Kinross in Scotland and Leeds", {"Perth and Kinross", "Leeds"}),
            ("Leeds, West Yorkshire, England and Cardiff, Wales, UK", {"Leeds", "Cardiff"}),
            ("York in North Yorkshire and Leeds in West Yorkshire", {"York", "Leeds"}),
            # Northern Ireland is no place called Northern, in Ireland
            ("Mid Ulster (Northern Ireland) and Leeds (England)", {"Mid Ulster", "Leeds"}),
            ("Mid Ulster in Northern Ireland and Cavan", {"Mid Ulster", "Cavan"}),
            ("Leeds and Mid and East Antrim in Northern Ireland",
             {"Leeds", "Mid and East Antrim"}),
            ("Newry, Mourne and Down (Northern Ireland) and Cavan (Republic of Ireland)",
             {"Newry, Mourne and Down", "Cavan"}),
            ("Moray (UK) and Mid Ulster in Northern Ireland, UK", {"Moray", "Mid Ulster"}),
            ("Medway, Kent and Leeds, West Yorkshire", {"Medway", "Leeds"}),
            ("Newcastle, Tyne and Wear; Leeds, West Yorkshire", {"Newcastle upon Tyne", "Leeds"}),
            ("Leeds, West Yorkshire, Bradford, West Yorkshire", {"Leeds", "Bradford"}),
            # Two counties of one council, and neither says where the other is
            ("Nairnshire, Inverness-shire and Leeds", {"Highland", "Leeds"}),
        ],
    )  # fmt: skip
    def test_it_adds_nothing(self, country, words, councils):
        assert ranked(country, words)[1:] == (councils, None)

    @pytest.mark.parametrize(
        "words, councils, note",
        [
            ("Medway, Kent and Leeds", {"Medway", "Leeds"}, "Kent is read as where Medway is"),
            ("Leeds and York, North Yorkshire", {"Leeds", "York"},
             "North Yorkshire is read as where York is"),
            ("Leeds, Bradford, West Yorkshire", {"Leeds", "Bradford"},
             "West Yorkshire is read as where they are"),
            ("Hackney, London and Kent", {"Hackney", "Maidstone", "Medway", "Swale"},
             "London is read as where Hackney is"),
            # Twice for the one name, and not as in "Leeds, England, Bradford, England"
            ("Leeds in Yorkshire, Medway in Kent, Kent", {"Leeds", "Medway"},
             "Kent is read as where Medway is"),
            # Bristol is a county too, and as wide as its council
            ("Leeds and Bristol, Avon", {"Leeds", "Bristol, City of"},
             "Avon is read as where Bristol is"),
            ("Leeds, West Yorkshire, West Yorkshire and Bradford", {"Leeds", "Bradford"},
             "West Yorkshire is read as where they are"),  # and says it once
            # Each has its county, and that of the first is a council as well
            ("Isle of Anglesey, Gwynedd and Wrexham, Clwyd", {"Isle of Anglesey", "Wrexham"},
             "Gwynedd is read as where Isle of Anglesey is"),
            ("York, North Yorkshire and Leeds, West Yorkshire", {"York", "Leeds"},
             "North Yorkshire is read as where York is"),
            # A county, and a region that holds the other two
            ("Shropshire, West Midlands and Herefordshire",
             {"Shropshire", "Telford and Wrekin", "Herefordshire, County of"},
             "West Midlands is read as where they are"),
            # Most of Lincolnshire is in the East Midlands, and not all
            ("Lincolnshire, East Midlands and Leeds", {"North Lincolnshire", "Lincoln", "Leeds"},
             "East Midlands is read as where Lincolnshire is"),
        ],
    )  # fmt: skip
    def test_a_note_where_it_could_be_one_more_of_the_list(self, country, words, councils, note):
        label, found, said = ranked(country, words)
        assert found == councils and said == f"{note}: this is {label}"

    @pytest.mark.parametrize(
        "words, only, outer",
        [
            ("Medway, Kent and Shropshire", "Medway and Shropshire", "Kent"),
            ("Telford and Wrekin, Shropshire and Leeds", "Telford and Wrekin and Leeds",
             "Shropshire"),
            ("Herefordshire, Telford and Wrekin, Shropshire",
             "Herefordshire and Telford and Wrekin", "Shropshire"),
            ("Cardiff, Wales and Scotland", "Cardiff and Scotland", "Wales"),
        ],
    )  # fmt: skip
    def test_or_a_question_where_that_is_as_likely(self, country, words, only, outer):
        """With the two lists that it can be, each of which is ranked as it stands there."""
        both = f"{only} and {outer}"
        with pytest.raises(LookupError, match=f"in two ways.*within '{only}', or within '{both}'"):
            ranked(country, words)
        councils = ranked(country, only)[1]
        assert ranked(country, both)[1:] == (councils | ranked(country, outer)[1], None)

    @pytest.mark.parametrize(
        "words, name, outer",
        [
            ("Kent, Munster", "Kent", "Munster"),  # was all of both
            ("Cork and Dublin, Munster", "Dublin", "Munster"),
            ("Leeds in Kent and York", "Leeds", "Kent"),
            ("Leeds and York, Kent", "York", "Kent"),
            ("Leeds and York in Northern Ireland", "York", "Northern Ireland"),
            ("Leeds, Cardiff, London", "Cardiff", "London"),
            (
                "Lincolnshire, Yorkshire and The Humber",
                "Lincolnshire",  # less than half of it is
                "Yorkshire and The Humber",
            ),
        ],
    )
    def test_one_that_does_not_hold_the_name_before_it_is_a_question(
        self, country, words, name, outer
    ):
        with pytest.raises(LookupError, match=f"find '{name}' in '{outer}': leave {outer} out of"):
            ranked(country, words)

    @pytest.mark.parametrize(
        "words, counties",
        [
            ("Nairnshire, Highland", {"Nairnshire"}),  # was one neighbourhood of it
            ("Nairnshire in Highland", {"Nairnshire"}),  # was all of Highland
            ("Nairnshire (Highland, UK)", {"Nairnshire"}),
            ("Nairnshire and Inverness-shire", {"Nairnshire", "Inverness-shire"}),
            ("Nairnshire, Inverness-shire", {"Nairnshire", "Inverness-shire"}),
            ("Nairnshire and Inverness-shire, Highland", {"Nairnshire", "Inverness-shire"}),
            ("Cork City and Cork", {"Cork"}),
            ("Kincardineshire, Aberdeenshire", {"Kincardineshire"}),  # a council and a county
        ],
    )
    def test_a_county_may_be_a_part_of_a_council(self, country, words, counties):
        """The old counties of Scotland, as postal addresses have them."""
        where, *_, note = ranking._within(country, words, None)
        rows = country.features.filter(where)
        assert set(rows["county"]) == counties and not note
        assert rows.height == country.features.filter(pl.col("county").is_in(counties)).height

    def test_a_town_with_its_county_is_the_town(self, country):
        """And not the council that has more in its name."""
        assert ranked(country, "Dagenham, London")[0] == "within 10 km of Dagenham"

    def test_an_old_county_is_a_county(self, country):
        """Today's counties hold it in parts, so by their number it would be a region."""
        both = ranked(country, "Kent")[1] | ranked(country, "Middlesex")[1]
        assert ranked(country, "Kent, Middlesex")[1] == both

    def test_in_the_middle_of_a_list_it_is_one_of_it(self, country):
        three = {"Leeds", "Maidstone", "Medway", "Swale", "York"}
        assert ranked(country, "Leeds, Kent, York")[1:] == (three, None)
        every = within_region("London", "Scotland", "Wales")
        assert ranked(country, "London, Scotland and Wales")[1:] == (every, None)
        york = {"Hackney", "York", "North Yorkshire"}
        assert ranked(country, "Hackney, North Yorkshire and York, UK")[1:] == (york, None)

    @pytest.mark.parametrize(
        "name, outer",
        [("Shropshire", "West Midlands"), ("Cork", "Munster"), ("Kent", "South East"),
         ("Lincolnshire", "East Midlands"), ("Yorkshire", "England")],
    )  # fmt: skip
    def test_a_county_is_the_same_with_what_it_is_in(self, country, name, outer):
        """ "Shropshire, West Midlands" was the council alone, and "Kent (South East)" ten
        kilometres around a hamlet."""
        alone = ranked(country, name)
        for words in (f"{name}, {outer}", f"{name} in {outer}", f"{name} ({outer})"):
            assert ranked(country, words) == alone, words


JOINTS = (
    " and ", ", and ", " or ", ", or ", " & ", ", & ", " + ", "; ", "/", " a ", ", a ", " ac ",
    " agus ", ", agus ", " is ", " neu ", " nó ", " no ",
)  # fmt: skip


class TestTheWordThatJoins:
    @pytest.mark.parametrize("joint", JOINTS)
    def test_with_a_comma_before_it_or_in_another_language(self, country, joint):
        """ "Limerick, Clare, and Cork" was only Cork City of the county, for its last name was
        "and Cork", and "Kent, Surrey, and Sussex" was refused for "and Sussex"."""
        cork = {"Cork City", "Cork County"}
        for words, councils in (
            (f"Kerry{joint}Cork", {"Kerry"} | cork),
            (f"Limerick, Clare{joint}Cork", {"Limerick", "Clare"} | cork),
            (f"Leeds{joint}the North East", {"Leeds"} | within_region("North East")),
            (f"Newry, Mourne and Down{joint}York", {"Newry, Mourne and Down", "York"}),
        ):
            assert ranked(country, words)[1:] == (councils, None), words

    def test_a_name_can_have_the_word_or_a_comma_before_it(self, country):
        for words in ("Newry, Mourne, and Down", "Newry, Mourne, & Down"):
            assert ranked(country, words)[1:] == ({"Newry, Mourne and Down"}, None)
        name = "Siorrachd Àir a Tuath"  # North Ayrshire
        assert ranked(country, name) == (name, {"North Ayrshire"}, None)
        assert ranked(country, f"{name} agus Leeds")[1] == {"North Ayrshire", "Leeds"}

    def test_a_county_of_several_councils_in_irish(self, country):
        """ "Corcaigh agus Ciarraí" was the city of Cork, and Kerry."""
        cork = {"Cork City", "Cork County"}
        assert ranked(country, "Corcaigh")[1] == ranked(country, "Cork")[1] == cork
        assert ranked(country, "Corcaigh agus Clare")[1] == cork | {"Clare"}
        assert ranked(country, "Baile Átha Cliath nó Clare")[1] == {
            "Dublin City",
            "Fingal",
            "Clare",
        }

    def test_brackets_and_semicolons_are_not_lost_with_an_ampersand(self, country):
        """The "&" of a county's name is read as "and", and the rest of the words were folded."""
        for words in ("Hackney & Leeds (UK)", "Medway; Hackney & Leeds", "Medway/Herts & Leeds"):
            assert search.bare_county(country, words) == words
        assert search.bare_county(country, "Tyne & Wear") == "Tyne and Wear"


class TestACouncilOfSeveralNames:
    """ "Windsor, Maidenhead and Slough" was refused: "only councils can be joined, not Windsor
    and Maidenhead"."""

    JOINED = [council for council, *_ in COUNCILS if " and " in council]

    @pytest.mark.parametrize("council", JOINED)
    def test_is_found_in_a_list_by_all_of_its_names(self, country, council):
        names = re.split(r", | and ", council.replace(" City", ""))
        commas, backwards = ", ".join(names), ", ".join(names[::-1])
        for words in (
            f"{commas} and Leeds", f"Leeds, {commas}", f"Leeds and {' & '.join(names)}",
            f"{commas}, Leeds and York", f"{backwards} and Leeds", f"{'/'.join(names)}/Leeds",
        ):  # fmt: skip
            label, councils, note = ranked(country, words)
            assert councils - {"York"} == {council, "Leeds"}, words
            assert council in label and note is None, words

    @pytest.mark.parametrize("council", JOINED)
    def test_and_by_each_of_them(self, country, council):
        for name in re.split(r", | and ", council):
            if fold(name) not in search.NI_COUNTIES and name != "Mid":
                # The county that ends with "Kinross" has more in it
                assert ranked(country, f"{name} and Leeds")[1] >= {council, "Leeds"}, name

    @pytest.mark.parametrize(
        "words, label",
        [
            ("Barking council, Dagenham council and Leeds", "Barking and Dagenham and Leeds"),
            ("Dagenham council and Barking council", "Barking and Dagenham"),
        ],
    )  # fmt: skip
    def test_and_with_a_council_after_each_of_them(self, country, words, label):
        """ "Barking council and Dagenham council" was ten kilometres around Barking."""
        assert ranked(country, words)[::2] == (label, None)

    @pytest.mark.parametrize(
        "words, label, note",
        [
            ("Bath and Leeds", "Bath and North East Somerset and Leeds",
             "Bath is read as the council it is in"),
            ("Lincoln and Newark", "Lincoln and Newark and Sherwood",
             "Newark is read as the council it is in"),
            ("Bute and Leeds", "Argyll and Bute and Leeds",
             "Bute is read as the council it is in"),
            ("Newark, Leeds and Bute", "Newark and Sherwood, Leeds and Argyll and Bute",
             "Newark and Bute are read as the councils they are in"),
            ("Bournemouth, Poole and Leeds", "Bournemouth, Christchurch and Poole and Leeds",
             "Bournemouth and Poole are read as the council they are in"),
        ],
    )  # fmt: skip
    def test_a_town_is_less_than_its_council(self, country, words, label, note):
        got, _, said = ranked(country, words)
        assert got == label and said.startswith(note) and said.endswith(f": this is {label}")

    def test_each_council_is_named_once(self, country):
        """Some of it, then another, then the rest."""
        label, councils, note = ranked(country, "Bath, Leeds and North East Somerset")
        assert label == "Bath and North East Somerset and Leeds"
        assert note.endswith(f"in: this is {label}")
        assert councils == {"Bath and North East Somerset", "Leeds"}

    def test_and_by_all_of_them_alone(self, country):
        for words in ("Kinross and Perth", "Kinross & Perth, Scotland", "Perth & Kinross"):
            assert ranked(country, words)[::2] == ("Perth and Kinross", None), words
        assert ranked(country, "Earra-Ghàidheal agus Bòd")[0] == "Argyll and Bute"
        assert ranked(country, "Newry, Mourne, Down")[0] == "Newry, Mourne and Down"
        # A place and what it is in, as any two with a comma may be
        assert ranked(country, "Poole, Bournemouth")[0] == "within 10 km of Poole"
        assert ranked(country, "Brighton, Hove")[0] == "within 10 km of Brighton"
        # North Ayrshire, and the beginning of a list of it and South Ayrshire
        north, more = "Siorrachd Àir a Tuath", "Siorrachd Àir a Tuath agus Siorrachd Àir"
        assert scopes._names_joined(north) != scopes._names_joined(more)

    def test_a_county_of_several_names(self, country):
        label, councils, note = ranked(country, "Tyne, Wear and Leeds")
        assert (label, note) == ("Tyne and Wear and Leeds", None) and len(councils) == 6
        assert ranked(country, "Yorkshire, the Humber and Wales")[0].startswith("Yorkshire and The")


class TestAListOfAnyLength:
    """A name is looked for once, and a list is refused by the first names that are none: what
    it costs to read doesn't grow with its length."""

    @pytest.fixture
    def work(self, monkeypatch) -> dict[str, int]:
        done = {"search": 0, "look up": 0, "scope": 0}

        def count(module, name: str, what: str) -> None:
            real = getattr(module, name)

            def counted(*args, **kwargs):
                done[what] += 1
                return real(*args, **kwargs)

            monkeypatch.setattr(module, name, counted)

        count(search.process, "extract", "search")  # twice a search: the places, then the areas
        count(scopes, "lookup_code", "look up")
        count(scopes, "scope_councils", "scope")
        search._scanned.cache_clear()
        return done

    @pytest.mark.parametrize(
        "words",
        [
            # Nothing to look for at all
            ",", "/", ", , , ,", "/ " * 100, ", &" * 60, " , and" * 30, "() " * 60,
            # Words that are no names, and names again and again
            "a, " * 60, "st agus " * 25, "LS6; " * 40, "in neu or " * 20, "north and/or " * 15,
            "Leeds, " * 28, "Perth and Kinross and/or " * 8, "Lincolnshire, East Midlands, " * 6,
            "Headingley" + ", Leeds" * 27,
            # Every one another
            " and ".join(f"Nowhere{x}" for x in "abcdefghijklmno"),
            ", ".join(f"in {x}{y}" for x in "abcdef" for y in "xyz"),
            " and ".join(f"{x}x (y{x})" for x in "abcdefghijklmno"),
            "/".join("abcdefghijklmnopqrstuvwxyz" * 3),
        ],
    )  # fmt: skip
    def test_is_read_with_a_few_searches(self, country, work, words):
        with contextlib.suppress(LookupError):
            ranked(country, words[:200])
        assert work["search"] <= 2 * 9 and work["look up"] <= 9 and work["scope"] <= 25, work

    def test_councils_are_found_without_one(self, country, work):
        councils = "Leeds, Bradford, York, Medway, Swale, Hackney, Islington, Camden, Edinburgh"
        label, _, note = ranked(country, f"{councils} and Cumbria")
        assert label == f"{councils} and Cumbria" and note is None
        # Whatever kind they are said to be
        for kind in ("{} Council", "{} City Council", "London Borough of {}", "{} district"):
            six = " and ".join(map(kind.format, councils.split(", ")[:6]))
            assert ranked(country, six)[0] == "Leeds, Bradford, York, Medway, Swale and Hackney"
        assert work["search"] == 0

    @pytest.mark.parametrize("council", ["City of London", "Bristol, City of"])
    def test_a_citys_council_is_not_left_out(self, country, council):
        """ "Leeds council and City of London council" was Leeds, with no word of the other."""
        for words in ("Leeds council and {} council", "{} council, Medway council and Leeds"):
            councils = ranked(country, words.format(council))[1]
            assert councils - {"Medway"} == {"Leeds", council}, words

    @pytest.mark.parametrize(
        "words, label",
        [
            # What the council is called, and no list
            ("Limerick City and County Council", "Limerick"),
            ("Limerick City & County Council and Leeds", "Limerick and Leeds"),
            ("Kerry, Limerick City and County Council", "Kerry and Limerick"),
            # Two councils of one name: it was the first alone
            ("Cork City Council and Cork County Council", "Cork and Cork County"),
            ("Cork County Council, Cork City Council and Leeds", "Cork County, Cork and Leeds"),
        ],
    )
    def test_the_councils_of_a_city_and_of_its_county(self, country, words, label):
        councils = {
            "Limerick": {"Limerick"}, "Leeds": {"Leeds"}, "Kerry": {"Kerry"},
            "Cork": {"Cork City"}, "Cork County": {"Cork County"},
        }  # fmt: skip
        found, its, note = ranked(country, words)
        assert (found, note) == (label, None)
        assert its == set().union(*(councils[n] for n in re.split(", | and ", label)))

    @pytest.mark.parametrize("city", ["Cork", "Nottingham", "York"])
    def test_a_council_for_both_is_not_made_up(self, country, city):
        """ "Nottingham City and County Council" was the city alone, with no word of the county."""
        with pytest.raises(LookupError):
            ranked(country, f"{city} City and County Council")

    def test_a_name_that_is_none_is_said_once_and_the_first_of_many_do(self, country):
        with pytest.raises(LookupError, match="joined, not Ambridge and Borchester: rank"):
            ranked(country, "Ambridge, Borchester, Ambridge and Leeds")
        names = " and ".join(f"Nowhere{x}" for x in "abcdefg")
        with pytest.raises(LookupError, match="not Nowherea, Nowhereb and Nowherec: rank"):
            ranked(country, names)

    def test_eight_that_go_by_another_name_are_ranked_and_no_more(self, country):
        """ "Hull, Stoke, Newcastle, Southend and Brighton" was refused."""
        short = "Hull, Newcastle, Dagenham, Wrekin, Sherwood, Furness, Bute and Brighton"
        label, councils, _ = ranked(country, short)
        assert label.startswith("Kingston upon Hull, Newcastle upon Tyne, Barking and Dagenham, ")
        assert label.endswith("Argyll and Bute and Brighton and Hove") and len(councils) == 8
        with pytest.raises(LookupError, match="has too many names to look for at once: rank"):
            ranked(country, f"{short} and Craigavon")


class TestAWordThatIsRepeated:
    """A word that is said again and again in a name is looked up once: in the search, for a
    ranking and for a profile."""

    @pytest.fixture
    def looked_up(self, monkeypatch) -> list[str]:
        """Every text that all the names are compared with."""
        texts, scan = [], search._scanned.__wrapped__

        def scanned(store, query, limit, locale):
            texts.append(query)
            return scan(store, query, limit, locale)

        monkeypatch.setattr(search, "_scanned", scanned)
        return texts

    @pytest.mark.parametrize("read", [ranked, search.search_place, search.resolve_area])
    @pytest.mark.parametrize(
        "words",
        [
            "Headingley {}", "{} Headingley", "Leeds Headingley {}", "Nowton {}", "{}",
            "Headingley LS6 {}", "Headingley, {}",
        ],
    )  # fmt: skip
    @pytest.mark.parametrize("word", ["council", "city", "Leeds", "Nowhere", "station"])
    def test_is_looked_up_once(self, country, looked_up, read, words, word):
        def look_up(times: int) -> list[str]:
            looked_up.clear()
            with contextlib.suppress(LookupError):
                read(country, words.format(" ".join([word] * times)))
            return list(looked_up)

        assert look_up(12) == look_up(1)

    @pytest.mark.parametrize("read", [ranked, search.search_place, search.resolve_area])
    @pytest.mark.parametrize("kinds", ["city council", "town station", "council city town"])
    def test_nor_are_kinds_of_place_that_take_turns(self, country, looked_up, read, kinds):
        def look_up(times: int) -> int:
            looked_up.clear()
            with contextlib.suppress(LookupError):
                read(country, " ".join(["Headingley", *[kinds] * times]))
            return len(set(looked_up))

        assert look_up(8) == look_up(2)

    def test_and_names_what_it_did_before(self, country):
        assert ranked(country, "Leeds Leeds Leeds")[::2] == ("Leeds", None)
        assert ranked(country, "Leeds city council city council") == ranked(country, "Leeds")
        [headingley] = search.search_place(country, "Headingley council council council", 1)
        assert headingley.name == "Headingley"

    @pytest.mark.parametrize(
        "name", ["New Town town centre", "Cupar South South East", "Perth Perth and Kinross"]
    )
    def test_twice_may_be_right(self, country, name):
        assert search._reference(country, name) == name


def spellings(names: list[str], outers: list[str | None], around_all: str | None) -> set[str]:
    """One list of names, written as people do: with every joint, with what each of them is in
    after it, and with what the last or all of them are in at the end."""
    lists = [names]
    for form in ("{}, {}", "{} ({})", "{} in {}"):
        said = [form.format(n, o) if o else n for n, o in zip(names, outers, strict=True)]
        ends = [form.format(names[-1], o) for o in (outers[-1], around_all) if o]
        lists += [said, [said[0], *names[1:]], *([*names[:-1], end] for end in ends)]
    out = {joint.join(these) for these in lists for joint in (*JOINTS, ", ")}
    return out | {", ".join(n[:-1]) + joint + n[-1] for n in lists for joint in JOINTS}


class TestEverySpellingOfAList:
    """Two of the faults above were spellings that nobody had tried. Every way to write one list
    has to rank the same small areas, or be refused, or say in the note what it left out. The
    same check on 300 lists of the full data is how the rules were found."""

    @pytest.mark.parametrize("pack, lists", [("country", 40), ("demo", 15)])
    def test_ranks_the_same_or_says_so(self, country, pack, lists):
        store = country if pack == "country" else Store(serve_dir=DEMO)
        councils = set(store.features["lad_nm"])
        names = sorted(councils | set(store.county_names.values()))
        outers = [*store.region_names.values(), *store.county_names.values(), "UK"]
        holds = {outer: search.scope_councils(store, outer) for outer in outers}
        chance = random.Random(17)

        def ids(words: str) -> tuple[set[str], str | None]:
            where, *_, note = ranking._within(store, words, None)
            return set(store.features.filter(where)["lsoa21cd"]), note

        same = refused = 0
        for _ in range(lists):
            these = chance.sample(names, chance.choice((2, 3)))
            wanted = set().union(*(ids(name)[0] for name in these))
            own = [search.scope_councils(store, name) for name in these]
            around = [
                [o for o in outers if mine < holds[o]] for mine in own
            ]  # what holds a name, and is not of its size
            all_of_them = [o for o in outers if set().union(*own) < holds[o]]
            picked = [chance.choice(found) if found else None for found in around]
            every = sorted(spellings(these, picked, chance.choice(all_of_them or [None])))
            for words in chance.sample(every, 16):  # of some two hundred
                try:
                    found, note = ids(words)
                except LookupError:
                    refused += 1
                    continue
                assert found == wanted or note, words
                same += found == wanted
        assert same > 5 * refused  # and few are refused


def is_itself(store: Store, name: str) -> bool:
    """Whether a ranking within a name is of what has it: the area or the place of the name, or
    one that is better known by it, in short ("Barton") or without its article."""
    label, _, _ = ranked(store, name)
    if fold(name) in (fold(label), fold(label.removeprefix("within 10 km of "))):
        return True
    [first] = search.search_place(store, name, 1)
    names = {fold(n) for n in scopes._own_names(store, first)}
    bare = search.ARTICLE.sub("", fold(name))
    return bool({fold(name), bare} & names) and fold(first.name) in fold(label)


class TestTheWholeNameFirst:
    """Six neighbourhoods were refused by the name that the page prints for them: it was cut at
    its first comma, or taken for a part of a town."""

    @pytest.mark.parametrize(
        "name", ["Royston South, West & East", "Town North, University & Rhos-ddu"]
    )
    def test_a_neighbourhood_with_a_part_and_a_comma(self, country, name):
        [council] = country.areas.filter(pl.col("name") == name)["lad_nm"]
        for words in (name, name.lower(), name.replace("&", "and"), f"{name}, {council}"):
            assert ranked(country, words) == (name, {council}, None)
        assert ranked(country, name, 5)[::2] == (f"within 5 km of {name}", None)

    @pytest.mark.parametrize(
        "name, around",
        [
            ("Royston South, West & East", "Hertfordshire"),
            ("Town North, University & Rhos-ddu", "Wales"),
            ("Bournemouth, Christchurch and Poole", "Dorset"),  # was 10 km around Bournemouth
            ("Newry, Mourne and Down", "Northern Ireland"),
            ("Telford and Wrekin", "Shropshire"),
        ],
    )
    def test_with_what_it_is_in(self, country, name, around):
        for after in (f", {around}", f", {around}, UK", f" in {around}", f" ({around})"):
            assert ranked(country, name + after)[::2] == (name, None), after

    def test_it_stays_in_the_language_it_was_asked_in(self, country):
        name = "Cola, Muile agus Tiriodh"
        for words in (name, f"{name}, Argyll and Bute", f"{name}, Scotland"):
            assert ranked(country, words) == (name, {"Argyll and Bute"}, None)

    def test_however_it_is_spaced_or_was_decoded(self, country):
        for words in ("Royston  South ,  West & East , England", "Cola, Muile agus Tiriodh "):
            assert scopes.printed(country, words), words
        assert scopes.printed(country, "An TrÃ¡ MhÃ³r A").name == "An Trá Mhór A"

    def test_an_in_may_be_its_own(self, country):
        name = "Sherburn in Elmet & South Milford"
        for words in (name, f"{name}, North Yorkshire", f"{name} in Yorkshire"):
            assert ranked(country, words)[::2] == (name, None), words
        assert scopes._with_a_comma(country, "Sherburn in Elmet, York") == "Sherburn in Elmet, York"
        assert scopes._with_a_comma(country, "York in Yorkshire") == "York, Yorkshire"

    def test_not_with_what_it_is_not_in(self, country):
        for words in ("Town North, University & Rhos-ddu, Scotland", "Royston North, Leeds"):
            assert scopes.printed(country, words) is None

    def test_the_commas_of_its_name_are_no_address(self, country, monkeypatch):
        """ "… is beside Leeds and not in it"."""
        monkeypatch.setattr(search, "NEXT_DOOR_KM", 9999)
        name = "Royston, Leeds, Ash & Mourne"
        for words in (name, f"{name}, North Hertfordshire"):
            assert ranked(country, words) == (name, {"North Hertfordshire"}, None)

    def test_other_names_are_the_searchs(self, country):
        """ "North Yorkshire" is the county, which is wider than its council; "Headingley, Leeds"
        is the suburb and what is around it."""
        for words in ("North Yorkshire", "Headingley", "Headingley, Leeds"):
            assert scopes.printed(country, words) is None
        assert ranked(country, "North Yorkshire")[1] == {"York", "North Yorkshire"}

    @pytest.mark.parametrize("pack", ["country", "demo"])
    def test_every_name_that_a_pack_prints_is_ranked_as_itself(self, country, pack):
        store = country if pack == "country" else Store(serve_dir=DEMO)
        names = {
            name
            for row in store.areas.iter_rows(named=True)
            for column, name in row.items()
            if column.startswith("name") and name
        } | set(store.county_names.values())  # fmt: skip
        assert len(names) > 100
        assert [name for name in sorted(names) if not is_itself(store, name)] == []

    def test_two_of_one_name_are_told_apart_by_the_search(self, country, monkeypatch):
        twice = pl.concat([country.areas, country.areas.filter(pl.col("name") == "Royston North")])
        assert scopes.printed(country, "Royston North").name == "Royston North"
        monkeypatch.setattr(country, "areas", twice)
        rows = (twice["name"] == "Royston North").arg_true().to_list()
        monkeypatch.setattr(country, "areas_called", {"royston north": rows})
        codes = iter(["E02000001", "E02000002"])
        found = scopes.lookup_code
        monkeypatch.setattr(
            scopes, "lookup_code",
            lambda *a: found(*a).model_copy(update={"code": next(codes)}),
        )  # fmt: skip
        assert scopes.printed(country, "Royston North") is None


class TestAnAreaWithoutABorder:
    @pytest.mark.parametrize(
        "words, held_by, councils",
        [
            ("Ulster", "Cavan, Donegal, Monaghan and Northern Ireland",
             {"Cavan", "Donegal", "Monaghan"} | within_region("Northern Ireland")),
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
            ("Highlands and Islands", "Highland, Argyll and Bute, Moray, Na h-Eileanan Siar, "
             "Orkney Islands and Shetland Islands",
             {"Highland", "Argyll and Bute", "Moray", "Na h-Eileanan Siar", "Orkney Islands",
              "Shetland Islands"}),
            # Was East Ayrshire alone, and two of the four, by the counties that end with the word
            ("Ayrshire", "East Ayrshire and North Ayrshire", {"East Ayrshire", "North Ayrshire"}),
            ("the Lothians", "Edinburgh, East Lothian, Midlothian and West Lothian", LOTHIAN),
            ("Lothian", "Edinburgh, East Lothian, Midlothian and West Lothian", LOTHIAN),
            # Test Valley is nearly of the name, and Ledgemoor a hamlet a letter away
            ("Tees Valley", "Stockton-on-Tees", {"Stockton-on-Tees"}),
            ("Sedgemoor", "Somerset", {"Bath and North East Somerset", "North Somerset"}),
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

    def test_two_counties_that_have_the_word_are_not_the_old_one(self, country):
        assert search.county_scope(country, "Lothian") is None
        assert ranked(country, "Lothian and Moray")[1] == LOTHIAN | {"Moray"}

    def test_a_county_for_its_council(self, country):
        """ "Kent County Council" was ten kilometres around a hamlet called Kent."""
        kent = {"Maidstone", "Medway", "Swale"}
        for words in ("Kent County Council", "the Kent County Council", "Kent council"):
            note = f"The data has no border for {words}: this is all of the county of Kent"
            assert ranked(country, words) == ("Kent", kent, note)
        assert ranked(country, "Kent council and Leeds City Council")[1] == kent | {"Leeds"}
        # These have a border, or are no English county
        assert ranked(country, "Shropshire Council")[::2] == ("Shropshire", None)
        assert ranked(country, "Cork County Council") == ("Cork County", {"Cork County"}, None)
        assert scopes.without_a_border(country, "Dublin council", "en") is None

    def test_in_scotland_it_is_the_council_and_not_the_county_of_its_name(self, country):
        """The county Angus is without Monifieth, which the council has."""
        tayside = scopes.without_a_border(country, "Tayside", "en")
        assert "Monifieth" in set(country.features.filter(tayside.inside)["msoa_name"])
        angus = scopes._held_by(country, "Angus", "en")
        assert country.features.filter(angus.inside).height == 3

    def test_the_note_reaches_the_result(self, country, store, monkeypatch):
        monkeypatch.setattr(ranking, "_within", lambda *a: (
            pl.lit(True), "Avon (Bristol)", None, "Avon (Bristol)", None, None, None, "No border."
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
            ("East Berkshire", "Berkshire"),  # was West Berkshire
            ("North Derbyshire", "Derbyshire"),  # was North East Derbyshire
            # The North West, where Manchester is, was an answer to "North"
            ("North Manchester", "Manchester"),
            ("North West Manchester", "Manchester"),
            ("South Manchester", "Manchester"),
            ("East Perth and Kinross", "Perth and Kinross"),
            ("North Tyne and Wear", "Tyne and Wear"),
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

    @pytest.mark.parametrize(
        "words, label",
        [
            ("West Norfolk", "King's Lynn and West Norfolk"),
            ("Sheppey East", "Sheppey East"),
            ("Denton North Yorkshire", "within 10 km of Denton"),
            ("South West North Somerset", "North Somerset"),
            ("South West, North Somerset", "North Somerset"),
            ("South East, Swale", "Swale"),
            ("Manchester North West", "Manchester"),
            ("East Leigh", "within 10 km of Eastleigh"),
            ("West Park LS1", "within 10 km of West Park"),
        ],
    )
    def test_a_part_that_has_a_border_is_ranked(self, country, words, label):
        assert ranked(country, words)[::2] == (label, None)

    @pytest.mark.parametrize(
        "words, names, others",
        [
            ("East Cheshire", ["Cheshire East"], ["Cheshire West and Chester"]),
            ("West Cheshire", ["Cheshire West and Chester"], ["Cheshire East"]),
            ("North Ripon", ["Ripon North & West"], ["Ripon South & East", "Ripon North West"]),
            ("South Midlothian", ["Rural South Midlothian"], ["Midlothian"]),
            ("North East Derbyshire", ["North East Derbyshire"], ["North Derbyshire"]),
            ("East Derbyshire", [], ["North East Derbyshire"]),
            ("East Worcester", ["Worcester East"], ["Worcester Park East"]),  # it is in Sutton
            # A compass point beside the words is of the same name
            ("East Bromwich", [], ["West Bromwich East & Kenrick Park"]),
            ("South", [], ["South Ayrshire"]),
        ],
    )
    def test_a_part_goes_by_its_own_name(self, words, names, others):
        assert [n for n in (*names, *others) if scopes._is_the_part(words, n)] == names

    @pytest.mark.parametrize(
        "words, label",
        [
            ("Weston super mere", "within 10 km of Weston-super-Mare"),
            ("Newcastle upon Tine", "Newcastle upon Tyne"),
            ("Bradfrd", "Bradford"),
            ("Bradfrod", "Bradford"),
            ("Headingly Leeds", "within 10 km of Headingley"),
            ("Headingly, Leeds", "within 10 km of Headingley"),
            ("Blenau Gwent", "Blaenau Gwent"),  # and Gwent is where it is
            ("Brighton and Hova", "Brighton and Hove"),
            ("Stockton-o-Tees", "Stockton-on-Tees"),
            ("Nort Tyneside", "North Tyneside"),
            ("Bath and Noth East Somerset", "Bath and North East Somerset"),
            ("North East Darbyshire", "North East Derbyshire"),
        ],
    )
    def test_a_name_with_a_letter_wrong_is_ranked_and_the_note_says_which(
        self, country, words, label
    ):
        """396 of 786 names with one letter wrong were refused, 365 of them with the right name
        in the refusal."""
        assert ranked(country, words)[::2] == (
            label,
            f"Nothing is called {words!r}: this is {label}",
        )

    @pytest.mark.parametrize("words", ["Weston super Mare", "Kings Lynn and West Norfolk"])
    def test_a_hyphen_or_an_apostrophe_is_no_letter(self, country, words):
        assert ranked(country, words)[2] is None

    @pytest.mark.parametrize("words, name", [("Rome", "Frome"), ("Ledge", "Ledgemoor")])
    def test_another_name_with_a_letter_more_is_no_answer(self, country, words, name, monkeypatch):
        """The first letter is seldom the wrong one, and "Paris" is no part of South Parish."""
        found = search.search_place(country, name)
        monkeypatch.setattr(ranking, "search_place", lambda *_: found)
        with pytest.raises(LookupError, match=f"'{words}'. The nearest name is {name}"):
            ranked(country, words)

    def test_a_name_that_exists_is_not_another_with_letters_wrong(self, country, monkeypatch):
        """ "Central Waterford" is not Central Watford."""
        watford = search.search_place(country, "Leeds City Centre")[0]
        watford = watford.model_copy(update={"name": "Central Watford"})
        monkeypatch.setattr(ranking, "search_place", lambda *_: [watford])
        label, councils, note = ranked(country, "Central Waterford")
        assert (label, councils) == ("Waterford", {"Waterford"})
        assert note.startswith("The data has nothing for 'Central Waterford' by itself")

    def test_the_rest_of_the_words_may_be_a_town_that_agrees(self, country):
        """ "Saltaire Shipley": both are in Bradford."""
        assert ranked(country, "Hyde Park Headingley")[::2] == ("within 10 km of Hyde Park", None)
        [place] = search.search_place(country, "Hyde Park", 1)
        assert scopes.unread(country, "Hyde Park York", place) == ["york"]

    def test_the_name_of_a_place_is_no_other_misspelt(self, country):
        """Strond is in Harris, and a list that had it was of Stroud in Gloucestershire."""
        for strond in ("Strond", "Strond district", "Strond Island"):
            assert scopes.meant_by(country, strond, []) == [], strond
            with pytest.raises(LookupError, match=f"can't be ranked as one.*not {strond}: rank"):
                ranked(country, f"{strond} and Leeds")
        assert ranked(country, "Strood district and Leeds")[0] == "Stroud and Leeds"

    def test_a_scottish_shire_is_its_towns(self, country):
        [place] = search.search_place(country, "Portree", 1)
        peebles = place.model_copy(update={"name": "Peebles"})
        assert scopes.unread(country, "Peeblesshire", peebles) == []
        assert scopes.unread(country, "Peebles Shire Hall", peebles)

    @pytest.mark.parametrize(
        "words, name, nearly",
        [
            ("Middelsborough East", "Middlesbrough East", True),  # two letters in a long word
            ("Bilton", "Bolsover", False),
            ("Bilton East", "Bolton East", True),
            ("Belten East", "Bolton East", False),  # two in a short one
            ("Kent East", "Kent West", False),
            ("Parish", "Parish South", False),
            ("BANES", "Barnes", False),  # a short one is a letter from too many
            ("Leds", "Leeds", False),
            # Whatever stands beside it: the islands are off Galway, and Arun is in Sussex
            ("Aran Islands", "Arun", False),
            ("Isle of Aran", "Arun", False),
            ("Lewis Island", "Lewes", False),
            ("Isle of Thanet", "Thanet", True),
            ("Isle of Wigth", "Isle of Wight", True),
            ("Camdn council", "Camden", True),
            ("Dery city", "Derby", False),
            ("Glasgo", "Glasgow", True),
        ],
    )
    def test_how_far_a_misspelt_name_may_be(self, words, name, nearly):
        assert scopes._nearly(words, name) is nearly

    def test_a_short_slip_is_asked_about(self, country):
        """ "BANES" is short for Bath and North East Somerset, and was Barnes in London."""
        with pytest.raises(LookupError, match="Couldn't find 'BANES'"):
            ranked(country, "BANES")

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
        for words in (*refs, "Leeds, West Yorkshire", "Leeds West Yorkshire",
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


class TestOnlyAPartOfTheName:
    """What is ranked has more in its name than was asked, and nothing said so."""

    @pytest.mark.parametrize(
        "words, label",
        [
            ("Ribble", "South Ribble"),
            ("Jericho", "Osney, Jericho & Port Meadow"),
            ("Lochaber", "Lochaber"),
        ],
    )
    def test_is_said(self, country, words, label):
        note = f"Nothing is called {words!r} by itself: this is {label}"
        assert ranked(country, words)[::2] == (label, None if words == label else note)

    def test_not_of_a_council_or_a_town_that_goes_by_it(self, country):
        for words in ("Westmorland", "Argyll", "Orkney", "Hull", "Anglesey", "Newark", "Scilly",
                      "Shetland Isles"):  # fmt: skip
            assert ranked(country, words)[2] is None, words

    def test_a_region_around_a_city_and_the_middle_of_a_nation(self, country):
        for words, label in (("Leeds City Region", "Leeds"), ("the Oxford region", "Oxford"),
                             ("Central Scotland", "Scotland")):  # fmt: skip
            note = f"The data has nothing for {words!r} by itself: this is {label}"
            assert ranked(country, words)[::2] == (label, note)
        for words in ("Scotland", "the Yorkshire and The Humber region", "South West region"):
            assert ranked(country, words)[2] is None


class TestAlsoInASearch:
    """What the same review found in the search box and after a town's name."""

    def names(self, store: Store, words: str) -> list[tuple[str, str | None]]:
        return [(p.name, p.detail) for p in search.search_place(store, words, 1)]

    def test_a_neighbourhood_with_commas_is_not_the_first_place_in_it(self, country):
        """ "Croy, Dullatar and Banton, North Lanarkshire" was the village of Croy."""
        for words in ("Coll, Mull and Tiree", "Coll, Mull and Tiree, Argyll and Bute",
                      "Cola, Muile agus Tiriodh"):  # fmt: skip
            [first, *_] = search.search_place(country, words)
            assert (first.kind, first.name) == ("msoa", "Coll, Mull and Tiree"), words
            shown = words.removesuffix(", Argyll and Bute")  # in the language it was asked in
            assert ranked(country, words)[::2] == (shown, None), words
        osney = "Osney, Jericho & Port Meadow"
        assert ranked(country, f"{osney}, Oxford")[0] == osney
        assert search.one_area(country, f"{osney}, Oxford").name == osney

    def test_a_county_council_is_not_the_citys(self, country):
        """ "Cork County Council" was Cork City."""
        for words, council in (("Cork County Council", "Cork County"),
                               ("Dublin City Council", "Dublin City"),
                               ("Leeds City Council", "Leeds")):  # fmt: skip
            assert ranked(country, words)[1] == {council}, words
            assert search.one_area(country, words).name == council

    def test_a_region_said_to_be_one(self, country):
        for words in ("the North West region", "North West region"):
            assert ranked(country, words)[::2] == ("North West", None)
        assert ranked(country, "the Northern Ireland")[1] == within_region("Northern Ireland")

    @pytest.mark.parametrize(
        "words, centre, whole",
        [
            ("Edinburgh city centre", "Edinburgh (City of Edinburgh One)", "City of Edinburgh"),
            ("central Dublin, Ireland", "Dublin City One", "Dublin City"),
            ("Manchester city centre", "Manchester (Ancoats North & West)", "Manchester"),
        ],
    )
    def test_a_city_centre_is_compared_as_the_neighbourhood_there(
        self, country, words, centre, whole, monkeypatch
    ):
        """Edinburgh city centre was the Old Town in v0.7.3, and then the whole council."""
        # This pack has no measures
        columns = ("overall", "overall_pct", *(f"theme__{t}" for t in country.themes))
        scores = country.features.select(
            "lsoa21cd",
            *(pl.lit(50.0).alias(c) for c in columns),
            pl.lit("all").alias("headline_within"),
        )
        monkeypatch.setattr(compare, "scores_for", lambda *_: scores)
        monkeypatch.setattr(compare, "COMPARE_INDICATORS", [])
        monkeypatch.setattr(compare, "left_out", lambda *_: {})
        there, city = compare.compare_areas(country, [words, whole]).areas
        assert (there.level, there.name) == ("msoa", centre)
        assert (city.level, city.name) == ("lad", whole)
        # and its card says so, before the next comparison
        small, named = search.resolve_area(country, words)
        assert search.named_area(country, named) == ("msoa", there.code)
        assert country.features["msoa21cd"][country.lsoa_index[small]] == there.code

    def test_a_neighbourhood_called_city_centre_and_a_council_without_a_town(self, country):
        assert search.one_area(country, "Leeds city centre").name == "Leeds City Centre"
        assert search.one_area(country, "Camden town centre").name == "Camden"

    def test_the_centre_is_not_that_of_a_namesake(self, country):
        """Richmond is a town in North Yorkshire too."""
        there = search.one_area(country, "Richmond upon Thames town centre")
        assert (there.name, there.detail) == ("Richmond", "Richmond upon Thames")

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
