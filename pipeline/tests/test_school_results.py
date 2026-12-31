"""A school that converted carries the results of the school it was before (#542)."""

from datetime import date
from pathlib import Path
from types import SimpleNamespace

import polars as pl
import pytest

from lix_pipeline.qa.report import results_of_schools
from lix_pipeline.stage import schools
from lix_pipeline.stage.schools import (
    OEIF_SUB,
    REPORT_CARD_AREAS,
    predecessors,
    stage_ks2_results,
    stage_ks4_results,
    stage_ofsted_schools,
)

CLOSED, CONVERTED = "Closed", "Academy Converter"
MERGED = "Result of Amalgamation/Merger"


def school(urn: int, number: str, postcode: str, **other) -> dict:
    """A row of GIAS: an open community primary school unless ``other`` says otherwise."""
    row = {
        "URN": urn, "LA (code)": "380", "EstablishmentNumber": number, "Postcode": postcode,
        "PhaseOfEducation (name)": "Primary",
        "EstablishmentTypeGroup (name)": "Local authority maintained schools",
        "EstablishmentStatus (name)": "Open", "ReasonEstablishmentClosed (name)": "",
        "OpenDate": "", "CloseDate": "",
    }  # fmt: skip
    names = {"phase": "PhaseOfEducation (name)", "group": "EstablishmentTypeGroup (name)",
             "reason": "ReasonEstablishmentClosed (name)", "opened": "OpenDate"}  # fmt: skip
    row |= {names[k]: v for k, v in other.items() if k in names}
    if "closed" in other:
        row |= {"EstablishmentStatus (name)": CLOSED, "CloseDate": other["closed"]}
    return row


def academy(urn: int, number: str, postcode: str, opened: str, **other) -> dict:
    return school(urn, number, postcode, group="Academies", opened=opened, **other)


SCHOOLS = [
    # Converts under its number
    school(1, "2001", "BD1 1AA", closed="31-08-2026", reason=CONVERTED),
    academy(101, "2001", "BD1 1AA", "01-09-2026"),
    # A new trust takes an academy on, and the number changes with it
    school(2, "2002", "BD2 2AA", closed="31-12-2025", reason="Fresh Start", group="Academies"),
    academy(102, "4002", "BD2 2AA", "01-01-2026"),
    # Two schools become one, on the site of the first: neither's result is the new school's
    school(3, "2003", "BD3 3AA", closed="31-08-2026", reason=MERGED),
    school(4, "2004", "BD4 4AA", closed="31-08-2026", reason=MERGED),
    academy(103, "2103", "BD3 3AA", "01-09-2026"),
    # Two that convert on one site on one day under new numbers cannot be told apart
    school(5, "2005", "BD5 5AA", closed="31-08-2026", reason=CONVERTED),
    school(6, "2006", "BD5 5AA", closed="31-08-2026", reason=CONVERTED),
    academy(105, "4005", "BD5 5AA", "01-09-2026"),
    academy(106, "4006", "BD5 5AA", "01-09-2026"),
    # Closed for good, and years later a new school opens on the site
    school(7, "2007", "BD7 7AA", closed="31-08-2024", reason="Closure"),
    academy(107, "4007", "BD7 7AA", "01-09-2026"),
    # A secondary school opens on the site of a primary school that converts elsewhere
    school(8, "2008", "BD8 8AA", closed="31-08-2026", reason=CONVERTED),
    academy(108, "4008", "BD8 8AA", "01-09-2026", phase="Secondary"),
    # Has results of its own since it converted
    school(9, "2009", "BD9 9AA", closed="31-10-2025", reason=CONVERTED),
    academy(109, "2009", "BD9 9AA", "01-11-2025"),
    # Converts in the spring: the new school is not open yet
    school(10, "2010", "BD10 1AA", closed="31-03-2027", reason=CONVERTED),
    academy(110, "2010", "BD10 1AA", "01-04-2027")
    | {"EstablishmentStatus (name)": "Proposed to open"},
    # Moves to a new building on the day it converts: only the number says that it is the same
    school(11, "2011", "BD11 1AA", closed="31-08-2026", reason=CONVERTED),
    academy(111, "2011", "BD11 2BB", "01-09-2026"),
    # A sponsor takes a school over
    school(12, "2012", "BD12 1AA", closed="31-08-2026", reason="For Academy"),
    academy(112, "4012", "BD12 1AA", "01-09-2026"),
    # Converted and closed for good; two years later a new school gets the number and the site
    school(13, "2013", "BD13 1AA", closed="31-08-2024", reason=CONVERTED),
    academy(113, "2013", "BD13 1AA", "01-09-2026"),
    # New number, and no address in the file yet
    school(14, "2014", "BD14 1AA", closed="31-08-2026", reason="Fresh Start"),
    academy(114, "4014", "", "01-09-2026"),
]


@pytest.fixture
def raw(tmp_path: Path, monkeypatch) -> Path:
    monkeypatch.setenv("LIX_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(schools, "LINKS_BY_HAND", {114: 14, 900: 901})
    for slug in ("gias", "ks2_results", "ks4_results", "ofsted_schools"):
        (tmp_path / "raw" / slug).mkdir(parents=True)
    pl.DataFrame(SCHOOLS).write_csv(tmp_path / "raw" / "gias" / "gias.csv")
    return tmp_path / "raw"


def test_a_conversion_has_one_predecessor_and_a_merger_has_none(raw):
    assert predecessors().rows() == [
        (101, 1), (102, 2), (109, 9), (111, 11), (112, 12), (114, 14),
    ]  # fmt: skip


def test_the_links_set_by_hand_are_no_school_twice():
    links = schools.LINKS_BY_HAND
    assert links[152870] == 137196  # Meridian Academy was Ormiston Maritime Academy
    assert len({*links, *links.values()}) == 2 * len(links)


def test_a_converted_school_keeps_its_inspection_until_it_has_its_own(raw):
    """Olton Primary counted as never inspected, with a report under its old number (#542)."""
    empty = dict.fromkeys(
        [*REPORT_CARD_AREAS, *OEIF_SUB, "Safeguarding standards", "Publication date",
         "Ungraded inspection overall outcome", "Date of latest ungraded inspection",
         "Category of concern"], "NULL",
    )  # fmt: skip
    pl.DataFrame([
        empty | {"URN": urn, "Ofsted phase": "Primary",
                 "Latest OEIF overall effectiveness": grade,
                 "Inspection start date of latest OEIF graded inspection": "11/01/2024"}
        for urn, grade in ((1, "1"), (9, "4"), (109, "2"))
    ]).write_csv(raw / "ofsted_schools" / "ofsted_schools.csv")  # fmt: skip
    df = stage_ofsted_schools(as_of=date(2026, 12, 1)).collect().sort("urn")
    assert df.select("urn", "predecessor").rows() == [(1, None), (9, None), (101, 1), (109, None)]
    quality = dict(df.select("urn", "quality").iter_rows())
    assert quality[101] == quality[1] > quality[109] > quality[9]
    assert df["inspection_date"].unique().to_list() == [date(2024, 1, 11)]


def test_a_converted_primary_keeps_its_predecessors_results(raw):
    results = {1: 60, 2: 71, 3: 50, 4: 80, 5: 40, 6: 90, 7: 55, 8: 66, 9: 30, 109: 77}
    pl.DataFrame(
        {
            "time_period": "202526",
            "school_urn": [str(u) for u in results],
            "breakdown": "Total",
            "subject": "Reading, writing and maths",
            "expected_standard_pupil_percent": list(results.values()),
        }
    ).write_csv(raw / "ks2_results" / "ks2_results.csv")
    df = stage_ks2_results().collect()
    assert df["urn"].n_unique() == df.height == len(results) + 2
    carried = df.filter(pl.col("predecessor").is_not_null()).sort("urn")
    assert carried.select("urn", "ks2_rwm_pct", "predecessor", "period").rows() == [
        (101, 60, 1, "202526"),
        (102, 71, 2, "202526"),
    ]
    # Its own result comes first
    assert df.filter(pl.col("urn") == 109).select("ks2_rwm_pct", "predecessor").row(0) == (77, None)


def test_a_converted_secondary_keeps_its_predecessors_results(raw):
    pl.DataFrame(
        {
            "time_period": "202526", "school_urn": ["1", "3"], "school_name": ["A", "B"],
            "establishment_type_group": "Local authority maintained schools",
            **dict.fromkeys(("breakdown", "sex", "disadvantage_status", "first_language",
                             "prior_attainment", "mobility"), "Total"),
            "attainment8_average": [44.5, 50.0], "pupil_count": [120, 90],
            "engmath_entering_percent": [96.0, 97.0],
        }
    ).write_csv(raw / "ks4_results" / "ks4_results.csv")  # fmt: skip
    df = stage_ks4_results().collect().sort("urn")
    assert df.select("urn", "attainment8", "pupils", "predecessor").rows() == [
        (1, 44.5, 120, None),
        (3, 50.0, 90, None),
        (101, 44.5, 120, 1),
    ]


def test_the_quality_report_counts_whose_results_the_schools_carry(raw):
    measure = SimpleNamespace(
        id="primary_results",
        builder="education:school_results",
        params={"slug": "ks2_results", "phases": ["Primary", "All-through"]},
    )
    others = [SimpleNamespace(id="other", builder="health:nearest", params={})]
    assert "Not counted: ks2_results" in results_of_schools([measure, *others])
    staged = raw.parent / "staged"
    staged.mkdir()
    pl.DataFrame(
        {
            "urn": [101, 102, 109, 120, 121, 122, 123, 124],
            "name": ["A", "B", "C", "Nine Elms Infants", "Meridian Primary", "F", "G", "H"],
            "phase": ["Primary"] * 7 + ["Secondary"],
            "high_age": [11, 11, 11, 7, 11, 11, 11, 16],
            "opened_as": [CONVERTED] * 6 + [None, CONVERTED],
            "type_group": ["Academies"] * 5 + ["Independent schools", "Welsh schools", "Academies"],
            "lsoa21cd": ["E01000001"] * 6 + ["W01000001", "E01000001"],
        }
    ).write_parquet(staged / "schools.parquet")
    pl.DataFrame(
        {"urn": [101, 102, 109, 1, 2], "period": "202526", "predecessor": [1, 2, None, None, None]}
    ).write_parquet(staged / "ks2_results.parquet")
    text = results_of_schools([measure, *others])
    assert "| predecessor's | none | of them: pupils leave before the tests |" in text
    assert "| primary_results | 5 | 1 | 2 | 2 | 1 |" in text
    # An infant school has no results to lose; the other has, under a number nobody has found
    assert "`LINKS_BY_HAND`): Meridian Primary (121)." in text
