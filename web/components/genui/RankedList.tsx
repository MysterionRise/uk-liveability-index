"use client";

import { useLocale, useTranslations } from "next-intl";
import { useId } from "react";

import { useLiveability } from "@/components/AppData";
import { AreaActions, AreaActionsRoom, useOpenArea } from "@/components/genui/AreaActions";
import { Conditions, Figures, NearMisses, figuresOf, inPart, isOther, isOver } from "@/components/genui/Conditions";
import { NotChecked } from "@/components/genui/NotChecked";
import { OneOrder } from "@/components/genui/OneOrder";
import { OverallExcludes } from "@/components/genui/OverallExcludes";
import { Card, EstimateMark, Muted, ValueWithUnit, formatValue } from "@/components/ui";
import { coversWords, rankBars, rowCouncil, tieAtTheCut, withCouncil, withoutOnTheList } from "@/lib/cards";
import type { RankResult, RankedArea } from "@/lib/contracts.gen";
import { useCoverageIn, useListJoiner } from "@/lib/copy";
import { useLabels, usePresetLabel } from "@/lib/labels";
import { nationOf, useLevelWords } from "@/lib/levels";
import { isOurs, useMeasureWords } from "@/lib/measures";
import { useNumbers } from "@/lib/rankings";
import type { Bbox } from "@/lib/state";

// Below this share of plausible weightings keeping it in the list, a result is a close call
const CLOSE_CALL = 0.6;

export function RankedList({ result }: { result: RankResult }) {
  const { update } = useLiveability();
  const openArea = useOpenArea();
  const id = useId();
  const t = useTranslations("Ranked");
  const tw = useTranslations("Weights");
  const locale = useLocale();
  // A list of whole countries: without a place, or by the name of one, which has its nations after it
  const countries = result.nations ?? [];
  const coverageIn = useCoverageIn(countries.length ? countries : undefined);
  const nationName = useTranslations("Nations");
  const inCountry = countries.join() === "E,W,S" ? t("inGreatBritain") : coverageIn;
  // A radius around a place, a named area, or the whole coverage, in the interface language
  const where =
    result.place && result.radius_km != null
      ? t("withinKm", { km: result.radius_km, place: result.place })
      : result.within && countries.length > 1
        ? `${inCountry} (${countries.map((n) => nationName(n as "E")).join(", ")})`
        : result.place || result.within
          ? t("inPlace", { place: result.place ?? result.within ?? "" })
          : t("inCoverage", { coverageIn });
  const count = result.results.length;
  const labels = useLabels();
  const presetName = usePresetLabel();
  const level = useLevelWords();
  // The tier's word in the results' nation ("data zones" in Edinburgh); a list that
  // spans nations just says "areas"
  const nations = new Set(result.results.map((r) => nationOf(r.code)));
  const tierWord =
    nations.size === 1
      ? level([...nations][0], result.level, count)
      : t("areas");
  // The Celtic titles lead with the tier ("Parthau data yng Nghaerdydd: y 5 gorau")
  const tier = locale.startsWith("en") ? tierWord : tierWord.charAt(0).toUpperCase() + tierWord.slice(1);
  // Nothing met the filters: a sentence, not a "Top 0" (#409)
  const titleKey = count === 0 ? "titleNone" : result.direction === "worst" ? "titleWorst" : "title";
  // Ranked by one measure (the quietest, the cheapest…) rather than the weighted overall
  const measure =
    result.sort_by && result.sort_by !== "overall" ? result.sort_by : null;
  const [measureKind, measureId] = measure
    ? measure.split(":", 2)
    : [null, null];
  const measureLabel = measure
    ? measureKind === "theme"
      ? labels.theme(measureId ?? "")
      : labels.indicator(measureId ?? "")
    : null;
  const bars = rankBars(result);
  const tie = tieAtTheCut(result);
  // "Yorkshire" is sixteen councils, and one of them only in part
  const join = useListJoiner();
  const covers = coversWords(result, t, join);
  const side = result.side;
  // "5 of 74 · Schools & childcare 60 or more": what the list was limited by, and how much of
  // the place is left; "5 matched" said neither (#356)
  const filters = result.filters ?? [];
  const words = useMeasureWords();
  // A result with conditions counts what meets each. One from before has none of that, and names
  // its filters under the title
  const conditions = filters.some((f) => f.met != null) ? filters : [];
  const shown = result.shown ?? [];
  const priced = shown.some((m) => m.measure === "indicator:house_price");
  // Under a limit that is finer than the print, a figure has the decimals to read as meeting it,
  // or as over it where the area is on the list for another reason
  const more = (r: RankedArea, of: string, value: number | null | undefined, unit = "") => {
    const limits = conditions.find((f) => f.measure === of);
    return value == null ? 0 : words.more({ measure: of, unit }, value, limits, isOver(limits, r));
  };
  const overall = (r: RankedArea) => r.overall?.toFixed(more(r, "overall", r.overall)) ?? "–";
  const rows = result.results.map((r) => ({ r, figures: figuresOf(shown, result.sort_by ?? "overall", r, filters) }));
  const hardest = filters.find((f) => f.measure === result.hardest);
  // "Flat" and "hilly": each limit as a condition of its own (#614)
  const apart = filters.filter((f) => result.contradictory?.includes(f.measure)).map((f) =>
    t("contradict", {
      one: words.condition({ ...f, at_most: null }),
      other: words.condition({ ...f, at_least: null }),
    }));
  // The areas that have no figure for a filter, or for the measure the list is ranked by. Of a
  // price and a rent of which one is enough, those that have neither, once
  const leftOut = [
    ...filters.filter((f) => !isOther(f, filters)).map((f): [string, number] => {
      const other = filters.find(({ measure }) => measure === f.or_else);
      return [[f, other].flatMap((of) => (of ? [words.name(of.measure, of.label)] : [])).join(`” ${t("or")} “`), f.missing];
    }),
    ...(measureLabel ? [[measureLabel, result.sort_missing ?? 0] as [string, number]] : []),
  ].filter(([, missing]) => missing > 0);
  // The measures that the scores of listed areas are without
  const without = withoutOnTheList(result.results);
  const matched = [
    filters.length > 0 || result.candidates !== result.total
      ? t("matchedOf", { count: result.candidates, total: result.total })
      : t("matched", { count: result.candidates }),
    ...(conditions.length ? (result.candidates > count ? [t("listed", { count })] : []) : filters.map(words.condition)),
  ].join(" · ");
  const subtitle = measureLabel
    ? t("rankedBy", { label: measureLabel, matched })
    : t("subtitle", { matched, preset: presetName(result.preset) });

  // The whole list stays outlined when one of its rows is shown, with the numbers of the rows
  const renumber = useNumbers(result.results);
  const onMap = (r: RankedArea) => ({
    highlighted: result.results.map(({ code }) => code),
    bbox: [r.centre.lon - 0.025, r.centre.lat - 0.015, r.centre.lon + 0.025, r.centre.lat + 0.015] as Bbox,
  });

  return (
    <Card
      testId="ranked-list"
      title={t(titleKey, { count, tier, where })}
      subtitle={subtitle}
    >
      {covers &&
        (covers.names ? (
          <details className="mb-1 text-xs text-[var(--text-secondary)]" data-testid="covers">
            <summary className="cursor-pointer">{covers.line}</summary>
            <p className="mt-1">{covers.names}</p>
            {covers.parts.map((p) => <p key={p} className="mt-1">{p}</p>)}
          </details>
        ) : (
          <div className="mb-1 text-xs text-[var(--text-secondary)]" data-testid="covers">
            <p>{covers.line}</p>
            {covers.parts.map((p) => <p key={p} className="mt-1">{p}</p>)}
          </div>
        ))}
      {conditions.length > 0 && <Conditions filters={conditions} total={result.total} />}
      {count === 0 && filters.length > 0 && (
        <p className="mb-1 text-xs text-[var(--text-secondary)]">
          {apart.length > 0 ? apart.join(" ") : t("none")}
          {hardest?.met != null &&
            ` ${t("hardest", { label: words.name(hardest.measure, hardest.label), count: hardest.met, total: result.total })}`}
        </p>
      )}
      {side && (
        <p className="mb-1 text-xs text-[var(--text-secondary)]">
          {side.why === "crime"
            ? t(`side.${side.of}`)
            : side.leaves_out?.length
              ? t("side.overall", { themes: join(side.leaves_out.map(labels.theme)) })
              : t("side.score")}
        </p>
      )}
      <OneOrder result={result} />
      <NotChecked entries={result.not_checked} />
      {count > 0 && <ol className="divide-y divide-[var(--border)]">
        {rows.map(({ r, figures }, i) => (
          <li key={r.code} className="relative py-1.5 hover:bg-[var(--hover)]">
            {/* All of the row shows the area on the map, but for the two buttons that lie on it.
                A figure whose unit is too long to stand beside the name goes under it */}
            <button
              className="flex w-full flex-wrap items-center gap-x-2 text-left after:absolute after:inset-0"
              aria-describedby={figures.length ? `${id}-${i} ${id}-${i}-figures` : `${id}-${i}`}
              onClick={() => {
                renumber();
                update((s) => ({
                  ...s,
                  map: { ...s.map, ...onMap(r), selected: r.level === "lsoa" ? r.code : s.map.selected },
                }));
              }}
            >
              <span className="w-6 shrink-0 text-xs tabular-nums text-[var(--text-muted)]">
                {r.rank}
              </span>
              {/* The name is never cut: the note goes under it where there is no room beside it */}
              <span className="flex min-w-0 grow basis-2/5 flex-wrap items-baseline gap-x-1.5">
                <span className="flex max-w-full items-baseline gap-0.5">
                  <span className="min-w-0 font-medium wrap-anywhere">{r.name}</span>
                  {without.some((w) => r.left_out?.[w.id]) && (
                    <span className="shrink-0" data-testid="without-mark">
                      {without.filter((w) => r.left_out?.[w.id]).map((w) => w.mark).join(" ")}
                    </span>
                  )}
                </span>
                {r.stability != null && r.stability < CLOSE_CALL && (
                  <span
                    className="relative z-1 shrink-0 rounded border border-[var(--border)] px-1 text-[10px] text-[var(--text-muted)]"
                    title={t("closeCallTitle", {
                      n: result.results.length,
                      pct: Math.round(r.stability * 100),
                    })}
                  >
                    {t("closeCall")}
                  </span>
                )}
              </span>
              <span className="ml-auto text-right">
                {measure ? (
                  <>
                    <span
                      className="block text-base font-semibold tabular-nums"
                      data-testid="sort-value"
                    >
                      {measureKind === "theme"
                        ? (r.sort_value?.toFixed(more(r, measure, r.sort_value)) ?? "–")
                        : r.sort_value != null && measureId
                          ? <ValueWithUnit small value={r.sort_value} id={measureId} unit={result.sort_unit ?? ""} more={more(r, measure, r.sort_value, result.sort_unit ?? "")} />
                          : "–"}
                      {r.estimated?.includes(measure) && <EstimateMark />}
                    </span>
                    {bars && (
                      <span className="ml-auto block h-1.5 w-14 rounded-r-[4px] bg-[var(--track)]">
                        <span
                          className="block h-1.5 rounded-r-[4px] bg-[var(--accent)]"
                          style={{ width: `${bars[i]}%` }}
                        />
                      </span>
                    )}
                    <span className="block text-[10px] tabular-nums text-[var(--text-muted)]">
                      {t("overallScore", {
                        score: overall(r),
                      })}
                    </span>
                  </>
                ) : (
                  <>
                    <span className="block text-base font-semibold tabular-nums">
                      {overall(r)}
                    </span>
                    <span className="block h-1.5 w-14 rounded-r-[4px] bg-[var(--track)]">
                      <span
                        className="block h-1.5 rounded-r-[4px] bg-[var(--accent)]"
                        style={{ width: `${bars?.[i] ?? 0}%` }}
                      />
                    </span>
                  </>
                )}
              </span>
            </button>
            <div className="flex flex-wrap items-center gap-x-2 pl-8 text-xs text-[var(--text-secondary)]">
              <span id={`${id}-${i}`} className="min-w-0 flex-auto">
                {rowCouncil(result.covers, r, t, join)}
                {r.median_price != null && !priced && (
                  <>
                    {" "}
                    <span className="whitespace-nowrap">
                      {`· ${t("typicalPrice", { price: formatValue(r.median_price, "£", locale) })}`}
                    </span>
                  </>
                )}
              </span>
              {/* As wide before "Save" is pressed as after it: a row that wraps then took the
                  button from under the finger */}
              <span className="relative ml-auto grid justify-items-end *:col-start-1 *:row-start-1">
                <AreaActionsRoom />
                <AreaActions
                  code={r.code}
                  name={r.name}
                  saveAs={withCouncil(r.name, r.local_authority)}
                  centre={r.centre}
                  onOpen={() => {
                    renumber();
                    openArea(r.code, onMap(r));
                  }}
                />
              </span>
            </div>
            {figures.length > 0 && <Figures id={`${id}-${i}-figures`} figures={figures} filters={filters} area={r} />}
          </li>
        ))}
      </ol>}
      {(result.near_misses ?? []).length > 0 && <NearMisses areas={result.near_misses!} filters={filters} />}
      {without.map((w) => (
        <p key={w.id} className="mt-2 text-xs text-[var(--text-secondary)]" data-testid="without">
          {t(w.least < 100 ? "withoutPart" : "without", {
            mark: w.mark,
            measure: labels.indicator(w.id),
            share: w.least < w.most ? `${w.least}–${w.most}%` : `${w.most}%`,
          })}
        </p>
      ))}
      {leftOut.map(([label, missing]) => (
        <p key={label} className="mt-2 text-xs text-[var(--text-secondary)]" data-testid="left-out">
          {t("missing", { count: missing, label })}
        </p>
      ))}
      {count > 0 && <OverallExcludes excludes={result.overall_excludes} />}
      {tie && (
        <p className="mt-2 text-xs text-[var(--text-secondary)]" data-testid="tie-note">
          {t("tie", tie)}
        </p>
      )}
      {(count > 0 || filters.some(isOurs)) && <Muted>
        {[
          count > 0 && t("note"),
          filters.some(isOurs) && t("ourChoiceNote"),
          filters.some((f) => result.results.some((r) => inPart(f.measure, r))) && t("partsNote"),
        ].filter(Boolean).join(" ")}
        {result.results.some(
          (r) => r.stability != null && r.stability < CLOSE_CALL,
        ) && ` ${t("closeCallNote")}`}
      </Muted>}
    </Card>
  );
}
