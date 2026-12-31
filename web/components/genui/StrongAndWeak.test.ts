import { NextIntlClientProvider } from "next-intl";
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";

import type { AreaProfile } from "@/lib/contracts.gen";
import en from "@/messages/en.json";

import { AreaProfileCard } from "./AreaProfileCard";

const names = { rail_service: "Rail service nearby", gigabit_broadband: "Gigabit broadband availability" };

vi.mock("@/components/AppData", () => ({
  useData: () => ({
    manifest: {
      themes: {}, presets: { balanced: { label: "Balanced" } }, geography: { active: ["E"], nations: {} },
      indicators: Object.entries(names).map(([id, label]) => ({ id, label, theme: "transport" })), scored_indicators: Object.keys(names),
    },
    scores: null,
  }),
  useLiveability: () => ({ update: () => {}, state: { profile: null, preset: "balanced", shortlist: [], compare_within: "uk" } }),
}));

const measures = (...ids: (keyof typeof names)[]) => ids.map((id) => ({ id, label: id, theme: "transport", unit: "", score: 16, percentile: 72 }));
/** The headings and the measures that the card names, in its order. */
const said = (strengths: object[], weaknesses: object[]) => {
  const profile = {
    lsoa21cd: "E01011436", lsoa_name: "Leeds 077C", neighbourhood: "Garforth East", local_authority: "Leeds", nation: "E",
    urban_rural: "Urban", population: 1500, preset: "balanced", overall: 71, overall_percentile: 90, percentile_within: "all",
    themes: [], strengths, weaknesses, key_facts: [], flags: [], centre: { lat: 53.8, lon: -1.4 }, bbox: [-1.4, 53.7, -1.3, 53.8],
  } as unknown as AreaProfile;
  const html = renderToStaticMarkup(
    createElement(NextIntlClientProvider, { locale: "en", messages: en, timeZone: "Europe/London" } as never, createElement(AreaProfileCard, { profile })),
  );
  const named: string[] = ["Strengths", "Weaker spots", ...Object.values(names)];
  return html.split(/<[^>]*>/).filter((text) => named.includes(text));
};

describe("what an area does best and worst in (#566)", () => {
  it("is named under a heading for each side", () => {
    expect(said(measures("rail_service"), measures("gigabit_broadband"))).toEqual([
      "Strengths", names.rail_service, "Weaker spots", names.gigabit_broadband,
    ]);
  });

  it("has no heading for a side with nothing on it", () => {
    expect(said([], measures("gigabit_broadband", "rail_service"))).toEqual([
      "Weaker spots", names.gigabit_broadband, names.rail_service,
    ]);
    expect(said(measures("rail_service"), [])).toEqual(["Strengths", names.rail_service]);
    expect(said([], [])).toEqual([]);
  });
});
