"""Why an area scores what it does: each theme's share of the score and its indicators."""

from lix_api.models import Contribution, Explanation, SourceRef
from lix_api.services.areas import (
    centre_part,
    compared,
    indicator_value,
    left_out,
    ranks_of,
    resolved_from,
    told_as_left_out,
    with_substitutes,
)
from lix_api.services.names import indicator_caveats, localised
from lix_api.services.scoring import (
    ThemeWeights,
    area_score,
    match_theme,
    percentile,
    resolve_weights,
    switched_off,
    switched_off_note,
)
from lix_api.services.search import distinct_name, resolve_area, small_area_label
from lix_api.services.whole import card_of
from lix_api.store import Store


def explain_score(
    store: Store,
    ref: str,
    theme: str | None = None,
    preset: str | None = None,
    theme_weights: ThemeWeights | None = None,
    locale: str | None = None,
    indicator_weights: dict[str, float] | None = None,
    place: str | None = None,
) -> Explanation:
    """``locale`` names the area in the interface language where the pack has it. The area is the
    one that a profile of the same reference has (``whole.card_of``)."""
    code, named = resolve_area(store, ref, place, locale)
    name, themes, multipliers = resolve_weights(store, preset, theme_weights, indicator_weights)
    card = card_of(store, code, named, themes, multipliers)
    row, scores = card.row, card.scores

    if theme is not None:
        matched = match_theme(store, theme)
        if matched is None:
            raise LookupError(f"Unknown theme {theme!r}; themes: {', '.join(store.themes)}")
        theme = matched
    shares = card.shares(themes)
    gaps = left_out(store, card.parts, multipliers)
    ranks = ranks_of(store, row, card.ranked)
    contributions = []
    for t, spec in store.themes.items():
        if theme and t != theme:
            continue
        share, gave = shares.get(t, (0.0, None))
        score = scores.get(f"theme__{t}")
        indicators = with_substitutes(
            store,
            row,
            [
                indicator_value(store, row, ind.id, caveats=True)
                for ind in store.indicators.values()
                if ind.theme == t and ind.role in ("scored", "context")
            ],
        )
        contributions.append(
            Contribution(
                theme=t,
                label=spec.label,
                weight_share=round(share, 3),
                score=area_score(store, card.code, score),
                contribution=None if gave is None else round(gave, 1),
                **told_as_left_out(row, None if score is None else gaps.get(t)),
                indicators=compared(ranks, indicators),
            )  # fmt: skip
        )
    contributions.sort(key=lambda c: c.contribution or 0, reverse=True)

    # The sources behind this area's nation: an indicator lists every nation's files
    known = store.manifest["sources"]
    nation = row.get("nation")

    def covers(slug: str) -> bool:
        coverage = known.get(slug, {}).get("coverage")
        return not coverage or nation is None or nation in coverage

    used = {
        s
        for c in contributions
        for v in c.indicators
        for s in store.indicators[v.id].sources
        if covers(s)
    }
    # Only the caveats of indicators this area's nation has (an Irish area has no Ofsted)
    caveats = sorted(
        {indicator_caveats(store, store.indicators[v.id], locale)
         for c in contributions for v in c.indicators
         if store.indicators[v.id].caveats and v.role == "scored"
         and v.quality != "not_available"}
    )  # fmt: skip
    sources = [
        SourceRef(
            id=s,
            title=known[s]["title"],
            licence=known[s]["licence"],
            attribution=known[s]["attribution"],
            version=None if known[s].get("version") is None else str(known[s]["version"]),
            fetched_at=known[s].get("fetched_at"),
            period=known[s].get("period"),
            stale=bool(known[s].get("stale")),
            stale_reason=known[s].get("stale_reason")
            or ("older_than_cadence" if known[s].get("stale") else "none"),
        )
        for s in sorted(used)
        if s in known
    ]
    off = [
        t
        for t in switched_off(store, multipliers, [row["nation"]])
        if any(c.theme == t for c in contributions)
    ]
    neighbourhood = localised(row, "msoa_name", locale)
    return Explanation(
        level=card.level,
        code=card.code,
        centre_part=centre_part(store, code, card, named, locale),
        lsoa21cd=code,
        resolved_from=resolved_from(store, named, code, card, locale),
        name=distinct_name(
            store, "msoa", neighbourhood, row.get("lad_nm"), card.code, row.get("msoa_name")
        )
        if card.level == "msoa"
        else small_area_label(
            store,
            localised(row, "lsoa21nm", locale),
            row.get("lsoa21nm"),
            row.get("lad_nm"),
            code,
            None if row["msoa21cd"] == code else neighbourhood,
        ),
        preset=name,
        overall=area_score(store, card.code, scores.get("overall")),
        overall_percentile=percentile(scores.get("overall_pct")),
        percentile_within=None
        if scores.get("overall_pct") is None
        else scores.get("headline_within") or "all",
        overall_percentile_nation=percentile(scores.get("overall_pct_nation")),
        overall_percentile_urban_rural=percentile(scores.get("overall_pct_ruc_class")),
        contributions=contributions, caveats=caveats, sources=sources,
        note=switched_off_note(store, off),
    )  # fmt: skip
