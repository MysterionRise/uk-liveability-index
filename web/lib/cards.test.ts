import { createTranslator } from "next-intl";
import { describe, expect, it } from "vitest";

import cy from "../messages/cy.json";
import en from "../messages/en.json";
import ga from "../messages/ga.json";
import gd from "../messages/gd.json";
import { acrossNations, comparesWithinNation, coversWords, explainerScore, rankBars, rowCouncil, tieAtTheCut } from "./cards";
import type { RankedArea, RankResult } from "./contracts.gen";
import type { Manifest } from "./data";
import { joinNames } from "./format";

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

describe("the councils a county's ranking took in", () => {
  const CATALOGUES = { en, cy, gd, ga };
  type Covers = NonNullable<RankResult["covers"]>;
  const whole = (...names: string[]): Covers => names.map((name) => ({ name, part: null }));
  const say = (covers: Covers | null | undefined, level: RankResult["level"] = "msoa", locale: keyof typeof CATALOGUES = "en") => {
    const messages = CATALOGUES[locale];
    const t = createTranslator({ locale, messages, namespace: "Ranked" });
    return coversWords({ covers, level }, t as never, (names) => joinNames(names, locale, messages.Nations.and));
  };
  const TEES = { name: "Stockton-on-Tees", part: { inside: ["North Yorkshire"], outside: ["County Durham"] } };
  const MORAY = { name: "Moray", part: { inside: ["Banffshire"], outside: ["Moray"] } };
  const HIGHLAND = { name: "Highland", part: { inside: ["Caithness", "Sutherland"], outside: ["Inverness-shire", "Nairnshire", "Ross and Cromarty"] } };
  const twenty = whole(...Array.from({ length: 20 }, (_, i) => `Council ${i + 1}`));

  it("names one council, or two, on the line itself", () => {
    expect(say(whole("Rutland"))).toEqual({ line: "Covers 1 council: Rutland", names: null, parts: [] });
    expect(say(whole("Cardiff", "Vale of Glamorgan"))).toEqual({
      line: "Covers 2 councils: Cardiff · Vale of Glamorgan", names: null, parts: [],
    });
  });

  it("counts twenty on the line and names every one of them in the fold", () => {
    const words = say(twenty)!;
    expect(words.line).toBe("Covers 20 councils");
    expect(words.names!.split(" · ")).toEqual(twenty.map((c) => c.name));
    // Some councils' names have a comma in them
    expect(say([...twenty, ...whole("Kingston upon Hull, City of")])!.names).toMatch(/ · Kingston upon Hull, City of$/);
  });

  it("says on the line that a council is in only partly, and why in the fold", () => {
    const words = say([...twenty, TEES])!;
    expect(words.line).toBe("Covers 21 councils, 1 only in part");
    expect(words.names).toMatch(/Council 20 · Stockton-on-Tees \(in part\)$/);
    expect(words.parts).toEqual([
      "Stockton-on-Tees is only partly inside: its areas wholly or partly in North Yorkshire are ranked; the rest, in County Durham, are not.",
    ]);
  });

  it("names both counties, or all three, that hold a part", () => {
    expect(say([HIGHLAND, MORAY])).toEqual({
      line: "Covers 2 councils, 2 only in part: Highland (in part) · Moray (in part)",
      names: null,
      parts: [
        "Highland is only partly inside: its areas wholly or partly in Caithness and Sutherland are ranked; the rest, in the counties of Inverness-shire, Nairnshire and Ross and Cromarty, are not.",
        // The council and the county of one name; and "Rothes and North Speyside", ranked
        // whole, has four of its five small areas in the county of Moray
        "Moray is only partly inside: its areas wholly or partly in Banffshire are ranked; the rest, in the county of Moray, are not.",
      ],
    });
  });

  it("does not say a part is left out where whole councils are ranked", () => {
    // The council's row is its average over all of its areas, the ones outside included
    expect(say([TEES], "lad")!.parts).toEqual([
      "Stockton-on-Tees is only partly inside: the rest of it is in County Durham. Councils are ranked whole, by all of their areas.",
    ]);
    expect(say([MORAY], "lad")!.parts[0]).toMatch(/^Moray is only partly inside: the rest of it is in the county of Moray\./);
  });

  it("says nothing where the ranking was not of a county", () => {
    expect([say(null), say(undefined), say([])]).toEqual([null, null, null]);
    // The count is the whole list's, whatever its length
    expect(say(whole(...Array.from({ length: 65 }, (_, i) => `C${i}`)))?.line).toBe("Covers 65 councils");
  });

  it.each(["en", "cy", "gd", "ga"] as const)("has every sentence in %s", (locale) => {
    for (const n of [1, 2, 3, 6, 16, 65]) {
      expect(say(whole(...Array.from({ length: n }, (_, i) => `C${i}`)), "msoa", locale)!.line).toContain(String(n));
    }
    for (const level of ["msoa", "lad"] as const) {
      const { line, parts } = say([...twenty, TEES], level, locale)!;
      expect(line).toMatch(/21.*1/);
      expect(parts[0]).toContain("Stockton-on-Tees");
      expect(parts[0]).toContain("County Durham");
      expect(line + parts[0]).not.toMatch(/[{}]|Ranked\./);
      if (locale !== "en") expect(parts[0]).not.toContain("only partly");
      const county = { en: "the county of Moray", cy: "sir Moray", gd: "siorrachd Moray", ga: "contae Moray" }[locale];
      expect(say([MORAY], level, locale)!.parts[0]).toContain(county);
    }
  });

  it("says of a row's council, not of the row, that a part of it is in the county", () => {
    const row = (local_authority: string, covers: Covers | null, locale: keyof typeof CATALOGUES = "en") => {
      const messages = CATALOGUES[locale];
      const t = createTranslator({ locale, messages, namespace: "Ranked" });
      return rowCouncil(covers, { local_authority }, t as never, (names) => joinNames(names, locale, messages.Nations.and));
    };
    const covers = [...twenty, TEES];
    expect(row("Stockton-on-Tees", covers)).toBe("Stockton-on-Tees (partly in North Yorkshire)");
    expect(row("Council 3", covers)).toBe("Council 3");
    expect(row("Stockton-on-Tees", null)).toBe("Stockton-on-Tees");
    // "Moray (Banffshire)" stood under a neighbourhood that is mostly in the county of Moray
    expect(row("Moray", [MORAY])).toBe("Moray (partly in Banffshire)");
    expect(row("Highland", [HIGHLAND])).toBe("Highland (partly in Caithness and Sutherland)");
    for (const locale of ["cy", "gd", "ga"] as const) {
      expect(row("Moray", [MORAY], locale)).toMatch(/^Moray \(.+ Banffshire\)$/);
      expect(row("Moray", [MORAY], locale)).not.toContain("partly");
    }
  });
});
