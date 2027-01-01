# Methodology

How the UK Liveability Index turns open data into a score for each of the 62,833
small areas of the UK and Ireland (2021 LSOAs in England and Wales; 2022 Data Zones
in Scotland; 2021 Super Data Zones in Northern Ireland; 2022 Small Areas in Ireland). The indicator list
itself lives in [`config/indicators.yaml`](../config/indicators.yaml), the presets in
[`config/weights.yaml`](../config/weights.yaml), the nations in
[`config/nations.yaml`](../config/nations.yaml), and the sources in
[data-sources.md](data-sources.md).

## 1. Unit: the small area

In England and Wales the unit is the Lower Layer Super Output Area (1,000–3,000
residents, 1,600 on average); in Scotland the Data Zone 2022 (500–1,000, 750 on
average); in Northern Ireland the Super Data Zone 2021 (about 2,200); in Ireland the
Census 2022 Small Area (80–120 dwellings, 270 residents on average, the smallest unit
the CSO publishes). All are stable between censuses and the smallest unit most official
statistics use, and the code column is `lsoa21cd` throughout whatever a nation calls its
areas. Ireland's published Small Area ids carry "/" for areas split or merged since 2016,
so its codes are minted here (`I01` and a six-digit rank: `I01000001`…, with the
Electoral Divisions as `I02`… and the councils as `I06`…) and the publisher's id travels
with every area as `source_code`. Scores describe an area as a whole, not any one street or household in it; the
interface calls them small areas, data zones and super data zones according to the nation
(`levels` in `config/nations.yaml`).

Above the council there is one more name people use, the county, and it is a scope, not
a level with scores of its own: "within Devon" ranks the small areas of the county, which
lie in ten councils. In Great Britain each small area takes the ceremonial county (OS
Boundary-Line: England's lieutenancies, the Welsh preserved counties, the Scottish
lieutenancy areas) that its population-weighted centre lies in, so a county is a set of
small areas, and a council a county boundary divides is divided: Stockton-on-Tees north of
the Tees is in County Durham, and Yarm and Thornaby south of it in North Yorkshire. A part
with under 2% of a council's residents is no such division (one street of North Somerset
lies in Bristol) and takes the county of the rest. Eight councils lie in more than one
county. Ireland's counties come from a curated list of its
councils (Dublin is four). A county's own name is the county, a word that ends several
counties' names is all of them ("Yorkshire", "Sussex"), and a name that is exactly a place
stays the place ("Durham" is the city, "County Durham" the county). Outside England a
county that shares a council's name is left to the council: "Aberdeenshire" and "Gwynedd"
mean the councils, whose lieutenancy or preserved county is another shape. Northern
Ireland's six counties are not covered yet.

## 2. Indicators

Each indicator is built for every LSOA from one or more sources, then given one of
three roles:

- **scored**: counts towards its theme and the overall score;
- **context**: shown to users (and the assistant) but not scored — characteristics
  some people want and others avoid (density, age profile, tenure), or measures that
  duplicate a scored one;
- **diagnostic**: kept for checks and imputation only.

Indicators that measure the same thing share an `overlap_group`; only one per group
may be scored. The build's QA report lists scored indicators that correlate above
ρ = 0.8 within a theme.

### How values are measured

- **Access to places** (GPs, schools, pubs, shops, parks, ...) is measured from every
  residential postcode in the LSOA, not from one central point, and averaged. Distances
  are straight-line in British National Grid metres. Access indices count places within
  a radius, weighting each by a Gaussian decay with distance and capping with
  `log(1 + count) / log(1 + cap)`, so the second café matters more than the twentieth.
- **Everyday services within 15 minutes** (context) is the share of seven service types
  (a GP practice, a pharmacy, a supermarket, a primary school, a post office, a park or
  playground, and a stop with at least two weekday daytime departures an hour or a
  station) that the typical home has within 1.2 km in a straight line, about a
  15-minute walk: over the types, the share of the area's homes with one in reach,
  summed, over the types the nation stages (Ireland stages no school list, so its homes
  are measured over six). A walking network is planned to replace the radius.
- **Distance to the nearest A&E** uses a list of consultant-led emergency departments
  kept by hand, each row with its source. England's are the sites with type 1 attendances
  in NHS England's monthly return, Wales's the major departments of StatsWales, Scotland's
  Public Health Scotland's type 1 sites. Departments that see adults only (Chorley,
  Southport and Navan among them), those that close or are led by nurses at night
  (Cheltenham, Chorley, Stafford, Weston-super-Mare), and Navan, which ambulances pass with
  the critically ill, count. Departments for children only don't, here or in the distance to
  urgent care, as they turn an adult away; nor do eye, dental and women's hospitals, minor
  injury units and urgent treatment centres. The nearest one may be across a border.
- **Distance to urgent care** (context) adds to that list, in every nation alike, the units
  that the health service runs as an urgent treatment centre, a walk-in centre or a minor
  injury unit and that see people on the same day, whether they walk in or are booked
  through 111 or the unit's own line. They are England's sites with type 3 attendances in
  the same return, each at its postcode in the NHS directory unless its trust or integrated
  care board gives another, and the units in no return that they name; those the Welsh health
  boards and NHS 111 Wales name; Public Health Scotland's other sites; nidirect's five units
  in Northern Ireland; and the HSE's injury units. GP hubs and out-of-hours services with
  booked slots only, private units and closed ones are left out. The distance takes no
  account of opening hours: many units close at night, some see only people who ring or book
  first, and an injury unit can turn away an illness or a child. The list is kept by hand, so
  a small or new unit can be missing.
- **Distance to the coast** (context) is the straight-line kilometres from each home to
  the nearest point of the mapped coastline (OS Boundary-Line's high water mark in Great
  Britain, Tailte Éireann's high water mark in Ireland, the OSNI outline in Northern
  Ireland with its land border dropped), densified to a vertex every 100 m.
- **Cycle tracks and lanes nearby** (context) is the kilometres of cycle infrastructure
  per km² within 1 km of each home: OpenStreetMap's cycleways, paths where cycling is
  designated, and lanes or tracks along a road (a lane on both sides of a street counts
  once), sampled every 50 m from a pass over the whole highway network (`osm_ways`).
- **Street connectivity** (context) is the junctions per km² within 1 km of each home,
  where a junction is a node met by three or more ends of walkable streets and paths (a
  T counts, two ways meeting end to end do not, driveways and car-park aisles are left
  out). A street grid reads high and a cul-de-sac estate low, the standard urbanist
  measure of how directly one can walk somewhere.
- **Protected nature nearby** (context) is the hectares of land within about 2 km of
  each home under a nature designation: SSSIs (ASSIs in Northern Ireland), national and
  local nature reserves, SACs and SPAs in the UK; SACs, SPAs and NHAs in Ireland. The
  designations are burned onto one 50 m grid as a single footprint (land protected twice
  counts once) and clipped to land, and a window with the area of a 2 km circle is
  averaged around each home.
- **Built-up land around homes** (context) is the share of the land within 500 m that
  ESA WorldCover classes as built up (buildings, roads and other sealed surfaces), from
  the same 10 m map and pass as tree cover; a yes/no class per cell, not a sealing degree.
- **Hilliness and height** (context) come from a 50 m grid of OS Terrain 50 in Great
  Britain, OSNI's 50 m terrain model in Northern Ireland and the Copernicus GLO-30
  surface model in Ireland: hilliness is the mean slope (Horn's method) within about
  500 m of each home, height the height of the home's own cell. A surface model includes
  buildings and trees, so Irish towns and woods read a little hillier and higher.
- **Sewage overflow spills nearby** (context, England) adds up the hours that storm
  overflows within 2 km of each home spilled in the latest calendar year, from the
  Environment Agency's Event Duration Monitoring return (each overflow located by its
  outlet's grid reference). Monitors that worked less than 90% of the year under-report.
- **Bathing water** (context) is the distance to the nearest designated bathing water and
  the class (Excellent 4 to Poor 1) of the nearest one within 10 km, averaged over the
  homes that have one; an area where fewer than half the homes do has no class.
- **River and lake health nearby** (context) is the Water Framework Directive status
  (High 5 to Bad 1) of the nearest classified river or lake within 2 km, from points
  every 100 m along each water body and around each lake, averaged over the homes that
  have one. Ecological status in England, Wales, Northern Ireland and Ireland, overall
  status in Scotland, and each agency's latest open classification (2018 to 2025).
- **Saturation.** Access measures reach full marks at a typical suburb's level of
  provision rather than a city centre's (for example about six cafés and restaurants
  within 800m, three well-run pubs within 1.2km, a DfT connectivity score of 75), so
  density beyond "enough" doesn't keep adding points. Distances already work this way:
  a GP within 1km scores full marks however much nearer it is.
- **Schools** are judged by the quality of the three nearest state schools of each
  phase, nearer ones counting more, rather than by how many are within reach: a home
  with one good village school nearby scores as well as one with ten in a city. A
  school's quality blends its Ofsted judgement (60%, see below) with its results as a
  percentile among schools of its phase (40%: key stage 2 reading, writing and maths;
  Attainment 8). Choice (good schools within 2km and 5km) is a separate, lighter
  indicator.
- **Gridded data** (Defra's 1km air-quality model) takes the value of the grid cell
  each residential postcode falls in, averaged per LSOA — close to a population-weighted
  mean.
- **Rates** use the latest mid-year population estimates (mid-2024) as the denominator; the claimant rate uses
  residents aged 16–64, and flood risk uses the VOA's count of dwellings.
- **Flood risk** counts homes whose surroundings are at high or medium risk (at least a
  1% chance a year) from rivers, the sea or surface water, each home by the highest of
  the three. In England the Environment Agency publishes the counts per postcode
  (addresses, by the higher of its rivers-and-sea and surface-water assessments); in
  Wales NRW publishes risk areas, so the count is made the way the agencies make
  theirs, from the share of an LSOA's property points (OS Open UPRN) inside each band,
  applied to its dwellings, and the values are flagged as estimates. The rivers-and-sea
  part is shown on its own as context.
- **Noise** reads each nation's strategic noise maps (Defra round 4 for England, the
  Welsh Government's 2022 maps, Scotland's and DAERA's round 4 layers, the EPA's round 4
  contours in Ireland) at every home: a home counts as exposed when the loudest mapped
  source (road, rail, aircraft or industry, whichever the nation maps) is 60 dB Lden or
  more, a busy road's level. Road and rail exposure, aircraft noise (England's sixteen
  mapped airports, Belfast City, Dublin, Cork and Shannon) and industrial noise (Wales's mapped
  sites, Scotland's five cities, Northern Ireland's two agglomerations, Ireland's) are shown as context on
  their own. The Directive counts people as exposed from 55 dB, but at that level the
  answer depends on whether ordinary streets were mapped: England's maps cover every road
  only inside the larger agglomerations and major roads elsewhere, while Wales's cover
  every road (39% of Welsh postcodes pass 55 dB against 30% of English ones; at 60 dB it
  is 12% and 14%). **Night-time noise** is the same maps' Lnight metric (23:00–07:00),
  reported as the share of homes at 50 dB or more, the Directive's night reporting
  threshold, from the loudest mapped source at each home (context).
- **Tree cover** is the share of land within about 500m of each home that satellite
  land cover (ESA WorldCover, 10m, 2021) classes as tree cover, averaged over the LSOA's
  postcodes. Water and unmapped cells are left out of the land total. A cell counts when
  trees dominate it, so the figure runs about twice Forest Research's point-sampled
  canopy cover for the same wards while ranking them much the same (see
  [validation.md](validation.md)).
- **Night-time light** (context) is the mean VIIRS annual radiance within about 1km of
  each home. It tracks density and cuts both ways, so it is shown but not scored.
- **Green space** is measured to the entrances of public parks, gardens and playing
  fields (OS Open Greenspace access points), not their centres: a park is only as close
  as its nearest gate, and a large park with many gates counts for more.
- **Road danger** counts collisions in which someone was killed or seriously injured
  within 500m of homes, averaged over five years.
- **GP ratings** are the CQC ratings of the practices residents are registered with,
  weighted by how many of the LSOA's patients use each (as for patients per GP).
- **Bus frequency** is the number of buses an hour (weekdays 07:00–19:00, on a normal
  Tuesday from the national timetable) at the busiest stop within 400m of each home;
  the busiest stop, not the sum, so one bus calling at two nearby stops isn't counted
  twice. A bus is a line leaving a stop at a time, counted once however many trips in
  the feed say so: a feed holds overlapping copies of a timetable, and counting its rows
  made some cities' buses double. The Tuesday is the one two weeks into the feed unless
  the feed runs far fewer trips on it than on the Tuesdays around it, when the nearest
  normal one is taken. Translink's files for Northern Ireland hold one timetable after
  another, with those of the days around Christmas: only journeys that run on the Tuesday
  count.
- **School results nearby** (shown on their own as context) average the results of
  nearby schools (key stage 2 within 2km, Attainment 8 within 5km), weighted by
  distance; where there is none that near, the nearest one's count. A school that has
  become an academy, or changed trust, has a new number, and until its own results are
  published it keeps those under the old one; its inspection, where Ofsted's file has one,
  is carried in the same way for the quality of schools nearby. A school that enters under half of its
  pupils for GCSE English and maths has no figure. Results reflect pupils' backgrounds
  as well as teaching, and Progress 8 isn't published for 2024/25 and 2025/26, so they
  make up only 40% of a school's quality.
- **Area-level values** are copied to each LSOA where a source isn't published for
  smaller areas: council tax per billing authority (`broadcast_lad`), household income
  per MSOA, Northern Ireland's house prices per ward (`broadcast_msoa`, or `broadcast_lad`
  where the council's figure stands in), and in Ireland the deprivation index, unemployment
  and gigabit coverage per Electoral Division, where it holds more than one small area, and
  recorded crime per Garda sub-district (`broadcast_msoa`). `lix validate indicators`
  refuses a build in which a wider area's figure is flagged as the area's own.
- **Listed buildings** (context) are the statutory lists' points within 1 km of homes,
  per km²: Historic England's, Cadw's, Historic Environment Scotland's, the Department for
  Communities' statutory grades and, in Ireland, the National Inventory of Architectural
  Heritage at regional rating or above.
- **Radon potential** (context) is the share of homes in grid squares where more than a
  tenth of homes are expected above the action level: the BGS and UKHSA indicative atlas
  (1 km squares, classes 5 and 6) and the EPA's radon map of Ireland (10 km squares). A
  home the map does not cover is unknown, not "not high".
- **Charging sites** merge OpenStreetMap, ESB's network across the island of Ireland and
  Open Charge Map's openly licensed locations (with a key): rows within 50 m of each
  other are one site, whichever source lists them, so a provider's per-bay records do not
  inflate the count.
- **Play spaces** are OpenStreetMap playgrounds everywhere, measured like green space to
  the site's nearest edge; parks and allotments come from OpenStreetMap too in Northern
  Ireland and Ireland, which have no open greenspace product.

Climate (v0.5.0) is read from the Met Office's HadUK-Grid 1 km averages for 1991–2020:
each residential postcode takes its grid cell's value and the area is the mean of its
postcodes, so a coastal strip and the hills behind it differ. Sunshine hours, days with
1 mm of rain or more, the June–August daily maximum and the December–February daily
minimum are scored against fixed thresholds (1,250–1,750 hours, 200–120 days, 16–21 °C,
0–3 °C); rainfall, air frost, summer days, wind, lying snow and the UKCP18 count of hot
summer days at 2 °C of global warming are context. The presets give the theme half the
weight of a core theme (balanced 0.5, retiree 1), since the thresholds are UK-wide and
place most of Scotland and Northern Ireland low. The grid interpolates station
observations, so a sheltered valley or an exposed ridge can read as its surroundings.

## 3. From raw value to a 0–100 score

Every indicator is converted to 0–100, higher always better, by one of three methods:

| Method | Used for | How |
|---|---|---|
| `rank` | relative measures with no "good enough" level: crime rates, prices, deprivation | percentile, ties averaged, across every scored small area or within the nation (see [benchmarks](#benchmarks-the-whole-country-or-the-nation)) |
| `scale` | indices already on a bounded scale: access indices (0–1), DfT connectivity (0–100) | mapped linearly to 0–100 |
| `threshold` | distances and pollution | 100 at or better than `good`, 0 at or worse than `bad`, linear between (log scale for distances) |

Percentile-ranking everything was tried first and rejected: it turns trivial
differences (a GP 300m vs 900m away) into large score gaps and put most rural areas in
the bottom 10%. Thresholds say what "good enough" means: a GP within 1km, a
supermarket within 1km, NO₂ at the WHO guideline of 10 µg/m³.

### Benchmarks: the whole country or the nation

Each indicator declares a `benchmark`. `uk` means the measure is the same wherever it
is taken (a distance, a pollution level, an OpenStreetMap count, a broadband share), so
a `rank` indicator is ranked against every scored small area in the index. `nation`
means the nations measure it differently or publish it from different sources: recorded
crime (Ireland counts it by its own rules and Scotland's rate comes from its deprivation
index; Northern Ireland's police follow the rules of England and Wales, but each nation is
still ranked on its own), inspection frameworks and school results, deprivation indices
(IoD in England, WIMD in Wales), house prices and council tax. Those are ranked within the
nation, so a Welsh small area's crime score says where it stands among Welsh
small areas. The profile shows which benchmark each indicator uses.

A list in the order of one such measure over several nations goes by the figure where that is one
measure, and by the score within each nation where it is not. Money is money: the house price and
the council tax of a typical home go by the pounds, though the nations publish them apart, and the
price for different years, which the result says. The council's Band D rate is not put into one
order, and no area is called the cheaper by it: a Band D home is another home in each nation, one
worth £68,001 to £88,000 in 1991 in England, £45,001 to £58,000 in 1991 in Scotland, and £91,001 to
£123,000 in 2003 in Wales
([Scottish Government](https://www.gov.scot/publications/council-tax-rates-comparing-scotland-to-other-uk-nations/),
table 3). One source has the rents, and one the crime, of the nations that have them:
police.uk is England's, Wales's and Northern Ireland's, by one set of rules. Crime beside Ireland's
count and the share of students go by the score. The change in prices is over other years in
Scotland and Northern Ireland than in England and Wales, so a list by it is of those two together,
or of one nation. Each nation judges its schools and nurseries in its own way, or publishes no
grades of them, so a list by the good secondary schools, the choice of good schools or the good
nurseries nearby is of one nation too.

Theme and overall percentiles are reported three ways: against every scored
small area, within the nation and within the urban/rural class ("compare against" on
the map and in profiles). Scores themselves do not change with the comparison.

A profile and an explanation are of one small area, or of a whole neighbourhood where a town, a
suburb or a neighbourhood was asked for. The neighbourhood's scores and figures are the averages of
its small areas by their residents (house prices by the geometric mean), as in a ranking and a
comparison, and its percentiles are among the neighbourhoods. An average of several areas is less
often at either end than one small area is, so a percentile of the one is not set beside that of
the other. What is said of a figure (an estimate, few sales) and whether the area is urban or
rural are what holds for most of its residents. Northern Ireland's small areas are the
neighbourhoods themselves. The map's colour and text for a neighbourhood are by the same rank among
the neighbourhoods; a council's are the average of its small areas' percentiles.
A single measure is ranked by its score in hundredths, on the map and on a card: areas that differ
in the third decimal share their place.

Areas with the same score share one place, the middle of theirs, and one colour on the map. In
words that would be untrue: 67% of the neighbourhoods have the full score for nitrogen dioxide, so
each has the percentile 66, and 33% are behind it. Where more than a tenth of the others are level,
the map's text, the card and the assistant say both shares: "better than 33%, level with 67%". A
measure that counts toward no score is told by its figure ("higher than 0%, level with 99%" for
aircraft noise). Its text speaks of no equals where the full score goes to different figures: to
every station within 800 m, and to 12 buses an hour or more. A measure is a strength of an area
only where more than half of the areas it is compared with are behind it, and a weaker spot only
where more than half are ahead.

Which of them is the headline (the percentile and the band a card leads with) is a
per-nation setting, `headline_within` in `config/nations.yaml`, carried by the pack's
manifest. The UK nations keep the build-wide percentile. Ireland opts in to its own: its
areas score on seven themes, two of them through stand-ins (Pobal for income
deprivation, bus frequency for connectivity), and a Small Area averages a few dozen
buildings where an English LSOA averages 1,650 people, so Irish areas crowd both ends of
the build-wide ranking (in the first Irish pack, 622 of the 628 areas in the top 1% and
498 of the bottom 628 were Irish; the median Irish percentile was 36 against England's
56). An Irish card therefore reads "better than 62% of Ireland", a UK card "of the UK and
Ireland"; `overall_pct_all` keeps the build-wide figure for every area, and the QA
report warns when a nation that has not opted in holds more than 60% of either 1% tail.

For the same reason a list without a place is of the UK alone when it is in the order of the
overall score, or of a theme's score that Ireland does not make from the same figures as every
nation of the UK: in one list all of the ten best neighbourhoods were Irish. The list says so, and
"Ireland" is ranked by itself. A list by crime, which Ireland counts another way, is of the UK
too. One by a measure that is counted alike everywhere, such as rainfall or the distance to the
coast, has every nation. "The UK" as a place is its four nations, "Great Britain" is England,
Scotland and Wales, and "the island of Ireland" is Ireland and Northern Ireland.

A list of several nations by a theme's score says which of them have a measure in it that the
others lack: England's health score has two figures about its doctors, and the others' have the
four distances alone, so 398 neighbourhoods of the UK have 100 and none of them is in England.
Areas with an equal score are listed by name there. Within one nation they are listed by the same
measures without the cut at "good enough", the nearer doctor first. A nation's own deprivation
index, a part of one and the community theme, which is made of them, give a list within one
nation only: a place in one index says nothing about a place in another. The housing score has such
an index in it, of the condition of the homes, and a list by it over several nations says so.

Nations are offset from one another where they do not measure the same things. A theme
built from fewer indicators is not a lower one, but it is a different one: Scotland's
health theme rests on the distance indicators alone (England's GP capacity and ratings
are absent) and its median was 87 against England's 45 in the v0.4.0 build. A
substitute carries its own distribution: the SIMD's access domain is a rank with a
median of 50 by construction, where the DfT connectivity index it replaces has a median
near 90, so Scotland's transport percentile median was 18.5 against England's 57.6; and
a threshold indicator fed a within-nation percentile (Scotland's secondary school
tariff) is squeezed through thresholds set for England. The bottom band of the build-wide
percentile therefore holds different shares of each nation (in the first five-nation
pack: 8.1% of England, 24.4% of Wales, 27.7% of Scotland, 26.7% of Northern Ireland,
37.5% of Ireland). The build's QA report tables each nation's theme medians and
bottom-band share; the within-nation comparison removes the offsets, which is why
profiles and the map offer it (and Ireland's headline uses it, above), and every
substitute is marked "stands in for …" wherever it is shown. Mapping a substitute onto
the distribution of what it replaces (#112) was set aside: the within-nation headline
answers the practical problem.

## 4. Themes and the overall score

- **Theme score**: weighted mean of the theme's scored indicators that the LSOA has.
  If less than half of the theme's weight is available, the theme score is missing.
- **Overall score**: weighted mean of theme scores, using the preset's theme weights.
- **An area larger than one LSOA** (a neighbourhood of several, a council) has the mean of
  its LSOAs by residents, for every score and measure but the typical house price. That is
  their geometric mean, because a few expensive streets pull a plain mean up. We set both
  against the median of a year's sales in England and Wales. For 7,176 neighbourhoods the
  geometric mean is typically 2.7% out and is more than 10% too high for 5.3% of them (plain
  mean: 2.9% and 8.2%). For 317 councils it is 2.8% out and more than 10% too high for 0.9%
  (4.0% and 13.9%): Cambridge's sales have a median of £476,000, the plain mean gives
  £572,635 and the geometric mean £540,310.
- **Percentiles** of each theme and of the overall score are reported alongside
  ("better than 72% of the UK and Ireland"), and again within the nation. The
  consumer view shows a band of 1–5 (fifths of the headline percentile, derived from
  the percentile as shown) rather than a rank: a "#1 of 62,833" would claim far more
  precision than the data have.
- **Coverage** is the share of the weight that was available; it is shown when below 70%.

### Presets and custom weights

Five presets set starting weights: balanced, family, young professional, retired and
commuter. Users (or the assistant) can change any theme weight, or scale individual
indicators, and the map recolours immediately. The browser recomputes the scores
with the same maths as the pipeline; both are tested against the same golden cases in
[`contracts/fixtures/scoring_golden.json`](../contracts/fixtures/scoring_golden.json).

A sentence about yourself ("young professional, one child starting primary school, I
need sunshine") becomes a **profile**: the closest preset plus overrides on the theme
weights and multipliers on single indicators, with a short name and a one-sentence
rationale. A profile is never a new preset: it is composed by the same
`resolve_weights` as the sliders, so a profile's scores are reproducible from its base
preset and overrides alone. The configured language model proposes the overrides
(ids checked against the catalogue, weights clamped to 0–3 and multipliers to 0.25–3,
a rationale with a number in it replaced); without a key, over the daily budget, or in
the no-key demo, a deterministic word-matching engine in
[`api/src/lix_api/services/profiles.py`](../api/src/lix_api/services/profiles.py)
does the same from curated phrases in the four interface languages, and the result
says which engine ran. Steering by a protected characteristic is ignored by both. The
measures of what an area's residents earn count for more only where the description asks for a
well-off area or low unemployment, and the Community theme, which rests on them, only for that
or for wellbeing: they favour the better-off areas, which is not what "a tight budget" asks
for. How friendly the neighbours are has no measure in the index, and a profile says so.

## 5. Missing and imperfect data

| Problem | Treatment | Flag |
|---|---|---|
| Greater Manchester Police publishes no crime data (since 2019) | Rates for its 1,702 LSOAs are estimated from IoD 2025's crime domain score, using a monotone fit on the rest of England | `imputed` |
| police.uk moves every record to one of a fixed set of map points, and an area is given none of them (14 in London and Cardiff) | Takes its MSOA's rate, over all the MSOA's residents, rather than none | `broadcast_msoa` |
| An authority inspects its pubs seldom | The last hygiene result counts however old it is | `imputed` where results older than three years (five in Scotland) make up more than half of the figure |
| The SIMD withholds a data zone's crime rate for small counts (501 of 6,976 zones of 2011) | Read off the zones around it in the SIMD's crime rank; the 107 that rank below every published rate take the lowest one | `imputed` where they hold most of the 2022 zone |
| Forces missing months (Gloucestershire stopped reporting in January 2026) | Each force's counts are divided by the months it reported, then annualised | — |
| British Transport Police records crime on the railway | Excluded | — |
| Few house sales | The LSOA median is blended with its MSOA's median, weighted as if the MSOA were 5 extra sales | `low_n` (fewer than 5 sales) |
| GP practices reporting under 1 FTE qualified GP | Left out of the patients-per-GP average; LSOAs with under half their patients at usable practices have no value | `missing` |
| OpenStreetMap, Ireland's only open list of GP practices, has none in whole towns (Portlaoise, Macroom) | Where the nearest mapped practice is more than 3 km farther than the nearest Irish pharmacy, no distance is given: 12% of Ireland's areas, against 1 to 4% of a nation's where the list is official. Their health score rests on the pharmacy, dentist and emergency department distances | `missing` |
| Schools never inspected | Count as average (0.6 on the quality scale) | — |
| Nurseries never inspected | Count as average (0.6), as do school nursery classes, which share their school's grade | — |
| Childminders' addresses are withheld by Ofsted | Only nurseries and pre-schools on non-domestic premises are located | — |
| Flood-risk file includes pseudo-postcodes that aren't in NSPL | Dropped; they hold under 0.1% of the homes at high or medium risk | — |
| An indicator is not built for a nation (OHID life expectancy, Ofsted childcare, GP capacity and ratings and primary school quality are England-only; the DfT connectivity metric and police.uk crime stop at the border, where the SIMD, the PSNI and NIMDM, and the Garda statistics, Pobal and bus frequency stand in) | No value; the profile says "not available in this nation" unless a substitute stands in, and the theme uses the indicators it has | `not_available` |
| Nothing within a distance indicator's search (50 km, or the indicator's own cap: 20 km for libraries and post offices, 100 km for bathing waters, 200 km for the coast) | The home counts as that distance, so the area's mean is a floor, not a measurement | `capped` (most of the area's homes) |
| Wales publishes no per-school results or inspection grades | Secondary school quality takes the local authority's Capped 9 points score, as a percentile among Welsh authorities, copied to its small areas; primary school quality has no Welsh value (Scotland publishes per-school leaver tariffs, so its secondaries are scored one by one, without grades) | `broadcast_lad` |

Where an area has no value for a measure that its nation has (`missing` above), the theme's score
is the mean of the measures it has: health in Portlaoise rests on three distances and not on a
GP's. The area's card, the explanation of its score, a comparison, a ranking and the assistant then
name the measure that is left out. A neighbourhood's or a council's score is an average of small areas', and
a measure is named there once it is missing for a tenth of the residents or more.

### School quality across Ofsted's framework changes

Ofsted graded schools 1–4 overall until September 2024, graded only sub-judgements
until November 2025, and has published report cards (five-point grades per area)
since. Each school's latest inspection is put on one 0–1 scale:

- report cards: mean of the area grades (Exceptional 1.0, Strong 0.8, Expected 0.6,
  Needs attention 0.35, Urgent improvement 0.1), capped at 0.2 if safeguarding wasn't met;
- legacy grades: Outstanding 0.95, Good 0.7, Requires improvement 0.4, Inadequate 0.15;
  where the overall grade was "Not judged", the mean of the sub-judgements;
- a later ungraded inspection nudges the result (+0.1 "improved significantly", −0.1
  "concerns");
- the score then fades towards average with a half-life of 6 years, since some
  "Outstanding" grades are over a decade old.

### Well-run pubs

A pub counts when it is mapped in OpenStreetMap as a pub (which excludes nightclubs and
bars) and matches a Food Standards Agency record whose last rating is 4 or 5. Pubs
OpenStreetMap lacks are added from Overture Maps Places
(confidence at least 0.8, no OpenStreetMap pub of the same name within 60m) and must
match an FSA record in the same way, so every pub counted rests on two sources.
Matching uses the `fhrs:id` tag OpenStreetMap mappers added to 63% of pubs, and
otherwise the nearest pub, restaurant or hotel within 75m whose name is similar enough.
Many records stand at the centre of their postcode, farther away than that. So a pub still
without a record gets the one of the very same name within 500m, if no other pub and no
other record of that name is as near: 2,801 pubs in December 2026. Of the pubs that mappers
linked to a record by hand, the same rule finds the linked one for 99.7%.
29,876 pubs count in Great Britain and Northern Ireland (December 2026): 26,503 of the
42,831 in OpenStreetMap and 3,373 of the 12,091 that only Overture lists. For 4,886 of them
that is by a result older than the windows below. A hygiene
record counts one pub: when two map entries match the same record (a pub mapped as a point
and as its building, or Overture's entry under a shorter name), the second is dropped
within 150m and loses the borrowed rating beyond it. Pubs tagged with real ale, food, outdoor seating or a microbrewery
count up to 30% more. Hygiene ratings say how well a pub is run, not how good the beer
is, hence the name. Scotland's Food Hygiene Information Scheme grades Pass or
Improvement Required rather than 0–5, so there a pub counts when it passed. "Exempt"
counts as a pass there: the inspector found that the business met the criteria, and it gets
no certificate because it is a low risk.

**The last result counts however old it is**, in every area by the same rule. It was not so
before:

- Only results of the last three years counted at first (five in Scotland, which inspects on
  a longer cycle: 42% of its passes were older than three years in 2026, against 15% of
  England's ratings of 4 or 5). Towns whose authority inspects seldom scored 0: Stranraer's
  dozen pubs passed in 2016 to 2018.
- A blank in such towns, tried next, was no better. The theme then rests on its other
  measures alone, and 758 of 1,182 areas came out above the best score they could have had
  if every pub in doubt were well run.
- Of the 5,003 pubs whose last result is older than those windows, 98% had a good one. An old
  result says more about the inspector's calendar than about the pub.

The windows only decide what is an estimate: where recent results alone would give less than
half of an area's figure, it carries the flag `imputed`. That is 3,946 of the UK's 43,914
areas, most of all in Scotland (1,356 of 7,392). A pub that waits for its first result
does not count yet, which errs against it: 172 areas have such pubs in reach and none that
counts.

## 6. Nations

Nation is configuration, not code: [`config/nations.yaml`](../config/nations.yaml)
lists each nation's codes, expected counts and sources, every stager filters by the
active nations, and each dataset declares which nations it covers. Where a nation
publishes its own version of a source, the pipeline stages one "concept" table from
both (`deprivation`, `schools`, `childcare`, `pharmacies`, `flood`, `council_tax`), so
the indicator builders never know which nation a row came from.

Wales (v0.3.0): most England & Wales sources already carried Wales (census, Price
Paid, police.uk, FSA, VOA, DfT connectivity, claimant counts, ONS income, the ODS GP and
dental lists, NaPTAN, Ofcom, Defra air quality, OS Open Greenspace). Welsh-only
sources: WIMD 2025 for deprivation (the income and employment rates come from the
StatsWales indicator table behind the domains, since the published domain scores are
transformed; the others are domain scores), the Welsh Government's
maintained-schools list (no grades: schools count as present for choice and access),
the examination results release for local-authority attainment, NRW's Flood Risk
Assessment Wales (risk areas rather than postcode counts: an LSOA's homes at risk are
estimated from the share of its OS Open UPRN property points inside the high and medium
areas, for rivers, the sea and surface water), the Welsh Government's 2022 noise maps
(made with Defra's modelling system, so comparable with England's round 4), the Welsh
Government's council tax levels (band D by
authority; other bands follow the statutory ninths), the Bus Open Data Service's Wales
timetable and the OpenStreetMap Wales extract. Nurseries and pharmacies in Wales come
from OpenStreetMap, since neither CIW nor NWSSP publishes a machine-readable list; they
count as "expected standard" and carry no opening hours. Population in England and Wales is
the ONS mid-year estimate (mid-2024).

Scotland (v0.4.0): the unit is the 2022 Data Zone (7,392), grouped into Intermediate
Zones and council areas; the backbone, point-in-polygon joins and map tiles read each
nation's own boundary files (`geo:` in `config/nations.yaml`), with NRS's mid-2024
population estimates. Sources shared with England and Wales already covered Scotland
(Defra air quality, OS Open Greenspace, ESA WorldCover, VIIRS, NaPTAN, STATS19, Ofcom,
the FSA's hygiene scheme, OS Open UPRN). Scottish sources: Scotland's Census 2022 for
the census indicators (the tables map onto the 2021 columns; density is the census
count over the zone's area), the Scottish Index of Multiple Deprivation 2020v2 for
deprivation (still on the 2011 Data Zones: every rank becomes a within-Scotland score
and crosses to the 2022 zones as a population-weighted mean through postcodes, using the
SIMD postcode lookup, the NSPL and NRS's output-area populations; 94% of 2022 zones
are mostly one 2011 zone and the mixing moves ranks little, Spearman 0.99), Registers
of Scotland's annual small-area prices (on the 2011 zones through the crosswalk; the
latest calendar year, suppressed under five sales; where the priced 2011 zones hold under
half of a zone's residents its Intermediate Zone's price stands in, the average of its
zones' or, where none has one, the median published for the 2011 Intermediate Zone), the
Scottish Government's council tax by band and school roll (no inspection grades or primary attainment in open data: a
secondary's quality is its leavers' average tariff as a percentile within Scotland,
primaries count as present but ungraded), the Care Inspectorate's register of day care
of children (its grades, 1–6, on the 0–1 scale), Public Health Scotland's GP, dispenser,
dental and emergency-department lists, SEPA's Flood Maps (the share of property points
touching the high and medium extents, like Wales; SEPA's medium band is 1 in 200 a year,
looser than the EA's 1 in 100), Scotland's Round 4 noise maps (one consolidated grid of
road, rail, aircraft and industry, so the scored noise indicator reads "any mapped
source" everywhere and the road-and-rail measure is context), NRS's dwelling counts, the
Bus Open Data Service's Scotland timetable (publishing is voluntary there) and the
OpenStreetMap Scotland extract. Two indicators stand in for sources Scotland lacks:
recorded crime from the SIMD for the four police.uk measures, and the SIMD's geographic
access domain for the DfT connectivity metric (`substitute_for` in the catalogue).

Northern Ireland (v0.5.0): the unit is the 2021 Super Data Zone (850, 1,900–4,700
residents), which is its own neighbourhood (there is no mid tier between it and the 11
councils); NISRA's zones, population-weighted centroids and mid-year estimates come in
the Irish Grid and are reprojected, as are the BT postcodes in the NSPL (every nation
declares its input grid in `config/nations.yaml`). Sources shared with Great Britain
already covered Northern Ireland (Defra air quality, ESA WorldCover, VIIRS, Ofcom, the
FSA's hygiene scheme, HadUK-Grid, the UKCP18 projections). Northern Irish sources: the
Census 2021 population and age tables (the other census tables are not published at
Super Data Zone level); the Northern Ireland Multiple Deprivation Measure 2017, still on
the 2001 Super Output Areas and crossed to the 2021 zones through the zones' centroids
and the 2021 census populations (141 zones lie in one SOA, 198 mostly in one; every
rank becomes a within-Northern-Ireland score; its proximity-to-services domain stands in
for the DfT connectivity index, its living environment domain for housing condition);
the PSNI's street-level crime on police.uk, whose records carry no area code and are
placed by their coordinates, and the PSNI's injury collisions; Land & Property Services'
annual sale prices by electoral ward (a zone takes the ward its centroid falls in; a
ward with too few sales in the latest year takes the average of the medians published in
the last five, and one with none in any takes the council's sales-weighted figure, flagged
council-wide), its domestic
properties by capital-value band, and the regional and district rates, which give a
typical home's domestic rates bill in place of council tax; the Business Services
Organisation's GP practices with their list sizes, dentists and pharmacies; the
Department of Education's school and pre-school lists (no inspection grades or results
are published, so schools count as present and the schools theme is declared a gap:
limited data, outside the overall score); Translink's TransXChange timetables for Metro,
Glider, Ulsterbus and Goldliner (bus frequency) and NI Railways (stations), read by a
new TransXChange reader; DAERA's round 3 noise contours for the Belfast and Derry
agglomerations and the major roads and railways, which give every noise kind (road,
rail, aircraft at Belfast City Airport, industry); parks, play areas, allotments and
every amenity from the OpenStreetMap Ireland extract (OS Open Greenspace stops at
Great Britain); the fourteen hospitals OpenStreetMap tags with an emergency department,
checked by hand to ten emergency departments and two minor-injury units. There is no
open flood map: the Department for Infrastructure's maps are licensed commercially
through LPS, so flood risk is not available in Northern Ireland. Irish names come from
OpenStreetMap's `name:ga` tags, a curated Wikidata list of the councils and the largest
towns, and, with a free key, Logainm.

Ireland (v0.6.0): the fifth nation and the second country of the index. The unit is the
Census 2022 Small Area (18,919), grouped into the CSO's 3,417 Electoral Divisions and the
31 local authorities (Tailte Éireann's boundaries, on the Irish Transverse Mercator and
reprojected; a census file's 34 pre-2014 county codes fold into the councils through a
curated list). There is no open postcode file (Eircode is licensed), so homes are the
centroids of Tailte Éireann's building footprints between 20 and 1,000 m² (3.3 million of
3.8 million; the median Dublin dwelling footprint is about 70 m²), a Small Area's centroid
is the mean of its home points, and the method difference with the UK's address-based
postcodes is the main caveat on Irish access measures. Sources shared with the UK already
reached Ireland (ESA WorldCover, VIIRS, the OpenStreetMap island extract). Irish sources:
the Census 2022 Small Area Population Statistics (populations and the CSO's six-class
urban/rural classification); the Pobal HP Deprivation Index 2022, published by Electoral
Division and broadcast to its Small Areas, which stands in for the income deprivation
share (the index has no income domain) with its unemployment rates as the employment
context; the CSO's recorded crime by Garda station, spread over the Census 2011 Garda
sub-district of each station in proportion to population, with
the station names that changed since 2011 matched through a curated list and "theft and
related offences" counted as theft in full (benchmarked within Ireland); the EEA's 1 km
interpolated maps of Europe for NO₂ and PM2.5 (sampled at the home points, reprojected to
the European grid), where the UK has Defra's model; the EPA's Round 4 noise contours for
roads, railways, airports and industry, and its radon map (10 km squares, so an area is
wholly in or out of a High Radon Area); Transport for Ireland's GTFS
feed for bus frequency (scored as the connectivity substitute, since Ireland has no
connectivity metric) and the rail and Luas stops; ComReg's gigabit coverage by Electoral
Division (the Small Area layer carries premise counts only); Met Éireann's 1991–2020
1 km grids for the summer maximum and winter minimum temperatures and the annual rainfall,
which stands in for wet days (no rain-day or sunshine grid is published); GP surgeries
(without the out-of-hours services, which open when a practice is closed), dentists and
pharmacies, parks, play spaces and allotments from OpenStreetMap (the HSE
publishes no current lists); charging sites from OpenStreetMap, ESB's network and Open Charge Map; the
National Inventory of Architectural Heritage at regional rating or above, standing in for
the councils' Records of Protected Structures, which have no national open file; and a
curated list of the HSE's 29 emergency departments (three for children only) and 15 injury
units. Schools (no results or inspection grades) and housing (no neighbourhood prices or
property tax) are declared gaps: limited data, outside the Irish overall. Ireland
also lacks road danger (the RSA's collision data is suspended), flood risk (the OPW's maps
are non-commercial), well-run pubs (no hygiene scheme), rail service levels and the health
deprivation share, which is why its themes keep 50–86% of their weight in the table below;
its five no-home Small Areas and the Laytown reporting gap found in the v0.6.0 QA pass are
handled as described in the changelog.
Irish names of divisions and areas come from Tailte Éireann's files, of councils from
the curated list, and of places from OpenStreetMap.

How much of each theme's scored weight a nation can have, counting a substitute against
what it replaces (the coverage gate, `lix validate config`):

| Theme | England | Wales | Scotland | Northern Ireland | Ireland |
|---|---|---|---|---|---|
| Safety | 100% | 100% | 52% | 100% | 86% |
| Environment | 100% | 100% | 100% | 82% | 82% |
| Health services | 100% | 63% | 63% | 63% | 63% |
| Schools | 100% | 67% | 67% | gap | gap |
| Transport | 100% | 100% | 100% | 75% | 58% |
| Amenities | 100% | 100% | 100% | 100% | 78% |
| Housing | 100% | 100% | 100% | 100% | gap |
| Community | 100% | 100% | 100% | 100% | 50% |
| Climate | 100% | 100% | 100% | 100% | 71% |

An area's theme score is the weighted mean of the indicators its nation has, so a thinner
theme is not a lower one (see the offsets under [benchmarks](#benchmarks-the-whole-country-or-the-nation));
a theme a nation declares it cannot cover (`theme_gaps`: schools and childcare in
Northern Ireland, which publishes neither grades nor results; schools and housing in
Ireland) shows as limited data and stays out of that nation's overall. A theme the nation
can have but an area has no data for still counts in the area's coverage, so an area
missing most of its themes fails the gate rather than taking a band from the one or two it
has.

## 7. Known limitations

- **Urban bias in access measures.** Access indicators rise with density, so rural
  areas score lower on health services, transport and amenities. Saturation stops city
  centres piling up points beyond a suburb's level, and schools are judged by the
  nearest, but small villages still sit near the bottom overall (median 3rd–6th
  percentile) because they genuinely lack nearby GPs, shops and buses. Rural
  strengths are under-measured: green space counts public parks and playing fields, not
  open countryside or footpaths, and quiet isn't measured yet. Compare within the same
  urban/rural class for like-for-like rankings, as the DfT advises for its
  connectivity scores.
- **Flood risk** allows for flood defences and leaves out groundwater and sewer
  flooding. In England the counts are addresses rather than homes, so a flood-prone
  high street's shops count alongside its flats, and they miss some newer homes and flats,
  so the true share can be higher. The share at risk from rivers and the sea alone comes
  from another file, which counts some holiday park pitches and rooms in halls as homes:
  in some areas it is the higher of the two. In Scotland the SEPA coastal extent
  touches very few property points, so coastal risk there is under-counted until the
  layer is understood better; surface water dominates the Scottish figures.
- **Crime rates per resident** overstate risk in town centres, where visitors
  outnumber residents.
- **Correlated measures.** Two scored pairs within a theme correlate at or above
  ρ = 0.8 and are kept because they describe different things: income and health
  deprivation (ρ ≈ 0.81), and school choice and nursery access (ρ ≈ 0.80), both of which
  rise with density. The claimant rate tracks income deprivation at ρ ≈ 0.89, bus
  frequency tracks DfT connectivity at ρ ≈ 0.82, and life expectancy tracks health
  deprivation, so those are shown as context rather than scored.
- **Mixed vintages.** Sources range from Census 2021 to data published this month; the
  manifest records each source's version. Northern Ireland's deprivation measure is from
  2017 and its noise contours from 2017.
- **Climate is the 1991–2020 average** on a 1 km grid interpolated from stations: it
  says what a place's weather has been, not what it will be, and smooths local effects
  such as a sheltered valley. The projected count of hot summer days (above 30 °C) is one scenario (2 °C
  of global warming) from one model set, shown as context.
- **Ecological fallacy.** An LSOA's score describes the area, not every home in it.
- **Affluence.** Several measures track affluence; the overall score is not a measure
  of whether an area is "nice", and no indicator uses ethnicity, religion or any other
  protected characteristic.
