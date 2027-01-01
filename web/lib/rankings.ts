"use client";

/** The rankings on the page, by the areas they list: the map puts a row's number on the outline
 * of its area (#405). The page's state holds the codes alone, and the outlines of a comparison
 * or of a search are no ranking's, though the areas can be the same (#602). */
import { useEffect, useSyncExternalStore } from "react";

import type { Point, RankResult } from "./contracts.gen";

export interface Ranked {
  code: string;
  rank: number;
  centre: Point;
}

const rankings = new Map<string, Ranked[]>();
const listeners = new Set<() => void>();
const keyOf = (codes: string[]) => codes.join();
const subscribe = (changed: () => void) => {
  listeners.add(changed);
  return () => void listeners.delete(changed);
};

function numberAreas(areas: Ranked[]): void {
  const key = keyOf(areas.map((a) => a.code));
  // The same list as before stays the same object
  if (!key || rankings.has(key)) return;
  rankings.set(key, areas);
  listeners.forEach((changed) => changed());
}

/** These areas, in this order, are outlined for something else, or their list is gone. */
export function dropNumbers(codes: string[]): void {
  if (rankings.delete(keyOf(codes))) listeners.forEach((changed) => changed());
}

/** Numbers the areas of a ranking for as long as its card is on the page. Gives back what does so
 * again when a row is pressed: a comparison of the same areas can have come since. */
export function useNumbers(results: RankResult["results"]): () => void {
  // By what it says: a card is given its result anew each time the chat is drawn
  const said = JSON.stringify(results.map(({ code, rank, centre }) => ({ code, rank, centre })));
  useEffect(() => {
    const areas = JSON.parse(said) as Ranked[];
    numberAreas(areas);
    return () => dropNumbers(areas.map((a) => a.code));
  }, [said]);
  return () => numberAreas(JSON.parse(said));
}

/** The ranking that lists exactly these areas in this order, once its card is there. */
export function useRankingOf(codes: string[]): Ranked[] | undefined {
  return useSyncExternalStore(subscribe, () => rankings.get(keyOf(codes)), () => undefined);
}
