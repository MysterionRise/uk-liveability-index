# UK Liveability Index

[![CI](https://github.com/MysterionRise/uk-liveability-index/actions/workflows/ci.yml/badge.svg)](https://github.com/MysterionRise/uk-liveability-index/actions/workflows/ci.yml)
[![Release](https://img.shields.io/github/v/release/MysterionRise/uk-liveability-index?label=release)](https://github.com/MysterionRise/uk-liveability-index/releases/latest)
[![Data release](https://img.shields.io/github/v/release/MysterionRise/uk-liveability-index?include_prereleases&filter=data-*&label=data)](https://github.com/MysterionRise/uk-liveability-index/releases)
[![Code: MIT](https://img.shields.io/badge/code-MIT-blue.svg)](LICENSE)
[![Data: ODbL](https://img.shields.io/badge/data-ODbL-blue.svg)](DATA-LICENCE.md)

Every neighbourhood in the UK and Ireland, scored from open data. Choose what matters to you (safety,
schools, green space, transport, pubs, prices…), see the whole country recolour, and ask an
assistant that answers with maps, profiles and comparisons instead of walls of text.

![Choosing "family with children", raising the weight on safety, then asking the assistant where to look around Leeds on a £350k budget: it sets the weights, ranks neighbourhoods and outlines them on the map](docs/media/hero.gif)

- **62,833 neighbourhoods** across the UK and Ireland (2021 LSOAs in England and Wales,
  2022 Data Zones in Scotland, 2021 Super Data Zones in Northern Ireland, 2022 Small Areas
  in Ireland; from a few hundred residents in Ireland and Scotland to a few thousand
  elsewhere), scored 0–100 on nine themes from **about 224 open datasets** (239 in the
  registry): police.uk, the PSNI and the CSO's Garda statistics, NHS,
  Ofsted, DfE, the Welsh and Scottish Governments and the Northern Ireland departments,
  Land Registry, Registers of Scotland and Land & Property Services, ONS, NRS, NISRA and
  the CSO, the SIMD, NIMDM and Pobal indices, Public Health Scotland, Defra and EEA air quality, the Met Office's
  HadUK-Grid climate averages, Environment Agency, Natural Resources Wales and SEPA flood
  maps, strategic noise maps, Ofcom broadband, bus and rail timetables, OpenStreetMap and
  more.
- **Your weights, computed in your browser**, from five ready-made presets, a sentence
  about yourself ("young professional, one child starting school, I need sunshine") or
  any weighting of your own, with a range for how much a preset's result depends on the
  exact weights.
- **An assistant that shows its working**, tested on 148 cases, 104 of them also checking
  that every number in the reply traces to a tool result ([evals](docs/evals.md)).
- **Open**: MIT code, open data under the ODbL, a documented and validated
  [method](docs/methodology.md). It runs on your own machine.
- **Built with** [Pydantic AI](https://ai.pydantic.dev) (the agent),
  [AG-UI](https://docs.ag-ui.com) and [CopilotKit](https://www.copilotkit.ai) (the
  generative UI), [FastMCP](https://gofastmcp.com) and [FastAPI](https://fastapi.tiangolo.com),
  [DuckDB](https://duckdb.org) and [Polars](https://pola.rs) (the pipeline),
  [MapLibre](https://maplibre.org) and [PMTiles](https://docs.protomaps.com/pmtiles/) (the
  map), [Next.js](https://nextjs.org); developed with Claude Code.

## Quickstart

You need [Docker](https://docs.docker.com/get-docker/) (with Compose), `make` and `curl`.
On Windows, use WSL (not tested yet).

**Two minutes, no data download:**

```bash
git clone --depth 1 --branch v0.7.4 https://github.com/MysterionRise/uk-liveability-index.git
cd uk-liveability-index
make up-demo
```

That clones the latest release (`master` may already need data the release's images
cannot read) and runs the small dataset in the repo (Leeds, Brighton, Cardiff, Edinburgh, Belfast and
Dublin) at http://localhost:3000, with the assistant answering its suggested questions from
recordings. The first run pulls the app's images (about 0.6 GB); give Docker about 4 GB of
memory. Stop it with `make down`. Port 3000 taken? `LIX_PORT=3100 make up-demo`. The app
listens on this machine only: `LIX_BIND=0.0.0.0` opens it to your network, where anyone who
reaches it can use the assistant on your key. It answers to `localhost` alone, so name what
others reach it by as well: `LIX_BIND=0.0.0.0 LIX_HOSTS="192.168.1.20 mybox.local" make up`.

**The whole of the UK and Ireland:**

```bash
make quickstart
```

That downloads the newest data release's pack (about 250 MB) and the app's images. Irish
areas are found by place name (Eircode is licensed, so there is no postcode search there).

**Upgrading** an install to a new release: stop the app before its data is replaced, then
take the release's code, its data pack and its images:

```bash
make down
git fetch --depth 1 origin tag vX.Y.Z && git checkout vX.Y.Z   # the release you move to
make data-download
make up
```

On a clone of `master`, `git pull` takes the code instead. `make up` says what to do if
the data and the release do not match; see
[Taking a new data release](docs/data-releases.md#taking-a-new-data-release).

**The assistant** needs a model key to answer anything you ask. Put an
[OpenRouter](https://openrouter.ai) key in `.env` (`make quickstart` creates it from
[.env.example](.env.example)) and start the app again (`make up` on the full pack, `make
up-demo` on the demo). See [Assistant](#assistant) for other
providers, costs and the MCP server.

## What you can do

**Search a postcode or place** to see its profile: the score on each theme against the
council, nation and UK medians, its strengths and weak spots, key facts, and how much
the result depends on the weights.

![Searching for Hebden Bridge: its profile shows its strengths and weak spots, with theme scores against the Calderdale and UK medians](docs/media/search-profile.gif)

**Ask the assistant** to rank, compare or explain areas, or find well-run pubs, GPs and
schools nearby. Its answers are live components that move the map.

![Asking the assistant to compare Far Headingley with Chapel Allerton, then for well-run pubs near LS6 3AA](docs/media/assistant.gif)

**Analyst mode** adds distributions, an overlap heatmap of the indicators, read-only SQL
over every neighbourhood and CSV export.

![Analyst mode: the indicator overlap heatmap and a SQL query ranking local authorities](docs/media/analyst.gif)

**On your phone** it works the same way: pick who you are, ask, tap, search.

<img src="docs/media/tiktok.gif" width="320" alt="The phone layout: choosing family with children recolours the UK, the assistant ranks family areas in Leeds under £350k, a tap opens a neighbourhood's scores, and a search for Hebden Bridge shows its flood risk">

Also: a shortlist with side-by-side comparison, shareable links, light and dark mode, and
the interface in English, Cymraeg, Gàidhlig or Gaeilge (drafts, until fluent speakers have
reviewed them; see
[docs/i18n.md](docs/i18n.md)).
A full walkthrough video comes with each feature
[release](https://github.com/MysterionRise/uk-liveability-index/releases).

## How the scores work

Each neighbourhood gets up to 119 indicators. The 44 that count towards the score are
turned into 0–100 scores, averaged within nine themes (safety, environment, health
services, schools and childcare, transport, amenities, housing, community and climate), and
the themes are weighted by what you choose. Measures that are the same everywhere
(distances, air quality, broadband, sunshine) are ranked across the UK and Ireland; those
each nation records its own way (crime, deprivation, schools, prices) are ranked within
the nation. The other indicators are shown for context, so related measures aren't counted
twice. Ireland's headline percentile and band compare its areas among themselves, because
it scores on fewer themes and stand-ins than the UK nations.

- **Fair to rural areas.** Access measures stop adding points beyond what a typical suburb
  has, and "compare like with like" ranks villages against villages.
- **Uncertain where it should be.** Nudging every theme's weight (200 random draws around
  each preset) shows how stable a result is: "better than 60–81% of the UK and Ireland"
  rather than a falsely precise 72%, and "close call" tags in rankings.
- **Checked.** A review of 62 contrasting places (172 checks, 112 of them run on every
  build) is in [docs/validation.md](docs/validation.md).

The full method, including how Greater Manchester's missing crime data and Ofsted's
framework changes are handled, is in [docs/methodology.md](docs/methodology.md), and every
source with its licence and date is in [docs/data-sources.md](docs/data-sources.md).

## Assistant

The assistant runs on any model [Pydantic AI](https://ai.pydantic.dev) supports; three are
evaluated. The default is Claude Haiku 5.5 through OpenRouter, with an open-weights model
as the fallback:

| Model | Eval cases passed | Typical answer | Cost per question |
|---|---|---|---|
| Claude Haiku 5.5 (default) | 108/109 | 3 s | about $0.001 |
| Qwen 3.8 27B (fallback, open weights) | 95/104 | 3 s | about $0.002 |
| Claude Opus 5.5 | 102/104 | 3 s | about $0.04 |

One full run each, the default on 29 December 2026 and the other two on 24 December, before
the last five cases; a case can pass on one run and fail on the next (two more runs of the
default passed 107 and 108), and [docs/evals.md](docs/evals.md) lists every miss. The $1 daily budget buys several hundred Haiku questions and about twenty-five Opus ones
(the stable prefix is cached, so an Opus follow-up costs a few cents).

Set `LIX_MODEL` in `.env` to use another: `anthropic:claude-opus-5-5`, `openai:gpt-5`,
`google:gemini-2.5-pro`, or a local model with Ollama (`ollama:llama3.1`,
`docker compose --profile local-llm`).

**Caps on what a key can spend.** By default: 30 questions per conversation, 20 a
minute and $1 of spend a day, plus limits on each question's model requests, tool calls and
tokens. A refused question gets a chat reply and the map keeps working. Change them in
`.env`. The caps are counted after each answer, so a burst can overshoot them a little: set
a credit limit on the key itself too, which is the real backstop.

### From Claude Code, Claude Desktop or Cursor

While the app runs, the same seven read-only tools (search a place, an area's profile,
rankings, comparisons, nearby points of interest, a score explanation, the catalogue) are
an [MCP](https://modelcontextprotocol.io) server at `http://localhost:3000/mcp/`:

```bash
# Claude Code
claude mcp add --transport http liveability http://localhost:3000/mcp/
```

Cursor (`.cursor/mcp.json`) and other clients that take a URL:

```json
{ "mcpServers": { "liveability": { "url": "http://localhost:3000/mcp/" } } }
```

Claude Desktop (`claude_desktop_config.json`) reaches a local URL through `mcp-remote`:

```json
{ "mcpServers": { "liveability": { "command": "npx", "args": ["mcp-remote@0.16.0", "http://localhost:3000/mcp/"] } } }
```

## Limitations

- **The five nations publish different data.** A few indicators are England-only (life
  expectancy, GP capacity and ratings, primary school quality) and say so in the other
  nations' profiles. Where a nation has no source for an indicator but a comparable one of
  its own, that stands in and the interface says so: Scotland's recorded crime and access
  to services come from the SIMD, Northern Ireland's domestic rates replace council tax,
  Ireland's bus frequency stands in for the connectivity score and Pobal's index for income
  deprivation. Northern Ireland has no open flood map and no school grades or results, so
  its schools theme is shown as limited data and left out of its overall score; Ireland's
  schools and housing themes are gaps too, and its homes are building footprints rather
  than postcodes, since Eircode is licensed.
- **Neighbourhoods, not streets.** Scores describe areas of a few hundred to a few
  thousand residents, and distances are straight-line.
- **Data has dates.** Each source's data period is shown on the explainer card and in
  [docs/data-sources.md](docs/data-sources.md); the pack comes from a dated data release
  ([docs/data-releases.md](docs/data-releases.md)). Crime in Greater Manchester is
  estimated, because its police force publishes none.
- **Judgement calls.** The weights, thresholds and choice of indicators are explained,
  not objective. Use the scores to explore, not as property, financial or legal advice.
- **Not yet included:** groundwater flooding, and the single garden trees and hedges
  that 10m satellite land cover cannot see (aircraft and industrial noise are mapped only
  where a nation publishes them). Welsh
  nurseries and pharmacies come from OpenStreetMap, and Welsh school quality from each
  council's exam results, because Wales publishes no open per-provider lists or grades.
  Scotland's deprivation index (SIMD 2020) is still on the 2011 Data Zones and is brought
  onto the 2022 zones through postcodes; Scottish house prices are Registers of Scotland's
  annual series on the 2011 zones, brought across the same way; bus timetables in Scotland are published voluntarily,
  so some operators are missing.

## Building the data yourself

The `lix` pipeline rebuilds everything from the original publishers: about 35 GB of
downloads (about 65 GB on disk), then staging, indicators, scores and map tiles.

```bash
make install       # uv sync (needs uv and Python 3.11)
make build-data    # fetch, stage, indicators, score, tiles, validate
make up BUILD=1    # build the images from this checkout
```

How the pipeline, API, assistant and front end fit together, and how to run their tests,
is in [docs/development.md](docs/development.md).

## Contributing

Issues and pull requests are welcome; see [CONTRIBUTING.md](CONTRIBUTING.md). Report
security problems privately ([SECURITY.md](SECURITY.md)).

## Licence

- **Code:** MIT ([LICENSE](LICENSE)).
- **Data:** the data pack is built from open data and released under the Open Database
  Licence because part of it comes from OpenStreetMap ([DATA-LICENCE.md](DATA-LICENCE.md)).
  Reuse must keep the notices in [ATTRIBUTION.md](ATTRIBUTION.md).

Contains public sector information licensed under the Open Government Licence v3.0; OS data,
Royal Mail data and GeoPlace data © Crown copyright and database right 2026; © OpenStreetMap
contributors.
