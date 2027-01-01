"""Bring config/data/ae_sites.csv up to date: emergency departments and urgent-care sites.

    python -m lix_pipeline.curate.ae_sites [--return <ECDS activity file of NHS England>]

The list is kept by hand. Each row has a ``type``: ``type1`` (a consultant-led emergency
department), ``children`` (one that sees children only: no distance counts it, as it turns
an adult away), ``other`` (a unit that the health service runs as an urgent treatment
centre, walk-in centre or minor injury unit and that sees people on the same day, whether
they walk in or are booked through 111 or its own line) or ``none`` (a site that is none of
these, kept with its reason so that it isn't taken for a hospital missing from the list).
GP hubs and out-of-hours services with booked slots only, private units and closed ones have
no row, or a ``none``. England's and Wales's types come from the official returns, NHS
England's A&E attendances by site and StatsWales' attendances by hospital: OpenStreetMap's
``emergency=yes`` misses departments and tags private hospitals and minor injury units, so
it gives positions only (#342). ``postcode`` is the NHS directory's, or the trust's own: the
row is placed by it where it has no coordinates, and a build checks the coordinates by it.

A run replaces the rows that came from Public Health Scotland's site list with the list as
it is now and keeps every other row as it stands. A Scottish row whose postcode is not at
the hospital has coordinates found by hand; they stay until the list gives another postcode
(Ninewells has one for bulk mail, 3 km away: #692). With NHS England's monthly return it also
replaces the rows compiled from an earlier one: the sites with attendances of type 3, which
is any urgent treatment centre, minor injury unit or walk-in centre, each at the postcode
the NHS directory has for its code (#491). A row whose code the new month lacks goes, and
the run names it: the centre has closed, or its return is late. The directory can call a
code active at an old address, so check a new row against the page of its trust or
integrated care board. It adds no row from OpenStreetMap: it names the hospitals tagged
with an emergency department that the list has no row for, for a person to check against an
official page.
"""

import argparse
import csv
import math
import re
from datetime import date
from pathlib import Path

import polars as pl
import requests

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
NHSE_URL = (
    "https://www.england.nhs.uk/statistics/statistical-work-areas/ae-waiting-times-and-activity/"
)
NHSE_SOURCE = "NHS England A&E attendances by site"
DIRECTORY = "https://directory.spineservices.nhs.uk/ORD/2-0-0/organisations/{}?_format=json"
COMPILED = "urgent care only; position: its postcode"
# Codes of the return that no row is compiled for: a head office, or a centre that is shut or
# sees out-of-hours GP patients, by an official page (checked 24 December 2026)
NOT_COMPILED = {
    "DCX01": "Greenwich Health: the code is its office's at Eltham, not the hospital's",
    "8J094": "Badger, Birmingham: the code is the out-of-hours GP service's head office",
    "NX101": "The Practice (Amersham): a closed code, at an office",
    "ANH28": "City Hospital, Birmingham: on neither the trust's list nor the NHS's for the "
    "Black Country, and its emergency department closed in November 2024",
}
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


def _count(cell: str | None) -> int:
    return int(cell) if re.fullmatch(r"\d+", cell or "") else 0


def urgent_sites(path: Path) -> tuple[str, list[tuple[str, str]]]:
    """The month of an ECDS activity file and its sites (code, name) with attendances of
    type 3: more of all types than of types 1 and 2, whose count is starred where it is
    none."""
    raw = pl.read_excel(path, sheet_name="Summary", has_header=False, infer_schema_length=0)
    rows = raw.rows()
    if not any(r[0] == "Status: Finalised" for r in rows):
        raise ValueError(f"{path} is provisional: sites that report late are missing from it")
    month = next(r[0] for r in rows if str(r[0]).startswith("Period: ")).removeprefix("Period: ")
    # The regions come first, then their integrated care boards, whose codes look like a site's
    regions = {r[1] for r in rows if r[0] == "England"}
    return month, [
        (code, name)
        for parent, name, code, major, _, attendances, _ in rows
        # A provider's own line is called "Total"
        if parent not in regions and code and name != "Total" and re.fullmatch(r"\w{5}", code)
        if _count(attendances) > _count(major)
    ]


def from_directory(code: str) -> dict:
    """The NHS directory's entry for a site: its status, town and postcode."""
    response = requests.get(DIRECTORY.format(code), timeout=30)
    if response.status_code == 404:
        return {}
    response.raise_for_status()
    entry = response.json()["Organisation"]
    place = entry["GeoLoc"]["Location"]
    return {
        "status": entry["Status"],
        "town": (place.get("Town") or "").title(),
        "postcode": place.get("PostCode") or "",
    }


def _codes(row: dict) -> list[str]:
    """The organisation codes that a row's source cites."""
    return re.findall(r"\((\w{5})\)", row["source"])


def england_rows(
    path: Path, listed: list[dict], today: str, look_up=from_directory
) -> tuple[list[dict], list[str]]:
    """The rows of the return's urgent-care sites that the list doesn't have by hand, and
    what could not be compiled, for a person to check."""
    month, sites = urgent_sites(path)
    by_hand = {c for r in listed for c in _codes(r)}
    rows, left = [], []
    for code, name in sites:
        if code in by_hand:
            continue
        if code in NOT_COMPILED:
            left.append(f"{name} ({code}): {NOT_COMPILED[code]}")
            continue
        entry = look_up(code)
        if entry.get("status") != "Active" or not entry["postcode"]:
            left.append(f"{name} ({code}): no open entry with a postcode in the NHS directory")
            continue
        if name.lower() in ("urgent treatment centre", "urgent care centre", "walk in centre"):
            name = f"{name}, {entry['town']}"
        rows.append(
            {
                "name": name,
                "nation": "E",
                "type": "other",
                "postcode": entry["postcode"],
                "lat": "",
                "lon": "",
                "source": f"{NHSE_SOURCE}, {month} ({code}), {COMPILED}",
                "source_url": NHSE_URL,
                "checked_on": today,
            }
        )
    return rows, left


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
    stood, and every other row as it was. A site that is still at its postcode keeps the
    coordinates that were found for it, with their source."""
    ours = [i for i, r in enumerate(rows) if r["source"].startswith(PHS_SOURCE)]
    at = ours[0] if ours else len(rows)

    def site(row: dict) -> tuple[str, ...]:
        # Half of the list's postcodes are written without the space
        return *_codes(row), row["postcode"].replace(" ", "")

    by_hand = {
        site(rows[i]): {k: rows[i][k] for k in ("lat", "lon", "source")}
        for i in ours
        if rows[i]["lat"]
    }
    scotland = [{**r, **by_hand.get(site(r), {})} for r in scotland]
    kept = [r for r in rows if not r["source"].startswith(PHS_SOURCE)]
    return kept[:at] + sorted(scotland, key=lambda r: r["name"]) + kept[at:]


def dropped(old: list[dict], new: list[dict]) -> list[str]:
    """The compiled rows of ``old`` whose code ``new`` has on no row, for a person to check."""
    codes = {c for r in new for c in _codes(r)}
    return [
        f"{r['name']} ({', '.join(_codes(r))})"
        for r in old
        if r["source"].endswith(COMPILED) and codes.isdisjoint(_codes(r))
    ]


def _by_name(row: dict) -> str:
    return row["name"].casefold()


def update_list(path: Path | None = None, nhs_england: Path | None = None) -> Path:
    path = path or get_project_root() / "config" / "data" / "ae_sites.csv"
    today = date.today().isoformat()
    with open(path, encoding="utf-8", newline="") as f:
        rows = merge(list(csv.DictReader(f)), scotland_rows(today))
    if nhs_england:
        kept = [r for r in rows if not r["source"].endswith(COMPILED)]
        compiled, left = england_rows(nhs_england, kept, today)
        english = sorted([r for r in kept if r["nation"] == "E"] + compiled, key=_by_name)
        gone = dropped(rows, english)
        rows = english + [r for r in kept if r["nation"] != "E"]
        for site in gone:
            logger.warning(f"No longer compiled, check by hand: {site}")
        for site in left:
            logger.warning(f"Not compiled, check by hand: {site}")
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
    parser = argparse.ArgumentParser(description="Bring config/data/ae_sites.csv up to date")
    parser.add_argument(
        "--return",
        dest="nhs_england",
        type=Path,
        help="the ECDS activity file (xlsx) of NHS England's monthly A&E return",
    )
    update_list(nhs_england=parser.parse_args().nhs_england)
