"""Well-run pubs: OpenStreetMap pubs matched to Food Standards Agency hygiene ratings.

A pub counts as well run when:

- it is mapped in OpenStreetMap as ``amenity=pub`` (so nightclubs and bars, which share
  the FSA's "Pub/bar/nightclub" type, are left out), and
- it matches an FSA record whose last rating is 4 or 5 (in Scotland, where the Food
  Hygiene Information Scheme grades Pass or Improvement Required rather than 0–5, a Pass).

The last result counts however old it is, in every area by the same rule: an authority that
inspects seldom is no sign of bad pubs, and 98% of the results older than the window below
are good ones. An area where more than half of the figure rests on such results is flagged as
an estimate. A pub that waits for its first result doesn't count yet (#570).

Matching uses the OSM ``fhrs:id`` tag where mappers added one (about 63% of pubs),
whatever the FSA business type (food-led pubs often register as restaurants and inns
as hotels); otherwise the nearest pub, restaurant or hotel within 75m whose name is
similar enough, and after that the one of the very same name within 500m, when no other
such record and no other such pub is that near. Requiring both
sources also drops pubs that have closed but linger in one of them. Pubs advertising
real ale, food, outdoor seating or a microbrewery count a little more (never less).

Pubs that OpenStreetMap hasn't mapped are added from Overture Maps Places (confidence
at least 0.8, no OSM pub within 60m by the same name); they still need an FSA match to
count, so every well-run pub is backed by two independent sources.

Hygiene ratings say how well a pub is run, not how good the beer is, so the UI calls
these "well-run pubs".
"""

from datetime import date

import numpy as np
import polars as pl
from rapidfuzz import fuzz, process
from scipy.spatial import cKDTree

from lix_core.paths import data_dir

PUB_BAR_NIGHTCLUB = 7843
# Food-led pubs often register as restaurants, and inns as hotels
PUB_LIKE_TYPES = [PUB_BAR_NIGHTCLUB, 1, 7842]  # + Restaurant/Cafe/Canteen, Hotel/B&B
MATCH_RADIUS_M = 75
NAME_SIMILARITY = 80
# Many records stand at the centre of their postcode, which on a large plot or in the country
# is farther from the pub than MATCH_RADIUS_M (#596)
FAR_RADIUS_M = 500
RATING_MAX_AGE_DAYS = 3 * 365
# Scotland's Food Hygiene Information Scheme outcomes that count as well run. FHIS
# inspects on a longer risk-based cycle than FHRS (42% of Scottish passes were older
# than three years in 2026 against 15% of English 4–5 ratings), so a Pass is recent for five.
# An Exempt business "met the pass criteria" when it was inspected, and gets no certificate
# because it is a low risk: Shetland's boating clubs and small bars. The other nations'
# scheme has an Exempt too, of businesses that aren't rated; it comes without a date
FHIS_PASS = ["Pass", "Pass and Eat Safe", "Exempt"]
FHIS_RESULTS = [*FHIS_PASS, "Improvement Required"]
FHIS_MAX_AGE_DAYS = 5 * 365
# A figure is an estimate when recent results alone make up less than this share of it
# (Scotland's crime rates have the same convention)
MIN_RECENT_SHARE = 0.5
OVERTURE_MIN_CONFIDENCE = 0.8
# Words of other trades and shops that a name in Overture's pub categories may hold: "Gahan
# Accountants", "Wylde Green Taxis" (#559). Its confidence says that a place exists, not what
# it is (0.92 and 0.85 there, 0.99 for a photographer). Only words that no pub of
# OpenStreetMap's bears, which "florist", "plumbers" and "old post office" are not
OTHER_TRADES = (
    r"(?i)\b(accountants?|accountancy|solicitors?|dental|dentists?|estate agents?|salon|"
    r"physio\w*|insurance|mortgages?|recruitment|photography|furniture|solutions|taxis|travel|"
    r"marketing|catering|cleaning|design|hire|circle k|londis|spar)\b|^post office-"
)
DUPLICATE_RADIUS_M = 60
DUPLICATE_ANY_NAME_M = 20  # this close, a different name is still the same pub
# Two pubs on one hygiene record this close are one pub mapped twice (a node and its
# building, or an Overture place beyond DUPLICATE_RADIUS_M under a shorter name)
SAME_RECORD_M = 150
SOURCES = {
    "osm": ("OpenStreetMap + Food Standards Agency", "ODbL-1.0"),
    "overture": ("Overture Maps + Food Standards Agency", "CDLA-Permissive-2.0"),
}
CHARACTER_TAGS = ["real_ale", "food", "outdoor_seating", "beer_garden", "microbrewery"]
CHARACTER_BONUS = 0.1  # per tag, up to MAX_BONUS
MAX_BONUS = 0.3

_STOPWORDS = r"\b(the|ye olde|ye|pub|inn|tavern|bar|public house|ph|and|ltd|limited)\b"


def normalise_name(name: pl.Expr) -> pl.Expr:
    return (
        name.str.to_lowercase()
        .str.replace_all("&", " and ")
        .str.replace_all(r"[’']", "")
        .str.replace_all(_STOPWORDS, " ")
        .str.replace_all(r"[^a-z0-9]+", " ")
        .str.strip_chars()
    )


def match_pubs(
    osm: pl.DataFrame, fsa: pl.DataFrame, spatial_fsa: pl.DataFrame | None = None
) -> pl.DataFrame:
    """Attach the matching FSA record to each OSM pub (by fhrs:id, else near + similar name).

    ``osm``: osm_id, name, x, y, fhrs_id (string, may hold several ids separated by ";").
    ``fsa``: fhrs_id (int), name, x, y, rating, rating_status, rating_date — every
    business, since an explicit fhrs:id link is trusted whatever the business type.
    ``spatial_fsa``: the subset eligible for name + distance matching (default ``fsa``).
    Returns ``osm`` with fsa_id, rating, rating_status, rating_date and match ("fhrs_id",
    "spatial", None). Where several records fit a pub as well, one of its very name stands
    before a guest kitchen's, then the newest rating, then the lowest id.
    """
    spatial_fsa = fsa if spatial_fsa is None else spatial_fsa
    # 1. Explicit links from OSM's fhrs:id tag
    links = (
        osm.select("osm_id", pl.col("fhrs_id").str.split(";"))
        .explode("fhrs_id")
        .with_columns(pl.col("fhrs_id").str.strip_chars().cast(pl.Int64, strict=False))
        .join(fsa.select(pl.col("fhrs_id"), "rating", "rating_status", "rating_date"), on="fhrs_id")
        .sort("rating_date", "fhrs_id", descending=[True, False], nulls_last=True)
        .unique("osm_id", keep="first")
        .rename({"fhrs_id": "fsa_id"})
        .with_columns(pl.lit("fhrs_id").alias("match"))
    )
    matched = osm.join(links, on="osm_id", how="left")

    # 2. Spatial + name match for the rest
    todo = matched.filter(pl.col("match").is_null() & pl.col("x").is_not_null())
    cand = (
        spatial_fsa.filter(pl.col("x").is_not_null())
        .sort("rating_date", "fhrs_id", descending=[True, False], nulls_last=True)
        .with_columns(normalise_name(pl.col("name")).alias("_norm"))
    )
    if todo.height and cand.height:
        tree = cKDTree(np.column_stack([cand["x"].to_numpy(), cand["y"].to_numpy()]))
        names = todo.select(normalise_name(pl.col("name").fill_null(""))).to_series().to_list()
        near = tree.query_ball_point(
            np.column_stack([todo["x"].to_numpy(), todo["y"].to_numpy()]), r=MATCH_RADIUS_M
        )
        cand_norm = cand["_norm"].to_list()
        found = {"osm_id": [], "fsa_id": [], "rating": [], "rating_status": [], "rating_date": []}
        for osm_id, name, idx in zip(todo["osm_id"].to_list(), names, near):
            if not name or not idx:
                continue
            # The first of names that fit as well: "Cavern Restaurant" fits a Cavern in full
            own_first = sorted(idx, key=lambda i: (cand_norm[i] != name, i))
            best = process.extractOne(
                name, {i: cand_norm[i] for i in own_first}, scorer=fuzz.token_set_ratio,
                score_cutoff=NAME_SIMILARITY,
            )  # fmt: skip
            if best:
                row = cand.row(best[2], named=True)
                found["osm_id"].append(osm_id)
                found["fsa_id"].append(row["fhrs_id"])
                found["rating"].append(row["rating"])
                found["rating_status"].append(row["rating_status"])
                found["rating_date"].append(row["rating_date"])
        spatial = pl.DataFrame(
            found,
            schema={
                "osm_id": pl.Int64,
                "fsa_id": pl.Int64,
                "rating": pl.Int8,
                "rating_status": pl.Utf8,
                "rating_date": pl.Date,
            },
        ).with_columns(pl.lit("spatial").alias("match"))
        matched = matched.update(spatial, on="osm_id", how="left")
    return matched


def overture_additions(osm: pl.DataFrame, overture: pl.DataFrame) -> pl.DataFrame:
    """Overture pubs that aren't already an OSM pub (by distance and name)."""
    candidates = overture.filter(pl.col("confidence") >= OVERTURE_MIN_CONFIDENCE)
    located = osm.filter(pl.col("x").is_not_null())
    if candidates.is_empty() or located.is_empty():
        return candidates
    tree = cKDTree(np.column_stack([located["x"].to_numpy(), located["y"].to_numpy()]))
    xy = np.column_stack([candidates["x"].to_numpy(), candidates["y"].to_numpy()])
    near = tree.query_ball_point(xy, r=DUPLICATE_RADIUS_M)
    dist, _ = tree.query(xy, k=1)
    osm_names = located.select(normalise_name(pl.col("name").fill_null(""))).to_series().to_list()
    ov_names = candidates.select(normalise_name(pl.col("name").fill_null(""))).to_series().to_list()
    keep = []
    for name, idx, d in zip(ov_names, near, dist):
        if d <= DUPLICATE_ANY_NAME_M:
            keep.append(False)
            continue
        same = any(fuzz.token_set_ratio(name, osm_names[i]) >= NAME_SIMILARITY for i in idx)
        keep.append(not same)
    return candidates.filter(pl.Series(keep))


def one_pub_per_record(pubs: pl.DataFrame) -> pl.DataFrame:
    """One pub per hygiene record. The November 2026 pack held 331 FSA records matched by
    two or more pubs (Leeds's "The Skyrack" from OSM and "Skyrack" from Overture, 40 m
    apart), so the pub counted twice in the measures and listed twice on the cards.

    ``pubs``: _key, source ("osm" or "overture"), x, y and the match columns (fsa_id,
    rating, rating_status, rating_date, match). Per record, the OSM pub with an explicit
    fhrs:id link is kept first, then an OSM name match, then Overture. A second pub within
    SAME_RECORD_M of it is the same pub and is dropped; one further away is another pub
    whose tag or name borrowed the record, so it stays without the rating.
    """
    linked = pubs.filter(pl.col("fsa_id").is_not_null())
    if linked.is_empty():
        return pubs
    primary = (
        linked.sort(["fsa_id", pl.col("source") != "osm", pl.col("match") != "fhrs_id", "_key"])
        .unique("fsa_id", keep="first", maintain_order=True)
        .select(
            "fsa_id",
            pl.col("_key").alias("_pk"),
            pl.col("x").alias("_px"),
            pl.col("y").alias("_py"),
        )
    )
    gap = ((pl.col("x") - pl.col("_px")) ** 2 + (pl.col("y") - pl.col("_py")) ** 2).sqrt()
    second = pl.col("_pk").is_not_null() & (pl.col("_key") != pl.col("_pk"))
    same = second & (gap.fill_null(0) <= SAME_RECORD_M)
    borrowed = second & ~same
    match_cols = ["fsa_id", "rating", "rating_status", "rating_date", "match"]
    return (
        pubs.join(primary, on="fsa_id", how="left")
        .filter(~same)
        .with_columns(
            pl.when(borrowed).then(None).otherwise(pl.col(c)).alias(c) for c in match_cols
        )
        .drop("_pk", "_px", "_py")
        .sort("_key")
    )


def match_far_records(pubs: pl.DataFrame, records: pl.DataFrame) -> pl.DataFrame:
    """A second look for the pubs without a record: the one of the very same name (after
    ``normalise_name``) within FAR_RADIUS_M. Only where that name leaves no choice: no other
    pub and no other record of it is as near, and no pub has the record already. A Red Lion
    with two records around it stays without.

    Of the pubs whose record mappers linked by hand, this rule finds the linked one for 99.7%
    (2,869 of 2,877, December 2026).
    """
    name = normalise_name(pl.col("name").fill_null(""))
    result = ["rating", "rating_status", "rating_date"]
    near = (
        pubs.select("_key", "x", "y", pl.col("fsa_id").alias("has"), name.alias("_name"))
        .filter(pl.col("x").is_not_null() & (pl.col("_name") != ""))
        .join(
            records.filter(pl.col("x").is_not_null()).select(
                "fhrs_id", pl.col("x").alias("rx"), pl.col("y").alias("ry"), name.alias("_name")
            ),
            on="_name",
        )
        .filter(
            (pl.col("x") - pl.col("rx")) ** 2 + (pl.col("y") - pl.col("ry")) ** 2 <= FAR_RADIUS_M**2
        )
        .with_columns(
            pl.len().over("fhrs_id").alias("pubs"), pl.len().over("_key").alias("records")
        )
    )
    found = (
        near.filter((pl.col("pubs") == 1) & (pl.col("records") == 1) & pl.col("has").is_null())
        .join(pubs.select(pl.col("fsa_id").alias("fhrs_id")), on="fhrs_id", how="anti")
        .join(records.select("fhrs_id", *result), on="fhrs_id")
        .select("_key", pl.col("fhrs_id").alias("fsa_id"), *result, pl.lit("name").alias("match"))
    )
    return pubs.update(found, on="_key", how="left")


def build_pubs(ctx, as_of: date | None = None) -> pl.DataFrame:
    """Every pub in England (OSM, plus Overture's that OSM lacks) with its FSA match."""
    as_of = as_of or date.today()
    osm = (
        ctx.staged("osm_pois")
        .filter(pl.col("value") == "pub")
        .select("osm_type", "osm_id", "name", "x", "y", "lon", "lat", "fhrs_id", *CHARACTER_TAGS)
        .with_columns(
            pl.concat_str("osm_type", "osm_id").alias("pub_id"), pl.lit("osm").alias("source")
        )
    )
    extra = overture_additions(osm, ctx.staged("overture_pubs")).select(
        pl.concat_str(pl.lit("overture:"), "id").alias("pub_id"),
        "name", "x", "y", "lon", "lat", pl.lit("overture").alias("source"),
    )  # fmt: skip
    candidates = pl.concat([osm, extra], how="diagonal_relaxed")
    # Ids are unique per source only; key on a row number while matching
    keyed = candidates.with_row_index("_key").with_columns(pl.col("_key").cast(pl.Int64))
    fsa = ctx.staged("fsa_fhrs").select(
        "fhrs_id", "name", "x", "y", "rating", "rating_status", "rating_date", "business_type_id"
    )
    pub_like = fsa.filter(pl.col("business_type_id").is_in(PUB_LIKE_TYPES))
    matched = match_pubs(
        keyed.select(pl.col("_key").alias("osm_id"), "name", "x", "y", "fhrs_id"),
        fsa,
        spatial_fsa=pub_like,
    ).select(
        pl.col("osm_id").alias("_key"), "fsa_id", "rating", "rating_status", "rating_date", "match"
    )

    pubs = one_pub_per_record(keyed.join(matched, on="_key", how="left"))
    pubs = match_far_records(pubs, pub_like).drop("_key")
    trade = pl.col("name").str.contains(OTHER_TRADES).fill_null(False)
    # A hygiene record of a pub outweighs an odd name
    unconfirmed = (pl.col("source") == "overture") & pl.col("fsa_id").is_null()
    pubs = pubs.filter(~(trade & unconfirmed))
    max_age = (
        pl.when(pl.col("rating_status").is_in(FHIS_RESULTS))
        .then(FHIS_MAX_AGE_DAYS)
        .otherwise(RATING_MAX_AGE_DAYS)
    )
    recent = (pl.lit(as_of) - pl.col("rating_date")).dt.total_days() <= max_age
    # The Exempt of the other nations' scheme has no date: nobody rated it
    result = pl.col("rating").is_not_null() | (
        pl.col("rating_status").is_in(FHIS_RESULTS) & pl.col("rating_date").is_not_null()
    )
    character = pl.sum_horizontal(
        pl.col(t).is_in(["yes", "only", "real_ale"]).fill_null(False).cast(pl.Int8)
        for t in CHARACTER_TAGS
    )
    # A 0–5 rating of 4 or 5 (FHRS), or a Pass under Scotland's FHIS, which has no numbers
    good = (pl.col("rating") >= 4) | pl.col("rating_status").is_in(FHIS_PASS)
    rated = pl.col("rating").is_not_null() | pl.col("rating_status").is_not_null()
    pubs = pubs.with_columns(
        # Without a result (or a scheme that covers it) a pub is unknown, not badly run
        pl.when(result).then(good.fill_null(False)).otherwise(None).alias("well_run"),
        recent.fill_null(False).alias("recent"),
        (1 + (character * CHARACTER_BONUS).clip(0, MAX_BONUS)).alias("weight"),
        pl.when(rated)
        .then(pl.col("source").replace_strict({k: v[0] for k, v in SOURCES.items()}))
        .otherwise(
            pl.col("source").replace_strict({k: v[0].split(" + ")[0] for k, v in SOURCES.items()})
        )  # noqa: E501
        .alias("source_name"),
        pl.col("source").replace_strict({k: v[1] for k, v in SOURCES.items()}).alias("licence"),
    )
    return pubs


def well_run_pub_access(ctx, radius_m: float, cap: float) -> pl.DataFrame:
    """Distance-decayed access to well-run pubs; also saves the pub list for the API.
    ``imputed`` where the figure by recent results alone is less than ``MIN_RECENT_SHARE``
    of it."""
    pubs = build_pubs(ctx)
    out = data_dir("indicators") / "pubs.parquet"
    out.parent.mkdir(parents=True, exist_ok=True)
    pubs.write_parquet(out)

    def access(which: pl.Expr, name: str) -> pl.DataFrame:
        found = ctx.access(pubs.filter(which), radius_m=radius_m, cap=cap, weight="weight")
        return found.select("lsoa21cd", pl.col("score").alias(name))

    lately = access(pl.col("well_run") & pl.col("recent"), "lately")
    estimate = pl.col("lately") < MIN_RECENT_SHARE * pl.col("value")
    return (
        access(pl.col("well_run"), "value")
        .join(lately, on="lsoa21cd")
        .select(
            "lsoa21cd",
            "value",
            pl.when(estimate).then(pl.lit("imputed")).otherwise(pl.lit("ok")).alias("quality"),
        )
    )
