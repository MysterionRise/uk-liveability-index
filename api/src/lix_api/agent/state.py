"""State shared between the assistant and the page over AG-UI.

The page sends it with every run (so the assistant sees slider moves, the selected
area and the shortlist); tools that change it push a snapshot back, and the map,
weight sliders and shortlist re-render from it.

It holds only what the data pack knows: a theme, measure, preset, layer or area the pack
does not have is left out, a weight is held to the sliders' range, text is one line of a
set length, and a field of the wrong shape takes its default. Nothing is refused: a state
that failed a check ended the chat, since the page sends the same one with the next
question. The page reads its copies the same way (web/lib/state.ts).
"""

import re
import unicodedata
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from lix_api.models import Condition, Poi, Point
from lix_api.services.budget import budget_in, limits_kept
from lix_api.store import get_store

# Where the sliders end, and the most the REST API takes (``models.Weight``)
MAX_WEIGHT = 3
# Characters of each text, and entries of each list. The same numbers are in web/lib/state.ts
MAX_PROFILE_NAME, MAX_DESCRIPTION, MAX_RATIONALE = 40, 500, 200
MAX_AREA_NAME, MAX_NOTE = 120, 200
MAX_MARKER = 255  # as long as a value in OpenStreetMap can be
MAX_SHORTLIST, MAX_ON_MAP, MAX_DETAILS = 100, 100, 40

_BREAKS = re.compile("[\t\n\v\f\r\x85\u2028\u2029]")
# Control and format characters, and halves of a character cut in two
_UNSEEN = {"Cc", "Cf", "Cs"}
# An area's code: a small area ("E01011350"), a council, or a postcode district ("LS6")
_CODE = re.compile(r"[A-Z0-9]{1,12}")
# A place's id in the gazetteer ("osgb4000000074574457", "osm:24905097")
_PLACE_ID = re.compile(r"[A-Za-z0-9:_-]{1,40}")


def one_line(value, limit: int) -> str:
    """``value`` as one line of at most ``limit`` whole characters; "" when it is no text."""
    if not isinstance(value, str):
        return ""
    # Ten times the length is enough to find it in, however long what came is
    text = _BREAKS.sub(" ", value[: limit * 10])
    text = "".join(c for c in text if unicodedata.category(c) not in _UNSEEN)
    return re.sub(" +", " ", text).strip(" ")[:limit].rstrip(" ")


def _number(v) -> bool:
    return isinstance(v, int | float) and not isinstance(v, bool) and abs(v) < float("inf")


def _weights(value, known) -> dict[str, float]:
    """The weights of ``value`` whose names are in ``known``, held to the sliders' range."""
    if not isinstance(value, dict):
        return {}
    return {k: min(max(v, 0), MAX_WEIGHT) for k, v in value.items() if k in known and _number(v)}


def _code(value) -> bool:
    return isinstance(value, str) and _CODE.fullmatch(value) is not None


def _on_earth(value) -> bool:
    point = _as_dict(value)
    lat, lon = point.get("lat"), point.get("lon")
    return _number(lat) and _number(lon) and abs(lat) <= 90 and abs(lon) <= 180


def _items(value) -> list:
    return value if isinstance(value, list | tuple) else []


def _as_dict(value) -> dict:
    """A part of the state as the page sends it, or as a tool made it."""
    if isinstance(value, BaseModel):
        return value.model_dump()
    return value if isinstance(value, dict) else {}


class _Kept(BaseModel):
    """Checked when a tool sets a field, as when the page sends it."""

    model_config = ConfigDict(validate_assignment=True)


class OpenedFor(_Kept):
    """Which place a neighbourhood was opened for: its card then leads to the small area that has
    the place's centre. By its code alone it named another small area than the card in the chat
    (#256)."""

    code: str = Field(description="Code of the neighbourhood: holds while that is `selected`")
    place: str = Field(
        title="Place Id",  # the page's types are named by it, and "Place" is a search result's
        description="The place's id: see `centre_part` of a profile",
    )


class MapView(_Kept):
    bbox: tuple[float, float, float, float] | None = Field(
        None, description="west, south, east, north"
    )
    layer: str = Field("overall", description='"overall", "theme:<theme>" or "indicator:<id>"')
    highlighted: list[str] = Field(default_factory=list, description="LSOA/MSOA codes to outline")
    selected: str | None = Field(
        None, description="Code of the open area profile: LSOA, or MSOA or council opened as such"
    )
    selected_for: OpenedFor | None = Field(
        None, description="The place that an open neighbourhood was asked for by, if by one"
    )
    pois: list[Poi] = Field(default_factory=list, description="Markers to show")

    @field_validator("bbox", mode="before")
    @classmethod
    def _a_box(cls, value):
        box = _items(value)
        if len(box) != 4 or not all(_number(v) for v in box):
            return None
        return box if all(abs(v) <= limit for v, limit in zip(box, (180, 90) * 2)) else None

    @field_validator("layer", mode="before")
    @classmethod
    def _known_layer(cls, value):
        kind, _, name = value.partition(":") if isinstance(value, str) else ("", "", "")
        store = get_store()
        known = {"theme": store.themes, "indicator": store.indicators}.get(kind, ())
        return value if name in known else "overall"

    @field_validator("highlighted", mode="before")
    @classmethod
    def _codes(cls, value):
        return [c for c in _items(value) if _code(c)][:MAX_ON_MAP]

    @field_validator("selected", mode="before")
    @classmethod
    def _known_area(cls, value):
        store = get_store()
        known = isinstance(value, str) and (value in store.lsoa_index or value in store.wider_areas)
        return value if known else None

    @field_validator("selected_for", mode="before")
    @classmethod
    def _by_a_place(cls, value):
        given = _as_dict(value)
        code, place = given.get("code"), given.get("place")
        known = _code(code) and isinstance(place, str) and _PLACE_ID.fullmatch(place)
        return {"code": code, "place": place} if known else None

    @field_validator("pois", mode="before")
    @classmethod
    def _markers(cls, value):
        places = [_as_dict(p) for p in _items(value)]
        good = [p for p in places if _on_earth(p.get("point")) and _reads(Poi, p)]
        return [_marker(p) for p in good[:MAX_ON_MAP]]


# An area this pack does not have stays: the list is the user's, and outlives a change of pack
class ShortlistItem(_Kept):
    code: str
    name: str
    note: str | None = None
    centre: Point | None = None

    @field_validator("note", mode="before")
    @classmethod
    def _note(cls, value):
        return one_line(value, MAX_NOTE) or None

    @field_validator("centre", mode="before")
    @classmethod
    def _centre(cls, value):
        return value if _on_earth(value) else None


class ProfileRef(_Kept):
    """The generated weighting profile the sliders start from, as the page keeps it."""

    name: str = Field(max_length=MAX_PROFILE_NAME)
    description: str = Field(
        "",
        max_length=MAX_DESCRIPTION,
        description="What the user typed; kept on the page, never stored",
    )
    rationale: str = Field("", max_length=MAX_RATIONALE)
    conditions: list[Condition] | None = Field(
        None,
        description="The user's budget, which every ranking is held to: at most a home's price, "
        "or a month's rent. An area meets a budget of both with one of them. An empty list: they "
        "took it off. None: they gave none",
    )

    @field_validator("conditions", mode="before")
    @classmethod
    def _budget(cls, value):
        return limits_kept(value, get_store().indicators)

    @field_validator("name", "description", "rationale", mode="before")
    @classmethod
    def _text(cls, value, info):
        limits = {"name": MAX_PROFILE_NAME, "description": MAX_DESCRIPTION}
        return one_line(value, limits.get(info.field_name, MAX_RATIONALE))


class LiveabilityState(_Kept):
    preset: str = "balanced"
    locale: Literal["en", "cy", "gd", "ga"] = Field(
        "en", description="The page's language; the assistant replies in it"
    )
    theme_weights: dict[str, float] = Field(
        default_factory=dict, description="Overrides on top of the preset's theme weights"
    )
    indicator_weights: dict[str, float] = Field(
        default_factory=dict, description="Multipliers on individual indicators"
    )
    profile: ProfileRef | None = Field(
        None, description="The generated profile the weights come from, if any"
    )
    compare_within: Literal["uk", "nation", "urban_rural"] = Field(
        "uk", description="What percentiles on the map compare against"
    )
    # Kept one release for older pages; compare_within replaces it
    compare_within_urban_rural: bool = False
    mode: Literal["consumer", "analyst"] = "consumer"
    map: MapView = Field(default_factory=MapView)
    shortlist: list[ShortlistItem] = Field(default_factory=list)

    @field_validator("preset", mode="before")
    @classmethod
    def _known_preset(cls, value):
        store = get_store()
        return value if isinstance(value, str) and value in store.presets else store.default_preset

    @field_validator("theme_weights", mode="before")
    @classmethod
    def _known_themes(cls, value):
        return _weights(value, get_store().themes)

    @field_validator("indicator_weights", mode="before")
    @classmethod
    def _known_measures(cls, value):
        # A context measure counts toward no score, so it has no multiplier either
        return _weights(value, {i.id for i in get_store().scored})

    @field_validator("profile", mode="before")
    @classmethod
    def _named_profile(cls, value):
        given = _as_dict(value)
        if not one_line(given.get("name"), MAX_PROFILE_NAME):
            return None
        if limits_kept(given.get("conditions"), get_store().indicators) is None:
            # Saved before a budget was kept: it is in the user's words
            said = one_line(given.get("description"), MAX_DESCRIPTION)
            return given | {"conditions": budget_in(said) or None}
        return given

    @field_validator("map", mode="before")
    @classmethod
    def _map(cls, value):
        return _as_dict(value)

    @field_validator("shortlist", mode="before")
    @classmethod
    def _saved_areas(cls, value):
        areas = {}
        for item in map(_as_dict, _items(value)):
            code = item.get("code")
            if _code(code) and code not in areas and len(areas) < MAX_SHORTLIST:
                areas[code] = {**item, "name": one_line(item.get("name"), MAX_AREA_NAME) or code}
        return list(areas.values())

    @field_validator("locale", "compare_within", "compare_within_urban_rural", "mode", mode="wrap")
    @classmethod
    def _one_of(cls, value, check, info):
        try:
            return check(value)
        except ValidationError:
            return cls.model_fields[info.field_name].default


def _marker(place: dict) -> dict:
    """A place on the map, its texts cut as the state's others are."""
    texts = {k: one_line(place[k], MAX_MARKER) for k in ("category", "source", "licence")}
    name = place["name"] and one_line(place["name"], MAX_MARKER)
    detail = {}
    for key, v in list((place.get("detail") or {}).items())[:MAX_DETAILS]:
        if isinstance(v, str) or isinstance(v, bool) or _number(v):
            detail[one_line(key, MAX_MARKER)] = one_line(v, MAX_MARKER) if isinstance(v, str) else v
    return {**place, **texts, "name": name, "detail": detail}


def _reads(model: type[BaseModel], value) -> bool:
    try:
        model.model_validate(value)
    except ValidationError:
        return False
    return True
