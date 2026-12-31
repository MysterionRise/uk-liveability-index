import { NextIntlClientProvider } from "next-intl";
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";

import type { Comparison } from "@/lib/contracts.gen";
import cy from "@/messages/cy.json";
import en from "@/messages/en.json";
import ga from "@/messages/ga.json";
import gd from "@/messages/gd.json";

import { ComparisonTable } from "./ComparisonTable";

const levels = (mid: string) => ({ low: { label: "small area" }, mid: { label: mid }, upper: { label: "council" } });
const irish = (mid: string, upper: string) => ({ I: { mid: { one: mid }, upper: { one: upper } } });
const manifest = {
  themes: { safety: { label: "Safety" }, health: { label: "Health services" } },
  indicators: [] as object[], presets: { balanced: { label: "Balanced" } },
  i18n: {
    cy: { levels: irish("rhaniad etholiadol", "cyngor") },
    gd: { levels: irish("roinn-taghaidh", "comhairle") },
    ga: { levels: irish("toghroinn", "comhairle") },
  },
  geography: { active: ["E", "I"], nations: { E: { levels: levels("neighbourhood") }, I: { levels: levels("electoral division") } } },
};
vi.mock("@/components/AppData", () => ({
  useData: () => ({ manifest }),
  useLiveability: () => ({ state: { profile: null, preset: "balanced" } }),
}));

const LANGUAGES = [["en", en], ["cy", cy], ["gd", gd], ["ga", ga]] as const;
const area = (code: string, name: string, level: string, rest: object = {}) => ({
  code, name, level, overall: 50, overall_percentile: null, themes: { safety: 40, health: 60 }, indicators: {}, ...rest,
});
const COUNCIL = area("I06000006", "Donegal", "lad");
const DIVISION = area("I02000746", "Donegal", "msoa");

const card = (areas: object[], rest: object = {}, [locale, messages]: readonly [string, object] = LANGUAGES[0]) =>
  renderToStaticMarkup(
    createElement(NextIntlClientProvider, { locale, messages, timeZone: "Europe/London" } as never, createElement(ComparisonTable, {
      comparison: {
        preset: "balanced", areas, indicator_labels: {}, theme_labels: { safety: "Safety", health: "Health services" }, ...rest,
      } as unknown as Comparison,
    })),
  );
const text = (html: string) => html.replace(/<[^>]*>/g, "").replaceAll("&#x27;", "'").replaceAll("&amp;", "&");
const heads = (html: string) => [...html.matchAll(/<th [^>]*>([^<]+)<\/th>/g)].map((m) => m[1]);

describe("two areas of one name in a comparison (#619)", () => {
  it.each([
    [LANGUAGES[0], "council", "electoral division"],
    [LANGUAGES[1], "cyngor", "rhaniad etholiadol"],
    [LANGUAGES[2], "comhairle", "roinn-taghaidh"],
    [LANGUAGES[3], "comhairle", "toghroinn"],
  ])("have their level behind it, in the language of the page (%#)", (language, council, division) => {
    expect(heads(card([COUNCIL, DIVISION], {}, language))).toEqual([`Donegal (${council})`, `Donegal (${division})`]);
  });

  it("have it where a note under the table names one of them", () => {
    manifest.indicators = [{ id: "gp", theme: "health", label: "Distance to a GP" }];
    const html = card([COUNCIL, { ...DIVISION, left_out: { gp: 1 } }, area("E02002331", "Headingley", "msoa")]);
    expect(heads(html)[2]).toBe("Headingley");
    expect(text(html)).toContain("Donegal (electoral division), Health services: left out, no data: Distance to a GP");
  });

  it("stand as they are where the names differ", () => {
    expect(heads(card([COUNCIL, area("I02000760", "Letterkenny", "msoa")]))).toEqual(["Donegal", "Letterkenny"]);
  });
});
