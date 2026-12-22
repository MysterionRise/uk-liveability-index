import { createTranslator } from "next-intl";
import { describe, expect, it } from "vitest";

import cy from "../messages/cy.json";
import en from "../messages/en.json";
import ga from "../messages/ga.json";
import gd from "../messages/gd.json";
import { acrossNations, comparesWithinNation, explainerScore, rankBars, tieAtTheCut } from "./cards";
import type { RankedArea } from "./contracts.gen";
import type { Manifest } from "./data";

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
  it("gives the API's two counts, whatever figures the rows show", () => {
    // Six of the seven rows that show 0 scored alike: the card counted seven by itself (#334)
    expect(tieAtTheCut({ tied_with_last: 40, tied_listed: 6 })).toEqual({ tied: 40, listed: 6 });
  });

  it("says nothing when the list leaves no tied area off, or was not ranked by a measure", () => {
    expect(tieAtTheCut({ tied_with_last: null, tied_listed: null })).toBeNull();
    expect(tieAtTheCut({})).toBeNull();
  });
});

describe("the tie sentence", () => {
  it.each(Object.entries({ en, cy, gd, ga }))("names both counts and no figure in %s", (locale, messages) => {
    const say = (values: { tied: number; listed: number }) =>
      createTranslator({ locale, messages, namespace: "Ranked" })("tie", values);
    // Eight rows read 99 over "2 of the 3 areas that tie at 99"
    expect(messages.Ranked.tie).not.toContain("{value");
    expect(say({ tied: 40, listed: 8 })).toMatch(/40.*8/);
    if (locale === "en") {
      expect(say({ tied: 40, listed: 8 })).toBe(
        "Before rounding, 40 areas have exactly the same figure as the last one here; 8 of them are listed.",
      );
      expect(say({ tied: 14, listed: 1 })).toBe(
        "Before rounding, 14 areas have exactly the same figure as the last one here; 1 of them is listed.",
      );
    }
    // The qualifier leads: Dublin by safety has eight rows that read 72 and one of the tied
    expect(say({ tied: 14, listed: 1 })).toMatch({ en: /^Before rounding,/, cy: /^Cyn talgrynnu,/, gd: /^Mus tèid/, ga: /^Roimh shlánú,/ }[locale]!);
    expect(say({ tied: 14, listed: 1 })).not.toContain("{");
  });
});

describe("comparesWithinNation", () => {
  const manifest = {
    geography: { nations: { E: {}, I: { headline_within: "nation" } } },
  } as unknown as Manifest;

  it("keeps an Irish area among Ireland's when it has no percentile of its own", () => {
    expect(comparesWithinNation("uk", { nation: "I", percentile_within: null }, manifest)).toBe(true);
    expect(comparesWithinNation("uk", { nation: "I" }, manifest)).toBe(true);
    expect(comparesWithinNation("uk", { nation: "E", percentile_within: null }, manifest)).toBe(false);
    expect(comparesWithinNation("uk", { nation: "I", percentile_within: null }, null)).toBe(false);
  });

  it("follows the profile where it says, and the reader's choice before both", () => {
    expect(comparesWithinNation("uk", { nation: "I", percentile_within: "all" }, manifest)).toBe(false);
    expect(comparesWithinNation("uk", { nation: "E", percentile_within: "nation" }, manifest)).toBe(true);
    expect(comparesWithinNation("nation", { nation: "E", percentile_within: "all" }, manifest)).toBe(true);
    expect(comparesWithinNation("urban_rural", { nation: "I", percentile_within: "nation" }, manifest)).toBe(false);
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
