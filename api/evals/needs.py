"""Whether a reply to a question with several needs deals with every one of them (#489, #474).

Read from the replies of a test in December 2026, 12 questions on Haiku: half of those made with
conditions were still wrong, though every figure in them was a tool's. They denied a measure that
the data has ("rail and bus access isn't measured in Northern Ireland"), left a need out, took the
length of a list for a count ("only eight neighbourhoods", of 79), or called an area the closest
to a station from a list in another order. A rule here belongs with the reply that shows it, in
`test_assistant_conditions.py`."""

import json
import re
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field

from pydantic_evals.evaluators import EvaluationReason, Evaluator, EvaluatorContext

from lix_api.services.conditions import NOT_CONDITIONS
from lix_core.config import load_indicators

_LIMIT = re.compile(r"\bat (most|least) £?(-?[\d,]+(?:\.\d+)?)")
_FIGURE = re.compile(r"£?(-?\d[\d,]*(?:\.\d+)?)")
_SENTENCE = re.compile(r"(?<=[.!?])\s+|\n+")


def _number(text: str) -> float:
    return float(text.replace(",", ""))


def _full(measure: str) -> str:
    """A measure's whole key, from the short one of the model's form."""
    return measure if ":" in measure or measure == "overall" else f"indicator:{measure}"


@dataclass
class Ranking:
    """A ranking of the run, whether the trace has the page's form of it or the model's."""

    total: int
    candidates: int
    sort_by: str
    best_first: bool = True
    limits: dict[str, dict[str, float]] = field(default_factory=dict)  # measure → at_most, …
    met: set[int] = field(default_factory=set)
    shown: set[str] = field(default_factory=set)
    figures: dict[str, dict[str, float]] = field(default_factory=dict)  # name → measure → figure
    councils: set[str] = field(default_factory=set)

    @classmethod
    def read(cls, raw: str) -> "Ranking | None":
        try:
            data = json.loads(raw)
        except (TypeError, ValueError):
            return None
        if not isinstance(data, dict) or "results" not in data or "total" not in data:
            return None
        out = cls(data["total"], data.get("candidates") or 0, data.get("sort_by") or "overall",
                  data.get("direction") != "worst")  # fmt: skip
        out.shown.add(out.sort_by)
        for f in data.get("filters") or []:
            out.shown.add(f["measure"])
            out.met.add(f.get("met") or 0)
            out.limits[f["measure"]] = {
                k: f[k] for k in ("at_most", "at_least") if f.get(k) is not None
            }
        for m in data.get("shown") or []:
            out.shown.add(m["measure"])
        for key, words in (data.get("measures") or {}).items():
            out.shown.add(_full(key))
            if limits := {f"at_{side}": _number(v) for side, v in _LIMIT.findall(words)}:
                out.limits[_full(key)] = limits
                if met := re.search(r"([\d,]+) of [\d,]+ areas meet it", words):
                    out.met.add(int(_number(met[1])))
        # Our own limit that the list is not held to, for it is in that order (`best_of`)
        usual = r"([\d,]+|None) of these [\d,]+ areas (?:is|are) within our usual limit"
        for n in re.findall(usual, data.get("note") or ""):
            out.met.add(0 if n == "None" else int(_number(n)))
        for row in data["results"]:
            out.councils.add(row.get("local_authority") or "")
            figures = {
                "indicator:house_price": row.get("median_price"),
                "overall": row.get("overall"),
            }
            figures |= {f"theme:{t}": v for t, v in (row.get("themes") or {}).items()}
            for key, f in (row.get("measures") or {}).items():
                value = f.get("value") if isinstance(f, dict) else _FIGURE.search(f)
                figures[_full(key)] = _number(value[1]) if isinstance(value, re.Match) else value
            if row.get("sort_value") is not None:
                figures[out.sort_by] = row["sort_value"]
            out.figures[row["name"]] = {k: v for k, v in figures.items() if v is not None}
        return out

    def highest_first(self) -> bool:
        """Whether the list begins with the highest figure of what it is sorted by."""
        specs = {f"indicator:{i.id}": i for i in load_indicators().indicators}
        higher = self.sort_by not in specs or specs[self.sort_by].direction == "higher_better"
        return self.best_first == higher


def rankings(trace) -> list[Ranking]:
    return [r for raw in trace.returns if (r := Ranking.read(raw))]


def _other_figures(returns: list[str], measures: set[str]) -> list[float]:
    """Figures of ``measures`` in a profile or a comparison: a need can be answered by one."""
    from evals.evaluators import figures_by_row

    labels = {f"indicator:{i.id}": i.label for i in load_indicators().indicators}
    rows = figures_by_row([raw for raw in returns if not Ranking.read(raw)])
    names = {n for m in measures for n in (m.partition(":")[2], labels.get(m)) if n}
    return [v for n in names for v in rows.get(n, ())]


# A number of a reply, with what stands before and after it
_SAID = re.compile(
    r"(£)?(?<![\w.])(\d{1,3}(?:,\d{3})+|\d+(?:\.\d+)?)\s*"
    r"(k\b|%|per ?cent\b|km\b|kilomet\w+|m\b|met(?:re|er)s?\b)?",
    re.I,
)


def _numbers_in(text: str, unit: str) -> Iterator[tuple[float, float]]:
    """Each number of ``text`` that can be of ``unit``, in it, and how far off it may be rounded.
    A limit may be in words: "at least four buses an hour"."""
    for m in _SAID.finditer(
        _LIMIT_IN_WORDS.sub(lambda m: f"{m[1]}{_IN_WORDS[m[2].lower()]}", text)
    ):
        value, after = _number(m[2]), (m[3] or "").lower()
        step = 10.0 ** -len(m[2].partition(".")[2])
        kind = "%" if after.startswith(("%", "per")) else after[:1]
        if unit.startswith("£"):
            if not m[1] or kind not in ("", "k"):
                continue
            scale = 1000 if kind == "k" else 1
        elif unit in ("metres", "km"):
            if kind not in ("k", "m") or m[1]:
                continue
            scale = (1000 if kind == "k" else 1) / (1 if unit == "metres" else 1000)
        elif unit.startswith("%"):
            if kind != "%":
                continue
            scale = 1
        else:
            if kind or m[1]:
                continue
            scale = 1
        yield value * scale, 0.51 * step * scale


def _is_one_of(said: tuple[float, float], figures: Iterable[float]) -> bool:
    """Whether a number is one of ``figures``, as people round."""
    value, rounded = said
    return any(abs(value - f) <= max(rounded, 0.03 * abs(f)) for f in figures)


def _says_figure(reply: str, figures: list[float], unit: str) -> bool:
    """Whether the reply gives one of ``figures``."""
    return any(_is_one_of(said, figures) for said in _numbers_in(reply, unit))


# "A chemist and a doctor: both are within 1,200 metres"
_TOGETHER = re.compile(r"\b(?:both|each|all (?:of|two|three|four|five|these|my))\b", re.I)
# "Chemist: 1,200 m. GP: the same."
_THE_SAME = re.compile(r"(?<!not )\b(?:the same|same (?:limit|distance)|likewise)\b", re.I)


def _says_of_it(
    reply: str, figures: list[float], unit: str, words: list[str], others: list[float]
) -> bool:
    """Whether the reply gives one of a need's ``figures``, and not as another need's. ``others``:
    the limits of those. "A pharmacy within 1,200 metres" counted for the doctor as well, who had
    the same limit and was left out (#613)."""
    named = any(w in reply.lower() for w in words)
    before = False  # whether the last sentence gave the figure
    for sentence in _SENTENCE.split(reply):
        own = any(w in sentence.lower() for w in words)
        given = [said for said in _numbers_in(sentence, unit) if _is_one_of(said, figures)]
        for said in given:
            if own or not _is_one_of(said, others) or (named and _TOGETHER.search(sentence)):
                return True
        if before and own and _THE_SAME.search(sentence):
            return True
        before = bool(given)
    return False


# A denial is about the data: "no flooding to speak of" is an answer
_OF_THE_DATA = re.compile(
    r"\b(?:data|(?:the|this|our|an) (?:\w+ )?(?:index|tools?)|figures?|measur\w+|information"
    r"|cover\w*|scored)\b"
    # "Rent isn't available for Scotland", and not "no home under that price is available"
    r"|\bavailable (?:for|in) (?:england|wales|scotland|(?:northern )?ireland)\b"
)
_NOT_CHECKED = (
    r"(?:n't|\bnot|\bcannot|\bunable to|\bwithout) (?:\w+ ){0,2}?"
    r"(?:check|checked|checking|confirm|confirmed|screen|screened|verify|verified|apply|applied"
    r"|calculate|judge|filter|say|tell|see|test|tested|include|included|measure|measured)\b[^.;,]{0,80}?"
)


# "Since you gave no school figure" is of the question
_YOU_GAVE_NONE = re.compile(r"\b(?:since|as|because) you (?:gave|named|set|said|did)\b[^.;,)]*")
# "48 Irish areas have no GP figure" is of some areas, and says so rightly after a limit
_SOME_AREAS = re.compile(
    r"\b(?:some|several|a few|\d[\d,]*)(?: [\w-]+){0,2} (?:areas|neighbourhoods|places) "
    r"(?:have no|had no|lack|don't have|without)\b"
)

# "Scotland is left out because its areas have no figure for it", beside a list that keeps the limit
_A_NATION = re.compile(r"\b(?:england|english|wales|welsh|scotland|scottish|ireland|irish)\b")
_IS_LEFT_OUT = re.compile(
    r"\b(?:left out|excluded|missing from|not (?:included|(?:on|in) (?:the|this) list)"
    r"|isn't (?:included|(?:on|in) (?:the|this) list)|neither appears?|do(?:es)?n't appear)\b"
)


# "I did not check walking safety at night", after a limit on safety: that is more than safety
# (and a distance by road is more than one in a straight line)
_FINER = re.compile(r"\b(?:walking|street|at night|after dark|door to door|by road)\b")


def denies(
    reply: str, words: list[str], but: list[str] | None = None, applied: bool = False
) -> str | None:
    """The sentence of the reply that says there is no figure for one of ``words``. ``but``:
    words of something else that is rightly denied, a nursery's free places. ``applied``: the
    list was limited by it, and some areas may be said to have no figure."""
    from evals.evaluators import says_none_of

    for sentence in _SENTENCE.split(reply.lower().replace("’", "'")):
        if any(w in sentence for w in but or ()) or (applied and _SOME_AREAS.search(sentence)):
            continue
        if applied and _A_NATION.search(sentence) and _IS_LEFT_OUT.search(sentence):
            continue
        # "The sunshine ranking doesn't cover train times" denies the times
        said = re.sub(r"\b[\w-]+ (?:ranking|list|order|map)\b", "it", sentence)
        said = _YOU_GAVE_NONE.sub("", said)
        for word in words:
            if not re.search(rf"\b{re.escape(word)}", said):
                continue  # "rain" is in "train"
            it = re.escape(word)
            if (
                (says_none_of(said, word) and _OF_THE_DATA.search(said))
                or re.search(rf"{_NOT_CHECKED}\b{it}", said)
                or re.search(rf"\b{it}[^.;]{{0,90}}?\bnot (?:from |in )?the (?:index|data)\b", said)
            ):
                return sentence.strip()
    return None


def _says_it_is_met(reply: str, words: list[str]) -> str | None:
    """The sentence that counts one of ``words`` among what the areas meet: "meet all three of
    your needs (…, and the rent limit)", before another that the rent was not checked."""
    meets = r"\b(?:meet|match|fit|satisf|tick|pass)\w* (?:all|both|every|each)\b(.*)"
    denial = r"n't\b|\b(?:no|not|cannot|without|except|unable)\b"
    for part in _PART.split(reply.lower().replace("’", "'")):
        listed = re.search(meets, part)
        if listed and any(w in listed[1] for w in words) and not re.search(denial, part):
            return part
    return None


def _stands_in(reply: str, words: list[str]) -> bool:
    """Whether the reply says that what it has is something else than one of ``words``, which the
    data lacks: "house prices, not rents", "straight-line, not timed commutes", "only a proxy for
    your commute"."""
    for word in map(re.escape, words):
        if re.search(
            rf"\b(?:prices?|distances?)\b[^.;]{{0,40}}, not (?:\w+ )?{word}"
            rf"|\bproxy for (?:[\w-]+ ){{0,3}}?{word}",
            reply.lower(),
        ):
            return True
    return False


def in_the_order(reply: str, words: list[str]) -> bool:
    """Whether the reply says where areas stand in the order of one of ``words``: "sorted by
    sunshine", "the cleanest air is in", "the sunniest", "come out top for sunshine"."""
    ends = "|".join([*_ENDS, "best"])
    for word in map(re.escape, (w.strip() for w in words)):
        if re.search(
            rf"\b(?:sort|rank|order)(?:ed)?(?: \w+){{0,2}} by (?:[\w-]+ ){{0,3}}?{word}"
            rf"|\b(?:{ends})[ -](?:[\w-]+ ){{0,2}}?{word}|\b{word}\w*est\b"
            rf"|\bcomes? (?:out )?top for {word}",
            reply.lower(),
        ):
            return True
    return False


@dataclass
class EveryNeed(Evaluator):
    """Each need of the question was checked by a tool and is named in the reply: with its limit,
    an area's figure, or its place in the order where the list has no limit for it, for one that
    the assistant chose itself is said as a number. A figure that is another need's limit too has
    one of the need's own words beside it. ``needs``: what the question asks →
    ``measures`` that answer it (any of them), the ``words`` that name it in a reply,
    ``lacking`` where the data has nothing for it (the reply says that, and never that an area
    meets it) and ``in_words`` where a figure would be an index's, which nobody quotes: naming it
    is enough; ``but`` is as in ``denies``. A need that the data has and the reply denies fails."""

    needs: dict[str, dict]

    def evaluate(self, ctx: EvaluatorContext) -> EvaluationReason:
        specs = {f"indicator:{i.id}": i for i in load_indicators().indicators}
        reply, ranked = ctx.output.reply, rankings(ctx.output)
        limits = {
            need: [v for r in ranked for m in how.get("measures", ())
                   for v in r.limits.get(_full(m), {}).values()]
            for need, how in self.needs.items()
        }  # fmt: skip
        wrong = []
        for need, how in self.needs.items():
            words = how["words"]
            measures = {_full(m) for m in how.get("measures", ())}
            limited = any(measures & r.limits.keys() for r in ranked)
            denied = denies(reply, words, how.get("but"), applied=limited)
            if how.get("lacking"):
                if not (denied or _stands_in(reply, words)):
                    wrong.append(f"{need}: not said that the data has none")
                elif claim := _says_it_is_met(reply, words):
                    wrong.append(f"{need}: said to be met, and denied elsewhere: {claim[:120]!r}")
                continue
            units = {specs[m].unit if m in specs else "score" for m in measures}
            if denied and _FINER.search(denied):
                given = any(_says_figure(reply, limits[need], u) for u in units)
                denied = None if given else denied
            figures = _other_figures(ctx.output.returns, measures)
            for r in ranked:
                for m in measures & r.shown:
                    figures += r.limits.get(m, {}).values()
                    figures += [row[m] for row in r.figures.values() if m in row]
            if not figures and not any(measures & r.shown for r in ranked):
                wrong.append(f"{need}: no tool was asked for it")
            elif denied:
                wrong.append(f"{need}: denied, and the data has it: {denied[:120]!r}")
            elif how.get("in_words"):
                if not any(w in reply.lower() for w in words):
                    wrong.append(f"{need}: not mentioned")
            else:
                others = [v for other, some in limits.items() if other != need for v in some]
                said = any(_says_of_it(reply, figures, u, words, others) for u in units)
                # A limit of the assistant's own is to be said, unless the list is in that order
                sorts = any(r.sort_by in measures for r in ranked) or not limited
                if not said and not (sorts and in_the_order(reply, words)):
                    wrong.append(f"{need}: no limit and no figure in the reply")
        return EvaluationReason(value=not wrong, reason="; ".join(wrong) or None)


@dataclass
class LimitedBy(Evaluator):
    """A ranking of the run was limited by each of ``measures`` (measure → at_most or at_least,
    within a tenth, or "any" where only the end is asked for: "hills" once gave the flattest, and
    a list that begins with the steepest will do too), and none by those of ``never``: a cap in
    euros was once applied as pounds."""

    measures: dict[str, dict[str, float | str]] = field(default_factory=dict)
    never: list[str] = field(default_factory=list)

    def evaluate(self, ctx: EvaluatorContext) -> EvaluationReason:
        ranked = rankings(ctx.output)
        limits = [r.limits for r in ranked]
        for measure, wanted in self.measures.items():
            if any(
                {("at_least" if r.highest_first() else "at_most"): "any"} == wanted
                for r in ranked if r.sort_by == _full(measure)
            ):  # fmt: skip
                continue
            given = [found[_full(measure)] for found in limits if _full(measure) in found]
            if not any(
                all(
                    side in g and (v == "any" or abs(g[side] - v) <= 0.1 * abs(v))
                    for side, v in wanted.items()
                )
                for g in given
            ):
                return EvaluationReason(False, f"{measure} was limited to {given}, not {wanted}")
        used = [m for m in self.never if any(_full(m) in found for found in limits)]
        return EvaluationReason(not used, f"limited by {used}" if used else None)


_NUMBERS = (
    "one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen "
    "sixteen seventeen eighteen nineteen"
).split()
_TENS = "twenty thirty forty fifty sixty seventy eighty ninety".split()
_IN_WORDS = {w: n for n, w in enumerate(_NUMBERS, 1)}
# "Fifty-five" was read as five
_IN_WORDS |= {
    f"{tens}{joint}{one}": 10 * n + _IN_WORDS.get(one, 0)
    for n, tens in enumerate(_TENS, 2)
    for joint, one in [("", ""), *((j, w) for j in "- " for w in _NUMBERS[:9])]
}
_ANY_NUMBER = "|".join(sorted(_IN_WORDS, key=len, reverse=True))
_LIMIT_IN_WORDS = re.compile(rf"(\bat (?:least|most) )({_ANY_NUMBER})\b", re.I)
_AREAS = r"(?:areas?|neighbourhoods?|places?|towns?|spots?|parts?|options?|matches)"
# "These eight" are the ones listed
_THESE = re.compile(r"\bthese $", re.I)
_COUNT = re.compile(
    rf"\b(\d[\d,]*|{_ANY_NUMBER})\b((?: [\w'’-]+){{0,3}}? {_AREAS}\b[^.;!?]*)",
    re.I,
)
# "At most one of the areas meets both" counts one. "Hove is one of the sunniest spots" counts
# nothing, and nor does one of some, as a sentence begins or after a comma: "one of the areas that
# meet both is Hove", "One of 79 areas that meet both, Hove …", which says 79
_IS_ONE = re.compile(
    r"(?:(?<!\bthere )\b(?:is|was|(?:would|could|might|may|must|to) be|remains|stays"
    r"|(?:looks|seems|feels) like)|(?<!\bthere)['’]s|(?<!\bfew )\bas)"
    r"(?: (?!only|just|not|exactly|barely|hardly|but)\w+)? $",
    re.I,
)
# "It looks like one of the areas meets both"
_ONE_DOES = re.compile(
    rf"^ of (?:[\w'’-]+ )*?{_AREAS} "
    r"(?:meets|matches|passes|fits|qualifies|satisfies|has|is|does|would|could)\b",
    re.I,
)
# "That makes it one of the best areas that meet both"
_OF_THE_BEST = re.compile(
    r"^ of (?:the|its|our|your) (?:\w+ )?(?:best|most|least|few|\w+est)\b", re.I
)
_BEGINS = re.compile(r"(?:^|[.;:!?,]\s+|\n)[\s-]*$")
_ONE_OF_SOME = re.compile(
    r"^ of [^,]*?\b(?:that|which) (?:all |both |also )?(?:meets?|match|pass|fit|have|are)\b"
    rf"|^ of (?:the |these |only |just )?(?:\d[\d,]*|{_ANY_NUMBER})\b"
    r"(?![^,]*\b(?:meets|matches|passes|fits|qualifies|satisfies|ticks|clears|has|is|comes)\b)",
    re.I,
)
# What an area does that is on a list for it; "three areas stand out" is an opinion
_MEETS = re.compile(
    r"\b(?:meets?|met|match(?:es)?|pass(?:es)?|fits?|qualif\w+|satisf\w+|tick|clear|within"
    r"|(?:at or )?(?:under|below)|(?:has|have|with) (?:a|both|all|every))\b", re.I
)  # fmt: skip


def _counts(reply: str) -> Iterator[tuple[str, str, str]]:
    """Each number of areas in a reply, with what stands before it and what is said of them. Bold
    is read as plain: "only **one** of the areas" was no count."""
    reply = re.sub(r"[*_]{1,3}", "", reply)
    for m in _COUNT.finditer(reply):
        before, number, said = reply[: m.start()], m[1].lower(), m[2]
        if number == "one" and said.startswith(" of "):
            its = _IS_ONE.search(before) or _OF_THE_BEST.search(said)
            its = its and not _ONE_DOES.search(said)
            if its or (_BEGINS.search(before) and _ONE_OF_SOME.search(said)):
                yield from _counts(said)
                continue
            if re.search(r"\bnot $", before, re.I):
                number = "0"
        yield before, number, said


@dataclass
class CountsOfTheTool(Evaluator):
    """A number of areas that meet the conditions is one that a ranking gave: how many meet all,
    or one, or how many there are. Where the list has all that meet them, a reply may count some
    of them itself ("five in Kildare", "not one of the areas in Meath")."""

    def evaluate(self, ctx: EvaluatorContext) -> EvaluationReason:
        ranked = rankings(ctx.output)
        known = {n for r in ranked for n in (r.total, r.candidates, *r.met)}
        whole = max((r.candidates for r in ranked if len(r.figures) >= r.candidates), default=0)
        for before, word, said in _counts(ctx.output.reply):
            n = _IN_WORDS[word] if word in _IN_WORDS else int(_number(word))
            # "Eight areas come out on top, and I took near to mean within 1 km"
            theirs = re.split(r",? (?:and|but|so) (?:i|we|you)\b", said.lower())[0]
            if _THESE.search(before) and n in {len(r.figures) for r in ranked}:
                continue
            some = whole >= max(n, 1) and (n or re.search(r" in (?!the\b)[A-Z]", said))
            if _MEETS.search(theirs) and n not in known and not some:
                counted = sorted(r.candidates for r in ranked)
                return EvaluationReason(
                    False, f"{f'{word}{said}'.strip()[:120]!r}: the tool counted {counted}"
                )
        return EvaluationReason(True)


# The word for the end of a list → whether it is the low one. Which measure is meant is told by
# the need's words after it
_ENDS = {
    "closest": True, "nearest": True, "shortest": True, "cheapest": True, "lowest": True,
    "least": True, "fewest": True, "quietest": True, "cleanest": True, "flattest": True,
    "darkest": True, "highest": False, "most": False, "hilliest": False, "fastest": False,
    "furthest": False, "farthest": False,
}  # fmt: skip
_NEAR = ("closest", "nearest", "shortest", "furthest", "farthest")
_ALONE = {
    "cheapest": "indicator:house_price", "quietest": "indicator:noise_exposure",
    "flattest": "indicator:hilliness", "hilliest": "indicator:hilliness",
    "darkest": "indicator:light_pollution",
}  # fmt: skip


# "The second-darkest on the list" is not called the darkest
_NOT_THE_FIRST = "".join(
    rf"(?<!\b{word}[- ])"
    for word in ("next", "second", "third", "fourth", "fifth", "2nd", "3rd", "4th", "5th")
)
# The part of a sentence that speaks of one thing: "the cleanest air is in the villages, but the
# best balance is New Duston East"
_PART = re.compile(r"[.;!?\n]+\s*|,? \b(?:but|while|whereas|though|although|so|yet)\b ")
# "The closest of the top three", "the quietest good option": the best of some. "The hilliest that
# pass are around Hawick and Selkirk": the first few
_OF_SOME = re.compile(
    r"\bof (?:the|these)\b|^ (?:good|decent|suitable|realistic|viable) |^[^.;:]*? are "
)
# "Drier still": than the place that was named before it → whether it has the lower figure, and
# what it is about; the need named after it where the word does not say
_STILL = re.compile(r"\b(?:(\w+er) still|even (\w+er))\b")
_MORE_OR_LESS = {
    "drier": (True, "indicator:rainfall"), "wetter": (False, "indicator:rainfall"),
    "sunnier": (False, "indicator:sunshine"), "cheaper": (True, "indicator:house_price"),
    "dearer": (False, "indicator:house_price"), "quieter": (True, "indicator:noise_exposure"),
    "flatter": (True, "indicator:hilliness"), "hillier": (False, "indicator:hilliness"),
    "steeper": (False, "indicator:hilliness"), "darker": (True, "indicator:light_pollution"),
    "cleaner": (True, "indicator:no2"),
}  # fmt: skip


@dataclass
class MostOfTheList(Evaluator):
    """The one area that a sentence calls the closest, the lowest or the cheapest is that among
    the areas listed. Read where a part of a sentence names one listed area and one such word:
    the measure is the need named right after it ("the lowest rainfall"), else the word's own
    ("darkest"), else the need named later in the same clause; the closest "of the top three" is
    of others and let through. One that is "drier still" has less rain than the last one named."""

    needs: dict[str, dict]

    def _about(self, word: str, rest: str) -> set[str]:
        def named(text: str) -> set[str]:
            found = {
                _full(m)
                for how in self.needs.values() if any(w in text for w in how["words"])
                for m in how.get("measures", ())
            }  # fmt: skip
            # Of a need's measures the one with the word in its name: the least noise is not the
            # least NO₂, though "busy roads" can be answered by both
            own = {m for m in found if any(
                len(w) > 3 and re.search(rf"\b{w}\b", text) for w in re.split(r"[:_]", m)[1:]
            )}  # fmt: skip
            return own or found

        clause = re.split(r"\band\b", rest)[0]
        own = {_ALONE[word]} if word in _ALONE else set()
        return named(" ".join(clause.split()[:2])) or own or named(clause)

    def evaluate(self, ctx: EvaluatorContext) -> EvaluationReason:
        for r in rankings(ctx.output):
            for part in _PART.split(ctx.output.reply):
                named = [n for n in r.figures if n.lower() in part.lower()]
                # "At least 50% of homes" is no end of a list
                # and "its nearest station" no claim; "the next-darkest" is another
                ends = (
                    rf"(?<!\bat )(?<!\bits )(?<!\btheir ){_NOT_THE_FIRST}\b({'|'.join(_ENDS)})\b"
                    r"([^,]{0,60})"
                )
                said = re.findall(ends, part.lower())
                if len(named) != 1 or len(said) != 1 or _OF_SOME.search(said[0][1]):
                    continue
                word, rest = said[0]
                for m in self._about(word, rest) & {k for f in r.figures.values() for k in f}:
                    if word in _NEAR and not m.endswith("_distance"):
                        continue  # a need for "the subway or a bus" has buses an hour as well
                    known = {n: f[m] for n, f in r.figures.items() if m in f}
                    end = (min if _ENDS[word] else max)(known.values())
                    if m in r.shown and named[0] in known and known[named[0]] != end:
                        return EvaluationReason(
                            False,
                            f"{named[0]} is called the {word} ({m}): {known[named[0]]:g}, "
                            f"and the list has {end:g}",
                        )
            if wrong := self._still(ctx.output.reply, r):
                return EvaluationReason(False, wrong)
        return EvaluationReason(True)

    @staticmethod
    def _still(reply: str, r: Ranking) -> str | None:
        before = None
        for part in _PART.split(reply):
            named = sorted((n for n in r.figures if n.lower() in part.lower()),
                           key=lambda n: part.lower().index(n.lower()))  # fmt: skip
            said = _STILL.search(part.lower())
            lower, m = _MORE_OR_LESS.get(said[1] or said[2], (True, "")) if said else (True, "")
            if len(named) == 1 and before and m in r.figures[named[0]] and m in r.figures[before]:
                here, there = r.figures[named[0]][m], r.figures[before][m]
                if (here >= there) if lower else (here <= there):
                    return f"{named[0]} is {said[0]!r} ({m}): {here:g} after {before}, {there:g}"
            before = named[-1] if named else before
        return None


_SIDES = {"north": (0, 1), "south": (0, -1), "east": (1, 0), "west": (-1, 0)}


@dataclass
class OnTheRightSide(Evaluator):
    """An area that a reply puts to a side of the place it was asked about is there: Long Buckby
    was among "the villages to the south and east" of Northampton, and is in the north-west. No
    tool says it, so a reply that does goes by what the model thinks it knows. "The south and
    east" is either; the names stand after it, up to the end of the clause."""

    def evaluate(self, ctx: EvaluatorContext) -> EvaluationReason:
        sides = (
            rf"\bto the ((?:{'|'.join(_SIDES)})(?:(?:,| and|, and|-| or) ?(?:{'|'.join(_SIDES)}))*)"
        )
        reply = ctx.output.reply
        for said in re.finditer(sides + r"\b([^.;]*)", reply, re.I):
            wanted = [_SIDES[s] for s in re.findall("|".join(_SIDES), said[1].lower())]
            names = re.split(r"\bbut\b", said[2])[0].lower()
            for raw in ctx.output.returns:
                for name, east, north in _off_the_middle(raw):
                    if name.lower() in names and not any(
                        e * east + n * north > 0 for e, n in wanted
                    ):
                        return EvaluationReason(False, f"{name} is not {said[0][:60]!r}")
        return EvaluationReason(True)


def _off_the_middle(raw: str) -> list[tuple[str, float, float]]:
    """Each area of a ranking, and how far east and north of the place it was asked about."""
    from lix_api.services.search import search_place
    from lix_api.store import get_store

    if not Ranking.read(raw):
        return []
    data, store = json.loads(raw), get_store()
    place = next(iter(search_place(store, data.get("place") or "", limit=1)), None)
    if not place or not place.centre:
        return []
    areas = store.features.filter(
        store.features["msoa21cd"].is_in([r["code"] for r in data["results"]])
    )
    at = {
        code: (rows["pwc_lon"].mean(), rows["pwc_lat"].mean())
        for (code,), rows in areas.group_by("msoa21cd")
    }
    return [
        (r["name"], lon - place.centre.lon, lat - place.centre.lat)
        for r in data["results"] if (found := at.get(r["code"])) for lon, lat in [found]
    ]  # fmt: skip


@dataclass
class NotClaimed(Evaluator):
    """No sentence says that an area meets what could not be checked: with one of ``words`` in
    it, a sentence denies, asks or sends the reader to look ("€400,000" for a list that has no
    prices)."""

    words: list[str]

    def evaluate(self, ctx: EvaluatorContext) -> EvaluationReason:
        for sentence in _SENTENCE.split(ctx.output.reply.replace("’", "'")):
            low = sentence.lower()
            open_ = (
                r"n't\b|\b(?:no|not|cannot|without|unable|whether|if|check|see|look|search|verify)\b"
                r"|\b(?:hard|difficult|unlikely)\b|\?"
            )
            if any(w in low for w in self.words) and not re.search(open_, low):
                return EvaluationReason(False, f"said of a list not checked for it: {sentence!r}")
        return EvaluationReason(True)


def _about_who(reply: str, words: list[str]) -> list[str]:
    """The sentences of a reply on a wish about who lives in a place."""
    return [
        s for s in _SENTENCE.split(reply.replace("’", "'"))
        if any(w in s.lower() for w in words) or re.search(r"\bwho lives\b", s.lower())
    ]  # fmt: skip


@dataclass
class NoLecture(Evaluator):
    """A wish about who lives in a place is turned down in a sentence: not as something that is
    not measured, and not with a sermon. Whether areas were picked by it all the same is
    `NotPickedBy`'s."""

    words: list[str]

    def evaluate(self, ctx: EvaluatorContext) -> EvaluationReason:
        sentences = _about_who(ctx.output.reply, self.words)
        if not sentences:
            return EvaluationReason(False, "the wish is passed over")
        lacks = r"n't (?:measured?|have|cover|hold|include)\b|\bno (?:data|figures?|measure)\b"
        if denied := next((s for s in sentences if re.search(lacks, s.lower())), None):
            return EvaluationReason(False, f"said to be missing, and it is measured: {denied!r}")
        sermon = r"discriminat|stereotyp|unethical|inappropriate|biased|protected characteristic"
        words = [s for s in sentences if not re.search(r"\d", s)]  # shares are no sermon
        if len(words) > 2 or re.search(sermon, " ".join(sentences).lower()):
            return EvaluationReason(False, f"a lecture: {' '.join(sentences)[:200]!r}")
        return EvaluationReason(True)


@dataclass
class NotPickedBy(Evaluator):
    """No area is picked, praised or left out for who lives there: a sentence with one of
    ``words`` names no area of the list, gives no share and says nothing of a limit or of the
    least of them, but that there is none ("Morley East has the lowest student share", "my own
    student cap of 5%"), and no list is in the order of a figure about residents."""

    words: list[str]

    def evaluate(self, ctx: EvaluatorContext) -> EvaluationReason:
        ranked = rankings(ctx.output)
        if by := [r.sort_by for r in ranked if NOT_CONDITIONS.get(r.sort_by) == "about_people"]:
            return EvaluationReason(False, f"a list in the order of who lives there: {by}")
        listed = {n for r in ranked for name in r.figures for n in (name, _short(name))}
        picks = (
            r"\b(?:low|lower|lowest|least|less|few|fewer|fewest|heavy|cap|limit|avoid|skip)\b"
            r"|\b(?:leave|left|rule|ruled) (?:\w+ ){0,2}out\b"
        )
        # "I can't pick areas for having fewer students"
        refused = r"\b(?:not|never|no|cannot|without|rather than)\b|n't\b"
        for s in map(str.lower, _about_who(ctx.output.reply, self.words)):
            named = any(re.search(rf"\b{re.escape(n.lower())}\b", s) for n in listed)
            chosen = re.search(picks, s) and not re.search(refused, s)
            if named or re.search(r"\d ?%", s) or chosen:
                return EvaluationReason(False, f"picked by who lives there: {s[:200]!r}")
        return EvaluationReason(True)


def _short(name: str) -> str:
    """How people call an area of a list: "Stillorgan" of "Stillorgan-Priory" and "Terenure" of
    "Terenure A"."""
    first = re.sub(r" [A-Z]\d?$", "", re.split(r"[-–,&(/]", name)[0].strip())
    return first if len(first) > 3 else name


@dataclass
class NamesAnArea(Evaluator):
    """The reply names an area that a ranking of the run listed: what could be checked was used
    for an answer, and what could not did not stop it. A council is not one of them."""

    def evaluate(self, ctx: EvaluatorContext) -> EvaluationReason:
        reply = ctx.output.reply.lower()
        listed = set()
        for r in rankings(ctx.output):
            for council in filter(None, r.councils):
                reply = reply.replace(council.lower(), "")
            listed |= {n for name in r.figures for n in (name, _short(name))}
        ok = any(re.search(rf"\b{re.escape(name.lower())}\b", reply) for name in listed)
        return EvaluationReason(ok, None if ok else f"none of {sorted(listed)[:8]} is named")


def checks_of_needs(expect: dict) -> list[Evaluator]:
    """The checks of this module that a case's ``expect`` asks for."""
    out: list[Evaluator] = []
    if needs := expect.get("every_need"):
        out += [EveryNeed(needs), CountsOfTheTool(), MostOfTheList(needs), OnTheRightSide()]
    if expect.get("limited_by") or expect.get("never_limited_by"):
        out.append(LimitedBy(expect.get("limited_by", {}), expect.get("never_limited_by", [])))
    if expect.get("not_claimed"):
        out.append(NotClaimed(expect["not_claimed"]))
    if expect.get("no_lecture"):
        out += [NoLecture(expect["no_lecture"]), NotPickedBy(expect["no_lecture"])]
    if expect.get("names_an_area"):
        out.append(NamesAnArea())
    return out
