"use client";

/** The rankings on the page, by the areas they list: the map puts a row's number on the outline
 * of its area (#405). The page's state holds the codes alone, and the outlines of a comparison
 * or of a search are no ranking's. */
import { useSyncExternalStore } from "react";

import type { Point, RankResult } from "./contracts.gen";

export interface Ranked {
  code: string;
  rank: number;
  centre: Point;
}

/** So many of a long conversation's are kept, the latest */
const KEPT = 50;
const rankings = new Map<string, Ranked[]>();
const listeners = new Set<() => void>();
const keyOf = (codes: string[]) => codes.join();
const subscribe = (changed: () => void) => {
  listeners.add(changed);
  return () => void listeners.delete(changed);
};

export function noteRanking(results: RankResult["results"]): void {
  const key = keyOf(results.map((r) => r.code));
  if (!key) return;
  const known = rankings.get(key);
  // The same list as before stays the same object, and comes last again
  rankings.delete(key);
  rankings.set(key, known ?? results.map(({ code, rank, centre }) => ({ code, rank, centre })));
  if (rankings.size > KEPT) rankings.delete(rankings.keys().next().value!);
  if (!known) listeners.forEach((changed) => changed());
}

/** The ranking that lists exactly these areas in this order, once its card is there. */
export function useRankingOf(codes: string[]): Ranked[] | undefined {
  return useSyncExternalStore(subscribe, () => rankings.get(keyOf(codes)), () => undefined);
}
