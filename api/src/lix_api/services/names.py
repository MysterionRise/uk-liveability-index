"""Area and place names in the interface language.

The pack carries each name in English and, where a nation has one, in Welsh (``_cy``) and
Gaelic (``_gd``); a service asked for a locale returns the localised form as ``name`` and
the English beside it as ``name_en`` when they differ, so the page can show both.
"""

from lix_core.config import LEVEL_KEYS

LOCALES = ("en", "cy", "gd", "ga")


def base_locale(locale: str | None) -> str:
    """``cy-GB`` → ``cy``; anything unknown reads as English."""
    code = (locale or "en").split("-")[0].lower()
    return code if code in LOCALES else "en"


# A nation with less than this share of what a line is about is left out of the line: nine data
# zones of 18,928 areas made it "in Ireland, Scotland", and a handful of residents of a circle
# are no reason to say that it reaches over a border
WORTH_NAMING = 0.05


def main_nations(counts: dict[str, int]) -> list[str]:
    """The nations to name, of those that ``counts`` has something in (their codes)."""
    whole = sum(counts.values())
    return sorted(n for n, count in counts.items() if count and count >= WORTH_NAMING * whole)


def indicator_caveats(store, spec, locale: str | None) -> str | None:
    """An indicator's caveat in the interface language when its catalogue has one
    (config/i18n, carried by the manifest), else the English (#209)."""
    lang = base_locale(locale)
    if lang != "en" and spec.caveats:
        catalogue = ((store.manifest.get("i18n") or {}).get(lang) or {}).get("indicators") or {}
        text = (catalogue.get(spec.id) or {}).get("caveats")
        if text:
            return text
    return spec.caveats


def localised(row: dict, column: str, locale: str | None) -> str | None:
    """``row[column]`` in ``locale`` when the row has that form, else the English."""
    code = base_locale(locale)
    if code != "en":
        other = row.get(f"{column}_{code}")
        if other:
            return other
    return row.get(column)


def english_if_different(row: dict, column: str, locale: str | None) -> str | None:
    """The English name when the localised one differs from it, else None."""
    english = row.get(column)
    return english if localised(row, column, locale) != english else None


def ruc_label(store, row: dict, locale: str | None) -> str | None:
    """The row's urban/rural class in ``locale``: the catalogue's label for the nation's
    code (config/i18n ``urban_rural``, carried by the manifest), else the English."""
    code = base_locale(locale)
    english = row.get("ruc21nm")
    if code == "en":
        return english
    classes = ((store.manifest.get("i18n") or {}).get(code) or {}).get("urban_rural") or {}
    label = (classes.get(row.get("nation")) or {}).get(str(row.get("ruc21cd")))
    return label or english


def told_apart(areas, nations: dict) -> list[str]:
    """What to call each of ``areas`` (with ``code``, ``level`` and ``name``) in one text: its
    name, with its level behind it where another has the same, "Donegal (council)" and "Donegal
    (electoral division)", and with its code where the level does not tell them apart.
    ``nations``: the geography's, which have the levels' names."""

    def level(a) -> str:
        levels = (nations.get(a.code[:1]) or {}).get("levels") or {}
        return (levels.get(LEVEL_KEYS[a.level]) or {}).get("label") or a.code

    names = [a.name for a in areas]
    full = [f"{a.name} ({level(a)})" for a in areas]
    return [
        a.name
        if names.count(a.name) == 1
        else (words if full.count(words) == 1 else f"{a.name} ({a.code})")
        for a, words in zip(areas, full, strict=True)
    ]


def council_name(store, name: str | None, locale: str | None) -> str | None:
    """A council's name in ``locale`` where the areas table has that form."""
    code = base_locale(locale)
    if not name or code == "en":
        return name
    return (store.council_names.get(name) or {}).get(code) or name
