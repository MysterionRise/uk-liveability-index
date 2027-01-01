import { NextIntlClientProvider } from "next-intl";
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";

import type { RankResult } from "@/lib/contracts.gen";
import cy from "@/messages/cy.json";
import en from "@/messages/en.json";
import ga from "@/messages/ga.json";
import gd from "@/messages/gd.json";

import { OneOrder } from "./OneOrder";

const LABELS = {
  patients_per_gp: "Patients per GP", gp_quality: "GP practice ratings", imd: "Index of multiple deprivation",
  recorded_crime: "Recorded crime (SIMD)", crime_violence: "Violent and sexual offences", flood_risk: "Homes at risk of flooding",
  price_change: "House price change",
};
const PERIODS = {
  price_paid: { label: "12 months to October 2026", start: "2026-10-01", end: "2026-10-31", kind: "month" },
  ros_house_prices: { label: "calendar year 2023", start: "2023-01-01", end: "2023-12-31", kind: "year" },
  lps_house_prices_ward: { label: "2024", start: "2024-01-01", end: "2024-12-31", kind: "year" },
};
vi.mock("@/components/AppData", () => ({
  useData: () => ({
    manifest: {
      themes: { community: { label: "Community & wellbeing" } },
      indicators: Object.entries(LABELS).map(([id, label]) => ({ id, label })),
      sources: Object.fromEntries(Object.entries(PERIODS).map(([id, period]) => [id, { period }])),
    },
  }),
}));

const LANGUAGES = { en, cy, gd, ga };
const lines = (result: Partial<RankResult>, locale: keyof typeof LANGUAGES = "en") =>
  [
    ...renderToStaticMarkup(
      createElement(
        NextIntlClientProvider,
        { locale, messages: LANGUAGES[locale], timeZone: "Europe/London" } as never,
        createElement(OneOrder, { result: result as RankResult }),
      ),
    ).matchAll(/data-testid="one-order">(.*?)<\/p>/gs),
  ].map((m) => m[1].replaceAll("&#x27;", "'").replaceAll("&amp;", "&"));

const HEALTH = { sort_by: "theme:health", counted_in: { "indicator:patients_per_gp": ["E"], "indicator:gp_quality": ["E"] } };

// All ten of "the best in the UK for health services" were in Northern Ireland (#644)
describe("a list of nations whose scores are not made alike", () => {
  it("names what one of them has in it and the others have not", () => {
    expect(lines(HEALTH)).toEqual([
      "This score is not made from the same measures in every nation. England only: Patients per GP and GP practice " +
        "ratings. For a fair order, ask for a list within one nation.",
    ]);
  });

  it("says the measures of the same nations together", () => {
    const counted_in = {
      "indicator:crime_violence": ["E", "W", "N"], "indicator:flood_risk": ["E", "W", "N"], "indicator:recorded_crime": ["S"],
    };
    expect(lines({ counted_in })[0]).toContain(
      " England, Wales and Northern Ireland only: Violent and sexual offences and Homes at risk of flooding. " +
        "Scotland only: Recorded crime (SIMD). ",
    );
  });

  it.each([
    ["cy", "Nid o'r un mesurau", "Lloegr yn unig: ", "Yr Alban yn unig: "],
    ["gd", "Chan ann às na h-aon thomhasan", "Sasainn a-mhàin: ", "Alba a-mhàin: "],
    ["ga", "Ní ó na bearta céanna", "Sasana amháin: ", "Albain amháin: "],
  ] as const)("does so in %s", (locale, why, england, scotland) => {
    const [line] = lines({ counted_in: { ...HEALTH.counted_in, "indicator:recorded_crime": ["S"] } }, locale);
    for (const words of [why, england, scotland]) expect(line).toContain(words);
  });

  // Housing over Great Britain: three indexes of the condition of the homes, and no word of it (#655)
  it.each([
    ["en", "Each nation has its own measure of this: "],
    ["cy", "Mae gan bob gwlad ei mesur ei hun o hyn: "],
    ["gd", "Tha a tomhas fhèin aig gach dùthaich air seo: "],
    ["ga", "Tá a bheart féin ag gach náisiún dó seo: "],
  ] as const)("names the index that each nation makes for itself, in %s", (locale, says) => {
    const own_in_each = ["indicator:patients_per_gp"];
    const [alone] = lines({ own_in_each }, locale);
    const [both] = lines({ ...HEALTH, own_in_each }, locale);
    expect(alone).toContain(says);
    expect(both).toContain(says);
    expect(both.indexOf(says)).toBeGreaterThan(alone.indexOf(says)); // after those that only some have
  });

  it("says nothing of a list that is made alike, and of one from an older answer", () => {
    expect(lines({ own_in_each: [] })).toEqual([]);
    expect(lines({ counted_in: {} })).toEqual([]);
    expect(lines({})).toEqual([]);
  });
});

describe("a list by an index that each nation makes for itself", () => {
  it("is of one nation, and says so", () => {
    expect(lines({ one_nation: "N", sort_by: "indicator:imd" })).toEqual([
      "Only areas in Northern Ireland are listed: each nation makes its own “Index of multiple deprivation”, so the " +
        "figures of two do not compare.",
    ]);
    expect(lines({ one_nation: "E", sort_by: "theme:community" })[0]).toContain("its own “Community & wellbeing”");
  });

  it.each([
    ["cy", "Dim ond ardaloedd yng Ngogledd Iwerddon"],
    ["gd", "Chan eil air an liosta ach sgìrean ann an Èirinn a Tuath"],
    ["ga", "Níl ar an liosta ach ceantair i dTuaisceart Éireann"],
  ] as const)("does so in %s", (locale, says) => {
    expect(lines({ one_nation: "N", sort_by: "indicator:imd" }, locale)[0]).toContain(says);
  });

  // It said that "each nation makes its own House price change" (#673)
  it.each([
    ["en", "are listed: “House price change” is not over the same years in every nation, so "],
    ["cy", " nid yw “House price change” yn ymwneud â'r un blynyddoedd ym mhob gwlad, "],
    ["gd", " chan eil “House price change” thar nan aon bhliadhnaichean anns gach dùthaich, "],
    ["ga", " ní bhaineann “House price change” leis na blianta céanna i ngach náisiún, "],
  ] as const)("says of the price change that it is over other years, in %s", (locale, says) => {
    const [line] = lines({ one_nation: "S", sort_by: "indicator:price_change" }, locale);
    expect(line).toContain(says);
  });

  it("does not fail on a nation that this page does not know", () => {
    expect(lines({ one_nation: "X", sort_by: "indicator:imd", counted_in: { "indicator:imd": ["X"] } })).toEqual([]);
  });
});

// Eight of the ten neighbourhoods nearest to a GP were in Scotland and Northern Ireland (#654)
describe("a list of extremes that is mostly of nations whose areas have few residents", () => {
  const few = { level: "msoa" as const, smaller_in: ["S", "N"] };

  it("says why there are so many of them", () => {
    expect(lines(few)).toEqual([
      "Neighbourhoods in Scotland and in Northern Ireland have fewer residents, so more of them have very low or very high figures.",
    ]);
    expect(lines({ level: "lsoa", smaller_in: ["S"] })[0]).toMatch(/^Small areas in Scotland have fewer residents, /);
    for (const smaller_in of [undefined, [], ["X"]]) expect(lines({ level: "msoa", smaller_in })).toEqual([]);
  });

  it.each([
    ["cy", "Mae llai o breswylwyr yn y cymdogaethau yn yr Alban a", "yn yr ardaloedd bach yn yr Alban"],
    ["gd", "Tha nas lugha de luchd-còmhnaidh anns na nàbachdan ann an Alba agus ", "anns na sgìrean beaga ann an Alba"],
    ["ga", "Tá níos lú cónaitheoirí sna comharsanachtaí in Albain agus ", "sna ceantair bheaga in Albain"],
  ] as const)("does so in %s", (locale, whole, small) => {
    expect(lines(few, locale)[0]).toContain(whole);
    expect(lines({ level: "lsoa", smaller_in: ["S"] }, locale)[0]).toContain(small);
  });
});

// £425,000 in Holywood stood before £2.8 million in Wimbledon (#649)
describe("a list by a price that the nations publish apart", () => {
  const published_by = { price_paid: ["E", "W"], ros_house_prices: ["S"], lps_house_prices_ward: ["N"] };

  it("says whose figures they are, and of when", () => {
    expect(lines({ published_by })).toEqual([
      "These figures come from different sources: England and Wales (November 2025 – October 2026), Scotland (2023) " +
        "and Northern Ireland (2024).",
    ]);
  });

  it.each([
    ["cy", "Daw'r ffigurau hyn o wahanol ffynonellau: ", "yr Alban (2023)", "Tachwedd 2025"],
    ["gd", "Tha na figearan seo a' tighinn bho dhiofar thùsan: ", "Alba (2023)", "Samhain 2025"],
    ["ga", "Tagann na figiúirí seo ó fhoinsí éagsúla: ", "Albain (2023)", "Samhain 2025"],
  ] as const)("does so in %s", (locale, why, scotland, month) => {
    const [line] = lines({ published_by }, locale);
    for (const words of [why, scotland, month]) expect(line.toLowerCase()).toContain(words.toLowerCase());
  });

  it("names a source that the page has no dates for, and is silent on one", () => {
    expect(lines({ published_by: { new_prices: ["E"], ros_house_prices: ["S"] } })[0]).toContain("England and Scotland (2023)");
    expect(lines({ published_by: { price_paid: ["E", "W"] } })).toEqual([]);
    expect(lines({ published_by: { price_paid: ["E"], other: ["X"] } })).toEqual([]);
  });
});
