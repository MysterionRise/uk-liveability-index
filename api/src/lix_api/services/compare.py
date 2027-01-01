"""Side-by-side comparison of 2–5 areas (LSOAs, or MSOAs / local authorities as averages)."""

import re
from collections.abc import Sequence
from itertools import combinations

import polars as pl

from lix_api.models import ComparedArea, Comparison
from lix_api.services import conditions as conds
from lix_api.services.areas import left_out, stand_in
from lix_api.services.measures import URBAN, compared_rows
from lix_api.services.names import council_name, localised, told_apart
from lix_api.services.scoring import (
    ESTIMATED_NOTE,
    ThemeWeights,
    area_score,
    estimated,
    excludes_note,
    figure,
    overall_excludes,
    percentile,
    resolve_weights,
    scores_for,
    switched_off,
    switched_off_note,
    weighted_mean,
)
from lix_api.services.search import (
    distinct_name,
    named_area,
    one_area,
    refuse_shared,
    resolve_lsoa,
    small_area_label,
)
from lix_api.store import Store

# v0.7.3 adds rent, crowding and students: asked which of two places is cheaper to rent
# in, the assistant compared them and said the index has no rents (6 runs of 6). The ages
# are there for "which has the older population?" (#333)
COMPARE_INDICATORS = [
    "house_price", "private_rent", "crime_violence", "crime_burglary", "no2", "gp_distance",
    "patients_per_gp", "primary_school_quality", "well_run_pubs", "supermarket_distance",
    "connectivity_overall", "income_deprivation", "population_density",
    "overcrowded_households", "persons_per_room", "students_share",
    "under_16", "aged_20_34", "aged_65_plus",
]  # fmt: skip

MEASURES_DOC = (
    'What the areas are compared on: up to 8 measures by id ("coast_distance", '
    '"theme:safety"), whose rows come first, also those that the usual table is without. One '
    "that has no figure here is named in `not_checked`"
)

# The column that has the codes of an area of each level
COLUMN = {"lsoa": "lsoa21cd", "msoa": "msoa21cd", "lad": "lad_cd"}

# Sources that place an area's figure rather than measure it: York's prices are the Land
# Registry's and Edinburgh's the Registers of Scotland's, and the postcode lookup behind
# both makes them no more one measure (#332)
HELPER_SOURCES = frozenset({"nspl"})
# Said in the result: a model reads what the tool returns and not the schema's descriptions
ACROSS_NOTE = (
    "These rows are not one measure in the nations compared: {rows}. Give each area's figure "
    "as its own nation's, and do not say which area has more or less of it, or is higher, "
    "lower, cheaper or safer by it."
)
# Of a row in pounds the cheaper one may be named, or that two are level, as the row has it
PUBLISHED_NOTE = (
    "{row} is in pounds in every nation, so the figures go into one order: say which area has the "
    "lower one, or that they are about level. They come from different sources: {sources}."
)
# Scotland's prices are of 2023
OF_OTHER_YEARS = (
    " Say in one line of when each is: a small difference can be that of the years, and not of "
    "the places."
)


def _measured_by(store: Store, indicator_id: str, nation: str) -> list[str]:
    """The sources ``indicator_id`` is measured from in ``nation``, the main one first."""
    known = store.manifest["sources"]
    return [
        s
        for s in store.indicators[indicator_id].sources
        if s not in HELPER_SOURCES and nation in (known.get(s, {}).get("coverage") or [nation])
    ]


# "Is council tax lower in York or in Cardiff?" had the two Band D rates, and "I can't say"
BILL_NOTE = (
    "{bill} is one measure in England and Wales, and the one to go by for council tax: say where a "
    "typical home pays less, and what it pays in each. It goes by the homes of an area as well, so "
    "call no council the cheaper."
)


def published_by(store: Store, indicator_id: str, nations: Sequence[str]) -> dict[str, list[str]]:
    """The main source of ``indicator_id`` → the nations of ``nations`` that it is of, in their
    order."""
    out: dict[str, list[str]] = {}
    for n in nations:
        for source in _measured_by(store, indicator_id, n)[:1]:
            out.setdefault(source, []).append(n)
    return out


def _across(store: Store, indicator_id: str, nations: list[str]) -> str | None:
    """Why ``nations`` (those with a figure in the row) do not share one measure of
    ``indicator_id``, or None where they do. Only a measure ranked within the nation can
    differ, and it does where two nations have no source in common: police.uk is England's
    and Wales's alike, though England's rows name the deprivation index beside it."""
    spec = store.indicators[indicator_id]
    if spec.benchmark != "nation":
        return None
    by_nation = {n: _measured_by(store, indicator_id, n) for n in nations}
    if all(set(by_nation[a]) & set(by_nation[b]) for a, b in combinations(nations, 2)):
        return None
    # "England and Wales: HM Land Registry Price Paid Data. Scotland: …"
    named: dict[str, list[str]] = {}
    for n in nations:
        title = store.manifest["sources"][by_nation[n][0]]["title"] if by_nation[n] else "its own"
        # The title without its edition or table: "(complete)", ", index and domain ranks"
        named.setdefault(re.split(r" \(|, ", title)[0], []).append(store.nation_names.get(n, n))
    sources = [
        f"{' and '.join([', '.join(names[:-1]), names[-1]] if names[1:] else names)}: {title}."
        for title, names in named.items()
    ]
    if indicator_id == "council_tax":
        sources.append(f"{conds.band_d_homes(store, nations)}.")
    # Of the measure's caveat, what is about these nations: the rest says nothing of why
    # they differ
    spoken = [rf"(?<!Northern ){store.nation_names.get(n, n)}\b" for n in nations]
    about = re.compile("|".join([r"\bnations\b", *spoken]))
    reasons = [s for s in re.split(r"(?<=[.!?])\s+", spec.caveats or "") if about.search(s)]
    return " ".join(["Not one measure.", *sources, *reasons])


def in_one_order(store: Store, indicator_id: str, nations: list[str]) -> bool:
    """Whether the figures of ``nations`` go into one order. They do where they are one measure,
    and where they are money for one thing, whoever publishes it: among "the dearest places in the
    UK", each by its nation's own scale, £425,000 in Holywood stood before £2.8 million in Wimbledon
    (#649). The charge for a Band D home is no such thing, and what the homes of an area are charged
    is."""
    money = store.indicators[indicator_id].unit.startswith("£") and indicator_id != "council_tax"
    return money or _across(store, indicator_id, nations) is None


def other_years(store: Store, published: dict[str, list[str]]) -> bool:
    """Whether the sources of ``published_by`` are not all of one time."""
    periods = [store.manifest["sources"][source].get("period") or {} for source in published]
    return len({(p.get("start"), p.get("end")) for p in periods}) > 1


def whose_figures(store: Store, published: dict[str, list[str]]) -> str:
    """ "England and Wales: HM Land Registry Price Paid Data (12 months to October 2026);
    Scotland: …": whose figures they are, and of when, as ``published_by`` has them. Scotland's
    prices are two years older than England's."""
    said = []
    for source, nations in published.items():
        known = store.manifest["sources"][source]
        period = (known.get("period") or {}).get("label")
        said.append(
            f"{' and '.join(store.nation_names[n] for n in nations)}: "
            f"{known['title'].partition(' (')[0]}{f' ({period})' if period else ''}"
        )
    return "; ".join(said)


class OneArea(ValueError):
    """All that was given to compare is one area."""

    def __init__(self, name: str):
        super().__init__(
            f"Compare between 2 and 5 different areas: these are all {name}. Two places in one "
            "neighbourhood are compared by the codes of their small areas, each the `centre_part` "
            "of a profile of the place"
        )


def _rows_of(measure: str | None, picked: list[tuple]) -> list[str]:
    """The rows that answer for a measure asked about: its own, and in a nation that has a
    substitute for it the substitute's. Empty where none of the areas has a figure."""
    kind, _, ident = (measure or "").partition(":")
    rows = []
    for _, _, _, overall, _, _, themes, shown, urban in picked:
        row, value = (
            measure,
            {"overall": overall, URBAN: urban, "theme": themes.get(ident)}.get(kind),
        )
        if kind == "indicator":
            pick, value = shown[ident]
            row = f"indicator:{pick}"
        if value is not None:
            rows.append(row)
    return rows


def compare_areas(
    store: Store,
    refs: list[str],
    preset: str | None = None,
    theme_weights: ThemeWeights | None = None,
    locale: str | None = None,
    indicator_weights: dict[str, float] | None = None,
    measures: Sequence[str] | None = None,
) -> Comparison:
    """``locale`` names the areas in the interface language where the pack has it. ``measures``:
    what the question is about, as `conditions.match_measure` reads each: their rows come first,
    and one without a figure in any of the areas is said to be."""
    # The same area twice, in another case or by another reference, is one area (#193):
    # the text is deduped here, the resolved code below
    given = [r.strip() for r in refs if r.strip()]
    refs = list({r.lower(): r for r in given}.values())
    if len(refs) == 1 < len(given):
        raise OneArea(refs[0])
    if not 2 <= len(refs) <= 5:
        raise ValueError("Compare between 2 and 5 different areas")
    name, themes, multipliers = resolve_weights(store, preset, theme_weights, indicator_weights)
    scored = pl.concat(
        [store.base_features, scores_for(store, themes, multipliers).drop("lsoa21cd")],
        how="horizontal",
    )
    asked = conds.read(store, None, measures)
    if any(a.measure == URBAN for a in asked):
        scored = scored.with_columns(conds.URBAN_COLUMN)
    usual = [i for i in COMPARE_INDICATORS if i in store.indicators]
    wanted = [a.measure for a in asked if (a.measure or "").startswith("indicator:")]
    requested = list(dict.fromkeys([*(m.partition(":")[2] for m in wanted), *usual]))
    # Read with the charge for a Band D home, which does not answer across a border
    bill = conds.TYPICAL_BILL.partition(":")[2]
    beside = conds.BAND_D_RATE in wanted and bill in store.indicators and bill not in requested
    requested += [bill] * beside
    picked: list[
        tuple[
            str,
            str,
            str,
            float | None,
            float | None,
            str,
            dict[str, float | None],
            dict[str, tuple[str | None, float | None]],
            float | None,
        ]
    ] = []
    small_areas: dict[str, pl.DataFrame] = {}  # of each area
    estimates: dict[str, list[str]] = {}
    seen: set[str] = set()
    for ref in refs:
        place = one_area(store, ref)
        if place:
            refuse_shared(store, ref, place)
        level, code = (named_area(store, place) if place else None) or ("lsoa", None)
        if level == "lad" or (place and place.kind == "msoa"):
            column, name_col = {"msoa": ("msoa21cd", "msoa_name"), "lad": ("lad_cd", "lad_nm")}[
                level
            ]
            rows = scored.filter(pl.col(column) == code)
            first = rows.row(0, named=True)
            label = localised(first, name_col, locale) or place.name
            label = distinct_name(
                store, level, label, first.get("lad_nm"), code, first.get(name_col)
            )
        elif level == "msoa":
            # A named suburb or village means its neighbourhood, not one LSOA of it
            rows = scored.filter(pl.col("msoa21cd") == code)
            neighbourhood = localised(rows.row(0, named=True), "msoa_name", locale)
            same = neighbourhood.lower().startswith(place.name.lower())
            label = neighbourhood if same else f"{place.name} ({neighbourhood})"
        else:
            code = resolve_lsoa(store, ref)
            rows = scored.filter(pl.col("lsoa21cd") == code)
            r = rows.row(0, named=True)
            own_tier = r["msoa21cd"] == r["lsoa21cd"]
            label = small_area_label(
                store,
                localised(r, "lsoa21nm", locale),
                r.get("lsoa21nm"),
                r.get("lad_nm"),
                code,
                None if own_tier else localised(r, "msoa_name", locale),
            )
        # The same area under another reference: a neighbourhood of Northern Ireland is a
        # small area as well, by the one code
        if code in seen:
            continue
        seen.add(code)

        def wmean(col: str, rows: pl.DataFrame = rows) -> float | None:
            return weighted_mean(rows[col], rows["population"])

        def score(col: str, wmean=wmean, code: str = code) -> float | None:
            return area_score(store, code, wmean(col))

        # What each nation lacks is flagged on every one of its rows alike, so the
        # first row says which indicator (or substitute) this area can show
        first = rows.row(0, named=True)
        shown = {}
        for i in requested:
            pick = stand_in(store, first, i)
            shown[i] = (pick, figure(wmean(f"raw__{pick}")) if pick else None)
        # Once each: one measure can stand in for several, as Scotland's recorded crime does
        for pick in dict.fromkeys(pick for pick, _ in shown.values() if pick):
            if rows.select(estimated(pick)).item():
                estimates.setdefault(pick, []).append(code)
        picked.append((
            code, label, level, score("overall"),
            percentile(wmean("overall_pct")) if level == "lsoa" else None,
            first["headline_within"],
            {t: score(f"theme__{t}") for t in store.themes}, shown,
            figure(wmean(URBAN)) if URBAN in rows.columns else None,
        ))  # fmt: skip
        small_areas[code] = rows

    if len(picked) < 2:
        raise OneArea(f"{picked[0][1]} ({picked[0][0]})")
    # Of areas in the two nations that have both, where Band D was asked about
    billed = {code[:1] for code, *_, shown, _ in picked if shown.get(bill, (None, None))[1]}
    by_the_bill = conds.BAND_D_RATE in wanted and len(billed) > 1
    if beside and by_the_bill:
        at = [a.measure for a in asked].index(conds.BAND_D_RATE) + 1
        asked.insert(at, conds.Asked(bill, conds.TYPICAL_BILL, False))
    elif beside:
        requested.remove(bill)
    # Ten electoral divisions and neighbourhoods are called Newtown, each in another council. An
    # area in the council of its own name is told from that by its level (`told_apart`)
    council = {code: rows["lad_nm"][0] for code, rows in small_areas.items()}
    lying_in: dict[str, set[str]] = {}
    for code, label, *_ in picked:
        lying_in.setdefault(label, set()).add(council[code])
    picked = [
        (code, f"{label}, {council_name(store, council[code], locale)}", level, *rest)
        if level != "lad" and len(lying_in[label]) > 1
        else (code, label, level, *rest)
        for code, label, level, *rest in picked
    ]

    # One row per indicator any area shows: the usual one, and a substitute beside it
    # when another area's nation lacks the usual one
    rows_shown: list[str] = []
    stand_ins: dict[str, str] = {}
    answers = {a.asked: _rows_of(a.measure, picked) for a in asked}
    blank = [a for a in asked if not answers[a.asked]]
    gone = {a.measure for a in blank}
    requested = [i for i in requested if i in usual or f"indicator:{i}" not in gone]
    for i in requested:
        for *_, shown, _ in picked:
            pick = shown[i][0]
            if pick and pick not in rows_shown:
                rows_shown.append(pick)
            if pick and pick != i:
                # The first requested indicator a substitute replaces names the row
                stand_ins.setdefault(pick, i)
    estimates = {i: codes for i, codes in estimates.items() if i in rows_shown}
    areas = []
    for code, label, level, overall, pct, within, themes_, shown, urban in picked:
        values = {pick: value for pick, value in shown.values() if pick}
        areas.append(
            ComparedArea(
                code=code,
                name=label,
                level=level,
                overall=overall,
                overall_percentile=pct,
                percentile_within=None if pct is None else within,
                themes=themes_,
                left_out={
                    i: share
                    for t, gone in left_out(
                        store, store.features.filter(pl.col(COLUMN[level]) == code), multipliers
                    ).items()
                    if themes_[t] is not None
                    for i, share in gone.items()
                },
                indicators={i: values.get(i) for i in rows_shown},
                urban_share=urban,
            )  # fmt: skip
        )
    # Areas in two nations: a row the two measure from different sources is not one
    # measure in both (Ireland's students are everyone aged 15 and over whose main status
    # is student; "Belfield has the bigger share: 92% against 77%" was said 3 times of 3).
    # Pounds are pounds: of York's price and Edinburgh's one is the lower, whoever publishes it,
    # unless they are for two things (`conds.BAND_D`)
    across, published = {}, {}
    for i in rows_shown:
        nations = list(dict.fromkeys(a.code[:1] for a in areas if a.indicators[i] is not None))
        if not (why := _across(store, i, nations)):
            continue
        by = published_by(store, i, nations)
        if in_one_order(store, i, nations) and len(by) > 1:
            published[i] = by
        else:
            across[i] = why
    labels = {i: store.indicators[i].label for i in rows_shown}
    called = told_apart(areas, store.geography["nations"])
    name_of = {a.code: name for a, name in zip(areas, called, strict=True)}
    not_counted = "; ".join(
        f"{labels[i]} in {' and '.join(name_of[c] for c in codes)}"
        for i, codes in estimates.items()
    )
    nations = [a.code[:1] for a in areas]
    excludes = overall_excludes(store, themes, multipliers, nations)
    notes = [
        ACROSS_NOTE.format(rows="; ".join(labels[i] for i in across)) if across else None,
        BILL_NOTE.format(bill=labels[bill]) if by_the_bill else None,
        *(
            PUBLISHED_NOTE.format(row=labels[i], sources=whose_figures(store, by))
            + (OF_OTHER_YEARS if other_years(store, by) else "")
            for i, by in published.items()
        ),
        f"{ESTIMATED_NOTE.format(rows=not_counted)}." if estimates else None,
        excludes_note(store, excludes),
        switched_off_note(store, switched_off(store, multipliers, nations)),
    ]
    # A small area of 1,500 residents beside a neighbourhood of 8,000 (or in Northern Ireland,
    # where the two are one, beside nothing larger)
    parts = {
        code
        for code, _, level, *_ in picked
        if level == "lsoa" and store.features["msoa21cd"][store.lsoa_index[code]] != code
    }
    if parts and len(parts) < len(areas):
        small = " and ".join(name_of[a.code] for a in areas if a.code in parts)
        whole = " and ".join(name_of[a.code] for a in areas if a.code not in parts)
        notes.append(
            f"Not areas of one size: {small} is one small area, and {whole} a whole "
            "neighbourhood or council. Say so."
        )
    theme_labels = {t: s.label for t, s in store.themes.items()}
    found = list(dict.fromkeys(m for rows in answers.values() for m in rows))
    of_themes = [m.partition(":")[2] for m in found if m.startswith("theme:")]
    theme_labels = {t: theme_labels[t] for t in of_themes} | theme_labels
    not_checked = []
    if asked:
        df = pl.concat(list(small_areas.values()))
        checked = conds.check(store, [*(conds.Asked(m, m, False) for m in found), *blank], df)
        not_checked = checked.not_checked
        councils = [code for code, _, level, *_ in picked if level == "lad"]
        said = [
            conds.not_the_same_note(checked),
            conds.council_note(store, checked, df.filter(~pl.col("lad_cd").is_in(councils)), ""),
            conds.not_checked_note(store, not_checked, compared=True),
        ]
        notes = [f"{n.removesuffix('.')}." for n in [*notes, *said] if n]
    comparison = Comparison(
        preset=name,
        theme_weights=themes,
        indicator_weights=multipliers,
        areas=areas,
        indicator_labels=labels,
        theme_labels=theme_labels,
        stand_ins=stand_ins,
        across_nations=across,
        published_by=published,
        estimated=estimates,
        overall_excludes=excludes,
        measures=found,
        not_checked=not_checked,
        note=" ".join(n for n in notes if n) or None,
    )
    comparison.rows = compared_rows(comparison, store.indicators)
    return comparison
