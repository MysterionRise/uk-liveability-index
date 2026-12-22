/** What the assistant's cards show, worked out apart from their markup so it can be tested. */
import type { AreaProfile, Comparison, IndicatorValue, RankResult } from "./contracts.gen";
import { headlineWithin, type Manifest } from "./data";
import type { LiveabilityState } from "./state";

/** The rows of a comparison that the areas' nations do not measure alike, in the card's
 * order, each with the API's note on why: the card marks these and no others (#332). */
export function acrossNations(comparison: Pick<Comparison, "indicator_labels" | "across_nations">): { id: string; note: string }[] {
  const notes = comparison.across_nations ?? {};
  return Object.keys(comparison.indicator_labels)
    .filter((id) => notes[id])
    .map((id) => ({ id, note: notes[id] }));
}

/** A ranking by one measure that leaves areas off with exactly the last row's figure: how
 * many have it and how many of them are listed; null when it leaves none off. Both are the
 * API's: the rows show rounded figures, which cannot tell a tie from a near miss (#334). */
export function tieAtTheCut(result: Pick<RankResult, "tied_with_last" | "tied_listed">): { tied: number; listed: number } | null {
  if (result.tied_with_last == null || result.tied_listed == null) return null;
  return { tied: result.tied_with_last, listed: result.tied_listed };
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

/** Whether an area's card compares it within its nation: by the reader's choice, or because
 * that nation's headline does (#147). An area with no percentile does not say which its
 * headline takes, and its nation's rule in the manifest does. */
export function comparesWithinNation(
  compareWithin: LiveabilityState["compare_within"],
  profile: Pick<AreaProfile, "nation" | "percentile_within">,
  manifest: Manifest | null | undefined,
): boolean {
  if (compareWithin !== "uk") return compareWithin === "nation";
  return (profile.percentile_within ?? headlineWithin(manifest)[profile.nation]) === "nation";
}
