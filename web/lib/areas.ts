/** Areas of every tier by their code: a row of a ranking, a saved area and the card that is open
 * may each be a small area, a neighbourhood or a council (#405). */
import { searchPlaces } from "./api";
import { type Manifest, type ScoreData, scoredIndicators, themeGaps } from "./data";
import type { MapLevel } from "./mapLayers";
import { MIN_THEME_COVERAGE, aggregate, scoreLsoas } from "./scoring";
import { type Bbox, DEFAULT_STATE, type LiveabilityState, bboxOf, effectiveWeights } from "./state";

export type Weighting = Pick<LiveabilityState, "preset" | "theme_weights" | "indicator_weights">;

const wider = new WeakMap<ScoreData, Map<string, MapLevel>>();

/** The tier of an area that this build has figures for. One of Northern Ireland is a small area
 * and a neighbourhood at once, and counts as the first. */
export function tierOf(scores: ScoreData, code: string): MapLevel | undefined {
  if (scores.index.has(code)) return "lsoa";
  let tiers = wider.get(scores);
  if (!tiers) {
    tiers = new Map([...scores.lad.map((c) => [c, "lad"] as const), ...scores.msoa.map((c) => [c, "msoa"] as const)]);
    wider.set(scores, tiers);
  }
  return tiers.get(code);
}

/** The neighbourhood that a small area is in, or null where it is one itself (Northern Ireland)
 * and until the scores are here. */
export function neighbourhoodOf(scores: ScoreData | null, code: string): string | null {
  const around = scores?.msoa[scores.index.get(code) ?? -1];
  return around && around !== code ? around : null;
}

/** The overall of each of these small areas (rows of the scores file) under a weighting. */
export function overallsOf(rows: number[], weighting: Weighting, manifest: Manifest, scores: ScoreData): Float64Array {
  const weights = effectiveWeights(manifest, { ...DEFAULT_STATE, ...weighting });
  const indicators = scoredIndicators(manifest);
  return scoreLsoas(
    Object.fromEntries(indicators.map(({ id }) => [id, Float64Array.from(rows, (i) => scores.indicators[id][i])])),
    indicators,
    weights.themes,
    weights.indicators,
    MIN_THEME_COVERAGE,
    rows.map((i) => scores.nation[i]),
    themeGaps(manifest),
  ).overall;
}

/** The overall of an area of several small areas, their mean by residents, or null where none
 * has one. To two decimals, as the API sends it: 61.498 is 61.5 there, and a list prints 62.
 * Rounded once, 675 of 141,977 places under twelve weightings print another digit than the
 * API's figure does; like this 48, by the page's copy of the data. */
export function meanOverall(overalls: Float64Array, rows: number[], scores: ScoreData): number | null {
  const [mean] = aggregate(overalls, rows.map(() => ""), Float64Array.from(rows, (i) => scores.population[i])).values();
  return mean === undefined ? null : Number(mean.toFixed(2));
}

/** The overall of each area under a weighting, of whatever tier, as the API would send it: a
 * small area's to one decimal. An area that this build does not have is not among them. */
export function overallOf(codes: string[], weighting: Weighting, manifest: Manifest, scores: ScoreData): Map<string, number | null> {
  const rows = new Map<string, number[]>();
  for (const code of codes) if (tierOf(scores, code)) rows.set(code, scores.index.has(code) ? [scores.index.get(code)!] : []);
  for (const parents of [scores.msoa, scores.lad]) {
    parents.forEach((parent, i) => {
      if (!scores.index.has(parent)) rows.get(parent)?.push(i);
    });
  }
  return new Map(
    [...rows].map(([code, own]) => {
      const overalls = overallsOf(own, weighting, manifest, scores);
      if (!scores.index.has(code)) return [code, meanOverall(overalls, own, scores)];
      return [code, Number.isNaN(overalls[0]) ? null : Number(overalls[0].toFixed(1))];
    }),
  );
}

/** The box of an area, by its code: the page's own data has no positions. */
export async function boxOf(code: string): Promise<Bbox | null> {
  const places = await searchPlaces(code);
  const hit = places.find((p) => p.code === code || p.lsoa21cd === code) ?? places[0];
  const { centre } = hit ?? {};
  return bboxOf(hit?.bbox) ?? (centre ? [centre.lon - 0.02, centre.lat - 0.012, centre.lon + 0.02, centre.lat + 0.012] : null);
}
