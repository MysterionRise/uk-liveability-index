import { afterEach, describe, expect, it, vi } from "vitest";

import { ApiError, compareAreas, fetchProfile, generateProfile, runSql, searchPlaces } from "./api";

const answer = (body: string | null, status = 200) => vi.stubGlobal("fetch", async () => new Response(body, { status }));

const CALLS = {
  search: { call: () => searchPlaces("Leeds"), good: [{ kind: "place", name: "Leeds" }] },
  profile: { call: () => fetchProfile("E01011350"), good: { lsoa21cd: "E01011350", preset: "balanced", themes: [], key_facts: [] } },
  comparison: { call: () => compareAreas(["E01011350"]), good: { areas: [], theme_labels: {} } },
  SQL: { call: () => runSql("SELECT 1"), good: { columns: ["1"], rows: [[1]], truncated: false } },
  "built profile": { call: () => generateProfile("a family", "en-GB"), good: { name: "Family", theme_weights: {} } },
} as const;

describe("a reply of the API", () => {
  afterEach(() => vi.unstubAllGlobals());

  for (const [name, { call, good }] of Object.entries(CALLS)) {
    const whole = JSON.stringify(good);
    it(`with the ${name} is taken when it is whole`, async () => {
      answer(whole);
      await expect(call()).resolves.toEqual(good);
    });

    // Each of these was handed on as `{}` or as it stood, and the page fell over on the first
    // field it looked for (#365)
    it.each([
      ["empty", "", 200],
      ["no content", null, 204],
      ["a page of HTML", "<!doctype html><title>Sign in to the Wi-Fi</title>", 200],
      ["cut at half", whole.slice(0, whole.length / 2), 200],
      ["{}", "{}", 200],
      ["null", "null", 200],
      ["text", '"ok"', 200],
    ])(`with no ${name} in it is an error: %s`, async (_what, body, status) => {
      answer(body, status);
      const error = await call().then(
        () => null,
        (e: unknown) => e,
      );
      expect(error).toBeInstanceOf(ApiError);
      expect((error as ApiError).message).toBe(`HTTP ${status}, unreadable`);
      expect((error as ApiError).status).toBe(status);
    });
  }

  it("that is a refusal keeps the API's words, or its status where it has none", async () => {
    answer(JSON.stringify({ detail: "No area found for Atlantis" }), 404);
    await expect(fetchProfile("Atlantis")).rejects.toThrow("No area found for Atlantis");
    for (const body of ["<h1>Bad gateway</h1>", "", "null"]) {
      answer(body, 502);
      await expect(fetchProfile("Leeds")).rejects.toThrow(/^HTTP 502$/);
    }
  });
});
