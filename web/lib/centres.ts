/** Where areas are, by code, for the dots that stand in for shapes too small to be in the
 * tiles. The page has codes only: the scores file holds no positions, and of the assistant's
 * answers a ranking gives them and a comparison does not. The API's search takes a code. */
import { searchPlaces } from "./api";
import type { Point } from "./contracts.gen";

const known = new Map<string, Point>();

export const centreOf = (code: string): Point | undefined => known.get(code);

/** Looks up the areas whose centre is not known yet. One that fails is asked for again the
 * next time it is needed. */
export async function findCentres(codes: string[]): Promise<void> {
  await Promise.all(
    codes
      .filter((code) => !known.has(code))
      .map(async (code) => {
        const places = await searchPlaces(code).catch(() => []);
        const centre = places.find((p) => p.code === code)?.centre;
        if (centre) known.set(code, centre);
      }),
  );
}
