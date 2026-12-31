"""Turn the indicator table into the files the API and browser use.

    data/serve/lsoa_features.parquet  every LSOA: geography, raw__/n__/q__ per indicator,
                                      theme__ percentiles, overall and band (default preset)
    data/serve/scores.parquet         compact copy for the browser: n__ percentiles as
                                      uint16 (×100; 65535 = missing) + q__ quality codes
                                      (uint8, see lix_core.quality)
    data/serve/manifest.json          schema version, geography (countries, nations, area
                                      counts), indicators, themes, presets, source
                                      versions, attribution and file checksums

The browser recomputes themes and the overall score from ``scores.parquet`` with
the same maths as ``lix_core.scoring`` whenever weights change.
"""

import hashlib
import json
import math
import subprocess
from datetime import datetime, timezone
from pathlib import Path

import polars as pl

from lix_core.codes import active_nations
from lix_core.config import (
    SERVE_SCHEMA_VERSION,
    indicator_coverage,
    load_indicators,
    load_label_catalogues,
    load_nations,
    load_registry,
    load_weights,
)
from lix_core.log import setup_logging
from lix_core.paths import data_dir, get_project_root
from lix_core.quality import QUALITY_CODE, QUALITY_LEVELS
from lix_core.scoring import band, headline_within, normalise, score_lsoas
from lix_core.uncertainty import percentile_interval
from lix_pipeline.fetch.lock import read_lock

logger = setup_logging("serve.scores")

MISSING_U16 = 65535
GEO_COLUMNS = [
    "lsoa21cd", "lsoa21nm", "msoa21cd", "msoa_name", "lad_cd", "lad_nm", "rgn_cd", "rgn_nm",
    "nation", "ctry_cd", "pfa_nm", "ruc21cd", "ruc21nm", "ruc_class", "urban", "population",
    "area_km2", "pwc_lon", "pwc_lat", "pwc_x", "pwc_y", "bbox_w", "bbox_s", "bbox_e", "bbox_n",
]  # fmt: skip
# The areas' names in the other languages (null where a nation has none): Welsh from the
# ONS and Commons Library files, Gaelic council names from the curated list, Irish names
# from Tailte Éireann's files; and the publisher's id where the codes are minted
NAME_COLUMNS = [
    "lsoa21nm_cy", "msoa_name_cy", "lad_nm_cy", "lad_nm_gd", "lad_nm_ga", "lsoa21nm_ga",
    "msoa_name_ga", "source_code",
]  # fmt: skip


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def small_area_counties(geo: pl.DataFrame) -> pl.DataFrame:
    """Small area → the county people name it by: in Great Britain the ceremonial county
    its centre lies in (the staged ``area_counties``, see stage/counties.py); in Ireland
    its council's county from the curated list (Dublin's four councils share one). A
    nation with neither, and a build without the staged table, has none."""
    from lix_pipeline.serve.lookups import council_counties

    frames = [pl.DataFrame(schema={"lsoa21cd": pl.Utf8, "county": pl.Utf8})]
    staged = data_dir("staged") / "area_counties.parquet"
    if staged.exists():
        frames.append(pl.read_parquet(staged).select("lsoa21cd", "county"))
    by_council = council_counties().rename({"code": "lad_cd"})
    frames.append(
        geo.select("lsoa21cd", "lad_cd").join(by_council, on="lad_cd").select("lsoa21cd", "county")
    )
    return pl.concat(frames).unique("lsoa21cd", keep="first")


def build_features() -> pl.DataFrame:
    """Wide per-LSOA table with raw values, percentiles, quality flags and default scores."""
    catalogue = load_indicators()
    weights = load_weights()
    preset = weights.presets[weights.default_preset]
    long = pl.read_parquet(data_dir("indicators") / "long.parquet")
    geo = pl.read_parquet(data_dir("staged") / "geo_lsoa.parquet")
    geo = geo.select(
        *GEO_COLUMNS,
        *[pl.col(c) if c in geo.columns else pl.lit(None, pl.Utf8).alias(c) for c in NAME_COLUMNS],
    )

    geo = geo.join(small_area_counties(geo), on="lsoa21cd", how="left")

    raw = long.pivot(on="indicator_id", index="lsoa21cd", values="value")
    quality = long.pivot(on="indicator_id", index="lsoa21cd", values="quality")
    df = geo.join(raw.rename(lambda c: c if c == "lsoa21cd" else f"raw__{c}"), on="lsoa21cd")
    df = df.join(quality.rename(lambda c: c if c == "lsoa21cd" else f"q__{c}"), on="lsoa21cd")

    # Rank-normalised indicators benchmarked within the nation rank there; the theme and
    # overall percentiles come across the build, within the nation and within the
    # urban/rural class (the compare-against options)
    df = df.with_columns(
        normalise(
            pl.col(f"raw__{i.id}"),
            i.direction,
            method=i.normalise,
            log1p=i.log1p,
            good=i.good,
            bad=i.bad,
            scale_max=i.scale_max,
            group=pl.col("nation") if i.benchmark == "nation" else None,
        ).alias(f"n__{i.id}")
        for i in catalogue.indicators
    )
    scored = [(i.id, i.theme, i.weight) for i in catalogue.scored()]
    nation_rules = scoring_rules(catalogue)
    scores = score_lsoas(
        df, scored, preset.themes, preset.indicators, group=["nation", "ruc_class"], **nation_rules
    )
    # A nation whose data is thinner compares its areas among themselves (#147): the
    # headline percentile and band follow each nation's rule, the build-wide values stay
    scores = headline_within(scores, df["nation"], headline_rules())
    df = pl.concat([df, scores], how="horizontal").with_columns(
        band(pl.col("overall_pct")).alias("band")
    )
    df = df.with_columns(uncertainty_columns(df, scored, weights, nation_rules))
    return df.sort("lsoa21cd")


def headline_rules() -> dict[str, str]:
    """Nation → the base of its headline percentile ("all" or "nation")."""
    cfg = load_nations()
    return {n: cfg.nations[n].headline_within for n in active_nations()}


def scoring_rules(catalogue) -> dict:
    """What each nation can have: the scored indicators' coverage (``applicable``) and the
    themes a nation declares it cannot cover (``theme_gaps``), for ``score_lsoas``."""
    registry = load_registry()
    cfg = load_nations().nations
    return {
        "applicable": {i.id: indicator_coverage(i, registry) for i in catalogue.scored()},
        "theme_gaps": {n: list(cfg[n].theme_gaps) for n in active_nations()},
    }


def uncertainty_columns(df: pl.DataFrame, scored, weights, nation_rules=None) -> list[pl.Series]:
    """Per preset, the 5–95% range of each LSOA's country percentile over plausible
    weightings (each theme weight nudged by about a quarter): ``pct_lo__``/``pct_hi__``."""
    out = []
    for name, preset in weights.presets.items():
        themes = score_lsoas(df, scored, preset.themes, preset.indicators, **(nation_rules or {}))
        theme_scores = {
            c.removeprefix("theme__"): themes[c].to_numpy().astype(float)
            for c in themes.columns
            if c.startswith("theme__")
        }
        lo, hi = percentile_interval(theme_scores, preset.themes)
        out += [
            pl.Series(f"pct_lo__{name}", lo).round(1).fill_nan(None),
            pl.Series(f"pct_hi__{name}", hi).round(1).fill_nan(None),
        ]
    return out


def context_ids(catalogue, features: pl.DataFrame) -> list[str]:
    """Context indicators with a percentile in the features table (the browser maps them)."""
    return [
        i.id
        for i in catalogue.indicators
        if i.role == "context" and f"n__{i.id}" in features.columns
    ]


def compact_scores(features: pl.DataFrame) -> pl.DataFrame:
    """Browser copy: uint16 percentiles and a uint8 quality code per scored indicator, and
    the same for the context indicators so the map can colour by them."""
    catalogue = load_indicators()
    scored = [i.id for i in catalogue.scored()] + context_ids(catalogue, features)
    missing = QUALITY_CODE["missing"]
    return features.select(
        "lsoa21cd",
        # For colouring the zoomed-out MSOA and local authority layers, and the
        # compare-against options (nation, like-for-like urban/rural class)
        "msoa21cd",
        "lad_cd",
        "nation",
        "ruc_class",
        "urban",
        pl.col("population").cast(pl.UInt32),
        *[
            (pl.col(f"n__{iid}") * 100).round().fill_null(MISSING_U16).cast(pl.UInt16).alias(iid)
            for iid in scored
        ],
        *[
            pl.col(f"q__{iid}")
            .cast(pl.Utf8)
            .replace_strict(QUALITY_CODE, default=missing, return_dtype=pl.UInt8)
            .alias(f"q__{iid}")
            for iid in scored
        ],
    )


# A download older than this (days) has probably been superseded upstream. Daily and
# weekly sources (food hygiene, OSM, schools) change a little at a time, so a month is fine
STALE_AFTER_DAYS = {"daily": 30, "weekly": 30, "monthly": 62, "quarterly": 190, "annual": 400}


def is_stale(fetched_at: str | None, cadence: str, now: datetime | None = None) -> bool:
    """Whether a source fetched at ``fetched_at`` is older than its cadence allows."""
    limit = STALE_AFTER_DAYS.get(cadence)
    if limit is None or not fetched_at:
        return False
    fetched = datetime.fromisoformat(fetched_at)
    if fetched.tzinfo is None:
        fetched = fetched.replace(tzinfo=timezone.utc)
    return ((now or datetime.now(timezone.utc)) - fetched).days > limit


def stale_reason(entry: dict, cadence: str, now: datetime | None = None) -> str:
    """Why a source's data may be out of date: ``newer_edition`` when a resolve found an
    edition the build lacks, ``older_than_cadence`` when the download is older than the
    publishing cadence allows, else ``none``."""
    resolved = entry.get("resolved") or {}
    fetched = entry.get("fetched") or {}
    if (
        resolved.get("version")
        and fetched.get("version")
        and resolved["version"] != fetched["version"]
    ):
        return "newer_edition"
    if is_stale(fetched.get("fetched_at"), cadence, now):
        return "older_than_cadence"
    return "none"


def correlation_matrix(features: pl.DataFrame) -> dict:
    """Spearman correlations between scored indicators, ordered by theme (analyst view)."""
    catalogue = load_indicators()
    scored = sorted(catalogue.scored(), key=lambda i: (i.theme, i.id))
    ids = [i.id for i in scored if f"n__{i.id}" in features.columns]
    rho = features.select(f"n__{i}" for i in ids).to_pandas().corr(method="spearman")
    # Two indicators with no area in common (one nation's substitute for another's
    # measure) have no correlation: null, never NaN, which is not JSON
    return {
        "ids": ids,
        "themes": [next(i.theme for i in scored if i.id == iid) for iid in ids],
        "rho": [
            [None if math.isnan(v) else round(float(v), 2) for v in row] for row in rho.to_numpy()
        ],
    }


def geography(area_counts: dict[str, int]) -> dict:
    """The manifest's geography block: the build's grid, the countries and the nations in
    this build with their sizes."""
    cfg = load_nations()
    nations = {}
    for code in active_nations():
        spec = cfg.nations[code]
        nations[code] = {
            "name": spec.name,
            "country": spec.country,
            "ctry_cd": spec.ctry_cd,
            "bbox": list(spec.bbox),
            "levels": {
                level: {
                    "official": lv.official,
                    "count": lv.count,
                    "label": lv.label,
                    "labels": lv.labels,
                }
                for level, lv in spec.levels.items()
            },
            "theme_gaps": list(spec.theme_gaps),
            "names": dict(spec.names),
            "aliases": list(spec.aliases),
            "headline_within": spec.headline_within,
        }
    countries = sorted({cfg.nations[n].country for n in active_nations()})
    return {
        "build": cfg.build.model_dump(),
        "countries": {
            c: {
                **cfg.countries[c].model_dump(),
                # Every nation of the country the config knows, active or not, so copy can
                # tell a whole country ("the UK") from a cut of it ("England and Wales")
                "nations": [n for n, spec in cfg.nations.items() if spec.country == c],
            }
            for c in countries
        },
        "nations": nations,
        "active": list(active_nations()),
        "area_counts": area_counts,
    }


def languages() -> list[dict]:
    """English plus every data-label catalogue, with its review status."""
    out = [{"code": "en", "status": "reviewed"}]
    for locale, labels in load_label_catalogues().items():
        out.append({"code": locale, "status": (labels.get("_meta") or {}).get("status", "draft")})
    return out


# What builds a pack: the same list as in scripts/data_release.py, which refuses to release
# a pack when these differ from the commit it names
BUILD_PATHS = (
    "core/src", "pipeline/src", "config", "uv.lock", ":(exclude)config/datasets.lock.json",
)  # fmt: skip


def _git(root: Path | None, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(root or get_project_root()), *args],
        capture_output=True, text=True, check=True,
    ).stdout  # fmt: skip


def built_from(root: Path | None = None) -> dict | None:
    """The checked-out commit, and the files of the build that differ from it; None where
    there is no git repository to ask. To be asked when a build starts: a commit that
    arrives while it runs is not in the pack."""
    try:
        commit = _git(root, "rev-parse", "HEAD").strip()
        status = _git(root, "status", "--porcelain", "--", *BUILD_PATHS)
    except (OSError, subprocess.CalledProcessError):
        return None
    return {"commit": commit, "uncommitted": [s[3:] for s in status.splitlines() if s.strip()]}


def files_between(
    then: str, now: str, root: Path | None = None, paths: tuple[str, ...] = BUILD_PATHS
) -> list[str] | None:
    """The files of the build (or of ``paths``) that differ between two commits; None where
    the repository does not have both."""
    try:
        return _git(root, "diff", "--name-only", then, now, "--", *paths).splitlines()
    except subprocess.CalledProcessError:
        return None


def built_on(noted: dict | None, now: dict | None) -> dict | None:
    """What a step names that goes on from the work of an earlier one (``noted``): the commit
    of the earlier, and each file that was not as in that commit at either step. None where
    the earlier one left no note, since nobody knows which code that was."""
    if not (noted and now):
        return None
    between = files_between(noted["commit"], now["commit"]) or []
    uncommitted = {*noted["uncommitted"], *now["uncommitted"], *between}
    return {**noted, "uncommitted": sorted(uncommitted)}


def built_by_hand() -> dict | None:
    """What ``lix score`` builds a pack from: the commit that ``lix indicators`` noted when it
    started, since most of the pack is its work, and what differed from it at either step."""
    from lix_pipeline.refresh.plan import indicators_sidecar
    from lix_pipeline.stage.graph import read_sidecar

    noted, now = read_sidecar(indicators_sidecar()).get("built_from"), built_from()
    if not noted:
        logger.warning(
            "The indicators do not say which commit they were built from, so the pack names "
            "none and cannot be released: lix refresh builds them again"
        )
    elif now and noted["commit"] != now["commit"]:
        logger.warning(
            f"The indicators were built from commit {noted['commit']}, and {now['commit']} is "
            "checked out now: the pack names the first"
        )
    return built_on(noted, now)


def manifest(
    files: dict[str, Path],
    lsoa_count: int | None = None,
    correlations: dict | None = None,
    area_counts: dict[str, int] | None = None,
    context: list[str] | None = None,
    code: dict | None = None,
) -> dict:
    import os

    from lix_pipeline.stage import credited_sources
    from lix_pipeline.stage.periods import data_to, period_of

    catalogue = load_indicators()
    weights = load_weights()
    registry = load_registry()
    lock = read_lock()

    used = credited_sources(catalogue)
    periods = {slug: period_of(slug, registry[slug], lock.get(slug, {})) for slug in used}
    return {
        "schema_version": SERVE_SCHEMA_VERSION,
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "built_from": code,
        # The data release this build ships in (set by scripts/data-release.sh), and how
        # recent the data gets: the latest period end across the sources
        "data_release": os.environ.get("LIX_DATA_RELEASE") or None,
        "data_to": data_to(periods),
        "geography": geography(area_counts or {}),
        "lsoa_count": lsoa_count,
        "demo": False,
        "quality_levels": list(QUALITY_LEVELS),
        "languages": languages(),
        "i18n": {
            locale: {k: v for k, v in labels.items() if k != "_meta"}
            for locale, labels in load_label_catalogues().items()
        },
        "scored_indicators": [i.id for i in catalogue.scored()],
        "context_indicators": context or [],
        "indicators": [
            {**i.model_dump(), "coverage": indicator_coverage(i, registry)}
            for i in catalogue.indicators
        ],
        "themes": {k: v.model_dump() for k, v in catalogue.themes.items()},
        "default_preset": weights.default_preset,
        "presets": {k: v.model_dump() for k, v in weights.presets.items()},
        "sources": {
            slug: {
                "title": registry[slug].title,
                "licence": registry[slug].licence,
                "attribution": registry[slug].attribution,
                "coverage": list(registry[slug].coverage),
                "version": lock.get(slug, {}).get("resolved", {}).get("version"),
                "fetched_version": lock.get(slug, {}).get("fetched", {}).get("version"),
                "fetched_at": lock.get(slug, {}).get("fetched", {}).get("fetched_at"),
                "period": periods[slug],
                "cadence": registry[slug].cadence,
                "stale_reason": stale_reason(lock.get(slug, {}), registry[slug].cadence),
                "stale": stale_reason(lock.get(slug, {}), registry[slug].cadence) != "none",
            }
            for slug in used
        },
        "files": {
            name: {"sha256": _sha256(p), "bytes": p.stat().st_size} for name, p in files.items()
        },
        "correlations": correlations,
        "encoding": {
            "scores.parquet": "percentiles × 100 as uint16 for the scored and the context "
            "indicators; 65535 = missing; q__<indicator> is the uint8 index into quality_levels"
        },
    }


def build_serve(code: dict | None = None) -> dict[str, Path]:
    """``code``: what ``built_from`` said when the build started (default: what
    ``built_by_hand`` finds)."""
    code = code or built_by_hand()
    out = data_dir("serve")
    out.mkdir(parents=True, exist_ok=True)
    features = build_features()
    files = {
        "lsoa_features.parquet": out / "lsoa_features.parquet",
        "scores.parquet": out / "scores.parquet",
    }
    features.write_parquet(files["lsoa_features.parquet"])
    # Snappy: the browser's parquet reader (hyparquet) decodes it without plugins
    compact_scores(features).write_parquet(files["scores.parquet"], compression="snappy")
    from lix_pipeline.serve.lookups import build_lookups

    files.update(build_lookups(features))
    area_counts = dict(features.group_by("nation").len().sort("nation").iter_rows())
    (out / "manifest.json").write_text(
        json.dumps(
            manifest(
                files,
                lsoa_count=features.height,
                correlations=correlation_matrix(features),
                area_counts=area_counts,
                context=context_ids(load_indicators(), features),
                code=code,
            ),
            allow_nan=False,
            indent=2,
            default=str,
        )
    )
    files["manifest.json"] = out / "manifest.json"
    for name, path in files.items():
        logger.info(f"{name}: {path.stat().st_size / 1e6:.1f} MB")
    return files
