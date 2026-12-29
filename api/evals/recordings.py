"""Do the demo's recorded answers still say what their cards show?

    uv run python -m evals.recordings [config/demo_cassettes.json]

A recording is prose, and its tools run again on whatever pack is there: with new data or a
new way to work out a price, the reply spoke of a price "right at your limit" of £350,000
beside a card with £289,502, and recommended places that its list did not have (v0.7.4 pass).
This plays every recording on the present pack and names

- the figures of the reply that no result of it has, a difference of two included: a reply
  that gives one is looked at by hand, and
- the areas, places, pubs, shops and so on that it names and no result of it does.

It cannot see a wrong order or a wrong "about the same": read the replies too (``--show``).
"""

import argparse
import asyncio
import json
import os
import re
from dataclasses import dataclass, field
from pathlib import Path

import yaml
from pydantic_ai.messages import ModelResponse, TextPart

from evals.evaluators import figures_by_row, grounded_numbers
from evals.harness import CaseInput, Trace, run_case
from lix_api.agent.replay import CASSETTES, PROMPTS, load_cassettes, normalise, replay_model
from lix_api.store import get_store

# Shorter names, and names of one plain word such as "Centre", are words of a sentence too
SHORTEST = 6
NATIONS = {"England", "Scotland", "Ireland", "Northern Ireland", "Britain", "Alba", "Cymru"}
# "In Wales", "in Cardiff", "of Ireland", "of Dublin", "of the city": another first letter
INFLECTED = {"Nghymru", "Gymru", "Chymru", "Nghaerdydd", "Gaerdydd", "Chaerdydd"} | {
    "Éirinn",
    "Éireann",
    "Bhaile",
    "Átha",
    "Cliath",
    "Chathair",
    "Chomhairle",
}
NAME_COLUMNS = ("name", "name_cy", "name_gd", "name_ga", "name_alt")


@dataclass
class Played:
    prompt: str
    reply: str
    figures: list[str] = field(default_factory=list)
    names: list[str] = field(default_factory=list)
    words: list[str] = field(default_factory=list)
    # No answer at all: no recording of the prompt, an empty one, or a tool that failed
    fault: str = ""
    # The six-city demo lacks the place: it has no York
    missing: bool = False

    @property
    def wrong(self) -> bool:
        return bool(self.fault or self.figures or self.names or self.words) and not self.missing


def known_names(serve: Path) -> set[str]:
    import polars as pl

    def of(data: pl.DataFrame) -> set[str]:
        columns = [c for c in NAME_COLUMNS if c in data.columns]
        return {n for c in columns for n in data[c].drop_nulls().to_list()}

    areas = pl.read_parquet(serve / "areas.parquet")
    small = pl.col("level").is_in(["lsoa", "msoa"])
    names = of(areas.filter(small))
    for table in ("places", "pois"):
        names |= of(pl.read_parquet(serve / f"{table}.parquet"))
    # A council, a city or a country may be named without having been looked up
    names -= of(areas.filter(~small)) | NATIONS
    return {n for n in names if len(n) >= SHORTEST and n[0].isupper()}


def names_without_a_result(reply: str, sources: str, names: set[str]) -> list[str]:
    """The known names in the reply that its results lack. Only the longest at a spot counts:
    "Otley South", not "Otley" in it."""
    words = [(m.start(), m.end()) for m in re.finditer(r"[^\W\d_][\w'’.-]*", reply)]
    found: list[tuple[int, int]] = []
    for i, (start, _) in enumerate(words):
        if not reply[start].isupper():
            continue
        for _, end in reversed(words[i : i + 7]):
            if reply[start:end].rstrip(".’'") in names:
                found.append((start, end))
                break
    spoken = [
        reply[a:b].rstrip(".’'")
        for a, b in found
        if not any(c <= a and b <= d and (c, d) != (a, b) for c, d in found)
    ]
    said = sources.casefold()
    return sorted({n for n in spoken if n.casefold() not in said})


def unknown_words(reply: str, sources: str) -> list[str]:
    """Words with a capital inside a sentence that no result has: a place that this pack
    does not know at all, such as Stillorgan on the demo, which has only Dublin City."""
    said, out = sources.casefold(), set()
    for m in re.finditer(r"[^\W\d_]{4,}", reply):
        before = reply[: m.start()].rstrip(' ("“‘*')
        inside = bool(before) and before[-1] not in ".!?:\n-"
        if inside and m[0][0].isupper() and m[0].casefold() not in said and m[0] not in INFLECTED:
            out.add(m[0])
    return sorted(out)


def problems(trace: Trace, prompt: str, names: set[str], demo: bool = False) -> Played:
    arguments = [json.dumps(c.args, ensure_ascii=False) for c in trace.calls]
    sources = [*trace.returns, trace.prompt, trace.instructions, *arguments]
    failed = any(r.startswith('{"error"') for r in trace.returns)
    return Played(
        prompt=prompt,
        reply=trace.reply,
        figures=grounded_numbers(
            trace.reply, sources, figures_by_row(trace.returns), differences=False
        ),
        names=names_without_a_result(trace.reply, "\n".join([*trace.returns, prompt]), names),
        words=unknown_words(trace.reply, "\n".join(sources)),
        fault="" if trace.reply.strip() and not failed else "a tool failed" if failed else "empty",
        missing=failed and demo,
    )


async def play(path: Path = CASSETTES) -> list[Played]:
    from lix_core.paths import data_dir

    get_store()
    names = known_names(data_dir("serve"))
    demo = bool(json.loads((data_dir("serve") / "manifest.json").read_text()).get("demo"))
    # Where a recording ends too soon, the app falls back to a stock sentence, which would
    # pass here for an answer
    silence = ModelResponse(parts=[TextPart(" ")])
    model, recorded = replay_model(path, lambda *_: silence), load_cassettes(path)
    out = []
    for item in yaml.safe_load(PROMPTS.read_text())["prompts"]:
        if normalise(item["text"]) not in recorded:
            out.append(Played(item["text"], "", fault="not recorded"))
            continue
        case = CaseInput(turns=[item["text"]], state=item.get("state", {}))
        trace = await run_case(case, model)
        if trace.error:
            raise SystemExit(f"{item['text']!r}: {trace.error}")
        out.append(problems(trace, item["text"], names, demo))
    return out


def main() -> None:
    parser = argparse.ArgumentParser(description="Check the recorded answers on this pack")
    parser.add_argument("path", type=Path, nargs="?", default=CASSETTES)
    parser.add_argument("--show", action="store_true", help="Print every reply")
    args = parser.parse_args()
    os.environ["LIX_MODEL"] = "replay"
    played = asyncio.run(play(args.path))
    wrong = sum(p.wrong for p in played)
    for p in played:
        if args.show or p.wrong:
            state = "WRONG" if p.wrong else "not in the demo" if p.missing else "ok"
            print(f"\n{state}: {p.prompt}")
            if p.wrong:
                print(f"  {p.fault} figures {p.figures}, names {p.names}, words {p.words}")
            print(f"  {p.reply}")
    away = sum(p.missing for p in played)
    print(f"\n{len(played)} recordings: {wrong} wrong, {away} of places that the demo lacks")
    raise SystemExit(1 if wrong else 0)


if __name__ == "__main__":
    main()
