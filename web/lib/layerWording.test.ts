import { readFileSync } from "node:fs";
import path from "node:path";

import { createTranslator } from "next-intl";
import { describe, expect, it } from "vitest";

import en from "../messages/en.json";
import type { Manifest } from "./data";
import { hoverWording, layerReading, legendBase, legendEnds } from "./layerWording";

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
  const { key, pct } = hoverWording(layerReading(manifest, layer), v, compare, { ownHeadline: nation === "I", limited: false });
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
