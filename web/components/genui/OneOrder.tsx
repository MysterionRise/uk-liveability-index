"use client";

import { useLocale, useTranslations } from "next-intl";

import { useData } from "@/components/AppData";
import type { RankResult } from "@/lib/contracts.gen";
import { useListJoiner } from "@/lib/copy";
import { useMonths } from "@/lib/dates";
import { BCP47, type Locale } from "@/lib/i18n";
import { useLabels } from "@/lib/labels";
import { formatPeriod } from "@/lib/period";

type Nation = "E" | "W" | "S" | "N" | "I";

/** "These figures come from different sources: England and Wales (October 2025 to September 2026)
 * and Scotland (2023).", of the sources and the nations each is of. Null where they are one. */
export function useSourcesLine(): (published?: Record<string, string[]>) => string | null {
  const t = useTranslations("Ranked");
  const nations = useTranslations("Nations");
  const locale = useLocale();
  const join = useListJoiner();
  const months = useMonths();
  const { manifest } = useData();
  return (published = {}) => {
    const list = Object.entries(published).flatMap(([source, its]) => {
      const period = manifest?.sources?.[source]?.period;
      const names = join(its.filter((c) => nations.has(`in_${c}` as "in_E")).map((c) => nations(c as Nation)));
      return names ? [names + (period ? ` (${formatPeriod(period, BCP47[locale as Locale] ?? "en-GB", months)})` : "")] : [];
    });
    return list.length > 1 ? t("otherSources", { list: join(list) }) : null;
  };
}

/** What a reader needs to know of an order that several nations are in: that the list is of one of
 * them, for each makes its own index of deprivation; that their scores for a theme are not made
 * from the same measures (all ten of "the best in the UK for health services" were in Northern
 * Ireland, and nothing said that England's are measured by more, #644), or hold what each
 * measures in its own way, as housing (#655) and the schools (#672) do; that each publishes its
 * own prices, Scotland's two years before England's (#649); or that most of the list is of nations
 * whose areas have few residents, where extremes are more common (#654). */
export function OneOrder({ result }: { result: RankResult }) {
  const t = useTranslations("Ranked");
  const nations = useTranslations("Nations");
  const locale = useLocale();
  const labels = useLabels();
  const join = useListJoiner();
  const sourcesLine = useSourcesLine();
  const { one_nation: own, sort_by: by, sort_label: label } = result;
  const known = (code: string) => nations.has(`in_${code}` as "in_E");

  const lines: string[] = [];
  if (own && known(own)) {
    const id = (by ?? "").replace(/^(indicator|theme):/, "");
    const measure = by?.startsWith("theme:") ? labels.theme(id) : labels.indicator(id);
    // One measure, and Scotland's is of another year than England's (#673)
    const why = by === "indicator:price_change" ? "oneNationYears" : "oneNation";
    lines.push(t(why, { nationIn: nations(`in_${own as Nation}`), label: measure || (label ?? id) }));
  }
  // The measures that the same nations have, in one sentence
  const groups = new Map<string, string[]>();
  for (const [measure, its] of Object.entries(result.counted_in ?? {})) {
    const key = its.filter(known).join();
    if (!key) continue;
    groups.set(key, [...(groups.get(key) ?? []), labels.indicator(measure.replace("indicator:", ""))]);
  }
  const ownInEach = (result.own_in_each ?? []).map((measure) => labels.indicator(measure.replace("indicator:", "")));
  if (groups.size > 0 || ownInEach.length > 0) {
    const only = [...groups].map(([codes, measures]) => {
      const names = join(codes.split(",").map((c) => nations(c as Nation)));
      return t("onlyIn", {
        nations: names.charAt(0).toLocaleUpperCase(locale) + names.slice(1),
        measures: join(measures),
      });
    });
    const own = ownInEach.length > 0 ? [t("ownInEach", { measures: join(ownInEach) })] : [];
    lines.push([t("notAlike"), ...only, ...own, t("oneAtATime")].join(" "));
  }
  const sources = sourcesLine(result.published_by);
  if (sources) lines.push(sources);
  const smaller = (result.smaller_in ?? []).filter(known);
  if (smaller.length > 0) {
    const nationsIn = join(smaller.map((c) => nations(`in_${c as Nation}`)));
    lines.push(t("fewerResidents", { level: result.level, nationsIn }));
  }
  return lines.map((line) => (
    <p key={line} className="mb-1 text-xs text-[var(--text-secondary)]" data-testid="one-order">
      {line}
    </p>
  ));
}
