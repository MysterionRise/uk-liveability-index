"""Limits and a log for live assistant runs.

Every AG-UI run is capped (model requests, tool calls, tokens and, where the provider
reports it, cost) and appended to data/logs/agent.jsonl: the model, the tools it
called, latency and usage. That log is how a demo's cost and behaviour are checked.

LIX_REQUEST_LIMIT    model requests per turn (default 8)
LIX_TOOL_CALL_LIMIT  tool calls per turn (default 12)
LIX_TOKEN_LIMIT      total tokens per turn (default 150,000)
LIX_COST_LIMIT       cost per turn in USD (off by default). Pydantic AI checks it against
                     its own price estimate, which models it can't price (most OpenRouter
                     slugs) don't have: the token limit is what bounds a question's cost
"""

import json
import os
import time
from collections.abc import Callable
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

from pydantic_ai.messages import ModelResponse, ToolCallPart
from pydantic_ai.usage import RunUsage, UsageLimits

from lix_api.agent.limits import (
    FUNCTION_MODELS,
    INPUT_PRICE_PER_TOKEN,
    limits,
    token_limit,
)
from lix_api.agent.models import generic_settings, model_name
from lix_api.agent.settings import number
from lix_core.log import setup_logging
from lix_core.paths import data_dir

logger = setup_logging("agent")


def usage_limits() -> UsageLimits:
    return UsageLimits(
        request_limit=number("LIX_REQUEST_LIMIT", 8),
        tool_calls_limit=number("LIX_TOOL_CALL_LIMIT", 12),
        total_tokens_limit=token_limit(),
        cost_limit=number("LIX_COST_LIMIT", None, Decimal, misread=Decimal("0.10")),
    )


def per_question() -> dict:
    """The caps of one question as they stand, for /health: what a setting came to."""
    caps = usage_limits()
    return {
        "requests": caps.request_limit,
        "tool_calls": caps.tool_calls_limit,
        "tokens": caps.total_tokens_limit,
        "cost": None if caps.cost_limit is None else float(caps.cost_limit),
        "request_seconds": generic_settings()["timeout"],
    }


def run_cost(responses: list[ModelResponse], usage) -> float | None:
    """What a run cost: what the provider billed where it says (OpenRouter puts it in each
    response's provider_details), else Pydantic AI's estimate from list prices."""
    billed = [
        float(c) for m in responses if (c := (m.provider_details or {}).get("cost")) is not None
    ]
    if billed:
        return sum(billed)
    cost = getattr(usage, "cost", None)
    return float(cost) if cost is not None else None


def run_record(result, started: float, kind: str = "chat") -> dict:
    """One JSON-able line describing a finished run (``kind``: chat or profile)."""
    messages = result.new_messages()
    responses = [m for m in messages if isinstance(m, ModelResponse)]
    tools = [p.tool_name for m in responses for p in m.parts if isinstance(p, ToolCallPart)]
    # A property since pydantic-ai 2.66 (still callable there, with a warning that reached
    # the API's log on the first chat turn); a method before
    usage = result.usage if hasattr(result.usage, "requests") else result.usage()
    cost = run_cost(responses, usage)
    return {
        "at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "kind": kind,
        # Who ran it: the app, or an eval or recording run sharing its log (LIX_RUN_SOURCE)
        "source": os.environ.get("LIX_RUN_SOURCE", "app"),
        "model": model_name(),
        "models": sorted({m.model_name for m in responses if m.model_name}),
        "tools": tools,
        "requests": usage.requests,
        "input_tokens": usage.input_tokens,
        "cache_read_tokens": usage.cache_read_tokens,
        "output_tokens": usage.output_tokens,
        "cost": cost,
        "seconds": round(time.monotonic() - started, 2),
    }


def unfinished_record(
    usage: RunUsage, started: float, models: list[str], kind: str = "chat", in_flight: int = 0
) -> dict:
    """The line of a run that never came to its end: stopped by a limit, failed, or left by
    the reader. ``usage`` is what its answered requests used, and ``in_flight`` the input of
    one whose answer nobody waited for and nothing measured: it is paid for all the same."""
    if set(models) <= FUNCTION_MODELS and models:
        in_flight = 0  # a recording or the script was answering, whatever model is configured
    cost = float(usage.cost) if usage.cost is not None else None
    # With tokens that nobody priced there is no cost to add to: `Limits` counts them all
    if in_flight and (cost is not None or not usage.input_tokens):
        price = INPUT_PRICE_PER_TOKEN if limits.input_price is None else limits.input_price
        cost = (cost or 0.0) + in_flight * price
    return {
        "at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "kind": kind,
        "source": os.environ.get("LIX_RUN_SOURCE", "app"),
        "model": model_name(),
        "models": models,
        "tools": [],
        "finished": False,
        "requests": usage.requests,
        "input_tokens": usage.input_tokens + in_flight,
        "cache_read_tokens": usage.cache_read_tokens,
        "output_tokens": usage.output_tokens,
        "cost": cost,
        "seconds": round(time.monotonic() - started, 2),
    }


def log_unfinished(
    usage: RunUsage, started: float, models: list[str], kind: str = "chat", in_flight: int = 0
) -> dict | None:
    """Log a run that never came to its end, if it reached the model at all."""
    if not (usage.requests or usage.has_values() or in_flight):
        return None
    return _log(lambda: unfinished_record(usage, started, models, kind, in_flight))


def log_run(result, started: float, path: Path | None = None, kind: str = "chat") -> dict | None:
    """Append the run to the JSONL log and return it; never let logging break a reply."""
    return _log(lambda: run_record(result, started, kind), path)


def _log(made: Callable[[], dict], path: Path | None = None) -> dict | None:
    try:
        record = made()
        path = path or data_dir("logs") / "agent.jsonl"
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "a") as f:
            f.write(json.dumps(record) + "\n")
        logger.info(
            f"{record['kind']}: "
            + (str(record["tools"] or "no tools") if record.get("finished", True) else "cut off")
            + f" in {record['seconds']}s, "
            f"{record['input_tokens']}+{record['output_tokens']} tokens"
            + (f", cost {record['cost']:.4f}" if record["cost"] is not None else "")
        )
        return record
    except Exception:  # pragma: no cover - logging must not fail a run
        logger.exception("Couldn't log the assistant run")
        return None
