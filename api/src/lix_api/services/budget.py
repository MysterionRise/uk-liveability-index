"""What somebody can pay for a home, read from how they describe themselves (#572).

"About £320,000 to buy" in the welcome card was used in half of the rankings, for it was up to
the model to think of it. The amount is read here by its words, so that one description gives one
limit each time, with a model and without. Only what is surely a budget counts: a salary, a
deposit and the price of the home they sell are amounts too, and a wrong limit hides the places
that would do. Euros are none, for nothing is converted and Ireland has no prices.
"""

import re
import unicodedata
from collections.abc import Iterable, Mapping, Sequence

from lix_api.models import Condition

HOUSE_PRICE, PRIVATE_RENT = "indicator:house_price", "indicator:private_rent"
# What a budget can be of, and the figures that can be one: £ for a home, £ a month for a rent.
# The same numbers are in web/lib/state.ts
RANGES = {HOUSE_PRICE: (30_000, 10_000_000), PRIVATE_RENT: (100, 20_000)}
# "£320,000" by itself is what a home may cost from here on
SURELY_A_HOME = 100_000

_AMOUNT = re.compile(
    r"(?P<sign>[£€$])?\s?(?P<number>\d{1,3}(?:,\d{3})+|\d{1,9}(?:\.\d{1,3})?)"
    r"\s?(?P<times>k|m|mil|mill?ion|miliwn|thousand|grand|mile)?(?:(?=pcm|pm|pw|gbp)|(?!\w))",
)
_TIMES = {"k": 1e3, "thousand": 1e3, "grand": 1e3, "mil": 1e3, "mile": 1e3, "m": 1e6,
          "million": 1e6, "milion": 1e6, "miliwn": 1e6}  # fmt: skip
_FOREIGN = re.compile(r"^\s?(?:euros?|eur|dollars?|usd|€|\$)(?!\w)")
_POUNDS = re.compile(r"^\s?(?:pounds?|quid|gbp|sterling|punnoedd|bunnoedd|punnd|punt|bpunt)(?!\w)")
# Between the two ends of a range: "£280-320k", "£250,000 to £300,000"
_RANGE = re.compile(r"\s?(?:-|–|—|to|and|i|gu|go)\s?")
# "50k people", "300 miles": counted, and not paid. Asked only of a number without a £
_COUNTED = re.compile(
    r"^\s?(?:people|residents|inhabitants|steps|miles?|met(?:re|er)s?|km|sq|square|ft|feet"
    r"|words|views|followers|a year|per year|per annum)\b"
)
# A clause ends at a stop or a comma that is in no number, and at a word that joins two
_CLAUSE = re.compile(
    r"[;!?()\n]|[.,](?!\d)|\b(?:and|but|or(?! (?:less|under|below))|so|ond|agus|ach)\b"
)
_SENTENCE = re.compile(r"[;!?\n]|\.(?!\d)")


def _words(*lists: str) -> re.Pattern[str]:
    return re.compile(
        rf"(?<!\w)(?:{'|'.join(w for words in lists for w in words.split(', '))})(?!\w)"
    )


# Said of the most that somebody will pay, for a home or by the month
_AT_MOST = (
    "budget, budgets, afford, up to, under, below, less than, no more than, not more than",
    "at most, max, maximum, limit, can pay, could pay, tops, or less",
    # Welsh, Gaelic, Irish, without their accents
    "cyllideb, fforddio, hyd at, dim mwy na, uchafswm",
    "buidseat, suas gu, nas lugha na, buisead, bhuisead, suas le, ar a mhead",
)
_LIMIT = _words(*_AT_MOST)
_BUY = _words(
    *_AT_MOST,
    "buy, buying, purchase, purchasing, spend, spending, cash, pay, paying, stretch, stretching",
    "go to, go up to, manage, gets you, gets us, get us, price range",
    "first-time buyers?, first time buyers?",
    "prynu, brynu, gwario, wario, ceannach, cheannach, cosg, chosg, caitheamh, chaitheamh",
)
# An amount with no more than these beside it stands for itself: "two kids, about £320,000, near
# Leeds". With any other it can be what the house next door went for
_NOTHING_ELSE = frozenset(
    "a an the it about around between from roughly approx circa ca say for of at is are our my we"
    " i ve have got has with to get hoping looking want please maybe now actually instead"
    " something house houses home flat place property price downsizing first new gbp pounds"
    " month per pcm pm p m mo"
    " tua mae gennym gyda o am ty y mis mu timcheall air againn tha aig le taigh sa mhios"
    " thart ar ta teach mhi".split()
)
_RENT = _words(
    "rent, rents, renting, rental, rentals, to let, tenant, tenants, pcm",
    "rhent, rhentu, rentu, mal, mhal, cios, chios, gcios",
)
_A_MONTH = _words(
    r"a month, per month, each month, monthly, pcm, p/m, pm, /month, /mo, y mis, sa mhios",
    "gach mios, sa mhi, in aghaidh na miosa",
)
_NOT_A_MONTH = _words(
    r"a week, per week, weekly, pw, p/w, a year, per year, yearly, annually, per annum, pa, p\.a",
    "yr wythnos, y flwyddyn, san t-seachdain, sa bhliadhna, sa tseachtain, sa bhliain",
)
_NO_BUDGET = _words(
    "salary, salaries, wage, wages, earn, earns, earning, earnings, income, incomes, deposit",
    "deposits, saving, savings, saved, save, inherited, inheritance, pension, sold, sell, selling",
    "worth, valued, mortgage, equity, debt, debts, loan, loans, bursary, grant, childcare, fees",
    "fee, commute, commuting, bills, tax, turnover, on benefits, make, makes, at work, insurance",
    "cyflog, ennill, incwm, blaendal, cynilion, cynilo, morgais, gwerthu",
    "tuarastal, cosnadh, cosnaidh, teachd-a-steach, tasgadh, sabhaladh, morgaids, reic",
    "pa, ioncam, eisoc, earlais, coigilteas, morgaiste, diol",
)
# By the month, and no rent that they look for: what else they pay for, and the rent of now
_OTHERS = _words(
    "everything, food, groceries, petrol, parking, gym, travel, train, trains, bus, tickets?",
    "subscriptions?",
)
_OF_NOW = re.compile(
    r"\brent(?:'s| is| was| out)\b|\bcurrent(?:ly)?\b|\bat the moment\b|\bpaying\b|\b(?:we|i) pay\b"
)
# "At least £300,000", "more than": a limit only if turned round ("no more than")
_LOWER = re.compile(
    r"\b(?:at least|more than|over|above|from|minimum|upwards of|o leiaf|mwy na|co-dhiu"
    r"|barrachd air|ar a laghad|nios mo na) ?(?:about |around )?$"
)
_TURNED = re.compile(
    r"n't\b|\b(?:no|not|nothing|never|cannot|cant|dont|wont|without|dim|gan|chan|cha|na|ni|nil)\b"
)
# "It was £350,000", "not £350,000 but", and what takes the place of an earlier amount
_GONE = re.compile(r"\b(?:instead of|rather than|used to be|was|were|not) ?(?:about |around )?$")
_NOW = re.compile(r"\b(?:now|actually|instead)\b")
_TOO_DEAR = re.compile(
    r"\b(?:cannot|can't|cant|couldn't) afford ?(?:about |around )?$|\btoo (?:much|dear)\b"
)


def _plain(text: str) -> str:
    """In small letters and without accents, one character for one."""
    out = []
    for c in text.replace("’", "'"):
        base = unicodedata.normalize("NFKD", c.lower())[:1]
        out.append(base if len(base) == 1 else " ")
    return "".join(out)


def _around(text: str, start: int, end: int, stops: re.Pattern[str], low: int, high: int) -> str:
    """The words beside ``text[start:end]`` as far as the next of ``stops``, within the bounds."""
    before = [m.end() for m in stops.finditer(text, low, start)]
    after = stops.search(text, end, high)
    return (
        f"{text[max(before, default=low) : start]} # {text[end : after.start() if after else high]}"
    )


def _what_of(near: str, sentence: str, value: float, signed: bool) -> str | None:
    """The measure that an amount is a budget of, by the words of its clause, and of its sentence
    where the clause has nothing but the amount."""
    if _NO_BUDGET.search(near) or _NOT_A_MONTH.search(near):
        return None
    alone = _NOTHING_ELSE.issuperset(re.findall(r"[a-z]+", near))
    monthly = _A_MONTH.search(near)
    low, high = RANGES[PRIVATE_RENT]
    if low <= value <= high and (signed or monthly):  # not "within 5k of the station, to rent"
        rent = _RENT.search(near) or (monthly and _LIMIT.search(near) and not _OTHERS.search(near))
        if alone and not rent:
            rent = _RENT.search(sentence) and not _NO_BUDGET.search(sentence)
        of_now = _OF_NOW.search(sentence if alone else near)
        return PRIVATE_RENT if rent and not of_now else None
    low, high = RANGES[HOUSE_PRICE]
    if low <= value <= high and not monthly:
        surely = alone and ((signed and value >= SURELY_A_HOME) or _BUY.search(sentence))
        return HOUSE_PRICE if surely or _BUY.search(near) else None
    return None


def budget_in(description: str) -> list[Condition]:
    """The limit that ``description`` sets on what a home costs: the highest amount named as one
    ("£300,000, at a stretch £330,000"). A price to buy goes before a rent: who can do either
    wants no list that is held to both, and who rents now and will buy none held to the rent."""
    text = _plain(description[:2_000])
    amounts = list(_AMOUNT.finditer(text))
    found: dict[str, float] = {}
    for i, m in enumerate(amounts):
        before = amounts[i - 1] if i else None
        after = amounts[i + 1] if i + 1 < len(amounts) else None
        if after and _RANGE.fullmatch(text, m.end(), after.start()):
            continue  # the lower end of a range
        ranged = before and _RANGE.fullmatch(text, before.end(), m.start())
        start = before.start() if ranged else m.start()
        rest = text[m.end() :]
        sign = "£" if _POUNDS.match(rest) else m["sign"] or (before["sign"] if ranged else None)
        if sign in ("€", "$") or _FOREIGN.match(rest):
            continue
        value = float(m["number"].replace(",", "")) * _TIMES.get(m["times"], 1)
        if not sign and (value < 1_000 or _COUNTED.match(rest) or m["times"] == "m"):
            continue
        lead = text[max(0, start - 40) : start]
        if _GONE.search(lead):
            continue
        lower = _LOWER.search(lead)
        capped = lower and _TURNED.search(lead)  # "nothing over £300,000"
        if (lower and not capped) or _TOO_DEAR.search(lead):
            continue
        low = before.end() if before and not ranged else 0
        high = after.start() if after else len(text)
        near = _around(text, start, m.end(), _CLAUSE, low, high) + " at most" * bool(capped)
        sentence = _around(text, start, m.end(), _SENTENCE, 0, len(text))
        measure = _what_of(near, sentence, value, bool(sign))
        if measure:
            found[measure] = value if _NOW.search(near) else max(value, found.get(measure, 0))
    return [Condition(measure=m, at_most=found[m]) for m in RANGES if m in found][:1]


def limits_kept(given: object, known: Mapping[str, object]) -> list[dict] | None:
    """The budget of a profile as the page sends it: each of the two measures once, with one
    finite figure in its range. Anything else is left out. None where no limit was sent that can
    be read, which is not the empty list of somebody who took theirs off. ``known``: the pack's
    measures."""
    if not isinstance(given, list | tuple):
        return None
    kept: dict[str, dict] = {}
    for c in _listed(given):
        measure, value = c.get("measure"), c.get("at_most")
        if not isinstance(measure, str) or measure not in RANGES or measure in kept:
            continue
        if measure.partition(":")[2] not in known:
            continue
        if isinstance(value, bool) or not isinstance(value, int | float):
            continue
        low, high = RANGES[measure]
        if low <= value <= high:  # neither NaN nor a number past the end of the floats is
            kept[measure] = {"measure": measure, "at_most": value}
    return list(kept.values()) if kept or not given else None


def _listed(given: Sequence) -> Iterable[dict]:
    """The first few entries, as the page has them or as a tool made them."""
    for c in given[:10]:
        c = c.model_dump() if isinstance(c, Condition) else c
        if isinstance(c, dict):
            yield c
