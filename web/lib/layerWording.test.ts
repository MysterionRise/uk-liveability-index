import { readFileSync } from "node:fs";
import path from "node:path";

import { createTranslator } from "next-intl";
import { describe, expect, it } from "vitest";

import en from "../messages/en.json";
import type { Manifest } from "./data";
import { hoverWording, layerReading, legendBase, legendEnds, ownNations } from "./layerWording";
import { levelAt } from "./mapLayers";

// The committed demo's manifest: the whole catalogue, with all five nations in the build
const manifest = JSON.parse(
  readFileSync(path.join(import.meta.dirname, "../../fixtures/demo/serve/manifest.json"), "utf8"),
) as Manifest;
const BASES = ["uk", "nation", "urban_rural"] as const;
const mapped = manifest.indicators.filter(
  (i) => manifest.scored_indicators.includes(i.id) || manifest.context_indicators?.includes(i.id),
);
const active = manifest.geography.active;
const byNation = mapped.filter((i) => i.benchmark === "nation" && active.filter((n) => i.coverage.includes(n)).length > 1);

const t = createTranslator({ locale: "en", messages: en, namespace: "Map" });
/** The hover over an area of `nation` at percentile `v` of the layer's score. */
function hover(layer: string, v: number, compare: (typeof BASES)[number], nation = "W"): string {
  const { key, pct } = hoverWording(layerReading(manifest, layer), { behind: v, level: 0 }, compare, { ownHeadline: nation === "I", limited: false, of: "small area" });
  return t(key, { name: "Here", pct, of: "of Wales", coverageIn: "in Wales" });
}

describe("a measure ranked within each nation", () => {
  it("is most of the crime, price and deprivation layers", () => {
    expect(byNation.map((i) => i.id)).toEqual(expect.arrayContaining(["private_rent", "house_price", "crime_violence", "imd"]));
    expect(byNation).toHaveLength(21);
  });

  it("names the area's own nation as the base, whatever it is compared against", () => {
    for (const { id } of byNation) {
      for (const compare of BASES) {
        const reading = layerReading(manifest, `indicator:${id}`);
        expect(legendBase(reading, compare), `${id}, ${compare}`).toBe("eachNation");
        expect(hover(`indicator:${id}`, 5, compare), `${id}, ${compare}`).toMatch(/than \d+% of Wales$/);
      }
    }
  });

  it("does not lend its reading to the overall, which the map draws for one it cannot (#357)", () => {
    expect(manifest.indicators.find((i) => i.id === "iod_crime")).toMatchObject({ benchmark: "nation", role: "diagnostic" });
    expect(layerReading(manifest, "indicator:iod_crime")).toEqual(layerReading(manifest, "overall"));
  });

  it("is not what a build-wide measure, a theme or a one-nation measure is", () => {
    for (const layer of ["overall", "theme:safety", "indicator:noise_exposure", "indicator:domestic_rates"]) {
      expect(BASES.map((c) => legendBase(layerReading(manifest, layer), c))).toEqual(BASES);
    }
  });
});

describe("a measure the index does not score", () => {
  const context = mapped.filter((i) => i.role === "context");

  it("is never better or worse, on the legend or the hover", () => {
    expect(context.length).toBeGreaterThan(60);
    for (const { id } of context) {
      const reading = layerReading(manifest, `indicator:${id}`);
      expect(legendEnds(reading).map((e) => e.word).sort()).toEqual(["higher", "lower"]);
      for (const compare of BASES) expect(hover(`indicator:${id}`, 78, compare)).not.toMatch(/better|worse/);
    }
  });

  it("reads by the figure itself, not by its score", () => {
    // Full-time students: a higher share scores higher
    expect(hover("indicator:students_share", 78, "uk")).toBe("Here: higher than 78% of Wales");
    expect(legendEnds(layerReading(manifest, "indicator:students_share"))).toEqual([
      { word: "lower", percentile: 0 },
      { word: "higher", percentile: 100 },
    ]);
    // Rent: the dearest areas score lowest, so they are the left end of the ramp
    expect(hover("indicator:private_rent", 5, "uk")).toBe("Here: higher than 95% of Wales");
    expect(legendEnds(layerReading(manifest, "indicator:private_rent"))).toEqual([
      { word: "higher", percentile: 100 },
      { word: "lower", percentile: 0 },
    ]);
  });
});

describe("a scored measure", () => {
  it("keeps worse and better", () => {
    for (const layer of ["overall", "theme:safety", "indicator:crime_violence"]) {
      expect(legendEnds(layerReading(manifest, layer))).toEqual([
        { word: "worse", percentile: 0 },
        { word: "better", percentile: 100 },
      ]);
    }
    expect(hover("indicator:crime_violence", 5, "uk")).toBe("Here: better than 5% of Wales");
    expect(hover("overall", 5, "nation")).toBe("Here: better than 5% of its nation");
    expect(hover("overall", 99.8, "urban_rural")).toBe("Here: better than 99% of similar urban/rural areas");
  });
});

describe("a council", () => {
  const over = (layer: string, compare: (typeof BASES)[number], limited = false) => {
    const { key, pct } = hoverWording(layerReading(manifest, layer), { behind: 59.66, level: 0 }, compare, { ownHeadline: false, limited, of: "council" });
    return t(key, { name: "Leeds", pct, of: "of the UK", coverageIn: "in England" });
  };

  it("is an average of its small areas in every sentence, never a rank of its own (#358)", () => {
    expect(over("overall", "uk")).toBe("Leeds: its small areas average better than 60% of the UK");
    expect(over("theme:safety", "uk", true)).toBe("Leeds: its small areas average better than 60% of areas in England");
    expect(over("overall", "nation")).toBe("Leeds: its small areas average better than 60% of its nation");
    expect(over("overall", "urban_rural")).toBe("Leeds: its small areas average better than 60% of similar urban/rural areas");
    expect(over("indicator:students_share", "uk")).toBe("Leeds: its small areas average higher than 60% of the UK");
    for (const compare of ["nation", "urban_rural"] as const) {
      expect(over("indicator:play_spaces", compare)).toMatch(/^Leeds: its small areas average (higher|lower) than 60% of /);
    }
  });
});

describe("a neighbourhood", () => {
  const over = (layer: string, compare: (typeof BASES)[number], { limited = false, ownHeadline = false } = {}) => {
    const { key, pct, ownNation } = hoverWording(layerReading(manifest, layer), { behind: 89.6, level: 0 }, compare, { ownHeadline, limited, of: "neighbourhood" });
    const coverageIn = ownNation ? en.Nations.in_E : limited ? en.Nations.in_E_W : en.Nations.in_uk;
    return t(key, { name: "Skipton", pct, of: en.Nations.ofNeighbourhoods.replace("{coverageIn}", coverageIn), coverageIn: "in areas" });
  };

  it("has a place of its own, and the text says among what, as on its card (#651)", () => {
    expect(over("overall", "uk")).toBe("Skipton: better than 90% of neighbourhoods in the UK");
    expect(over("theme:safety", "uk", { limited: true })).toBe("Skipton: better than 90% of neighbourhoods in England and Wales");
    expect(over("overall", "uk", { ownHeadline: true })).toBe("Skipton: better than 90% of neighbourhoods in England");
    expect(over("overall", "nation")).toBe("Skipton: better than 90% of neighbourhoods in England");
    expect(over("overall", "urban_rural")).toBe("Skipton: better than 90% of similar urban/rural areas");
    for (const compare of BASES) expect(over("indicator:crime_violence", compare)).toBe("Skipton: better than 90% of neighbourhoods in England");
    expect(over("indicator:good_health", "uk")).toBe("Skipton: higher than 90% of neighbourhoods in the UK");
  });
});

describe("areas with the same score (#680)", () => {
  const figures = (layer: string, behind: number, level: number) => {
    const said = hoverWording(layerReading(manifest, layer), { behind, level }, "uk", { ownHeadline: false, limited: false, of: "small area" });
    return [said.pct, said.level];
  };

  // The cases of api/tests/test_level_with.py: the card's figures come from there
  it("are told of where more than a tenth of the others are, in whole figures that make 100", () => {
    for (const [behind, level, said] of [
      [32.7, 67.3, [33, 67]], [32.5, 67.5, [33, 67]], [40.4, 10.2, [40, 11]], [40, 10.4, [45, 0]], [72.3, 0.1, [72, 0]], [0, 55.2, [0, 55]], [99.9, 0, [99, 0]],
    ] as const) {
      expect(figures("indicator:no2", behind, level)).toEqual(said);
      // What the API has told already is said as it is
      expect(figures("indicator:no2", said[0], said[1])).toEqual(said);
    }
  });

  it("are as many where the other end is named", () => {
    // Leeds 055I has no aircraft noise, as nearly every area: it read "higher than 50%"
    expect(figures("indicator:aircraft_noise", 0.7, 99.3)).toEqual([0, 99]);
    // 7,149 of 62,833 small areas have no play space near
    expect(figures("indicator:play_spaces", 0, 11.4)).toEqual([0, 11]);
  });

  it("are not told of where those with the full score have different figures", () => {
    // A station within 800 m, and 12 buses an hour or more: the text speaks of the figure. That
    // of a measure that is scored goes by the score
    expect(mapped.filter((i) => layerReading(manifest, `indicator:${i.id}`).figuresDiffer).map((i) => i.id)).toEqual(["station_distance", "bus_frequency"]);
    expect(figures("indicator:station_distance", 77.4, 22.6)).toEqual([11, 0]);
    expect(figures("indicator:bus_frequency", 85.3, 14.7)).toEqual([93, 0]);
  });
});

describe("the tier in view", () => {
  it("changes at the zooms the map changes its areas at", () => {
    expect([4, 6.99, 7, 9.49, 9.5, 14].map(levelAt)).toEqual(["lad", "lad", "msoa", "msoa", "lsoa", "lsoa"]);
  });
});

describe("the nations ranked among themselves", () => {
  it("are named only beside another: Ireland alone is the base already (#357)", () => {
    expect(ownNations(manifest, null)).toEqual(["I"]);
    expect(ownNations(manifest, ["E", "I"])).toEqual(["I"]);
    expect(ownNations(manifest, ["I"])).toEqual([]);
    expect(ownNations(manifest, ["E", "W", "S"])).toEqual([]);
  });
});
