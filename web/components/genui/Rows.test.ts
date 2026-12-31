import { NextIntlClientProvider } from "next-intl";
import { type ReactElement, createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";

import type { AreaProfile, RankResult } from "@/lib/contracts.gen";
import cy from "@/messages/cy.json";
import en from "@/messages/en.json";
import ga from "@/messages/ga.json";
import gd from "@/messages/gd.json";

import { AreaProfileCard } from "./AreaProfileCard";
import { RankedList } from "./RankedList";

const page = vi.hoisted(() => ({ shortlist: [] as object[] }));
vi.mock("@/components/AppData", () => ({
  useData: () => ({
    manifest: {
      themes: { safety: { label: "Safety" }, health: { label: "Health services" } }, indicators: [],
      presets: { balanced: { label: "Balanced" } }, geography: { active: ["E"], nations: {} },
    },
    scores: null,
  }),
  useLiveability: () => ({ update: () => {}, state: { profile: null, preset: "balanced", shortlist: page.shortlist, compare_within: "uk" } }),
}));

const LANGUAGES = { en, cy, gd, ga };
const render = (card: ReactElement, locale: keyof typeof LANGUAGES = "en") =>
  renderToStaticMarkup(createElement(NextIntlClientProvider, { locale, messages: LANGUAGES[locale], timeZone: "Europe/London" } as never, card));
const text = (html = "") => html.replace(/<[^>]+>/g, " ").replace(/\s+/g, " ").trim();

const ranking = createElement(RankedList, {
  result: {
    level: "msoa", within: "Leeds", place: "Leeds", preset: "balanced", theme_weights: {}, sort_by: "overall", direction: "best", filters: [], total: 107, candidates: 107,
    results: ["Headingley", "Garforth East"].map((name, i) => ({
      rank: i + 1, level: "msoa", code: `E0200000${i}`, name, local_authority: "Leeds", overall: 70 - i, overall_percentile: null, themes: {}, population: 8000, centre: { lon: -1.5, lat: 53.8 },
    })),
  } as unknown as RankResult,
});

describe("a row of a ranking", () => {
  it.each(["en", "cy", "gd", "ga"] as const)("has a button that opens it and one that saves it, by its name (%s)", (locale) => {
    page.shortlist = [{ code: "E02000001", name: "Garforth East, Leeds" }];
    const { Actions: words } = LANGUAGES[locale];
    const rows = render(ranking, locale).match(/<li.*?<\/li>/gs)!;
    const buttons = rows.map((row) => [...row.matchAll(/<button[^>]*aria-label="([^"]*)".*?<\/button>/gs)].map(([html, name]) => [name, text(html)]));
    expect(buttons).toEqual([
      [[words.openNamed.replace("{name}", "Headingley"), words.open], [words.saveNamed.replace("{name}", "Headingley"), words.save]],
      [
        [words.openNamed.replace("{name}", "Garforth East"), words.open],
        [words.savedNamed.replace("{name}", "Garforth East"), words.saved],
      ].map((pair) => pair.map((s) => s.replaceAll("'", "&#x27;"))),
    ]);
    // What is said aloud has the words that are seen, in their order
    for (const [name, seen] of buttons.flat()) expect(name.startsWith(seen)).toBe(true);
  });
});

const profile = {
  lsoa21cd: "E01000001", lsoa_name: "Leeds 044A", neighbourhood: "Headingley", local_authority: "Leeds", nation: "E", urban_rural: "Urban", population: 1500, preset: "balanced",
  overall: 69.8, overall_percentile: 70, overall_percentile_nation: 70, overall_percentile_urban_rural: 70, percentile_within: "all",
  themes: [{ theme: "safety", label: "Safety", score: 34.3 }, { theme: "health", label: "Health services", score: null }],
  strengths: [], weaknesses: [], key_facts: [], flags: [], centre: { lat: 53.8, lon: -1.5 }, bbox: [-1.6, 53.7, -1.4, 53.9],
  resolved_from: { kind: "msoa", code: "E02000001", name: "Headingley", overall: 68.54, themes: { safety: 28.26, health: 80 }, median_price: null },
} as unknown as AreaProfile;

describe("the card of a neighbourhood", () => {
  const bars = (html: string) => text(html.match(/data-testid="theme-bars".*?<p/s)?.[0].replace(/^[^>]*>/, "").replace(/<p$/, ""));

  it("says which part of it the card shows, and has its own figures beside that part's (#256)", () => {
    const html = render(createElement(AreaProfileCard, { profile, opened: "E02000001" }));
    expect(bars(html)).toBe(
      "Part: Leeds 044A, the small area on this card. Whole: Headingley. part whole Overall 70 69 Safety 34 28 Health services – 80",
    );
  });

  it("has them in the chat too, and no second column where nothing larger was asked for", () => {
    expect(bars(render(createElement(AreaProfileCard, { profile })))).toContain("Safety 34 28");
    expect(bars(render(createElement(AreaProfileCard, { profile: { ...profile, resolved_from: null } })))).toBe("Safety 34 Health services –");
    // A postcode district has no figures of its own
    const district = { ...profile, resolved_from: { kind: "postcode_district", code: "LS6", name: "LS6", overall: null, themes: {} } } as unknown as AreaProfile;
    expect(bars(render(createElement(AreaProfileCard, { profile: district })))).toBe("Safety 34 Health services –");
  });

  it("saves the area that was opened, and in the chat the small area", () => {
    page.shortlist = [{ code: "E02000001", name: "Headingley, Leeds" }];
    const saved = (opened?: string) => text(render(createElement(AreaProfileCard, { profile, opened })).match(/<button[^>]*title="[^"]*(?:hortlist|ave)[^"]*".*?<\/button>/s)?.[0]);
    expect(saved("E02000001")).toBe("Saved: Headingley, Leeds. Press to remove");
    expect(saved()).toBe("Add to shortlist");
    expect(saved("E01000001")).toBe("Add to shortlist");
  });
});
