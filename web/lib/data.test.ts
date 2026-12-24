import { readFileSync } from "node:fs";
import path from "node:path";
import { describe, expect, it } from "vitest";

import {
  type Manifest,
  SCHEMA_VERSION,
  assertSchema,
  coverageName,
  coverageShape,
  demoCities,
  nationsWithValues,
  scoredIndicators,
  themeGaps,
} from "./data";
import { MIN_THEME_COVERAGE, scoreLsoas } from "./scoring";

describe("data pack schema check", () => {
  it("accepts the version this app reads", () => {
    expect(() =>
      assertSchema({ schema_version: SCHEMA_VERSION }),
    ).not.toThrow();
  });

  it("names the versions and the fix for an old or newer pack", () => {
    expect(() => assertSchema({})).toThrow(
      `Data pack schema v1 is older than this app reads (v${SCHEMA_VERSION}): ` +
        "make down, make data-download, make up",
    );
    // A pack newer than the app: data-download would fetch it again, so not that (#326)
    expect(() => assertSchema({ schema_version: SCHEMA_VERSION + 1 })).toThrow(
      `is newer than this app reads (v${SCHEMA_VERSION}): update the app`,
    );
    expect(() => assertSchema({ schema_version: SCHEMA_VERSION + 1 })).toThrow(
      `schema v${SCHEMA_VERSION + 1}`,
    );
  });
});

describe("nationsWithValues: the nations a layer has a figure in", () => {
  // The demo's manifest is the whole catalogue with all five nations; one area of each,
  // with a figure for every measure its nation has
  const manifest = JSON.parse(
    readFileSync(path.resolve(import.meta.dirname, "../../fixtures/demo/serve/manifest.json"), "utf8"),
  ) as Manifest;
  const { active, nations } = manifest.geography;
  const scored = scoredIndicators(manifest);
  const norms = Object.fromEntries(
    scored.map((i) => [i.id, Float64Array.from(active, (n) => (i.coverage?.includes(n) ? 50 : NaN))]),
  );
  const themes = [...new Set(scored.map((i) => i.theme))];
  const scores = (weights: Record<string, number>) =>
    scoreLsoas(norms, scored, weights, {}, MIN_THEME_COVERAGE, active, themeGaps(manifest));
  const everywhere = scores(Object.fromEntries(themes.map((t) => [t, 1])));

  it("leaves out a nation with a gap in the theme (#357)", () => {
    const gapped = themes.filter((t) => active.some((n) => nations[n].theme_gaps?.includes(t)));
    expect(gapped.sort()).toEqual(["education", "housing"]);
    for (const theme of gapped) {
      const without = active.filter((n) => !nations[n].theme_gaps?.includes(theme));
      expect(nationsWithValues(everywhere.themes[theme].percentile, active, active), theme).toEqual(without);
    }
  });

  it("is null, for the whole build, where every nation has one", () => {
    expect(nationsWithValues(everywhere.overallPercentile, active, active)).toBeNull();
    expect(nationsWithValues(everywhere.themes.safety.percentile, active, active)).toBeNull();
  });

  it("follows the weights: with weight on schools alone, the overall is of three nations", () => {
    const schools = scores(Object.fromEntries(themes.map((t) => [t, t === "education" ? 1 : 0])));
    expect(nationsWithValues(schools.overallPercentile, active, active)).toEqual(["E", "W", "S"]);
    // With no weight anywhere nothing is drawn, and there is no nation to name
    const nothing = scores(Object.fromEntries(themes.map((t) => [t, 0])));
    expect(nationsWithValues(nothing.overallPercentile, active, active)).toBeNull();
  });
});

describe("coverageName groups the build's nations by country", () => {
  const nations = {
    E: { name: "England", country: "UK" },
    W: { name: "Wales", country: "UK" },
    S: { name: "Scotland", country: "UK" },
    N: { name: "Northern Ireland", country: "UK" },
    I: { name: "Ireland", country: "IE" },
  };
  const countries = {
    UK: { short: "the UK", nations: ["E", "W", "S", "N"] },
    IE: { short: "Ireland", nations: ["I"] },
  };
  const build = (active: string[]) =>
    ({ geography: { active, nations, countries } }) as unknown as Manifest;
  const t = (code: string) => ({ uk: "the UK", IE: "Ireland" })[code] ?? nations[code as keyof typeof nations].name;

  it("names a whole country, a cut of it, or both countries", () => {
    expect(coverageName(build(["E", "W", "S", "N"]), t)).toBe("the UK");
    expect(coverageName(build(["E", "W", "S", "N", "I"]), t)).toBe("the UK and Ireland");
    expect(coverageName(build(["I"]), t)).toBe("Ireland");
    expect(coverageName(build(["E", "W"]), t)).toBe("England and Wales");
    expect(coverageName(build(["S", "I"]), t)).toBe("Scotland and Ireland");
    expect(coverageName(build(["E", "W", "S", "N"]), t, undefined, ["N"])).toBe("Northern Ireland");
  });

  it("falls back to the UK without a manifest", () => {
    expect(coverageName(null)).toBe("the UK");
  });

  it("recognises the shapes the phrase catalogues have words for", () => {
    expect(coverageShape(build(["E", "W", "S", "N", "I"]))).toBe("uk_I");
    expect(coverageShape(build(["E", "W", "S", "N"]))).toBe("uk");
    expect(coverageShape(build(["I"]))).toBe("I");
    expect(coverageShape(build(["E", "W"]))).toBe("E_W");
    expect(coverageShape(build(["E", "S"]))).toBeNull();
  });
});

describe("demoCities names the cities of a demo dataset", () => {
  const cut = (councils: string[] | undefined, demo = true) =>
    ({ demo, demo_local_authorities: councils }) as unknown as Manifest;

  it("gives each council's city in the manifest's order", () => {
    expect(demoCities(cut(["W06000015", "E08000035"]))).toEqual([
      { council: "W06000015", city: "cardiff" },
      { council: "E08000035", city: "leeds" },
    ]);
  });

  it("names none on a full build, or when the manifest lists no councils", () => {
    expect(demoCities(null)).toEqual([]);
    expect(demoCities(cut(["E08000035"], false))).toEqual([]);
    expect(demoCities(cut(undefined))).toEqual([]);
  });

  it("names none on a cut with a council it has no city for, rather than leave it out", () => {
    // Manchester is not one of the demo's councils; nor is a name every object inherits
    expect(demoCities(cut(["E08000035", "E08000003"]))).toEqual([]);
    expect(demoCities(cut(["E08000035", "constructor"]))).toEqual([]);
  });

  it("knows every council of the demo dataset in the repository", () => {
    // A new demo_upper in config/nations.yaml needs its city here and in the catalogues
    const manifest = JSON.parse(
      readFileSync(path.resolve(import.meta.dirname, "../../fixtures/demo/serve/manifest.json"), "utf8"),
    ) as Manifest;
    expect(demoCities(manifest).map((c) => c.city)).toEqual([
      "leeds",
      "brighton",
      "cardiff",
      "edinburgh",
      "belfast",
      "dublin",
    ]);
  });
});
