/** What the assistant's cards show, worked out apart from their markup so it can be tested. */
import type { Comparison, IndicatorValue, RankResult } from "./contracts.gen";

/** The rows of a comparison that the areas' nations do not measure alike, in the card's
 * order, each with the API's note on why: the card marks these and no others (#332). */
export function acrossNations(comparison: Pick<Comparison, "indicator_labels" | "across_nations">): { id: string; note: string }[] {
  const notes = comparison.across_nations ?? {};
  return Object.keys(comparison.indicator_labels)
    .filter((id) => notes[id])
    .map((id) => ({ id, note: notes[id] }));
}

/** A ranking by one measure that is cut inside a tie: how many areas have the last row's
 * figure and how many of those are listed; null when the list leaves none off (#334). */
export function tieAtTheCut(result: Pick<RankResult, "tied_with_last" | "results">): { listed: number; tied: number; value: number } | null {
  const value = result.results.at(-1)?.sort_value;
  if (result.tied_with_last == null || value == null) return null;
  let listed = 0;
  while (result.results.at(-1 - listed)?.sort_value === value) listed += 1;
  return { listed, tied: result.tied_with_last, value };
}

/** The explainer's score cell. A measure the card calls "(not scored)" has none: the API's
 * 0–100 rank beside it was read as one (#411). */
export function explainerScore(indicator: Pick<IndicatorValue, "role" | "score">): string {
  if (indicator.role === "context") return "";
  return indicator.score?.toFixed(0) ?? "–";
}

/** Each row's bar in a ranking, 0–100% of the track, in the order of the figures beside
 * them: a score as it is, a measure's figure as its share of the largest listed. The bar
 * was the measure's 0–100 score, which a list ordered by the figure does not follow and a
 * context measure does not have (#411). No bars (null) where a figure is below zero, which
 * a length cannot show. */
export function rankBars(result: Pick<RankResult, "sort_by" | "results">): number[] | null {
  const byOverall = !result.sort_by || result.sort_by === "overall";
  const figures = result.results.map((r) => (byOverall ? r.overall : r.sort_value) ?? 0);
  if (byOverall || result.sort_by?.startsWith("theme:")) return figures;
  if (figures.some((v) => v < 0)) return null;
  const largest = Math.max(...figures);
  return figures.map((v) => (largest > 0 ? (v / largest) * 100 : 0));
}
