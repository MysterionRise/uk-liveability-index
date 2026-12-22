import { describe, expect, it } from "vitest";

import type { RankedArea } from "./contracts.gen";
import { acrossNations, tieAtTheCut } from "./cards";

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

const listOf = (values: (number | null)[]) =>
  values.map((sort_value, i) => ({ code: `E0200000${i}`, sort_value, overall: 50 + i }) as RankedArea);

describe("tieAtTheCut", () => {
  it("says how many of the tied areas are listed", () => {
    expect(tieAtTheCut({ results: listOf([1, 1, 1]), tied_with_last: 40 })).toEqual({ listed: 3, tied: 40, value: 1 });
    expect(tieAtTheCut({ results: listOf([1, 0.99, 0.98, 0.98]), tied_with_last: 5 })).toEqual({ listed: 2, tied: 5, value: 0.98 });
  });

  it("says nothing when the list leaves no tied area off, or was not ranked by a measure", () => {
    expect(tieAtTheCut({ results: listOf([1, 1, 1]), tied_with_last: null })).toBeNull();
    expect(tieAtTheCut({ results: listOf([1, 1, 1]) })).toBeNull();
    expect(tieAtTheCut({ results: listOf([null, null]), tied_with_last: 4 })).toBeNull();
    expect(tieAtTheCut({ results: [], tied_with_last: null })).toBeNull();
  });
});
