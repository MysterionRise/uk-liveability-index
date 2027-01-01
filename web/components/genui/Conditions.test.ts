import { NextIntlClientProvider } from "next-intl";
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";

import type { RankFilter, RankResult } from "@/lib/contracts.gen";
import cy from "@/messages/cy.json";
import en from "@/messages/en.json";
import ga from "@/messages/ga.json";
import gd from "@/messages/gd.json";

import { RankedList } from "./RankedList";

const INDICATORS = {
  house_price: ["Typical house price", "£", "gbp"],
  private_rent: ["Private rent", "£ a month", "gbp_month"],
  station_distance: ["Distance to nearest station", "metres", "metres"],
  crime_burglary: ["Burglary", "per 1,000 residents a year", "per_1000_year"],
  green_space_access: ["Parks and green spaces nearby", "index 0–1", "index"],
  bathing_water_class: ["Bathing water quality", "class 1–4 (4 = excellent)", "class4"],
  sunshine: ["Sunshine", "hours a year", "hours_year"],
  broadband_poor: ["Homes without decent broadband", "% of homes", "pct_homes"],
};
vi.mock("@/components/AppData", () => ({
  useData: () => ({
    manifest: {
      themes: { safety: { label: "Safety" } },
      indicators: Object.entries(INDICATORS).map(([id, [label, unit, unit_code]]) => ({ id, label, unit, unit_code })),
      presets: { balanced: { label: "Balanced" } },
      // Every word of the catalogue, marked, so that what is left in English stands out
      i18n: Object.fromEntries(
        ["cy", "gd", "ga"].map((l) => [l, {
          themes: { safety: { label: "Þ1" } }, presets: { balanced: { label: "Þ2" } }, units: { per_1000_year: "Þ3", hours_year: "Þ4" },
          indicators: Object.fromEntries(Object.keys(INDICATORS).map((id, i) => [id, { label: `Þ${5 + i}` }])),
        }]),
      ),
      geography: { active: ["E"], nations: {} },
    },
  }),
  useLiveability: () => ({ update: () => {}, state: { profile: null, preset: "balanced", shortlist: [] } }),
}));

type Id = keyof typeof INDICATORS;
const measured = (measure: string) => {
  const [label, unit] = INDICATORS[measure.split(":")[1] as Id] ?? (measure === "urban_share" ? ["Residents in urban areas", "%"] : ["Safety", "score"]);
  return { measure, label, unit };
};
const filter = (measure: string, rest: Partial<RankFilter>): RankFilter =>
  ({ ...measured(measure), at_most: null, at_least: null, by_default: false, met: 50, missing: 0, ...rest }) as RankFilter;
const PRICE = filter("indicator:house_price", { at_most: 300000, met: 85 });
const STATION = filter("indicator:station_distance", { at_most: 1200, by_default: true, met: 29 });
const SAFETY = filter("theme:safety", { at_least: 60, by_default: true, met: 11 });

const area = (measures: RankResult["results"][number]["measures"], rest: object = {}) => ({
  rank: 1, level: "msoa", code: "E02002406", name: "Garforth East", local_authority: "Leeds", overall: 71.99, median_price: 288541.6,
  overall_percentile: null, themes: {}, population: 8000, centre: { lon: -1.4, lat: 53.8 }, measures, ...rest,
});
const FIGURES = {
  "indicator:house_price": { value: 288541.6, parts_met: 4, parts: 5 },
  "indicator:station_distance": { value: 597.155, parts_met: 5, parts: 5 },
  "theme:safety": { value: 74.03, parts_met: 5, parts: 5 },
};
const ranking = (rest: object = {}) =>
  ({
    level: "msoa", within: "Leeds", place: "Leeds", preset: "balanced", theme_weights: {}, sort_by: "overall", direction: "best",
    filters: [PRICE, STATION, SAFETY], shown: [PRICE, STATION, SAFETY].map(({ measure }) => measured(measure)), not_checked: [], near_misses: [],
    hardest: null, total: 107, candidates: 1, results: [area(FIGURES)], ...rest,
  }) as unknown as RankResult;

const LANGUAGES = { en, cy, gd, ga };
const card = (result: RankResult, locale: keyof typeof LANGUAGES = "en") =>
  renderToStaticMarkup(
    createElement(NextIntlClientProvider, { locale, messages: LANGUAGES[locale], timeZone: "Europe/London" } as never, createElement(RankedList, { result })),
  );
const text = (html = "") => html.replace(/<[^>]+>/g, " ").replace(/&#x27;/g, "'").replace(/&amp;/g, "&").replace(/\s+/g, " ").trim();
const part = (html: string, testId: string, tag: string) =>
  [...html.matchAll(new RegExp(`<${tag}[^>]*data-testid="${testId}".*?</${tag}>`, "gs"))].map(([found]) => found);
/** The lines of the conditions, each with its count as it is read aloud. */
const conditions = (html: string) => (html.match(/data-testid="conditions".*?<\/ul>/s)?.[0].match(/<li.*?<\/li>/gs) ?? []).map(text);

describe("the conditions of a ranking (#489)", () => {
  it("have a line each over the rows: the limit with its unit, whose it is, and how many areas meet it", () => {
    const html = card(ranking());
    expect(conditions(html)).toEqual([
      "Typical house price £300,000 or less 85 85 of 107",
      "Distance to nearest station 1.2 km or less · our choice 29 29 of 107",
      "Safety 60 or more · our choice 11 11 of 107",
    ]);
    expect(text(html)).toContain("3 conditions · our choice: 2 areas of 107 that meet it");
    expect(text(html)).toContain(en.Ranked.ourChoiceNote);
    expect(html.indexOf('data-testid="conditions"')).toBeLessThan(html.indexOf("<ol"));
    // They are not named a second time under the title
    expect(text(html.match(/<\/h3><p.*?<\/p>/s)?.[0])).toBe("1 of 107 · weighting: Balanced");
  });

  it.each([
    [{ ...PRICE, at_most: 1250, ...measured("indicator:station_distance") }, "Distance to nearest station 1.25 km or less"],
    [filter("indicator:crime_burglary", { at_most: 0.2 }), "Burglary 0.2 per 1,000 residents a year or less"],
    [filter("indicator:green_space_access", { at_least: 0.5 }), "Parks and green spaces nearby 5/10 or more"],
    [filter("indicator:bathing_water_class", { at_least: 3 }), "Bathing water quality Good (3) or more"],
    [filter("indicator:sunshine", { at_least: 1400, at_most: 1600 }), "Sunshine 1,400 hours a year – 1,600 hours a year"],
    [filter("urban_share", { at_least: 50 }), "towns and cities only"],
    [filter("urban_share", { at_most: 50 }), "rural areas only"],
    // It said "towns and cities only" of these two as well
    [filter("urban_share", { at_least: 20 }), "Residents in urban areas 20% or more"],
    [filter("urban_share", { at_least: 50, at_most: 50 }), "Residents in urban areas 50% – 50%"],
  ])("give the limit that was applied, to its last digit (%#)", (f, line) => {
    expect(conditions(card(ranking({ filters: [f] })))).toEqual([`${line} 50 50 of 107`.replace("50 50", `${f.met} ${f.met}`)]);
  });

  it("say how many of the areas that meet them all are listed", () => {
    expect(text(card(ranking({ candidates: 69 })))).toContain("69 of 107 · 1 listed · weighting: Balanced");
  });
});

describe("a row of a ranking with conditions", () => {
  it("has the figure of each, and says where only some of its small areas meet the limit", () => {
    const [figures] = part(card(ranking()), "figures", "dl");
    expect(text(figures)).toBe("Typical house price £288,542 4 of 5 parts Distance to nearest station 597 m Safety 74");
    const html = card(ranking());
    // The price is among them, and not beside the council too
    expect(text(html).match(/£288,542/g)).toHaveLength(1);
    expect(text(html)).toContain(en.Ranked.partsNote);
    expect(html.match(/aria-describedby="([^"]*)"/)?.[1].split(" ").every((id) => html.includes(`id="${id}"`))).toBe(true);
  });

  it("has what was only to be shown with its unit, and a dash where there is no figure", () => {
    const shown = ["indicator:crime_burglary", "indicator:sunshine"].map(measured);
    const measures = { "indicator:crime_burglary": { value: 5.08774, parts_met: null, parts: 5 }, "indicator:sunshine": { value: null, parts_met: null, parts: 5 } };
    const html = card(ranking({ filters: [], shown, results: [area(measures)] }));
    expect(text(part(html, "figures", "dl")[0])).toBe("Burglary 5.1 per 1,000 residents a year Sunshine –");
    expect(html).not.toContain('data-testid="conditions"');
    expect(text(html)).not.toContain(en.Ranked.partsNote);
  });

  it("does not repeat the figure that the list is ranked by, unless a part of the area is without it", () => {
    const byPrice = { sort_by: "indicator:house_price", sort_unit: "£", results: [area(FIGURES, { sort_value: 288541.6 })] };
    expect(text(part(card(ranking(byPrice)), "figures", "dl")[0])).toContain("Typical house price £288,542 4 of 5 parts");
    const whole = { ...FIGURES, "indicator:house_price": { value: 288541.6, parts_met: 5, parts: 5 } };
    const html = card(ranking({ ...byPrice, results: [area(whole, { sort_value: 288541.6 })] }));
    expect(text(part(html, "figures", "dl")[0])).toBe("Distance to nearest station 597 m Safety 74");
    expect(text(html).match(/£288,542/g)).toHaveLength(1);
    // With nothing else to show the row is described by its council line alone
    const only = card(ranking({ ...byPrice, filters: [PRICE], shown: [measured(PRICE.measure)], results: [area(whole, { sort_value: 288541.6 })] }));
    expect(only).not.toContain('data-testid="figures"');
    expect(only).not.toContain("-figures");
  });
});

describe("a budget to buy or to rent, of which one is enough (#621)", () => {
  const RENT = "indicator:private_rent";
  const BUDGET = [
    filter(PRICE.measure, { at_most: 320000, met: 60, or_else: RENT, from_profile: true }),
    filter(RENT, { at_most: 1000, met: 107, or_else: PRICE.measure, from_profile: true }),
  ];
  const figures = (price: number, rent: number) => ({ [PRICE.measure]: { value: price, parts: 1 }, [RENT]: { value: rent, parts: 1 } });
  const list = (rest: object = {}) =>
    ranking({
      filters: [...BUDGET, STATION], shown: [PRICE, { measure: RENT }].map(({ measure }) => measured(measure)),
      results: [area(figures(375316, 944), { meets: [RENT] }), area(figures(266516, 944), { meets: [PRICE.measure, RENT] })], ...rest,
    });

  it("is one condition of two lines", () => {
    const html = card(list());
    expect(conditions(html).slice(0, 2)).toEqual([
      "Typical house price £320,000 or less · your budget 60 60 of 107",
      "or Private rent £1,000 a month or less · your budget 107 107 of 107",
    ]);
    // With another rent in the question, only the price is still the budget of the profile
    const asked = { ...BUDGET[1], at_most: 1100, from_profile: false };
    expect(conditions(card(list({ filters: [BUDGET[0], asked, STATION] }))).slice(0, 2)).toEqual([
      "Typical house price £320,000 or less · your budget 60 60 of 107",
      "or Private rent £1,100 a month or less 107 107 of 107",
    ]);
    expect(text(html)).toContain("2 conditions · our choice: 1 ");
    expect(conditions(card(list({ filters: [{ ...BUDGET[1], or_else: null }, STATION] })))[0]).toMatch(/^Private rent/);
  });

  it("has the limit beside the figure that is over it, and there alone", () => {
    const rows = (html: string) => part(html, "figures", "dl").map(text);
    expect(rows(card(list()))).toEqual([
      "Typical house price £375,316 limit £320,000 Private rent £944",
      "Typical house price £266,516 Private rent £944",
    ]);
    // The cheapest first: the price stands at the right, and says nothing of the limit there
    expect(rows(card(list({ sort_by: PRICE.measure, sort_unit: "£" })))).toEqual([
      "Typical house price £375,316 limit £320,000 Private rent £944",
      "Private rent £944",
    ]);
  });

  // "£542,287.431" stood at the right, for no decimal made it read as under the limit it is over
  it.each([
    [PRICE.measure, "£", area(figures(542287.431, 944), { sort_value: 542287.431, meets: [RENT] }), "£542,287"],
    [RENT, "£ a month", area(figures(266516, 1556), { sort_value: 1556, meets: [PRICE.measure] }), "£1,556 a month"],
    // As many as it takes where it does meet it: the limit is "£320,000"
    [PRICE.measure, "£", area(figures(320000.4, 944), { sort_value: 320000.4, meets: [RENT] }), "£320,000.4"],
    [PRICE.measure, "£", area(figures(319999.6, 944), { sort_value: 319999.6, meets: [PRICE.measure, RENT] }), "£320,000"],
  ])("has the figure it is over printed as any other where the list is by %s (%#)", (sort_by, sort_unit, row, figure) => {
    expect(part(card(list({ sort_by, sort_unit, results: [row] })), "sort-value", "span").map(text)).toEqual([figure]);
  });

  it("names the areas that have neither figure once", () => {
    const missing = (rest: object, locale?: "cy" | "gd" | "ga") =>
      part(card(list({ filters: [...BUDGET.map((f) => ({ ...f, missing: 322 })), STATION], total: 1000, ...rest }), locale), "left-out", "p").map(text);
    const said = "322 areas are not shown because they have no figure for “Typical house price” or “Private rent”.";
    expect(missing({})).toEqual([said]);
    // By the rent, those that are in by their price alone have no place either
    expect(missing({ sort_by: RENT, sort_missing: 400 })).toEqual([
      said, "400 areas are not shown because they have no figure for “Private rent”.",
    ]);
    for (const [locale, word] of [["cy", "neu"], ["gd", "no"], ["ga", "nó"]] as const) expect(missing({}, locale)).toEqual([expect.stringContaining(`” ${word} “`)]);
  });
});

describe("the figures of a listed area", () => {
  // "1.6 km" stood under "1.58 km or less"
  it.each([
    [{ at_most: 1580 }, "indicator:station_distance", 1579.8, "1.58 km"],
    [{ at_least: 5.12 }, "indicator:crime_burglary", 5.123, "5.12"],
    [{ at_most: 300000 }, "indicator:house_price", 299999.7, "£300,000"],
    // The API compares to the pound, as it is printed
    [{ at_most: 300000 }, "indicator:house_price", 300000.4, "£300,000"],
    [{ at_least: 60.4 }, "theme:safety", 60.41, "60.4"],
    [{ at_least: 60 }, "theme:safety", 74.03, "74"],
  ])("meet the limit as they are printed (%#)", (limits, measure, value, figure) => {
    const f = filter(measure, limits);
    const rest = { filters: [f], shown: [measured(measure)] };
    const listed = area({ [measure]: { value, parts_met: 5, parts: 5 } }, { sort_value: value });
    expect(text(part(card(ranking({ ...rest, results: [listed] })), "figures", "dl")[0])).toBe(`${f.label} ${figure}`);
    // And at the right, where the list is ranked by it
    const [, sorted] = card(ranking({ ...rest, sort_by: measure, sort_unit: f.unit, results: [listed] })).match(/data-testid="sort-value">(.*?)<span class="block h-1/s)!;
    expect(text(sorted)).toMatch(new RegExp(`^${figure.replace(".", "\\.")}($| per 1,000)`));
  });

  it("meet a limit on the overall score, which stands at the right", () => {
    const f = filter("overall", { at_least: 71.45 });
    expect(text(card(ranking({ filters: [f], shown: [measured("overall")], results: [area({}, { overall: 71.47 })] })))).toContain("Garforth East 71.5 Leeds");
  });
});

const MISSES = [
  { code: "E02002426", name: "Woodlesford & Oulton", local_authority: "Leeds", misses: [{ measure: "theme:safety", value: 59.76 }] },
  { code: "E02002344", name: "Primley Park", local_authority: "Leeds", misses: [{ measure: "indicator:house_price", value: 300000.4 }, { measure: "indicator:station_distance", value: 5834.585 }] },
];

describe("the areas that come closest", () => {
  it("are named with the figures they miss by, and can be opened and saved", () => {
    const [near] = part(card(ranking({ near_misses: MISSES })), "near-misses", "section");
    const rows = near.match(/<li.*?<\/li>/gs)!;
    // "Safety 60 · limit 60" would say nothing: as many digits as tell the two apart
    expect(text(rows[0])).toMatch(/^Woodlesford & Oulton · Leeds Safety 59\.8 · limit 60 /);
    expect(text(rows[1])).toMatch(/^Primley Park · Leeds Typical house price £300,000\.4 · limit £300,000 Distance to nearest station 5\.8 km · limit 1\.2 km /);
    expect(rows[0]).toContain('aria-label="Open Woodlesford &amp; Oulton"');
    expect(rows[0]).toContain('aria-label="Save Woodlesford &amp; Oulton"');
  });

  // They read as if they met the limit: "0.0% · limit 0%", "Good (3.5) · limit Good (3.5)"
  it.each([
    [{ at_most: 0 }, "indicator:broadband_poor", 0.03, "0.03% · limit 0%"],
    [{ at_least: 10 }, "indicator:broadband_poor", 9.97, "9.97% · limit 10%"],
    [{ at_least: 3.5 }, "indicator:bathing_water_class", 3.46, "Good (3.46) · limit Excellent (3.5)"],
    [{ at_most: 1000 }, "indicator:station_distance", 1040, "1.04 km · limit 1 km"],
    [{ at_least: 0.5 }, "indicator:green_space_access", 0.4968, "4.97/10 · limit 5/10"],
    // As far as three decimals more go: "0.0%" says less
    [{ at_most: 0 }, "indicator:broadband_poor", 0.00004, "0.0000% · limit 0%"],
    // Of a range, the side that it is over
    [{ at_least: 1400, at_most: 1600 }, "indicator:sunshine", 1650, "1,650 · limit 1,600 hours a year"],
    [{ at_least: 1400, at_most: 1600 }, "indicator:sunshine", 1399.8, "1,399.8 · limit 1,400 hours a year"],
  ])("have a figure that breaks the limit as it is printed (%#)", (limits, measure, value, line) => {
    const f = filter(measure, limits);
    const misses = [{ ...MISSES[0], misses: [{ measure, value }] }];
    expect(text(part(card(ranking({ filters: [f], near_misses: misses })), "near-misses", "section")[0])).toContain(`${f.label} ${line}`);
  });

  it("stand under what rules out the most, where no area is left", () => {
    const html = card(ranking({ candidates: 0, results: [], near_misses: MISSES, hardest: "theme:safety" }));
    expect(text(html)).toContain(`${en.Ranked.none} Fewest areas meet “Safety”: 11 of 107.`);
    // Two of the limits are ours, which matters most here
    expect(text(html)).toContain(en.Ranked.ourChoiceNote);
    expect(html.indexOf("Fewest areas")).toBeLessThan(html.indexOf('data-testid="near-misses"'));
    expect(html.indexOf('data-testid="conditions"')).toBeLessThan(html.indexOf("Fewest areas"));
  });

  it("are not there where three areas or more pass", () => {
    expect(card(ranking())).not.toContain("near-misses");
  });
});

describe("a card with conditions in the other languages", () => {
  const full = ranking({ candidates: 0, results: [], near_misses: MISSES, hardest: "theme:safety" });
  const words = (html: string) => new Set(text(html).toLowerCase().match(/[a-z]{4,}/g));
  const english = new Set([...words(card(full)), ...words(card(ranking({ candidates: 9 })))]);

  it.each(["cy", "gd", "ga"] as const)("has no English word and no id in it (%s)", (locale) => {
    for (const result of [full, ranking({ candidates: 9 })]) {
      const html = card(result, locale);
      // The names of places, and the catalogue's word for the tier, which this one lacks
      const own = ["area", "leeds", "garforth", "east", "woodlesford", "oulton", "primley", "park"];
      expect([...words(html)].filter((w) => english.has(w) && !own.includes(w))).toEqual([]);
      expect(text(html)).not.toMatch(/indicator:|theme:|undefined|\{|\}/);
    }
  });
});

describe("a ranking from before conditions", () => {
  it("looks as it did: its filters under the title, the price beside the council", () => {
    const old = (f: RankFilter) => ({ measure: f.measure, label: f.label, unit: f.unit, at_most: f.at_most, at_least: f.at_least, missing: 0 });
    const html = card(ranking({ filters: [PRICE, SAFETY].map(old), shown: undefined, near_misses: undefined, not_checked: undefined, hardest: undefined, results: [area(undefined)], candidates: 9 }));
    expect(text(html)).toBe(
      "Top 1 area in Leeds 9 of 107 · Typical house price £300,000 or less · Safety 60 or more · weighting: Balanced " +
        `1 Garforth East 72 Leeds · typical price £288,542 Open Saved Open Save ${en.Ranked.note}`,
    );
  });
});

describe("whose limit it is, and what is no count (#572, #598)", () => {
  const BURGLARY = filter("indicator:crime_burglary", { at_most: 5, met: 40 });
  const budget = { ...PRICE, from_profile: true };
  const YOURS = { en: "your budget", cy: "eich cyllideb", gd: "am buidseat agad", ga: "do bhuiséad" };

  it.each(Object.keys(YOURS) as (keyof typeof YOURS)[])("the budget of the reader's profile is theirs, and not our choice (%s)", (locale) => {
    const html = card(ranking({ filters: [budget, STATION] }), locale);
    const [price, station] = conditions(html);
    expect(price).toContain(` · ${YOURS[locale]} `);
    expect(price).not.toContain(LANGUAGES[locale].Ranked.ourChoice);
    expect(station).not.toContain(YOURS[locale]);
    // One of the two is ours
    expect(text(html)).toContain(`${LANGUAGES[locale].Ranked.ourChoice}: 1`);
  });

  it("needs no word on our choice where the budget is the one limit", () => {
    expect(text(card(ranking({ filters: [budget] })))).not.toMatch(/our choice/i);
  });

  const guessed = (rest: object = {}) =>
    ranking({
      filters: [PRICE, BURGLARY], shown: [PRICE, BURGLARY].map(({ measure }) => measured(measure)),
      results: [area({ ...FIGURES, "indicator:crime_burglary": { value: 3.24, parts_met: 4, parts: 5 } }, { estimated: ["indicator:crime_burglary"], ...rest })],
    });

  it.each(Object.keys(YOURS) as (keyof typeof YOURS)[])("a figure that is an estimate says so in its row (%s)", (locale) => {
    const [figures] = part(card(guessed(), locale), "figures", "dl");
    const [price, burglary] = figures.match(/<dd.*?<\/dd>/gs)!.map(text);
    expect(price).not.toContain(LANGUAGES[locale].Quality.imputed);
    expect(burglary).toMatch(new RegExp(`^3\\.2 ${LANGUAGES[locale].Quality.imputed} .*4.*5`));
  });

  it("so does the figure that the list is ranked by", () => {
    const by = { sort_by: "indicator:crime_burglary", sort_label: "Burglary", sort_unit: "per 1,000 residents a year" };
    const at = (html: string) => text(html.match(/data-testid="sort-value".*?<\/button>/s)![0].replace(/^[^>]*>/, ""));
    expect(at(card({ ...guessed({ sort_value: 3.24 }), ...by } as RankResult))).toMatch(/^3\.2 per 1,000 residents a year estimated overall 72/);
    expect(at(card({ ...guessed({ sort_value: 3.24, estimated: [] }), ...by } as RankResult))).not.toContain("estimated");
  });

  it("and that of an area that only just misses", () => {
    const miss = (code: string, estimated: string[]) => ({
      code, name: code, local_authority: "Bury", estimated, misses: [{ measure: "indicator:crime_burglary", value: 5.6 }],
    });
    const result = { ...guessed(), candidates: 0, results: [], near_misses: [miss("E1", ["indicator:crime_burglary"]), miss("E2", [])] } as unknown as RankResult;
    const rows = part(card(result), "near-misses", "section")[0].match(/<li.*?<\/li>/gs)!.map(text);
    expect(rows[0]).toContain("Burglary 5.6 estimated · limit 5 per 1,000 residents a year");
    expect(rows[1]).toContain("Burglary 5.6 · limit 5 per 1,000 residents a year");
  });
});
