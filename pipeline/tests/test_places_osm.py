import polars as pl


def test_northern_irish_places_take_the_nearest_postcodes_district(monkeypatch):
    """Every Northern Irish place had an empty postcode_district (#211)."""
    import lix_pipeline.geo.nspl as nspl_mod
    from lix_pipeline.stage.places_osm import nearest_district

    pcs = pl.DataFrame({
        "postcode": ["BT1 1AA", "BT47 2AB"],
        "east1m": [333_000.0, 243_000.0], "north1m": [374_000.0, 417_000.0],
    })  # fmt: skip
    monkeypatch.setattr(nspl_mod, "load_nspl", lambda **kw: pcs.lazy())
    places = pl.DataFrame(
        {"x": [333_200.0, 243_100.0, 300_000.0], "y": [374_100.0, 417_050.0, 300_000.0]}
    )
    assert nearest_district(places, "N").to_list() == ["BT1", "BT47", None]
    assert nearest_district(places, "I").to_list() == [None, None, None]


def test_a_town_just_off_its_councils_outline_keeps_its_council(monkeypatch, caplog):
    """Carrickfergus, 28 m outside its council at the harbour, was no place at all; and a
    village over the border, as near to the council, still is not its (#415)."""
    import geopandas as gpd
    from shapely.geometry import box

    import lix_pipeline.geo.boundaries as boundaries
    from lix_pipeline.stage import places_osm

    # Two councils that meet at x = 10,000, the sea north of both
    councils = {"N": ("Mid and East Antrim", 0), "I": ("Donegal", 10_000)}

    def upper_polygons(nation):
        name, west = councils[nation]
        return gpd.GeoDataFrame(
            {"lad_cd": [nation], "lad_nm": [name]},
            geometry=[box(west, 0, west + 10_000, 10_000)],
            crs=27700,
        )

    monkeypatch.setattr(boundaries, "upper_polygons", upper_polygons)
    found = {
        "Larne": (5_000, 5_000, "Town"),
        "Carrickfergus": (5_000, 10_028, "Town"),
        "Lifford": (10_300, 5_000, "Town"),
        "Buncrana": (15_000, 10_669, "Town"),
        "Rathlin": (5_000, 12_000, "Hamlet"),
    }
    places = pl.DataFrame({
        "osm_id": range(len(found)), "name": list(found), "name_ga": [""] * len(found),
        "name_alt": [f"{n} Harbour" for n in found],
        "place_type": [k for _, _, k in found.values()],
        "lon": [float(x) for x, _, _ in found.values()],
        "lat": [float(y) for _, y, _ in found.values()],
    })  # fmt: skip
    monkeypatch.setattr(places_osm, "extracts_for", lambda n: ["island"] if n in "NI" else [])
    monkeypatch.setattr(places_osm, "places_from_pbf", lambda pbf: places)
    monkeypatch.setattr(places_osm, "lonlat_to_bng", lambda lon, lat: (lon, lat))
    monkeypatch.setattr(
        places_osm, "nearest_district", lambda df, n: pl.lit(None).alias("postcode_district")
    )

    def councils_of(nation):
        return dict(places_osm.osm_places(nation).select("name", "local_authority").iter_rows())

    monkeypatch.setattr(places_osm, "active_nations", lambda: ("N", "I"))
    north = {"Larne": "Mid and East Antrim", "Carrickfergus": "Mid and East Antrim"}
    assert councils_of("N") == north
    assert councils_of("I") == {"Lifford": "Donegal", "Buncrana": "Donegal"}
    # The search reads the second name, so it has to leave this step: "Londonderry" (#375)
    staged = places_osm.osm_places("N")
    assert staged["name_alt"].to_list() == ["Larne Harbour", "Carrickfergus Harbour"]
    # A build without the neighbour cannot tell the border from the shore
    monkeypatch.setattr(places_osm, "active_nations", lambda: ("N",))
    assert councils_of("N") == {"Larne": "Mid and East Antrim"}


def test_a_place_is_found_by_its_other_name_too():
    """ "Londonderry" found a suburb of Sandwell and not Derry (#375)."""
    from lix_pipeline.stage.places_osm import names_of

    def names(name, **tags):
        return names_of({"name": name, **{k.replace("__", ":"): v for k, v in tags.items()}})

    assert names("Derry/Londonderry", name__ga="Doire") == ("Derry", "Londonderry")
    assert names("Tobercurry", alt_name="Tubbercurry") == ("Tobercurry", "Tubbercurry")
    assert names("Casla", name__en="Casla", alt_name__en="Costello") == ("Casla", "Costello")
    assert names("Portlaoise", alt_name="Port Laoise;Maryborough") == ("Portlaoise", "Maryborough")
    # The same name again, or the Irish one, which has its own column
    assert names("Doctors Bungalows 7", alt_name="12") == ("Doctors Bungalows 7", None)
    assert names("Bangor Erris", alt_name="Bangor-Erris") == ("Bangor Erris", None)
    assert names("Rathangan", alt_name="Ráth Iomgháin", name__ga="Ráth Iomgháin")[1] is None
    assert names("Dingle / Daingean Uí Chúis", name__ga="Daingean Uí Chúis") == ("Dingle", None)
    assert names("Larne") == ("Larne", None)
    # A remark
    assert names("Inchinattin", alt_name="Known locally as 'Stanley's'")[1] is None


def _places(rows: list[tuple]) -> pl.DataFrame:
    columns = ["place_id", "name", "place_type", "name_alt", "local_authority", "country"]
    return pl.DataFrame(rows, schema=dict.fromkeys(columns, pl.Utf8), orient="row")


def test_another_places_own_name_is_not_an_other_name():
    """ "Downies" found a village of Donegal before the one in Aberdeenshire (#375)."""
    from lix_pipeline.stage.places_osm import without_taken_names

    alts = {
        "Drumconrath": "Drumcondra",  # a suburb of Dublin
        "Downings": "Downies",
        "Ballynonty": "The Four Roads",
        "Ninemilehouse": "Killcullen",
        "Tobercurry": "Tubbercurry",
        "Neale": "The Neale",  # its own name
    }
    own = ["Drumcondra", "Four Roads", "Kilcullen"]
    df = _places(
        [(f"osm:{n}", n, "Village", alt, None, "Ireland") for n, alt in alts.items()]
        + [(f"osm:{n}", n, "Suburban Area", None, None, "Ireland") for n in own]
        + [("osgb1", "Downies", "Village", None, None, "Scotland")]
        + [("osgb2", "Londonderry", "Suburban Area", None, None, "England")]
        # A city keeps the name it shares; the Welsh form is no second name of OpenStreetMap's
        + [("osm:1", "Derry", "City", "Londonderry", None, "Northern Ireland")]
        + [("osgb3", "Bala", "Town", "Y Bala", None, "Wales")]
        + [("osgb4", "Bridge", "Village", "Bala", None, "Wales")]
    )
    out = without_taken_names(df).filter(pl.col("name_alt").is_not_null())
    assert dict(out.select("name", "name_alt").iter_rows()) == {
        "Tobercurry": "Tubbercurry",
        "Neale": "The Neale",
        "Derry": "Londonderry",
        "Bala": "Y Bala",
        "Bridge": "Bala",
    }
