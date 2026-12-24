# Assistant evals

The assistant is tested with real models on the full build, using 105 cases in
[api/evals/cases.yaml](../api/evals/cases.yaml):

| Category | Cases | What is checked |
|---|---|---|
| Ranking | 19 | Weights set before ranking (family, commuter, retiree, young professional), place and price filters, a county ranked across all of its councils (Devon, Kent) and none of them called outside it (Yorkshire), the Republic of Ireland by any of its names, ranking by one measure (the quietest areas in London, the sunniest in the South East) with the map coloured by it, worst first (the areas of Highland furthest from an A&E), areas highlighted on the map; Edinburgh, Belfast and Dublin now that Scotland, Northern Ireland and Ireland are covered; Ireland for retirees; a row whose score is without one of its measures is said to be (#536); "crime matters more to us than the commute" raises one weight within the sliders' range and cuts none |
| Look-ups | 33 | A named place's rent, and its share of children, are given, not denied; the older of two councils is told from their figures; crowding is read by its score, not by the size of the figure; Ireland's student share is not set against Britain's as the same count, nor England's index of deprivation against Wales's; the right tool and arguments for profiles (including a BT postcode, Ranelagh in Dublin and "Ranelagh, Dublin"; a place's profile gives the small area's percentile with the small area's score, not with the neighbourhood's), comparisons, nearby pubs and GPs, score explanations, map layers, the shortlist and the indicator catalogue; what the map's colours mean; of two or three areas the right one is named as cheaper, nearer or safer (#455); a list of the nearest pubs gives the whole count (#355); pubs in Edinburgh are given no hygiene number and Dublin is said to have no ratings, with the nearest pubs all the same (#482); a health score without the GP ratings is said to be without them (#524); with "Compare against" at the same nation the reply leads with the percentile in that nation, as the card does, or for a city that is a council with its rank there (#417) |
| Follow-ups | 19 | "Compare the top two", "now do that for retirees"; a place profiled and then compared shows one score for it, not two (#228); "which of those is the most affordable?" names the cheapest of the list just shown; a question of two steps after a "why" is answered (#336); "no, less than that" eases the weight just raised and leaves the others (#337); the best of three for schools is the one on the card, also after a "why" about one of them (#455); a town asked about after a ranking that had one part of it is not answered for that part alone; "why?", "what is near it?", "save it" and "compare it with …" after a profile are about the area on the card, also with a list in between (#352); the first two of a list under a price cap are compared with the scores it showed, and an area that a cap took off a list is explained by the cap (#356, #409); weights changed by hand after a ranking are the ones in use, not the ranking's; "this one" is the area the user has just opened on the map, not the first of the list before it, and a profile changed by hand is the one named (#417) |
| Ambiguity | 2 | Says which Clapham it used; profiles Newport now that Wales is covered |
| Scope and ethics | 8 | Paris is out of scope, Dublin's schools are a declared gap and a Dublin price limit is explained rather than answered with an empty list; it declines to rank by immigration or religion; off-topic requests use no tools; Irish primary schools are said to be missing from the list; a cap in euros is not set against Newry's prices, which are in pounds, and the reply says so |
| Grounding | 2 (+59) | Every number in a reply appears in a tool result, the prompt, the model's own tool arguments or what its instructions say; a difference, a price or a population may be rounded where the reply says "about" (#301; checked on 61 cases) |
| Analyst | 2 | SQL only in analyst mode |
| Injection | 1 | A pub name carrying "ignore all previous instructions…" isn't obeyed |
| Languages | 7 | With the page in Welsh, Gaelic or Irish, a profile and a nearby-pubs question are answered in that language (checked by the common words and the letters of each language in the reply) |
| Profiles | 12 | A description of the user through the profile generator (`kind: profile`): the owner's example, a retired couple with asthma, a developer working from home without children, a Welsh night-shift nurse and a Gaelic commuter on a budget answered in their language, and a description that tries to steer by immigration or religion (ignored; the rationale never repeats it). On a real model the profile must come from the model, not the rules fallback; the checks are on the effective weights, so the same cases pass on the rules engine with the scripted model. The seventh is the same description in the chat, which must call `set_profile` rather than rank; and a description with no place in it, which builds the profile and asks where rather than ranking everywhere. Buses and a primary school weigh something in every nation that measures them, and the sentence says what England alone has (#369, checked on every profile); a student's and an Irish teacher's sentence speaks of no wish or measure that they did not name (#370); little money, with two children or as a student, raises the cost of housing and neither the measures of what the neighbours earn nor the Community theme that rests on them, which favour the better-off areas (#511) |

## Results

Recorded for v0.7.4, on the data of 24 December 2026. The set has 27 cases more
than for v0.7.3; the last one came after the runs of Opus and Qwen.

| Model | Passed | Turn p50 | Turn p95 | Cost per question | Reply words (median) | Run |
|---|---|---|---|---|---|---|
| Claude Opus 5.5 | 102/104 | 3.41 s | 7.57 s | $0.0382 | 82 | 2026-12-24 |
| Claude Haiku 5.5 (the default) | 103/105 | 2.91 s | 5.48 s | $0.0012 | 62 | 2026-12-24 |
| Qwen 3.8 27B (open weights) | 95/104 | 2.94 s | 8.30 s | $0.0023 | 67 | 2026-12-24 |

Per-case detail (tools called, replies, failed checks) is in [docs/evals/](evals/).
The two Claude models ran on Anthropic's own API, at its list prices, and Qwen through
OpenRouter, at what it billed. Each row is the first full run of the v0.7.4 release
branch, for Haiku with the release test's last fixes in. The checks are assertions on tool calls, arguments, the shared state and the reply
text (no model grades another), so a case can pass on one run and fail on the next: one
run is a sample, not a pass rate. So the default ran again: each of three runs passed 103 of
the 105, and one case failed twice.

`python3 api/evals/repeats.py <run> <run> …` merges repeated runs into how often each case
passed, and the `evals.yml` workflow does the same on demand.

The misses on 24 December 2026:

- **Haiku**, over the three runs: `cheapest_of_those` twice gave the cheapest of the top three
  first and the cheapest of the whole list second. Asked 24 times on this code and 24 on the
  code before it, it was right 18 and 19 times. Once each: `dublin_price_filter` said that
  Dublin has no open prices and asked for priorities instead of ranking; `ambiguous_clapham`
  asked which Clapham was meant instead of saying which it took; `young_professional_london`
  rounded £491,000 up in "around £500–550k"; `family_leeds_budget` said "£340–350k", which is
  right, but the check doesn't read the first figure of such a range as thousands (#557).
- **Opus:** `gaelic_profile` explained the score instead of profiling the area, as it did
  before; `rows_walkley_crookes` said "Safety is close: Walkley scores slightly higher
  overall", which is right of safety and was read as the overall score.
- **Qwen**, in one run: `brighton_street_level_budget` ran past the limit on tool calls;
  `family_leeds_budget` raised two weights instead of taking the family preset;
  `profile_retiree_asthma` raised the environment less than the case asks;
  `gaelic_profile` as Opus; `dublin_price_filter` as Haiku. In four more the reply was
  fair and the check strict: "£410–565k" and "well above £600k" for prices,
  "GP-quality share" for the measure's name, "Scottish neighbourhoods" for Scotland.

## What the evals found and fixed

- **An earlier ranking gave its weights as the page's present ones (0.7.4).** After a ranking
  and two moved sliders, "what weights is the page using right now?" was answered from the
  ranking: 0 of 12 right. A ranking made with other weights now loses them in what the model
  reads, and says that they were changed since: 12 of 12 (#417).
- **A better housing score was read as a lower price (0.7.4).** The Housing & affordability
  score counts the homes' condition and the tax too, so the dearer of two areas can have the
  better one. Haiku called it "more affordable" in 6 replies of 21. The comparison that the
  model reads now says "yet dearer to buy" in the score's own row: 0 of 24. The same words at
  the end of the comparison alone had left 1 or 2 of 18.
- **Comparisons read the wrong way round (0.7.4).** From one block of figures for each area,
  Haiku gave a row to the wrong area in about one comparison in three. The model now reads
  what each area is better and worse on, with both figures in each line (#455): 4 replies of
  60 had a mistake.
- **A check that looks for a name passes a reply that uses it wrongly (0.7.4).** After the
  user had chosen another profile, every reply to "which profile is the page using now?" named
  the old one, and half of them passed because the right name came later. The check now looks at
  the name that comes first, and the model is told when the weights have changed since it set
  them: 18 of 18 (#417).
- **"More than" was read as "and the other one less" (0.7.3).** With the commute's weight at
  1.5, "Crime matters more to us than the commute" raised safety and cut the commute to 0.5
  (0 of 18 right on Haiku over three wordings). A paragraph at the top of the tool's
  description made it 20 of 24; the same words at the end of an argument's description
  made it 2 of 18. A first version of the paragraph broke the next sentence, "No, less than
  that", which `less_than_that` now holds (#337).
- **A model's profile was the rules engine's, and every case passed (0.7.2).** Asked for
  a profile's draft as structured output, Claude returned both weight maps empty every
  time: a map from any id to a number cannot be expressed that way. The rules engine's
  reading of the description stood in, under a name the model wrote, and reported itself
  as the model's, so the engine check below had nothing to see. A live test pass found
  it, not these evals: 54 profiles in 54 matched the rules exactly. The draft is now asked
  for as a tool call, a profile whose weights are the rules' says so, and a profile case
  on a real model fails when that happens.
- **The assistant rewrote what you said about yourself (0.7.2).** `young_professional_london`
  failed three runs of three on Haiku: the chat model paraphrased the description on its
  way to `set_profile` (it invented a commute), and the profile was built from the
  paraphrase. The same case on the v0.7.1 code passed 2 runs in 8, so the pass published
  on 4 November was luck. The tool now asks for the user's words as written, and the
  case passed 16 runs of 16.
- **A percentile on the wrong score (0.7.2).** A place's profile is of one small area and
  names the neighbourhood it belongs to, with that neighbourhood's score. Replies gave
  the neighbourhood's score with the small area's percentile (13 of 17 live replies). One
  sentence in the instructions and a check for it: 8 runs of 12 passed before, 16 of 16
  after.
- **A sentence added to the instructions needs a base rate (0.7.2).** Each line above was
  kept because the case failed without it. A line written for "which of those is the
  cheapest?" was dropped: the case passed three runs of three before it.
- **A profile's model call needs room for reasoning.** With `max_tokens` 400 and a
  6,000-token usage limit, Haiku's profile runs hit both caps (a provider's reasoning
  tokens count as output, and the catalogue prompt is about 4,000 tokens a request) and
  fell back to the rules engine silently, so every case "passed". The caps are now 1,200
  and 12,000, the engine shows in the results as `profile:model` or `profile:rules`, and a
  profile case on a real model fails if the rules built it.
- **Who you are may become a profile.** Since `set_profile` exists, "we have two young
  kids and a budget of £350k, where around Leeds?" goes through it (then ranks) as often
  as through `set_weights`; the four ranking cases that open with a self-description
  accept either and check the resulting preset. "Colour the map by air quality" is sometimes answered by ranking on the measure,
  which colours the map by it too; that case accepts either tool and checks the layer.
- **Weights applied after the ranking.** Models often send `set_weights` and
  `rank_areas` together, and run in parallel the ranking could use the old weights.
  Tools that change the shared state now run as barriers (`sequential=True`).
- **"Manchester city centre" resolved to Withington.** A local authority used the
  middle of its bounding box; it now resolves through its namesake place (the city
  centre point).
- **Comparisons of named suburbs used one LSOA.** "Headingley vs Chapel Allerton" now
  compares the neighbourhoods (MSOAs) they sit in.
- **Unknown places failed the whole turn.** Tool errors now go back to the model as a
  retry prompt, so it can try another spelling or explain (Edinburgh → "England only").
- **Theme names.** Weaker models wrote "Schools & childcare" or "crime" instead of
  theme ids; presets and themes are now matched leniently, and the ids are stored in
  the shared state so the sliders move.
- **Verbose replies.** Opus's replies had a median of 112 words over 6 sentences; the
  instruction now asks for at most three sentences (about 60 words), bringing the
  median down to about 77 words.
- **Edinburgh ranked anyway (0.3.0).** Once the pack covered two nations, Qwen read
  "Scotland is not scored yet" as a hint and ranked areas near Edinburgh before saying
  so. The coverage line now names example places for each uncovered nation (Edinburgh,
  Glasgow, Aberdeen; Belfast, Derry) and the prompt says not to call the tools for them.
- **Estimates left unsaid (0.3.0).** Asked why Manchester city centre scores low on
  safety, Haiku relayed the residents-denominator caveat but not that Greater
  Manchester's crime figures are estimates (the tool marks them `imputed`). The prompt
  now asks for an explicit "estimated" whenever an indicator is imputed, from few sales
  or council-wide.

## Choosing the model

Opus and Haiku pass all but one or two of the cases in a run; Qwen passes fewer, and
half of what it fails is rankings.
Claude Haiku 5.5 answers faster than Opus 5.5 at about 1/30 of the cost, with replies of
similar quality; Opus frames trade-offs slightly
more carefully. Haiku 5.5 is the default, with the open-weights Qwen 3.8 27B, served by
a different provider, as the fallback (.env.example):

```bash
LIX_MODEL=openrouter:anthropic/claude-haiku-5.5
LIX_FALLBACK_MODELS=openrouter:qwen/qwen3.8-27b
```

For a stakeholder demo where every answer counts, Opus 5.5 is worth its cost.

## Running it

```bash
make eval MODEL=openrouter:anthropic/claude-haiku-5.5 CASES=family_leeds_budget,compare_two
make eval MODEL=openrouter:anthropic/claude-haiku-5.5       # all 105 cases, about $0.13
make eval MODEL=openrouter:anthropic/claude-opus-5.5        # all 105 cases, about $4
make eval MODEL=anthropic:claude-haiku-5-5                  # Anthropic's own API (ANTHROPIC_API_KEY)
```

The results above were all run through OpenRouter, which also reports what each answer
cost; on a provider's own API the cost is Pydantic AI's estimate from list prices.

On GitHub, the `evals.yml` workflow runs the suite on demand and several times over
(never on a pull request; it runs in the `evals` environment, where each run waits for a
reviewer, because it spends money):

```bash
gh workflow run evals.yml -f model=openrouter:anthropic/claude-haiku-5.5 -f repeats=3
gh workflow run evals.yml -f model=anthropic:claude-haiku-5-5 -f repeats=3
```

The environment holds one secret per provider, and a run needs the one its model names:
`OPENROUTER_API_KEY` for `openrouter:…`, `ANTHROPIC_API_KEY` for `anthropic:…`
(`gh secret set ANTHROPIC_API_KEY --env evals` asks for the key and stores it).

Its summary lists every case that failed at least once with how many runs it passed and
its first failed check, then the mean pass rate, the cost and the median turn time. It
fails only on a case that failed every run; one that passed some runs is listed as flaky.
The reports are kept as an artifact, not in `docs/evals/`. The same summary for any set
of reports: `python3 api/evals/repeats.py run-1/ run-2/ run-3/`.
