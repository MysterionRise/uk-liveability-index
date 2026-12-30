"""Crime rates per 1,000 residents a year from police.uk, with Greater Manchester imputed."""

import polars as pl

from lix_core.codes import nation_of
from lix_pipeline.indicators.common import impute_by_proxy

# Police force area code for Greater Manchester (no police.uk data since 2019)
GREATER_MANCHESTER = "E23000005"


def _iod_crime_scores(ctx) -> pl.DataFrame:
    """IoD 2025's crime domain for the Greater Manchester imputation; empty in a build
    without England (the table is not staged there)."""
    try:
        return ctx.staged("iod_2025").select("lsoa21cd", "crime_score")
    except FileNotFoundError:
        return pl.DataFrame(schema={"lsoa21cd": pl.Utf8, "crime_score": pl.Float64})


def crime_rate(ctx, types: list[str], wider_in: list[str] | None = None) -> pl.DataFrame:
    """Annualised crimes of ``types`` per 1,000 residents.

    Each force's count is divided by the months it actually reported, so a force with
    gaps isn't made to look safe. LSOAs with no recorded crime of these types get 0,
    but one with no record of any type is not measured: police.uk moves every record to
    one of a fixed set of map points, and a small area can hold none of them. It takes its
    MSOA's rate, whose residents it is counted among, flagged ``broadcast_msoa`` (#345).
    Greater Manchester LSOAs are estimated from IoD 2025's crime domain score (the
    handful of police.uk records there come from neighbouring forces' border points).
    ``wider_in`` names the nations whose rates are published for a wider area and spread
    over its small areas (Ireland's, by Garda sub-district): flagged ``broadcast_msoa``
    where nothing worse is true of them.
    """
    police = ctx.staged("police_crime")
    crimes = police.filter(pl.col("crime_type").is_in(types))
    # Ireland's rows say when a station's counts are too few to trust (#143)
    low = pl.col("low_n").fill_null(False).any() if "low_n" in crimes.columns else pl.lit(False)
    annual = crimes.group_by("lsoa21cd").agg(
        (pl.col("n") / pl.col("force_months") * 12).sum().alias("annual"), low.alias("low_n")
    )
    # The IoD crime domain (England only) is just the proxy for Greater Manchester, so it
    # must not decide which areas get a rate: Welsh areas have no proxy and need none
    df = (
        ctx.geo.select("lsoa21cd", "msoa21cd", "population", "pfa_cd")
        .with_columns(
            pl.col("lsoa21cd").is_in(police["lsoa21cd"].unique().to_list()).alias("recorded")
        )
        .join(annual, on="lsoa21cd", how="left")
        .join(_iod_crime_scores(ctx), on="lsoa21cd", how="left")
    )
    # Never null: Ireland has no police force area
    gmp = pl.col("pfa_cd").eq_missing(GREATER_MANCHESTER)
    count, residents = pl.col("annual").fill_null(0), pl.col("population")
    recorded = pl.col("recorded")
    df = df.with_columns(pl.when(~gmp & recorded).then(count / residents * 1000).alias("value"))
    df = df.with_columns(impute_by_proxy(df, "value", "crime_score", gmp))
    # After the estimate, so that a copied rate does not teach it
    around = count.sum().over("msoa21cd") / residents.sum().over("msoa21cd") * 1000
    df = df.with_columns(
        pl.when(gmp | recorded)
        .then(pl.col("value"))
        .when(recorded.any().over("msoa21cd"))
        .then(around)
        .alias("value")
    )
    return df.select(
        "lsoa21cd",
        # Allocating Garda counts by population and dividing them back out can
        # leave tiny differences that split one sub-district across ranks (#514).
        pl.when(nation_of("lsoa21cd") == "I")
        .then(pl.col("value").round(9))
        .otherwise(pl.col("value"))
        .alias("value"),
        pl.when(gmp)
        .then(pl.lit("imputed"))
        .when(~recorded)
        .then(pl.lit("broadcast_msoa"))
        .when(pl.col("low_n").fill_null(False))
        .then(pl.lit("low_n"))
        .when(nation_of("lsoa21cd").is_in(wider_in or []))
        .then(pl.lit("broadcast_msoa"))
        .otherwise(pl.lit("ok"))
        .alias("quality"),
    )


def recorded_crime(ctx) -> pl.DataFrame:
    """Scotland's recorded crimes per 1,000 residents (SIMD 2020), flagged ``imputed``
    where most of the zone's rate was withheld for small counts and estimated from the
    crime rank (#346)."""
    return ctx.staged("deprivation").select(
        "lsoa21cd",
        pl.col("crime_rate_1000").alias("value"),
        pl.when(pl.col("crime_imputed") > 0.5)
        .then(pl.lit("imputed"))
        .otherwise(pl.lit("ok"))
        .alias("quality"),
    )
