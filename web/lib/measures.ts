"use client";

/** A measure of a ranking in the interface language: its name, its figure and its limit. The
 * words come from the measure and the limit alone, so one that the page has never seen reads as
 * well. */
import { useLocale, useTranslations } from "next-intl";

import type { Measured, RankFilter } from "./contracts.gen";
import { classOf, formatLimit, formatValue, unitCode, unitSuffix } from "./format";
import { useLabels } from "./labels";

type Limits = Pick<RankFilter, "at_least" | "at_most">;

export interface MeasureWords {
  name: (measure: string, english: string) => string;
  /** A figure; `limits`: with as many decimals as set it apart from a limit that it misses */
  figure: (m: Pick<Measured, "measure" | "unit">, value: number, limits?: Limits) => string;
  /** The unit, where the figure does not have it: "hours a year" */
  unit: (m: Pick<Measured, "measure" | "unit">) => string;
  /** "Typical house price £300,000 or less", "rural areas only" */
  condition: (f: RankFilter) => string;
  /** The limit that a figure misses, without the measure's name: "limit £300,000" */
  missed: (f: RankFilter, value: number) => string;
}

export function useMeasureWords(): MeasureWords {
  const t = useTranslations("Ranked");
  const tw = useTranslations("Weights");
  const classes = useTranslations("Classes");
  const labels = useLabels();
  const locale = useLocale();

  const name = (measure: string, english: string) => {
    if (measure === "overall") return tw("overall");
    if (measure === "urban_share") return t("urbanShare");
    const [kind, id] = measure.split(":", 2);
    const label = kind === "theme" ? labels.theme(id) : labels.indicator(id);
    // The API's English for one that the page has no words for
    return label === id ? english : label;
  };
  const isScore = (measure: string) => measure === "overall" || measure.startsWith("theme:");
  const unit = ({ measure, unit }: Pick<Measured, "measure" | "unit">) =>
    isScore(measure) || measure === "urban_share" ? "" : unitSuffix(unit, labels.unit(measure.split(":", 2)[1]));
  // Of a class that has a name, the name first: "Good (3)"
  const named = (value: number, unit: string, figure: string) => {
    const code = unitCode(unit);
    return code === "class4" || code === "class5" ? `${classes(`${code}.${classOf(value, code)}` as "class4.1")} (${figure})` : figure;
  };
  const print = (m: Pick<Measured, "measure" | "unit">, value: number, more: number) =>
    isScore(m.measure) ? value.toFixed(more) : named(value, m.unit, formatValue(value, m.unit, locale, more));
  const limit = (f: RankFilter, value: number) => {
    const suffix = unit(f);
    return `${named(value, f.unit, formatLimit(value, f.unit, locale))}${suffix ? ` ${suffix}` : ""}`;
  };
  return {
    name,
    unit,
    figure: (m, value, limits) => {
      const edges = [limits?.at_least, limits?.at_most].filter((edge) => edge != null && edge !== value) as number[];
      let more = 0;
      while (more < 3 && edges.some((edge) => print(m, edge, more) === print(m, value, more))) more++;
      return print(m, value, more);
    },
    condition: (f) => {
      const { at_least: least, at_most: most } = f;
      if (f.measure === "urban_share" && least === 50 && most == null) return t("urbanOnly");
      if (f.measure === "urban_share" && most === 50 && least == null) return t("ruralOnly");
      const label = name(f.measure, f.label);
      if (least != null && most != null) return `${label} ${limit(f, least)} – ${limit(f, most)}`;
      if (least != null) return t("atLeast", { label, value: limit(f, least) });
      return most != null ? t("atMost", { label, value: limit(f, most) }) : label;
    },
    missed: (f, value) => {
      const edge = f.at_least != null && value < f.at_least ? f.at_least : (f.at_most ?? f.at_least);
      return edge == null ? "" : t("limitIs", { value: limit(f, edge) });
    },
  };
}
