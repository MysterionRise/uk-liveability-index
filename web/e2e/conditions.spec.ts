import { type Page, expect, test } from "@playwright/test";
import en from "../messages/en.json" with { type: "json" };
import gd from "../messages/gd.json" with { type: "json" };
import { replay, say, toolCall } from "./replay";
import { send } from "./send";
import { largeText } from "./text";

/** A ranking with conditions, on the page (#489): what stands over its rows leaves the first of
 * them in reach on a small phone, and an area that only just misses can be opened and saved. The
 * results are the test's own; the areas are in the demo dataset and in a full build. */

const HEADINGLEY = "E02002373";
const words = (locale: "en" | "gd") => (locale === "gd" ? gd : en).Ranked;

const condition = (measure: string, label: string, unit: string, rest: object) => ({
  measure, label, unit, better: null, at_most: null, at_least: null, by_default: true, met: 40, missing: 0, ...rest,
});
const FOUR = [
  condition("indicator:house_price", "Typical house price", "£", { at_most: 200000, by_default: false }),
  condition("indicator:gp_distance", "Distance to nearest GP practice", "metres", { at_most: 1200 }),
  condition("indicator:green_space_access", "Parks and green spaces nearby", "index 0–1", { at_least: 0.5 }),
  condition("indicator:noise_exposure", "Homes in transport or industrial noise", "% of homes", { at_most: 10 }),
];
const VALUES = [189000, 640, 0.71, 8.2];
const area = (i: number) => ({
  rank: i + 1, level: "msoa", code: `E0200237${i}`, name: ["Weetwood", "Headingley", "Meanwood"][i], local_authority: "Leeds", overall: 71 - i,
  overall_percentile: null, themes: {}, median_price: 189000, population: 8000, centre: { lat: 53.82, lon: -1.57 },
  measures: Object.fromEntries(FOUR.map(({ measure }, at) => [measure, { value: VALUES[at], parts_met: 3, parts: 5 }])),
});
const ranking = (rest: object = {}) => ({
  level: "msoa", within: "Leeds", place: "Leeds", preset: "balanced", theme_weights: {}, sort_by: "indicator:station_distance", sort_label: "Distance to nearest station",
  sort_unit: "metres", direction: "best", filters: FOUR, shown: FOUR, not_checked: [], near_misses: [], hardest: null, total: 107, candidates: 30,
  results: [0, 1, 2].map((i) => ({ ...area(i), sort_value: 300 + i })), ...rest,
});

async function ask(page: Page, result: object, locale: "en" | "gd" = "en") {
  await page.addInitScript((l) => {
    localStorage.setItem("lix.welcomed", "1");
    localStorage.setItem("lix.locale", l);
  }, locale);
  await page.goto("/");
  await expect(page.getByTestId("legend")).toBeAttached({ timeout: 60_000 });
  await replay(page, async function* () {
    yield* toolCall("r", "rank_areas", {}, JSON.stringify(result));
    yield* say("a", "Leeds.");
  });
  await send(page.getByTestId("chat").locator("textarea"), "Where?");
  const card = page.getByTestId("ranked-list");
  await expect(card).toBeVisible({ timeout: 30_000 });
  return card;
}

test("on a small phone, in Gaelic, four conditions are one line, and the first row is in view", async ({ page }) => {
  await page.setViewportSize({ width: 320, height: 640 });
  const card = await ask(page, ranking(), "gd");
  const conditions = card.getByTestId("conditions");
  const header = conditions.getByRole("button");
  await expect(header).toHaveAccessibleName(`4 cumhaichean · ${words("gd").ourChoice}: 3`);
  await expect(header).toHaveAttribute("aria-expanded", "false");
  // Not there for a screen reader either
  await expect(conditions.getByRole("listitem")).toHaveCount(0);
  // Over the box that a question is written in
  const row = (await card.locator("ol li").first().getByText("Weetwood").boundingBox())!;
  const box = (await page.getByTestId("chat").locator("textarea").boundingBox())!;
  expect(row.y + row.height).toBeLessThan(box.y);

  await header.focus();
  await page.keyboard.press("Enter");
  await expect(header).toHaveAttribute("aria-expanded", "true");
  await expect(conditions.getByRole("listitem")).toHaveCount(4);
  await expect(conditions.getByRole("listitem").last()).toBeVisible();
  await expect(header).toBeFocused();
  // Nothing runs out of the card at that width
  expect(await card.evaluate((c) => c.scrollWidth - c.clientWidth)).toBeLessThanOrEqual(0);
});

test("where there is room every condition has its line", async ({ page }) => {
  const card = await ask(page, ranking());
  const lines = card.getByTestId("conditions").getByRole("listitem");
  await expect(lines).toHaveCount(4);
  await expect(lines.nth(1)).toHaveText(/^Distance to nearest GP practice 1\.2 km or less · our choice40/);
  await expect(card.getByTestId("conditions").getByRole("button")).toHaveCount(0);
  await expect(card.locator("ol li").first().getByTestId("figures")).toContainText("3 of 5 parts");
});

test("an area that only just misses can be saved and opened, and the map goes there", async ({ page }) => {
  const near = [{ code: HEADINGLEY, name: "Headingley", local_authority: "Leeds", misses: [{ measure: "indicator:house_price", value: 262000 }] }];
  const card = await ask(page, ranking({ results: [], candidates: 0, near_misses: near, hardest: "indicator:house_price" }));
  const row = card.getByTestId("near-misses").getByRole("listitem");
  await expect(row).toContainText("Typical house price £262,000 · limit £200,000");
  await row.getByRole("button", { name: en.Actions.saveNamed.replace("{name}", "Headingley") }).click();
  const saved = () => page.evaluate(() => JSON.parse(localStorage.getItem("lix.shortlist") ?? "[]").map((i: { code: string; name: string }) => [i.code, i.name]));
  await expect.poll(saved).toEqual([[HEADINGLEY, "Headingley, Leeds"]]);
  const zoom = () => page.evaluate(() => (window as any).__map.getZoom());
  const before = await zoom();
  await row.getByRole("button", { name: en.Actions.openNamed.replace("{name}", "Headingley") }).click();
  await expect(page.locator("#panel-area").getByTestId("resolved-from")).toContainText("one small area of Headingley", { timeout: 30_000 });
  // The result has no place for it: the page looks that up
  await expect.poll(zoom, { timeout: 15_000 }).toBeGreaterThan(before + 2);
});

for (const [width, locale, id, unit] of [
  [1400, "en", "crime_burglary", "per 1,000 residents a year"],
  [320, "gd", "crime_burglary", "per 1,000 residents a year"],
  [320, "gd", "patients_per_gp", "patients per FTE GP"],
] as const) {
  test(`a long unit beside the figure leaves a name its words, at ${width} px (${locale}, ${id})`, async ({ page }) => {
    await page.setViewportSize({ width, height: 900 });
    await largeText(page, 100);
    const names = ["Winstanley", "Ashton-in-Makerfield East"];
    const card = await ask(page, ranking({
      sort_by: `indicator:${id}`, sort_label: "-", sort_unit: unit, filters: [], shown: [],
      results: names.map((name, i) => ({ ...area(i), name, sort_value: 2239.4 })),
    }), locale);
    for (const name of names) {
      const words = await card.getByText(name, { exact: true }).evaluate((span) => {
        const text = span.firstChild!;
        // The lines that each word of the name is on: a hyphen may end one
        return [...text.textContent!.matchAll(/[^\s-]+/g)].map((word) => {
          const range = document.createRange();
          range.setStart(text, word.index);
          range.setEnd(text, word.index + word[0].length);
          return new Set([...range.getClientRects()].map(({ top }) => Math.round(top))).size;
        });
      });
      expect(words, name).toEqual(words.map(() => 1));
    }
    expect(await card.evaluate((c) => c.scrollWidth - c.clientWidth)).toBe(0);
  });
}
