import { NextIntlClientProvider } from "next-intl";
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { beforeEach, describe, expect, it, vi } from "vitest";

import type { Searched } from "@/components/PanelContext";
import type { AreaProfile } from "@/lib/contracts.gen";
import { bandOf } from "@/lib/scoring";
import cy from "@/messages/cy.json";
import en from "@/messages/en.json";
import ga from "@/messages/ga.json";
import gd from "@/messages/gd.json";

import { AreaProfileCard } from "./AreaProfileCard";

const page = vi.hoisted(() => ({ compare_within: "uk", manifest: null as object | null, scores: null as object | null }));

vi.mock("@/components/AppData", () => ({
  useData: () => ({ manifest: page.manifest, scores: page.scores }),
  useLiveability: () => ({
    update: () => {},
    state: { profile: null, preset: "balanced", shortlist: [], compare_within: page.compare_within },
  }),
}));

// Pilrig in Edinburgh, as the API gives it: one band, for the base it compares against by
// default, beside a percentile for each base
const profile = (rest: Partial<AreaProfile>) =>
  ({
    lsoa21cd: "S01015000", lsoa_name: "Pilrig - 05", neighbourhood: "Pilrig", local_authority: "City of Edinburgh",
    nation: "S", urban_rural: "Large Urban Areas", population: 900, preset: "balanced", overall: 70,
    overall_percentile: 68, overall_percentile_nation: 80, overall_percentile_urban_rural: 8, band: 4,
    percentile_within: "all", themes: [], strengths: [], weaknesses: [], key_facts: [], flags: [],
    centre: { lat: 55.96, lon: -3.18 }, bbox: [-3.2, 55.95, -3.17, 55.97],
    ...rest,
  }) as unknown as AreaProfile;

const card = (rest: Partial<AreaProfile> = {}, searched?: Searched, [locale, messages]: [string, object] = ["en", en]) =>
  renderToStaticMarkup(
    createElement(
      NextIntlClientProvider,
      { locale, messages, timeZone: "Europe/London" } as never,
      createElement(AreaProfileCard, { profile: profile(rest), searched }),
    ),
  );

/** The word of the pill, and how many of its five boxes are filled. */
function pill(html: string) {
  const [, boxes, text] = html.match(/rounded-full[^>]*><span[^>]*>(.*?)<\/span><\/span>([^<]*)</s) ?? [];
  return { text, filled: 5 - (boxes?.split("var(--track)").length ?? 0) + 1 };
}

beforeEach(() => {
  page.compare_within = "uk";
  page.manifest = null;
  page.scores = null;
});

describe("the larger place a card is one small area of", () => {
  const said = (html: string) => html.match(/data-testid="resolved-from">(.*?)<\/p>/s)?.[1];
  const line = (resolved_from: object) => said(card({ resolved_from } as Partial<AreaProfile>));
  const sale = { kind: "msoa", code: "E02001269", name: "Sale Central", overall: 71.6 };

  it("is given with its own typical price, which a list and a comparison show for it (#284)", () => {
    expect(line({ ...sale, median_price: 285000 })).toBe(
      "This is one small area of Sale Central, which scores 72 as a whole. The typical house price across Sale Central is £285,000.",
    );
    expect(line({ ...sale, overall: null, median_price: 285000 })).toBe(
      "This is one small area of Sale Central. The typical house price across Sale Central is £285,000.",
    );
  });

  it("is given without one where there is none, or the API does not say", () => {
    for (const none of [{ median_price: null }, {}]) {
      expect(line({ ...sale, ...none })).toBe("This is one small area of Sale Central, which scores 72 as a whole.");
    }
  });

  // (The neighbourhood's score, which needs the page's scores: lib/whole.test.ts and e2e)
  it("is named on every card, also of an area that was clicked on the map (#404)", () => {
    expect(said(card())).toBe("This is one small area of Pilrig.");
    expect(said(card({ neighbourhood: undefined, local_authority: "Belfast", nation: "N" }))).toBe("This is one small area of Belfast.");
  });

  it("is what was searched for, where that is larger than the small area", () => {
    const found = (name: string, within = false) => said(card({}, { name, code: "S01015000", within }));
    expect(found("Leith, City of Edinburgh")).toBe("This is one small area of Leith, City of Edinburgh.");
    // A place of the neighbourhood's own name is not said twice
    expect(found("Pilrig, City of Edinburgh")).toBe("This is one small area of Pilrig.");
    expect(found("Bonnington", true)).toBe("This is one small area of Pilrig. The centre of Bonnington is in this small area.");
  });

  it("is what the assistant was asked for, and the neighbourhood it is in comes after it", () => {
    expect(line({ kind: "lad", code: "S12000036", name: "City of Edinburgh", overall: 63.4 })).toBe(
      "This is one small area of City of Edinburgh, which scores 63 as a whole.",
    );
    // A postcode district has no score, and a town goes by another name than its neighbourhood
    // (Newport in Pembrokeshire, in Fishguard: `asked_for`)
    expect(line({ kind: "postcode_district", code: "EH7", name: "EH7", overall: null })).toBe("This is one small area of EH7.");
    expect(line({ ...sale, median_price: 285000, asked_for: "Ashton" })).toBe(
      "This is one small area of Ashton. Sale Central scores 72 as a whole. The typical house price across Sale Central is £285,000.",
    );
  });
});

describe("the card of all of a neighbourhood (#256)", () => {
  const said = (html: string) => html.match(/data-testid="resolved-from">(.*?)<\/p>/s)?.[1];
  const way = (html: string) => html.match(/data-testid="other-level"[^>]*>(.*?)<\/button>/s)?.[1];
  const under = (html: string) => html.replace(/<[^>]+>/g, "\n").split(/\n+/).find((text) => text.endsWith("residents"));
  const centre_part = { place: null, code: "S01015000", name: "Pilrig - 05", overall: 61.2, themes: {} };
  const of = (name: string) => ({ centre_part: { ...centre_part, place: { id: "osgb1", name } } });
  const whole = { level: "msoa" as const, code: "S02002000", msoa21cd: "S02002000", population: 4200, centre_part } as Partial<AreaProfile>;

  it("says what it is of, and leads to the small area in its middle", () => {
    const html = card(whole);
    expect(under(html)).toBe("Area · Large Urban Areas · 4,200 residents");
    // It was "one small area of Pilrig", over that one's figures
    expect(said(html)).toBeUndefined();
    expect(html).not.toContain("part-and-whole");
    // The one nearest to where its residents live. "At the centre of Pilrig" is a place's
    expect(way(html)).toBe("Look closer: Pilrig - 05, the small area nearest its middle (scores 61)");
    expect(way(card({ ...whole, centre_part: { ...centre_part, overall: null } }))).toBe("Look closer: Pilrig - 05, the small area nearest its middle");
    expect(way(card({ ...whole, ...of("Pilrig") }))).toBe("Look closer: Pilrig - 05, the small area at the centre of Pilrig (scores 61)");
  });

  it("names the place that was asked for, where the neighbourhood has another name", () => {
    const place = { kind: "place" as const, code: "S02002000", name: "Bonnington", overall: null, themes: {} };
    const asked = card({ ...whole, ...of("Bonnington"), resolved_from: place } as Partial<AreaProfile>);
    expect(said(asked)).toBe("The centre of Bonnington is in this neighbourhood.");
    expect(way(asked)).toContain("the small area at the centre of Bonnington (scores 61)");
    // Only the API knows whether its centre is in there: Y Sblot's card said so of Splott
    for (const within of [false, true]) expect(said(card(whole, { name: "Bonnington, City of Edinburgh", code: "S02002000", within }))).toBeUndefined();
  });

  it("has the city's own scores beside it, where the city at whose centre it lies is a council", () => {
    // York was a neighbourhood from the search box and the council in the chat (#653)
    const council = { kind: "lad" as const, code: "E06000014", name: "York", overall: 67.62, themes: { safety: 56.4 }, median_price: 313_854 };
    const html = card({ ...whole, neighbourhood: "York City Centre", ...of("York"), resolved_from: council } as Partial<AreaProfile>);
    expect(said(html)).toBe("The centre of York is in this neighbourhood. York scores 68 as a whole. The typical house price across York is £313,854.");
    expect(html).toContain("Part: York City Centre, the neighbourhood on this card. Whole: York.");
    expect(way(html)).toContain("the small area at the centre of York (scores 61)");
  });

  it("is not told twice of a place whose name is only written in another way", () => {
    const by = (name: string) => said(card({ neighbourhood: "Portslade by Sea", local_authority: "Brighton and Hove" }, { name, code: "S01015000", within: false }));
    expect(by("Portslade-by-Sea, Brighton and Hove")).toBe("This is one small area of Portslade by Sea.");
    expect(by("Portslade, Brighton and Hove")).toBe("This is one small area of Portslade, Brighton and Hove.");
  });

  it("leads nowhere where it is one small area, and that one's card has no whole to tell it from", () => {
    // Rathclooney: better than 69%, and "look closer" led to the same ground with 33%
    const alone = { neighbourhood_parts: 1 };
    expect(way(card({ ...whole, ...alone, centre_part: null }))).toBeUndefined();
    const small = card({ level: "lsoa", msoa21cd: "S02002000", ...alone });
    expect([way(small), said(small)]).toEqual([undefined, undefined]);
    // Without a name for the neighbourhood the whole is the council
    const nameless = card({ level: "lsoa", ...alone, neighbourhood: null, local_authority: "Belfast" });
    expect(said(nameless)).toBe("This is one small area of Belfast.");
    // What it was asked for by is still said
    const council = { kind: "lad", code: "S12000036", name: "City of Edinburgh", overall: 63.4 };
    expect(said(card({ level: "lsoa", ...alone, resolved_from: council } as Partial<AreaProfile>))).toBe("This is one small area of City of Edinburgh, which scores 63 as a whole.");
  });

  it("says that it is compared with neighbourhoods", () => {
    page.manifest = { indicators: [], themes: { safety: { label: "Safety" } }, presets: { balanced: { label: "Balanced", themes: { safety: 1 }, indicators: {} } }, geography: { active: ["E", "W", "S", "N", "I"], nations: {} } };
    const theme = { theme: "safety", label: "Safety", score: 60, percentile: 55, percentile_nation: 45 };
    const range = { overall_percentile_range: [60, 72] as [number, number] };
    const texts = (rest: Partial<AreaProfile>) => {
      const html = card({ themes: [theme], ...range, ...rest } as Partial<AreaProfile>);
      return [pill(html).text, html.match(/data-testid="percentile-range"[^>]*>([^<]*)</)?.[1], html.match(/Better than [^"<]*/)?.[0]];
    };
    expect(texts(whole)).toEqual([
      "Above average · better than 68% of neighbourhoods in the UK and Ireland",
      "With slightly different weights: better than 60–72% of neighbourhoods in the UK and Ireland",
      "Better than 55% of neighbourhoods in the UK and Ireland",
    ]);
    expect(texts({})[0]).toBe("Above average · better than 68% of the UK and Ireland");
    page.compare_within = "nation";
    expect(texts(whole)[0]).toBe("Top fifth · better than 80% of neighbourhoods in Scotland");
    expect(texts(whole)[2]).toBe("Better than 45% of neighbourhoods in Scotland");
    expect(texts({})[0]).toBe("Top fifth · better than 80% of Scotland");
    // The demo's are among its own areas (#239)
    page.manifest = { ...page.manifest, demo: true };
    expect(texts(whole)[0]).toContain("of the demo&#x27;s areas in Scotland");
  });

  it("is one press from the card of a small area in it, where that is not all of it", () => {
    expect(way(card({ level: "lsoa", msoa21cd: "S02002000" }))).toBe("See Pilrig as a whole");
    expect(way(card({ level: "lsoa", neighbourhood: undefined, lsoa21cd: "N21000001", msoa21cd: "N21000001", nation: "N" }))).toBeUndefined();
  });

  it("is not what a card in the chat from before is taken for", () => {
    const before = card({ msoa21cd: "S02002000", resolved_from: { kind: "msoa", code: "S02002000", name: "Pilrig", overall: 66, themes: { safety: 40 } } } as Partial<AreaProfile>);
    expect(said(before)).toBe("This is one small area of Pilrig, which scores 66 as a whole.");
    expect(before).toContain("part-and-whole");
    expect(way(before)).toBeUndefined();
  });

  it("is said in every language in its own words", () => {
    const place = { resolved_from: { kind: "place", code: "S02002000", name: "Bonnington", overall: null, themes: {} } } as unknown as Partial<AreaProfile>;
    const all = ([["en", en], ["cy", cy], ["gd", gd], ["ga", ga]] as [string, object][]).map((language) => {
      const html = card({ ...whole, ...of("Bonnington"), ...place }, undefined, language);
      expect(way(html)).toMatch(/Pilrig - 05.*Bonnington.*61\)$/);
      const middle = way(card(whole, undefined, language));
      expect(middle).toMatch(/Pilrig - 05.*61\)$/);
      return [said(html), way(html), way(card({ level: "lsoa", msoa21cd: "S02002000" }, undefined, language)), middle, pill(card(whole, undefined, language)).text];
    });
    for (const i of [0, 1, 2, 3, 4]) expect(new Set(all.map((texts) => texts[i])).size).toBe(4);
  });
});

it("a note beside a figure has a space before it, also for who copies the card or hears it read", () => {
  const fact = { id: "rent", label: "Rent", theme: "affordability", unit: "£ a month", role: "scored", quality: "broadcast_lad", value: 1154, score: 50, stands_in_for: "house_price" };
  const text = card({ key_facts: [fact] } as unknown as Partial<AreaProfile>).split(/<[^>]+>/).join("");
  expect(text).toMatch(/[^ ] · stands in for/);
  expect(text).toMatch(/[^ ] \([^)]*council/);
});

describe("a neighbourhood that has its council's very name (#600)", () => {
  const said = (html: string) => html.match(/data-testid="resolved-from">(.*?)<\/p>/s)?.[1];
  const levels = (mid: string, upper: string) => ({ mid: { label: mid }, upper: { label: upper } });
  const irish = { lsoa21cd: "I01003505", lsoa_name: "Donegal 001", neighbourhood: "Donegal", local_authority: "Donegal", nation: "I" as const, overall: 65 };
  const county = { kind: "lad", code: "I06000006", name: "Donegal", overall: 43.6 };
  const division = { kind: "msoa", code: "I02000746", name: "Donegal", overall: 53.2 };
  const line = (rest: object, language?: [string, object]) => said(card(rest as Partial<AreaProfile>, undefined, language));

  beforeEach(() => {
    page.manifest = {
      default_preset: "balanced", presets: { balanced: { themes: { safety: 1 }, indicators: {} } }, themes: { safety: { label: "Safety" } },
      indicators: [{ id: "crime", theme: "safety", weight: 1 }], scored_indicators: ["crime"],
      geography: {
        active: ["E", "I"],
        nations: { E: { country: "UK", levels: levels("neighbourhood", "council") }, I: { country: "IE", levels: levels("electoral division", "council") } },
      },
      i18n: {
        cy: { levels: { I: { mid: { one: "rhaniad etholiadol" }, upper: { one: "cyngor" } } } },
        gd: { levels: { I: { mid: { one: "roinn-taghaidh" }, upper: { one: "comhairle" } } } },
        ga: { levels: { I: { mid: { one: "toghroinn" }, upper: { one: "comhairle" } } } },
      },
    };
  });

  // Two small areas in the division, 65 and 41
  const scores = {
    indicators: { crime: Float64Array.of(65, 41) }, msoa: ["Donegal", "Donegal"], lad: ["Donegal", "Donegal"], nation: ["I", "I"],
    population: Float64Array.of(300, 300), index: new Map([["I01003505", 0], ["I01003506", 1]]),
  };

  it("is told from it by the level of each, where both have a score", () => {
    page.scores = scores;
    // "Donegal, which scores 44 as a whole. Donegal scores 53 as a whole."
    expect(line({ ...irish, resolved_from: county })).toBe(
      "This is one small area of Donegal (council), which scores 44 as a whole. Donegal (electoral division) scores 53 as a whole.",
    );
  });

  it("has its level beside it on a card of its own too, or its score was read as the county's", () => {
    expect(line({ ...irish, resolved_from: division })).toBe("This is one small area of Donegal (electoral division), which scores 53 as a whole.");
    expect(line(irish)).toBe("This is one small area of Donegal (electoral division).");
  });

  it("has a price that is said of the one or the other", () => {
    const city = { neighbourhood: "City of London", local_authority: "City of London", nation: "E" as const };
    expect(line({ ...city, resolved_from: { kind: "lad", code: "E09000001", name: "City of London", overall: 61, median_price: 800000 } })).toBe(
      "This is one small area of City of London (council), which scores 61 as a whole. The typical house price across City of London (council) is £800,000.",
    );
  });

  it("is told from it in the other languages", () => {
    page.scores = scores;
    for (const [locale, messages, council, division] of [["cy", cy, "cyngor", "rhaniad etholiadol"], ["gd", gd, "comhairle", "roinn-taghaidh"], ["ga", ga, "comhairle", "toghroinn"]] as const) {
      const text = line({ ...irish, resolved_from: county }, [locale, messages]);
      expect(text).toContain(`Donegal (${council})`);
      expect(text).toContain(`Donegal (${division})`);
    }
  });

  it("alone has a level beside it: names that differ stand as they are", () => {
    expect(line({ ...irish, neighbourhood: "Letterkenny", resolved_from: county })).toBe("This is one small area of Donegal, which scores 44 as a whole.");
    expect(line({ ...irish, neighbourhood: "Letterkenny" })).toBe("This is one small area of Letterkenny.");
  });
});

describe("the themes in words under the band (#404)", () => {
  const theme = (id: string, uk: number, nation: number, ruc: number) =>
    ({ theme: id, label: id, score: 50, percentile: uk, percentile_nation: nation, percentile_urban_rural: ruc }) as AreaProfile["themes"][number];
  const themes = [theme("safety", 0, 40, 95), theme("amenities", 98, 60, 50), theme("climate", 2, 1, 1)];
  const words = (html: string) => html.match(/data-testid="extremes">(.*?)<\/p>/s)?.[1];
  const label = (text: string) => ({ label: text });

  beforeEach(() => {
    page.manifest = {
      default_preset: "balanced",
      presets: { balanced: { themes: { safety: 1, amenities: 1, climate: 0.25 }, indicators: {} } },
      themes: { safety: label("Safety"), amenities: label("Amenities"), climate: label("Climate") },
      indicators: [],
      geography: { active: ["E", "S"], nations: { E: { country: "UK" }, S: { country: "UK" } } },
    };
  });

  it("name the best and the lowest, on the base the band is on", () => {
    expect(words(card({ themes }))).toBe("Above average overall. Compared with other areas, among the best for Amenities; among the lowest for Safety.");
    page.compare_within = "urban_rural";
    expect(words(card({ themes }))).toBe("Bottom fifth overall. Compared with similar urban/rural areas, among the best for Safety.");
    page.compare_within = "nation";
    expect(words(card({ themes: [theme("safety", 50, 3, 50)] }))).toBe("Top fifth overall. Compared with other areas in Scotland, among the lowest for Safety.");
  });

  it("are apart from one another where a name has an \"and\" of its own", () => {
    const named = { safety: label("Sàbhailteachd"), amenities: label("Goireasan"), climate: label("Coimhearsnachd agus sunnd") };
    const presets = { balanced: { themes: { safety: 1, amenities: 1, climate: 1 }, indicators: {} } };
    page.manifest = { ...page.manifest, presets, i18n: { gd: { themes: named } } };
    const lowest = (...ids: string[]) => words(card({ themes: ids.map((id) => theme(id, 1, 50, 50)) }, undefined, ["gd", gd]));
    expect(lowest("safety", "climate")).toContain("Sàbhailteachd, Coimhearsnachd agus sunnd.");
    expect(lowest("safety", "amenities")).toContain("Sàbhailteachd agus Goireasan.");
  });

  it("are not there when no theme that counts is far out", () => {
    page.compare_within = "nation";
    expect(words(card({ themes }))).toBeUndefined();
  });
});

describe("the card's buttons", () => {
  it("are in the title's row, by name, before the first figure (#404)", () => {
    const html = card();
    const names = [en.Profile.showOnMap, en.Profile.addToShortlist, en.Profile.copyLink];
    const at = names.map((name) => html.indexOf(`<span class="sr-only">${name}</span></button>`));
    expect(at.every((i) => i > html.indexOf("</h3>") && i < html.indexOf("text-3xl"))).toBe(true);
    for (const name of names) expect(html).toContain(`title="${name}"`);
  });
});

describe("the card's median key", () => {
  const themes = [
    { theme: "safety", label: "Safety", score: 60, percentile: 70, percentile_nation: 80, percentile_urban_rural: 90,
      country_median: 50, nation_median: 40, local_median: 55 },
  ] as AreaProfile["themes"];
  const key = (html: string) => (html.match(/data-testid="theme-bars".*?<p[^>]*>(.*?)<\/p>/s)?.[1] ?? "").replace(/<[^>]+>/g, " ").trim().split(/\s{2,}/);

  it("names the base the card compares against", () => {
    expect(key(card({ themes }))).toEqual(["City of Edinburgh median", "Median in the UK"]);
    page.compare_within = "nation";
    expect(key(card({ themes }))).toEqual(["City of Edinburgh median", "Scotland median"]);
  });

  it("has no second median among similar urban/rural areas, whose median the API does not give (#357)", () => {
    page.compare_within = "urban_rural";
    const html = card({ themes });
    expect(key(html)).toEqual(["City of Edinburgh median"]);
    expect(html).not.toContain("in the UK");
  });
});

describe("the card's band", () => {
  it.each([
    ["uk", 68],
    ["nation", 80],
    ["urban_rural", 8],
  ])("is the fifth its own percentile falls in, compared against %s", (base, percentile) => {
    page.compare_within = base;
    const band = bandOf(percentile);
    const { text, filled } = pill(card());
    // "Above average · better than 80% of Scotland": 80 is the top fifth (#359)
    expect(text).toMatch(new RegExp(`^${en.Band[String(band) as "1"]} · better than ${percentile}% of `));
    expect(filled).toBe(band);
  });

  it("is not there for an area with no overall score", () => {
    const none = { overall: null, overall_percentile: null, overall_percentile_nation: null, overall_percentile_urban_rural: null };
    expect(card({ ...none, band: null })).not.toContain("rounded-full");
  });
});

describe("a caveat on themes left out", () => {
  // Rathmines in Dublin. The API names them in the language the page had when it asked, and the
  // data's catalogue, for every other language, says "one theme" (#412)
  it.each([
    ["en", en, "This nation publishes too little open data for Schools & childcare, Housing & affordability to be scored"],
    ["cy-GB", cy, "Mae'r genedl hon yn cyhoeddi rhy ychydig o ddata agored i sgorio Ysgolion a gofal plant, Tai a fforddiadwyedd"],
    ["gd-GB", gd, "Tha an nàisean seo a' foillseachadh ro bheag de dhàta fosgailte airson Sgoiltean agus cùram-chloinne, Taigheadas agus cosgaisean a sgòradh"],
    ["ga-IE", ga, "Foilsíonn an náisiún seo róbheagán sonraí oscailte chun Scoileanna agus cúram leanaí, Tithíocht agus inacmhainneacht a scóráil"],
  ])("names them all in the page's language, whatever the card was asked for in: %s", (locale, messages, sentence) => {
    const themes = {
      education: { label: "Schools & childcare" },
      housing: { label: "Housing & affordability" },
    };
    const line = (education: string, housing: string) => ({ flags: { theme_gap: "one theme" }, themes: { education: { label: education }, housing: { label: housing } } });
    page.manifest = {
      default_preset: "balanced", presets: { balanced: {} }, themes, indicators: [],
      geography: { active: ["I"], nations: { I: { country: "IE", theme_gaps: ["education", "housing"] } } },
      i18n: {
        cy: line("Ysgolion a gofal plant", "Tai a fforddiadwyedd"),
        gd: line("Sgoiltean agus cùram-chloinne", "Taigheadas agus cosgaisean"),
        ga: line("Scoileanna agus cúram leanaí", "Tithíocht agus inacmhainneacht"),
      },
    };
    const html = card({ nation: "I", flag_codes: ["theme_gap"], flags: ["(in the language before)"] }, undefined, [locale, messages]);
    const caveats = html.match(/<ul class="mt-2 list-disc[^>]*>(.*?)<\/ul>/s)?.[1] ?? "";
    // As the page writes it, whole and up to its colon
    expect(caveats).toContain(`>${renderToStaticMarkup(createElement("i", null, sentence)).slice(3, -4)}:`);
  });
});
