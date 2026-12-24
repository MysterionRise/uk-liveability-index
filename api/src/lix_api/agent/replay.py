r"""Recorded conversations for the demo: record once with a real model, replay offline.

    uv run python -m lix_api.agent.replay record --model openrouter:anthropic/claude-opus-5.5 \
        [--only "young kids"]
    LIX_MODEL=replay uv run lix-api

A cassette maps a user prompt to the model responses of that turn (tool calls, then
the reply). Replaying returns the next recorded response for the prompt, so tools run
for real against the data and the page shows live cards; prompts that weren't recorded
fall back to the scripted model (or ``fallback``).

LIX_REPLAY_DELAY     seconds between streamed words (default 0); a little delay makes
                     recorded answers stream naturally in screen recordings
"""

import argparse
import asyncio
import json
import os
import re
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from uuid import uuid4

from pydantic_ai.messages import (
    ModelMessage,
    ModelMessagesTypeAdapter,
    ModelRequest,
    ModelResponse,
    TextPart,
    ToolCallPart,
    UserPromptPart,
)
from pydantic_ai.models.function import AgentInfo, DeltaToolCall, FunctionModel

from lix_core.paths import get_project_root

PROMPTS = get_project_root() / "config" / "demo.yaml"
CASSETTES = get_project_root() / "config" / "demo_cassettes.json"


def normalise(text: str) -> str:
    return re.sub(r"\s+", " ", text.strip().lower()).strip(" ?.!")


def _turn(messages: list[ModelMessage]) -> tuple[str, int]:
    """The current user prompt and how many responses the model has given since it."""
    for i in range(len(messages) - 1, -1, -1):
        m = messages[i]
        if isinstance(m, ModelRequest):
            prompt = next((p.content for p in m.parts if isinstance(p, UserPromptPart)), None)
            if prompt is not None:
                text = prompt if isinstance(prompt, str) else json.dumps(prompt)
                answered = sum(isinstance(x, ModelResponse) for x in messages[i + 1 :])
                return normalise(text), answered
    return "", 0


def load_cassettes(path: Path = CASSETTES) -> dict[str, list[ModelResponse]]:
    if not path.exists():
        return {}
    raw = json.loads(path.read_text())
    return {
        key: [
            m
            for m in ModelMessagesTypeAdapter.validate_python(turn)
            if isinstance(m, ModelResponse)
        ]
        for key, turn in raw.items()
    }


def _with_own_ids(response: ModelResponse, run: str) -> ModelResponse:
    """The recorded response with its calls' ids made this run's. Under the ids they were
    recorded with, a question asked twice gave the page two calls of one name: it put both
    results with the first, and the second answer stood without its card (#487). A result
    takes its call's id, so it needs nothing here."""
    return replace(
        response,
        parts=[
            replace(p, tool_call_id=f"{p.tool_call_id}_{run}") if isinstance(p, ToolCallPart) else p
            for p in response.parts
        ],
    )


Responder = Callable[[list[ModelMessage], AgentInfo], ModelResponse]


def replay_model(path: Path | None = None, fallback: Responder | None = None) -> FunctionModel:
    """Replays recorded turns; other prompts go to ``fallback`` (the scripted model)."""
    from lix_api.agent.models import _scripted

    cassettes = load_cassettes(path or CASSETTES)
    other = fallback or _scripted
    delay = float(os.environ.get("LIX_REPLAY_DELAY", 0))

    def respond(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        prompt, answered = _turn(messages)
        recorded = cassettes.get(prompt)
        if recorded and answered < len(recorded):
            return _with_own_ids(recorded[answered], messages[-1].run_id or uuid4().hex)
        return other(messages, info)

    async def stream(messages: list[ModelMessage], info: AgentInfo):
        response = respond(messages, info)
        calls = {}
        for part in response.parts:
            if isinstance(part, TextPart):
                for word in re.split(r"(?<= )", part.content):
                    if delay:
                        await asyncio.sleep(delay)
                    yield word
            elif isinstance(part, ToolCallPart):
                args = part.args if isinstance(part.args, str) else json.dumps(part.args or {})
                calls[len(calls)] = DeltaToolCall(
                    name=part.tool_name, json_args=args, tool_call_id=part.tool_call_id
                )
        if calls:
            yield calls

    return FunctionModel(respond, stream_function=stream, model_name="replay")


def without_preamble(response: ModelResponse) -> ModelResponse:
    """A response that calls tools keeps the calls, not text written beside them: that is
    thinking aloud the instructions forbid ("Need indicator id; guess raw__broadband?"),
    and a visitor watching a replay would read it (v0.7.1 hardening pass)."""
    if not any(isinstance(p, ToolCallPart) for p in response.parts):
        return response
    return replace(response, parts=[p for p in response.parts if not isinstance(p, TextPart)])


# Added to the assistant's own instructions while it is recorded. Building a profile asks a
# model of its own, which a replay does not have: it fell back to the rules, and the Welsh,
# Gaelic and Irish family questions ranked on balanced weights under a reply about a family
# profile (v0.7.3 pass)
RECORDING = """This answer is kept and shown again later beside the same tool results, without
a model. So set weights with set_weights, never with set_profile, and do not speak of a
profile. Say only what the results of this turn show: no rating, order, figure, street or
direction that is not in them, and call an area close, top, best or highest only where its
place in the list or its own score says so. Before you say that some areas lead, follow, cost
less or score better, go through the list and see that it holds for each of them against each
of the others. Do not mention that you are recorded."""


def needs_a_model(turn: list[ModelResponse]) -> bool:
    return any(
        isinstance(p, ToolCallPart) and p.tool_name == "set_profile" for m in turn for p in m.parts
    )


async def record(model_name: str, path: Path = CASSETTES, only: str | None = None) -> dict:
    """Run every demo prompt (a fresh conversation each) and save the model's responses;
    with ``only``, the prompts that contain it, beside the other recordings as they are."""
    import yaml
    from pydantic_ai.ui import StateDeps

    from lix_api.agent.agent import agent
    from lix_api.agent.models import model_settings
    from lix_api.agent.runlog import usage_limits
    from lix_api.agent.state import LiveabilityState

    prompts = yaml.safe_load(PROMPTS.read_text())["prompts"]
    beside = path if path.exists() else CASSETTES
    cassettes = json.loads(beside.read_text()) if only else {}
    for item in prompts:
        if only and only.lower() not in item["text"].lower():
            continue
        deps = StateDeps(LiveabilityState(**item.get("state", {})))
        result = await agent.run(
            item["text"],
            deps=deps,
            instructions=" ".join([RECORDING, item.get("note", "")]).strip(),
            model=model_name,
            model_settings=model_settings(),
            usage_limits=usage_limits(),
        )
        turn = [without_preamble(m) for m in result.new_messages() if isinstance(m, ModelResponse)]
        if needs_a_model(turn):
            raise SystemExit(
                f"{item['text']!r} built a profile, which a replay cannot: record it again"
            )
        cassettes[normalise(item["text"])] = json.loads(ModelMessagesTypeAdapter.dump_json(turn))
        tools = [p.tool_name for m in turn for p in m.parts if isinstance(p, ToolCallPart)]
        print(f"recorded {item['text'][:60]!r}: {tools or 'no tools'}")
    path.write_text(json.dumps(cassettes, indent=1, ensure_ascii=False))
    return cassettes


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    sub = parser.add_subparsers(dest="cmd", required=True)
    rec = sub.add_parser("record", help="Record the demo prompts with a real model")
    rec.add_argument("--model", required=True)
    rec.add_argument("--only", help="Only the prompts that contain this text")
    rec.add_argument("--out", type=Path, default=CASSETTES, help="Where to save them")
    args = parser.parse_args()
    if args.cmd == "record":
        os.environ["LIX_MODEL"] = args.model  # model_settings() follows the model
        os.environ["LIX_RUN_SOURCE"] = "record"  # not the app's spend
        os.environ.setdefault("PYDANTIC_AI_NO_BANNER", "1")
        asyncio.run(record(args.model, args.out, only=args.only))
        print(f"Wrote {args.out}")


if __name__ == "__main__":
    main()
