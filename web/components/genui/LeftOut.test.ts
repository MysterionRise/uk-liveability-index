import { NextIntlClientProvider } from "next-intl";
import { type ReactElement, createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";

import type { AreaProfile, Comparison, Explanation, RankResult } from "@/lib/contracts.gen";
import cy from "@/messages/cy.json";
import en from "@/messages/en.json";
import ga from "@/messages/ga.json";
import gd from "@/messages/gd.json";

import { AreaProfileCard } from "./AreaProfileCard";
import { ComparisonTable } from "./ComparisonTable";
import { MethodExplainer } from "./MethodExplainer";
import { RankedList } from "./RankedList";

vi.mock("@/components/AppData", () => ({
  useData: () => ({
    manifest: {
      themes: { safety: { label: "Safety" }, health: { label: "Health services" } },
      indicators: [
        { id: "gp_distance", theme: "health", label: "Distance to nearest GP practice" },
        { id: "gp_quality", theme: "health", label: "GP practice ratings" },
      ],
      presets: { balanced: { label: "Balanced" } }, geography: { active: ["E", "I"], nations: {} },
    },
    scores: null,
  }),
  useLiveability: () => ({ update: () => {}, state: { profile: null, preset: "balanced", shortlist: [], compare_within: "uk" } }),
}));

const LANGUAGES: [string, object][] = [["en", en], ["cy", cy], ["gd", gd], ["ga", ga]];
const render = (card: ReactElement, [locale, messages]: [string, object] = LANGUAGES[0]) =>
  renderToStaticMarkup(createElement(NextIntlClientProvider, { locale, messages, timeZone: "Europe/London" } as never, card));
/** The lines about what a score is without, in the order of the card. */
const lines = (html: string) => [...html.matchAll(/data-testid="left-out">([^<]*)</g)].map((m) => m[1]);

// Portlaoise in Ireland: no GP practice of the town is on the map
const theme = (id: string, score: number | null, left_out?: string[]) => ({ theme: id, label: id, score, left_out });
const profile = (themes: object[]) =>
  createElement(AreaProfileCard, {
    profile: {
      lsoa21cd: "I01007100", lsoa_name: "Portlaoighise Rural 013", neighbourhood: "Portlaoighise Rural", local_authority: "Laois",
      nation: "I", urban_rural: "Urban", population: 300, preset: "balanced", overall: 55, overall_percentile: 40, percentile_within: "nation",
      themes, strengths: [], weaknesses: [], key_facts: [], flags: [], centre: { lat: 53, lon: -7.3 }, bbox: [-7.4, 52.9, -7.2, 53.1],
    } as unknown as AreaProfile,
  });

const measure = (id: string, role: string, quality: string, value: number | null) => ({ id, label: id, theme: "health", unit: "metres", role, quality, value, score: value });
const explanation = (score: number | null, indicators: object[], left_out?: string[]) =>
  createElement(MethodExplainer, {
    explanation: {
      lsoa21cd: "I01007100", name: "Portlaoighise Rural 013", preset: "balanced", overall: 55, overall_percentile: 40, caveats: [], sources: [],
      contributions: [
        { theme: "health", label: "Health services", weight_share: 0.5, score, contribution: 50, indicators, left_out },
        { theme: "safety", label: "Safety", weight_share: 0.5, score: 20, contribution: 10, indicators: [] },
      ],
    } as unknown as Explanation,
  });

describe("a neighbourhood of which some small areas have no figure (#256)", () => {
  it("has the share of its residents beside the measure, in every language", () => {
    const some = { ...theme("health", 60), left_out_in_part: { gp_distance: 0.234, gp_quality: 0.998 } };
    expect(lines(render(profile([some])))).toEqual([
      "Left out for 23% of residents, no data there: Distance to nearest GP practice",
      "Left out for 99% of residents, no data there: GP practice ratings",
    ]);
    const said = LANGUAGES.map((l) => lines(render(profile([some]), l))[0]);
    expect(new Set(said).size).toBe(4);
    for (const line of said) expect(line).toMatch(/23%.*Distance to nearest GP practice$/);
  });
});

const area = (code: string, name: string, left_out?: object) => ({
  code, name, level: "msoa", overall: 55, overall_percentile: null, themes: { safety: 20, health: 100 }, indicators: {}, left_out,
});
const comparison = (areas: object[]) =>
  createElement(ComparisonTable, {
    comparison: { preset: "balanced", areas, rows: [], indicator_labels: {}, theme_labels: { safety: "Safety", health: "Health services" } } as unknown as Comparison,
  });

const ranking = (rows: (Record<string, number> | undefined)[]) =>
  createElement(RankedList, {
    result: {
      level: "lsoa", within: "Laois", place: "Laois", preset: "balanced", theme_weights: {}, sort_by: "theme:health", direction: "best", filters: [], total: 300, candidates: 300,
      results: rows.map((left_out, i) => ({
        rank: i + 1, level: "lsoa", code: `I0100710${i}`, name: `Area ${i}`, local_authority: "Laois", overall: 50, overall_percentile: null, themes: {}, sort_value: 100 - i, population: 300, centre: { lon: -7.3, lat: 53 }, left_out,
      })),
    } as unknown as RankResult,
  });
/** The marks beside the names, row by row, and the lines under the list. */
const marks = (html: string) => [...html.matchAll(/<li[ >].*?<\/li>/gs)].map(([row]) => row.match(/data-testid="without-mark">([^<]*)</)?.[1] ?? "");
const under = (html: string) => [...html.matchAll(/data-testid="without">([^<]*)</g)].map((m) => m[1]);

describe("a ranking by scores that are without a measure (#536)", () => {
  it("marks the rows and names the measure once, under the list", () => {
    const html = render(ranking([{ gp_distance: 1 }, {}, { gp_distance: 1 }]));
    expect(marks(html)).toEqual(["*", "", "*"]);
    expect(under(html)).toEqual(["* without Distance to nearest GP practice: no data there"]);
    expect(html.indexOf('data-testid="without"')).toBeGreaterThan(html.indexOf("</ol>"));
  });

  it("gives larger areas' shares, and each of several measures a mark of its own", () => {
    const html = render(ranking([{ gp_distance: 0.48 }, { gp_quality: 0.3 }, { gp_distance: 1, gp_quality: 0.3 }]));
    expect(marks(html)).toEqual(["*1", "*2", "*1 *2"]);
    expect(under(html)).toEqual([
      "*1 without Distance to nearest GP practice: no data for 48–100% of the residents there",
      "*2 without GP practice ratings: no data for 30% of the residents there",
    ]);
  });

  it("says nothing where no row has a gap, nor on a list from before the field", () => {
    for (const rows of [[{}, {}], [undefined, undefined]]) {
      const html = render(ranking(rows));
      expect([marks(html), under(html)]).toEqual([["", ""], []]);
    }
  });

  it("is said in every language in its own words", () => {
    const seen = LANGUAGES.map((l) => [{ gp_distance: 1 }, { gp_distance: 0.48 }].map((row) => under(render(ranking([row]), l))[0]));
    for (const [all, some] of seen) {
      for (const line of [all, some]) expect(line).toMatch(/^\* .*Distance to nearest GP practice/);
      expect(some).toContain("48%");
    }
    for (const i of [0, 1]) expect(new Set(seen.map((said) => said[i])).size).toBe(4);
  });
});

describe("a theme's score that is without one of the theme's measures", () => {
  it("has a line under it on the area's card", () => {
    const html = render(profile([theme("safety", 20, []), theme("health", 100, ["gp_distance"])]));
    expect(lines(html)).toEqual(["Left out, no data here: Distance to nearest GP practice"]);
    expect(html.indexOf("left-out")).toBeGreaterThan(html.indexOf("Health services"));
    expect(lines(render(profile([theme("health", 80, ["gp_distance", "gp_quality"])])))).toEqual([
      "Left out, no data here: Distance to nearest GP practice and GP practice ratings",
    ]);
  });

  it("has none where nothing is missing, nor on a card from before the field", () => {
    expect(lines(render(profile([theme("safety", 20, []), theme("health", 100)])))).toEqual([]);
  });

  it("has one on the card that explains the score, whether the theme is open or not", () => {
    const without = measure("gp_distance", "scored", "missing", null);
    expect(lines(render(explanation(100, [without], ["gp_distance"])))).toEqual(["Left out, no data here: Distance to nearest GP practice"]);
    // The API says which: with a weight of 0 a measure without a figure is not in the score anyway
    expect(lines(render(explanation(100, [without], [])))).toEqual([]);
    expect(lines(render(explanation(100, [without])))).toEqual([]);
  });

  it("is marked in a comparison, which names the area and says for how many", () => {
    const html = render(comparison([
      area("I02001521", "Portlaoighise Urban", { gp_distance: 1 }), area("I06000015", "Laois", { gp_distance: 0.48 }), area("E02002345", "Headingley", {}),
    ]));
    expect(html.match(/>[\d*]+</g)).toEqual([">55<", ">55<", ">55<", ">20<", ">20<", ">20<", ">100*<", ">100*<", ">100<"]);
    expect(lines(html)).toEqual([
      "* Portlaoighise Urban, Health services: left out, no data: Distance to nearest GP practice",
      "* Laois, Health services: left out for 48% of residents, no data: Distance to nearest GP practice",
    ]);
    const before = render(comparison([area("I02001521", "Portlaoighise Urban"), area("E02002345", "Headingley")]));
    expect([before.includes("*"), lines(before)]).toEqual([false, []]);
  });

  it("is explained in every language in its own words", () => {
    const seen = LANGUAGES.map((l) => [
      ...lines(render(profile([theme("health", 100, ["gp_distance"])]), l)),
      ...lines(render(comparison([area("I1", "A", { gp_distance: 1 }), area("I2", "B", { gp_distance: 0.48 })]), l)),
    ]);
    for (const said of seen) {
      expect(said).toHaveLength(3);
      for (const line of said) expect(line).toMatch(/: Distance to nearest GP practice$/);
      expect(said[2]).toContain("48%");
    }
    for (const i of [0, 1, 2]) expect(new Set(seen.map((said) => said[i])).size).toBe(4);
  });
});
