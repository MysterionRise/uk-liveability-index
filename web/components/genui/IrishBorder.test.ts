import { NextIntlClientProvider } from "next-intl";
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";

import type { RankResult } from "@/lib/contracts.gen";
import cy from "@/messages/cy.json";
import en from "@/messages/en.json";
import ga from "@/messages/ga.json";
import gd from "@/messages/gd.json";

import { RankedList } from "./RankedList";

const VIOLENCE = { measure: "indicator:crime_violence", label: "Violent and sexual offences", unit: "per 1,000 residents a year" };
vi.mock("@/components/AppData", () => ({
  useData: () => ({
    manifest: {
      themes: {}, presets: { balanced: { label: "Balanced" } }, i18n: {}, geography: { active: ["N", "I"], nations: {} },
      indicators: [{ id: "crime_violence", label: "Violent and sexual offences", unit: "per 1,000 residents a year", unit_code: "per_1000_year" }],
    },
  }),
  useLiveability: () => ({ update: () => {}, state: { profile: null, preset: "balanced", shortlist: [] } }),
}));

const near = (code: string, name: string, value: number) => ({
  code, name, local_authority: name, misses: [{ measure: VIOLENCE.measure, value }],
});
/** "Safe places within 30 km of Newry": 20 is no limit for the Irish side, where the middle is 4 */
const card = (own: object, locale: "en" | "cy" | "gd" | "ga" = "en") => {
  const result = {
    level: "msoa", within: "within 30 km of Newry", place: "Newry", radius_km: 30, preset: "balanced", theme_weights: {}, sort_by: "overall",
    direction: "best", filters: [{ ...VIOLENCE, at_most: 20, at_least: null, by_default: true, met: 95, missing: 0, ...own }], shown: [VIOLENCE],
    not_checked: [], hardest: null, total: 153, candidates: 0, results: [],
    near_misses: [near("I0001", "Dundalk", 3.04), near("N0001", "Newry", 20.04)],
  } as unknown as RankResult;
  const messages = { en, cy, gd, ga }[locale];
  const html = renderToStaticMarkup(
    createElement(NextIntlClientProvider, { locale, messages, timeZone: "Europe/London" } as never, createElement(RankedList, { result })),
  );
  return html.replace(/<[^>]+>/g, " ").replace(/\s+/g, " ");
};

describe("crime on both sides of the Irish border (#612)", () => {
  it("has the limit of each side in its condition and beside what misses it", () => {
    const said = card({ at_most_by_nation: { I: 3 } });
    expect(said).toContain("Violent and sexual offences 20 per 1,000 residents a year or less (Ireland: 3)");
    expect(said).toContain("3.04 · limit 3 per 1,000");
    expect(said).toContain("20.04 · limit 20 per 1,000");
  });

  it("names both sides beside the limit of a third nation, and none twice", () => {
    const own = { at_most_by_nation: { I: 3, N: 11 } };
    expect(card(own)).toContain("20 per 1,000 residents a year or less (Ireland: 3, Northern Ireland: 11)");
    const alone = card({ ...own, at_most: 11 });
    expect(alone).toContain("11 per 1,000 residents a year or less (Ireland: 3)");
    expect(alone).toContain("20.0 · limit 11 per 1,000");
  });

  it.each([["cy", "(Iwerddon: 3)"], ["gd", "(Èirinn: 3)"], ["ga", "(Éire: 3)"]] as const)("is said in %s", (locale, words) => {
    expect(card({ at_most_by_nation: { I: 3 } }, locale)).toContain(words);
  });

  it.each([{}, { at_most_by_nation: {} }])("has one limit where it is one count: %o", (own) => {
    expect(card(own)).not.toContain("Ireland");
  });
});
