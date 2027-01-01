import { readFileSync } from "node:fs";
import path from "node:path";
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";

import { type ComparedRows, byWeight, useComparedRows, withMore } from "./comparedRows";
import type { Comparison } from "./contracts.gen";
import type { Manifest } from "./data";

const { manifest } = vi.hoisted(() => ({ manifest: {} as Manifest }));
vi.mock("@/components/AppData", () => ({ useData: () => ({ manifest }) }));

/** Which measures a comparison shows first (#405), on the demo dataset's own measures. */
Object.assign(manifest, JSON.parse(readFileSync(path.join(import.meta.dirname, "../../fixtures/demo/serve/manifest.json"), "utf8")));
const order = (preset: string, nations: string[], rest: object = {}) =>
  byWeight(manifest, { preset, theme_weights: {}, indicator_weights: {}, ...rest }, nations);
const themeOf = (id: string) => manifest.indicators.find((i) => i.id === id)!.theme;
/** The rows of a comparison of areas in these nations, as the card has them at first. */
function rows(preset: string, nations: string[], rest: object = {}): ComparedRows {
  let found: ComparedRows;
  const given = { preset, areas: nations.map((n, i) => ({ code: `${n}0200000${i}`, indicators: {} })), indicator_labels: {}, theme_labels: {}, ...rest };
  renderToStaticMarkup(createElement(function Rows() {
    found = useComparedRows(given as unknown as Comparison);
    return null;
  }));
  return found!;
}

describe("a comparison with a measure that was added to it", () => {
  const one = (rest: object) => ({ preset: "balanced", areas: [{ code: "E1", indicators: {} }], indicator_labels: {}, theme_labels: {}, rows: [], ...rest }) as unknown as Comparison;

  // York's price beside Edinburgh's, added to a card of other rows, stood there without whose the two are (#649)
  it("has whose figures the added one is made of, and keeps what it had", () => {
    const prices = { house_price: { price_paid: ["E"], ros_house_prices: ["S"] } };
    const rates = { domestic_rates: { lps_rates: ["N"] } };
    expect(withMore(one({}), [one({ published_by: prices })]).published_by).toEqual(prices);
    expect(withMore(one({ published_by: rates }), [one({}), one({ published_by: prices })]).published_by).toEqual({ ...rates, ...prices });
  });
});

describe("the measures of a comparison by their share of the overall", () => {
  it.each([
    ["balanced", ["house_price", "income_deprivation", "connectivity_overall", "health_deprivation", "primary_school_quality", "secondary_school_quality", "crime_violence", "housing_condition"]],
    // A family's nurseries count for 6.5% of the overall, and NO₂ for 2.4%
    ["family", ["house_price", "primary_school_quality", "secondary_school_quality", "nursery_access", "crime_violence", "income_deprivation", "health_deprivation", "housing_condition"]],
    ["young_professional", ["connectivity_overall", "house_price", "well_run_pubs", "food_and_drink", "gigabit_broadband", "rail_service", "supermarket_distance", "housing_condition"]],
    ["retiree", ["gp_distance", "crime_violence", "house_price", "pharmacy_distance", "income_deprivation", "connectivity_overall", "health_deprivation", "patients_per_gp"]],
    ["commuter", ["connectivity_overall", "house_price", "gigabit_broadband", "rail_service", "housing_condition", "income_deprivation", "health_deprivation", "crime_violence"]],
  ])("are the eight that count most (%s)", (preset, first) => {
    expect([...rows(preset, ["E", "E"]).first].sort()).toEqual([...first].sort());
    expect(rows(preset, ["E", "E"]).first[0]).toBe(first[0]);
  });

  it("are at most three of one theme", () => {
    const theme_weights = { ...Object.fromEntries(Object.keys(manifest.themes).map((t) => [t, 0.25])), safety: 3 };
    const all = order("balanced", ["E"], { theme_weights });
    expect(all.slice(0, 5).map(themeOf)).toEqual(Array(5).fill("safety"));
    const { first } = rows("balanced (adjusted)", ["E", "E"], { theme_weights });
    expect(first.slice(0, 3)).toEqual(all.slice(0, 3));
    expect(first.filter((id) => themeOf(id) === "safety")).toHaveLength(3);
    expect(first).toHaveLength(8);
  });

  it("go by the weights that the comparison was made with", () => {
    const own = { theme_weights: { climate: 3, safety: 0 }, indicator_weights: { sunshine: 0 } };
    const { first } = rows("balanced (adjusted)", ["E", "E"], own);
    expect(themeOf(first[0])).toBe("climate");
    const all = order("balanced (adjusted)", ["E"], own);
    expect(all.map(themeOf)).not.toContain("safety");
    expect(all).not.toContain("sunshine");
  });

  it("are without what no score of the areas is made of, and have nothing twice", () => {
    for (const nations of [["W", "S"], ["N"], ["E", "N"]]) {
      const all = order("family", nations);
      expect(all).not.toContain("students_share");
      expect(new Set(all).size).toBe(all.length);
    }
    // Northern Ireland has measures of schools, and no score for them
    expect(order("family", ["N"]).map(themeOf)).not.toContain("education");
    expect(order("family", ["E", "N"]).map(themeOf)).toContain("education");
  });

  it("are those that one of the nations has, and a substitute counts for the measure it comes with", () => {
    expect(order("balanced", ["S"])).toContain("recorded_crime");
    expect(order("balanced", ["S"])).not.toContain("crime_violence");
    const both = order("balanced", ["E", "S"]);
    expect(both).not.toContain("recorded_crime");
    // Scotland's recorded crime is most of its score for safety, and comes with violent offences
    expect(both.indexOf("crime_violence")).toBeLessThan(both.indexOf("primary_school_quality"));
    expect(order("balanced", ["E"]).indexOf("crime_violence")).toBeGreaterThan(order("balanced", ["E"]).indexOf("primary_school_quality"));
  });

  it("can be added to only by what one of the nations has", () => {
    const choice = (...nations: string[]) => rows("balanced", nations).choice.map((i) => i.id);
    expect(choice("E", "W")).toContain("flood_risk");
    expect(choice("E", "W")).not.toContain("recorded_crime");
    expect(choice("E", "S")).toContain("recorded_crime");
  });
});
