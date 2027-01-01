/** The speed of a piece of work of the page, set against a yardstick: other work of the same size
 * in the same page, both in ms. */
export interface Pair {
  work: number;
  yardstick: number;
}

/** More than this many yardsticks is too slow. */
export const LIMIT = 3;
const [FEWEST, MOST] = [5, 25];

/** Other work on the machine only ever adds to a time, so the shortest of each counts. */
export const ratioOf = (pairs: Pair[]) => Math.min(...pairs.map((p) => p.work)) / Math.min(...pairs.map((p) => p.yardstick));

/** Whether to measure once more. With a few pairs one of the two can be at its true time and the
 * other not yet, which says "too slow" of a page that is not (#688). More of them bring both down
 * to it, and a page that is too slow stays so however many there are. */
export const another = (pairs: Pair[]) => pairs.length < FEWEST || (ratioOf(pairs) >= LIMIT && pairs.length < MOST);
