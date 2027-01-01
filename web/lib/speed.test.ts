import { describe, expect, it } from "vitest";

import { LIMIT, type Pair, another, ratioOf } from "@/e2e/speed";

const pairs = (work: number[], yardstick: number[]): Pair[] => work.map((ms, i) => ({ work: ms, yardstick: yardstick[i] }));
// Recolouring the map on GitHub's machines, one after the other: a run that failed, and the five
// before it, of the same page
const FAILED = pairs([28, 31, 30, 51, 50], [21, 24, 14, 35, 9]);
const BEFORE = [
  pairs([52, 46, 16, 49, 30], [14, 10, 25, 21, 19]),
  pairs([46, 152, 44, 41, 20], [132, 25, 31, 23, 13]),
  pairs([23, 33, 35, 19, 24], [19, 22, 31, 20, 10]),
  pairs([42, 34, 32, 31, 19], [20, 12, 10, 17, 17]),
  pairs([41, 19, 20, 15, 25], [13, 15, 16, 12, 28]),
];
/** The pairs that are taken, of those there are. */
const taken = (all: Pair[]) => {
  const some: Pair[] = [];
  while (another(some)) some.push(all[some.length]);
  return some;
};

describe("the speed of the page against a yardstick (#688)", () => {
  it("is measured on where five pairs say too slow, and more of them do not", () => {
    expect(ratioOf(FAILED)).toBeGreaterThan(LIMIT);
    const some = taken([...FAILED, ...BEFORE.flat()]);
    expect(some).toHaveLength(8);
    expect(ratioOf(some)).toBeLessThan(2);
  });

  it("takes five pairs where they are enough", () => {
    for (const run of BEFORE) expect(taken(run)).toHaveLength(5);
  });

  it("stays too slow where the page is three times as slow, and there is an end to it", () => {
    const slow = [...BEFORE.flat()].map(({ work, yardstick }) => ({ work: 3 * work, yardstick }));
    const some = taken([...slow, ...slow]);
    expect(some).toHaveLength(25);
    expect(ratioOf(some)).toBeGreaterThan(LIMIT);
  });
});
