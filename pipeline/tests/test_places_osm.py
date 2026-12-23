def test_northern_irish_places_take_the_nearest_postcodes_district(monkeypatch):
    """Every Northern Irish place had an empty postcode_district (#211)."""
    import polars as pl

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
    import polars as pl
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
    # A build without the neighbour cannot tell the border from the shore
    monkeypatch.setattr(places_osm, "active_nations", lambda: ("N",))
    assert councils_of("N") == {"Larne": "Mid and East Antrim"}
