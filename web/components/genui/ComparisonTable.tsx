"use client";

import { useLocale, useTranslations } from "next-intl";
import { useId, useState } from "react";
import { flushSync } from "react-dom";

import { useData } from "@/components/AppData";
import { NotChecked } from "@/components/genui/NotChecked";
import { useSourcesLine } from "@/components/genui/OneOrder";
import { OverallExcludes } from "@/components/genui/OverallExcludes";
import { Card, Chevron, EstimateMark, Muted, ValueWithUnit, formatValue } from "@/components/ui";
import { acrossNations, leftOutOf } from "@/lib/cards";
import { useComparedRows } from "@/lib/comparedRows";
import type { Comparison } from "@/lib/contracts.gen";
import { useLabels, usePresetLabel } from "@/lib/labels";
import { nationOf, useLevelWords } from "@/lib/levels";
import { useMeasureWords } from "@/lib/measures";
import { themeVar } from "@/lib/palette";
import { yearsOf } from "@/lib/period";

const score = (v: number | null | undefined) => v?.toFixed(0) ?? "–";
const figure = (area: Comparison["areas"][number], id: string) => (area.indicators as Record<string, number | null>)[id];

export function ComparisonTable({ comparison: given }: { comparison: Comparison }) {
  const { manifest } = useData();
  const { comparison, first, added, rest, choice, add, last, error } = useComparedRows(given);
  const [opened, setOpened] = useState(false);
  const [chosen, setChosen] = useState("");
  const table = useId();
  const t = useTranslations("Comparison");
  const ts = useTranslations("Shortlist");
  const tq = useTranslations("Quality");
  const tw = useTranslations("Weights");
  const locale = useLocale();
  const labels = useLabels();
  const presetName = usePresetLabel();
  const level = useLevelWords();
  const words = useMeasureWords();
  const sourcesLine = useSourcesLine();
  const units = new Map(manifest?.indicators.map((i) => [i.id, i.unit]));
  // Donegal is a council and an electoral division in it: such a name has its level behind it, as
  // on the area's card (#619). Neighbourhoods of two councils come with the council's name
  const areas = comparison.areas.map((a) =>
    comparison.areas.some((b) => b.name === a.name && b.level !== a.level)
      ? { ...a, name: `${a.name} (${level(nationOf(a.code), a.level)})` }
      : a,
  );
  // The rows the areas' nations measure from different sources: marked, and said why below
  const shown = new Set([...(comparison.measures ?? []).map((m) => m.replace("indicator:", "")), ...first, ...added, ...(opened ? rest : [])]);
  const across = acrossNations(comparison).filter((r) => shown.has(r.id));
  const why = new Map(across.map((r) => [r.id, r.note]));
  // Pounds are one order whoever publishes them (#649): whose they are, and of when
  const published = Object.entries(comparison.published_by ?? {}).flatMap(([id, by]) => {
    const line = shown.has(id) && sourcesLine(by);
    return line ? [{ id, line }] : [];
  });
  // Scotland's price is of 2023 and England's of the last twelve months. The line on that is under
  // the table, far below the two figures with five areas beside each other: each has its years (#649)
  const years = (id: string, code: string) => {
    const of = Object.entries(comparison.published_by?.[id] ?? {}).map(([source, nations]) => {
      const period = manifest?.sources?.[source]?.period;
      return { nations, years: period ? yearsOf(period) : null };
    });
    if (new Set(of.map((s) => s.years)).size < 2) return null;
    return of.find((s) => s.nations.includes(nationOf(code) ?? ""))?.years;
  };
  // The scores that are without a measure the area has no figure for: likewise (#524)
  const leftOut = leftOutOf({ areas }, (id) => manifest?.indicators.find((i) => i.id === id)?.theme);
  // The API says which areas a row favours: none where the figures are not like for like, as
  // two overalls that rest on different themes are not (#410)
  const best = new Map(comparison.rows?.map((r) => [r.measure, r.best ?? []]));
  // By the figure as it is printed: of 13.71 and 13.68, both "13.7", neither is the better one
  const bold = (measure: string, shown: string[], i: number) => {
    const leads = areas.flatMap((a, k) => (best.get(measure)?.includes(a.code) ? [shown[k]] : []));
    return leads.includes(shown[i]) && new Set(shown.filter((v) => v !== "–")).size > 1 ? "font-semibold" : "";
  };

  const asked = comparison.measures ?? [];
  const scores = ["overall", ...Object.keys(comparison.theme_labels).map((id) => `theme:${id}`)].filter((m) => !asked.includes(m));
  const indicator = (id: string) => `indicator:${id}`;
  const row = (measure: string) => {
    const [kind, id] = measure.split(":", 2);
    if (kind === "theme") {
      const values = areas.map((a) => (a.themes as Record<string, number | null>)[id] ?? null);
      return (
        <tr key={measure} className="border-t border-[var(--border)]">
          <td className="py-1 pr-2 text-[var(--text-secondary)]">{labels.theme(id)}</td>
          {values.map((v, i) => (
            <td key={areas[i].code} className="py-1 pr-2">
              <span className="flex items-center gap-1.5">
                <span className={`w-6 ${bold(measure, values.map(score), i)}`}>{score(v)}{leftOut.some((l) => l.code === areas[i].code && l.theme === id) && "*"}</span>
                <span className="h-1.5 w-12 rounded-r-[4px] bg-[var(--track)]">
                  <span className="block h-1.5 rounded-r-[4px]" style={{ width: `${v ?? 0}%`, background: themeVar(id) }} />
                </span>
              </span>
            </td>
          ))}
        </tr>
      );
    }
    if (kind === "indicator" && !(id in comparison.indicator_labels)) {
      return (
        <tr key={measure} className="border-t border-[var(--border)]" aria-busy>
          <td className="py-1 pr-2 text-[var(--text-secondary)]">{labels.indicator(id)}</td>
          {areas.map((a) => <td key={a.code} className="py-1 pr-2 text-[var(--text-muted)]">…</td>)}
        </tr>
      );
    }
    if (kind === "indicator") {
      const unit = units.get(id) ?? "";
      return (
        <tr key={measure} className="border-t border-[var(--border)]">
          <td className="py-1 pr-2 text-[var(--text-secondary)]">
            {labels.indicator(id)}
            {why.has(id) && <span title={why.get(id)} data-testid="across-nations-mark"> †</span>}
            {comparison.stand_ins?.[id] && (
              <span className="block text-[10px] text-[var(--text-muted)]">
                {tq("standsInFor", { label: labels.indicator(comparison.stand_ins[id]) })}
              </span>
            )}
          </td>
          {areas.map((a, i) => (
            <td key={a.code} className={`py-1 pr-2 ${bold(measure, areas.map((b) => formatValue(figure(b, id), unit, locale)), i)}`}>
              <ValueWithUnit value={figure(a, id)} id={id} unit={unit} />
              {comparison.estimated?.[id]?.includes(a.code) && <EstimateMark />}
              {figure(a, id) != null && years(id, a.code) && (
                <span className="block text-[10px] font-normal text-[var(--text-muted)]" data-testid="figure-years">{years(id, a.code)}</span>
              )}
            </td>
          ))}
        </tr>
      );
    }
    // Only a question brings the residents in urban areas
    const urban = measure === "urban_share";
    return (
      <tr key={measure} className="border-t border-[var(--border)]">
        <td className={`py-1 pr-2 ${urban ? "text-[var(--text-secondary)]" : "font-medium"}`}>{urban ? words.name(measure, measure) : t("overall")}</td>
        {areas.map((a, i) =>
          urban ? (
            <td key={a.code} className="py-1 pr-2">{formatValue(a.urban_share, "%", locale)}</td>
          ) : (
            <td key={a.code} className={`py-1 pr-2 text-sm ${bold(measure, areas.map((b) => score(b.overall)), i)}`}>{score(a.overall)}</td>
          ),
        )}
      </tr>
    );
  };

  return (
    <Card
      testId="comparison"
      title={t("title")}
      subtitle={t("subtitle", { preset: presetName(comparison.preset) })}
      inLine={areas.map((a) => a.name).join(", ")}
    >
      {/* One that has no figure is read out when it is added */}
      <div aria-live="polite"><NotChecked entries={comparison.not_checked} /></div>
      <div className="overflow-x-auto">
        <table id={table} className="w-full text-xs">
          <thead>
            <tr className="text-left text-[var(--text-secondary)]">
              <th className="py-1 pr-2 font-medium" />
              {areas.map((a) => (
                <th key={a.code} className="py-1 pr-2 font-medium">{a.name}</th>
              ))}
            </tr>
          </thead>
          {/* What the question was about, apart from the usual table under it */}
          {asked.length > 0 && <tbody className="border-b-2 border-[var(--border)] tabular-nums">{asked.map(row)}</tbody>}
          <tbody className="tabular-nums">{[...scores, ...[...first, ...(opened ? rest : []), ...added].map(indicator)].map(row)}</tbody>
        </table>
      </div>
      {(rest.length > 0 || choice.length > 0) && (
        <button
          type="button"
          className="flex min-h-6 w-full items-center justify-between gap-2 border-t border-[var(--border)] py-1 text-left text-xs text-[var(--text-secondary)] pointer-coarse:min-h-11"
          aria-expanded={opened}
          aria-controls={table}
          onClick={({ currentTarget, detail }) => {
            flushSync(() => setOpened(!opened));
            // The rows come above it, and who pressed a key would lose sight of where they are
            if (detail === 0) currentTarget.scrollIntoView({ block: "nearest" });
          }}
        >
          {t("moreRows")}
          <Chevron open={opened} />
        </button>
      )}
      {opened && choice.length > 0 && (
        <form
          className="flex items-center gap-2"
          onSubmit={(e) => {
            e.preventDefault();
            if (!chosen) return;
            add(chosen);
            setChosen("");
          }}
        >
          <select className="input min-w-0 flex-1 text-xs" aria-label={t("anotherMeasure")} value={chosen} onChange={(e) => setChosen(e.target.value)}>
            <option value="">{t("anotherMeasure")}…</option>
            {Object.keys(manifest?.themes ?? {}).map((theme) => {
              const own = choice.filter((i) => i.theme === theme);
              return own.length > 0 && (
                <optgroup key={theme} label={labels.theme(theme)}>
                  {own.map((i) => <option key={i.id} value={i.id}>{labels.indicator(i.id)}</option>)}
                </optgroup>
              );
            })}
          </select>
          <button type="submit" className="btn shrink-0">{t("add")}</button>
        </form>
      )}
      <p className="sr-only" role="status">{last && labels.indicator(last)}</p>
      {error && <p className="mt-2 text-xs text-[var(--critical)]" role="alert">{ts("compareError", { error })}</p>}
      <OverallExcludes excludes={comparison.overall_excludes} />
      {leftOut.map((l) => (
        <p key={`${l.code} ${l.id}`} className="mt-2 text-xs text-[var(--text-secondary)]" data-testid="left-out">
          *{" "}
          {t(l.share < 1 ? "leftOutPart" : "leftOut", {
            area: l.area, theme: labels.theme(l.theme), measure: labels.indicator(l.id), share: Math.round(l.share * 100),
          })}
        </p>
      ))}
      {published.map(({ id, line }) => (
        <p key={id} className="mt-2 text-xs text-[var(--text-secondary)]" data-testid="other-sources">
          {labels.indicator(id)}: {line}
        </p>
      ))}
      {across.length > 0 && (
        <details className="mt-2 text-xs text-[var(--text-secondary)]" data-testid="across-nations">
          <summary className="cursor-pointer">† {t("acrossNations")}</summary>
          <ul className="mt-1 list-disc pl-4">
            {across.map((r) => (
              <li key={r.id}>
                {labels.indicator(r.id)}: <span lang="en">{r.note}</span>
              </li>
            ))}
          </ul>
        </details>
      )}
      <Muted>{t(asked.length ? "byWeightAfterAsked" : "byWeight")} {t("note")}</Muted>
    </Card>
  );
}
