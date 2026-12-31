"""What somebody can pay for a home, read from how they describe themselves (#572).

"About £320,000 to buy" in the welcome card was used in half of the rankings, for it was up to
the model to think of it. The amount is read here by its words, so that one description gives one
limit each time, with a model and without.

A wrong limit hides places that would do, and one that is missed is still in the description for
the model to read. So an amount counts only if every word of its clause is one that people say of
a home and its price: "our budget is £300,000" does, and "our nursery's budget is £300,000", "a
budget of £300,000 for the works" and "a town of 300,000" do not, whatever else they may be about.
Euros are none, for nothing is converted and Ireland has no prices.
"""

import re
import unicodedata
from collections.abc import Iterable, Iterator, Mapping, Sequence
from typing import NamedTuple

from lix_api.models import Condition

HOUSE_PRICE, PRIVATE_RENT = "indicator:house_price", "indicator:private_rent"
# What a budget can be of, and the figures that can be one: £ for a home, £ a month for a rent.
# The same numbers are in web/lib/state.ts
RANGES = {HOUSE_PRICE: (30_000, 10_000_000), PRIVATE_RENT: (100, 20_000)}
# "£320,000" by itself is what a home may cost from here on: less can be a salary
SURELY_A_HOME = 150_000
# "Our budget is £90,000" can be for a van: below this the home has to be named
SOME_HOME = 100_000

_AMOUNT = re.compile(
    r"(?P<sign>[£€$¥₹₩₺₽₴₦₱฿]|(?<!\w)(?:gbp|eur|usd|aud|cad|nzd)(?!\w))?\s?"
    r"(?P<number>\d{1,3}(?:,\d{3})+|(?<=£)\d{1,3}(?: \d{3})+|\d{1,9}(?:\.\d{1,3})?)"
    r"(?:\s?(?P<times>k|m|mil|mill?ion|miliwn|thousand|grand|mile))?(?:(?=pcm|pm|pw|gbp)|(?!\w))",
)
_TIMES = {"k": 1e3, "thousand": 1e3, "grand": 1e3, "mil": 1e3, "mile": 1e3, "m": 1e6,
          "million": 1e6, "milion": 1e6, "miliwn": 1e6}  # fmt: skip
_FOREIGN = re.compile(r"^\s?(?:euros?|eur|dollars?|usd|francs?|€|\$)(?!\w)")
_POUNDS = re.compile(r"^\s?(?:pounds?|quid|gbp|sterling|punnoedd|bunnoedd|punnd|punt|bpunt)(?!\w)")
# Between the two ends of a range: "£280-320k", "£250,000 to £300,000"
_RANGE = re.compile(r"\s?(?:-|–|—|/|to|and|i|gu|go)\s?")
_AWAY = re.compile(r"^\s?(?:from|away|off?|out|outside)\b")  # "40k from the sea", with no £
# "In a town of 60,000": its people
_ITS_SIZE = re.compile(
    r"\b(?:towns?|villages?|city|cities|areas?|suburbs?|region)\b[^#]*#|# (?:\w+ )?(?:town|city)\b"
)
# A clause ends at a stop or a comma that is in no number, and at a word that joins two
_CLAUSE = re.compile(
    r"[;!?()&\n]|[.,](?!\d)|\b(?:and|but|or(?! (?:less|under|below|lower|so|there))"
    r"|so|if|because|since|plus|inc(?:l(?:uding)?)?(?! (?:all )?bills)|ond|os|agus|ach|ma)\b"
)
_DASH = re.compile(r"\s[-–—]\s")  # a stop behind the amount: "Budget - £330,000 - near the sea"
_SENTENCE = re.compile(r"[;!?\n]|\.(?!\d)")


def _any(*lists: str) -> str:
    return rf"(?<!\w)(?:{'|'.join(w for words in lists for w in words.split(', '))})(?!\w)"


def _words(*lists: str) -> re.Pattern[str]:
    return re.compile(_any(*lists))


# In English, then in Welsh, Gaelic and Irish without their accents
_HOME = _words(
    "houses?, homes?, flats?, place, property, properties, apartments?, bungalows?, terraces?",
    "semi, detached, cottages?, maisonettes?, studio, townhouses?, beds?, bedrooms?, bedders?",
    "somewhere, something, anywhere",
    "ty, dy, tai, cartref, gartref, fflat, taigh, taighean, dachaigh, teach, ti, tithe, arasan",
)
_BUDGET = _words(
    "budgets?, price range, price limit, upper limit, ceiling",
    "(?:max|maximum|limit|top price)(?: is|'s)",
    "most (?:we|i) can",
    "cyllideb, gyllideb, buidseat, bhuidseat, buisead, bhuisead",
)
_BUY = _words(
    "buy, buying, buyers?, purchase, purchasing, purchasers?, spend, spending",
    "afford to pay, afford",
    "(?:can|could|will|would|we'd|i'd|willing to|able to|happy to|prepared to|want to|like to) "
    "(?:only )?(?:pay|go (?:up )?to|stretch to)",
    "prynu, brynu, gwario, wario, fforddio, talu, dalu",
    "ceannach, cheannach, cosg, chosg, caitheamh, chaitheamh, paigheadh, phaigheadh, ioc",
)
_RENT = _words(
    "rent, renting, rental, to let, tenants?, pcm",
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
# The most that somebody will pay: said right before the amount, or right after it
_LIMIT = re.compile(
    _any(
        "up to, under, below, less than, no more than, not more than, at most, at the most",
        "max(?:imum)?(?: of)?, limit(?: of| is)?, no higher than",
        "hyd at, dan, llai na, dim mwy na, uchafswm(?: o)?, suas gu, nas lugha na, fo",
        "suas le, faoi, nios lu na, ar a mhead",
    )
    + r"[\s:]*(?:(?:about|around|the|a|is|be|price|rent|budget) +)*#"
    r"|#[\s-]*(?:(?:is|as|the|our|my|an?|absolute|per|month|pcm) +)*"
    + _any(
        "max, maximum, tops, limit, or less, or under, or below, or lower, at most",
        "at the (?:very )?most, ar y mwyaf, ar a mhead",
    )
)
# "At least £300,000", "more than": a limit only if turned round ("no more than")
_LOWER = re.compile(
    r"\b(?:at least|more than|over|above|from|minimum(?: of)?|upwards of|o leiaf|mwy na|co-dhiu"
    r"|barrachd air|ar a laghad|nios mo na)[\s:]*(?:about |around )?$"
)
_OR_MORE = re.compile(
    r"^\s?(?:\+(?!\s?[£\d])|or (?:more|above|over|higher)|and (?:up|over|above)|up\b|upwards"
    r"|plus\b(?!\s?[£\d])|minimum|at least|o leiaf|ar a laghad)"
)
_NOT = re.compile(
    r"n't\b|\b(?:no|not|nothing|never|cannot|cant|dont|wont|without|dim|nid|chan|cha|ni|nil)\b"
)
# "It was £350,000", "not £350,000 but", and what takes the place of an earlier amount
_GONE = re.compile(r"\b(?:instead of|rather than|used to be|was|were|not) ?(?:about |around )?$")
_NOW = re.compile(r"\b(?:now|actually|instead)\b")
_CORRECTED = re.compile(
    r"\b(?:(?:make|call) (?:it|that)|sorry|i mean(?:t)?|or rather|correction|wait|no|more like"
    r"|(?:now|actually)"
    r"(?: (?:it's|its|it is|is))?|(?:it's|its|it is) (?:now|actually))"
    r"[\s,:]*(?:(?:more like|about|around|say) )?$"
)
# "Could be £320k at a push" is what they would rather not pay
_AT_A_PUSH = re.compile(
    r"\bat a (?:push|stretch|pinch)\b|\bif (?:we|i) (?:have|had|really|must|need)\b|\bif need be\b"
    r"|\b(?:maybe|perhaps|possibly|might|could)\b|\bstretch\b|\bfor the right\b"
)
# What is, and is no wish: "our house is £300,000", "we have a £300,000 house", "I rent for £900"
_A_FACT = re.compile(
    r"\b(?:our|my|ein|fy) (?:(?:old|current|own|present) )*(?:house|home|flat|place|property"
    r"|apartment|bungalow|cottage|terrace|ty)\b(?! (?:budget|hunt))"
    r"|\b(?:is|are|was|were|'s|mae|tha|ta)\s+"
    r"(?:(?:only|now|just|about|around|up|to|under|below|for|at) +)*#"
    r"|\b(?:have|got|own|with) an? #|\b(?:i|we) rent\b|\b(?:my|our) rent\b"
    r"|\brenting (?:[a-z]+ ){0,3}(?:at|for) #|\brent(?:ing)? now\b"
)
# Where the home is to be. It can be told in any words, and says nothing of the amount
_A_PLACE = re.compile(  # in the text as it was written
    r"\b(?:[Ii]n|[Nn]ear|[Aa]round|round|outside|to|from|towards|yn|yng|ger|ann an|ann am|i)\s+"
    r"(?:the )?[A-Z][\w'’-]+(?:[ -](?:upon |on |of |the )?[A-Z][\w'’-]+)*"
)
_NEAR = (
    r"\b(?:near|close to|next to|beside|not far from|within|by|with|ger|wrth|faisg|in aice|cois)\b"
)
_WHERE = re.compile(
    rf"(?P<said>#[^#]*?)(?:{_NEAR}|\bsomewhere\b).*"  # "£300,000 max near a park with ducks"
    rf"|{_NEAR}(?! an? #| #)[^#]*?(?=\b(?:for|at|of|around|about|between) #|{_LIMIT.pattern}|#)"
)
_IN_LEEDS = re.compile(  # with no capital
    r"\b(?P<what>houses?|homes?|flats?|buy|buying|rent|renting|live|living|somewhere) in "
    r"(?!an? |the |our |my )(?:(?!for |at |under |up |below |max|about |around )[a-z'-]+ ?){1,2}"
)
_BILLS = re.compile(r"\b(?:incl(?:uding|uded)?\.?|plus|before) (?:all )?bills\b|\bbills incl\w*")
_AS_ONE = re.compile(
    r"\bin the region of\b|\bin (?:total|all|cash|the bank|hand)\b|\bup north\b|\ball in\b"
    r"|\bor (?:so|thereabouts)\b|\bon my own\b|\b(?:on|in) (?=rent\b)"
    r"|\bin (?:an?|the) (?:[a-z]+ ){0,2}(?:town|village|city|area|suburbs?|country(?:side)?|north"
    r"|south|east|west)\b(?! (?:of|with|under|below|up to))"
)
_ON_A_HOME = re.compile(
    rf"(?<=#)([^#]*?)\bon (?=(?:an?|the|our|my) (?:[a-z-]+ ){{0,3}}{_HOME.pattern})"
)

# The other words of a clause that is about a home and its price
_KNOWN = frozenset(
    "a an the it its s ll d re m ve t im ive we i us me our my is are be to for of at or so about"
    " around between from roughly approx approximately circa ca say have has got had with would"
    " like can could will able willing happy prepared ready only just ish max maximum absolute"
    " total overall altogether together joint both ideally preferably probably hopefully please"
    " now actually instead maybe perhaps possibly might mark figure amount number pounds pound"
    " quid gbp sterling new first next one two three four five six st time all looking look want"
    " wants wanting need needs seeking after hunting hoping hope"
    # What a home is like, and who looks for one
    " build builds starter family forever retirement period victorian modern nice decent good"
    " right cheap affordable small smaller big bigger large larger double little lovely own cash"
    " outright enough borrow stretch stay keep think move moving back go most limit top tops range"
    " upper price prices typical average couple retired student professional professionals"
    " downsizing upsizing retiring downsizers relocating gone raised increased was full year"
    " spring summer autumn winter soon per month monthly mo pcm pm p town village city area areas"
    " suburb countryside country coast sea north south east west"
    # Welsh, Gaelic, Irish
    " o am ar yn i ni n y yr mae gennym gen gennyf fi rydyn rydym rwy rwyf ein fy tua oddeutu"
    " rhwng hoffwn hoffem gallwn gallaf gallu newydd cyntaf mis eisiau chwilio"
    " airson air an aig againn agam tha sinn mi bu leinn leam mu timcheall eadar chan eil"
    " urrainn dhuinn dhomh ur toil sireadh lorg mios mhios sa"
    " le haghaidh ag ta linn liom ba mhaith thart idir nua mhi".split()
)
# Of a home where one is named: "a new bathroom, £40,000" is a cost of its own
_OF_A_HOME = frozenset("garden gardens parking driveway bathroom bathrooms balcony".split())
_TURNED = frozenset(
    "no not nothing never cannot cant dont wont without don won wouldn couldn shouldn"
    " more than over above rather going paying anything mwy na barrachd".split()
)
# "£300,000" with no word of a budget beside it is none where its sentence speaks of these
# What else an amount may be, by the words of its sentence. What somebody has or earns: of one that
# nothing is said of
_HAVE = _words(
    r"salary, salaries, wages?, earn\w*, income, incomes, job, work, bonus, pension, deposit",
    r"sav\w+, inherit\w*, lottery, won, win, settlement, payout, redundan\w+, sold, sell, selling",
    "sale, worth, valued?, i own, we own, owned, owe, equity, mortgage, debts?, loans?, bought",
    r"paid, costs?, went, neighbours?, next door, friends?, insur\w+, tax, currently, raised",
    "cyflog, ennill, incwm, blaendal, cynilion, morgais, gwerthu, werth, swydd",
    "tuarastal, cosnadh, tasgadh, morgaids, reic, luach, obair",
    "ioncam, earlais, coigilteas, morgaiste, diol, fiu, post",
)
# What else they pay for: of a limit too
_OTHER = _words(
    r"extension, kitchen, bathroom, renovat\w+, refurb\w*, repairs?, works, roof, wedding, van",
    "boat, business, shop, company, firm, charity, project, council, turnover",
)
# What costs less than a home does: of what they pay by the month, and of any small amount
_SMALL_COSTS = _words(
    r"nursery, nurseries, childcare, child care, fees?, heating, energy, bills?, commut\w*, cars?",
    "travel, trains?, bus, parking, petrol, food, groceries, gym, clubs?, lessons?, holidays?",
    "care home, loans?, mortgage, tax, insurance",
)


def _plain(text: str) -> str:
    """In small letters, without accents and the names of places, one character for one."""
    text = _A_PLACE.sub(lambda m: " " * len(m[0]), text)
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


def _of_a_home(clause: str) -> str | None:
    """``clause`` without where the home is to be, if all that is left are words that people say
    of a home and its price."""
    near = _WHERE.sub(lambda m: m["said"] or " ", _AS_ONE.sub(" ", " ".join(clause.split())))
    near = _IN_LEEDS.sub(r"\g<what> ", near)
    near = " ".join(_ON_A_HOME.sub(r"\1for ", near).split())
    if _RENT.search(near) or _A_MONTH.search(near):
        near = _BILLS.sub(" ", near)
    left = near
    for known in (_LIMIT, _BUY, _BUDGET, _RENT, _HOME, _A_MONTH):
        left = known.sub(" ", left)
    lead = near.partition("#")[0]
    known = _KNOWN | (_OF_A_HOME if _HOME.search(near) or _BUY.search(near) else set())
    known |= _TURNED if _LOWER.search(lead) and _NOT.search(lead) else set()
    return near if known.issuperset(re.findall(r"[a-z]+", left)) else None


class _Amount(NamedTuple):
    start: int  # of a range, where its lower end starts
    end: int
    value: float
    pounds: bool  # said to be, with a sign or a word
    ranged: bool
    low: int  # no word before this is about it, for another amount stands there
    high: int


def _amounts(text: str) -> Iterator[_Amount]:
    """Every amount of ``text`` that is in no other money. A range is one, its upper end."""
    found = list(_AMOUNT.finditer(text))
    for i, m in enumerate(found):
        before = found[i - 1] if i else None
        after = found[i + 1] if i + 1 < len(found) else None
        if after and _RANGE.fullmatch(text, m.end(), after.start()):
            continue
        ranged = before and _RANGE.fullmatch(text, before.end(), m.start())
        sign = m["sign"] or (before["sign"] if ranged else None)
        rest = text[m.end() : m.end() + 12]
        pounds = sign in ("£", "gbp") or m["times"] == "grand" or bool(_POUNDS.match(rest))
        if not pounds and (sign or _FOREIGN.match(rest)):
            continue
        dash = _DASH.search(text, m.end())
        ends = [m.start() for m in (after, dash) if m]
        yield _Amount(
            before.start() if ranged else m.start(), m.end(),
            float(re.sub("[, ]", "", m["number"])) * _TIMES.get(m["times"], 1),
            pounds, bool(ranged),
            before.end() if before and not ranged else 0, min(ends, default=len(text)),
        )  # fmt: skip


def _what_of(
    near: str, value: float, limited: bool, sentence: str, beside: str
) -> tuple[str, bool] | None:
    """The measure that an amount is a budget of, by the words of its clause, and whether they
    say so by themselves. ``limited``: it is the most that they will pay; ``beside``: the clause
    before it."""
    budget, buy, rent, home = (w.search(near) for w in (_BUDGET, _BUY, _RENT, _HOME))
    spoken_of = _BILLS.sub(" ", sentence)
    has, other, small = (w.search(spoken_of) for w in (_HAVE, _OTHER, _SMALL_COSTS))
    known = _of_a_home(f"{beside} #")
    monthly = _A_MONTH.search(near)
    low, high = RANGES[PRIVATE_RENT]
    if low <= value <= high:
        # "Renting, 2 bed, up to £1,100 a month": by the words before it
        renting = _RENT.search(f"{beside} {sentence}" if known else beside[-12:])
        by_the_month = monthly and not (other or small) and (budget or buy or renting)
        by_name = rent and (monthly or limited or budget or not (has or other or small))
        return (PRIVATE_RENT, True) if by_name or by_the_month else None
    low, high = RANGES[HOUSE_PRICE]
    if not low <= value <= high or monthly or rent:
        return None
    # "First time buyer, max £140k"
    named = (
        home or (buy and "buy" in buy[0]) or _HOME.search(known or "") or _BUY.search(known or "")
    )
    if budget or buy:
        return (HOUSE_PRICE, True) if named or value >= SOME_HOME else None
    if other or (has and not limited) or (value < SURELY_A_HOME and (small or not named)):
        return None
    if home or limited:
        return HOUSE_PRICE, True
    # "I have £150k and my partner has £120k": of two that nothing is said of, neither
    alone = not any(a["sign"] or a["times"] for a in _AMOUNT.finditer(sentence.replace("#", "")))
    return (HOUSE_PRICE, False) if alone else None


def budget_in(description: str) -> list[Condition]:
    """The limit that ``description`` sets on what a home costs: the highest amount named as one,
    or the one that corrects it. A price to buy goes before a rent: who can do either wants no
    list that is held to both, and who rents now and will buy none held to the rent."""
    text = _plain(description[:2_000])
    found: dict[tuple[str, bool], float] = {}
    last = None  # what the amount before was a budget of, though they have another now
    for a in _amounts(text):
        lead, rest = text[max(a.low, a.start - 40) : a.start], text[a.end : a.end + 12]
        clause = " ".join(_around(text, a.start, a.end, _CLAUSE, a.low, a.high).split())
        if _NOT_A_MONTH.search(clause) or _OR_MORE.match(rest):
            continue
        if last and _CORRECTED.search(lead) and _of_a_home(clause[clause.index("#") :]):
            if RANGES[last[0]][0] <= a.value <= RANGES[last[0]][1]:
                found[last] = a.value
            continue
        near = _of_a_home(clause)
        if not near or (_A_FACT.search(clause) and not _BUDGET.search(near)):
            continue
        if not a.pounds and (
            _AWAY.match(rest)
            or _ITS_SIZE.search(clause)
            or not any(w.search(near) for w in (_BUY, _BUDGET, _RENT))
        ):
            continue
        lower = _LOWER.search(lead) and not a.ranged  # "from £280,000 to £320,000"
        turned = _NOT.search(clause)
        limited = bool((lower and turned) or _LIMIT.search(near))
        if lower and not turned:
            continue
        sentence = _around(text, a.start, a.end, _SENTENCE, 0, len(text))
        stops = [c.start() for c in _CLAUSE.finditer(text, a.low, a.start)]
        beside = _around(text, stops[-1], stops[-1], _CLAUSE, 0, a.start) if stops else "#"
        what = _what_of(near, a.value, limited, sentence, beside[: beside.index("#")])
        last = what or last
        if not what or _GONE.search(lead) or (turned and not limited):
            continue
        hedged = _AT_A_PUSH.search(_around(text, a.start, a.end, _SENTENCE, a.low, a.high))
        if what not in found or _NOW.search(near):
            found[what] = a.value
        elif not hedged:
            found[what] = max(a.value, found[what])
    order = [(HOUSE_PRICE, True), (PRIVATE_RENT, True), (HOUSE_PRICE, False)]
    return [Condition(measure=w[0], at_most=found[w]) for w in order if w in found][:1]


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
