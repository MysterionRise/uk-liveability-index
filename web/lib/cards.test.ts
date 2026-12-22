import { describe, expect, it } from "vitest";

import { acrossNations, explainerScore, rankBars, tieAtTheCut } from "./cards";
import type { RankedArea } from "./contracts.gen";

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

describe("explainerScore", () => {
  it("prints no score beside a measure the card calls not scored", () => {
    expect(explainerScore({ role: "context", score: 7.1 })).toBe("");
    expect(explainerScore({ role: "scored", score: 7.1 })).toBe("7");
    expect(explainerScore({ role: "scored", score: null })).toBe("–");
    // The API's default role
    expect(explainerScore({ score: 92.4 })).toBe("92");
  });
});

describe("rankBars", () => {
  const ranked = (sort_by: string, values: (number | null)[], scores: number[] = []) => ({
    sort_by,
    results: values.map((sort_value, i) => ({ sort_value, sort_score: scores[i] ?? null, overall: 60 - i }) as RankedArea),
  });

  it("follows the figures shown, not the measure's 0–100 score", () => {
    // Cardiff's neighbourhoods by students: 76% to 17% stood over bars of 99.7% to 88.7%,
    // and the sixth row's bar was longer than the fifth's
    const bars = rankBars(ranked("indicator:students_share", [76, 38, 19], [99.7, 88.7, 95.1]));
    expect(bars).toEqual([100, 50, 25]);
  });

  it("grows down a list that puts the smallest figure first", () => {
    expect(rankBars(ranked("indicator:gp_distance", [200, 300, 400], [100, 99, 98]))).toEqual([50, 75, 100]);
  });

  it("draws a theme's or the overall score as it is", () => {
    expect(rankBars(ranked("theme:safety", [80.5, 72]))).toEqual([80.5, 72]);
    expect(rankBars(ranked("overall", [null, null]))).toEqual([60, 59]);
  });

  it("draws no bars where a figure is below zero, and an empty one for no figure", () => {
    expect(rankBars(ranked("indicator:winter_mildness", [2.1, -0.4]))).toBeNull();
    expect(rankBars(ranked("indicator:flood_risk", [0, 0]))).toEqual([0, 0]);
    expect(rankBars(ranked("indicator:flood_risk", [4, null]))).toEqual([100, 0]);
  });
});
