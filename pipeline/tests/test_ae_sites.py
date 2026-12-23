"""The curated list of emergency departments (config/data/ae_sites.csv) against the official
returns, and the script that renews its Scottish rows (#342)."""

import csv
import re

import polars as pl
import pytest

from lix_core.paths import get_project_root

# The sites with type 1 attendances in October 2026: "Type 1 & 2 attendances" by site in NHS
# England's ECDS activity file (published 10 December 2026), without its twelve eye, dental
# and women's hospitals, whose departments are type 2. Every one of the 120 trusts with type 1
# attendances in the monthly return of the same month has at least one of these.
NHS_ENGLAND_SITES = """
    E0A3H G0W1C I3W1A J4C3O N6J7V R0A02 R0A03 R0A07 R0A66 R0B01 R0B0Q R0D01 R0D02 R1FAA
    R1H12 R1HKH R1HNH R1K01 R1K04 RA201 RA701 RA723 RA7C2 RA901 RAE01 RAJ01 RAJ12 RAJ32
    RAL01 RAL26 RAL27 RAS01 RAX01 RBD01 RBK02 RBL14 RBN01 RBN51 RBN52 RBS25 RBT20 RC971
    RC979 RCB55 RCBCA RCD01 RCF22 RCUEF RCX70 RD130 RD816 RDE03 RDEE4 RDU01 RDU50 REF12
    REM21 REMRQ RF4DG RF4QH RFFAA RFRPA RFSDA RGN80 RGN90 RGP75 RGR50 RGT01 RH5A8 RH5O4
    RH801 RH880 RHM01 RHQNG RHU03 RHW01 RJ122 RJ224 RJ231 RJ611 RJ701 RJC02 RJE01 RJE09
    RJL30 RJL32 RJN71 RJR05 RJZ01 RJZ30 RK5BC RK950 RKB01 RKEQ4 RL403 RLQ01 RLT01 RM102
    RM301 RM315 RM317 RMC01 RMP01 RN325 RN506 RN541 RN707 RNA01 RNN62 RNNBX RNQ51 RNS01
    RNZ02 RP5BA RP5DR RPA02 RQ301 RQM01 RQM91 RQWG0 RQXM1 RR7EN RR801 RR813 RRF02 RRK15
    RRK97 RRK98 RRV03 RTD02 RTE01 RTE03 RTF86 RTG02 RTGFG RTH05 RTH08 RTK01 RTP04 RTRAT
    RTX02 RTXBU RVR05 RVR50 RVV01 RVV09 RVWAE RWA01 RWDDA RWDLA RWEAA RWF03 RWFTW RWG02
    RWH01 RWJ09 RWP01 RWP50 RWWWH RWY01 RWY02 RX1RA RXC01 RXC02 RXF05 RXF10 RXL01 RXN01
    RXN02 RXPCP RXPDA RXQ02 RXR20 RXWAS RXWAT RYJ01 RYJ02 RYR16 RYR18
""".split()
# Of them, those that see children only, by their own pages. St Thomas' (RJ122) has two
# rows: its own, and Evelina London's
CHILDREN_ONLY = {"RBS25", "RQ301", "RA723", "RBN52", "G0W1C", "R0A03", "RCUEF", "RJ122"}
RETURN = r"NHS England A&E attendances by site, [A-Z][a-z]+ 20\d\d \((\w{5})\)"
# A nation's furthest south, north, west and east, in degrees, rounded outwards
BOUNDS = {
    "E": (49.8, 55.9, -6.5, 1.8),
    "W": (51.3, 53.5, -5.4, -2.6),
    "S": (54.6, 60.9, -8.7, -0.7),
    "N": (54.0, 55.4, -8.2, -5.4),
    "I": (51.4, 55.5, -10.7, -5.9),
}
# "Major Emergency Departments" by hospital, StatsWales, November 2026
STATSWALES_MAJOR = {
    "Wrexham Maelor Hospital",
    "Glan Clwyd Hospital",
    "Ysbyty Gwynedd",
    "Ysbyty Bronglais / Bronglais Hospital",
    "Glangwili General Hospital",
    "Withybush Hospital",
    "Morriston Hospital",
    "University Hospital of Wales",
    "Prince Charles Hospital",
    "Royal Glamorgan Hospital",
    "Princess of Wales Hospital",
    "Grange University Hospital",
}


@pytest.fixture(scope="module")
def sites() -> list[dict]:
    with open(get_project_root() / "config" / "data" / "ae_sites.csv", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def test_every_type_1_department_of_england_is_on_the_list(sites):
    cited = {"type1": set(), "children": set()}
    for row in sites:
        if row["nation"] == "E" and row["type"] in cited:
            code = re.match(RETURN, row["source"])
            assert code, f"{row['name']} is a department without an official source"
            cited[row["type"]].add(code[1])
    assert cited["type1"] | cited["children"] == set(NHS_ENGLAND_SITES)
    assert cited["children"] == CHILDREN_ONLY
    # Every other site has a row that an adult can go to
    assert cited["type1"] == set(NHS_ENGLAND_SITES) - CHILDREN_ONLY | {"RJ122"}


def test_a_department_for_children_only_has_its_own_type(sites):
    """Ormskirk was the nearest "A&E" of 97,000 people, and turns an adult away."""
    kids = [r for r in sites if re.search(r"(?i)child|sick kids", r["name"] + r["source"])]
    assert len(kids) > len(CHILDREN_ONLY)
    apart = {r["name"] for r in kids if r["type"] != "children"}
    assert apart == {"Tallaght University Hospital"}  # adults' and children's departments


def test_every_major_department_of_wales_is_on_the_list(sites):
    major = [r for r in sites if r["nation"] == "W" and r["type"] == "type1"]
    assert {r["name"] for r in major} == STATSWALES_MAJOR
    assert all(r["source"].startswith("StatsWales") for r in major)


def test_every_site_has_a_known_type_a_source_and_a_position(sites):
    for row in sites:
        assert row["type"] in {"type1", "children", "other", "none"}, row["name"]
        assert row["source"] and row["checked_on"], row["name"]
        assert row["source_url"].startswith("https://"), row["name"]
        assert row["postcode"] or (row["lat"] and row["lon"]), row["name"]


def test_no_english_or_welsh_site_rests_on_a_map_alone(sites):
    """OpenStreetMap places a site and doesn't say what care it gives: a mental health
    centre and an ambulance station were on the list as A&Es."""
    tagged = [
        r["name"] for r in sites
        if r["nation"] in "EW" and re.match("OpenStreetMap", r["source"])
    ]  # fmt: skip
    assert tagged == []


def _placed_wrongly(rows: list[dict]) -> list[str]:
    out = []
    for r in rows:
        south, north, west, east = BOUNDS[r["nation"]]
        if r["lat"] and not (south < float(r["lat"]) < north and west < float(r["lon"]) < east):
            out.append(r["name"])
    return out


def test_every_site_lies_in_its_nation(sites):
    """A coarse check that needs no data. The build's own compares each position with the
    row's postcode or map object (``ae_position_problems``), so a row has one of them."""
    assert _placed_wrongly(sites) == []
    for row in sites:
        if row["type"] != "none":
            assert row["postcode"] or re.search(r"(node|way|relation) \d+", row["source"]), row
    bolton = next(r for r in sites if r["name"] == "Royal Bolton Hospital")
    assert _placed_wrongly([{**bolton, "lat": "0", "lon": "0"}]) == ["Royal Bolton Hospital"]
    swapped = {**bolton, "lat": bolton["lon"], "lon": bolton["lat"]}
    assert _placed_wrongly([swapped]) == ["Royal Bolton Hospital"]


def _row(name, nation, source, lat="", lon="", kind="type1"):
    return {
        "name": name, "nation": nation, "type": kind, "postcode": "", "lat": lat, "lon": lon,
        "source": source, "source_url": "https://example.org", "checked_on": "2026-01-01",
    }  # fmt: skip


def test_a_new_scottish_list_keeps_the_rows_kept_by_hand(tmp_path, monkeypatch):
    from lix_pipeline.curate import ae_sites

    monkeypatch.setenv("LIX_DATA_DIR", str(tmp_path))
    (tmp_path / "raw" / "phs_ae_sites").mkdir(parents=True)
    (tmp_path / "raw" / "phs_ae_sites" / "phs_ae_sites.csv").write_text(
        "TreatmentLocationName,TreatmentLocationCode,TreatmentLocationPostcode,"
        "CurrentDepartmentType,Status\n"
        "New Infirmary,X2,EH1 1AA,Type 1,Open\nShut Hospital,X3,EH1 1AB,Type 1,Closed\n"
        "Sick Kids,S319H,EH16 4TJ,Type 1,Open\n"
    )
    (tmp_path / "staged").mkdir()
    pl.DataFrame({
        "osm_type": ["w", "w"],
        "osm_id": [1, 2],
        "value": ["hospital", "hospital"],
        "emergency": ["yes", "yes"],
        "name": ["Worcester", "Private Hospital"],
        "lat": [52.19, 53.0],
        "lon": [-2.18, -1.0],
        "extract": ["osm_england", "osm_england"],
    }).write_parquet(tmp_path / "staged" / "osm_pois.parquet")  # fmt: skip
    hand = [
        _row(
            "Worcester", "E", "NHS England (RWP50); position: OpenStreetMap way 1", "52.19", "-2.18"
        ),
        _row("Craigavon", "N", "a trust's page", "54.4", "-6.4"),
    ]
    irish = _row("Beaumont", "I", "HSE", "53.4", "-6.2")
    old = _row("Old Infirmary", "S", "Public Health Scotland A&E sites (X1)")
    path = tmp_path / "sites.csv"
    with open(path, "w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=ae_sites.COLUMNS)
        writer.writeheader()
        writer.writerows([*hand, old, irish])

    ae_sites.update_list(path)

    with open(path, encoding="utf-8", newline="") as f:
        rows = list(csv.DictReader(f))
    assert [(r["name"], r["type"]) for r in rows] == [
        ("Worcester", "type1"),
        ("Craigavon", "type1"),
        ("New Infirmary", "type1"),
        ("Sick Kids", "children"),
        ("Beaumont", "type1"),
    ]
    assert [rows[0], rows[1], rows[4]] == [*hand, irish]


def test_a_tagged_hospital_without_a_row_is_named_not_added():
    from lix_pipeline.curate.ae_sites import unlisted

    rows = [
        _row("Worcester", "E", "position: OpenStreetMap way 1", "52.19", "-2.18"),
        _row("Not a hospital", "E", "position: OpenStreetMap node 2", "55.3", "-1.9", "none"),
    ]
    at = {"lat": 52.195, "lon": -2.18}
    hospitals = [
        {"name": "same object, moved", "osm": "way 1", "lat": 52.4, "lon": -2.18},
        {"name": "same place, new object", "osm": "way 9", **at},
        {"name": "known not to be one", "osm": "node 2", "lat": 55.3, "lon": -1.9},
        {"name": "missing", "osm": "way 12", "lat": 52.4, "lon": -2.18},
    ]
    assert [h["name"] for h in unlisted(rows, hospitals)] == ["missing"]
