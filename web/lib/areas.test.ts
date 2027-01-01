import { describe, expect, it, vi } from "vitest";

import { boxOf, neighbourhoodMeans, neighbourhoodsIn, overallOf, tierOf } from "./areas";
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
  rucClass: ["rural", "urban", "rural", "town", "urban"],
  index: new Map(codes.map((c, i) => [c, i])),
} as unknown as ScoreData;

describe("the neighbourhoods of a build", () => {
  it("are of the kind that most of their residents live in", () => {
    const { rucClass, ...rest } = neighbourhoodsIn(scores);
    expect(rest).toEqual({ codes: ["E02000001", "E02000002", "N21000001"], of: Uint32Array.of(0, 0, 0, 1, 2), nation: ["E", "E", "N"] });
    expect(rucClass).toEqual(["rural", "town", "urban"]);
    // Two small areas in the country have fewer people than one in town; and as many as another
    const where = (people: number[], rucClass: string[]) => neighbourhoodsIn({ ...scores, rucClass, population: Float64Array.from(people) }).rucClass[0];
    expect(where([1000, 2500, 1000, 1, 1], ["rural", "urban", "rural", "", ""])).toBe("urban");
    expect(where([1000, 2000, 1000, 1, 1], ["urban", "town", "urban", "", ""])).toBe("town");
  });

  it("have the mean of their small areas by residents, and none without one", () => {
    expect([...neighbourhoodMeans(scores.indicators.crime, scores)]).toEqual([40, NaN, 60.26]);
    // Those without a figure are left out, and not counted as 0
    expect(neighbourhoodMeans(Float64Array.of(NaN, 40, 20, 5, 5), scores)[0]).toBeCloseTo(80 / 3, 6);
  });

  it("have a single measure in whole hundredths, as their small areas have it (#668)", () => {
    // 99.99 and 100 in equal parts are 99.995, and that is 100.00; 99.98 and 100 are 99.99
    const halves = { ...scores, population: Float64Array.of(1500, 750, 750, 905, 3000) };
    const mean = (...[a, b, c]: number[]) => [...neighbourhoodMeans(Float64Array.of(a, b, c, NaN, 60.26), halves, { hundredths: true })];
    expect(mean(99.99, 100, 100)).toEqual([100, NaN, 60.26]);
    expect(mean(99.98, 100, 100)[0]).toBe(99.99);
    expect(neighbourhoodMeans(Float64Array.of(99.99, 100, 100, 5, 5), halves)[0]).toBe(99.995);
  });

  it("are level with the same figure, whatever the last digits of their sums", () => {
    // The mean of the first three comes to 66.66999999999999
    const same = { ...scores, population: Float64Array.of(1111, 1222, 1333, 905, 3000) };
    expect([...neighbourhoodMeans(new Float64Array(5).fill(66.67), same)]).toEqual([66.67, 66.67, 66.67]);
  });
});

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

describe("what the page asks the API of an area by its code", () => {
  const profile = {
    lsoa21cd: "E01000001", lsoa_name: "Trafford 001A", neighbourhood: "Sale", local_authority: "Trafford", key_facts: [{ id: "house_price", value: 300000 }],
    resolved_from: { kind: "msoa", code: "E02000001", name: "Sale", median_price: 285000 },
  } as unknown as AreaProfile;

  it("has the price of the area itself, not of the small area on its card", () => {
    expect(factsOf("E02000001", profile)).toMatchObject({ council: "Trafford", price: 285000 });
    expect(factsOf("E01000001", profile)).toMatchObject({ council: "Trafford", price: 300000 });
    // Ireland has none
    const irish = { ...profile, key_facts: [], resolved_from: { ...profile.resolved_from, median_price: null } } as AreaProfile;
    expect([factsOf("E02000001", irish).price, factsOf("E01000001", irish).price]).toEqual([null, null]);
  });

  it("has the price and the name of a neighbourhood from the card of all of it (#256)", () => {
    const whole = { ...profile, level: "msoa", code: "E02000001", resolved_from: null, key_facts: [{ id: "house_price", value: 285000 }] } as unknown as AreaProfile;
    expect(factsOf("E02000001", whole)).toEqual({ name: "Sale, Trafford", title: "Sale, Trafford", council: "Trafford", price: 285000 });
  });

  it("has the area's own name, and a small area's beside its neighbourhood's, which heads its card", () => {
    const named = (code: string, of: object = {}) => {
      const { name, title } = factsOf(code, { ...profile, ...of } as AreaProfile);
      return [name, title];
    };
    expect(named("E02000001")).toEqual(["Sale, Trafford", "Sale, Trafford"]);
    // The other way round, "Sale, Trafford (Trafford 001A)", the assistant's tools found none (#407)
    expect(named("E01000001")).toEqual(["Trafford 001A (Sale)", "Sale, Trafford"]);
    // Two councils have a Hillhead - 01
    expect(named("S01017537", { lsoa21cd: "S01017537", lsoa_name: "Hillhead - 01", neighbourhood: "Hillhead", local_authority: "Glasgow City", resolved_from: null }))
      .toEqual(["Hillhead - 01 (Hillhead), Glasgow City", "Hillhead, Glasgow City"]);
    expect(named("E08000001", { resolved_from: { kind: "lad", code: "E08000001", name: "Trafford" } })).toEqual(["Trafford", "Trafford"]);
    // Northern Ireland's small areas are their own neighbourhoods
    expect(named("N21000001", { lsoa21cd: "N21000001", lsoa_name: "Botanic_A", neighbourhood: null, local_authority: "Belfast", resolved_from: null }))
      .toEqual(["Botanic_A, Belfast", "Botanic_A, Belfast"]);
  });
});

it("a name has its council beside it unless it says it already", () => {
  expect(withCouncil("Headingley", "Leeds")).toBe("Headingley, Leeds");
  expect(withCouncil("Leeds 044A (Headingley)", "Leeds")).toBe("Leeds 044A (Headingley)");
  expect(withCouncil("Leeds", "Leeds")).toBe("Leeds");
  expect(withCouncil("Headingley", null)).toBe("Headingley");
  // By whole words: "Arun" is a part of one in "Arundel" (#603)
  expect(withCouncil("Arundel", "Arun")).toBe("Arundel, Arun");
  expect(withCouncil("Sutton St Mary's & Ashfields", "Ashfield")).toBe("Sutton St Mary's & Ashfields, Ashfield");
  expect(withCouncil("Port Laoise (Tuath)", "Laois")).toBe("Port Laoise (Tuath), Laois");
  expect(withCouncil("Welwyn & Hatfield Garden Village", "Welwyn Hatfield")).toBe("Welwyn & Hatfield Garden Village, Welwyn Hatfield");
  expect(withCouncil("York City Centre", "York")).toBe("York City Centre");
  expect(withCouncil("Leeds 034A (Chapel Allerton North)", "Leeds")).toBe("Leeds 034A (Chapel Allerton North)");
  expect(withCouncil("Hull, City of: Old Town", "Hull, City of")).toBe("Hull, City of: Old Town");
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
