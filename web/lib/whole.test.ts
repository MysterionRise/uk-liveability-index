import { describe, expect, it } from "vitest";

import type { AreaProfile, ThemeScore } from "./contracts.gen";
import type { Manifest, ScoreData } from "./data";
import { DEFAULT_STATE } from "./state";
import { extremes, weightingOf, wholeOf } from "./whole";

// Two themes of one measure each; three small areas of Sale, one elsewhere, and two in a
// Northern Irish council, which have no neighbourhood over them and no climate score
const manifest = {
  default_preset: "balanced",
  presets: {
    balanced: { themes: { safety: 1, climate: 1 }, indicators: {} },
    calm: { themes: { safety: 3, climate: 1 }, indicators: {} },
  },
  themes: { safety: {}, climate: {} },
  indicators: [
    { id: "crime", theme: "safety", weight: 1 },
    { id: "sun", theme: "climate", weight: 1 },
  ],
  scored_indicators: ["crime", "sun"],
  geography: { nations: { E: {}, N: { theme_gaps: ["climate"] } } },
} as unknown as Manifest;

const codes = ["E1", "E2", "E3", "E4", "N1", "N2"];
const scores = {
  indicators: { crime: Float64Array.of(80, 40, 20, 0, 60, 30), sun: Float64Array.of(60, 60, 60, 60, 20, 90) },
  msoa: ["Sale", "Sale", "Sale", "Hale", "N1", "N2"],
  lad: ["Trafford", "Trafford", "Trafford", "Trafford", "Down", "Down"],
  population: Float64Array.of(1000, 1000, 2000, 5000, 3000, 1000),
  nation: ["E", "E", "E", "E", "N", "N"],
  index: new Map(codes.map((c, i) => [c, i])),
} as unknown as ScoreData;

const profile = (rest: Partial<AreaProfile>) =>
  ({ lsoa21cd: "E1", neighbourhood: "Sale Central", local_authority: "Trafford", nation: "E", preset: "balanced", overall: 70, ...rest }) as AreaProfile;

describe("the place a small area is a part of", () => {
  it("scores the mean of its small areas by population, under the card's preset", () => {
    // 70, 50 and 40 (twice the people)
    expect(wholeOf(profile({}), DEFAULT_STATE, manifest, scores)).toEqual({ name: "Sale Central", overall: 50 });
    // 75, 45 and 30, though the page is on another preset
    expect(wholeOf(profile({ preset: "calm", overall: 75 }), DEFAULT_STATE, manifest, scores).overall).toBe(45);
  });

  it("is the council where a small area has no neighbourhood over it (#294)", () => {
    // 60 and 30, three to one
    const holywood = profile({ lsoa21cd: "N1", neighbourhood: undefined, local_authority: "Down", nation: "N", overall: 60 });
    expect(wholeOf(holywood, DEFAULT_STATE, manifest, scores)).toEqual({ name: "Down", overall: 52.5 });
  });

  it("takes the page's own weights for a card that was made with them", () => {
    const page = { ...DEFAULT_STATE, theme_weights: { safety: 3 } };
    expect(wholeOf(profile({ preset: "balanced (adjusted)", overall: 75 }), page, manifest, scores).overall).toBe(45);
    // The page's weights were changed after this one
    expect(wholeOf(profile({}), page, manifest, scores).overall).toBe(50);
  });

  it("has a name and no score where the weights known here are not the card's", () => {
    const moved = { ...DEFAULT_STATE, theme_weights: { safety: 2 } };
    const before = profile({ preset: "balanced (adjusted)", overall: 75 });
    expect(wholeOf(before, moved, manifest, scores)).toEqual({ name: "Sale Central", overall: null });
    expect(wholeOf(before, { ...moved, preset: "calm" }, manifest, scores).overall).toBeNull();
  });

  it("has a name and no score before the scores are here, or for an area without one", () => {
    const none = { name: "Sale Central", overall: null };
    expect(wholeOf(profile({}), DEFAULT_STATE, manifest, null)).toEqual(none);
    expect(wholeOf(profile({}), DEFAULT_STATE, null, scores)).toEqual(none);
    expect(wholeOf(profile({ overall: null }), DEFAULT_STATE, manifest, scores)).toEqual(none);
  });
});

describe("a card's weights", () => {
  it("are the preset's for a card that says no more, whatever the page has", () => {
    const page = { ...DEFAULT_STATE, theme_weights: { safety: 3 } };
    expect(weightingOf(profile({}), page).theme_weights).toEqual(DEFAULT_STATE.theme_weights);
    expect(weightingOf(profile({ preset: "balanced (adjusted)" }), page)).toBe(page);
  });
});

describe("the themes named under the band", () => {
  const themes = (ranks: Record<string, number | null>) =>
    Object.entries(ranks).map(([theme, percentile]) => ({ theme, percentile }) as ThemeScore);
  const named = (ranks: Record<string, number | null>, weights?: Record<string, number>) =>
    extremes(themes(ranks), (th) => th.percentile, weights ?? Object.fromEntries(Object.keys(ranks).map((t) => [t, 1])));

  it("are the two furthest out each way", () => {
    expect(named({ a: 91, b: 99, c: 95, d: 8, e: 0, f: 3, g: 50 })).toEqual({ best: ["b", "c"], lowest: ["e", "f"] });
  });

  it("are past the tenth, not at it", () => {
    expect(named({ a: 90, b: 10, c: null })).toEqual({ best: [], lowest: [] });
  });

  it("weigh at least a half", () => {
    expect(named({ a: 1, b: 2, c: 99 }, { a: 0.25, b: 0.5 })).toEqual({ best: [], lowest: ["b"] });
  });
});
