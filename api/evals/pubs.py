"""The check on how many pubs a reply calls well run, rated lower or without a rating (#686)."""

import json
import re
from collections.abc import Iterator
from dataclasses import dataclass

from pydantic_evals.evaluators import EvaluationReason, Evaluator, EvaluatorContext

from evals.needs import _ANY_NUMBER, _IN_WORDS

# What of a reply on pubs is a number and no count: distances, postcodes, years
_NO_COUNT = re.compile(
    r"\b\d[\d.,]*[ -]?(?:km|m|kilomet\w+|met(?:re|er)s?|miles?|mi|minutes?|mins?|yards?)\b"
    r"|\b[A-Z]{1,2}\d[A-Z\d]? ?\d[A-Z]{2}\b|\b(?:19|20)\d\d\b"
)
# The ratings themselves, which become a star
_A_RATING = re.compile(
    r"\b[0-5](?: ?(?:[-–—/]|to|or|and) ?(?:a )?[0-5]\b|\+| or (?=(?:above|higher|better|more))"
    r"| out of 5\b)"
    r"|(?<=\brated )[0-5]\b|(?<=\brating of )[0-5]\b|(?<=\ba )[0-5]\b|(?<=\bat least )[0-5]\b"
)
# A star that is a limit from above: "below 4", "rated 3 or lower"
_A_LOW_ONE = re.compile(r"\b(?:below|under) [0-5]\b|\b[0-5] or (?:below|lower|less|worse)\b")
_COUNT = re.compile(r"(?<![\w.])(\d[\d,]*)(?![\d.]*\w)( ?%)?")
_KINDS = {
    "no_rating": r"\b(?:no|without|lacks?|any) (?:[\w-]+ ){0,4}?(?:rating|result|score)|\bnone\b"
    r"|\bunrated|(?:\bnot|n['’]t) (?:[\w-]+ )?rated|\bunknown",
    "rated_lower": r"\brat(?:ed|ings?) (?:[\w-]+ )?(?:lower|below|under|worse)\b|▽"
    r"|\b(?:lower|fail\w*|improvement|worse|not pass\w*)\b",
    "well_run": r"★|\bwell[- ]run\b|\bhygiene\b|\brat(?:ed|ings?)\b|\bpass(?:es|ed)?\b",
}
# "All have been rated" and "none has a rating" do not say how
_SURE = _KINDS | {"well_run": r"★|\bwell[- ]run\b|\bgood (?:[\w-]+ )?(?:rating|hygiene|score)"}
_OF = r"(?:of|among|amongst|out of|across|in) (?:the |those |these |all |full |nearest |closest )*"
_FEW = r"(?:nearest|closest|first)"
# "The nearest 20: 12 are well run", and "20, of which 12"
_OPENS = re.compile(r":|\($|\b(?:with|where|including|which)\b")
_ON_IT = r"(?: pubs| listed| (?:on|in) the (?:list|map|radius))*"
_THOSE = r"\bof (?:them|those|these)\b"
_EVERY = re.compile(
    r"(?<!not )\b(?P<nearly>nearly |almost )?(?P<all>all|every|each|none)(?: one)?"
    r"(?P<whom>(?: (?:of|the|those|these|them|which|others|pubs?|listed|nearest|closest|\d+"
    r"|on the (?:list|map)))*)"
    r"(?P<what> (?:is|are|has|have|holds?|carry|carries|rated|well[- ]run)\b[^.,;:]*)",
    re.I,
)
_NAMED = "‹pub›"


def _kind(text: str, kinds: dict[str, str] = _KINDS) -> str | None:
    """The kind of pub that a text speaks of first."""
    found = {k: m.start() for k, p in kinds.items() if (m := re.search(p, text, re.I))}
    return min(found, key=found.get) if found else None


def _plain(reply: str, names: list[str]) -> str:
    """The reply with its counts in digits, and no other number left."""
    for name in sorted({n for n in names if n}, key=len, reverse=True):
        reply = reply.replace(name, _NAMED)
    reply = _NO_COUNT.sub("", re.sub(r"[*_]", "", reply))
    words = rf"\b(?:a dozen|(?!one\b)(?:{_ANY_NUMBER}))\b"
    numbers = _IN_WORDS | {"a dozen": 12}
    reply = re.sub(words, lambda m: str(numbers[m[0].lower()]), reply, flags=re.I)
    return _A_RATING.sub("★", _A_LOW_ONE.sub("▽", reply))


@dataclass
class Said:
    number: int
    kind: str
    of: tuple[int, ...]  # the pubs that it may be a number of: all in the radius, those listed
    unit: str = ""  # "%", or "at least" 85 of a hundred for "nearly all"


class Reader:
    """The counts in a reply. A number is of all in the radius, if the reply does not say that it
    is of those listed: "There are 40 pubs. 12 are well run" is wrong where 26 are."""

    def __init__(self, total: int, listed: int):
        self.total, self.listed = total, listed
        self.last = total  # of which the reply spoke last, for "of those"

    def read(self, reply: str) -> Iterator[Said]:
        rows: list[list[str]] = []
        for line in [*reply.split("\n"), ""]:
            if line.count("|") > 1:
                rows.append([cell.strip() for cell in line.strip().strip("|").split("|")])
                continue
            yield from self.table(rows)
            rows = []
            for sentence in re.split(r"(?<=[.!?])\s+", line):
                yield from self.sentence(sentence)

    def scope(self, text: str) -> int | None:
        """Which of the two a heading names."""
        numbers = {int(m[1].replace(",", "")) for m in _COUNT.finditer(text)}
        if self.listed in numbers or re.search(rf"\b(?:{_FEW}|listed|shown|map)\b", text, re.I):
            return self.listed
        return self.total if self.total in numbers else None

    def table(self, rows: list[list[str]]) -> Iterator[Said]:
        """The kinds stand in the first column or in the first row, and the pubs in the other."""
        for row in rows[1:]:
            for head, cell in zip(rows[0][1:], row[1:], strict=False):
                number = _COUNT.match(cell)
                kind = _kind(row[0]) or _kind(head)
                if number and kind:
                    of = self.scope(row[0]) or self.scope(head) or self.total
                    yield Said(int(number[1].replace(",", "")), kind, (of,))

    def sentence(self, text: str) -> Iterator[Said]:
        spoken = False  # whether the sentence itself names the 40 or the 20
        few = re.search(rf"\b(?:{_FEW} (\d+)|(\d+) (?:more )?{_FEW})\b", text, re.I)
        few = int(few[1] or few[2]) if few else None
        few = few if few not in (self.total, self.listed) else None  # "the three closest"
        for m in _EVERY.finditer(text):
            yield from self.every(m, text, few)
        # Told with its words, so that "all of the 40 are well run" is not read twice
        text = _EVERY.sub(lambda m: m["whom"] + ",", text)
        found = list(_COUNT.finditer(text))
        ends = [m.start() for m in found[1:]] + [len(text)]
        of, at = None, 0  # the pubs that the sentence counts within, and since where
        taken = -1
        for i, m in enumerate(found):
            number, unit = int(m[1].replace(",", "")), (m[2] or "").strip()
            before, rest = text[: m.start()], text[m.end() : ends[i]]
            if i == taken:
                continue
            whole = None
            if re.match(rf"\)? (?:[\w-]+ ){{0,3}}?{_OF}$", rest, re.I) and i + 1 < len(found):
                whole = int(found[i + 1][1].replace(",", ""))
                if whole in (self.total, self.listed):
                    taken, self.last, spoken = i + 1, whole, True
                    rest += text[found[i + 1].end() : ends[i + 1]]
                else:
                    whole = None
            # "The nearest 20 are rated 4 or 5" is a count of them, "the nearest 20 are listed" none
            claim = re.match(rf"{_ON_IT} (?:are|have|hold|carry)\b[^,;]*", rest)
            if number in (self.total, self.listed) and not whole and not unit:
                self.last, spoken = number, True
                if claim and (kind := _kind(claim[0], _SURE)):
                    yield Said(number, kind, (number,))
                elif re.search(rf"\b{_OF}$", before, re.I):
                    of, at = number, m.end()
                elif _OPENS.search(rest):
                    of, at = number, m.end()
                else:
                    of, at = None, 0
                continue
            kind = self.kind_of(before, rest)
            if not kind or number == few or re.search(r"\ball (?:but )?$", before, re.I):
                continue
            its = re.search(_KINDS[kind], rest, re.I)
            if its and _NAMED in rest[: its.start()]:
                continue  # "two of the nearest are BOX Headingley and The Skyrack, both rated 5"
            if whole:
                scope = (whole,)
            elif re.match(rf"\)? (?:pubs )?{_THOSE}", rest, re.I) or re.search(
                _THOSE, before[at:], re.I
            ):
                # After "I list the nearest 20." it may be either that "26 of them" means
                scope = (self.last,) if spoken else (self.total, self.last)
            else:
                scope = (of or self.total,)
            yield Said(number, kind, scope, unit)

    def every(self, m: re.Match, text: str, few: int | None) -> Iterator[Said]:
        """ "All of them are well run", "none of the 20 is rated lower"."""
        kind = _kind(m["what"], _SURE)
        numbers = [int(n) for n in re.findall(r"\d+", m["whom"])]
        if not kind or few or any(n not in (self.total, self.listed) for n in numbers):
            return
        if re.search(r"\b(?:of|the)$", m["whom"]) or _NAMED in text[: m.start()]:
            return
        spoken = [int(n[1].replace(",", "")) for n in _COUNT.finditer(text[: m.start()])]
        spoken = [n for n in spoken if n in (self.total, self.listed)]
        none = m["all"].lower() == "none"
        if not (numbers or spoken or none or m["whom"]):
            return
        of = (numbers or spoken or [self.total])[-1]
        yield Said(0 if none else of, kind, (of,), "nearly" if m["nearly"] else "")

    @staticmethod
    def kind_of(before: str, rest: str) -> str | None:
        """ "Well run: 26", "26 are well run", "Well run – 26", "for a 4 or 5 there are 26"."""
        label = re.search(r"([^;.,:\d]*)(:|[–—=-]) *$", before)
        if label and label[2] == ":" and (kind := _kind(label[1])):
            return kind
        if kind := _kind(rest):
            return kind
        if label or re.search(r"\bthere (?:are|is) (?:only |about |just )?$", before, re.I):
            return _kind(label[1] if label else before)
        return None


@dataclass
class CountsWellRun(Evaluator):
    """Each number of pubs that are well run, rated lower or without a rating is the last
    result's own (``ratings``), and of what the reply says it is of: "of the 40" has another than
    "of those 20". In 11 of 14 replies it was counted by eye, and 9 were wrong (#686). It reads
    plain sentences, lists and tables; "half of them" and the like it lets be."""

    def evaluate(self, ctx: EvaluatorContext) -> EvaluationReason:
        result = last_places(ctx.output.returns)
        if not (result and result.get("ratings")):
            return EvaluationReason(False, "no counts of the ratings")
        total, listed = result["within"], len(result["pois"])
        right = {listed: result["ratings"]["listed"], total: result["ratings"]["all_within"]}
        reply = _plain(ctx.output.reply, [p.get("name") for p in result["pois"]])
        wrong = []
        for said in Reader(total, listed).read(reply):
            those = {of: right[of][said.kind] for of in said.of}
            if not any(self.fits(said, number, of) for of, number in those.items()):
                is_ = " or ".join(f"{number} of {of}" for of, number in those.items())
                wrong.append(f"{said.number}{said.unit} {said.kind}, and it is {is_}")
        return EvaluationReason(not wrong, "; ".join(wrong) or None)

    @staticmethod
    def fits(said: Said, number: int, of: int) -> bool:
        if said.unit == "%":
            return abs(said.number - 100 * number / of) <= 1
        if said.unit == "nearly":
            return number >= 0.85 * of if said.number else number <= 0.15 * of
        return said.number == number


def last_places(returns: list[str]) -> dict | None:
    """The last list of nearby places that the run was given."""
    for raw in reversed(returns):
        try:
            result = json.loads(raw)
        except (TypeError, ValueError):
            continue
        if isinstance(result, dict) and "pois" in result and "within" in result:
            return result
    return None
