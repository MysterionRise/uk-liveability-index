/** Where areas are, by code, for the dots that stand in for shapes too small to be in the
 * tiles. The page has codes only: the scores file holds no positions, and of the assistant's
 * answers a ranking gives them and a comparison does not. The API's search takes a code. */
import { searchPlaces } from "./api";
import type { Point } from "./contracts.gen";

const known = new Map<string, Point>();
/** Every code that was asked for, with the answer or the promise of one: it is asked for once,
 * also when the search does not know it. A lookup that fails leaves, to be made again. */
const asked = new Map<string, Promise<void>>();
/** After a failure the API is left alone for this long (ms), however often the map comes to
 * rest: every small pan asked for all of a ranking's areas again (#362). */
const PAUSE = 15_000;
let restUntil = 0;

export const centreOf = (code: string): Point | undefined => known.get(code);

async function lookUp(code: string): Promise<void> {
  try {
    const centre = (await searchPlaces(code)).find((p) => p.code === code)?.centre;
    if (centre) known.set(code, centre);
  } catch {
    asked.delete(code);
    restUntil = Date.now() + PAUSE;
  }
}

/** Looks up the areas that were not asked for yet, and waits for those that were. */
export async function findCentres(codes: string[]): Promise<void> {
  if (Date.now() >= restUntil) {
    for (const code of codes) if (!asked.has(code)) asked.set(code, lookUp(code));
  }
  await Promise.all(codes.map((code) => asked.get(code)));
}
