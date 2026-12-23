"""Find what a user means: a postcode, an LSOA/MSOA/LAD code, a place or an area name."""

import math
import re
from collections import Counter
from dataclasses import dataclass
from typing import Literal

import polars as pl
from rapidfuzz import fuzz, process

from lix_api.agent.messages import message
from lix_api.models import Place, Point
from lix_api.services.names import base_locale, council_name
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
# How far from the post town or the council of an address a place outside it may lie
POST_TOWN_KM = 25

KIND_PRIORITY = {"nation": 7, "lad": 6, "region": 5, "City": 5, "Town": 4, "msoa": 3,
                 "Suburban Area": 3, "Village": 2, "Other Settlement": 1, "Hamlet": 0}  # fmt: skip


def _reference(text: str, what: str = "") -> str:
    """A name as the search and the scopes read it: repaired, every run of white space one
    space (the patterns below count on it), and refused when it is too long to be a name.
    Each function that takes a name from outside starts here."""
    # A name pasted from a page or a file that was decoded wrongly ("Ynys MÃ´n") is read
    # as it was written: folded as it came it is "ynys ma n", which finds the village
    # Ynys before Ynys Môn (#230)
    text = " ".join(repair_mojibake(text).split())
    if len(text) > MAX_REF:
        raise LookupError(f"Couldn't find {what}{text[:MAX_REF_SHOWN].rstrip() + '…'!r}")
    return text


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


def _group_place(kind: str, code: str, shown: str, row: dict, locale: str | None) -> Place:
    return Place(
        kind=f"postcode_{kind}", name=shown, code=code, lsoa21cd=row["lsoa21cd"],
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
        shown = f"{norm[:-1]} {norm[-1]}" if kind == "sector" else norm
        return _group_place(kind, norm, shown, row, locale)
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
    return Place(kind=row["level"], name=shown, code=row["code"], detail=detail,
                 centre=centre, bbox=bbox,
                 name_en=row["name"] if shown != row["name"] else None)  # fmt: skip


def lookup_area_name(store: Store, text: str, locale: str | None = None) -> Place | None:
    """An area whose name, as the pack spells it, is the whole query ("Bristol, City of",
    "Kingston upon Hull, City of"): an exact folded match, so the comma inside the name
    is never read as a scope. The highest level wins when several share a name."""
    folded = fold(text)
    if "," not in text or not folded:
        return None
    n_areas = store.areas.height
    hits = [i % n_areas for i, name in enumerate(store.area_search_names) if name == folded]
    if not hits:
        return None
    rows = [store.areas.row(i, named=True) for i in dict.fromkeys(hits)]
    rows = [r for r in rows if r["level"] != "nation"]
    if not rows:
        return None
    row = max(rows, key=lambda r: KIND_PRIORITY.get(r["level"], 0))
    return _area_place(row, store=store, locale=locale)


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
        return []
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
    return [n for n in (short, short.removesuffix(" Spa")) if len(n) < len(name)]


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
    columns = ("name", "place_type", "local_authority")
    name_of, kind_of, council_of = (store.places[column] for column in columns)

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


def _candidates(
    store: Store, query: str, limit: int | None = 40, locale: str | None = None
) -> list[Place]:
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
    hits, whole, begun = [], False, False
    for t, (_, names, *_) in enumerate(tables):
        for name, score, idx in process.extract(
            bare, names, scorer=fuzz.WRatio, processor=None, limit=None,
            score_cutoff=MIN_SIMILARITY,
        ):  # fmt: skip
            fits = None if too_short(ARTICLE.sub("", name)) else _fits(asked, name)
            if fits:
                if folded != bare:  # "The Lake" is itself before it is Lake
                    score = 100.0 if name == folded else min(score, 92.0)
                hits.append((t, name, score, idx))
                whole = whole or fits == "all"
                begun = begun or f"{ARTICLE.sub('', name)} ".startswith(f"{bare} ")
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
        # One result per code: "Dùn Èideann" and "Dún Éideann" are the same Edinburgh
        if (t, code) in seen or not room[t]:
            continue
        seen.add((t, code))
        room[t] -= 1
        found = tables[t][0].row(row, named=True)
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
            detail=council_name(store, found["local_authority"], locale),
            centre=Point(lat=found["lat"], lon=found["lon"]),
            name_en=found["name"] if matched != found["name"] else None,
        ))  # fmt: skip
    return out


def _councils_of(store: Store, place: Place) -> set[str]:
    """The codes of the councils a result lies in: its own, the one its small area is in
    and the one its detail names (the two differ for a village on a border), or every one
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
    if place.kind in ("place", "msoa") and place.detail:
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
_COUNTY_WORDS = re.compile(
    r"^(?:the )?(?:county|contae|co)\b\.?(?: of)? (.+)$|^(.+) county$", re.IGNORECASE
)
# The short names of counties that the post used, and people still write after a town
SHORT_COUNTIES = {
    "beds": "Bedfordshire", "berks": "Berkshire", "bucks": "Buckinghamshire",
    "cambs": "Cambridgeshire", "glos": "Gloucestershire", "hants": "Hampshire",
    "herefs": "Herefordshire", "herts": "Hertfordshire", "lancs": "Lancashire",
    "leics": "Leicestershire", "lincs": "Lincolnshire", "northants": "Northamptonshire",
    "notts": "Nottinghamshire", "oxon": "Oxfordshire", "salop": "Shropshire",
    "staffs": "Staffordshire", "warks": "Warwickshire", "wilts": "Wiltshire",
    "worcs": "Worcestershire", "yorks": "Yorkshire", "n yorks": "North Yorkshire",
    "s yorks": "South Yorkshire", "w yorks": "West Yorkshire",
}  # fmt: skip


def bare_county(store: Store, words: str) -> str:
    """A county by its own name, however it was written: "County Cork", "Co. Cork",
    "county of Cork" and "Cork county" are Cork, "Co. Durham" is County Durham, "Herts" is
    Hertfordshire. Words that name something as they stand ("County Durham", the council
    "Cork County"), and those that name no county, are left as they are (#328)."""
    folded = " ".join(fold(words).split())
    if folded in SHORT_COUNTIES and folded not in store.whole_names:
        return SHORT_COUNTIES[folded]
    written = _COUNTY_WORDS.match(words.strip())
    if not written or folded in store.county_names or folded in store.whole_names:
        return words
    rest = (written[1] or written[2]).strip()  # "Co. Durham" folded is "co  durham"
    for name in (rest, f"County {rest}"):
        if fold(name) in store.county_names:
            return store.county_names[fold(name)]
    return words


def named_counties(store: Store, words: str) -> dict[str, set[str]]:
    """The counties a word names, each with its council codes: the county of that name
    ("Devon", "County Durham", "Dublin"), else every county whose name ends with the word
    ("Yorkshire": North, South and West Yorkshire and the East Riding of Yorkshire;
    "Sussex": East and West)."""
    return _named(store.county_names, store.county_councils, words)


def _listed(names: list[str]) -> str:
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
    """
    words = _ARTICLE.sub("", bare_county(store, _reference(words)))
    folded = fold(words)
    if not folded or folded in store.region_councils or folded in store.scope_aliases:
        return None

    def scope(found: dict[str, set[str]], column: str) -> WideScope:
        return WideScope(
            _listed(list(found)), column, tuple(found), frozenset().union(*found.values())
        )

    counties = named_counties(store, words)
    if folded in store.county_names:
        english = "E" in store.county_nations.get(folded, ())
        if not english and folded in store.council_names_folded:
            return None
        return scope(counties, "county")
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
    top = search_place(store, words, limit=1)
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


def bare_scope(store: Store, words: str) -> str:
    """The words for a place to rank within, without the nation or the country that a
    county, a region or a nation lies in: "Kent, UK", "Devon, England", "London, UK" and
    "Scotland, UK" are Kent, Devon, London and Scotland (#328). A town or a council keeps
    it, for it tells "Perth, Scotland" from its namesakes; so does a county that is not in
    the nation named."""
    words = _reference(words)
    parts = ", ".join(part.strip() for part in words.split(",")).split()
    if fold(words) not in store.scope_aliases:
        for i in range(1, len(parts)):
            nations = store.scope_aliases.get(fold(" ".join(parts[i:])))
            if nations:
                inner = bare_scope(store, " ".join(parts[:i]).rstrip(" ,"))
                lies_in = _nations_of(store, inner)
                return inner if lies_in and lies_in <= set(nations) else words
    return bare_county(store, words)


# Northern Ireland's counties, which the pack does not hold (#315): a town written with one
# ("Portrush, Co. Antrim") is at least in Northern Ireland
_NI_COUNTIES = frozenset({"antrim", "armagh", "down", "fermanagh", "londonderry", "tyrone"})
# Counties that are gone and still follow a town's name → the ones that hold them now
_OLD_COUNTIES = {
    "middlesex": ("Greater London", "Surrey", "Hertfordshire"),
    "middx": ("Greater London", "Surrey", "Hertfordshire"),
    "avon": ("Bristol", "Somerset", "Gloucestershire"),
    "humberside": ("East Riding of Yorkshire", "Lincolnshire"),
    "cleveland": ("North Yorkshire", "County Durham"),
}
# Words that many names have and that are no scope on their own
_COMMON_WORDS = COMPASS | {"and", "centre", "city", "county", "of", "the", "town", "upon"}
# "City of Leeds", "Leeds city centre", "Leeds City Council", "central Leeds": Leeds
_KIND_WORDS = re.compile(
    r"^(?:the )?(?:(?:royal|london|metropolitan) )*(?:city|borough|town|district) of "
    r"|^central | (?:(?:city|town|village) )?cent(?:re|er)$"
    # At most two before it ("Caerphilly County Borough Council"), each written out: a
    # repeat would be read again from every "city" of "city city city"
    r"| (?:(?:city|town|borough|district|county) )?(?:(?:city|town|borough|district|county) )?"
    r"council$| (?:city|town)$",
    re.IGNORECASE,
)
# The postcode or a part of one that a scope ends in ("London SW4", "LS6 3HN"), or the
# number of a postal district ("Dublin 6")
_CODE_AT_END = re.compile(
    r"\b(?:([A-Z]{1,2}\d[A-Z\d]?)(?: ?\d(?:[A-Z]{2})?)?|\d{1,2}W?)$", re.IGNORECASE
)
_IN = re.compile(r"^(?:in|near|at) ", re.IGNORECASE)
# What a town's address can name it by; a hamlet called Isle of Man is no scope of Douglas
_SCOPE_PLACES = frozenset({"City", "Town", "Suburban Area", "Village"})


def _plain(store: Store, words: str) -> str:
    """The name alone, without the kind of place it is said to be ("Bath city centre",
    "City of York"); a name that has the word ("New Town") keeps it."""
    return words if fold(words) in store.whole_names else _KIND_WORDS.sub("", words)


def _bare(words: str) -> str:
    """The words from their first letter or digit to their last."""
    read = [i for i, ch in enumerate(words) if ch.isalnum()]
    return words[read[0] : read[-1] + 1] if read else ""


def _is_named(words: str, place: Place) -> bool:
    """Whether the words are the result's whole name, or a near-spelling of it."""
    asked = " ".join(_words(fold(words)))
    return any(
        fuzz.ratio(asked, " ".join(_words(fold(name)))) >= MIN_SIMILARITY
        for name in (place.name, place.name_en)
        if name
    )


def _called(name: str, places: list[Place]) -> list[Place]:
    """The places of a name, or of a near-spelling where none has it: Leeds is not Lees."""
    asked = _words(fold(name))
    whole = [p for p in places if asked in (_words(fold(p.name)), _words(fold(p.name_en or "")))]
    return whole or [p for p in places if _is_named(name, p)]


def _councils_named(store: Store, words: str, unfinished: bool = False) -> set[str]:
    """The councils that a whole name means: a nation's or a country's, a region's, those
    of the county or counties of the name, those with the words in their own name, else
    those with a place of the name ("Saltaire, Shipley"). ``unfinished``: see
    ``scope_councils``."""
    county = _COUNTY_WORDS.match(words)
    words = bare_county(store, words)
    folded = fold(words)
    asked = set(folded.split())
    if not asked - _COMMON_WORDS:
        return set()
    codes = store.council_codes
    nations = store.scope_aliases.get(folded, ())
    if folded in _NI_COUNTIES or (
        county and fold(county[1] or county[2]) in _NI_COUNTIES | {"derry"}
    ):
        nations = ("N",)
    if nations:
        return {code for code in codes.values() if code[0] in nations}
    found = set(store.region_councils.get(folded, ()))
    # Every council with a small area in the county: a place the county divides its
    # council from ("Yarm, North Yorkshire" in Stockton-on-Tees) is still found
    for name in _OLD_COUNTIES.get(folded, (words,)):
        found = found.union(*named_counties(store, name).values())
    if len(folded) >= MIN_FUZZY_LETTERS:
        found |= {code for name, code in codes.items() if asked <= set(name.split())}
    if found:
        return found
    places = [
        p
        for p in _candidates(store, words, limit=None)
        if (p.kind != "place" or p.place_type in _SCOPE_PLACES) and _is_named(words, p)
    ]
    same = [p for p in places if fold(p.name) == fold(places[0].name)]
    found = found.union(*(_councils_of(store, p) for p in same))
    if unfinished:
        for names in (store.council_codes, store.region_councils, store.county_councils):
            for name, code in names.items():
                if name.startswith(folded):
                    found |= {code} if isinstance(code, str) else code
        for name in store.scope_aliases:
            if name.startswith(folded):
                found |= _councils_named(store, name)
    return found


def scope_councils(store: Store, scope: str, unfinished: bool = False) -> set[str]:
    """The council codes a scope means ("Dublin": Dublin City, South Dublin, Fingal, Dún
    Laoghaire-Rathdown; "Devon"; "Co. Louth"; "Scotland"; "City of York"; "London SW4");
    none when it names nothing known. With ``unfinished``, one that is still being typed
    ("Headingley, Lee") means every council, county, region and nation it may become too."""
    scope = _IN.sub("", _bare(_reference(scope)))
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
    code = _CODE_AT_END.search(scope)
    if code:
        before = scope[: code.start()].rstrip(" ,")
        rest = named(before) if before else set()
        if not code[1] or (before and not rest):
            return rest
        district = f"^{code[1].upper()}[A-Z]?$"
        inside = pl.col("postcode_norm").str.head(-3).str.contains(district)
        areas = set(store.postcodes.filter(inside)["lsoa21cd"])
        if areas and "postcode_district" in store.places.columns:
            # A village's own district may have no postcode in its small area
            inside = pl.col("postcode_district").str.contains(district)
            areas |= set(store.places.filter(inside)["lsoa21cd"])
        rows = [store.lsoa_index[a] for a in areas if a in store.lsoa_index]
        return set(store.features["lad_cd"][rows])
    return set()


def _near_scope(
    store: Store, name: str, candidates: list[Place], scope: str, unfinished: bool
) -> list[Place]:
    """The candidates called ``name`` that lie near a town, a city or a council the scope
    names: an address gives the post town, which may be another council's ("Portishead,
    Bristol" is in North Somerset, "Hessle, Hull" in the East Riding)."""
    scope = _plain(store, scope)
    folded = fold(scope)
    asked = set(folded.split())
    named = [p for p in _called(name, candidates) if p.centre]
    if not named or not asked - _COMMON_WORDS or folded in store.scope_aliases:
        return []
    codes = {
        code
        for council, code in store.council_codes.items()
        if asked <= set(council.split()) or (unfinished and council.startswith(folded))
    }
    councils = store.areas.filter(pl.col("code").is_in(list(codes)))
    points = [_area_place(row).centre for row in councils.iter_rows(named=True)]
    towns = [p for p in _candidates(store, scope, limit=None) if p.place_type in ("City", "Town")]
    points += [p.centre for p in _called(scope, towns)]
    middles = [to_bng(point.lon, point.lat) for point in points if point]
    return [
        p
        for p in named
        if any(
            math.dist(to_bng(p.centre.lon, p.centre.lat), middle) <= POST_TOWN_KM * 1000
            for middle in middles
        )
    ]


def _within_scopes(
    store: Store, name: str, candidates: list[Place], scopes: list[str], unfinished: bool = False
) -> list[Place] | None:
    """Keep the candidates for ``name`` inside every scope named after the comma
    ("Morningside, Edinburgh", "Stirling, Scotland", "Ranelagh, Dublin", "Clapham,
    London"), or near one that is a post town and has none inside, so that "Richmond,
    Scotland" is empty rather than Richmond in Yorkshire. None when a scope names nothing
    known: "Perth, Australia" is not Perth (#329)."""
    keep = candidates
    for scope in scopes[:MAX_SCOPES]:
        codes = scope_councils(store, scope, unfinished)
        if not codes:
            return None
        inside = [
            p
            for p in keep
            if (councils := _councils_of(store, p)) & codes
            and (councils <= codes or p.kind not in ("region", "nation"))
        ]
        if any(p in inside for p in _called(name, keep)):
            keep = inside
            continue
        # A longer name inside ("Anlaby Park" in Hull) comes before the place that is only
        # near (Anlaby), and that before a name inside that is another ("East Ella" for
        # "West Ella, Hull")
        longer = [p for p in inside if _uses_every_word(name, p)]
        near = [p for p in _near_scope(store, name, keep, scope, unfinished) if p not in longer]
        keep = longer + near + [p for p in inside if p not in longer and p not in near]
    return keep


def _split(store: Store, query: str, locale: str | None, near: bool = True) -> list[Place] | None:
    """ "Rye East Sussex" and "Headingley in Leeds" read as "Rye, East Sussex": the results
    of the name inside the scope, or None when the words are not a name and a scope. The
    name must be a place's whole name (or, with ``near``, a near-spelling of one) and the
    scope a known one, or "East Anglia" is East Kilbride (#329)."""
    words = query.split()
    splits = [
        (_plain(store, " ".join(words[:i])), " ".join(words[i:]))
        for i in range(min(len(words) - 1, MAX_SPLIT_WORDS), 0, -1)
    ]
    # The longest name first ("Beeston Hill LS11" is not Beeston), and names as they are
    # spelt before near-spellings
    splits.sort(key=lambda split: fold(split[0]) not in store.whole_names)
    understood = None
    for name, scope in splits:
        whole = fold(name) in store.whole_names
        if not set(fold(name).split()) - _COMMON_WORDS or not (whole or near):
            continue
        named = _called(name, _candidates(store, name, limit=None, locale=locale))
        scoped = _within_scopes(store, name, named, [scope]) if named else None
        if scoped:
            return scoped
        if scoped is not None and whole:
            understood = scoped
    return understood


def _uses_every_word(query: str, place: Place) -> bool:
    """Whether a result's name has every word of the query, the last one perhaps still
    being typed."""
    folded = fold(query)
    names = [fold(name) for name in (place.name, place.name_en) if name]
    return any(
        ARTICLE.sub("", folded) in name or _fits(_words(folded), name) == "all" for name in names
    )


def search_place(
    store: Store, query: str, limit: int = 8, locale: str | None = None
) -> list[Place]:
    """Rank candidate places for free text, best first.

    A postcode, an area code or a nation's name is exact. "Place, Scope" (one or more
    scopes after commas) searches the place and keeps the results inside the scope: a
    nation, a region, a county, a council or a town, in any language the pack knows; an
    exact reference before the comma ("LS6, Leeds") is kept when the scope agrees. A scope
    that names nothing known finds nothing ("Perth, Australia"). "Rye East Sussex" without
    the comma is tried as "Rye, East Sussex" when no name has all the words.
    """
    query = _reference(query)
    if not query:
        return []
    for exact in (
        lookup_postcode(store, query),
        lookup_postcode_group(store, query, locale),
        lookup_code(store, query),
        lookup_nation(store, query, locale),
        lookup_area_name(store, query, locale),
    ):
        if exact:
            return [exact]
    parts = [p.strip() for p in query.split(",") if p.strip()]
    if len(parts) >= 2:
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
        found = _candidates(store, query, locale=locale)
        return [p for p in found if _is_named(query, p)][:limit]

    found = _candidates(store, query, locale=locale)
    if found and _uses_every_word(query, found[0]):
        return found[:limit]
    # The best match leaves words over, or there is none: what the words are together
    # comes before what one of them is alone, and before a near-spelling ("Epworth
    # Lincolnshire" is not North Lincolnshire)
    if found and _is_named(query, found[0]):
        return (_split(store, query, locale, near=False) or found)[:limit]
    plain = _plain(store, query)
    if plain != query and (named := search_place(store, plain, limit, locale)):
        # "Newcastle upon Tyne city centre" is the neighbourhood Newcastle City Centre
        asked, town = set(_words(fold(query))), _councils_of(store, named[0])
        centre = [
            p
            for p in found
            if "centre" in (words := set(_words(fold(p.name)))) <= asked
            and words - _COMMON_WORDS
            and _councils_of(store, p) & town
        ]
        return (centre + named)[:limit]
    scoped = _split(store, query, locale)
    if scoped is not None:
        return scoped[:limit]
    if _COUNTY_WORDS.match(query):
        # A county that the pack does not hold is not a town that shares its name
        county = bare_county(store, query)
        return search_place(store, county, limit, locale) if county != query else []
    town = fold(query).removesuffix("shire")
    if not found and len(town) >= 6 and town in store.whole_names:
        return search_place(store, town, limit, locale)  # "Stirlingshire": Stirling
    return found[:limit]


def not_found(store: Store, ref: str, what: str = "") -> LookupError:
    """The error for a reference that finds nothing. With a comma in it, the error names
    the part that was not understood, or that has no such place, and says where there is
    one: "Couldn't find 'Isle of Skye'. There is a Portree in Highland."."""
    ref = _reference(ref, what)
    name, *scopes = [part.strip() for part in ref.split(",") if part.strip()] or [ref]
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
        f"Couldn't find {missing}. There is {article} {found[0].name} {_listed(where)}."
    )


def _reject_wide(place: Place) -> None:
    """A nation or a region is no neighbourhood and no point: say so."""
    if place.kind in ("nation", "region"):
        raise LookupError(
            f"{place.name} is a {place.kind}, not an area: name a place, a postcode or a "
            "council, or rank within it"
        )


def resolve_point(store: Store, ref: str) -> tuple[Point, str]:
    """A location for "near X": postcode, code or place name → (point, label)."""
    places = search_place(store, ref, limit=1)
    if not places or places[0].centre is None:
        raise not_found(store, ref, "a place called ")
    place = places[0]
    _reject_wide(place)
    return place.centre, place.name if not place.detail else f"{place.name} ({place.detail})"


def resolve_lsoa(store: Store, ref: str) -> str:
    """An LSOA for a postcode, LSOA code or place name (the LSOA it sits in).

    A local authority or region resolves through its namesake place ("Manchester" the
    city, whose point is the city centre) rather than the middle of its bounding box,
    which is often a suburb.
    """
    return resolve_area(store, ref)[0]


def resolve_area(store: Store, ref: str) -> tuple[str, Place | None]:
    """The LSOA that stands for a reference (see ``resolve_lsoa``) and, when the reference
    named something larger than one small area (a neighbourhood, a council, a town or a
    suburb), the place it named: a profile of "Hebden Bridge" is of one small area in it,
    and should say so (#228)."""
    places = search_place(store, ref, limit=6)
    if not places:
        raise not_found(store, ref, "an area for ")
    top = places[0]
    _reject_wide(top)  # the middle of a nation is not a neighbourhood
    larger = top if top.kind in ("msoa", "lad", "place") else None
    if top.lsoa21cd:
        return top.lsoa21cd, larger
    column = {"msoa": "msoa21cd", "lad": "lad_cd"}.get(top.kind)
    inside = (
        store.features.filter(pl.col(column) == top.code)
        if column and top.code
        else store.features.clear()
    )
    # A namesake stands for a neighbourhood or a council only from inside it: there is a
    # village called Croydon in Cambridgeshire, and it was the London borough's profile
    within = set(inside["lsoa21cd"]) if inside.height else None
    namesake = next(
        (
            p
            for p in places[1:]
            if p.lsoa21cd
            and p.name.lower() == top.name.lower()
            and (within is None or p.lsoa21cd in within)
        ),
        None,
    )
    if namesake:
        return namesake.lsoa21cd, larger
    # A neighbourhood or council without a namesake place: its most populous area, which
    # is inside it (the middle of its bounding box may be a bay or the next council)
    if inside.height:
        return inside.sort("population", descending=True)["lsoa21cd"][0], larger
    if top.centre:
        return nearest_lsoa(store, top.centre), larger
    raise LookupError(f"Couldn't find an area for {ref!r}")


def named_area(store: Store, place: Place) -> tuple[str, str] | None:
    """The (level, code) a place means wherever areas are averaged or compared: a
    neighbourhood or a council is itself; a named town or suburb is the neighbourhood it
    sits in, not one small area of it. The rule compare_areas applies."""
    if place.kind in ("msoa", "lad") and place.code:
        return place.kind, place.code
    if place.kind == "place" and place.lsoa21cd in store.lsoa_index:
        return "msoa", store.features["msoa21cd"][store.lsoa_index[place.lsoa21cd]]
    return None


def nearest_lsoa(store: Store, point: Point) -> str:
    """The LSOA whose population-weighted centroid is nearest the point (on the grid)."""
    _, idx = store.lsoa_tree.query(to_bng(point.lon, point.lat))
    return store.features["lsoa21cd"][int(idx)]
