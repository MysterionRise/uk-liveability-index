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

const page = vi.hoisted(() => ({ compare_within: "uk", manifest: null as object | null }));

vi.mock("@/components/AppData", () => ({
  useData: () => ({ manifest: page.manifest, scores: null }),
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
