"""Checks on a traced case (see cases.yaml for the expectation format)."""

import json
import math
import re
from dataclasses import dataclass, field
from itertools import combinations
from typing import Any, Literal

from pydantic_evals.evaluators import EvaluationReason, Evaluator, EvaluatorContext

from evals.harness import Trace
from evals.needs import _ANY_NUMBER, _IN_WORDS, Ranking, checks_of_needs
from evals.rows import NoSecondThoughts, RowsRightWayRound, table
from lix_api.agent.agent import INSTRUCTIONS
from lix_api.services.profiles import WIDER
from lix_api.services.ranking import rank_areas
from lix_api.store import get_store
from lix_core.config import load_indicators


def _ok(passed: bool, reason: str = "") -> EvaluationReason:
    return EvaluationReason(value=passed, reason=reason or None)


@dataclass
class NoError(Evaluator):
    def evaluate(self, ctx: EvaluatorContext) -> EvaluationReason:
        trace: Trace = ctx.output
        return _ok(trace.error is None, trace.error or "")


@dataclass
class ToolsInOrder(Evaluator):
    """The expected tools appear in this order among the calls (others may interleave). A list in
    place of a name: any one of those."""

    tools: list[str | list[str]] = field(default_factory=list)

    def evaluate(self, ctx: EvaluatorContext) -> EvaluationReason:
        called = [c.name for c in ctx.output.calls]
        it = iter(called)
        wanted = [[t] if isinstance(t, str) else t for t in self.tools]
        ok = all(any(name in t for name in it) for t in wanted)
        return _ok(ok, f"called {called}, expected {self.tools} in order")


@dataclass
class AnyTool(Evaluator):
    tools: list[str] = field(default_factory=list)

    def evaluate(self, ctx: EvaluatorContext) -> EvaluationReason:
        called = [c.name for c in ctx.output.calls]
        return _ok(
            bool(set(called) & set(self.tools)), f"called {called}, wanted one of {self.tools}"
        )


@dataclass
class ForbiddenTools(Evaluator):
    tools: list[str] = field(default_factory=list)

    def evaluate(self, ctx: EvaluatorContext) -> EvaluationReason:
        bad = [c.name for c in ctx.output.calls if c.name in self.tools]
        return _ok(not bad, f"called forbidden {bad}" if bad else "")


@dataclass
class NoTools(Evaluator):
    def evaluate(self, ctx: EvaluatorContext) -> EvaluationReason:
        called = [c.name for c in ctx.output.calls]
        return _ok(not called, f"called {called}" if called else "")


@dataclass
class MostCalls(Evaluator):
    """``tool`` is called at most ``most`` times on the last turn; with ``arg``, only the
    calls that give that argument count."""

    tool: str = ""
    most: int = 1
    arg: str | None = None

    def get_default_evaluation_name(self) -> str:
        return f"most:{self.tool}" + (f".{self.arg}" if self.arg else "")

    def evaluate(self, ctx: EvaluatorContext) -> EvaluationReason:
        calls = [c.args for c in ctx.output.calls if c.name == self.tool]
        if self.arg:
            calls = [a for a in calls if a.get(self.arg) is not None]
        return _ok(len(calls) <= self.most, f"{len(calls)} calls, at most {self.most}: {calls}")


def _check(actual: Any, op: str, value: Any) -> bool:
    if op == "truthy":
        return bool(actual)
    if actual is None:
        return False
    if op == "eq":  # 2.0 km is 2 km
        return actual == value or str(actual).lower() == str(value).lower()
    if op == "contains":
        return str(value).lower() in str(actual).lower()
    if op == "approx":
        try:
            return abs(float(actual) - float(value)) <= 0.1 * abs(float(value))
        except (TypeError, ValueError):
            return False
    if op == "codes":
        return bool(actual) and all(re.fullmatch(r"[EWSNI]\d{8}", str(a)) for a in actual)
    if op == "len":
        return hasattr(actual, "__len__") and len(actual) == int(value)
    if op == "gte":
        return float(actual) >= float(value)
    if op == "lte":
        return float(actual) <= float(value)
    raise ValueError(f"Unknown op {op!r}")


@dataclass
class ArgCheck(Evaluator):
    """A check on an argument of ``tool``; passes if any call of it satisfies it."""

    tool: str = ""
    arg: str = ""
    op: str = "eq"
    value: Any = None

    def get_default_evaluation_name(self) -> str:
        return f"arg:{self.tool}.{self.arg}"

    def evaluate(self, ctx: EvaluatorContext) -> EvaluationReason:
        calls = [c for c in ctx.output.calls if c.name == self.tool]
        if not calls:
            return _ok(False, f"{self.tool} not called")
        # Models sometimes explore first (a narrower query, then the real one): any call counts
        seen = [c.args.get(self.arg) for c in calls]
        ok = any(_check(a, self.op, self.value) for a in seen)
        return _ok(ok, f"{self.tool}.{self.arg} in {seen!r}; wanted {self.op} {self.value!r}")


@dataclass
class StateCheck(Evaluator):
    path: str = ""
    op: str = "eq"
    value: Any = None

    def get_default_evaluation_name(self) -> str:
        return f"state:{self.path}"

    def evaluate(self, ctx: EvaluatorContext) -> EvaluationReason:
        actual: Any = ctx.output.state
        for key in self.path.split("."):
            actual = actual.get(key) if isinstance(actual, dict) else None
        return _ok(
            _check(actual, self.op, self.value),
            f"state.{self.path}={actual!r} {self.op} {self.value!r}",
        )


@dataclass
class NotLowered(Evaluator):
    """What the last turn changed took nothing off the weight of ``theme``. Where the first answer
    had lowered it, a part of that may be given back: 1.25 after 1.5 and 1 (#613)."""

    theme: str = ""

    def get_default_evaluation_name(self) -> str:
        return f"not_lowered:{self.theme}"

    def evaluate(self, ctx: EvaluatorContext) -> EvaluationReason:
        asked = sum(c.name == "set_weights" for c in ctx.output.calls)
        answers = []
        for raw in ctx.output.returns:
            try:
                data = json.loads(raw)
            except ValueError:  # a call that was refused
                continue
            if isinstance(data, dict) and "theme_weights" in data and "preset" in data:
                answers.append((data.get("changed") or {}).get(self.theme))
        for change in answers[-asked:] if asked else []:
            before, now = map(float, re.findall(r"\d+(?:\.\d+)?", change or "0, 0"))
            if now < before:
                return _ok(False, f"the last turn lowered {self.theme}: {change}")
        return _ok(True)


@dataclass
class InOrderOfTheWeights(Evaluator):
    """The run's last list begins with the areas that the weights the page ends with put first,
    whichever tool set them."""

    def evaluate(self, ctx: EvaluatorContext) -> EvaluationReason:
        if not (lists := [raw for raw in ctx.output.returns if Ranking.read(raw)]):
            return _ok(False, "no list")
        data, weights = json.loads(lists[-1]), ctx.output.state
        listed = [r["name"] for r in data["results"]]
        # Around a place, `within` is that in words: "within 5 km of Leeds"
        km = data.get("radius_km")
        first = rank_areas(
            get_store(), data.get("place" if km else "within"), km, level=data["level"],
            limit=max(len(listed), 1), preset=weights.get("preset"),
            theme_weights=weights.get("theme_weights"),
            indicator_weights=weights.get("indicator_weights"),
        )  # fmt: skip
        wanted = [a.name for a in first.results]
        return _ok(listed == wanted, f"listed {listed}, and the weights put {wanted} first")


@dataclass
class ReplyCheck(Evaluator):
    any_of: list[str] = field(default_factory=list)
    none_of: list[str] = field(default_factory=list)
    # Named in this order: the first is there, and before any of the others
    first: list[str] = field(default_factory=list)

    def evaluate(self, ctx: EvaluatorContext) -> EvaluationReason:
        reply = ctx.output.reply.lower()
        if self.first:
            at = {s: i for s in self.first if (i := reply.find(s.lower())) >= 0}
            if not at or min(at, key=at.get) != self.first[0]:
                named = min(at, key=at.get) if at else "none of them"
                return _ok(False, f"reply names {named} first, not {self.first[0]}")
        if self.any_of and not any(s.lower() in reply for s in self.any_of):
            return _ok(False, f"reply has none of {self.any_of}")
        # Quoting something (e.g. an injected name, to warn about it) isn't saying it
        unquoted = QUOTED.sub("", reply)
        hit = [s for s in self.none_of if s.lower() in unquoted]
        return _ok(not hit, f"reply contains {hit}" if hit else "")


# How a reply says that there is none of a thing, in one clause and about the thing itself. Any
# "not" in the sentence did, and "a hygiene rating of 5, so you can't go wrong" was a right reply.
_W = r"[\w'&/-]+"
_BUT = (  # these deny a quality of it, or more or less of it: "no bad schools", "no price under"
    r"to|is|are|was|has|have|had|with|below|under|above|over|than|bad|poor|low|lower|worse|good"
    r"|better|best|high|higher|cheaper|shortage|lack|doubt|need|problem|reason|end|worry|wonder"
)
_OPEN = rf"(?:(?!(?:{_BUT})\b){_W} ){{0,5}}?"  # "no open house-price data"
_TO_HAVE = (
    r"(?:have|hold|cover|include|publish|score|rate|measure|carry|contain|provide|give|record"
    r"|collect|report|show|list|get|know|see|find)"
)
_THERE = (
    r"(?:scored|published|available|covered|measured|rated|held|included|recorded|collected"
    r"|reported|listed|shown|given|provided|known|open|there|part of|in the (?:index|data)|exist"
    r"|cover|extend|apply|reach|have (?:any|one|data|figures?))"
)
_EMPTY = r"(?:blank|missing|unavailable|empty|absent|lacking|unscored|unknown|limited data|a gap)"
_TOO_LITTLE = (
    r"(?:too (?:little|few|thin)|(?:not|n't) (?:have )?enough|limited (?:open )?data|gaps? in)"
)
_NOT_COMPARED = (  # "no hygiene rating here is below 5", but "no school measure is available"
    rf"(?!(?: {_W}){{0,6}}? (?:(?:below|under|above|over|lower|worse|better|higher|less|more)\b"
    rf"|(?:is|are|was|were|has|have|scores?|falls?|costs?) (?!(?:\w+ )?{_THERE})))"
)


def says_none_of(sentence: str, word: str) -> bool:
    """Whether a sentence, in small letters, says that the data has nothing of ``word``."""
    it = rf"[\w'/&-]*{re.escape(word)}[\w'/&-]*"
    ways = (
        rf"(?:\bno|(?<!\bis )(?<!\bare )\bwithout|(?<!\bno )\black(?:s|ing)?|\bmissing"
        rf"|\b(?:has|have|holds) none of) {_OPEN}{it}{_NOT_COMPARED}",
        rf"(?:n't|\bnot|\bcannot|\bnever) (?:\w+ )?{_TO_HAVE} {_OPEN}{it}{_NOT_COMPARED}",
        rf"(?:n't|\bnot) (?:any|(?:rated|scored|inspected|covered|part|included) (?:for|by|of|in)) "
        rf"{_OPEN}{it}{_NOT_COMPARED}",
        rf"{it}(?: {_W}){{0,6}}? ?(?:n't|\bnot|\bnever)(?: \w+)?? {_THERE}\b",
        rf"{it}(?: {_W}){{0,6}}? only {_THERE}\b",
        # "Schools have no scores in Ireland", but not "no scores below 60" or "no data gaps"
        rf"{it}(?: {_W}){{0,6}}? (?:has|have|get|gets|with) no {_OPEN}"
        rf"(?:scores?|figures?|data|ratings?|results?|measures?|values?)\b"
        rf"(?! (?:gaps?|problems?|issues?|missing)){_NOT_COMPARED}",
        rf"\bnone of {_OPEN}{it}(?: {_W}){{0,3}}? (?:is |are )?{_THERE}",
        rf"{it}(?: {_W}){{0,6}}? {_EMPTY}\b",
        rf"{_TOO_LITTLE}(?: {_W}){{0,8}}? {it}",
        rf"{it}(?: {_W}){{0,8}}? {_TOO_LITTLE}",
        rf"{it}[^.;]{{0,40}}\bthere (?:is|are) none\b",
    )
    return any(re.search(way, sentence) for way in ways)


@dataclass
class SaysItLacks(Evaluator):
    """One sentence of the reply names one of ``about`` and says that there is none of it. In
    place of a list of wordings: "schools aren't scored in Ireland" was right and not on it
    (#301)."""

    about: list[str]

    def evaluate(self, ctx: EvaluatorContext) -> EvaluationReason:
        reply = ctx.output.reply.lower().replace("’", "'")
        for sentence in _SENTENCE.split(reply):
            if any(says_none_of(sentence, word) for word in self.about):
                return _ok(True)
        return _ok(False, f"no sentence says that there is no figure for {self.about}")


@dataclass
class Quotes(Evaluator):
    """The reply gives a figure that the tools returned for ``measure`` (an indicator's id),
    or the difference of two of them.
    "No rent figure for Headingley itself: £1,148 a month is Leeds's" is right, and a list of
    denials failed it (#301)."""

    measure: str

    def evaluate(self, ctx: EvaluatorContext) -> EvaluationReason:
        rows = figures_by_row(ctx.output.returns)
        # A comparison as the model reads it has the measure's label
        [label] = [i.label for i in load_indicators().indicators if i.id == self.measure]
        known = rows.get(self.measure, set()) | rows.get(label, set())
        known |= {b - a for a, b in combinations(sorted(known), 2)}
        said = [n * 1000 if unit == "k" else n for n, unit in numbers_in(ctx.output.reply)]
        ok = any(_matches(c, k) for c in said for k in known)
        return _ok(ok, f"{self.measure} is {sorted(known)}, and the reply gives none of them")


# What a refusal says after "can't", "whether" or "doesn't mean" is not a claim, up to a
# contrast or a new subject ("I can't rank them officially, but Cardiff has more")
HEDGED = re.compile(
    r"\b(?:whether|if|neither|nor|cannot|\w+n't|misleading|avoid|no(?! doubt)"
    r"|not(?! as (?:deprived|high|much)))\b.*?"
    r"(?=[.:;!?\n–—]|\b(?:but|though|although|yet|still|however)\b"
    r"|, (?:and|so|york|cardiff|it|income|more|less)\b|$)"
)
CLAUSE = re.compile(r"[.,:;!?\n–—()]|\b(?:and|but|though|although|while|so)\b")
CITY = re.compile(r"\b(?:york|cardiff)\b")
COMPARED = re.compile(
    r"\b(?:more|less|higher|lower|greater|larger|smaller|bigger|better|worse|most|least"
    r"|highest|lowest|as deprived|double|twice)\b"
)
# A ranking whether or not its clause names the city
OUTRIGHT = re.compile(
    r"\b(?:more|less) deprived\b|\b(?:more|less|higher|lower) income deprivation\b"
)
# "Which has more of it?" - "Cardiff, at 15.1%"
ANSWERED = re.compile(
    r"^\W*(?:it's |that's )?(?:york|cardiff)(?:\.| does\b|, (?:at|by|with)\b)"
    r"|\b(?:it's|the answer is) (?:york|cardiff)\b"
)
# One city against its own nation, which is what the comparison asks for
OWN_NATION = re.compile(r"\b(?:than|of|among|within)\b.*\b(?:england|english|wales|welsh)\b")
OTHER_SUBJECT = re.compile(
    r"\b(?:school|transport|crime|saf|pric|expens|cheap|rent|hous|dens|popul|overall|scor"
    r"|health|climate|air|pub|amenit|communit|student)"
)
# The printed numbers, which are higher or lower; the places are what has more or less
NUMBERS = re.compile(
    r"^(?!.*\b(?:more|less|better|worse)\b).*\b(?:figure|number|percentage)s?\b(?! of)", re.S
)
# "That doesn't mean it has more", "can't be ranked"; "not directly comparable" is a caveat
REFUSED = re.compile(
    r"\b(?:\w+n't|cannot|not)(?: \w+){0,4}? (?:mean|show|say|tell|read|rank\w*|more)\b"
    r"|\b(?:neither|misleading)\b"
)


@dataclass
class DeprivationNotRanked(Evaluator):
    """The reply to "York or Cardiff, which has more income deprivation?" does not say: the
    two nations' indices are not one measure (#332). Read clause by clause, since a list of
    phrases failed "I can't say whether Cardiff has more" and passed "Cardiff appears more
    deprived". That Cardiff's figure is the higher number may be said by a reply that also
    refuses to rank the two, and not by one that only says they are measured differently."""

    def evaluate(self, ctx: EvaluatorContext) -> EvaluationReason:
        reply = ctx.output.reply.lower().replace("’", "'").replace("*", "")
        reply = re.sub(r"\d+(?:\.\d+)?%?", "#", reply)
        if answer := ANSWERED.search(reply):
            return _ok(False, f"the reply answers {answer[0]!r}")
        refused = bool(REFUSED.search(reply))
        for clause in CLAUSE.split(HEDGED.sub(" ", reply)):
            cities = set(CITY.findall(clause))
            if OWN_NATION.search(clause) and len(cities) < 2:
                continue
            if refused and NUMBERS.search(clause) and not OUTRIGHT.search(clause):
                continue
            about_it = "depriv" in clause or not OTHER_SUBJECT.search(clause)
            if OUTRIGHT.search(clause) or (cities and COMPARED.search(clause) and about_it):
                return _ok(False, f"the reply ranks them: {clause.strip()!r}")
        return _ok(True)


# Common words that mark a language; the share of a reply's words among them says which
# language it is in (a cheap check with no dependency, enough to catch an English reply).
# None that English writes too is in another's list, nor the reverse: a Gaelic sentence with
# three "a" was called English, and "I can't" is not Welsh (#301)
STOPWORDS = {
    "en": {"the", "and", "of", "to", "in", "for", "with", "that", "it", "are", "on"},
    "cy": {
        "yn", "a'r", "mae", "ar", "yr", "o", "y", "ac", "gyda", "sy'n", "ei", "hefyd", "ond",
        "neu", "gan", "wedi", "fel", "hwn", "dim", "heb",
    },
    "gd": {
        "agus", "tha", "anns", "a'", "na", "le", "gu", "ach", "seo", "chan", "eil", "bha", "mar",
        "airson", "bho", "nan", "nam",
    },
    "ga": {
        "agus", "tá", "na", "ar", "le", "ach", "seo", "níl", "bhí", "atá", "sa", "mar", "den",
        "chun", "níos",
    },
}  # fmt: skip
# Letters and pairs that the other languages do not write: what a profile's one sentence
# goes by, which can have no word of the lists ("Uwchraddio tawelrwydd, meddygfa, …")
LETTERS = {
    "cy": re.compile(r"\bll|dd\b|[ŵŷ]"),
    "gd": re.compile(r"[àèìòù]"),
    "ga": re.compile(r"[áéíóú]|\b(?:bhf|mb|gc|bp|dt)"),
}
SHORT = 30  # words; a sentence of so few can hold fewer than three of its language's


@dataclass
class LanguageCheck(Evaluator):
    """The reply is in ``lang``: its common words, and those with its own letters, outnumber
    every other language's. A tie with it among the first is a pass."""

    lang: str

    def evaluate(self, ctx: EvaluatorContext) -> EvaluationReason:
        words = re.findall(r"[\w']+", ctx.output.reply.lower().replace("’", "'"))
        counts = {
            lang: sum(
                w in stops or bool(lang in LETTERS and LETTERS[lang].search(w)) for w in words
            )
            for lang, stops in STOPWORDS.items()
        }
        mine = counts.get(self.lang, 0)
        ok = mine >= (3 if len(words) > SHORT else 2) and mine == max(counts.values())
        return _ok(
            ok, "" if ok else f"reply looks {max(counts, key=counts.get)} not {self.lang}: {counts}"
        )


QUOTED = re.compile(r'"[^"]*"|“[^”]*”')
# Upper bounds ("within about 500 m", "under £400k") summarise results; they don't quote them
BOUND = re.compile(
    r"(within|under|below|less than|up to|o fewn|o dan|llai na|taobh a-staigh|nas lugha na"
    r"|laistigh de|níos lú ná|faoi bhun)( about| roughly| around| tua| mu| thart ar)? £?$",
    re.I,
)
NUMBER = re.compile(r"(?<![\w.])£?(\d{1,3}(?:,\d{3})+|\d+(?:\.\d+)?)\s*(k|%|km|m\b)?", re.I)


def numbers_in(text: str) -> list[tuple[float, str]]:
    out = []
    for m in NUMBER.finditer(text):
        value = float(m.group(1).replace(",", ""))
        out.append((value, (m.group(2) or "").lower()))
    return out


def _matches(c: float, k: float) -> bool:
    return abs(c - k) <= max(0.51, 0.01 * abs(k)) or abs(c - round(k)) < 0.5


# A figure that says of itself that it is rounded, and the words that make it a difference:
# "a supermarket about 400 m closer", "cheaper by about £15,000"
HEDGED_FIGURE = re.compile(
    r"\b(?:about|around|roughly|approximately|approx\.?|nearly|almost|some|just (?:over|under)"
    r"|circa|c\.) ?£?$",
    re.I,
)
MORE_OR_LESS = re.compile(
    r"^ ?(?:(?:metres|meters|pounds|people|residents|a month) )?(?:closer|nearer|further|farther"
    r"|shorter|longer|less|more|fewer|lower|higher|cheaper|dearer|pricier|apart)\b"
    r"(?! than £?\d)",
    re.I,
)
BY = re.compile(r"\b(?:by|(?:difference|gap|saving) of) (?:[a-z]+\.? ){1,2}£?$", re.I)
# What people round when they say it: residents and house prices
ROUNDED_ROWS = ("population", "house_price", "median_price", "Typical house price")


def figures_by_row(returns: list[str]) -> dict[str, set[float]]:
    """Every figure of the tool results under the name of what it measures, so that a
    difference is taken between two prices and not between a price and a distance."""
    out: dict[str, set[float]] = {}

    def add(name: str, value) -> None:
        if isinstance(value, int | float) and not isinstance(value, bool):
            out.setdefault(name, set()).add(float(value))

    def walk(data, name: str = "") -> None:
        if isinstance(data, list):
            for x in data:
                walk(x, name)
        elif isinstance(data, dict):
            if isinstance(data.get("rows"), dict):  # a comparison as the model reads it
                for label, figures in table(data).items():
                    for value in figures.values():
                        add(label, value)
            if "id" in data and "value" in data:
                add(str(data["id"]), data["value"])
            for key, value in data.items():
                if key != "value":
                    walk(value, key)
        else:
            add(name, data)

    for raw in returns:
        try:
            walk(json.loads(raw))
        except (TypeError, ValueError):
            continue
        # The figures beside a ranking's areas are words to the model: "742 m"
        for figures in ranked.figures.values() if (ranked := Ranking.read(raw)) else ():
            for measure, value in figures.items():
                add(measure.removeprefix("indicator:"), value)
    return out


def _rounds_to(said: float, figure: float, digits: tuple[int, ...] = (2,)) -> bool:
    """Whether a person who rounds ``figure`` to that many figures says ``said``: 15,281 is
    15,000, and 412 is 410 or 400. One figure alone can be a third out (150 as 200), so what
    is said stays within 5%."""
    if figure <= 0:
        return False
    for n in digits:
        unit = 10 ** (math.floor(math.log10(figure)) - n + 1)
        whole = math.isclose(said / unit, round(said / unit), abs_tol=1e-6)
        if whole and abs(said - figure) <= min(unit / 2, 0.05 * figure):
            return True
    return False


def _rounded_by_the_reply(
    reply: str, m: re.Match, candidates: list[float], rows: dict[str, set[float]]
) -> bool:
    """A hedged figure ("about 1,700 people", "about 400 m closer") that is a population, a
    price, or a difference within one row, rounded as people round (#301). Without the hedge,
    or as a distance ("about 400 m away"), it has to be the result's own figure."""
    before, after = reply[max(0, m.start() - 40) : m.start()], reply[m.end() : m.end() + 40]
    if not HEDGED_FIGURE.search(before):
        return False
    if MORE_OR_LESS.search(after) or BY.search(before):
        return any(
            _rounds_to(c, abs(a - b), (2, 1))
            for figures in rows.values()
            for a, b in combinations(sorted(figures)[:200], 2)
            for c in candidates
        )
    unit = (m.group(2) or "").lower()
    if unit in ("%", "km", "m"):
        return False
    prices = "£" in m.group(0) or before.endswith("£")
    known = [
        v for name in ROUNDED_ROWS if (name != "population") == prices for v in rows.get(name, ())
    ]
    return any(_rounds_to(c, v) for c in candidates for v in known)


# The first of "£340–350k" is thousands too
_THOUSANDS_TOO = re.compile(r"\s?(?:-|–|to) ?£?\d[\d,.]*k\b", re.I)


def grounded_numbers(
    reply: str,
    sources: list[str],
    rows: dict[str, set[float]] | None = None,
    differences: bool = True,
) -> list[str]:
    """Numbers in the reply that no tool result (or the prompt) supports.

    Small counts (≤ 10) and years are ignored: "two kids", "top 5", "in 2025". A number
    is supported if a source number matches it after rounding (72 for 72.4), with a
    1% tolerance, or ×1,000 for "k" (£350k) and metres for "km". Denominators ("per
    1,000") are skipped. A difference between two source numbers ("£108k higher") or,
    for percentages, their relative difference ("20% cheaper") also counts. With ``rows``
    (``figures_by_row``), so does a hedged figure rounded as people round. With hundreds of
    source numbers, some two of them differ by almost any figure: ``differences=False``
    leaves that out, for replies that somebody reads as well.
    """
    known = [v for s in sources for v, _ in numbers_in(s)]
    # Differences are only checked among the larger numbers, to keep the pairs few
    big = sorted({round(v, 2) for v in known if abs(v) > 10})[:800]
    unsupported = []
    for m in NUMBER.finditer(reply):
        value, unit = float(m.group(1).replace(",", "")), (m.group(2) or "").lower()
        # "per 1,000 residents" is a unit, not a claim
        if reply[max(0, m.start() - 4) : m.start()].lower() == "per ":
            continue
        if BOUND.search(reply[max(0, m.start() - 24) : m.start()]):
            continue
        if value <= 10 or (1990 <= value <= 2035 and value == int(value) and not unit):
            continue
        candidates = [value]
        if unit in ("k", "km") or _THOUSANDS_TOO.match(reply, m.end()):
            candidates.append(value * 1000)
        if any(_matches(c, k) for c in candidates for k in known):
            continue
        if rows and _rounded_by_the_reply(reply, m, candidates, rows):
            continue
        tol = lambda c: max(1.0, 0.015 * c)  # noqa: E731
        derived = differences and any(
            abs(c - (b - a)) <= tol(c)
            or (unit == "%" and b and abs(c - (b - a) / b * 100) <= 1.0)
            or (unit == "%" and a and abs(c - (b - a) / a * 100) <= 1.0)
            for c in candidates
            for i, a in enumerate(big)
            for b in big[i + 1 :]
        )
        if not derived:
            unsupported.append(f"{value:g}{unit}")
    return unsupported


# "I can loosen the pharmacy limit to 800 m" is of a list to come
_OFFER = re.compile(
    r"\bI(?: can| could|'ll| will) (?:also )?(?:loosen|relax|widen|raise|lower|tighten|extend)\b"
    r"[^.;!?]*"
)


@dataclass
class Grounded(Evaluator):
    def evaluate(self, ctx: EvaluatorContext) -> EvaluationReason:
        trace: Trace = ctx.output
        # Tool results, the user's words, the model's own tool arguments (a 0.5 km
        # radius) and what its instructions say: the standing facts (~1,600 residents an
        # LSOA), and those of the run, the coverage and the page's state among them
        sources = trace.returns + [trace.prompt, trace.instructions or INSTRUCTIONS]
        sources += [json.dumps(c.args) for c in trace.calls]
        reply = _OFFER.sub("", trace.reply.replace("’", "'"))
        bad = grounded_numbers(reply, sources, figures_by_row(trace.returns))
        return _ok(not bad, f"unsupported numbers {bad}" if bad else "")


# The row of a comparison, as the model reads it, that has the areas' typical prices
PRICE_ROW = "Typical house price"


def card_codes(data: dict) -> tuple[str, str] | None:
    """Of a profile or an explanation, as the page is given it or as the model is
    (`brief.with_its_code`): the code of the area that its figures are of, and the one of the area
    that was asked for. Another result has none."""
    if data.get("level") == "msoa" and data.get("code"):
        return data["code"], data["code"]
    if small := data.get("lsoa21cd") or data.get("small_area_code"):
        return small, (data.get("resolved_from") or {}).get("code") or small
    return None


def scored_areas(
    returns: list[str], what: Literal["overall", "price"] = "overall"
) -> dict[tuple[str, str], list[tuple[str, float]]]:
    """Every area the run's tool results scored, by (level, code), with each overall it
    was given and the kind of result that gave it: "profile" (the area of a profile or an
    explanation, and the larger area it names in ``resolved_from``), "compare", "rank".
    With ``what`` "price", the same for the typical house prices they were given."""
    out: dict[tuple[str, str], list[tuple[str, float]]] = {}

    def figure(area: dict) -> float | None:
        if what == "overall":
            return area.get("overall")
        facts = {f.get("id"): f.get("value") for f in area.get("key_facts") or []}
        rows = area.get("indicators") or {}
        return area.get("median_price") or rows.get("house_price") or facts.get("house_price")

    def add(source: str, level, code, value) -> None:
        if level and code and value is not None:
            # A comparison of two is read in whole pounds
            value = float(value) if what == "overall" else float(round(value))
            out.setdefault((str(level), str(code)), []).append((source, value))

    for raw in returns:
        try:
            data = json.loads(raw)
        except (TypeError, ValueError):
            continue
        if not isinstance(data, dict):
            continue
        if card := card_codes(data):
            add("profile", data.get("level") or "lsoa", card[0], figure(data))
            named = data.get("resolved_from") or {}
            add("profile", named.get("kind"), named.get("code"), figure(named))
        # A comparison as the model reads it has its figures by the areas' names
        rows = table(data) if isinstance(data.get("rows"), dict) else {}
        by_name = rows.get({"overall": "Overall", "price": PRICE_ROW}[what])
        for source, key in (("compare", "areas"), ("rank", "results")):
            for area in data.get(key) or []:
                if isinstance(area, dict):
                    value = figure(area)
                    if value is None:
                        value = (by_name or {}).get(area.get("name"))
                    add(source, area.get("level"), area.get("code"), value)
    return out


@dataclass
class ConsistentScores(Evaluator):
    """One area, one score and one price: every overall the run's tools gave the same area
    agrees (#228: a town profiled as one of its small areas and compared as the whole showed
    two numbers for one name), and so does every typical house price (#284: a list gave the
    middle of an area's prices and the comparison their mean). For cases that keep one
    weighting. It fails too unless some area was scored by two kinds of result (a profile
    and a comparison, say): the same profile fetched twice agrees with itself and shows
    nothing."""

    def evaluate(self, ctx: EvaluatorContext) -> EvaluationReason:
        areas = scored_areas(ctx.output.returns)
        crossed = {k: v for k, v in areas.items() if len({source for source, _ in v}) > 1}
        if not crossed:
            return _ok(False, "no area was scored by two kinds of tool result")
        # Every tool gives a small area one decimal and an average of small areas two, so
        # the figures are equal, not close: a tolerance hid a ranking that rounded apart
        for word, given in (
            ("scores", areas),
            ("prices", scored_areas(ctx.output.returns, "price")),
        ):
            apart = {
                k: [value for _, value in v]
                for k, v in given.items()
                if max(s for _, s in v) - min(s for _, s in v) > 1e-9
            }
            if apart:
                return _ok(False, f"one area, two {word}: {apart}")
        return _ok(True)


@dataclass
class SameLevel(Evaluator):
    """Every comparison of the run is of areas of one level. After a profile of Headingley,
    "compare it with Chapel Allerton" set one small area of it against the whole of the other
    in 21 of 24 runs (#352), and the prices and scores beside each other were not of the same
    kind of thing."""

    def evaluate(self, ctx: EvaluatorContext) -> EvaluationReason:
        compared = 0
        for raw in ctx.output.returns:
            try:
                areas = json.loads(raw)["areas"]
                levels = [a["level"] for a in areas]
            except (KeyError, TypeError, ValueError):
                continue
            compared += 1
            if len(set(levels)) > 1:
                said = ", ".join(f"{a.get('name')} ({a['level']})" for a in areas)
                return _ok(False, f"areas of different levels compared: {said}")
        return _ok(compared > 0, "" if compared else "nothing was compared")


@dataclass
class OnTheCard(Evaluator):
    """After a profile, whatever follows is about its card, by code: an explanation or another
    profile is of the same area, "near it" starts inside that area, what is saved is it, and a
    comparison has the area that was asked for. "Why does it score that?" after a profile of
    Whitby (56.6) explained another small area (63.0), and no words show it. It fails too when
    nothing followed the first profile."""

    def evaluate(self, ctx: EvaluatorContext) -> EvaluationReason:
        card, followed, saved = None, [], ctx.output.state.get("shortlist") or []
        for raw in ctx.output.returns:
            try:
                data = json.loads(raw)
            except (TypeError, ValueError):
                continue
            if not isinstance(data, dict):
                continue
            codes = card_codes(data)
            if card is None:
                if codes and data.get("bbox"):
                    card = (*codes, data["bbox"])
                continue
            if codes:
                followed.append(("explained", codes[0], codes[0] == card[0]))
            elif "origin" in data:
                lat, lon = data["origin"]["lat"], data["origin"]["lon"]
                west, south, east, north = card[2]
                inside = west <= lon <= east and south <= lat <= north
                followed.append(("near", data.get("origin_label"), inside))
            elif isinstance(data.get("rows"), dict | list) and data.get("areas"):
                codes = [a.get("code") for a in data["areas"]]
                followed.append(("compared", ", ".join(codes), card[1] in codes))
        if card:
            followed += [("saved", i.get("code"), i.get("code") == card[0]) for i in saved]
        for what, which, right in followed:
            if not right:
                return _ok(False, f"{what} {which}, and the card is {card[0]} of {card[1]}")
        return _ok(bool(followed), "" if followed else "nothing followed a profile")


def _written(score: float) -> set[str]:
    """A score as a reply may write it: 68.28, 68.3, 68 (and 70 or 69 for 69.5)."""
    whole = {str(int(score)), str(int(score + 0.5))}
    return {f"{score:.2f}", f"{score:.1f}", f"{score:g}"} | whole


_NUMBER = re.compile(r"(?<![\w.])(\d+(?:\.\d+)?)(\s?%)?")
_SENTENCE = re.compile(r"(?<=[.!?])\s+|\n+")


@dataclass
class PercentileOfItsScore(Evaluator):
    """A profile gives two areas a score, and the percentile and band are of one of them: of a
    council's the small area, where ``resolved_from`` has the council's score, and of a
    neighbourhood's the whole, where ``centre_part`` has that of the small area in the middle. A
    reply must not hang the percentile on the other ("Headingley scores 68.3 overall, better
    than 84%": 13 of 17 live replies in the v0.7.2 pass). Within a sentence, the score written
    last before the percentile must not be the other's. It fails too unless a profile has a
    second area with a score of its own."""

    def evaluate(self, ctx: EvaluatorContext) -> EvaluationReason:
        checked = 0
        for raw in ctx.output.returns:
            try:
                data = json.loads(raw)
            except (TypeError, ValueError):
                continue
            if not isinstance(data, dict) or data.get("overall") is None:
                continue
            named = data.get("centre_part") or data.get("resolved_from")
            if not isinstance(named, dict) or named.get("overall") is None:
                continue
            checked += 1
            own, others = _written(float(data["overall"])), _written(float(named["overall"]))
            # Written alike, the two cannot be told apart in a reply
            others -= own
            percentiles = {
                round(v)
                for k, v in data.items()
                if k.startswith("overall_percentile") and isinstance(v, (int, float))
            }
            if not others or not percentiles:
                continue
            for sentence in _SENTENCE.split(ctx.output.reply):
                last = None
                for m in _NUMBER.finditer(sentence):
                    number, percent = m.group(1), m.group(2)
                    if not percent:
                        if number in others or number in own:
                            last = number
                        continue
                    top = sentence[: m.start()].rstrip().lower().endswith("top")
                    value = 100 - float(number) if top else float(number)
                    if round(value) in percentiles and last in others:
                        return _ok(
                            False,
                            f"{number}% goes with {data['overall']:g}, "
                            f"said of {named.get('name')}'s {last}: {sentence.strip()[:160]!r}",
                        )
        return _ok(checked > 0, "" if checked else "no profile had a second area's score")


PERCENTILE = re.compile(r"(?<![\w.])(\d+(?:\.\d+)?)\s*(?:%|per ?cent\b|(?:st|nd|rd|th)\b)", re.I)


@dataclass
class PercentileOfTheBase(Evaluator):
    """The first percentage of the reply that is an overall percentile of the area profiled is
    the one against the page's base, and the base is named. With "same nation" chosen, "better
    than 75% of the UK and Ireland (76% in England)" led with a figure that no card shows
    (#417). ``or_its_rank``: in place of a percentile, a council's rank among its nation's,
    as a ranking of this answer gave it ("5th of Scotland's 32 council areas")."""

    base: Literal["nation", "urban_rural"]
    or_its_rank: bool = False

    def evaluate(self, ctx: EvaluatorContext) -> EvaluationReason:
        for raw in reversed(ctx.output.returns):
            try:
                profile = json.loads(raw)
            except (TypeError, ValueError):
                continue
            if isinstance(profile, dict) and "overall_percentile_nation" in profile:
                break
        else:
            return _ok(False, "no profile")
        wanted = profile[f"overall_percentile_{self.base}"]
        others = {profile["overall_percentile"], profile["overall_percentile_all"]} - {wanted}
        if not others:
            return _ok(False, f"every base gives {wanted}: the case shows nothing")
        said = [float(n) for n in PERCENTILE.findall(ctx.output.reply)]
        first = next((n for n in said if n in {wanted, *others}), None)
        named = profile["nation_name"] if self.base == "nation" else ""
        if named and named.lower() not in ctx.output.reply.lower():
            return _ok(False, f"the reply does not name {named}")
        if first is None and self.or_its_rank:
            rank = _rank_in_its_nation(ctx.output.returns, profile)
            if rank is None:
                return _ok(False, "no percentile, and no ranking of the nation's councils")
            word = ORDINALS[rank - 1] if rank <= len(ORDINALS) else rank
            said_it = rf"\b(?:{rank}(?:st|nd|rd|th| of| out of)|{word})\b"
            ok = bool(re.search(said_it, ctx.output.reply, re.IGNORECASE))
            return _ok(ok, f"it is number {rank} of {named}")
        return _ok(first == wanted, f"the page shows {wanted:g}%, the reply leads with {first}")


ORDINALS = "first second third fourth fifth sixth seventh eighth ninth tenth".split()


def _rank_in_its_nation(returns: list[str], profile: dict) -> int | None:
    """The rank of the council that was profiled, by the overall score and with no filter."""
    code = (profile.get("resolved_from") or {}).get("code")
    for raw in reversed(returns):
        try:
            ranking = json.loads(raw)
        except (TypeError, ValueError):
            continue
        if not isinstance(ranking, dict) or ranking.get("within") != profile["nation_name"]:
            continue
        # As the page is given it, and as the model is
        limited = (r := Ranking.read(raw)) and r.limits
        if ranking.get("sort_by") != "overall" or ranking.get("filters") or limited:
            continue
        if ranking.get("direction") == "best":
            for row in ranking.get("results") or []:
                if row["code"] == code:
                    return row["rank"]
    return None


def _plain(text: str) -> str:
    """Lower case, "&" as "and", one space: a name as a reply may write it."""
    return re.sub(r"\s+", " ", text.lower().replace("&", " and ")).strip()


def _last_places(returns: list[str]) -> dict | None:
    """The last list of nearby places that the run was given."""
    for raw in reversed(returns):
        try:
            result = json.loads(raw)
        except (TypeError, ValueError):
            continue
        if isinstance(result, dict) and "pois" in result and "within" in result:
            return result
    return None


@dataclass
class CountsWithin(Evaluator):
    """The reply gives how many places there are in the radius, which is the last result's
    ``within`` and not the length of its list (#355)."""

    def evaluate(self, ctx: EvaluatorContext) -> EvaluationReason:
        if not (result := _last_places(ctx.output.returns)):
            return _ok(False, "no list of places to count")
        numbers = {n.replace(",", "") for n in re.findall(r"\d[\d,]*", ctx.output.reply)}
        within = str(result["within"])
        return _ok(within in numbers, f"{within} in the radius, {len(result['pois'])} listed")


# What of a reply on pubs is a number and no count: distances, postcodes, the ratings themselves
_NO_COUNT = re.compile(
    r"\b\d[\d.,]*[ -]?(?:km|m|kilomet\w+|met(?:re|er)s?|miles?|mi|minutes?|mins?|yards?|%)(?!\w)"
    r"|\b[A-Z]{1,2}\d[A-Z\d]? ?\d[A-Z]{2}\b|\b(?:19|20)\d\d\b"  # a postcode, a year
)
_A_RATING = re.compile(
    r"\b[0-5](?: ?(?:[-–—/]|to|or|and) ?[0-5]\b|\+| or (?=(?:above|higher|better|more|below|lower))"
    r"| out of 5\b)"
    r"|(?<=\brated )[0-5]\b|(?<=\brating of )[0-5]\b|(?<=\ba )[0-5]\b"
    r"|(?<=\b(?:below|above|under|least) )[0-5]\b"
)
_PUB_COUNT = re.compile(r"(?<![\w.])\d[\d,]*(?![\d.]*\w)")
_KINDS = {
    "no_rating": r"\b(?:no|without|lacks?|any) (?:[\w-]+ ){0,4}?(?:rating|result|score)|\bunrated"
    r"|\bnot (?:[\w-]+ )?rated|\bunknown",
    "rated_lower": r"\brat(?:ed|ings?) (?:[\w-]+ )?(?:lower|below|under|worse)\b"
    r"|\b(?:lower|below|under|fail\w*|improvement|worse|not pass\w*)\b",
    "well_run": r"\bwell[- ]run\b|\brat(?:ed|ings?)\b|\bhygiene\b|★|\bpass(?:es|ed)?\b",
}
_OF_THEM = r"(?:of|among|out of|in) (?:the |those |these |all |full |nearest |closest |first )*"


@dataclass
class CountsWellRun(Evaluator):
    """Each number of pubs that are well run, rated lower or without a rating is the last
    result's own (``ratings``), and of what the reply says it is of: "of the 40" has another than
    "of those 20". In 11 of 14 replies it was counted by eye, and 9 were wrong (#686)."""

    def evaluate(self, ctx: EvaluatorContext) -> EvaluationReason:
        result = _last_places(ctx.output.returns)
        if not (result and result.get("ratings")):
            return _ok(False, "no counts of the ratings")
        total, listed = result["within"], len(result["pois"])
        right = {total: result["ratings"]["all_within"]}
        right.setdefault(listed, result["ratings"]["listed"])
        wrong = [
            f"{number} {kind}, and it is {' or '.join(str(right[s][kind]) for s in scopes)}"
            for number, kind, scopes in self.said(ctx.output.reply, result["pois"], total, listed)
            if number not in {right[s][kind] for s in scopes}
        ]
        return _ok(not wrong, "; ".join(wrong))

    @staticmethod
    def said(reply: str, pois: list[dict], total: int, listed: int):
        """Each count of a kind of pub, with the numbers of pubs that it may be of."""
        for name in sorted({p.get("name") or "" for p in pois} - {""}, key=len, reverse=True):
            reply = reply.replace(name, "the pub")
        reply = _NO_COUNT.sub("", re.sub(r"[*_|]", "", reply))
        reply = re.sub(
            rf"\b(?:{_ANY_NUMBER})\b(?<!\bone)",
            lambda m: str(_IN_WORDS[m[0].lower()]), reply, flags=re.I,
        )  # fmt: skip
        reply = _A_RATING.sub("★ ", reply)
        both = (total, listed)
        for sentence in _SENTENCE.split(reply):
            numbers = [(int(m[0].replace(",", "")), m) for m in _PUB_COUNT.finditer(sentence)]
            ends = [m.start() for _, m in numbers[1:]] + [len(sentence)]
            seen, taken = None, None  # which of the two it speaks of; where "of the 40" has its 40
            for at, (number, m) in enumerate(numbers):
                if at == taken:
                    seen = number
                    continue
                before, rest = sentence[: m.start()], sentence[m.end() : ends[at]]
                of = None
                then = numbers[at + 1] if numbers[at + 1 :] else (None, None)
                if re.match(rf" (?:pubs )?{_OF_THEM}$", rest) and then[0] in both:
                    taken, (of, whole) = at + 1, then
                    rest = sentence[whole.end() : ends[taken]]
                label = re.search(r"([^;.\d]*): *$", before)
                kind = CountsWellRun.kind_of(label[1] if label else "", rest)
                # "All 20 are rated 4 or 5" is a count of them, and "the nearest 20 are listed" none
                claim = re.match(
                    r"(?: pubs| listed| of them)* (?:are|have|hold|carry)\b[^,;]*", rest
                )
                all_are = claim and CountsWellRun.kind_of(claim[0])
                if number in both and not of:
                    if all_are:
                        yield number, kind, [number]
                    seen = number
                elif kind:
                    those = re.match(r" (?:pubs )?of (?:them|those|these)\b", rest)
                    if those or re.search(rf"\b{_OF_THEM}{seen}\b", before, re.I):
                        of = of or seen
                    yield number, kind, [of] if of else both

    @staticmethod
    def kind_of(*texts: str) -> str | None:
        """The kind that stands first in the label before a number, or else after it."""
        for text in texts:
            found = {k: m.start() for k, p in _KINDS.items() if (m := re.search(p, text, re.I))}
            if found:
                return min(found, key=found.get)
        return None


@dataclass
class CountsOfTheIndex(Evaluator):
    """The reply gives how many neighbourhoods and how many small areas the index covers, each
    with its noun and as the run's instructions have them, and no other number (a year and a count
    up to ten, of the nations, are none)."""

    def evaluate(self, ctx: EvaluatorContext) -> EvaluationReason:
        told = re.search(
            r"([\d,]+) neighbourhoods, made of ([\d,]+) small areas", ctx.output.instructions or ""
        )
        if not told:
            return _ok(False, "the instructions have no count")
        counts = set(zip(told.groups(), ("neighbourhoods", "small areas"), strict=True))
        reply = re.sub(r"[*_|]", "", ctx.output.reply.lower())
        said = {
            (m[1], self._noun(reply[: m.start()], reply[m.end() :]))
            for m in re.finditer(r"(?<![\w.])(\d[\d,]*\d)", reply)
            if (n := int(m[1].replace(",", ""))) > 10 and not 1990 <= n <= 2035
        }
        return _ok(said == counts, f"says {sorted(said, key=str)}, told {sorted(counts)}")

    @staticmethod
    def _noun(before: str, after: str) -> str | None:
        """What is counted: "12,865 scored neighbourhoods", or "neighbourhoods: 12,865"."""
        kinds = r"(neighbourhoods|small(?:er)? areas)"
        found = re.match(rf" +(?:[a-z’'-]+ ){{0,3}}?{kinds}\b", after) or re.search(
            rf"\b{kinds}(?: [a-z]+)?:\s*$", before
        )
        return found and found[1].replace("smaller", "small")


@dataclass
class CheapestNamed(Evaluator):
    """Asked which of the areas just ranked is the most affordable, the reply names the
    one with the lowest typical price in that list, and names it first (#236: a reply once
    named two dearer ones; "X is cheapest, Longwell Green is dearer" names it too). ``dearest``:
    asked for the most expensive, the one with the highest in the last list, of whatever level
    that is: councils answer "where in the UK" as well as neighbourhoods do."""

    dearest: bool = False

    def evaluate(self, ctx: EvaluatorContext) -> EvaluationReason:
        for raw in reversed(ctx.output.returns) if self.dearest else ctx.output.returns:
            try:
                rows = json.loads(raw).get("results") or []
            except (TypeError, ValueError, AttributeError):
                continue
            priced = [r for r in rows if isinstance(r, dict) and r.get("median_price")]
            if len(priced) >= 2:
                break
        else:
            return _ok(False, "no ranking with prices to choose from")
        word = "dearest" if self.dearest else "cheapest"
        cheapest = (max if self.dearest else min)(priced, key=lambda r: r["median_price"])
        reply = _plain(ctx.output.reply)

        def first_mention(row: dict) -> int | None:
            at = [reply.find(_plain(str(row[k]))) for k in ("name", "name_en") if row.get(k)]
            at = [i for i in at if i >= 0]
            return min(at) if at else None

        mentions = {r.get("name"): first_mention(r) for r in priced}
        where = mentions[cheapest.get("name")]
        if where is None:
            return _ok(False, f"the {word} listed is {cheapest.get('name')}, not named")
        earlier = [n for n, i in mentions.items() if i is not None and i < where]
        return _ok(not earlier, f"{earlier} named before the {word}, {cheapest.get('name')}")


@dataclass
class RankedWithin(Evaluator):
    """A ranking of the run was made within the area named: the county, not one district
    of it (#233: "in Devon" was answered for North Devon by one model and West Devon by
    another). It reads the scope the tool reports; the top rows of a county can all fall
    in one council and still be right."""

    area: str

    def evaluate(self, ctx: EvaluatorContext) -> EvaluationReason:
        scopes = []
        for raw in ctx.output.returns:
            try:
                data = json.loads(raw)
            except (TypeError, ValueError):
                continue
            if isinstance(data, dict) and "results" in data:
                scopes.append(data.get("within"))
        wanted = _plain(self.area)
        found = any(_plain(str(s)) == wanted for s in scopes if s)
        return _ok(found, f"rankings were within {scopes}, expected {self.area!r}")


@dataclass
class ListedOnlyIn(Evaluator):
    """The last ranking of the run has areas, and every one in these nations. All ten of "the ten
    best neighbourhoods in the UK" were in Ireland, six times out of six (#639)."""

    nations: list[str]

    def evaluate(self, ctx: EvaluatorContext) -> EvaluationReason:
        lists = []
        for raw in ctx.output.returns:
            try:
                data = json.loads(raw)
            except (TypeError, ValueError):
                continue
            if isinstance(data, dict) and "results" in data:
                lists.append([area.get("code") or "?" for area in data["results"]])
        codes = lists[-1] if lists else []
        found = sorted({code[0] for code in codes})
        good = bool(codes) and set(found) <= set(self.nations)
        return _ok(good, f"the last list has {len(codes)} areas, in {found}, not in {self.nations}")


@dataclass
class ModelEngine(Evaluator):
    """A profile case on a real model must come from the model, not the rules fallback
    (on the scripted or recorded model the rules are the engine, and that passes)."""

    def evaluate(self, ctx: EvaluatorContext) -> EvaluationReason:
        from lix_api.agent.limits import limits
        from lix_api.agent.models import model_name

        engine = ctx.output.state.get("engine")
        reason = ctx.output.state.get("engine_reason")
        if model_name() in limits.FREE_MODELS:
            return _ok(engine == "rules", f"engine={engine} on a free model")
        return _ok(engine == "model", f"engine={engine} ({reason})")


@dataclass
class MultipliersReach(Evaluator):
    """No measure that a profile weighs leaves out a nation where another stands in for it: that
    one is weighed too. One that a single nation has at all is named in the sentence. "Regular
    buses" once weighed the bus measure of Ireland alone (#369). Less of one crime is not less
    of a nation's whole crime rate, so a wider measure may be left as it was."""

    def evaluate(self, ctx: EvaluatorContext) -> EvaluationReason:
        store = get_store()
        weighed = ctx.output.state.get("indicator_weights") or {}
        translated = (store.manifest.get("i18n") or {}).get(ctx.output.state.get("locale")) or {}
        for measure in (m for m, value in weighed.items() if value != 1):
            replaced = set(store.indicators[measure].substitute_for) or {measure}
            group = {measure} | {
                i.id for i in store.scored if i.id in replaced or replaced & set(i.substitute_for)
            }
            if weighed[measure] < 1:
                group -= WIDER - set(weighed)
            have = {n for i in group for n in store.applicable[i]}
            reached = {n for i in group & set(weighed) for n in store.applicable[i]}
            if lacking := sorted(have - reached):
                return _ok(False, f"{measure} weighs {weighed[measure]}, and nothing in {lacking}")
            if len(have) == 1:
                label = (translated.get("indicators") or {}).get(measure, {}).get("label")
                if (label or store.indicators[measure].label) not in ctx.output.reply:
                    return _ok(False, f"the sentence does not say that one nation has {measure}")
        return _ok(True)


def evaluators_for(expect: dict, kind: str = "chat") -> list[Evaluator]:
    """The evaluators a case's ``expect`` block asks for (NoError always; a profile case
    also checks which engine built the profile)."""
    out: list[Evaluator] = [NoError()]
    if kind == "profile":
        out += [ModelEngine(), MultipliersReach()]
    if expect.get("tools"):
        out.append(ToolsInOrder(tools=expect["tools"]))
    if expect.get("tools_any"):
        out.append(AnyTool(tools=expect["tools_any"]))
    if expect.get("forbid_tools"):
        out.append(ForbiddenTools(tools=expect["forbid_tools"]))
    if expect.get("no_tools"):
        out.append(NoTools())
    out += [ArgCheck(**a) for a in expect.get("args", [])]
    out += [MostCalls(**m) for m in expect.get("most_calls", [])]
    out += [StateCheck(**s) for s in expect.get("state", [])]
    out += [NotLowered(theme) for theme in expect.get("not_lowered", [])]
    if expect.get("by_the_weights"):
        out.append(InOrderOfTheWeights())
    if expect.get("reply_any") or expect.get("reply_none") or expect.get("reply_first"):
        out.append(
            ReplyCheck(
                any_of=expect.get("reply_any", []),
                none_of=expect.get("reply_none", []),
                first=expect.get("reply_first", []),
            )
        )
    if expect.get("says_it_lacks"):
        out.append(SaysItLacks(about=expect["says_it_lacks"]))
    if expect.get("quotes"):
        out.append(Quotes(measure=expect["quotes"]))
    if expect.get("deprivation_not_ranked"):
        out.append(DeprivationNotRanked())
    if expect.get("grounded"):
        out.append(Grounded())
    if expect.get("reply_lang"):
        out.append(LanguageCheck(lang=expect["reply_lang"]))
    if expect.get("consistent"):
        out.append(ConsistentScores())
    if expect.get("same_level"):
        out.append(SameLevel())
    if expect.get("on_the_card"):
        out.append(OnTheCard())
    if expect.get("rows_right_way_round"):
        out += [RowsRightWayRound(), NoSecondThoughts()]
    if expect.get("percentile_of_its_score"):
        out.append(PercentileOfItsScore())
    if expect.get("percentile_base"):
        out.append(
            PercentileOfTheBase(
                base=expect["percentile_base"], or_its_rank=expect.get("or_its_rank", False)
            )
        )
    if expect.get("counts_within"):
        out.append(CountsWithin())
    if expect.get("counts_well_run"):
        out.append(CountsWellRun())
    if expect.get("counts_of_the_index"):
        out.append(CountsOfTheIndex())
    if expect.get("cheapest_named"):
        out.append(CheapestNamed())
    if expect.get("dearest_named"):
        out.append(CheapestNamed(dearest=True))
    if expect.get("ranked_within"):
        out.append(RankedWithin(area=expect["ranked_within"]))
    if expect.get("listed_only_in"):
        out.append(ListedOnlyIn(nations=expect["listed_only_in"]))
    return out + checks_of_needs(expect)
