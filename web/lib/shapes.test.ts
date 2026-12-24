import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { askForShapesAgain, shapesTrouble, untilItComes } from "./shapes";

/** A request that is refused `times` times. */
function refusing(times: number) {
  const seen = { asked: 0, mended: false };
  const ask = async () => {
    if (++seen.asked <= times && !seen.mended) throw new Error("Bad response code: 502");
    return "a tile";
  };
  return { seen, ask };
}

describe("a request for the map's shapes", () => {
  beforeEach(() => {
    vi.useFakeTimers();
    vi.spyOn(console, "warn").mockImplementation(() => {});
  });
  afterEach(() => {
    vi.useRealTimers();
    vi.restoreAllMocks();
  });

  it("is made again after a refusal, without a word", async () => {
    const { ask, seen } = refusing(2);
    const tile = untilItComes(ask, new AbortController().signal);
    await vi.advanceTimersByTimeAsync(3_000);
    expect(await tile).toBe("a tile");
    expect(seen.asked).toBe(3);
    expect(shapesTrouble()).toBeNull();
  });

  it("waits for the visitor after its last try, together with the others", async () => {
    const [one, two] = [refusing(Infinity), refusing(Infinity)];
    const tiles = [one, two].map(({ ask }) => untilItComes(ask, new AbortController().signal));
    await vi.advanceTimersByTimeAsync(60_000);
    expect([one.seen.asked, two.seen.asked]).toEqual([5, 5]);
    expect(shapesTrouble()).toEqual({ retrying: false, message: "Bad response code: 502" });

    one.seen.mended = true;
    askForShapesAgain();
    expect(shapesTrouble()?.retrying).toBe(true);
    expect(await tiles[0]).toBe("a tile");
    // The other goes through its pauses again
    expect(shapesTrouble()?.retrying).toBe(true);
    await vi.advanceTimersByTimeAsync(15_000);
    expect(two.seen.asked).toBe(10);
    expect(shapesTrouble()?.retrying).toBe(false);

    two.seen.mended = true;
    askForShapesAgain();
    await Promise.all(tiles);
    expect(shapesTrouble()).toBeNull();
  });

  it("is forgotten when the map lets go of it, waiting or not", async () => {
    for (const time of [500, 60_000]) {
      const map = new AbortController();
      const { ask, seen } = refusing(Infinity);
      const tile = untilItComes(ask, map.signal).catch(() => "gone");
      await vi.advanceTimersByTimeAsync(time);
      const { asked } = seen;
      map.abort();
      await vi.advanceTimersByTimeAsync(60_000);
      expect(await tile).toBe("gone");
      expect(seen.asked).toBe(asked);
      expect(shapesTrouble()).toBeNull();
    }
  });
});
