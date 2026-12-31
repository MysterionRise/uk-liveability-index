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

const HILLS = { measure: "indicator:hilliness", label: "Hilliness around homes", unit: "% slope" };
vi.mock("@/components/AppData", () => ({
  useData: () => ({
    manifest: {
      themes: {}, presets: { balanced: { label: "Balanced" } }, i18n: {}, geography: { active: ["E"], nations: {} },
      indicators: [{ id: "hilliness", label: "Hilliness around homes", unit: "% slope", unit_code: "pct_slope" }],
    },
  }),
  useLiveability: () => ({ update: () => {}, state: { profile: null, preset: "balanced", shortlist: [] } }),
}));

const LANGUAGES = { en, cy, gd, ga };
/** "Hills, but at most 15%", with nothing left in Leeds */
const card = (own: object, locale: keyof typeof LANGUAGES = "en") => {
  const result = {
    level: "msoa", within: "Leeds", place: "Leeds", preset: "balanced", theme_weights: {}, sort_by: "overall", direction: "best",
    filters: [{ ...HILLS, at_least: 8, at_most: 15, by_default: false, met: 3, missing: 0, ...own }], shown: [HILLS],
    not_checked: [], hardest: null, total: 107, candidates: 0, results: [], near_misses: [],
  } as unknown as RankResult;
  const html = renderToStaticMarkup(
    createElement(NextIntlClientProvider, { locale, messages: LANGUAGES[locale], timeZone: "Europe/London" } as never, createElement(RankedList, { result })),
  );
  return html.replace(/<[^>]+>/g, " ").replace(/&#x27;/g, "'").replace(/\s+/g, " ");
};
const RANGE = "Hilliness around homes 8% – 15%";

describe("a range with one end that the visitor gave (#616)", () => {
  it.each(["en", "cy", "gd", "ga"] as const)("names the end that is our choice, in %s", (locale) => {
    const { ourChoice, ourChoiceNote } = LANGUAGES[locale].Ranked;
    const said = card({ default_end: "at_least" }, locale);
    expect(said).toContain(`${RANGE} · ${ourChoice}: 8% 3`);
    expect(said).toContain(ourChoiceNote);
    expect(card({ default_end: "at_most" }, locale)).toContain(`${RANGE} · ${ourChoice}: 15% 3`);
  });

  it("is our choice as a whole where nobody gave either", () => {
    expect(card({ by_default: true })).toContain(`${RANGE} · our choice 3`);
  });

  it("is nobody's but theirs where they gave both", () => {
    expect(card({ default_end: null })).toContain(`${RANGE} 3`);
    expect(card({})).not.toContain("our choice");
  });
});
