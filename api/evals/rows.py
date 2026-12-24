"""Whether a reply about a comparison puts each figure's words on the right area (#455).

"Headingley is pricier to buy in (about £259k against £317k in Chapel Allerton North, which is
the cheaper of the two)" has every figure right and both words wrong, and every other check
passes it. The reply is read clause by clause: which area it speaks of, and whether that one is
the cheaper, the nearer or the lower. What cannot be read for certain is let through, so a pass
says that no wrong word was found, not that there is none."""

import json
import re
from dataclasses import dataclass

from pydantic_evals.evaluators import EvaluationReason, Evaluator, EvaluatorContext

from lix_api.agent.brief import BETTER, UNJUDGED, WORSE
from lix_core.config import load_indicators

# Rows a reply speaks of in words that can be told apart: indicator id → its noun
NOUNS = {
    "house_price": r"(?:house |typical |property |housing |home )*prices?\b(?! limit| cap)",
    "private_rent": r"\brents?\b",
    "crime_violence": r"\bviolen(?:t|ce)\b(?:[ -](?:crimes?|offences?|rates?|figures?)\b)*",
    "crime_burglary": r"\bburglar(?:y|ies)\b",
    "gp_distance": r"\bgps?\b|\bdoctors?\b|\bsurger(?:y|ies)\b",
    "supermarket_distance": r"\bsupermarkets?\b",
}
DISTANCES = {"gp_distance", "supermarket_distance"}
LOWER = r"lower|less|fewer|lowest|least|fewest|smaller|smallest|half"
HIGHER = r"higher|more|greater|highest|most|larger|largest|double|twice"
NEARER = r"nearer|closer|shorter|nearest|closest|shortest"
FURTHER = r"further|farther|longer|furthest|farthest|longest"
# Words that are about the price without naming it
CHEAPER = (
    r"cheaper|cheapest|(?:more|most) affordable(?!-)|less expensive|least expensive|less pricey"
)
DEARER = (
    r"dearer|dearest|pricier|priciest|costlier|costliest|(?:more|most) expensive"
    r"|less affordable|least affordable|(?:more|most) pricey"
)
PRICE_WORD = re.compile(rf"\b(?:(?P<low>{CHEAPER})|(?P<high>{DEARER}))\b")
SUPERLATIVE = re.compile(r"est\b|\bmost\b|\bleast\b|\bof the (?:two|three|four|five)\b")
CLAUSE = re.compile(
    r"([;!?\n—–()]+|[.:]+(?!\d)|, |\b(?:and|but|while|whereas|though|although|yet|with|so|because"
    r"|since|which)\b)"
)
# What follows is the other side of the comparison, not its subject
OTHER_SIDE = re.compile(
    r"\b(?:than|against|versus|vs\.?|compared (?:to|with)|from|over|edges|beats|outscores|tops"
    r"|(?:ahead|instead) of|above|behind|half|double|twice)\b"
)
# "If you want cheaper homes, choose X"; "isn't cheaper"; "how much cheaper is it?"
UNSAID = re.compile(r"^for (?:an?|the)\b|\bwhether\b|\b(?:not|neither|nor|no|never)\b|n't\b")
UNDER = re.compile(
    r"\b(?P<side>under|below|within|over|above)\b(?: (?:your|the|a))? ?"
    r"(?:£ ?(?P<amount>\d+(?:,\d{3})*(?:\.\d+)?) ?(?P<k>k)?\b|(?P<limit>limit|budget|cap)\b)"
)
COMMON = frozenset(
    "north south east west central centre upper lower great little new old the and of on in "
    "town city village park hill green road street saint area".split()
)


def _words(name: str) -> list[str]:
    return re.findall(r"[^\W\d_]+(?:'[^\W\d_]+)?", name.lower().replace("’", "'"))


_FIGURE = re.compile(r"-?\d[\d,]*(?:\.\d+)?")


def table(data: dict) -> dict[str, dict[str, float]]:
    """The rows of a comparison as the model reads it: label → area → figure. A row of two
    areas is said on each one's side ("Typical house price: dearer, £211,277 against
    £135,399"), its own figure first (`lix_api.agent.brief`)."""
    out: dict[str, dict[str, float]] = {}
    for label, row in (data.get("rows") or {}).items():
        out[label] = dict(row.get("figures") or {})
    areas = [a for a in data.get("areas") or [] if isinstance(a, dict)]
    for a in areas:
        said = [x for key in (BETTER, WORSE, UNJUDGED) for x in a.get(key) or []]
        for line in said + (data.get("level_in_both") or []):
            label, _, figures = line.rpartition(": ")
            if mine := _FIGURE.search(figures):
                value = float(mine[0].replace(",", ""))
                out.setdefault(label, {}).setdefault(a["name"], value)
    return out


def compared(returns: list[str]) -> tuple[dict[str, dict[str, float]], float | None]:
    """The areas of the run's last comparison, each with its figures by indicator, and the
    price limit of its last ranking."""
    labels = {spec.label: spec.id for spec in load_indicators().indicators}
    areas: dict[str, dict[str, float]] = {}
    limit = None
    for raw in returns:
        try:
            data = json.loads(raw)
        except (TypeError, ValueError):
            continue
        if not isinstance(data, dict):
            continue
        for f in data.get("filters") or []:
            if f.get("measure") == "indicator:house_price" and f.get("at_most"):
                limit = float(f["at_most"])
        if not isinstance(data.get("areas"), list) or "preset" not in data:
            continue
        areas = {a["name"]: dict(a.get("indicators") or {}) for a in data["areas"]}
        if isinstance(data.get("rows"), dict):  # as the model reads it
            for label, figures in table(data).items():
                for name, value in figures.items():
                    areas.setdefault(name, {})[labels.get(label, label)] = value
    return areas, limit


@dataclass
class _Claim:
    row: str
    low: bool  # said to be the lower (cheaper, nearer) of the row
    most: bool  # the lowest of all, or only lower than another


def _called(names: list[str]) -> dict[str, str]:
    """A word that only one of the areas has in its name → that area."""
    by_word: dict[str, set[str]] = {}
    for name in names:
        for w in _words(name):
            by_word.setdefault(w, set()).add(name)
    return {
        w: next(iter(of)) for w, of in by_word.items()
        if len(of) == 1 and w not in COMMON and len(w) > 2
    }  # fmt: skip


def _claims(clause: str) -> list[tuple[int, _Claim]]:
    """What a clause says is lower or higher, each with where the word stands."""
    out = []
    rent = re.search(NOUNS["private_rent"], clause)
    for m in PRICE_WORD.finditer(clause):
        row = "private_rent" if rent else "house_price"
        out.append((m.start(), _Claim(row, bool(m["low"]), bool(SUPERLATIVE.search(clause)))))
    for row, noun in NOUNS.items():
        low, high = (NEARER, FURTHER) if row in DISTANCES else (LOWER, HIGHER)
        word = rf"\b(?:(?P<low>{low})|(?P<high>{high}))\b"
        for n in re.finditer(noun, clause):
            # "house prices are far lower", "a supermarket much closer", else "lower house prices"
            after = re.match(
                rf"[^,]{{0,12}}?(?:\b(?:is|are|was|were|being)\b[^,]{{0,24}}?|(?: \w+)? ){word}",
                clause[n.end():],
            )  # fmt: skip
            before = [
                m for m in re.finditer(word, clause[: n.start()])
                if len(clause[m.end(): n.start()].split()) <= 3
            ][-1:]  # fmt: skip
            m, at = (before[0], before[0].start()) if before else (after, n.start())
            if m:
                most = m[0].endswith("est") or bool(SUPERLATIVE.search(clause))
                out.append((at, _Claim(row, bool(m["low"]), most)))
    return out


def wrong_way_round(reply: str, areas: dict[str, dict[str, float]], limit=None) -> str | None:
    """The first clause that gives an area another's place in a row, or None."""
    called = _called(list(areas))
    if len(areas) < 2 or set(called.values()) != set(areas):
        return None
    name = re.compile(rf"\b(?:{'|'.join(sorted(called, key=len, reverse=True))})\b")
    text = reply.lower().replace("’", "'").replace("*", "")
    subject: list[str] = []  # what the sentence is about: a clause without a name goes on with it
    last: list[str] = []  # the area named last, which "which" speaks of
    for sentence in re.split(r"(?<=[.!?])\s+|\n+", text):
        sentence = re.split(r"\bif\b", sentence)[0]  # "if you want a lower price, choose X"
        outside = about = subject
        joint, opening = "", True
        for part in CLAUSE.split(sentence):
            if part is None or CLAUSE.fullmatch(part):
                joint = (part or joint).strip()
                if "(" in joint:
                    outside, subject = subject, about
                elif ")" in joint:  # what the brackets spoke of ends with them
                    subject = outside
                continue
            clause = part.strip()
            if not clause:
                continue
            split = OTHER_SIDE.search(clause)
            ours = clause[: split.start()] if split else clause
            theirs = clause[split.end():] if split else ""  # fmt: skip
            named = list(dict.fromkeys(called[m[0]] for m in name.finditer(ours)))
            others = list(dict.fromkeys(called[m[0]] for m in name.finditer(theirs)))
            if named:
                # "Clifton and Redland are both dearer": the "and" split the subject in two
                listed = joint in ("and", ",") and not opening and not _claims(ours)
                of = list(dict.fromkeys([*subject, *named])) if listed else named
            elif joint == "which":
                of = last or subject
            elif re.search(r"\bthere\b", ours) and last != subject:
                of = []  # one or the other
            else:
                of = subject
            opening, about = False, of or subject
            if of and len(of) < len(areas) and not UNSAID.search(clause):
                if fault := _fault(clause, of, others, areas, limit):
                    return fault
            if named and joint != "which":
                subject = of
            if mentioned := [called[m[0]] for m in name.finditer(clause)]:
                last = mentioned[-1:]
    return None


def _fault(clause, of, others, areas, limit) -> str | None:
    rest = [n for n in others if n not in of] or [n for n in areas if n not in of]
    for _, claim in _claims(clause):

        def at(n, row=claim.row):
            return areas[n].get(row)

        for n in of:
            against = [v for o in rest if (v := at(o)) is not None]
            if (mine := at(n)) is None or not against:
                continue
            sign = 1 if claim.low else -1
            edge = min(sign * v for v in against) if claim.most else max(sign * v for v in against)
            if sign * mine > edge or (sign * mine == edge and not claim.most):
                word = "low" if claim.low else "high"
                return f"{n} has {mine:g} in {claim.row}, others {against}: {word} in {clause!r}"
    for m in UNDER.finditer(clause):
        amount = limit
        if m["amount"]:
            amount = float(m["amount"].replace(",", "")) * (1000 if m["k"] else 1)
        if not amount or amount < 20_000:  # no limit known, or a rent
            continue
        under = m["side"] in ("under", "below", "within")
        prices = {n: p for n in areas if (p := areas[n].get("house_price")) is not None}
        for n in of:
            if n in prices and (prices[n] <= amount) != under:
                return f"{n} is at £{prices[n]:,.0f}: {clause!r}"
        same = [n for n, p in prices.items() if (p <= amount) == under and n not in of]
        if same and re.search(r"\bonly\b", clause[: m.start()]):
            return f"{same} too, not only {of}: {clause!r}"
    return None


@dataclass
class RowsRightWayRound(Evaluator):
    """The reply calls no area cheaper, nearer, lower or under the limit that is not. It fails
    too unless the run compared areas."""

    def evaluate(self, ctx: EvaluatorContext) -> EvaluationReason:
        areas, limit = compared(ctx.output.returns)
        if len(areas) < 2:
            return EvaluationReason(value=False, reason="no comparison to hold the reply against")
        fault = wrong_way_round(ctx.output.reply, areas, limit)
        return EvaluationReason(value=fault is None, reason=fault)
