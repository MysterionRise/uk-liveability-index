"""Failed assistant runs become a plain chat message, not an error banner.

AG-UI's default turns any exception into RUN_ERROR, which CopilotKit shows as a red
toast with the raw exception text. Here the user gets a short explanation of what to
do (as an assistant message) and the run finishes normally; the real error is logged.
"""

import asyncio
import json
import re
from collections.abc import AsyncIterator

from ag_ui.core import (
    BaseEvent,
    Message,
    RunAgentInput,
    RunFinishedEvent,
    TextMessageContentEvent,
    TextMessageEndEvent,
    TextMessageStartEvent,
)
from pydantic_ai.exceptions import (
    FallbackExceptionGroup,
    ModelAPIError,
    ModelHTTPError,
    ToolRetryError,
    UsageLimitExceeded,
)
from pydantic_ai.ui.ag_ui import AGUIAdapter, AGUIEventStream

from lix_api.agent.messages import message
from lix_core.log import setup_logging

logger = setup_logging("agent.errors")


def friendly_message(error: BaseException, locale: str = "en", questions: int = 1) -> str:
    """What to tell the user about a failed run, in the page's language. ``questions`` is
    how many the conversation holds, the failed one included."""
    if isinstance(error, FallbackExceptionGroup) and error.exceptions:
        # Every model failed; explain the first model's problem
        return friendly_message(error.exceptions[0], locale, questions)
    if isinstance(error, UsageLimitExceeded):
        # The library names the limit in its text alone. Past the tokens or the cost of a
        # question, what went before it is the reason, and asking again ends the same way
        # (#336); a first question has nothing before it, so it was too much at once
        steps = any(name in str(error) for name in ("request_limit", "tool_calls_limit"))
        key = "usage_limit" if steps or questions < 2 else "conversation_limit"
    elif isinstance(error, ToolRetryError):
        key = "tool_retry"
    elif isinstance(error, ModelHTTPError):
        key = {401: "key_rejected", 403: "key_rejected", 402: "out_of_credit", 429: "busy"}.get(
            error.status_code, "model_problem"
        )
    elif isinstance(error, (ModelAPIError, TimeoutError, asyncio.TimeoutError, ConnectionError)):
        key = "no_response"
    else:
        key = "unknown"
    return message(key, locale)


def _locale(run_input) -> str:
    """The page's language from the AG-UI state it sent with the run."""
    state = getattr(run_input, "state", None)
    locale = state.get("locale") if isinstance(state, dict) else getattr(state, "locale", None)
    return locale if isinstance(locale, str) else "en"


def _questions(run_input) -> int:
    return sum(1 for m in run_input.messages if getattr(m, "role", None) == "user")


class FriendlyEventStream(AGUIEventStream):
    async def on_error(self, error: Exception) -> AsyncIterator[BaseEvent]:
        logger.error(f"Assistant run failed: {type(error).__name__}: {error}")
        self._error = True  # after_stream then adds nothing; we finish the run here
        message_id = self.new_message_id()
        yield TextMessageStartEvent(message_id=message_id, role="assistant")
        yield TextMessageContentEvent(
            message_id=message_id,
            delta=friendly_message(error, _locale(self.run_input), _questions(self.run_input)),
        )
        yield TextMessageEndEvent(message_id=message_id)
        yield RunFinishedEvent(
            thread_id=self.thread_id, run_id=self.run_id, timestamp=self._get_timestamp()
        )


# Half of a character cut in two, as JSON.stringify writes it; also half of a whole one
# written as two escapes, which _whole tells apart
_HALF = re.compile(rb"\\u[dD][89a-fA-F]")


def _whole(body: bytes) -> bytes:
    """A request without the halves of characters in it. The library's JSON reader refuses
    the request for one, and with it every later question of the conversation."""
    if not _HALF.search(body):
        return body
    try:
        return json.dumps(json.loads(body), ensure_ascii=False).encode("utf-8", "ignore")
    except (ValueError, RecursionError):
        return body  # not JSON at all: the reader says so


# What the page adds to a question's id for the words that close its turn when the visitor
# stops it (closeTurn in web/lib/conversation.ts). An id reads the same in every language, and
# an answer that happens to say "Stopped." has another
_CLOSED = "-closed"
# The model's copy alone says what follows from that. Of the page's words it understood that no
# answer is owed, but it went on to set the weights the stopped question had asked for
_WITHDRAWN = (
    "[The visitor stopped this request before it was done. It is withdrawn: call no tool and "
    "change no weights for it, and don't mention it, unless they ask for it again.]"
)
_PARTLY_DONE = (
    "[The visitor stopped this request before it was done. What its tools had already done "
    "stays as it is. The rest is withdrawn: call no tool and change no weights for it, and "
    "don't mention it, unless they ask for it again.]"
)


def _with_stops_explained(messages: list[Message]) -> list[Message]:
    """The conversation with a note to the model after each question that was stopped."""
    told: list[Message] = []
    asked: dict[str, int] = {}  # where each question stands
    for m in messages:
        if m.role == "user":
            asked[m.id] = len(told)
        elif m.role == "assistant" and m.id.endswith(_CLOSED):
            at = asked.get(m.id.removesuffix(_CLOSED))
            if at is not None:
                # The page keeps the results that came before the stop, and no other calls
                done = any(x.role == "tool" for x in told[at:])
                note = _PARTLY_DONE if done else _WITHDRAWN
                m = m.model_copy(update={"content": f"{m.content or ''} {note}".strip()})
        told.append(m)
    return told


class FriendlyAGUIAdapter(AGUIAdapter):
    @classmethod
    def build_run_input(cls, body: bytes) -> RunAgentInput:
        run_input = super().build_run_input(_whole(body))
        # The library's own records of a run are no part of the conversation the page sends
        messages = [
            m
            for m in run_input.messages
            if not (m.role == "activity" and m.activity_type.startswith("pydantic_ai_"))
        ]
        run_input.messages = _with_stops_explained(messages)
        return run_input

    def build_event_stream(self) -> FriendlyEventStream:
        return FriendlyEventStream(
            self.run_input, accept=self.accept, ag_ui_version=self.ag_ui_version
        )
