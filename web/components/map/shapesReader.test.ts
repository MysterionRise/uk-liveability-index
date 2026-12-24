import { readFileSync } from "node:fs";
import path from "node:path";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { shapesTrouble } from "@/lib/shapes";

import { endRequests, shapesReader } from "./shapesReader";

const file = readFileSync(path.join(import.meta.dirname, "../../../fixtures/demo/serve/tiles/lad.pmtiles"));
// Britain and Ireland, at the councils' first zoom
const TILE = "pmtiles://http://data/tiles/lad.pmtiles/4/7/5";

/** Stands in for the server of the shapes, which refuses the first `refused` requests. */
function server(refused: number) {
  const asked: { from: number; cache?: RequestCache }[] = [];
  vi.stubGlobal("fetch", async (_url: string, init: RequestInit) => {
    const [from, to] = new Headers(init.headers).get("range")!.replace("bytes=", "").split("-").map(Number);
    asked.push({ from, cache: init.cache });
    return asked.length <= refused ? new Response("", { status: 502 }) : new Response(new Uint8Array(file.subarray(from, to + 1)), { status: 206 });
  });
  return asked;
}

describe("the reader of the map's shapes", () => {
  beforeEach(() => {
    vi.useFakeTimers();
    vi.spyOn(console, "warn").mockImplementation(() => {});
  });
  afterEach(() => {
    vi.useRealTimers();
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });
  const ask = (reader: ReturnType<typeof shapesReader>) =>
    reader({ url: TILE, type: "arrayBuffer" }, new AbortController()).then(
      ({ data }) => (data as Uint8Array).length,
      () => "ended",
    );

  it("asks for a file's header again after a refusal, and past the browser's cache from then on", async () => {
    const asked = server(1);
    const reader = shapesReader();
    const tiles = [ask(reader), ask(reader)];
    await vi.advanceTimersByTimeAsync(1_000);
    vi.useRealTimers();
    for (const size of await Promise.all(tiles)) expect(size).toBeGreaterThan(100);
    expect(asked[0]).toEqual({ from: 0, cache: undefined });
    expect(asked[1]).toEqual({ from: 0, cache: "reload" });
    // The two tiles share the second header, as they did the first
    expect(asked.filter(({ from }) => from === 0)).toHaveLength(2);
    expect(asked.slice(2).every(({ cache }) => cache === "reload")).toBe(true);
  });

  it("ends the requests of a map that is gone, between two tries and after the last", async () => {
    for (const time of [500, 30_000]) {
      const asked = server(Infinity);
      const tile = ask(shapesReader());
      await vi.advanceTimersByTimeAsync(time);
      expect(shapesTrouble() !== null).toBe(time === 30_000);
      const before = asked.length;
      endRequests();
      expect(await tile).toBe("ended");
      expect(shapesTrouble()).toBeNull();
      await vi.advanceTimersByTimeAsync(120_000);
      expect(asked).toHaveLength(before);
      expect(shapesTrouble()).toBeNull();
    }
  });
});
