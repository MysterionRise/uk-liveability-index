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
# The other sites of the same file with more attendances of all types than of types 1 and 2:
# urgent treatment centres, minor injury units and walk-in centres
NHS_ENGLAND_URGENT = """
    8J094 A5D4Q A9W0U AD903 AD913 ANH02 ANH27 ANH28 AQN04 ARN02 ARN17 AXA03 B0J4D B5A1X
    B9A0M D0W0K DCX01 DX802 E2O8F F4I4D G0Q0L H8E8U H8F4D I6W3G I9M1D J4X8V K6K0R M8Z3A
    N4N7E NCE01 NIT03 NNF09 NNF16 NNF41 NNF94 NNFA7 NNJ07 NNJ0H NNJ14 NQT4Q NQT5F NQT5H
    NQTE4 NQTE8 NQTE9 NR318 NTPAD NTPAN NTV0B NTV0W NX101 NXL03 O8F6N Q0C6J R0A09 R0D0I
    R0D0K R1D21 R1D22 R1D34 R1DF5 R1K02 R6H5N RA20B RA957 RA979 RALC7 RATAC RAX05 RBN55
    RBT21 RCB07 RCBL8 RCD02 RDE81 RDEE2 RDR3E RDRBM RDRCK RDRCR RDRHM RDRLV RDYFQ RDYJG
    RDYJJ RDYJK REF01 REF04 REF27 REF81 REF85 REF86 REF87 REF90 REFWW REM40 REM77 RGN49
    RH5F2 RH5F4 RH5F5 RH5F7 RH5F8 RH5G5 RH5K6 RH854 RH858 RH8H8 RHQHH RHU10 RJ121 RJ230 RJ613
    RJ615 RJC03 RJE05 RJE07 RK5HP RK906 RK922 RK935 RKB03 RKB36 RL402 RM131 RM316 RN542
    RN701 RNNBD RNNBE RNUDY RNUED RNUEE RNUEG RP5MM RPA17 RPA29 RQM25 RR729 RRF92 RRK99
    RT1LE RT1LF RT1LG RTDCA RTDEN RTFDH RTFDJ RTFDR RTFED RTFFS RTG50 RTG54 RTQ04 RTQ21
    RTQ29 RTQ42 RTQ87 RTR18 RTR45 RTXBW RV9WE RVV02 RVVKC RVWAA RW170 RW43D RW43E RW44V
    RW45A RWF07 RWG08 RWH20 RWP03 RWP05 RWP06 RWP31 RWW18 RWWHG RWX86 RXF03 RXQ50 RXR10
    RXR74 RY539 RY550 RY552 RY567 RY568 RY572 RY702 RY704 RY8AE RY8AH RY8DG RY8RH RYFFC
    RYJ03 RYX01 RYX02 RYX11 RYX23 RYX24 RYYCH RYYCW U3P3E U4H8W V3G5N V3M0G W5R9N W8J8H
    W8S2X Y4W1S Z4L8T
""".split()
# Of them, the one that sees children only, by the NHS's list for Cheshire and Merseyside
SMITHDOWN = "RW43E"
# Units that see people on the same day, whether they walk in or are booked by phone, and that
# the return has no line for, each on the page of its trust, its board or its provider
# (24 December 2026)
NAMED_ELSEWHERE = {
    "Alfred Bean Hospital, Driffield",
    "Axminster Medical Practice",
    "Barry Hospital",
    "Blandford Hospital",
    "Broad Lane Walk-in Centre, Sheffield",
    "Cardigan Integrated Care Centre",
    "Castle Gardens Surgery, Torrington",
    "Combe Coastal Practice, Ilfracombe",
    "Edenbridge Memorial Health Centre",
    "Fryatt Hospital, Harwich",
    "Holsworthy Medical Centre",
    "Isles of Scilly Hospital, St Mary's",
    "Lynton Health Centre",
    "Miriam Medical Centre, Birkenhead",
    "Okehampton Medical Centre",
    "Park Surgery, Littlehampton",
    "Rossendale Minor Injuries Unit",
    "Rutland Memorial Hospital, Oakham",
    "Sid Valley Practice, Sidmouth",
    "Stennack Surgery, St Ives",
    "Tenbury Community Hospital",
    "Thurrock Community Hospital, Grays",
    "Victoria Central Walk-in Centre, Wallasey",
    "Winchcombe Medical Centre",
    "Withernsea Hospital",
}
# nidirect's list, 24 December 2026: "Minor Injury Units / Urgent Care services" and the
# emergency departments, of which the children's hospital is one
NIDIRECT_UNITS = {
    "Downe Hospital",
    "Lagan Valley Hospital",
    "Mid Ulster Hospital, Magherafelt",
    "Omagh Hospital and Primary Care Complex",
    "South Tyrone Hospital, Dungannon",
}
# The HSE's "Find urgent and emergency care", 24 December 2026: 29 emergency departments, of
# which three see nobody over 15, and 15 injury units (#494)
HSE_DEPARTMENTS = {
    "type1": {
        "Beaumont Hospital",
        "Cavan General Hospital",
        "Connolly Hospital",
        "Cork University Hospital",
        "Letterkenny University Hospital",
        "Mater Misericordiae University Hospital",
        "Mayo University Hospital",
        "Mercy University Hospital",
        "Midland Regional Hospital Mullingar",
        "Midland Regional Hospital Portlaoise",
        "Midland Regional Hospital Tullamore",
        "Naas General Hospital",
        "Our Lady of Lourdes Hospital, Drogheda",
        "Our Lady's Hospital, Navan",
        "Portiuncula University Hospital",
        "Sligo University Hospital",
        "St James's Hospital",
        "St Luke's General Hospital, Kilkenny",
        "St Vincent's University Hospital",
        "Tallaght University Hospital",
        "Tipperary University Hospital, Clonmel",
        "University Hospital Galway",
        "University Hospital Kerry",
        "University Hospital Limerick",
        "University Hospital Waterford",
        "Wexford General Hospital",
    },
    "children": {
        "Children's Health Ireland at Crumlin",
        "Children's Health Ireland at Tallaght",
        "Children's Health Ireland at Temple Street",
    },
    "other": {
        "Ballina District Hospital injury unit",
        "Bantry General Hospital injury unit",
        "Cashel injury unit, Our Lady's Campus",
        "Ennis Hospital injury unit",
        "Louth County Hospital injury unit, Dundalk",
        "Mallow General Hospital injury unit",
        "Mater Smithfield Rapid Injury Clinic, Dublin",
        "Mercy injury unit, Gurranabraher, Cork",
        "Monaghan Hospital injury unit",
        "Naas Hospital injury unit, Vista Primary Care Centre",
        "Nenagh Hospital injury unit",
        "Regional Hospital Mullingar injury unit",
        "Roscommon University Hospital injury unit",
        "St Columcille's Hospital injury unit, Loughlinstown",
        "St John's Hospital injury unit, Limerick",
    },
}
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
    assert cited["type1"] | cited["children"] == set(NHS_ENGLAND_SITES) | {SMITHDOWN}
    assert cited["children"] == CHILDREN_ONLY | {SMITHDOWN}
    # Every other site has a row that an adult can go to
    assert cited["type1"] == set(NHS_ENGLAND_SITES) - CHILDREN_ONLY | {"RJ122"}


def test_every_urgent_care_site_of_england_is_on_the_list(sites):
    """The list had 14 of them: Redcar read the way to Middlesbrough (#491)."""
    from lix_pipeline.curate.ae_sites import NOT_COMPILED

    cited = {c[1] for r in sites if r["type"] == "other" and (c := re.match(RETURN, r["source"]))}
    assert set(NHS_ENGLAND_URGENT) - cited == set(NOT_COMPILED) | {SMITHDOWN}
    # Rotherham's urgent care has a row beside the one of its emergency department
    assert cited - set(NHS_ENGLAND_URGENT) == {"RFRPA"}


def test_a_walk_in_unit_that_no_return_counts_is_on_the_list(sites):
    """Rossendale read the way to Accrington, and Omagh the way to Enniskillen (#491)."""
    names = {
        n: {r["name"] for r in sites if r["nation"] == n and r["type"] == "other"} for n in "EWN"
    }
    assert NAMED_ELSEWHERE - (names["E"] | names["W"]) == set()
    assert names["N"] == NIDIRECT_UNITS


def test_every_department_and_injury_unit_of_the_hse_is_on_the_list(sites):
    """Navan was not: half of Meath read the way to Drogheda or Blanchardstown (#494)."""
    irish = [r for r in sites if r["nation"] == "I"]
    assert len(irish) == 29 + 15
    for kind, names in HSE_DEPARTMENTS.items():
        assert {r["name"] for r in irish if r["type"] == kind} == names


def test_a_centre_the_new_month_lacks_is_named(tmp_path, monkeypatch, caplog):
    """With November's return ten centres left the list without a word, Derby and Woking
    among them (#491)."""
    from lix_pipeline.curate import ae_sites

    path = tmp_path / "sites.csv"
    source = f"{ae_sites.NHSE_SOURCE}, October 2026 ({{}}), {ae_sites.COMPILED}"
    old = [
        _row("Derby", "E", source.format("U4H8W"), kind="other"),
        _row("Redcar", "E", source.format("RTR18"), kind="other"),
        _row("The Beat", "E", source.format("RW45A"), kind="other"),
        _row("Linda McCartney Centre", "E", "its own page (RW45A)", kind="other"),
        _row("Beaumont", "I", "HSE"),
    ]
    with open(path, "w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=ae_sites.COLUMNS)
        writer.writeheader()
        writer.writerows(old)
    redcar = {**old[1], "source": source.format("RTR18").replace("October", "November")}
    monkeypatch.setattr(ae_sites, "scotland_rows", lambda today: [])
    monkeypatch.setattr(ae_sites, "osm_hospitals", list)
    monkeypatch.setattr(ae_sites, "england_rows", lambda *a: ([redcar], []))
    with caplog.at_level("WARNING"):
        ae_sites.update_list(path, nhs_england=tmp_path / "november.xlsx")
    with open(path, encoding="utf-8", newline="") as f:
        assert [r["name"] for r in csv.DictReader(f)] == [
            "Linda McCartney Centre",
            "Redcar",
            "Beaumont",
        ]
    named = [r.message for r in caplog.records if "No longer compiled" in r.message]
    assert len(named) == 1 and "Derby" in named[0] and "U4H8W" in named[0]


def test_a_compiled_site_is_open_and_not_an_office(monkeypatch):
    from lix_pipeline.curate import ae_sites

    head = ["Parent Organisation", "Organisation", "Organisation Code", "a", "b", "All", "c"]
    sheet = [
        ["Period: October 2026"] + [None] * 6,
        ["Status: Finalised"] + [None] * 6,
        head,
        ["England", "London", "Y56", "9", "9", "99", "9"],
        ["London", "NHS Thames Valley ICB", "S0E4D", "9", "9", "99", "9"],
        ["Trust", "Total", "RXX", "**", "**", "70", "0"],
        ["Trust", "Big Hospital", "RXX01", "50", "9", "80", "9"],
        ["Trust", "Eye Hospital", "RXX06", "60", "*", "60", "*"],
        ["Trust", "Eyes and Injuries", "RXX07", "60", "*", "90", "*"],
        ["Trust", "Urgent Treatment Centre", "RXX02", "**", "**", "20", "0"],
        ["Trust", "Shut Centre", "RXX03", "**", "**", "20", "0"],
        ["Trust", "Kept By Hand", "RXX04", "**", "**", "20", "0"],
        ["Trust", "Quiet Ward", "RXX05", "**", "**", "*", "0"],
        ["Greenwich Health", "Greenwich Health", "DCX01", "**", "**", "20", "0"],
    ]
    frame = pl.DataFrame(sheet, schema=[str(i) for i in range(7)], orient="row")
    monkeypatch.setattr(ae_sites.pl, "read_excel", lambda *a, **k: frame)
    directory = {
        "RXX02": {"status": "Active", "town": "Redcar", "postcode": "TS10 4NW"},
        "RXX07": {"status": "Active", "town": "Sheffield", "postcode": "S10 2JF"},
        "RXX03": {"status": "Inactive", "town": "Redcar", "postcode": "TS10 1AA"},
    }
    hand = [
        _row(name, "E", f"NHS England A&E attendances by site, May 2026 ({code})")
        for name, code in (("Big Hospital", "RXX01"), ("Kept", "RXX04"))
    ]

    rows, left = ae_sites.england_rows("a file", hand, "2026-12-23", directory.__getitem__)

    assert [(r["name"], r["type"], r["postcode"]) for r in rows] == [
        ("Eyes and Injuries", "other", "S10 2JF"),
        ("Urgent Treatment Centre, Redcar", "other", "TS10 4NW"),
    ]
    assert re.match(RETURN, rows[1]["source"])[1] == "RXX02"
    assert [re.search(r"\((\w{5})\)", site)[1] for site in left] == ["RXX03", "DCX01"]

    frame = frame.filter(pl.col("0") != "Status: Finalised")
    with pytest.raises(ValueError, match="provisional"):
        ae_sites.england_rows("a file", hand, "2026-12-23", directory.__getitem__)


def test_a_department_for_children_only_has_its_own_type(sites):
    """Ormskirk was the nearest "A&E" of 97,000 people, and turns an adult away."""
    kids = [r for r in sites if re.search(r"(?i)child|sick kids", r["name"] + r["source"])]
    assert len(kids) > len(CHILDREN_ONLY)
    assert [r["name"] for r in kids if r["type"] != "children"] == []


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


@pytest.mark.parametrize(
    ("name", "lat", "lon", "way"),
    [
        ("Ninewells Hospital", 56.465, -3.040, 26794119),
        ("Uist & Barra Hospital", 57.474, -7.386, 352403371),
    ],
)
def test_a_hospital_away_from_its_postcode_is_at_its_bus_stop(sites, name, lat, lon, way):
    """Ninewells has a postcode for bulk mail, 3 km away near Perth Road: areas there read
    450 m to an A&E, and those beside the hospital kilometres (#692). That of Uist & Barra is
    900 m off. ``lat`` and ``lon`` are their stops' (NaPTAN)."""
    (row,) = (r for r in sites if r["name"] == name)
    assert abs(float(row["lat"]) - lat) < 0.003 and abs(float(row["lon"]) - lon) < 0.003
    assert row["source"].endswith(f"; position: OpenStreetMap way {way}")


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


def test_a_new_scottish_list_keeps_a_position_found_by_hand():
    """Ninewells went back to its bulk-mail postcode with every new list (#692)."""
    from lix_pipeline.curate.ae_sites import PHS_SOURCE, merge

    def row(code, postcode, position="", lat="", lon="", day="2027-02-01"):
        found = _row("Ninewells", "S", f"{PHS_SOURCE} ({code}){position}", lat, lon)
        return {**found, "postcode": postcode, "checked_on": day}

    place = ("; position: OpenStreetMap way 26794119", "56.4636", "-3.038")
    old = row("T101H", "DD1 9SY", *place, day="2027-01-01")
    plain = row("X101H", "DD1 1AA", day="2027-01-01")
    new = [row("T101H", "DD1 9SY"), row("X101H", "DD1 1AA")]
    assert merge([old, plain], new) == [row("T101H", "DD1 9SY", *place), new[1]]
    # Half of the list's postcodes have no space, and not the same ones for good
    assert merge([old], [row("T101H", "DD19SY")]) == [row("T101H", "DD19SY", *place)]
    # A site that has moved is placed by its new postcode
    assert merge([old], [row("T101H", "DD2 1SG")]) == [row("T101H", "DD2 1SG")]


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
