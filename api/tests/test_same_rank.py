"""The card ranks a measure as the pack does: areas with the same value share their place (#608)."""

from pathlib import Path
from types import SimpleNamespace

import polars as pl
import pytest

from lix_api.services.scoring import better_than
from lix_api.store import Store
from lix_core.scoring import RANKED_DIGITS, percentile_rank

# Half the areas have the same wet days. In some of them the build's arithmetic left another
# tenth digit, above or below
SHARED = 66.66666667
WET_DAYS = [10.0, 20.0, SHARED, SHARED + 3e-9, SHARED - 2e-9, SHARED, SHARED + 1e-9, 90.0, None]
NATIONS = ["E", "I", "E", "E", "I", "I", "E", "E", "E"]


def store(benchmark: str | None, own_rule: str, scores=WET_DAYS, nations=NATIONS) -> Store:
    kept = Store(serve_dir=Path("no pack"))
    vars(kept).update(
        features=pl.DataFrame(
            {"nation": nations, "ruc_class": ["urban"] * len(nations), "n__wet_days": scores}
        ),
        scored=[SimpleNamespace(id="wet_days", benchmark=benchmark)],
        headline_rules={"E": "all", "I": own_rule},
    )
    return kept


def cards(kept: Store) -> list[float | None]:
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


def test_the_columns_are_rounded_once_and_not_for_every_card(monkeypatch):
    """Forty measures of 47,000 areas: a card took 54 ms instead of 14."""
    rounded, real = [], pl.Expr.round_sig_figs

    def counting(self, digits):
        rounded.extend(self.meta.root_names())
        return real(self, digits)

    monkeypatch.setattr(pl.Expr, "round_sig_figs", counting)
    cards(store(None, "all"))
    assert rounded == ["n__wet_days"]


def test_a_difference_in_the_digits_that_count_is_kept():
    step = 10.0 ** (2 - RANKED_DIGITS)  # one of the last digit that counts, for 10 to 99
    assert cards(store(None, "all", [50.0, 50.0 + step, 60.0], ["E"] * 3)) == [0, 50, 100]
