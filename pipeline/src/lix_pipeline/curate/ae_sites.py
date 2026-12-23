"""Bring config/data/ae_sites.csv up to date: emergency departments and urgent-care sites.

    python -m lix_pipeline.curate.ae_sites

The list is kept by hand. Each row has a ``type``: ``type1`` (a consultant-led emergency
department), ``children`` (one that sees children only: no distance counts it, as it turns
an adult away), ``other`` (a minor injury unit or urgent treatment centre) or ``none`` (a
site that is none of these, kept with its reason so that it isn't taken for a hospital
missing from the list). England's and Wales's types come from the official returns, NHS
England's A&E attendances by site and StatsWales' attendances by hospital: OpenStreetMap's
``emergency=yes`` misses departments and tags private hospitals and minor injury units, so
it gives positions only (#342). ``postcode`` is the NHS directory's, or the trust's own: the
row is placed by it where it has no coordinates, and a build checks the coordinates by it.

A run replaces the rows that came from Public Health Scotland's site list with the list as
it is now and keeps every other row as it stands. It adds no row from OpenStreetMap: it
names the hospitals tagged with an emergency department that the list has no row for, for
a person to check against an official page.
"""

import csv
import math
import re
from datetime import date
from pathlib import Path

import polars as pl

from lix_core.log import setup_logging
from lix_core.paths import data_dir, get_project_root

logger = setup_logging("curate.ae_sites")

COLUMNS = ["name", "nation", "type", "postcode", "lat", "lon", "source", "source_url", "checked_on"]
PHS_URL = "https://www.opendata.nhs.scot/dataset/nhs-scotland-accident-emergency-sites"
OSM_URL = "https://www.openstreetmap.org"
PHS_SOURCE = "Public Health Scotland A&E sites"
# Its list doesn't say that these see children only (the hospitals' own pages do): Aberdeen,
# Glasgow, Edinburgh
PHS_CHILDREN = {"N121H", "G513H", "S319H"}
# A tagged hospital this close to a row of the list is taken to be that row's
SAME_SITE_KM = 1.0


def scotland_rows(today: str) -> list[dict]:
    raw = pl.read_csv(
        data_dir("raw") / "phs_ae_sites" / "phs_ae_sites.csv",
        infer_schema_length=0,
        encoding="utf8-lossy",
    )
    rows = []
    for r in raw.filter(pl.col("Status").str.to_lowercase() == "open").iter_rows(named=True):
        kind = (
            "type1"
            if (r.get("CurrentDepartmentType") or "").strip().lower() == "type 1"
            else "other"
        )
        if kind == "type1" and r["TreatmentLocationCode"] in PHS_CHILDREN:
            kind = "children"
        rows.append(
            {
                "name": r["TreatmentLocationName"],
                "nation": "S",
                "type": kind,
                "postcode": r.get("TreatmentLocationPostcode") or "",
                "lat": "",
                "lon": "",
                "source": f"{PHS_SOURCE} ({r['TreatmentLocationCode']})",
                "source_url": PHS_URL,
                "checked_on": today,
            }
        )
    return rows


def osm_hospitals() -> list[dict]:
    """The named hospitals OpenStreetMap tags with an emergency department, outside
    Scotland, whose list is Public Health Scotland's."""
    pois = pl.read_parquet(data_dir("staged") / "osm_pois.parquet")
    if "emergency" not in pois.columns:
        raise ValueError("osm_pois lacks the emergency tag: re-run `lix stage --slug osm_pois`")
    kinds = {"n": "node", "w": "way", "r": "relation"}
    return [
        {
            "name": r["name"],
            "osm": f"{kinds.get(r['osm_type'], r['osm_type'])} {r['osm_id']}",
            "lat": r["lat"],
            "lon": r["lon"],
        }
        for r in pois.filter(
            (pl.col("value") == "hospital")
            & (pl.col("emergency") == "yes")
            & pl.col("name").is_not_null()
            & (pl.col("extract") != "osm_scotland")
        )
        .unique(["osm_type", "osm_id"])
        .sort("name", "osm_id")
        .iter_rows(named=True)
    ]


def _km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    y, x = lat2 - lat1, (lon2 - lon1) * math.cos(math.radians((lat1 + lat2) / 2))
    return math.hypot(x, y) * 111.2


def unlisted(rows: list[dict], hospitals: list[dict]) -> list[dict]:
    """The tagged hospitals the list has no row for: none that names the same
    OpenStreetMap object and none placed within ``SAME_SITE_KM`` of it."""
    named = {m for r in rows for m in re.findall(r"(?:node|way|relation) \d+", r["source"])}
    placed = [(float(r["lat"]), float(r["lon"])) for r in rows if r["lat"] and r["lon"]]
    return [
        h
        for h in hospitals
        if h["osm"] not in named
        and all(_km(h["lat"], h["lon"], lat, lon) > SAME_SITE_KM for lat, lon in placed)
    ]


def merge(rows: list[dict], scotland: list[dict]) -> list[dict]:
    """The list with its Public Health Scotland rows replaced by ``scotland``, where they
    stood, and every other row as it was."""
    ours = [i for i, r in enumerate(rows) if r["source"].startswith(PHS_SOURCE)]
    at = ours[0] if ours else len(rows)
    kept = [r for r in rows if not r["source"].startswith(PHS_SOURCE)]
    return kept[:at] + sorted(scotland, key=lambda r: r["name"]) + kept[at:]


def update_list(path: Path | None = None) -> Path:
    path = path or get_project_root() / "config" / "data" / "ae_sites.csv"
    with open(path, encoding="utf-8", newline="") as f:
        rows = merge(list(csv.DictReader(f)), scotland_rows(date.today().isoformat()))
    with open(path, "w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=COLUMNS, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
    by = pl.DataFrame(rows).group_by("nation", "type").agg(pl.len()).sort("nation", "type")
    logger.info(f"{len(rows)} sites → {path}: {by.rows()}")
    for h in unlisted(rows, osm_hospitals()):
        logger.warning(
            f"Not on the list, check by hand: {h['name']} "
            f"({OSM_URL}/{h['osm'].replace(' ', '/')}, {h['lat']:.4f}, {h['lon']:.4f})"
        )
    return path


if __name__ == "__main__":
    update_list()
