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

const THEMES = { safety: "Safety", education: "Schools & childcare", housing: "Housing & affordability" };
vi.mock("@/components/AppData", () => ({
  useData: () => ({
    manifest: {
      themes: { safety: { label: "Safety" }, education: { label: "Schools & childcare" }, housing: { label: "Housing & affordability" } },
      indicators: [{ id: "house_price", label: "Typical house price", unit: "£", theme: "housing" }],
      sources: { the_same_months: { period: { label: "12 months to October 2026", start: "2026-10-01", end: "2026-10-31", kind: "month" } }, price_paid: { period: { label: "12 months to October 2026", start: "2026-10-01", end: "2026-10-31", kind: "month" } }, ros_house_prices: { period: { label: "calendar year 2023", start: "2023-01-01", end: "2023-12-31", kind: "year" } } },
      presets: { balanced: { label: "Balanced" } }, geography: { active: ["E", "N", "I"], nations: {} },
    },
  }),
  useLiveability: () => ({ state: { profile: null, preset: "balanced" } }),
}));

const row = (measure: string, best: string[]) => ({ measure, label: measure, unit: "score", better: "higher", best });
const area = (code: string, name: string, overall: number, safety: number, housing: number | null) => ({
  code, name, level: "msoa", overall, overall_percentile: null, themes: { safety, education: null, housing }, indicators: {},
});

const ACROSS = {
  preset: "balanced",
  areas: [area("I02001877", "Dundalk No. 1 Urban", 71.65, 11, null), area("N21000710", "Newry E", 63.4, 2, 40)],
  rows: [row("overall", []), row("theme:safety", ["I02001877"]), row("theme:education", []), row("theme:housing", [])],
  overall_excludes: { I: ["education", "housing"], N: ["education"] },
  indicator_labels: {}, theme_labels: THEMES,
} as unknown as Comparison;

const card = (comparison: Comparison, locale = "en", messages: object = en) =>
  renderToStaticMarkup(
    createElement(NextIntlClientProvider, { locale, messages, timeZone: "Europe/London" } as never, createElement(ComparisonTable, { comparison })),
  );
const lines = (html: string) =>
  [...html.matchAll(/<p[^>]*data-testid="overall-excludes"[^>]*>(.*?)<\/p>/g)].map((m) => m[1].replaceAll("&#x27;", "'").replaceAll("&amp;", "&"));
/** The figures in bold, in the order of the table. */
const bold = (html: string) => [...html.matchAll(/<(?:td|span) class="[^"]*font-semibold[^"]*">([^<]*)</g)].map((m) => m[1]);

describe("overall scores that rest on different themes", () => {
  it("are not set in bold one above the other, and the card names what each leaves out", () => {
    const html = card(ACROSS);
    expect(bold(html)).toEqual(["11"]); // safety's; the overalls are 72 and 63
    expect(lines(html)).toEqual([
      "Ireland: the overall leaves out Schools & childcare and Housing & affordability.",
      "Northern Ireland: the overall leaves out Schools & childcare.",
    ]);
  });

  it.each([
    ["cy", cy, "Iwerddon: "],
    ["gd", gd, "Èirinn: "],
    ["ga", ga, "Éire: "],
  ])("are explained in %s", (locale, messages, nation) => {
    const [ireland, north] = lines(card(ACROSS, locale, messages));
    expect(ireland).toContain(nation);
    expect(ireland).not.toContain("leaves out");
    expect(north).not.toBe(ireland);
  });

  it("have their best in bold, and nothing to explain, on the same themes", () => {
    const same = { ...ACROSS, overall_excludes: {}, rows: [row("overall", ["N21000710"]), ...ACROSS.rows!.slice(1)] } as Comparison;
    expect(bold(card(same))).toEqual(["63", "11"]);
    expect(lines(card(same))).toEqual([]);
  });
});

// A list had York's prices and Edinburgh's in one order, and the card of the two named none as the cheaper
describe("prices that the nations publish apart", () => {
  const priced = {
    ...ACROSS,
    areas: [["E06000014", "York", 313_854], ["S12000036", "City of Edinburgh", 277_472]].map(([code, name, house_price]) =>
      ({ ...area(code as string, name as string, 60, 50, 50), indicators: { house_price } })),
    rows: [{ measure: "indicator:house_price", label: "Typical house price", unit: "£", better: "lower", best: ["S12000036"] }],
    overall_excludes: {}, measures: ["indicator:house_price"], indicator_labels: { house_price: "Typical house price" },
    published_by: { house_price: { price_paid: ["E"], ros_house_prices: ["S"] } },
  } as unknown as Comparison;
  const said = (html: string) => html.match(/data-testid="other-sources"[^>]*>(.*?)<\/p>/s)?.[1].replaceAll("&#x27;", "'").replaceAll("<!-- -->", "");

  it("has the lower one in bold, and says whose the figures are and of when", () => {
    const html = card(priced);
    expect(bold(html).join()).toContain("277");
    expect(bold(html).join()).not.toContain("313");
    expect(said(html)).toBe("Typical house price: These figures come from different sources: England (November 2025 – October 2026) and Scotland (2023).");
    expect(html).not.toContain("across-nations");
  });

  it.each([["cy", cy, "a'r Alban (2023)"], ["gd", gd, "Alba (2023)"], ["ga", ga, "Albain (2023)"]])("does so in %s", (locale, messages, scotland) => {
    expect(said(card(priced, locale, messages))?.toLowerCase()).toContain(scotland.toLowerCase());
  });

  /** The years under the figures, in the order of the table. */
  const years = (html: string) => [...html.matchAll(/data-testid="figure-years"[^>]*>([^<]*)/g)].map((m) => m[1]);

  // The line on it stood 475 px below the figures, and 1,540 px with five areas
  it.each([["en", en], ["cy", cy], ["gd", gd], ["ga", ga]])("has the years of each figure under it, in %s", (locale, messages) => {
    expect(years(card(priced, locale, messages))).toEqual(["2025–2026", "2023"]);
  });

  it("has none under a gap, nor where the figures are of one time or one source", () => {
    const [york, edinburgh] = priced.areas;
    const gap = { ...york, code: "S12000017", name: "Highland", indicators: { house_price: null } };
    expect(years(card({ ...priced, areas: [york, gap, edinburgh] } as unknown as Comparison))).toEqual(["2025–2026", "2023"]);
    expect(years(card({ ...priced, published_by: { house_price: { price_paid: ["E"], the_same_months: ["S"] } } }))).toEqual([]);
    expect(years(card({ ...priced, published_by: { house_price: { price_paid: ["E", "S"] } } }))).toEqual([]);
  });

  it("says nothing of a row that is not shown, or where one source has both", () => {
    const before = Object.fromEntries(Array.from({ length: 12 }, (_, i) => [`other_${i}`, `Other ${i}`]));
    const last = { ...priced, measures: [], indicator_labels: { ...before, ...priced.indicator_labels } };
    expect(said(card(last))).toBeUndefined();
    expect(said(card({ ...priced, published_by: { house_price: { price_paid: ["E", "W"] } } }))).toBeUndefined();
  });
});

/** What stands in bold, scores and figures, without a unit. */
const boldCells = (html: string) =>
  [...html.matchAll(/<(?:td|span) class="[^"]*font-semibold[^"]*">([^<]*)/g)].map((m) => m[1].replace("£", ""));

describe("a row of figures", () => {
  it("has the better one in bold, as the API says, and none where nobody judges it", () => {
    const figures = (a: object, indicators: object) => ({ ...a, indicators });
    const html = card({
      ...ACROSS,
      areas: [
        figures(area("E02002331", "Headingley", 60, 40, 50), { house_price: 260000, students: 40 }),
        figures(area("E02002332", "Roundhay", 60, 40, 50), { house_price: 390000, students: 5 }),
      ],
      rows: [row("indicator:house_price", ["E02002331"]), row("indicator:students", [])],
      overall_excludes: {},
      indicator_labels: { house_price: "Typical house price", students: "Full-time students" },
    } as unknown as Comparison);
    expect(boldCells(html)).toEqual(["260,000"]);
  });

  it("has neither of two figures in bold that are printed alike", () => {
    const crime = (violence: number[], safety = [40, 40]) => boldCells(card({
      ...ACROSS,
      areas: violence.map((v, i) => ({ ...area(`E0200233${i}`, `Area ${i}`, 60, safety[i] ?? 40, 50), indicators: { crime_violence: v } })),
      rows: [row("theme:safety", ["E02002331"]), row("indicator:crime_violence", ["E02002330"])],
      overall_excludes: {},
      indicator_labels: { crime_violence: "Violent and sexual offences" },
    } as unknown as Comparison));
    expect(crime([13.68, 13.71], [40.1, 40.4])).toEqual([]);
    expect(crime([13.68, 13.8], [40.1, 41.4])).toEqual(["41", "13.7"]);
    // Two of three are the lowest, as far as the card shows
    expect(crime([13.68, 13.71, 15])).toEqual(["13.7", "13.7"]);
  });
});
