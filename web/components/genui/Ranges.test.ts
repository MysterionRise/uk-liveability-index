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
const card = (own: object, locale: keyof typeof LANGUAGES = "en", rest: object = {}) => {
  const result = {
    level: "msoa", within: "Leeds", place: "Leeds", preset: "balanced", theme_weights: {}, sort_by: "overall", direction: "best",
    filters: [{ ...HILLS, at_least: 8, at_most: 15, by_default: false, met: 3, missing: 0, ...own }], shown: [HILLS],
    not_checked: [], hardest: null, total: 107, candidates: 0, results: [], near_misses: [], ...rest,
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

describe("two limits that contradict each other (#614)", () => {
  const apart = { at_least: 8, at_most: 5, by_default: true, met: 0 };

  it.each([
    ["en", "No area can meet both “Hilliness around homes 8% or more” and “Hilliness around homes 5% or less”."],
    ["cy", "Ni all unrhyw ardal fodloni “Hilliness around homes 8%"],
    ["gd", "Chan urrainn do sgìre sam bith “Hilliness around homes 8%"],
    ["ga", "Ní féidir le haon cheantar “Hilliness around homes 8%"],
  ] as const)("are both named, in %s", (locale, words) => {
    const said = card(apart, locale, { contradictory: [HILLS.measure] });
    expect(said).toContain(words);
    expect(said).not.toContain(LANGUAGES[locale].Ranked.none);
  });

  it("are not where there is something between them", () => {
    expect(card({ at_least: 8, at_most: 15 })).toContain(en.Ranked.none);
  });
});
