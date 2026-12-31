"""A new edition of a timetable that lacks a part of the last one does not replace it (#528)."""

import copy
import io
import zipfile
from datetime import date
from pathlib import Path

import polars as pl
import pytest
import requests

import lix_pipeline.fetch as fetch_mod
from lix_core.config import DatasetSpec
from lix_pipeline.fetch import fetch
from lix_pipeline.fetch.http import _read_meta
from lix_pipeline.fetch.outage import IncompleteEdition
from lix_pipeline.fetch.timetables import companies_gone, places_kept, timetable_check
from lix_pipeline.refresh import run as run_mod
from lix_pipeline.stage.transport import gtfs_reference_day

FILES = ["agency.txt", "calendar.txt", "calendar_dates.txt", "routes.txt", "stops.txt",
         "stop_times.txt", "trips.txt"]  # fmt: skip
# Towns 80 km and more apart; a bus calls at each of a town's 20 stops
TOWNS = {"Ipswich": (1.155, 52.059), "Leeds": (-1.549, 53.8), "Exeter": (-3.527, 50.72)}
STOPS = 20
# 60 buses a day are 1,200 departures from a town's stops
WHOLE = [("Ipswich", "Ipswich Buses", 60), ("Leeds", "First Leeds", 200)]


def edition(buses, untimed: int = 0, end: str = "20270707") -> dict[str, str]:
    """A feed's files. ``buses``: (town, company, buses a day); the first ``untimed`` trips
    have no row in ``stop_times.txt``."""
    trips, times = ["route_id,service_id,trip_id"], ["trip_id,departure_time,stop_id,pickup_type"]
    companies = sorted({company for _, company, _ in buses})
    n = 0
    for town, company, count in buses:
        for i in range(count):
            trips.append(f"{companies.index(company)},week,t{n}")
            if n >= untimed:
                minute = f"{8 + i // 60:02d}:{i % 60:02d}:00"
                times += [f"t{n},{minute},{town}{s},0" for s in range(STOPS)]
            n += 1
    stops = [
        f"{town}{s},{town} {s},{lat + s / 1000},{lon}"
        for town, (lon, lat) in TOWNS.items()
        for s in range(STOPS)
    ]
    days = "monday,tuesday,wednesday,thursday,friday,saturday,sunday"
    lines = {
        "agency.txt": ["agency_id,agency_name", *[f"A{i},{c}" for i, c in enumerate(companies)]],
        "calendar.txt": [
            f"service_id,{days},start_date,end_date",
            f"week,1,1,1,1,1,0,0,20261112,{end}",
        ],
        "calendar_dates.txt": ["service_id,date,exception_type"],
        "routes.txt": [
            "route_id,agency_id,route_short_name",
            *[f"{i},A{i},{i + 1}" for i in range(len(companies))],
        ],
        "stops.txt": ["stop_id,stop_name,stop_lat,stop_lon", *stops],
        "stop_times.txt": times,
        "trips.txt": trips,
    }
    return {name: "\n".join(rows) + "\n" for name, rows in lines.items()}


def archive(files: dict[str, str]) -> bytes:
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as zf:
        for name, text in files.items():
            zf.writestr(name, text)
    return out.getvalue()


class Feed:
    """The publisher's file, the lock and the folder it is fetched to."""

    def __init__(self, httpserver, data: Path, lock: dict):
        self.server, self.lock = httpserver, lock
        self.folder = data / "raw" / "bods_gtfs"
        self.registry = {
            "bods_gtfs": DatasetSpec(
                title="Timetables", theme="transport", coverage=["E"], format="zip",
                access={"type": "http", "url": httpserver.url_for("/all")}, extract=FILES,
                description="d", licence="OGL-3.0", attribution="a", cadence="daily",
            )
        }  # fmt: skip

    def publish(self, files: dict[str, str]) -> None:
        self.server.clear()
        self.server.expect_request("/all").respond_with_data(archive(files))

    def fetch(self, **options) -> dict:
        return fetch("bods_gtfs", registry=self.registry, revalidate=True, **options)

    def holds(self, files: dict[str, str]) -> bool:
        """The folder has these files and nothing else, and says that it is complete."""
        on_disk = {p.name: p.read_text() for p in self.folder.iterdir() if p.name != ".meta.json"}
        beside = [p.name for p in self.folder.parent.glob(".incoming/*")]
        return on_disk == files and beside == [] and _read_meta(self.folder)["completed"]


@pytest.fixture
def feed(tmp_path, monkeypatch, httpserver):
    monkeypatch.setenv("LIX_DATA_DIR", str(tmp_path))
    lock: dict = {}
    for module in (fetch_mod, run_mod):
        monkeypatch.setattr(module, "read_lock", lambda: copy.deepcopy(lock))
        monkeypatch.setattr(
            module, "update_entry", lambda slug, k, v: lock.setdefault(slug, {}).update({k: v})
        )
    return Feed(httpserver, tmp_path, lock)


def test_a_file_without_a_third_of_its_stop_times_leaves_the_last_one_in_place(feed):
    """BODS's file of 24 December 2026: more trips than that of 12 November, a third of them
    without a stop time, and it took the place of the good one."""
    november = edition(WHOLE)
    feed.publish(november)
    assert feed.fetch()["changed"]
    locked = copy.deepcopy(feed.lock)
    feed.publish(edition([(t, c, n + 20) for t, c, n in WHOLE], untimed=100))
    with pytest.raises(IncompleteEdition, match=r"bods_gtfs: 100 of the 300 trips .*\(33%\)"):
        feed.fetch()
    assert feed.holds(november)
    assert feed.lock["bods_gtfs"]["fetched"] == locked["bods_gtfs"]["fetched"]
    # Nor does it, asked for by force
    with pytest.raises(IncompleteEdition, match="have no stop times"):
        feed.fetch(force=True)
    assert feed.holds(november)


def test_a_whole_edition_replaces_the_last_one(feed):
    feed.publish(edition(WHOLE))
    feed.fetch()
    january = edition([("Ipswich", "Ipswich Buses", 58), ("Leeds", "First Leeds", 210)])
    feed.publish(january)
    assert feed.fetch()["changed"]
    assert feed.holds(january)


def test_a_town_whose_company_is_not_in_the_file_yet_keeps_its_buses(feed):
    """Ipswich Buses' timetable ended at New Year and the next one was not in the file: more
    departures in all, and a town of 140,000 without a bus."""
    feed.publish(edition(WHOLE))
    feed.fetch()
    feed.publish(edition([("Leeds", "First Leeds", 300)]))
    with pytest.raises(IncompleteEdition) as refused:
        feed.fetch()
    text = str(refused.value)
    assert "6,000 daytime departures on" in text and "the last one 5,200 on" in text
    assert "1 of 2 places lose more than a quarter" in text
    assert "Ipswich Buses (1,200 to 0)" in text and "First Leeds" not in text
    assert "lix fetch --slug bods_gtfs --force" in text
    assert feed.holds(edition(WHOLE))
    # The buses are really gone: a person says so
    feed.fetch(force=True)
    assert feed.holds(edition([("Leeds", "First Leeds", 300)]))


@pytest.mark.parametrize(("buses", "taken"), [(45, True), (44, False)])
def test_a_place_may_lose_a_quarter_of_its_departures(feed, buses, taken):
    feed.publish(edition(WHOLE))
    feed.fetch()
    after = edition([("Ipswich", "Ipswich Buses", buses), WHOLE[1]])
    feed.publish(after)
    if taken:
        feed.fetch()
    else:
        with pytest.raises(IncompleteEdition):
            feed.fetch()
    assert feed.holds(after) is taken


def test_a_hamlet_does_not_hold_up_a_country(feed):
    """Under 1,000 departures in 20 km (here 980) a single line decides."""
    feed.publish(edition([*WHOLE, ("Exeter", "Red Coaches", 49)]))
    feed.fetch()
    feed.publish(edition(WHOLE))
    feed.fetch()
    assert feed.holds(edition(WHOLE))


def test_a_network_that_changes_hands_is_no_gap(feed, caplog):
    feed.publish(edition(WHOLE))
    feed.fetch()
    after = edition([("Ipswich", "Hedingham", 60), WHOLE[1]])
    feed.publish(after)
    feed.fetch()
    assert feed.holds(after)
    assert "Ipswich Buses (1,200 to 0)" in caplog.text


def test_without_an_edition_on_disk_a_file_is_checked_by_itself(feed):
    """There is nothing to go on with, so it is a failure and not a source that is kept: a
    build would leave out the buses of a whole nation without a word."""
    feed.publish(edition(WHOLE, untimed=30))
    with pytest.raises(RuntimeError, match="have no stop times.* No earlier edition") as failed:
        feed.fetch()
    assert not isinstance(failed.value, IncompleteEdition)
    feed.publish(edition(WHOLE))
    feed.fetch()
    assert feed.holds(edition(WHOLE))


def test_an_incomplete_edition_on_disk_does_not_judge_the_next(feed, monkeypatch, caplog):
    """The file of 24 December, fetched before this check was here."""
    with monkeypatch.context() as before:
        before.setattr(fetch_mod, "timetable_check", lambda slug: None)
        feed.publish(edition([("Ipswich", "Ipswich Buses", 300)], untimed=100))
        feed.fetch()
    feed.publish(edition(WHOLE))
    feed.fetch()
    assert feed.holds(edition(WHOLE))
    assert "the edition on disk is incomplete" in caplog.text


def test_an_interrupted_download_does_not_forget_the_edition_on_disk(feed, monkeypatch):
    """The next try is compared with it all the same."""

    def dropped(response, chunk_size):
        yield b"PK"
        raise requests.ConnectionError("the connection was dropped")

    feed.publish(edition(WHOLE))
    feed.fetch()
    feed.publish(edition([WHOLE[1]]))
    with monkeypatch.context() as network:
        network.setattr(requests.Response, "iter_content", dropped)
        with pytest.raises(requests.ConnectionError):
            feed.fetch()
    assert not _read_meta(feed.folder)["completed"]
    with pytest.raises(IncompleteEdition, match="Ipswich Buses"):
        feed.fetch()
    assert (feed.folder / "trips.txt").read_text() == edition(WHOLE)["trips.txt"]


def test_the_reference_day_is_that_of_the_edition_now_in_the_folder(feed):
    """The check counts the last edition's trips by its folder, where the new one stands a
    moment later: the counts of the one are not those of the other."""
    november = edition(WHOLE)
    feed.publish(november)
    feed.fetch()
    assert gtfs_reference_day(feed.folder) == date(2026, 12, 1)
    # All buses but one are off on 1 December: not a normal Tuesday
    after = edition(WHOLE)
    after["trips.txt"] += "0,rare,extra\n"
    after["stop_times.txt"] += "extra,08:00:00,Leeds0,0\n"
    after["calendar.txt"] += "rare,1,1,1,1,1,0,0,20261112,20270707\n"
    after["calendar_dates.txt"] += "week,20261201,2\n"
    feed.publish(after)
    feed.fetch()
    assert gtfs_reference_day(feed.folder) == date(2026, 11, 24)


def test_a_refresh_goes_on_from_the_last_edition_and_says_why(feed, monkeypatch):
    from types import SimpleNamespace

    from lix_pipeline.refresh.plan import RefreshPlan

    feed.publish(edition(WHOLE))
    feed.fetch()
    before = copy.deepcopy(feed.lock)
    feed.publish(edition([WHOLE[1]]))
    planning = run_mod.planning
    monkeypatch.setattr(run_mod, "load_indicators", lambda: SimpleNamespace(indicators={}))
    monkeypatch.setattr(run_mod, "load_registry", lambda: feed.registry)
    monkeypatch.setattr(run_mod, "stagers", lambda: {})
    monkeypatch.setattr(run_mod, "make_session", lambda: None)
    monkeypatch.setattr(planning, "slugs_in_scope", lambda registry, nations: ["bods_gtfs"])
    monkeypatch.setattr(planning, "make_plan", lambda *a, **k: RefreshPlan(nations=["E"]))
    monkeypatch.setattr(planning, "serve_step", lambda force: None)
    monkeypatch.setattr(planning, "tiles_step", lambda lock, nations, force: None)
    monkeypatch.setattr(
        "lix_pipeline.qa.validate.VALIDATORS",
        {"indicators": lambda: [], "serve": lambda: [], "places": lambda: []},
    )

    def resolve(slug, spec, session):
        feed.lock[slug]["resolved"] = {**feed.lock[slug]["resolved"], "version": "January"}
        return feed.lock[slug]["resolved"]

    monkeypatch.setattr(run_mod, "resolve_and_lock", resolve)
    log = run_mod.refresh()
    assert log["kept"] == ["bods_gtfs"] and log["failures"] == [] and "outages" not in log
    assert "Ipswich Buses (1,200 to 0)" in log["refused"]["bods_gtfs"]
    # The lock names the edition that the folder holds
    assert feed.lock == before and feed.holds(edition(WHOLE))


def test_every_timetable_has_the_check_and_no_other_source():
    from lix_core.config import load_registry

    checked = {slug for slug in load_registry() if timetable_check(slug)}
    assert checked == {
        "bods_gtfs", "bods_gtfs_scotland", "bods_gtfs_wales", "nta_gtfs",
        "translink_metro_txc", "translink_rail_txc", "translink_ulsterbus_txc",
    }  # fmt: skip


def test_a_stop_without_a_place_on_the_map_is_left_out():
    """Coordinates outside the projection come out of it as infinite."""
    inf = float("inf")
    stops = pl.DataFrame({
        "x": [500_000.0, inf, None], "y": [200_000.0, inf, 200_000.0],
        "departures": [1_200, 5_000, 5_000],
    })  # fmt: skip
    assert places_kept(stops, stops).select("before", "after").rows() == [(1_200, 1_200)]


def test_a_company_is_named_from_half_its_departures_on():
    before = {"A": 4_000, "B": 9_000, "C": 1_000, "D": 999}
    after = {"A": 2_000, "B": 4_499, "C": 0}
    assert companies_gone(before, after) == "B (9,000 to 4,499), C (1,000 to 0)"
