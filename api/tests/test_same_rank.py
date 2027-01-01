"""The card ranks a measure as the map does, in whole hundredths: areas with the same value share
their place (#608, #668)."""

from pathlib import Path
from types import SimpleNamespace

import polars as pl
import pytest

from lix_api.services.scoring import Standing, better_than
from lix_api.store import Store
from lix_core.paths import get_project_root
from lix_core.scoring import percentile_rank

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
    return [colour(better_than(kept, r).get("wet_days")) for r in kept.ranked.iter_rows(named=True)]


def colour(standing: Standing | None) -> float | None:
    """The percentile that the map colours by: the middle of the area's equals."""
    return standing and standing.percentile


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


def test_a_difference_in_the_hundredths_is_kept_and_a_smaller_one_is_none():
    """Petersfield's small area E01017988 has 99.9998 for nitrogen dioxide, where two areas in
    three have 100: 68 on the map, and 35 by its card (#668)."""
    assert cards(store(None, "all", [50.0, 50.01, 60.0], ["E"] * 3)) == [0, 50, 100]
    assert cards(store(None, "all", [99.9998, 100.0, 60.0], ["E"] * 3)) == [75, 75, 0]


def test_each_measure_is_ranked_by_what_the_page_s_file_has():
    """The map's own ranks are of `scores.parquet`, as the build wrote it."""
    serve = get_project_root() / "fixtures" / "demo" / "serve"
    kept, file = Store(serve_dir=serve), pl.read_parquet(serve / "scores.parquet")
    assert kept.features["lsoa21cd"].equals(file["lsoa21cd"])
    for spec in kept.scored:
        known = pl.when(pl.col(spec.id) < 65_535).then(pl.col(spec.id))
        ranks = kept.ranked.select(percentile_rank(pl.col(f"n__{spec.id}"))).to_series()
        assert ranks.to_list() == file.select(percentile_rank(known)).to_series().to_list(), spec.id


def test_so_are_the_neighbourhoods():
    """Petersfield has 99.9998 for nitrogen dioxide, where two neighbourhoods in three have 100:
    66 on the map, and 33 by its card (#668)."""
    small = {
        "M1": [99.9998, 100.0], "M2": [100.0, 100.0], "M3": [99.99, 100.0],
        "M4": [99.98, 100.0], "M5": [None, 40.0], "M6": [None, None],
    }  # fmt: skip
    kept = Store(serve_dir=Path("no pack"))
    rows = [(code, v) for code, values in small.items() for v in values]
    vars(kept).update(
        features=pl.DataFrame(
            {
                "msoa21cd": [code for code, _ in rows], "msoa_name": "", "nation": "E",
                "population": 1_500, "ruc_class": "urban", "urban": True,
                **dict.fromkeys(("pwc_lat", "pwc_lon"), 0.0),
                **dict.fromkeys(("bbox_w", "bbox_s", "bbox_e", "bbox_n"), 0.0),
                "n__no2": [v for _, v in rows],
            }
        ),
        scored=[SimpleNamespace(id="no2", benchmark=None)], headline_rules={"E": "all"},
    )  # fmt: skip
    among = kept.neighbourhoods_ranked
    # 99.995 is 100.00, as the page rounds it, and 99.99 is less
    assert among["n__no2"].round(6).to_list() == [100, 100, 100, 99.99, 40, None]
    said = [better_than(kept, r, among=among).get("no2") for r in among.iter_rows(named=True)]
    assert [colour(s) for s in said] == [75, 75, 75, 25, 0, None]
