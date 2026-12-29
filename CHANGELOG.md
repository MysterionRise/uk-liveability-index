# Changelog

All notable changes to this project. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and versions follow
[Semantic Versioning](https://semver.org/).

## [Unreleased]

## [0.7.4] - 2026-12-29

**Upgrading from v0.7.3:** take the code, then `make up`. This release reads the data packs
that v0.7.3 reads (serve schema 6). To take a newer pack: `make down`, `make data-download`,
`make up`. [docs/data-releases.md](docs/data-releases.md) lists them.

### Added

- Rankings, comparisons, cards and explanations name the measures that a score is without
  because the area has no figure for them. Health is 100 in part of Portlaoise, where the map
  has no GP practice, and nothing said what it was 100 of (#524, #536).
- The Area card says which neighbourhood its small area is part of, with that place's own
  score, and names every theme in the top or bottom tenth. Saving, "Show on map" and "Copy
  link" are in its first row (#404).
- "New conversation" starts again without a reload, and a question can be stopped (#368, #295).
- A ranking takes several places at once: "Leeds and Bradford", "Kent and Medway", "Shropshire,
  Telford and Wrekin". It ranks all of them, or says which one it can't take (#466, #376).
- Areas of one name in one council say what each lies around, in the search box and in the
  assistant's question (#375).

### Changed

- One neighbourhood has one typical price, in a list, under a cap, in a comparison and on its
  card: the geometric mean of its parts, weighted by residents (#284).
- A ranking says what limited it: the price cap, how many places are left under it, and how
  many have no price (#356, #409). A list of the nearest places gives the whole count (#355).
- A comparison has the better figure of each row in bold, prices, crime rates and distances
  included, and the assistant says in words which area is the dearer and which is the safer
  (#410, #455).
- On a phone the conversation has the map's room, and "Show the map" brings it back, also on a
  wide phone held sideways, which showed no line of the answer (#512, #568).
- An area's strengths and weaker spots go by how it compares with other areas, as the map's
  tooltip does, and no longer by the bare score. Rail service that beats 72% of areas was
  called a weaker spot, and broadband that beats 13% was called good (#566).
- The map follows the answer: to a comparison's areas, to a place picked from a list, and
  every area of the answer is marked (#361, #362). Averages are called averages (#358).

### Fixed

- One failed request no longer ends a visit. A reply that cannot be read, a broken card or a
  refused file says so in its own place, with "Try again" where that helps; the map is drawn
  without its background if need be (#365, #366, #367, #383).
- "Search is unavailable" can be read: it lay under the map. The Area tab has "Try again" too,
  and with the assistant out of reach the chat no longer says that search still works (#558).
- The recorded answers, which are all that the app has without a model key, are new and agree
  with their cards. One called a price "right at your limit" of £350,000 beside a card with
  £289,502.
- The day's budget (`LIX_DAILY_BUDGET`) counts answers that were cut off too, by a limit, an
  error or a closed page.
- In a private window the map could lose its colours, or some measures, from the second visit
  on (#500). First colours come sooner: 3.4 s, not 14, at phone size on a slowed processor.
- A profile keeps to what was asked for in every nation that measures it (#369). "We have
  little money" and "a wealthy area is too expensive for us" no longer favour better-off areas
  (#511).
- The assistant knows which area is open, what it is compared with, whose profile is on, and when
  the weights have been changed since it set them or ranked with them (#417, #294). It gives
  Scottish pubs no hygiene number (#482), and no longer calls the dearer of two areas "more
  affordable" for its better housing score (#549).
- "Newcastle", "Hull" and "Stoke" find the cities first, and "Londonderry" finds Derry (#375).
- A suburb asked for by its bare name is the neighbourhood of that name, in the search box too:
  "Dalkeith" was Eskbank and "Alwoodley" was Moor Allerton (#565).
- "Closer to a station" ranks by the distance to one, not by how busy the stations are (#566).
  "Is York safe?" is answered with the figure of the whole city first, then its centre (#256).
- The score bars of a ranking can be told from their background, and cards in the chat have the
  same light lines as in the Area tab (#567).
- Choosing a council, county or region in the search box leaves nothing of the last place
  (#353).
- A theme with every measure switched off no longer fails a ranking (#505). Without a model
  key, a recorded question asked twice has its card both times (#487).
- A link opens in the language it was made in, Back returns to the page as it was left, and it
  leaves "How scores work" (#371, #523, #531). A change of language changes every name on the
  map (#374). The keyboard's focus can be seen on the map and in the search list (#372, #373).

### For maintainers

- The release build waits up to a minute for the registry to show the images it has just taken,
  and one image that fails no longer cancels the other's job (#484).
- `python -m evals.recordings` plays every recorded answer on the present data and names the
  figures and places that its results do not have (#558).
- The question set passes fewer wrong replies: it looks at which profile a reply names first, and
  takes both names of a measure (#301, #417, #482).

## [0.7.3] - 2026-12-23

**Upgrading from v0.7.2 or earlier.** This release reads a new data pack (serve schema 6),
and the app must be stopped before the pack is replaced: `make down`, take the code (`git
pull`, or `git fetch --depth 1 origin tag v0.7.3 && git checkout v0.7.3` on a clone of a
release), `make data-download` (data-2026-11.1, about 270 MB), `make up`. On the demo
alone: take the code, then `make up-demo`. `make up` now refuses a pack of another schema
before starting, saying which to fetch, and puts right a pack replaced while the app ran
(#326, #327). [docs/data-releases.md](docs/data-releases.md#taking-a-new-data-release)
has the details and the way back.

### Added

- Seven context measures, scored by no preset. Rent, crowding, students and the 20-to-34s
  are among the profile card's facts where the nation publishes them, rent, crowding and
  students are rows of a comparison, and all seven are in a theme's explanation. In housing: **overcrowded households** (fewer bedrooms than the bedroom
  standard asks for; England, Wales and Scotland), **people per room** (Ireland, whose
  census counts rooms rather than rating occupancy, so it is a measure of its own with
  its own unit), **private rent** (the council area's average a month, from ONS's Price
  Index of Private Rents; England and Wales) and **rent to local income** (a year of
  that rent over the wider neighbourhood's mean net household income). In community:
  **full-time students** (England, Wales, Scotland and Ireland, ranked within the
  nation because Ireland counts a wider group), **residents aged 20 to 34** and
  **residents under 16** (all five nations). The share of residents aged 65 and over
  now covers Ireland too. Northern Ireland publishes overcrowding and students for
  wards only, and Scotland and Northern Ireland publish rents by rental market area:
  both wait for a quality level between council and neighbourhood (#261). The census
  tables behind them share one staged form with a column per idea, whichever way a
  nation's census cuts it (#78, #85, #36).
- A county works as the place to rank within. "Within Devon" ranked one district of it
  (whichever the search found first: North Devon for one model, West Devon for another);
  it now ranks the small areas of the whole county, across its ten councils with Plymouth
  and Torbay, and "Kent" across its thirteen with Medway. Each British small area takes
  the ceremonial county its centre lies in (OS Boundary-Line), so a council a county
  boundary divides is divided: the part of Stockton-on-Tees south of the Tees is in North
  Yorkshire, the rest in County Durham. Ireland keeps its curated counties. A word that
  ends several counties' names is all of them ("Yorkshire", "Sussex") and one that ends
  two regions' names is both ("the Midlands"); a name that is exactly a place stays that
  place ("Durham" is the city, "County Durham" the county; "Inverness" the city,
  "Inverness-shire" the old county); outside England a county that shares a council's name
  is left to the council ("Gwynedd"). A council with less than 2% of its residents across a
  county's edge counts as the county most of them live in. A ranking's `within` says
  what was used, and its card names the councils it takes in and which of them only in
  part, as does `covers` in the API's reply, a list of `{name, part}`. A search scope after
  a comma takes the same counties ("Whitby, Yorkshire"). Northern Ireland's six counties
  are not covered yet (#233, #315, #330, #331, #413).

### Fixed

- A search took letters inside a word for a match: "Headingley in Leeds" was a small area
  by Dingle in Kerry. It matches whole words now, and of places with one name the best known
  comes first: "Clapham" was a village in North Yorkshire and is London's (#283).
- An address finds its place in more of the ways people write one: with a nation ("Kent,
  UK"), a county ("Hull, East Yorkshire", "Hove, E. Sussex"), a postcode ("London SE22"), a
  post town ("Portishead, Bristol") or an area with no border of its own ("Keswick, Lake
  District", "Portree, Isle of Skye") (#328, #329).
- A place that cannot be found is refused, and the assistant says which part it did not
  know. "Within East Anglia" ranked East Kilbride, and "Perth, Australia" was Perth in
  Scotland (#329).
- One area showed two figures: its overall was 54.4 in a profile and 54.5 in a comparison,
  because each result rounded for itself. A profile, a comparison, a ranking and an
  explanation now round once, the same way (#354).
- A ranking by one measure could give another list on the next call when areas tied at the
  cut. Ties are ordered by code now, and a list that leaves out areas with exactly the last
  one's figure says how many there are (#334).
- A comparison across nations marks only the rows the nations measure from different
  sources, says why in a footnote, and tells the assistant not to rank the areas by them.
  An Irish area without a percentile is compared with Ireland's medians (#332).
- The shares of residents under 16 and 65 and over are in profiles and comparisons, where
  the assistant said the index had none (#333).
- Cards no longer print a 0 to 100 score beside a measure that is not scored, and a
  ranking's bars follow the figures they stand beside (#411).
- Asking "why" used up the conversation: one explanation put up to 87,000 characters into
  every later request, and the next question of two steps stopped on the token limit. The
  assistant reads about a tenth of it now and can ask for one theme in full; the card keeps
  everything, and the budget's estimate counts the short form (#336).
- The assistant's weights stay within the sliders' 0 to 3, and the reply says when one was
  cut. A change it refused had already been half written, so every later ranking failed; it
  now changes nothing. Going back to a preset clears the profile. "Crime matters more to us
  than the commute" no longer cuts the commute's weight as well (#337, #378).
- A saved profile that named a measure this data pack does not have left the Area tab empty,
  and the assistant refused every question after it. The page and the assistant now leave out
  what the pack does not have and go on with the rest; the saved profile keeps it for a pack
  that does (#483).
- Opening a link that names a profile replaced the one saved in the browser. It shows as
  "Shared profile" now, and is saved only with "Keep as my profile" (#341).
- The map's legend and hover say when a measure is ranked within each nation, and no longer
  call a measure that counts toward no score better or worse (#335).
- The per-question caps in `.env` reach the assistant in Docker, and `/health` shows them.
  `make up` follows `LIX_PORT` and `LIX_SERVE_DIR` from `.env`, and a cap that is no number
  leaves the default in force with a line in the log (#339).
- Every refused question is logged with its reason and counted in `/health`, never with its
  text (#340).
- Figures from few observations say "small sample", not "few sales", whatever they measure
  (#338).
- No document gave the upgrade steps, and the README's two-minute path cloned `master`
  while `make up` pulled the last release's images: after a schema change on `master` the
  first run failed. The README clones the release now (a docs check holds its tag, and the
  images `docker-compose.yml` names, to the version in `pyproject.toml`), the README,
  `docs/data-releases.md` and each release's notes give the upgrade as commands in an
  order that works, and `docs/development.md` no longer lists as planned what this
  release ships (#327).
- A data pack unpacked while the app ran left its containers on the removed folder (the
  map's files answered 404, the API kept the old pack in memory) and `make up` printed
  "Running at" without recreating them. The containers that mount the pack now carry its
  build stamp, so `make up` recreates them, and it fails unless the data files and the
  API both serve the pack on disk. A pack of another schema is refused before anything
  starts, with the remedy for its direction: `make data-download` for an older pack, a
  newer app (or an older pack) for a newer one, where `make data-download` would fetch
  the same pack again. The API's and the page's messages say the same, the API stops on
  one line rather than a traceback, and a failed start prints the API's last lines
  (#326).
- A comparison's reply could call the wrong area the best for schools, or for another theme,
  against the card beside it. The assistant is given the leader of each row now, as the card
  shows it. Single figures can still be stated the wrong way round (#455).
- Asked about a town after a ranking that held one part of it, the assistant answered for
  that part alone: "Is Exmouth prone to flooding?" got the figure of its driest part. A
  profile and an explanation of one part of a town say so and name the others.
- The assistant can say what the map's colours mean.
- With a key for Anthropic, OpenAI or Google only, the assistant stayed off and asked for an
  OpenRouter key, because the default fallback model is on OpenRouter. A fallback without a
  key is left out now, with a line in the log (#470).
- The assistant refused ordinary conversations on a default install ($1.00 a day,
  Claude Haiku): the check before a question priced the conversation the page sends
  back, tool results included, at an Opus-class rate, four characters a token and three
  requests, about 130 times what the turns cost, and refused the second question after
  a "why". It now prices at the configured model's list price (the dearest of the model
  and its fallbacks; the cautious rate only where none is listed; nothing for a free
  model), at 2.5 characters a token with the fixed prompt, and never above the tokens a
  run may use. When it does refuse, the reply says the conversation is long and that a
  new one will be answered, or that the day's budget is nearly used, and the API logs
  the refusal with its reason (#325).

- On Anthropic's own API (`LIX_MODEL=anthropic:…`), a follow-up question had its first
  request refused and sent again. A thinking block is tied to the system prompt it was
  written under, and ours ends with a line about the page's state (the preset, the open
  area, the shortlist), which a tool in the turn before had changed. For accounts created
  since 31 August 2026 the API answers 400; the library then sent the request again
  without the block, so the replies were right and one round trip was wasted. It reached
  callers that hand the whole history from one turn to the next (the evals: two of the
  four two-turn cases on Claude Haiku 5.5), not the web app, whose browser never sends an
  earlier turn's thinking back. Earlier turns now go to the model without their thinking
  for every caller, as they do from the page; a turn's own blocks stay, since its tool
  calls need them. Each refusal now reaches the server's log (Python printed the
  library's warning once per process), and an eval report counts them
  (`thinking_refusals`) (#303).
- A refresh counted Natural Resources Wales's two flood layers (rivers, the sea) as a new
  edition every time, downloaded their 1 GB again and rebuilt the flood stage. They were
  fetched as one WFS `GetFeature` file, which the server writes afresh on each request,
  so its checksum never repeated. They are now versioned as the surface-water layer is,
  by the layer's feature count, and with it the newest publication date among its
  features (`version_field`, one small request), so a layer republished with the same
  count is still seen. An unchanged layer is neither downloaded nor listed. The next data
  release lists both once more as a new edition, because the form of the version changed;
  their contents are the same, feature for feature (#232).

- English GP surgeries were named in capitals ("HEBDEN BRIDGE GROUP PRACTICE"): the NHS
  list writes all 6,555 that way. So were a third of Welsh schools ("PONTARDDULAIS
  PRIMARY SCHOOL" beside "Ysgol Bro Plenydd"), and Northern Ireland's list writes the
  surnames so ("Dr. MCGLADE & PARTNERS", 297 of 304). They are now in title case in the
  pack ("Hebden Bridge Group Practice", "Dr. McGlade & Partners"), with acronyms and
  initials kept ("Dr PS Bath's Practice", "Brace Street HC") and Welsh read as Welsh
  ("Ysgol y Garreg", "Cwrt Henri", "Pen-y-Bont Surgery"). About seventeen practices whose
  acronym has a vowel still read as a word ("Ea Hub"). `lix validate serve` refuses a
  pack where a source's names are mostly capitals, or more than one in twenty of its GP
  and school names (#258, #310).
- The stage that counts buses took the Tuesday two weeks into each timetable's calendar
  whatever that day held. It now passes over a Tuesday on which the feed runs under nine
  tenths of the trips of the Tuesdays around it. In the files of 12 November 2026 that
  day was 1 December, when England's feed runs 252,541 trips against 464,419 the week
  before: counted on it, Bristol read 0.3 buses an hour for 33. The release's data tester
  caught it before the pack was published.
- **Bus frequency counted the same bus more than once**, and falls where it did. A
  timetable feed holds overlapping copies of a timetable (an operator publishes the next
  version before the last one ends), and the stage counted rows: on 24 November 2026
  England's feed ran 464,419 trips that were 426,543 journeys, and First Bristol's 12,380
  trips were 6,967. A departure is now a line leaving a stop at a time, counted once: 8%
  fewer departures in all, and about half in some First Bus areas (Leeds 17 buses an hour
  → 7, Bristol 33 → 18, Portsmouth 31 → 13), where earlier packs read too high. The
  copies pile up on later dates, which is why Leeds read 12 from one October edition and
  17 from the next. `bus_frequency`, `bus_access` and `everyday_services` follow.
- "Within London" ranked the areas within ten kilometres of the centre (23 councils at
  council level), because the gazetteer has a city of that name and a place is ranked by
  radius. A region's own name is now the region: London's 33 boroughs. With a radius
  ("within 5 km of London") it is still a circle (#311).
- A census share was 0% where a nation's census does not publish the count at all; it
  now has no value there. No measure showed such a 0%, because each was limited to the
  nations that publish it, but the next one added would have.
- A census column kept no sign: an occupancy rating of "+1" and of "-1" were both
  `occupancy_rating_of_bedrooms_1`. Columns of the tables already in use are unchanged.
- Without a model key, recorded answers contradicted the cards above them: the first
  suggested question's reply named an area that its list no longer held, and Hebden
  Bridge's flood figure was an earlier pack's. All 23 are recorded again on
  data-2026-11.1. The recorder keeps a profile as the weights it came to, because a replay
  has no model to build it with, and `--only` records some prompts again (#478).
- `make up` with another program on the port ended with five lines from the API that said
  all was well. It now names the port and the way out (`LIX_PORT`). For a pack newer than
  the app, the advice is README's Upgrading: `git pull` does nothing on the clone of a
  release (#479).
- A refresh stopped at the flood postcodes stage with a bare `StopIteration`: the
  Environment Agency renamed the CSV inside its November download. The stage now takes
  the download's one CSV whatever it is called (#307).

### Changed

- **MCP:** `explain_score` without a theme returns a short explanation: the nine themes'
  shares and the scored measures, with `source_ids`, and without `sources` and `caveats`. A
  client that reads those keys should name a theme, which returns that theme in full as
  before (#336).
- **English flood figures changed with the Environment Agency's release of 3 November
  2026.** From rivers and the sea, risk fell around the Wash (South Holland's average
  share of addresses at high or medium risk from 39% to 15%, Spalding North's from 73%
  to 2%), in Hull (8.5% to 3.7%) and on the Humber's south bank. From surface water it
  fell in Basildon, Harlow, Rochford and Castle Point. In about a hundred other councils
  a few areas moved by ten points or more, a third of them up (parts of Doncaster). It is
  the publisher's change, not a reading fault. Spalding was the flood anchor of the
  face-validity review, which now uses Goole (92% in both editions) (#308). In 324
  English areas the figure for rivers and the sea alone is above the figure for any
  source, as it was before this release: the two files disagree (#316).
- An English or Welsh build from scratch needs four ONS boundary and centroid layers
  that ONS has put behind a login; a refresh builds from the copies already on disk
  (#306).
- **The data pack's schema is 6, and this release reads only that.** The files are laid
  out as before, but the pack carries two units that releases up to v0.7.2 do not know
  ("£ a month", "people per room"), and their indicator list fails on an unknown unit
  (`KeyError`, a 500 from `/api/v1/indicators`). With a new number they keep taking
  `data-2026-11` as the newest pack they can read. From this release a unit the code
  does not know is listed under a code made from its text, so a new unit alone will not
  need a new number again.
- `make data-release` refuses a pack that is not what the checked-out commit builds:
  code or configuration that is not committed, a commit to them made after the pack was
  built, or a step the planner would still rebuild. The planner now counts the code that
  writes the pack (a change to how names are written left it saying "nothing to
  rebuild").

### Added (tooling)

- `lix qa diff --old <pack> [--old-lock <lockfile>]`: what moved between two packs, per
  indicator and nation (areas before and after, how many moved and by how much, coverage
  gained and lost), and the two things a reviewer otherwise looks for by hand: an
  indicator that moved although none of its sources has a new file, and a new file that
  moved nothing that reads it; and a measure whose typical value in a nation shifted by
  more than a quarter, which a new file does not explain by itself.
- The evals workflow (`evals.yml`) takes a model on Anthropic's own API as well as one
  through OpenRouter: `-f model=anthropic:claude-haiku-5-5` reads the `evals`
  environment's `ANTHROPIC_API_KEY`, as `openrouter:…` reads `OPENROUTER_API_KEY`. It
  refused anything but OpenRouter before, so a maintainer with only an Anthropic key
  could not run it.

## [0.7.2] - 2026-11-11

Polish and reliability after the launch kit (#201, the review of 10 November 2026), and
what the release's five-tester pass found in it (#289). No new measures and no data
rebuild: it reads the November data release (`data-2026-11`). One thing changes for an
install that other machines reach: it must name the host names it answers to
(`LIX_HOSTS`, under Changed). And profiles built with a model key are the model's again
(under Fixed): since v0.6.3 on Opus, and on Haiku since a dependency update after
v0.7.1, they were the rules engine's under a name the model wrote.

### Fixed

- A shared link that names an area sometimes opened its profile and left the map on the
  whole-country view (about one load in seven on CI's runners, where it failed a required
  check four times). CopilotKit hands the page a placeholder agent until its runtime
  answers, then a different one; the lookup that finds the area's position wrote it to
  whichever agent it had started with, and the page then took the new agent's copy of the
  older state as news. Every change the page makes now goes to the agent of the moment,
  and the page no longer treats its own pushes coming back as snapshots from the
  assistant. A browser case forces that order (it failed five runs of five before the
  change); v0.7.1's fix for this (#248) was not one (#252).
- MCP: a client that was connected when the API restarted (an upgrade, or a crash under
  `restart: on-failure`) was answered 404 "Session not found" on its next call and had to
  be added again, because its session lived in the process that ended. The server at
  `/mcp/` keeps no sessions now (its seven tools are read-only and remember nothing
  between calls): the same client goes on calling them, whether it sends the session id an
  earlier version gave it or none. The URL, and the redirect from `/mcp`, are unchanged
  (#255).
- `POST /api/v1/profile` measured a description before stripping it: 497 characters and
  eight trailing spaces were refused as longer than 500, and a description of spaces alone
  got a profile ("Nothing in the description matched…") rather than a refusal. It is
  stripped first, and what is left must be 3 to 500 characters (#230).
- A 422 quoted the refused value whole: 300 characters of `q`, or the entire body when a
  field was missing. The body keeps its shape and quotes the first 80 characters of any
  text the caller sent, four levels of nesting and eight entries of a list or map; a body
  nested hundreds deep is refused like any other (#230).
- Search: a name decoded wrongly on its way in ("Ynys MÃ´n" for "Ynys Môn") found the
  village Ynys first, and nothing at all with a scope after it ("Ynys MÃ´n, Wales"). The
  query is repaired before it is matched, with the helper that repairs the names
  themselves, for every route and tool that takes a place (#230).
- MCP `list_indicators` returned untyped text. It publishes an output schema like the
  other six tools (structured content beside the text, whose fields are unchanged), and
  with `detail` a caveat longer than 300 characters is cut at a word and ends "…". The
  cut saves little (the whole catalogue with `detail` went from 70 KB to 68 KB), so
  `detail` now needs a `theme` (4 to 20 KB each) and says which to ask for; REST's
  `/indicators` still gives everything at once (#230).

- Profiles: a description that turned one theme up and another down ("pubs and gigs, not
  bothered about schools") got a rationale naming only what counts more; what counts less
  now follows as its own sentence, in the four languages (#229). Saying it showed two
  misreadings the silence had hidden, both fixed: a negated word that names one measure
  and its theme ("no need for broadband", "not bothered about pubs") turned the whole
  theme down, so buses and trains went to nothing with the broadband; and "no need for a
  GP" weighed the distance to one more, because lower is better for a distance as it is
  for noise.
- The daily budget: a paid model that neither the provider nor Pydantic AI could price
  never reached it (its tokens now count at a cautious price), and after a restart it
  counted eval and recording runs made on the same machine. A run that only the
  recordings or the scripted model answered counts nothing, whatever model is configured:
  the keyless demo cannot spend (#254).
- The fallback model's profiles: Qwen 3.8 does not keep to the low reasoning effort it is
  asked for and ran out of tokens before answering two profiles in seven, so the rules
  engine answered instead. The profile call has room for it now (none of 21 calls ran
  out), and each model in the chain keeps its own provider settings on that call (#234).
- Starting without a model key, the documented way to try the demo, no longer logs an
  error (#239).
- The demo dataset spoke for the UK and Ireland. A search for a place it lacks (the
  README's own Hebden Bridge) now says "Not in the demo: it covers Leeds, Brighton,
  Cardiff, Edinburgh, Belfast and Dublin", where it said "No matches in the UK and
  Ireland"; the legend reads "Against the demo's areas", which is what its percentiles are
  among; and the welcome card, which said to zoom in over two countries with six small
  patches of colour, lists the six cities as buttons that take the map to each and opens
  "A demo: 6 cities in the UK and Ireland". A profile and the map's tooltip say "better
  than 31% of the demo's areas" (or "of the demo's areas in Ireland"), where they said
  "of the UK and Ireland" of a percentile among six cities. The card also sits above the
  chat input on a phone, where the extra row would have put "Skip" under it (#239).
- One name, two scores. Asked about a town, a suburb, a neighbourhood's code or a
  council, the assistant's profile is of one small area, while a ranking and a comparison
  score a neighbourhood or a council whole: "Tell me about Headingley" showed 70 and
  "compare it with Chapel Allerton" showed 68 for the same name, with nothing to say why.
  A profile and an explanation now carry `resolved_from` when the reference led to
  something larger than the small area returned: the neighbourhood or council that small
  area belongs to (kind, code, its own name) and that area's overall score under the
  same weighting. The profile and explanation cards say "This is one small area of
  Headingley, which scores 68 as a whole" in four languages, and the REST and MCP
  profiles carry the field. A postcode or a small area's own code names itself, and
  nothing is added. Asked about a city by name, the area named is the one neighbourhood
  at its centre ("Old Town, Princes Street and Leith Street" for Edinburgh), by its own
  name: nothing claims a city's score. The Area tab is unchanged: the page looks its
  profile up by the small area selected, so the line appears on the assistant's cards. A
  profile of the whole neighbourhood is #256 (#228).
- That one score is now the same wherever it is printed. A ranking scored a neighbourhood
  from the small areas inside its scope only, so a circle that cut one ("near
  Headingley", "within 2 km of BN1 1AA") ranked it by the part inside: Goldsmid West 72 in
  the list, 68 on its own card. A row is now the neighbourhood's or the council's own
  score; the scope chooses which are listed (any small area inside), and "urban" or
  "rural" keeps one whole by where most of its people live. An average of small areas
  has two decimals in a ranking as in a comparison, and one small area has one decimal
  in a comparison as in its profile, so each card rounds the same figure once: on the
  full pack the whole numbers printed for 489 neighbourhoods and councils differed in 27
  cases and now differ in none (#228).
- A council was sometimes profiled by a village elsewhere that shares its name: "Croydon"
  opened a small area in South Cambridgeshire, "Islington" one in Leeds (24 of the 481
  council names). A namesake stands for a council or a neighbourhood only from inside it
  (#228).
- The assistant's reply put a small area's percentile on its neighbourhood's score. The
  card was right ("This is one small area of Headingley, which scores 68 as a whole"),
  and the prose under it read "Headingley scores 68.3 overall, better than 84% of the UK
  and Ireland" in 13 of the pass's 17 live replies: 84% belongs to the small area's 69.5.
  The result gave the larger area a score and no percentile, and nothing said whose the
  rest was. The instructions now say that everything else in a profile is the small
  area's and that the percentile goes with the small area's score. On Haiku the new eval
  case passed 8 runs of 12 without the sentence and 16 of 16 with it (#290).
- "Describe yourself" profiles built by a model were the rules engine's, under a name the
  model wrote. The draft's two weight maps take any id as a key, which strict structured
  output cannot express; asked for the draft that way, a model was sent maps with no
  properties and returned them empty, and the rules' reading of the description stood
  in, reported as the model's. Opus has been asked that way since v0.6.3 (its empty maps
  were put down to an "economical model"); Haiku since the Pydantic AI update that
  followed v0.7.1, where the pass's assistant tester saw it as 54 profiles in 54 whose
  weights matched the rules exactly. The draft is now asked for as a tool call, whose
  arguments may be free-form: Haiku, Opus and Qwen each fill the maps (Haiku 3 drafts of
  3 empty before, 0 of 19 after), and the tester's descriptions come back right in four
  languages ("no need for a station" turns rail down on the Welsh, Gaelic and Irish
  pages; "I don't care about the weather" no longer turns Climate up; Irish "gan
  páistí" is read). A profile whose weights are the rules' now says so (`engine:
  "rules"`, `engine_reason: "model_error"`, "by rules" on the page), so the evals fail
  on a paid model rather than pass on the rules' work, and the line that reports a
  stand-in reaches the server's log, which it never did (#292).
- The rules engine, which builds profiles without a key and stands in for a model:
  - An English sentence on the Welsh, Gaelic or Irish page lost its negation: "no need
    for a station" turned rail **up** there (Welsh "a", and, ended the negator's reach
    at the English article; "no" is Gaelic and Irish "or"). An English negator now stops
    at English conjunctions, and "no need" and "no interest" are read as phrases.
  - The note left out what counts less when room ran short, which in Welsh, Gaelic and
    Irish was always: "pubs and gigs, no kids" switched Schools & childcare off and said
    so in English alone. Names are now given room in the order of what changes a
    ranking most (a theme that counts more, a theme that counts less, the other themes,
    then single measures), each kept if the whole still fits the 200 characters, and
    one measure beside one theme reads in the singular in the three languages.
  - A model's draft that turns up what the description disowns outright ("no need for",
    "not bothered about", "no kids") takes the rules' value, and the note is rebuilt.
  Still wrong, and filed: "I don't care about the weather" is not read as a negation
  by the rules (the contraction uses up the negator's reach), and a theme at 0 is said
  to "count less" (#292, #300).
- The assistant rewrote what you said about yourself before building your profile. "I'm
  28, work in tech and love going out" reached the profile builder as "…nightlife, bars,
  restaurants and good transport for commuting", and the profile came out on the Commuter
  or the Balanced preset: on Claude Haiku 5.5 the Young professional preset was chosen 1
  time in 8 (2 in 8 on v0.7.1: the published single run of 4 November had happened to
  pass). `set_profile` is now told to pass your words as written and to add nothing, and
  the assistant to rank with the profile as it is: 16 runs of 16 on the right preset, one
  ranking each. The description the page keeps is yours again. Found by the release
  evals, the first with repeats (#282).
- A description of yourself with no place in it ("I'm retired, I have asthma and a dog,
  and I want somewhere quiet") was answered with a ranking of the whole of the UK and
  Ireland, Cork and Dublin first. The assistant now builds the profile and asks where you
  are looking. On Claude Haiku 5.5 the new eval case failed 3 runs of 3 without the
  instruction and passed 3 of 3 with it; cases that name a place still rank at once
  (#236).
- Two stale statements about the evals, found by the claims check and while writing it:
  the demo script gave Opus 5.5 an answer in about 7 seconds where its report of
  4 November has a median of 5.58 (the README's 6), and docs/development.md still said
  Opus and Qwen had passed the suite's October form, though all three models were rerun
  on the 58 cases on 4 November (#253).
- The chat panel, four things found by the v0.7.1 pass (#236, #231, #239):
  - **A second Enter cancelled the answer.** CopilotKit's input reads Enter on an empty
    box as "stop" while a reply is on its way: the question stayed, no answer came and
    nothing said why. Enter on an empty box now does nothing; the Stop button stops.
  - **The Stop button was called "Send"** to a screen reader, in all four languages: an
    `aria-label` on the button's slot overrode CopilotKit's own switch. The two names
    now go through its labels ("Stop", "Stopio", "Stad", "Stop").
  - **A reply opens at the question.** The view followed the bottom of the reply, so
    after a tall card only its last lines showed (`autoScroll="pin-to-send"`). On a
    390×844 phone the chat still has only about 110 px for messages, and a card's heading
    sits behind the input until scrolled: #278.
  - **Recorded answers are marked.** Started without a model key (or as the offline
    demo, `LIX_MODEL=replay`), the assistant replays recordings of the suggested
    questions; the panel now says so in a line above the chat, read from the API's
    `/health` (`assistant.recorded_only`).

### Added

- A soak run for the browser suite (`e2e-soak.yml`): nightly on master, five times over,
  and on demand for one case on any branch, which is how a fix for an intermittent failure
  is proven. Both web servers' output now reaches the test log, and a failure keeps its
  trace (#253).
- A production-image job (`.github/workflows/docker.yml`). CI's required browser tests run
  `next dev`, so until now nothing built an image or ran `next build` before a release tag:
  a base-image or lockfile update could be green on its pull request and still break the
  release (#240). On pull requests that touch a Dockerfile, the compose file, a lockfile,
  `web/package.json` or the Makefile, weekly and on demand, the job builds the api and web
  images from the checkout, starts the stack as a newcomer would (`make up-demo BUILD=1`:
  the demo dataset, no model key), runs the release smoke test and the security checks
  below against it, checks that the proxy is published on loopback only, and builds the
  pipeline image. It is not a required check: its path filter skips most pull requests.
  The smoke test now holds on the demo dataset as well as on the full pack (the demo's
  profile card leaves the percentile range out by design, which the test now expects
  rather than fails on) (#253).
- A security regression spec (`web/e2e/security.spec.ts`) for what the proxy gained in
  v0.7.1, run against a Docker stack by the new job and by `release-smoke.yml`: a POST
  from another site's `Origin` (a look-alike host name and `null` among them) gets the 403
  on the assistant's relay and on the SQL endpoint, while the stack's own origin and a
  client that sends none are let through; replies carry the content security policy
  (`default-src 'self'`, no wildcard source, images from the page's own origin only),
  `nosniff`, `X-Frame-Options` and `Referrer-Policy`; a 12 MB body gets 413; and the API's
  `/agent` cannot be reached through the proxy. Each check was seen to fail against a
  weakened Caddyfile (#253).
- Three eval checks and four cases (62 in all). `consistent`: every overall score a run's
  tools gave the same area agrees, and at least one area was scored twice (a profile of
  Headingley, then a comparison: #228 as a test). `cheapest_named`: asked which of the
  areas just listed is the most affordable, the reply names the row with the lowest
  typical price (#236's wrong comparative: Haiku passed it 3 runs of 3 before any change
  to the instructions, so none was made). `percentile_of_its_score`: in a reply about a
  place's profile, the score written last before the small area's percentile is not the
  larger area's (#290). And the no-place profile case above. The release's runs, on
  11 November: Opus 61 of the 62; Haiku 60, 60 and 61 over three runs, no case failing
  all three; Qwen 54 and 54 over two. `docs/evals.md` lists every miss, three kinds of
  which are the checks' own (#301), and says what the runs found and fixed.
- A claims check in `lix docs --check`, which CI already runs: the counts that README.md,
  the hand-written docs, `CITATION.cff` and `.env.example` state are compared with what
  the repository computes, and a stale one fails the pull request with its file, its line
  and the right number. It reads the neighbourhoods and each nation's areas, indicators by
  role, datasets registered and in use, themes, presets and languages (from `config/`),
  the eval cases and each category's count (`api/evals/cases.yaml`), every model's row of
  the results tables with its run date, answer time and cost (`docs/evals/*.json`), and
  the face-validity review's places, checks and anchors. An unhedged number must be exact
  and "about 224" passes within 2%; only phrases that name what they count are read, so
  other figures in the prose are left alone; this changelog is never read, because past
  releases state the numbers of their day. `lix docs` prints the same lines as warnings
  (#253).
- The assistant evals on demand (`evals.yml`): the suite against a real model on the full
  data pack, as many times as asked (three by default), with a summary of how often each
  case passed, its first failed check, the mean pass rate, the cost and the median turn
  time. A case that failed every run fails the job; one that passed some runs is listed as
  flaky and does not, which one run could never tell apart. It never runs on a pull
  request or a push: it is dispatched by hand, in an `evals` environment that holds the
  OpenRouter key and waits for a reviewer, and the reports go to an artifact rather than
  to `docs/evals/`. `api/evals/repeats.py` writes the same summary for any set of reports
  (#253).
- `qa/README.md`: how a release's test pass is run and where it lives. Each tester gets a
  brief from the template there; findings and evidence stay in the git-ignored
  `qa/<release>/`, and what was found goes to a "Test pass vX.Y.Z" issue (the 4 November
  pass's evidence sat in a temp folder that the system cleaned).

### Changed

- The app answers to `localhost` alone. A request under any other host name gets a 421
  that names the setting to change. An install opened to a network with
  `LIX_BIND=0.0.0.0`, or behind another proxy or a tunnel, must now say what it is
  reached by: `LIX_HOSTS="192.168.1.20 mybox.local"` (space-separated; in `.env` or on
  the command line). Nothing changes for `make up` on your own machine. Why: see Security
  below (#291).
- Release candidates: a `vX.Y.Z-rc.N` tag rehearses the release workflow, which until now
  could only run for real (the six action majors merged in #244 had never run). It
  publishes images tagged `X.Y.Z-rc.N` without moving `latest` (the workflow tagged
  `latest` on every tag; the rule is now written out for tags without a suffix), takes
  its notes from the changelog's `X.Y.Z` section, or from "Unreleased" while that heading
  is not written, and drafts a GitHub pre-release titled "vX.Y.Z release candidate N"
  (#253).
- The release workflow refuses a tag before it builds anything: a `notes` job checks that
  the tag is `vX.Y.Z` or `vX.Y.Z-suffix`, that the changelog has its section and that a
  data release of this code's schema exists. Those checks ran last, after the images and
  `latest` were public (#253).
- uv is a named build stage (`FROM ghcr.io/astral-sh/uv:0.9 AS uv`) in the api and
  pipeline Dockerfiles. Dependabot reads `FROM` lines only, so the image named in
  `COPY --from=` was never offered an update (#253).
- `SCARF_ANALYTICS=false` in the web image's build and in every workflow that runs
  `npm ci`: `@scarf/scarf`, a dependency of the CopilotKit packages, reported each install
  from a postinstall script (#238).
- Dependabot: npm and uv updates wait out a cooldown (a major is proposed 21 days after its
  release, a minor after 7, a patch after 3; security updates are not held back); the
  assistant's stack has a group of its own in each ecosystem (`@copilotkit/*` and
  `@ag-ui/*`; `pydantic-ai*`, `pydantic-evals`, `pydantic-graph`, `fastmcp*` and
  `ag-ui-protocol`), declared before the minor-and-patch group, because those updates need
  a live chat check that the scripted CI cannot give; and at most 3 pull requests are open
  per ecosystem, down from 5 (#253).
- duckdb is capped below 2 in the api and pipeline packages, as polars already was: 2.0
  drops the result methods six stager calls use, and only Dependabot's ignore rule stood
  between a re-lock and that (#240). pydantic-ai's deprecations now fail a test: they are
  `UserWarning`s, so one (`usage` called as a method) printed in the API's log on the
  first chat turn of the release candidate.
- The eval tooling, from the pass: a check that raised was left out of the report and its
  case counted as passed (it now fails the case); `consistent` wants an area scored by
  two kinds of tool result, to the same decimals, and `cheapest_named` wants the
  cheapest area named first.

### Security

- DNS rebinding passed the proxy's cross-site rule, which v0.7.1's notes said stopped it.
  The rule compares a request's `Origin` with its `Host`; after a rebind the attacker's
  page and its requests carry one name, so the two agree. The pass's API tester showed it
  with a raw request and with a real browser page under a foreign name: 200 from the SQL
  endpoint, from `/mcp` and from the assistant's run route, which runs on the owner's
  key up to the day's budget. The proxy now refuses a `Host` that is not `localhost`,
  `127.0.0.1`, `::1` or named in `LIX_HOSTS`, before anything else is looked at, and the
  security spec has the case (a foreign `Host` with a matching `Origin`), which fails on
  v0.7.1's configuration. Not measured: a real rebind, and what current browsers do
  about a public page reaching a loopback address (#291).
- Four ways one request, or one line in a file, could stop the API, found by the pass's
  API tester on the release candidate and fixed before the tag. None needs a key; each
  needs a caller on the machine, or a page that reaches it (above) (#293):
  - **An MCP tool call could be 8 MiB.** The 16 KB cap on REST bodies did not cover
    `/mcp`: one 4 MB `tools/call` with 420,000 theme weights stopped `/health` for 8 to
    14 s, and twelve in parallel got the container OOM-killed. `/mcp` now has the REST
    cap, and a weights map takes at most 32 themes or 512 indicators.
  - **A SELECT could switch on DuckDB's logging.** `select * from enable_logging()` is
    one SELECT, and the locked configuration did not stop it: every caller's queries were
    then kept where any caller could read them, and pointed at a file it broke every
    later query (a 500) and aborted the process a few queries on. Analyst SQL now reads
    the function names from the engine's own parse of the statement as well as from its
    text, so a quoted name or a comment before the bracket hides nothing (`"repeat"(…)`,
    `repeat/**/(…)` and `"range"(100000000)` all ran before). The functions that change
    the engine or read its log are refused, and the table functions are three:
    `generate_series`, `range` and `unnest`. `duckdb_settings()`, `duckdb_tables()`,
    `pragma_table_info()`, `json_each()` and the like are no longer callable; `describe`,
    `show`, `summarize` and `information_schema` still read the catalogue. An engine that
    fails while a query is set up answers 400, not 500, and so does a query holding half
    of a surrogate pair. Plain concatenation can still build a value of any size: that
    is #235's worker process.
  - **`/health` waited behind busy workers**: 10 s behind sixty slow queries, 39 s
    behind 120. It now answers from the event loop.
  - **One odd line in `data/logs/agent.jsonl` kept the API from starting**, in a restart
    loop: a line reading `null`, a cost that is text, a byte that is not UTF-8. A
    negative or NaN cost loaded and switched the day's budget off. The app never writes
    such a line; a hand or another tool can. Nothing in the log raises now: a line that
    is not a run record is left out, a cost that is not a plain amount is counted by its
    tokens at the cautious price, and one warning gives the number of such lines.
- The repository's scanners are on: secret scanning with push protection, Dependabot alerts
  and security updates, CodeQL, private vulnerability reporting (#224). Their first run saw
  what `npm audit` cannot: 19 advisories in six transitive Python packages. Three are not on
  a path the app runs (authlib comes with FastMCP's OAuth support, which is not enabled;
  pyasn1 with the Google client; dnspython with email validation); urllib3 is what the
  pipeline downloads with, where its advisories mean a hostile or broken publisher could
  stall a fetch. The lockfile takes authlib 1.9.5, urllib3 2.8.0, pyasn1 0.6.5, dnspython
  2.9.2, joserfc 1.8.0 and Pygments 2.21.0.
- CodeQL's first three findings, none reachable in the app, fixed rather than dismissed: the
  clip-recording page (`web/scripts/tiktok.html`, a local tool) loads frames only from a
  `file:` URL, and the SQL guard's statement check no longer begins with an unbounded `\s*`
  (bodies were already capped at 16 KB).
- CodeQL's last open finding: the video script's page (`web/scripts/tiktok.html`, a local
  tool that composes the vertical clip) took its frames folder from its own address, and
  the `file:` prefix check added in #265 was not something the scanner accepts as
  validation. The folder now arrives as an argument to `setup()` from
  `scripts/tiktok.mjs`; the page reads nothing from its URL.

## [0.7.1] - 2026-11-04

The launch kit (#201, decided 2026-11-01): what a visitor sees first, the assistant's
dependency chain, and the checks that run without anyone remembering to, before the
project is promoted. No new measures; the housing, economy and census batch moves to
v0.7.2. Ships with the November data release (`data-2026-11`).

### Added

- A Dependabot configuration: npm and uv weekly, with minors and patches grouped into
  one pull request each; GitHub Actions monthly in two groups (the CI actions, and the
  release-only ones a pull request never runs); the images monthly. CI runs on pull
  requests with the scripted model and no secrets, so a code update gets the full check.
  A rehearsal of the first run (the hardening pass) found what would have been red and
  the config leaves it to a deliberate change: `@ag-ui/client` (CopilotKit pins its own
  copy; a second one fails typecheck), the TypeScript 7 and vitest 5 majors (lint and
  tests break), the duckdb 2 and polars 2 majors, and the Python and Node base images
  (they follow `.python-version` and `.nvmrc`; python 3.15-slim cannot build the API).
  The scripted model also reads pydantic-ai 2.60's retried tool returns, so the grouped
  Python update passes. Code scanning (CodeQL), secret scanning with push protection and
  private vulnerability reporting are repository settings, free for a public repo,
  turned on at release (#224).
- Issue forms (a bug, a number that looks wrong, a data source proposal, a translation
  review), a pull request template with the CONTRIBUTING checks, a code of conduct (the
  Contributor Covenant 2.1 by reference) and a `CITATION.cff` (#225).
- README: a badge row, a "Built with" line, `make up-demo` as the two-minute path before
  the full quickstart, and an MCP section with Claude Code, Cursor and Claude Desktop
  configuration (#226).
- Profiles: a description that names a measure the cards show but the score cannot
  weigh (hills, cycle lanes, a beach, a river, dark skies, a library…) gets one more
  sentence in its rationale, in the four languages: "Hilliness around homes is shown on
  the cards, not scored". Both engines add it; the context words are matched on a copy
  of the text, so the weighting's own reading of a word ("nature" → environment) is
  unchanged, and the model is told not to invent an id for such a wish (#223).
- The MCP tools are bounded like the REST API, a little tighter (at most 25 results; a
  limit of 0 or a negative radius gave a traceback, a weight of −5 was accepted), are
  annotated read-only so clients need not
  confirm each call, and the server reports the app's version (release pass).
- `lix validate serve` runs the name check that `lix validate geo` gained in v0.6.3 over
  `areas`, `places` and `pois` as well, and both now refuse mojibake pairs (#222).

### Changed

- CopilotKit 1.77.1 → 1.83.0 (`@copilotkit/react-core`, `@copilotkit/runtime`; the
  unused `@copilotkit/react-ui` dropped); `@ag-ui/client` stays at 1.0.2, the version
  the runtime pins. CopilotKit 1.81+ declares an optional peer on maplibre-gl 5 for a
  map widget this app never renders, so `web/.npmrc` sets `legacy-peer-deps` and the
  web image copies it before `npm ci` (#206, #224).
- Routine version bumps (react, maplibre, hyparquet, playwright, ruff, pytest and the
  rest: minors and patches, CopilotKit 1.84 among them) are left to Dependabot's first
  grouped pull requests rather than bumped by hand here; eslint 10 comes as its own pull
  request (it passes), typescript 7 and vitest 5 wait (#224).
- Profiles: a description that mentions kids or children starts from the family preset
  (it took "family" or "families" before); "no kids" is still read first and clears
  education (release pass).
- The November refresh: fifteen sources carry a new edition (the four OpenStreetMap
  extracts of 31 October, GIAS, the FSA ratings, ODS GPs and dentists, BSO dental,
  NaPTAN, the NTA timetable, Natural Resources Wales's river and sea flood maps, Open
  Charge Map for Great Britain and Ireland); 168/168 face-validity checks still pass,
  and the demo fixture is re-cut from the new pack. The pack was rebuilt on 4 November
  with the release pass's and the hardening pass's fixes (no source changed).
- The pitch line says the UK and Ireland; the package descriptions, the demo dataset
  comments, the walkthrough sentence ("with each feature release") and Haiku's speed
  and cost (the evals' 4 s and $0.001) read the same everywhere; the TikTok end card
  carries 62,833 neighbourhoods and 224 datasets and its first caption says the UK or
  Ireland; the build's download size reads about 35 GB (it said 20) (#226, #227).
- The evals rerun on the v0.7.1 build, all 58 cases on each model: Haiku 5.5 56/58 (its
  two misses passed three reruns each), Opus 5.5 56/58, Qwen 3.8 52/58; the README and
  docs/evals.md list every miss, and the claims about the assistant's numbers say what is
  checked (31 cases) rather than promise (hardening pass, #233, #234).

### Fixed

- Points of interest: 14 Open Charge Map and OpenStreetMap names arrived double-encoded
  ("NestlÃ© UK", "St LeonardÃ¢Â€Â™s Court"), 318 carried leading or trailing spaces, 106
  doubled spaces and 14 control or zero-width characters. A shared `lix_core.text`
  helper repairs mojibake where the bytes round-trip, drops the stray characters and
  collapses whitespace; the POI builder applies it to every source and trims the detail
  strings (#222).

- Profiles in Welsh: "llai o drosedd" (less crime) set Safety to 0, because a problem
  word was not recognised in its mutated form after "o"; the problem and asset words
  now carry each language's mutations (release pass).
- The manifest and `docs/data-sources.md` labelled the British bus timetables with
  Ireland's reference day ("timetable for 17 November 2026" for feeds counted on the
  10th): the period read the merged staged table's latest day. Each GTFS feed, Ireland's
  too, now names the reference Tuesday of its own calendar (release pass).
- Points of interest: a lone "Â" before a space (a no-break space mangled upstream and
  then normalised), "N/A", and names without a letter or digit ("≈", "#") are no name;
  the validator refuses them too (release pass).
- The assistant's chat after the CopilotKit upgrade: the "+" button that only ever
  rendered disabled is gone (the app offers no attachments); the input keeps the focus
  after the first message, when the welcome layout gives way to the chat (keyboard users
  had to tab back; touch screens are left alone so the keyboard does not cover the
  reply); printing hides the chat input and the suggestion chips again (the print rule
  named class names CopilotKit 1.83 no longer has); the client asks for the route's REST
  transport instead of retrying with a single-route envelope the route cannot serve. The
  runtime's "listing and clearing threads need a caller identity" notice stays: opening
  thread listing to anonymous callers would let anyone read other people's chats on a
  shared server (#231, the rest of it in v0.7.2).
- Profiles: "retiring", "about to retire" and "pensioners" start from the retiree preset,
  as "retired" and "retirement" did (the hardening pass's eval rerun).
- Well-run pubs: 331 Food Standards Agency records were matched by two or more pubs (a pub
  mapped as a point and as its building, or Overture's entry under a shorter name, such as
  "The Skyrack" and "Skyrack" 40 m apart), so the pub counted twice in the measure and
  listed twice on the cards. A record now counts one pub: a second entry within 150 m is
  dropped, one further away keeps its place but not the borrowed rating (hardening pass).
- The suggested questions without a model key: two of the four English chips and every
  Welsh, Gaelic and Irish chip answered "can only answer the suggested questions", because
  their wording matched no recording, and the "explain" chip named Manchester, which the
  six-city demo lacks. Every chip in every language now names a demo city and has a
  recording, and a test keeps the chips and the recordings in step; a question with no
  recording says so and how to add a key (hardening pass).
- The demo printed "better than 34%" (among its six cities) beside the full build's
  "60–81%"; the demo leaves the range out (hardening pass).
- The assistant said cycle lanes, hills and beaches are not in the index (they are context
  measures since v0.7.0) and named a context measure as the reason a score was low; the
  instructions now say what context measures are (hardening pass).
- With the API stopped, a message brought up CopilotKit's developer toast ("fetch
  failed", a stack trace, in English), which is on by default on localhost; the side panel
  now says the assistant can't be reached, in the page's language, until the next message
  (hardening pass).
- `make up` without a data pack started an API that could never become healthy; it now
  says to run `make quickstart` or `make up-demo` (hardening pass).

### Security

- `npm audit` on v0.7.0: 47 vulnerable packages (8 advisories), 22 high, no critical; 20
  of the highs chain to zod < 4.6.6 pinned inside the CopilotKit and ag-ui packages (no
  advisory names a CopilotKit or ag-ui package itself), the other two are
  follow-redirects and graphql-scalars. With the bump, `npm audit fix` and
  `"overrides": {"zod": "$zod"}` in `web/package.json` (every copy resolves to the app's
  zod 4.6.6; `@hono/node-server` 1.19.17): 22 vulnerable packages (3 advisories), none
  high or critical, all transitive; verified with the unit checks and the browser suite
  against the production image (#206).
- The hardening pass (4 November 2026: a live-model assistant tester, a newcomer
  following the README, a security review, a dependency-automation check and a claims
  audit) found and this release fixes:
  - **The app listened on every network interface**, so anyone on the same Wi-Fi could
    use the assistant on the owner's key. The proxy now binds 127.0.0.1 unless `LIX_BIND`
    says otherwise (Ollama's port too).
  - **A page on another site could run the assistant** (a cross-site POST to the
    CopilotKit route got a 200) and DNS rebinding reached `/mcp`: the proxy refuses a
    browser request whose Origin is another site. It also caps request bodies at 9 MB (a
    24 MB post took the web app to about 300 MiB), and the web app and the proxy restart
    on failure under a memory cap.
  - **An image in a reply was fetched from any site**, a channel a prompt injection
    planted in a place or pub name could use to send the conversation out: a content
    security policy keeps images, scripts and requests to the app's own origin and the
    basemap's tiles, with `nosniff`, a referrer policy and frame options.
  - **The analyst SQL guard** let `printf('%400000000s', …)`, `format`, `bitstring` and
    `query()` (SQL held in a string) build values of any size, the #208 crash by other
    means; they are refused, and #235 moves guarded queries into a memory-capped worker.
  - CI's token is read-only (Dependabot's pull requests included), the smoke test's
    checkout keeps no credentials, `.env*` files other than the template are ignored by
    git and Docker, and `make quickstart` creates `.env` readable by its owner only.
  - A full-history secret scan (gitleaks, every ref and unreachable object, and the
    images) found nothing, so GitHub's secret scanning can be turned on.

## [0.7.0] - 2026-10-30

Active travel, water, nature and terrain: ten new context measures across the five territories
on three shared helpers (an OpenStreetMap highway pass ready for the walking network of
v0.8.x, a 50 m British National Grid raster grid, nearest-value and sum-within access
measures), the release pass's remaining fixes, and a full refresh of every source in the
data release `make data-release` cuts with it (serve schema 5, 112 indicators, about 224
sources in use). Every new source is an anonymous download.

### Added

- Shared helpers for the v0.7.0 measures: `nearest_attr` (the nearest point's value
  within reach, per home) and `sum_within` (an undecayed sum or density within a radius,
  counted without a pair matrix, so dense points such as junctions scale to five million
  homes), and `geo/focal.py`, a 50 m British National Grid raster helper (rasterise,
  reproject, a NaN-aware window mean, Horn slope, sampling at homes block by block)
  (#199).

- Ten context measures (#80 #81 #84 #128 #129 #83 #79 #82): cycle tracks and lanes per
  km² within 1 km and street connectivity (junctions per km²) from a new OpenStreetMap
  highway pass (`osm_ways`, graph-ready for the walking network of v0.8.x, and
  `osm_network_points`); protected nature within about 2 km (SSSI/ASSI, nature reserves,
  SAC and SPA; in Ireland SAC, SPA and NHA), merged and clipped to land; built-up land
  within 500 m from the WorldCover pass tree cover already reads; hilliness and height
  from OS Terrain 50, OSNI's 50 m terrain model and Copernicus GLO-30; sewage overflow
  spill hours within 2 km from the Environment Agency's Event Duration Monitoring
  (England); the distance to, and the class of, the nearest designated bathing water; and
  the Water Framework Directive status of the nearest river or lake. 39 new sources, all
  anonymous downloads; Northern Ireland's bathing water classes are a curated table from
  DAERA's announcement. A National Grid reference parser, a page size for ArcGIS layers
  whose full pages fail, and the Copernicus DEM licence in DATA-LICENCE.md.

- The profile card's key facts add hilliness, protected nature nearby, bathing water quality
  and river and lake health.
- Classes read as words: a bathing water's class shows "Excellent (3.8)" and a river's
  status "Moderate (3.1)", in the interface language.
- The indicators' caveats in Welsh, Gaelic and Irish: the catalogues carry a `caveats`
  draft for every indicator that has one, the manifest takes them along, and the
  explainer shows the one in the interface language (#209).

### Fixed

- One search-cap rule for every distance indicator: the search stops at the indicator's
  `beyond_cap` (else 50 km), a home with nothing that close counts as that distance, and
  an area whose homes mostly have nothing in reach carries the new quality level
  `capped` ("at least this far"). Libraries and post offices said 20 km in the
  configuration and 50 km in practice (#213).
- Search: "SW1", "EC1", "W1" and the other central London prefixes find the lettered
  districts they stand for; a division or small-area name its council repeats carries
  its code in profiles, comparisons and rankings, not only in search results (#210).
- Northern Irish places had no postcode district; they take the district of the nearest
  live postcode within 3 km (#211).
- A Scottish Data Zone was "Whitburn Glenisla Court�" and 31 names carried stray
  spaces: the Scottish Government's lookup is read as Windows-1252 where it is not
  UTF-8, names are trimmed, and `lix validate geo` checks every name column (#212).
- One message to the assistant could be longer than any conversation should cost: the
  newest message stops at 4,000 characters (the chat box too) with a worded refusal,
  and a run whose estimated cost would overshoot what is left of the day's budget is
  refused before it starts (#214).
- Printing leaves out the language and theme selects and the tab strip, keeps the colour
  of the theme bars and dots, and sets the cards close; the welcome dialog keeps the
  focus while open and gives it back when closed; the search box points
  `aria-controls` at its list only while the list exists (#216).
- Found by the release pass, data: a storm overflow's spill hours read a day too many
  when the return wrote its duration as a date (Excel's 1900 date system counts from
  1899-12-31 before 1 March 1900, from 1899-12-30 after), 301,800 hours in all; company
  totals now match the Environment Agency's 2025 return. Protected land carried filter
  residue around zero, so a quarter of areas ranked by noise; mapped pavements and
  crossings made central London's junction density four times a street grid's; a
  bathing water not yet classified passed its class to a farther one; the card shows the
  distance where no bathing water is within 10 km. An analyst query unrolling a hundred
  million values took the API down: generated sequences take literal bounds up to a
  million, and list builders are refused like string ones. Repeated small-area names
  carry their code in one bracket everywhere, the explainer too; a GET's `locale` is
  capped at ten characters. Caveats on Irish heights, Ireland's missing bathing waters
  and mapped pavements; a dead DAERA link; stale counts in the development guide.
- Found by the release pass, code and interface: a publisher answering 503 again and
  again reached the check as a retry error, not as an outage; ranked rows of repeated
  Irish names lost their code under Welsh, Gaelic and Irish; the serve fingerprint now
  follows the staged tables the pack copies from (geography, places, postcodes, points
  of interest); a road whose cycle track is mapped separately no longer counts twice;
  the assistant's cost estimate prices a run at three requests and says so in its own
  words; printing runs to every page, on white paper whatever the theme, without the
  map column or the analyst label; the legend no longer names Ireland on an England-only
  layer; no value prints as "-0.0".
- Found by the release pass: a neighbourhood list ranked by one measure was ordered by
  the averaged score but showed the averaged value, so "the most protected land" put
  148 ha fourth; it is ordered by the value shown now (a within-nation measure keeps the
  score). An England-only context measure ranked elsewhere said "it has no values"; it
  says where it is built. The assistant's indicator catalogue answers in the interface
  language, so its caveats are the drafted ones rather than its own translations.
- The nightly source check rewrote the newest open issue labelled `data-refresh`, which on
  27 and 28 October was a planner bug report (#205), not the "Data refresh due" report.
  It now matches the report by its title as well (#218).
- A publisher's maintenance page read as a reshaped file: uk-air.defra.gov.uk redirected
  every URL to a 200 maintenance page, so the three PCM sources "failed to resolve". A
  redirect to a maintenance path, or a 503, is an outage now: the nightly check reports
  it as not verified, and a refresh keeps the locked edition without `--keep-going`
  (#219).
- Re-staging one table rebuilt almost every indicator: the planner matched indicators on
  the closure of the table's inputs, and every home-based table reads NSPL through
  `homes`. It matches on the table's own inputs now; a re-staged flood table rebuilds the
  two flood indicators, not 50 (#205).
- Refresh planner polish (#215): the registry and every catalogue under `config/i18n/`
  are part of the serve fingerprint; `lix stage --rehash` leaves a stale sidecar alone
  rather than hiding its cascade; a source kept by `--keep-going` keeps the edition its
  raw file is in the lock; and the indicator sidecar records the fingerprints of the
  staged tables each indicator reads, so a table re-staged by hand makes its indicators
  stale. The first plan after the upgrade rebuilds every indicator once.

## [0.6.3] - 2026-10-27

The QA minors that did not fit 0.6.1, three measures that fell out of inputs the build
already had, and a full refresh of every source: the data pack is rebuilt as
**data-2026-10.7** (serve schema 5) with five new context indicators.

### Added

- **Night-time noise** (`night_noise`, context): the Lnight metric of every nation's
  strategic noise maps, read at each home like the daytime ones, as the share of homes at
  50 dB or more, the Directive's night reporting threshold. Wales's industrial Lden raster
  joins `industrial_noise` and the noise exposure on the way (#86).
- **Everyday services within 15 minutes** (`everyday_services`, context): the share of
  seven service types (a GP practice, a pharmacy, a supermarket, a primary school, a post
  office, a park or playground, frequent public transport) the typical home has within
  1.2 km in a straight line, over the types the nation stages; with the distances to the
  nearest library and post office, and a place on the card's key facts (#75).
- **Distance to the coast** (`coast_distance`, context, km): OS Boundary-Line's high
  water mark, Tailte Éireann's high water mark and the OSNI outline, densified to a vertex
  every 100 m (#130).
- Postcode districts and sectors ("LS6", "LS6 3") resolve in search to the
  neighbourhood their mean point stands in, with the group's extent on the map (#193).
- `lix stage --slug X --with-dependents` re-stages a table and every table that reads
  it, in run order; `lix stage --rehash` brings existing sidecars under a new fingerprint
  scheme without re-staging (#190).
- `lix refresh --keep-going` builds around a publisher's maintenance window: a source
  that cannot be resolved or fetched keeps the edition the lock names and the run lists
  it at the end; a source whose resolve failed is no longer fetched from its old entry
  (#204, UK-AIR on the night of the November refresh).

### Changed

- **The refresh planner follows the read graph.** A staged table's fingerprint chains
  its raw inputs' checksums, the fingerprints of the staged tables it reads and a hash of
  its stager's source, so a table rebuilt for its code or its boundaries re-stages its
  readers (the 0.6.1 build re-ran nspl's 31 readers by hand), while a hand re-stage from
  the same inputs and code cascades nowhere; a corrected translation re-scores (#190,
  #197).
- **Welsh income and employment deprivation are rates again**, from StatsWales's
  indicator table behind WIMD 2025's domains, in place of the within-Wales percentile
  stopgap (#104).
- **Irish areas that share a name are told apart.** Two Small Areas of a merged division
  shared a tail ("Cong/Ross 001" twice): they carry the old division's digits ("069-001");
  39 division names repeated within one council carry their code in search results. The
  division codes stay as they were: every one of the 3,417 divisions sits in one county,
  so the re-minting the issue proposed was not needed (#194).
- **The Welsh, Gaelic and Irish interfaces stop leaking English**: the urban/rural class
  comes through the catalogue by code (`urban_rural_label`), search takes a `locale` and
  answers with localised councils and a worded settlement type (`place_type`), every POI
  category has a title, the basemap's country, sea and street labels follow the
  language where the tiles have it, dates print from the catalogue's month names, and the
  "(SIMD)" labels read "(SIMD, NIMDM)" like the English (#187).
- **The rules-based profile engine speaks each language on its own terms**: phrase lists
  per language, the mutated forms of a phrase's first word, a negator that turns a plain
  word around within its clause ("not bothered about schools"), singular templates, and
  rationales that name fewer measures rather than being cut mid-phrase (#161).
- The nightly source check reports a connection failure from the runner as "not
  verified" after one retry (Pobal), compares the validator a server answers with (NISRA,
  NRS and PHS answer 206 to a conditional range request), takes a null version for no
  new edition, and reads the edition from the file name a server states where it gives
  no validator: the DfE statistics API gzips every CSV, so its size told nothing and the
  check flagged the key stage files every night (#192, #196, #203).
- A name under six letters no longer matches inside a long query; `/pois?near=England`
  is refused like `/areas/England`; a comparison dedupes its areas by text and by
  resolved code (#193).
- Next.js 16.4.3: 16.4.0 carried two critical advisories (remote code execution through the
  image optimiser with SVG files and through `use cache` functions returning typed arrays)
  and a Server Actions denial of service. DOMPurify and zod patched with it; the
  assistant UI's CopilotKit chain keeps 20 high advisories until its upgrade (#206).

### Fixed

- Escape closes the welcome dialog; the About and methodology pages no longer download
  the scores file; on a phone the legend starts folded; a print stylesheet; the Irish
  chat placeholder fits its box; hyparquet reads the scores file's size from the
  manifest (#188).
- **Found by the release pass** (six testers over the candidate, 27 October): Northern
  Ireland's coastline counted the shores of Lough Neagh and the Fermanagh loughs as coast
  (the OSNI outline holds the one as a hole and the others on its outer ring), so Lurgan
  read 2 km from the sea and Cavan town 15; the stager keeps outer rings only, drops the
  lake basin and a kilometre of the border, and four anchors watch it (Lurgan, Antrim,
  Enniskillen, Cavan). Irish everyday-services values were capped at six of seven: homes
  near the border reach Northern Irish schools, which made a school list for Ireland; a
  type now counts for a nation when more than half of its areas have one within 50 km.
  The map tiles still carried the Irish area names from before #194 (the tiles'
  fingerprint now follows the names). Belfast International's Lden contours were never
  read (the file pattern lacked its suffix). The six EPA Lden sources were not planner
  inputs of the noise table. A host name that no longer resolves or a certificate that
  fails is a failure in the nightly check, not a warning.
- One- and two-letter references resolved to an arbitrary area ("UK" was a neighbourhood
  in Carluke): a query under four letters matches only the name that is it. "Y Rhyl" and
  "Y Barri" find their towns (a leading article is no part of a short name); "LS6, Leeds"
  and "E01011440, Leeds" keep the exact reference when the scope agrees; "Rye East Sussex"
  without the comma is tried as "Rye, East Sussex". The postcode count on a district or
  sector result is worded in the interface language; a locale in capitals is one locale.
- The 16 KB body cap on the REST API applied to the declared length only, so a chunked
  request carried 4 MB past it: the bytes are counted as they arrive. A thousand brackets
  in a weights query string ended in a 500 (RecursionError), now a 400. An indicator
  multiplier under an unknown id or a context measure was silently ignored while the
  answer said "(adjusted)": now a 400 naming the problem, with ids, labels and everyday
  words matched as the assistant's path already did.
- A shortlist saved in the browser never showed after a load of the production build (the
  tab had no count, the panel said "No saved areas yet", the stored list was intact): the
  mount effect that merges it ran before the effects that record the first frame and hand it
  to the assistant, whose snapshot then replaced the page state; development hid it because
  StrictMode runs mount effects twice. The merge now runs last, and the browser suite is run
  against the production image as well (#217).
- The rules-based profile engine turned "I hate noise", "no crime" and "no flooding" the
  wrong way (the weight went down): a negator now reads by what it touches, so aversion
  to a problem raises its weight and aversion to an asset ("no pubs") or indifference
  ("schools don't matter", which is read after the word too) lowers it; a conjunction
  ends a negator's reach ("no pubs but good schools"); Gaelic and Irish "no" (or) is not
  the English "no"; Gaelic and Irish "air" (on) is not the English air; Welsh "chi" and
  "gwn" are not a dog; a profile name never cuts a label mid-word; the rationale no longer
  says a lowered measure "weighs more" and ends on a full sentence in Gaelic; one measure
  reads singular in Welsh, Gaelic and Irish too; "tawelwch", "ysgol", "ciúnas", "scoil",
  "sgoil", "sàmhchair", "gan carr", "remote" and "hybrid" are known; a zero-width mark
  inside a word no longer splits it; the phrase table is built once per language. The
  model engine (Opus 5.5) answered with a rationale and empty weight maps three times in
  three: both maps are required of the model, and an empty draft takes the rules
  engine's reading of the same description.
- The interface could not be switched to a second language once a link's language or a
  first choice had been applied (the hash kept the first). On a phone the first map view
  was a blank basemap: the fit landed below the council tiles' lowest zoom, now the map's
  floor. A link pasted into an open tab opens the area's profile and moves the map, as a
  fresh load does. The not-found page no longer downloads the scores file; the printed
  page leaves the blank map and its legend out; the welcome dialog takes the focus and
  says it is modal; the legend's fold is a button on phones only; a place card no longer
  repeats a brand that is the name, and a school's phase is worded in the interface
  language; the About page no longer shows the generated files' HTML comment.
- Catalogue and docs: the Welsh, Gaelic and Irish descriptions of the coast measure named
  the 1:1m map's line, the noise descriptions lacked Wales's industry and the other
  nations; the coast caveat says the line follows tidal rivers (Norwich, Gloucester and
  Wisbech read under 2 km) and that loughs are not coast; the library and post office
  caveats name the 50 km search cap; the everyday-services caveat says Irish homes are
  every building; six data.gov.ie landing pages had a plural slug; the everyday-services
  and night-noise source lists were incomplete; Logainm is in the manifest's sources;
  the Ireland observation is back on the validation page; stale counts in the README and
  the demo script.
- An analyst query whose result was a gigabyte-long string (`repeat('x', 1e9)`) took the
  API down: DuckDB's memory limit does not count a scalar, and the copies on the way to
  JSON pushed the container past its cap, with no restart policy to bring it back. The
  functions that build a value of any size are refused, text cells are cut at 1,000
  characters in SQL before a value reaches Python, a reply carries at most 4 M characters,
  the engine runs on two threads, and the api container restarts after a crash (#208).
- The OpenStreetMap POI table is staged before the tables that read it: Irish GP
  surgeries and the charger table were built from the previous run's POIs, and the
  planner's cascade and rehash walked the same order (#202).
- The profile card's subtitle takes the urban/rural class from the catalogue in the
  interface language; it still read the English field after #187.

## [0.6.2] - 2026-10-22

### Fixed

- The assistant refused a conversation after about four questions, with "Request body
  over 16,384 bytes" where its answer should have been: the request-size cap that 0.6.1
  put on the REST routes (#171) also covered the assistant's own endpoint, whose body
  carries every message and tool result of the conversation so far. The cap now applies
  to `/api/v1/*` alone, and `/agent` and `/mcp` take 8 MB (#195). Found while recording
  the 0.6.1 walkthrough; the demo clips are recorded on this build. Reads the same data
  release as 0.6.1.

## [0.6.1] - 2026-10-21

The close-out of the v0.6.0 release's QA pass (47 findings, #142–#188): the data pack is
rebuilt on refreshed inputs as **data-2026-10.6** (serve schema 5), and the fixes below
ship with it.

### Changed

- **Irish areas compare within Ireland by default.** The headline percentile and band of
  an Irish area are taken within Ireland (`headline_within: nation` in
  config/nations.yaml, carried by the manifest, so a nation opts in by data): Ireland
  scores on seven themes, two of them through stand-ins, and its small areas crowded both
  ends of the build-wide ranking (622 of the top 628). UK areas keep the build-wide
  headline, `overall_pct_all` and `overall_percentile_all` keep it for every area, the
  card, hover and legend say "of Ireland", and the QA report warns when a nation that has
  not opted in holds more than 60% of a tail (#147).
- **An empty theme counts against coverage.** A theme the nation can have but an area
  has no data for stays in the area's denominator, so an area missing most of its themes
  fails the coverage gate rather than taking a band from the one or two it has; the
  browser scorer and the Python one now agree on it (#142).
- **Bands follow the percentile as shown.** The band is derived from the whole-number
  percentile (halves up, 99 at most) in the pipeline, the API and the browser, so "better
  than 80%" never sits beside "fourth fifth" (#177).
- **Distances beyond the search cap read the cap.** A home with nothing within 50 km
  counts as 50 km in its area's mean rather than being left out, and every nearest
  indicator caps at the search distance (allotments no longer at 20 km) (#148).
- **Prompt caching through OpenRouter.** Anthropic models behind OpenRouter carry cache
  breakpoints on the tool definitions, instructions and last message, and each model
  (fallbacks included) carries its own provider's settings; an Opus question costs a few
  cents instead of about $0.12 (#155).
- **Bad input is a 400.** Theme and indicator weights are checked once, finite and 0–3,
  on the body and the query forms; an unknown sort measure, theme or level answers 400
  or 422, and 404 is kept for an area that does not exist (#172).

### Fixed

- **Scoring and data.** Five Dublin Small Areas had no home points and were scored on two
  themes: an area with no building centroid inside it takes one home at a point inside
  its polygon, and `lix validate geo` checks every populated area has a home (#142).
  Laytown Garda station recorded nothing in 2025 after 906 incidents in 2024, so 87
  Meath areas read crime-free with a top safety score: a station whose counts collapse
  to zero after a full year is non-reporting and its sub-district borrows the nearest
  reporting station's, and sub-districts under 20 incidents flag their areas `low_n`
  (#143). The scored leisure indicator was 0 for three quarters of urban areas because
  every facility without an access tag was dropped; garden swimming pools are no longer
  counted (#180). A home on a radon grid line belongs to both squares, and a home the
  map does not cover is unknown rather than "not high" (#149). Northern Ireland's listed
  buildings keep the statutory grades only, one point per reference (#150). A share never
  exceeds 100% (#151). Urgent care distance is built for Ireland; shops, fast food and
  gambling cover it; `lix validate config` refuses an indicator that lists a source for a
  nation it excludes (#152). A live postcode whose point lies in another area's polygon
  takes that area (188 Northern Irish ones sat up to 17 km from their listed zone)
  (#153). The score and tiles commands record what they built, offshore marine "parks"
  are left out, school ids are prefixed by their list, "urban" means the urban class in
  every nation, and Ireland's deprivation index says what it is (#154). Hardening: a null
  group gets no percentile, an empty heritage list is skipped, ArcGIS object ids may be
  null, a stop on rail and tram counts as rail, an imputation without a proxy leaves null
  (#169).
- **Sources and licences.** GP practices carry their source and licence from the stager
  (ODS, Public Health Scotland, the Business Services Organisation, OpenStreetMap under
  the ODbL) instead of every point reading "NHS England ODS"; Ireland's OpenStreetMap
  doctors and clinics are kept only where they read as GP practices; a pub without a
  hygiene rating is unknown rather than badly run (#144). Open Charge Map imports are
  admitted by their licence text (a CC BY-NC-SA provider is out), a point count that is
  not positive is unknown, rows of one source within 50 m collapse to one site, and the
  National Chargepoint Registry's OGL v2.0 is named (#145). ATTRIBUTION.md and
  docs/data-sources.md are regenerated (the EEA air-quality notice was missing, in the
  repo and in the data-2026-10.5 pack) and CI fails when they drift; DATA-LICENCE.md
  names every OGL publisher (#164). A build without `LOGAINM_API_KEY` stages an empty
  Logainm table instead of crashing, and one stager's failure no longer stops the rest
  of `lix stage --all` (#146). The compose pipeline service reads .env (#168).
- **Search and the API.** "Ranelagh, Dublin" and "Dalkey, Dublin" resolve: a scope word
  means every council it names, the councils sharing a county and a region's councils
  (#156). "Republic of Ireland", "ROI" and "Éire" are the nation, not a hamlet called
  Ireland; "UK" and "Britain" scope to the UK (#157). "Bristol, City of" is matched whole,
  and results carry one row per code (#173). A neighbourhood or council code resolves to
  its most populous area (#170). References are capped at 200 characters, bodies at
  16 KB and comma scopes at three (#171). A price limit where nothing has a price is
  refused with the reason (#158). The SQL guard reads the store's frames as views, runs
  each query on its own cursor, takes a trailing comment, refuses PRAGMA and caps a reply
  at 200,000 cells; the proxy compresses API replies (#174). Well-run pubs have their own
  tree (#175). Explanations list only the caveats of indicators the area's nation has,
  the theme-gap flag names its themes, flags and the nation's name follow the locale,
  and the indicator listing matches a theme leniently (#176). HEAD is answered on every
  route and the OpenAPI docs live under /api/v1 (#178). The score cache holds sixteen
  float32 frames and the api container has a 3 GiB cap (#179). The budget, rate and
  session-limit refusals speak the interface language (#160).
- **Browser.** Every theme at 0 gives an unknown overall and a legend notice instead of
  an error that took the page down, the last theme with weight cannot be dragged to 0,
  and a link's weights are checked (#181). The shortlist is read and saved by the state
  provider, so an area saved before the Shortlist tab opens no longer overwrites the
  saved list (#182); a saved area of any nation selects on click (#183). A shared link
  with an area flies to it and opens the Area tab, carries its language, and a map click
  opens the Area tab whatever tab was showing (#184). A link pasted into an open tab
  replaces the shareable state over the defaults and tells the assistant; every hash
  field is type-checked (#162). A tool's retry message no longer renders as a "no result"
  chip and an empty places card has no source line (#159). Docs headings carry ids so
  in-page anchors resolve (#163). Theme layers with nation gaps name the nations they
  cover (#185); the map's attribution carries the Tailte Éireann and CSO notice (#186).
- **Docs and catalogue.** README figures, the methodology (noise, Ireland's missing
  indicators, offsets, the headline), development, demo and validation notes updated for
  the five-nation build (#165, #166); indicator descriptions, caveats, the registry and
  the three translations name Ireland where it is covered, and the Irish chat suggestions
  are Irish places (#167).

### Added

- A Dublin question in the recorded demo and the walkthrough, and three eval cases
  ("Ranelagh, Dublin", the Republic of Ireland, a Dublin price limit).

## [0.6.0] - 2026-10-19

### Added

- **Ireland.** The 18,919 Census 2022 Small Areas join the map and the assistant as the
  fifth nation and the second country (62,833 areas in all), grouped into 3,417 Electoral
  Divisions and 31 councils, from Tailte Éireann's and the CSO's boundaries; the codes are
  minted (`I01000001`…) because the published ids carry "/" for split and merged areas,
  and the publisher's id travels with each area. Homes are Tailte Éireann building
  footprints, since Ireland has no open postcode file; the home-points table (`homes`)
  now serves every nation (#87). Irish sources: the census, Pobal's deprivation index,
  recorded crime by Garda station spread over the 2011 sub-districts, the EEA's 1 km
  air-quality maps, the EPA's noise contours, Transport for Ireland's timetables, ComReg's gigabit coverage, Met Éireann's
  climate grids, OpenStreetMap's surgeries, dentists, pharmacies and green spaces, and a
  curated list of emergency departments. Schools and housing are declared gaps. Copy
  says what the percentiles span ("better than 62% of the UK and Ireland").
- **Listed buildings nearby.** A context indicator in the amenities theme: listed
  buildings within 1 km of homes, per km², from Historic England's list, Cadw's, Historic
  Environment Scotland's and the Department for Communities' and, in Ireland, the National
  Inventory of Architectural Heritage at regional rating or above (#40).
- **Homes in a high radon area.** A context indicator in the environment theme: the share
  of homes in grid squares where more than a tenth of homes are expected above the radon
  action level, from the BGS and UKHSA indicative atlas (Great Britain and Northern
  Ireland) and the EPA's radon map of Ireland (#126).
- **Chargers beyond OpenStreetMap.** The charge-point count now reads one merged table:
  OpenStreetMap everywhere, ESB's network across the island of Ireland, and Open Charge
  Map's openly licensed locations when a build has a key (`OCM_API_KEY`, the second user
  of the `api_key` access type); a site within 50 m of one already kept is the same site,
  and the map's charger points name their source (#35, #124). The released pack is built
  with the key: 34,771 charging sites across the five nations, 25,216 of them from Open
  Charge Map (its own contributors and the UK's National Chargepoint Registry).
- **Play spaces in Ireland** from OpenStreetMap playgrounds, as in Northern Ireland, so
  parks, play spaces and allotments have the same stand-in across the island (#77).
- **Feature layers by URL.** The registry's new `arcgis_layer` access type fetches a
  layer that is not an ArcGIS Online item (Historic Environment Scotland's INSPIRE server,
  which cannot page by offset: the fetcher reads ranges of object ids instead).
- **Data release data-2026-10.5** (serve schema 5): the first pack with Ireland, 62,833
  areas, about 250 MB; older packs are refused by this code and this pack by older code.
- **Context measures on the map.** "Colour the map by" lists the context indicators
  (rainfall, snow days, listed buildings, radon…) under their own group: the browser table
  carries their percentiles beside the scored ones (`context_indicators` in the manifest).
  A layer the pack cannot map says so instead of passing itself off as the overall, and a
  link pasted into an open tab updates the view (#133).
- **Names at every zoom.** The neighbourhood and small-area tiles carry their names, so
  the hover reads "Rathmines East C: better than 62% of the UK and Ireland" rather than
  the percentile alone (#135).
- **Compare against your kind of place.** A profile carries its percentile within its
  urban/rural class (`overall_percentile_urban_rural`, per theme too), and the card follows
  "compare against: areas of the same urban/rural type" as it already followed the nation
  (#131).

### Fixed

- **Logainm never answered.** The Placenames Database's API returns camel-cased fields
  (`results`, `placenames`, `geography.coordinates`), not the capitalised ones the v0.5.0
  fetcher and stager expected, so a keyed build saved an empty page and no place took an
  Irish name from it. Both read the real fields now: 395 Northern Irish places carry
  Logainm's Irish form in the pack.

## [0.5.1] - 2026-10-18

### Added

- **Describe yourself.** A sentence about who you are ("I'm a young professional with
  one child going into primary school and I have a sun deficit") becomes a named
  weighting profile: the closest preset, overrides on the theme weights, multipliers on
  single indicators and a one-sentence rationale, in the interface language. The box is
  in the Weights panel and on the welcome card; the profile shows as "My profile: …" in
  the preset picker, survives a reload (`lix.profile` in this browser), travels in a
  shared link (new hash keys `i` for indicator multipliers and `n` for the name; the
  description never leaves the page) and can be tweaked with the sliders and reset to
  what was generated. The configured model builds it through a small structured output
  checked against the catalogue (`POST /api/v1/profile`, under the chat's limits and run
  log, `kind: profile`); without a key, over budget, in the no-key demo or when the model
  fails, a word-matching engine with phrases in English, Welsh, Gaelic and Irish does,
  and the result says so. The assistant's new `set_profile` tool does the same from the
  chat ("I'm retired and have asthma"), and it sees the active profile in its state.
  Seven eval cases cover it (six through the generator, one through the chat).

### Fixed

- Indicator multipliers now reach area profiles, comparisons and score explanations (the
  REST routes take `indicator_weights`, `/compare` also `theme_weights`; the assistant's
  tools pass them), so a profile's "sunshine ×2" changes the card as it does the map.
  `set_weights` accepts everyday words for indicators ("broadband").
- Searching an alternative place name finds the place: "Londonderry" finds Derry, whose
  OpenStreetMap name is "Derry/Londonderry", and the curated Irish and Gaelic names
  match on it too (#132).
- An indicator only some nations have (domestic rates) says which areas its percentile
  compares against: the legend reads "Against every area in Northern Ireland" and the
  hover "better than 59% of areas in Northern Ireland" (#136).
- England-era wording swept out of the catalogue and its Welsh translation (IoD 2025
  domains, "Census 2021" alone, primary schools "not available in Wales"), the
  assistant's standing fact that every area is an LSOA of 1,600 people, the Gaelic
  suggestion chips still set in Leeds, and stale counts and notes in the README, the
  docs and the registry; every source in docs/data-sources.md links to a page (#106
  #107).

## [0.5.0] - 2026-10-15

### Added

- **Northern Ireland.** The 850 Super Data Zones 2021 join the map and the assistant
  (43,914 areas in all), each its own neighbourhood, grouped into the 11 councils. The
  backbone reads NISRA's zones, centroids, lookups and population estimates; every
  nation's coordinates are reprojected to the working grid (Irish Grid for NI's
  postcodes, centroids and boundaries), so the point-in-polygon joins, rasters and
  distances work unchanged (#52 #53).
- **Northern Irish sources** (#54): the NIMDM 2017 through a crosswalk from the 2001
  Super Output Areas (141 zones one to one, 198 dominant); the PSNI's street-level crime
  on police.uk, placed by its coordinates; PSNI collisions; Land & Property Services'
  ward house prices (suppressed wards take the council's figure), capital-value bands and
  domestic rates (standing in for council tax); the BSO's GP, dental and pharmacy lists;
  the Department of Education's schools and nurseries (no grades or results: the schools
  theme is declared limited data in NI); Translink's TransXChange timetables through a
  new reader (buses, Glider and NI Railways' stations); DAERA's noise contours (road,
  rail, industry and Belfast City Airport); the Census 2021 population and age tables;
  parks, play areas and allotments from OpenStreetMap; 14 emergency sites. No open
  flood map exists for Northern Ireland (DfI's is licensed), so flood risk is not
  available there (#55).
- **A ninth theme, climate** (#120–#123): sunshine, wet days, summer warmth and winter
  mildness are scored from the Met Office's HadUK-Grid 1 km averages for 1991–2020,
  with rainfall, air frost, summer days, wind, snow and the UKCP18 hot summer days at
  2 °C of warming as context. Every preset weights it, at half the weight of a core theme (balanced 0.5, family 0.5, young professional 0.25, retiree 1, commuter 0.25), because the UK-wide thresholds place most of Scotland and Northern Ireland low and the balanced preset should not let weather outweigh schools; the map takes a teal.
- **Keyed open sources** (#98): an `api_key` access type reads a free key from an
  environment variable named in the registry, never writes it to the lock, logs or docs,
  and a build without the key carries on with a warning. Logainm's Irish place names
  are the first (`LOGAINM_API_KEY`); without it the councils' Irish names come from a
  curated list and the largest towns' from OpenStreetMap.
- **Gaeilge** (#70): interface copy, data labels and the assistant's fixed replies as a
  draft, the fourth language beside Cymraeg and Gàidhlig; each nation's name in the other
  three languages is a search alias ("Alba", "Cymru", "Tuaisceart Éireann"), and a
  curated Wikidata list gives the largest cities' names in each language ("Llundain",
  "Dùn Èideann", "Béal Feirste").
- **More measures everywhere**: aircraft and industrial noise where mapped (#86), public
  EV charging points (#35), the distance to allotments (#77), patients per practice
  (#74), the council tax a typical home in the area pays beside the council's Band D
  rate (#119).
- **Rankings** can be made at council level (`lad`), worst first (`direction`), and by
  a theme or indicator named leniently; an indicator the scope's nation lacks is refused
  with where it is built and what stands in for it (#102 #111).

### Changed

- Profiles, explanations and comparisons show the substitute an area's nation has in
  place of the usual indicator, marked "stands in for …" (#103). The profile card and
  the map hover follow "compare against" (#113).
- Place search reads "Place, Scope" as a place inside a council or nation, matches a
  nation only by its exact name, and ignores two- and three-letter names unless typed
  (#110). Comparisons name areas in the interface language (#117).
- Scotland's hygiene passes count for five years rather than three, because the FHIS
  inspects on a longer cycle (#105); the Overture pubs file is re-fetched when its query
  changes (its version now names the query).
- In Wales the income and employment deprivation values are the WIMD domains' within-
  nation percentiles rather than transformed scores mislabelled as rates (#104).
- The ORR station usage licence rests on ORR's published website terms (OGL v3.0),
  recorded in the registry (#108). The QA report lists theme medians by nation (#112).

### Fixed

- Rankings sorted areas without a score first, ignored the locale, passed `lad` through
  as small areas, accepted negative limits and unknown theme keys, and could read 100%
  (#102). The assistant's indicator list is a name card unless detail is asked for, and
  the shortlist tools say what happened (#111). Cancelled tile requests no longer log
  errors (#118); the map attribution starts collapsed and clear of the legend (#114);
  the analyst charts fit their column (#115); truncated labels carry the full text,
  presets show their labels, and the map controls follow dark mode (#116 #117).
- The curated lists under `config/data/` (A&E sites, Irish council names, domestic
  rates) were hidden from git by the data ignore rule and never committed.
- Found by a six-agent release pass over the real four-nation build: error bodies were
  hand-formatted strings (a refusal quoting an id was not valid JSON); saturated
  threshold scores tied, so "sunniest" and "furthest from an A&E" lists were unordered
  within the tie (ties now break by the raw value); the assistant read the page's state
  after its own tool had changed it ("already on your shortlist"); NIMDM's rates were
  percentages and Wales's values percentiles beside the IoD's proportions (all 0–1 now);
  Northern Irish zones were named twice and with NISRA's underscores; the Irish name
  columns were not searched; council and neighbourhood map layers kept the previous
  layer's colours where the new one had no value; the tool-result chips kept the first
  render's language; the histogram plotted uniform percentiles; raw values lacked their
  units; the explainer listed every nation's sources; a theme a nation declares a gap
  gave an empty list instead of a refusal; hot summer days are days above 30 °C, not a
  local threshold.

## [0.4.1] - 2026-10-13

### Fixed

- Scottish flood risk flagged the wrong homes: the SEPA query took the polygon index
  where the receptor index was needed (#99). Scottish road danger was zero because the
  collisions table had been staged before Scotland was switched on and the refresh planner
  saw no reason to re-stage it; a table or indicator set built for another set of nations
  is stale now (#100). Both ship in data release data-2026-10.2.
- Ranking within a nation ("Scotland", "Wales") and ranking by house price returned 500,
  and the assistant's turn died with them; a Polars failure inside a tool is a retry for
  the model now (#101).
- Welsh catalogue entries were split at an unquoted comma, so preset and theme
  descriptions were cut in the app; the catalogue check flags such entries (#106).
- GP practices in Scotland are credited to Public Health Scotland, not NHS England (#109).
- The README, development and methodology numbers the pack contradicted (#107).
- The release smoke test follows the serve schema and the workflow can run the test code
  from another ref (#97).

## [0.4.0] - 2026-10-13

### Added

- **Scotland.** The 7,392 Data Zones 2022 join the map and the assistant beside England
  and Wales (43,064 areas in all), grouped into 1,334 Intermediate Zones and 32 council
  areas. Nation is still configuration: each nation names its boundary, centroid, lookup
  and population files (`geo:` in `config/nations.yaml`) and the words the interface uses
  for its tiers, so the backbone, the point-in-polygon joins and the tiles read whichever
  files the active nations need (#46 #47).
- **Scottish sources** (#48): Scotland's Census 2022 mapped onto the Census 2021
  columns; the Scottish Index of Multiple Deprivation 2020v2, brought from the 2011 to
  the 2022 zones through postcodes (`dz11_dz22`: every zone weighted, 94% mostly one
  2011 zone, Spearman 0.99 on the rest); NRS population estimates and dwellings by band;
  Registers of Scotland's small-area prices (annual, on the 2011 zones, through the
  crosswalk); the Scottish
  Government's council tax by band and school roll with leaver tariffs; the Care
  Inspectorate's day care of children with its grades; Public Health Scotland's GP,
  dispenser, dental and emergency-department lists; SEPA's flood maps and Scotland's
  Round 4 noise grids; the Bus Open Data Service's Scotland timetable; the OpenStreetMap
  Scotland extract; FHIS hygiene outcomes. Two SIMD measures stand in for sources
  Scotland lacks: `recorded_crime` for the police.uk crimes and `access_deprivation` for
  the DfT connectivity metric.
- **Substitutes and theme gaps** (#89). An indicator may name the scored indicators it
  stands in for; the coverage gate counts it against what it replaces, a profile shows
  one row and no "not available" for the pair, and `lix validate config` runs in
  `make validate` and CI. Scoring takes each nation's coverage into account, in Python
  and the browser alike: a theme's weight is what the area's nation can have, and a
  theme a nation declares it cannot cover (`theme_gaps`) is null and left out of its
  overall.
- **Noise engine** (#76): any number of grids per nation by kind (road, rail, air,
  industry, all); `noise_exposure` (the share of homes at 60 dB Lden or more from any
  mapped source) is the scored indicator everywhere, `road_rail_noise` stays as context.
- **Rail service** (#33) from ORR's station usage placed by its station attributes;
  **leisure** (#73) from OpenStreetMap in every nation, with Active Places as the
  English cross-check; **A&E distance** (#39) from a curated list of emergency departments
  (Public Health Scotland's list, OpenStreetMap's emergency tag elsewhere), the first
  **curated** registry source (#88): a file kept under `config/data` with a source and a
  check date on every row, copied and checksummed like a download.
- **Names in every language** (#66): Welsh and Gaelic forms of areas and places travel
  through the pack; the search matches every form and returns the English beside it;
  profiles and rankings name areas in the interface language. **Gàidhlig** (#69): a draft
  interface and data labels, Gaelic council names from Wikidata, the assistant replies in
  Gaelic when asked to. Level words ("data zone", "intermediate zone", "council area")
  come from the manifest (#50).
- Evals: Edinburgh is ranked and Hyndland profiled; Belfast takes the out-of-scope case;
  two Gaelic cases. Anchors for Morningside, Niddrie, Bearsden, Govan, Fort William,
  Lerwick and St Andrews.

### Changed

- Serve schema 3: the pack carries `name_cy`/`name_gd` columns, each tier's words and
  the theme gaps in the manifest, and the indicators' `substitute_for`. The demo fixture
  gains Edinburgh.
- The retiree preset's noise multiplier moves to `noise_exposure`; `leisure` keeps its id
  but reads OpenStreetMap; `station_distance` becomes context beside `rail_service`.
- CKAN sources are picked by the date in their name (July 2026 beats January 2026).
- The plural check requires every category a language uses rather than "other" alone.

### Fixed

- Welsh LSOA names are built from the council's Welsh name, since the ONS file misspells
  Ynys Môn.
- The search and chat placeholders fit a phone ("Postcode or place", "Ask about a
  neighbourhood…") (#95).

## [0.3.3] - 2026-10-12

### Added

- **`make refresh`.** Resolves every source, revalidates what is on disk (conditional
  requests; a fresh download compared by checksum where the server gives no validator),
  and rebuilds only what changed: each staged table, the indicator table, the scores and
  the tiles record a fingerprint of their inputs' lockfile checksums in a sidecar, so a
  run resumes where it stopped and a second run finds nothing to do. `make refresh-plan`
  prints the plan. A source that fails stops the run before anything is rebuilt.
- **Data periods.** Every source now says what period its data describes (police months,
  Price Paid's as-of date, a GTFS reference day, the census year, a noise round), apart
  from when it was downloaded; the explainer card, the About page ("data to …"),
  `docs/data-sources.md` and the API show it, and a source is marked stale with a reason:
  a newer edition is published, or the download is older than its cadence.
- **Monthly data releases.** The data pack ships as a `data-YYYY-MM` pre-release with
  generated notes (period and edition per source, what changed); `make data-download`
  fetches the newest one a checkout's serve schema can read, and code releases stop
  carrying a pack ([docs/data-releases.md](docs/data-releases.md)).
- **"Data refresh due".** The nightly source check keeps one issue listing new upstream
  editions, sources older than their cadence and failures, and closes it when nothing is
  pending.
- `lix fetch --revalidate`, `lix resolve --check --json`, `lix refresh`,
  `lix data-release`, `lix refresh-issue`.

### Fixed

- Search folds case and accents: "leeds", "ynys mon" and "CAERDYDD" now find Leeds,
  Ynys Môn and Caerdydd (#72).
- "Which areas have the least noise in London?" was answered with the areas that do
  best on the environment theme overall. Rankings can now be by one measure
  (`sort_by: "indicator:road_rail_noise"` or `"theme:safety"`): the list shows that
  measure beside the overall and the map colours by it (#94).
- A new NSPL edition is read even when an older one's files are still on disk (the
  August file sorted before November's), and the police window is the latest 36 month
  folders, not every folder present. A new archive edition removes the previous one's
  extracted files first, and tile sets prune files no longer in the set.

## [0.3.2] - 2026-10-10

### Added

- **Road and rail noise.** Share of homes at 60 dB Lden or more from the strategic noise
  maps (Defra round 4 for England, the Welsh Government's 2022 maps for Wales), read at
  every residential postcode from the 10m grids. Scored in the environment theme.
- **Tree cover around homes.** Share of the land within 500m of homes that ESA WorldCover
  10m satellite land cover (2021) classes as tree cover. Scored, weight 0.75.
- **Night-time light** as context, from the VIIRS annual composite: a free Earth
  Observation Group account is needed to download it, so it is the first manual source
  and is skipped when the file is absent. The release's data pack carries the 2025
  composite.
- **Surface water in flood risk.** The scored flood indicator now counts homes at high or
  medium risk from rivers, the sea or surface water (the Environment Agency's postcode
  file in England, NRW's surface-water areas in Wales); rivers and the sea alone stay as
  a context indicator.
- Sources served over WCS (the English noise grids, fetched as deflated GeoTIFF tiles) and
  sets of files under one URL pattern (the WorldCover tiles) in the registry.

### Changed

- The retired preset weights road and rail noise at 1.5, as it already does the distance
  to a GP and a pharmacy: its description has promised a quieter area since 0.1.0.

### Fixed

- Welsh flood risk was 0% almost everywhere: the indicator read the English postcode
  counts instead of the table holding NRW's estimates. The estimate itself now counts
  property points (OS Open UPRN, buffered by 5m to stand for buildings) touching NRW's
  risk areas, as the agencies do, rather than postcode centroids, which surface water's
  small patches rarely contain, and so lands within a quarter of NRW's own totals; NRW's
  surface-water layer is fetched in pages, since the server had been cutting it at a
  million of its 2.8 million polygons.

## [0.3.1] - 2026-10-10

### Changed

- **Place names on the map** are drawn by the app, not the basemap: one type scale from
  city to hamlet in the interface's ink and surface colours, legible on both themes over
  the choropleth, and in the interface language (Caerdydd when the page is in Welsh).

### Fixed

- Switching the theme no longer blanks the map while the other basemap loads.
- "Better than 100% of the UK" can no longer appear: the top area reads 99%.
- On phones the legend sits clear of the map attribution.
- Three English strings in the Welsh interface: the "and" in "Lloegr a Chymru" (browsers
  have no Welsh list patterns, so the catalogue supplies it), the assistant's greeting and
  disclaimer, and the switcher's "(drafft)".
- The nightly source check no longer fails on the Overture Maps glob (it is probed
  through the bucket listing) and reports a 403 as "not verified" rather than a failure,
  since NHS Digital, Ofcom and NaPTAN block cloud addresses such as the CI runners'.

## [0.3.0] - 2026-10-08

### Added

- **Wales.** Every neighbourhood in England and Wales is scored: 35,672 LSOAs, with
  Welsh sources where England's stop (WIMD 2025, the Welsh Government's schools list and
  council tax levels, local-authority exam results, Natural Resources Wales flood risk
  areas, the Wales bus timetable and OpenStreetMap extract). A few indicators are
  England-only for now and say so in Welsh profiles.
- **Benchmarks per indicator.** Measures that are the same everywhere are ranked across
  both nations; those each nation records its own way (crime, deprivation indices,
  schools, prices, council tax) are ranked within the nation. Profiles show which, and
  carry nation and UK medians and percentiles. "Compare against" on the map now offers
  every area, the same nation or the same urban/rural type.
- Nation as configuration (`config/nations.yaml`, `LIX_NATIONS=E,W`), coverage per
  source and `lix validate config`, which lists the themes still short of data in a
  nation.
- **Languages.** A locale layer for the interface (English, Cymraeg as a draft; Gàidhlig
  and Gaeilge to follow with their nations): every string comes from a catalogue, numbers
  and dates follow the locale, the data labels have a Welsh catalogue with English
  fallback, and the assistant replies and reports failures in the chosen language. See
  [docs/i18n.md](docs/i18n.md) for how to review a draft.

### Changed

- Data pack schema v2: per-indicator quality codes replace the 32-bit mask (which capped
  the index at 32 scored indicators), the manifest carries the geography, and older
  packs are refused with a message that says to run `make data-download`.
- Population comes from the ONS mid-2024 estimates for both nations instead of IoD
  2025's England-only mid-2022 figures.
- `/health` reports the active nations; `ThemeScore.england_median` is now
  `country_median`, beside `nation_median`.

## [0.2.0] - 2026-10-08

### Changed

- A new look: colour now means data. The chrome is monochrome on warm neutrals; the map
  uses a diverging ramp around the median (orange worse than typical, pale neutral
  typical, teal better) instead of one blue; each theme has its own colour in score bars,
  sliders and charts; bands take the ramp's colour for their fifth.
- Dark mode now includes the assistant's chat, and a header toggle chooses auto, light or
  dark. Small labels pass 4.5:1 contrast on both surfaces, and keyboard focus has a
  visible ring.
- Every colour comes from `web/lib/palette.ts`; `npm run tokens` generates the CSS
  variables and CI checks the file is current. Tests cover contrast, the ramp and
  theme-colour separation ([docs/design.md](docs/design.md)).

## [0.1.0] - 2026-10-08

The first release: scores for every neighbourhood in England from open data, a map
to explore them and an assistant that answers by building the interface it needs.
Run it with `make quickstart` (Docker, make and curl; see the README).

### Scores

- All 33,755 England neighbourhoods (2021 LSOAs) scored 0–100 on eight themes: safety,
  environment, health services, schools and childcare, transport, amenities, housing and
  community. 64 indicators from about 40 open datasets; 31 of them are scored and the
  rest are shown for context, so related measures aren't counted twice.
- Five ready-made weightings (balanced, family, young professional, retired, commuter),
  any custom weighting, and a "compare like with like" switch for urban and rural areas.
- How much a result depends on the weights: each area's percentile range over
  plausible weightings, and "close call" flags in rankings.
- Checked: a 25-place face-validity review (49/49 checks, the key ones run on every
  build) and the method in [docs/methodology.md](docs/methodology.md).

### The app

- A map of every neighbourhood, recoloured in the browser as weights change.
- Postcode and place search; area profiles with council and England benchmarks,
  strengths and weak spots, data dates and shareable links.
- A shortlist with side-by-side comparison of up to five areas.
- Analyst mode: distributions, an indicator overlap heatmap, read-only SQL and CSV export.
- Pages for the method, validation, assistant evals and sources; light and dark mode;
  works on a phone.

### The assistant

- Ranks, profiles, compares and explains areas, finds well-run pubs, GPs and schools
  nearby, and moves the map and weights. Its replies are tested to use only numbers
  from the data.
- Any provider through Pydantic AI: OpenRouter by default (Claude Haiku 5.5, with Qwen
  3.8 27B as fallback), or Anthropic, OpenAI, Google or a local Ollama model.
- 30-case eval suite; Claude Opus 5.5, Claude Haiku 5.5 and Qwen 3.8 27B pass all 30
  ([docs/evals.md](docs/evals.md)). Haiku costs about $0.0014 a question.
- Caps per question, conversation, minute and day; refusals and model errors are chat
  replies and the map keeps working. Without a key, the suggested questions are
  answered from recordings.
- The same tools over MCP at `/mcp`, for Claude Desktop and other MCP clients.

### Running it

- docker compose behind one address (port 3000 by default) that works on any host.
- Images for linux/amd64 and linux/arm64 on GitHub's container registry, and the data
  pack (about 120 MB) as a release asset, so nobody needs the 20 GB build.
- The `lix` pipeline rebuilds everything from the original sources:
  resolve, fetch, stage, indicators, score, tiles, validate.

### Known limitations

- England only. Scores describe neighbourhoods of 1,000–3,000 residents, not streets or
  homes, and distances are straight-line.
- Greater Manchester Police publishes no street crime data, so crime there is estimated.
- Road and rail noise, surface-water flooding and tree cover aren't included yet.
- Each source has its own date (shown in the app); the data pack was built on
  7 October 2026.

[0.7.4]: https://github.com/MysterionRise/uk-liveability-index/releases/tag/v0.7.4
[0.7.3]: https://github.com/MysterionRise/uk-liveability-index/releases/tag/v0.7.3
[0.7.2]: https://github.com/MysterionRise/uk-liveability-index/releases/tag/v0.7.2
[0.7.1]: https://github.com/MysterionRise/uk-liveability-index/releases/tag/v0.7.1
[0.7.0]: https://github.com/MysterionRise/uk-liveability-index/releases/tag/v0.7.0
[0.6.3]: https://github.com/MysterionRise/uk-liveability-index/releases/tag/v0.6.3
[0.6.2]: https://github.com/MysterionRise/uk-liveability-index/releases/tag/v0.6.2
[0.6.1]: https://github.com/MysterionRise/uk-liveability-index/releases/tag/v0.6.1
[0.6.0]: https://github.com/MysterionRise/uk-liveability-index/releases/tag/v0.6.0
[0.5.1]: https://github.com/MysterionRise/uk-liveability-index/releases/tag/v0.5.1
[0.5.0]: https://github.com/MysterionRise/uk-liveability-index/releases/tag/v0.5.0
[0.4.1]: https://github.com/MysterionRise/uk-liveability-index/releases/tag/v0.4.1
[0.4.0]: https://github.com/MysterionRise/uk-liveability-index/releases/tag/v0.4.0
[0.3.3]: https://github.com/MysterionRise/uk-liveability-index/releases/tag/v0.3.3
[0.3.2]: https://github.com/MysterionRise/uk-liveability-index/releases/tag/v0.3.2
[0.3.1]: https://github.com/MysterionRise/uk-liveability-index/releases/tag/v0.3.1
[0.3.0]: https://github.com/MysterionRise/uk-liveability-index/releases/tag/v0.3.0
[0.2.0]: https://github.com/MysterionRise/uk-liveability-index/releases/tag/v0.2.0
[0.1.0]: https://github.com/MysterionRise/uk-liveability-index/releases/tag/v0.1.0
