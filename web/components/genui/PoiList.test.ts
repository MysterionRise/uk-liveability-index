import { NextIntlClientProvider } from "next-intl";
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";

import type { PoiResult } from "@/lib/contracts.gen";
import cy from "@/messages/cy.json";
import en from "@/messages/en.json";
import ga from "@/messages/ga.json";
import gd from "@/messages/gd.json";

import { PoiList } from "./PoiList";

vi.mock("@/components/AppData", () => ({
  useData: () => ({ manifest: { geography: { active: ["E", "W", "S", "N", "I"], nations: {} } } }),
  useLiveability: () => ({ update: () => {} }),
}));

const places = (shown: number, rest: Partial<PoiResult> = {}) =>
  ({
    category: "pub", origin: { lon: -1.57, lat: 53.82 }, origin_label: "LS6 3AA", max_km: 2, within: shown,
    not_covered: [], note: null,
    pois: Array.from({ length: shown }, (_, i) => ({
      category: "pub", name: `Pub ${i}`, distance_m: 100 * i, point: { lon: -1.57, lat: 53.82 },
      source: "OpenStreetMap", licence: "ODbL-1.0", detail: {},
    })),
    ...rest,
  }) as PoiResult;

const card = (result: PoiResult, locale = "en", messages: object = en) =>
  renderToStaticMarkup(
    createElement(NextIntlClientProvider, { locale, messages, timeZone: "Europe/London" } as never, createElement(PoiList, { result })),
  )
    .replace(/<[^>]+>/g, "\n")
    .replace(/&#x27;/g, "'");

describe("how many places there are", () => {
  it("says how many are in the radius when the list stops short of them", () => {
    const said = card(places(8, { within: 1639, max_km: 1.5 }));
    expect(said).toContain("8 nearest of 1,639 within 1.5 km");
    expect(said).not.toContain("8 found");
  });

  it("gives the one number when the list has them all", () => {
    expect(card(places(8))).toContain("8 found");
    expect(card(places(8))).not.toContain("nearest of");
  });
});

describe("a nation the index has no such places for", () => {
  const schools = { category: "primary_school", origin_label: "Ranelagh (Dublin City)", not_covered: ["I"] };

  it("is named, in place of advice to search wider", () => {
    const said = card(places(0, schools));
    expect(said).toContain("The index has no data on places of this kind in Ireland");
    expect(said).toContain("doesn't mean there are none");
    expect(said).not.toContain("larger radius");
  });

  it("is named above a list of the others'", () => {
    const said = card(places(4, schools));
    expect(said).toContain("in Ireland: the list leaves them out");
    expect(said).not.toContain("doesn't mean there are none");
  });

  it("has its pubs, and only their ratings are missing", () => {
    for (const shown of [0, 3]) {
      const said = card(places(shown, { category: "well_run_pub", not_covered: ["I"] }));
      expect(said).toContain("no food hygiene ratings for pubs in Ireland, so it can't tell which of them are well run");
      expect(said).not.toContain("no data on places");
      expect(said).not.toContain("larger radius");
    }
  });

  it("is not named where the places are only further away", () => {
    expect(card(places(0))).toContain("try a larger radius");
    expect(card(places(0))).not.toContain("no data");
    // There is no larger one to try
    const widest = card(places(0, { max_km: 20 }));
    expect(widest).toContain("None within 20 km.");
    expect(widest).not.toContain("larger radius");
  });

  it.each([
    ["cy", cy, "yn Iwerddon", "Y 8 agosaf o 39 o fewn 2 km"],
    ["gd", gd, "ann an Èirinn", "8 as fhaisge à 39 taobh a-staigh 2 km"],
    ["ga", ga, "in Éirinn", "8 is gaire as 39 laistigh de 2 km"],
  ])("is named in %s as well", (locale, messages, where, count) => {
    for (const shown of [0, 4]) {
      const said = card(places(shown, schools), locale, messages);
      expect(said).toContain(where);
      expect(said).not.toContain("The index");
    }
    expect(card(places(8, { within: 39 }), locale, messages)).toContain(count);
  });
});
