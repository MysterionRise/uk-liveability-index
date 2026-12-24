import { readFileSync } from "node:fs";
import path from "node:path";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { type Manifest, loadBuild, loadManifest, loadScores } from "./data";

const serve = (name: string) => readFileSync(path.join(import.meta.dirname, "../../fixtures/demo/serve", name));
const manifest = JSON.parse(serve("manifest.json").toString()) as Manifest;
const file = new Uint8Array(serve("scores.parquet"));

/** Scored measures without a single value in a build whose nations have them. */
const bare = (data: Awaited<ReturnType<typeof loadScores>>) =>
  manifest.scored_indicators.filter((id) => data.indicators[id].every((v) => Number.isNaN(v)));

/** Stands in for the server of the pack; `cut` is what becomes of the body of try n. */
function server(cut: (whole: Uint8Array, n: number, range: string | null) => Uint8Array | Error) {
  const asked: { range: string | null; cache?: RequestCache }[] = [];
  vi.stubGlobal("fetch", async (_url: string, init?: RequestInit) => {
    const range = new Headers(init?.headers).get("range");
    asked.push({ range, cache: init?.cache });
    const [from, to] = range ? range.replace("bytes=", "").split("-").map(Number) : [0, file.length - 1];
    const body = cut(file.slice(from, to + 1), asked.length, range);
    if (body instanceof Error) throw body;
    return new Response(body as BodyInit, { status: range ? 206 : 200 });
  });
  return asked;
}

describe("the scores file", () => {
  beforeEach(() => vi.useFakeTimers());
  afterEach(() => {
    vi.useRealTimers();
    vi.unstubAllGlobals();
  });
  const load = async () => {
    const result = loadScores(manifest).then(
      (data) => ({ data, error: null }),
      (error: Error) => ({ data: null, error }),
    );
    await vi.runAllTimersAsync();
    return result;
  };

  it("is asked for whole: a range of it can come back empty from the browser's cache (#500)", async () => {
    // What Chromium's cache does with ranges it has seen: the right status and no body
    const asked = server((part, _n, range) => (range && !range.startsWith(`bytes=${file.length - 524288}`) ? part.slice(0, 0) : part));
    const { data, error } = await load();
    expect(error).toBeNull();
    expect(bare(data!)).toEqual([]);
    expect(data!.n).toBe(manifest.lsoa_count);
    expect(asked).toHaveLength(1);
  });

  it("is asked for again, past the cache, when it comes cut short or not at all", async () => {
    const asked = server((whole, n) => (n === 1 ? whole.slice(0, whole.length / 2) : n === 2 ? new Error("Failed to fetch") : whole));
    const { data, error } = await load();
    expect(error).toBeNull();
    expect(bare(data!)).toEqual([]);
    expect(asked.map((a) => a.cache)).toEqual([undefined, "reload", "reload"]);
  });

  it("is given up after some tries, with what was wrong", async () => {
    const start = Date.now();
    const times: number[] = [];
    server((whole) => {
      times.push((Date.now() - start) / 1000);
      return whole.slice(0, 1000);
    });
    const { error } = await load();
    expect(error?.message).toBe(`scores.parquet: 1000 of ${file.length} bytes`);
    // Soon after a hiccup, and still there when the app takes a quarter of a minute to restart
    expect(times).toEqual([0, 1, 3, 7, 15]);
  });

  // Its length and both its ends are right, and the middle is not: the browser kept that copy,
  // and found it again on "Try again" and on a reload
  it("is asked for once more, past the cache, when it cannot be read", async () => {
    const spoilt = (whole: Uint8Array) => whole.fill(0xff, 4, whole.length - 8);
    const asked = server((whole, n) => (n === 1 ? spoilt(whole) : whole));
    const { data, error } = await load();
    expect(error).toBeNull();
    expect(bare(data!)).toEqual([]);
    expect(asked.map((a) => a.cache)).toEqual([undefined, "reload"]);

    // The server's own copy is damaged: that is no better for four more downloads
    const again = server(spoilt);
    expect((await load()).error).toMatchObject({ reason: "damaged", message: expect.stringContaining("scores.parquet can't be read") });
    expect(again).toHaveLength(2);
  });

  // A pack that is replaced between the two requests, or whose manifest is wrong: the file is
  // whole, and four downloads of 12 MB made it no better
  describe("of another build than the manifest", () => {
    const of = (bytes: number, sha256: string) =>
      ({ ...manifest, files: { ...manifest.files, "scores.parquet": { ...manifest.files!["scores.parquet"], bytes, sha256 } } }) as Manifest;
    const old = of(file.length - 458, "a".repeat(64));
    const build = async (served: Manifest) => {
      const asked: string[] = [];
      vi.stubGlobal("fetch", async (url: string) => {
        asked.push(url.replace(/^.*\/|\?.*$/g, ""));
        return new Response(url.includes("manifest.json") ? JSON.stringify(served) : (file as BodyInit));
      });
      const result = loadBuild(old).then(
        (found) => ({ ...found, error: null }),
        (error: Error) => ({ manifest: null, scores: null, error }),
      );
      await vi.runAllTimersAsync();
      return { ...(await result), asked };
    };

    it("is taken with the manifest that is there now", async () => {
      const now = of(file.length, "b".repeat(64));
      const found = await build(now);
      expect(found.error).toBeNull();
      expect(found.manifest).toEqual(JSON.parse(JSON.stringify(now)));
      expect(bare(found.scores!)).toEqual([]);
      expect(found.asked).toEqual(["scores.parquet", "manifest.json", "scores.parquet"]);
    });

    it("is an error after one download when the manifest stays as it was", async () => {
      const found = await build(old);
      expect(found.error?.message).toBe(`scores.parquet: ${file.length} bytes, and the manifest is about one of ${file.length - 458}`);
      expect(found.asked).toEqual(["scores.parquet", "manifest.json"]);
    });
  });
});

describe("the manifest", () => {
  beforeEach(() => vi.useFakeTimers());
  afterEach(() => {
    vi.useRealTimers();
    vi.unstubAllGlobals();
  });
  const good = () => new Response(serve("manifest.json").toString());

  /** Loads it from a server that gives these replies in turn, the last one for good. */
  async function load(...replies: (() => Response)[]) {
    const fetch = vi.fn(async () => (replies.length > 1 ? replies.shift()! : replies[0])());
    vi.stubGlobal("fetch", fetch);
    const result = loadManifest().then(
      (m) => ({ manifest: m, error: null }),
      (error: Error & { reason?: string }) => ({ manifest: null, error }),
    );
    await vi.runAllTimersAsync();
    return { ...(await result), asked: fetch.mock.calls.length };
  }
  const refused = (status: number) => () => new Response("", { status });
  const lost = () => {
    throw new TypeError("Failed to fetch");
  };

  it("is asked for again when it is refused or lost (#367)", async () => {
    for (const bad of [refused(502), refused(404), lost, () => new Response("<html>")]) {
      const { manifest: found, asked } = await load(bad, good);
      expect(found?.lsoa_count).toBe(manifest.lsoa_count);
      expect(asked).toBe(2);
    }
  });

  it("is given up after three tries, with what there is to do about it", async () => {
    expect(await load(refused(502))).toMatchObject({ asked: 3, error: { message: "manifest.json: HTTP 502", reason: "other" } });
    expect(await load(refused(404))).toMatchObject({ asked: 3, error: { message: "manifest.json: HTTP 404", reason: "replaced" } });
    expect(await load(lost)).toMatchObject({ asked: 3, error: { message: "Failed to fetch" } });
  });

  it("is not some other JSON, which is nothing to say a schema of", async () => {
    for (const other of ["{}", "null", '{"detail":"starting"}']) {
      expect(await load(() => new Response(other))).toMatchObject({ asked: 3, error: { message: "manifest.json: not a manifest", reason: "other" } });
      expect(await load(() => new Response(other), good)).toMatchObject({ asked: 2, error: null });
    }
  });

  it("of another layout is not asked for again: it stays what it is", async () => {
    const other = () => new Response(JSON.stringify({ ...manifest, schema_version: 999 }));
    expect(await load(other)).toMatchObject({ asked: 1, error: { reason: "schema" } });
  });
});
