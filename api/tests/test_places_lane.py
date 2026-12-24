"""What the words for a place mean (v0.7.3's places lane): counties and their parts, a
name's whole words, and the part of a reference that names nothing.

On a gazetteer of a few real councils and places, so each test names the places a user
named; the services' own fixture is too small to hold two places of one name.
"""

import json
import math
import re
import time
from types import SimpleNamespace

import polars as pl
import pytest
from pydantic_ai import ModelRetry
from pydantic_ai.ui import StateDeps

from lix_api.agent import agent as assistant
from lix_api.agent.state import LiveabilityState
from lix_api.services import ranking, scopes, search
from lix_api.store import Store, to_bng

# code, council, region, [(county, small areas, residents of each)]
COUNCILS = [
    ("E08000029", "Solihull", "West Midlands", [("West Midlands", 1, 2000)]),
    ("E06000015", "Derby", "East Midlands", [("Derbyshire", 1, 2000)]),
    ("E06000010", "Kingston upon Hull, City of", "Yorkshire and The Humber",
     [("East Riding of Yorkshire", 1, 2000)]),
    ("E08000035", "Leeds", "Yorkshire and The Humber", [("West Yorkshire", 2, 2000)]),
    ("E06000014", "York", "Yorkshire and The Humber", [("North Yorkshire", 1, 2000)]),
    ("E06000065", "North Yorkshire", "Yorkshire and The Humber", [("North Yorkshire", 1, 2000)]),
    # The Tees divides this council between two counties
    ("E06000004", "Stockton-on-Tees", "North East",
     [("County Durham", 7, 1500), ("North Yorkshire", 3, 1500)]),
    ("E06000047", "County Durham", "North East", [("County Durham", 2, 2000)]),
    ("E06000023", "Bristol, City of", "South West", [("Bristol", 2, 2000)]),
    # One small area's centre lies a street inside Bristol's border: 1% of the council
    ("E06000024", "North Somerset", "South West", [("Bristol", 1, 200), ("Somerset", 10, 2000)]),
    ("E07000079", "Cotswold", "South West", [("Gloucestershire", 1, 2000)]),
    ("E06000019", "Herefordshire, County of", "West Midlands", [("Herefordshire", 1, 2000)]),
    ("E07000064", "Rother", "South East", [("East Sussex", 1, 2000)]),
    ("E07000110", "Maidstone", "South East", [("Kent", 1, 2000)]),
    ("E06000035", "Medway", "South East", [("Kent", 1, 2000)]),
    ("E07000091", "New Forest", "South East", [("Hampshire", 1, 2000)]),
    ("E09000022", "Lambeth", "London", [("Greater London", 1, 2000)]),
    ("S12000017", "Highland", "Scotland", [("Inverness", 3, 2000), ("Nairn", 1, 2000)]),
    ("S12000006", "Dumfries and Galloway", "Scotland",
     [("Dumfries", 2, 2000), ("Wigtown", 1, 2000)]),
    ("S12000048", "Perth and Kinross", "Scotland", [("Perth and Kinross", 1, 2000)]),
    ("S12000029", "South Lanarkshire", "Scotland", [("Lanarkshire", 1, 2000)]),
    ("W06000002", "Gwynedd", "Wales", [("Gwynedd", 1, 2000)]),
    ("W06000015", "Cardiff", "Wales", [("South Glamorgan", 1, 2000)]),
    ("N09000001", "Antrim and Newtownabbey", "Northern Ireland", [(None, 1, 2000)]),
    ("N09000005", "Derry City and Strabane", "Northern Ireland", [(None, 1, 2000)]),
    ("N09000011", "Ards and North Down", "Northern Ireland", [(None, 1, 2000)]),
    ("I06000004", "Cork City", "Ireland", [("Cork", 1, 2000)]),
    ("I06000005", "Cork County", "Ireland", [("Cork", 1, 2000)]),
    ("I06000007", "Dublin City", "Ireland", [("Dublin", 1, 2000)]),
    ("I06000008", "Dún Laoghaire-Rathdown", "Ireland", [("Dublin", 1, 2000)]),
    ("I06000012", "Kerry", "Ireland", [("Kerry", 1, 2000)]),
    ("I06000019", "Louth", "Ireland", [("Louth", 1, 2000)]),
    ("E08000021", "Newcastle upon Tyne", "North East", [("Tyne and Wear", 1, 2000)]),
    ("E06000033", "Southend-on-Sea", "East of England", [("Essex", 1, 2000)]),
    ("E07000098", "Hertsmere", "East of England", [("Hertfordshire", 1, 2000)]),
]  # fmt: skip
# Councils stand 28 km apart, in the order above, except these: 11 km from Bristol and from
# Lambeth
NEXT_TO = {"E06000024": 8.4, "E07000098": 16.4}
# The neighbourhood of a council that is not called its centre
NEIGHBOURHOOD = {"Derby": "Stratford Park"}
# name, type, council
PLACES = [
    ("Solihull", "Town", "E08000029"),
    ("Kingston upon Hull", "City", "E06000010"),
    ("Dingle", "Town", "I06000012"),
    ("Headingley", "Suburban Area", "E08000035"),
    ("Chapel Allerton", "Suburban Area", "E08000035"),
    ("Hebden Bridge", "Town", "E08000035"),
    ("Hebden", "Village", "E06000065"),
    ("Leeds", "City", "E08000035"),
    ("York", "City", "E06000014"),
    ("Yarm", "Town", "E06000004"),
    ("Rye", "Town", "E07000064"),
    ("Wrekenton", "Suburban Area", "E06000047"),
    ("Kentish Town", "Suburban Area", "E09000022"),
    ("Highlands Village", "Suburban Area", "E09000022"),
    ("Kent", "Hamlet", "E07000091"),
    ("Inverness", "City", "S12000017"),
    ("Nairn", "Town", "S12000017"),
    ("Portree", "Town", "S12000017"),
    ("Dumfries", "Town", "S12000006"),
    ("Wigtown", "Town", "S12000006"),
    ("Bristol", "City", "E06000023"),
    ("Perth", "City", "S12000048"),
    ("East Kilbride", "Town", "S12000029"),
    ("London", "City", "E09000022"),
    # The first Bangor and the first Blackrock are the ones a dropped scope answered with
    ("Bangor", "City", "W06000002"),
    ("Bangor", "City", "N09000011"),
    ("Derry", "City", "N09000005"),
    ("Blackrock", "Suburban Area", "N09000001"),
    ("Blackrock", "Suburban Area", "I06000008"),
    ("Blackrock", "Suburban Area", "I06000019"),
    ("Blackrock", "Suburban Area", "I06000004"),
    ("Cork", "City", "I06000004"),
    ("Dublin", "City", "I06000007"),
    ("Winchester", "City", "E07000091"),
    ("East Winch", "Village", "E07000091"),
    ("Beeston", "Suburban Area", "E08000035"),
    ("Beeston Hill", "Suburban Area", "E08000035"),
    ("New Town", "Suburban Area", "E06000024"),
    ("Clapham", "Suburban Area", "E09000022"),
    ("Clapham", "Village", "E06000065"),
    ("Lee", "Suburban Area", "E09000022"),
    ("Douglas", "Suburban Area", "I06000004"),
    ("Castle Douglas", "Town", "S12000006"),
    ("Isle of Man", "Hamlet", "S12000006"),
    ("City Centre", "Suburban Area", "W06000015"),
    ("Portishead", "Town", "E06000024"),
    ("Newport", "City", "W06000015"),
    ("Clifton", "Suburban Area", "E06000023"),
    ("Clifton", "Suburban Area", "E06000024"),
    ("Lower Easton", "Suburban Area", "E06000023"),
    ("Easton", "Village", "E06000024"),
    ("Upper Easton", "Suburban Area", "E06000023"),
    ("Upper Weston", "Suburban Area", "E06000024"),
    ("Leeds Bridge", "Town", "E07000110"),
    ("Camb", "Village", "E07000091"),
    ("Cambridge", "City", "E07000110"),
    ("Camberley Heath", "Suburban Area", "E07000110"),
    # Leeds has two small areas here and York one
    ("Hyde Park", "Suburban Area", "E06000014"),
    ("Hyde Park", "Suburban Area", "E08000035"),
    ("Portobello", "Suburban Area", "E08000035"),
    ("Portobello", "Suburban Area", "E06000014"),
    ("Stratford", "Town", "E07000091"),
    ("Stratford", "Other Settlement", "E09000022"),
    ("Stratford-upon-Avon", "Town", "E08000029"),
    ("Pinner", "Suburban Area", "E09000022"),
    ("Royal Leamington Spa", "Town", "E08000029"),
    ("Amington", "Suburban Area", "E08000029"),
    # Names that hold another's
    ("Hull Bridge", "Village", "E06000010"),
    ("Hullbridge", "Town", "E07000110"),
    ("Portishead Bridge", "Village", "E06000023"),
    ("Allerton Bywater Common", "Suburban Area", "E08000035"),
    ("Harbour", "Town", "E07000110"),
    ("The Harbour", "Village", "E07000110"),
    ("Antrim", "Town", "N09000001"),
    ("Holywood", "Town", "N09000011"),
    ("Hollywood", "Village", "I06000008"),
    ("Stirling", "City", "S12000048"),
    ("Newcastle upon Tyne", "City", "E08000021"),
    ("Newcastle", "Town", "N09000011"),
    ("Muir", "Village", "N09000005"),
    ("Muir Head", "Village", "N09000005"),
    ("Bridge", "Village", "E06000023"),
    ("Stratford Fields", "Village", "E07000110"),
    ("Nairn", "Suburban Area", "E08000035"),
    ("Dublin Pike", "Suburban Area", "I06000004"),
    ("Stockton-on-Tees", "Other Settlement", "E06000004"),
    ("Stockton", "Village", "E06000019"),
    # The name of a neighbourhood too
    ("Solihull centre", "Hamlet", "E06000015"),
    ("Solihull centre", "Other Settlement", "E08000029"),
    ("Midland", "Village", "S12000048"),
    ("Lemington", "Suburban Area", "E08000021"),
    ("London Bridge and Bankside", "Hamlet", "E09000022"),
    ("Gillingham", "Town", "E06000035"),
    ("Tillingham", "Village", "E06000033"),
    ("Dumfries-by-Tyne", "Town", "E08000021"),
    ("Galloway", "Town", "E08000021"),
    ("Thorpe", "Village", "E06000065"),
    ("Armthorpe North", "Suburban Area", "E06000014"),
    # Lambeth is next door to Hertsmere, in another county
    ("Milford-on-Sea", "Village", "E07000098"),
    ("Milford", "Hamlet", "E09000022"),
    ("Sutton", "Town", "E09000022"),
    ("Sutton Green", "Village", "E07000098"),
]
# So many shops, schools and pubs that are called after a place stand by it
CALLED_AFTER = [
    ("E06000014", "Portobello Library", 3),
    # Not after Portobello
    ("E08000035", "Portobellos Pizza", 5),
    ("E09000022", "Stratford Station", 12),
    ("E08000029", "Stratford Theatre", 7),
    ("N09000011", "Bangor Pharmacy", 3),
    ("W06000002", "Bangor Library", 1),
    ("S12000017", "Nairn Museum", 1),
    ("E08000035", "Nairn Arms", 2),
    ("E06000004", "Stockton Library", 12),
    ("E08000029", "Solihull Centre Garage", 12),
    ("E08000029", "Solihull centre School", 12),
    ("E06000010", "Hull Museum", 12),
    ("E08000029", "Leamington Dental Practice", 12),
]


def _features() -> pl.DataFrame:
    rows = []
    for n, (lad, name, region, parts) in enumerate(COUNCILS):
        i = 0
        for county, areas, population in parts:
            for _ in range(areas):
                lat, lon = 50.5 + NEXT_TO.get(lad, n) * 0.25, -4.0 + i * 0.02
                x, y = to_bng(lon, lat)
                rows.append({
                    "lsoa21cd": f"{lad[0]}01{n:03d}{i:03d}", "lsoa21nm": f"{name} {i + 1:03d}",
                    "msoa21cd": f"{lad[0]}02{n:06d}",
                    "msoa_name": NEIGHBOURHOOD.get(name, f"{name} centre"),
                    "lad_cd": lad, "lad_nm": name, "rgn_cd": f"R{region}", "rgn_nm": region,
                    "nation": lad[0], "ctry_cd": f"{lad[0]}92", "county": county,
                    "lad_nm_ga": "Cathair Chorcaí" if name == "Cork City" else None,
                    "population": population, "pwc_lat": lat, "pwc_lon": lon,
                    "pwc_x": x, "pwc_y": y,
                    "bbox_w": lon - 0.01, "bbox_e": lon + 0.01,
                    "bbox_s": lat - 0.01, "bbox_n": lat + 0.01,
                })  # fmt: skip
                i += 1
    return pl.DataFrame(rows)


@pytest.fixture(scope="module")
def gazetteer_dir(serve_dir, tmp_path_factory):
    path = tmp_path_factory.mktemp("gazetteer")
    features = _features()
    features.write_parquet(path / "lsoa_features.parquet")
    manifest = json.loads((serve_dir / "manifest.json").read_text())
    nations = {code: n["name"] for code, n in manifest["geography"]["nations"].items()}
    features = features.with_columns(pl.col("nation").replace_strict(nations).alias("nation_name"))
    manifest["geography"]["active"] = ["E", "W", "S", "N", "I"]
    (path / "manifest.json").write_text(json.dumps(manifest))
    box = [pl.col("bbox_w").min(), pl.col("bbox_s").min(),
           pl.col("bbox_e").max(), pl.col("bbox_n").max()]  # fmt: skip
    levels = []
    for level, code, name in (("msoa", "msoa21cd", "msoa_name"), ("lad", "lad_cd", "lad_nm"),
                              ("region", "rgn_cd", "rgn_nm"),
                              ("nation", "ctry_cd", "nation_name")):  # fmt: skip
        levels.append(
            features.filter(pl.col("nation") == "E" if level == "region" else pl.lit(True))
            .group_by(code, maintain_order=True)
            .agg(pl.col(name).first().alias("name"), pl.col("lad_nm").first(),
                 pl.col("nation").first(), *box)
            .rename({code: "code"})
            .with_columns(pl.lit(level).alias("level"))
        )  # fmt: skip
    pl.concat(levels, how="diagonal_relaxed").write_parquet(path / "areas.parquet")
    home = {r["lad_cd"]: r for r in features.unique("lad_cd", keep="first").iter_rows(named=True)}
    places = [
        {"place_id": f"p{k:02d}", "name": name, "place_type": kind,
         "local_authority": home[lad]["lad_nm"], "lsoa21cd": home[lad]["lsoa21cd"],
         "lat": home[lad]["pwc_lat"], "lon": home[lad]["pwc_lon"],
         # Yarm's own district, whose one postcode here is over the river
         "postcode_district": {"Yarm": "TS15", "Bristol": "BS1"}.get(name)}
        for k, (name, kind, lad) in enumerate(PLACES)
    ]  # fmt: skip
    pl.DataFrame(places).write_parquet(path / "places.parquet")
    named = [(lad, name) for lad, name, times in CALLED_AFTER for _ in range(times)]
    pl.DataFrame(
        [{"poi_id": f"n{k}", "category": "pub", "name": name, "x": home[lad]["pwc_x"],
          "y": home[lad]["pwc_y"], "detail": None} for k, (lad, name) in enumerate(named)]
    ).write_parquet(path / "pois.parquet")  # fmt: skip
    codes = {"LS6 3HN": "E08000035", "BT48 6DQ": "N09000005", "SW4 7AB": "E09000022",
             "TS15 9AA": "E06000047", "BS20 7AA": "E06000024"}  # fmt: skip
    rows = [(pc, home[lad]) for pc, lad in codes.items()]
    # In the other half of Leeds, away from the city's point
    rows.append(("LS7 4PL", features.filter(pl.col("lad_nm") == "Leeds").row(1, named=True)))
    pl.DataFrame(
        [{"postcode": pc, "postcode_norm": pc.replace(" ", ""), "lsoa21cd": at["lsoa21cd"],
          "lat": at["pwc_lat"], "lon": at["pwc_lon"]} for pc, at in rows]
    ).write_parquet(path / "postcodes.parquet")  # fmt: skip
    return path


@pytest.fixture
def places(gazetteer_dir) -> Store:
    return Store(serve_dir=gazetteer_dir)


def first(store: Store, words: str) -> tuple[str, str | None] | None:
    """The first result for ``words``: its name, and its council when it is a place."""
    found = search.search_place(store, words, limit=1)
    return (found[0].name, found[0].detail) if found else None


def within(store: Store, words: str) -> tuple[str, set[str]]:
    """The label of a ranking within ``words`` and the councils its small areas are in."""
    where, label, *_ = ranking._within(store, words, None)
    return label, set(store.features.filter(where)["lad_nm"].to_list())


class TestCountiesAsLoaded:
    def test_a_sliver_of_a_council_is_not_a_part_of_the_county(self, places):
        """One small area of North Somerset, 1% of it, made North Somerset the best
        council "in Bristol" and its neighbourhood the fifth (#331)."""
        assert within(places, "Bristol") == ("Bristol", {"Bristol, City of"})
        somerset = places.features.filter(pl.col("lad_nm") == "North Somerset")
        assert somerset["county"].unique().to_list() == ["Somerset"]
        # The Tees really divides this one
        tees = places.features.filter(pl.col("lad_nm") == "Stockton-on-Tees")
        assert dict(tees.group_by("county").len().iter_rows()) == {
            "County Durham": 7,
            "North Yorkshire": 3,
        }

    def test_the_other_columns_and_the_order_are_the_packs(self, places, gazetteer_dir):
        packed = pl.read_parquet(gazetteer_dir / "lsoa_features.parquet")
        assert places.features.columns == packed.columns
        assert places.features.drop("county").equals(packed.drop("county"))

    @pytest.mark.parametrize(
        ("town", "county"),
        [
            ("Inverness", "Inverness-shire"),
            ("Dumfries", "Dumfriesshire"),
            ("Nairn", "Nairnshire"),
            ("Wigtown", "Wigtownshire"),
        ],
    )
    def test_a_town_keeps_its_name_from_the_old_county(self, places, town, county):
        """ "Within Inverness" ranked places 135 km away: the lieutenancy, not the city
        (#330)."""
        assert within(places, town)[0] == f"within 10 km of {town}"
        assert within(places, county)[0] == county
        # The packs to come may carry the longer names themselves
        from lix_api.store import settle_counties

        assert settle_counties(places.features).equals(places.features)


def covers(store: Store, words: str, lang: str = "en") -> list[dict] | None:
    """The councils a ranking within ``words`` names, as the API sends them."""
    councils = ranking._within(store, words, None, lang)[5]
    return None if councils is None else [c.model_dump() for c in councils]


class TestTheCouncilsACountyCovers:
    """A county ranking's list of the councils it took in (#413)."""

    def test_a_divided_council_is_marked_with_both_its_counties(self, places):
        """Stockton-on-Tees was in Yorkshire's list with nothing to say it is a part."""
        yorkshire = {c["name"]: c["part"] for c in covers(places, "Yorkshire")}
        assert yorkshire == {
            "Kingston upon Hull, City of": None,
            "Leeds": None,
            "North Yorkshire": None,
            "Stockton-on-Tees": {"inside": ["North Yorkshire"], "outside": ["County Durham"]},
            "York": None,
        }
        durham = {c["name"]: c["part"] for c in covers(places, "County Durham")}
        assert durham["Stockton-on-Tees"] == {
            "inside": ["County Durham"],
            "outside": ["North Yorkshire"],
        }

    def test_a_long_list_is_given_whole(self, places):
        """Yorkshire's 16 councils were none: the list stopped at 15."""
        everywhere = Store(serve_dir=places.serve_dir)
        one_county = places.features.with_columns(pl.lit("Kent").alias("county"))
        everywhere.__dict__["features"] = one_county
        assert len(covers(everywhere, "Kent")) == len(COUNCILS) > 15

    def test_the_names_are_in_the_language_asked_for(self, places):
        assert [c["name"] for c in covers(places, "Cork")] == ["Cork City", "Cork County"]
        assert "Cathair Chorcaí" in [c["name"] for c in covers(places, "Cork", "ga")]

    def test_a_scope_that_is_no_county_has_no_list(self, places):
        assert covers(places, "York") is None and covers(places, "Scotland") is None


class TestWholeWords:
    """A name matches by whole words, not by the letters inside them (#283)."""

    def test_hull_is_kingston_upon_hull_whatever_the_order_of_the_rows(self, places):
        """The two councils scored the same, so the pack's row order chose Solihull."""
        assert first(places, "Hull")[0] == "Kingston upon Hull, City of"
        turned = Store(serve_dir=places.serve_dir)
        turned.__dict__["areas"] = places.areas.reverse()
        turned.__dict__["places"] = places.places.reverse()
        for words in ("Hull", "Blackrock", "Bangor", "Yorkshire"):
            assert search.search_place(turned, words) == search.search_place(places, words)
        assert "Solihull" not in [p.name for p in search.search_place(places, "Hull")]

    def test_a_name_that_only_contains_the_letters_is_not_listed(self, places):
        assert {p.name for p in search.search_place(places, "Kent")} == {"Kent"}

    @pytest.mark.parametrize(
        "words",
        ["Headingley Leeds", "Headingley in Leeds", "Hedingley", "Headin", "headingley's"],
    )
    def test_headingley_is_found_and_not_dingle(self, places, words):
        """ "dingle" is inside "headingley leeds": the profile was of Dingle, County
        Kerry."""
        assert first(places, words) == ("Headingley", "Leeds")

    def test_the_place_and_not_a_name_the_words_share_letters_with(self, places):
        assert first(places, "Chapel Allerton in Leeds") == ("Chapel Allerton", "Leeds")
        assert first(places, "se s") is None and first(places, "Sé's") is None

    def test_a_name_still_being_typed_is_found(self, places):
        """The search box asks after every pause: "Hebden Bri" has no whole-word match."""
        assert first(places, "Hebden Bri")[0] == "Hebden Bridge"
        assert first(places, "Solih")[0] == "Solihull"

    def test_a_name_with_the_word_further_in_does_not_hide_the_one_being_typed(self, places):
        assert first(places, "Winch")[0] == "Winchester"
        found = [p.name for p in search.search_place(places, "Winch")]
        assert found == ["Winchester", "East Winch"]

    def test_a_small_place_does_not_hide_the_city_being_typed(self, places):
        """ "Camb" offered the village and not Cambridge, and "Manch" not Manchester."""
        found = [p.name for p in search.search_place(places, "Camb")]
        assert found == ["Camb", "Cambridge"]

    def test_an_article_is_no_part_of_a_name(self, places):
        assert first(places, "the Cotswolds")[0] == "Cotswold"
        assert first(places, "the Highlands") == first(places, "Highlands") == ("Highland", None)
        assert first(places, "Perth & Kinross")[0] == "Perth and Kinross"
        # Unless a place has it for its own
        assert first(places, "The Harbour")[0] == "The Harbour"
        assert first(places, "Harbour")[0] == "Harbour"

    def test_a_name_with_the_word_comes_before_one_that_only_begins_with_it(self, places):
        found = [p.name for p in search.search_place(places, "Hull")]
        assert found[:2] == ["Kingston upon Hull, City of", "Kingston upon Hull"]
        assert {"Hull Bridge", "Hullbridge"} < set(found)

    def test_the_closer_name_comes_first(self, places):
        found = [p.name for p in search.search_place(places, "Allerton")]
        assert found == ["Chapel Allerton", "Allerton Bywater Common"]


class TestTheWaysAPersonWritesACounty:
    """ "Kent, UK" ranked ten kilometres around a hamlet called Kent, and "Blackrock, Co.
    Dublin" was in Antrim (#328)."""

    @pytest.mark.parametrize(
        ("words", "bare"),
        [
            ("Kent, UK", "Kent"),
            ("Kent, England", "Kent"),
            ("Kent, England, UK", "Kent"),
            ("Kent UK", "Kent"),
            ("county of Kent", "Kent"),
            ("the County of Kent", "Kent"),
            ("Kent county", "Kent"),
            ("County Cork", "Cork"),
            ("Co. Cork", "Cork"),
            ("Co Cork, Ireland", "Cork"),
            ("Contae Cork", "Cork"),
            ("Cork, Ireland", "Cork"),
            ("County Kerry", "Kerry"),
            ("Co. Durham", "County Durham"),
            ("County Durham, England", "County Durham"),
            ("Gwynedd, Wales", "Gwynedd"),
            ("W. Yorks", "West Yorkshire"),
            ("Yorkshire, England", "Yorkshire"),
            ("London, UK", "London"),
            ("the Midlands, UK", "Midlands"),
            ("Scotland, UK", "Scotland"),
            ("Scotland, Great Britain", "Scotland"),
        ],
    )
    def test_every_form_is_the_bare_names_scope(self, places, words, bare):
        assert within(places, words) == within(places, bare)
        assert covers(places, words) == covers(places, bare)

    def test_the_bare_names_are_the_wide_scopes(self, places):
        """What the forms above are compared with."""
        assert within(places, "Kent") == ("Kent", {"Maidstone", "Medway"})
        assert within(places, "Cork") == ("Cork", {"Cork City", "Cork County"})
        assert within(places, "London") == ("London", {"Lambeth"})
        assert within(places, "Midlands") == (
            "East Midlands and West Midlands",
            {"Derby", "Solihull", "Herefordshire, County of"},
        )
        assert within(places, "Scotland")[0] == "Scotland"

    def test_a_name_that_is_something_as_written_stays_itself(self, places):
        """The council called Cork County is not the county, which has the city too."""
        assert within(places, "Cork County") == ("Cork County", {"Cork County"})
        assert within(places, "County Durham")[0] == "County Durham"
        assert "Stockton-on-Tees" in within(places, "County Durham")[1]

    def test_a_town_keeps_the_nation_that_tells_it_from_its_namesakes(self, places):
        assert within(places, "Bangor, Wales")[1] == {"Gwynedd"}
        assert "Ards and North Down" in within(places, "Bangor, Northern Ireland")[1]
        # Kent is not in Scotland: no county, and no place of the name there
        with pytest.raises(LookupError, match="Couldn't find 'Kent' in 'Scotland'"):
            within(places, "Kent, Scotland")

    def test_two_counties_are_both(self, places):
        """ "Devon and Cornwall" ranked Cornwall alone."""
        label, councils = within(places, "Kent and Somerset")
        assert label == "Kent and Somerset"
        assert councils == {"Maidstone", "Medway", "North Somerset"}
        assert within(places, "Perth and Kinross") == ("Perth and Kinross", {"Perth and Kinross"})

    def test_a_radius_needs_a_place_and_not_a_county(self, places):
        with pytest.raises(ValueError, match="Kent is not one place to measure 20 km from"):
            ranking._within(places, "Kent", 20)
        # A county that shares its name with a city is measured from the city
        assert ranking._within(places, "Dublin", 3)[1] == "within 3 km of Dublin"
        assert ranking._within(places, "Bristol, UK", 3)[1] == "within 3 km of Bristol"

    @pytest.mark.parametrize("form", ["{}", "Co. {}", "Co {}", "County {}", "{} County", "co. {}"])
    @pytest.mark.parametrize(
        ("county", "council"),
        [("Dublin", "Dún Laoghaire-Rathdown"), ("Louth", "Louth"), ("Cork", "Cork City")],
    )
    def test_a_county_after_a_comma_is_read_in_every_form(self, places, form, county, council):
        if (form, county) == ("{} County", "Cork"):
            assert first(places, "Blackrock, Cork County") is None  # the council of that name
            return
        assert first(places, f"Blackrock, {form.format(county)}") == ("Blackrock", council)


class TestAScopeThatNamesNothing:
    """What the search could not place was dropped without a word: "East Anglia" was East
    Kilbride and "Bangor, County Down" was in Gwynedd (#329)."""

    @pytest.mark.parametrize(
        "words",
        [
            "County Down",
            "County Tyrone",
            "County Londonderry",
            "Great Britain",
            "Outer Hebrides",
            "Isle of Skye",
        ],
    )
    def test_words_that_name_nothing_are_not_their_first_word(self, places, words):
        assert first(places, words) is None
        with pytest.raises(LookupError, match=f"Couldn't find '{words}'"):
            within(places, words)

    @pytest.mark.parametrize(
        ("words", "said"),
        [
            (
                "Portishead, Isle of Purbeck",
                "Couldn't find 'Isle of Purbeck'. There is a Portishead in North Somerset.",
            ),
            (
                "Perth, Australia",
                "Couldn't find 'Australia'. There is a Perth in Perth and Kinross.",
            ),
            # Not Dublin Pike, spelt nearly so
            ("Dublin, IE", "Couldn't find 'IE'. There is a Dublin in Dublin City."),
            (
                "Bristol, Connecticut, USA",
                "Couldn't find 'Connecticut'. There is a Bristol in Bristol, City of.",
            ),
            # A hamlet of the name in Dumfries and Galloway is no scope for Castle Douglas
            (
                "Douglas, Isle of Man",
                "Couldn't find 'Isle of Man'. There is a Douglas in Cork City.",
            ),
            # A scope that is known, and has no such place
            (
                "Portishead, Leeds",
                "Couldn't find 'Portishead' in 'Leeds'. There is a Portishead in North Somerset.",
            ),
            (
                "East Kilbride, Leeds, England",
                "Couldn't find 'East Kilbride' in 'Leeds, England'. "
                "There is an East Kilbride in South Lanarkshire.",
            ),
            (
                "Bangor, Leeds",
                "Couldn't find 'Bangor' in 'Leeds'. There is a Bangor in Gwynedd and in Ards and "
                "North Down.",
            ),
            (
                "Blackrock, Leeds",
                "Couldn't find 'Blackrock' in 'Leeds'. There is a Blackrock in Antrim and "
                "Newtownabbey, in Dún Laoghaire-Rathdown, in Louth and elsewhere.",
            ),
        ],
    )
    def test_the_error_says_what_was_not_found_and_what_was(self, places, words, said):
        assert first(places, words) is None
        for answer in (
            lambda: within(places, words),
            lambda: search.resolve_point(places, words),
            lambda: search.resolve_area(places, words),
        ):
            with pytest.raises(LookupError) as refused:
                answer()
            assert str(refused.value) == said

    def test_a_county_that_is_not_here_is_not_the_town_of_its_name(self, places):
        """The pack has no county for Northern Ireland, and a town called Antrim."""
        assert first(places, "Antrim") == ("Antrim", "Antrim and Newtownabbey")
        assert first(places, "County Antrim") is None

    @pytest.mark.parametrize("words", ["Portishead, Isle of Purbeck", "East Anglia"])
    def test_the_assistants_tools_say_it_too(self, places, words, monkeypatch):
        """The map did not move, and nobody was told; the shortlist gave no reason."""
        monkeypatch.setattr(assistant, "get_store", lambda: places)
        ctx = SimpleNamespace(deps=StateDeps(LiveabilityState()))
        said = str(search.not_found(places, words))
        for tool in (assistant.show_on_map, assistant.add_to_shortlist):
            with pytest.raises(ModelRetry) as refused:
                tool(ctx, words)
            assert str(refused.value) == said
        assert ctx.deps.state.map.bbox is None and ctx.deps.state.shortlist == []

    @pytest.mark.parametrize("words", ["Nowhereham Yorks", "Nowhereham, Yorks", "E Nowhereham"])
    def test_the_error_has_the_words_as_they_were_written(self, places, words):
        with pytest.raises(LookupError, match=f"^Couldn't find '{words}'$"):
            within(places, words)

    def test_the_error_blames_only_what_it_knows(self, places):
        with pytest.raises(LookupError) as refused:
            within(places, "Nowhereham, Leeds")
        assert str(refused.value) == "Couldn't find 'Nowhereham, Leeds'"
        with pytest.raises(LookupError, match="'Australia' is no place, council, county, region"):
            within(places, "Nowhereham, Australia")

    @pytest.mark.parametrize("scope", ["County Down", "Co. Down", "Down", "Northern Ireland"])
    def test_a_northern_irish_town_is_not_its_welsh_namesake(self, places, scope):
        assert first(places, f"Bangor, {scope}") == ("Bangor", "Ards and North Down")

    @pytest.mark.parametrize(
        ("words", "place", "council"),
        [
            ("Rye East Sussex", "Rye", "Rother"),
            ("Rye in East Sussex", "Rye", "Rother"),
            ("York North Yorkshire", "York", None),
            ("Headingley Leeds England", "Headingley", "Leeds"),
            ("Hedingley Leeds", "Headingley", "Leeds"),
            ("Yarm, North Yorkshire", "Yarm", "Stockton-on-Tees"),
            ("Yarm, County Durham", "Yarm", "Stockton-on-Tees"),
            # The longest name comes first, and keeps the words that are its own
            ("Beeston Hill LS6", "Beeston Hill", "Leeds"),
            ("New Town Somerset", "New Town", "North Somerset"),
            ("Muir Head Derry City and Strabane", "Muir Head", "Derry City and Strabane"),
            # Not Armthorpe North, in Yorkshire
            ("Thorpe North Yorkshire", "Thorpe", "North Yorkshire"),
            # A name nearly as written, and not Portishead by a place called Bridge
            ("Portishead Bridgge", "Portishead Bridge", "Bristol, City of"),
            # A scope with a postcode, or that is one
            ("Derry BT48", "Derry", "Derry City and Strabane"),
            ("Derry, BT48", "Derry", "Derry City and Strabane"),
            ("Headingley, LS6 3HN", "Headingley", "Leeds"),
            ("Clapham, London SW4", "Clapham", "Lambeth"),
            ("Clapham, SW4", "Clapham", "Lambeth"),
            ("Blackrock, Dublin 6", "Blackrock", "Dún Laoghaire-Rathdown"),
            # A council by its full title, a city by its centre
            ("Headingley, City of Leeds", "Headingley", "Leeds"),
            ("Clapham, London Borough of Lambeth", "Clapham", "Lambeth"),
            ("Perth city centre", "Perth", "Perth and Kinross"),
            ("Headingley, Leeds England", "Headingley", "Leeds"),
            ("Perth, Perthshire", "Perth", "Perth and Kinross"),
            ("Yarm, TS15", "Yarm", "Stockton-on-Tees"),
            # Another place as the scope
            ("Headingley, Beeston", "Headingley", "Leeds"),
            # Still being typed: Lee is a place in London too
            ("Headingley, L", "Headingley", "Leeds"),
            ("Headingley, Lee", "Headingley", "Leeds"),
        ],
    )
    def test_a_place_and_a_known_scope_is_still_the_place(self, places, words, place, council):
        assert first(places, words) == (place, council)

    @pytest.mark.parametrize("words", ["Leeds, " + "6 " * 95, "Leeds " + "uk " * 64])
    def test_a_long_row_of_scopes_is_not_read_one_by_one(self, places, words, monkeypatch):
        """Each reading is a scan of every name: about 100 of them took three seconds."""
        scans = []
        scan = search._candidates
        monkeypatch.setattr(search, "_candidates", lambda *a, **k: scans.append(1) or scan(*a, **k))
        search.search_place(places, words)
        assert len(scans) <= 6

    def test_a_city_centre_with_a_neighbourhood_of_its_own_is_that(self, places):
        """ "Newcastle upon Tyne city centre" was the whole council, not the neighbourhood
        Newcastle City Centre."""
        assert first(places, "Leeds city centre") == ("Leeds centre", "Leeds")
        # Another town's centre is not
        assert first(places, "Leeds Bridge town centre") == ("Leeds Bridge", "Maidstone")

    def test_a_postcode_is_itself_whatever_follows_it(self, places):
        assert first(places, "LS6 3HN, somewhere") == ("LS6 3HN", None)
        assert first(places, "LS6 3HN, Scotland") is None


class TestAPostTown:
    """An address names its post town, which may lie in the next council: "Portishead,
    Bristol" found nothing, for Portishead is in North Somerset."""

    @pytest.mark.parametrize(
        "words",
        [
            "Portishead, Bristol",
            "Portishead, City of Bristol",
            "Portishead, Bristol, England",
            "Portishead Bristol",
            "Portishead, Bris",  # still being typed
        ],
    )
    def test_a_place_near_the_town_named_is_found(self, places, words):
        assert first(places, words) == ("Portishead", "North Somerset")

    def test_it_is_ranked_and_profiled_as_the_place(self, places):
        assert within(places, "Portishead, Bristol")[0] == "within 10 km of Portishead"
        assert search.resolve_area(places, "Portishead, Bristol")[1].name == "Portishead"

    @pytest.mark.parametrize(
        "words", ["Newport, Bristol", "Portishead, Leeds", "Portishead, Scotland", "Newport Leeds"]
    )
    def test_a_place_far_from_it_is_not(self, places, words):
        assert first(places, words) is None

    def test_a_town_as_a_scope_is_the_one_with_the_whole_name(self, places):
        """ "Shotton, Chester" was by Chester-le-Street, which people also call Chester, and
        "Radstock, Wells" was looked for in Tunbridge Wells only."""
        assert first(places, "Newcastle, Dumfries") is None
        assert first(places, "Newcastle, Galloway")[0] == "Newcastle upon Tyne"

    def test_the_towns_own_place_comes_first(self, places):
        found = search.search_place(places, "Clifton, Bristol")
        assert [(p.name, p.detail) for p in found] == [("Clifton", "Bristol, City of")]
        # But not another name that is only spelt nearly the same
        assert first(places, "Upper Weston, Bristol") == ("Upper Weston", "North Somerset")

    def test_the_name_itself_next_door_comes_before_a_longer_one_inside(self, places):
        """ "Sunderland, Co. Durham" was the village of Sunderland Bridge and "Sutton,
        Surrey" Sutton Green: a county of old, or the council beside the town."""
        found = search.search_place(places, "Portishead, Bristol")
        assert [p.name for p in found] == ["Portishead", "Portishead Bridge"]
        found = search.search_place(places, "Easton, Bristol")
        assert [p.name for p in found] == ["Easton", "Lower Easton", "Upper Easton"]

    def test_a_name_that_is_only_spelt_nearly_so_is_not_put_in_its_place(self, places):
        """ "Gillingham, Essex" was the village of Tillingham."""
        assert first(places, "Gillingham, Essex") is None
        assert first(places, "Hollywood, Northern Ireland") == ("Holywood", "Ards and North Down")


class TestPlacesOfTheSameName:
    """ "Hyde Park" was Doncaster's and "Heaton" Bolton's, first by their codes, before
    the ones in Leeds and Newcastle that most people mean."""

    def test_the_one_more_people_live_by_is_first(self, places):
        found = search.search_place(places, "Hyde Park")
        assert [p.detail for p in found] == ["Leeds", "York"]

    def test_the_one_more_things_are_called_after_comes_before_it(self, places):
        """ "Portobello" was Dublin's, in a crowded street, and not Edinburgh's."""
        found = search.search_place(places, "Portobello")
        assert [p.detail for p in found] == ["York", "Leeds"]
        # Residents only, and what is called after each
        known = [places.known("Portobello", PLACES.index(("Portobello", "Suburban Area", lad)))
                 for lad in ("E08000035", "E06000014")]  # fmt: skip
        assert known == [(0, 4000), (3, 2000)]

    def test_a_well_known_place_stands_as_high_as_a_town(self, places):
        # And before a town that people only shorten to the name, Stratford-upon-Avon
        assert first(places, "Stratford") == ("Stratford", "Lambeth")
        found = search.search_place(places, "Solihull centre")
        assert [(p.kind, p.detail) for p in found[:2]] == [
            ("place", "Solihull"),
            ("msoa", "Solihull"),
        ]
        # Its own council stays first: "Hull", like "Leeds", is all of it
        assert first(places, "Hull") == ("Kingston upon Hull, City of", None)
        assert first(places, "Stockton") == ("Stockton-on-Tees", "Stockton-on-Tees")
        # But not above a name that is nearer to the words
        assert first(places, "Stratford Park") == ("Stratford Park", "Derby")
        assert first(places, "Stratford Feilds") == ("Stratford Fields", "Maidstone")

    def test_a_town_counts_for_more_than_a_suburb(self, places):
        assert first(places, "Nairn") == ("Nairn", "Highland")

    def test_the_few_that_come_out_wrong_are_in_a_table(self, places):
        """More things by Bangor in County Down are called after it."""
        assert first(places, "Bangor") == ("Bangor", "Gwynedd")
        assert len(search._BEST_KNOWN) <= 10

    @pytest.mark.parametrize("words", ["Leamington", "Leamington Spa", "Leamington, West Midlands"])
    def test_a_town_is_found_by_the_name_people_shorten_it_to(self, places, words):
        assert first(places, words) == ("Royal Leamington Spa", "Solihull")

    def test_a_town_said_to_be_a_spa_is_the_town(self, places):
        """ "Bath Spa" was refused: the pack calls it Bath."""
        assert first(places, "York Spa") == ("York", None)

    def test_the_order_of_the_rows_still_does_not_matter(self, gazetteer_dir):
        backwards = Store(serve_dir=gazetteer_dir)
        backwards.places = backwards.places.reverse()
        assert first(backwards, "Hyde Park") == ("Hyde Park", "Leeds")


class TestTheWaysAPersonWritesAnAddress:
    """Forms the first reading of a name and a scope got wrong, or refused, and the old
    search did not."""

    @pytest.mark.parametrize("scope", ["London", "Yorkshire and The Humber", "South West"])
    @pytest.mark.parametrize("words", ["{region} {name}", "{region}, {name}", "{name}, {region}"])
    def test_a_region_may_come_first(self, places, scope, words):
        """ "London Hackney" ranked 10 km around the middle of London."""
        council = {"London": "Lambeth", "South West": "North Somerset"}.get(scope, "York")
        words = words.format(region=scope, name=council)
        assert first(places, words) == (council, None)
        assert within(places, words)[0] == council

    def test_a_place_in_a_region_that_comes_first(self, places):
        assert first(places, "London Clapham") == ("Clapham", "Lambeth")
        assert first(places, "London, Clapham") == ("Clapham", "Lambeth")
        assert first(places, "London, UK") == ("London", "Lambeth")
        # Not in the region, and the region is not in it
        assert first(places, "London Portishead") is None
        assert first(places, "London, Portishead") is None
        assert first(places, "London, Hertsmere") is None

    @pytest.mark.parametrize(
        ("words", "found"),
        [
            ("London SW4", "SW4"),
            ("London, SW4", "SW4"),
            ("SW4 London", "SW4"),
            ("Leeds LS7", "LS7"),
            ("Leeds, LS7", "LS7"),
            ("Leeds LS7 4PL", "LS7 4PL"),
            ("Leeds, LS6 3HN", "LS6 3HN"),
            ("Bristol BS20", "BS20"),  # North Somerset, and a Bristol postcode
            ("12 Acacia Avenue, Leeds LS6 3HN", "LS6 3HN"),
            ("10 Nowhere Street, London, SW4 7AB", "SW4 7AB"),
        ],
    )
    def test_a_postcode_after_a_city_is_the_postcode(self, places, words, found):
        """ "London SE22" was refused, and "London, SE22" was London Bridge."""
        assert first(places, words)[0] == found
        assert within(places, words)[0] == f"within 10 km of {found}"

    @pytest.mark.parametrize("words", ["York LS7", "York, LS7 4PL", "Perth SW4"])
    def test_a_postcode_of_somewhere_else_is_not(self, places, words):
        assert first(places, words) is None

    @pytest.mark.parametrize(
        ("words", "scope"),
        [
            ("the South East of England", "South East"),
            ("the North East of England", "North East"),
            ("South West of England", "South West"),
            ("West Yorks", "West Yorkshire"),
            ("E. Sussex", "East Sussex"),
            ("E Yorks", "East Riding of Yorkshire"),
            ("East Yorkshire", "East Riding of Yorkshire"),
            ("E Sussex, U.K.", "East Sussex"),
            ("Tyne & Wear", "Tyne and Wear"),
            ("N. Ireland", "Northern Ireland"),
        ],
    )
    def test_a_scope_to_rank_within(self, places, words, scope):
        """ "the South East of England" was the region East of England."""
        assert within(places, words)[0] == scope

    def test_the_search_finds_the_region_too(self, places):
        assert first(places, "the Midlands, UK")[0] in ("East Midlands", "West Midlands")
        assert first(places, "the South East of England") == ("South East", None)
        assert first(places, "the West of England") is None
        assert first(places, "N Yorks") == ("North Yorkshire", None)

    def test_a_short_word_is_no_near_spelling(self, places):
        assert first(places, "Inner London") == ("London", "Lambeth")  # not Pinner

    def test_a_name_with_all_the_words_comes_before_a_city_with_one(self, places):
        """ "London Bridge" found nothing, for London came first and has not every word."""
        assert first(places, "London Bridge") == ("London Bridge and Bankside", "Lambeth")
        assert first(places, "North London") == ("London", "Lambeth")

    @pytest.mark.parametrize(
        ("words", "place", "council"),
        [
            ("Portishead, Avon", "Portishead", "North Somerset"),
            ("Bangor, North Wales", "Bangor", "Gwynedd"),
            ("Bangor, N. Wales", "Bangor", "Gwynedd"),
            ("Bangor, N. Ireland", "Bangor", "Ards and North Down"),
            ("Perth, Scottish Highlands", "Perth", "Perth and Kinross"),
            ("Nairn, the Highlands", "Nairn", "Highland"),
            ("Yarm, Teesside", "Yarm", "Stockton-on-Tees"),
            ("Portree, Skye", "Portree", "Highland"),
            ("Muir, Derry", "Muir", "Derry City and Strabane"),
            ("Portree, Isle of Skye", "Portree", "Highland"),
            ("Portree, Isle of Skye, Scotland", "Portree", "Highland"),
            ("Newcastle, Tyne & Wear", "Newcastle upon Tyne", None),
            ("Rye, E. Sussex", "Rye", "Rother"),
            ("Rye, E Sussex, U.K.", "Rye", "Rother"),
            ("Perth, U.K.", "Perth", "Perth and Kinross"),
            ("Clapham, N Yorks", "Clapham", "North Yorkshire"),
            ("Dingle, West Kerry", "Dingle", "Kerry"),
            ("Hull Bridge, East Yorkshire", "Hull Bridge", "Kingston upon Hull, City of"),
        ],
    )
    def test_an_informal_area_or_a_short_form_after_a_name(self, places, words, place, council):
        assert first(places, words) == (place, council)

    @pytest.mark.parametrize(
        ("words", "place"),
        [
            ("Leeds station", "Leeds"),
            ("Leeds railway station", "Leeds"),
            ("York Central", "York"),
        ],
    )
    def test_a_towns_station_is_the_town(self, places, words, place):
        assert first(places, words)[0] == place

    def test_a_hamlet_next_door_gives_way_to_the_name_in_full_in_the_county(self, places):
        """ "Upton, Worcestershire" was a hamlet over the border, not Upton upon Severn; a
        town next door ("Sutton, Surrey") still comes first."""
        found = search.search_place(places, "Milford, Hertfordshire")
        assert [p.name for p in found] == ["Milford-on-Sea", "Milford"]
        assert first(places, "Sutton, Hertfordshire") == ("Sutton", "Lambeth")

    def test_no_place_is_next_door_to_a_nation(self, places, monkeypatch):
        """ "Berwick-upon-Tweed, Scotland" is refused, however near the border is."""
        monkeypatch.setattr(search, "NEXT_DOOR_KM", 30)
        assert first(places, "Kentish Town, Scotland") is None

    @pytest.mark.parametrize("council", ["Bristol, City of", "bristol , city of"])
    def test_a_council_is_understood_the_way_a_ranking_prints_it(self, places, council):
        assert first(places, f"Clifton, {council}") == ("Clifton", "Bristol, City of")
        assert within(places, council)[0] == "Bristol, City of"

    @pytest.mark.parametrize(
        ("name", "kind", "short"),
        [
            ("Kingston upon Hull", "City", ["Hull"]),
            ("Great Yarmouth", "Town", ["Yarmouth"]),
            ("Royal Leamington Spa", "Town", ["Leamington Spa", "Leamington"]),
            ("Stockton-on-Tees", "Town", ["Stockton"]),
            ("Bourton-on-the-Water", "Village", []),
        ],
    )
    def test_the_short_names_of_a_town(self, name, kind, short):
        assert search._short_names(name, kind, None) == short

    @pytest.mark.parametrize("scope", ["East Yorkshire", "E Yorks", "East Riding of Yorkshire"])
    def test_hull_is_the_city_in_its_county_too(self, places, scope):
        """ "Hull, East Yorkshire" was the village of Hull Bridge."""
        assert first(places, f"Hull, {scope}")[0] == "Kingston upon Hull, City of"

    def test_the_shire_of_a_town_that_is_no_county_is_the_town(self, places):
        assert first(places, "Stirlingshire") == ("Stirling", "Perth and Kinross")


# What a pattern or a scan can go over again and again, each about LONG characters of it
LONG = 20_000
REPEATED = (
    " ", "\t", "\u00a0", ",", " ,", "x", "6 ", "LS6 ", "and ", "& ", "the ", "of ", "in ", "co ",
    "county ", "city ", "council ", "royal ", "city of ", "Leeds ", "Leeds, ",
)  # fmt: skip


def long_names(length: int) -> list[str]:
    return [
        f"{start}{repeated * (length // len(repeated))}{end}"
        for repeated in REPEATED
        for start, end in (("", ""), ("Leeds ", "x"), ("county ", "\n"))
    ]


# Each three times, a little longer each time: a second try is a text that no cache knows, with
# the same start, middle and end
LONG_NAMES = list(zip(*(long_names(LONG + more) for more in (0, 100, 200)), strict=True))
# Processor time, which other work on the machine does not add to. Read once, each of these
# takes a few thousandths of a second; read again from every space, they took 2 to 150 s
SECONDS = 1.0


def quickly(call, *args):
    """What the call gives for the first of the texts, or the error it raises, with the time it
    may take checked. The clock counts whatever the process does, its own cleaning up too, and
    that only adds to a time: the shortest of the texts' times counts."""
    *before, texts = args
    results, best = [], math.inf
    for text in texts:
        start = time.process_time()
        try:
            results.append(call(*before, text))
        except (LookupError, ValueError, ModelRetry) as e:
            results.append(e)
        best = min(best, time.process_time() - start)
        if best < SECONDS:
            return results[0]
    raise AssertionError(f"{best:.1f} s on {texts[0][:30]!r}…")


class TestQuickly:
    """The measure itself, by a clock of its own."""

    @pytest.fixture
    def clock(self, monkeypatch):
        now = [0.0]
        monkeypatch.setattr(time, "process_time", lambda: now[0])
        return now

    def test_what_happens_once_beside_a_call_is_not_its_time(self, clock):
        """1.003 s on a slow machine for a call of a few thousandths: the process had
        something else to do."""
        tried = []

        def call(text):
            clock[0] += 0.03 if tried else 1.003
            tried.append(text)
            return len(tried)

        assert quickly(call, LONG_NAMES[0]) == 1
        assert tried == list(LONG_NAMES[0][:2])

    def test_a_slow_call_is_slow_each_time(self, clock):
        def call(text):
            clock[0] += 2.0

        with pytest.raises(AssertionError, match=r"2\.0 s on"):
            quickly(call, LONG_NAMES[0])

    def test_a_call_that_is_slow_for_the_end_of_a_text_is_slow_each_time(self, clock):
        """Another letter at the end of a second try had made it quick."""

        def call(text):
            while text.endswith("city "):
                text = text.removesuffix("city ")
                clock[0] += 0.001

        with pytest.raises(AssertionError, match=r"4\.0 s on"):
            quickly(call, next(t for t in LONG_NAMES if t[0].startswith("city city")))

    def test_the_three_texts_differ_in_length_alone(self):
        for texts in LONG_NAMES:
            assert len({len(text) for text in texts}) == 3
            assert len({(text[:40], text[-40:]) for text in texts}) == 1, texts[0][:30]


# The least that a time counts for: a few steps of the clock, which goes in millionths of a second
CLOCK_STEPS = 5e-6


def reads_again(pattern: re.Pattern, short: str, eight_times: str) -> bool:
    """Whether a text eight times as long takes a pattern far more than eight times as long:
    read again from every character, it takes 64 times. Two lengths are compared and no seconds
    counted, for a slow machine had taken a good pattern for a bad one; and anything else that
    a machine does only adds to a time, so the shortest of up to twenty counts."""
    best = {short: math.inf, eight_times: math.inf}
    for _ in range(20):
        for text in best:
            start = time.process_time()
            pattern.match(text), pattern.search(text), pattern.sub("", text)
            best[text] = min(best[text], time.process_time() - start)
        if best[eight_times] <= 24 * max(best[short], CLOCK_STEPS):
            return False
    return True


@pytest.mark.parametrize(
    ("short", "eight_times", "again"),
    [
        (0.3e-6, 2.4e-6, False),  # less than a step of the clock, and two or three of them
        (80e-6, 640e-6, False),
        (0.9e-3, 55e-3, True),  # as "(?:the )*x" takes on 1,000 and 8,000 characters
    ],
)
def test_the_clocks_own_step_is_not_taken_for_reading_again(monkeypatch, short, eight_times, again):
    """A clock that goes in millionths of a second had a short text at 0, and any time at all is
    far more than eight times that: 2 good patterns failed in one run of the tests."""
    now = [0.0]
    monkeypatch.setattr(time, "process_time", lambda: math.floor(now[0] * 1e6) / 1e6)

    class Pattern:
        def match(self, text):
            now[0] += short if text == "a" else eight_times

        def search(self, text): ...

        def sub(self, new, text): ...

    assert reads_again(Pattern(), "a", "a" * 8) is again


class TestVeryLongNames:
    """REST refuses a name over MAX_REF characters, but the assistant's tools hand over
    what the model wrote: 4,000 spaces in a name took over a second."""

    @pytest.mark.parametrize(
        "pattern",
        [
            pytest.param(value, id=name)
            for module in (search, scopes)
            for name, value in vars(module).items()
            if isinstance(value, re.Pattern)
        ],
    )
    def test_no_pattern_reads_the_same_characters_again_and_again(self, pattern):
        for texts in zip(long_names(1_000), long_names(8_000), strict=True):
            assert not reads_again(pattern, *texts), texts[0][:30]

    @pytest.mark.parametrize(
        "read",
        [
            search.search_place, search.scope_councils, search.county_scope, search.bare_scope,
            search.not_found, search.resolve_point, search.resolve_area, within,
        ],
    )  # fmt: skip
    def test_the_search_and_the_scopes_refuse_one_in_a_short_sentence(self, places, read):
        for texts in LONG_NAMES:
            text, result = texts[0], quickly(read, places, texts)
            if len(" ".join(text.split())) > search.MAX_REF:
                assert isinstance(result, LookupError), text[:30]
                assert re.match(r"Couldn't find .*…'$", str(result)), str(result)[:200]
                assert len(str(result)) < 100

    def test_the_assistants_tools_refuse_one_in_a_short_sentence(self, store):
        ctx = SimpleNamespace(deps=StateDeps(LiveabilityState()))
        tools = {
            "search_place": lambda text: assistant.search_place(ctx, text),
            "get_area_profile": lambda text: assistant.get_area_profile(ctx, text),
            "rank_areas": lambda text: assistant.rank_areas(ctx, within=text),
            "compare_areas": lambda text: assistant.compare_areas(ctx, ["Leeds", text]),
            "nearest_pois": lambda text: assistant.nearest_pois(ctx, "pub", text),
            "explain_score": lambda text: assistant.explain_score(ctx, text),
            "show_on_map": lambda text: assistant.show_on_map(ctx, text),
            "add_to_shortlist": lambda text: assistant.add_to_shortlist(ctx, text),
        }
        for tool, call in tools.items():
            for texts in LONG_NAMES:
                text, result = texts[0], quickly(call, texts)
                if len(" ".join(text.split())) > search.MAX_REF:
                    assert isinstance(result, ModelRetry), (tool, text[:30])
                    assert len(str(result)) < 100, tool

    async def test_the_mcp_tools_refuse_one(self, store):
        from fastmcp import Client
        from fastmcp.exceptions import ToolError

        from lix_api.mcp_server import mcp

        async with Client(mcp) as c:
            for tool, args in (
                ("search_place", lambda text: {"query": text}),
                ("get_area_profile", lambda text: {"area": text}),
                ("rank_areas", lambda text: {"within": text}),
                ("compare_areas", lambda text: {"areas": ["Leeds", text]}),
                ("nearest_pois", lambda text: {"category": "pub", "near": text}),
                ("explain_score", lambda text: {"area": text}),
            ):
                for texts in LONG_NAMES:
                    for text in texts:  # as `quickly`
                        start = time.process_time()
                        with pytest.raises(ToolError, match=f"at most {search.MAX_REF} characters"):
                            await c.call_tool(tool, args(text))
                        if time.process_time() - start < SECONDS:
                            break
                    else:
                        pytest.fail(f"slow each time: {tool} {texts[0][:30]!r}")

    def test_white_space_of_any_kind_and_length_is_one_space(self, places):
        spaces = f" \t\n\u00a0{' ' * LONG}"
        assert first(places, f"{spaces}Hebden{spaces}Bridge{spaces}") == ("Hebden Bridge", "Leeds")
        assert first(places, f"Portishead{spaces},{spaces}Bristol")[0] == "Portishead"
        centre = within(places, "Leeds city centre")
        assert within(places, f"Leeds{spaces}city{spaces}centre") == centre
        assert within(places, f"County{spaces}Durham,{spaces}UK")[0] == "County Durham"
        # A full stop is a space too, once the words are folded
        durham = search.scope_councils(places, "County Durham")
        assert search.scope_councils(places, "Co. Durham England") == durham
        assert str(search.not_found(places, f"Nowhere{spaces}Else")) == (
            "Couldn't find 'Nowhere Else'"
        )
