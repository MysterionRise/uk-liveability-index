"""What a ranking's "within" covers when its words are more than one area, or an area that the
pack has no border for (#466).

A ranking took the first result of the search and compared nothing with the words asked for:
"Leeds and Bradford" was Bradford, "Lewis" was Lewisham, "South Lincolnshire" was North
Lincolnshire, and neither the card nor the reply said so. Here several areas are joined, an area
without a border is the counties or councils that hold it, by name, and words that nothing
answers are refused with a reason, or said in the result's note where the rest is clear."""

import re
from dataclasses import dataclass, field, replace
from functools import lru_cache
from itertools import groupby, pairwise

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
    MAX_REF,
    MAX_SCOPES,
    MIN_NEAR_LETTERS,
    NI_COUNTIES,
    THE,
    _candidates,
    _plain,
    _reference,
    _told_apart,
    _words,
    bare_scope,
    called_so,
    council_of_city,
    councils_of,
    county_scope,
    island_council,
    island_parts,
    listed,
    lookup_code,
    lookup_nation,
    named_counties,
    names_of,
    not_found,
    refuse_shared,
    scope_councils,
    search_place,
    town_of,
)
from lix_api.services.text import fold
from lix_api.store import NAME_COLUMNS, Store

# A search for every place of one name in a county or a nation
MOST_OF_A_NAME = 60
# In each pattern a space is one space, for ``_reference`` makes any white space that.
# "and" and "or" in the four languages, also after a comma. The longest name is read first, for a
# name can have the word itself: "Siorrachd Àir a Deas" is South Ayrshire
_JOINED = re.compile(
    r"(?: ?, ?| )(?:and/or|and|or|a|ac|neu|agus|is|n[oó]|&|\+) | ?[;/] ?", re.IGNORECASE
)
_BETWEEN = re.compile(rf"({_JOINED.pattern}| ?, ?)", re.IGNORECASE)
# Where they are, said without a comma: "Leeds and Bradford in Yorkshire", "(Yorkshire)"
_AT_THE_END = re.compile(r" in ((?:(?! in )[^,;/()])+)$| ?\(([^()]+)\)$", re.IGNORECASE)
_BRACKETS = re.compile(r" ?\(([^()]+)\)")
# What can stand before or after an area's name and draws no border that the pack has
PARTS = COMPASS | {"mid", "inner", "outer", "upper", "lower"}
# Words about an area that are no part of a name: nothing is missed without them
_KINDS = frozenset(
    "a an and at borough by city council county district for in island isle islands isles "
    "municipal near of on royal metropolitan london spa the to town upon village".split()
)
# "Leeds station", "Glasgow city centre", "Greater Glasgow", "Leeds City Region": the town is what
# can be ranked
_NOT_HELD = frozenset(
    "airport central centre center greater international railway region station train".split()
)
# "Leeds City Council", "London Borough of Camden", "Swale district"
_COUNCIL_OF = re.compile(r"^(?:(?:royal|london|metropolitan) )?(?:city|borough|district) of ")
_ITS_COUNCIL = re.compile(
    r" (?:(?:city|borough|district|county) ){0,2}council$| (?:city|borough|district)$"
)
# What the councils of Limerick and Waterford are called: one council, and no list
_CITY_AND_COUNTY_COUNCIL = re.compile(r"\b(\w+) city (?:and|&) county council\b", re.IGNORECASE)
# How wide an area is, by its name: Yorkshire is several counties, and East Anglia as a region
_COUNCIL, _COUNTY, _COUNTIES, _REGION, _NATION, _COUNTRY = range(6)
# So many names has the longest name of a council: "Armagh City, Banbridge and Craigavon"
_JOINED_AT_MOST = 3
# So many names of a list are looked for by the search, and so many of them in vain. Councils,
# counties and regions are found in the tables, and those of a city by its name
_SOUGHT_AT_MOST, _UNKNOWN_AT_MOST = 8, 3
# "Camdn council" is Camden's. Without the words that anything may have beside it, a name of four
# letters is no other with one wrong
_MIN_HELD_LETTERS = 5
_ISLAND = re.compile(r"\bisl(?:e|es|and|ands)\b")
# Counties that are gone, though today's counties hold them in parts
_OLD_COUNTIES = frozenset({"caernarfonshire", "middlesex", "middx"})
_COUNTY_COUNCIL = re.compile(r"^(?:the )?(.+?)(?: county)? council$", re.IGNORECASE)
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


# A country of several nations, or the island of two, as a place to rank within: its nations, its
# name as a list has it in each language, and what else it is called. "The UK" was not found, and
# the list was made of five nations (#639). In an address the first two are the country, and
# Belfast is in "GB": ``Store.scope_aliases``
_COUNTRIES = (
    (
        ("E", "S", "W", "N"),
        {"en": "the UK", "cy": "y DU", "gd": "an RA", "ga": "an RA"},
        "United Kingdom|DU|RA|Y Deyrnas Unedig|Deyrnas Unedig|Y Deyrnas Gyfunol|Deyrnas Gyfunol|"
        "An Rìoghachd Aonaichte|Rìoghachd Aonaichte|An Ríocht Aontaithe|Ríocht Aontaithe",
    ),
    (
        ("E", "S", "W"),
        {"en": "Great Britain", "cy": "Prydain Fawr", "gd": "Breatainn Mhòr",
         "ga": "An Bhreatain Mhór"},
        "Britain|GB|Prydain|Breatainn|A' Bhreatainn|A' Bhreatainn Mhòr|An Bhreatain|Breatain|"
        "Breatain Mhór|Island of Britain|Island of Great Britain",
    ),
    (
        ("I", "N"),
        {"en": "the island of Ireland", "cy": "ynys Iwerddon", "gd": "eilean na h-Èireann",
         "ga": "oileán na hÉireann"},
        "all Ireland|all island of Ireland",
    ),
)  # fmt: skip


def _plain_name(words: str) -> str:
    return fold(words).removeprefix("the ")


_NATIONS_CALLED = {
    _plain_name(name): nations
    for nations, shown, others in _COUNTRIES
    for name in (*shown.values(), *others.split("|"))
}


def _labels(store: Store, lang: str) -> dict[tuple[str, ...], tuple[str, list[str]]]:
    """Each of ``_COUNTRIES``, by its nations, with those that the pack has and its label."""
    active = store.geography.get("active") or store.geography["nations"]
    pack, labels = store.geography["nations"], {}
    for its, shown, _ in _COUNTRIES:
        nations = [nation for nation in its if nation in active]
        names = [(pack[n].get("names") or {}).get(lang) or store.nation_names[n] for n in nations]
        if nations:
            named = listed(names) if lang == "en" else ", ".join(names)
            labels[its] = f"{shown[lang]} ({named})", nations
    return labels


def _country_called(store: Store, words: str) -> tuple[str, ...] | None:
    """The one of ``_COUNTRIES`` that the words name, as they are or with the nation that it lies
    in after them. The heading of a list is its name as well, for the assistant gives a name back
    as it had it: "the UK (England, Scotland, Wales and Northern Ireland)"."""
    for written in dict.fromkeys((words, bare_scope(store, words))):
        name = _plain_name(written)
        if its := _NATIONS_CALLED.get(name):
            return its
        for lang in _COUNTRIES[0][1] if "(" in written else ():
            for its, (label, _) in _labels(store, lang).items():
                if _plain_name(label) == name:
                    return its
    return None


def nations_called(store: Store, words: str) -> list[str]:
    """The nations of the pack that the name of a country of several means: four for "the UK" and
    three for "Great Britain"; two for "the island of Ireland". None for any other words, those
    of one nation among them."""
    return _labels(store, "en").get(_country_called(store, words), ("", []))[1]


def country(store: Store, words: str, lang: str) -> Area | None:
    """``nations_called`` as one area, whose label names them: "the UK (England, Scotland, Wales
    and Northern Ireland)"."""
    if not (nations := nations_called(store, words)):
        return None
    lang = lang if lang in _COUNTRIES[0][1] else "en"
    label, _ = _labels(store, lang)[_country_called(store, words)]
    return _of_nations(store, label, nations)


# Words around a name that only say that all of it is meant: "the whole of the UK", "anywhere in
# Kent", "all parts of Wales", "Cymru gyfan", "Alba air fad", "Éire ar fad", "UK-wide"
_ALL_OF_IT = re.compile(
    r"^(?:(?:all|any|every) (?:the )?(?:areas?|neighbourhoods?|parts?) (?:of|in)"
    r"|(?:the )?(?:whole|entire|entirety)(?: of)?|all(?: of| over| across)?"
    r"|(?:any|every) ?where(?: in| within| across)?|across|throughout|holl|ledled) (?=\S)"
    r"|(?<=\S)(?: (?:gyfan|i gyd|air fad|gu lèir|ar fad|go léir|uile|as a whole)|[ -]wide)$",
    re.IGNORECASE,
)
# What is no name without them: "the whole country" was North Country, and "county-wide" Cork
_NO_NAME = frozenset(
    "area city coast council country countryside county district island isles kingdom land "
    "mainland nation place region state town village world".split()
)
# How the note on a place begins that has another name than was asked for
GUESSED = "Nothing is called"


def all_of(store: Store, words: str) -> str | None:
    """The name in "the whole of Kent", or the names in "Leeds and all of Bradford", without the
    words that say it is all of it. None where there are none such, and where they are a part of a
    name: "All Saints, Bristol". "The whole country" has no name and is refused."""
    asked = " ".join(words.split())
    if len(asked) > MAX_REF:
        return None  # no name, and refused as one
    whole = _without_all(store, asked)
    left = "".join(_without_all(store, part) for part in _BETWEEN.split(whole))
    return None if left == asked else left


def _without_all(store: Store, asked: str) -> str:
    words = asked
    for _ in range(3):  # "anywhere across the whole of the UK"
        found = _ALL_OF_IT.search(words)
        if not found or nations_called(store, words) or _in_a_name(store, words, found[0]):
            break
        words = words[: found.start()] + words[found.end() :]
    if words != asked and _plain_name(words) in _NO_NAME:
        raise LookupError(
            f"{asked!r} has no name of a place in it: give the name, such as 'Kent', 'Scotland' "
            "or 'the UK'"
        )
    return words


def _in_a_name(store: Store, words: str, said: str) -> bool:
    """Whether a place is called so with those words in it, at the beginning of what was asked."""
    asked = f"{fold(words)} "
    return any(
        f" {fold(said)} " in f" {name} " and asked.startswith(f"{name} ")
        for place in search_place(store, words)
        for name in map(fold, _own_names(store, place))
    )


def _of_nations(store: Store, label: str, nations: list[str]) -> Area:
    councils = frozenset(c for c in store.council_codes.values() if c[0] in nations)
    return Area(label, pl.col("nation").is_in(nations), councils)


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
    nations = nations_called(store, name) or list(store.scope_aliases.get(folded, ()))
    return _of_nations(store, name, nations) if nations else None


def _known(store: Store, words: str, lang: str, near: bool = True) -> Area | None:
    """A nation, a region, a county, an area without a border or a council of the name, or with
    ``near`` nearly of it. A name that only has the words in it is another area: "the North West
    and the North East" was North West Leicestershire and North East Derbyshire."""
    return _in_the_tables(store, words, lang) or _by_the_search(store, words, lang, near)


def _in_the_tables(store: Store, words: str, lang: str) -> Area | None:
    """``_known`` for a name that is written as it is, which takes no search."""
    words = bare_scope(store, words)
    folded = fold(words)
    if nations_called(store, words):
        return _held_by(store, words, lang)
    if folded in store.scope_aliases:
        nation = lookup_nation(store, words)
        return _held_by(store, nation.name if nation else words, lang)
    if folded in store.region_councils:
        name = store.region_names[folded]
        return Area(name, pl.col("rgn_nm") == name, frozenset(store.region_councils[folded]))
    # Before Greater Manchester, and Dublin is a county before it is a city
    code = store.council_codes.get(folded) or store.city_councils.get(folded)
    if code and folded not in store.county_names:
        return _council(store, code, lang)
    if wide := county_scope(store, words):
        return Area(wide.label, pl.col(wide.column).is_in(list(wide.values)), wide.councils)
    if informal := without_a_border(store, words, lang):
        return informal
    code = code or _said_to_be_one(store, folded)
    return _council(store, code, lang) if code else None


def _said_to_be_one(store: Store, folded: str) -> str | None:
    """The code of the council in "Leeds City Council" or "London Borough of Camden". What is said
    after the name goes first: "City of London council" has none of a council called London. And
    of that, no more than need be: "Cork City Council" and "Cork County Council" are two."""
    name = _ITS_COUNCIL.sub("", folded)
    names = (folded.removesuffix(" council"), name, _COUNCIL_OF.sub("", name))
    return next((store.council_codes[n] for n in names if n in store.council_codes), None)


def _as_one_council(store: Store, words: str) -> str:
    """ "Clare and Limerick City and County Council" with "Limerick Council" in it, so that it is
    split in two. Not where the city and the county have a council each, as in Cork; nor
    Nottingham, whose county goes by another name."""

    def one(m: re.Match) -> str:
        name = fold(m[1])
        code = store.council_codes.get(name)
        both = store.county_councils.get(name) == {code} or (code or "").startswith("W")
        return f"{m[1]} Council" if code and both else m[0]

    return _CITY_AND_COUNTY_COUNCIL.sub(one, words)


def _by_the_search(store: Store, words: str, lang: str, near: bool = True) -> Area | None:
    """``_known`` for a council that goes by another name ("Hull"), or nearly by its own."""
    words = bare_scope(store, words)
    places = _candidates(store, _plain(store, words))
    near = near and len(fold(words)) >= MIN_NEAR_LETTERS  # as `_nearly` has it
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
    if council := _COUNTY_COUNCIL.match(words):
        return _of_a_county_council(store, words, council[1])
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


def _of_a_county_council(store: Store, words: str, name: str) -> Area | None:
    """An English county for its council, which the pack doesn't have: "Kent County Council" was
    ten kilometres around a hamlet called Kent. Medway is in the county, with a council of its
    own, so the note says that it is all of the county. "Somerset council" has its own border."""
    wide = county_scope(store, name)
    one = wide and wide.column == "county" and len(wide.values) == 1
    if not one or fold(name) in store.council_codes:
        return None
    if "E" not in store.county_nations.get(fold(wide.label), ()):
        return None
    note = f"The data has no border for {words}: this is all of the county of {wide.label}"
    return Area(wide.label, pl.col("county") == wide.label, wide.councils, note)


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
#    between them (``several``), the longest name first ("Kensington and Chelsea and Leeds" is two),
#    and a council's names in any order and with any of these between them ("Perth, Kinross, Fife"):
#    a. A wider area that stands after one of them with a comma, an "in" or in brackets, and holds
#       it, is where that one is, and adds nothing: "Leeds, England and Cardiff, Wales". If it could
#       as well be one more of the list, the note says how it was read ("Medway, Kent and Leeds"),
#       or both lists are named in a refusal ("Medway, Kent and Essex": one of its own size).
#       If it doesn't hold it, it is refused ("Kent, East Anglia"), except in the middle of a list,
#       where it is one more ("London, Scotland and Wales").
#    b. If one name is left, a county is all of the county ("Dorset, South West"), and others are
#       read as one name (5).
#    c. Two with commas alone are a place and its address, if there is such a place in the second
#       or next door to it: "Ashford, Surrey", "Leeds, Bradford", "Watford, London". That is one
#       name too (5).
#    d. Otherwise they are all ranked, each read by 2 and 3, and then by one of the names that a
#       council joins ("Dagenham", "East Riding"; "Windsor", with a note, for the town is less than
#       its council). If one of them is no such area, all is refused, and so it is if more than
#       eight of them are in no table and have to be searched for.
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
    if not folded:  # a comma alone; most areas have no name in Irish
        return None
    if not _comes_apart(words) or folded in store.county_names or folded in INFORMAL:
        return None  # those are wider than a neighbourhood of the name
    n, found = store.areas.height, []
    for written in dict.fromkeys((words, re.sub(r"(?i) and ", " & ", words))):
        folded = fold(written)
        rows = dict.fromkeys(i % n for i in store.areas_called.get(folded, ()))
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
    words = _as_one_council(store, _with_a_comma(store, words))
    if not _BETWEEN.search(words) or island_council(THE.sub("", fold(words))):
        return None
    both = CITY_AND_COUNTY.match(words)
    # No county has the name. Cardiff and Swansea are each a "City and County" by themselves
    if both and not store.council_codes.get(fold(both[1]), "").startswith("W"):
        raise LookupError(
            f"Couldn't find {asked!r} as one: the data has no county called after {both[1]}. "
            f"Rank within {both[1]}, or within the county it is in, by its name"
        )
    # "Kinross and Perth" is the council; "Windsor, Maidenhead" may be a town with its address
    itself = _joined_areas(store).get(_names_joined(words))
    if itself and (_JOINED.search(words) or words.count(",") > 1):
        return None if _is_one(store, words) else _in_the_tables(store, itself, lang)
    if not _has_a_name_in_it(store, words):
        found = _candidates(store, words)[:1]
        if found and not _missing(words, [found[0].name, found[0].name_en]):
            return None
        if meant_by(store, words, found):
            return None
    names = _names_in(store, _as_one_council(store, _reference(store, asked)))
    if len(names) < 2:
        return None
    without = " ".join(w for w in words.split() if fold(w) not in PARTS)
    if _is_one(store, without) and all(after in ("", "and") for _, after in names):
        return None  # "East Perth and Kinross" is refused as a part
    joined = any(after == "and" for _, after in names)
    sides = _sides(store, asked, names, joined, lang)
    first, *_ = members = _put_where_they_are(store, sides)
    if unknown := list(dict.fromkeys(side.name for side in members if not side.area)):
        if not joined or _is_one_and_its_scope(store, words, sides):
            return None
        raise LookupError(
            f"{asked!r} can't be ranked as one. Only councils, counties and regions can be joined, "
            f"not {listed(unknown)}: rank within one at a time"
        )
    found = [] if joined else search_place(store, words, limit=1)
    is_found = bool(called_so(first.name, found))
    if not joined and len(members) > 1:
        if _is_no_list(*members[:2], alone=len(members) == 2):
            return None
        if is_found and _is_an_address(store, found[0], members):
            return None
    _refuse_a_wrong_address(asked, members)
    # By their rows: Caithness and Sutherland share a council, and "Cork City and Cork" a label
    rows = [store.features.select(side.area.inside).to_series() for side in members]
    if all(row.equals(rows[0]) for row in rows):
        # "York, Yorkshire" is one name; "Dorset, South West" is the county, as "Dorset" is
        return None if is_found and not joined and first.most == _COUNCIL else first.area
    note = _which_are_addresses(store, asked, sides, members)
    areas = [side.area for side in members]
    return _all(listed(list(dict.fromkeys(a.label for a in areas))), areas, note)


@dataclass
class _Side:
    """One of the names in a list. ``after`` is what stands before it: "and", "in", a comma, or
    nothing. ``least`` and ``most`` are what the name can be: Shropshire is a county, and a
    council in it. ``around`` has the councils that it holds, for a name that may stand after
    another; ``held_by`` the names after this one that say where it is."""

    name: str
    after: str
    area: Area | None
    least: int
    most: int
    around: set[str]
    held_by: list["_Side"] = field(default_factory=list)
    less: bool = False  # a town or an island, read as the council it is in


def _side(store: Store, name: str, area: Area | None) -> _Side:
    folded = THE.sub("", fold(bare_scope(store, name)))
    part = folded
    while not area and " " in part and part.split()[0] in PARTS:
        part = part.split(" ", 1)[1]  # "Hackney and Islington, North London"
    least = most = _COUNCIL
    counties = [n for n in INFORMAL.get(part, ()) if fold(n) in store.county_names]
    if nations := nations_called(store, part) or store.scope_aliases.get(part):
        least = most = _COUNTRY if len(nations) > 1 else _NATION
    elif part in store.region_councils or (len(counties) > 1 and part not in _OLD_COUNTIES):
        least = most = _REGION
    elif len(named_counties(store, part)) > 1:
        least = most = _COUNTIES
    elif part in store.county_names or (area and len(area.councils) > 1):
        least, most = _COUNCIL if _is_a_council(store, part, area) else _COUNTY, _COUNTY
    return _Side(name, "", area, least, most, _councils_in(store, name) if most else set())


def _is_a_council(store: Store, name: str, area: Area | None) -> bool:
    """Whether a county is a council too: Shropshire by its name, and Bristol as all of "Bristol,
    City of". Caithness is a part of one."""
    if name in store.council_codes or not area or len(area.councils) > 1:
        return name in store.council_codes
    council = store.features.filter(pl.col("lad_cd").is_in(list(area.councils)))
    return council.height == store.features.filter(area.inside).height


def _is_in(store: Store, side: _Side, outer: _Side) -> bool:
    """Whether the second of two says where the first is: it is wider, and holds it. Most of it,
    for Lincolnshire is in the East Midlands, though two of its councils are not."""
    if not side.area:
        return False
    if outer.area and side.least == _COUNTY and outer.least == _COUNCIL:
        return side.area.councils == outer.area.councils  # "Caithness, Highland", which has four
    if not outer.around or outer.most <= side.least:
        return False
    if side.area.councils <= outer.around:
        return True
    if side.area.councils.isdisjoint(outer.around):
        return False
    inside = store.features.filter(side.area.inside)["lad_cd"].is_in(list(outer.around))
    return bool(inside.mean() > 0.5)


def _put_where_they_are(store: Store, sides: list[_Side]) -> list[_Side]:
    """The sides without the outer area that stands after one of them: "Leeds, England and Cardiff,
    Wales" are Leeds and Cardiff, and not all of England."""
    members = []
    for side in sides:
        if members and side.after in (",", "in") and _is_in(store, members[-1], side):
            members[-1].held_by.append(side)
        else:
            members.append(side)
    return members


def _is_an_address(store: Store, place: Place, members: list[_Side]) -> bool:
    """Whether the first of two is a place that the search has found by the second, in it or next
    door: "Leeds, Bradford" is Leeds, and the note says so. Two that are both said to be somewhere
    are two ("Leeds, Bradford, West Yorkshire"), a council of two names is an address of a town
    in it ("Newcastle, Newry, Mourne and Down" was the city upon Tyne and all of Newry) and of
    nothing else ("Shropshire, Telford and Wrekin" was Shropshire alone), and nothing is next door
    to a region."""
    first, second, *more = members
    said = first.held_by or any(outer.least < _NATION for outer in second.held_by)
    its = councils_of(store, place)
    a_town_in_it = place.kind == "place" and its <= second.area.councils - first.area.councils
    if more or said or (_BETWEEN.search(second.name) and not a_town_in_it):
        return False
    if its & (second.around or second.area.councils):
        return True
    # Next door it has to be the first itself: a Leitrim in County Cork is none of the counties in
    # "Leitrim, Limerick". London is a region, and a city that towns around it are written with
    near = second.least < _REGION or fold(second.name) in store.town_names
    return near and its <= first.area.councils


def _is_no_list(one: _Side, two: _Side, alone: bool) -> bool:
    """Whether commas alone don't join two: "Hull, Kent", where there is no such Hull and nobody
    asked for all of Kent; and "Yorkshire, Leeds", with the wider one first."""
    if two.area.councils <= one.area.councils and one.least > two.most:
        return True
    return alone and one.most == _COUNCIL and _COUNCIL < two.least < _REGION


def _refuse_a_wrong_address(asked: str, members: list[_Side]) -> None:
    """ "Kent, East Anglia" and "Leeds and York, Scotland": an outer area that doesn't hold what it
    stands after. In the middle of a list it is one more of it: "Kent, Wales and Leeds"."""
    for before, side in pairwise(members):
        wider = side.after == "," and side.least > before.most
        ends = side is members[-1] and side.least >= _REGION
        if side.after == "in" or (wider and (before.after == "and" or ends)):
            raise LookupError(
                f"Couldn't find {before.name!r} in {side.name!r}: leave {side.name} out of "
                f"{asked!r}, or rank within one at a time"
            )


def _which_are_addresses(
    store: Store, asked: str, sides: list[_Side], members: list[_Side]
) -> str | None:
    """The note on an outer area that could be one more to rank, for "Medway, Kent and Leeds" is
    written like any list of three; and the refusal where that is as likely ("Medway, Kent and
    Essex"). None where nobody would list it: "Hastings, East Sussex and Worthing, West Sussex",
    "Leeds, England and Cardiff". A town that is read as its council is in the note too."""
    outers = [(side, outer) for side in members for outer in side.held_by]
    names = [name for side in members for name in {fold(outer.name) for outer in side.held_by}]
    last = max((i for i, side in enumerate(sides) if side.after == "and"), default=len(sides))
    after_the_last = [side.name for side in sides[last:]]
    each, notes = all(side.held_by for side in members), []
    if towns := {side.name: side.area.label for side in members if side.less}:
        council = "councils" if len(set(towns.values())) > 1 else "council"
        are, they_are = ("are", "they are") if len(towns) > 1 else ("is", "it is")
        notes.append(f"{listed(list(towns))} {are} read as the {council} {they_are} in")
    for side, outer in outers:
        others = [other for other in members if other is not side]
        holds_all = all(_is_in(store, other, outer) for other in others)
        first = next(its for its in side.held_by if fold(its.name) == fold(outer.name))
        clear = outer is first and (  # "Medway in Kent, Kent" may ask for all of Kent
            outer.after == "in"
            or outer.name in after_the_last
            or names.count(fold(outer.name)) > 1  # "Leeds, England, Bradford, England"
            # "Hastings, East Sussex and Worthing, West Sussex"
            or any(not _is_in(store, side, its) for other in others for its in other.held_by)
        )
        if not clear and not holds_all and outer.least <= max(other.most for other in others):
            only = " and ".join(member.name for member in members)
            raise LookupError(
                f"{asked!r} can be read in two ways, for {side.name} is in {outer.name}: rank "
                f"within {only!r}, or within '{only} and {outer.name}' for all of it"
            )
        # Nobody lists a region with two areas in it, but "West Midlands" is a county too
        too_wide = _REGION if holds_all and fold(outer.name) not in store.county_names else _NATION
        # "Isle of Anglesey, Gwynedd and Monmouthshire, Gwent": Gwynedd is a council too, beside it
        a_council = fold(outer.name) in store.council_codes and outer.most > _COUNCIL
        beside = a_council and outer.after != "in"
        if outer.least >= too_wide or (clear and (each or holds_all) and not beside):
            continue
        where = "they are" if holds_all else f"{side.name} is"
        notes.append(f"{outer.name} is read as where {where}")
    if not notes:
        return None
    these = listed(list(dict.fromkeys(side.area.label for side in members)))
    return f"{', and '.join(dict.fromkeys(notes))}: this is {these}"


def _is_one_and_its_scope(store: Store, words: str, sides: list[_Side]) -> bool:
    """Whether the words are a result's name and a name of what it is in, whole, which has an
    "and" itself: "Yorkshire and The Humber York" is York, and "Headingley and Leeds" are two.
    Irvine is in Ayrshire and Arran, and "Irvine and Arran" are two."""
    if len(_BETWEEN.findall(words)) >= _JOINED_AT_MOST:
        return False
    tables = (store.council_codes, store.county_names, store.region_councils)
    folded, joined = fold(words), {n for names in tables for n in names if _BETWEEN.search(n)}
    if not any(folded.startswith(f"{n} ") or folded.endswith(f" {n}") for n in joined):
        return False
    found = search_place(store, words, limit=1)
    if not found or any(called_so(side.name, found) for side in sides):
        return False
    whole = [name for name in _scopes_of(store, found[0]) if fold(name) in folded]
    return not _missing(words, [*_own_names(store, found[0]), *whole])


def _names_in(store: Store, words: str) -> list[tuple[str, str]]:
    """The names in a list, each with what stands before it (``_Side.after``). A name can have an
    "and" or a comma itself: "Kensington and Chelsea and the South East" is two."""
    words = _BRACKETS.sub(
        lambda found: f" in {found[1]}" if _is_an_outer(store, found[1]) else found[0], words
    )
    parts = _BETWEEN.split(words)  # names, with what is between them at every second place
    names, after, i = [], "", 0
    while i < len(parts):
        for end in range(min(len(parts), i + 2 * _JOINED_AT_MOST - 1), i, -2):
            name, outer = "".join(parts[i:end]).strip(), None
            if itself := _is_name(store, name):
                break
            around = _AT_THE_END.search(name)
            if around and around[1] and _is_an_outer(store, around[1]):
                name, outer = name[: around.start()], around[1]
                if itself := _is_name(store, name):  # "Perth and Kinross in Scotland"
                    break
        name = itself or name
        if name:
            names.append((name, after if names else ""))
        if outer:
            names.append((outer, "in"))
        between = parts[end] if end < len(parts) else ""
        after = "and" if _JOINED.fullmatch(between) else ","
        i = end + 1
    return names


def _is_an_outer(store: Store, words: str) -> bool:
    """Whether the words can say where one of a list is. A town can't: no council is in one."""
    words = THE.sub("", fold(bare_scope(store, words)))
    # "Highland, UK"; and "Northern Ireland" is no place called Northern, in Ireland
    names = {words, *(words.removesuffix(f" {name}") for name in store.scope_aliases)}
    tables = (store.scope_aliases, store.region_councils, store.council_codes, INFORMAL)
    return any(named_counties(store, n) or any(n in table for table in tables) for n in names)


def _sides(
    store: Store, asked: str, names: list[tuple[str, str]], joined: bool, lang: str
) -> list[_Side]:
    """What each name of a list is. They end with the first that is unknown, if nothing but commas
    joins them, or the third: the list is none, or refused by those."""
    read: dict[str, _Side] = {}
    sides, sought = [], 0
    for name, after in names:
        if (folded := fold(name)) not in read:
            area = _in_the_tables(store, name, lang)
            sought += not area
            if sought > _SOUGHT_AT_MOST:
                raise LookupError(
                    f"{asked!r} has too many names to look for at once: rank within fewer, or "
                    "within a county or a region"
                )
            area = area or _by_the_search(store, name, lang)
            part = None if area else _by_one_name(store, name, lang)
            read[folded] = _side(store, name, area or part)
            read[folded].less = bool(part) and _is_less(store, name)
        around = read[folded].around if after in (",", "in") else set()
        sides.append(replace(read[folded], name=name, after=after, around=around, held_by=[]))
        unknown = [side for side in read.values() if not side.area and not side.most]
        if len(unknown) >= (_UNKNOWN_AT_MOST if joined else 1):
            break
    return sides


@lru_cache(maxsize=256)
def _is_name(store: Store, words: str) -> str | None:
    """The name that the words are, if they are one name, or nearly: "Windsor, Maidenhead" of a
    list is Windsor and Maidenhead. "Newcastle, Tyne", before an "and Wear", is not Newcastle upon
    Tyne with a letter wrong: a comma is no letter."""
    if _is_one(store, words):
        return words
    if name := _joined_areas(store).get(_names_joined(words)):
        return name
    near = any(words.count(",") <= p.name.count(",") for p in meant_by(store, words, []))
    return words if near else None


def _names_joined(name: str) -> tuple[str, ...]:
    """The names in a name, in any order: Armagh, Banbridge and Craigavon. Each as often as it is
    there, for "Siorrachd Àir a Deas agus Siorrachd Àir" is a list that goes on."""
    names = (_ITS_COUNCIL.sub("", THE.sub("", fold(p))) for p in _BETWEEN.split(name)[::2])
    return tuple(sorted(name for name in names if name))


@lru_cache(maxsize=4)
def _joined_areas(store: Store) -> dict[tuple[str, ...], str]:
    """The names in the name of each council, county and region that joins several → that name."""
    councils = store.areas.filter(pl.col("level") == "lad").select(store.area_name_columns)
    names = [name for row in councils.iter_rows() for name in row if name]
    names += [*store.county_names.values(), *store.region_names.values()]
    return {its: name for name in names if len(its := _names_joined(name)) > 1}


def _by_one_name(store: Store, words: str, lang: str) -> Area | None:
    """The one council that joins the name with others, or says what it is of: "Westmorland (and
    Furness)", "East Riding (of Yorkshire)", "(Barking and) Dagenham", "Windsor (and Maidenhead)".
    Not a county's: Down is more than Newry, Mourne and Down has of it."""
    folded = THE.sub("", fold(words))
    councils = store.areas.filter(pl.col("level") == "lad").select("name", "code")
    codes = {
        code
        for name, code in councils.iter_rows()
        if folded in map(fold, re.split(r",| and ", name))
        or (" " in folded and fold(name).startswith(f"{folded} of "))
    }
    if len(codes) != 1 or folded in NI_COUNTIES | PARTS:
        return None
    return _council(store, codes.pop(), lang)


def _is_less(store: Store, words: str) -> bool:
    """Whether the words are the name of a town or an island, which is less than its council."""
    name = _plain(store, words)  # which was searched for already
    places = called_so(name, _candidates(store, name))
    towns = any(place.place_type in ("City", "Town") for place in places)
    return towns or bool(island_council(fold(words)))


def _is_one(store: Store, words: str) -> bool:
    """Whether the words are the name of one council, county, region, nation or area without a
    border. "Èirinn a Tuath" has an "a" in it, which is a Welsh "and"."""
    name = THE.sub("", fold(words))
    tables = (
        store.council_codes, store.county_names, store.region_councils, store.scope_aliases,
        INFORMAL,
    )  # fmt: skip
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
    many names: "BANES", which is short for a council, was Barnes in London. Nor is an island
    the name of none: "Aran Islands" were Arun in Sussex, and "Lewis Island" was Lewes."""
    (folded, asked), (its, named) = _read(words), _read(name)
    if folded != its and len(folded) < MIN_NEAR_LETTERS:
        return False
    if folded[:1] == its[:1] and OSA.distance(folded, its, score_cutoff=1) <= 1:
        return True
    if not asked or len(asked) != len(named) or asked[0][0] != named[0][0]:
        return False
    if asked == named:
        return True  # "Isle of Thanet"
    if len("".join(asked)) < _MIN_HELD_LETTERS:
        return False
    if _ISLAND.search(folded) and not _ISLAND.search(its):
        return False
    return all(map(_off, asked, named))


def _held(text: str) -> list[str]:
    """The words of a name that the pack can have an answer to."""
    return [w for w in _words_of(text) if w not in _KINDS | _NOT_HELD]


@lru_cache(maxsize=4096)
def _read(text: str) -> tuple[str, list[str]]:
    """A name folded, and its words: each name asked is compared with every council's."""
    return fold(text), _held(text)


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
    if CITY_AND_COUNTY.match(words):
        return False  # "Cardiff city and county"
    names = (store.council_codes, store.city_councils, store.county_names, store.region_councils)
    parts = [fold(part) for part in _BETWEEN.split(words)[::2]]
    return len(parts) > 1 and any(
        _said_to_be_one(store, part) or any(part in table for table in names) for part in parts
    )


def _is_a_name(store: Store, words: str) -> bool:
    """Whether the words, without "central" and the like, are the whole name of a place, a
    council or a county. Then no letter is wrong: "Central Waterford" is not Central Watford, and
    a district of Strond, in Harris, is not Stroud."""
    name = " ".join(_held(words))
    return bool(name) and (name in store.whole_names or name in store.county_names)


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
    if place.kind.startswith("postcode"):
        return []  # exact, or not found
    if place.kind == "nation":  # "Central Scotland" was all of Scotland, with no word on it
        return [w for w in _words_of(words) if w in _NOT_HELD]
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
    found = _candidates(store, _plain(store, rest))[:1]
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


def _has_more(store: Store, words: str, place: Place) -> bool:
    """Whether a result's name has more in it than was asked: "Ribble" is South Ribble, and "Exmoor"
    a neighbourhood called "Dunster, Dulverton & Exmoor". Of a council only if it is a part, by a
    compass point: Westmorland and Furness is what people mean by "Westmorland". Whoever asks for
    a part or a centre knows that it is one."""
    if place.kind not in ("lad", "msoa", "place") or (PARTS | _NOT_HELD) & {*_words_of(words)}:
        return False
    if place.code and place.code.lower() in words.lower():
        return False
    more = [_missing(name, [words]) for name in _own_names(store, place) if name != place.code]
    return all(more) and (place.kind != "lad" or all(PARTS & {*left} for left in more))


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
        return f"{GUESSED} {asked!r}: this is {label}"
    if _has_more(store, words, place):
        return f"{GUESSED} {asked!r} by itself: this is {label}"
    first, *scopes = _with_a_comma(store, words).split(",")
    # A neighbourhood is printed as "Leitrim, Cork County", and that could be two counties
    named = _known(store, first, "en") if scopes and place.detail else None
    if named and not councils_of(store, place) & named.councils:
        return f"{first} is read as the one in {place.detail}: this is {label}"
    # A town next door is what an address means ("Sutton, Surrey"), and not two places
    for scope in scopes[:MAX_SCOPES]:
        codes = scope_councils(store, scope)
        council = store.council_codes.get(fold(scope))
        # "Rochdale, Manchester": Manchester alone, and not Greater Manchester
        if place.kind == "lad" and council and fold(scope) not in store.county_names:
            codes = {council}
        if codes and not councils_of(store, place) & codes:
            name = town_of(place.name)
            return f"{name} is beside {scope.strip()} and not in it: this is {label}"
    return None


_TOWNS = ("City", "Town")


def _all_of_the_name(store: Store, words: str, place: Place) -> tuple[str, list[Place]]:
    """The name that a place was asked by, as the place spells it, and all that have the name
    within what ``words`` say of where it is ("Newport, Wales"). Half a name counts only where it
    is a council's (Richmond upon Thames), or what the place itself was asked by ("Newcastle"):
    nobody means Bradford-on-Avon by "Bradford"."""
    first, *scopes = [w.strip() for w in _with_a_comma(store, words).split(",")]
    spelt = next((n for n in names_of(place) if fold(n) == fold(first)), place.name)
    if scopes:
        found = search_place(store, ", ".join([spelt, *scopes]), limit=MOST_OF_A_NAME)
        found = called_so(spelt, found)
    else:
        found = _told_apart(store, called_so(spelt, _candidates(store, spelt, limit=None)), None)

    def is_all_of_it(p: Place) -> bool:  # "The Bank" is called Bank as well
        names = [_words(fold(n)) for n in (p.name, p.name_en) if n]
        return _words(fold(spelt)) in names

    whole = is_all_of_it(place)
    return spelt, [p for p in found if not whole or p.kind == "lad" or is_all_of_it(p)]


def _found_by(store: Store, name: str, place: Place) -> str | None:
    """The words that a ranking within finds ``place`` by: its name and council, as a list prints
    them. None where another comes first: "Charminster, Dorset" is the suburb of Bournemouth,
    which is in the county, and not the village in the council; and where two there are called
    the same, as the Cill Bhríde of Brittas and the one of Tiknock in Wicklow."""
    if place.kind == "lad":
        return place.name
    words = f"{name}, {place.detail}"
    if " (" in place.detail:  # "Newbiggin, Westmorland and Furness (Swarthmoor & Low Furness)"
        words = place.detail.split(" (")[1].rstrip(")")
    found = [printed(store, words) or next(iter(search_place(store, words, limit=1)), None)]
    if not found[0] or councils_of(store, found[0]) != councils_of(store, place):
        return None
    try:
        refuse_shared(store, words, found[0])
    except LookupError:
        return None
    return words


def shared_name(store: Store, words: str, place: Place) -> str | None:
    """That others are called what was asked for, and where they are: "Bangor", said of a move to
    Northern Ireland, was ranked in Gwynedd without a word. Beside a city, a town or a council it
    is another of those, and not the hamlet of the name; beside a suburb or a village it is any
    settlement. Beside all but a city or a council it is a neighbourhood of the index as well:
    Abbey Park was ranked in Leicester, and nothing said that there is one in Swindon (#624). One
    in the same council is the same place under another heading, unless the search tells the two
    apart by their neighbourhoods."""
    if place.kind not in ("place", "msoa", "lad") or lookup_code(store, words):
        return None
    name, found = _all_of_the_name(store, words, place)
    city = place.kind == "lad" or place.place_type == "City"
    city = city or (place.name_en or place.name) == place.detail  # a London borough's centre
    large = city or place.place_type in _TOWNS
    its = councils_of(store, place)
    others: dict[str, Place] = {}

    def rank(p: Place) -> tuple:
        """Stratford-on-Avon before the hamlets of the name, and those before the neighbourhoods"""
        return p.kind != "lad" and p.place_type not in _TOWNS, p.kind == "msoa"

    for p in sorted(found, key=rank):
        alike = p.kind == "lad" or p.place_type in _TOWNS or (p.kind == "place" and not large)
        alike = alike or (p.kind == "msoa" and not city)
        here = bool(councils_of(store, p) & its)
        if not alike or p.code == place.code or (here and "(" not in (p.detail or "")):
            continue
        if p.kind == "msoa" and not here:
            # Two neighbourhoods of one council are one place to look in, told apart by codes alone
            council = (p.detail or p.name).split(" (")[0]
            if any(where.split(" (")[0] == council for where in others):
                continue
            p = p.model_copy(update={"detail": council})
        others.setdefault(p.detail or p.name, p)
    if not others:
        return None
    first, *more = others
    rest = len(more) - 2
    shown = listed(
        [f"in {w}" for w in [first, *more][:3]]
        + [f"in {rest} more {'place' if rest == 1 else 'places'}"] * (rest > 0)
    )
    words_for = [_found_by(store, name, p) for p in [*others.values()][:3]]
    how = "ask for a postcode there"
    if again := next(filter(None, words_for), None):
        or_else = f", or {how}" * (None in words_for)
        how = f'rank again with "{again}"{" or the like" * bool(more)}{or_else}'
    this = f"the {name} in {place.detail}" if place.detail else f"the council {place.name}"
    return (
        f"This is {this}. {'Others are' if more else 'Another is'} {shown}: if the user means "
        f"{'one of them' if more else 'that one'}, {how}. If the one they mean is not among them, "
        "say that the data does not have it"
    )


def not_understood(store: Store, asked: str, left: list[str], place: Place | None) -> LookupError:
    """The refusal of a scope that the search did not answer, or answered in part."""
    if not place:
        return not_found(store, asked)
    where = f" in {place.detail}" if place.detail else ""
    return LookupError(
        f"Couldn't find {asked!r}. The nearest name is {place.name}{where}, and nothing there "
        f"answers {' '.join(left)!r}"
    )
