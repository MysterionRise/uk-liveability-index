"use client";

/** A measure of a ranking in the interface language: its name, its figure and its limit. The
 * words come from the measure and the limit alone, so one that the page has never seen reads as
 * well. */
import { useLocale, useTranslations } from "next-intl";

import type { Measured, RankFilter } from "./contracts.gen";
import { classOf, formatLimit, formatValue, readBack, unitCode, unitSuffix } from "./format";
import { useLabels } from "./labels";

type Limits = Pick<RankFilter, "at_least" | "at_most">;

/** A condition as an area of its nation is held to it: near the Irish border crime has a limit on
 * each side, for it is not one count (#612) */
export const heldTo = (f: RankFilter, code: string): RankFilter => {
  const own = f.at_most_by_nation?.[code[0]];
  return own == null ? f : { ...f, at_most: own };
};

/** Whether the limit, or one end of a range, is our choice and nobody's who asked (#616) */
export const isOurs = (f: Pick<RankFilter, "by_default" | "default_end">): boolean => !!f.by_default || f.default_end != null;

export interface MeasureWords {
  name: (measure: string, english: string) => string;
  /** How many decimals more than usual a figure takes to read as meeting its limits, or, with
   * `misses`, as breaking them: 1,580 m is "1.6 km", under a limit of 1.58 km */
  more: (m: Pick<Measured, "measure" | "unit">, value: number, limits?: Limits, misses?: boolean) => number;
  /** A figure, with those decimals */
  figure: (m: Pick<Measured, "measure" | "unit">, value: number, limits?: Limits, misses?: boolean) => string;
  /** The unit, where the figure does not have it: "hours a year" */
  unit: (m: Pick<Measured, "measure" | "unit">) => string;
  /** "Typical house price £300,000 or less", "rural areas only" */
  condition: (f: RankFilter) => string;
  /** The end of a range that is our choice, where the other was given: "8%" */
  ourEnd: (f: RankFilter) => string | null;
  /** The limit that a figure misses, without the measure's name: "limit £300,000" */
  missed: (f: RankFilter, value: number) => string;
}

export function useMeasureWords(): MeasureWords {
  const t = useTranslations("Ranked");
  const tw = useTranslations("Weights");
  const classes = useTranslations("Classes");
  const nations = useTranslations("Nations");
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
    isScore(m.measure) ? value.toFixed(more) : formatValue(value, m.unit, locale, more);
  const more: MeasureWords["more"] = (m, value, limits, misses = false) => {
    const { at_least: least, at_most: most } = limits ?? {};
    const edge = (limit: number) => readBack(formatLimit(limit, m.unit, locale));
    const meets = (n: number) => (least == null || n >= edge(least)) && (most == null || n <= edge(most));
    // Where three do not tell the two apart, the longest is the nearest to what was compared
    return [0, 1, 2].find((digits) => meets(readBack(print(m, value, digits))) !== misses) ?? 3;
  };
  const limit = (f: RankFilter, value: number) => {
    const suffix = unit(f);
    return `${named(value, f.unit, formatLimit(value, f.unit, locale))}${suffix ? ` ${suffix}` : ""}`;
  };
  return {
    name,
    unit,
    more,
    figure: (m, value, limits, misses) => {
      const figure = print(m, value, more(m, value, limits, misses));
      return isScore(m.measure) ? figure : named(value, m.unit, figure);
    },
    condition: (f) => {
      const { at_least: least, at_most: most } = f;
      if (f.measure === "urban_share" && least === 50 && most == null) return t("urbanOnly");
      if (f.measure === "urban_share" && most === 50 && least == null) return t("ruralOnly");
      const label = name(f.measure, f.label);
      if (least != null && most != null) return `${label} ${limit(f, least)} – ${limit(f, most)}`;
      if (least != null) return t("atLeast", { label, value: limit(f, least) });
      const own = Object.entries(f.at_most_by_nation ?? {})
        .filter(([, value]) => value !== most)
        .map(([nation, value]) => `${nations(nation as "I" | "N")}: ${formatLimit(value, f.unit, locale)}`);
      return most != null ? t("atMost", { label, value: limit(f, most) }) + (own.length ? ` (${own.join(", ")})` : "") : label;
    },
    ourEnd: (f) => {
      const end = f.default_end && f[f.default_end];
      return end == null ? null : limit(f, end);
    },
    missed: (f, value) => {
      const edge = f.at_least != null && value < f.at_least ? f.at_least : (f.at_most ?? f.at_least);
      return edge == null ? "" : t("limitIs", { value: limit(f, edge) });
    },
  };
}
