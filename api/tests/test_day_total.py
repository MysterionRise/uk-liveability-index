"""What a run that never came to its end counts for: the day's total has it too."""

import asyncio
import json
from collections import deque

import pytest
from fastapi.testclient import TestClient
from pydantic_ai.exceptions import ModelHTTPError
from pydantic_ai.messages import ModelResponse, TextPart
from pydantic_ai.models.function import DeltaToolCall, FunctionModel
from pydantic_ai.usage import RunUsage, UsageLimits

from lix_api import main
from lix_api.agent import runlog
from lix_api.agent.agent import agent
from lix_api.agent.limits import INPUT_PRICE_PER_TOKEN
from lix_api.services import profiles
from lix_api.store import get_store

PRICE = 1e-6


@pytest.fixture
def client(store):
    with TestClient(main.app) as c:
        yield c


@pytest.fixture
def day(client, monkeypatch, tmp_path):
    """A paid model at a dollar a million tokens, a dollar a day, and a log of its own."""
    monkeypatch.setenv("LIX_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("LIX_MODEL", "nobody:unpriced")
    mine = {"spent": 0.0, "daily_budget": 1.0, "input_price": PRICE, "recent": deque()}
    for name, value in mine.items():
        monkeypatch.setattr(main.limits, name, value)
    return tmp_path / "logs" / "agent.jsonl"


def _logged(path):
    return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []


def _body(text="Which areas are the quietest?"):
    return {
        "threadId": "t", "runId": "r", "state": {}, "tools": [], "context": [],
        "forwardedProps": {}, "messages": [{"id": "1", "role": "user", "content": text}],
    }  # fmt: skip


def _model(stream, name="paid"):
    return FunctionModel(stream_function=stream, model_name=name)


async def _weights(messages, info):
    """Asks for a tool, whatever it has been told: only a limit ends it."""
    yield {0: DeltaToolCall(name="set_weights", json_args='{"preset": "family"}')}


def test_a_question_stopped_by_its_limit_counts(client, day, monkeypatch):
    monkeypatch.setattr(main, "usage_limits", lambda: UsageLimits(request_limit=3))
    monkeypatch.setattr(agent, "model", _model(_weights))
    reply = client.post("/agent", json=_body())
    assert reply.status_code == 200 and "RUN_FINISHED" in reply.text
    [line] = _logged(day)
    assert (line["finished"], line["requests"], line["models"]) == (False, 3, ["paid"])
    assert line["input_tokens"] > 0
    assert main.limits.spent > 0
    # After a restart the log says the same
    spent, main.limits.spent = main.limits.spent, 0.0
    main.limits.load(day)
    assert main.limits.spent == pytest.approx(spent)


def test_a_question_that_failed_after_a_first_answer_counts_that_answer(client, day, monkeypatch):
    async def stream(messages, info):
        if len(messages) > 1:
            raise ModelHTTPError(500, "paid")
        async for part in _weights(messages, info):
            yield part

    monkeypatch.setattr(agent, "model", _model(stream))
    client.post("/agent", json=_body())
    [line] = _logged(day)
    assert (line["finished"], line["requests"]) == (False, 1) and main.limits.spent > 0


def test_a_question_that_never_got_an_answer_counts_for_nothing(client, day, monkeypatch):
    async def stream(messages, info):
        raise ModelHTTPError(401, "paid")
        yield ""

    monkeypatch.setattr(agent, "model", _model(stream))
    client.post("/agent", json=_body())
    assert _logged(day) == [] and main.limits.spent == 0


def test_a_finished_question_counts_once(client, day, monkeypatch):
    async def stream(messages, info):
        yield "Done."

    monkeypatch.setattr(agent, "model", _model(stream))
    client.post("/agent", json=_body())
    [line] = _logged(day)
    assert "finished" not in line


def _left_during(stream, monkeypatch, begun: asyncio.Event, name: str = "paid") -> None:
    """The reader asks, and is gone when ``begun`` is set."""

    async def leave():
        asked = iter([json.dumps(_body()).encode()])

        async def receive():
            if body := next(asked, None):
                return {"type": "http.request", "body": body, "more_body": False}
            await begun.wait()
            return {"type": "http.disconnect"}

        async def send(message):
            pass

        scope = {
            "type": "http", "asgi": {"version": "3.0", "spec_version": "2.3"}, "method": "POST",
            "http_version": "1.1", "path": "/agent", "raw_path": b"/agent", "query_string": b"",
            "root_path": "", "scheme": "http", "server": ("test", 80), "client": ("test", 1),
            "headers": [(b"content-type", b"application/json"), (b"accept", b"text/event-stream")],
        }  # fmt: skip
        await asyncio.wait_for(main.app(scope, receive, send), 10)

    monkeypatch.setattr(agent, "model", _model(stream, name))
    asyncio.run(leave())


@pytest.mark.parametrize("calls_first", [False, True])
def test_a_reader_who_leaves_before_the_answer_begins(day, monkeypatch, calls_first):
    """The provider reads the question and bills it, and no figure of it ever arrives."""
    begun = asyncio.Event()

    async def stream(messages, info):
        if calls_first and len(messages) == 1:
            async for part in _weights(messages, info):
                yield part
            return
        begun.set()
        await asyncio.sleep(30)
        yield "never sent"

    _left_during(stream, monkeypatch, begun)
    [line] = _logged(day)
    pending = main.limits.request_tokens(len("Which areas are the quietest?"))
    before = line["input_tokens"] - pending
    assert line["finished"] is False and (before > 0) == calls_first
    assert main.limits.spent >= pending * PRICE


def test_a_reader_who_leaves_in_the_middle_of_an_answer_is_counted_once(day, monkeypatch):
    """What the model reported as it began is what counts, with no estimate on top."""
    begun = asyncio.Event()

    async def stream(messages, info):
        yield "The quietest "
        begun.set()
        await asyncio.sleep(30)
        yield "never sent"

    _left_during(stream, monkeypatch, begun)
    [line] = _logged(day)
    assert (line["finished"], line["requests"]) == (False, 1)
    assert 0 < line["input_tokens"] < main.limits.request_tokens(0)
    assert main.limits.spent > 0


def test_the_scripted_and_recorded_models_still_count_for_nothing(client, day, monkeypatch):
    """A demo without a key keeps the configured model's paid name."""
    monkeypatch.setattr(
        agent, "model", FunctionModel(stream_function=_weights, model_name="replay")
    )
    client.post("/agent", json=_body())
    [line] = _logged(day)
    assert line["models"] == ["replay"] and main.limits.spent == 0


def test_a_recording_that_nobody_waited_for_counts_for_nothing(day, monkeypatch):
    """No key: the configured model has its price, and what answers is a recording."""
    begun = asyncio.Event()

    async def stream(messages, info):
        begun.set()
        await asyncio.sleep(30)
        yield "never sent"

    _left_during(stream, monkeypatch, begun, name="replay")
    assert main.limits.spent == 0


def test_a_profile_that_nobody_waited_for_counts(day):
    """The assistant's tool asks a model of its own, and the reader leaves meanwhile."""

    async def run():
        begun = asyncio.Event()

        async def reply(messages, info):
            begun.set()
            await asyncio.sleep(30)

        task = asyncio.create_task(profiles.profile_run(
            get_store(), "retired, with a dog", model=FunctionModel(reply, model_name="paid")
        ))  # fmt: skip
        await begun.wait()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(run())
    [line] = _logged(day)
    assert (line["kind"], line["finished"]) == ("profile", False)
    assert main.limits.spent == pytest.approx(line["input_tokens"] * PRICE) and main.limits.spent


def test_a_profile_whose_draft_was_refused_counts(client, day):
    """The rules answer in the model's place, and the model was paid for all the same."""

    def reply(messages, info):
        return ModelResponse(parts=[TextPart("no draft at all")])

    async def run():
        return await profiles.profile_run(
            get_store(), "retired, with a dog", model=FunctionModel(reply, model_name="paid")
        )

    profile, result = asyncio.run(run())
    assert profile.engine == "rules" and result is None
    [line] = _logged(day)
    assert (line["kind"], line["finished"]) == ("profile", False) and main.limits.spent > 0


def test_a_price_in_the_library_is_kept_and_an_unknown_one_is_counted_by_tokens(day):
    from decimal import Decimal

    used = RunUsage(requests=2, input_tokens=1_000, output_tokens=100, cost=Decimal("0.02"))
    assert runlog.unfinished_record(used, 0.0, ["paid"])["cost"] == 0.02
    known = runlog.unfinished_record(used, 0.0, ["paid"], in_flight=1_000)
    assert known["cost"] == pytest.approx(0.02 + 1_000 * PRICE)
    # A fallback without a list price: the dearest that can be meant, and not nothing
    main.limits.input_price = None
    cautious = runlog.unfinished_record(used, 0.0, ["paid"], in_flight=1_000)["cost"]
    assert cautious == pytest.approx(0.02 + 1_000 * INPUT_PRICE_PER_TOKEN)
    assert runlog.unfinished_record(used, 0.0, ["paid"])["output_tokens"] == 100
    used.cost = None  # some requests answered, and nobody could price them
    assert runlog.unfinished_record(used, 0.0, ["paid"], in_flight=1_000)["cost"] is None
