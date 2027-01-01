import { readFileSync } from "node:fs";
import path from "node:path";
import { describe, expect, it, vi } from "vitest";

import { byWeight } from "./comparedRows";
import type { Manifest } from "./data";

vi.mock("@/components/AppData", () => ({}));

/** Which measures a comparison shows first (#405), on the demo dataset's own measures. */
const manifest: Manifest = JSON.parse(readFileSync(path.join(import.meta.dirname, "../../fixtures/demo/serve/manifest.json"), "utf8"));
const order = (preset: string, nations: string[], rest: object = {}) =>
  byWeight(manifest, { preset, theme_weights: {}, indicator_weights: {}, ...rest }, nations);
const themeOf = (id: string) => manifest.indicators.find((i) => i.id === id)!.theme;

describe("the measures of a comparison by the reader's weights", () => {
  it("tell a retired couple of a pharmacy and of noise, and not of students or pubs", () => {
    const first = order("retiree", ["W", "S"]).slice(0, 8);
    expect(first.slice(0, 4)).toEqual(["gp_distance", "crime_violence", "noise_exposure", "pharmacy_distance"]);
    expect(first).toContain("supermarket_distance");
    expect(first).not.toContain("well_run_pubs");
    // Nothing that no score is made of, and nothing twice
    expect(order("retiree", ["W", "S"])).not.toContain("students_share");
    expect(new Set(order("retiree", ["W", "S"])).size).toBe(order("retiree", ["W", "S"]).length);
  });

  it("give each theme rows by its weight", () => {
    const rows = (preset: string, theme: string) => order(preset, ["E"]).slice(0, 8).filter((id) => themeOf(id) === theme).length;
    expect(rows("family", "education")).toBe(2);
    expect(rows("retiree", "education")).toBe(0);
    expect(rows("commuter", "transport")).toBeGreaterThan(rows("balanced", "transport"));
    // One of each of the eight themes that count in full
    expect(new Set(order("balanced", ["E"]).slice(0, 8).map(themeOf)).size).toBe(8);
  });

  it("go by the reader's own weights only where the comparison did", () => {
    const own = { theme_weights: { climate: 5, safety: 0 }, indicator_weights: { sunshine: 0 } };
    expect(order("balanced", ["E"], own)).toEqual(order("balanced", ["E"]));
    const adjusted = order("balanced (adjusted)", ["E"], own);
    expect(themeOf(adjusted[0])).toBe("climate");
    expect(adjusted.map(themeOf)).not.toContain("safety");
    expect(adjusted).not.toContain("sunshine");
  });

  it("are those that one of the nations has, and a substitute comes with its measure", () => {
    expect(order("balanced", ["S"])).toContain("recorded_crime");
    expect(order("balanced", ["S"])).not.toContain("crime_violence");
    expect(order("balanced", ["E", "S"])).toContain("crime_violence");
    expect(order("balanced", ["E", "S"])).not.toContain("recorded_crime");
  });
});
