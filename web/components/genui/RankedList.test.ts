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

// The card itself, as the server would send it: the demo's browser tests have no county of
// several councils (West Yorkshire is Leeds alone there), and no council a county divides
const CATALOGUE = {
  themes: { education: { label: "Schools & childcare" } },
  indicators: [{ id: "house_price", label: "Typical house price", unit: "£", unit_code: "gbp" }],
  presets: { balanced: { label: "Balanced" } },
  geography: { active: ["E", "I"], nations: {} },
};
vi.mock("@/components/AppData", () => ({
  useData: () => ({ manifest: CATALOGUE }),
  useLiveability: () => ({ update: () => {}, state: { profile: null, preset: "balanced", shortlist: [] } }),
}));

const YORKSHIRE = [
  "Barnsley", "Bradford", "Calderdale", "Doncaster", "East Riding of Yorkshire", "Kingston upon Hull, City of",
  "Kirklees", "Leeds", "Middlesbrough", "North Yorkshire", "Redcar and Cleveland", "Rotherham", "Sheffield",
  "Stockton-on-Tees", "Wakefield", "York",
];

const ranking = (rest: Partial<RankResult>) =>
  ({
    level: "msoa", within: "Yorkshire", place: "Yorkshire", preset: "balanced", theme_weights: {}, sort_by: "overall",
    direction: "best", filters: [], total: 695, candidates: 695,
    results: ["Sheffield", "Stockton-on-Tees"].map((local_authority, i) => ({
      rank: i + 1, level: "msoa", code: `E0200000${i}`, name: `Area ${i}`, local_authority, overall: 72 - i,
      median_price: 276000, overall_percentile: null, themes: {}, population: 8000, centre: { lon: -1.5, lat: 54 },
    })),
    ...rest,
  }) as RankResult;

const card = (result: RankResult, locale = "en", messages: object = en) =>
  renderToStaticMarkup(
    createElement(NextIntlClientProvider, { locale, messages, timeZone: "Europe/London" } as never, createElement(RankedList, { result })),
  );
const text = (html: string | undefined) => (html ?? "").replace(/<[^>]+>/g, "\n").replace(/\n+/g, "\n").trim();

describe("the card of a county's ranking", () => {
  const html = card(
    ranking({
      covers: YORKSHIRE.map((name) => ({
        name,
        part: name === "Stockton-on-Tees" ? { inside: ["North Yorkshire"], outside: ["County Durham"] } : null,
      })),
    }),
  );
  const covers = html.match(/<details[^>]*data-testid="covers".*?<\/details>/s)?.[0];

  it("counts the councils above the list, and folds their names under the count", () => {
    expect(text(covers?.match(/<summary.*?<\/summary>/s)?.[0])).toBe("Covers 16 councils, 1 only in part");
    expect(html.indexOf('data-testid="covers"')).toBeLessThan(html.indexOf("<ol"));
    for (const name of YORKSHIRE) expect(text(covers)).toContain(name);
    expect(text(covers)).toContain("Stockton-on-Tees is only partly inside");
    expect(covers).not.toMatch(/^<details[^>]*\sopen\b/);
  });

  it("marks the row in the divided council, and never cuts its price for it", () => {
    const row = html.match(/<li.*?<\/li>/gs)![1];
    expect(text(row)).toContain("Stockton-on-Tees (partly in North Yorkshire)");
    expect(html).not.toContain("[object Object]");
    // On a phone the line was cut at its end, where the price is: it wraps, before the price
    const line = row.match(/<span [^>]*class="([^"]*)">Stockton-on-Tees.*?<\/span>/s)!;
    expect(line[1].split(" ")).not.toContain("truncate");
    expect(line[0]).toMatch(/<span class="whitespace-nowrap">[^<]*typical price £276,000<\/span>/);
  });

  it("names two councils with nothing to open, and has no line for a place", () => {
    const two = card(ranking({ covers: [{ name: "Cardiff", part: null }, { name: "Vale of Glamorgan", part: null }] }));
    expect(two).not.toContain("<details");
    expect(text(two)).toContain("Covers 2 councils: Cardiff · Vale of Glamorgan");
    expect(card(ranking({ covers: null }))).not.toContain("Covers");
  });
});

const CAP = { measure: "indicator:house_price", label: "Typical house price", unit: "£", at_most: 300000, at_least: null, missing: 0 };
const SCHOOLS = { measure: "theme:education", label: "Schools & childcare", unit: "score", at_most: null, at_least: 60, missing: 0 };
const URBAN = { measure: "urban_share", label: "Residents in urban areas", unit: "%", at_most: null, at_least: 50, missing: 0 };
const RURAL = { ...URBAN, at_most: 50, at_least: null };

describe("the card of a filtered ranking", () => {
  // The line under the title
  const subtitle = (html: string) => text(html.match(/<\/h3><p.*?<\/p>/s)?.[0]);

  it("names each filter, and counts what is left of the whole scope", () => {
    // It read "5 matched" of 74, and nothing said by what (#356)
    const html = card(ranking({ filters: [CAP, SCHOOLS, URBAN], total: 74, candidates: 5, sort_by: "indicator:house_price" }));
    expect(subtitle(html)).toBe(
      "5 of 74 · Typical house price £300,000 or less · Schools &amp; childcare 60 or more · towns and cities only · ranked by Typical house price",
    );
    expect(subtitle(card(ranking({ filters: [RURAL], total: 74, candidates: 9 })))).toBe("9 of 74 · rural areas only · weighting: Balanced");
  });

  it("says nothing of filters where there are none", () => {
    expect(subtitle(card(ranking({})))).toBe("695 matched · weighting: Balanced");
    // A scope with areas the measure is not known for is not all in the list
    expect(subtitle(card(ranking({ total: 700, sort_by: "indicator:house_price" })))).toBe("695 of 700 · ranked by Typical house price");
  });

  it("says how many areas a filter has no figure for", () => {
    const html = card(ranking({ filters: [{ ...CAP, missing: 34 }, SCHOOLS], total: 153, candidates: 66 }));
    const notes = html.match(/<p[^>]*data-testid="left-out".*?<\/p>/gs)!.map(text);
    expect(notes).toEqual(["34 areas are not shown because they have no figure for “Typical house price”."]);
    expect(card(ranking({ filters: [{ ...CAP, missing: 1 }] }))).toContain("1 area is not shown because it has no figure");
    expect(card(ranking({ filters: [CAP] }))).not.toContain("left-out");
  });

  it("says the same of the measure the list is ranked by", () => {
    // 30 km of Newry by price: "119 of 153", and not a word on the other 34 (#409)
    const byPrice = { sort_by: "indicator:house_price", total: 153, candidates: 119, sort_missing: 34 };
    const html = card(ranking(byPrice));
    expect(text(html)).toContain("34 areas are not shown because they have no figure for “Typical house price”.");
    expect(card(ranking({ ...byPrice, sort_missing: 0 }))).not.toContain("left-out");
  });

  it.each([
    [1, "1 cheantar"], [2, "2 cheantar"], [6, "6 cheantar"], [7, "7 gceantar"], [34, "34 ceantar"],
  ])("counts %i areas in Irish", (missing, words) => {
    expect(text(card(ranking({ filters: [{ ...CAP, missing }] }), "ga", ga))).toContain(`Ní thaispeántar ${words} toisc`);
  });

  it.each([
    ["en", en, "No matching areas"], ["cy", cy, "Ardaloedd"], ["gd", gd, "Sgìrean"], ["ga", ga, "Ceantair"],
  ])("speaks of areas, not of one, when there are none (%s)", (locale, messages, start) => {
    const html = card(ranking({ filters: [CAP], candidates: 0, results: [] }), locale, messages);
    expect(text(html.match(/<h3.*?<\/h3>/s)?.[0])).toMatch(new RegExp(`^${start} `));
  });

  it("is a sentence when nothing meets the filters, never a top 0", () => {
    const nothing = ranking({ filters: [CAP], total: 153, candidates: 0, results: [] });
    const html = card(nothing);
    expect(text(html.match(/<h3.*?<\/h3>/s)?.[0])).toBe("No matching areas in Yorkshire");
    expect(subtitle(html)).toBe("0 of 153 · Typical house price £300,000 or less · weighting: Balanced");
    expect(text(html)).toContain("No area here meets every condition above");
    expect(html).not.toContain("<ol");
    expect(text(html)).not.toContain(en.Ranked.note);
    for (const [locale, messages] of [["cy", cy], ["gd", gd], ["ga", ga]] as const) {
      const title = text(card(nothing, locale, messages).match(/<h3.*?<\/h3>/s)?.[0]);
      expect(title, locale).not.toMatch(/0/);
      expect(title, locale).toContain("Yorkshire");
    }
  });
});

describe("a ranking of areas whose overalls rest on different themes", () => {
  it("names what each nation's leaves out, and says nothing where there is no difference", () => {
    const html = card(ranking({ overall_excludes: { I: ["education"] } }));
    const line = html.match(/<p[^>]*data-testid="overall-excludes"[^>]*>.*?<\/p>/s)?.[0];
    expect(text(line)).toBe("Ireland: the overall leaves out Schools &amp; childcare.");
    expect(card(ranking({ overall_excludes: {} }))).not.toContain("overall-excludes");
  });
});

// "The best areas in the UK" was ten places in Ireland (#639)
describe("a list of whole countries", () => {
  const LANGUAGES = { en, cy, gd, ga };
  const country = (nations: string[], within: string | null, locale: keyof typeof LANGUAGES, rest: Partial<RankResult> = {}) =>
    text(card(ranking({ nations, within, place: within, ...rest }), locale, LANGUAGES[locale]));
  const SCORE = { of: "uk", why: "score" } as const;

  it.each([
    ["en", "in the UK (England, Wales, Scotland, Northern Ireland)", "in Great Britain (England, Wales, Scotland)"],
    ["cy", "yn y DU (Lloegr, Cymru, ", "ym Mhrydain Fawr (Lloegr, Cymru, "],
    ["gd", "san RA (Sasainn, ", "ann am Breatainn Mhòr (Sasainn, "],
    ["ga", "sa RA (Sasana, ", "sa Bhreatain Mhór (Sasana, "],
  ] as const)("is called by its name in %s, with its nations after it", (locale, uk, britain) => {
    expect(country(["E", "W", "S", "N"], "the UK (England, Scotland, Wales and Northern Ireland)", locale)).toContain(uk);
    expect(country(["E", "W", "S"], "Great Britain (England, Scotland and Wales)", locale)).toContain(britain);
  });

  it.each([
    ["en", "in the UK\n", "Ireland is ranked by itself: its overall score leaves out Schools", "its score is not made from the same figures as in every nation of the UK"],
    ["cy", "yn y DU:", "nid yw ei sgôr gyffredinol yn cynnwys Schools", "nid o'r un ffigurau ag ym mhob gwlad"],
    ["gd", "san RA:", "chan eil an sgòr iomlan aice a' gabhail a-steach Schools", "chan ann às na h-aon fhigearan"],
    ["ga", "sa RA:", "ní chuimsíonn a scór iomlán Schools", "ní ó na figiúirí céanna"],
  ] as const)("says in %s why Ireland is not on a list without a place", (locale, where, overall, theme) => {
    const of = (side: RankResult["side"]) =>
      country(["E", "W", "S", "N"], null, locale, { side }).replaceAll("&#x27;", "'");
    expect(of({ ...SCORE, leaves_out: ["education"] })).toContain(where);
    expect(of({ ...SCORE, leaves_out: ["education"] })).toContain(overall);
    expect(of({ ...SCORE, leaves_out: [] })).toContain(theme);
    expect(of(null)).not.toContain(theme);
  });

  it("is of the UK and Ireland where the measure is counted alike, and an older list as it was", () => {
    expect(country(["E", "W", "S", "N", "I"], null, "en")).toContain("in the UK and Ireland\n");
    expect(country([], "Leeds", "en")).toContain("in Leeds\n");
  });
});

describe("a list of several nations by one measure", () => {
  it("has what its order rests on, above its rows", () => {
    const html = card(
      ranking({
        sort_by: "indicator:house_price", sort_label: "Typical house price", sort_unit: "£",
        published_by: { price_paid: ["E", "W"], ros_house_prices: ["S"] },
      }),
    );
    const line = html.indexOf("These figures come from different sources: England and Wales and Scotland.");
    expect(line).toBeGreaterThan(0);
    expect(line).toBeLessThan(html.indexOf("<ol"));
    expect(card(ranking({}))).not.toContain("one-order");
  });
});
