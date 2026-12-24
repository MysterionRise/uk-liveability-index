"""What a ranking's "within" covers when its words are more than one area, or an area that the
pack has no border for (#466).

A ranking took the first result of the search and compared nothing with the words asked for:
"Leeds and Bradford" was Bradford, "Lewis" was Lewisham, "South Lincolnshire" was North
Lincolnshire, and neither the card nor the reply said so. Here several areas are joined, an area
without a border is the counties or councils that hold it, by name, and words that nothing
answers are refused with a reason, or said in the result's note where the rest is clear."""

import re
from dataclasses import dataclass
from itertools import groupby

import polars as pl
from rapidfuzz.distance import OSA

from lix_api.models import Place
from lix_api.services.names import council_name
from lix_api.services.search import (
    CITY_AND_COUNTY,
    CODE_AT_END,
    COMPASS,
    COUNTY_WORDS,
    INFORMAL,
    MAX_SCOPES,
    MIN_NEAR_LETTERS,
    NI_COUNTIES,
    THE,
    _reference,
    bare_scope,
    called_so,
    council_of_city,
    councils_of,
    county_scope,
    island_council,
    island_parts,
    listed,
    lookup_code,
    names_of,
    not_found,
    scope_councils,
    search_place,
    town_of,
)
from lix_api.services.text import fold
from lix_api.store import NAME_COLUMNS, Store

# "and" and "or" in the four languages, also after a comma. The longest name is read first, for a
# name can have the word itself: "Siorrachd Àir a Deas" is South Ayrshire
_JOINED = re.compile(
    r"(?:\s*,\s*|\s+)(?:and/or|and|or|a|ac|neu|agus|is|n[oó]|&|\+)\s+|\s*[;/]\s*", re.IGNORECASE
)
_BETWEEN = re.compile(rf"({_JOINED.pattern}|\s*,\s*)", re.IGNORECASE)
# Where they are, said without a comma: "Leeds and Bradford in Yorkshire", "(Yorkshire)"
_AT_THE_END = re.compile(r"\s+in\s+((?:(?!\sin\s)[^,()])+)$|\s*\(([^()]+)\)$", re.IGNORECASE)
# What can stand before or after an area's name and draws no border that the pack has
PARTS = COMPASS | {"mid", "inner", "outer", "upper", "lower"}
# Words about an area that are no part of a name: nothing is missed without them
_KINDS = frozenset(
    "a an and at borough by city council county district for in island isle municipal near of "
    "on region royal metropolitan london spa the to town upon village".split()
)
# "Leeds station", "Glasgow city centre", "Greater Glasgow": the town is what can be ranked
_NOT_HELD = frozenset(
    "airport central centre center greater international railway station train".split()
)
_POSTAL_DISTRICT = re.compile(r"^(\D+) \d{1,2}W?$", re.IGNORECASE)


@dataclass(frozen=True)
class Area:
    """One or more councils, counties, regions or nations under one label."""

    label: str
    inside: pl.Expr
    councils: frozenset[str]
    note: str | None = None


def _all(label: str, areas: list[Area], note: str | None = None) -> Area:
    councils = frozenset().union(*(a.councils for a in areas))
    return Area(label, pl.any_horizontal(*(a.inside for a in areas)), councils, note)


def _council(store: Store, code: str, lang: str) -> Area:
    name = store.areas.filter(pl.col("code") == code)["name"][0]
    shown = council_name(store, name, lang)
    # "Kingston upon Hull, City of and Leeds" is hard to read. The City of London is not London
    town = town_of(name)
    label = town if shown == name and fold(town) not in store.region_councils else shown
    return Area(label, pl.col("lad_cd") == code, frozenset({code}))


def _held_by(store: Store, name: str, lang: str) -> Area | None:
    """A name in the table of areas without a border: a county, a council or a nation, if the
    pack has it. In Scotland the council, for the lieutenancy of its name is often a part of
    it."""
    folded = fold(name)
    code = store.council_codes.get(folded)
    if folded in store.county_names and not (code and code[0] == "S"):
        name = store.county_names[folded]
        return Area(name, pl.col("county") == name, frozenset(store.county_councils[folded]))
    if code:
        return _council(store, code, lang)
    if not (nations := list(store.scope_aliases.get(folded, ()))):
        return None
    councils = frozenset(c for c in store.council_codes.values() if c[0] in nations)
    return Area(name, pl.col("nation").is_in(nations), councils)


def _known(store: Store, words: str, lang: str, near: bool = True) -> Area | None:
    """A nation, a region, a county, an area without a border or a council of the name, or with
    ``near`` nearly of it. A name that only has the words in it is another area: "the North West
    and the North East" was North West Leicestershire and North East Derbyshire."""
    words = bare_scope(store, words)
    folded = fold(words)
    if folded in store.scope_aliases:
        found = search_place(store, words, limit=1)
        return _held_by(store, found[0].name if found else words, lang)
    if folded in store.region_councils:
        name = store.region_names[folded]
        return Area(name, pl.col("rgn_nm") == name, frozenset(store.region_councils[folded]))
    if wide := county_scope(store, words):
        return Area(wide.label, pl.col(wide.column).is_in(list(wide.values)), wide.councils)
    if informal := without_a_border(store, words, lang):
        return informal
    places = search_place(store, words)
    for place in called_so(words, places) or (meant_by(store, words, places) if near else []):
        if code := place.code if place.kind == "lad" else council_of_city(store, place):
            return _council(store, code, lang)
        if place.place_type in ("City", "Town"):  # Bath is not Bath and North East Somerset
            return None
    return None


def without_a_border(store: Store, words: str, lang: str) -> Area | None:
    """An area that the pack has no border for, as the counties and councils that hold it:
    "Tayside (Dundee City, Angus and Perth and Kinross)". A name that is nearly a council's
    ("the Highlands", "the Cotswolds") or the first word of one ("Westmorland") is left to
    the council, which is closer to it than the counties around."""
    folded = THE.sub("", fold(words))
    if folded not in INFORMAL or island_council(folded):
        return None
    for council in store.council_codes:  # and Tees Valley is not Test Valley
        if council in (folded, folded.removesuffix("s")) or council.startswith(f"{folded} "):
            return None
    held = [a for name in INFORMAL[folded] if (a := _held_by(store, name, lang))]
    if not held:
        return None  # a pack of a few cities
    names = listed([a.label for a in held])
    shown = words if words != words.lower() else _title(words)
    note = f"The data has no border for {shown}: this is all of {names}"
    return _all(f"{shown} ({names})", held, note)


def _title(words: str) -> str:
    """ "isle of purbeck" → "Isle of Purbeck"."""
    small = r"\b(?:The|Of|And)\b"
    return re.sub(small, lambda found: found[0].lower(), words.title())


# How a name is read. The first of these that answers is the ranking or the refusal:
#
# 1. All of it, as the pack prints it (``printed``), alone or with what it is in after a comma.
#    Nothing is split, taken off or refused before: "Royston South, West & East" is a neighbourhood.
# 2. All of it, written another way (``bare_scope``: "the", "region", "Co.", "Notts", a nation at
#    the end that it is in), as counties or regions (``county_scope``), then as an area that the
#    pack has no border for (``without_a_border``).
# 3. All of it, if its words are all in the name of the best result, or it is a name with a letter
#    wrong. Not if one of the names in it is a council's, a county's or a region's by itself:
#    "Cambridge and London" was Cambridge.
# 4. Names with an "and" or an "or" in any of the four languages, "&", "+", ";", "/" or a comma
#    between them (``several``), the longest name first ("Kensington and Chelsea and Leeds" is two):
#    a. What stands last after a comma (or "in", or in brackets), and holds the others, is where
#       they are, and adds nothing: "Leeds and Bradford, England".
#    b. Commas alone are a place and its address, if there is such a place in it or next door to it:
#       "Ashford, Surrey", "York, Yorkshire and The Humber". That is read as one name (5).
#    c. Otherwise they are all ranked, each read by 2 and 3, and then by one of the names that a
#       council joins ("Dagenham", "East Riding"). If one of them is no such area, all is refused.
# 5. One name, with or without an address: a postal district's city, an island, or what the search
#    has first. Then what is in the words and not in its name: a part without a border, a letter
#    wrong, or a word that nothing answers.
#
# Nothing asked for is left out in silence: what is not ranked is refused, or in the note.
def printed(store: Store, words: str) -> Place | None:
    """The council, the region or the neighbourhood that is called exactly this, for a name that
    would be split at its "and" or its comma, or taken for a part ("Town North, University &
    Rhos-ddu"); also with what it is in after it ("Newry, Mourne and Down, Northern Ireland").
    Any other is found by its name as it is. None for a name that two share: the search tells
    them apart, or says that it can't."""
    parts = _with_a_comma(store, _reference(store, words)).split(",")
    for end in range(len(parts), max(len(parts) - 1 - MAX_SCOPES, 0), -1):
        if place := _called(store, ",".join(parts[:end])):
            its = councils_of(store, place)
            inside = all(its <= _councils_in(store, around) for around in parts[end:])
            return place if inside else None
    return None


def _with_a_comma(store: Store, words: str) -> str:
    """ "Leeds and Bradford in Yorkshire" and "(Yorkshire)" as "Leeds and Bradford, Yorkshire".
    "Sherburn in Elmet and Leeds" is not in any Elmet and Leeds."""
    if found := _AT_THE_END.search(words):
        around = found[1] or found[2]
        if _councils_in(store, around):
            return f"{words[: found.start()]}, {around}"
    return words


def _councils_in(store: Store, around: str) -> set[str]:
    """The councils of what may stand after a name: "Kent", "the South East of England"."""
    return scope_councils(store, bare_scope(store, around))


def _called(store: Store, words: str) -> Place | None:
    """``printed`` for the words as they are, with nothing after the name."""
    folded = fold(words)
    if not _comes_apart(words) or folded in store.county_names or folded in INFORMAL:
        return None  # those are wider than a neighbourhood of the name
    n, found = store.areas.height, []
    for written in dict.fromkeys((words, re.sub(r"(?i) and ", " & ", words))):
        folded = fold(written)
        rows = {i % n for i, name in enumerate(store.area_search_names) if name == folded}
        found = found or [lookup_code(store, store.areas["code"][row]) for row in rows]
    for kind in ("region", "lad", "msoa"):
        if named := [place for place in found if place and place.kind == kind]:
            return _as_written(store, words, named[0]) if len(named) == 1 else None
    return None


def _as_written(store: Store, words: str, place: Place) -> Place:
    """A result under the one of its names that was asked for: "Gorllewin Wrecsam"."""
    for name in _own_names(store, place):
        if fold(name) == fold(words) != fold(place.name) and name != place.code:
            return place.model_copy(update={"name": name, "name_en": place.name_en or place.name})
    return place


def _comes_apart(name: str) -> bool:
    """Whether a name has an "and", a comma or a compass point in it, or a letter at its end:
    "An Trá Mhór A" was the town of Trá Mhór, for "a" is an "and" too."""
    *_, last = words = fold(name).split() or [""]
    return bool(_BETWEEN.search(name) or PARTS & set(words) or len(last) == 1)


def several(store: Store, asked: str, words: str, lang: str) -> Area | None:
    """ "Leeds and Bradford", "Kent and Medway", "Hackney, Islington and Camden": all of them.
    None when the words are one name ("Brighton and Hove"), or a place and what it is in
    ("York, Yorkshire and The Humber")."""
    if not _BETWEEN.search(words) or island_council(THE.sub("", fold(words))):
        return None
    words = _with_a_comma(store, words)
    both = CITY_AND_COUNTY.match(words)
    # No county has the name. Cardiff and Swansea are each a "City and County" by themselves
    if both and not store.council_codes.get(fold(both[1]), "").startswith("W"):
        raise LookupError(
            f"Couldn't find {asked!r} as one: the data has no county called after {both[1]}. "
            f"Rank within {both[1]}, or within the county it is in, by its name"
        )
    found = search_place(store, words)
    if not _has_a_name_in_it(store, words) and (
        found and not _missing(words, [found[0].name, found[0].name_en])
    ):
        return None
    if meant_by(store, words, found):
        return None
    sides, joined = _sides(store, words)
    if len(sides) < 2 or (not joined and found and _is_an_address(store, sides, found[0])):
        return None
    if _is_one(store, " ".join(w for w in words.split() if fold(w) not in PARTS)):
        return None  # "East Perth and Kinross" is refused as a part
    known = {side: _known(store, side, lang) or _by_one_name(store, side, lang) for side in sides}
    _leave_out_where_they_are(store, asked, words, known)
    if len(known) < 2:
        return None
    if all(known.values()):
        if not joined and _is_wider(store, *list(known)[:2], known):
            return None  # "Hull, Kent": there is no such Hull, and nobody asked for all of Kent
        return _all(listed([a.label for a in known.values()]), list(known.values()))
    if not joined:
        return None
    # "Yorkshire and The Humber York" is York, and "Headingley and Leeds" are two
    if found and not any(called_so(side, found[:1]) for side in sides):
        if _is_it_and_its_scope(store, words, found[0]):
            return None
    unknown = listed([side for side, area in known.items() if not area])
    raise LookupError(
        f"{asked!r} can't be ranked as one. Only councils, counties and regions can be joined, "
        f"not {unknown}: rank within one at a time"
    )


def _is_an_address(store: Store, sides: list[str], place: Place) -> bool:
    """Whether names with commas alone between them are a place and what it is in, or is next
    door to. The search has looked for the first in the others. A council of two names is no
    address of a place outside it: "Shropshire, Telford and Wrekin" was Shropshire alone."""
    first, *around = sides
    if not called_so(first, [place]):
        return False
    return len(around) == 1 and not _BETWEEN.search(around[0])


def _leave_out_where_they_are(
    store: Store, asked: str, words: str, known: dict[str, Area | None]
) -> None:
    """Take the end off "Leeds and Bradford, England": it was a third area to rank, and the
    ranking of all England. A nation or a region holds what stands right before it; a county
    all the others, for "Herefordshire, Telford and Wrekin, Shropshire" are three."""
    while len(known) > 1:
        *others, last = known
        if not re.search(rf",\s*{re.escape(last)}\s*$", words):
            return
        around = _councils_in(store, last)
        wide = _widths(store, last, known[last])[0] > 1
        held = [known[side] for side in (others[-1:] if wide else others)]
        if around and all(area and area.councils <= around for area in held):
            words = words[: words.rindex(last)].rstrip(" ,")
            del known[last]
        elif wide and len(others) > 1 and all(held) and _is_wider(store, others[-1], last, known):
            raise LookupError(
                f"Couldn't find {others[-1]!r} in {last!r}: leave {last} out of {asked!r}, or "
                "rank within one at a time"
            )
        else:
            return


def _widths(store: Store, name: str, area: Area | None) -> tuple[int, int]:
    """The least and the most that a name can be: a council, a county (or several), a region or
    a nation, 0 to 3. Shropshire is a county, and a council in it."""
    folded = THE.sub("", fold(name))
    if folded in store.scope_aliases:
        return 3, 3
    if folded in store.region_councils:
        return 2, 2
    county = int(folded in store.county_names or bool(area and len(area.councils) > 1))
    return 0 if folded in store.council_codes else county, county


def _is_wider(store: Store, name: str, other: str, known: dict[str, Area | None]) -> bool:
    """Whether the second of two is of a wider kind than the first ("Hull, Kent"), or lies in it
    where the first is no council as well ("Yorkshire, Leeds")."""
    one, two = known[name], known[other]
    if one and two and two.councils < one.councils and fold(name) not in store.council_codes:
        return True
    return _widths(store, other, two)[0] > _widths(store, name, one)[1]


def _is_it_and_its_scope(store: Store, words: str, place: Place) -> bool:
    """Whether the words are a result's name and a name of what it is in, whole ("Yorkshire and
    The Humber York"). Irvine is in Ayrshire and Arran, and "Irvine and Arran" are two."""
    whole = [name for name in _scopes_of(store, place) if fold(name) in fold(words)]
    return not _missing(words, [*_own_names(store, place), *whole])


def _sides(store: Store, words: str) -> tuple[list[str], bool]:
    """The names that are joined, where a name can have an "and" or a comma itself: "Kensington
    and Chelsea and the South East" is two; and whether more than commas are between them."""
    parts = _BETWEEN.split(words)  # names, with what is between them at every second place
    sides, between, i = [], [], 0
    while i < len(parts):
        for end in range(len(parts), i, -2):
            side = "".join(parts[i:end]).strip()
            if end == i + 1 or _is_one(store, side) or meant_by(store, side, []):
                break
        sides.append(side)
        between += parts[end : end + 1]
        i = end + 1
    return [side for side in sides if side], any(map(_JOINED.fullmatch, between))


def _by_one_name(store: Store, words: str, lang: str) -> Area | None:
    """The one council that joins the name with others, or says what it is of: "Westmorland (and
    Furness)", "East Riding (of Yorkshire)", "(Barking and) Dagenham". Not a town's: Bath is
    not Bath and North East Somerset, nor is the county of Down Newry, Mourne and Down. "The
    Isles" are not those of Scilly."""
    folded = THE.sub("", fold(words))
    councils = store.areas.filter(pl.col("level") == "lad").select("name", "code")
    codes = {
        code
        for name, code in councils.iter_rows()
        if folded in map(fold, re.split(r",| and ", name))
        or (" " in folded and fold(name).startswith(f"{folded} of "))
    }
    if len(codes) != 1 or folded in NI_COUNTIES or island_council(folded):
        return None
    if any(p.place_type in ("City", "Town") for p in called_so(words, search_place(store, words))):
        return None
    return _council(store, codes.pop(), lang)


def _is_one(store: Store, words: str) -> bool:
    """Whether the words are the name of one council, county, region or area without a border."""
    name = THE.sub("", fold(words))
    tables = (store.council_codes, store.county_names, store.region_councils, INFORMAL)
    return any(name in names for names in tables)


def island(store: Store, asked: str, words: str) -> Place | None:
    """The neighbourhood that is the island, or has it whole ("Arran"; "Mull, Iona, Coll and
    Tiree"). An island that several share, or none is called after, is refused by name."""
    found = island_parts(store, words)
    if not found:
        return None
    whole, itself, names = found
    if itself:
        return itself
    parts = f", or within {listed(names)}" if names else ""
    raise LookupError(
        f"Couldn't find {asked!r} as an area of its own: it is part of {whole}, and the data has "
        f"no border for it. Rank within {whole}{parts}, or name a town on it and a radius"
    )


def refuse_ni_county(store: Store, asked: str, words: str) -> None:
    """Northern Ireland's counties are not in the pack: "Tyrone" was one neighbourhood, Mid
    Tyrone A. "Antrim" and "Armagh" alone are the town and the city."""
    folded = THE.sub("", fold(words))
    county = COUNTY_WORDS.match(words)
    name = fold(county[1] or county[2]) if county else folded
    if name not in NI_COUNTIES | ({"derry"} if county else set()):
        return
    if not county and name in store.town_names:
        return
    raise LookupError(
        f"Couldn't find {asked!r}: the data has Northern Ireland by its councils, not by its "
        "counties. Rank within one of those, within Northern Ireland, or name a town and a radius"
    )


def postal_district(store: Store, words: str) -> str | None:
    """The city of "Dublin 6", which no postcode in the pack can place."""
    found = _POSTAL_DISTRICT.match(words)
    return found[1] if found and fold(found[1]) in store.town_names else None


def _own_names(store: Store, place: Place) -> list[str]:
    """What a result is called, in every language of the pack, and its code."""
    names = [*names_of(place), place.code]
    if not place.code:  # a county
        return names[:-1]
    table, key = (store.places, "place_id") if place.kind == "place" else (store.areas, "code")
    row = table.filter(pl.col(key) == place.code)
    if row.height:
        names += row.select(c for c in NAME_COLUMNS if c in row.columns).row(0)
    return [name for name in names if name]


def _scopes_of(store: Store, place: Place) -> list[str]:
    """What a result is in: its council, its county, its region and its nation, in every
    language, and its small area's code."""
    names = [place.detail, place.lsoa21cd]
    row = store.lsoa_index.get(place.lsoa21cd) if place.lsoa21cd else None
    column = {"msoa": "msoa21cd", "lad": "lad_cd", "region": "rgn_cd"}.get(place.kind)
    if row is None and column:
        rows = (store.features[column] == place.code).arg_true()
        row = rows[0] if len(rows) else None
    if row is not None:
        at = store.features.row(row, named=True)
        names += [v for k, v in at.items() if k.startswith(("lad_nm", "rgn_nm", "county"))]
        names += [a for a, nations in store.scope_aliases.items() if at["nation"] in nations]
    return [name for name in names if name]


def _names(store: Store, place: Place) -> list[str]:
    """What answers a word that was asked: a result's own names, and those of what it is in
    without their compass points. The North West is no answer to "North Manchester"."""
    around = [
        " ".join(w for w in _words_of(name) if w not in PARTS) for name in _scopes_of(store, place)
    ]
    return _own_names(store, place) + around


def _words_of(text: str) -> list[str]:
    """The folded words, with "Bishop's" as one."""
    return re.sub(r"(?<=\w) s\b", "s", fold(text)).split()


def _off(asked: str, name: str) -> bool:
    """Whether a text is another with one letter wrong, or two in a long one."""
    most = 1 if len(asked) < 9 else 2
    return OSA.distance(asked, name, score_cutoff=most) <= most


def _nearly(words: str, name: str) -> bool:
    """Whether the words are the whole of a name with a letter wrong in it: "Newcastle upon
    Tine", "Chester-la-Street". The first letter is right, or Galloway is Alloway and Rome is
    Frome. No compass point is a letter from another, so "Kent East" is not nearly Kent West.
    Paris is not nearly South Parish, of which it is a part. A short word is a letter from too
    many names: "BANES", which is short for a council, was Barnes in London."""
    folded, its = fold(words), fold(name)
    if folded != its and len(folded) < MIN_NEAR_LETTERS:
        return False
    if folded[:1] == its[:1] and OSA.distance(folded, its, score_cutoff=1) <= 1:
        return True
    asked, named = _held(words), _held(name)
    if not asked or len(asked) != len(named) or asked[0][0] != named[0][0]:
        return False
    return all(map(_off, asked, named))


def _held(text: str) -> list[str]:
    """The words of a name that the pack can have an answer to."""
    return [w for w in _words_of(text) if w not in _KINDS | _NOT_HELD]


def nearly_so(store: Store, words: str, places: list[Place]) -> list[Place]:
    """The results that a letter wrong in the words may mean."""
    return [p for p in places if any(_nearly(words, name) for name in _own_names(store, p))]


def meant_by(store: Store, words: str, places: list[Place]) -> list[Place]:
    """The results, then the councils, that the words are with a letter wrong. The search looks
    for "Neath Port Tabot" as Neath in some Port Tabot, and has no council among its results."""
    if _has_a_name_in_it(store, words):
        return []
    councils = [code for name, code in store.council_codes.items() if _nearly(words, name)]
    near = nearly_so(store, words, places) + [lookup_code(store, code) for code in councils]
    if _is_a_name(store, words):
        return [p for p in near if any(_held(n) == _held(words) for n in _own_names(store, p))]
    return near


def _has_a_name_in_it(store: Store, words: str) -> bool:
    """Whether one of the joined names is a council's, a county's or a region's by itself, as
    none is in "Bath and North East Somerset". "Cambridge and London" was Cambridge: "London"
    is said of many a place in it, and was no word that is missing."""
    names = (store.council_codes, store.county_names, store.region_councils)
    parts = [fold(part) for part in _BETWEEN.split(words)[::2]]
    return len(parts) > 1 and any(part in table for part in parts for table in names)


def _is_a_name(store: Store, words: str) -> bool:
    """Whether the words, without "central" and the like, are the whole name of a town, a
    council or a county. Then no letter is wrong: "Central Waterford" is not Central Watford."""
    name = " ".join(_held(words))
    return name in store.town_names or name in store.council_codes or name in store.county_names


def _missing(words: str, names: list[str | None]) -> list[str]:
    """The words that none of the names has."""
    if "".join(_words_of(words)) in {"".join(_words_of(name)) for name in names if name}:
        return []  # "East Leigh" is Eastleigh
    have = {w for name in names if name for w in _words_of(name)}
    return [w for w in _words_of(words) if w not in _KINDS and w not in have]


def _alone(store: Store, words: str, place: Place) -> str:
    """The words without what the place is in, where they end with it ("Denton North
    Yorkshire", "Tenby West Wales"), or begin with it before a name that has a compass point
    of its own ("South West North Somerset", but "North West Manchester" is a part)."""
    around = {fold(name) for name in _scopes_of(store, place)}
    around |= {name for name, held in INFORMAL.items() if around & {fold(h) for h in held}}
    folded = fold(words)
    for name in [fold(name) for name in (place.name, place.name_en) if name]:
        if PARTS & {*name.split()} and folded.removesuffix(f" {name}") in around - {name}:
            return name
    ends = [name for name in around if folded.endswith(f" {name}")]
    return folded.removesuffix(max(ends, key=len)).strip() if ends else folded


def _misspelt(store: Store, words: str, place: Place) -> bool:
    """Whether the words are a result's name with a letter wrong, alone or before what it is in
    ("Headingly Leeds"; Gwent is no such thing to "Blenau Gwent")."""
    alone = _alone(store, words, place)
    return bool(
        set(_missing(alone, _names(store, place))) - _NOT_HELD
        and not _is_a_name(store, words)
        and (nearly_so(store, words, [place]) or nearly_so(store, alone, [place]))
    )


def unread(store: Store, words: str, place: Place) -> list[str]:
    """The words, up to the first comma, that are neither in a result's name nor in its
    council's, its county's, its region's or its nation's. What follows a comma was read by
    the search."""
    if place.kind == "nation" or place.kind.startswith("postcode"):
        return []  # exact, or not found
    words = words.split(",")[0]
    if fold(words) in store.region_councils:
        return []  # "South West, North Somerset"
    names = _names(store, place)
    left = _missing(_alone(store, words, place), names)
    if left and not _missing(fold(words).removesuffix("shire"), names):
        return []  # "Peeblesshire" is Peebles, as after a town's name
    # "Saltaire Shipley", "Beeston LS11": the rest is a town or a postcode that agrees
    if left != _missing(words, []) and not set(left) & (PARTS | _NOT_HELD):
        if scope_councils(store, " ".join(left)) & councils_of(store, place):
            return []
    if _misspelt(store, words, place):
        return [w for w in left if w in _NOT_HELD]
    return left


def _is_the_part(words: str, name: str) -> bool:
    """Whether a name is that of the part asked for: "East Cheshire" is Cheshire East, "West
    Norfolk" stands in King's Lynn and West Norfolk, and "North Ripon" is in Ripon North & West.
    "East Berkshire" is not West Berkshire, "North Derbyshire" not North East Derbyshire, and
    "East Worcester" not Worcester Park East."""

    def read(text: str) -> tuple[list[str], list[tuple[str, ...]], list[str]]:
        """The words, the compass points that stand together, and the rest of the words."""
        said = _words_of(text.replace("&", " and "))
        said = [w for w in said if w == "and" or w not in _KINDS]
        groups = [(k, tuple(g)) for k, g in groupby(said, key=lambda w: w in PARTS)]
        return said, [g for k, g in groups if k], [w for w in said if w not in PARTS | {"and"}]

    (asked, points, rest), (named, its_points, its_rest) = read(words), read(name)
    if not rest or not all(point in its_points for point in points):
        return False
    if sorted(rest) == sorted(its_rest):
        return True
    for phrase in (asked, [*points[0], *rest], [*rest, *points[0]]):
        for i in range(len(named) - len(phrase) + 1):
            around = {*named[max(i - 1, 0) : i], *named[i + len(phrase) :][:1]}
            if named[i : i + len(phrase)] == phrase and not around & PARTS:
                return True
    return False


def refuse_part(store: Store, asked: str, words: str, place: Place | None) -> None:
    """ "South London", "East Kent", "Dublin north": a part of an area that is known, and that
    the pack draws no border in. The nearest name was another part ("South Lincolnshire" was
    North Lincolnshire), another place ("North Leeds" was North Lees) or the whole."""
    words = CODE_AT_END.sub("", words.split(",")[0])  # "East Dulwich SE22": see ``unread``
    without = [w for w in words.split() if fold(w) not in PARTS | {"the", "of"}]
    folded = THE.sub("", fold(words))
    if not PARTS & set(folded.split()) or folded in store.region_councils or folded in INFORMAL:
        return
    if not without:  # "the South", which was Southwark
        raise LookupError(
            f"The data has no border for {asked!r}: rank within a region, a county or a council"
        )
    names = _own_names(store, place) if place else []
    alone = _alone(store, words, place) if place else words
    if "".join(_words_of(alone)) in {"".join(_words_of(name)) for name in names}:
        return  # "East Leigh" is Eastleigh

    def answered(near: bool) -> bool:
        said = [w for w in (words, alone) if PARTS & set(_words_of(w))]
        is_it = _nearly if near else _is_the_part
        return len(said) < 2 or any(is_it(w, name) for w in said for name in names)

    if place and answered(near=False):
        return
    rest = " ".join(without)
    found = search_place(store, rest, limit=1)
    # Of "North Leeds" the rest is Leeds, before the whole is North Lees with a letter wrong
    for near in (False, True):
        if near and place and (answered(near) or meant_by(store, words, [])):
            return
        known = _known(store, rest, "en", near)
        if known or called_so(rest, found) or (near and nearly_so(store, rest, found)):
            raise LookupError(
                f"The data has no border for {asked!r}: rank within "
                f"{known.label if known else found[0].name}, or within a council or a place in it"
            )
    raise not_understood(store, asked, [w for w in _words_of(words) if w in PARTS], place)


def only_about_it(left: list[str]) -> bool:
    """Whether what was not answered is a station, a centre and the like: the place itself is
    clear, and the note says what the ranking is of."""
    return set(left) <= _NOT_HELD


def note(
    store: Store, asked: str, words: str, left: list[str], place: Place, label: str
) -> str | None:
    """What a ranking has nothing for, in a sentence, or None. The centre of a circle is what
    the circle is measured from."""
    if label.startswith("within "):
        left = [w for w in left if w not in ("central", "centre", "center")]
    if left:
        return f"The data has nothing for {asked!r} by itself: this is {label}"
    if _misspelt(store, words.split(",")[0], place):
        return f"Nothing is called {asked!r}: this is {label}"
    # A town next door is what an address means ("Sutton, Surrey"), and not two places
    for scope in words.split(",")[1:]:
        codes = scope_councils(store, scope)
        if codes and not councils_of(store, place) & codes:
            name = town_of(place.name)
            return f"{name} is beside {scope.strip()} and not in it: this is {label}"
    return None


def not_understood(store: Store, asked: str, left: list[str], place: Place | None) -> LookupError:
    """The refusal of a scope that the search did not answer, or answered in part."""
    if not place:
        return not_found(store, asked)
    where = f" in {place.detail}" if place.detail else ""
    return LookupError(
        f"Couldn't find {asked!r}. The nearest name is {place.name}{where}, and nothing there "
        f"answers {' '.join(left)!r}"
    )
