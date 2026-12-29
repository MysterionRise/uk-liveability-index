"""Caps on assistant use across questions, so a shared key can't run up a bill.

Each question is already capped (``runlog.usage_limits``). These add, checked before a
question reaches the model:

LIX_SESSION_TURNS     questions per conversation (default 30)
LIX_RATE_PER_MINUTE   questions per minute across everyone using this server (default 20)
LIX_DAILY_BUDGET      spend per UTC day, in the provider's currency (default 1.00; 0 turns
                      the cap off). It counts the cost the provider reports (OpenRouter
                      does), else Pydantic AI's list-price estimate, else (a paid model
                      neither can price) the run's tokens at a cautious price, and
                      survives restarts by re-reading today's turn log (the app's own
                      runs: evals and recordings on the same machine are not counted).

A refused question gets a chat reply saying why; the map, search and weights carry on.
Each refusal writes one log line with its reason and figures, and /health counts the day's
by reason.
"""

import json
import math
import os
import time
from collections import deque
from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path

from pydantic_core import to_json

from lix_api.agent.brief import as_read
from lix_api.agent.messages import message
from lix_api.agent.settings import number
from lix_core.log import setup_logging

logger = setup_logging("agent.limits")


def _today() -> str:
    return datetime.now(timezone.utc).date().isoformat()


class Limits:
    def __init__(
        self,
        session_turns: int = 30,
        rate_per_minute: int = 20,
        daily_budget: float = 1.0,
        clock: Callable[[], float] = time.monotonic,
        today: Callable[[], str] = _today,
        input_price: float | None = None,
    ) -> None:
        self.session_turns = session_turns
        self.rate_per_minute = rate_per_minute
        self.daily_budget = daily_budget
        self.clock = clock
        self.today = today
        self.recent: deque[float] = deque()
        self.day = today()
        self.spent = 0.0
        # Questions refused today, by reason (since the start: a restart forgets them)
        self.refused: dict[str, int] = {}
        self._warned_unpriced = False
        # What an input token of the configured model lists at (the dearest of the model
        # and its fallbacks): 0 for a free model, None where nothing lists a price
        self.input_price = input_price

    # Models that cost nothing: the scripted answers of the tests and the recorded
    # conversations of the demo. They are never held back by a budget real models spent
    FREE_MODELS = ("test", "replay")
    # Providers that run on the owner's own hardware
    FREE_PROVIDERS = ("ollama:",)

    @classmethod
    def from_env(cls) -> "Limits":
        free = os.environ.get("LIX_MODEL", "") in cls.FREE_MODELS
        return cls(
            session_turns=number("LIX_SESSION_TURNS", 30),
            rate_per_minute=number("LIX_RATE_PER_MINUTE", 20),
            daily_budget=0.0 if free else number("LIX_DAILY_BUDGET", 1.0, float),
            input_price=configured_input_price(),
        )

    def _roll(self) -> None:
        if self.today() != self.day:
            self.day, self.spent, self.refused = self.today(), 0.0, {}

    def budget_spent(self) -> bool:
        """Whether today's spend has reached the budget (never for a free model)."""
        self._roll()
        return self.daily_budget > 0 and self.spent >= self.daily_budget

    def admit(self, user_turns: int, locale: str = "en", input_chars: int = 0) -> str | None:
        """None if the question may go ahead (and counts it), else the reason it can't, in
        the interface language.

        ``user_turns`` is the number of user messages in the conversation so far,
        including this one: AG-UI clients send the whole conversation each time.
        ``input_chars`` is the conversation's text (questions, replies and tool results),
        estimated at the configured model's price so that one enormous request cannot
        overshoot what is left of the day's budget (#214, #325).
        """
        if self.budget_spent():
            return self.refuse(
                "budget", locale, f"{self.spent:.4f} of {self.daily_budget:.2f} spent today"
            )
        if self.daily_budget > 0 and input_chars and self.input_price != 0:
            self._roll()
            estimate = self.estimate(input_chars)
            if self.spent + estimate > self.daily_budget:
                # The conversation is the reason when a new one would still be answered;
                # otherwise it is what is left of the day
                fresh = self.estimate(0)
                key = "budget_short" if self.spent + fresh <= self.daily_budget else "budget_nearly"
                return self.refuse(
                    key,
                    locale,
                    f"a conversation of {input_chars:,} characters estimated at "
                    f"{estimate:.4f}, with {self.spent:.4f} of {self.daily_budget:.2f} "
                    "spent today",
                )
        now = self.clock()
        while self.recent and now - self.recent[0] > 60:
            self.recent.popleft()
        if len(self.recent) >= self.rate_per_minute:
            return self.refuse(
                "rate",
                locale,
                f"{len(self.recent)} in the last minute, the limit is {self.rate_per_minute}",
            )
        if user_turns > self.session_turns:
            return self.refuse(
                "session_limit",
                locale,
                f"question {user_turns} of a conversation, the limit is {self.session_turns}",
                turns=str(self.session_turns),
            )
        self.recent.append(now)
        return None

    def refuse(self, reason: str, locale: str, figures: str, **values: str) -> str:
        """Log and count a refused question, and give the message that answers it (its key
        is the reason). ``figures`` is what decided it, never any of the question."""
        self._roll()
        self.refused[reason] = self.refused.get(reason, 0) + 1
        logger.info(f"Refused a question ({reason}): {figures}")
        return message(reason, locale, **values)

    def estimate(self, input_chars: int) -> float:
        """What a run on a conversation of ``input_chars`` characters can cost, at most:
        the conversation and the fixed prefix, sent once per request, at the model's list
        price (a cautious one where it has none), and never more tokens than a run may use
        (``LIX_TOKEN_LIMIT``). Before #325 it took four characters a token, three requests
        and an Opus-class price for every model: 130 times what the turns cost."""
        price = INPUT_PRICE_PER_TOKEN if self.input_price is None else self.input_price
        tokens = (input_chars / CHARS_PER_TOKEN + PREFIX_TOKENS) * REQUESTS_PER_RUN
        return min(tokens, token_limit()) * price

    def request_tokens(self, input_chars: int) -> int:
        """The input of one request on a conversation of ``input_chars`` characters."""
        return round(input_chars / CHARS_PER_TOKEN + PREFIX_TOKENS)

    def spend(self, cost: float | None) -> None:
        if cost:
            self._roll()
            self.spent += cost

    def spend_run(self, record: dict | None) -> None:
        """Count a run (a ``runlog`` record), finished or not, against the day."""
        if record:
            self.spend(self._cost(record))

    def _cost(self, record: dict) -> float | None:
        """What a logged run counts for: its cost where one was reported or estimated; for
        a paid model nobody could price, its tokens at a cautious price. Without this such
        a model never reached the budget at all (#254)."""
        cost = record.get("cost")
        if cost is not None or self.daily_budget <= 0 or is_free(str(record.get("model") or "")):
            return cost
        # No provider took part: a recording answered. Started without a key, the
        # configured model keeps its paid name, and the keyless demo spent its day's
        # budget on recordings (107 answers) and then refused
        answered = record.get("models")
        if answered and set(answered) <= FUNCTION_MODELS:
            return None
        tokens_in = record.get("input_tokens") or 0
        tokens_out = record.get("output_tokens") or 0
        if not self._warned_unpriced:
            self._warned_unpriced = True
            logger.warning(
                f"{record.get('model')} reports no cost and has no list price here: counting "
                "its tokens at a cautious price against LIX_DAILY_BUDGET"
            )
        return tokens_in * INPUT_PRICE_PER_TOKEN + tokens_out * OUTPUT_PRICE_PER_TOKEN

    def load(self, path: Path) -> None:
        """Add up today's spend from the turn log (after a restart).

        The log is a file on disk that a crash, another tool or a hand can have left in
        any state, and the API reads it as it starts: one line reading ``null`` kept it
        from starting at all, and a negative or NaN cost switched the day's budget off
        (v0.7.2 pass). So nothing in it raises: a line that is not a run record is left
        out, a cost or token count that is not a plain amount is not counted, and one
        warning says how many lines that was (never what they held)."""
        self._roll()
        total, odd = 0.0, 0
        try:
            # A byte that is not UTF-8 spoils its own line at most, not the start-up
            with open(path, encoding="utf-8", errors="replace") as f:
                for line in f:
                    if not line.strip():
                        continue
                    # A line cut short by a crash is not JSON; nor, to Python, is one of
                    # 5,000 digits (a ValueError) or 100,000 brackets (a RecursionError)
                    try:
                        record = json.loads(line)
                    except (ValueError, RecursionError):
                        record = None
                    if not isinstance(record, dict):
                        odd += 1
                        continue
                    # Evals and recordings run on the same machine write the same log:
                    # they are not the app's spend (a background Opus eval once put $0.18
                    # on a restarted stack's counter)
                    if record.get("source", "app") != "app":
                        continue
                    if str(record.get("at", "")).startswith(self.day):
                        record, whole = _as_logged(record)
                        if not whole:
                            odd += 1
                        total += self._cost(record) or 0.0
        except FileNotFoundError:
            return
        except OSError as e:  # no permission, a directory in its place
            logger.warning(
                f"{path.name} could not be read ({e}): what the assistant spent earlier "
                "today is not counted"
            )
        if odd:
            logger.warning(
                f"{odd} line{'s' if odd > 1 else ''} of {path.name} could not be read as the "
                "app writes them: today's spend counts only what could be read"
            )
        self.spent = total
        if total:
            logger.info(f"Spent {total:.4f} on the assistant so far today")

    def status(self) -> dict:
        self._roll()
        return {
            "day": self.day,
            "spent": round(self.spent, 4),
            "daily_budget": self.daily_budget or None,
            "session_turns": self.session_turns,
            "rate_per_minute": self.rate_per_minute,
            "refused_today": dict(self.refused),
        }


# The models that answer without a provider (their ``model_name``): the recordings, the
# scripted model, and the reply that says a limit was reached
FUNCTION_MODELS = frozenset({"replay", "scripted", "limits"})


def is_free(model: str) -> bool:
    """A model whose runs cost nothing: scripted, recorded, or served locally."""
    return model in Limits.FREE_MODELS or model.startswith(Limits.FREE_PROVIDERS)


def _amount(value) -> float | None:
    """A cost or a token count read from the log, if it is one: a finite number that is
    not negative. Text, a list, ``true``, NaN, a hand-edited -100: None."""
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    try:
        number = float(value)
    except OverflowError:  # a whole number of four hundred digits
        return None
    return number if math.isfinite(number) and number >= 0 else None


def _as_logged(record: dict) -> tuple[dict, bool]:
    """A record read from the log with only what can be counted, and whether that was
    all of it. A cost that is no amount is no cost, so the run counts by its tokens like
    one nobody priced (too much rather than nothing); a token count that is no amount
    counts for nothing; ``models`` is a list of names or it is not known who answered."""
    read, whole = dict(record), True
    for field in ("cost", "input_tokens", "output_tokens"):
        read[field] = _amount(record.get(field))
        if read[field] is None and record.get(field) is not None:
            whole = False
    models = record.get("models")
    named = isinstance(models, list) and all(isinstance(m, str) for m in models)
    if models is not None and not named:
        read["models"], whole = None, False
    return read, whole


def user_turns(body: dict) -> int:
    """User messages in an AG-UI run input."""
    return sum(1 for m in body.get("messages") or [] if m.get("role") == "user")


# The longest message the assistant reads; the chat box stops typing at the same length
MAX_USER_MESSAGE_CHARS = 4_000
# The budget check before a run (#325). The conversation's tool results (JSON, figures,
# names) run at about 2.5 characters a token
CHARS_PER_TOKEN = 2.5
# The instructions and the tools' schemas, sent with every request (about 13,000
# characters), rounded up
PREFIX_TOKENS = 6_000
# A cautious price for a paid model nothing lists a price for: $15 per million input
# tokens (Opus-class)
INPUT_PRICE_PER_TOKEN = 15.0 / 1_000_000
# What an answer's tokens count for when a paid model reports no cost: Opus-class output
OUTPUT_PRICE_PER_TOKEN = 75.0 / 1_000_000
# A run sends the conversation to the model once per step (a tool call and the answer
# after it): runs averaged 1.77 requests over the v0.7.3 pass's long conversations, and
# the token limit bounds the rest
REQUESTS_PER_RUN = 2


def token_limit() -> int:
    """The tokens one run may use (``LIX_TOKEN_LIMIT``, as ``runlog.usage_limits``)."""
    return number("LIX_TOKEN_LIMIT", 150_000)


def input_price(model: str) -> float | None:
    """The list price of one input token of ``model`` (``provider:name``): 0 for a free
    model, None where no price is listed (genai-prices, which Pydantic AI prices runs
    with)."""
    if is_free(model):
        return 0.0
    provider, _, name = model.partition(":")
    if not name:
        return None
    try:
        from genai_prices import Usage, calc_price
    except ImportError:
        return None
    for kwargs in ({"provider_id": provider}, {}):
        try:
            price = calc_price(Usage(input_tokens=1_000_000), model_ref=name, **kwargs)
        except Exception:  # LookupError for an unknown model; anything else is no price too
            continue
        return float(price.input_price) / 1_000_000
    return None


def configured_input_price() -> float | None:
    """The input price of the dearest of ``LIX_MODEL`` and ``LIX_FALLBACK_MODELS``; None
    (the cautious price) if any of them has none listed."""
    from lix_api.agent.models import model_name

    fallbacks = os.environ.get("LIX_FALLBACK_MODELS", "").split(",")
    prices = [input_price(m.strip()) for m in [model_name(), *fallbacks] if m.strip()]
    return None if None in prices else max(prices, default=None)


def _text(content) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):  # parts: [{"type": "text", "text": …}, …]
        return " ".join(str(p.get("text") or "") for p in content if isinstance(p, dict))
    return ""


def newest_user_message(body: dict) -> str:
    users = [m for m in body.get("messages") or [] if m.get("role") == "user"]
    return _text(users[-1].get("content")) if users else ""


def _calls(messages: list[dict]) -> dict[str, str]:
    """The name of the tool behind each call's id."""
    found = {}
    for m in messages:
        calls = m.get("toolCalls")
        for call in calls if isinstance(calls, list) else []:
            function = call.get("function") if isinstance(call, dict) else None
            if isinstance(function, dict):
                found[str(call.get("id"))] = str(function.get("name"))
    return found


def conversation_chars(body: dict) -> int:
    """The conversation's length as the model will read it: the page sends every tool result
    back whole, and some go to the model in another form (`brief.as_read`)."""
    from lix_api.store import get_store

    called: dict[str, str] = {}
    state = body.get("state")
    base = state.get("compare_within") if isinstance(state, dict) else None

    def length(m: dict) -> int:
        text = _text(m.get("content"))
        tool = called.get(str(m.get("toolCallId"))) if m.get("role") == "tool" else None
        read = as_read(tool, text, get_store(), base=base) if tool else text
        return len(text) if read is text else len(to_json(read).decode())

    chars = 0
    for m in body.get("messages") or []:
        if m.get("role") == "assistant":
            called |= _calls([m])  # a result is of the latest call before it
        chars += length(m)
    return chars


def reply_model(text: str):
    """A model that only says ``text``: how a refused question is answered."""
    from pydantic_ai.messages import ModelMessage, ModelResponse, TextPart
    from pydantic_ai.models.function import AgentInfo, FunctionModel

    def reply(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        return ModelResponse(parts=[TextPart(text)])

    async def stream(messages: list[ModelMessage], info: AgentInfo):
        yield text

    return FunctionModel(reply, stream_function=stream, model_name="limits")


# The server's one set of limits: the chat endpoint, the profile generator and the
# assistant's tools all admit through and spend against it
limits = Limits.from_env()
