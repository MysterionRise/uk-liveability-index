"use client";

import { useLocale, useTranslations } from "next-intl";
import { useEffect, useId } from "react";

import { useLiveability } from "@/components/AppData";
import { AreaActions, AreaActionsRoom, useOpenArea } from "@/components/genui/AreaActions";
import { NotChecked } from "@/components/genui/NotChecked";
import { OverallExcludes } from "@/components/genui/OverallExcludes";
import { Card, Muted, ValueWithUnit, formatValue } from "@/components/ui";
import { coversWords, rankBars, rowCouncil, tieAtTheCut, withCouncil, withoutOnTheList } from "@/lib/cards";
import type { RankFilter, RankResult, RankedArea } from "@/lib/contracts.gen";
import { useCoverageIn, useListJoiner } from "@/lib/copy";
import { unitSuffix } from "@/lib/format";
import { useLabels, usePresetLabel } from "@/lib/labels";
import { nationOf, useLevelWords } from "@/lib/levels";
import { noteRanking } from "@/lib/rankings";
import type { Bbox } from "@/lib/state";

// Below this share of plausible weightings keeping it in the list, a result is a close call
const CLOSE_CALL = 0.6;

/** What a ranking was limited by, in the interface language: "Typical house price £300,000 or
 * less", "Schools & childcare 60 or more", "rural areas only". The words come from the
 * measure and the limit alone, so one that the page has never seen reads as well. */
function useFilterWords(): { name: (f: RankFilter) => string; limit: (f: RankFilter) => string } {
  const t = useTranslations("Ranked");
  const labels = useLabels();
  const locale = useLocale();
  const name = (f: RankFilter) => {
    const [kind, id] = f.measure.split(":", 2);
    if (kind === "theme") return labels.theme(id);
    return kind === "indicator" ? labels.indicator(id) : f.label;
  };
  const figure = (f: RankFilter, value: number) => {
    const [kind, id] = f.measure.split(":", 2);
    if (kind === "theme") return value.toLocaleString(locale);
    const suffix = unitSuffix(f.unit, labels.unit(id));
    return `${formatValue(value, f.unit, locale)}${suffix ? ` ${suffix}` : ""}`;
  };
  const limit = (f: RankFilter) => {
    if (f.measure === "urban_share") return t(f.at_least != null ? "urbanOnly" : "ruralOnly");
    return [
      f.at_least != null && t("atLeast", { label: name(f), value: figure(f, f.at_least) }),
      f.at_most != null && t("atMost", { label: name(f), value: figure(f, f.at_most) }),
    ].filter(Boolean).join(" · ");
  };
  return { name, limit };
}

export function RankedList({ result }: { result: RankResult }) {
  const { update } = useLiveability();
  const openArea = useOpenArea();
  const id = useId();
  const t = useTranslations("Ranked");
  const tw = useTranslations("Weights");
  const locale = useLocale();
  const coverageIn = useCoverageIn();
  // A radius around a place, a named area, or the whole coverage, in the interface language
  const where =
    result.place && result.radius_km != null
      ? t("withinKm", { km: result.radius_km, place: result.place })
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
  // "5 of 74 · Schools & childcare 60 or more": what the list was limited by, and how much of
  // the place is left; "5 matched" said neither (#356)
  const filters = result.filters ?? [];
  const words = useFilterWords();
  // The areas that have no figure for a filter, or for the measure the list is ranked by
  const leftOut = [
    ...filters.map((f): [string, number] => [words.name(f), f.missing]),
    ...(measureLabel ? [[measureLabel, result.sort_missing ?? 0] as [string, number]] : []),
  ].filter(([, missing]) => missing > 0);
  // The measures that the scores of listed areas are without
  const without = withoutOnTheList(result.results);
  const matched = [
    filters.length > 0 || result.candidates !== result.total
      ? t("matchedOf", { count: result.candidates, total: result.total })
      : t("matched", { count: result.candidates }),
    ...filters.map(words.limit),
  ].join(" · ");
  const subtitle = measureLabel
    ? t("rankedBy", { label: measureLabel, matched })
    : t("subtitle", { matched, preset: presetName(result.preset) });

  // The whole list stays outlined when one of its rows is shown, with the numbers of the rows
  useEffect(() => noteRanking(result.results), [result]);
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
      {count === 0 && filters.length > 0 && <p className="text-xs text-[var(--text-secondary)]">{t("none")}</p>}
      <NotChecked entries={result.not_checked} />
      {count > 0 && <ol className="divide-y divide-[var(--border)]">
        {result.results.map((r, i) => (
          <li key={r.code} className="relative py-1.5 hover:bg-[var(--hover)]">
            {/* All of the row shows the area on the map, but for the two buttons that lie on it */}
            <button
              className="grid w-full grid-cols-[1.5rem_1fr_auto] items-center gap-2 text-left after:absolute after:inset-0"
              aria-describedby={`${id}-${i}`}
              onClick={() =>
                update((s) => ({
                  ...s,
                  map: { ...s.map, ...onMap(r), selected: r.level === "lsoa" ? r.code : s.map.selected },
                }))
              }
            >
              <span className="text-xs tabular-nums text-[var(--text-muted)]">
                {r.rank}
              </span>
              {/* The name is never cut: the note goes under it where there is no room beside it */}
              <span className="flex min-w-0 flex-wrap items-baseline gap-x-1.5">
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
              <span className="text-right">
                {measure ? (
                  <>
                    <span
                      className="block text-base font-semibold tabular-nums"
                      data-testid="sort-value"
                    >
                      {measureKind === "theme"
                        ? (r.sort_value?.toFixed(0) ?? "–")
                        : r.sort_value != null && measureId
                          ? <ValueWithUnit value={r.sort_value} id={measureId} unit={result.sort_unit ?? ""} />
                          : "–"}
                    </span>
                    {bars && (
                      <span className="block h-1.5 w-14 rounded-r-[4px] bg-[var(--track)]">
                        <span
                          className="block h-1.5 rounded-r-[4px] bg-[var(--accent)]"
                          style={{ width: `${bars[i]}%` }}
                        />
                      </span>
                    )}
                    <span className="block text-[10px] tabular-nums text-[var(--text-muted)]">
                      {t("overallScore", {
                        score: r.overall?.toFixed(0) ?? "–",
                      })}
                    </span>
                  </>
                ) : (
                  <>
                    <span className="block text-base font-semibold tabular-nums">
                      {r.overall?.toFixed(0) ?? "–"}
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
                {r.median_price != null && (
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
                  onOpen={() => openArea(r.code, onMap(r))}
                />
              </span>
            </div>
          </li>
        ))}
      </ol>}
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
      {count > 0 && <Muted>
        {t("note")}
        {result.results.some(
          (r) => r.stability != null && r.stability < CLOSE_CALL,
        ) && ` ${t("closeCallNote")}`}
      </Muted>}
    </Card>
  );
}
