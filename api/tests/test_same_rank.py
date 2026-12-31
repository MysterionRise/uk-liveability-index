"""The card ranks a measure as the pack does: areas with the same value share their place (#608)."""

from types import SimpleNamespace

import polars as pl
import pytest

from lix_api.services.scoring import better_than
from lix_core.scoring import RANKED_DIGITS, percentile_rank

# Half the areas have the same wet days. In some of them the build's arithmetic left another
# tenth digit, above or below
SHARED = 66.66666667
WET_DAYS = [10.0, 20.0, SHARED, SHARED + 3e-9, SHARED - 2e-9, SHARED, SHARED + 1e-9, 90.0, None]
NATIONS = ["E", "I", "E", "E", "I", "I", "E", "E", "E"]


def store(benchmark: str | None, own_rule: str) -> SimpleNamespace:
    return SimpleNamespace(
        features=pl.DataFrame({"nation": NATIONS, "n__wet_days": WET_DAYS}),
        scored=[SimpleNamespace(id="wet_days", benchmark=benchmark)],
        headline_rules={"E": "all", "I": own_rule},
    )


def cards(kept: SimpleNamespace) -> list[float | None]:
    return [better_than(kept, r).get("wet_days") for r in kept.features.iter_rows(named=True)]


def test_areas_with_the_same_value_have_the_same_figure():
    """Nottingham E01013907: better than 70% by the card, and 85% by the map and the pack."""
    kept = store(None, "all")
    said = cards(kept)
    assert len(set(said[2:7])) == 1 and said[8] is None
    assert said == pytest.approx(
        kept.features.select(percentile_rank(pl.col("n__wet_days"))).to_series().to_list()
    )


@pytest.mark.parametrize(("benchmark", "own_rule"), [("nation", "all"), (None, "nation")])
def test_so_have_the_areas_of_one_nation(benchmark, own_rule):
    kept = store(benchmark, own_rule)
    inside = percentile_rank(pl.col("n__wet_days"), pl.col("nation"))
    both = percentile_rank(pl.col("n__wet_days"))
    pack = pl.when((pl.col("nation") == "I") | (benchmark == "nation")).then(inside).otherwise(both)
    assert cards(kept) == pytest.approx(kept.features.select(pack).to_series().to_list())


def test_a_difference_in_the_digits_that_count_is_kept():
    kept = store(None, "all")
    step = 10.0 ** (2 - RANKED_DIGITS)  # one of the last digit that counts, for 10 to 99
    kept.features = pl.DataFrame({"nation": ["E"] * 3, "n__wet_days": [50.0, 50.0 + step, 60.0]})
    assert cards(kept) == [0, 50, 100]
