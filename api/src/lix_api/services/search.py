"""Find what a user means: a postcode, an LSOA/MSOA/LAD code, a place or an area name."""

import math
import re
from collections import Counter
from dataclasses import dataclass
from functools import lru_cache
from itertools import groupby, takewhile
from typing import Literal

import numpy as np
import polars as pl
from rapidfuzz import fuzz, process

from lix_api.agent.messages import message
from lix_api.models import FoundPlace, Place, Point
from lix_api.services.names import base_locale, council_name, localised
from lix_api.services.text import fold
from lix_api.store import Store, to_bng
from lix_core.text import repair_mojibake

POSTCODE = re.compile(r"^[A-Z]{1,2}\d[A-Z\d]?\d[A-Z]{2}$")
# A district ("LS6", "EC1A") is the outward code; a sector ("LS6 3") adds the inward
# code's digit. Both are read from the postcode table, so only districts that exist match
POSTCODE_DISTRICT = re.compile(r"^[A-Z]{1,2}\d[A-Z\d]?$")
POSTCODE_SECTOR = re.compile(r"^[A-Z]{1,2}\d[A-Z\d]?\d$")
# Any ONS GSS code (nation letter + entity type + 6 digits), or one minted for Ireland in
# the same shape; whether it names an LSOA or an area in this build is decided by looking
# it up
GSS = re.compile(r"^[EWSNI]\d{8}$")
# The longest text a reference may be (a postcode, a code, a place and a scope or two):
# anything longer is a mistake or an attack, not a place. REST and MCP refuse it before it
# gets here; what the assistant's tools hand over is refused here
MAX_REF = 200
# How much of one that is too long its refusal repeats
MAX_REF_SHOWN = 40
# How many "Place, Scope, Scope" parts are read: each costs a scan of every name
MAX_SCOPES = 3

# Higher wins when names score equally: "Leeds" the city beats Leeds village in Kent
# WRatio similarity a name must reach: typos ("Headingly", "Mancheser") score ~95,
# while unrelated names sharing a suffix ("Nowheresville" vs "Teesville") score ~80.
# Query and names are both folded first (see services.text), so "leeds" and "Ynys Mon"
# score 100 against "Leeds" and "Ynys Môn"
MIN_SIMILARITY = 88
# A name shorter than this matches only the query that equals it: WRatio scores two-
# and three-letter names ("Ae", "Ely") against anything that contains their letters; and
# a query shorter than it matches only the name that equals it ("UK" is no neighbourhood)
MIN_FUZZY_LETTERS = 4
# A leading article is no part of a name: "Y Rhyl" is Rhyl, "An t-Òban" is Oban, "the
# Highlands" is Highland
ARTICLE = re.compile(r"^(?:the|yr|y|an t|an|am|na h|na)[\s-]+")
# The words of "Rye East Sussex" tried as "Rye, East Sussex" when no name has them all
MAX_SPLIT_WORDS = 5
# A scope of more words than "Royal Borough of Kensington and Chelsea, UK" names nothing
MAX_SCOPE_WORDS = 8
# How far outside a council or a county a place may lie and still be written with it
NEXT_DOOR_KM = 20
# How far a near-spelling goes behind the names that begin with the words as they stand
LESS_NEARLY = 10
# A name shorter than this is no near-spelling of another when it is read out of more words
MIN_NEAR_LETTERS = 6

KIND_PRIORITY = {"nation": 7, "lad": 6, "region": 5, "City": 5, "Town": 4, "msoa": 3,
                 "Suburban Area": 3, "Village": 2, "Other Settlement": 1, "Hamlet": 0}  # fmt: skip


# The full stops inside "U.K." and "N.I."
_INITIALS = re.compile(r"\b(\w)\.(?=\w\b)")


def _reference(store: Store, text: str, what: str = "") -> str:
    """A name as the search and the scopes read it: repaired, every run of white space one
    space (the patterns below count on it), and refused when it is too long to be a name.
    Each function that takes a name from outside starts here."""
    # A name pasted from a page or a file that was decoded wrongly ("Ynys MÃ´n") is read
    # as it was written: folded as it came it is "ynys ma n", which finds the village
    # Ynys before Ynys Môn (#230)
    text = " ".join(repair_mojibake(text).split())
    if len(text) > MAX_REF:
        raise LookupError(f"Couldn't find {what}{text[:MAX_REF_SHOWN].rstrip() + '…'!r}")
    text = _once(_INITIALS.sub(r"\1", text))
    if "&" not in text:
        return text
    # "Newry, Mourne & Down" was Newry in a place called Mourne & Down
    return store.joined_names.sub(lambda name: _AMPERSAND.sub(" and ", name[0]), text)


def _once(text: str) -> str:
    """The text with a word that is said again and again in a row said once. Said twice it may be
    right: "New Town town centre", "Cupar South South East", "Perth Perth and Kinross"."""
    runs = [list(run) for _, run in groupby(text.split(" "), key=str.lower)]
    return " ".join(word for run in runs for word in (run if len(run) < 3 else run[:1]))


_AMPERSAND = re.compile(r" ?& ?")


def normalise_postcode(text: str) -> str:
    return re.sub(r"\s", "", text).upper()


def _bbox(row: dict) -> tuple[float, float, float, float] | None:
    if row.get("bbox_w") is None:
        return None
    return (row["bbox_w"], row["bbox_s"], row["bbox_e"], row["bbox_n"])


def postcode_groups(postcodes: pl.DataFrame) -> dict[str, dict[str, dict]]:
    """``{"district": {"LS6": {...}}, "sector": {"LS63": {...}}}`` from the postcode table:
    each group's postcode count, mean point, bounding box and the area of the postcode
    nearest its mean point (so a district resolves to a real neighbourhood inside it)."""
    length = pl.col("postcode_norm").str.len_chars()
    pc = postcodes.with_columns(
        pl.col("postcode_norm").str.slice(0, length - 3).alias("district"),
        pl.col("postcode_norm").str.slice(0, length - 2).alias("sector"),
    ).with_columns(
        # Central London's districts are lettered (SW1A … SW1Y, EC1A …, W1A …); people
        # call the whole "SW1" (#210). Only lettered districts belong to a prefix group
        pl.when(pl.col("district").str.contains(r"^[A-Z]{1,2}\d[A-Z]$"))
        .then(pl.col("district").str.slice(0, pl.col("district").str.len_chars() - 1))
        .alias("prefix"),
    )
    out: dict[str, dict[str, dict]] = {}
    for kind in ("district", "sector", "prefix"):
        # The postcode nearest the group's mean point names the area the group stands in
        off = (pl.col("lat") - pl.col("lat").mean().over(kind)) ** 2 + (
            pl.col("lon") - pl.col("lon").mean().over(kind)
        ) ** 2
        groups = (
            pc.filter(pl.col(kind).is_not_null())
            .with_columns(off.alias("_off"))
            .group_by(kind)
            .agg(
                pl.len().alias("count"),
                pl.col("lat").mean().alias("lat"),
                pl.col("lon").mean().alias("lon"),
                pl.col("lon").min().alias("bbox_w"),
                pl.col("lat").min().alias("bbox_s"),
                pl.col("lon").max().alias("bbox_e"),
                pl.col("lat").max().alias("bbox_n"),
                pl.col("lsoa21cd").sort_by("_off").first().alias("lsoa21cd"),
            )
        )
        out[kind] = {row[kind]: row for row in groups.iter_rows(named=True)}
    return out


def _group_place(kind: str, name: str, row: dict, locale: str | None) -> Place:
    """A sector's code has its space, as a postcode's has: "E14" is the district at Canary
    Wharf, and the sector E1 4 is Mile End. One in fourteen sectors is spelt like a district."""
    return Place(
        kind=f"postcode_{kind}", name=name, code=name, lsoa21cd=row["lsoa21cd"],
        detail=message("postcodes_count", base_locale(locale), n=f"{row['count']:,}"),
        centre=Point(lat=row["lat"], lon=row["lon"]),
        bbox=(row["bbox_w"], row["bbox_s"], row["bbox_e"], row["bbox_n"]),
    )  # fmt: skip


def lookup_postcode_group(store: Store, text: str, locale: str | None = None) -> Place | None:
    """A postcode district ("LS6") or sector ("LS6 3", "ls63") as the pack's postcodes
    know it; a sector is tried first when the text is written with its space."""
    norm = normalise_postcode(text)
    spaced = " " in text.strip()
    tries = ("sector", "district") if spaced else ("district", "sector")
    for kind in tries:
        pattern = POSTCODE_SECTOR if kind == "sector" else POSTCODE_DISTRICT
        if not pattern.match(norm):
            continue
        row = store.postcode_groups[kind].get(norm)
        if row is None and kind == "district":
            # "SW1" names no district of its own: the lettered districts it stands for
            row = store.postcode_groups.get("prefix", {}).get(norm)
        if row is None:
            continue
        name = f"{norm[:-1]} {norm[-1]}" if kind == "sector" else norm
        return _group_place(kind, name, row, locale)
    return None


def lookup_postcode(store: Store, text: str) -> Place | None:
    norm = normalise_postcode(text)
    if not POSTCODE.match(norm):
        return None
    hit = store.postcodes.filter(pl.col("postcode_norm") == norm)
    if hit.is_empty():
        return None
    row = hit.row(0, named=True)
    return Place(
        kind="postcode", name=row["postcode"], code=row["postcode"], lsoa21cd=row["lsoa21cd"],
        centre=Point(lat=row["lat"], lon=row["lon"]),
    )  # fmt: skip


def lookup_code(store: Store, text: str) -> Place | None:
    code = text.strip().upper()
    if not GSS.match(code):
        return None
    if code in store.lsoa_index:
        row = store.features.row(store.lsoa_index[code], named=True)
        return Place(
            kind="lsoa", name=row["lsoa21nm"], code=code, lsoa21cd=code,
            detail=row["msoa_name"], centre=Point(lat=row["pwc_lat"], lon=row["pwc_lon"]),
            bbox=_bbox(row),
        )  # fmt: skip
    hit = store.areas.filter(pl.col("code") == code)
    if hit.is_empty():
        return None
    row = hit.row(0, named=True)
    return _area_place(row, store=store)


def lookup_nation(store: Store, text: str, locale: str | None = None) -> Place | None:
    """A nation by its name in any language the pack knows ("Scotland", "Alba", "Yr
    Alban"): an exact match only, never a fuzzy one, so "Stirling, Scotland" is never
    read as Scotland."""
    code = store.nation_aliases.get(fold(text))
    if code is None:
        return None
    hit = store.areas.filter((pl.col("level") == "nation") & (pl.col("nation") == code))
    if hit.is_empty():
        return None
    row = hit.row(0, named=True)
    shown = text.strip() if fold(text) != fold(row["name"]) else row["name"]
    return _area_place(row, shown, store, locale)


def repeated_area_names(
    areas: pl.DataFrame, features: pl.DataFrame | None = None
) -> set[tuple[str, str, str]]:
    """(level, folded name, council) of every area whose name another area of the same
    level and council also carries: Ireland has 39 division names repeated within one
    council ("Kilmeadan" twice in Waterford, #194) and 55 small-area names ("Togher 001"
    twice in Wicklow, #210), so the council alone cannot tell them apart."""
    out: set[tuple[str, str, str]] = set()
    if "lad_nm" in areas.columns:
        dup = (
            areas.filter(pl.col("level").is_in(["lsoa", "msoa"]))
            .group_by("level", "name", "lad_nm")
            .len()
            .filter(pl.col("len") > 1)
        )
        out |= {
            (level, fold(name), lad)
            for level, name, lad in dup.select("level", "name", "lad_nm").iter_rows()
        }
    if features is not None and {"lsoa21nm", "lad_nm"} <= set(features.columns):
        small = features.group_by("lsoa21nm", "lad_nm").len().filter(pl.col("len") > 1)
        out |= {("lsoa", fold(name), lad) for name, lad, _ in small.iter_rows()}
    return out


def small_area_label(
    store, shown: str, english: str | None, lad: str | None, code: str, neighbourhood: str | None
) -> str:
    """A small area's label: "Headingley 003A (Headingley)", and with the code inside the
    one bracket when the council repeats the name: "Togher 001 (Togher, I01013732)"."""
    repeated = store is not None and ("lsoa", fold(english or shown), lad) in store.repeated_areas
    parts = [p for p in (neighbourhood, code if repeated else None) if p]
    return f"{shown} ({', '.join(parts)})" if parts else shown


def distinct_name(
    store, level: str, shown: str | None, lad: str | None, code: str, english: str | None = None
) -> str | None:
    """``shown``, with the area's code beside it when another area of the same level and
    council shares the name (``english``, the pack's name, decides): the label of a
    profile, a comparison column or a ranked row (#210)."""
    if shown is None or store is None:
        return shown
    if (level, fold(english or shown), lad) in store.repeated_areas:
        return f"{shown} ({code})"
    return shown


def _area_place(
    row: dict, name: str | None = None, store: Store | None = None, locale: str | None = None
) -> Place:
    bbox = _bbox(row)
    centre = Point(lat=(bbox[1] + bbox[3]) / 2, lon=(bbox[0] + bbox[2]) / 2) if bbox else None
    council = council_name(store, row.get("lad_nm"), locale) if store else row.get("lad_nm")
    detail = council if row["level"] == "msoa" else None
    if (
        store is not None
        and (row["level"], fold(row["name"]), row.get("lad_nm")) in store.repeated_areas
    ):
        # A name shared within the council: the code tells the areas apart
        detail = f"{council} ({row['code']})"
    shown = name or row["name"]
    # A neighbourhood of Northern Ireland is a small area too, with a card of its own
    small = row["code"] if store is not None and row["code"] in store.lsoa_index else None
    return Place(kind=row["level"], name=shown, code=row["code"], detail=detail,
                 centre=centre, bbox=bbox, lsoa21cd=small,
                 name_en=row["name"] if shown != row["name"] else None)  # fmt: skip


def lookup_area_name(store: Store, text: str, locale: str | None = None) -> Place | None:
    """An area whose name, as the pack spells it, is the whole query ("Bristol, City of",
    "Kingston upon Hull, City of"): an exact folded match, so the comma inside the name
    is never read as a scope. The highest level wins when several share a name. "Armagh,
    Banbridge and Craigavon" is the council without its "City"."""
    folded = fold(text)
    if "," not in text or not folded:
        return None
    n_areas = store.areas.height
    hits = [i % n_areas for i in store.areas_called.get(folded, ())]
    if not hits:
        less = _WITHOUT_CITY.sub("", folded)
        codes = [c for n, c in store.council_codes.items() if _WITHOUT_CITY.sub("", n) == less]
        named = store.areas["code"].is_in(codes) & store.areas["name"].str.contains(",.* and ")
        hits = named.arg_true().to_list()
    if not hits:
        return None
    rows = [store.areas.row(i, named=True) for i in dict.fromkeys(hits)]
    rows = [r for r in rows if r["level"] != "nation"]
    if not rows:
        return None
    row = max(rows, key=lambda r: KIND_PRIORITY.get(r["level"], 0))
    return _area_place(row, store=store, locale=locale)


_WITHOUT_CITY = re.compile(r" city\b")


# An area's code inside a label: "Kilmeadan (I02002703), Waterford"
_CODE_IN_LABEL = re.compile(r"\b[EWSNI]\d{8}\b", re.IGNORECASE)


def _by_code(store: Store, code: str) -> tuple[str, int] | None:
    """The level and a row of ``features`` of a neighbourhood or a small area."""
    for level, column in (("msoa", "msoa21cd"), ("lsoa", "lsoa21cd")):
        rows = (store.features[column] == code).arg_true()
        if len(rows):
            return level, rows[0]
    return None


def lookup_county(store: Store, text: str) -> Place | None:
    """A county by its name, however it is written ("Kent", "Co. Cork"), with the box around
    its small areas. It has no code: the pack knows it as a name on each of them."""
    wide = county_scope(store, bare_scope(store, text))
    if not wide or wide.column != "county" or len(wide.values) != 1:
        return None
    inside = store.features.filter(pl.col("county") == wide.values[0])
    box = (
        inside["bbox_w"].min(), inside["bbox_s"].min(),
        inside["bbox_e"].max(), inside["bbox_n"].max(),
    )  # fmt: skip
    centre = Point(lat=(box[1] + box[3]) / 2, lon=(box[0] + box[2]) / 2)
    return Place(kind="county", name=wide.values[0], centre=centre, bbox=box)


def lookup_label(store: Store, text: str, locale: str | None = None) -> list[Place]:
    """The neighbourhood or the small area that a result prints this way: "Crookes, Sheffield",
    "Crookes (Sheffield)", "Leeds 003A (Headingley)", "Togher 001 (Togher, I01013732)", with
    the names in any language; and a small area's bare name, which nothing else has. Several
    where they share it ("Church Hill 001 (Church Hill)", in two counties) and no code says
    which; none when it is no label.

    A result that was printed has to come back as itself (#352). A neighbourhood's bare name is
    left to the search: a town or a suburb is meant by it first."""

    def read(level: str, i: int, name: str, rest: str) -> bool:
        row = store.features.row(i, named=True)

        def names(column: str) -> list[str]:
            forms = (row.get(column), *(row.get(f"{column}_{x}") for x in ("cy", "gd", "ga")))
            return [fold(name) for name in forms if name]

        council = set(names("lad_nm"))
        if level == "msoa":
            return rest in council
        around = names("msoa_name")
        after = {*around, *(f"{a} {c}" for a in around for c in council)}
        # A village and a small area of Fife have one name: "Auchtertool, Fife" is the village.
        # "Leeds 044A, Leeds" can be nothing else
        return rest in after or (rest in council and name not in store.whole_names)

    found = set()
    if (code := _CODE_IN_LABEL.search(text)) and code[0] != text:
        found = {hit for hit in [_by_code(store, code[0].upper())] if hit}
    for cut in re.finditer(r"[,(]", text) if not found else ():
        name, rest = fold(text[: cut.start()]), fold(text[cut.end() :])
        for level, i in store.labelled_areas.get(name, ()) if rest else ():
            if read(level, i, name, rest):
                found.add((level, i))
    if not found and fold(text) not in store.whole_names:
        found = {hit for hit in store.labelled_areas.get(fold(text), ()) if hit[0] == "lsoa"}
    # Ten small areas of Fife have their neighbourhood's name with no number after it
    found = {hit for hit in found if hit[0] == "msoa"} or found

    def area(level: str, i: int) -> Place:
        code = store.features["msoa21cd" if level == "msoa" else "lsoa21cd"][i]
        if level == "lsoa":
            return lookup_code(store, code)
        row = store.areas.filter((pl.col("code") == code) & (pl.col("level") == level))
        return _area_place(row.row(0, named=True), store=store, locale=locale)

    return [area(level, i) for level, i in sorted(found)]


def _words(folded: str) -> list[str]:
    """A folded name's words, without its article and with a possessive's "s" back on its
    word ("king s cross" and "kings cross" are one name)."""
    return re.sub(r"(?<=\w) s\b", "s", ARTICLE.sub("", folded)).split()


def _fits(asked: list[str], name: str) -> Literal["all", "part"] | None:
    """How a folded name answers the words asked for; None when the two only share
    letters, as "solihull" does with "hull" and "dingle" with "headingley leeds" (#283).

    all: the name has every word ("hull": Kingston upon Hull; the "of" of "city of glasgow"
    aside: Glasgow City) · part: the words have the
    whole name among them, or are a near-spelling of it ("headingley in leeds" and
    "hedingley": Headingley)."""
    words = _words(name)
    want, have = Counter(asked), Counter(words)
    if want - Counter(of=1) <= have:
        return "all"
    if have <= want or fuzz.ratio(" ".join(asked), " ".join(words)) >= MIN_SIMILARITY:
        return "part"
    return None


def _unfinished(asked: str, names: list[str]) -> list[tuple[str, float, int]]:
    """The names that go on from what was asked, for the search box asks while a name is
    still being typed ("norwi", "hebden bri"): (name, score, index), the names that begin
    with it above those with it further in."""
    if len(asked) < MIN_FUZZY_LETTERS:
        # "Hay" is Hay-on-Wye; the names that only go on from three letters are too many
        joined = re.compile(rf"{re.escape(asked)} (?:{'|'.join(_JOINING)}) ") if asked else None
        return [(n, 95.0, i) for i, n in enumerate(names) if joined and joined.match(n)]
    inside = f" {asked}"
    return [
        (name, 95.0 if name.startswith(asked) else 90.0, i)
        for i, name in enumerate(names)
        if asked in name and (name.startswith(asked) or inside in name)
    ]


# The words that begin what people leave out of a name ("Stockton-on-Tees",
# "Weston-super-Mare", "Ashby-de-la-Zouch")
_JOINING = frozenset({"by", "de", "en", "in", "le", "next", "on", "super", "under", "upon"})


def _short_names(name: str, kind: str, council: str | None) -> list[str]:
    """What people call a city, a town or a council whose name is longer: "Southend" for
    Southend-on-Sea, "Leamington Spa" and "Leamington" for Royal Leamington Spa, "Hull" for
    Kingston upon Hull; and "Kingston" for the centre of the London borough, which the pack
    calls neither a city nor a town."""
    if "Kingston upon Hull" in name:
        return ["Hull"]
    if kind not in ("City", "Town", "lad") and name != council:
        return []
    words = re.split(r"[ -]", name)
    words = words[1:] if words[0] in ("Royal", "Great") else words
    end = next((i for i, word in enumerate(words) if i and word in _JOINING), len(words))
    short = " ".join(words[:end])
    shorter = dict.fromkeys((short, short.removesuffix(" Spa")))
    return [n for n in shorter if len(n) < len(name)]


# "City of Edinburgh", "Glasgow City", "Kingston upon Hull, City of": the council of a city,
# and of nothing else ("Derry City and Strabane" is of two towns)
_COUNCIL_OF_CITY = re.compile(r"^City of (.+)$|^(.+?),? City(?: of)?$")


def town_of(council: str) -> str:
    """The city that a council is named for alone, or the council's name as it is."""
    found = _COUNCIL_OF_CITY.match(council)
    return (found[1] or found[2]) if found else council


# How much more a city or a town is meant by its name than a suburb or a village is
_TOWN_WEIGHT = {"City": 3, "Town": 2.5}
# So many residents near a place count as one thing called after it
RESIDENTS_EACH = 50_000
# Names whose places come out close, or the wrong way round → the council of the one meant
_BEST_KNOWN = {
    "bangor": "Gwynedd",
    "gillingham": "Medway",
    "st ives": "Cornwall",
    "stoke": "Stoke-on-Trent",
}
# A place that so many things nearby are called after stands as high as a town, before the
# neighbourhoods but not a council: the pack has Stratford and Clapham as "Other Settlement"
WELL_KNOWN = 10


def _best_known_first(store: Store, asked: str, ranked: list[tuple]) -> list[tuple]:
    """The ranked rows, with the places of one name (the name asked for, else the first
    place's) in the order they are known in. A place is known by how many shops, schools,
    libraries and pubs near it are called after it, and a little by its residents:
    "Portobello" is Edinburgh's before Dublin's, which more people live by. A city or a
    town counts for more, and so does a place whose whole name it is ("Newcastle" is upon
    Tyne all the same, before the one in County Down)."""
    first = next((row for row in ranked if row[1] == 0), None)
    if not first:
        return ranked
    name_of, kind_of = store.places["name"], store.places["place_type"]
    council_of = [name for _, name in store.place_councils]

    def namesakes(name: str) -> dict[int, tuple[str, bool]]:
        """Positions in ``ranked`` → the name as the place spells it, and whether whole."""
        found = {}
        for i, (_, t, *_, row, folded) in enumerate(ranked):
            if t == 0 and folded == name:
                found[i] = (name_of[row], True)
            elif t == 0 and name in folded:
                for short in _short_names(name_of[row], kind_of[row], council_of[row]):
                    if fold(short) == name:
                        found[i] = (short, False)
        return found

    of_asked = namesakes(asked)
    same = of_asked or namesakes(first[-1])
    order = []
    for i, (name, whole) in same.items():
        row = ranked[i][-2]
        after, people = store.known(name, row)
        meant = _BEST_KNOWN.get(fold(name), "?") in council_of[row]
        weight = _TOWN_WEIGHT.get(kind_of[row], 1) * (1 + whole)
        kind = KIND_PRIORITY.get(kind_of[row], 0)
        order.append((meant, (after + people / RESIDENTS_EACH) * weight, kind, -i, after))
    order.sort(reverse=True)
    out = list(ranked)
    for i, (*_, was, _) in zip(same, order, strict=True):
        out[i] = ranked[-was]
    if of_asked and order[0][-1] >= WELL_KNOWN:  # "Battersea Park" is not Battersea
        was = next(iter(same))
        above = [
            i
            for i, (total, t, *_, row, _) in enumerate(out[:was])
            if total < -100.0 - KIND_PRIORITY["Town"] or (t and store.areas["level"][row] == "lad")
        ]
        out.insert(max(above, default=-1) + 1, out.pop(was))
    return out


# A neighbourhood of Northern Ireland, one of a dozen around a town: "Newry A"
_LETTERED = re.compile(r" [a-z]$")


def _candidates(
    store: Store, query: str, limit: int | None = 40, locale: str | None = None
) -> list[Place]:
    """See ``_scanned``, which is done once for the names that one text has again and again."""
    return list(_scanned(store, query, limit, locale))


@lru_cache(maxsize=16)
def _scanned(store: Store, query: str, limit: int | None, locale: str | None) -> list[Place]:
    """Fuzzy matches for free text over places and areas (nations excepted), best first:
    up to ``limit`` places and half as many areas (None: all, for a scope to choose
    from), taken from every name that fits; one row per code, the best-scoring form of its
    name shown."""
    folded = fold(query)
    bare = ARTICLE.sub("", folded)
    asked = _words(folded)
    if not asked:
        return []

    def too_short(name: str) -> bool:
        """A short name matches only the query that is it, or nearly: a name under six
        letters must also score as a whole against the whole query, or "Headingley Leeds"
        is Leeds (#193); and a short query matches only the name that is it, since "UK" is
        no neighbourhood."""
        if name == bare:
            return False
        if len(name) < MIN_FUZZY_LETTERS or len(bare) < MIN_FUZZY_LETTERS:
            return True
        return len(name) < 6 and fuzz.ratio(bare, name) < MIN_SIMILARITY

    tables = (
        (store.places, store.place_search_names, store.places["place_type"], "place_id"),
        (store.areas, store.area_search_names, store.areas["level"], "code"),
    )
    hits, whole, begun, is_town, spelt_nearly = [], False, False, False, set()
    for t, (table, names, kinds, _) in enumerate(tables):
        for name, score, idx in process.extract(
            bare, names, scorer=fuzz.WRatio, processor=None, limit=None,
            score_cutoff=MIN_SIMILARITY,
        ):  # fmt: skip
            fits = None if too_short(ARTICLE.sub("", name)) else _fits(asked, name)
            if fits:
                if folded != bare:  # "The Lake" is itself before it is Lake
                    score = 100.0 if name == folded else min(score, 92.0)
                if name != bare and _LETTERED.search(name):
                    # "Newry A" to "Newry M" come after "Newry, Mourne and Down"
                    score = min(score, 92.0)
                hits.append((t, name, score, idx))
                whole = whole or fits == "all"
                if f"{ARTICLE.sub('', name)} ".startswith(f"{bare} "):
                    begun = True
                    is_town = is_town or kinds[idx % table.height] in ("City", "Town", "lad")
                if fits == "part" and not set(_words(name)) <= set(asked):
                    spelt_nearly.add(len(hits) - 1)
    if is_town:
        # The first words of a town's or a council's name are its name before they are another,
        # misspelt: "Westmorland" is Westmorland and Furness, not Westmoreland, a part of Bath
        hits = [
            (t, name, score - LESS_NEARLY * (i in spelt_nearly), idx)
            for i, (t, name, score, idx) in enumerate(hits)
        ]
    if not begun or limit:
        # A name still being typed: every one that goes on from the words, or where a name
        # begins with them as they stand only the cities, the towns and the councils
        # ("Camb" is a village, and Cambridge half typed; "Kent" is not Kentish Town). A
        # name that has the words stays first: "Hull" is not Hullbridge
        less = 5 if whole else 0
        for t, (table, names, kinds, _) in enumerate(tables):
            hits += [
                (t, name, score - less, i)
                for name, score, i in _unfinished(bare, names)
                if not begun or kinds[i % table.height] in ("City", "Town", "lad")
            ]

    council_of = store.place_councils
    ranked = []
    for t, name, score, idx in hits:
        table, names, kinds, code = tables[t]
        column, row = divmod(idx, table.height)
        if kinds[row] == "nation":
            continue
        # Equal scores go to a place before an area, then by the closer name, the name and
        # the code, never by the order of the pack's rows: that changed with a pack, and
        # "Hull" went from Hull to Solihull
        total, close = score + KIND_PRIORITY.get(kinds[row], 0), fuzz.ratio(bare, name)
        ranked.append((-total, t, -close, names[row], table[code][row], column, row, name))
    ranked.sort()
    ranked = _best_known_first(store, bare, ranked)

    room = [limit, limit // 2] if limit else [len(ranked)] * 2
    seen, out = set(), []
    for _, t, *_, code, column, row, _ in ranked:
        found = tables[t][0].row(row, named=True)
        # One result per code: "Dùn Èideann" and "Dún Éideann" are the same Edinburgh. And one
        # for a place that the map has twice, metres apart: two rows alike in every word
        is_a = {(t, code)}
        if t == 0:
            is_a.add((found["name"], found["place_type"], found["lsoa21cd"]))
        if is_a & seen or not room[t]:
            continue
        seen |= is_a
        room[t] -= 1
        # The form that matched is the one shown ("Caerdydd" for a Welsh query), with the
        # English beside it
        if tables[t][0] is store.areas:
            out.append(_area_place(found, found[store.area_name_columns[column]], store, locale))
            continue
        matched = found[store.place_name_columns[column]]
        out.append(Place(
            kind="place", name=matched, code=code, lsoa21cd=found["lsoa21cd"],
            # The settlement type is a key the page words; the council in its language
            place_type=found["place_type"],
            detail=council_name(store, council_of[row][1], locale),
            centre=Point(lat=found["lat"], lon=found["lon"]),
            name_en=found["name"] if matched != found["name"] else None,
        ))  # fmt: skip
    return out


def councils_of(store: Store, place: Place) -> set[str]:
    """The codes of the councils a result lies in: its own, the one its small area is in and
    the one the gazetteer has for it (the two differ for a village on a border), or every one
    in a region or a nation."""
    if place.kind == "lad":
        return {place.code}
    if place.kind == "region":
        return store.region_councils.get(fold(place.name_en or place.name), set())
    if place.kind == "nation":
        return {code for code in store.council_codes.values() if code[0] == place.code[0]}
    out = set()
    if place.lsoa21cd in store.lsoa_index:
        out.add(store.features["lad_cd"][store.lsoa_index[place.lsoa21cd]])
    if place.kind == "place":
        out.add(store.other_councils.get(place.code))
    if place.kind == "msoa" and place.detail:
        out.add(store.council_codes.get(fold(place.detail.split(" (")[0])))
    return out - {None}


# A compass point alone names no county or region ("East" is not East Sussex), and nor does
# the end of "Inverness-shire"
COMPASS = frozenset({"north", "south", "east", "west"})
_NO_COUNTY = COMPASS | {"shire"}


def _named(names: dict[str, str], councils: dict[str, set[str]], words: str) -> dict:
    """The entries of ``names`` (folded name → name as spelt) a word names, each with its
    council codes: the one of that name, else every one whose name ends with the word."""
    folded = fold(words)
    if not folded or folded in _NO_COUNTY:
        return {}
    if folded in names:
        return {names[folded]: set(councils[folded])}
    return {names[k]: set(councils[k]) for k in sorted(names) if k.endswith(f" {folded}")}


# "County Cork", "Co. Dublin", "county of Kent", "Contae Mayo"; "Kent county"
COUNTY_WORDS = re.compile(
    r"^(?:the )?(?:county|contae|co)\b\.?(?: of)? (.+)$|^(.+) county$", re.IGNORECASE
)
# "Dublin city and county" is the county, and Nottingham's is Nottinghamshire, which the city is
# in; Limerick's one council is called so itself
CITY_AND_COUNTY = re.compile(
    r"^(?:the )?(.+?) (?:city (?:and|&) county|county (?:and|&) city)$", re.IGNORECASE
)
# The short names of counties that the post used, and people still write after a town
_SHORT_COUNTIES = {
    "beds": "bedfordshire", "berks": "berkshire", "bucks": "buckinghamshire",
    "cambs": "cambridgeshire", "cards": "cardiganshire", "carms": "carmarthenshire",
    "eng": "england", "glos": "gloucestershire", "hants": "hampshire",
    "herefs": "herefordshire", "herts": "hertfordshire", "iow": "isle of wight",
    "lancs": "lancashire",
    "leics": "leicestershire", "lincs": "lincolnshire", "mids": "midlands",
    "northants": "northamptonshire", "notts": "nottinghamshire", "oxon": "oxfordshire",
    "pembs": "pembrokeshire",
    "salop": "shropshire", "staffs": "staffordshire", "warks": "warwickshire",
    "wilts": "wiltshire", "worcs": "worcestershire", "yorks": "yorkshire",
}  # fmt: skip
# The counties of several councils in Irish; each of the others is one council, which has the name
_IRISH_COUNTIES = {"baile atha cliath": "Dublin", "corcaigh": "Cork", "gaillimh": "Galway"}
# The first word of "E. Sussex", "N Yorks" and "Gtr Manchester"
_SHORT_FIRST = {"n": "north", "s": "south", "e": "east", "w": "west", "gtr": "greater"}
# What those words make → the name it goes by here; "East Yorkshire" was East Ayrshire
_SAME_AS = {
    "north ireland": "northern ireland", "east yorkshire": "east riding of yorkshire",
    # The regions as an address or a railway has them ("Brighton, SE")
    "ne": "north east", "nw": "north west", "se": "south east", "sw": "south west",
}  # fmt: skip


def _in_full(words: str) -> str:
    """The words of a scope folded, with those that are short for another in full."""
    out = fold(words.replace("&", " and ")).split()
    if len(out) > 1:
        out[0] = _SHORT_FIRST.get(out[0], out[0])
    if out:
        out[-1] = _SHORT_COUNTIES.get(out[-1], out[-1])
    full = " ".join(out)
    return _SAME_AS.get(full, full)


def bare_county(store: Store, words: str) -> str:
    """A county by its own name, however it was written: "County Cork", "Co. Cork",
    "county of Cork" and "Cork county" are Cork, "Co. Durham" is County Durham, "Herts" is
    Hertfordshire, "E. Sussex" East Sussex and "Tyne & Wear" Tyne and Wear. Words that name
    something as they stand ("County Durham", the council "Cork County"), and those that
    name no county, are left as they are (#328)."""
    if set(words) & set(",;/("):
        return words  # "Ash & Wingham, Dover" lost its comma and was no name any more
    folded, full = fold(words), _in_full(words)
    both = CITY_AND_COUNTY.match(words.strip())
    written = both or COUNTY_WORDS.match(words.strip())
    if not (written or full != folded):
        return words
    if folded in store.county_names or folded in store.whole_names:
        return words
    if full != folded:
        return store.county_names.get(full) or bare_county(store, full)
    rest = written[1] if both else written[1] or written[2]
    longer = (f"{rest}shire", f"City of {rest}") if both else ()
    for name in (rest, f"County {rest}", *longer):
        if fold(name) in store.county_names:
            return store.county_names[fold(name)]
    return words


def named_counties(store: Store, words: str) -> dict[str, set[str]]:
    """The counties a word names, each with its council codes: the county of that name
    ("Devon", "County Durham", "Dublin"), else every county whose name ends with the word
    ("Yorkshire": North, South and West Yorkshire and the East Riding of Yorkshire;
    "Sussex": East and West)."""
    return _named(store.county_names, store.county_councils, words)


def listed(names: list[str]) -> str:
    return names[0] if len(names) == 1 else f"{', '.join(names[:-1])} and {names[-1]}"


# "the Midlands", "the West Country": the article is not part of the name
_ARTICLE = re.compile(r"^the ", re.IGNORECASE)
_AND = re.compile(r" (?:and|&) ", re.IGNORECASE)


@dataclass(frozen=True)
class WideScope:
    """A county, or several counties or regions, as the place to rank within: the name to
    show, the features column that holds it, the values to keep, and the councils with a
    small area inside (all of them for most counties; a council the county divides is in
    the list and only its part is ranked)."""

    label: str
    column: Literal["county", "rgn_nm"]
    values: tuple[str, ...]
    councils: frozenset[str]


def county_scope(store: Store, words: str) -> WideScope | None:
    """What a ranking "within" covers when the words name a county, or an area wider than
    one, rather than a single place; the label says what was used ("Devon"; "East Sussex
    and West Sussex" for "Sussex").

    - A county's own name is the county: Devon's small areas across its ten councils, not
      the district search finds first (#233), and Dublin's four councils. Outside England
      a county that shares a council's name is left to the council ("Aberdeenshire" and
      "Gwynedd" mean the councils; a lieutenancy of the name is another shape).
    - A word that ends two or more regions' names is those regions ("Midlands"); else one
      that ends counties' names is those counties ("Yorkshire", "Sussex").
    - A name that is also a region's ("West Midlands") stays the region, and one that is
      exactly a place or an area ("Durham" the city, "Manchester") stays that place: only
      "County Durham" and "Greater Manchester" are the counties.
    - Two that each name a county are both ("Devon and Cornwall").
    - "Lothian" is more than the two counties whose names end with it: `INFORMAL` has them.
    """
    words = _ARTICLE.sub("", bare_county(store, _reference(store, words)))
    words = _IRISH_COUNTIES.get(fold(words), words)
    folded = fold(words)
    if not folded or folded in store.region_councils or folded in store.scope_aliases:
        return None

    def scope(found: dict[str, set[str]], column: str) -> WideScope:
        return WideScope(
            listed(list(found)), column, tuple(found), frozenset().union(*found.values())
        )

    counties = named_counties(store, words)
    if folded in store.county_names:
        english = "E" in store.county_nations.get(folded, ())
        if not english and folded in store.council_names_folded:
            return None
        return scope(counties, "county")
    if folded in INFORMAL:
        return None
    regions = _named(store.region_names, store.region_councils, words)
    found, column = (regions, "rgn_nm") if len(regions) >= 2 else (counties, "county")
    if not found:
        # "Devon and Cornwall": both, where each names a county
        parts = _AND.split(words)
        each = [county_scope(store, part) for part in parts] if len(parts) > 1 else [None]
        if not all(part and part.column == "county" for part in each):
            return None
        values = [name for part in each for name in part.values]
        return scope({n: store.county_councils[fold(n)] for n in values}, "county")
    if folded in store.whole_names:
        top = _search(store, words, 1, None)
        if top and folded in (fold(top[0].name), fold(top[0].name_en or "")):
            return None
    return scope(found, column)


def _nations_of(store: Store, words: str) -> set[str]:
    """The nations a nation, a region or a county lies in; none for any other words."""
    folded = fold(words)
    if folded in store.scope_aliases:
        return set(store.scope_aliases[folded])
    codes = store.region_councils.get(folded) or store.county_councils.get(folded)
    if not codes:
        wide = county_scope(store, words)
        codes = wide.councils if wide else ()
    return {code[0] for code in codes}


_WIDE = re.compile(r"^the | region$", re.IGNORECASE)


def bare_scope(store: Store, words: str) -> str:
    """The words for a place to rank within, without the nation or the country that a
    county, a region or a nation lies in: "Kent, UK", "Devon, England", "London, UK" and
    "Scotland, UK" are Kent, Devon, London and Scotland (#328). A town or a council keeps
    it, for it tells "Perth, Scotland" from its namesakes; so does a county that is not in
    the nation named."""
    words = _reference(store, words)
    if (bare := _WIDE.sub("", words)) != words:  # "the North West", "Yorkshire region"
        if fold(bare) in store.region_councils or fold(bare) in store.scope_aliases:
            return bare
    parts = ", ".join(part.strip() for part in words.split(",")).split()
    if fold(words) not in store.scope_aliases:
        for i in range(1, len(parts)):
            nations = store.scope_aliases.get(fold(" ".join(parts[i:])))
            if nations:
                inner = " ".join(parts[:i]).rstrip(" ,")
                inner = _ARTICLE.sub("", inner.removesuffix(" of"))  # "the South East of"
                inner = bare_scope(store, inner)
                lies_in = _nations_of(store, inner)
                if lies_in and lies_in <= set(nations):
                    return inner
                break  # "N. Ireland" is no part of Ireland
    return bare_county(store, words)


# Northern Ireland's counties, which the pack does not hold (#315): a town written with one
# ("Portrush, Co. Antrim") is at least in Northern Ireland
NI_COUNTIES = frozenset({"antrim", "armagh", "derry", "down", "fermanagh", "londonderry", "tyrone"})
# What follows a town's name and is no county, council or region of the pack → the
# counties, councils or nations that hold it: counties that are gone, and areas with no
# border of their own
INFORMAL = {
    "middlesex": ("Greater London", "Surrey", "Hertfordshire"),
    "middx": ("Greater London", "Surrey", "Hertfordshire"),
    "avon": ("Bath and North East Somerset", "Bristol, City of", "North Somerset",
             "South Gloucestershire"),
    "humberside": ("East Riding of Yorkshire", "North East Lincolnshire", "North Lincolnshire"),
    "cleveland": ("Hartlepool", "Middlesbrough", "Redcar and Cleveland", "Stockton-on-Tees"),
    "teesside": ("Hartlepool", "Middlesbrough", "Redcar and Cleveland", "Stockton-on-Tees"),
    "tees valley": ("Darlington", "Hartlepool", "Middlesbrough", "Redcar and Cleveland",
                    "Stockton-on-Tees"),
    "tyneside": ("Gateshead", "Newcastle upon Tyne", "North Tyneside", "South Tyneside"),
    "black country": ("Dudley", "Sandwell", "Walsall", "Wolverhampton"),
    "westmorland": ("Cumbria",),
    "purbeck": ("Dorset",),
    "isle of purbeck": ("Dorset",),
    "pennines": ("Northumberland", "County Durham", "Cumbria", "North Yorkshire",
                 "West Yorkshire", "South Yorkshire", "Lancashire", "Greater Manchester",
                 "Derbyshire"),
    "home counties": ("Berkshire", "Buckinghamshire", "Essex", "Hertfordshire", "Kent",
                      "Surrey"),
    "west country": ("Bristol", "Cornwall", "Devon", "Dorset", "Gloucestershire", "Somerset",
                     "Wiltshire"),
    "lake district": ("Cumbria",),
    "yorkshire dales": ("North Yorkshire", "Cumbria"),
    "north york moors": ("North Yorkshire",),
    "peak district": ("Derbyshire", "Staffordshire", "Cheshire", "South Yorkshire",
                      "West Yorkshire", "Greater Manchester"),
    "cotswolds": ("Gloucestershire", "Oxfordshire", "Worcestershire", "Warwickshire",
                  "Wiltshire", "Somerset"),
    "east anglia": ("Norfolk", "Suffolk", "Cambridgeshire", "Essex"),
    "highlands": ("Highland", "Argyll and Bute", "Moray", "Perth and Kinross"),
    "scottish highlands": ("Highland", "Argyll and Bute", "Moray", "Perth and Kinross"),
    "highlands and islands": ("Highland", "Argyll and Bute", "Moray", "Na h-Eileanan an Iar",
                              "Orkney Islands", "Shetland Islands"),
    "north wales": ("Gwynedd", "Clwyd"),
    "mid wales": ("Powys", "Ceredigion", "Gwynedd"),
    "west wales": ("Dyfed", "West Glamorgan"),
    "south wales": ("Gwent", "Mid Glamorgan", "South Glamorgan", "West Glamorgan", "Dyfed"),
    "valleys": ("Blaenau Gwent", "Caerphilly", "Merthyr Tydfil", "Rhondda Cynon Taf", "Torfaen"),
    "south wales valleys": ("Blaenau Gwent", "Caerphilly", "Merthyr Tydfil",
                            "Rhondda Cynon Taf", "Torfaen"),
    "brecknockshire": ("Powys",),
    "breconshire": ("Powys",),
    "caernarfonshire": ("Gwynedd", "Clwyd"),
    "cardiganshire": ("Ceredigion",),
    "merionethshire": ("Gwynedd",),
    "montgomeryshire": ("Powys",),
    "radnorshire": ("Powys",),
    "ross shire": ("Highland",),
    "brecon beacons": ("Powys", "Dyfed", "Gwent", "Mid Glamorgan"),
    "outer hebrides": ("Na h-Eileanan an Iar",),
    "western isles": ("Na h-Eileanan an Iar",),
    "hebrides": ("Na h-Eileanan an Iar", "Highland", "Argyll and Bute"),
    "cairngorms": ("Highland", "Moray", "Aberdeenshire", "Angus", "Perth and Kinross"),
    "connemara": ("Galway",),
    "connacht": ("Galway", "Leitrim", "Mayo", "Roscommon", "Sligo"),
    "connaught": ("Galway", "Leitrim", "Mayo", "Roscommon", "Sligo"),
    "leinster": ("Carlow", "Dublin", "Kildare", "Kilkenny", "Laois", "Longford", "Louth",
                 "Meath", "Offaly", "Westmeath", "Wexford", "Wicklow"),
    "munster": ("Clare", "Cork", "Kerry", "Limerick", "Tipperary", "Waterford"),
    "ulster": ("Cavan", "Donegal", "Monaghan", "Northern Ireland"),
    "snowdonia": ("Gwynedd", "Clwyd"),
    "eryri": ("Gwynedd", "Clwyd"),
    "tayside": ("Dundee City", "Angus", "Perth and Kinross"),
    # Counties that are gone, or whose name only parts of them have today: "Ayrshire" was East
    # Ayrshire, "Lothian" East and West Lothian, and "Roxburghshire" ten kilometres around a hamlet
    "argyllshire": ("Argyll and Bute",),
    "ayrshire": ("East Ayrshire", "North Ayrshire", "South Ayrshire"),
    "buteshire": ("Argyll and Bute", "North Ayrshire"),
    "cromartyshire": ("Highland",),
    "edinburghshire": ("City of Edinburgh", "Midlothian"),
    "forfarshire": ("Angus",),
    "haddingtonshire": ("East Lothian",),
    "kesteven": ("North Kesteven", "South Kesteven"),
    "kinross shire": ("Perth and Kinross",),
    "kirkcudbrightshire": ("Dumfries and Galloway",),
    "lindsey": ("East Lindsey", "West Lindsey"),
    "linlithgowshire": ("West Lothian",),
    "lothian": ("City of Edinburgh", "East Lothian", "Midlothian", "West Lothian"),
    "lothians": ("City of Edinburgh", "East Lothian", "Midlothian", "West Lothian"),
    "merioneth": ("Gwynedd",),
    "morayshire": ("Moray",),
    "peeblesshire": ("Scottish Borders",),
    "perthshire": ("Perth and Kinross",),
    "roxburghshire": ("Scottish Borders",),
    "selkirkshire": ("Scottish Borders",),
    "stirlingshire": ("Falkirk", "Stirling"),
    # Whose nearest names are in other parts of the country (Craven Arms in Shropshire; the
    # Fens in Hartlepool; Leigham Vale & Royal Circus in London)
    "craven": ("North Yorkshire",),
    "fens": ("Cambridgeshire", "Lincolnshire", "Norfolk"),
    "vale royal": ("Cheshire West and Chester",),
    # One letter from a hamlet's name, or in two words what is another's in one
    "glanford": ("North Lincolnshire",),
    "monklands": ("North Lanarkshire",),
    "north down": ("Ards and North Down",),
    "sedgemoor": ("Somerset",),
    "stewartry": ("Dumfries and Galloway",),
    "grampian": ("Aberdeen City", "Aberdeenshire", "Moray"),
    "strathclyde": ("Glasgow City", "Lanarkshire", "Renfrewshire", "Ayrshire and Arran",
                    "Dunbartonshire", "Inverclyde", "Argyll and Bute"),
}  # fmt: skip
# Islands that are part of a council, for after a town's name. Alone they are no scope that the
# pack has a border for (scopes.py): "Lewis" was Lewisham, and "Skye" one neighbourhood of three
ISLANDS = {
    "Highland": ("skye", "raasay"),
    "North Ayrshire": ("arran", "cumbrae"),
    "Kent": ("sheppey", "thanet"),
    "Argyll and Bute": ("bute", "coll", "colonsay", "iona", "islay", "jura", "mull", "tiree"),
    "Na h-Eileanan an Iar": ("barra", "benbecula", "harris", "lewis", "lewis and harris",
                             "north uist", "south uist"),
}  # fmt: skip
INFORMAL |= {
    words: (council,)
    for council, islands in ISLANDS.items()
    for island in islands
    for words in (island, f"isle of {island}")
}
# Words that many names have and that are no scope on their own
_COMMON_WORDS = COMPASS | {"and", "centre", "city", "county", "of", "the", "town", "upon"}
# "City of Leeds", "Leeds city centre", "Leeds City Council", "central Leeds", "Leeds
# station", "Leeds airport": Leeds
_KIND_WORDS = re.compile(
    r"^(?:the )?(?:(?:royal|london|metropolitan) )*(?:city|borough|town|district) of "
    r"|^central | (?:(?:city|town|village) )?cent(?:re|er|ral)$| spa$"
    r"| (?:(?:railway|train) )?station$| (?:international )?airport$"
    # At most two before it ("Caerphilly County Borough Council"), each written out: a
    # repeat would be read again from every "city" of "city city city"
    r"| (?:(?:city|town|borough|district|county) )?(?:(?:city|town|borough|district|county) )?"
    r"council$| (?:city|town)$",
    re.IGNORECASE,
)
_KINDS = frozenset(
    "airport borough center central centre city council county district international london "
    "metropolitan of railway royal spa station the town train village".split()
)
_COUNCIL = re.compile(r" council$", re.IGNORECASE)
# "Edinburgh city centre", "central Glasgow"
_CENTRE = re.compile(r"^central | cent(?:re|er|ral)$", re.IGNORECASE)
# The postcode or a part of one that a scope ends in ("London SW4", "LS6 3HN"), or the
# number of a postal district ("Dublin 6")
CODE_AT_END = re.compile(
    r"\b(?:([A-Z]{1,2}\d[A-Z\d]?)(?: ?\d(?:[A-Z]{2})?)?|\d{1,2}W?)$", re.IGNORECASE
)
_CODE_AT_START = re.compile(
    r"^([A-Z]{1,2}\d[A-Z\d]?(?: ?\d(?:[A-Z]{2})?)?) ([^,]+)$", re.IGNORECASE
)
_IN = re.compile(r"^(?:in|near|at) ", re.IGNORECASE)
# What a town's address can name it by; a hamlet called Isle of Man is no scope of Douglas
_SCOPE_PLACES = frozenset({"City", "Town", "Suburban Area", "Village"})


def _plain(store: Store, words: str) -> str:
    """The name alone, without the kind of place it is said to be ("Bath city centre",
    "City of York"); a name that has the word ("New Town") keeps it, and "Cork County Council"
    is of Cork County, not of the city."""
    council = _COUNCIL.sub("", words)
    if fold(words) in store.whole_names or fold(council) in store.council_codes:
        return council
    return _KIND_WORDS.sub("", words)


def _plain_of_each(store: Store, words: str) -> str:
    """``_plain``, until no kind of place is said twice before or after the name: "Yate council
    city council" is Yate council, and that is Yate."""

    def twice(end: list[str]) -> bool:
        kinds = list(takewhile(_KINDS.__contains__, end))
        return len(kinds) > len(set(kinds))

    plain = _plain(store, words)
    while twice(said := fold(plain).split()) or twice(said[::-1]):
        if (less := _plain(store, plain)) == plain:
            break
        plain = less
    return plain


def _bare(words: str) -> str:
    """The words from their first letter or digit to their last."""
    read = [i for i, ch in enumerate(words) if ch.isalnum()]
    return words[read[0] : read[-1] + 1] if read else ""


def _district_areas(store: Store, district: str) -> set[str]:
    """The small areas with a postcode in a district, or in those that begin with it
    ("SW1": SW1A, SW1E and so on)."""
    district = f"^{district.upper()}[A-Z]?$"
    inside = pl.col("postcode_norm").str.head(-3).str.contains(district)
    areas = set(store.postcodes.filter(inside)["lsoa21cd"])
    if areas and "postcode_district" in store.places.columns:
        # A village's own district may have no postcode in its small area
        inside = pl.col("postcode_district").str.contains(district)
        areas |= set(store.places.filter(inside)["lsoa21cd"])
    return areas


def _councils_with(store: Store, areas: set[str]) -> set[str]:
    rows = [store.lsoa_index[a] for a in areas if a in store.lsoa_index]
    return set(store.features["lad_cd"][rows])


def _in_postcode(store: Store, query: str, locale: str | None) -> list[Place] | None:
    """ "London SE22", "Manchester, M20 2AB": the postcode or the district, for it says more
    than the town before it; but a place of that name inside the district is the place
    ("Clapham, SW4", "Derry BT48"), unless it is a region or, for a whole postcode, a city.
    None when the words do not end in a postcode, or name somewhere else ("York LS6")."""
    code = CODE_AT_END.search(query)
    before = query[: code.start()].rstrip(" ,") if code and code[1] else ""
    if not before or ((other := CODE_AT_END.search(before)) and other[1]):
        return None  # A row of postcodes is no address, and each would be read in turn
    full = lookup_postcode(store, code[0])
    exact = full or lookup_postcode_group(store, code[0], locale)
    if not exact:
        return None
    areas = _district_areas(store, code[1])
    councils = _councils_with(store, areas)
    letters = re.match("[A-Z]+", code[1].upper())[0]
    parts = [part.strip() for part in before.split(",") if part.strip()]
    # An address says its postcode after a street that the pack does not know
    for words in dict.fromkeys((before, parts[-1]) if full else (before,)):
        found = _meant(store, words, 40, locale)
        named = _called(words.split(",")[0], found) or found[:1]
        inside = [p for p in named if p.lsoa21cd in areas and not (full and p.place_type == "City")]
        if inside and fold(words) not in store.region_councils:
            return inside
        # A town's postcodes reach into the councils around it ("Bristol BS31")
        if any(councils_of(store, p) & councils or _post_area(store, p) == letters for p in named):
            return [exact]
    return None


def _post_area(store: Store, place: Place) -> str | None:
    """The letters that begin a place's postcodes: LS for Leeds."""
    if place.kind != "place" or "postcode_district" not in store.places.columns:
        return None
    row = store.places.filter(pl.col("place_id") == place.code)
    return re.match("[A-Z]*", row["postcode_district"][0] or "")[0] or None


def _is_named(words: str, place: Place) -> bool:
    """Whether the words are the result's whole name, or a near-spelling of it: "West of
    England" is none of East of England."""
    asked = _words(fold(words))
    for name in filter(None, (place.name, place.name_en)):
        named = _words(fold(name))
        this, that = COMPASS & set(asked), COMPASS & set(named)
        near = fuzz.ratio(" ".join(asked), " ".join(named)) >= MIN_SIMILARITY
        if near and not (this - that and that - this):
            return True
    return False


def names_of(place: Place) -> list[str]:
    """What a result goes by: its name, in English as well, and as people shorten it."""
    english = place.name_en or place.name
    short = _short_names(english, place.place_type or place.kind, place.detail)
    return [n for n in (place.name, place.name_en, *short) if n]


def called_so(name: str, places: list[Place]) -> list[Place]:
    """The places of a name, in full or as people shorten it ("Hull")."""
    asked = _words(fold(name))
    return [p for p in places if asked in [_words(fold(n)) for n in names_of(p)]]


def _called(name: str, places: list[Place]) -> list[Place]:
    """The places of a name, or of a near-spelling where none has it: Leeds is not Lees."""
    return called_so(name, places) or [p for p in places if _is_named(name, p)]


_PARTS = re.compile(r"^(?:(?:north|south|east|west|mid) )+")


def _councils_named(store: Store, words: str, unfinished: bool = False) -> set[str]:
    """The councils that a whole name means: a nation's or a country's, a region's, those
    of the county or counties of the name, those with the words in their own name, else
    those with a place of the name ("Saltaire, Shipley"). ``unfinished``: see
    ``scope_councils``."""
    county = COUNTY_WORDS.match(words)
    words = _ARTICLE.sub("", bare_county(store, words))
    folded = fold(words)
    asked = set(folded.split())
    if not asked - _COMMON_WORDS and folded not in store.region_councils:
        return set()
    codes = store.council_codes
    nations = store.scope_aliases.get(folded, ())
    if folded in NI_COUNTIES or (
        county and fold(county[1] or county[2]) in NI_COUNTIES | {"derry"}
    ):
        nations = ("N",)
    if nations:
        return {code for code in codes.values() if code[0] in nations}
    if folded in INFORMAL:
        # Not one the data lacks: "West Lothian" would be looked for as a part of Lothian again
        known = (codes, store.scope_aliases, store.region_councils)
        names = [
            name
            for name in INFORMAL[folded]
            if any(fold(name) in table for table in known) or named_counties(store, name)
        ]
        return set().union(*(_councils_named(store, name) for name in names))
    # Every council with a small area in the county: a place the county divides its
    # council from ("Yarm, North Yorkshire" in Stockton-on-Tees) is still found
    found = set(store.region_councils.get(folded, ()))
    found = found.union(*named_counties(store, words).values())
    if len(folded) >= MIN_FUZZY_LETTERS:
        found |= {code for name, code in codes.items() if asked <= set(name.split())}
    if found and (
        folded in codes or folded in store.region_councils or named_counties(store, words)
    ):
        return found
    # A part of a county, a region or a nation: "South Devon", "East Kent", "West Cork"
    whole = _PARTS.sub("", folded)  # and "South East Cornwall"
    if whole != folded and (
        whole in store.scope_aliases or whole in INFORMAL or named_counties(store, whole)
    ):
        return _councils_named(store, whole)
    places = _candidates(store, words, limit=None)
    if found:  # "Wells" is a city in Somerset, and a word of Tunbridge Wells
        towns = [p for p in places if p.place_type in ("City", "Town")]
        towns = called_so(words, towns)  # Chester, and only where there is none Chester-le-Street
        towns = [p for p in towns if fold(p.name) == folded] or towns
        return found.union(*(councils_of(store, p) for p in towns))
    places = [
        p
        for p in places
        if (p.kind != "place" or p.place_type in _SCOPE_PLACES) and _is_named(words, p)
    ]
    same = [p for p in places if fold(p.name) == fold(places[0].name)]
    found = found.union(*(councils_of(store, p) for p in same))
    if unfinished:
        for names in (store.council_codes, store.region_councils, store.county_councils):
            for name, code in names.items():
                if name.startswith(folded):
                    found |= {code} if isinstance(code, str) else code
        for name in (*store.scope_aliases, *INFORMAL):
            if name.startswith(folded):
                found |= _councils_named(store, name)
    return found


def scope_councils(store: Store, scope: str, unfinished: bool = False) -> set[str]:
    """The council codes a scope means ("Dublin": Dublin City, South Dublin, Fingal, Dún
    Laoghaire-Rathdown; "Devon"; "Co. Louth"; "Scotland"; "City of York"; "London SW4");
    none when it names nothing known. With ``unfinished``, one that is still being typed
    ("Headingley, Lee") means every council, county, region and nation it may become too."""
    scope = _IN.sub("", _bare(_reference(store, scope)))
    if len(scope.split()) > MAX_SCOPE_WORDS:
        return set()

    def named(words: str) -> set[str]:
        for form in dict.fromkeys((words, _plain(store, words))):
            if found := _councils_named(store, form, unfinished):
                return found
        folded = fold(words)  # "Perthshire": what Perth means
        shire = folded.endswith("shire")
        return _councils_named(store, folded.removesuffix("shire")) if shire else set()

    if found := named(scope):
        return found
    folded = fold(scope)
    for name, nations in store.scope_aliases.items():
        if folded.endswith(f" {name}"):  # "Leeds England"
            return {c for c in named(folded.removesuffix(f" {name}")) if c[0] in nations}
    code = CODE_AT_END.search(scope)
    if code:
        before = scope[: code.start()].rstrip(" ,")
        rest = named(before) if before else set()
        if not code[1] or (before and not rest):
            return rest
        return _councils_with(store, _district_areas(store, code[1]))
    return set()


def _next_door(store: Store, places: list[Place], scope: str, codes: set[str]) -> list[Place]:
    """The places outside the councils ``codes`` that lie near them, for a scope that an
    address may give all the same: a post town ("Portishead, Bristol" is in North Somerset),
    or the county a town was in ("Sunderland, Co. Durham", "Sutton, Surrey"). None for a
    nation or a postcode, and no region is next door to anything."""
    code = CODE_AT_END.search(scope)
    if not places or fold(scope) in store.scope_aliases or (code and code[1]):
        return []
    if any(fold(place.name) in store.region_councils for place in places):
        return []
    areas = store.features.filter(pl.col("lad_cd").is_in(list(codes)))
    middles = np.column_stack([areas["pwc_x"].to_numpy(), areas["pwc_y"].to_numpy()])
    near = []
    for place in places:
        if place.centre and len(middles):
            x, y = to_bng(place.centre.lon, place.centre.lat)
            if np.hypot(middles[:, 0] - x, middles[:, 1] - y).min() <= NEXT_DOOR_KM * 1000:
                near.append(place)
    return near


def _within_scopes(
    store: Store, name: str, candidates: list[Place], scopes: list[str], unfinished: bool = False
) -> list[Place] | None:
    """Keep the candidates for ``name`` inside every scope named after the comma
    ("Morningside, Edinburgh", "Stirling, Scotland", "Ranelagh, Dublin", "Clapham,
    London"), so that "Richmond, Scotland" is empty rather than Richmond in Yorkshire. Of
    those, a place of that very name comes first; where none is inside, one next door comes
    before a longer name inside ("Sunderland, Co. Durham" is not Sunderland Bridge). None
    when a scope names nothing known: "Perth, Australia" is not Perth (#329)."""
    keep = candidates
    for scope in scopes[:MAX_SCOPES]:
        codes = scope_councils(store, scope, unfinished)
        if not codes:
            return None
        inside = [
            p
            for p in keep
            if (councils := councils_of(store, p)) & codes
            and (councils <= codes or p.kind not in ("region", "nation"))
        ]
        whole = called_so(name, keep)
        likely = whole or _called(name, keep)
        if not whole and any(p in inside for p in likely):
            keep = inside
            continue
        first = [p for p in likely if p in inside]
        near = [] if first else _next_door(store, likely, scope, codes)
        # After a county, only a town next door is likelier than a longer name inside:
        # "Sutton, Surrey", but not the hamlet of Upton for "Upton, Worcestershire" (Upton
        # upon Severn). A name that is a town's too ("Hull") is a post town's
        county = bare_county(store, scope)
        if named_counties(store, county) and fold(county) not in store.town_names:
            first += [p for p in near if p.kind == "lad" or p.place_type in ("City", "Town")]
        else:
            first += near
        # "Gillingham, Essex" is not Tillingham: the name is a place's, only not there. But
        # "Hollywood, Northern Ireland" is Holywood
        rest = [
            p
            for p in inside
            if not whole
            or _uses_every_word(name, p)
            or (_is_named(name, p) and fold(p.name)[:1] == fold(name)[:1])
        ]
        keep = first + [p for p in rest if p not in first]
        keep += [p for p in near if p not in keep]
    return keep


def _in_region(store: Store, name: str, region: str, locale: str | None) -> list[Place]:
    """The places of a name inside a region, when ``region`` is one."""
    councils = store.region_councils.get(fold(region), set())
    named = called_so(name, _candidates(store, name, limit=None, locale=locale)) if councils else []
    return [p for p in named if councils_of(store, p) <= set(councils)]


def _split(store: Store, query: str, locale: str | None, near: bool = True) -> list[Place] | None:
    """ "Rye East Sussex" and "Headingley in Leeds" read as "Rye, East Sussex": the results
    of the name inside the scope, or None when the words are not a name and a scope. The
    name must be a place's whole name (or, with ``near``, a near-spelling of one) and the
    scope a known one, or "East Anglia" is East Kilbride (#329)."""
    words = query.split()
    splits = []
    for i in range(min(len(words) - 1, MAX_SPLIT_WORDS), 0, -1):
        name, scope = " ".join(words[:i]), " ".join(words[i:])
        if inside := _in_region(store, scope, name, locale):  # "London Hackney" is Hackney
            return inside
        splits.append((_plain(store, name), scope))
    # The longest name first ("Beeston Hill LS11" is not Beeston), and names as they are
    # spelt before near-spellings, of which a short word has too many ("Inner London" is
    # not Pinner)
    splits.sort(key=lambda split: fold(split[0]) not in store.whole_names)
    understood = None
    for name, scope in splits:
        whole = fold(name) in store.whole_names
        if not set(fold(name).split()) - _COMMON_WORDS:
            continue
        if not whole and not (near and len(name) >= MIN_NEAR_LETTERS):
            continue
        named = _called(name, _candidates(store, name, limit=None, locale=locale))
        scoped = _within_scopes(store, name, named, [scope]) if named else None
        if scoped and not near:  # "Stoke Newigton" is not Stoke near a Newington
            codes = scope_councils(store, scope)
            scoped = [p for p in scoped if councils_of(store, p) & codes]
        if scoped:
            return scoped
        if scoped is not None and whole:
            understood = scoped
    return understood


def _is_whole(place: Place, name: str) -> bool:
    """Whether a result has exactly this name, in the form shown or in English."""
    return fold(name) in {fold(n) for n in (place.name, place.name_en) if n}


def _uses_every_word(query: str, place: Place) -> bool:
    """Whether a result's name has every word of the query, the last one perhaps still
    being typed."""
    folded = fold(query)
    names = [fold(name) for name in (place.name, place.name_en) if name]
    return any(
        ARTICLE.sub("", folded) in name or _fits(_words(folded), name) == "all" for name in names
    )


# "Portswood (Southampton)", as search results and lists of the nearest places are labelled
_IN_BRACKETS = re.compile(r"^([^()]+) \((.+)\)$")


def search_place(
    store: Store, query: str, limit: int = 8, locale: str | None = None
) -> list[Place]:
    """What a text may mean, best first (see ``_search``). The neighbourhood or small area
    whose printed label it is comes before anything else, unless the first result means it
    already: "Headingley, Leeds" stays the suburb, which has a card to open."""
    return _told_apart(store, _meant(store, query, limit, locale), locale)


def _told_apart(store: Store, places: list[Place], locale: str | None) -> list[Place]:
    """Two villages of one name and council were two rows alike in every word ("Newbiggin,
    Westmorland and Furness"): each says its neighbourhood, or its small area where that is
    one as well. What is still alike has a code: two villages called Ballingarry are in two
    small areas called Ballingarry 001, and two neighbourhoods may share their Irish name."""

    def alike() -> list[int]:
        rows = [(p.kind, p.name, p.place_type, p.detail) for p in places]
        return [i for i, row in enumerate(rows) if rows.count(row) > 1]

    for column in ("msoa_name", "lsoa21nm"):
        for i in alike():
            p = places[i]
            if p.kind != "place":
                continue
            small = as_shown(store, p).lsoa21cd
            row = store.features.row(store.lsoa_index[small], named=True)
            council = p.detail.split(" (")[0]
            detail = f"{council} ({localised(row, column, locale)})"
            places[i] = p.model_copy(update={"detail": detail})
    for i in alike():
        p = places[i]
        code = p.lsoa21cd if p.kind == "place" else p.code
        inside = (p.detail or "").removesuffix(")")
        detail = f"{inside}, {code})" if inside != (p.detail or "") else f"{inside} ({code})"
        places[i] = p.model_copy(update={"detail": detail})
    return places


def _meant(store: Store, query: str, limit: int, locale: str | None) -> list[Place]:
    query = _reference(store, query)
    found = _search(store, query, limit, locale)
    if county := lookup_county(store, query):
        # Before "Kent" the hamlet in the New Forest, and after a city, a town or a council that
        # has the name itself, unless that is all of it (the county Bristol is the city)
        name = fold(county.name)
        first = found[:1] if name in store.town_names or name in store.council_codes else []
        if first and councils_of(store, first[0]) == store.county_councils[name]:
            return found
        county = _council_that_is(store, name, locale) or county
        before = [(p.kind, p.code) for p in (*first, county)]
        return [*first, county, *(p for p in found if (p.kind, p.code) not in before)][:limit]
    printed = lookup_label(store, query, locale)
    own = [(p.kind, p.code) for p in printed]
    if found and (found[0].kind, found[0].code) in own:
        return found
    # The suburb is meant by the name of the neighbourhood it is in ("Headingley, Leeds"; Crookes
    # in Sheffield is not in the one called Crookes), and Croy is not by
    # "Croy, Dullatar and Banton, North Lanarkshire"
    if found and named_area(store, found[0], by_name=False) in own:
        if fold(found[0].name) in {fold(p.name) for p in printed}:
            return found
    return [*printed, *(p for p in found if (p.kind, p.code) not in own)][:limit]


# What a council's name has beside a county's: "Orkney Islands", "Herefordshire, County of"
_BESIDE = re.compile(r"\b(?:the|city|county|of|islands)\b|\W")


def _council_that_is(store: Store, county: str, locale: str | None) -> Place | None:
    """The council that a county (folded) is, under another name: Orkney was "a county, not an
    area: name a council". The names decide with the borders, for in a pack of a few councils
    Leeds may be all there is of West Yorkshire."""
    code = store.county_council.get(county)
    if code is None:
        return None
    row = store.areas.filter((pl.col("code") == code) & (pl.col("level") == "lad"))
    if not row.height:
        return None
    council = row.row(0, named=True)
    alike = _BESIDE.sub("", county) == _BESIDE.sub("", fold(council["name"]))
    known = [store.council_codes.get(fold(name)) for name in INFORMAL.get(county, ())]
    return _area_place(council, store=store, locale=locale) if alike or known == [code] else None


THE = re.compile(r"^(?:the|isle of|island of) ", re.IGNORECASE)


def island_council(folded: str) -> str | None:
    """The council or county that an island is part of."""
    return next((c for c, names in ISLANDS.items() if folded in names), None)


def island_parts(store: Store, words: str) -> tuple[str, Place | None, list[str]] | None:
    """An island of `ISLANDS` ("Lewis", "Isle of Lewis"): what it is part of; the neighbourhood
    that is the island, or has it whole ("Arran"; "Mull, Iona, Coll and Tiree"), if there is
    one; and the names of those called after it. None for any other words."""
    folded = THE.sub("", fold(words))
    whole = island_council(folded)
    if not whole or folded in store.council_codes:
        return None
    code = store.council_codes.get(fold(whole))
    whole = store.areas.filter(pl.col("code") == code)["name"][0] if code else whole
    own = set(folded.split())
    inside = store.features.filter(pl.col("lad_cd").is_in(list(scope_councils(store, whole))))
    names = {
        name: code
        for name, code in inside.select("msoa_name", "msoa21cd").unique().sort("msoa_name").rows()
        if own <= set(fold(name).split())
    }
    itself = None
    if len(names) == 1:
        [(name, code)] = names.items()
        if not COMPASS & (set(fold(name).split()) - own):
            itself = lookup_code(store, code)
    return whole, itself, list(names)


def one_area(store: Store, ref: str) -> Place | None:
    """What a reference to one place or area finds first: not for a list of what it may be.
    What has the very name comes before an island: a small area of Lewis is called Coll."""
    first = next(iter(search_place(store, ref, limit=1)), None)
    if first and fold(first.name) == fold(_reference(store, ref)):
        return first
    if first and _CENTRE.search(_reference(store, ref).split(",")[0].strip()):
        return _at_the_centre(store, first)
    return _an_island(store, _reference(store, ref)) or first


def _at_the_centre(store: Store, place: Place) -> Place:
    """Of a city, or a council called after its town, the place at the centre, which means the
    neighbourhood there: "Edinburgh city centre" was compared as the whole council. Anything
    else is as it is: "Leeds City Centre" is a neighbourhood itself."""
    council = place.code if place.kind == "lad" else council_of_city(store, place)
    if not council:
        return place
    towns = [p for p in _candidates(store, town_of(lookup_code(store, council).name), limit=None)
             if p.place_type in ("City", "Town") and council in councils_of(store, p)]  # fmt: skip
    # Without the type of a city it is a part of it (``named_area``)
    return towns[0].model_copy(update={"place_type": None}) if towns else place


def _an_island(store: Store, ref: str) -> Place | None:
    """The neighbourhood that an island is. Where it has several or none, that is said with
    their names: a profile of "Lewis" was of Lewisham in London, as a ranking had been (#466).
    None for anything but an island that the pack holds."""
    found = island_parts(store, ref)
    if not found or not scope_councils(store, found[0]):
        return None
    whole, itself, parts = found
    if itself:
        return itself
    named = f"one of its neighbourhoods by name ({listed(parts)}), " if parts else ""
    raise LookupError(
        f"{ref!r} is an island in {whole} and no one area in the data. Give {named}a town on it "
        "or a postcode"
    )


def refuse_shared(store: Store, ref: str, place: Place) -> None:
    """Ask which one, where ``place`` was found by a label that several areas have: Waterford
    has two neighbourhoods called Kilmeadan. A list prints the code of each beside it."""
    if place.kind not in ("msoa", "lsoa"):
        return
    shared = lookup_label(store, _reference(store, ref))
    if len(shared) < 2:
        return
    rows = [store.features.row(_by_code(store, p.code)[1], named=True) for p in shared]
    councils = [row["lad_nm"] for row in rows]
    # "In Waterford" twice tells nobody which Kilmeadan it is
    which = [
        f"{p.code} around {place} in {council}"
        if councils.count(council) > 1 and (place := landmark(store, p.kind, row))
        else f"{p.code} in {council}"
        for p, row, council in list(zip(shared, rows, councils, strict=True))[:6]
    ]
    raise LookupError(
        f"{ref!r} is the name of {len(shared)} areas: {listed(which)}. Name one by its code"
    )


def landmark(store: Store, kind: str, row: dict) -> str | None:
    """What tells a neighbourhood or a small area (``row`` of the features) from the others of
    its name in its council: the nearest named place that is nearer to it than to any of them.
    Both parts of Bealanageary are nearest to Ballingeary, and the name of it told them no
    better apart. Each is where its residents are, not its first small area: Ballingeary lies in
    one of the two, and was said of the other. None where the twenty nearest places have none."""
    own, column = ("lsoa21nm", "lsoa21cd") if kind == "lsoa" else ("msoa_name", "msoa21cd")
    people = pl.col("population")
    middle = [((pl.col(c) * people).sum() / people.sum()).alias(c) for c in ("pwc_lat", "pwc_lon")]
    middles = (
        store.features.filter(pl.col(own) == row[own], pl.col("lad_nm") == row["lad_nm"])
        .group_by(column)
        .agg(middle)
        .rows()
    )
    [(lat, lon)] = [(lat, lon) for code, lat, lon in middles if code == row[column]]

    def away(lat: float, lon: float) -> pl.Expr:
        east = (pl.col("lon") - lon) * math.cos(math.radians(row["pwc_lat"]))
        return east**2 + (pl.col("lat") - lat) ** 2

    nearest = store.places.sort(away(lat, lon), "place_id").head(20)
    for code, *other in middles:
        if code != row[column]:
            nearest = nearest.filter(away(lat, lon) < away(*other))
    called = {fold(row[k]) for k in ("msoa_name", "lsoa21nm") if row[k]}
    return next((name for name in nearest["name"] if fold(name) not in called), None)


def unlabelled(store: Store, query: str, limit: int = 8) -> list[Place]:
    """What the search has for a text, whether or not a result is printed so."""
    return _search(store, _reference(store, query), limit, None)


# What follows the comma in "Bristol, City of" and "Herefordshire, County of"
_AFTER_COUNCIL = ("city of", "county of")


def _search(store: Store, query: str, limit: int, locale: str | None) -> list[Place]:
    """Rank candidate places for free text, best first.

    A postcode, an area code or a nation's name is exact. "Place, Scope" (one or more
    scopes after commas) searches the place and keeps the results inside the scope: a
    nation, a region, a county, a council or a town, in any language the pack knows; an
    exact reference before the comma ("LS6, Leeds") is kept when the scope agrees. A scope
    that names nothing known finds nothing ("Perth, Australia"). "Rye East Sussex" without
    the comma is tried as "Rye, East Sussex" when no name has all the words.
    """
    if not query:
        return []
    label = _IN_BRACKETS.match(query)
    if label and fold(query) not in store.whole_names:
        query = f"{label[1]}, {label[2]}"
    for exact in (
        lookup_postcode(store, query),
        lookup_postcode_group(store, query, locale),
        lookup_code(store, query),
        lookup_nation(store, query, locale),
        lookup_area_name(store, query, locale),
    ):
        if exact:
            return [exact]
    area = bare_scope(store, query)  # "the South East of England", "E Yorks"
    if fold(area) != fold(query) and "," not in query:
        if fold(area) in store.region_councils or fold(area) in store.council_codes:
            return _search(store, area, limit, locale)
    if (found := _in_postcode(store, query, locale)) is not None:
        return found[:limit]
    code = _CODE_AT_START.match(query)  # "SE22 London" is "SE22, London"
    parts = [p.strip() for p in (code.groups() if code else query.split(",")) if p.strip()]
    # A ranking prints councils as "Bristol, City of" and "Herefordshire, County of"
    parts = [p for p in parts if fold(p) not in _AFTER_COUNCIL]
    if len(parts) >= 2:
        # "London, Hackney" is Hackney
        if inside := _in_region(store, parts[1], parts[0], locale):
            if inside := _within_scopes(store, parts[1], inside, parts[2:]):
                return inside[:limit]
        exact = next(
            (
                e
                for e in (
                    lookup_postcode(store, parts[0]),
                    lookup_postcode_group(store, parts[0], locale),
                    lookup_code(store, parts[0]),
                )
                if e
            ),
            None,
        )
        if exact:
            scoped = _within_scopes(store, parts[0], [exact], parts[1:])
            return [exact] if scoped is None else scoped
        found = _candidates(store, parts[0], limit=None, locale=locale)
        scoped = _within_scopes(store, parts[0], found, parts[1:], True)
        if scoped is not None:
            return scoped[:limit]
        # Not a scope: at most a name with a comma in it, spelt nearly
        found = [p for p in _candidates(store, query, locale=locale) if "," in p.name]
        return [p for p in found if _is_named(query, p)][:limit]

    found = _candidates(store, query, locale=locale)
    if found and _uses_every_word(query, found[0]):
        return found[:limit]
    # The best match leaves words over, or there is none: what the words are together
    # comes before what one of them is alone, and before a near-spelling ("Epworth
    # Lincolnshire" is not North Lincolnshire)
    if found and _is_named(query, found[0]):
        return (_split(store, query, locale, near=False) or found)[:limit]
    if longer := [p for p in found if fold(p.name).startswith(f"{fold(query)} ")]:
        # "London Bridge" is London Bridge & Bermondsey West before it is London
        return (longer + [p for p in found if p not in longer])[:limit]
    plain = _plain_of_each(store, query)
    if plain != query and (named := _search(store, plain, limit, locale)):
        # "Newcastle upon Tyne city centre" is the neighbourhood Newcastle City Centre
        asked, town = set(_words(fold(query))), councils_of(store, named[0])
        centre = [
            p
            for p in found
            if "centre" in (words := set(_words(fold(p.name)))) <= asked
            and words - _COMMON_WORDS
            and councils_of(store, p) & town
        ]
        return (centre + named)[:limit]
    if plain != query:  # "Heathrow Airport" is no neighbourhood called Airport, in Dublin
        own = set(_words(fold(plain)))
        found = [p for p in found if own & set(_words(fold(p.name)))]
    scoped = _split(store, query, locale)
    if scoped is not None:
        return scoped[:limit]
    if COUNTY_WORDS.match(query):
        # A county that the pack does not hold is not a town that shares its name
        county = bare_county(store, query)
        return _search(store, county, limit, locale) if county != query else []
    town = fold(query).removesuffix("shire")
    if not found and len(town) >= 6 and town in store.whole_names:
        return _search(store, town, limit, locale)  # "Stirlingshire": Stirling
    # A region is only itself: "the West of England" is not the East of England
    return [p for p in found if p.kind != "region" or _is_named(query, p)][:limit]


def not_found(store: Store, ref: str, what: str = "") -> LookupError:
    """The error for a reference that finds nothing. With a comma in it, the error names
    the part that was not understood, or that has no such place, and says where there is
    one: "Couldn't find 'Isle of Skye'. There is a Portree in Highland."."""
    ref = _reference(store, ref, what)
    parts = [part.strip() for part in ref.split(",") if part.strip()]
    name, *scopes = [p for p in parts if fold(p) not in _AFTER_COUNCIL] or [ref]
    scopes = scopes[:MAX_SCOPES]
    if not scopes:
        return LookupError(f"Couldn't find {what}{ref!r}")
    unknown = next((scope for scope in scopes if not scope_councils(store, scope)), None)
    found = _called(name, _candidates(store, name, limit=None))
    # The settlements of the name, else its neighbourhoods; a council has no other above it
    found = [p for p in found if p.kind == "place"] or [p for p in found if p.kind == "msoa"]
    councils = list(dict.fromkeys(p.detail.split(" (")[0] for p in found if p.detail))
    if not councils:
        why = f": {unknown!r} is no place, council, county, region or country here"
        return LookupError(f"Couldn't find {what}{ref!r}{why if unknown else ''}")
    missing = repr(unknown) if unknown else f"{name!r} in {', '.join(scopes)!r}"
    where = [f"in {council}" for council in councils[:3]] + ["elsewhere"] * (len(councils) > 3)
    article = "an" if found[0].name[0] in "AEIOU" else "a"
    return LookupError(
        f"Couldn't find {missing}. There is {article} {found[0].name} {listed(where)}."
    )


def _first(store: Store, ref: str, what: str) -> Place:
    """What a reference to one place or area means. A nation, a region or a county is neither
    a neighbourhood nor a point: say so."""
    wide = county_scope(store, bare_scope(store, ref))
    if wide and len(wide.values) > 1:  # "Yorkshire", which was a village of that ending
        several = f"{len(wide.values)} {'counties' if wide.column == 'county' else 'regions'}"
        asked = _reference(store, ref)
        meant = several if fold(asked) == fold(wide.label) else wide.label
        raise LookupError(
            f"{asked} is {meant}, not one area: rank within it, or name a place, "
            "a postcode or a council"
        )
    place = one_area(store, ref)
    if not place:
        raise not_found(store, ref, what)
    if place.kind in ("nation", "region", "county"):
        raise LookupError(
            f"{place.name} is a {place.kind}, not an area: name a place, a postcode or a "
            "council, or rank within it"
        )
    refuse_shared(store, ref, place)
    return place


# The levels that have a middle, and the column of a small area that holds each
_MIDDLES = {"msoa": "msoa21cd", "lad": "lad_cd"}


def nearest_its_middle(store: Store, msoa: str) -> tuple[str, Point]:
    """The small area of a neighbourhood that is nearest to where its residents live on average,
    and where its own do. The one with the most residents was called its centre: in one
    neighbourhood of seven it was the farthest from that middle (#256)."""
    inside = store.features.filter(pl.col("msoa21cd") == msoa)
    people = pl.col("population").cast(pl.Float64)
    away = sum(
        (pl.col(c) - (pl.col(c) * people).sum() / people.sum()) ** 2 for c in ("pwc_x", "pwc_y")
    )
    home = inside.sort(away, "lsoa21cd").row(0, named=True)
    return home["lsoa21cd"], Point(lat=home["pwc_lat"], lon=home["pwc_lon"])


def middle_of(store: Store, level: str, code: str) -> tuple[str, Point]:
    """Where a council or a neighbourhood is, as a small area and a point: the place of its
    own name inside it (York's city centre), a city or a town before a suburb or a village.
    Where it has none, a council's most populous small area, and the one in the middle of a
    neighbourhood.

    One rule for a council's name and its code, for "near" and for a profile: it was in three
    places (#351), by its name its namesake, by its code its most populous small area (the
    students' halls), and for "near" the middle of its bounding box. "Near" a neighbourhood goes
    by it too; the small area that its card names is the one of `nearest_its_middle`."""
    inside = store.features.filter(pl.col(_MIDDLES[level]) == code)
    first = inside.row(0, named=True)
    # Only from inside it: there is a village called Croydon in Cambridgeshire, and it was
    # the London borough's profile
    named = store.places.filter(pl.col("lsoa21cd").is_in(inside["lsoa21cd"].to_list()))
    area_name = first[{"msoa": "msoa_name", "lad": "lad_nm"}[level]]
    names = {fold(area_name), fold(town_of(area_name))}
    # Folded here and not by polars (``map_elements``): a Python function in one of its threads
    # waits for the interpreter, which another look-up holds while it waits for those threads
    named = named.filter(
        pl.Series([fold(name) in names for name in named["name"]], dtype=pl.Boolean)
    )
    if named.height:
        rank = pl.col("place_type").replace_strict(KIND_PRIORITY, default=0)
        place = named.sort(rank, "place_id", descending=[True, False]).row(0, named=True)
        return place["lsoa21cd"], Point(lat=place["lat"], lon=place["lon"])
    if level == "msoa":
        return nearest_its_middle(store, code)
    # A real place inside it: the middle of its bounding box may be a bay or the next council
    home = inside.sort("population", "lsoa21cd", descending=[True, False]).row(0, named=True)
    return home["lsoa21cd"], Point(lat=home["pwc_lat"], lon=home["pwc_lon"])


def resolve_point(store: Store, ref: str) -> tuple[Point, str, str]:
    """A location for "near X": postcode, code or place name → (point, label, nation)."""
    place = _first(store, ref, "a place called ")
    if place.centre is None:
        raise not_found(store, ref, "a place called ")
    label = place.name if not place.detail else f"{place.name} ({place.detail})"
    point = place.centre
    if place.kind in _MIDDLES:
        # The middle of Sheffield's bounding box is on the moors, 7 km from the city
        point = middle_of(store, place.kind, place.code)[1]
    # A postcode or a town by its small area, and an area by its own code: both begin with
    # the nation's letter
    return point, label, (place.lsoa21cd or place.code)[0]


def resolve_lsoa(store: Store, ref: str) -> str:
    """An LSOA for a postcode, LSOA code or place name (see ``small_area_of``).

    A council resolves through its namesake place ("Manchester" the city, whose point is the
    city centre), see ``middle_of``, and a neighbourhood to the small area nearest its middle.
    """
    return resolve_area(store, ref)[0]


def place_of_id(store: Store, place_id: str, locale: str | None = None) -> Place | None:
    """The gazetteer's place of that id, by its name in the locale."""
    hit = store.places.filter(pl.col("place_id") == place_id)
    if hit.is_empty():
        return None
    row = hit.row(0, named=True)
    return Place(
        kind="place", name=localised(row, "name", locale), code=place_id,
        lsoa21cd=row["lsoa21cd"], place_type=row["place_type"],
        centre=Point(lat=row["lat"], lon=row["lon"]),
    )  # fmt: skip


def resolve_area(
    store: Store, ref: str, place: str | None = None, locale: str | None = None
) -> tuple[str, Place | None]:
    """The LSOA that stands for a reference (see ``resolve_lsoa``) and, when the reference
    named something larger than one small area (a neighbourhood, a council, a town, a suburb
    or a postcode district), the place it named: a profile of "Hebden Bridge" is of one small
    area in it, and should say so (#228). ``place``: the gazetteer's id of the place that a
    neighbourhood was opened for. The neighbourhood by its code or its name is then resolved as
    that place is; the id of a place in another is passed over. So is a small area of Northern
    Ireland, which is its own neighbourhood, for the city whose centre it has: the search box
    opens Belfast there, and the card had nothing of Belfast's own scores (#653)."""
    top = _first(store, ref, "an area for ")
    if place and top.kind == "lsoa" and top.code in store.neighbourhood_index:
        city = place_of_id(store, place, locale)
        if city and council_of_city(store, city) and small_area_of(store, city) == top.code:
            return top.code, city
    if place and top.kind == "msoa" and (found := place_of_id(store, place, locale)):
        if council_of_city(store, found):
            # Edinburgh means the council wherever it is asked for by its name. This is the
            # neighbourhood at its centre, which the search box opens
            found = found.model_copy(update={"place_type": None})
        top = found if named_area(store, found) == ("msoa", top.code) else top
    larger = None if top.kind in ("lsoa", "postcode") else top
    if small := small_area_of(store, top):
        return small, larger
    raise LookupError(f"Couldn't find an area for {ref!r}")


def as_shown(store: Store, place: Place) -> Place:
    """A search result as whoever asked is given it: a place that means the neighbourhood next
    door (``named_area``) has its small area and its centre there. The page opens the one and
    flies to the other, and "Alwoodley" in the search box was Moor Allerton (#565). In here a
    result keeps the place's own point, which "near Alwoodley" is measured from."""
    area = named_area(store, place)
    if not place.lsoa21cd or area in (None, named_area(store, place, by_name=False)):
        return place
    code, centre = nearest_its_middle(store, area[1])
    return place.model_copy(update={"lsoa21cd": code, "centre": centre, "next_door": True})


def as_found(store: Store, place: Place) -> FoundPlace:
    """`as_shown` with the neighbourhood that the page opens a place as. The page worked it out
    from the scores, and a town that was searched before they had loaded was opened as one small
    area of it, and stayed so (#653)."""
    shown = as_shown(store, place)
    around = None
    if place.kind == "place" and shown.lsoa21cd in store.lsoa_index:
        code = store.features["msoa21cd"][store.lsoa_index[shown.lsoa21cd]]
        around = None if code == shown.lsoa21cd else code
    return FoundPlace(**shown.model_dump(), neighbourhood=around)


def small_area_of(store: Store, place: Place) -> str | None:
    """The small area that a search result is shown as: the one it is, or that its point is in;
    of a council, a neighbourhood and a place that means the one next door, the middle of it."""
    if small := as_shown(store, place).lsoa21cd:
        return small
    if area := named_area(store, place):
        find = nearest_its_middle(store, area[1]) if area[0] == "msoa" else middle_of(store, *area)
        return find[0]
    return nearest_lsoa(store, place.centre) if place.centre else None


def council_of_city(store: Store, place: Place) -> str | None:
    """The code of the council that is the city a result names, under a longer name:
    Edinburgh's is City of Edinburgh, and the City of Westminster's is Westminster. None for a city
    inside a council that is named for more (Bath, Durham) and for anything but a city."""
    if place.place_type != "City" or place.lsoa21cd not in store.lsoa_index:
        return None
    row = store.lsoa_index[place.lsoa21cd]
    named_for = town_of(store.features["lad_nm"][row])
    its = place.model_copy(update={"name": town_of(place.name)})
    its_name = _is_whole(place, named_for) or _is_whole(its, named_for)
    return store.features["lad_cd"][row] if its_name else None


def named_area(store: Store, place: Place, by_name: bool = True) -> tuple[str, str] | None:
    """The (level, code) a place means wherever areas are averaged or compared: a neighbourhood
    or a council is itself; a city that has a council to itself is that council, as York is;
    any other named town or suburb is a neighbourhood, not one small area of it.

    That is the one of its own name where its council has it (``Store.own_neighbourhoods``):
    "Dalkeith" was Eskbank and Newbattle, which its point lies in, and "Dalkeith, Midlothian" was
    Dalkeith (#565). Else, at the centre of a city, and without ``by_name``, it is the
    neighbourhood it sits in."""
    if place.kind in ("msoa", "lad") and place.code:
        return place.kind, place.code
    if place.kind == "place" and place.lsoa21cd in store.lsoa_index:
        if council := council_of_city(store, place):
            return "lad", council
        if by_name and place.place_type and (own := store.own_neighbourhoods.get(place.code)):
            return "msoa", own
        return "msoa", store.features["msoa21cd"][store.lsoa_index[place.lsoa21cd]]
    return None


def nearest_lsoa(store: Store, point: Point) -> str:
    """The LSOA whose population-weighted centroid is nearest the point (on the grid)."""
    _, idx = store.lsoa_tree.query(to_bng(point.lon, point.lat))
    return store.features["lsoa21cd"][int(idx)]
