import { shownPercentile } from "./scoring";
/** Indicator values in words and units a reader can take in at a glance; with `more` decimals
 * than that, where two figures have to be told apart. */
export function formatValue(value: number | null | undefined, unit: string, locale = "en-GB", more = 0): string {
  if (value == null || Number.isNaN(value)) return "–";
  // Round as toFixed does (so the English output is unchanged), then group and punctuate
  // for the locale
  // Never "-0.0": a value that rounds to zero is zero
  const n = (v: number, least = 0) => {
    const digits = least + more;
    return (Number(v.toFixed(digits)) || 0).toLocaleString(locale, { minimumFractionDigits: digits, maximumFractionDigits: digits });
  };
  // To the unit, unless more decimals were asked for
  const whole = (v: number) => (more ? v : Math.round(v));
  const code = unitCode(unit);
  if (code === "gbp" || code === "gbp_year" || code === "gbp_month") return `£${n(whole(value))}`;
  if (code === "metres") return value >= 1000 ? `${n(value / 1000, 1)} km` : `${n(whole(value))} m`;
  if (code.startsWith("pct")) return `${n(value, value > 0 && value < 10 ? 1 : 0)}%`;
  // A share of residents (IoD rates are 0–1)
  if (code === "rate") return `${n(whole(value * 100))}%`;
  // Access and quality indices run 0–1 (1 = what a typical suburb has); out of 10 reads
  // better than a decimal and can't be mistaken for a 0–100 score
  if (code === "index" || code === "quality" || code === "rating") return `${(value * 10).toFixed(1 + more).replace(/\.0$/, "")}/10`;
  // A class (bathing water 1–4, river status 1–5): the number; ValueWithUnit names it
  if (code === "class4" || code === "class5") return n(value, 1);
  // People per room runs from about 0.2 to 1.1: one decimal would print half of Ireland as 0.5
  if (code === "people_per_room") return n(value, 2);
  if (Math.abs(value) >= 100) return n(whole(value));
  return n(value, 1);
}

/** Whether a figure of this unit is a place on a scale, of an index or a score, and nothing that
 * can be counted or measured. */
export function onAScale(unit: string): boolean {
  const code = unitCode(unit);
  return code === "index" || code === "quality" || code === "rating" || code.startsWith("score");
}

/** Whether formatValue already prints the unit (£, m/km, %, out of 10); the others are
 * appended by the caller from the catalogue in the interface language. */
export function formatsUnit(unit: string): boolean {
  const code = unitCode(unit);
  return code === "gbp" || code === "metres" || code.startsWith("pct") || code === "rate" ||
    code === "class4" || code === "class5" || onAScale(unit);
}

/** The unit text to show after a formatted value: "hours a year", "°C", "a year" after a
 * £ figure; nothing when the formatter printed it. */
export function unitSuffix(unit: string, translated: string): string {
  const code = unitCode(unit);
  if (code === "gbp_year" || code === "gbp_month") return translated.replace(/^£\s*/, "");
  if (formatsUnit(unit)) return "";
  return translated;
}

/** The unit's code when given its English text (lix_core.config.UNIT_CODES), else as is. */
export function unitCode(unit: string): string {
  if (unit === "£ a month") return "gbp_month";
  if (unit.startsWith("£")) return unit === "£" ? "gbp" : "gbp_year";
  if (unit === "metres") return "metres";
  if (unit.startsWith("%")) return "pct";
  if (unit === "rate") return "rate";
  if (/^(index|quality|rating) 0–1/.test(unit)) return unit.split(" ")[0];
  if (unit.startsWith("class 1–4")) return "class4";
  if (unit.startsWith("class 1–5")) return "class5";
  if (unit === "people per room") return "people_per_room";
  return unit;
}

/** The class a mean class value rounds to (1–4 or 1–5), for its name. */
export function classOf(value: number, code: "class4" | "class5"): number {
  const top = code === "class4" ? 4 : 5;
  return Math.min(top, Math.max(1, Math.round(value)));
}

/** A percentile as "better than N%": whole numbers, and the top area is 99, never 100. */
export function pctRank(percentile: number): number {
  return shownPercentile(percentile);
}

/** Joins names in the interface language: browsers have no list patterns for Welsh,
 * Gaelic or Irish, so the catalogue's own "and" is used, and Welsh contracts "a yr Alban"
 * to "a'r Alban", takes "ac" before a vowel ("ac Iwerddon", "ac yng Nghymru") and has "a Chymru".
 * Other names stay as they are: an English one does not mutate. */
export function joinNames(names: string[], locale: string, and: string): string {
  const last = names[names.length - 1];
  if (names.length < 2) return last ?? "";
  let joiner = `${and} ${last}`;
  if (locale.startsWith("cy") && /^yr /i.test(last)) joiner = `a'r ${last.slice(3)}`;
  else if (locale.startsWith("cy") && /^[aeiouyâêîôûŵŷ]/i.test(last)) joiner = `ac ${last}`;
  else if (locale.startsWith("cy") && /^Cymru\b/.test(last)) joiner = `a Ch${last.slice(1)}`;
  return `${names.slice(0, -1).join(", ")} ${joiner}`;
}

/** The number that a reader takes from a figure: 1,040 from "1.04 km", 5.3 from "5.3/10". */
export const readBack = (figure: string): number =>
  Number(figure.split("/")[0].replace(/[^\d.-]/g, "")) * (figure.endsWith("km") ? 1000 : 1);

/** A limit as it was given, to its last digit and without the zeros after it: "1.25 km" for
 * 1,250 metres, which a figure prints as 1.3 km, and "5%", not "5.0%". */
export function formatLimit(value: number, unit: string, locale = "en-GB"): string {
  return formatValue(value, unit, locale, 3).replace(/(\.\d*?)0+(?!\d)/, "$1").replace(/\.(?!\d)/, "");
}
