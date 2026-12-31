import { describe, expect, it, vi } from "vitest";

import { boxOf, overallOf, tierOf } from "./areas";
import { withCouncil } from "./cards";
import type { AreaProfile } from "./contracts.gen";
import type { Manifest, ScoreData } from "./data";
import { factsOf } from "./savedFacts";
import { DEFAULT_STATE } from "./state";

vi.mock("@/components/AppData", () => ({ useData: () => ({ manifest: null, scores: null }) }));

// Two themes of one measure each: three small areas of Sale, one of another neighbourhood of the
// same council, and one of Northern Ireland, which is its own neighbourhood
const manifest = {
  default_preset: "balanced",
  presets: { balanced: { themes: { safety: 1, climate: 1 }, indicators: {} } },
  themes: { safety: {}, climate: {} },
  indicators: [{ id: "crime", theme: "safety", weight: 1 }, { id: "sun", theme: "climate", weight: 1 }],
  scored_indicators: ["crime", "sun"],
  geography: { nations: { E: {}, N: {} } },
} as unknown as Manifest;
const codes = ["E01000001", "E01000002", "E01000003", "E01000004", "N21000001"];
const scores = {
  indicators: { crime: Float64Array.of(80, 40, 20, NaN, 60.26), sun: Float64Array.of(60, 60, 60, NaN, 60.26) },
  msoa: ["E02000001", "E02000001", "E02000001", "E02000002", "N21000001"],
  lad: ["E08000001", "E08000001", "E08000001", "E08000001", "N09000001"],
  population: Float64Array.of(1000, 1000, 2000, 5000, 3000),
  nation: ["E", "E", "E", "E", "N"],
  index: new Map(codes.map((c, i) => [c, i])),
} as unknown as ScoreData;

describe("an area of any tier, by its code", () => {
  it("has the tier that the build gives it", () => {
    const tiers = ["E01000001", "E02000001", "E08000001", "N21000001", "N09000001", "E02999999", "LS6"].map((c) => tierOf(scores, c));
    expect(tiers).toEqual(["lsoa", "msoa", "lad", "lsoa", "lad", undefined, undefined]);
  });

  it("scores what the API gives for it, to the digits of its tier", () => {
    const overall = overallOf(["E01000001", "E02000001", "E08000001", "N21000001", "LS6"], DEFAULT_STATE, manifest, scores);
    // 70, 50 and 40 (twice the people); the fourth small area has no figure and weighs nothing
    expect([...overall]).toEqual([["E01000001", 70], ["E02000001", 50], ["E08000001", 50], ["N21000001", 60.3]]);
    // Three to one for the sunshine
    const sunny = overallOf(["E02000001"], { ...DEFAULT_STATE, theme_weights: { climate: 3 } }, manifest, scores);
    expect(sunny.get("E02000001")).toBe(55);
  });

  it("has no score where none of its small areas has one", () => {
    expect([...overallOf(["E01000004", "E02000002"], DEFAULT_STATE, manifest, scores).values()]).toEqual([null, null]);
  });
});

it("a saved area's price is that of the area itself, not of the small area on its card", () => {
  const profile = {
    lsoa21cd: "E01000001", local_authority: "Trafford", key_facts: [{ id: "house_price", value: 300000 }],
    resolved_from: { kind: "msoa", code: "E02000001", name: "Sale", median_price: 285000 },
  } as unknown as AreaProfile;
  expect(factsOf("E02000001", profile)).toEqual({ council: "Trafford", price: 285000 });
  expect(factsOf("E01000001", profile)).toEqual({ council: "Trafford", price: 300000 });
  // Ireland has none
  const irish = { ...profile, key_facts: [], resolved_from: { ...profile.resolved_from, median_price: null } } as AreaProfile;
  expect([factsOf("E02000001", irish).price, factsOf("E01000001", irish).price]).toEqual([null, null]);
});

it("a name has its council beside it unless it says it already", () => {
  expect(withCouncil("Headingley", "Leeds")).toBe("Headingley, Leeds");
  expect(withCouncil("Leeds 044A (Headingley)", "Leeds")).toBe("Leeds 044A (Headingley)");
  expect(withCouncil("Leeds", "Leeds")).toBe("Leeds");
  expect(withCouncil("Headingley", null)).toBe("Headingley");
});

it("the box of an area is that of the place with its code, or one around its centre", async () => {
  const places = [{ code: "E02000009", bbox: [1, 1, 2, 2] }, { code: "E02000001", centre: { lat: 53, lon: -2 } }];
  vi.stubGlobal("fetch", async () => new Response(JSON.stringify(places)));
  expect(await boxOf("E02000001")).toEqual([-2.02, 52.988, -1.98, 53.012]);
  expect(await boxOf("E02000009")).toEqual([1, 1, 2, 2]);
  vi.stubGlobal("fetch", async () => new Response("[]"));
  expect(await boxOf("E02000001")).toBeNull();
  vi.unstubAllGlobals();
});
