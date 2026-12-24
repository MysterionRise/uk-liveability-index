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
      indicators: [], presets: { balanced: { label: "Balanced" } }, geography: { active: ["E", "N", "I"], nations: {} },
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
    const cells = [...html.matchAll(/<td class="([^"]*)">(?!<span class="flex)(.*?)<\/td>/g)].filter((m) => m[1].includes("font-semibold"));
    expect(cells).toHaveLength(1);
    expect(cells[0][2]).toContain("260");
  });
});
