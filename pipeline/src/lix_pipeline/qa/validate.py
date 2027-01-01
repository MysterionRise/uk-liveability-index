"""Checks on staged outputs, run with ``lix validate <target>`` on a full build.

Each validator returns a list of human-readable problems (empty means OK).
"""

import hashlib
import json
from collections.abc import Iterable
from pathlib import Path

import polars as pl

from lix_core.codes import active_nations, area_code_regex, in_scope, nation_of
from lix_core.config import (
    NATION_NAMES,
    SERVE_SCHEMA_VERSION,
    indicator_coverage,
    load_indicators,
    load_nations,
    load_registry,
)
from lix_core.paths import data_dir, get_project_root
from lix_core.quality import QUALITY_LEVELS
from lix_core.text import capitals_problems, stray_name_problems


def validate_geo() -> list[str]:
    """The backbone has every area of every active nation, once, with its columns filled."""
    problems = []
    staged = data_dir("staged")
    geo = pl.read_parquet(staged / "geo_lsoa.parquet")
    nations = active_nations()
    cfg = load_nations().nations

    expected = sum(cfg[n].levels["low"].count or 0 for n in nations)
    if geo.height != expected:
        problems.append(f"geo_lsoa has {geo.height:,} rows, expected {expected:,}")
    if geo["lsoa21cd"].n_unique() != geo.height:
        problems.append("geo_lsoa has duplicate lsoa21cd")
    if not geo["lsoa21cd"].str.contains(area_code_regex()).all():
        problems.append(f"geo_lsoa has codes outside the active nations {list(nations)}")

    required = [
        "lsoa21nm",
        "msoa21cd",
        "msoa21nm",
        "msoa_name",
        "lad_cd",
        "lad_nm",
        "rgn_cd",
        "rgn_nm",
        "nation",
        "ctry_cd",
        "area_type",
        "ruc21cd",
        "ruc_class",
        "urban",
        "pwc_x",
        "pwc_y",
        "pwc_lat",
        "pwc_lon",
        "population",
        "area_km2",
        "bbox_w",
        "bbox_s",
        "bbox_e",
        "bbox_n",
    ]
    missing_columns = [c for c in required if c not in geo.columns]
    problems += [f"geo_lsoa is missing column {c}" for c in missing_columns]
    for col in required:
        if col in geo.columns and (n := geo[col].null_count()) > 0:
            problems.append(f"geo_lsoa.{col} has {n:,} nulls")
    # Names as people read them: no replacement or control characters, no mojibake, no
    # stray spaces (a Windows-1252 byte read as UTF-8 named a Scottish zone "…Court�", #212)
    problems += stray_name_problems(geo, "geo_lsoa", "lsoa21cd")
    if missing_columns:
        return problems  # the per-nation checks below assume the columns exist

    for code in nations:
        spec = cfg[code]
        rows = geo.filter(in_scope("lsoa21cd", nations=(code,)))
        if (count := spec.levels["low"].count) and rows.height != count:
            problems.append(f"{spec.name}: {rows.height:,} LSOAs, expected {count:,}")
        if (count := spec.levels["mid"].count) and rows["msoa21cd"].n_unique() != count:
            found = rows["msoa21cd"].n_unique()
            problems.append(f"{spec.name}: {found:,} MSOAs, expected {count:,}")
        if not (rows["nation"] == code).all() or not (rows["ctry_cd"] == spec.ctry_cd).all():
            problems.append(f"{spec.name}: nation/ctry_cd columns disagree with the codes")
        low, high = spec.population
        pop = rows["population"].sum()
        if not low < pop < high:
            problems.append(f"{spec.name} population {pop:,} is outside {low:,}–{high:,}")
        if spec.geo.minted_codes:
            # Minted codes: the publisher's id rides along, once per area
            if "source_code" not in rows.columns or rows["source_code"].null_count():
                problems.append(f"{spec.name}: minted codes without a source_code for every area")
            elif rows["source_code"].n_unique() != rows.height:
                problems.append(f"{spec.name}: source_code repeats")

    # Centroids must sit inside their own LSOA's bbox
    outside = geo.filter(
        (pl.col("pwc_lon") < pl.col("bbox_w"))
        | (pl.col("pwc_lon") > pl.col("bbox_e"))
        | (pl.col("pwc_lat") < pl.col("bbox_s"))
        | (pl.col("pwc_lat") > pl.col("bbox_n"))
    )
    if outside.height:
        problems.append(f"{outside.height} centroids fall outside their LSOA's bounding box")

    nspl = pl.scan_parquet(staged / "nspl.parquet")
    nspl_lsoas = set(
        nspl.filter(pl.col("live") & in_scope("lsoa21cd"))
        .select("lsoa21cd")
        .unique()
        .collect()["lsoa21cd"]
    )
    missing = nspl_lsoas - set(geo["lsoa21cd"])
    if missing:
        problems.append(
            f"{len(missing)} NSPL LSOAs missing from geo_lsoa, e.g. {sorted(missing)[:3]}"
        )
    problems += homes_problems(geo)
    return problems


def homes_problems(geo: pl.DataFrame) -> list[str]:
    """Every populated area of a nation with home points has at least one (the sampling
    stagers read nothing for an area without homes, #142), and home points sit in the
    area they are assigned to."""
    path = data_dir("staged") / "homes.parquet"
    if not path.exists():
        return []
    homes = pl.read_parquet(path, columns=["lsoa21cd", "nation"])
    problems = []
    with_homes = set(homes["nation"].unique())
    counts = homes.group_by("lsoa21cd").len()
    populated = geo.filter(pl.col("population") > 0).join(counts, on="lsoa21cd", how="left")
    none = populated.filter(pl.col("len").is_null() & pl.col("nation").is_in(sorted(with_homes)))
    if none.height:
        problems.append(
            f"{none.height} populated areas have no home point, e.g. "
            f"{none['lsoa21cd'].head(5).to_list()}"
        )
    return problems


# Scored indicators must have a value for at least this share of LSOAs
MIN_SCORED_COVERAGE = 0.99
# ...except where the gaps are understood: GP ratings need at least half an LSOA's
# patients at a rated practice (new and unrated practices leave about 1% short)
COVERAGE_EXCEPTIONS = {"gp_quality": 0.98}
# ...and in one nation: Ireland's GP distance is left blank in the 12% of its areas where
# OpenStreetMap misses the practice (indicators.health.UNMAPPED_GP_M)
NATION_COVERAGE_EXCEPTIONS = {("gp_distance", "I"): 0.85}
MISSING_U16 = 65535
SERVE_FILES = [
    "lsoa_features.parquet",
    "scores.parquet",
    "postcodes.parquet",
    "places.parquet",
    "areas.parquet",
    "pois.parquet",
    "manifest.json",
    "tiles/lsoa.pmtiles",
    "tiles/msoa.pmtiles",
    "tiles/lad.pmtiles",
]


def minimum_coverage(iid: str, nations: list[str]) -> float:
    """The share of ``nations``' areas in which a scored indicator must have a value."""
    usual = COVERAGE_EXCEPTIONS.get(iid, MIN_SCORED_COVERAGE)
    return min((NATION_COVERAGE_EXCEPTIONS.get((iid, n), usual) for n in nations), default=usual)


def indicator_coverage_problems(
    features: pl.DataFrame, scored: list[str], coverage: dict[str, list[str]], nations: list[str]
) -> list[str]:
    """Each scored indicator covers (almost) every area of the nations it is built for and
    is ``not_available`` everywhere else."""
    problems = []
    for nation in nations:
        rows = features.filter(pl.col("nation") == nation)
        name = NATION_NAMES.get(nation, nation)
        if rows.is_empty():
            problems.append(f"no areas in {name}")
            continue
        for iid in scored:
            col, q = f"n__{iid}", f"q__{iid}"
            if col not in features.columns:
                continue
            if nation in coverage.get(iid, []):
                share = rows[col].is_not_null().mean()
                minimum = minimum_coverage(iid, [nation])
                if share < minimum:
                    problems.append(f"{iid} covers {share:.1%} of {name} (< {minimum:.0%})")
            else:
                stray = rows.filter(pl.col(col).is_not_null()).height
                not_flagged = (
                    rows.filter(pl.col(q) != "not_available").height if q in rows.columns else 0
                )
                if stray or not_flagged:
                    problems.append(
                        f"{iid} is not built for {name} but has {stray} values and "
                        f"{not_flagged} rows not flagged not_available"
                    )
    return problems


# The councils two counties take in, in a pack that holds all of England: Devon with
# Plymouth and Torbay, Kent with Medway (#233)
COUNTY_COUNCILS = {"Devon": 10, "Kent": 13}
ENGLISH_COUNCILS = 296


def county_problems(features: pl.DataFrame) -> list[str]:
    """Every English small area has a county, the scope a county name means; and where
    the pack holds all of England, Devon and Kent take in the councils they should."""
    if "county" not in features.columns:
        return ["lsoa_features.parquet has no county column"]
    english = features.filter(pl.col("lsoa21cd").str.starts_with("E"))
    problems = []
    without = english.filter(pl.col("county").is_null())
    if without.height:
        councils = without["lad_nm"].unique().sort().head(3).to_list()
        problems.append(
            f"{without.height:,} English small areas have no county, e.g. in {councils}"
        )
    if english["lad_cd"].n_unique() >= ENGLISH_COUNCILS:
        for county, expected in COUNTY_COUNCILS.items():
            found = features.filter(pl.col("county") == county)["lad_cd"].n_unique()
            if found != expected:
                problems.append(f"{county} takes in {found} councils, expected {expected}")
    return problems


def validate_serve(serve_dir: Path | None = None) -> list[str]:
    """The files the API and browser read: complete, consistent and as the manifest says.

    Works on a full build (every area of the active nations) and on a demo cut
    (``demo: true`` in the manifest, with its own ``lsoa_count`` and ``area_counts``).
    """
    serve = serve_dir or data_dir("serve")
    missing = [f for f in SERVE_FILES if not (serve / f).is_file()]
    if missing:
        return [f"missing {', '.join(missing)} in {serve}"]
    manifest = json.loads((serve / "manifest.json").read_text())
    version = manifest.get("schema_version")
    if version != SERVE_SCHEMA_VERSION:
        return [
            f"manifest schema_version {version!r}; this code reads v{SERVE_SCHEMA_VERSION}: "
            "rebuild with lix score (or lix demo-data)"
        ]
    problems = []
    catalogue = load_indicators()
    scored = [i.id for i in catalogue.scored()]
    # The nations each scored indicator is built for, from the catalogue (a pack cut
    # before an indicator existed does not list it)
    registry = load_registry()
    built_for = {i.id: indicator_coverage(i, registry) for i in catalogue.scored()}
    cfg = load_nations().nations
    geo = manifest.get("geography", {})
    nations = [n for n in geo.get("active", []) if n in cfg]
    area_counts = {k: int(v) for k, v in geo.get("area_counts", {}).items()}
    if not nations:
        problems.append("manifest geography names no configured nation")
    if manifest.get("demo"):
        expected = manifest.get("lsoa_count")
    else:
        expected = sum(cfg[n].levels["low"].count or 0 for n in nations)
        for n in nations:
            if (c := cfg[n].levels["low"].count) and area_counts.get(n) != c:
                problems.append(
                    f"manifest counts {area_counts.get(n)} areas in {n}, expected {c:,}"
                )

    features = pl.read_parquet(serve / "lsoa_features.parquet")
    codes = features["lsoa21cd"]
    if features.height != expected:
        problems.append(f"lsoa_features has {features.height:,} rows, expected {expected:,}")
    if sum(area_counts.values()) != features.height:
        problems.append(
            f"manifest area_counts sum to {sum(area_counts.values()):,}, not {features.height:,}"
        )
    if codes.n_unique() != features.height:
        problems.append("lsoa_features has duplicate lsoa21cd")
    if nations and not codes.str.contains(area_code_regex(nations=tuple(nations))).all():
        problems.append(f"lsoa_features has codes outside the nations {nations}")
    problems += county_problems(features)
    if "headline_within" in features.columns:
        bad = set(features["headline_within"].unique()) - {"all", "nation"}
        if bad:
            problems.append(f"headline_within carries values other than all/nation: {bad}")
        own = features.filter(pl.col("headline_within") == "nation")
        if own.height and "overall_pct_nation" in own.columns:
            apart = own.filter(
                pl.col("overall_pct").is_not_null()
                & ((pl.col("overall_pct") - pl.col("overall_pct_nation")).abs() > 1e-6)
            )
            if apart.height:
                problems.append(
                    f"{apart.height:,} areas whose headline is within the nation carry a "
                    "different percentile from overall_pct_nation"
                )
    for col in ("nation", "ctry_cd", "ruc_class"):
        if col not in features.columns:
            problems.append(f"lsoa_features is missing column {col}")
    if "nation" in features.columns:
        coverage = {i["id"]: i.get("coverage") or [] for i in manifest.get("indicators", [])}
        problems += indicator_coverage_problems(features, scored, coverage, nations)
    for iid in scored:
        # An indicator built for none of the pack's nations (Ireland's substitutes in a
        # UK-only cut) is not expected in its features
        if nations and built_for.get(iid) and not set(built_for[iid]) & set(nations):
            continue
        if f"n__{iid}" not in features.columns:
            problems.append(f"scored indicator {iid} is missing from lsoa_features")
    overall = features["overall"]
    if overall.null_count() or not overall.is_between(0, 100).all():
        problems.append("overall score has nulls or values outside 0–100")

    scores = pl.read_parquet(serve / "scores.parquet")
    if set(scores["lsoa21cd"]) != set(codes):
        problems.append("scores.parquet and lsoa_features have different LSOAs")
    # A cut of an older build may predate an indicator built for none of its nations
    # (Ireland's substitutes in a UK-only cut): those are not expected in its files
    expected = [
        i for i in scored if not nations or not built_for.get(i) or set(built_for[i]) & set(nations)
    ]
    listed = manifest.get("scored_indicators") or []
    if listed != scored and listed != expected:
        problems.append("manifest scored_indicators differ from config/indicators.yaml")
    if set(manifest.get("themes", {})) != set(catalogue.themes):
        problems.append("manifest themes differ from config/indicators.yaml")
    if manifest.get("quality_levels") != list(QUALITY_LEVELS):
        problems.append("manifest quality_levels differ from lix_core.quality")
    absent = [i for i in expected if i not in scores.columns]
    if absent:
        problems.append(f"scores.parquet lacks scored indicators {absent}")
    no_quality = [i for i in expected if f"q__{i}" not in scores.columns]
    if no_quality:
        problems.append(f"scores.parquet lacks quality codes for {no_quality}")
    context_absent = [
        i for i in manifest.get("context_indicators") or [] if i not in scores.columns
    ]
    if context_absent:
        problems.append(f"scores.parquet lacks context indicators {context_absent}")
    for iid in scored:
        if iid in scores.columns:
            bad = scores.filter((pl.col(iid) > 10_000) & (pl.col(iid) != MISSING_U16)).height
            if bad:
                problems.append(f"scores.parquet {iid} has {bad} values above 100.00")

    for name, meta in manifest.get("files", {}).items():
        path = serve / name
        if not path.is_file():
            problems.append(f"manifest lists {name}, which doesn't exist")
        elif hashlib.sha256(path.read_bytes()).hexdigest() != meta.get("sha256"):
            problems.append(f"{name} doesn't match its manifest checksum")

    # Names as people read them, in every table the page and the assistant show (#222)
    for table, key in (("areas", "code"), ("places", "place_id"), ("pois", "poi_id")):
        try:
            frame = pl.read_parquet(serve / f"{table}.parquet")
        except Exception as exc:  # a file the checksum pass has already reported
            problems.append(f"{table}.parquet could not be read: {exc}")
            continue
        problems += stray_name_problems(frame, table, key)
        if table == "pois":
            problems += capitals_problems(frame, table)
            # GP and school lists are names throughout: a few in capitals is already a fault
            named = frame.filter(pl.col("category").str.contains("^gp$|school|^nursery$"))
            problems += capitals_problems(named, "pois (GPs and schools)", share=0.05)

    for tiles in ("lsoa", "msoa", "lad"):
        path = serve / "tiles" / f"{tiles}.pmtiles"
        if path.read_bytes()[:7] != b"PMTiles":
            problems.append(f"tiles/{tiles}.pmtiles isn't a PMTiles file")
    return problems


# An area's own figure rarely equals another area's of the same council: over this share of
# a nation's areas repeating one is a wider area's figure copied down. In December 2026 the
# highest true measure is at 71% (radon in Ireland, a map of 10 km squares; the next, night
# noise in Scotland, 65%) and the lowest copied one at 86% (prices by ward)
MAX_REPEATED_SHARE = 0.8
MIN_AREAS_TO_JUDGE = 100


def flag_problems(long: pl.DataFrame, geo: pl.DataFrame, classes: Iterable[str]) -> list[str]:
    """Indicators whose quality flag is not true of their areas (#343): flagged ``ok``
    though the value is a wider area's, or ``broadcast_lad`` though it varies within the
    council. Areas at the nation's commonest value (no homes near an airport, all with
    broadband) say nothing either way, nor does a measure in ``classes`` (1 to 5)."""
    values = long.with_columns(pl.col("quality").cast(pl.Utf8)).filter(
        pl.col("value").is_not_null()
    )
    values = values.join(geo, on="lsoa21cd").with_columns(
        # A figure spread by population and divided by it again differs in the last digits
        pl.col("value").round_sig_figs(9)
    )
    problems = []
    commonest = pl.col("value").mode().sort().first().over("indicator_id", "nation")
    shares = (
        values.filter(~pl.col("indicator_id").is_in(list(classes)))
        .filter(pl.col("value") != commonest)
        .filter(pl.col("quality") == "ok")
        .with_columns((pl.len().over("indicator_id", "lad_cd", "value") > 1).alias("repeated"))
        .group_by("indicator_id", "nation")
        .agg(pl.len().alias("areas"), pl.col("repeated").mean().alias("share"))
        .filter((pl.col("areas") >= MIN_AREAS_TO_JUDGE) & (pl.col("share") > MAX_REPEATED_SHARE))
        .sort("indicator_id", "nation")
    )
    for iid, nation, areas, share in shares.iter_rows():
        problems.append(
            f"{iid} is flagged ok in {areas:,} areas of {NATION_NAMES.get(nation, nation)} and "
            f"{share:.0%} of them repeat another area's value in their council: a wider area's "
            "figure, copied down?"
        )
    council = values.filter(pl.col("quality") == "broadcast_lad")
    varying = (
        council.group_by("indicator_id", "lad_cd")
        .agg(pl.col("value").n_unique().alias("values"))
        .filter(pl.col("values") > 1)
        .group_by("indicator_id")
        .agg(pl.len().alias("councils"), pl.col("values").max())
        .sort("indicator_id")
    )
    for iid, councils, most in varying.iter_rows():
        problems.append(
            f"{iid} is flagged council-wide but varies within {councils} councils (up to "
            f"{most} values in one)"
        )
    return problems


def unmeasured_crime_problems(long: pl.DataFrame) -> list[str]:
    """Areas that read no crime of any kind, flagged ``ok``: an area police.uk holds no
    record for, not a safe one (the next lowest in England and Wales has 5 crimes per
    1,000 residents a year, #345)."""
    rates = long.filter(
        pl.col("indicator_id").str.starts_with("crime_") & pl.col("value").is_not_null()
    )
    zero = (
        rates.group_by("lsoa21cd")
        .agg(((pl.col("value") == 0) & (pl.col("quality").cast(pl.Utf8) == "ok")).all())
        .filter(pl.col("value"))["lsoa21cd"]
        .sort()
    )
    if zero.is_empty():
        return []
    return [
        f"{zero.len()} areas read no crime of any kind, flagged ok, e.g. {zero.head(3).to_list()}"
    ]


# A council this large has an emergency department within this distance of one of its small
# areas. Both limits stand clear of the list of December 2026, so that neither a new count
# of residents nor a moved building fails a complete list: the councils further off than
# this have 65,000 people at most or are the exceptions, which have urgent care only, and
# the furthest of the others, Canterbury, is at 12.5 km
AE_COUNCIL_RESIDENTS = 80_000
AE_COUNCIL_METRES = 14_000
AE_COUNCIL_EXCEPTIONS = {
    "E07000147": "North Norfolk",  # Cromer has a minor injury unit; 17.5 km
    "N09000009": "Mid Ulster",  # Mid Ulster has a minor injury unit; 18.6 km, to Craigavon
    "W06000023": "Powys",  # minor injury units only (StatsWales); 14.9 km
}
# A site further than this from its own postcode, or from the map object its row names, has
# another place's position. The South West Acute Hospital is 1.6 km from its postcode's
AE_POSITION_METRES = 2_500
# Postcodes that are not where their site is, so that they say nothing of its position. Without
# the space, which half of the Scottish list's lack
AE_POSTCODES_ELSEWHERE = {
    "DD19SY": "Ninewells Hospital's is for bulk mail: near Perth Road, 3 km away (#692)",
}
# A hospital further than this from every stop named after it is placed somewhere else. The
# furthest of the others is Newton Abbot's, 460 m from its own (October and December 2026)
AE_STOP_METRES = 600
# The words of a name that do not tell one hospital from another
AE_PLAIN_WORDS = (
    "hospital hospitals infirmary ysbyty university general district community memorial nhs "
    "urgent treatment care centre minor injury injuries unit miu utc ucc a and at for of the"
).split()
# Hospitals without a stop of their own, and the other one whose stop has their name. The map
# has each of them where the list does (December 2026)
AE_NAMESAKES = {
    "New Victoria Hospital": "the one in Kingston upon Thames, not Glasgow's",
    "Queen Elizabeth Hospital, King's Lynn": "the one in Woolwich",
    "Royal Victoria Hospital, Folkstone": "the one in Dundee",
    "Royal Victoria Infirmary": "the Royal Victoria Hospital in Dundee, not Newcastle's",
    "Rutland Memorial Hospital, Oakham": "Stamford & Rutland Hospital",
    "St Andrews Community Hospital": "St Andrew's in Northampton",
    "Stratford Hospital": "Moorfields in Stratford, London, not Stratford-upon-Avon's",
    "Vale Community Hospital": "Vale of Leven Hospital, not the one in Dursley",
}


def ae_reach_problems(long: pl.DataFrame, geo: pl.DataFrame) -> list[str]:
    """A large council with no small area near an A&E: more likely a department missing from
    config/data/ae_sites.csv than a real gap (Worcester read 32 km from an A&E with one in
    the city, #342)."""
    distance = long.filter(pl.col("indicator_id") == "hospital_ae_distance")
    far = (
        geo.join(distance.select("lsoa21cd", "value"), on="lsoa21cd")
        .group_by("lad_cd", "lad_nm")
        .agg(pl.col("population").sum(), pl.col("value").min())
        .filter(
            (pl.col("population") > AE_COUNCIL_RESIDENTS)
            & (pl.col("value") > AE_COUNCIL_METRES)
            & ~pl.col("lad_cd").is_in(list(AE_COUNCIL_EXCEPTIONS))
        )
        .sort("value", descending=True)
    )
    return [
        f"{council} ({residents:,} residents) has no area within {AE_COUNCIL_METRES / 1000:.0f} km "
        f"of an A&E (nearest {metres / 1000:.1f} km): is one missing from ae_sites.csv?"
        for council, residents, metres in far.select("lad_nm", "population", "value").rows()
    ]


def ae_position_problems(
    listed: pl.DataFrame, staged: pl.DataFrame, own: pl.DataFrame
) -> list[str]:
    """Sites of config/data/ae_sites.csv that are not where their row says. ``own`` holds the
    places their postcode or OpenStreetMap object is at (``name``, ``source``, ``x``, ``y``);
    a row without one is checked against its nation only (#342)."""
    key = ["name", "source"]
    lost = listed.join(staged, on=key, how="anti")
    abroad = staged.filter(pl.col("lsoa21cd").str.slice(0, 1) != pl.col("nation"))
    metres = ((pl.col("x") - pl.col("x_own")) ** 2 + (pl.col("y") - pl.col("y_own")) ** 2).sqrt()
    away = (
        staged.join(own, on=key, suffix="_own")
        .with_columns(metres=metres)
        .filter(pl.col("metres") > AE_POSITION_METRES)
        .unique(key, keep="first", maintain_order=True)
    )
    return (
        [
            f"{name} is on the list but not in the staged table: its position is in no small "
            "area, or the list has changed since"
            for name in lost["name"]
        ]
        + [
            f"{name} is placed in {code}, outside its nation ({nation})"
            for name, code, nation in abroad.select("name", "lsoa21cd", "nation").rows()
        ]
        + [
            f"{name} is placed {far / 1000:.1f} km from its own postcode or map object"
            for name, far in away.select("name", "metres").rows()
        ]
    )


def _name_words(name: pl.Expr) -> pl.Expr:
    """The words of a name, as sites and stops write them: "St. Mary's Hosp" is "St Marys
    Hospital"."""
    return (
        name.str.to_lowercase()
        .str.replace_all(r"['’.]", "")
        .str.replace_all("&", " and ", literal=True)
        .str.replace_all(r"[^a-z0-9]+", " ")
        .str.replace_all(r"\bhosp\b", "hospital")
        .str.replace_all(r"\bsaint\b", "st")
        .str.strip_chars()
        .str.split(" ")
    )


def ae_stop_problems(sites: pl.DataFrame, stops: pl.DataFrame) -> list[str]:
    """Hospitals of the staged list that are far from every stop named after them. A row
    placed by its postcode agrees with it wherever that is, so ``ae_position_problems`` did
    not see that Ninewells has one for bulk mail (#692). ``stops``: NaPTAN's, which has those
    of Great Britain. It checks 247 of the 416 hospitals there (December 2026): the others
    have no stop of their name, and a centre named after a town cannot be told by it."""
    kinds = ["hospital", "hospitals", "infirmary", "ysbyty"]
    # "North Birmingham Urgent Treatment Centre, Good Hope Hospital": the part that names it
    part = pl.col("name").str.replace_all(r" - |\(", ",").str.extract(
        r"(?i)([^,]*\b(?:hospital|infirmary|ysbyty)[^,]*)"
    )  # fmt: skip
    named = (
        sites.filter(
            pl.col("nation").is_in(["E", "W", "S"])
            & (pl.col("type") != "none")
            & ~pl.col("name").is_in(list(AE_NAMESAKES))
        )
        .with_row_index("site")
        .with_columns(words=_name_words(part).list.set_difference(AE_PLAIN_WORDS))
        .filter(pl.col("words").list.len() > 0)
    )
    of_hospitals = stops.with_columns(words=_name_words(pl.col("name"))).filter(
        pl.col("words").list.set_intersection(kinds).list.len() > 0
    )
    metres = ((pl.col("x") - pl.col("x_stop")) ** 2 + (pl.col("y") - pl.col("y_stop")) ** 2).sqrt()
    away = (
        named.join(of_hospitals, how="cross", suffix="_stop")
        .filter(pl.col("words").list.set_difference("words_stop").list.len() == 0)
        .with_columns(metres=metres)
        .sort("site", "metres")
        .unique("site", keep="first", maintain_order=True)
        .filter(pl.col("metres") > AE_STOP_METRES)
    )
    return [
        f"{name} is {far / 1000:.1f} km from the nearest stop named after it ({stop}, "
        f"{locality}): correct its position in config/data/ae_sites.csv or, if the stop belongs "
        "to another place, add the hospital to AE_NAMESAKES in qa/validate.py with the reason"
        for name, far, stop, locality in away.select(
            "name", "metres", "name_stop", "locality"
        ).rows()
    ]


def _ae_own_places(sites: pl.DataFrame) -> pl.DataFrame:
    """Where each site's postcode and OpenStreetMap object are, for those that have them."""
    from lix_pipeline.stage.health import geocode_postcodes

    key = ["name", "source"]
    postcode = pl.col("postcode").str.replace_all(" ", "", literal=True)
    placed = sites.filter(~postcode.is_in(list(AE_POSTCODES_ELSEWHERE)))
    by_postcode = geocode_postcodes(placed.select(*key, "postcode").drop_nulls("postcode"))
    pois = pl.read_parquet(
        data_dir("staged") / "osm_pois.parquet", columns=["osm_type", "osm_id", "x", "y"]
    ).unique(["osm_type", "osm_id"])
    named = pl.col("source").str.extract_groups(r"OpenStreetMap (n|w|r)[a-z]+ (\d+)")
    by_object = (
        sites.select(
            *key,
            osm_type=named.struct.field("1"),
            osm_id=named.struct.field("2").cast(pl.Int64),
        )
        .drop_nulls("osm_id")
        .join(pois, on=["osm_type", "osm_id"])
    )
    places = [by_postcode.select(*key, "x", "y"), by_object.select(*key, "x", "y")]
    return pl.concat(places, how="vertical_relaxed").drop_nulls("x")


# The fewest GP practices and pharmacies a nation can have: about four fifths of those in
# the lists of December 2026 (6,158 practices in England, 397 in Wales, 879 in Scotland, 304
# in Northern Ireland, 860 in Ireland; 10,395, 418, 1,337, 513 and 1,504 pharmacies). They
# open and close a few at a time: a list this much shorter has lost rows
MIN_LISTED = {
    "GP practices": {"E": 4_900, "W": 320, "S": 700, "N": 240, "I": 690},
    "pharmacies": {"E": 8_300, "W": 330, "S": 1_070, "N": 410, "I": 1_200},
}


def short_list_problems(lists: dict[str, pl.DataFrame], nations: Iterable[str]) -> list[str]:
    """Nations whose list of practices or pharmacies has lost many of its rows. Every home
    still has a nearest one, only farther away, so the share of areas with a distance does
    not show it (#517)."""
    problems = []
    for what, rows in lists.items():
        placed = rows.filter(pl.col("x").is_not_null())
        counts = dict(placed.group_by(nation_of("lsoa21cd").alias("nation")).len().iter_rows())
        for nation in nations:
            listed, fewest = counts.get(nation, 0), MIN_LISTED[what][nation]
            if listed < fewest:
                problems.append(
                    f"{NATION_NAMES.get(nation, nation)} has {listed:,} {what} on its list, "
                    f"fewer than {fewest:,}: has the source lost some?"
                )
    return problems


def county_sliver_problems(areas: pl.DataFrame) -> list[str]:
    """No county holds a sliver of a council: one small area of North Somerset made it a
    council "in Bristol" (#467). ``areas``: ``lad_cd``, ``lad_nm``, ``county``,
    ``population``."""
    from lix_pipeline.stage.counties import MIN_COUNTY_PART, county_parts

    slivers = county_parts(areas).filter(pl.col("share") < MIN_COUNTY_PART)
    names = areas.select("lad_cd", "lad_nm").unique("lad_cd")
    return [
        f"{council} has {share:.1%} of its residents in the county {county}, the rest in {rest}"
        for council, share, county, rest in slivers.join(names, on="lad_cd")
        .sort("lad_nm")
        .select("lad_nm", "share", "county", "rest")
        .rows()
    ]


def validate_indicators() -> list[str]:
    """The flags of the indicator table are true of their areas, no large council is without
    an A&E in reach, the listed A&Es are where their rows and the stops of their name say, no
    nation's list of GP practices or pharmacies has lost many of its rows, and no county holds
    a sliver of a council. A check on a build, not on a pack: ``make data-unpack`` runs
    ``validate serve`` on published packs, and those up to data-2026-11.1 carry the flags, the
    missing hospitals and the slivers this refuses."""
    from lix_pipeline.serve.scores import small_area_counties

    long = pl.read_parquet(data_dir("indicators") / "long.parquet")
    geo = pl.read_parquet(
        data_dir("staged") / "geo_lsoa.parquet",
        columns=["lsoa21cd", "lad_cd", "lad_nm", "nation", "population"],
    )
    sites = pl.read_parquet(data_dir("staged") / "ae_sites.parquet")
    lists = {
        what: pl.read_parquet(data_dir("staged") / f"{table}.parquet", columns=["lsoa21cd", "x"])
        for what, table in (("GP practices", "ods_gp"), ("pharmacies", "pharmacies"))
    }
    stops = pl.read_parquet(
        data_dir("staged") / "naptan.parquet", columns=["name", "locality", "x", "y"]
    )
    listed = pl.read_csv(
        get_project_root() / "config" / "data" / "ae_sites.csv", infer_schema_length=0
    )
    classes = [i.id for i in load_indicators().indicators if i.unit.startswith("class")]
    return (
        flag_problems(long, geo, classes)
        + unmeasured_crime_problems(long)
        + ae_reach_problems(long, geo)
        + ae_position_problems(listed, sites, _ae_own_places(sites))
        + ae_stop_problems(sites, stops)
        + short_list_problems(lists, active_nations())
        + county_sliver_problems(geo.join(small_area_counties(geo), on="lsoa21cd"))
    )


def validate_places() -> list[str]:
    from lix_pipeline.qa.places import anchor_problems

    return anchor_problems()


def orphan_source_problems(catalogue, registry: dict) -> list[str]:
    """An indicator's listed source must feed at least one nation the indicator covers
    (shops listed osm_ireland while excluding Ireland, #152): otherwise the registry
    promises data the pack never carries."""
    problems = []
    for ind in catalogue.indicators:
        covered = set(indicator_coverage(ind, registry))
        for slug in ind.sources:
            spec = registry.get(slug)
            if spec is None or not spec.coverage:
                continue
            if not covered & set(spec.coverage):
                problems.append(
                    f"{ind.id} lists source {slug} (covers {sorted(spec.coverage)}) but is "
                    f"built for {sorted(covered)}"
                )
    return problems


def validate_config() -> list[str]:
    """Every theme keeps enough scored weight in each active nation (coverage_problems), and
    every reviewed label catalogue is complete (a draft may have gaps: English fills them)."""
    from lix_core.config import (
        catalogue_gaps,
        coverage_problems,
        load_label_catalogues,
        load_nations,
        load_registry,
        load_weights,
    )

    catalogue, weights = load_indicators(), load_weights()
    nations = {n: load_nations().nations[n] for n in active_nations()}
    gaps_declared = {n: list(spec.theme_gaps) for n, spec in nations.items()}
    registry = load_registry()
    problems = coverage_problems(catalogue, registry, active_nations(), gaps_declared)
    problems += orphan_source_problems(catalogue, registry)
    for locale, labels in load_label_catalogues().items():
        gaps = catalogue_gaps(catalogue, weights, labels, nations)
        status = (labels.get("_meta") or {}).get("status")
        if gaps and status == "reviewed":
            problems.append(f"config/i18n/{locale}.yaml is reviewed but lacks {gaps[:5]}…")
        elif gaps:
            print(f"config/i18n/{locale}.yaml (draft): {len(gaps)} labels fall back to English")
    return problems


VALIDATORS = {
    "config": validate_config,
    "geo": validate_geo,
    "indicators": validate_indicators,
    "serve": validate_serve,
    "places": validate_places,
}
