import { describe, expect, it } from "vitest";

import { acrossNations } from "./cards";

describe("acrossNations", () => {
  const indicator_labels = { house_price: "Typical house price", no2: "NO₂", income_deprivation: "Income deprivation" };

  it("marks the rows the API names, in the card's order, each with its note", () => {
    const across_nations = {
      income_deprivation: "Not one measure. England: IoD 2025. Scotland: SIMD 2020v2.",
      house_price: "Not one measure. England: Price Paid Data. Scotland: Registers of Scotland.",
    };
    expect(acrossNations({ indicator_labels, across_nations })).toEqual([
      { id: "house_price", note: across_nations.house_price },
      { id: "income_deprivation", note: across_nations.income_deprivation },
    ]);
  });

  it("marks nothing within one nation, or in a result from before the field", () => {
    expect(acrossNations({ indicator_labels, across_nations: {} })).toEqual([]);
    expect(acrossNations({ indicator_labels })).toEqual([]);
  });
});
