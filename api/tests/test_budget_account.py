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
# Two councils with a rent each, either of them alone, no prices, no rents, and all of it
SCOPES = ["England", "Brighton", "Dublin", "Edinburgh", "Belfast", "Leeds", None]
NO_FIGURE = {"Dublin": {PRICE: "I", RENT: "I"}, "Edinburgh": {RENT: "S"}, "Belfast": {RENT: "N"}}
OF_THE_BUDGET = (
    "budget_set_aside", "budget_not_asked", "budget_any_price", "under_every_council",
)  # fmt: skip


@pytest.fixture(scope="module")
def cities():
    return Store(serve_dir=get_project_root() / "fixtures" / "demo" / "serve")


def numbers(conditions) -> list[tuple[str, str, int]]:
    ends = ("at_most", "at_least")
    return [(x["measure"], end, x[end]) for x in conditions for end in ends if end in x]


def became(r, measure: str, end: str, number: int, budget: bool) -> list[str]:
    """What a result says of a number, once for each time. ``budget``: it is the profile's."""
    note, amount = r.note or "", rf"(?<![\d,])£?{number:,}(?![\d,]*\d)"
    place = r"the tighter one holds: [^.]*, and not ([^.]*)"
    place = r"took the place of the user's budget of ([^.]*)" if budget else place
    too_high = rf"The limit of {amount} was left out of the conditions"
    held = [f for f in r.filters if f.measure == measure and getattr(f, end) == number]
    if budget:  # a tighter limit holds it too
        most = {f.measure: f.at_most for f in r.filters if f.at_most is not None}
        held = [m for m, v in most.items() if m == measure and v <= number]
    left = [n for n in r.not_checked if n.measure == measure]
    if not budget:
        left = [n for n in left if n.reason not in OF_THE_BUDGET] + re.findall(too_high, note)
    replaced = [those for those in re.findall(place, note) if re.search(amount, those)]
    return ["held"] * len(held) + ["left out"] * len(left) + ["replaced"] * len(replaced)


def is_within(r, budget) -> bool:
    """Whether the filters keep each area within one part of a budget to buy or to rent. Two
    filters that will do in place of each other keep it only if both do."""
    most = {b["measure"]: b["at_most"] for b in budget}
    inside = {
        f.measure: f.or_else for f in r.filters
        if f.at_most is not None and f.measure in most and f.at_most <= most[f.measure]
    }  # fmt: skip
    return any(other is None or other in inside for other in inside.values())


@pytest.fixture(scope="module")
def every_call(cities):
    """Each budget meets each kind of condition in each order, in a scope that changes from one to
    the next. Every fifth call has ``any_price``."""
    calls = []
    every = product(BUDGETS, CONDITIONS, ORDERS)
    for i, (budget, conditions, (by, direction)) in enumerate(every):
        call = {"sort_by": by, "direction": direction, "conditions": conditions}
        place = SCOPES[i % len(SCOPES)]
        try:
            r = ranking.rank_areas(
                cities, place, level="msoa", limit=3, any_price=i % 5 == 0, **call,
                budget=[Condition.model_validate(b) for b in budget],
            )  # fmt: skip
        except ValueError:  # no order of this place: one rent for all of it, or none
            continue
        calls.append(
            (r, budget, conditions, (place, budget, conditions, i % 5 == 0, by, direction))
        )
    return calls


def test_each_number_is_held_or_left_out_or_replaced(every_call):
    """One of the three and no two. Of a budget to buy or to rent one part is enough: "cheap areas
    of Leeds" were all within £250,000, and the page said that the rent had been left out."""
    wrong, seen, one_is_enough = [], set(), 0
    for r, budget, conditions, call in every_call:
        own = numbers(budget)
        found = {n: became(r, *n, budget=True) for n in own}
        if is_within(r, budget):
            # A rent that the question itself asks for is answered, whatever becomes of the budget
            asks = {RENT if "rent" in x["measure"] else x["measure"] for x in conditions}
            said = [n for n, was in found.items() if set(was) - {"held"} and n[0] not in asks]
            if said or "user's budget of" in (r.note or ""):
                wrong.append((*call, said, r.note))
            one_is_enough += [] in found.values()
        else:
            wrong += [(*call, n, was) for n, was in found.items() if len(was) != 1]
        given = [n for n in dict.fromkeys(numbers(conditions)) if n not in own]
        found |= {n: became(r, *n, budget=False) for n in given}
        wrong += [(*call, n, found[n]) for n in given if len(found[n]) != 1]
        seen.update(x for was in found.values() for x in was)
    assert not wrong, f"{len(wrong)} of {len(every_call)}, the first: {wrong[0]}"
    assert (
        len(every_call) > 1_000 and seen == {"held", "left out", "replaced"} and one_is_enough > 100
    )


def test_no_reason_is_given_that_is_untrue(every_call):
    """ "Because you asked for expensive places" was said of the dearest areas under £200,000, to
    somebody who can pay £250,000. And the rent was left out in Belfast "because you asked about
    something else", where no rent is measured: that comes before any other reason (#685)."""
    given, blank, seen = 0, 0, set()
    for r, budget, conditions, call in every_call:
        parts = {measure for measure, *_ in numbers(budget)}
        none = NO_FIGURE.get(call[0], {})
        for n in r.not_checked:
            if n.measure in parts:
                assert (n.reason == "not_in_nation") is (n.measure in none), (call, n)
                assert n.nations == ([none[n.measure]] if n.measure in none else []), (call, n)
                blank += n.measure in none
        reasons = {n.reason for n in r.not_checked if n.reason.startswith("budget_")}
        if not reasons:
            continue
        given += 1
        *_, any_price, by, direction = call
        dear = (by in (PRICE, RENT) and direction == "worst") or c("expensive") in conditions
        # "It has places at any price" was said of the rent in a list up to £400,000
        limited = any(f.measure in (PRICE, RENT) for f in r.filters)
        other = "budget_any_price" if any_price and not limited else "budget_not_asked"
        assert not (limited and "budget_any_price" in reasons), (call, r.filters)
        assert reasons == {"budget_set_aside" if dear else other}, call
        seen |= reasons
        assert not is_within(r, budget), call
    assert given > 100 and blank > 200 and len(seen) == 3


def test_where_nothing_is_said_of_the_budget_each_area_is_within_it(every_call):
    """Read from the figures of the areas and not from the filters."""
    silent = 0
    for r, budget, _, call in every_call:
        most = {b["measure"]: b["at_most"] for b in budget}
        if any(n.measure in most for n in r.not_checked) or "user's budget of" in (r.note or ""):
            continue
        for a in r.results:
            costs = {m: f.value for m, f in a.measures.items()} | {PRICE: a.median_price}
            assert any((costs.get(m) or 1e9) <= v for m, v in most.items()), (call, a.name, costs)
        silent += bool(r.results)
    assert silent > 300


@pytest.mark.parametrize(
    ("budget", "conditions", "order", "left", "said"),
    [
        # The question is for more than the budget, or it has nothing to do with one
        (2, [c(RENT, at_most=1_500)], ("overall", "best"), {PRICE: "budget_not_asked"}, "else"),
        (2, [c(RENT, at_most=1_500)], (PRICE, "worst"), {PRICE: "budget_set_aside"}, "expensive"),
        (2, [], (STUDENTS, "best"), dict.fromkeys((PRICE, RENT), "budget_not_asked"), "else"),
        (2, [], ("theme:community", "best"), dict.fromkeys((PRICE, RENT), "budget_not_asked"),
         "else"),
        (0, [c(PRICE, at_least=200_000)], ("overall", "best"), {},
         "The limit of at least £200,000 took the place of the user's budget of £250,000 in this"),
        # One part is enough, whoever gave the limit
        (2, [c("cheap")], ("overall", "best"), {}, None),
        (2, [c("cheap rent")], ("overall", "best"), {}, None),
        (2, [c(PRICE, at_most=200_000)], (PRICE, "worst"), {}, None),
        (3, [c(PRICE, at_most=200_000), c(RENT, at_most=1_500)], ("overall", "best"), {}, None),
        (2, [c(PRICE, at_least=300_000), c(RENT, at_most=1_200)], ("overall", "best"), {},
         "The limit of at least £300,000 took the place of the user's budget of £250,000 in this"),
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


@pytest.mark.parametrize(
    ("place", "conditions", "order", "left"),
    [
        ("Belfast", [c(PRICE, at_most=400_000)], ("overall", "best"), {RENT: "not_in_nation"}),
        ("Belfast", [], (PRICE, "worst"), {PRICE: "budget_set_aside", RENT: "not_in_nation"}),
        ("Dublin", [], (STUDENTS, "best"), dict.fromkeys((PRICE, RENT), "not_in_nation")),
    ],
)
def test_that_there_is_no_figure_is_the_first_reason(cities, place, conditions, order, left):
    """And the question is not told that a part of it was not checked, for it has no such part."""
    by, direction = order
    r = ranking.rank_areas(
        cities, place, level="msoa", sort_by=by, direction=direction, conditions=conditions,
        budget=[Condition.model_validate(b) for b in BUDGETS[2]],
    )  # fmt: skip
    assert {n.measure: n.reason for n in r.not_checked} == left and r.results
    where = {"Belfast": "Northern Ireland", "Dublin": "Ireland"}[place]
    assert f"Private rent (council average) is not measured in {where}" in r.note
    assert "something else" not in r.note and "not all that was asked" not in r.note
    assert not any(n.instead for n in r.not_checked)  # nobody asked for what would stand in
