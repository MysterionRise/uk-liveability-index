"use client";

import { useLocale, useTranslations } from "next-intl";
import { Fragment, useMemo, useState } from "react";

import { useData, useLiveability } from "@/components/AppData";
import type { Searched } from "@/components/PanelContext";
import { useSavedAreas } from "@/components/SavedAreas";
import { useCoverageIn, useCoverageOf, useListJoiner, useOfNeighbourhoods } from "@/lib/copy";
import { useOpenArea } from "@/components/genui/AreaActions";
import { LeftOut } from "@/components/genui/LeftOut";
import { Band, Card, Muted, ScoreBar, TWO_FIGURES, ValueWithUnit, formatValue, useQualityNote } from "@/components/ui";
import { comparesWithinNation } from "@/lib/cards";
import { boxOf } from "@/lib/areas";
import type { AreaProfile, IndicatorValue, OpenedFor, ResolvedFrom, ThemeScore } from "@/lib/contracts.gen";
import { headlineWithin } from "@/lib/data";
import { useLabels, usePresetLabel } from "@/lib/labels";
import { hoverWording, layerReading } from "@/lib/layerWording";
import { capitalise, useLevelWords } from "@/lib/levels";
import { bandOf } from "@/lib/scoring";
import { type Bbox, bboxOf, effectiveWeights } from "@/lib/state";
import { encodeHash } from "@/lib/urlState";
import { extremes, weightingOf, wholeOf } from "@/lib/whole";

/** What a button in the card's title row looks like: a pin, a star, a link, and the tick a
 * copied link gets. The button's name is beside it for a screen reader, and its tooltip. */
const ICONS = {
  pin: "M8 14.5S3 9.6 3 6.4a5 5 0 0 1 10 0c0 3.2-5 8.1-5 8.1ZM8 8.1a1.8 1.8 0 1 0 0-3.6 1.8 1.8 0 0 0 0 3.6Z",
  star: "m8 1.8 1.9 3.9 4.3.6-3.1 3 .7 4.3L8 11.6l-3.8 2 .7-4.3-3.1-3 4.3-.6Z",
  link: "M6.7 9.3a2.7 2.7 0 0 0 3.8 0l2.3-2.3A2.7 2.7 0 0 0 9 3.2l-.9.9M9.3 6.7a2.7 2.7 0 0 0-3.8 0L3.2 9A2.7 2.7 0 0 0 7 12.8l.9-.9",
  tick: "m3 8.5 3.2 3.2L13 4.8",
};

export function Icon({ of, filled }: { of: keyof typeof ICONS; filled?: boolean }) {
  return (
    <svg viewBox="0 0 16 16" className="h-4 w-4" aria-hidden fill={filled ? "currentColor" : "none"} stroke="currentColor" strokeWidth={1.4} strokeLinecap="round" strokeLinejoin="round">
      <path d={ICONS[of]} />
    </svg>
  );
}

/** Whether a place that was asked for, "Portslade-by-Sea, Brighton and Hove", has the name of its
 * neighbourhood, "Portslade by Sea". */
function hasNameOf(place: string, neighbourhood: string): boolean {
  const plain = (text: string) => `${text.toLowerCase().replace(/[^\p{L}\p{N},]+/gu, " ")},`;
  return plain(place).startsWith(plain(neighbourhood));
}

const ICON_BUTTON = "btn grid h-8 w-8 place-items-center !p-0";

function Facts({ items }: { items: IndicatorValue[] }) {
  const locale = useLocale();
  const qualityNote = useQualityNote();
  const labels = useLabels();
  const tq = useTranslations("Quality");
  return (
    <dl className="grid grid-cols-2 gap-x-3 gap-y-1">
      {items.map((f) => (
        <div key={f.id} className="min-w-0">
          <dt
            className="truncate text-xs text-[var(--text-muted)]"
            title={
              f.stands_in_for
                ? `${labels.indicator(f.id)} (${tq("standsInFor", { label: labels.indicator(f.stands_in_for) })})`
                : labels.indicator(f.id)
            }
          >
            {labels.indicator(f.id)}
            {f.stands_in_for && (
              <span className="text-[10px]">
                {" "}· {tq("standsInFor", { label: labels.indicator(f.stands_in_for) })}
              </span>
            )}
          </dt>
          <dd className="text-sm tabular-nums">
            <ValueWithUnit value={f.value} id={f.id} unit={f.unit} />
            {qualityNote(f.quality) && (
              <span className="text-xs text-[var(--text-muted)]">
                {" "}({qualityNote(f.quality)})
              </span>
            )}
          </dd>
        </div>
      ))}
    </dl>
  );
}

/** A measure that the area does best or worst in. Over it, how the area compares there, in the
 * words of the map's tooltip on that layer: the percentile is by what the page compares with, and
 * a measure that the nations take each their own way stays within the area's nation (#579). */
function Standing({ measure, nation, nationOf, coverageOf, whole }: { measure: IndicatorValue; nation: string; nationOf: string; coverageOf: string; whole: boolean }) {
  const { state } = useLiveability();
  const { manifest } = useData();
  const t = useTranslations("Map");
  const label = useLabels().indicator(measure.id);
  const active = manifest?.geography?.active ?? [];
  const covered = active.filter((n) => manifest?.indicators.find((i) => i.id === measure.id)?.coverage?.includes(n));
  const limited = covered.length > 0 && covered.length < active.length;
  const coverageIn = useCoverageIn(limited ? covered : undefined);
  const ofNeighbourhoods = useOfNeighbourhoods();
  const base = state.compare_within;
  const among = base === "uk" ? "" : (`_${base}` as const);
  const middle = measure[`percentile${among}`];
  if (middle == null) return <div>{label}</div>;
  // Where many areas are level, the share that is behind, and not the middle of them (#680)
  const place = { behind: measure[`better_than${among}`] ?? middle, level: measure[`level_with${among}`] ?? 0 };
  const { key, pct, level, ownNation } = hoverWording(layerReading(manifest, `indicator:${measure.id}`), place, base, {
    ownHeadline: headlineWithin(manifest)[nation] === "nation",
    limited,
    of: whole ? "neighbourhood" : "small area",
  });
  const of = ownNation ? nationOf : whole && limited ? ofNeighbourhoods(coverageIn) : coverageOf;
  const text = t(key, { name: label, pct, coverageIn, of });
  return <div title={level ? t("levelWith", { text, pct: level }) : text}>{label}</div>;
}

/** Copies a link that opens this area in the current view: made from the state, whatever the
 * address happens to hold (#371). */
function CopyLink({ code, openedFor }: { code: string; openedFor: OpenedFor | null }) {
  const { state } = useLiveability();
  const t = useTranslations("Profile");
  const [copied, setCopied] = useState(false);
  const label = copied ? t("linkCopied") : t("copyLink");
  return (
    <>
    <button
      className={ICON_BUTTON}
      title={label}
      onClick={async () => {
        const url = new URL(window.location.href);
        url.hash = encodeHash({ ...state, map: { ...state.map, selected: code, selected_for: openedFor } });
        try {
          await navigator.clipboard.writeText(url.toString());
          setCopied(true);
          setTimeout(() => setCopied(false), 2000);
        } catch {
          window.prompt(t("copyPrompt"), url.toString());
        }
      }}
    >
      <Icon of={copied ? "tick" : "link"} />
      <span className="sr-only">{label}</span>
    </button>
    <span className="sr-only" role="status">{copied ? label : ""}</span>
    </>
  );
}

export function AreaProfileCard({
  profile,
  opened,
  searched,
}: {
  profile: AreaProfile;
  /** The code of the area whose card was opened, when that is a council: the card's buttons are
   * about it, and its figures about one small area of it (#405) */
  opened?: string | null;
  /** What the search box was asked for, when it is not this area by name */
  searched?: Searched | null;
}) {
  const { state, update } = useLiveability();
  const { toggle } = useSavedAreas();
  const openArea = useOpenArea();
  const { manifest, scores } = useData();
  const locale = useLocale();
  const t = useTranslations("Profile");
  const ta = useTranslations("Actions");
  const tc = useTranslations("Comparison");
  const tb = useTranslations("Band");
  const join = useListJoiner();
  const tw = useTranslations("Weights");
  const tn = useTranslations("Nations");
  // The card's benchmark follows "compare against": within the nation or within the
  // urban/rural class when either is chosen, and within the nation by default where the
  // nation's headline compares within itself
  const withinNation = comparesWithinNation(state.compare_within, profile, manifest);
  const withinUrbanRural = state.compare_within === "urban_rural";
  const nationName = tn(profile.nation as "E" | "W" | "S" | "N" | "I");
  const td = useTranslations("Demo");
  // A town, a suburb and a neighbourhood have a card of all of it (#256), a postcode and a click
  // on a small area one of that small area. A card in the chat from before is of a small area too,
  // and its API gave no level
  const ofAll = profile.level === "msoa" && profile.code ? profile.code : null;
  // "of Ireland"; on the demo "of the demo's areas in Ireland", which is what it is among; and "of
  // neighbourhoods in Ireland", where it is one of them: a small area's is among the small areas
  const nationIn = tn(`in_${profile.nation}` as "in_E" | "in_W" | "in_S" | "in_N" | "in_I");
  const ofNeighbourhoods = useOfNeighbourhoods();
  const nationOf = ofAll
    ? ofNeighbourhoods(nationIn)
    : manifest?.demo
      ? td("ofAreasIn", { coverageIn: nationIn })
      : tn(`of_${profile.nation}` as "of_E" | "of_W" | "of_S" | "of_N" | "of_I");
  // "of the UK and Ireland", "in the UK and Ireland": what the build's percentiles span
  const allOf = useCoverageOf();
  const coverageIn = useCoverageIn();
  const coverageOf = ofAll ? ofNeighbourhoods() : allOf;
  // The second marker on the theme bars: the middle of what the card compares against. The
  // API gives none for the areas of one urban/rural class, and the whole build's under that
  // choice was named for a base the card does not use (#357): there the marker is left out
  const median = withinUrbanRural
    ? null
    : withinNation
      ? t("nationMedian", { nation: nationName })
      : t("ukMedian", { in: coverageIn });
  // Themes this nation declares it cannot score (shown as limited data)
  const gaps = new Set(manifest?.geography?.nations?.[profile.nation]?.theme_gaps ?? []);
  const labels = useLabels();
  const level = useLevelWords();
  // "Sàbhailteachd agus Coimhearsnachd agus sunnd" are two: commas where a name has the "and"
  // of its language in it
  const names = (themes: string[]) => {
    const words = themes.map(labels.theme);
    return words.some((name) => / (a|ac|agus) /.test(name)) ? words.join(", ") : join(words);
  };
  const presetName = usePresetLabel();
  // The API's caveats are sentences in the language the page had when it asked. For a card that
  // is older than the page's language there is the catalogue's line; of themes left out that
  // line says "one theme", and Ireland has two (#412), so the card names them itself
  const [askedIn] = useState(locale);
  const caveat = (text: string, code: string | undefined) => {
    // With commas alone, as the API has it: in three languages the names have an "and" of their own
    if (code === "theme_gap" && gaps.size) return t("themeGap", { themes: [...gaps].map(labels.theme).join(", ") });
    return (locale === askedIn && text) || labels.flag(code ?? text, text);
  };
  // Not on every move of the map, which changes the rest of the state
  const { preset, theme_weights, indicator_weights } = state;
  const whole = useMemo(
    () => wholeOf(profile, { preset, theme_weights, indicator_weights }, manifest, scores),
    [profile, preset, theme_weights, indicator_weights, manifest, scores],
  );
  // An API from before these two fields has none to give
  const asked = profile.resolved_from as
    | (Omit<ResolvedFrom, "median_price"> & { median_price?: number | null; asked_for?: string | null })
    | null
    | undefined;
  // What a small area's card is one small area of. The title is the neighbourhood's and the
  // figures are this small area's, so every such card says so and gives the neighbourhood's own
  // score, which is the figure a ranking or a comparison shows for it (#228, #404)
  const own = asked?.kind === (profile.neighbourhood ? "msoa" : "lad") ? asked : null;
  // Donegal is an electoral division in Donegal, and City of London a neighbourhood in City of
  // London: there the name has its level beside it (#600)
  const named = (kind: ResolvedFrom["kind"], name: string) =>
    name === profile.neighbourhood && name === profile.local_authority && (kind === "msoa" || kind === "lad")
      ? `${name} (${level(profile.nation, kind)})`
      : name;
  const around = { name: own?.name ?? whole.name, overall: own?.overall ?? whole.overall };
  // A card that something else was asked for (a council, a town, a postcode district) names
  // that first. In the Area tab the page knows what that was, not the API, which was asked for
  // the small area by its code (#353)
  const found = !asked && searched && !searched.within ? searched.name : null;
  const town = asked?.asked_for ?? found;
  const other =
    asked && !own
      ? { name: named(asked.kind, asked.name), overall: asked.overall }
      : town && !hasNameOf(town, around.name)
        ? { name: town, overall: null }
        : null;
  const neighbourhood = named("msoa", around.name);
  const partOf = other ?? { ...around, name: neighbourhood };
  // A neighbourhood that is no larger than this small area: there is no whole to tell it from. One
  // in Belfast that has no name is a part of Belfast all the same
  const all = Boolean(profile.neighbourhood) && profile.neighbourhood_parts === 1;
  const price = asked?.median_price != null &&
    t("oneSmallAreaPrice", { name: named(asked.kind, asked.name), price: formatValue(asked.median_price, "£", locale) });
  const ofCity = asked?.kind === "lad" ? asked : null;
  const lines = ofAll ? [
    // The place that was asked for, where its neighbourhood has another name: Newport's card is
    // headed by Fishguard. The API knows both names in every language, and whether the place's
    // centre is in there
    asked?.kind === "place" && t("neighbourhoodWith", { name: asked.name }),
    // York is the council wherever its name is asked for: the card of the neighbourhood at its
    // centre has the council's own scores as well (#653)
    ofCity && profile.centre_part?.place && t("neighbourhoodWith", { name: profile.centre_part.place.name }),
    ofCity?.overall != null && t("asAWhole", { name: named("lad", ofCity.name), overall: ofCity.overall.toFixed(0) }),
    price,
  ] : [
    all && !other ? null : partOf.overall == null
      ? t("partOf", { name: partOf.name })
      : // The digits a ranking and a comparison print for it
        t("oneSmallArea", { name: partOf.name, overall: partOf.overall.toFixed(0) }),
    other && !all && around.overall != null && t("asAWhole", { name: neighbourhood, overall: around.overall.toFixed(0) }),
    // The small area's own price is among the facts below; a list and a comparison give the
    // larger place's (#284)
    price,
    searched?.within && t("smallAreaWith", { name: searched.name }),
  ];
  const line = lines.filter(Boolean).join(" ");
  // The one press from all of a neighbourhood to the small area that has the centre of the place, or
  // that is nearest to the middle of the neighbourhood, and back. None where that is all of it
  const centre = ofAll ? profile.centre_part : null;
  const closer = centre && { part: centre.name, overall: centre.overall?.toFixed(0) ?? "none" };
  const way = centre && closer
    ? {
        code: centre.code,
        says: centre.place ? t("lookCloser", { ...closer, name: centre.place.name }) : t("lookCloserMiddle", closer),
      }
    : profile.level === "lsoa" && !all && profile.neighbourhood && profile.msoa21cd && profile.msoa21cd !== profile.lsoa21cd
      ? { code: profile.msoa21cd, says: t("wholeOf", { name: neighbourhood }) }
      : null;
  // The percentile of the area, and of a theme, against what the card compares with
  const rankOf = withinNation
    ? { overall: profile.overall_percentile_nation, theme: (th: ThemeScore) => th.percentile_nation }
    : withinUrbanRural
      ? { overall: profile.overall_percentile_urban_rural, theme: (th: ThemeScore) => th.percentile_urban_rural }
      : { overall: profile.overall_percentile, theme: (th: ThemeScore) => th.percentile };
  // A theme far out is named in words: 65 and "Above average" stood over a Safety of 0 (#404)
  const { best, lowest } = extremes(
    profile.themes,
    rankOf.theme,
    manifest ? effectiveWeights(manifest, { ...state, ...weightingOf(profile, state) }).themes : {},
  );
  // The bars are scores and these are ranks: Environment can be among the lowest at 56 with
  // Community at 23 and not named, since most areas do well on the one and badly on the other.
  // So the sentence says what it compares with
  const compared = [best.length && t("amongBest", { themes: names(best) }), lowest.length && t("amongLowest", { themes: names(lowest) })]
    .filter(Boolean)
    .join("; ");
  // Without a separate neighbourhood (a nation whose small areas are their own mid
  // tier) the area itself heads the card beside its council
  const title = `${profile.neighbourhood ?? profile.lsoa_name}, ${profile.local_authority}`;
  // The English name beside a Welsh or Gaelic one, so a place stays recognisable
  const english = [profile.neighbourhood_en, profile.local_authority_en]
    .filter(Boolean)
    .join(", ");
  // What it does best and worst in, among the areas that the card compares with. A card from before
  // the API gave the other two bases has the default's alone
  const among = (state.compare_within !== "uk" && profile.compared_within?.[state.compare_within]) || profile;
  // The larger place that was asked for has figures of its own, theme by theme: they stand
  // beside the small area's, which had been read as the place's (#256)
  const beside = asked?.overall != null && Object.keys(asked.themes ?? {}).length > 0 ? asked : null;
  // What the buttons act on: the area that the figures are of, and of a council that was opened,
  // the council
  const figuresOf = ofAll ?? profile.lsoa21cd;
  const subject =
    opened && opened !== figuresOf
      ? { code: opened, name: asked?.kind === "lad" ? asked.name : title, wider: true }
      : { code: figuresOf, name: title, wider: false };
  const saved = state.shortlist.some((i) => i.code === subject.code);
  const saveLabel = subject.wider
    ? ta(saved ? "savedNamed" : "saveNamed", { name: subject.name })
    : t(saved ? "inShortlist" : "addToShortlist");
  // The Area tab then has the small area of this card, and so has whoever gets the link
  const openedFor = ofAll && centre?.place ? { code: ofAll, place: centre.place.id } : null;
  const show = (selected: string, bbox: Bbox | null) =>
    update((s) => ({ ...s, map: { ...s.map, selected, selected_for: ofAll ? openedFor : s.map.selected_for, bbox } }));

  return (
    <Card
      testId="area-profile"
      title={title}
      subtitle={`${english ? `${english} · ` : ""}${
        ofAll
          ? t("subtitleWhole", { level: capitalise(level(profile.nation, "msoa")), ruc: profile.urban_rural_label ?? profile.urban_rural, population: profile.population })
          : profile.neighbourhood
          ? t("subtitle", { area: profile.lsoa_name, ruc: profile.urban_rural_label ?? profile.urban_rural, population: profile.population })
          : t("subtitleOwnTier", { ruc: profile.urban_rural_label ?? profile.urban_rural, population: profile.population })
      }`}
      actions={
        <>
          <button
            className={ICON_BUTTON}
            title={t("showOnMap")}
            onClick={() => {
              const part = bboxOf(profile.bbox);
              if (!subject.wider) return show(subject.code, part);
              // The card has the small area's box alone, which will do where no other is found
              void boxOf(subject.code).catch(() => null).then((box) =>
                // Another area may have been opened by then
                update((s) => (s.map.selected === subject.code ? { ...s, map: { ...s.map, bbox: box ?? part } } : s)),
              );
            }}
          >
            <Icon of="pin" />
            <span className="sr-only">{t("showOnMap")}</span>
          </button>
          {/* It takes the area out again too, so it never goes out of use under the focus */}
          <button
            className={ICON_BUTTON}
            title={saveLabel}
            onClick={() => toggle({ code: subject.code, name: subject.name, centre: profile.centre })}
          >
            <Icon of="star" filled={saved} />
            <span className="sr-only">{saveLabel}</span>
          </button>
          <CopyLink code={subject.code} openedFor={openedFor} />
        </>
      }
    >
      {/* On a low screen the band is beside the score: under the words it was behind the chat's box (#278) */}
      <div className="turned:flex turned:flex-wrap turned:items-center turned:gap-x-4">
        <div className="flex flex-wrap items-baseline gap-2">
          <span className="text-3xl font-semibold tabular-nums" data-testid="overall">
            {profile.overall?.toFixed(0) ?? "–"}
          </span>
          <span className="text-xs text-[var(--text-muted)]">
            {t("overallOf100", { preset: presetName(profile.preset) })}
          </span>
        </div>
        {line && (
          <p className="mt-1 text-xs text-[var(--text-muted)] turned:order-1 turned:w-full" data-testid="resolved-from">
            {line}
          </p>
        )}
        <div className="mt-1 turned:mt-0">
          <Band
            percentile={rankOf.overall}
            coverageOf={coverageOf}
            nationOf={withinNation ? nationOf : undefined}
            urbanRural={withinUrbanRural}
          />
        </div>
      </div>
      {rankOf.overall != null && compared && (
        <p className="mt-1 text-xs text-[var(--text-secondary)]" data-testid="extremes">
          {t("bandOverall", { band: tb(String(bandOf(rankOf.overall)) as "1") })}{" "}
          {withinNation
            ? t("comparedNation", { nationIn, parts: compared })
            : t(withinUrbanRural ? "comparedUrbanRural" : "comparedAll", { parts: compared })}
        </p>
      )}
      {/* The demo's percentiles are among its own six cities, the range is the full
          build's: side by side they contradicted each other ("34%", "60–81%") */}
      {!withinNation &&
        !withinUrbanRural &&
        !manifest?.demo &&
        profile.overall_percentile_range &&
        profile.overall_percentile_range[0] !== profile.overall_percentile_range[1] && (
          <p
            className="mt-1 text-xs text-[var(--text-muted)]"
            data-testid="percentile-range"
            title={t("rangeTitle")}
          >
            {t("range", {
              lo: profile.overall_percentile_range[0],
              hi: profile.overall_percentile_range[1],
              of: coverageOf,
            })}
          </p>
        )}

      {way && (
        <button
          className="mt-1 min-h-6 text-left text-xs text-[var(--text-primary)] underline underline-offset-2 pointer-coarse:min-h-11"
          data-testid="other-level"
          onClick={() => openArea(way.code, {})}
        >
          {way.says}
        </button>
      )}

      <div className="mt-3" data-testid="theme-bars">
        {beside && (
          <div data-testid="part-and-whole">
            <div className={`${TWO_FIGURES} !items-end pb-1 text-[10px] text-[var(--text-muted)]`}>
              <span className="col-span-2">
                {ofAll
                  ? t("neighbourhoodAndWhole", { part: neighbourhood, whole: named(beside.kind, beside.name) })
                  : t("partAndWhole", { part: profile.lsoa_name, whole: named(beside.kind, beside.name) })}
              </span>
              <span className="text-right">{t("part")}</span>
              <span className="text-right">{t("whole")}</span>
            </div>
            <ScoreBar label={tc("overall")} score={profile.overall} whole={beside.overall} />
          </div>
        )}
        {profile.themes.map((th) => (
          <Fragment key={th.theme}>
          <ScoreBar
            label={labels.theme(th.theme)}
            score={th.score}
            whole={beside ? (beside.themes?.[th.theme] ?? null) : undefined}
            theme={th.theme}
            hint={
              withinNation
                ? th.percentile_nation != null
                  ? t("betterThanNation", { pct: th.percentile_nation, nationOf })
                  : undefined
                : withinUrbanRural
                  ? th.percentile_urban_rural != null
                    ? t("betterThanUrbanRural", { pct: th.percentile_urban_rural })
                    : undefined
                  : th.percentile != null
                    ? t("betterThan", { pct: th.percentile, of: coverageOf })
                    : undefined
            }
            marks={[
              {
                value: th.local_median,
                kind: "local",
                label: t("localMedian", { area: profile.local_authority }),
              },
              ...(median ? [{ value: withinNation ? th.nation_median : th.country_median, kind: "england" as const, label: median }] : []),
            ]}
          />
          {th.score == null && gaps.has(th.theme) && (
            <p className="mb-1 text-[10px] text-[var(--text-muted)]">{t("limitedData")}</p>
          )}
          <LeftOut measures={th.left_out} inPart={th.left_out_in_part} />
          </Fragment>
        ))}
        <p className="mt-1 flex gap-3 text-[10px] text-[var(--text-muted)]">
          <span className="inline-flex items-center gap-1">
            <span
              className="inline-block h-2.5 w-[2px] bg-[var(--text-primary)]"
              aria-hidden
            />{" "}
            {t("localMedian", { area: profile.local_authority })}
          </span>
          {median && (
            <span className="inline-flex items-center gap-1">
              <span
                className="inline-block h-2.5 w-px bg-[var(--text-muted)]"
                aria-hidden
              />{" "}
              {median}
            </span>
          )}
        </p>
      </div>

      {/* The measures it does best and worst in among other areas. An area can have none on one
          side of the middle: that side is left out, for a heading alone says that something is
          missing (#566) */}
      <div className="mt-3 grid grid-cols-2 gap-3 text-xs empty:hidden">
        {([["strengths", among.strengths], ["weakerSpots", among.weaknesses]] as const).map(
          ([side, measures]) =>
            measures.length > 0 && (
              <div key={side}>
                <div className="mb-1 font-medium text-[var(--text-secondary)]">{t(side)}</div>
                {measures.map((s) => (
                  <Standing key={s.id} measure={s} nation={profile.nation} nationOf={nationOf} coverageOf={coverageOf} whole={ofAll !== null} />
                ))}
              </div>
            ),
        )}
      </div>

      <div className="mt-3 border-t border-[var(--border)] pt-2">
        <Facts items={profile.key_facts} />
      </div>

      {profile.flags && profile.flags.length > 0 && (
        <ul className="mt-2 list-disc pl-4 text-xs text-[var(--text-secondary)]">
          {profile.flags.map((f, i) => (
            <li key={f}>{caveat(f, profile.flag_codes?.[i])}</li>
          ))}
        </ul>
      )}

      <Muted>{t("note")}</Muted>
    </Card>
  );
}
