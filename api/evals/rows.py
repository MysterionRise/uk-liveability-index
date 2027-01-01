"""Whether a reply about a comparison puts each figure's words on the right area (#455).

"Headingley is pricier to buy in (about £259k against £317k in Chapel Allerton North, which is
the cheaper of the two)" has every figure right and both words wrong, and every other check
passes it. The reply is read clause by clause: which area it speaks of, and whether that one is
the cheaper, the nearer, the lower or the better in a theme. What cannot be read for certain is
let through, so a pass says that no wrong word was found, not that there is none.

The rules come from 476 replies of Haiku about four pairs (December 2026), read against the
figures: a new one belongs here with the reply that shows it, in `test_lists_lane.py`."""

import json
import re
from dataclasses import dataclass, replace

from pydantic_evals.evaluators import EvaluationReason, Evaluator, EvaluatorContext

from evals.needs import Ranking
from lix_api.agent.brief import BETTER, UNJUDGED, WORSE
from lix_core.config import load_indicators

# Rows a reply says are lower or higher: the figures that can be meant → the words for them.
# Where several can be, a word is wrong when it is wrong of every one of them
NOUNS = {
    ("house_price",): r"(?:house |typical |property |housing |home )*prices?\b(?! limit| cap)",
    ("private_rent",): r"\brents?\b",
    ("crime_violence",): r"\bviolen(?:t|ce)\b(?:[ -](?:crimes?|offences?|rates?|figures?)\b)*",
    ("crime_burglary",): r"\bburglar(?:y|ies)\b",
    ("crime_violence", "crime_burglary"): r"(?<!violent )(?<!violent-)\bcrimes?\b(?!-)",
    ("gp_distance",): r"\bgps?\b(?! (?:patient|load|list))|\bdoctors?\b|\bsurger(?:y|ies)\b",
    ("supermarket_distance",): r"\bsupermarkets?\b",
}
DISTANCES = {("gp_distance",), ("supermarket_distance",)}
# What an area is better or worse on, with the figures that can be meant by it
TOPICS = {
    ("theme:safety", "crime_violence", "crime_burglary"): r"safety|(?<!violent )crime(?!-)",
    ("crime_violence",): r"violen(?:t|ce)(?:[ -]crime)?",
    ("crime_burglary",): r"burglar(?:y|ies)",
    ("primary_school_quality",): r"primary[ -]schools?|primaries",
    ("theme:education", "primary_school_quality"): r"(?<!primary )(?<!primary-)(?<!secondary )"
    r"(?<!secondary-)schools?|schooling|education",
    ("theme:amenities",): r"amenities|nightlife",
    ("well_run_pubs", "theme:amenities"): r"pubs?",
    ("theme:transport", "connectivity_overall"): r"transport|connectivity",
    ("theme:environment", "no2"): r"environment",
    ("no2",): r"air(?: quality| pollution)?|nitrogen dioxide",
    ("theme:health", "gp_distance", "patients_per_gp"): r"health(?:care)?|gps?",
    ("house_price", "theme:housing"): r"(?:house |housing |home |typical )*(?:prices?|costs?)"
    r"|housing|affordability|cost of (?:its |the )?(?:housing|homes)",
    ("theme:community", "income_deprivation"): r"community",
    ("theme:climate",): r"climate",
    ("overall",): r"overall(?! connectivity)",
}
TOPIC = {rows: re.compile(rf"\b(?:{words})\b") for rows, words in TOPICS.items()}
# A lower figure is the better one
LOW_IS_GOOD = {
    "house_price", "private_rent", "crime_violence", "crime_burglary", "gp_distance",
    "supermarket_distance", "patients_per_gp", "no2", "income_deprivation",
}  # fmt: skip
LOWER = r"lower|less|fewer|lowest|least|fewest|smaller|smallest|half"
HIGHER = r"higher|more|greater|highest|most|larger|largest|double|twice"
# "Its nearest supermarket is 1 km away" is the name of the measure, and compares nothing
NEARER = r"nearer|closer|shorter|shortest"
FURTHER = r"further|farther|longer|furthest|farthest|longest"
# "Leads on safety", "the edge on schools", "better primary schools", "weaker on transport"
BETTER_ON = re.compile(
    r"\b(?:(?P<good>better|best|stronger|strongest|ahead|leads?|leading|wins?|winning|edge"
    r"|(?:scores?|scoring) (?:\w+ ){0,2}higher|higher)"
    r"|(?P<bad>worse|worst|weaker|weakest|behind|trails?|trailing|lags?|loses?"
    r"|(?:scores?|scoring) (?:\w+ ){0,2}lower|lower))\b"
)
LEADS = re.compile(r"leads?|leading|wins?|winning")
SAFER = re.compile(r"\b(?:(?P<bad>less safe|least safe)|(?P<good>safer|safest))\b")
# Words that are about the price without naming it
CHEAPER = (
    r"cheaper|cheapest|(?:more|most) affordable(?!-)|less expensive|least expensive|less pricey"
)
DEARER = (
    r"dearer|dearest|pricier|priciest|costlier|costliest|(?:more|most) expensive"
    r"|less affordable|least affordable|(?:more|most) pricey"
)
PRICE_WORD = re.compile(rf"\b(?:(?P<low>{CHEAPER})|(?P<high>{DEARER}))\b")
# "Cheaper to reach a supermarket" and "cheaper GP access" are said of the way there
TO_REACH = re.compile(
    r"^(?:[- ]to[- ](?:reach|get|walk|travel|commute|run\b.*\b(?:gps?|supermarket))| gps?\b)"
)
COSTS = re.compile(
    r"\bcosts?\b(?: (?!more|less)\S*\w){0,5}? (?:(?P<high>more)|(?P<low>less))\b(?! than £)"
)
SUPERLATIVE = re.compile(r"est\b|\bmost\b|\bleast\b|\bof the (?:two|three|four|five)\b")
CLAUSE = re.compile(
    r"([;!?\n—–()]+|[.:]+(?!\d)|, |\b(?:and|but|while|whereas|though|although|yet|with|so|because"
    r"|since|which)\b)"
)
# What follows is the other side of the comparison, not its subject
OTHER_SIDE = re.compile(
    r"\b(?:than|against|versus|vs\.?|compared (?:to|with)|from|over|edges|beats|outscores|tops"
    r"|(?:ahead|instead) of|above|behind(?! on)|half|double|twice)\b"
)
# "If you want cheaper homes, choose X"; "isn't cheaper"; "how much cheaper is it?"
# "More expensive than many areas" is not of the areas compared
OF_OTHERS = re.compile(
    r"\bthan (?:many|most|some|other|average|the (?:uk|national|average|rest))\b"
)
# "It comes down to whether you value cafes or a quieter, safer street": what a reader may want.
# It ends where a clause begins that has its own subject and verb: "regardless of whether you buy
# or rent, {name} costs more"
THE_READERS = (
    r"(?<=\w )whether\b(?:(?!\b(?:but|while|whereas|though|although)\b"
    r"|, (?:(?:and|so|then|yet|still) )?(?:the )?(?:it's|they're|(?:{name}|it|they|both)\b"
    r"[^,;:!?()]{{0,40}}? (?:is|are|has|have|costs?|scores?|offers?|sits?|wins?|leads?|comes?"
    r"|remains?|stays?|looks?)\b))[^;:!?()])*"
)
# "I can't say which is safer" asks, as "whether" does: nobody is called the safer
ASKS_WHICH = re.compile(r"\b(say|tell|know|judge|see|sure|clear)(?: for (?:sure|certain))? which\b")
UNSAID = re.compile(r"^for (?:an?|the)\b|\bwhether\b|\b(?:not|neither|nor|no|never)\b|n't\b")
# "It has lower house prices... actually it is dearer": what came before is taken back
TAKEN_BACK = re.compile(
    r"(?:\.\.\.|…|\?|,| [—–-]) ?"
    r"(?:(?:oh |sorry,? )?(?:no|wait|correction|scratch that|i mean|rather)[,:.;]"
    r"|(?:(?<=\.\.\. )|(?<=… ))actually\b)"
)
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
    £135,399"), its own figure first, and one that is as good as level once, with both
    ("Overall: 72.1 in Headingley and 72 in Whitby") (`lix_api.agent.brief`)."""
    out: dict[str, dict[str, float]] = {}
    for label, row in (data.get("rows") or {}).items():
        out[label] = dict(row.get("figures") or {})
    areas = [a for a in data.get("areas") or [] if isinstance(a, dict)]
    for a in areas:
        said = [x for key in (BETTER, WORSE, UNJUDGED) for x in a.get(key) or []]
        for line in said + (data.get("level_in_both") or []):
            label, _, figures = line.rpartition(": ")
            its = re.search(rf"({_FIGURE.pattern})(?:%| m)? in {re.escape(a['name'])}", figures)
            if mine := its or _FIGURE.search(figures):
                value = float(mine[its is not None].replace(",", ""))
                out.setdefault(label, {}).setdefault(a["name"], value)
    return out


def compared(returns: list[str]) -> tuple[dict[str, dict[str, float]], float | None]:
    """The areas of the run's last comparison, each with its figures by indicator, by theme
    ("theme:safety") and "overall", and the price limit of its last ranking."""
    catalogue = load_indicators()
    labels = {spec.label: spec.id for spec in catalogue.indicators}
    labels |= {spec.label: f"theme:{i}" for i, spec in catalogue.themes.items()}
    labels["Overall"] = "overall"
    areas: dict[str, dict[str, float]] = {}
    limit = None
    for raw in returns:
        try:
            data = json.loads(raw)
        except (TypeError, ValueError):
            continue
        if not isinstance(data, dict):
            continue
        if ranked := Ranking.read(raw):
            limit = ranked.limits.get("indicator:house_price", {}).get("at_most", limit)
        if not isinstance(data.get("areas"), list) or "preset" not in data:
            continue
        areas = {
            a["name"]: {
                **(a.get("indicators") or {}),
                **{f"theme:{i}": v for i, v in (a.get("themes") or {}).items()},
                **({"overall": a["overall"]} if a.get("overall") else {}),
            }
            for a in data["areas"]
        }
        if isinstance(data.get("rows"), dict):  # as the model reads it
            for label, figures in table(data).items():
                for name, value in figures.items():
                    areas.setdefault(name, {})[labels.get(label, label)] = value
    return areas, limit


@dataclass
class _Claim:
    rows: tuple[str, ...]  # what can be meant
    good: bool | None  # said to be better in it; None: ``low`` says which way
    low: bool = False  # said to be the lower (cheaper, nearer) of the row
    most: bool = False  # the lowest of all, or only lower than another
    leads: bool = False  # said to lead: of three areas that is the best of all

    def is_low(self, row: str) -> bool:
        return self.low if self.good is None else self.good == (row in LOW_IS_GOOD)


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


def _claims(clause: str) -> list[_Claim]:
    """What a clause says an area is lower, higher, better or worse in."""
    out = []
    most = bool(SUPERLATIVE.search(clause))
    rent = re.search(NOUNS[("private_rent",)], clause)
    for m in PRICE_WORD.finditer(clause):
        if TO_REACH.match(clause[m.end() :]):
            for rows in DISTANCES:
                if re.search(NOUNS[rows], clause):
                    out.append(_Claim(rows, None, bool(m["low"]), most))
            continue
        rows = ("private_rent",) if rent else ("house_price",)
        out.append(_Claim(rows, None, bool(m["low"]), most))
    for m in COSTS.finditer(clause):
        out.append(_Claim(("house_price",), None, bool(m["low"])))
    for m in SAFER.finditer(clause):
        out.append(_Claim(next(iter(TOPICS)), bool(m["good"]), most=most))
    for rows, noun in NOUNS.items():
        low, high = (NEARER, FURTHER) if rows in DISTANCES else (LOWER, HIGHER)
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
            if m := before[0] if before else after:
                out.append(_Claim(rows, None, bool(m["low"]), m[0].endswith("est") or most))
    for m in BETTER_ON.finditer(clause):
        rest = clause[m.end() :]
        found = {rows: topic.search(rest) for rows, topic in TOPIC.items()}
        if sum(map(bool, found.values())) > 1:  # "the better overall safety score"
            found.pop(("overall",))
        for rows, named in found.items():
            # A score is higher; a crime rate or a price that is higher is no better (NOUNS)
            if m[0] in ("higher", "lower") and not rows[0].startswith(("theme:", "overall")):
                continue
            if named and m[0] in ("higher", "lower") and named[0].startswith("crime"):
                continue
            if named and len(rest[: named.start()].split()) <= 4:
                out.append(_Claim(rows, bool(m["good"]), most=most, leads=bool(LEADS.match(m[0]))))
    return out


# "Wins on schools, amenities and health access": the second and the third have no verb
_BARE = re.compile(r"^(?:(?:on|for|in|the|its|a|of|its own|nearby|well-run|good|slightly) )*")
_VERB = re.compile(r"\b(?:is|are|was|has|have|had|scores?|costs|looks?|offers?|does|sits?)\b")


def _carried(clause: str, claim: _Claim) -> _Claim | None:
    """The claim that a list goes on with, for its next item."""
    if _VERB.search(clause):
        return None
    start = _BARE.match(clause).end()
    if claim.good is None:  # "higher crime, burglary and house prices"
        nouns = {rows: re.compile(noun) for rows, noun in NOUNS.items() if rows not in DISTANCES}
    else:
        nouns = TOPIC
    for rows, noun in nouns.items():
        if (m := noun.match(clause, start)) and m[0]:
            return _Claim(rows, claim.good, claim.low, claim.most, claim.leads)
    return None


def takes_back(reply: str) -> str | None:
    """Where a reply takes back in the middle of a sentence what the sentence had begun to say
    ("cheaper to buy in... no, Whitby West is the pricier one"), or None."""
    text = reply.lower().replace("’", "'").replace("*", "")
    m = TAKEN_BACK.search(text)
    return text[max(0, m.start() - 60) : m.end() + 40] if m else None


def wrong_way_round(reply: str, areas: dict[str, dict[str, float]], limit=None) -> str | None:
    """The first clause that gives an area another's place in a row, or None. What the reply
    takes back in the same breath is `takes_back`'s."""
    called = _called(list(areas))
    if len(areas) < 2 or set(called.values()) != set(areas):
        return None
    name = re.compile(rf"\b(?:{'|'.join(sorted(called, key=len, reverse=True))})\b")
    # An area's name in brackets is one name: "Scarborough (Ramshill & South Cliff)"
    text = reply.lower().replace("’", "'").replace("*", "")
    for full in sorted(areas, key=len, reverse=True):
        text = text.replace(full.lower().replace("’", "'"), re.sub(r"[()]", " ", full.lower()))
    # "Against a family-oriented Chapel Allerton that costs more": which costs more
    the_readers = re.compile(THE_READERS.format(name=name.pattern))
    of_the_last = re.compile(rf"({name.pattern}(?: (?:{'|'.join(COMMON)}))?) that\b")
    subject: list[str] = []  # what the sentence is about: a clause without a name goes on with it
    last: list[str] = []  # the area named last, which "which" speaks of
    for sentence in re.split(r"(?<=[.!])(?<!\.\.\.)\s+|(?<=\?)\s+(?!no\b)|\n+", text):
        sentence = re.split(r"\bif\b", sentence)[0]  # "if you want a lower price, choose X"
        sentence = ASKS_WHICH.sub(r"\1 whether", sentence)
        sentence = of_the_last.sub(r"\1 which", the_readers.sub("whether ", sentence))
        back = 0
        for m in TAKEN_BACK.finditer(sentence):
            back = m.end()
        outside = about = subject
        joint, opening, at = "", True, 0
        on_topic = False  # the clause before ended with what an area is better in
        carry = carry_outside = None  # what a list of nouns goes on with
        lead = None  # "better on safety, with less burglary, and on its schools"
        for part in CLAUSE.split(sentence):
            here, at = at, at + len(part or "")
            if part is None or CLAUSE.fullmatch(part):
                joint = (part or joint).strip()
                if "(" in joint:
                    outside, subject = subject, about
                    carry_outside = carry
                elif ")" in joint:  # what the brackets spoke of ends with them
                    subject, carry = outside, carry_outside
                continue
            clause = part.strip()
            if not clause:
                continue
            split = OTHER_SIDE.search(clause)
            ours = clause[: split.start()] if split else clause
            theirs = clause[split.end():] if split else ""  # fmt: skip
            named = list(dict.fromkeys(called[m[0]] for m in name.finditer(ours)))
            others = list(dict.fromkeys(called[m[0]] for m in name.finditer(theirs)))
            claims = _claims(clause)
            if not claims and carry and joint in (",", "and"):
                claims = [c for c in [_carried(clause, carry)] if c]
            if clause.startswith("on ") and lead and not claims:
                claims = [c for c in [_carried(clause, lead)] if c]
            carry = claims[-1] if claims else None
            lead = carry if carry and carry.good is not None else lead
            # "It is the pricier at £211,277 for Whitby West" is of "it"; "it is cheaper to buy
            # in Scarborough" is not
            pronoun = re.match(r"(?:it|its|it's|they|their)\b", clause) and subject
            aside = pronoun and re.search(rf"\bin {name.pattern}", ours)
            if named and pronoun and not aside:
                others, named = [*others, *named], []
            if named:
                # "Clifton and Redland are both dearer": the "and" split the subject in two
                listed = joint in ("and", ",") and not opening and not _claims(ours)
                of = list(dict.fromkeys([*subject, *named])) if listed else named
            elif joint == "which":
                # "Leads on house prices, which are lower" is of the one that leads
                of = (about if on_topic else last) or subject
            elif re.search(r"\bthere\b", ours) and last != subject:
                of = []  # one or the other
            else:
                of = subject
            if len(areas) > 2 and not others:
                # "Bath is greener and safer", with no word of whom, reads as the safest of the
                # three, and it was the second (#573)
                alone = {called[m[0]] for m in name.finditer(sentence)} <= {*of}
                claims = [replace(c, most=c.most or c.leads or (alone and bool(c.good)))
                          for c in claims]  # fmt: skip
            opening, about = False, of or subject
            judged = of and len(of) < len(areas) and here >= back and not UNSAID.search(ours)
            judged = judged and not OF_OTHERS.search(clause)
            if judged and "?" not in sentence[here:]:
                if fault := _fault(clause, claims, of, others, areas, limit):
                    return fault
            on_topic = any(re.search(rf"{t.pattern}$", clause) for t in TOPIC.values())
            if named and joint != "which" and not aside:
                subject = of
            if mentioned := [called[m[0]] for m in name.finditer(clause)]:
                last = mentioned[-1:]
    return None


def _fault(clause, claims, of, others, areas, limit) -> str | None:
    rest = [n for n in others if n not in of] or [n for n in areas if n not in of]

    def wrong(n: str, row: str, claim: _Claim) -> bool | None:
        """None: a figure is missing."""
        against = [v for o in rest if (v := areas[o].get(row)) is not None]
        if (mine := areas[n].get(row)) is None or not against:
            return None
        sign = 1 if claim.is_low(row) else -1
        edge = min(sign * v for v in against) if claim.most else max(sign * v for v in against)
        return sign * mine > edge or (sign * mine == edge and not claim.most)

    for claim in claims:
        for n in of:
            judged = {row: w for row in claim.rows if (w := wrong(n, row, claim)) is not None}
            if judged and all(judged.values()):
                row = next(iter(judged))
                word = "low" if claim.is_low(row) else "high"
                known = [areas[o][row] for o in rest if areas[o].get(row) is not None]
                figures = ", ".join(f"{v:g}" for v in known)
                return f"{n} has {areas[n][row]:g} in {row}, others {figures}: {word} in {clause!r}"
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
class NoSecondThoughts(Evaluator):
    """The reply does not take back in the middle of a sentence what it had begun to say. It
    ends up right, and a reader has read the wrong claim: a miss of its own kind, which
    `RowsRightWayRound` leaves to this one."""

    def evaluate(self, ctx: EvaluatorContext) -> EvaluationReason:
        back = takes_back(ctx.output.reply)
        return EvaluationReason(value=back is None, reason=back)


@dataclass
class RowsRightWayRound(Evaluator):
    """The reply calls no area cheaper, nearer, lower, safer, better in a theme or under the
    limit that is not. It fails too unless the run compared areas."""

    def evaluate(self, ctx: EvaluatorContext) -> EvaluationReason:
        areas, limit = compared(ctx.output.returns)
        if len(areas) < 2:
            return EvaluationReason(value=False, reason="no comparison to hold the reply against")
        fault = wrong_way_round(ctx.output.reply, areas, limit)
        return EvaluationReason(value=fault is None, reason=fault)
