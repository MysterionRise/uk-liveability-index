/** What the assistant's cards show, worked out apart from their markup so it can be tested. */
import type { Comparison } from "./contracts.gen";

/** The rows of a comparison that the areas' nations do not measure alike, in the card's
 * order, each with the API's note on why: the card marks these and no others (#332). */
export function acrossNations(comparison: Pick<Comparison, "indicator_labels" | "across_nations">): { id: string; note: string }[] {
  const notes = comparison.across_nations ?? {};
  return Object.keys(comparison.indicator_labels)
    .filter((id) => notes[id])
    .map((id) => ({ id, note: notes[id] }));
}
