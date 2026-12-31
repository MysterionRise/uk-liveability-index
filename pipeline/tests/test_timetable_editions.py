"""A new edition of a timetable that lacks a part of the last one does not replace it (#528)."""

import contextlib
import copy
import errno
import fcntl
import hashlib
import io
import json
import re
import signal
import subprocess
import sys
import threading
import time
import zipfile
from datetime import date
from pathlib import Path
from types import SimpleNamespace

import polars as pl
import pytest
import requests
from werkzeug import Response

import lix_pipeline.fetch as fetch_mod
from lix_core.config import DatasetSpec
from lix_pipeline.fetch import fetch, http
from lix_pipeline.fetch.http import _read_meta
from lix_pipeline.fetch.outage import IncompleteEdition
from lix_pipeline.fetch.timetables import companies_gone, places_kept, timetable_check
from lix_pipeline.refresh import run as run_mod
from lix_pipeline.refresh.plan import RefreshPlan
from lix_pipeline.refresh.run import RefreshFailed
from lix_pipeline.stage.periods import period_of
from lix_pipeline.stage.transport import gtfs_reference_day

FILES = ["agency.txt", "calendar.txt", "calendar_dates.txt", "routes.txt", "stops.txt",
         "stop_times.txt", "trips.txt"]  # fmt: skip
# Towns 80 km and more apart; a bus calls at each of a town's 20 stops
TOWNS = {"Ipswich": (1.155, 52.059), "Leeds": (-1.549, 53.8), "Exeter": (-3.527, 50.72)}
STOPS = 20
# 60 buses a day are 1,200 departures from a town's stops
WHOLE = [("Ipswich", "Ipswich Buses", 60), ("Leeds", "First Leeds", 200)]


def edition(buses, untimed: int = 0, end: str = "20270707", calls: int = STOPS) -> dict[str, str]:
    """A feed's files. ``buses``: (town, company, buses a day); the first ``untimed`` trips
    have no row in ``stop_times.txt``, the others call at the town's first ``calls`` stops."""
    trips, times = ["route_id,service_id,trip_id"], ["trip_id,departure_time,stop_id,pickup_type"]
    companies = sorted({company for _, company, _ in buses})
    n = 0
    for town, company, count in buses:
        for i in range(count):
            trips.append(f"{companies.index(company)},week,t{n}")
            if n >= untimed:
                minute = f"{8 + i // 60:02d}:{i % 60:02d}:00"
                times += [f"t{n},{minute},{town}{s},0" for s in range(calls)]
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


def drop_archives(network) -> None:
    """The connection goes in the middle of every archive, and of nothing else."""
    whole = requests.Response.iter_content

    def iter_content(response, chunk_size=1, **options):
        for chunk in whole(response, chunk_size, **options):
            if chunk.startswith(b"PK"):
                yield chunk[:2]
                raise requests.ConnectionError("the connection was dropped")
            yield chunk

    network.setattr(requests.Response, "iter_content", iter_content)


class Feed:
    """The publisher's file, the lock and the folder it is fetched to."""

    def __init__(self, httpserver, data: Path, lock: dict, slug: str = "bods_gtfs"):
        self.server, self.lock, self.slug = httpserver, lock, slug
        self.folder = data / "raw" / slug
        self.registry = {
            slug: DatasetSpec(
                title="Timetables", theme="transport", coverage=["E"], format="zip",
                access={"type": "http", "url": httpserver.url_for("/all")}, extract=FILES,
                description="d", licence="OGL-3.0", attribution="a", cadence="daily",
            )
        }  # fmt: skip

    def publish(self, files: dict[str, str] | bytes, modified: str | None = None) -> None:
        self.server.clear()
        self.server.expect_request("/all").respond_with_data(
            files if isinstance(files, bytes) else archive(files),
            headers={"Last-Modified": modified} if modified else None,
        )

    def fetch(self, **options) -> dict:
        return fetch(self.slug, registry=self.registry, revalidate=True, **options)

    def files(self) -> dict[str, str]:
        found = (p for p in self.folder.glob("**/*") if p.is_file() and p.name != ".meta.json")
        return {str(p.relative_to(self.folder)): p.read_text() for p in found}

    def holds(self, files: dict[str, str]) -> bool:
        """The folder has these files and nothing else, and says that it is complete."""
        beside = [p.name for p in self.folder.parent.glob(".*/*")]
        return self.files() == files and beside == [] and _read_meta(self.folder)["completed"]


@pytest.fixture
def lock(tmp_path, monkeypatch) -> dict:
    """An empty data folder, and a lockfile in memory."""
    monkeypatch.setenv("LIX_DATA_DIR", str(tmp_path))
    lock: dict = {}
    for module in (fetch_mod, run_mod):
        monkeypatch.setattr(module, "read_lock", lambda: copy.deepcopy(lock))
        monkeypatch.setattr(
            module, "update_entry", lambda slug, k, v: lock.setdefault(slug, {}).update({k: v})
        )
    return lock


@pytest.fixture
def feed(tmp_path, httpserver, lock):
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
    (warning,) = feed.fetch()["warnings"]
    assert feed.holds(edition(WHOLE))
    assert "the edition on disk is incomplete" in caplog.text
    assert warning.startswith("not compared, the edition before it was incomplete: bods_gtfs: 100")


def test_an_interrupted_download_does_not_forget_the_edition_on_disk(feed, monkeypatch):
    """The next try is compared with it all the same."""

    feed.publish(edition(WHOLE))
    feed.fetch()
    feed.publish(edition([WHOLE[1]]))
    with monkeypatch.context() as network:
        drop_archives(network)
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


@pytest.fixture
def refresh(monkeypatch):
    """``lix refresh`` of made-up sources, with nothing to stage and nothing to build."""
    planning = run_mod.planning
    monkeypatch.setattr(run_mod, "load_indicators", lambda: SimpleNamespace(indicators={}))
    monkeypatch.setattr(run_mod, "stagers", lambda: {})
    monkeypatch.setattr(planning, "make_plan", lambda *a, **k: RefreshPlan(nations=["E"]))
    monkeypatch.setattr(planning, "serve_step", lambda force: None)
    monkeypatch.setattr(planning, "tiles_step", lambda lock, nations, force: None)
    monkeypatch.setattr(
        "lix_pipeline.qa.validate.VALIDATORS",
        {"indicators": lambda: [], "serve": lambda: [], "places": lambda: []},
    )

    def run(registry: dict, **options) -> dict:
        monkeypatch.setattr(run_mod, "load_registry", lambda: registry)
        monkeypatch.setattr(planning, "slugs_in_scope", lambda registry, nations: list(registry))
        return run_mod.refresh(**options)

    return run


def last_log(data: Path) -> dict:
    """The log of the last refresh, as it is on disk."""
    return json.loads(max((data / "logs").glob("refresh-*.json")).read_text())


def test_a_refresh_goes_on_from_the_last_edition_and_says_why(feed, refresh, monkeypatch):
    feed.publish(edition(WHOLE))
    feed.fetch()
    before = copy.deepcopy(feed.lock)
    feed.publish(edition([WHOLE[1]]))

    def resolve(slug, spec, session):
        feed.lock[slug]["resolved"] = {**feed.lock[slug]["resolved"], "version": "January"}
        return feed.lock[slug]["resolved"]

    monkeypatch.setattr(run_mod, "resolve_and_lock", resolve)
    log = refresh(feed.registry)
    assert log["kept"] == ["bods_gtfs"] and log["failures"] == [] and "outages" not in log
    assert "Ipswich Buses (1,200 to 0)" in log["refused"]["bods_gtfs"]
    # The lock names the edition that the folder holds
    assert feed.lock == before and feed.holds(edition(WHOLE))


class Translink(Feed):
    """OpenDataNI's page of Ulsterbus's timetables: every edition has an address of its own,
    and the old ones stay where they were."""

    TOWNS = {"Belfast": (-5.93, 54.6), "Derry": (-7.3, 55.0)}

    def __init__(self, httpserver, data: Path, lock: dict):
        super().__init__(httpserver, data, lock, "translink_ulsterbus_txc")
        self.registry = {
            self.slug: DatasetSpec(
                title="Ulsterbus", theme="transport", coverage=["N"], format="zip",
                access={"type": "ckan", "api": httpserver.url_for("/api"), "package": "bus",
                        "resource_regex": r"\.zip$"},
                extract=["*.xml"], description="d", licence="OGL-3.0", attribution="a",
                cadence="monthly",
            )
        }  # fmt: skip
        self.resources: list[dict] = []
        self.archives: dict[str, bytes] = {}
        page = {"result": {"resources": self.resources}}
        httpserver.expect_request("/api/package_show").respond_with_handler(
            lambda request: Response(json.dumps(page), mimetype="application/json")
        )
        httpserver.expect_request(re.compile("/download/.*")).respond_with_handler(
            lambda request: Response(self.archives[request.path])
        )

    def publish(self, day: str, buses: dict[str, int], first: int = 8) -> str:
        """The edition of ``day`` ("11-nov-26"), with so many buses a day in each town, from
        the hour ``first`` on; its address."""
        path = f"/download/ulsterbus-txc-{day}.zip"
        self.archives[path] = archive({f"Ulsterbus {day}/TXC.xml": self.document(buses, first)})
        url = self.server.url_for(path)
        self.resources[:] = [{"name": "Ulsterbus timetables", "url": url, "last_modified": day}]
        return url

    def document(self, buses: dict[str, int], first: int) -> str:
        stops = sections = patterns = journeys = ""
        for town, (lon, lat) in self.TOWNS.items():
            stops += "".join(
                f"<AnnotatedStopPointRef><StopPointRef>{town}{i}</StopPointRef>"
                f"<CommonName>{town}</CommonName><Location><Longitude>{lon}</Longitude>"
                f"<Latitude>{lat + i / 1000}</Latitude></Location></AnnotatedStopPointRef>"
                for i in range(STOPS)
            )
            links = "".join(
                f"<JourneyPatternTimingLink><From><StopPointRef>{town}{i}</StopPointRef></From>"
                f"<To><StopPointRef>{town}{i + 1}</StopPointRef></To><RunTime>PT1M</RunTime>"
                "</JourneyPatternTimingLink>"
                for i in range(STOPS - 1)
            )
            sections += f'<JourneyPatternSection id="S{town}">{links}</JourneyPatternSection>'
            patterns += (
                f'<JourneyPattern id="P{town}"><JourneyPatternSectionRefs>S{town}'
                "</JourneyPatternSectionRefs></JourneyPattern>"
            )
            journeys += "".join(
                f"<VehicleJourney><ServiceRef>U</ServiceRef><JourneyPatternRef>P{town}"
                f"</JourneyPatternRef><DepartureTime>{first + i // 60:02d}:{i % 60:02d}:00"
                "</DepartureTime></VehicleJourney>"
                for i in range(buses.get(town, 0))
            )
        return (
            '<TransXChange xmlns="http://www.transxchange.org.uk/">'
            f"<StopPoints>{stops}</StopPoints>"
            f"<JourneyPatternSections>{sections}</JourneyPatternSections>"
            "<Services><Service><ServiceCode>U</ServiceCode><OperatingPeriod>"
            "<StartDate>2026-11-09</StartDate><EndDate>2027-06-30</EndDate></OperatingPeriod>"
            "<OperatingProfile><RegularDayType><DaysOfWeek><MondayToFriday/></DaysOfWeek>"
            f"</RegularDayType></OperatingProfile><StandardService>{patterns}</StandardService>"
            f"</Service></Services><VehicleJourneys>{journeys}</VehicleJourneys></TransXChange>"
        )

    def edition(self) -> list[str]:
        """The folders of the files on disk, each of which names its edition."""
        return sorted({name.split("/")[0] for name in self.files()})


NOVEMBER, JANUARY = "11-nov-26", "07-jan-27"


@pytest.fixture
def translink(tmp_path, httpserver, lock):
    """Ulsterbus with its edition of November on disk; that of January lacks Derry."""
    feed = Translink(httpserver, tmp_path, lock)
    feed.november = feed.publish(NOVEMBER, {"Belfast": 200, "Derry": 60})
    feed.fetch()
    feed.january = feed.publish(JANUARY, {"Belfast": 210})
    return feed


def test_a_new_edition_of_translinks_replaces_every_file_of_the_last(translink, refresh):
    """Their names differ from one edition to the next, and the reader takes all it finds."""
    assert translink.edition() == [f"Ulsterbus {NOVEMBER}"]
    # As many buses, each at another time: the last edition was read with the new one's
    # archive beside it, counted as both together, and every new timetable was refused
    january = translink.publish(JANUARY, {"Belfast": 200, "Derry": 60}, first=12)
    log = refresh(translink.registry)
    assert "refused" not in log and log["changed_sources"] == [translink.slug]
    assert translink.edition() == [f"Ulsterbus {JANUARY}"]
    assert translink.lock[translink.slug]["fetched"]["version"] == january


def test_force_takes_the_edition_that_was_refused(translink, refresh):
    """Where every edition has an address of its own, the lock names the last one's again
    after a refusal: what `--force` then fetched was the old file."""
    log = refresh(translink.registry)
    assert "1 of 2 places lose" in log["refused"][translink.slug]
    assert translink.edition() == [f"Ulsterbus {NOVEMBER}"]
    assert translink.lock[translink.slug]["resolved"]["url"] == translink.november
    # Derry's buses are really gone: a person says so, as the refusal advises
    translink.fetch(force=True)
    assert translink.edition() == [f"Ulsterbus {JANUARY}"]
    entry = translink.lock[translink.slug]
    assert entry["resolved"]["url"] == entry["fetched"]["version"] == translink.january
    # and the next refresh has nothing to refuse
    log = refresh(translink.registry)
    assert "refused" not in log and log["changed_sources"] == []
    assert translink.edition() == [f"Ulsterbus {JANUARY}"]


def test_force_locks_the_edition_it_takes_under_its_own_version(
    tmp_path, httpserver, lock, refresh
):
    """Ireland's timetable has one address, and its version is the day it was changed."""
    nta = Feed(httpserver, tmp_path, lock, "nta_gtfs")
    november, january = "Thu, 12 Nov 2026 10:00:00 GMT", "Thu, 07 Jan 2027 10:00:00 GMT"
    nta.publish(edition(WHOLE), november)
    nta.fetch()
    nta.publish(edition([WHOLE[1]]), january)
    assert "Ipswich Buses" in refresh(nta.registry)["refused"]["nta_gtfs"]
    assert lock["nta_gtfs"]["resolved"]["version"] == november
    nta.fetch(force=True)
    assert nta.holds(edition([WHOLE[1]]))
    assert lock["nta_gtfs"]["resolved"]["version"] == january
    assert lock["nta_gtfs"]["fetched"]["version"] == january
    assert "refused" not in refresh(nta.registry)


def test_a_refused_edition_does_not_stay_in_the_lock_after_force(translink):
    translink.publish(JANUARY, {})  # no journeys: not even force takes it
    with pytest.raises(IncompleteEdition):
        translink.fetch(force=True)
    assert translink.edition() == [f"Ulsterbus {NOVEMBER}"]
    assert translink.lock[translink.slug]["resolved"]["url"] == translink.november


def test_a_download_that_drops_leaves_the_lock_as_it_was(translink, monkeypatch):
    """Force writes January's edition into the lock first. When the connection then went,
    November's timetable was said to be January's until the next refresh (#528)."""
    with monkeypatch.context() as network:
        drop_archives(network)
        with pytest.raises(requests.ConnectionError):
            translink.fetch(force=True)
    assert translink.lock[translink.slug]["resolved"]["url"] == translink.november
    assert translink.edition() == [f"Ulsterbus {NOVEMBER}"]
    translink.fetch(force=True)
    assert translink.lock[translink.slug]["resolved"]["url"] == translink.january
    assert translink.edition() == [f"Ulsterbus {JANUARY}"]


@pytest.mark.parametrize("why", ["stopped while it waits", "no locks here", "read only"])
def test_a_forced_fetch_that_never_got_the_hold_leaves_the_lock_as_it_was(
    translink, monkeypatch, why
):
    """The new edition was locked before the wait, and nothing put the last one's back."""
    before = dict(translink.lock[translink.slug]["resolved"])

    def flock(holder, how):
        if why == "no locks here":
            raise OSError(errno.ENOTSUP, "Operation not supported")
        if how & fcntl.LOCK_NB:
            raise BlockingIOError  # another process has it
        raise KeyboardInterrupt

    monkeypatch.setattr(http.fcntl, "flock", flock)
    if why == "read only":  # the file that is held cannot be opened
        holder = translink.folder.with_name(f".{translink.slug}.lock")
        holder.unlink()
        holder.mkdir()
    with pytest.raises((OSError, KeyboardInterrupt)):
        translink.fetch(force=True)
    assert translink.lock[translink.slug]["resolved"] == before
    assert translink.edition() == [f"Ulsterbus {NOVEMBER}"]


@pytest.fixture
def nta(tmp_path, httpserver, lock):
    """Ireland's timetable: one address, and the day it was changed for a version. That of
    November is on disk, and January's is at the publisher's."""
    feed = Feed(httpserver, tmp_path, lock, "nta_gtfs")
    feed.november, feed.january = (
        "Thu, 12 Nov 2026 10:00:00 GMT", "Thu, 07 Jan 2027 10:00:00 GMT",
    )  # fmt: skip
    feed.editions = [edition([(t, c, 2) for t, c, _ in WHOLE]), edition(WHOLE)]
    feed.publish(feed.editions[0], feed.november)
    feed.fetch()
    feed.publish(feed.editions[1], feed.january)
    return feed


def test_a_dropped_download_goes_on_under_the_version_it_was_resolved_to(nta, monkeypatch):
    """`lix resolve`, a fetch whose connection goes, and a fetch again: the lock had gone
    back to November in between, and January's file was taken under that name."""
    fetch_mod.resolve_and_lock(nta.slug, nta.registry[nta.slug], requests.Session())
    with monkeypatch.context() as network:
        drop_archives(network)
        with pytest.raises(requests.ConnectionError):
            fetch(nta.slug, registry=nta.registry)
    assert nta.lock[nta.slug]["resolved"]["version"] == nta.january
    fetch(nta.slug, registry=nta.registry)
    assert nta.holds(nta.editions[1])
    assert _read_meta(nta.folder)["version"] == nta.january
    entry = nta.lock[nta.slug]
    assert entry["resolved"]["version"] == entry["fetched"]["version"] == nta.january


def test_a_dropped_force_leaves_the_last_edition_as_it_was(nta, monkeypatch):
    """A fetch without force then finished the download, under November's version."""
    before, notes = dict(nta.lock[nta.slug]["resolved"]), _read_meta(nta.folder)
    with monkeypatch.context() as network:
        drop_archives(network)
        with pytest.raises(requests.ConnectionError):
            nta.fetch(force=True)
    assert nta.lock[nta.slug]["resolved"] == before
    fetch(nta.slug, registry=nta.registry)
    assert nta.holds(nta.editions[0]) and _read_meta(nta.folder) == notes
    assert nta.lock[nta.slug]["resolved"] == before
    nta.fetch(force=True)
    assert nta.holds(nta.editions[1])
    assert nta.lock[nta.slug]["resolved"]["version"] == nta.january


def test_a_dropped_force_puts_back_only_what_it_wrote(nta, monkeypatch):
    """What `lix resolve` had written before stays, and the next fetch follows it."""
    fetch_mod.resolve_and_lock(nta.slug, nta.registry[nta.slug], requests.Session())
    before = dict(nta.lock[nta.slug]["resolved"])
    with monkeypatch.context() as network:
        drop_archives(network)
        with pytest.raises(requests.ConnectionError):
            nta.fetch(force=True)
    assert nta.lock[nta.slug]["resolved"] == before
    fetch(nta.slug, registry=nta.registry)
    assert nta.holds(nta.editions[1])
    assert _read_meta(nta.folder)["version"] == nta.january


def test_a_forced_fetch_that_stops_leaves_the_edition_another_process_took(translink, monkeypatch):
    """It waited for that process, which has locked the new edition with good reason."""

    @contextlib.contextmanager
    def stopped(slug):
        monkeypatch.setattr(fetch_mod, "sole_fetch", http.sole_fetch)
        translink.fetch(force=True)  # the other process, to its end
        raise KeyboardInterrupt
        yield

    monkeypatch.setattr(fetch_mod, "sole_fetch", stopped)
    with pytest.raises(KeyboardInterrupt):
        translink.fetch(force=True)
    assert translink.edition() == [f"Ulsterbus {JANUARY}"]
    assert translink.lock[translink.slug]["resolved"]["url"] == translink.january


def test_a_refresh_that_stops_says_what_it_refused(translink, refresh, tmp_path):
    """Another source fails on the same night, and without --keep-going the run ends there:
    its log said nothing of the timetable, and the lock went on naming the refused one."""
    gone = DatasetSpec(
        title="Gone", theme="safety", coverage=["N"], format="csv",
        access={"type": "http", "url": translink.server.url_for("/gone.csv")},
        description="d", licence="OGL-3.0", attribution="a", cadence="monthly",
    )  # fmt: skip
    translink.server.expect_request("/gone.csv").respond_with_data("", status=404)
    sources = {**translink.registry, "gone": gone}
    for _night in range(2):  # the second begins from the lock that the first one left
        with pytest.raises(RefreshFailed, match="gone"):
            refresh(sources)
        log = last_log(tmp_path)
        assert "1 of 2 places lose" in log["refused"][translink.slug]
        assert log["kept"] == [translink.slug]
        assert translink.lock[translink.slug]["resolved"]["url"] == translink.november


def test_the_lock_names_the_edition_on_disk_whatever_it_named_before(translink, refresh):
    """A dry run writes tonight's edition into the lock, and a run that is killed leaves it
    there: November's timetable was then said to be January's."""
    slug, spec = translink.slug, translink.registry[translink.slug]
    refresh(translink.registry, dry_run=True)
    assert translink.lock[slug]["resolved"]["url"] == translink.january
    assert slug in refresh(translink.registry)["refused"]
    assert translink.lock[slug]["resolved"]["url"] == translink.november
    assert period_of(slug, spec, translink.lock[slug])["label"] == "November 2026"
    # Nor does a fetch by itself leave the refused one there
    fetch_mod.resolve_and_lock(slug, spec, requests.Session())
    with pytest.raises(IncompleteEdition):
        translink.fetch()
    assert translink.lock[slug]["resolved"]["url"] == translink.november


@contextlib.contextmanager
def before_every_line(do):
    """Call ``do`` before each line that the download engine runs."""

    def line(frame, event, arg):
        if event == "line":
            do()
        return line

    def call(frame, event, arg):
        return line if frame.f_code.co_filename == http.__file__ else None

    tracer = sys.gettrace()
    sys.settrace(call)
    try:
        yield
    finally:
        sys.settrace(tracer)


class Swap:
    """November's edition on disk and January's at the publisher's, watched from the end of
    the download on. The check passes everything and notes what it was given."""

    def __init__(self, feed, monkeypatch, january: bytes | None = None):
        self.feed, self.compared = feed, []
        self.editions = [edition([(t, c, 2) for t, c, _ in WHOLE]), edition([WHOLE[1]])]
        monkeypatch.setattr(fetch_mod, "timetable_check", lambda slug: self.check)
        self.sums = []
        for files in self.editions:
            data = archive(files) if files is self.editions[0] or january is None else january
            self.sums.append(hashlib.sha256(data).hexdigest())
            feed.publish(data)
            if files is self.editions[0]:
                feed.fetch()
        self.archive = feed.folder / "bods_gtfs.zip"
        self.lines = 0

    def check(self, new: Path, last: Path | None) -> list[str]:
        self.compared.append(last is not None and (last / "trips.txt").exists())
        return []

    def true(self) -> bool:
        """The folder holds the edition its notes name, whole, or they say incomplete."""
        notes = _read_meta(self.feed.folder)
        if not notes.get("completed"):
            return True
        files = {n: t for n, t in self.feed.files().items() if n in FILES}
        held = self.editions[self.sums.index(notes["sha256"])]
        return files == held and sorted(notes["extracted"]) == sorted(held)

    def fetch(self, do, **options) -> None:
        def at_line():
            self.lines += self.lines > 0 or self.archive.exists()
            if self.lines:
                do(self.lines)

        with before_every_line(at_line):
            self.feed.fetch(**options)


def test_the_notes_are_true_at_every_moment_of_a_swap(feed, monkeypatch):
    """A process can be killed before any line, with no chance to put things right: what it
    leaves is looked at there, line by line."""
    swap = Swap(feed, monkeypatch)
    lies = []

    def look(line: int) -> None:
        if not swap.true():
            lies.append(line)

    swap.fetch(look)
    assert swap.lines > 40 and lies == []
    assert feed.holds(swap.editions[1])


def test_a_stop_at_any_moment_of_a_swap_loses_no_edition(tmp_path, httpserver, lock, monkeypatch):
    """Ctrl-C, a full disk or an error before any line: afterwards the notes are true, and
    the next fetch takes the new edition, compared with the last one."""
    import shutil

    line, ended = 0, False
    while not ended:
        line += 1
        shutil.rmtree(tmp_path / "raw", ignore_errors=True)
        lock.clear()
        feed = Feed(httpserver, tmp_path, lock)
        swap = Swap(feed, monkeypatch)

        def stop(now: int, at: int = line) -> None:
            if now == at:
                raise KeyboardInterrupt

        try:
            swap.fetch(stop)
            ended = True
        except KeyboardInterrupt:
            assert swap.true(), f"line {line}"
        swap.compared.clear()
        feed.fetch()
        assert feed.holds(swap.editions[1]), f"line {line}"
        assert _read_meta(feed.folder)["sha256"] == swap.sums[1]
        assert lock["bods_gtfs"]["fetched"]["sha256"] == swap.sums[1]
        assert all(swap.compared), f"line {line}"
    assert line > 40


def test_a_forced_fetch_that_stops_at_any_moment_leaves_one_edition(
    tmp_path, httpserver, lock, monkeypatch
):
    """And nothing beside it: Translink's reader looks into archives too."""
    import shutil

    line, ended = 0, False
    while not ended:
        line += 1
        shutil.rmtree(tmp_path / "raw", ignore_errors=True)
        lock.clear()
        feed = Feed(httpserver, tmp_path, lock)
        swap = Swap(feed, monkeypatch)

        def stop(now: int, at: int = line) -> None:
            if now == at:
                raise KeyboardInterrupt

        try:
            swap.fetch(stop, force=True)
            ended = True
        except KeyboardInterrupt:
            pass
        fetch("bods_gtfs", registry=feed.registry)
        notes = _read_meta(feed.folder)
        assert notes["completed"] and feed.holds(swap.editions[swap.sums.index(notes["sha256"])])
        assert set(feed.files()) == set(FILES), f"line {line}"
    assert line > 40


def test_a_process_killed_between_the_two_moves_loses_no_edition(feed, monkeypatch):
    """The folder is empty for that moment: the last edition waits beside it."""
    swap = Swap(feed, monkeypatch)
    raw = feed.folder.parent
    (raw / ".outgoing").mkdir(exist_ok=True)
    feed.folder.rename(raw / ".outgoing" / "bods_gtfs")
    swap.compared.clear()
    feed.fetch()
    assert swap.compared == [True] and feed.holds(swap.editions[1])


def waits(caplog) -> bool:
    return "is fetching it: waiting for that to end" in caplog.text


def test_two_fetches_at_the_same_time_lose_no_edition(feed, monkeypatch, caplog):
    """The second cleared away the files that the first was still checking. The first then
    passed them, and moved in an empty folder whose notes said that it was complete."""
    swap = Swap(feed, monkeypatch)
    checking, go_on = threading.Event(), threading.Event()
    swap.compared.clear()

    def check(new: Path, last: Path | None) -> list[str]:
        first = not checking.is_set()
        checking.set()
        if first:
            go_on.wait(30)
        return swap.check(new, last)

    monkeypatch.setattr(fetch_mod, "timetable_check", lambda slug: check)
    failed = []

    def run() -> None:
        try:
            feed.fetch()
        except BaseException as e:
            failed.append(e)

    one, two = threading.Thread(target=run), threading.Thread(target=run)
    one.start()
    assert checking.wait(30)
    two.start()
    while two.is_alive() and not waits(caplog):
        time.sleep(0.01)
    go_on.set()
    one.join(30)
    two.join(30)
    assert failed == [] and feed.holds(swap.editions[1])
    assert _read_meta(feed.folder)["sha256"] == swap.sums[1]
    assert feed.lock["bods_gtfs"]["fetched"]["sha256"] == swap.sums[1]


def test_a_fetch_waits_for_another_process_and_says_which(feed, caplog):
    """Until that one ends, however it ends: nothing is left behind that holds the feed."""
    feed.publish(edition(WHOLE))
    code = (
        "import time; from lix_pipeline.fetch.http import sole_fetch\n"
        "with sole_fetch('bods_gtfs'): print('held', flush=True); time.sleep(60)"
    )
    other = subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.PIPE, text=True)
    try:
        assert other.stdout.readline() == "held\n"
        fetching = threading.Thread(target=feed.fetch)
        fetching.start()
        while fetching.is_alive() and not waits(caplog):
            time.sleep(0.01)
        assert f"Process {other.pid} is fetching it" in caplog.text
        assert not feed.folder.exists()
        other.send_signal(signal.SIGKILL)
        fetching.join(30)
    finally:
        other.kill()
        other.wait()
    assert feed.holds(edition(WHOLE))


def test_no_folder_without_its_files_says_that_it_is_complete(feed, monkeypatch):
    """Whatever takes the new files away before they are moved in."""
    import shutil

    swap = Swap(feed, monkeypatch)

    def check(new: Path, last: Path | None) -> list[str]:
        shutil.rmtree(new)
        return []

    monkeypatch.setattr(fetch_mod, "timetable_check", lambda slug: check)
    with pytest.raises(RuntimeError, match="files of the new edition are gone"):
        feed.fetch()
    assert feed.holds(swap.editions[0])
    # A folder that an earlier version left like this is not taken at its word
    monkeypatch.setattr(fetch_mod, "timetable_check", lambda slug: swap.check)
    for name in FILES:
        (feed.folder / name).unlink()
    fetch("bods_gtfs", registry=feed.registry)
    assert feed.holds(swap.editions[1])


def test_two_folders_without_notes_are_left_to_a_person(feed, monkeypatch):
    swap = Swap(feed, monkeypatch)
    outgoing = feed.folder.parent / ".outgoing" / "bods_gtfs"
    outgoing.parent.mkdir(exist_ok=True)
    feed.folder.rename(outgoing)
    feed.folder.mkdir()
    (feed.folder / "stops.txt").write_text("somebody's")
    with pytest.raises(RuntimeError, match="Look at both and delete one"):
        feed.fetch()
    assert (outgoing / "trips.txt").read_text() == swap.editions[0]["trips.txt"]
    assert (feed.folder / "stops.txt").read_text() == "somebody's"


def test_an_archive_that_has_a_name_twice_is_taken(feed, monkeypatch):
    """The second file of the name could not be moved, at every fetch again."""
    files = edition([WHOLE[1]])
    twice = io.BytesIO(archive(files))
    with (
        zipfile.ZipFile(twice, "a") as zf,
        pytest.warns(UserWarning, match="Duplicate name"),
    ):
        zf.writestr("trips.txt", files["trips.txt"])
    swap = Swap(feed, monkeypatch, twice.getvalue())
    feed.fetch()
    assert _read_meta(feed.folder)["sha256"] == swap.sums[1] and feed.holds(files)


def test_a_feed_without_a_departure_is_refused_by_name(feed, refresh):
    """No trip on the reference day, or trips without times: the run ended in an error about
    a format string, and named nothing."""
    whole = edition(WHOLE)
    feed.publish(whole)
    feed.fetch()
    no_day = whole | {
        "calendar.txt": whole["calendar.txt"].replace("1,1,1,1,1,0,0", "0,0,0,0,0,0,0")
    }
    rows = whole["stop_times.txt"].splitlines()
    no_times = whole | {
        "stop_times.txt": "\n".join(
            [rows[0], *[",".join([r.split(",")[0], "", *r.split(",")[2:]]) for r in rows[1:]]]
        )
    }
    no_calendar = whole | {"calendar.txt": whole["calendar.txt"].splitlines()[0] + "\n"}
    for files, reason in (
        (no_day, "no departures between 07:00 and 19:00 on 01 December 2026"),
        (no_times, "no departures between 07:00 and 19:00 on 01 December 2026"),
        (no_calendar, "calendar.txt names no days"),
    ):
        feed.publish(files)
        log = refresh(feed.registry)
        assert log["refused"]["bods_gtfs"].startswith(f"bods_gtfs: {reason}")
        assert log["failures"] == [] and feed.holds(whole)


def test_a_translink_file_without_journeys_is_refused_by_name(translink, refresh):
    translink.publish(JANUARY, {})
    log = refresh(translink.registry)
    assert log["refused"][translink.slug].startswith("translink_ulsterbus_txc: no departures")
    assert translink.edition() == [f"Ulsterbus {NOVEMBER}"]


# 46,000 departures in Leeds; each company's are its buses times the 20 stops
LEEDS = [("Leeds", "First Leeds", 600), ("Leeds", "Harrogate Bus", 600),
         ("Leeds", "Yorkshire Buses", 600), ("Leeds", "Arriva Yorkshire", 500)]  # fmt: skip


@pytest.mark.parametrize(
    ("after", "warnings"),
    [
        # A fifth of a city, and no place loses a quarter
        (
            edition(LEEDS[:3]),
            [
                "daytime departures fall by 22% (46,000 to 36,000)",
                "companies that lose more than half of their departures: "
                "Arriva Yorkshire (10,000 to 0)",
            ],
        ),
        # Every bus of the country without its last five stops
        (
            edition(LEEDS, calls=15),
            [
                "daytime departures fall by 25% (46,000 to 34,500)",
                "stops per trip fall by 25% (20.0 to 15.0)",
            ],
        ),
        # Within what a new edition may lose: a tenth of the buses, and of the stops
        (edition([(t, c, n * 9 // 10) for t, c, n in LEEDS]), None),
        (edition(LEEDS, calls=18), None),
    ],
)
def test_what_an_edition_loses_below_the_bar_is_in_the_refreshs_log(
    feed, refresh, tmp_path, after, warnings
):
    feed.publish(edition(LEEDS))
    feed.fetch()
    feed.publish(after)
    refresh(feed.registry)
    assert feed.holds(after)
    assert last_log(tmp_path).get("warnings") == (warnings and {"bods_gtfs": warnings})
    # The run that builds the pack may be a later one, which finds the same file
    log = refresh(feed.registry)
    assert log["changed_sources"] == []
    assert log.get("warnings") == (warnings and {"bods_gtfs": warnings})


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
    assert companies_gone(before, after) == ["B (9,000 to 4,499)", "C (1,000 to 0)"]
    assert companies_gone(before, after, at_least=9_000) == ["B (9,000 to 4,499)"]
