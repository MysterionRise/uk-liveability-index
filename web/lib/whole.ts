/**
 * What a small area's card says of the place it is a part of. The card carries that place's
 * name, so it gives the place's own score too, the one that a ranking and a comparison print
 * for it (#404).
 */
import { type Weighting, meanOverall, overallsOf } from "./areas";
import type { AreaProfile, ThemeScore } from "./contracts.gen";
import type { Manifest, ScoreData } from "./data";
import { presetOf } from "./presetLabel";
import { DEFAULT_STATE } from "./state";

/** The weights a card is under. It names the preset and says whether the weights were
 * changed, not to what: those are the page's own while the page is on that preset. */
export function weightingOf(profile: AreaProfile, state: Weighting): Weighting {
  const { base, adjusted } = presetOf(profile.preset);
  return adjusted && state.preset === base ? state : { ...DEFAULT_STATE, preset: base };
}

/**
 * The neighbourhood a card's small area is in; the council where the nation's small areas
 * have no neighbourhood over them (Northern Ireland, #294). Its overall is the mean of its
 * small areas' by population, worked out here as the API does. It is null until the scores
 * are here, and where the weights known here do not give the card's own score (a card in the
 * chat from before a slider was moved): beside that figure it would be under other weights.
 */
export function wholeOf(
  profile: AreaProfile,
  state: Weighting,
  manifest: Manifest | null,
  scores: ScoreData | null,
): { name: string; overall: number | null } {
  const name = profile.neighbourhood ?? profile.local_authority;
  const own = scores?.index.get(profile.lsoa21cd);
  if (!manifest || !scores || own === undefined || profile.overall == null) return { name, overall: null };
  const tier = profile.neighbourhood ? scores.msoa : scores.lad;
  const members: number[] = [];
  for (let i = 0; i < tier.length; i++) if (tier[i] === tier[own]) members.push(i);
  const overalls = overallsOf(members, weightingOf(profile, state), manifest, scores);
  // The card's figure has one decimal, and the page's copy of the data is rounded too: the two
  // are up to 0.053 apart under the same weights
  if (!(Math.abs(overalls[members.indexOf(own)] - profile.overall) < 0.06)) return { name, overall: null };
  return { name, overall: meanOverall(overalls, members, scores) };
}

/** A theme that weighs less than this is not what the reader is looking for. */
const COUNTS = 0.5;

/** The themes to name under a card's band: all in the top or the bottom tenth of what the card
 * compares against, the furthest out first. */
export function extremes(
  themes: ThemeScore[],
  rank: (theme: ThemeScore) => number | null | undefined,
  weights: Record<string, number>,
): { best: string[]; lowest: string[] } {
  const ranked = themes
    .map((th) => ({ id: th.theme, rank: rank(th) ?? NaN }))
    .filter((th) => !Number.isNaN(th.rank) && (weights[th.id] ?? 0) >= COUNTS)
    .sort((a, b) => a.rank - b.rank);
  return {
    best: ranked.filter((th) => th.rank > 90).reverse().map((th) => th.id),
    lowest: ranked.filter((th) => th.rank < 10).map((th) => th.id),
  };
}
