# Face-validity review

How well-known places score, against what someone who knows them would expect.
Each place is scored as the neighbourhood (MSOA) its OS Open Names point sits in,
population-weighted, with the default (balanced) weights. Expectations are in
[config/validation_places.yaml](../config/validation_places.yaml); regenerate this
page with `uv run lix qa places`. Checks marked ⚓ also run in `make validate`.

**172 of 172 checks pass** (112 of 112 anchors) across 62 places.

## Scores

| Place | Neighbourhood | Overall | Amenities | Climate | Community | Education | Environment | Health | Housing | Safety | Transport |
|---|---|---|---|---|---|---|---|---|---|---|---|
| Morningside | Morningside West and Craighouse, City of Edinburgh | 72 | 88 | 55 | 87 | 86 | 86 | 100 | 29 | 57 | 50 |
| Niddrie | Niddrie, City of Edinburgh | 53 | 62 | 62 | 7 | 59 | 80 | 100 | 32 | 20 | 56 |
| Bearsden | Kilmardinny West, East Dunbartonshire | 69 | 69 | 33 | 83 | 86 | 85 | 96 | 28 | 74 | 49 |
| Govan | Govan and Linthouse, Glasgow City | 56 | 84 | 41 | 7 | 48 | 77 | 100 | 52 | 11 | 80 |
| Fort William | Fort William South, Highland | 50 | 70 | 14 | 45 | 23 | 79 | 81 | 46 | 50 | 26 |
| Lerwick | Lerwick North, Shetland Islands | 55 | 57 | 20 | 53 | 53 | 67 | 95 | 50 | 48 | 31 |
| St Andrews | St Andrews Central, Fife | 66 | 93 | 69 | 88 | 75 | 78 | 79 | 15 | 52 | 47 |
| Pontcanna | Pontcanna, Cardiff | 76 | 100 | 78 | 80 | 96 | 81 | 100 | 29 | 33 | 86 |
| Rhyl | Rhyl North, Denbighshire | 56 | 81 | 72 | 11 | 27 | 72 | 98 | 62 | 19 | 71 |
| Merthyr Tydfil | Gelli-deg & Town, Merthyr Tydfil | 58 | 72 | 43 | 18 | 57 | 80 | 98 | 60 | 17 | 65 |
| Abergavenny | Abergavenny South & Crucorney, Monmouthshire | 55 | 48 | 70 | 75 | 56 | 82 | 60 | 24 | 39 | 50 |
| Penarth | Penarth, Vale of Glamorgan | 75 | 91 | 82 | 83 | 77 | 90 | 95 | 35 | 51 | 77 |
| Blaenau Ffestiniog | Blaenau Ffestiniog & Trawsfynydd, Gwynedd | 47 | 38 | 24 | 47 | 33 | 68 | 51 | 60 | 53 | 40 |
| Hampstead | Hampstead Town, Camden | 72 | 99 | 87 | 88 | 86 | 67 | 89 | 17 | 29 | 94 |
| Shoreditch | Shoreditch, Hackney | 61 | 100 | 89 | 44 | 90 | 29 | 76 | 28 | 10 | 96 |
| Whitechapel | Spitalfields, Tower Hamlets | 58 | 100 | 88 | 26 | 81 | 34 | 75 | 36 | 8 | 91 |
| Kensington | Kensington Abingdon, Kensington and Chelsea | 70 | 100 | 92 | 91 | 96 | 49 | 76 | 18 | 23 | 93 |
| Manchester | Castlefield & Deansgate, Manchester | 65 | 100 | 62 | 63 | 57 | 46 | 82 | 55 | 19 | 97 |
| Salford | Weaste & Seedley, Salford | 55 | 55 | 64 | 21 | 52 | 64 | 88 | 54 | 30 | 75 |
| Jesmond | South Jesmond & Sandyford, Newcastle upon Tyne | 71 | 98 | 73 | 70 | 70 | 78 | 89 | 46 | 43 | 75 |
| Headingley | Headingley, Leeds | 68 | 97 | 65 | 62 | 61 | 78 | 90 | 49 | 30 | 81 |
| Harrogate | Central Harrogate, North Yorkshire | 68 | 93 | 51 | 67 | 66 | 79 | 90 | 34 | 41 | 82 |
| Winchester | Winchester East, Winchester | 69 | 85 | 83 | 42 | 79 | 85 | 94 | 41 | 45 | 78 |
| St Albans | St Albans Central, St Albans | 72 | 98 | 84 | 73 | 94 | 74 | 79 | 30 | 27 | 92 |
| Royal Sutton Coldfield | Sutton Coldfield South & Central, Birmingham | 69 | 78 | 74 | 62 | 81 | 74 | 85 | 44 | 41 | 80 |
| Cambridge | Central & West Cambridge, Cambridge | 70 | 90 | 79 | 95 | 84 | 79 | 87 | 13 | 33 | 77 |
| Chipping Campden | Willersey, Chipping Campden & Blockley, Cotswold | 53 | 24 | 76 | 78 | 45 | 73 | 59 | 29 | 59 | 42 |
| Holsworthy | Holsworthy, Bradworthy & Welcombe, Torridge | 48 | 30 | 62 | 53 | 24 | 80 | 52 | 34 | 76 | 27 |
| Sidmouth | Sidmouth Town, East Devon | 64 | 71 | 88 | 78 | 40 | 84 | 81 | 26 | 69 | 54 |
| Jaywick Sands | Tendring 018A (Jaywick & St Osyth), Tendring | 44 | 35 | 99 | 0 | 27 | 59 | 63 | 67 | 20 | 55 |
| Blackpool | North Shore, Blackpool | 54 | 83 | 68 | 5 | 29 | 74 | 86 | 60 | 7 | 81 |
| Middlesbrough | Middlesbrough Central, Middlesbrough | 56 | 84 | 70 | 8 | 46 | 64 | 85 | 66 | 7 | 79 |
| Burnley | Central Burnley & Daneshouse, Burnley | 51 | 57 | 37 | 8 | 41 | 79 | 64 | 60 | 33 | 75 |
| Goole | Goole East, East Riding of Yorkshire | 59 | 77 | 75 | 30 | 52 | 62 | 63 | 68 | 44 | 69 |
| Spalding | Spalding North, South Holland | 67 | 70 | 81 | 59 | 62 | 76 | 60 | 76 | 56 | 68 |
| Wisbech | Wisbech South & Peckover, Fenland | 55 | 67 | 78 | 25 | 43 | 71 | 62 | 65 | 27 | 67 |
| Hounslow West | Heston Central & Lampton West, Hounslow | 61 | 71 | 95 | 49 | 88 | 50 | 74 | 34 | 31 | 75 |
| Milton Keynes | Central Milton Keynes & Newlands, Milton Keynes | 63 | 85 | 79 | 29 | 50 | 83 | 81 | 74 | 18 | 80 |
| Clifton | Clifton East, Bristol, City of | 71 | 100 | 84 | 90 | 82 | 70 | 88 | 18 | 37 | 81 |
| Bexhill-on-Sea | Bexhill Central, Rother | 63 | 99 | 96 | 25 | 57 | 71 | 71 | 51 | 31 | 80 |
| Ronkswood | Worcester 010D (Ronkswood & Nunnery Wood), Worcester | 62 | 58 | 79 | 36 | 55 | 79 | 84 | 65 | 40 | 74 |
| Harper Green | Bolton 029D (Harper Green), Bolton | 56 | 42 | 45 | 35 | 56 | 74 | 80 | 63 | 26 | 73 |
| Heath | Cardiff 018B (Heath), Cardiff | 66 | 78 | 77 | 55 | 75 | 87 | 100 | 32 | 15 | 76 |
| Bognor Regis | Bognor Regis Central, Arun | 62 | 93 | 97 | 23 | 53 | 79 | 84 | 58 | 17 | 74 |
| Penzance | Penzance Quay, Cornwall | 58 | 92 | 77 | 23 | 34 | 85 | 71 | 41 | 33 | 76 |
| Hounslow | Hounslow High Street, Hounslow | 63 | 91 | 96 | 47 | 80 | 51 | 75 | 42 | 19 | 80 |
| Upper Malone | Balmoral L, Belfast | 60 | 33 | 43 | 98 | – | 77 | 93 | 8 | 53 | 66 |
| Shankill | Court K, Belfast | 59 | 86 | 48 | 5 | – | 59 | 100 | 69 | 8 | 90 |
| Holywood | Holywood and Clandeboye H, Ards and North Down | 61 | 58 | 53 | 70 | – | 65 | 100 | 30 | 29 | 81 |
| Enniskillen | Enniskillen E, Fermanagh and Omagh | 57 | 85 | 33 | 13 | – | 74 | 100 | 60 | 9 | 67 |
| Lurgan | Lurgan K, Armagh City, Banbridge and Craigavon | 58 | 63 | 49 | 18 | – | 64 | 97 | 79 | 7 | 85 |
| Antrim | Antrim G, Antrim and Newtownabbey | 72 | 86 | 47 | 68 | – | 80 | 100 | 92 | 16 | 74 |
| Cavan | Cavan Urban, Cavan | 63 | 92 | 65 | 2 | – | 84 | 100 | – | 31 | 65 |
| Creggan | The Moor D, Derry City and Strabane | 57 | 55 | 23 | 3 | – | 84 | 100 | 47 | 40 | 86 |
| Portrush | Causeway B, Causeway Coast and Glens | 53 | 71 | 37 | 33 | – | 78 | 93 | 28 | 11 | 62 |
| Ranelagh | Rathmines East D, Dublin City | 82 | 100 | 90 | 99 | – | 66 | 100 | – | 22 | 99 |
| Bettystown | St. Mary's, Meath | 67 | 40 | 87 | 78 | – | 70 | 72 | – | 74 | 57 |
| Ballymun | Ballymun D, Dublin City | 62 | 81 | 87 | 1 | – | 65 | 100 | – | 17 | 97 |
| Clifden | Clifden, Galway County | 50 | 65 | 45 | 26 | – | 77 | 35 | – | 56 | 46 |
| Kilkenny | Kilkenny No. 2 Urban, Kilkenny | 69 | 98 | 82 | 40 | – | 67 | 100 | – | 29 | 73 |
| Dalkey | Dalkey-Bullock, Dún Laoghaire-Rathdown | 77 | 89 | 88 | 89 | – | 78 | 90 | – | 45 | 67 |
| Letterkenny | Letterkenny Urban, Donegal | 61 | 97 | 53 | 19 | – | 73 | 100 | – | 29 | 49 |

## Observations

- **The Environment Agency's flood release of 3 November 2026 (data-2026-11.1).** The new edition lowers the share of addresses at high or medium risk around the Wash and in south Essex and leaves the rest of England where it was. South Holland's small areas average 15% where they averaged 39%, Fenland's 14% (25%), Rochford's 8% (18%) and King's Lynn and West Norfolk's 4% (13%); Thurrock (39%), Sefton (29%) and Goole (92%) did not move. Spalding North went from 73% to 2% while Spalding East stayed at 90%, so the flood anchor is now Goole. Across England 353 small areas fell by ten points or more and 119 rose by as much.
- **Tree cover against Forest Research's canopy survey (v0.3.2).** The LSOA values, averaged over the postcodes of each English urban ward whose code still matches, correlate with Forest Research's point-sampled ward canopy cover at r = 0.72 (Spearman 0.70, 1,444 wards). The level is about twice theirs (mean 30% against 16%), as a 10m cell counts as tree cover when trees dominate it, so the thresholds (5% poor, 40% good) are on this scale and the indicator says "tree cover", not canopy.
- **Ireland joins the index (v0.6.0).** The 18,919 Small Areas are scored on the shared sources where they exist (air from the EEA's European maps, OpenStreetMap, climate from Met Éireann) and within Ireland for Pobal deprivation, Garda crime and ComReg broadband. Schools and housing are declared gaps and homes are building footprints rather than postcodes, so the Irish anchors test community, access and safety: Clifden reads 50 km from an A&E (the search cap) and Letterkenny's nearest station is Derry's. Its headline percentile compares within Ireland (v0.6.1), and Bettystown checks that a Garda station that stopped reporting borrows a neighbour's counts rather than reading as crime-free.
- **Northern Ireland joins the index (v0.5.0).** The 850 Super Data Zones are scored on the same indicators where the data are the same (air, broadband, OpenStreetMap, climate) and within Northern Ireland for crime, the NIMDM 2017 deprivation measure, the ward house prices and domestic rates. Schools are a declared gap (no grades or results are published) and flood risk is not available (the maps are licensed), so the Northern Irish anchors test prices, deprivation, air and access rather than schools or flooding.
- **Scotland joins the index (v0.4.0).** The 7,392 Data Zones are scored on the shared sources where they exist and within Scotland for SIMD deprivation, its crime domain (standing in for the four police.uk measures), Registers of Scotland prices and council tax; a secondary's quality is its leavers' tariff within Scotland and primaries count as present but ungraded, so safety keeps 52% of its weight and schools 67%.
- **Wales joins the index (v0.3.0).** Welsh neighbourhoods are scored on the same indicators where the data are the same (distances, air, broadband, OpenStreetMap) and within Wales where they are not (crime, WIMD deprivation, prices, council tax). Theme scores are not built from identical parts in both nations: health in Wales lacks GP capacity and ratings (the Welsh median is higher), and education in Wales rests on each council's exam results and OpenStreetMap nurseries (the Welsh median is lower). Welsh users should read the within-nation percentiles; the gaps are listed in each profile as "not available in Wales".
- **Density no longer piles up points (changed 8 Oct 2026).** Access measures now saturate at a typical suburb's level (fewer cafés, pubs and venues needed for full marks; DfT connectivity full at 75). Middlesbrough Central fell from 62 to 61 and Winchester East rose from 67 to 71, and larger rural areas moved from the 19th to the 34th percentile. Small villages still sit near the bottom (median 3rd–6th percentile): they genuinely lack nearby GPs, shops and buses, which the balanced preset weighs heavily; "compare like with like" ranks them against other villages.
- **Schools are judged by the quality of the nearest, not their number (changed 8 Oct 2026).** Each home gets the quality of its three nearest state schools (Ofsted 60%, results 40%), plus a small "choice" indicator. Education rose in Sidmouth (19 → 40) and Chipping Campden (17 → 41) and fell in Blackpool (63 → 29) and Middlesbrough (80 → 49), where nearby schools are many but weaker.
- **Place points aren't always the part people mean.** OS Open Names puts "Jaywick" in a Clacton West LSOA, not the Jaywick Sands plotlands (England's most deprived LSOA), so a place search shows the neighbourhood around the named point.

## Checks

**Morningside** (Morningside West and Craighouse). Affluent south Edinburgh, cafés, Bruntsfield Links, good schools, expensive. Flags: broadcast_lad, broadcast_msoa, imputed, not_available.

- ✅ amenities score ≥ 50: 88.0 ⚓
- ✅ community score ≥ 60: 86.9 ⚓
- ✅ housing score ≤ 50: 29.5

**Niddrie** (Niddrie). Among Edinburgh's most deprived neighbourhoods: homes well under the city's prices, many in poor condition. Flags: broadcast_lad, broadcast_msoa, imputed, low_n, not_available.

- ✅ community score ≤ 35: 6.5 ⚓
- ✅ house_price ≤ 240,000: 214,004.3 ⚓
- ✅ housing_condition ≥ 75: 86.0
- ✅ flag not_available: aircraft_noise, bus_access, care_homes, claimant_rate, connectivity_cycling, connectivity_overall, connectivity_public_transport, connectivity_walking, council_tax_typical, crime_asb, crime_burglary, crime_damage_disorder, crime_theft, crime_violence, domestic_rates, gp_quality, household_income, iod_outdoors, leisure_facilities, life_expectancy, lower_band_homes, new_builds, patients_per_gp, period_homes, persons_per_room, pobal_deprivation, price_to_income, primary_results, primary_school_quality, private_rent, rainfall_total, rent_to_income, road_rail_noise, secondary_results, storm_overflow_spills, swimming_pool_distance ⚓

**Bearsden** (Kilmardinny West). Prosperous suburb north of Glasgow, low crime, strong schools. Flags: broadcast_lad, broadcast_msoa, imputed, not_available.

- ✅ community score ≥ 60: 83.4 ⚓
- ✅ safety score ≥ 55: 73.8 ⚓

**Govan** (Govan and Linthouse). Deprived inner Glasgow by the Clyde; the subway and the hospital nearby. Flags: broadcast_lad, broadcast_msoa, imputed, not_available.

- ✅ community score ≤ 35: 7.4 ⚓
- ✅ hospital_ae_distance ≤ 3,000: 1,168.8 ⚓

**Fort William** (Fort William South). Highland town under Ben Nevis: clean air, trees, a small hospital with an A&E. Flags: broadcast_lad, broadcast_msoa, imputed, not_available.

- ✅ hilliness ≥ 9: 13.0
- ✅ river_status ≥ 3.5: 4.0 ⚓
- ✅ wet_days ≥ 200: 214.8 ⚓
- ✅ environment score ≥ 50: 78.8 ⚓
- ✅ hospital_ae_distance ≤ 5,000: 951.8 ⚓

**Lerwick** (Lerwick North). Remote island capital: no railway anywhere near, clean air, its own A&E. Flags: broadcast_lad, broadcast_msoa, capped, imputed, not_available.

- ✅ summer_warmth ≤ 15: 14.2 ⚓
- ✅ station_distance ≥ 40,000: 50,000.0 ⚓
- ✅ hospital_ae_distance ≤ 5,000: 963.3 ⚓
- ✅ coast_distance ≤ 2: 0.3 ⚓
- ✅ environment score ≥ 50: 67.4

**St Andrews** (St Andrews Central). University town, cafés and pubs, a well-off population. Flags: broadcast_lad, broadcast_msoa, imputed, not_available.

- ✅ amenities score ≥ 60: 93.1 ⚓
- ✅ community score ≥ 55: 87.8 ⚓

**Pontcanna** (Pontcanna). Affluent inner Cardiff, cafés and parks, expensive. Flags: broadcast_lad, broadcast_msoa, imputed, not_available.

- ✅ amenities score ≥ 80: 99.9 ⚓
- ✅ community score ≥ 60: 79.8 ⚓
- ✅ housing score ≤ 45: 29.0
- ✅ income_deprivation ≥ 0.02: 0.1 ⚓
- ✅ income_deprivation ≤ 0.25: 0.1 ⚓
- ✅ everyday_services ≥ 80: 100.0 ⚓

**Rhyl** (Rhyl North). Seaside town with some of Wales's most deprived neighbourhoods; cheap homes. Flags: broadcast_lad, broadcast_msoa, imputed, not_available.

- ✅ community score ≤ 25: 11.1 ⚓
- ✅ housing score ≥ 50: 61.8 ⚓
- ✅ flag broadcast_lad: council_tax, private_rent, secondary_school_quality ⚓
- ✅ flag not_available: access_deprivation, aircraft_noise, bus_access, care_homes, domestic_rates, gp_list_size, gp_quality, leisure_facilities, life_expectancy, patients_per_gp, persons_per_room, pobal_deprivation, primary_results, primary_school_quality, rainfall_total, recorded_crime, secondary_results, storm_overflow_spills, swimming_pool_distance ⚓

**Merthyr Tydfil** (Gelli-deg & Town). Valleys town, high deprivation, cheap homes. Flags: broadcast_lad, broadcast_msoa, imputed, not_available.

- ✅ protected_nature ≥ 80: 140.5 ⚓
- ✅ elevation ≥ 150: 207.9
- ✅ community score ≤ 30: 18.0 ⚓
- ✅ housing score ≥ 50: 60.1

**Abergavenny** (Abergavenny South & Crucorney). Prosperous market town. Flags: broadcast_lad, broadcast_msoa, imputed, not_available.

- ✅ community score ≥ 60: 75.3 ⚓

**Penarth** (Penarth). Affluent seaside suburb of Cardiff. Flags: broadcast_lad, broadcast_msoa, imputed, not_available.

- ✅ community score ≥ 55: 83.1
- ✅ housing score ≤ 50: 34.8

**Blaenau Ffestiniog** (Blaenau Ffestiniog & Trawsfynydd). Remote slate town, cheap but with few amenities. Flags: broadcast_lad, broadcast_msoa, imputed, not_available.

- ✅ hilliness ≥ 12: 18.5 ⚓
- ✅ elevation ≥ 150: 201.0 ⚓
- ✅ housing score ≥ 50: 60.0 ⚓
- ✅ amenities score ≤ 50: 37.6

**Hampstead** (Hampstead Town). Affluent, expensive, well connected. Flags: broadcast_lad, broadcast_msoa, not_available.

- ✅ housing score ≤ 30: 16.6 ⚓
- ✅ transport score ≥ 75: 94.0 ⚓
- ✅ overall score ≥ 55: 72.0
- ✅ tree_canopy ≥ 30: 55.5 ⚓

**Shoreditch** (Shoreditch). Nightlife hub with high crime per resident and expensive homes. Flags: broadcast_lad, broadcast_msoa, not_available.

- ✅ protected_nature ≤ 5: 0.0
- ✅ amenities score ≥ 80: 100.0 ⚓
- ✅ safety score ≤ 30: 10.0 ⚓
- ✅ transport score ≥ 85: 96.4
- ✅ noise_exposure ≥ 40: 60.0 ⚓
- ✅ light_pollution ≥ 50: 83.0 ⚓

**Whitechapel** (Spitalfields). Dense, central, high income deprivation. Flags: broadcast_lad, broadcast_msoa, not_available.

- ✅ street_connectivity ≥ 450: 585.0 ⚓
- ✅ sealed_surface ≥ 75: 89.3 ⚓
- ✅ transport score ≥ 85: 90.6 ⚓
- ✅ community score ≤ 40: 25.7

**Kensington** (Kensington Abingdon). Among the most expensive places in England. Flags: broadcast_lad, broadcast_msoa, not_available.

- ✅ housing score ≤ 25: 17.9 ⚓
- ✅ amenities score ≥ 70: 100.0

**Manchester** (Castlefield & Deansgate). City centre; Greater Manchester crime is estimated (no police.uk data). Flags: broadcast_lad, broadcast_msoa, imputed, not_available.

- ✅ cycle_infrastructure ≥ 4: 6.0 ⚓
- ✅ storm_overflow_spills ≥ 500: 596.6
- ✅ flag imputed: crime_asb, crime_burglary, crime_damage_disorder, crime_theft, crime_violence ⚓
- ✅ safety score ≤ 25: 18.7 ⚓
- ✅ transport score ≥ 85: 97.0
- ✅ noise_exposure ≥ 50: 72.9 ⚓

**Salford** (Weaste & Seedley). Greater Manchester, so crime is estimated. Flags: broadcast_lad, broadcast_msoa, imputed, not_available.

- ✅ flag imputed: crime_asb, crime_burglary, crime_damage_disorder, crime_theft, crime_violence ⚓

**Jesmond** (South Jesmond & Sandyford). Popular inner suburb with bars and restaurants. Flags: broadcast_lad, broadcast_msoa, not_available.

- ✅ amenities score ≥ 70: 98.2
- ✅ overall score ≥ 50: 71.2

**Headingley** (Headingley). Student suburb: lively, but high burglary and theft. Flags: broadcast_lad, broadcast_msoa, low_n, not_available.

- ✅ amenities score ≥ 70: 97.2
- ✅ safety score ≤ 45: 29.6

**Harrogate** (Central Harrogate). Affluent spa town. Flags: broadcast_lad, broadcast_msoa, not_available.

- ✅ overall score ≥ 55: 68.0 ⚓
- ✅ community score ≥ 60: 66.7

**Winchester** (Winchester East). Affluent cathedral city with strong schools. Flags: broadcast_lad, broadcast_msoa, not_available.

- ✅ protected_nature ≥ 60: 108.8
- ✅ overall score ≥ 55: 69.4
- ✅ education score ≥ 55: 78.6

**St Albans** (St Albans Central). London commuter city, expensive. Flags: broadcast_lad, broadcast_msoa, not_available.

- ✅ storm_overflow_spills ≤ 50: 0.0
- ✅ housing score ≤ 35: 29.7 ⚓
- ✅ community score ≥ 65: 73.1

**Royal Sutton Coldfield** (Sutton Coldfield South & Central). Affluent suburb of Birmingham. Flags: broadcast_lad, broadcast_msoa, not_available.

- ✅ community score ≥ 55: 62.2
- ✅ overall score ≥ 50: 68.5
- ✅ coast_distance ≥ 70: 80.0 ⚓

**Cambridge** (Central & West Cambridge). Expensive university city, cycling and rail. Flags: broadcast_lad, broadcast_msoa, low_n, not_available.

- ✅ cycle_infrastructure ≥ 3: 3.5
- ✅ bathing_water_class ≤ 1.5: 1.0 ⚓
- ✅ housing score ≤ 30: 13.4 ⚓
- ✅ gigabit_broadband ≥ 80: 87.1

**Chipping Campden** (Willersey, Chipping Campden & Blockley). Cotswolds market town: green, remote from rail. Flags: broadcast_lad, broadcast_msoa, not_available.

- ✅ street_connectivity ≤ 100: 37.5 ⚓
- ✅ cycle_infrastructure ≤ 0.5: 0.1
- ✅ sealed_surface ≤ 20: 9.3
- ✅ bathing_water_distance ≥ 30: 44.5
- ✅ transport score ≤ 55: 42.1 ⚓
- ✅ station_distance ≥ 5,000: 5,473.1 ⚓
- ✅ no2 ≤ 8: 3.7

**Holsworthy** (Holsworthy, Bradworthy & Welcombe). Remote north Devon town: no railway, patchy broadband. Flags: broadcast_lad, broadcast_msoa, not_available.

- ✅ station_distance ≥ 15,000: 26,209.3 ⚓
- ✅ transport score ≤ 35: 26.7 ⚓
- ✅ gigabit_broadband ≤ 85: 44.5
- ✅ light_pollution ≤ 3: 0.7 ⚓

**Sidmouth** (Sidmouth Town). Seaside retirement town. Flags: broadcast_lad, broadcast_msoa, not_available.

- ✅ bathing_water_class ≥ 3.5: 4.0
- ✅ bathing_water_distance ≤ 3: 1.1 ⚓
- ✅ aged_65_plus ≥ 35: 50.3 ⚓
- ✅ no2 ≤ 8: 3.7

**Jaywick Sands** (Tendring 018A (Jaywick & St Osyth)). Among the most deprived neighbourhoods in England, with cheap homes. Flags: broadcast_lad, broadcast_msoa, not_available.

- ✅ elevation ≤ 10: 2.9
- ✅ community score ≤ 15: 0.2 ⚓
- ✅ housing score ≥ 60: 67.3

**Blackpool** (North Shore). Deprived seaside town centre. Flags: broadcast_lad, broadcast_msoa, not_available.

- ✅ community score ≤ 15: 5.3 ⚓
- ✅ housing score ≥ 50: 59.5
- ✅ tree_canopy ≤ 8: 2.5 ⚓

**Middlesbrough** (Middlesbrough Central). Post-industrial town centre with high deprivation. Flags: broadcast_lad, broadcast_msoa, low_n, not_available.

- ✅ community score ≤ 20: 8.0 ⚓

**Burnley** (Central Burnley & Daneshouse). Among the cheapest homes in England. Flags: broadcast_lad, broadcast_msoa, not_available.

- ✅ house_price ≤ 150,000: 92,577.3 ⚓
- ✅ housing score ≥ 55: 60.3

**Goole** (Goole East). Port town on the tidal Ouse, almost all of it in an area at risk from rivers and the sea. Flags: broadcast_lad, broadcast_msoa, not_available.

- ✅ hilliness ≤ 1.5: 1.0
- ✅ flood_risk ≥ 25: 92.5 ⚓

**Spalding** (Spalding North). Fenland town behind the Welland's defences. Flags: broadcast_lad, broadcast_msoa, not_available.

- ✅ hilliness ≤ 1.5: 0.6

**Wisbech** (Wisbech South & Peckover). Fenland town on the tidal Nene. Flags: broadcast_lad, broadcast_msoa, not_available.

- ✅ hilliness ≤ 1.5: 0.8
- ✅ elevation ≤ 10: 3.5 ⚓
- ✅ flood_risk ≥ 10: 29.8
- ✅ everyday_services ≤ 90: 86.0
- ✅ night_noise ≤ 15: 10.0 ⚓

**Hounslow West** (Heston Central & Lampton West). Under the final approach to Heathrow's northern runway, with the A4 and M4 beside it: aircraft by day, aircraft and road at night. Flags: broadcast_lad, broadcast_msoa, low_n, not_available.

- ✅ aircraft_noise ≥ 50: 98.0 ⚓
- ✅ night_noise ≥ 30: 91.4 ⚓

**Milton Keynes** (Central Milton Keynes & Newlands). New town: almost no homes from before 1919; grid roads kept away from homes. Flags: broadcast_lad, broadcast_msoa, low_n, not_available.

- ✅ cycle_infrastructure ≥ 4: 5.7
- ✅ bathing_water_distance ≥ 30: 47.3
- ✅ period_homes ≤ 5: 0.0 ⚓
- ✅ noise_exposure ≤ 10: 2.6 ⚓

**Clifton** (Clifton East). Affluent inner suburb of Bristol, expensive, lots nearby. Flags: broadcast_lad, broadcast_msoa, not_available.

- ✅ storm_overflow_spills ≥ 500: 890.2 ⚓
- ✅ amenities score ≥ 70: 100.0
- ✅ housing score ≤ 40: 17.8

**Bexhill-on-Sea** (Bexhill Central). Older seaside town. Flags: broadcast_lad, broadcast_msoa, not_available.

- ✅ aged_65_plus ≥ 30: 30.6

**Ronkswood** (Worcester 010D (Ronkswood & Nunnery Wood)). The part of Worcester around Worcestershire Royal Hospital and its A&E. Flags: broadcast_lad, broadcast_msoa, not_available.

- ✅ hospital_ae_distance ≤ 3,000: 1,155.5 ⚓

**Harper Green** (Bolton 029D (Harper Green)). Farnworth's edge of Bolton, around the Royal Bolton Hospital and its A&E. Flags: broadcast_lad, broadcast_msoa, imputed, not_available.

- ✅ hospital_ae_distance ≤ 3,000: 441.3 ⚓

**Heath** (Cardiff 018B (Heath)). The part of Cardiff around the University Hospital of Wales and its A&E. Flags: broadcast_lad, broadcast_msoa, imputed, not_available.

- ✅ hospital_ae_distance ≤ 3,000: 580.8 ⚓

**Bognor Regis** (Bognor Regis Central). The sunniest stretch of the English coast, by the Met Office's long-term averages. Flags: broadcast_lad, broadcast_msoa, not_available.

- ✅ sunshine ≥ 1,700: 1,896.5 ⚓
- ✅ climate score ≥ 60: 97.4 ⚓

**Penzance** (Penzance Quay). Far south-west: mild winters, few frosts, rarely any snow. Flags: broadcast_lad, broadcast_msoa, not_available.

- ✅ winter_mildness ≥ 3: 5.4 ⚓
- ✅ snow_days ≤ 3: 0.7

**Hounslow** (Hounslow High Street). Under Heathrow's approach: most homes inside the 55 dB Lden aircraft contour. Flags: broadcast_lad, broadcast_msoa, low_n, not_available.

- ✅ aircraft_noise ≥ 50: 98.1 ⚓

**Upper Malone** (Balmoral L). South Belfast's leafy, affluent quarter beyond Queen's: high prices, low deprivation. Flags: broadcast_msoa, not_available.

- ✅ community score ≥ 60: 97.7 ⚓
- ✅ house_price ≥ 250,000: 310,000.0 ⚓

**Shankill** (Court K). Inner west Belfast, among the most deprived areas in Northern Ireland. Flags: broadcast_msoa, not_available.

- ✅ community score ≤ 35: 4.9 ⚓
- ✅ house_price ≤ 160,000: 121,000.0 ⚓

**Holywood** (Holywood and Clandeboye H). Prosperous commuter town on Belfast Lough with its own station. Flags: broadcast_msoa, not_available.

- ✅ community score ≥ 60: 70.4 ⚓
- ✅ station_distance ≤ 2,000: 371.7 ⚓

**Enniskillen** (Enniskillen E). Lakeland county town with the South West Acute Hospital and no railway; Lough Erne is no coast. Flags: broadcast_msoa, capped, not_available.

- ✅ hospital_ae_distance ≤ 5,000: 2,336.9 ⚓
- ✅ station_distance ≥ 40,000: 50,000.0 ⚓
- ✅ coast_distance ≥ 30: 39.9 ⚓

**Lurgan** (Lurgan K). On Lough Neagh's southern shore, 30 km from the sea: the lough is a hole in the outline, and no coast. Flags: broadcast_msoa, not_available.

- ✅ coast_distance ≥ 25: 30.8 ⚓

**Antrim** (Antrim G). Lough Neagh's north-eastern corner, 20 km from Belfast Lough. Flags: broadcast_msoa, not_available.

- ✅ coast_distance ≥ 15: 20.9 ⚓

**Cavan** (Cavan Urban). Landlocked border county town among the Erne loughs: the border through the water is no coast. Flags: broadcast_msoa, not_available.

- ✅ coast_distance ≥ 45: 61.3 ⚓

**Creggan** (The Moor D). Large estate above Derry's Bogside, long among the most deprived areas. Flags: broadcast_lad, broadcast_msoa, not_available.

- ✅ community score ≤ 35: 3.0 ⚓

**Portrush** (Causeway B). North coast resort: clean air, the sea, a station. Flags: broadcast_msoa, not_available.

- ✅ no2 ≤ 10: 2.9 ⚓
- ✅ station_distance ≤ 2,000: 439.8

**Ranelagh** (Rathmines East D). Dublin 6's affluent Victorian suburb: a Luas stop, buses, everything on foot. Flags: broadcast_msoa, not_available.

- ✅ community score ≥ 80: 99.1 ⚓
- ✅ station_distance ≤ 1,000: 239.1 ⚓
- ✅ gp_distance ≤ 500: 168.1
- ✅ leisure ≥ 0.2: 1.0 ⚓
- ✅ everyday_services ≥ 90: 100.0 ⚓

**Bettystown** (St. Mary's). A commuter coast north of Dublin whose Garda station stopped reporting in 2025: its crime must come from a neighbouring station, not read as zero (#143). Flags: broadcast_msoa, not_available.

- ✅ crime_violence ≥ 0.5: 2.4 ⚓
- ✅ safety score ≤ 97: 73.6 ⚓

**Ballymun** (Ballymun D). North Dublin's regenerated tower-block estate, long among the most deprived areas. Flags: broadcast_msoa, not_available.

- ✅ community score ≤ 20: 0.8 ⚓
- ✅ bus_access ≥ 5: 15.0

**Clifden** (Clifden). Connemara's market town at the edge of the island: no railway, Galway's A&E 80 km away. Flags: broadcast_msoa, capped, not_available.

- ✅ street_connectivity ≤ 100: 33.3
- ✅ river_status ≥ 3.5: 4.0
- ✅ hospital_ae_distance ≥ 40,000: 50,000.0 ⚓
- ✅ station_distance ≥ 40,000: 48,364.5 ⚓
- ✅ rainfall_total ≥ 1,200: 1,463.9

**Kilkenny** (Kilkenny No. 2 Urban). Medieval city with its station and St Luke's General Hospital. Flags: broadcast_msoa, not_available.

- ✅ hospital_ae_distance ≤ 4,000: 1,722.0 ⚓
- ✅ station_distance ≤ 2,000: 624.3 ⚓

**Dalkey** (Dalkey-Bullock). Affluent coastal village on the DART, wooded hills above Killiney Bay. Flags: broadcast_msoa, not_available.

- ✅ community score ≥ 75: 89.3 ⚓
- ✅ station_distance ≤ 1,500: 684.3 ⚓
- ✅ tree_canopy ≥ 30: 45.8

**Letterkenny** (Letterkenny Urban). Donegal's largest town with the county's hospital; no railway in the county, the nearest station across the border in Derry. Flags: broadcast_msoa, not_available.

- ✅ hospital_ae_distance ≤ 3,000: 1,084.5 ⚓
- ✅ station_distance ≥ 20,000: 27,623.4 ⚓
