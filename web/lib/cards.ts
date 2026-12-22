/** What the assistant's cards show, worked out apart from their markup so it can be tested. */
import type { Comparison, RankResult } from "./contracts.gen";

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
