import { describe, expect, it } from "vitest";

import { LAYERS, flightPadding } from "./mapLayers";

describe("the zooms of a tier", () => {
  it("start its colours no earlier than its tiles", () => {
    // Councils are coloured from 0, and the map does not go below 4
    for (const { id, minzoom, tiles } of LAYERS.slice(1)) expect(minzoom, id).toBeGreaterThanOrEqual(tiles);
  });
});

describe("a flight's padding", () => {
  it("is 60 px, and on a small map an eighth of its shorter side", () => {
    expect(flightPadding(960, 850)).toBe(60);
    expect(flightPadding(375, 300)).toBe(37);
    expect(flightPadding(667, 169)).toBe(21);
    expect(flightPadding(320, 90)).toBe(11);
  });
});
