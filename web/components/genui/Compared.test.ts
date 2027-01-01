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
const text = (html: string) => html.split(/<[^>]*>/).join("").replaceAll("&#x27;", "'").replaceAll("&amp;", "&");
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

describe("what a comparison was asked about (#489)", () => {
  const figures = { coast_distance: 12.4, gp: 800, house_price: null };
  const asked = {
    measures: ["indicator:coast_distance", "theme:health", "urban_share"],
    // As the API orders them: what was asked about is the first of its kind
    theme_labels: { health: "Health services", safety: "Safety" },
    indicator_labels: { coast_distance: "Distance to the coast", gp: "Distance to a GP" },
    rows: [
      { measure: "indicator:coast_distance", label: "Distance to the coast", unit: "km", better: null, best: [] },
      { measure: "theme:health", label: "Health services", unit: "score", better: "higher", best: ["I02000746"] },
      { measure: "urban_share", label: "Residents in urban areas", unit: "%", better: null, best: [] },
    ],
  };
  const areas = [
    { ...COUNCIL, urban_share: 27.4, indicators: figures },
    { ...DIVISION, urban_share: 100, indicators: figures, themes: { safety: 40, health: 65 } },
  ];
  const rows = (html: string) => [...html.matchAll(/<tr[^>]*>(.*?)<\/tr>/gs)].slice(1).map((m) => [...m[1].matchAll(/<td[^>]*>(.*?)<\/td>/gs)].map((c) => text(c[1])));

  it("comes first, in the order asked, and each row is there once", () => {
    manifest.indicators = [
      { id: "coast_distance", label: "Distance to the coast", unit: "km" }, { id: "gp", label: "Distance to a GP", unit: "metres" },
    ];
    const html = card(areas, asked);
    expect(rows(html).map(([label]) => label)).toEqual([
      "Distance to the coast", "Health services", "Residents in urban areas", "Overall", "Safety", "Distance to a GP",
    ]);
    expect(rows(html)[1]).toEqual(["Health services", "60", "65"]);
    // Set apart from the usual table
    expect(html.match(/<tbody/g)).toHaveLength(2);
  });

  it("has a row for the residents in urban areas, which only a question brings", () => {
    expect(rows(card(areas, asked))[2]).toEqual(["Residents in urban areas", "27%", "100%"]);
    expect(rows(card(areas, asked, LANGUAGES[3]))[2][0]).toBe(ga.Ranked.urbanShare);
    expect(text(card(areas))).not.toContain("urban");
  });

  it.each(LANGUAGES)("is before the measures that count most, and the line under the table says so (%s)", (...language) => {
    const { byWeight, byWeightAfterAsked } = language[1].Comparison;
    const [with_it, without] = [asked, { ...asked, measures: [] }].map((rest) => text(card(areas, rest, language)));
    expect(with_it).toContain(byWeightAfterAsked);
    expect(with_it).not.toContain(byWeight);
    expect(without).toContain(byWeight);
    expect(without).not.toContain(byWeightAfterAsked);
  });

  it("is the usual table where nothing was", () => {
    const usual = card(areas, { ...asked, measures: [] });
    expect(rows(usual).map(([label]) => label)).toEqual(["Overall", "Health services", "Safety", "Distance to the coast", "Distance to a GP"]);
    expect(usual.match(/<tbody/g)).toHaveLength(1);
    // One kept from before the API said what was asked
    expect(card(areas, { ...asked, measures: undefined, not_checked: undefined })).toBe(usual);
  });

  it.each(LANGUAGES)("says above the table what has no figure, and why (%s)", (...language) => {
    const entry = (rest: object) => ({ asked: "x", measure: null, label: "x", reason: "unknown_measure", nations: [], ...rest });
    const html = card(areas, {
      not_checked: [
        entry({ asked: "house_price", measure: "indicator:house_price", label: "Typical house price", reason: "not_in_nation", nations: ["I"] }),
        entry({ asked: "vibes", label: "vibes" }),
      ],
    }, language);
    const said = [...html.matchAll(/<p[^>]*data-testid="not-checked"[^>]*>(.*?)<\/p>/gs)].map((m) => text(m[1]));
    const words = language[1].Ranked.notChecked;
    expect(said).toEqual([
      words.not_in_nation.replace("{label}", "Typical house price").replace("{where}", language[1].Nations.in_I),
      words.unknown_measure.replace("{label}", "vibes"),
    ]);
    expect(html.lastIndexOf('data-testid="not-checked"')).toBeLessThan(html.indexOf("<table"));
  });
});

describe("a figure of a comparison that is no count (#598)", () => {
  it.each(LANGUAGES)("says so under it, and the counted one beside it does not (%s)", (...language) => {
    manifest.indicators = [{ id: "crime_burglary", label: "Burglary", unit: "per 1,000 residents a year" }];
    const burglary = (area: object, crime_burglary: number) => ({ ...area, indicators: { crime_burglary } });
    const html = card([burglary(COUNCIL, 3.2), burglary(DIVISION, 4.1)], {
      indicator_labels: { crime_burglary: "Burglary" }, estimated: { crime_burglary: ["I02000746"] },
    }, language);
    const [, counted, guessed] = [...html.match(/<tr[^>]*>(?:(?!<tr).)*3\.2.*?<\/tr>/s)![0].matchAll(/<td[^>]*>(.*?)<\/td>/gs)].map((c) => text(c[1]));
    expect(counted).not.toContain(language[1].Quality.imputed);
    expect(guessed).toMatch(new RegExp(`${language[1].Quality.imputed}$`));
  });
});
