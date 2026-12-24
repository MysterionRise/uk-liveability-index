"""A question that the visitor stopped, as the model reads it later (#295).

The page closes its turn with a word or two ("Stopped.") under the question's id and
"-closed" (closeTurn in web/lib/conversation.ts); FriendlyAGUIAdapter adds a note there."""

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

WEB = Path(__file__).parents[2] / "web" / "messages"
STOPPED = {
    locale: json.loads((WEB / f"{locale}.json").read_text())["SidePanel"]["stopped"]
    for locale in ("en", "cy", "gd", "ga")
}


@pytest.fixture(autouse=True)
def limits(monkeypatch):
    """No question has been asked yet: the API's own limiter counts for the whole test run."""
    from lix_api import main
    from lix_api.agent.limits import Limits

    monkeypatch.setattr(main, "limits", Limits.from_env())


@pytest.fixture
def client(store):
    from lix_api.main import app

    with TestClient(app) as c:
        yield c


def _user(id, content="Make safety count three times as much"):
    return {"id": id, "role": "user", "content": content}


def _said(id, content):
    return {"id": id, "role": "assistant", "content": content}


def _closed(question, content=STOPPED["en"]):
    return _said(f"{question}-closed", content)


def _tool(id, result='{"theme_weights": {"safety": 3}}'):
    """A tool that had finished, as the page sends it back."""
    function = {"name": "set_weights", "arguments": "{}"}
    call = {"id": id, "type": "function", "function": function}
    return [
        {"id": f"{id}-m", "role": "assistant", "toolCalls": [call]},
        {"id": f"{id}-r", "role": "tool", "toolCallId": id, "content": result},
    ]


def _ask(client, *before, question="Where is the nearest GP?", fails=False):
    """``question`` after the messages ``before`` it: the reply as it was sent, and what the
    model read of the assistant's earlier words, a list for each turn of its own."""
    from pydantic_ai.exceptions import ModelHTTPError
    from pydantic_ai.messages import ModelResponse, TextPart
    from pydantic_ai.models.function import FunctionModel

    from lix_api.agent.agent import agent

    read = []

    async def stream(messages, info):
        said = [m for m in messages if isinstance(m, ModelResponse)]
        read.extend(p.content for m in said for p in m.parts if isinstance(p, TextPart))
        if fails:
            raise ModelHTTPError(status_code=500, model_name="test")
        yield "The nearest one is 300 m away."

    body = {
        "threadId": "t", "runId": "r", "state": {}, "tools": [], "context": [],
        "forwardedProps": {}, "messages": [*before, _user("now", question)],
    }  # fmt: skip
    with agent.override(model=FunctionModel(stream_function=stream)):
        reply = client.post("/agent", json=body, headers={"accept": "text/event-stream"})
    assert reply.status_code == 200
    return reply.text, read


@pytest.mark.parametrize("locale", STOPPED)
def test_the_model_is_told_that_a_stopped_question_is_withdrawn(client, locale):
    """Claude Haiku took "Stopped." for the end of a comparison, but it set the weights that
    a stopped question had asked for along with the next answer, in 14 of 16."""
    _, read = _ask(client, _user("q1"), _closed("q1", STOPPED[locale]))
    assert len(read) == 1 and read[0].startswith(f"{STOPPED[locale]} [The visitor stopped")
    assert "It is withdrawn: call no tool and change no weights for it" in read[0]
    assert "unless they ask for it again" in read[0]
    assert "stays" not in read[0]


def test_what_a_stopped_question_had_already_done_is_not_called_undone(client):
    """The weights that its tool had set are on the page: the model must not set them back."""
    _, read = _ask(client, _user("q1"), *_tool("c1"), _closed("q1"))
    assert "What its tools had already done stays as it is. The rest is withdrawn" in read[-1]
    assert "It is withdrawn" not in read[-1]


def test_each_stopped_question_has_the_note_that_fits_it(client):
    _, read = _ask(
        client,
        _user("q0"), *_tool("c0"), _said("a0", "Done: safety counts three times as much."),
        _user("q1"), _closed("q1"),
        _user("q2"), *_tool("c2"), _said("a2", "I'm looking for"), _closed("q2"),
        _user("q3"), _closed("q3"),
    )  # fmt: skip
    assert read[0] == "Done: safety counts three times as much."
    assert read[2] == "I'm looking for"
    notes = [read[1], read[3], read[4]]
    assert all(note.startswith("Stopped. [The visitor stopped") for note in notes)
    # A tool of another question, before it or after it, is nothing that this one did
    assert ["stays as it is" in note for note in notes] == [False, True, False]


def test_an_answer_that_says_the_same_words_is_an_answer(client):
    said = [_said("a1", "Stopped."), _user("q2"), _said("a2-closed", "Stopped.")]
    _, read = _ask(client, _user("q1"), *said)
    assert read == ["Stopped.", "Stopped."]


@pytest.mark.parametrize("fails", [False, True])
def test_the_visitor_is_not_shown_the_note(client, fails):
    before = [_user("q1"), _closed("q1"), _user("q2"), *_tool("c2"), _closed("q2")]
    for question in ("Where is the nearest GP?", "And a school?"):
        reply, read = _ask(client, *before, question=question, fails=fails)
        assert sum("withdrawn" in words for words in read) == 2
        assert "RUN_FINISHED" in reply and "TEXT_MESSAGE_CONTENT" in reply
        assert "withdrawn" not in reply and "The visitor" not in reply
        before += [_user("q3", question), _said("a3", "The nearest one is 300 m away.")]


def test_the_note_does_not_count_as_the_visitors_words(client, monkeypatch):
    """The limits look at what the page sent: a question of the greatest length is answered
    after a stopped one, and the conversation is as long as if the turn had ended in an answer."""
    from lix_api import main
    from lix_api.agent.limits import MAX_USER_MESSAGE_CHARS

    admit, counted = main.limits.admit, []

    def counting(turns, locale, input_chars=0):
        counted.append((turns, input_chars))
        return admit(turns, locale, input_chars=input_chars)

    monkeypatch.setattr(main.limits, "admit", counting)
    longest = "x" * MAX_USER_MESSAGE_CHARS
    for closing in (_closed("q1"), _said("a1", "Stopped.")):
        reply, read = _ask(client, _user("q1"), closing, question=longest)
        assert "300 m away" in reply and len(read) == 1
    assert len(counted) == 2 and counted[0] == counted[1]
