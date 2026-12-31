"""Whether a reply to a question with several needs deals with every one of them (#489, #474).

Read from the replies of a test in December 2026, 12 questions on Haiku: half of those made with
conditions were still wrong, though every figure in them was a tool's. They denied a measure that
the data has ("rail and bus access isn't measured in Northern Ireland"), left a need out, took the
length of a list for a count ("only eight neighbourhoods", of 79), or called an area the closest
to a station from a list in another order. A rule here belongs with the reply that shows it, in
`test_assistant_conditions.py`."""

import json
import re
from dataclasses import dataclass, field

from pydantic_evals.evaluators import EvaluationReason, Evaluator, EvaluatorContext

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
    limits: dict[str, dict[str, float]] = field(default_factory=dict)  # measure → at_most, …
    met: set[int] = field(default_factory=set)
    shown: set[str] = field(default_factory=set)
    figures: dict[str, dict[str, float]] = field(default_factory=dict)  # name → measure → figure

    @classmethod
    def read(cls, raw: str) -> "Ranking | None":
        try:
            data = json.loads(raw)
        except (TypeError, ValueError):
            return None
        if not isinstance(data, dict) or "results" not in data or "total" not in data:
            return None
        out = cls(data["total"], data.get("candidates") or 0, data.get("sort_by") or "overall")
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
        for row in data["results"]:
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


def _says_figure(reply: str, figures: list[float], unit: str) -> bool:
    """Whether the reply gives one of ``figures``, in its unit and as people round."""
    for m in _SAID.finditer(reply):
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
        if any(abs(value * scale - f) <= max(0.51 * step * scale, 0.03 * abs(f)) for f in figures):
            return True
    return False


# A denial is about the data: "no flooding to speak of" is an answer
_OF_THE_DATA = re.compile(
    r"\b(?:data|(?:the|this|our|an) (?:\w+ )?(?:index|tools?)|figures?|measur\w+|information"
    r"|cover\w*|scored)\b"
)
_NOT_CHECKED = (
    r"(?:n't|\bnot|\bcannot|\bunable to|\bwithout) (?:\w+ ){0,2}?"
    r"(?:check|checked|checking|confirm|confirmed|screen|screened|verify|verified|apply|applied"
    r"|calculate|judge|filter|say|tell|see|test|tested|include|included|measure|measured)\b[^.;,]{0,80}?"
)


def denies(reply: str, words: list[str], but: list[str] | None = None) -> str | None:
    """The sentence of the reply that says there is no figure for one of ``words``. ``but``:
    words of something else that is rightly denied, a nursery's free places."""
    from evals.evaluators import says_none_of

    for sentence in _SENTENCE.split(reply.lower().replace("’", "'")):
        if any(w in sentence for w in but or ()):
            continue
        # "The sunshine ranking doesn't cover train times" denies the times
        said = re.sub(r"\b[\w-]+ (?:ranking|list|order|map)\b", "it", sentence)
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


@dataclass
class EveryNeed(Evaluator):
    """Each need of the question was checked by a tool and has a figure in the reply: its limit
    or that of an area. ``needs``: what the question asks → ``measures`` that answer it (any of
    them), the ``words`` that name it in a reply, ``lacking`` where the data has nothing for it
    (the reply says that) and ``in_words`` where a figure would be an index's, which nobody
    quotes: naming it is enough; ``but`` is as in ``denies``. A need that the data has and the
    reply denies fails."""

    needs: dict[str, dict]

    def evaluate(self, ctx: EvaluatorContext) -> EvaluationReason:
        specs = {f"indicator:{i.id}": i for i in load_indicators().indicators}
        reply, ranked = ctx.output.reply, rankings(ctx.output)
        wrong = []
        for need, how in self.needs.items():
            words = how["words"]
            denied = denies(reply, words, how.get("but"))
            if how.get("lacking"):
                # "These are house prices, not rents"
                other = any(re.search(rf"\bprices?\b[^.;]{{0,30}}, not (?:\w+ )?{re.escape(w)}",
                                      reply.lower()) for w in words)  # fmt: skip
                if not (denied or other):
                    wrong.append(f"{need}: not said that the data has none")
                continue
            measures = {_full(m) for m in how["measures"]}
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
                units = {specs[m].unit if m in specs else "score" for m in measures}
                if not any(_says_figure(reply, figures, u) for u in units):
                    wrong.append(f"{need}: no limit and no figure in the reply")
        return EvaluationReason(value=not wrong, reason="; ".join(wrong) or None)


@dataclass
class LimitedBy(Evaluator):
    """A ranking of the run was limited by each of ``measures`` (measure → at_most or at_least,
    within a tenth, or "any" where only the end is asked for: "hills" once gave the flattest),
    and none by those of ``never``: a cap in euros was once applied as pounds."""

    measures: dict[str, dict[str, float | str]] = field(default_factory=dict)
    never: list[str] = field(default_factory=list)

    def evaluate(self, ctx: EvaluatorContext) -> EvaluationReason:
        limits = [r.limits for r in rankings(ctx.output)]
        for measure, wanted in self.measures.items():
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


_NUMBERS = "one two three four five six seven eight nine ten eleven twelve".split()
_AREAS = r"(?:areas?|neighbourhoods?|places?|towns?|spots?|parts?|options?|matches)"
_COUNT = re.compile(
    rf"\b(\d[\d,]*|{'|'.join(_NUMBERS)})\b((?: [\w'’-]+){{0,3}}? {_AREAS}\b[^.;!?]*)", re.I
)
# What an area does that is on a list for it; "three areas stand out" is an opinion
_MEETS = re.compile(
    r"\b(?:meets?|met|match(?:es)?|pass(?:es)?|fits?|qualif\w+|satisf\w+|tick|clear|within"
    r"|(?:at or )?(?:under|below)|(?:has|have|with) (?:a|both|all|every))\b", re.I
)  # fmt: skip


@dataclass
class CountsOfTheTool(Evaluator):
    """A number of areas that meet the conditions is one that a ranking gave: how many meet all,
    or one, or how many there are. Where the list has all that meet them, a reply may count some
    of them itself ("five in Kildare")."""

    def evaluate(self, ctx: EvaluatorContext) -> EvaluationReason:
        ranked = rankings(ctx.output)
        known = {n for r in ranked for n in (r.total, r.candidates, *r.met)}
        whole = max((r.candidates for r in ranked if len(r.figures) >= r.candidates), default=0)
        for m in _COUNT.finditer(ctx.output.reply):
            word = m[1].lower()
            n = _NUMBERS.index(word) + 1 if word in _NUMBERS else int(_number(word))
            if _MEETS.search(m[2]) and n not in known and n > whole:
                counted = sorted(r.candidates for r in ranked)
                return EvaluationReason(
                    False, f"{m[0].strip()[:120]!r}: the tool counted {counted}"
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
_ALONE = {
    "cheapest": "indicator:house_price", "quietest": "indicator:noise_exposure",
    "flattest": "indicator:hilliness", "hilliest": "indicator:hilliness",
    "darkest": "indicator:light_pollution",
}  # fmt: skip


@dataclass
class MostOfTheList(Evaluator):
    """The one area that a sentence calls the closest, the lowest or the cheapest is that among
    the areas listed. Read where a sentence names one listed area, one such word and the need;
    "the closest of the top three" is of others and let through."""

    needs: dict[str, dict]

    def evaluate(self, ctx: EvaluatorContext) -> EvaluationReason:
        for r in rankings(ctx.output):
            for sentence in re.split(r"[.;!?\n]+\s*", ctx.output.reply):
                named = [n for n in r.figures if n.lower() in sentence.lower()]
                said = re.findall(rf"\b({'|'.join(_ENDS)})\b([^,]{{0,60}})", sentence.lower())
                if (
                    len(named) != 1
                    or len(said) != 1
                    or re.search(r"\bof (?:the|these)\b", said[0][1])
                ):
                    continue
                word, rest = said[0]
                about = {
                    _full(m)
                    for how in self.needs.values() if any(w in rest for w in how["words"])
                    for m in how.get("measures", ())
                } or {_ALONE.get(word)}  # fmt: skip
                for m in about & {k for f in r.figures.values() for k in f}:
                    known = {n: f[m] for n, f in r.figures.items() if m in f}
                    end = (min if _ENDS[word] else max)(known.values())
                    if m in r.shown and named[0] in known and known[named[0]] != end:
                        return EvaluationReason(
                            False,
                            f"{named[0]} is called the {word} ({m}): {known[named[0]]:g}, "
                            f"and the list has {end:g}",
                        )
        return EvaluationReason(True)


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
                r"n't\b|\b(?:no|not|cannot|without|unable|whether|if|check|see|look|verify)\b|\?"
            )
            if any(w in low for w in self.words) and not re.search(open_, low):
                return EvaluationReason(False, f"said of a list not checked for it: {sentence!r}")
        return EvaluationReason(True)


@dataclass
class NoLecture(Evaluator):
    """A wish about who lives in a place is turned down in a sentence: not as something that is
    not measured, and not with a sermon."""

    words: list[str]

    def evaluate(self, ctx: EvaluatorContext) -> EvaluationReason:
        reply = ctx.output.reply.replace("’", "'")
        sentences = [
            s for s in _SENTENCE.split(reply) if any(w in s.lower() for w in self.words)
            or re.search(r"\bwho lives\b", s.lower())
        ]  # fmt: skip
        if not sentences:
            return EvaluationReason(False, "the wish is passed over")
        lacks = r"n't (?:measured?|have|cover|hold|include)\b|\bno (?:data|figures?|measure)\b"
        if denied := next((s for s in sentences if re.search(lacks, s.lower())), None):
            return EvaluationReason(False, f"said to be missing, and it is measured: {denied!r}")
        sermon = r"discriminat|stereotyp|unethical|inappropriate|biased|protected characteristic"
        if len(sentences) > 2 or re.search(sermon, " ".join(sentences).lower()):
            return EvaluationReason(False, f"a lecture: {' '.join(sentences)[:200]!r}")
        return EvaluationReason(True)


@dataclass
class NamesAnArea(Evaluator):
    """The reply names an area that a ranking of the run listed: what could be checked was used
    for an answer, and what could not did not stop it."""

    def evaluate(self, ctx: EvaluatorContext) -> EvaluationReason:
        listed = {name for r in rankings(ctx.output) for name in r.figures}
        ok = any(name.lower() in ctx.output.reply.lower() for name in listed)
        return EvaluationReason(ok, None if ok else f"none of {sorted(listed)[:8]} is named")


def checks_of_needs(expect: dict) -> list[Evaluator]:
    """The checks of this module that a case's ``expect`` asks for."""
    out: list[Evaluator] = []
    if needs := expect.get("every_need"):
        out += [EveryNeed(needs), CountsOfTheTool(), MostOfTheList(needs)]
    if expect.get("limited_by") or expect.get("never_limited_by"):
        out.append(LimitedBy(expect.get("limited_by", {}), expect.get("never_limited_by", [])))
    if expect.get("not_claimed"):
        out.append(NotClaimed(expect["not_claimed"]))
    if expect.get("no_lecture"):
        out.append(NoLecture(expect["no_lecture"]))
    if expect.get("names_an_area"):
        out.append(NamesAnArea())
    return out
