"""Which card of the conversation a code belongs to.

A profile or an explanation is of one small area, and the model reads two codes in it: that of
the area asked for, for a comparison, and the small area's. Whichever it hands on, "why", "what
is near it" and "save it" are about the card on the page. By the code of the area asked for,
"why does it score that?" after a profile of Whitby (56.6) explained another small area of the
neighbourhood (63.0) for 54% of the cities and towns, and "near it" began 3.5 km from a village.

So a code of a card is taken as the words the card was asked by, which lead to the same small
area and, in a comparison, to the area that was asked for."""

import json
from collections.abc import Sequence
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


@dataclass(frozen=True)
class Card:
    """A profile or an explanation of something larger than the small area it shows."""

    asked: str  # by these words, or by a code
    larger: str  # the code of the area asked for
    small_area: str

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
    larger = named.get("code") if isinstance(named, dict) else None
    small = content.get("lsoa21cd") or content.get("small_area_code")
    if not (isinstance(larger, str) and isinstance(small, str)):
        return None
    return Card(asked or larger, larger, small)


def _lists(content: object, ref: str) -> bool:
    rows = (as_object(content) or {}).get("results")
    codes = [r.get("code") for r in rows if isinstance(r, dict)] if isinstance(rows, list) else []
    return ref.strip().upper() in codes


def card_of(messages: Sequence[ModelMessage], ref: str, *, lists: bool = True) -> Card | None:
    """The latest card that ``ref`` is a code of, or was asked by. None when a ranking since
    then has the code in its list, which is then what the code is about (unless ``lists`` is
    False)."""
    parts = [part for m in messages for part in m.parts]
    calls = {p.tool_call_id: p for p in parts if isinstance(p, ToolCallPart)}
    found = None
    for part in reversed(parts):
        if not isinstance(part, ToolReturnPart):
            continue
        if part.tool_name == "rank_areas" and lists and not found and _lists(part.content, ref):
            return None
        if part.tool_name not in CARDS:
            continue
        card = _card(part.content, _asked(calls.get(part.tool_call_id)))
        if card is None or not card.is_called(ref):
            continue
        if found and card.small_area != found.small_area:
            break
        found = card
        # An explanation by the code of a card: the words are in the card before it
        if card.asked.strip().upper() not in (card.larger, card.small_area):
            break
    return found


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
