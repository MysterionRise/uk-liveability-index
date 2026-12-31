"use client";

import { useLocale, useTranslations } from "next-intl";

import { useData } from "@/components/AppData";
import { OverallExcludes } from "@/components/genui/OverallExcludes";
import { Card, Muted, ValueWithUnit, formatValue } from "@/components/ui";
import { acrossNations, leftOutOf } from "@/lib/cards";
import type { Comparison } from "@/lib/contracts.gen";
import { useLabels, usePresetLabel } from "@/lib/labels";
import { nationOf, useLevelWords } from "@/lib/levels";
import { themeVar } from "@/lib/palette";

const score = (v: number | null | undefined) => v?.toFixed(0) ?? "–";
const figure = (area: Comparison["areas"][number], id: string) => (area.indicators as Record<string, number | null>)[id];

export function ComparisonTable({ comparison }: { comparison: Comparison }) {
  const { manifest } = useData();
  const t = useTranslations("Comparison");
  const tq = useTranslations("Quality");
  const tw = useTranslations("Weights");
  const locale = useLocale();
  const labels = useLabels();
  const presetName = usePresetLabel();
  const level = useLevelWords();
  const units = new Map(manifest?.indicators.map((i) => [i.id, i.unit]));
  // Donegal is a council and an electoral division in it: such a name has its level behind it, as
  // on the area's card (#619). Neighbourhoods of two councils come with the council's name
  const areas = comparison.areas.map((a) =>
    comparison.areas.some((b) => b.name === a.name && b.level !== a.level)
      ? { ...a, name: `${a.name} (${level(nationOf(a.code), a.level)})` }
      : a,
  );
  const themeRows = Object.entries(comparison.theme_labels);
  // The rows the areas' nations measure from different sources: marked, and said why below
  const across = acrossNations(comparison);
  const why = new Map(across.map((r) => [r.id, r.note]));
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

  return (
    <Card
      testId="comparison"
      title={t("title")}
      subtitle={t("subtitle", { preset: presetName(comparison.preset) })}
      inLine={areas.map((a) => a.name).join(", ")}
    >
      <div className="overflow-x-auto">
        <table className="w-full text-xs">
          <thead>
            <tr className="text-left text-[var(--text-secondary)]">
              <th className="py-1 pr-2 font-medium" />
              {areas.map((a) => (
                <th key={a.code} className="py-1 pr-2 font-medium">{a.name}</th>
              ))}
            </tr>
          </thead>
          <tbody className="tabular-nums">
            <tr className="border-t border-[var(--border)]">
              <td className="py-1 pr-2 font-medium">{t("overall")}</td>
              {areas.map((a, i) => (
                <td key={a.code} className={`py-1 pr-2 text-sm ${bold("overall", areas.map((b) => score(b.overall)), i)}`}>{score(a.overall)}</td>
              ))}
            </tr>
            {themeRows.map(([theme]) => {
              const label = labels.theme(theme);
              const values = areas.map((a) => (a.themes as Record<string, number | null>)[theme] ?? null);
              return (
                <tr key={theme} className="border-t border-[var(--border)]">
                  <td className="py-1 pr-2 text-[var(--text-secondary)]">{label}</td>
                  {values.map((v, i) => (
                    <td key={areas[i].code} className="py-1 pr-2">
                      <span className="flex items-center gap-1.5">
                        <span className={`w-6 ${bold(`theme:${theme}`, values.map(score), i)}`}>{score(v)}{leftOut.some((l) => l.code === areas[i].code && l.theme === theme) && "*"}</span>
                        <span className="h-1.5 w-12 rounded-r-[4px] bg-[var(--track)]">
                          <span className="block h-1.5 rounded-r-[4px]" style={{ width: `${v ?? 0}%`, background: themeVar(theme) }} />
                        </span>
                      </span>
                    </td>
                  ))}
                </tr>
              );
            })}
            {Object.keys(comparison.indicator_labels).map((id) => (
              <tr key={id} className="border-t border-[var(--border)]">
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
                  <td key={a.code} className={`py-1 pr-2 ${bold(`indicator:${id}`, areas.map((b) => formatValue(figure(b, id), units.get(id) ?? "", locale)), i)}`}>
                    <ValueWithUnit value={figure(a, id)} id={id} unit={units.get(id) ?? ""} />
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <OverallExcludes excludes={comparison.overall_excludes} />
      {leftOut.map((l) => (
        <p key={`${l.code} ${l.id}`} className="mt-2 text-xs text-[var(--text-secondary)]" data-testid="left-out">
          *{" "}
          {t(l.share < 1 ? "leftOutPart" : "leftOut", {
            area: l.area, theme: labels.theme(l.theme), measure: labels.indicator(l.id), share: Math.round(l.share * 100),
          })}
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
      <Muted>{t("note")}</Muted>
    </Card>
  );
}
