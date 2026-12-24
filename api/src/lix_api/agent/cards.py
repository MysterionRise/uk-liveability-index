"""Which card of the conversation a code belongs to.

A profile or an explanation is of one small area, and the model reads two codes in it: that of
the area asked for, for a comparison, and the small area's. Whichever it hands on, "why", "what
is near it" and "save it" are about the card on the page. By the code of the area asked for,
"why does it score that?" after a profile of Whitby (56.6) explained another small area of the
neighbourhood (63.0) for 54% of the cities and towns, and "near it" began 3.5 km from a village.

So a code of a card is taken as the words the card was asked by, which lead to the same small
area and, in a comparison, to the area that was asked for. A profile, an explanation and "near"
show one small area of a neighbourhood whatever is asked, and the one on the card is the one
that was read; a list "around it" is around the card's place, also when a list was around it
before. A comparison and the shortlist take an area itself. So does a row of a list or a
comparison that was shown after the card."""

import json
from collections.abc import Iterator, Sequence
from dataclasses import dataclass

from pydantic_ai.messages import (
    ModelMessage,
    ModelResponse,
    ToolCallPart,
    ToolReturnPart,
    UserPromptPart,
)

from lix_api.agent.brief import as_object
from lix_api.services.text import fold

CARDS = ("get_area_profile", "explain_score")
# The tools that show areas themselves, and where in the result
ROWS = {"rank_areas": "results", "compare_areas": "areas"}


@dataclass(frozen=True)
class Card:
    """A profile or an explanation: of one small area, asked for as something larger or not."""

    asked: str  # by these words, or by a code
    larger: str  # the code of the area asked for
    small_area: str

    @property
    def by_code(self) -> bool:
        return self.asked.strip().upper() in (self.larger, self.small_area)

    def is_called(self, ref: str) -> bool:
        return ref.strip().upper() in (self.larger, self.small_area) or fold(ref) == fold(
            self.asked
        )


def _asked(call: ToolCallPart | None) -> str | None:
    if call is None:
        return None
    try:
        area = call.args_as_dict().get("area")
    except (ValueError, AssertionError):
        return None
    return area if isinstance(area, str) else None


def _card(content: object, asked: str | None) -> Card | None:
    """The card a tool's result is, in the page's form or the model's (``brief``)."""
    content = as_object(content) or {}
    named = content.get("resolved_from")
    small = content.get("lsoa21cd") or content.get("small_area_code")
    # A postcode's card is of the small area itself: nothing larger was asked for
    larger = named.get("code") if isinstance(named, dict) else None if named else small
    if not (isinstance(larger, str) and isinstance(small, str)):
        return None
    return Card(asked or larger, larger, small)


def _rows(content: object, where: str) -> frozenset[str]:
    """The codes of the areas in a list or a comparison."""
    rows = (as_object(content) or {}).get(where)
    codes = [r.get("code") for r in rows if isinstance(r, dict)] if isinstance(rows, list) else []
    return frozenset(c for c in codes if isinstance(c, str))


def _shown(messages: Sequence[ModelMessage]) -> Iterator[Card | frozenset[str]]:
    """What the page has shown of areas, the latest first: cards, and the codes of the areas in
    a list or a comparison."""
    parts = [part for m in messages for part in m.parts]
    calls = {p.tool_call_id: p for p in parts if isinstance(p, ToolCallPart)}
    for part in reversed(parts):
        if not isinstance(part, ToolReturnPart):
            continue
        if part.tool_name in ROWS:
            yield _rows(part.content, ROWS[part.tool_name])
        elif part.tool_name in CARDS and (
            card := _card(part.content, _asked(calls.get(part.tool_call_id)))
        ):
            yield card


def open_card(messages: Sequence[ModelMessage], small_area: str) -> Card | None:
    """The latest card of the small area that is open on the page."""
    cards = (shown for shown in _shown(messages) if isinstance(shown, Card))
    return next((card for card in cards if card.small_area == small_area), None)


def cards_of(messages: Sequence[ModelMessage], ref: str, *, lists: bool) -> list[Card]:
    """The cards that ``ref`` is a code of, or that were asked by it, the latest first and each
    small area of a larger one once. None when a list or a comparison since the latest has a
    row with the code, and the row is meant: "save both" and "compare the first two" are about
    its rows (``lists``), and a small area's own code there is that small area. Only a larger
    area cannot be explained as itself, and the card is then what was read."""
    code = ref.strip().upper()
    found: dict[tuple[str, str], Card] = {}
    a_row = False
    for card in _shown(messages):
        if isinstance(card, frozenset):
            a_row = a_row or code in card
            continue
        if not card.is_called(ref):
            continue
        itself = code == card.small_area != card.larger
        if a_row and not found and (lists or itself):
            return []
        shown = found.setdefault((card.small_area, card.larger), card)
        # An explanation by the code of a card: the words are in the card before it
        if shown.by_code and not card.by_code:
            found[card.small_area, card.larger] = card
    return list(found.values())


def card_of(messages: Sequence[ModelMessage], ref: str, *, lists: bool = False) -> Card | None:
    """The card that ``ref`` points to: the latest it is a code of. Two cards of one
    neighbourhood (Hebden Bridge, then Heptonstall) have its code: which one is asked."""
    found = cards_of(messages, ref, lists=lists)
    several = len({c.small_area for c in found}) > 1
    if several and ref.strip().upper() == found[0].larger and not found[0].by_code:
        which = " or ".join(
            c.small_area if c.by_code else f"{c.asked} ({c.small_area})" for c in found
        )
        raise LookupError(f"{ref} is the code of {len(found)} cards. Give one's own: {which}")
    return found[0] if found else None


def typed_now(messages: Sequence[ModelMessage], ref: str) -> bool:
    """Whether the user wrote ``ref`` in this turn: it is then no pointer to a card."""
    for m in reversed(messages):
        for part in reversed([] if isinstance(m, ModelResponse) else m.parts):
            if isinstance(part, UserPromptPart):
                said = part.content if isinstance(part.content, str) else json.dumps(
                    [c for c in part.content if isinstance(c, str)], ensure_ascii=False
                )  # fmt: skip
                return f" {fold(ref)} " in f" {fold(said)} "
    return False
