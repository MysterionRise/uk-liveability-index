"""Values that are the same but for a sum's last digits share their rank (#597)."""

import numpy as np
import polars as pl
import pytest

from lix_core.scoring import normalise, percentile_of


def ranks(values: list[float | None], **kwargs) -> list[float | None]:
    return pl.DataFrame({"v": values}).select(normalise(pl.col("v"), **kwargs))["v"].to_list()


@pytest.mark.parametrize("log1p", [False, True])
@pytest.mark.parametrize("direction", ["lower_better", "higher_better"])
def test_values_that_differ_at_the_tenth_decimal_are_tied(direction, log1p):
    """A crime rate is a sum, and a sum's last digits depend on the order of its rows."""
    noisy = [3.0, 7.2727272727, 7.2727272728, 7.2727272727, 12.5, None]
    equal = [3.0, 7.2727272727, 7.2727272727, 7.2727272727, 12.5, None]
    out = ranks(noisy, direction=direction, log1p=log1p)
    assert out == ranks(equal, direction=direction, log1p=log1p)
    assert out[1] == out[2] == out[3] == 50


def test_large_and_small_values_are_tied_by_their_digits():
    """A house price in the hundred thousands carries its noise in another decimal."""
    assert ranks([312_500.0, 312_500.00000003, 400_000.0], direction="higher_better")[:2] == [
        25,
        25,
    ]
    # A real difference stays one, however small the number
    assert ranks([0.00001234, 0.00001235], direction="higher_better") == [0, 100]
    assert ranks([0.0, 1e-7, 2e-7], direction="higher_better") == [0, 50, 100]


@pytest.mark.parametrize("log1p", [False, True])
def test_values_that_differ_at_the_eighth_digit_stay_apart(log1p):
    """Rounded to fewer digits than it needs, a ranking ties areas that do differ."""
    assert ranks([12.345678, 12.345679, 20.0], direction="higher_better", log1p=log1p) == [
        0,
        50,
        100,
    ]
    assert percentile_of(pl.Series([12.345678, 12.345679, 20.0])).to_list() == [0, 50, 100]


def test_equal_scores_are_tied_too():
    """The theme and overall percentiles rank sums as well."""
    assert percentile_of(pl.Series([0.1 + 0.2, 0.3, 50.0])).to_list() == [25, 25, 100]
    grouped = percentile_of(pl.Series([0.1 + 0.2, 0.3, 50.0]), pl.Series(["E", "E", "W"]))
    assert grouped.to_list() == [50, 50, 50]


def test_two_orders_of_the_same_sum_give_the_same_percentiles():
    rng = np.random.default_rng(5)
    parts = rng.integers(1, 40, (300, 60)) / 36 * 12 / 1000
    parts[150:] = parts[:150]  # each area has a twin with the same crimes
    one = parts.sum(axis=1)
    other = np.array([sum(row[rng.permutation(60)]) for row in parts])
    assert (one != other).any()
    first, second = (percentile_of(pl.Series(v)).to_list() for v in (one, other))
    assert first == second
    assert first[:150] == first[150:]
