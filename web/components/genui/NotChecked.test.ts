import { NextIntlClientProvider } from "next-intl";
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";

import type { NotChecked, RankResult } from "@/lib/contracts.gen";
import cy from "@/messages/cy.json";
import en from "@/messages/en.json";
import ga from "@/messages/ga.json";
import gd from "@/messages/gd.json";

import { RankedList } from "./RankedList";

// The labels as config/ and config/i18n have them
const words = (house_price: string, price_to_income: string, iod_crime: string, safety: string, private_rent: string) => ({
  indicators: {
    house_price: { label: house_price }, price_to_income: { label: price_to_income }, iod_crime: { label: iod_crime },
    private_rent: { label: private_rent },
  },
  themes: { safety: { label: safety } },
});
const ENGLISH = words("Typical house price", "Price to local income", "Deprivation index crime domain", "Safety", "Private rent (council average)");
const I18N = {
  cy: words("Pris tŷ arferol", "Pris o'i gymharu ag incwm lleol", "Parth troseddu'r mynegai amddifadedd", "Diogelwch", "Rhent preifat (cyfartaledd y cyngor)"),
  gd: words("Prìs taighe àbhaisteach", "Prìs an coimeas ri teachd-a-steach ionadail", "Raon eucoir a' chlàr-amais bochdainn", "Sàbhailteachd", "Màl prìobhaideach (cuibheas na comhairle)"),
  ga: words("Praghas tí tipiciúil", "Praghas i gcomparáid le hioncam áitiúil", "Fearann coireachta an innéacs díothachta", "Sábháilteacht", "Cíos príobháideach (meán na comhairle)"),
};
vi.mock("@/components/AppData", () => ({
  useData: () => ({
    manifest: {
      themes: ENGLISH.themes,
      indicators: Object.entries(ENGLISH.indicators).map(([id, { label }]) => ({ id, label })),
      presets: { balanced: { label: "Balanced" } },
      i18n: I18N,
      geography: { active: ["E", "W", "S", "N", "I"], nations: {} },
    },
  }),
  useLiveability: () => ({ update: () => {}, state: { profile: null, preset: "balanced", shortlist: [] } }),
}));

const LANGUAGES = [["en", en], ["cy", cy], ["gd", gd], ["ga", ga]] as const;
const HOUSE_PRICE = { measure: "indicator:house_price", label: "Typical house price", unit: "£" };

/** One entry for each reason: a reason that the API adds is an error here until it has words. */
const BY_REASON: Record<NotChecked["reason"], NotChecked> = {
  not_in_nation: { asked: "house_price", ...HOUSE_PRICE, reason: "not_in_nation", nations: ["I"] },
  no_figure: { asked: "house_price", ...HOUSE_PRICE, reason: "no_figure" },
  unknown_measure: { asked: "indicator:padel_padel", measure: null, label: "indicator:padel_padel", reason: "unknown_measure" },
  about_people: {
    asked: "price_to_income", measure: "indicator:price_to_income", label: "Price to local income", reason: "about_people",
    instead: HOUSE_PRICE,
  },
  no_shared_scale: {
    asked: "iod_crime", measure: "indicator:iod_crime", label: "Deprivation index crime domain", reason: "no_shared_scale",
    instead: { measure: "theme:safety", label: "Safety", unit: "score" },
  },
  under_every_council: {
    asked: "at most £900 a month", measure: "indicator:private_rent", label: "Private rent (council average)", reason: "under_every_council",
  },
  budget_set_aside: { asked: "at most £250,000", ...HOUSE_PRICE, reason: "budget_set_aside" },
  budget_not_asked: { asked: "at most £250,000", ...HOUSE_PRICE, reason: "budget_not_asked" },
  budget_any_price: { asked: "at most £250,000", ...HOUSE_PRICE, reason: "budget_any_price" },
};
const ALL = Object.values(BY_REASON);

const card = (not_checked: NotChecked[] | undefined, [locale, messages]: readonly [string, object] = LANGUAGES[0], rest: object = {}) =>
  renderToStaticMarkup(
    createElement(NextIntlClientProvider, { locale, messages, timeZone: "Europe/London" } as never, createElement(RankedList, {
      result: {
        level: "msoa", within: "Dublin", place: "Dublin", preset: "balanced", theme_weights: {}, sort_by: "overall", direction: "best",
        filters: [], total: 200, candidates: 200, not_checked,
        results: [{ rank: 1, level: "msoa", code: "I02000001", name: "Ranelagh", local_authority: "Dublin City", overall: 72, overall_percentile: null,
          median_price: null, themes: {}, population: 8000, centre: { lon: -6.2, lat: 53.3 } }],
        ...rest,
      } as unknown as RankResult,
    })),
  );
/** The lines as they read, with the entities of the markup undone. */
const lines = (html: string) =>
  [...html.matchAll(/<p[^>]*data-testid="not-checked"[^>]*>(.*?)<\/p>/gs)].map((m) => m[1].replace(/&#x27;/g, "'").replace(/&amp;/g, "&"));

describe("what a ranking could not check (#489)", () => {
  it("is said above the rows, a line for each, with the reason and the closest measure", () => {
    const html = card(ALL);
    expect(lines(html)).toEqual([
      "Not checked: “Typical house price” is not available in Ireland.",
      "Not checked: no area here has a figure for “Typical house price”.",
      "Not checked: the index has no measure called “padel padel”.",
      "Places are not picked by who lives in them, so “Price to local income” was left aside. The closest measure here: “Typical house price”.",
      "Not checked: each nation scores “Deprivation index crime domain” in its own way, so no one limit fits them all. The closest measure here: “Safety”.",
      "Your budget for “Private rent (council average)” is under the average of every council here, so the list is not held to it.",
      "Your budget for “Typical house price” was left out of this list, because you asked for expensive places.",
      "Your budget for “Typical house price” was left out of this list, because you asked about something else.",
      "Your budget for “Typical house price” was left out of this list: it has places at any price.",
    ]);
    expect(html.lastIndexOf('data-testid="not-checked"')).toBeLessThan(html.indexOf("<ol"));
  });

  it("breaks a name without spaces, which ran out of the card at 80 letters", () => {
    const long = card([{ ...BY_REASON.unknown_measure, asked: "x".repeat(80) }]);
    expect(long).toMatch(/<p class="[^"]*\[overflow-wrap:anywhere\][^"]*" data-testid="not-checked">/);
  });

  it("is not on a card where all was checked, nor on one kept from before", () => {
    expect(card([])).not.toContain("not-checked");
    expect(card(undefined)).not.toContain("not-checked");
  });

  it("stands on a card without rows too", () => {
    expect(lines(card(ALL, LANGUAGES[0], { results: [], candidates: 0 }))).toHaveLength(ALL.length);
  });

  const english = lines(card(ALL)).map((line) => new Set(line.toLowerCase().match(/[a-z]{4,}/g)));

  it.each(LANGUAGES.slice(1))("has no id and no English word in it (%s)", (...language) => {
    const said = lines(card(ALL, language));
    expect(said).toHaveLength(ALL.length);
    said.forEach((line, i) => {
      expect(line).not.toMatch(/_|indicator|theme:|not_checked|notChecked|undefined|\{|\}/);
      // The reader's own words stay as they were asked in
      const own = (line.toLowerCase().match(/[\p{L}]{4,}/gu) ?? []).filter((w) => w !== "padel");
      expect(own.length, line).toBeGreaterThan(2);
      expect(own.filter((w) => english[i].has(w)), line).toEqual([]);
    });
    expect(new Set(said).size).toBe(ALL.length);
  });

  it.each([
    ["en", ["W", "S"], "in Wales and in Scotland"],
    ["en", ["E", "I", "N", "S", "W"], "in the UK and Ireland"],
    ["cy", ["S", "W"], "yn yr Alban ac yng Nghymru"],
    ["gd", ["I", "N"], "ann an Èirinn agus ann an Èirinn a Tuath"],
    ["ga", ["I", "N"], "in Éirinn agus i dTuaisceart Éireann"],
  ])("gives each nation its own preposition (%s, %j)", (locale, nations, where) => {
    const language = LANGUAGES.find(([l]) => l === locale)!;
    expect(lines(card([{ ...BY_REASON.not_in_nation, nations }], language))[0]).toContain(` ${where}.`);
  });

  it("gives the API's label for a measure that this build's data does not name", () => {
    const newer = { asked: "tram_stops", measure: "indicator:tram_stops", label: "Tram stops", reason: "no_figure" } as NotChecked;
    expect(lines(card([newer]))).toEqual(["Not checked: no area here has a figure for “Tram stops”."]);
  });
});
