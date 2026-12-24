"""ORR's station usage table is read with and without the lines of title above its headings."""

import pytest

from lix_pipeline.stage.transport import _orr_usage

TITLE = (
    '"Table 1410: Passenger entries, exits and interchanges by station",,,,\n'
    "This worksheet contains one table.,,,,\n"
    '"Some shorthand is used in this table, [z] = data not applicable",,,,\n'
)
TABLE = (
    'Station name,"Entries and exits: \nSeason tickets","Entries and exits:\nAll tickets",'
    "Interchanges,National Location Code (NLC)\n"
    'Abbey Wood,"1,200","9,871,234",[z],5131\n'
    "Aber,10,250000,3,3813\n"
    "A closed one,[z],[z],[z],9999\n"
)


BROKEN_TITLE = '"Table 1410: Passenger entries,\nexits and interchanges by station",,,,\n\n'


@pytest.mark.parametrize(
    "above",
    ["", TITLE, BROKEN_TITLE],
    ids=["December 2026", "until then", "a line break in the title"],
)
@pytest.mark.parametrize("mark", ["", "\ufeff"], ids=["plain", "byte order mark"])
def test_the_headings_are_found_wherever_they_stand(tmp_path, above, mark):
    path = tmp_path / "usage.csv"
    path.write_text(mark + above + TABLE, encoding="utf-8")
    assert _orr_usage(path).rows() == [
        ("Abbey Wood", "5131", 9871234.0),
        ("Aber", "3813", 250000.0),
    ]


def test_a_table_without_headings_is_refused(tmp_path):
    path = tmp_path / "usage.csv"
    path.write_text(TITLE, encoding="utf-8")
    with pytest.raises(ValueError, match="Station name"):
        _orr_usage(path)
