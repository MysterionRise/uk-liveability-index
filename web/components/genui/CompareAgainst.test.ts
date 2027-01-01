import { readFileSync } from "node:fs";
import path from "node:path";

import { NextIntlClientProvider } from "next-intl";
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";

import type { AreaProfile } from "@/lib/contracts.gen";
import cy from "@/messages/cy.json";
import en from "@/messages/en.json";
import ga from "@/messages/ga.json";
import gd from "@/messages/gd.json";

import { AreaProfileCard } from "./AreaProfileCard";

// The committed demo's catalogue, as the whole build's: five nations, and what each measure covers
const page = vi.hoisted(() => ({ compare_within: "uk", manifest: null as object | null }));
page.manifest = {
  ...JSON.parse(readFileSync(path.resolve(import.meta.dirname, "../../../fixtures/demo/serve/manifest.json"), "utf8")),
  demo: undefined,
};
vi.mock("@/components/AppData", () => ({
  useData: () => ({ manifest: page.manifest, scores: null }),
  useLiveability: () => ({ update: () => {}, state: { profile: null, preset: "balanced", shortlist: [], compare_within: page.compare_within } }),
}));

const measure = (id: string, percentile: number, percentile_nation: number, percentile_urban_rural: number) => ({
  id, label: id, theme: "x", unit: "", percentile, percentile_nation, percentile_urban_rural,
});
const RAIL = measure("rail_service", 88, 95, 85);
const RENT = measure("house_price", 60, 60, 60);
const GPS = measure("gp_quality", 70, 70, 81);
const RAIN = measure("wet_days", 6, 24, 4);
const AIR = measure("pm25", 40, 11, 97);
type Base = "uk" | "nation" | "urban_rural";
const SIDES = {
  strengths: [RAIL], weaknesses: [RAIN],
  compared_within: { nation: { strengths: [RAIL, RENT], weaknesses: [AIR] }, urban_rural: { strengths: [AIR, GPS], weaknesses: [RAIN] } },
};
/** The names under the two headings, and what stands over each, on a card of Anniesland East. */
const card = (compare_within: Base, rest: object = {}, locale: "en" | "cy" | "gd" | "ga" = "en") => {
  page.compare_within = compare_within;
  const profile = {
    lsoa21cd: "S01010264", lsoa_name: "Anniesland East - 01", neighbourhood: "Anniesland East", local_authority: "Glasgow City", nation: "S",
    urban_rural: "Large Urban Areas", population: 800, preset: "balanced", overall: 60, overall_percentile: 60, percentile_within: "all",
    themes: [], key_facts: [], flags: [], centre: { lat: 55.9, lon: -4.3 }, bbox: [-4.4, 55.8, -4.2, 55.95], ...SIDES, ...rest,
  } as unknown as AreaProfile;
  const messages = { en, cy, gd, ga }[locale];
  const html = renderToStaticMarkup(
    createElement(NextIntlClientProvider, { locale, messages, timeZone: "Europe/London" } as never, createElement(AreaProfileCard, { profile })),
  );
  const sides = html.slice(html.indexOf("mt-3 grid grid-cols-2 gap-3"));
  return [...sides.slice(0, sides.indexOf("<dl")).matchAll(/<div(?: title="([^"]*)")?>([^<]+)</g)].map(([, title, name]) => ({ name, title }));
};

describe("what an area does best and worst in, by the page's setting (#579)", () => {
  it("is among every area that has the measure by default", () => {
    expect(card("uk").map((s) => s.title)).toEqual([
      "Rail service nearby: better than 88% of areas in England, Wales and Scotland",
      "Wet days: better than 6% of areas in the UK",
    ]);
  });

  it("says how many are level with it, on the setting where many are (#680)", () => {
    const air = { ...AIR, percentile: 66, better_than: 33, level_with: 67, better_than_urban_rural: 0, level_with_urban_rural: 12 };
    const sides = { strengths: [air], weaknesses: [], compared_within: { nation: { strengths: [], weaknesses: [air] }, urban_rural: { strengths: [air], weaknesses: [] } } };
    const over = (base: Base, locale?: "en" | "cy" | "gd" | "ga") => card(base, sides, locale)[0].title;
    expect(over("uk")).toBe("Fine particles (PM2.5): better than 33% of the UK and Ireland, level with 67%");
    expect(over("nation")).toBe("Fine particles (PM2.5): better than 11% of its nation");
    expect(over("urban_rural")).toBe("Fine particles (PM2.5): better than 0% of similar urban/rural areas, level with 12%");
    expect(over("uk", "cy")).toMatch(/: yn well na 33% .*, yn gydradd â 67%$/);
    expect(over("uk", "gd")).toMatch(/: nas fheàrr na 33% .*, co-ionann ri 67%$/);
    expect(over("uk", "ga")).toMatch(/: níos fearr ná 33% .*, cothrom le 67%$/);
  });

  it("is within the nation where the page compares there, with that percentile", () => {
    expect(card("nation").map((s) => s.title)).toEqual([
      "Rail service nearby: better than 95% of its nation",
      // Ranked within each nation on every setting, as the map says it
      "Typical house price: better than 60% of Scotland",
      "Fine particles (PM2.5): better than 11% of its nation",
    ]);
  });

  it("is among areas of the same type, also for what one nation alone has", () => {
    expect(card("urban_rural").map((s) => s.title)).toEqual([
      "Fine particles (PM2.5): better than 97% of similar urban/rural areas",
      "GP practice ratings: better than 81% of similar urban/rural areas",
      "Wet days: better than 4% of similar urban/rural areas",
    ]);
  });

  it("is of Ireland on the default setting, where the nation compares within itself", () => {
    expect(card("uk", { nation: "I", strengths: [AIR] })[0].title).toBe("Fine particles (PM2.5): better than 40% of Ireland");
  });

  it("is among neighbourhoods on the card of one, as in the map's text (#651)", () => {
    const whole = { level: "msoa", code: "S02001933", msoa21cd: "S02001933" };
    expect(card("uk", whole).map((s) => s.title)).toEqual([
      "Rail service nearby: better than 88% of neighbourhoods in England, Wales and Scotland",
      "Wet days: better than 6% of neighbourhoods in the UK",
    ]);
    expect(card("nation", whole).map((s) => s.title)).toEqual([
      "Rail service nearby: better than 95% of neighbourhoods in Scotland",
      "Typical house price: better than 60% of neighbourhoods in Scotland",
      "Fine particles (PM2.5): better than 11% of neighbourhoods in Scotland",
    ]);
    expect(card("urban_rural", whole)[0].title).toBe("Fine particles (PM2.5): better than 97% of similar urban/rural areas");
  });

  it("stays the default's on a card from before the API gave the others", () => {
    const old = { compared_within: undefined, strengths: [{ id: "rail_service", label: "rail", theme: "x", unit: "", percentile: 88 }], weaknesses: [] };
    // Named, with no percentile of another base over it
    for (const base of ["nation", "urban_rural"] as const) expect(card(base, old)).toEqual([{ name: "Rail service nearby", title: undefined }]);
    expect(card("uk", old)[0].title).toContain("better than 88%");
  });

  it.each(["cy", "gd", "ga"] as const)("is said in %s", (locale) => {
    const [rail] = card("nation", {}, locale);
    expect(rail.title).toContain("95%");
    expect(rail.title).not.toContain("better");
  });
});
