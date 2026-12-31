"""TransXChange timetables → weekday daytime departures per stop (Translink's files).

TransXChange describes a service as journey patterns (ordered timing links between stops
with run and wait times) and vehicle journeys (a pattern, a departure time and the days
it runs). Northern Ireland publishes no GTFS, so this reader produces the same table as
the GTFS one: every stop with its departures on a reference Tuesday between 07:00 and
19:00 where passengers can board. Read with the standard library's iterparse: the Metro
file is 136 MB.

A file holds several timetables, one after the other: Metro's of 10 September 2026 had the
fortnight to 20 September beside the one from 21 September, and Ulsterbus's of 12 November
had Christmas Eve's. A journey counts when its service is in force on the reference day
(``OperatingPeriod``), its profile has that weekday, and no date range takes the day away
(``SpecialDaysOperation``: how Translink writes school terms). Not read: the holidays of an
organisation (``ServicedOrganisationDayType``, Ulster University's on ten journeys of the
234) and ``BankHolidayOperation`` (the reference day is not one).
"""

import re
import statistics
import zipfile
from collections import Counter
from collections.abc import Iterable
from datetime import date, datetime
from pathlib import Path
from typing import NamedTuple
from xml.etree import ElementTree as ET

import polars as pl

from lix_core.log import setup_logging
from lix_pipeline.fetch.outage import IncompleteEdition

logger = setup_logging("stage.txc")

NS = "{http://www.transxchange.org.uk/}"
DAYTIME_S = (7 * 3600, 19 * 3600)
WEEK = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
# DaysOfWeek elements → the weekdays they stand for (Monday is 0)
WEEKDAYS = {
    **{day: {i} for i, day in enumerate(WEEK)},
    **{f"Not{day}": set(range(7)) - {i} for i, day in enumerate(WEEK)},
    "MondayToFriday": set(range(5)),
    "Weekdays": set(range(5)),
    "MondayToSaturday": set(range(6)),
    "MondayToSunday": set(range(7)),
    "Weekend": {5, 6},
}
PICKUPS = {None, "", "pickUp", "pickUpAndSetDown"}
_DURATION = re.compile(r"P(?:(\d+)D)?T?(?:(\d+)H)?(?:(\d+)M)?(?:(\d+(?:\.\d+)?)S)?")


def seconds(duration: str | None) -> float:
    """``PT1M30S`` → 90."""
    if not duration:
        return 0.0
    m = _DURATION.fullmatch(duration.strip())
    if not m:
        raise ValueError(f"Cannot read duration {duration!r}")
    d, h, mi, s = (float(x) if x else 0.0 for x in m.groups())
    return d * 86400 + h * 3600 + mi * 60 + s


def _text(el, path: str) -> str | None:
    found = el.find(path)
    return found.text.strip() if found is not None and found.text else None


def _date_range(el) -> tuple[date, date] | None:
    """The StartDate and EndDate of an element, both included; without an end it is open."""
    start, end = _text(el, f"{NS}StartDate"), _text(el, f"{NS}EndDate")
    if not start:
        return None
    return date.fromisoformat(start), date.fromisoformat(end) if end else date.max


class _Days(NamedTuple):
    """The days an OperatingProfile names: its weekdays (None when it states none, and the
    service's are meant), and the date ranges it adds and takes away."""

    weekdays: frozenset[int] | None = None
    added: tuple[tuple[date, date], ...] = ()
    removed: tuple[tuple[date, date], ...] = ()


def _days(profile) -> _Days:
    if profile is None:
        return _Days()
    weekdays = None
    days = profile.find(f"{NS}RegularDayType/{NS}DaysOfWeek")
    if days is not None:
        names = [child.tag.removeprefix(NS) for child in days]
        weekdays = frozenset(d for name in names for d in WEEKDAYS.get(name, ()))
    elif profile.find(f"{NS}RegularDayType/{NS}HolidaysOnly") is not None:
        weekdays = frozenset()
    added, removed = (
        tuple(r for el in profile.findall(path) if (r := _date_range(el)))
        for path in (
            f"{NS}SpecialDaysOperation/{NS}DaysOfOperation/{NS}DateRange",
            f"{NS}SpecialDaysOperation/{NS}DaysOfNonOperation/{NS}DateRange",
        )
    )
    return _Days(weekdays, added, removed)


class _Service(NamedTuple):
    operator: str
    lines: dict[str, str]  # line id → the name on the front of the bus
    period: tuple[date, date] | None
    days: _Days


class _Journey(NamedTuple):
    service: str
    line: str
    pattern: str
    start: float
    days: _Days


class _Timetable:
    """Everything one file contributes, collected by one pass of iterparse."""

    def __init__(self):
        self.stops: dict[str, tuple[str | None, float | None, float | None]] = {}
        self.sections: dict[str, list[tuple[str, str, float, float, bool, bool]]] = {}
        self.patterns: dict[str, tuple[str, list[str]]] = {}  # id → direction, sections
        self.services: dict[str, _Service] = {}
        self.journeys: list[_Journey] = []

    def stop_point(self, el) -> None:
        code = _text(el, f"{NS}AtcoCode") or _text(el, f"{NS}StopPointRef")
        if not code:
            return
        name = _text(el, f"{NS}Descriptor/{NS}CommonName") or _text(el, f"{NS}CommonName")
        loc = el.find(f".//{NS}Location")
        lon = lat = None
        if loc is not None:
            lon_t, lat_t = _text(loc, f"{NS}Longitude"), _text(loc, f"{NS}Latitude")
            if lon_t and lat_t:
                lon, lat = float(lon_t), float(lat_t)
        self.stops[code] = (name, lon, lat)

    def section(self, el) -> None:
        links = []
        for link in el.findall(f"{NS}JourneyPatternTimingLink"):
            frm, to = link.find(f"{NS}From"), link.find(f"{NS}To")
            if frm is None or to is None:
                continue
            links.append(
                (
                    _text(frm, f"{NS}StopPointRef") or "",
                    _text(to, f"{NS}StopPointRef") or "",
                    seconds(_text(link, f"{NS}RunTime")),
                    seconds(_text(to, f"{NS}WaitTime")),
                    _text(frm, f"{NS}Activity") in PICKUPS,
                    _text(to, f"{NS}Activity") in PICKUPS,
                )
            )
        self.sections[el.get("id", "")] = links

    def service(self, el) -> None:
        code = _text(el, f"{NS}ServiceCode") or ""
        period = el.find(f"{NS}OperatingPeriod")
        self.services[code] = _Service(
            _text(el, f"{NS}RegisteredOperatorRef") or "",
            {
                line.get("id", ""): _text(line, f"{NS}LineName") or ""
                for line in el.findall(f"{NS}Lines/{NS}Line")
            },
            _date_range(period) if period is not None else None,
            _days(el.find(f"{NS}OperatingProfile")),
        )
        for jp in el.findall(f".//{NS}JourneyPattern"):
            refs = [r.text.strip() for r in jp.findall(f"{NS}JourneyPatternSectionRefs") if r.text]
            self.patterns[jp.get("id", "")] = (_text(jp, f"{NS}Direction") or "", refs)

    def journey(self, el) -> None:
        pattern = _text(el, f"{NS}JourneyPatternRef")
        departure = _text(el, f"{NS}DepartureTime")
        if not pattern or not departure:
            return  # journeys defined by reference to another journey are rare; skipped
        h, m, s = (int(x) for x in departure.split(":")[:3])
        self.journeys.append(
            _Journey(
                _text(el, f"{NS}ServiceRef") or "",
                _text(el, f"{NS}LineRef") or "",
                pattern,
                h * 3600 + m * 60 + s,
                _days(el.find(f"{NS}OperatingProfile")),
            )
        )

    def running(self, day: date) -> list[_Journey]:
        """The journeys that run on ``day``: their service is in force, the weekday is theirs
        (or the day is added to them), and the day is not taken away."""
        out = []
        for journey in self.journeys:
            service = self.services.get(journey.service)
            if service is None:
                continue
            start, end = service.period or (date.min, date.max)
            if not start <= day <= end:
                continue
            # A journey's own weekdays replace the service's profile
            profiles = [journey.days]
            if journey.days.weekdays is None:
                profiles.append(service.days)
            if any(a <= day <= b for p in profiles for a, b in p.removed):
                continue
            if day.weekday() in (profiles[-1].weekdays or ()) or any(
                a <= day <= b for p in profiles for a, b in p.added
            ):
                out.append(journey)
        return out

    def departures(self, day: date) -> set[tuple[str, str, str, str, float]]:
        """Boardable departures between 07:00 and 19:00 on ``day``, as (stop, operator, line,
        direction, time): a line leaving a stop at a time is one departure, however many
        journeys say so, as in the GTFS reader."""
        found: set[tuple[str, str, str, str, float]] = set()
        lo, hi = DAYTIME_S
        for journey in self.running(day):
            service = self.services[journey.service]
            line = service.lines.get(journey.line) or journey.line or journey.service
            direction, sections = self.patterns.get(journey.pattern, ("", []))
            bus = (service.operator, line, direction)
            t = float(journey.start)
            first = True
            for section in sections:
                for frm, to, run, wait, from_pickup, to_pickup in self.sections.get(section, []):
                    if first:
                        if from_pickup and lo <= t < hi:
                            found.add((frm, *bus, t))
                        first = False
                    t += run + wait
                    if to_pickup and lo <= t < hi:
                        found.add((to, *bus, t))
        return found

    def calls(self, day: date) -> list[int]:
        """The stops of every journey of ``day``: one more than its links."""
        patterns = (self.patterns.get(j.pattern, ("", []))[1] for j in self.running(day))
        return [1 + sum(len(self.sections.get(s, [])) for s in refs) for refs in patterns]


def read_txc(source) -> _Timetable:
    """Parse one TransXChange document (a path or an open binary file)."""
    tt = _Timetable()
    for _event, el in ET.iterparse(source, events=("end",)):
        tag = el.tag
        if tag in (f"{NS}StopPoint", f"{NS}AnnotatedStopPointRef"):
            tt.stop_point(el)
            el.clear()
        elif tag == f"{NS}JourneyPatternSection":
            tt.section(el)
            el.clear()
        elif tag == f"{NS}Service":
            tt.service(el)
            el.clear()
        elif tag == f"{NS}VehicleJourney":
            tt.journey(el)
            el.clear()
        elif tag in (f"{NS}StopPoints", f"{NS}JourneyPatternSections", f"{NS}VehicleJourneys"):
            el.clear()
    return tt


def txc_documents(folder: Path) -> Iterable[tuple[str, object]]:
    """Every TransXChange document under ``folder``: XML files, and XML members of zips
    (Translink nests one zip per operator inside the download)."""
    for path in sorted(folder.glob("**/*.xml")):
        yield path.name, path
    for path in sorted(folder.glob("**/*.zip")):
        with zipfile.ZipFile(path) as outer:
            for name in outer.namelist():
                if name.lower().endswith(".xml"):
                    with outer.open(name) as member:
                        yield name, member
                elif name.lower().endswith(".zip"):
                    import io

                    with zipfile.ZipFile(io.BytesIO(outer.read(name))) as inner:
                        for inner_name in inner.namelist():
                            if inner_name.lower().endswith(".xml"):
                                with inner.open(inner_name) as member:
                                    yield inner_name, member


def txc_departures(folder: Path) -> pl.DataFrame:
    """Departures per stop from every TransXChange document under ``folder``, in the shape
    of the GTFS reader: stop_id, name, lon, lat, departures, per_hour, reference_day."""
    return txc_timetable(folder)[0]


def txc_timetable(folder: Path) -> tuple[pl.DataFrame, date, float]:
    """``txc_departures``, the reference day and the stops a journey of the day calls at."""
    from lix_pipeline.stage.transport import reference_tuesday

    stops: dict[str, tuple[str | None, float | None, float | None]] = {}
    timetables: list[_Timetable] = []
    for name, source in txc_documents(folder):
        tt = read_txc(source)
        stops.update({k: v for k, v in tt.stops.items() if v[1] is not None})
        timetables.append(tt)
        logger.info(f"{name}: {len(tt.journeys):,} journeys, {len(tt.stops):,} stops")
    periods = [s.period for tt in timetables for s in tt.services.values() if s.period]
    if not periods:
        raise IncompleteEdition(f"{folder.name}: no service period in its TransXChange files.")
    # One day for the folder: Ulsterbus and Goldline are two documents of one timetable
    day = reference_tuesday(
        min(p[0] for p in periods),
        max(p[1] for p in periods),
        trips_on=lambda d: sum(len(tt.running(d)) for tt in timetables),
    )
    found = set().union(*(tt.departures(day) for tt in timetables))
    counts = Counter(stop for stop, *_ in found)
    rows = [
        {
            "stop_id": code,
            "name": name,
            "lon": lon,
            "lat": lat,
            "departures": counts[code],
        }
        for code, (name, lon, lat) in stops.items()
        if code in counts
    ]
    df = pl.DataFrame(
        rows,
        schema={
            "stop_id": pl.Utf8,
            "name": pl.Utf8,
            "lon": pl.Float64,
            "lat": pl.Float64,
            "departures": pl.Int64,
        },
    )
    calls = [n for tt in timetables for n in tt.calls(day)]
    df = df.with_columns(
        (pl.col("departures") / 12).alias("per_hour"), pl.lit(day).alias("reference_day")
    )
    return df, day, statistics.fmean(calls) if calls else 0.0


def txc_stops(folder: Path) -> pl.DataFrame:
    """Every located stop of the documents under ``folder``: stop_id, name, lon, lat."""
    stops: dict[str, tuple[str | None, float | None, float | None]] = {}
    for _name, source in txc_documents(folder):
        stops.update({k: v for k, v in read_txc(source).stops.items() if v[1] is not None})
    return pl.DataFrame(
        {
            "stop_id": list(stops),
            "name": [v[0] for v in stops.values()],
            "lon": [v[1] for v in stops.values()],
            "lat": [v[2] for v in stops.values()],
        },
        schema={"stop_id": pl.Utf8, "name": pl.Utf8, "lon": pl.Float64, "lat": pl.Float64},
    )


def _unused(_: datetime) -> None:  # pragma: no cover - keeps datetime for type hints
    return None
