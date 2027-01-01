"""Every number that a ranking is given is held, left out or replaced, and says which (#678).

A budget went without a word three times, each time in another corner: the dearest first, a question
about the rent alone, the overall score. So this is the rule and no example of it, read from the
result as a visitor or a program gets it, for every budget with every kind of condition in every
order."""

import re
from itertools import product

import pytest

from lix_api.models import Condition
from lix_api.services import ranking
from lix_api.store import Store
from lix_core.paths import get_project_root

PRICE, RENT = "indicator:house_price", "indicator:private_rent"
FLOOD, CRIME = "indicator:flood_risk", "indicator:crime_violence"
STUDENTS = "indicator:students_share"


def c(measure: str, **limits) -> dict:
    return {"measure": measure, **limits}


# Who would buy or rent has both, and they are always one or the other
BUDGETS = [
    [c(PRICE, at_most=250_000)],
    [c(RENT, at_most=1_200)],
    [c(PRICE, at_most=250_000), c(RENT, at_most=1_200)],
    [c(PRICE, at_most=900_000), c(RENT, at_most=3_000)],
]
CONDITIONS = [
    [], [c(PRICE)], [c(RENT)], [c(PRICE), c(RENT)],
    [c("cheap")], [c("expensive")], [c("cheap rent")], [c("expensive"), c(RENT)],
    [c(PRICE, at_most=300_000)], [c(PRICE, at_most=200_000)], [c(PRICE, at_least=200_000)],
    [c(RENT, at_most=1_500)], [c(RENT, at_least=1_000)],
    [c(PRICE, at_most=300_000), c(RENT, at_most=1_500)],
    [c(PRICE, at_least=300_000), c(RENT, at_least=1_000)],
    [c(PRICE, at_least=300_000), c(RENT)], [c(PRICE), c(RENT, at_most=1_500)],
    [c("expensive"), c(PRICE, at_most=600_000)], [c("cheap"), c(PRICE, at_least=150_000)],
    [c(PRICE, at_most=250_000)], [c(RENT, at_most=1_200)],  # the budget's own
    [c(PRICE, at_most=10_000_000)] * 2,  # more than any area costs
    [c(PRICE, at_most=300_000), c(PRICE, at_most=200_000)],
    [c(PRICE, at_least=250_000), c(PRICE, at_least=300_000)],
    [c(FLOOD)], [c(FLOOD, at_most=8), c(CRIME, at_most=30)],
    [c(FLOOD, at_most=8), c(RENT, at_most=1_500)], [c(STUDENTS, at_most=20)],
]  # fmt: skip
ORDERS = list(product(
    ("overall", PRICE, RENT, "theme:safety", "indicator:no2", STUDENTS), ("best", "worst")
))  # fmt: skip
# Two councils with a rent each, one of them alone, no prices, no rents, and all of it
SCOPES = ["England", "Brighton", "Dublin", "Edinburgh", None]
OF_THE_BUDGET = ("budget_set_aside", "budget_not_asked", "under_every_council")


@pytest.fixture(scope="module")
def cities():
    return Store(serve_dir=get_project_root() / "fixtures" / "demo" / "serve")


def numbers(conditions) -> list[tuple[str, str, int]]:
    ends = ("at_most", "at_least")
    return [(x["measure"], end, x[end]) for x in conditions for end in ends if end in x]


def became(r, measure: str, end: str, number: int, budget: bool) -> list[str]:
    """What a result says of a number, once for each time. ``budget``: it is the profile's."""
    note, amount = r.note or "", rf"(?<![\d,])£?{number:,}(?![\d,]*\d)"
    place = r"(?:took the place of|holds? here, within) the user's budget of ([^.]*)"
    place = place if budget else r"the tighter one holds: [^.]*, and not ([^.]*)"
    too_high = rf"The limit of {amount} was left out of the conditions"
    held = [f for f in r.filters if f.measure == measure and getattr(f, end) == number]
    left = [n for n in r.not_checked if n.measure == measure]
    if not budget:
        left = [n for n in left if n.reason not in OF_THE_BUDGET] + re.findall(too_high, note)
    replaced = [those for those in re.findall(place, note) if re.search(amount, those)]
    return ["held"] * len(held) + ["left out"] * len(left) + ["replaced"] * len(replaced)


def test_each_number_is_held_or_left_out_or_replaced(cities):
    """One of the three and no two. Each budget meets each kind of condition in each order, in a
    scope that changes from one to the next. The one list without a word of it is the answer to
    "where do most students live?", which is no choice of a place."""
    tried, wrong, seen = 0, [], set()
    every = product(BUDGETS, CONDITIONS, ORDERS)
    for i, (budget, conditions, (by, direction)) in enumerate(every):
        place = SCOPES[i % len(SCOPES)]
        call = {"sort_by": by, "direction": direction, "conditions": conditions}
        try:
            r = ranking.rank_areas(
                cities, place, level="msoa", limit=3, **call,
                budget=[Condition.model_validate(b) for b in budget],
            )  # fmt: skip
        except ValueError:  # no order of this place: one rent for all of it, or none
            continue
        tried += 1
        own = numbers(budget)
        once = not (by == STUDENTS and not conditions)
        for which in dict.fromkeys([*own, *numbers(conditions)]):
            found = became(r, *which, budget=which in own)
            seen.update(found)
            if len(found) != once:
                wrong.append((place, budget, conditions, by, direction, which, found))
    assert not wrong, f"{len(wrong)} of {tried}, the first: {wrong[0]}"
    assert tried > 1_000 and seen == {"held", "left out", "replaced"}


@pytest.mark.parametrize(
    ("budget", "conditions", "order", "left", "said"),
    [
        # The question is about the rent alone, and £250,000 went without a word
        (2, [c("cheap rent")], ("overall", "best"), {PRICE: "budget_not_asked"}, "something else"),
        (2, [c(RENT, at_most=1_500)], (PRICE, "worst"), {PRICE: "budget_set_aside"}, "expensive"),
        (2, [], (STUDENTS, "best"), {}, None),
        (0, [c(PRICE, at_least=200_000)], ("overall", "best"), {},
         "The limit of at least £200,000 took the place of the user's budget of £250,000 in this"),
        (3, [c(PRICE, at_most=200_000), c(RENT, at_most=1_500)], ("overall", "best"), {},
         "The limits of £200,000 and £1,500 a month hold here, within the user's budget of "),
        (0, [], ("overall", "best"), {}, None),
    ],
)  # fmt: skip
def test_and_says_it_in_these_words(cities, budget, conditions, order, left, said):
    by, direction = order
    r = ranking.rank_areas(
        cities, "England", level="msoa", sort_by=by, direction=direction, conditions=conditions,
        budget=[Condition.model_validate(b) for b in BUDGETS[budget]],
    )  # fmt: skip
    assert {n.measure: n.reason for n in r.not_checked} == left
    note = r.note or ""
    assert said in note if said else "the user's budget of" not in note
    assert "that could be checked" not in note  # the conditions were
