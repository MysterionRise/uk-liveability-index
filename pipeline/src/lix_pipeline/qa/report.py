"""Quality report on a full build: coverage, flags, overlaps and face validity.

Writes data/serve/qa.md. Scored indicators correlating above ``MAX_CORRELATION``
(Spearman) are listed: they may be measuring the same thing twice.
"""

import polars as pl

from lix_core.config import load_indicators
from lix_core.paths import data_dir
from lix_pipeline.qa.validate import minimum_coverage

MAX_CORRELATION = 0.8
# A nation holding more than this share of either 1% tail of the build-wide percentile
# while its headline still compares across the build is worth a look (#147)
MAX_TAIL_SHARE = 0.6
# A scored indicator with more than this share of its values at one number says little
MAX_CONSTANT_SHARE = 0.5
# A place of this many bus stops (a village or a town by NaPTAN's name for it) where a bus
# calls at next to none, and a line that runs often on a Saturday and hardly on a Tuesday, are
# holes in a timetable file more often than they are true (#540)
MIN_PLACE_STOPS = 30
MIN_PLACE_SERVED = 0.05
MIN_SATURDAY_TRIPS = 20
MIN_WEEKDAY_SHARE = 0.2
# An Irish sub-district this populous with no recorded crime at all is a reporting gap
MIN_POPULATION_FOR_ZERO_CRIME = 5000


def tail_warnings(features: pl.DataFrame, rules: dict[str, str]) -> list[str]:
    """Nations holding more than ``MAX_TAIL_SHARE`` of the build-wide percentile's top or
    bottom 1% without comparing within themselves."""
    column = "overall_pct_all" if "overall_pct_all" in features.columns else "overall_pct"
    if "nation" not in features.columns or features[column].null_count() == features.height:
        return []
    out = []
    for name, tail in (("top", pl.col(column) >= 99), ("bottom", pl.col(column) <= 1)):
        rows = features.filter(tail & pl.col(column).is_not_null())
        if rows.height == 0:
            continue
        for nation, count in rows.group_by("nation").len().iter_rows():
            share = count / rows.height
            if share > MAX_TAIL_SHARE and rules.get(nation, "all") == "all":
                out.append(
                    f"{nation} holds {share:.0%} of the {name} 1% of the build-wide percentile "
                    f"({count:,} of {rows.height:,}): set headline_within: nation for it or "
                    "check its substitutes"
                )
    return out


def constant_warnings(features: pl.DataFrame, scored_ids: list[str]) -> list[str]:
    """Scored indicators with more than ``MAX_CONSTANT_SHARE`` of their values at one
    number (a builder that misses most of what it should count, #180)."""
    out = []
    for ind in scored_ids:
        raw = features[f"raw__{ind}"].drop_nulls()
        if raw.len() == 0:
            continue
        top = raw.value_counts().sort("count", descending=True).row(0)
        share = top[1] / raw.len()
        if share > MAX_CONSTANT_SHARE:
            out.append(f"{ind} reads {top[0]} for {share:.0%} of the areas that have it")
    return out


def zero_crime_warnings(features: pl.DataFrame) -> list[str]:
    """Irish areas of populous sub-districts whose every crime rate is exactly 0 (#143)."""
    cols = [c for c in features.columns if c.startswith("raw__crime_")]
    if not cols or "nation" not in features.columns:
        return []
    zero = features.filter(
        (pl.col("nation") == "I") & pl.all_horizontal(pl.col(c).fill_null(-1) == 0 for c in cols)
    )
    if zero.height == 0:
        return []
    heavy = zero.group_by("msoa21cd").agg(pl.col("population").sum(), pl.len().alias("areas"))
    heavy = heavy.filter(pl.col("population") > MIN_POPULATION_FOR_ZERO_CRIME)
    return [
        f"{row['msoa21cd']}: {row['areas']} Irish areas with {row['population']:,} people and no "
        "recorded crime at all (a station that stopped reporting?)"
        for row in heavy.iter_rows(named=True)
    ]


def trade_name_warnings(pois: pl.DataFrame) -> list[str]:
    """Pubs with the name of another trade that no hygiene record confirms (#559)."""
    from lix_pipeline.indicators.pubs import OTHER_TRADES

    odd = pois.filter(
        (pl.col("category") == "pub")
        & ~pl.col("source").str.contains("Food Standards")
        & pl.col("name").str.contains(OTHER_TRADES)
    )["name"].sort()
    if odd.is_empty():
        return []
    some = "; ".join(odd.head(5).to_list())
    return [f"another trade's name on {odd.len()} of the pubs: {some}"]


def timetable_holes() -> tuple[str, list[str]]:
    """Where the timetable files hold no buses that must be there, as (section, problems):
    whole councils (their bus count is left blank), places, and lines of a weekday (#540)."""
    from lix_pipeline.indicators.transport import councils_without_timetable, stops_served

    out = ["## Holes in the bus timetables\n"]
    paths = {t: data_dir("staged") / f"{t}.parquet"
             for t in ("naptan", "bods_gtfs", "geo_lsoa", "bus_lines")}  # fmt: skip
    missing = [t for t, path in paths.items() if not path.exists()]
    if missing:
        return "\n".join([*out, f"Not checked: {', '.join(missing)} not staged.\n"]), []
    naptan, departures, geo, lines = (pl.read_parquet(path) for path in paths.values())
    stops = stops_served(naptan, departures, geo)
    percent = (pl.col("share") * 100).alias("% with a bus")
    councils = councils_without_timetable(stops)
    places = (
        stops.filter(~pl.col("lad_cd").is_in(councils["lad_cd"].implode()))
        .group_by(pl.col("locality").alias("place"), pl.col("lad_nm").alias("council"))
        .agg(pl.len().alias("stops"), pl.col("served").mean().alias("share"))
        .filter((pl.col("stops") >= MIN_PLACE_STOPS) & (pl.col("share") < MIN_PLACE_SERVED))
        .sort("stops", "place", descending=[True, False])
    )
    lines = (
        lines.filter(
            (pl.col("saturday_trips") >= MIN_SATURDAY_TRIPS)
            & (pl.col("tuesday_trips") < MIN_WEEKDAY_SHARE * pl.col("saturday_trips"))
            # Buses in place of trains run at weekends
            & ~pl.col("company").str.contains("(?i)replacement")
        )
        # The feeds overlap at the borders
        .unique(["company", "line"], keep="first", maintain_order=True)
        .sort("saturday_trips", "company", "line", descending=[True, False, False])
    )
    problems = []
    for title, rows, says in (
        (
            "Councils at next to none of whose stops a bus calls. Their bus frequency is left "
            "blank: the operators are not in the file. Great Britain's only, whose stops "
            "are listed apart from the timetables.",
            councils.select(pl.col("lad_nm").alias("council"), "stops", percent),
            "no buses in the timetable files for {}: left blank",
        ),
        (
            f"Places of {MIN_PLACE_STOPS} or more stops where a bus calls at fewer than "
            f"{MIN_PLACE_SERVED:.0%}. The areas there read few buses or none.",
            places.select("place", "council", "stops", percent),
            "hardly a stop has a bus in {}: is an operator missing from the timetable file?",
        ),
        (
            f"Lines with {MIN_SATURDAY_TRIPS} or more trips on the Saturday and fewer than "
            f"{MIN_WEEKDAY_SHARE:.0%} as many on the Tuesday. Some run on Saturdays only; of the "
            "others the file lacks the weekdays, and the areas along them read too few buses.",
            lines.select(
                pl.concat_str("company", "line", separator=" ").alias("line"),
                "tuesday_trips",
                "saturday_trips",
                "feed",
            ),
            "next to no weekday trips but many on Saturday for {}: a hole in the file?",
        ),
    ):
        out += [title + "\n", _table(rows) if rows.height else "None.", ""]
        if rows.height:
            named = rows[rows.columns[0]].head(5).to_list()
            more = f" and {rows.height - 5} more" if rows.height > 5 else ""
            problems.append(says.format(", ".join(named) + more))
    return "\n".join(out), problems


# The age at which pupils take the tests of a results table
TEST_AGE = {"ks2_results": 11, "ks4_results": 16}


def results_of_schools(indicators) -> str:
    """How many open state schools carry their own result, how many the one of the school
    they were before (#542), and how many none, for each measure of school results; and the
    converted schools without a result whose earlier self nobody has found."""
    from lix_pipeline.stage.schools import CONVERSIONS, predecessors

    out = ["## Results of England's state schools\n"]
    rows, unlinked = [], []
    for ind in indicators:
        if ind.builder != "education:school_results":
            continue
        slug = ind.params["slug"]
        paths = [data_dir("staged") / f"{table}.parquet" for table in ("schools", slug)]
        if not all(p.exists() for p in paths) or (
            "predecessor" not in pl.read_parquet_schema(paths[1])
        ):
            return "\n".join([*out, f"Not counted: {slug} or schools not staged.\n"])
        found = (
            pl.read_parquet(paths[0])
            .filter(
                pl.col("phase").is_in(ind.params["phases"])
                & ~pl.col("type_group").is_in(["Independent schools", "Special schools"])
                & pl.col("lsoa21cd").str.starts_with("E")
            )
            .join(
                pl.read_parquet(paths[1], columns=["urn", "period", "predecessor"]),
                on="urn",
                how="left",
            )
        )
        old = found["predecessor"].count()
        none = found.filter(pl.col("period").is_null())
        sits_tests = pl.col("high_age") >= TEST_AGE[slug]
        if (data_dir("raw") / "gias" / "gias.csv").exists():
            unlinked += (
                none.filter(sits_tests & pl.col("opened_as").is_in(CONVERSIONS))
                .join(predecessors(), on="urn", how="anti")
                .select("urn", "name")
                .rows()
            )
        rows.append(
            {
                "measure": ind.id,
                "open schools": found.height,
                "own result": found["period"].count() - old,
                "predecessor's": old,
                "none": none.height,
                "of them: pupils leave before the tests": none.filter(~sits_tests).height,
            }
        )
    out.append(_table(pl.DataFrame(rows)) if rows else "None.")
    out.append(
        "\nInfant and middle schools have none, because their pupils leave before the tests, "
        "and new schools and very small ones may have none.\n"
    )
    if unlinked:
        names = "; ".join(f"{name} ({urn})" for urn, name in sorted(set(unlinked)))
        out.append(
            "Converted schools without a result and without a known predecessor (look them up in "
            f"the register and add them to `LINKS_BY_HAND`): {names}.\n"
        )
    return "\n".join(out)


def _table(df: pl.DataFrame) -> str:
    cols = df.columns
    lines = ["| " + " | ".join(cols) + " |", "|" + "---|" * len(cols)]
    for row in df.iter_rows():
        cells = [f"{v:.1f}" if isinstance(v, float) else str(v) for v in row]
        lines.append("| " + " | ".join(cells) + " |")
    return "\n".join(lines)


def build_report() -> tuple[str, list[str]]:
    """Return (markdown, problems)."""
    catalogue = load_indicators()
    features = pl.read_parquet(data_dir("serve") / "lsoa_features.parquet")
    problems: list[str] = []
    out = ["# Build quality report\n"]

    rows = []
    for ind in catalogue.indicators:
        raw = features[f"raw__{ind.id}"]
        flags = features[f"q__{ind.id}"].value_counts()
        flagged = {
            r[f"q__{ind.id}"]: r["count"] for r in flags.to_dicts() if r[f"q__{ind.id}"] != "ok"
        }
        # Coverage is judged where the indicator is built: not_available areas (another
        # nation's) are expected gaps, and lix validate serve checks them separately
        built = features[f"q__{ind.id}"] != "not_available"
        if not built.any():
            # Built for no nation in this build (a Northern Ireland-only run has no
            # England-only indicators): nothing to measure
            continue
        coverage = raw.filter(built).is_not_null().mean() * 100
        built_in = sorted(set(features.filter(built)["nation"].to_list()))
        nations = ", ".join(built_in)
        minimum = minimum_coverage(ind.id, built_in) * 100
        if ind.role == "scored" and coverage < minimum:
            problems.append(f"{ind.id} covers only {coverage:.1f}% of LSOAs in {nations}")
        rows.append({
            "indicator": ind.id, "role": ind.role, "theme": ind.theme, "nations": nations,
            "coverage %": coverage, "median": raw.median(), "flags": str(flagged or ""),
        })  # fmt: skip
    out += ["## Indicators\n", _table(pl.DataFrame(rows)), ""]

    # Offsets between nations: a theme built from fewer indicators, or from a substitute
    # with another distribution, sits higher or lower than England's (#112)
    if "nation" in features.columns and features["nation"].n_unique() > 1:
        from lix_core.scoring import band

        theme_cols = [f"theme__{t}" for t in catalogue.themes if f"theme__{t}" in features.columns]
        # The offsets are measured on the build-wide percentile even where a nation's
        # headline compares within itself
        pct_all = "overall_pct_all" if "overall_pct_all" in features.columns else "overall_pct"
        rules = (
            dict(features.select("nation", "headline_within").unique().iter_rows())
            if "headline_within" in features.columns
            else {}
        )
        by_nation = (
            features.with_columns(band(pl.col(pct_all)).alias("_band_all"))
            .group_by("nation")
            .agg(
                pl.len().alias("areas"),
                *[pl.col(c).median().round(1).alias(c.removeprefix("theme__")) for c in theme_cols],
                pl.col(pct_all).median().round(1).alias("overall percentile"),
                ((pl.col("_band_all") == 1).mean() * 100).round(1).alias("band 1 %"),
            )
            .sort("nation")
            .with_columns(
                pl.col("nation").replace_strict(rules, default="all").alias("headline within")
            )
        )
        out += [
            "## Theme medians by nation\n",
            "Each nation's median theme score and build-wide overall percentile, its share of "
            "areas in the bottom band of that percentile, and what its headline compares "
            "against. Offsets come from the indicators a nation lacks and the substitutes "
            "that stand in (the methodology's benchmarks section); the within-nation "
            "comparison removes them.\n",
            _table(by_nation),
            "",
        ]
        problems += tail_warnings(features, rules)
    problems += constant_warnings(features, [i.id for i in catalogue.scored()])
    problems += zero_crime_warnings(features)
    if (data_dir("serve") / "pois.parquet").exists():
        problems += trade_name_warnings(pl.read_parquet(data_dir("serve") / "pois.parquet"))

    scored = catalogue.scored()
    ids = [i.id for i in scored]
    ranks = features.select([pl.col(f"n__{i}").rank() for i in ids]).fill_null(strategy="mean")
    corr = ranks.corr()
    pairs = []
    for a in range(len(ids)):
        for b in range(a + 1, len(ids)):
            rho = corr[a, b]
            if abs(rho) > MAX_CORRELATION:
                same = scored[a].theme == scored[b].theme
                pairs.append({"a": ids[a], "b": ids[b], "rho": rho, "same theme": same})
    out.append(f"## Scored indicators correlating above |ρ| = {MAX_CORRELATION}\n")
    out.append(
        "Within a theme this double-counts one thing; across themes it mostly reflects "
        "population density, which drives every access measure.\n"
    )
    out.append(_table(pl.DataFrame(pairs)) if pairs else "None.")
    for p in pairs:
        if p["same theme"]:
            problems.append(f"{p['a']} and {p['b']} (same theme) correlate at ρ={p['rho']:.2f}")

    import json

    section, holes = timetable_holes()
    out.append("\n" + section)
    problems += holes
    out.append(results_of_schools(catalogue.indicators))

    manifest = json.loads((data_dir("serve") / "manifest.json").read_text())
    stale = {k: v for k, v in manifest.get("sources", {}).items() if v.get("stale")}
    reasons = {
        "newer_edition": "a newer edition is published",
        "older_than_cadence": "older than its publishing cadence",
    }

    def why(v: dict) -> str:
        reason = reasons.get(v.get("stale_reason"), "older than its publishing cadence")
        period = (v.get("period") or {}).get("label")
        return f"{reason}; data for {period}" if period else reason

    out.append("## Stale sources\n")
    out.append(
        "\n".join(f"- {k}: {why(v)} (fetched {v.get('fetched_at')})" for k, v in stale.items())
        if stale
        else "None: every source is at its latest edition and within its publishing cadence."
    )
    for k, v in stale.items():
        problems.append(f"{k} is stale: {why(v)}")

    themes = sorted(c for c in features.columns if c.startswith("theme__"))
    view = ["lsoa21nm", "msoa_name", "overall", "overall_pct", *themes]
    short = {t: t.removeprefix("theme__") for t in themes}
    for title, df in [
        ("Top 15 (default preset)", features.sort("overall", descending=True).head(15)),
        ("Bottom 15", features.sort("overall").head(15)),
    ]:
        out += [f"\n## {title}\n", _table(df.select(view).rename(short))]
    for col, title in [("rgn_nm", "region"), ("ruc21nm", "urban/rural class")]:
        summary = (
            features.group_by(col)
            .agg(
                pl.len().alias("LSOAs"), pl.col("overall").median(), pl.col("overall_pct").median()
            )
            .sort("overall", descending=True)
        )
        out += [f"\n## Median scores by {title}\n", _table(summary)]
    return "\n".join(out) + "\n", problems


def write_report() -> list[str]:
    text, problems = build_report()
    (data_dir("serve") / "qa.md").write_text(text)
    return problems
