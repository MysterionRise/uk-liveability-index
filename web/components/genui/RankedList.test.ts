import { NextIntlClientProvider } from "next-intl";
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";

import type { RankResult } from "@/lib/contracts.gen";
import en from "@/messages/en.json";

import { RankedList } from "./RankedList";

// The card itself, as the server would send it: the demo's browser tests have no county of
// several councils (West Yorkshire is Leeds alone there), and no council a county divides
vi.mock("@/components/AppData", () => ({
  useData: () => ({ manifest: null }),
  useLiveability: () => ({ update: () => {}, state: { profile: null, preset: "balanced" } }),
}));

const YORKSHIRE = [
  "Barnsley", "Bradford", "Calderdale", "Doncaster", "East Riding of Yorkshire", "Kingston upon Hull, City of",
  "Kirklees", "Leeds", "Middlesbrough", "North Yorkshire", "Redcar and Cleveland", "Rotherham", "Sheffield",
  "Stockton-on-Tees", "Wakefield", "York",
];

const ranking = (rest: Partial<RankResult>) =>
  ({
    level: "msoa", within: "Yorkshire", place: "Yorkshire", preset: "balanced", theme_weights: {}, sort_by: "overall",
    direction: "best", candidates: 695,
    results: ["Sheffield", "Stockton-on-Tees"].map((local_authority, i) => ({
      rank: i + 1, level: "msoa", code: `E0200000${i}`, name: `Area ${i}`, local_authority, overall: 72 - i,
      median_price: 276000, overall_percentile: null, themes: {}, population: 8000, centre: { lon: -1.5, lat: 54 },
    })),
    ...rest,
  }) as RankResult;

const card = (result: RankResult) =>
  renderToStaticMarkup(
    createElement(NextIntlClientProvider, { locale: "en", messages: en, timeZone: "Europe/London" } as never, createElement(RankedList, { result })),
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
    const line = row.match(/<span class="([^"]*)">Stockton-on-Tees.*?<\/span>/s)!;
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
