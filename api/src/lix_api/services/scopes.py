"""What a ranking's "within" covers when its words are more than one area, or an area that the
pack has no border for (#466).

A ranking took the first result of the search and compared nothing with the words asked for:
"Leeds and Bradford" was Bradford, "Lewis" was Lewisham, "South Lincolnshire" was North
Lincolnshire, and neither the card nor the reply said so. Here several areas are joined, an area
without a border is the counties or councils that hold it, by name, and words that nothing
answers are refused with a reason, or said in the result's note where the rest is clear."""

import re
from dataclasses import dataclass

import polars as pl
from rapidfuzz import fuzz

from lix_api.models import Place
from lix_api.services.names import council_name
from lix_api.services.search import (
    COMPASS,
    COUNTY_WORDS,
    INFORMAL,
    ISLANDS,
    MIN_SIMILARITY,
    NI_COUNTIES,
    council_of_city,
    councils_of,
    county_scope,
    listed,
    not_found,
    scope_councils,
    search_place,
    town_of,
)
from lix_api.services.text import fold
from lix_api.store import Store

_JOINED = re.compile(r" (?:and|or|&|\+) ", re.IGNORECASE)
_THE = re.compile(r"^(?:the|isle of|island of) ", re.IGNORECASE)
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
    # "Kingston upon Hull, City of and Leeds" is hard to read
    label = town_of(name) if shown == name else shown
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


def _known(store: Store, words: str, lang: str) -> Area | None:
    """A nation, a region, a county, an area without a border or a council of the name."""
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
    for place in search_place(store, words):
        code = place.code if place.kind == "lad" else council_of_city(store, place)
        if code and not unread(store, words, place):
            return _council(store, code, lang)
        if place.place_type in ("City", "Town"):  # Bath is not Bath and North East Somerset
            return None
    return None


def without_a_border(store: Store, words: str, lang: str) -> Area | None:
    """An area that the pack has no border for, as the counties and councils that hold it:
    "Tayside (Dundee City, Angus and Perth and Kinross)". A name that is nearly a council's
    ("the Highlands", "the Cotswolds") or the first word of one ("Westmorland") is left to
    the council, which is closer to it than the counties around."""
    folded = _THE.sub("", fold(words))
    if folded not in INFORMAL or _island(folded):
        return None
    for council in store.council_codes:
        near = fuzz.ratio(folded, council) >= MIN_SIMILARITY
        if near or council.startswith(f"{folded} "):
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


def several(store: Store, asked: str, words: str, lang: str) -> Area | None:
    """ "Leeds and Bradford", "Kent and Medway", "Hackney, Islington and Camden": all of them.
    None when the words are one name ("Brighton and Hove"), or a place and what it is in
    ("York, Yorkshire and The Humber")."""
    if not _JOINED.search(words) or _island(_THE.sub("", fold(words))):
        return None
    found = search_place(store, words, limit=1)
    if found and not _missing(words, [found[0].name, found[0].name_en]):
        return None
    *before, last = _JOINED.split(words)
    sides = [side.strip() for part in before for side in part.split(",")] + [last.strip()]
    known = {side: _known(store, side, lang) for side in sides if side}
    if all(known.values()):
        return _all(listed([a.label for a in known.values()]), list(known.values()))
    if found and not _missing(words, _names(store, found[0])):
        return None
    unknown = listed([side for side, area in known.items() if not area])
    raise LookupError(
        f"{asked!r} can't be ranked as one. Only councils, counties and regions can be joined, "
        f"not {unknown}: rank within one at a time"
    )


def _island(folded: str) -> str | None:
    """The council or county that an island is part of."""
    return next((c for c, names in ISLANDS.items() if folded in names), None)


def island(store: Store, asked: str, words: str) -> Place | None:
    """The neighbourhood that is the island, or has it whole ("Arran"; "Mull, Iona, Coll and
    Tiree"). An island that several share, or none is called after, is refused by name."""
    folded = _THE.sub("", fold(words))
    whole = _island(folded)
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
    if len(names) == 1:
        [(name, code)] = names.items()
        if not COMPASS & (set(fold(name).split()) - own):
            return next(p for p in search_place(store, code, limit=1))
    parts = f", or within {listed(list(names))}" if names else ""
    raise LookupError(
        f"Couldn't find {asked!r} as an area of its own: it is part of {whole}, and the data has "
        f"no border for it. Rank within {whole}{parts}, or name a town on it and a radius"
    )


def refuse_ni_county(store: Store, asked: str, words: str) -> None:
    """Northern Ireland's counties are not in the pack: "Tyrone" was one neighbourhood, Mid
    Tyrone A. "Antrim" and "Armagh" alone are the town and the city."""
    folded = _THE.sub("", fold(words))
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


def _names(store: Store, place: Place) -> list[str]:
    """What a result goes by: its own names and codes, and those of the council, the county,
    the region and the nation it is in."""
    names = [place.name, place.name_en, place.detail, place.code, place.lsoa21cd]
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


def _words_of(text: str) -> list[str]:
    """The folded words, with "Bishop's" as one."""
    return re.sub(r"(?<=\w) s\b", "s", fold(text)).split()


def _missing(words: str, names: list[str | None], near: bool = True) -> list[str]:
    """The words that none of the names has, or, with ``near``, nearly has."""
    if "".join(_words_of(words)) in {"".join(_words_of(name)) for name in names if name}:
        return []  # "East Leigh" is Eastleigh
    have = {w for name in names if name for w in _words_of(name)}
    return [
        w
        for w in _words_of(words)
        if w not in _KINDS
        and w not in have
        and not (near and any(fuzz.ratio(w, h) >= MIN_SIMILARITY for h in have))
    ]


def unread(store: Store, words: str, place: Place) -> list[str]:
    """The words, up to the first comma, that are neither in a result's name nor in its
    council's, its county's, its region's or its nation's. What follows a comma was read by
    the search."""
    if place.kind == "nation" or place.kind.startswith("postcode"):
        return []  # exact, or not found
    left = _missing(words.split(",")[0], _names(store, place))
    # "Saltaire Shipley", "Beeston LS11": the rest is a town or a postcode that agrees
    if left and not set(left) & (PARTS | _NOT_HELD):
        if scope_councils(store, " ".join(left)) & councils_of(store, place):
            return []
    return left


def refuse_part(store: Store, asked: str, words: str, place: Place | None) -> None:
    """ "South London", "East Kent", "Dublin north": a part of an area that is known, and that
    the pack draws no border in. The nearest name was another part ("South Lincolnshire" was
    North Lincolnshire), another place ("North Leeds" was North Lees) or the whole."""
    words = words.split(",")[0]
    without = [w for w in words.split() if fold(w) not in PARTS | {"the", "of"}]
    folded = _THE.sub("", fold(words))
    if not PARTS & set(folded.split()) or folded in store.region_councils or folded in INFORMAL:
        return
    if not without:  # "the South", which was Southwark
        raise LookupError(
            f"The data has no border for {asked!r}: rank within a region, a county or a council"
        )
    if place and not _missing(words, _names(store, place), near=False):
        return
    rest = " ".join(without)
    known = _known(store, rest, "en")
    found = None if known else search_place(store, rest, limit=1)
    if known or (found and fold(found[0].name) == fold(rest)):
        raise LookupError(
            f"The data has no border for {asked!r}: rank within "
            f"{known.label if known else found[0].name}, or within a council or a place in it"
        )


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
    # A town next door is what an address means ("Sutton, Surrey"), and not two places
    for scope in words.split(",")[1:]:
        codes = scope_councils(store, scope)
        if codes and place.lsoa21cd and not councils_of(store, place) & codes:
            return f"{place.name} is beside {scope.strip()} and not in it: this is {label}"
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
