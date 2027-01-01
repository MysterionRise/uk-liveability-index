"""A budget in "tell us who you are" is a limit of every ranking, the same one each time (#572).
"About £320,000 to buy" was used in two rankings of four, for it was up to the model to think of
it, and nothing on the page said so."""

import asyncio
import json
import random
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from pydantic_ai.messages import ToolReturnPart
from pydantic_ai.models.test import TestModel
from pydantic_ai.ui import StateDeps

from lix_api.agent import agent as assistant
from lix_api.agent.brief import as_read
from lix_api.agent.models import scripted_model
from lix_api.agent.state import LiveabilityState, ProfileRef
from lix_api.services import profiles, ranking
from lix_api.services.budget import budget_in
from lix_api.services.conditions import spread_of
from lix_api.store import Store, set_store
from lix_core.paths import get_project_root

sys.path.insert(0, str(get_project_root() / "api"))  # for evals

PRICE, RENT = "indicator:house_price", "indicator:private_rent"
FAMILY = "We are a family of four, about £320,000 to buy, near good schools"


@pytest.fixture(scope="module")
def cities():
    """The committed six-city pack: every nation, with its real prices."""
    return Store(serve_dir=get_project_root() / "fixtures" / "demo" / "serve")


@pytest.fixture
def on_the_page(cities):
    """The assistant's own tools, with the state of a page that has this profile on it."""
    set_store(cities)

    def page(description=FAMILY, **profile):
        given = {"name": "Family", "description": description, "rationale": "Schools count more."}
        state = LiveabilityState.model_validate({"profile": given | profile})
        return SimpleNamespace(deps=StateDeps(state))

    yield page
    set_store(None)


def limits(result) -> dict:
    return {f.measure: (f.at_most, f.from_profile, f.by_default) for f in result.filters}


def ranked(ctx, **asked):
    return assistant.rank_areas(ctx, **{"within": "Leeds", **asked}).return_value


def said_of(ctx) -> str:
    return assistant._state_lines(ctx.deps.state)


class TestWhatIsABudget:
    @pytest.mark.parametrize(
        ("words", "amount"),
        [
            (FAMILY, 320_000),
            ("We have two young kids and a budget of £350k.", 350_000),
            ("Two kids, £320,000, near Leeds", 320_000),
            ("budget 250k", 250_000),
            ("I don't want to pay more than 200k for a house.", 200_000),
            ("a budget of 300 thousand pounds", 300_000),
            ("£1.2m to spend on a house", 1_200_000),
            ("between £250,000 and £300,000 for a house", 300_000),
            ("£280-320k", 320_000),
            # What they would rather not pay is no limit of theirs
            ("budget £300k, could stretch to £330k", 300_000),
            ("Budget £300k (could be £320k at a push)", 300_000),
            ("Ideally £230k, absolute max £260k", 260_000),
            # A correction holds, whichever way it goes
            ("Budget £250k... no, make it £300k", 300_000),
            ("Budget £300,000. No wait, £280,000.", 280_000),
            ("budget was 400k but rates went up so now 340k", 340_000),
            ("Our house budget has gone from £300k to £350k", 350_000),
            ("nothing over £300,000", 300_000),
            ("Our budget was £350,000, it is now £300,000", 300_000),
            ("Budget £350,000. Actually our budget is £300,000", 300_000),
            ("I'm looking for something at £260,000 or less", 260_000),
            ("£230K MAX!!!", 230_000),
            ("got 90k to buy somewhere cheap up north", 90_000),
            ("First time buyer, max £140k, near a station", 140_000),
            ("- budget: £300,000\n- job: teacher (£42,000)\n- kids: 2", 300_000),
            # Beside amounts that are none
            ("We pay £1,250 a month now and would like to buy for about £270k", 270_000),
            ("selling for £600k and buying for £350k", 350_000),
            ("£60k salary, £300k budget", 300_000),
            ("We earn £60k and can spend £300k on a house", 300_000),
            ("a deposit of £50,000 and a budget of £300,000", 300_000),
            ("I walk 10,000 steps a day, budget £200k", 200_000),
            ("€400k or £340k budget", 340_000),
            ("£360k max, £40k deposit, salary £70k", 360_000),
            ("House budget £340,000, car budget £12,000", 340_000),
            ("Budget £300,000 including £20,000 for a new kitchen", 300_000),
            ("Budget: £300,000. My parents live in a £500,000 house.", 300_000),
            ("a flat in bristol for under £250,000, good schools", 250_000),
            # In the page's other languages
            ("Cyllideb o £250,000, dau o blant", 250_000),
            ("prynu tŷ hyd at £200,000", 200_000),
            ("buidseat £250,000 airson taigh", 250_000),
            ("buiséad £300,000 le haghaidh tí", 300_000),
        ],
    )
    def test_a_price_to_buy(self, words, amount):
        assert [(c.measure, c.at_most, c.at_least) for c in budget_in(words)] == [
            (PRICE, amount, None)
        ]

    @pytest.mark.parametrize(
        ("words", "amount"),
        [
            ("looking to rent up to £900 a month, on £45k a year", 900),
            ("max rent £850 a month, bills £150 a month", 850),
            ("£1,200 pcm", 1_200),
            ("Student nurse, £600pcm max, no car", 600),
            ("rhent hyd at £800 y mis", 800),
            ("màl suas gu £700 sa mhìos", 700),
            ("cíos suas le £900 sa mhí", 900),
            ("Single mum renting. Max £800 a month. Need a primary school.", 800),
            ("We'll be renting, max £1,150 per month including bills", 1_150),
            ("I can afford £700 a month", 700),
        ],
    )
    def test_a_rent(self, words, amount):
        assert [(c.measure, c.at_most) for c in budget_in(words)] == [(RENT, amount)]

    @pytest.mark.parametrize(
        "words",
        [
            "I earn £45,000 a year", "cyflog o £40,000 y flwyddyn", "tuarastal £35,000",
            "We have £50,000 saved for a deposit", "we can get a mortgage of £280,000",
            "our flat is worth £400,000", "we sold our house for £400,000",
            "We pay £900 a month for childcare", "Rent £250 a week",
            "a house worth at least £500,000", "we can't afford £300,000",
            "we bought our house for £210,000", "our house cost £180,000 in 2009",
            "somewhere cheaper than London where flats are £700,000",
            "I owe £120,000 on my house", "I manage a £2m budget at work",
            "we need £250,000 of life insurance", "our rent is £1,100 a month",
            "my budget for food is £400 a month", "we spend £300 a month on trains",
            "I rent out a flat for £900 a month", "we rent, within 5k of the station",
            "budget of €400,000", "400,000 euros for a house", "$500,000 budget",
            "a town of 50,000 people with cheap houses", "born 1959, LS6 3HN, 07700900123",
            "young professional, one child starting primary school, I need sunshine",
            "£99,999,999 house", "£1", "£", "",
        ],
    )  # fmt: skip
    def test_what_is_none(self, words):
        """A wrong limit hides the places that would do."""
        assert budget_in(words) == []

    @pytest.mark.parametrize(
        "words",
        [
            # Counted or measured
            "a small town (under 50,000)", "no more than 30k from the sea", "towns under 60,000",
            "a town of up to 60,000, want to buy there", "max 40k from Glasgow, buying a home",
            "I run ultras, up to 100k, so need trails", "a house within 60k of the lakes",
            "a car with under 60,000 on the clock", "limit: 150,000 residents",
            # What else they pay for
            "heating costs less than £150 a month", "nursery up to £1,500 a month",
            "£50,000 budget for an extension", "wedding budget £30,000", "a boat for £160,000",
            "need to buy a car too, £35,000", "I'd love to open a cafe, budget £90,000",
            "rent a studio for my pottery, up to £400 a month", "budget £250 a month for heating",
            "we want to do up a wreck, spending £120,000 on the works", "school fees up to £45,000",
            # What they have, earn or own, and what others do
            "Doctor, £110,000, two kids", "insurance job, £250k, London", "I'm on £160,000",
            "I have £150k and my partner has £120k", "we inherited £200,000 from my gran",
            "our current home is £450,000", "we have a £450,000 house in Reading",
            "a flat near us is up for £300,000", "my friends have a budget of £500,000",
            "My department's budget is £2m", "I run a charity with a £500,000 budget",
            "prices around here are up to £800,000", "a flat in Bath costs up to £600,000",
            "rent now £1,200 a month, sick of it", "my rent just went up to £1,200 a month",
            "Flats near me go for £400,000", "the house next door went for £510,000",
            "prices start at £400,000 in our town", "we were outbid at £315,000",
            "we've seen one of £300,000 near you", "We spend max £220 a month on trains",
            # Of something else, in the words of a budget
            "I want to buy a cafe for £180,000 by the sea", "want to buy land for £120,000",
            "£60,000 to spend on a loft conversion", "I coach a team on a budget of £150,000",
            "we can afford a mortgage of £1,100 a month", "My parents can spend £500,000",
            "the council's housing budget is £2,500,000", "£200 a month to spend on swimming",
            "near a £3m sports centre", "rent a desk for £200 a month",
            # Not wanted, or no most
            "We had £350,000 to spend but lost it", "I won't pay £400,000",
            "we can't spend £400,000", "£400k+ houses only", "Budget from £400,000",
            "House with £100,000 less than London prices", "₹300,000 budget", "CHF 900,000 to buy",
        ],
    )  # fmt: skip
    def test_what_only_looks_like_one(self, words):
        """72 of 451 descriptions got a limit that nobody had set: Leeds had no area for "a small
        town (under 50,000)", which was a price of £50,000."""
        assert budget_in(words) == []

    @pytest.mark.parametrize(
        ("words", "price", "rent"),
        [
            ("£320,000 to buy or £1,000 a month to rent", 320_000, 1_000),
            ("£1200pcm max rent, or we'd buy something small for £260,000", 260_000, 1_200),
            ("Renting for up to £900 a month or buying up to £190,000", 190_000, 900),
            # What they pay now is none
            ("we rent for £900 a month and want to buy up to £320,000", 320_000, None),
            ("We pay £1,100 a month rent at the moment, budget £275,000", 275_000, None),
        ],
    )
    def test_who_can_buy_or_rent_has_both(self, words, price, rent):
        got = {c.measure: c.at_most for c in budget_in(words)}
        assert got == {PRICE: price} | ({RENT: rent} if rent else {})

    @pytest.mark.parametrize(
        ("words", "rent"),
        [
            ("£550 a month all in", 550), ("Student, £550 a month, all bills included", 550),
            ("£700 a month including bills", 700), ("£650pcm inc. bills, near a park", 650),
            ("Rent plus council tax up to £1,000 a month", 1_000),
            ("rent and bills, max £850 a month", 850),
            ("Rent incl. council tax and water under £900 a month", 900),
            # Of something else, and what they pay now
            ("gym and swimming £150 a month all in", None),
            ("Childcare is £550 a month all in", None),
            ("our rent and bills are £1,200 a month", None),
            ("council tax up to £200 a month", None), ("£550 all in", None),
        ],
    )  # fmt: skip
    def test_a_rent_with_the_bills_in_it_is_one(self, words, rent):
        """ "£550 a month all in" set no limit (#621)."""
        got = {c.measure: c.at_most for c in budget_in(words)}
        assert got == ({RENT: rent} if rent else {})

    @pytest.mark.parametrize(
        ("words", "measure", "amount"),
        [
            # Whoever the person is, and whatever else the sentence names
            ("I am a nurse with a budget of £200,000", PRICE, 200_000),
            ("Single mum with a budget of £200,000", PRICE, 200_000),
            ("Young family with £300,000 to spend", PRICE, 300_000),
            ("Bus driver, can afford £650 a month, no car of my own", RENT, 650),
            ("Lorry driver, need parking for the van, budget of £185,000", PRICE, 185_000),
            ("Chef and dental nurse, max price £240k, near a hospital please", PRICE, 240_000),
            ("PhD student with a budget of £550 a month, cheap food nearby", RENT, 550),
            ("We foster children and need space, top budget £330,000", PRICE, 330_000),
            ("Pensioner couple, no stairs, £160,000 budget, near a chemist", PRICE, 160_000),
            ("We run a small farm shop and our house budget is £390,000", PRICE, 390_000),
            ("Cook in a care home, can pay £620 a month", RENT, 620),
            ("Childminder, can go to £330,000, needs a garden", PRICE, 330_000),
            ("My husband's a surgeon and I'm a barrister, budget £900,000", PRICE, 900_000),
            ("I teach piano from home so I need a house, up to £345,000", PRICE, 345_000),
            ("Accountant at a charity with a budget of £275,000", PRICE, 275_000),
            ("Want to rent, max £900 a month, near a train station", RENT, 900),
            ("max £900 a month, near a gym and a bus stop", RENT, 900),
            ("Three friends sharing, max rent £1,500 a month between us", RENT, 1_500),
            ("Cleaner, one child, £575 a month is the most I can pay", RENT, 575),
            # "Got ... of" is what others paid, and "work" can be a job with a salary
            ("We've got a budget of £300,000", PRICE, 300_000),
            ("We have got a maximum of £950 a month for rent", RENT, 950),
            ("Max £300,000, I work from home", PRICE, 300_000),
            ("Up to £300,000, we both work in Leeds", PRICE, 300_000),
            ("spend max £220k", PRICE, 220_000), ("Spend at most £900 a month", RENT, 900),
            # With no £ beside a word of a price
            ("max price 300k", PRICE, 300_000), ("houses up to 300k", PRICE, 300_000),
            ("first time buyers, 300k", PRICE, 300_000), ("max rent 850", RENT, 850),
            # A correction, and what others pay
            ("Budget £400k, scrap that, £375k", PRICE, 375_000),
            ("Our budget was £400k, £375k now", PRICE, 375_000),
            ("houses near us go for £600k, our budget is half that, £300k", PRICE, 300_000),
            ("Our rent went up to £1,300 and we can afford £1,000 a month", RENT, 1_000),
            # A cost that merely stands in the same sentence
            ("£320,000 budget, and the car costs £200 a month", PRICE, 320_000),
            ("Budget £280,000 for a flat and a garage", PRICE, 280_000),
            ("Gym £40, food £300, rent up to £700 a month", RENT, 700),
            ("Nyrs gyda chyllideb o £200,000, ger ysgol", PRICE, 200_000),
            ("Tidsear le buidseat de £210,000, faisg air sgoil", PRICE, 210_000),
            ("Múinteoir, buiséad £240,000, in aice na farraige", PRICE, 240_000),
        ],
    )  # fmt: skip
    def test_a_word_of_a_budget_settles_it(self, words, measure, amount):
        """A nurse, a single mum and who wants a station near had none: words that were on no list
        took their budget away."""
        assert [(c.measure, c.at_most) for c in budget_in(words)] == [(measure, amount)]

    @pytest.mark.parametrize("before", ["", "Deposit", "£300,000 "])
    @pytest.mark.parametrize(
        "words",
        ["£1-£1 ", "1-£1 ", "£300k ", "by ", "'s", "'s and ", "a 's ", "- ", ": ", "like ti ",
         "house for ", "walk to £1-£1 ", "our a budget £1-£1 ", "the most up to £1 ",
         "has a £900 s "],
    )  # fmt: skip
    def test_a_long_text_is_read_in_the_same_short_time(self, words, before):
        """Up to the longest description that the page takes, whatever it says."""
        for length in (*range(10, 200, 10), 300, 400, 500):
            text = f"{before}{words * length}"[: length - 11] + " x £300,000"
            took = []
            for _ in range(3):  # the best of three, on a busy machine
                started = time.process_time()
                budget_in(text)
                took.append(time.process_time() - started)
                if took[-1] < 0.1:
                    break
            assert min(took) < 0.1, length

    def test_no_text_is_too_much(self):
        bits = ["£", "1,000", " ", "k", "budget", "rent", "a month", ",", "-", "to", "9" * 30,
                "\u0301", "İ", "ß", ".", " more than ", "\n", "(", "€", "\ud800"]  # fmt: skip
        pick = random.Random(572)
        texts = ["".join(pick.choices(bits, k=pick.randint(1, 400))) for _ in range(300)]
        texts += [w * (100_000 // len(w)) for w in ("1 ", "£1,000 to ", " ", "9", "more than ")]
        started = time.process_time()
        assert all(len(budget_in(t)) <= 2 for t in texts)
        assert time.process_time() - started < 20


class TestTheStateFromThePage:
    @pytest.mark.parametrize(
        ("sent", "kept"),
        [
            ([{"measure": PRICE, "at_most": 300_000}], [300_000]),
            ([{"measure": PRICE, "at_most": 300_000, "at_least": 5, "x": 1}], [300_000]),
            ([{"measure": PRICE, "at_most": 1}, {"measure": RENT, "at_most": 900}], [900]),
            ([{"measure": PRICE, "at_most": 300_000}, {"measure": PRICE, "at_most": 1e5}],
             [300_000]),
            ([{"measure": PRICE, "at_most": 300_000}, {"measure": RENT, "at_most": 900},
              {"measure": "indicator:gp_distance", "at_most": 900}], [300_000, 900]),
            ([], []),  # taken off
        ],
    )  # fmt: skip
    def test_known_measures_and_figures_are_kept(self, on_the_page, sent, kept):
        profile = on_the_page(conditions=sent).deps.state.profile
        assert [c.at_most for c in profile.conditions] == kept
        assert all(c.at_least is None for c in profile.conditions)

    @pytest.mark.parametrize(
        "sent",
        [
            None, "x", 7, {"measure": PRICE, "at_most": 1}, [None], [[]], ["house_price"],
            [{"measure": PRICE}], [{"at_most": 300_000}],
            *([{"measure": m, "at_most": 300_000}] for m in ("house_price", ["x"], "theme:safety")),
            *([{"measure": PRICE, "at_most": v}]
              for v in ("300000", True, None, 0, -5, 29_999, 1e8, 10**400)),
            *([{"measure": PRICE, "at_most": float(v)}] for v in ("nan", "inf")),
            [{"measure": PRICE, "at_most": 5}] * 100_000,
        ],
    )  # fmt: skip
    def test_anything_else_is_dropped_and_the_words_are_read(self, on_the_page, sent):
        """A profile that was saved before budgets were kept has none of its own either."""
        ctx = on_the_page(conditions=sent)
        assert [c.at_most for c in ctx.deps.state.profile.conditions] == [320_000]
        assert limits(ranked(ctx)) == {PRICE: (320_000, True, False)}
        assert on_the_page("Two kids", conditions=sent).deps.state.profile.conditions is None

    def test_a_measure_that_the_pack_lacks_is_none(self, cities, on_the_page, monkeypatch):
        without = {k: v for k, v in cities.indicators.items() if k != "house_price"}
        monkeypatch.setitem(cities.__dict__, "indicators", without)
        sent = [{"measure": PRICE, "at_most": 3e5}, {"measure": RENT, "at_most": 900}]
        assert [c.measure for c in on_the_page(conditions=sent).deps.state.profile.conditions] == [
            RENT
        ]

    def test_a_shared_profile_carries_none(self, on_the_page):
        """A shared link does not carry a budget."""
        sent = [{"measure": PRICE, "at_most": 300_000}]
        ctx = on_the_page("", rationale="", conditions=sent)
        assert ranked(ctx).filters == []
        assert "budget" not in said_of(ctx) and "300,000" not in said_of(ctx)


class TestARanking:
    def test_the_same_words_limit_it_every_time(self, on_the_page):
        for _ in range(5):
            r = ranked(on_the_page())
            assert limits(r) == {PRICE: (320_000, True, False)}
            assert r.results and all(a.measures[PRICE].value <= 320_000 for a in r.results)

    def test_it_is_named_where_the_list_is_empty_for_it_alone(self, on_the_page):
        """Fewer areas are quiet than affordable, and yet it is the budget that leaves none."""
        r = ranked(on_the_page("about £200,000 to buy"), conditions=[{"measure": "crime_violence"}])
        met = {f.measure: f.met for f in r.filters}
        assert not r.results and 0 < met["indicator:crime_violence"] < met[PRICE]
        assert r.hardest == PRICE
        assert f"{met['indicator:crime_violence']} meet all the rest" in r.note

    def test_it_is_said_to_be_theirs(self, cities, on_the_page):
        ctx = on_the_page()
        r = ranked(ctx, conditions=[{"measure": "station_distance"}])
        assert [f.measure for f in r.filters] == [PRICE, "indicator:station_distance"]
        read = as_read("rank_areas", r, cities)["measures"]
        assert "at most £320,000, the user's budget; " in read["house_price"]
        assert ", your own choice; " in read["station_distance"]
        assert "their budget: Typical house price at most £320,000. " in said_of(ctx)

    @pytest.mark.parametrize("measure", ["house_price", PRICE])
    @pytest.mark.parametrize("limit", [{"at_most": 400_000}, {"at_least": 200_000}])
    def test_a_figure_in_the_question_wins(self, on_the_page, measure, limit):
        r = ranked(on_the_page(), conditions=[{"measure": measure} | limit])
        [f] = r.filters
        assert (f.at_most, f.at_least) == (limit.get("at_most"), limit.get("at_least"))
        assert not f.from_profile and not f.by_default

    def test_cheap_without_a_figure_is_what_they_can_pay(self, on_the_page):
        r = ranked(on_the_page(), conditions=[{"measure": "house_price"}])
        assert limits(r) == {PRICE: (320_000, True, False)}

    @pytest.mark.parametrize(
        ("how", "reason", "said"),
        [
            ({}, "budget_any_price", "for it has places at any price: say so"),
            ({"sort_by": "no2"}, "budget_any_price", "for it has places at any price: say so"),
            ({"sort_by": PRICE, "direction": "worst"}, "budget_set_aside", "expensive places"),
        ],
    )
    def test_a_question_may_leave_it_out_and_the_list_says_so(
        self, cities, on_the_page, how, reason, said
    ):
        """The assistant sent any_price for "the highest house prices" without being asked to, and
        neither the card nor the answer spoke of the £320,000 (#689)."""
        r = ranked(on_the_page(), any_price=True, **how)
        plain = ranked(on_the_page("Two kids"), **how)
        assert r.filters == [] and [a.code for a in r.results] == [a.code for a in plain.results]
        assert [(n.measure, n.asked, n.reason) for n in r.not_checked] == [
            (PRICE, "at most £320,000", reason)
        ]
        assert "The user's own budget (Typical house price at most £320,000) was left" in r.note
        assert said in r.note and not plain.not_checked
        # A limit within it holds it, and nobody without a budget is told of one
        cheaper = [{"measure": PRICE, "at_most": 300_000}]
        assert not ranked(on_the_page(), any_price=True, conditions=cheaper, **how).not_checked
        assert not ranked(on_the_page("Two kids"), any_price=True, **how).not_checked

    def test_taken_off_the_page_it_holds_no_list(self, on_the_page):
        """The words stay in the description, and the model went by them half of the time."""
        ctx = on_the_page(conditions=[])
        assert ranked(ctx).filters == []
        assert "took this limit off the page: Typical house price at most £320,000" in said_of(ctx)
        assert "their budget" not in said_of(ctx)
        assert "limit" not in said_of(on_the_page("Two kids", conditions=[]))

    def test_an_empty_list_names_it_first(self, cities, on_the_page):
        ctx = on_the_page("Two kids, about £90,000 to buy")
        r = ranked(ctx, conditions=[{"measure": "station_distance"}])
        assert not r.results and r.hardest == r.filters[0].measure == PRICE and r.near_misses
        note = as_read("rank_areas", r, cities)["note"]
        others = next(f.met for f in r.filters if not f.from_profile)
        assert note.startswith(
            f"None of the {r.total} areas meets every condition, for the user's own budget "
            f"(Typical house price at most £90,000): {others} meet all the rest"
        )

    def test_a_list_empty_for_another_reason_names_that(self, on_the_page):
        far = {"measure": "coast_distance", "at_most": 1}
        r = ranked(on_the_page(), conditions=[far])
        assert not r.results and r.hardest == "indicator:coast_distance"
        assert "budget" not in r.note

    def test_where_the_price_is_not_measured_it_is_said(self, on_the_page):
        r = ranked(on_the_page(), within="Dublin")
        assert r.filters == [] and r.results
        assert [(n.measure, n.reason, n.nations) for n in r.not_checked] == [
            (PRICE, "not_in_nation", ["I"])
        ]

    def test_pounds_are_not_doubted(self, cities, on_the_page):
        """A limit of the question may have been in euros; an amount in euros is no budget."""
        everywhere = {"within": None, "limit": 20}
        assert "read as pounds" not in ranked(on_the_page(), **everywhere).note
        asked = [{"measure": PRICE, "at_most": 300_000}]
        assert "read as pounds" in ranked(on_the_page(), conditions=asked, **everywhere).note

    def test_the_service_and_the_api_have_none_of_it(self, cities):
        assert ranking.rank_areas(cities, "Leeds", level="msoa").filters == []

    def test_many_ask_at_once(self, on_the_page):
        alone = ranked(on_the_page()).model_dump()
        with ThreadPoolExecutor(24) as pool:
            got = list(pool.map(lambda _: ranked(on_the_page()).model_dump(), range(24)))
        assert got == [alone] * 24


EITHER = "£320,000 to buy or £1,000 a month to rent"


class TestThePriceOrTheRent:
    """Whoever writes both means one or the other. Held to both, Leeds had no area at all: its
    neighbourhoods all have the council's one rent (#621)."""

    def test_an_area_needs_one_of_the_two(self, on_the_page):
        """In Leeds the price decides, and with a rent within the budget the whole council is in."""
        alone = ranked(on_the_page("£320,000 to buy"), limit=20)
        r = ranked(on_the_page(EITHER), limit=20)
        assert [(a.code, a.meets) for a in r.results] == [(a.code, [PRICE]) for a in alone.results]
        price, rent = r.filters
        assert (price.measure, price.or_else, rent.or_else) == (PRICE, RENT, PRICE)
        assert (price.met, rent.met, price.missing, rent.missing) == (r.candidates, 0, 0, 0)
        assert 0 < alone.candidates < alone.total

        r = ranked(on_the_page("£320,000 to buy or £1,200 a month to rent"), limit=20)
        assert r.candidates == r.total == r.filters[1].met
        assert {tuple(a.meets) for a in r.results} == {(RENT,), (PRICE, RENT)}
        for a in r.results:
            assert (PRICE in a.meets) == (a.measures[PRICE].value <= 320_000)

    @pytest.mark.parametrize("level", ["lsoa", "msoa", "lad"])
    @pytest.mark.parametrize("within", [None, "Leeds", "Cardiff", "Belfast and Cardiff"])
    def test_nobody_is_on_the_list_without_one(self, cities, within, level):
        """At least as many as by the price alone, and by the rent alone."""
        how = {"within": within, "level": level, "limit": 20_000}
        budget = budget_in("£250,000 to buy or £1,200 a month to rent")

        def codes(some):
            return {a.code for a in ranking.rank_areas(cities, budget=some, **how).results}

        r = ranking.rank_areas(cities, budget=budget, **how)
        price, rent = ({"measure": c.measure, "at_most": c.at_most} for c in budget)
        by = [{a.code for a in ranking.rank_areas(cities, conditions=[c], **how).results}
              for c in (price, rent)]  # fmt: skip
        assert codes(budget) == by[0] | by[1]
        for a in r.results:
            within_it = {m: (v := a.measures[m].value) is not None and v <= f.at_most
                         for m in (PRICE, RENT) for f in r.filters if f.measure == m}  # fmt: skip
            assert a.meets == [m for m, meets in within_it.items() if meets] != []

    def test_the_assistant_is_told_which(self, cities, on_the_page):
        ctx = on_the_page("£320,000 to buy or £1,200 a month to rent")
        read = as_read("rank_areas", ranked(ctx, limit=20), cities)
        assert ", the user's budget, or else Private rent" in read["measures"]["house_price"]
        assert "so one of the two is enough" in read["note"]
        assert "The rent is the average of a whole council" in read["note"]
        assert "no reason to prefer" not in read["note"]
        said = {row["measures"]["house_price"].split(";")[0].split(", ", 1)[1]
                for row in read["results"]}  # fmt: skip
        assert said == {"within the budget", "over the budget"}
        assert all(
            "within the budget" in row["measures"]["private_rent"] for row in read["results"]
        )
        # And where no council has such a rent
        note = ranked(on_the_page(EITHER)).note
        assert "No council here has an average rent within that" in note
        assert "at most £320,000 or Private rent" in said_of(on_the_page(EITHER))

    def test_a_question_about_one_of_them_is_about_that_one(self, on_the_page):
        ctx = on_the_page("£320,000 to buy or £1,200 a month to rent")
        for asked, kept in [
            ({"measure": PRICE, "at_most": 250_000}, {PRICE: (250_000, False, False)}),
            ({"measure": RENT, "at_most": 1_150}, {RENT: (1_150, False, False)}),
            ({"measure": "house_price"}, {PRICE: (320_000, True, False)}),
            ({"measure": "rent"}, {RENT: (1_200, True, False)}),
        ]:
            r = ranked(ctx, conditions=[asked])
            assert limits(r) == kept and not r.filters[0].or_else, asked
            assert not any(a.meets for a in r.results)
        r = ranked(ctx, conditions=[{"measure": "station_distance"}])
        assert [bool(f.or_else) for f in r.filters] == [True, True, False]

    @pytest.mark.parametrize(
        ("budget", "repeated"),
        [
            (EITHER, {PRICE: 320_000, RENT: 1_000}),  # Leeds had none of its 86 (#634)
            (EITHER, {"house_price": 320_000}),
            ("£250,000 to buy or £1,200 a month to rent", {PRICE: 250_000}),
            ("£250,000 to buy or £1,200 a month to rent", {"rent": 1_200}),
            ("max £900 a month to rent", {RENT: 900}),  # under every council
            (FAMILY, {PRICE: 320_000}),
        ],
    )
    def test_the_budget_repeated_as_a_condition_is_the_budget(
        self, cities, on_the_page, budget, repeated
    ):
        """The model does so in some runs, and it was held to as one more limit."""
        ctx = on_the_page(budget)
        again = [{"measure": m, "at_most": v} for m, v in repeated.items()]
        near = {"measure": "station_distance"}
        for conditions in (again, [*again, near], [near, *again]):
            plain = ranked(ctx, conditions=[c for c in conditions if c not in again])
            assert ranked(ctx, conditions=conditions) == plain and plain.results
        # As the older way to limit the price, too
        if price := repeated.get(PRICE):
            set_by = ranking.rank_areas(
                cities, "Leeds", max_median_price=price, budget=budget_in(budget)
            )
            assert limits(set_by) == limits(ranked(ctx, level="lsoa"))

    def test_repeated_it_is_still_a_choice_of_places(self, on_the_page):
        """So nobody who lives there puts the list in order, as with any other condition."""
        again = [{"measure": PRICE, "at_most": 320_000}]
        r = ranked(on_the_page(), conditions=again, sort_by="indicator:students_share")
        assert (r.sort_by, [n.reason for n in r.not_checked]) == ("overall", ["about_people"])
        assert limits(r) == {PRICE: (320_000, True, False)}

    @pytest.mark.parametrize("backwards", [False, True])
    @pytest.mark.parametrize(
        ("price", "rent", "met"),
        [
            (320_000, 1_100, 86),  # the price was dropped, and by the rent alone there was none
            (320_000, 1_160, 107),
            (250_000, 1_000, 60),
            (320_000, None, 86),
            (250_000, None, 60),  # "cheap to rent", which is what they can pay
            (250_000, 1_100, 60),  # both are new: the two were both required
            (250_000, 1_160, 107),
        ],
    )
    def test_another_figure_for_one_half_leaves_the_other(
        self, cities, on_the_page, price, rent, met, backwards
    ):
        """A new figure takes the place of its half, and an area still needs one of the two."""
        half = {"measure": RENT} | ({"at_most": rent} if rent else {})
        both = [{"measure": PRICE, "at_most": price}, half]
        r = ranked(on_the_page(EITHER), conditions=both[::-1] if backwards else both)
        by = {f.measure: f for f in r.filters}
        assert (by[PRICE].at_most, by[RENT].at_most) == (price, rent or 1_000)
        assert (by[PRICE].or_else, by[RENT].or_else) == (RENT, PRICE)
        assert (by[PRICE].from_profile, by[RENT].from_profile) == (
            price == 320_000, rent in (None, 1_000)
        )  # fmt: skip
        assert r.candidates == met and not r.not_checked and all(a.meets for a in r.results)
        assert "so one of the two is enough" in r.note
        # And both limits are read by the model, each with whose it is
        read = as_read("rank_areas", r, cities)["measures"]
        assert ("the user's budget" in read["house_price"]) is (price == 320_000)
        assert ("the user's budget" in read["private_rent"]) is (rent in (None, 1_000))
        assert ", or else Private rent" in read["house_price"]

    def test_no_limit_of_a_call_is_lost(self, on_the_page):
        """Whatever the call names of the two is a filter, or stands with what was not checked."""
        figures = {PRICE: (None, 250_000, 320_000), RENT: (None, 900, 1_000, 1_160)}
        for price in figures[PRICE]:
            for rent in figures[RENT]:
                call = [
                    {"measure": m, "at_most": v} for m, v in ((PRICE, price), (RENT, rent)) if v
                ]
                r = ranked(on_the_page(EITHER), conditions=call)
                held = {f.measure: f.at_most for f in r.filters}
                held |= {n.measure: None for n in r.not_checked}
                assert all(held.get(c["measure"], 0) in (c["at_most"], None) for c in call), call

    @pytest.mark.parametrize(
        "budget", ["max £320,000", "max £1,000 a month to rent", "near good schools"]
    )
    def test_two_limits_of_a_question_are_two_without_both_halves(self, on_the_page, budget):
        """Only who said "to buy or to rent" means one of the two."""
        ctx = on_the_page(budget)
        call = [{"measure": PRICE, "at_most": 250_000}, {"measure": RENT, "at_most": 1_100}]
        r = ranked(ctx, conditions=call)
        assert limits(r) == {PRICE: (250_000, False, False), RENT: (1_100, False, False)}
        assert not any(f.or_else for f in r.filters) and not r.results

    def test_a_range_is_of_the_question_and_a_half_as_well(self, on_the_page):
        a_range = {"measure": PRICE, "at_least": 200_000, "at_most": 320_000}
        [f] = ranked(on_the_page(EITHER), conditions=[a_range]).filters
        assert (f.at_least, f.at_most, f.from_profile) == (200_000, 320_000, False)
        # Also where the call has its two ends apart, and one is the budget's own figure
        ends = [{"measure": PRICE, "at_most": 320_000}, {"measure": PRICE, "at_least": 200_000}]
        assert ranked(on_the_page(EITHER), conditions=ends).filters == [f]
        r = ranked(on_the_page(EITHER), conditions=[a_range, {"measure": RENT, "at_most": 1_000}])
        assert limits(r) == {RENT: (1_000, True, False), PRICE: (320_000, False, False)}
        assert [f.or_else for f in r.filters] == [PRICE, RENT]

    def test_where_it_leaves_nothing_the_budget_is_what_does(self, on_the_page):
        """Near a station there are areas, and none for £100,000 or for £900 a month."""
        call = [{"measure": PRICE, "at_most": 100_000}, {"measure": RENT, "at_most": 1_000}]
        r = ranked(on_the_page(EITHER), conditions=[*call, {"measure": "station_distance"}])
        assert not r.results and r.hardest in (PRICE, RENT)
        assert "for the user's own budget (Private rent (council average) at most £1,000" in r.note
        assert " or Typical house price at most £100,000): " in r.note
        assert "meet all the rest" in r.note

    @pytest.mark.parametrize("word", ["expensive", "pricey"])
    @pytest.mark.parametrize("again", [[], [{"measure": PRICE, "at_most": 320_000}]])
    def test_who_asks_for_expensive_places_gets_those(self, cities, on_the_page, word, again):
        """ "£400,000 – £320,000" was on the card, over no area at all (#641)."""
        call = [{"measure": word}, *again]
        for budget, left in (
            (FAMILY, [(PRICE, "at most £320,000")]),
            (EITHER, [(PRICE, "at most £320,000"), (RENT, "at most £1,000 a month")]),
        ):
            r = ranked(on_the_page(budget), conditions=call)
            [f] = r.filters
            assert (f.at_least, f.at_most, f.by_default, f.from_profile) == (
                400_000,
                None,
                True,
                False,
            )
            assert r.results and all(a.median_price >= 400_000 for a in r.results)
            # The list that the API and MCP give, which have no budget
            plain = ranking.rank_areas(
                cities, "Leeds", level="msoa", limit=8, conditions=[{"measure": word}]
            )
            assert [a.code for a in r.results] == [a.code for a in plain.results]
            # And it says so
            aside = [(n.measure, n.asked) for n in r.not_checked if n.reason == "budget_set_aside"]
            assert aside == left and len(r.not_checked) == len(left)
            said = " or ".join(f"{n.label} {n.asked}" for n in r.not_checked)
            assert f"The user's own budget ({said}) was left out of this list" in r.note
            assert "every condition that could be checked" not in r.note
            assert "Not checked" not in r.note and "contradict" not in r.note
            read = as_read("rank_areas", r, cities)
            assert "was left out of this list, for they ask for expensive" in read["note"]

    def test_a_budget_to_buy_or_to_rent_goes_as_a_whole(self, on_the_page):
        """With the rent repeated in the call, all of Leeds would be in by its council's rent."""
        call = [{"measure": "expensive"}, {"measure": RENT, "at_most": 1_200}]
        r = ranked(on_the_page("£320,000 to buy or £1,200 a month to rent"), conditions=call)
        assert limits(r) == {PRICE: (None, False, True)} and not r.filters[0].or_else
        assert [(n.measure, n.reason) for n in r.not_checked] == [
            (PRICE, "budget_set_aside"), (RENT, "budget_set_aside"),
        ]  # fmt: skip
        assert r.results and all(a.median_price >= 400_000 for a in r.results)

    def test_a_new_rent_beside_it_stays_a_limit_of_its_own(self, on_the_page):
        """Not "or else": of Leeds, all would be in by the rent, and none of it expensive."""
        call = [{"measure": "expensive"}, {"measure": RENT, "at_most": 1_500}]
        r = ranked(on_the_page("£320,000 to buy or £1,200 a month to rent"), conditions=call)
        assert limits(r) == {PRICE: (None, False, True), RENT: (1_500, False, False)}
        assert not any(f.or_else for f in r.filters)
        assert [(n.measure, n.reason) for n in r.not_checked] == [(PRICE, "budget_set_aside")]
        assert r.results and all(a.median_price >= 400_000 for a in r.results)

    @pytest.mark.parametrize("told", ["£250,000 to buy", "£250,000 to buy or £900 a month to rent"])
    def test_the_dearest_places_are_not_the_dearest_within_it(self, cities, on_the_page, told):
        """They were the dearest of those under £250,000 (#646)."""
        by_price = {"sort_by": "indicator:house_price", "limit": 5}
        r = ranked(on_the_page(told), direction="worst", **by_price)
        plain = ranking.rank_areas(cities, "Leeds", level="msoa", direction="worst", **by_price)
        assert [a.code for a in r.results] == [a.code for a in plain.results] and not r.filters
        assert {n.measure for n in r.not_checked} == ({PRICE, RENT} if "rent" in told else {PRICE})
        assert {n.reason for n in r.not_checked} == {"budget_set_aside"}
        assert "was left out of this list, for they ask for expensive places" in r.note
        # The cheapest first is within it, and so is the worst by another measure
        for how in ({"direction": "best", **by_price}, {"direction": "worst", "sort_by": "no2"}):
            r = ranked(on_the_page(told), **how)
            assert r.filters and not r.not_checked

    def test_a_price_that_the_question_gives_holds_for_the_dearest_too(self, on_the_page):
        """ "The dearest that I can afford" repeats the budget, and is the budget."""
        for most in (300_000, 250_000):
            call = {"conditions": [{"measure": PRICE, "at_most": most}], "direction": "worst"}
            r = ranked(on_the_page("£250,000 to buy"), sort_by="indicator:house_price", **call)
            assert limits(r) == {PRICE: (most, most == 250_000, False)} and not r.not_checked
            assert most - 50_000 < r.results[0].median_price <= most
            # Whoever asked for "the highest prices" and no more has the wrong list: the model put
            # the budget in as a limit of its own
            within = "This list is of the dearest within the user's own budget"
            assert (within in r.note) == (most == 250_000)
            # Of those up to £1,000,000, and nothing said that a budget had been told (#655)
            place = "The limit of £300,000 took the place of the user's budget of £250,000 in this"
            assert (place in r.note) == (most == 300_000)
        # And of those from £300,000 on, or from £200,000, which has no end either (#673)
        for least in (300_000, 200_000):
            call = {"conditions": [{"measure": PRICE, "at_least": least}], "direction": "worst"}
            r = ranked(on_the_page("£250,000 to buy"), sort_by=PRICE, **call)
            place = f"The limit of at least £{least:,} took the place of the user's budget of £250"
            assert place in r.note and r.results[0].median_price > 400_000
        within_it = [{"measure": PRICE, "at_least": 100_000, "at_most": 200_000}]
        for conditions in (within_it, [{"measure": "expensive"}]):  # that says it another way
            call = {"conditions": conditions, "direction": "worst", "sort_by": PRICE}
            assert "took the place of" not in ranked(on_the_page("£250,000 to buy"), **call).note
        for ctx, how in (
            (on_the_page("I love trees"), {}),
            (on_the_page("£350,000 to buy"), {}),
            # In any other order it is said as well (#678)
            (on_the_page("£250,000 to buy"), {"direction": "best"}),
            (on_the_page("£250,000 to buy"), {"sort_by": "no2"}),
        ):
            call = {"conditions": [{"measure": PRICE, "at_most": 300_000}], "direction": "worst"}
            call |= {"sort_by": "indicator:house_price"} | how
            assert ("took the place of" in (ranked(ctx, **call).note or "")) == bool(how)
        # Of two budgets the one to rent was given, and nothing of the price
        rent = {"conditions": [{"measure": RENT, "at_most": 1_200}], "direction": "worst"}
        r = ranked(on_the_page("£250,000 to buy or £1,200 rent"), sort_by=PRICE, **rent)
        assert any(f.measure == PRICE and f.from_profile for f in r.filters)
        assert within not in r.note
        # The cheapest first, or by another measure, is within the budget without a word
        for how in ({"direction": "best"}, {"sort_by": "no2"}):
            call = {"conditions": [{"measure": PRICE, "at_most": 250_000}], "direction": "worst"}
            call |= {"sort_by": PRICE} | how
            assert within not in (ranked(on_the_page("£250,000 to buy"), **call).note or "")

    def test_each_part_of_a_budget_is_held_or_named_when_the_dearest_come_first(self, on_the_page):
        """In Bristol they began at £818,333 where £250,000 had been told, and nothing said so
        (#678). Of a budget to buy or to rent one part is enough, and then the other has no word."""
        ours = {"price": {"measure": PRICE}, "rent": {"measure": RENT}}
        ways = {
            "nothing": [], **{k: [c] for k, c in ours.items()}, "both": [*ours.values()],
            "words": [{"measure": "cheap"}, {"measure": "cheap rent"}],
            "expensive": [{"measure": "expensive"}],
            "the rent": [{"measure": RENT, "at_most": 1_500}],
            "a price, no rent": [{"measure": PRICE, "at_least": 300_000}, ours["rent"]],
            "no price, a rent": [ours["price"], {"measure": RENT, "at_least": 1_000}],
            "at least": [{"measure": PRICE, "at_least": 300_000},
                         {"measure": RENT, "at_least": 1_000}],
            "up to": [{"measure": PRICE, "at_most": 400_000}],
        }  # fmt: skip
        told = {PRICE: 250_000, RENT: 1_200}
        for budget in ("£250,000 to buy or £1,200 a month to rent", "£250,000 to buy"):
            for by in (PRICE, RENT):
                for way, conditions in ways.items():
                    if by == RENT and "rent" not in budget:
                        continue
                    how = {"within": "England", "sort_by": by, "direction": "worst"}
                    r = ranked(on_the_page(budget), conditions=conditions, **how)
                    held = {f.measure for f in r.filters if f.from_profile}
                    aside = {n.measure for n in r.not_checked}
                    took = re.search(r"took the place of the user's budget of (.*?) in", r.note)
                    new = {m for m, v in told.items() if took and f"£{v:,}" in took[1]}
                    parts = {PRICE, RENT} if "rent" in budget else {PRICE}
                    if held and all(f.from_profile for f in r.filters):
                        parts = held  # a price of their own "or else" the rent is no such list
                    assert not aside & new and aside | new == parts - held, (by, way)

    def test_a_price_and_a_rent_without_a_number_are_no_limit_of_the_dearest(self, on_the_page):
        """They are what the list is asked by. Two new numbers take the place of both parts. With
        the rent alone the dearest within £1,200 a month are listed, and that is the budget."""
        both = "£250,000 to buy or £1,200 a month to rent"
        how = {"sort_by": PRICE, "direction": "worst"}
        ours = [{"measure": PRICE}, {"measure": RENT}]
        for told in (both, "I love trees"):
            plain = ranked(on_the_page(told), **how)
            assert ranked(on_the_page(told), conditions=ours, **how) == plain
            assert not plain.filters and plain.results[0].median_price > 400_000
        r = ranked(on_the_page(both), conditions=ours[1:], **how)
        assert limits(r) == {RENT: (1_200, True, False)} and not r.not_checked
        least = [{**c, "at_least": v} for c, v in zip(ours, (300_000, 1_000), strict=True)]
        r = ranked(on_the_page(both), conditions=least, **how)
        place = "The limits of at least £300,000 and at least £1,000 a month took the place of the "
        assert f"{place}user's budget of £250,000 or £1,200 a month in this list" in r.note
        # The cheapest first or by another measure, a question about a higher rent is about that
        # alone, and the budget for the price is not left out for being low
        new = [{"measure": RENT, "at_most": 1_500}]
        for other in ({"direction": "best"}, {"sort_by": "no2"}):
            r = ranked(on_the_page(both), conditions=new, **{**how, **other})
            assert limits(r) == {RENT: (1_500, False, False)}
            assert [(n.measure, n.reason) for n in r.not_checked] == [(PRICE, "budget_not_asked")]
            assert "for they ask for something else" in r.note

    @pytest.mark.parametrize("most", [10_000_000, 5_000_000])
    def test_a_limit_above_every_price_is_none(self, cities, on_the_page, most):
        """To lift the budget the model gave one of £10 million. All 107 neighbourhoods met it, and
        the tenth of the list was called the cheapest of the 107 (#646)."""
        call = {"sort_by": PRICE, "direction": "worst", "limit": 5}
        limit = {"conditions": [{"measure": "house_price", "at_most": most}]}
        for ctx, left_out in (
            (on_the_page("£250,000 to buy"), ["budget_set_aside"]),
            (on_the_page("I love trees"), []),
        ):
            r = ranked(ctx, **call, **limit)
            plain = ranked(ctx, **call)
            assert [a.code for a in r.results] == [a.code for a in plain.results]
            assert not r.filters and [n.reason for n in r.not_checked] == left_out
            assert "107 of the" not in r.note and "conditions" not in (plain.note or "")
            assert f"The limit of £{most:,} was left out of the conditions" in r.note
        r = ranking.rank_areas(cities, "Leeds", level="msoa", max_median_price=most, **call)
        assert not r.filters and "no area costs as much" in r.note

    def test_a_limit_that_some_price_reaches_holds(self, on_the_page):
        """Nothing in Leeds costs £800,000, and "under £800,000" was asked for. Beside it a limit
        on the rent is one too, and the cheapest first has every limit it is given."""
        ctx = on_the_page("£250,000 to buy")
        sham, rent = {"measure": PRICE, "at_most": 10_000_000}, {"measure": RENT, "at_most": 1_500}
        for conditions, direction, most in (
            ([{"measure": PRICE, "at_most": 800_000}], "worst", 800_000),
            ([sham, rent], "worst", 10_000_000),
            ([sham], "best", 10_000_000),
            # A range is one, and so is a word: "expensive, and the dearest first"
            ([{**sham, "at_least": 300_000}], "worst", 10_000_000),
        ):
            r = ranked(ctx, sort_by=PRICE, direction=direction, conditions=conditions)
            assert limits(r)[PRICE] == (most, False, False) and len(r.filters) == len(conditions)
            assert not r.not_checked and "was left out" not in r.note

    def test_a_word_beside_the_dearest_is_a_limit(self, cities, on_the_page):
        conditions = [{"measure": "expensive"}]
        for told in ("£250,000 to buy", "I love trees"):
            r = ranked(on_the_page(told), sort_by=PRICE, direction="worst", conditions=conditions)
            [f] = r.filters
            assert (
                f.measure == PRICE and f.at_least and "was left out of the conditions" not in r.note
            )

    def test_the_assistant_is_told_that_the_dearest_need_no_limit(self, on_the_page):
        said = " ".join(said_of(on_the_page()).split())
        assert "A list of the highest prices first is free of it by itself: give no limit" in said

    def test_expensive_is_by_the_nation_and_nothing_is_left_out_where_no_price_is(
        self, on_the_page
    ):
        ctx = on_the_page("£200,000 to buy")
        r = ranked(ctx, within="Belfast", conditions=[{"measure": "expensive"}])
        assert r.filters[0].at_least == 230_000 and r.results
        assert [n.reason for n in r.not_checked] == ["budget_set_aside"]
        r = ranked(ctx, within="Dublin", conditions=[{"measure": "expensive"}])
        assert not r.filters and [n.reason for n in r.not_checked] == ["not_in_nation"]

    def test_a_figure_or_another_need_beside_it_is_as_before(self, on_the_page):
        own_figure = [{"measure": "expensive", "at_least": 350_000}]
        r = ranked(on_the_page(), conditions=own_figure)
        assert r.filters[0].at_least == 350_000 and not r.not_checked
        # "Hilly" is the other end of a measure that is no part of a budget
        r = ranked(on_the_page(), conditions=[{"measure": "hilly"}])
        assert limits(r)[PRICE] == (320_000, True, False) and not r.not_checked

    def test_who_is_without_a_figure_has_neither(self, on_the_page):
        """Dublin has no price and no rent; Belfast has prices, and no rent."""
        ctx = on_the_page("£320,000 to buy or £1,200 a month to rent")
        r = ranked(ctx, within="Leeds and Dublin")
        assert [f.missing for f in r.filters] == [162, 162] == [r.total - 107] * 2
        said = "162 of the 269 areas (in Ireland) have no Typical house price or Private rent"
        assert said in r.note and r.note.count("162 of the 269") == 1
        r = ranked(ctx, within="Leeds and Cardiff and Belfast")
        assert [f.missing for f in r.filters] == [0, 0] and "are left out" not in r.note
        # In the order of the rent, Belfast's that are in by their price have no place
        r = ranked(ctx, within="Leeds and Cardiff and Belfast", sort_by=RENT)
        assert (r.sort_missing, r.candidates) == (175, 155)
        assert "175 of the 330 areas (in Northern Ireland) have no Private rent" in r.note

    def test_how_near_a_miss_is_goes_by_the_closer_of_the_two(self, cities):
        """£54 a month over, and £60,000 is far from what any home costs."""
        where = {"within": "Leeds and Cardiff", "level": "msoa", "limit": 500}
        every = ranking.rank_areas(cities, also_show=[PRICE, RENT], **where).results
        for rent, by_price in ((1_100, False), (100, True)):
            budget = budget_in(f"£60,000 to buy or £{rent:,} a month to rent")
            r = ranking.rank_areas(cities, budget=budget, **where)

            def off(a, rent=rent):
                price, rents = (a.measures[m].value for m in (PRICE, RENT))
                return min((price - 60_000) / spread_of(cities, PRICE),
                           (rents - rent) / spread_of(cities, RENT))  # fmt: skip

            closest = sorted(every, key=lambda a: (round(off(a), 9), a.name_en or a.name, a.code))[
                :3
            ]
            assert [n.code for n in r.near_misses] == [a.code for a in closest]
            cheapest = sorted(every, key=lambda a: a.measures[PRICE].value)[:3]
            assert ({a.code for a in closest} == {a.code for a in cheapest}) is by_price

    def test_the_hardest_is_the_one_that_more_areas_meet(self, on_the_page):
        """By the sea is Edinburgh alone, which has no rents and no home for £130,000."""
        sea = [{"measure": "coast_distance", "at_most": 2}]
        ctx = on_the_page("£130,000 to buy or £1,160 a month to rent")
        r = ranked(ctx, within="Leeds and Edinburgh", conditions=sea)
        price, rent, _ = r.filters
        assert not r.results and 0 < price.met < rent.met
        assert r.hardest == RENT and "for the user's own budget" in r.note

    def test_a_near_miss_misses_both(self, on_the_page):
        """By the one that it is closer to, and never for a rent that it meets."""
        r = ranked(on_the_page("£60,000 to buy a flat or £1,100 a month to rent"))
        assert not r.results and len(r.near_misses) == 3 and r.hardest == PRICE
        assert all([m.measure for m in n.misses] == [PRICE, RENT] for n in r.near_misses)
        assert "at most £60,000 or Private rent" in r.note
        far = [{"measure": "coast_distance", "at_most": 1}]
        r = ranked(on_the_page("£320,000 to buy or £1,200 a month to rent"), conditions=far)
        assert not r.results and r.hardest == "indicator:coast_distance"
        assert [[m.measure for m in n.misses] for n in r.near_misses] == [[r.hardest]] * 3

    def test_the_other_is_taken_off_the_page(self, on_the_page):
        kept = [{"measure": PRICE, "at_most": 320_000}]
        ctx = on_the_page(EITHER, conditions=kept)
        assert limits(ranked(ctx)) == {PRICE: (320_000, True, False)}
        assert "took this limit off the page: Private rent" in said_of(ctx)

    def test_where_one_is_not_measured_the_other_holds_alone(self, on_the_page):
        r = ranked(on_the_page(EITHER), within="Belfast")
        assert limits(r) == {PRICE: (320_000, True, False)} and not r.filters[0].or_else
        assert not r.not_checked and "rent" not in r.note  # one part is enough (#678)
        # Where the question asks for the rent itself, it is told that there is none
        both = [{"measure": PRICE}, {"measure": RENT}]
        r = ranked(on_the_page(EITHER), within="Belfast", conditions=both)
        assert limits(r) == {PRICE: (320_000, True, False)}
        assert [(n.measure, n.reason) for n in r.not_checked] == [(RENT, "not_in_nation")]


class TestARentUnderEveryCouncil:
    """ "£900 a month" was met by none of Leeds, for a rent is known by council only (#621)."""

    def test_the_list_goes_without_it_and_says_so(self, cities, on_the_page):
        ctx = on_the_page("max £900 a month to rent")
        r = ranked(ctx, conditions=[{"measure": "station_distance"}])
        plain = ranked(on_the_page("Two kids"), conditions=[{"measure": "station_distance"}])
        assert [a.code for a in r.results] == [a.code for a in plain.results] != []
        assert [f.measure for f in r.filters] == ["indicator:station_distance"]
        [left] = r.not_checked
        assert (left.measure, left.reason) == (RENT, "under_every_council")
        assert all(a.measures[RENT].value > 900 for a in r.results)
        assert all(a.measures[RENT].parts_met is None for a in r.results)
        note = as_read("rank_areas", r, cities)["note"]
        assert "the user's budget for rent (at most £900 a month) is under the average rent" in note

    def test_where_one_council_meets_it_it_holds(self, on_the_page):
        r = ranked(
            on_the_page("max £1,200 a month to rent"), within="Leeds and Edinburgh", limit=20
        )
        assert limits(r) == {RENT: (1_200, True, False)} and r.not_checked == []
        assert {a.local_authority for a in r.results} == {"Leeds"}

    def test_one_in_the_question_empties_the_list(self, on_the_page):
        r = ranked(on_the_page("Two kids"), conditions=[{"measure": RENT, "at_most": 900}])
        assert not r.results and r.hardest == RENT and r.near_misses and not r.not_checked


class TestWhatItDoesNotCut:
    """Asked by name, a place is answered whatever it costs."""

    def test_a_place_a_comparison_and_an_explanation(self, cities, on_the_page):
        dear = max(
            ranked(on_the_page("Two kids"), sort_by=PRICE, direction="worst", limit=1).results,
            key=lambda a: a.sort_value,
        )
        assert dear.sort_value > 320_000
        for ctx in (on_the_page(), on_the_page("Two kids")):
            card = assistant.get_area_profile(ctx, dear.code).return_value
            assert card.lsoa21cd
            pair = assistant.compare_areas(ctx, [dear.code, "Headingley"]).return_value
            assert [a.code for a in pair.areas][0] == dear.code
            assert assistant.explain_score(ctx, dear.code).return_value.contributions
        assert "a place asked for by name is answered whatever it costs" in said_of(on_the_page())


class TestAProfileFromBefore:
    """A profile that a browser saved before v0.8.0 has its budget in its words alone, and the page
    asks for it when it opens (#625)."""

    @pytest.fixture
    def read(self, cities, monkeypatch):
        """Asks the API for the budget in these words, with no model to ask."""
        from lix_api import main

        set_store(cities)
        monkeypatch.setattr(main.profiles, "profile_run", None)
        client = TestClient(main.app)

        def ask(words):
            r = client.post("/api/v1/profile/budget", json={"description": words})
            return r.status_code, r.json()

        yield ask
        set_store(None)

    @pytest.mark.parametrize(
        ("words", "count"), [(FAMILY, 1), (EITHER, 2), ("Retired, we want peace", 0)]
    )
    def test_it_is_what_the_assistant_reads(self, read, on_the_page, words, count):
        kept = on_the_page(words).deps.state.profile.conditions or []
        status, given = read(words)
        assert (status, len(given)) == (200, count)
        assert [(c["measure"], c["at_most"]) for c in given] == [
            (c.measure, c.at_most) for c in kept
        ]

    def test_a_text_past_the_limit_is_refused(self, read):
        assert read("£" * 501)[0] == 422

    def test_many_ask_at_once(self, read):
        alone = read(EITHER)
        with ThreadPoolExecutor(24) as pool:
            assert list(pool.map(read, [EITHER] * 96)) == [alone] * 96


class TestBuildingAProfile:
    def test_with_a_model_and_without_the_limit_is_the_same(self, cities):
        """Asked five times: the model writes the weights, and never the amount."""
        rules = asyncio.run(profiles.profile_from_description(cities, FAMILY))
        assert [(c.measure, c.at_most) for c in rules.conditions] == [(PRICE, 320_000)]
        draft = {"preset": "family", "theme_weights": {"education": 2}, "indicator_weights": {},
                 "name": "Family", "rationale": "Schools count more."}  # fmt: skip
        for _ in range(5):
            made, _run = asyncio.run(
                profiles.profile_run(cities, FAMILY, model=TestModel(custom_output_args=draft))
            )
            assert made.conditions == rules.conditions

    @pytest.mark.parametrize(
        ("name", "kept"),
        [
            ("Family of 4 on £320,000", False), ("Budget 320k family", False),
            ("First home, 320 000 pounds", False), ("Half a million by the sea", False),
            ("Teulu, 320 mil", False), ("Renting at 900pcm", False), ("Rhent 800 y mis", False),
            ("Renters on 900 a month", False), ("Nurse, rent under 900", False),
            ("Nurse on 33k", False), ("A 1.2m home", False),
            ("5k runner by the sea", True), ("10k runs and hills", True), ("Budget living", True),
            ("800 m from the sea", True), ("Home by 9 pm", True),
            ("Family of 4", True), ("Quiet life in 2027", True),
            ("Under-30s on a budget", True), ("Milton family", True),
        ],
    )  # fmt: skip
    def test_its_name_has_no_amount(self, cities, name, kept):
        """A shared link does not carry a budget."""
        draft = {"preset": "family", "theme_weights": {"education": 2}, "indicator_weights": {},
                 "name": name, "rationale": "Schools count more."}  # fmt: skip
        made, _run = asyncio.run(
            profiles.profile_run(cities, FAMILY, model=TestModel(custom_output_args=draft))
        )
        rules = asyncio.run(profiles.profile_from_description(cities, FAMILY))
        assert made.name == (name if kept else rules.name) and "320" not in rules.name

    def test_the_page_gets_it_from_the_api(self, cities, monkeypatch):
        from lix_api import main
        from lix_api.agent.limits import Limits

        monkeypatch.setattr(main, "limits", Limits.from_env())
        set_store(cities)
        try:
            with TestClient(main.app) as client:
                got = client.post("/api/v1/profile", json={"description": FAMILY}).json()
        finally:
            set_store(None)
        assert [(c["measure"], c["at_most"]) for c in got["conditions"]] == [(PRICE, 320_000)]

    def test_the_assistants_own_call_sets_it_and_says_so(self, cities, on_the_page):
        ctx = SimpleNamespace(deps=StateDeps(LiveabilityState()))
        made = asyncio.run(assistant.set_profile(ctx, FAMILY)).return_value
        assert "conditions" not in made
        assert "every ranking is held to it from now on" in made["budget"]
        assert limits(ranked(ctx)) == {PRICE: (320_000, True, False)}
        # From the next turn on the page's state says it: it may have been taken off since
        assert as_read("set_profile", made, cities, earlier=False) == made
        for content in (made, json.dumps(made)):
            assert "budget" not in as_read("set_profile", content, cities)
        plain = asyncio.run(assistant.set_profile(ctx, "Two kids")).return_value
        assert "budget" not in plain and ranked(ctx).filters == []

    def test_whatever_is_told_of_it_comes_from_one_place(self, on_the_page, monkeypatch):
        ctx = on_the_page()
        monkeypatch.setattr(assistant, "_told_profile", lambda s: None)
        assert ranked(ctx).filters == [] and "budget" not in said_of(ctx)

    def test_the_state_reads_its_own_copy(self, on_the_page):
        """The page sends back what a tool made, to the letter."""
        state = on_the_page().deps.state
        again = LiveabilityState.model_validate(json.loads(state.model_dump_json()))
        assert again == state
        state.profile = ProfileRef(name="Other", description="", conditions=[])
        assert state.profile.conditions == []

    def test_a_question_through_the_keyless_demo(self, on_the_page):
        run = asyncio.run(
            assistant.agent.run(
                "Find the best areas in Leeds", deps=on_the_page().deps, model=scripted_model()
            )
        )
        got = [p.content for m in run.new_messages() for p in m.parts
               if isinstance(p, ToolReturnPart) and p.tool_name == "rank_areas"]  # fmt: skip
        assert got and "the user's budget" in got[0]["measures"]["house_price"]
