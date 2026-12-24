import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { askForShapesAgain, onShapesTrouble, shapesTrouble, untilItComes } from "./shapes";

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
    await vi.advanceTimersByTimeAsync(30_000);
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

  it("is made once a minute without a word while the message stands, and takes it away", async () => {
    const { ask, seen } = refusing(Infinity);
    const tile = untilItComes(ask, new AbortController().signal);
    await vi.advanceTimersByTimeAsync(15_000);
    expect(seen.asked).toBe(5);
    const said = shapesTrouble();
    const heard = vi.fn();
    const deafen = onShapesTrouble(heard);
    await vi.advanceTimersByTimeAsync(120_000);
    expect(seen.asked).toBe(7);
    expect(shapesTrouble()).toBe(said);
    expect(heard).not.toHaveBeenCalled();
    seen.mended = true;
    await vi.advanceTimersByTimeAsync(60_000);
    expect(await tile).toBe("a tile");
    expect(shapesTrouble()).toBeNull();
    deafen();
  });

  it("is forgotten at once when the map lets go of it: between tries, waiting, or asked for again", async () => {
    for (const [time, press] of [[500, false], [30_000, false], [30_000, true]] as const) {
      const map = new AbortController();
      const { ask, seen } = refusing(Infinity);
      const tile = untilItComes(ask, map.signal).catch(() => "gone");
      await vi.advanceTimersByTimeAsync(time);
      if (press) askForShapesAgain();
      await vi.advanceTimersByTimeAsync(500);
      const { asked } = seen;
      map.abort();
      expect(await tile).toBe("gone");
      expect(shapesTrouble()).toBeNull();
      await vi.advanceTimersByTimeAsync(120_000);
      expect(seen.asked).toBe(asked);
      expect(shapesTrouble()).toBeNull();
    }
  });
});
