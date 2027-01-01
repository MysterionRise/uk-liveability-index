import { type Page, expect, test } from "@playwright/test";
import en from "../messages/en.json" with { type: "json" };
import { replay, say, toolCall } from "./replay";
import { send } from "./send";

/** The numbers on the map are those of a list that is on the page (#602). The results are the
 * test's own; the areas are in the demo dataset and in a full build. */

const LEEDS = "E08000035";
const NEIGHBOURHOODS = ["E02002373", "E02002374", "E02002375"];

const ranking = (codes: string[]) => ({
  level: "msoa", within: "Leeds", place: "Leeds", preset: "balanced", theme_weights: {}, sort_by: "overall", direction: "best", filters: [], shown: [],
  not_checked: [], near_misses: [], hardest: null, total: 107, candidates: 30,
  results: codes.map((code, i) => ({
    rank: i + 1, level: code === LEEDS ? "lad" : "msoa", code, name: `Area ${i + 1}`, local_authority: "Leeds", overall: 71 - i, overall_percentile: null,
    themes: {}, median_price: null, population: 8000, centre: { lat: 53.82 + i / 100, lon: -1.57 }, measures: {},
  })),
});
const comparison = (codes: string[]) => ({
  preset: "balanced", indicator_labels: {}, theme_labels: { safety: "Safety" },
  areas: codes.map((code, i) => ({ code, name: `Area ${i + 1}`, level: "msoa", overall: 71 - i, overall_percentile: null, themes: { safety: 50 }, indicators: {} })),
});
/** A list as the assistant answers with it: its card, and its areas outlined on the map. */
const answer = (n: number, tool: string, result: object, codes: string[], state: { map: object }) => [
  ...toolCall(`t${n}`, tool, {}, JSON.stringify(result)),
  { type: "STATE_SNAPSHOT", snapshot: { ...state, map: { ...state.map, highlighted: codes, bbox: [-1.65, 53.79, -1.5, 53.86] } } },
  ...say(`a${n}`, "Leeds."),
];

const ask = (page: Page) => send(page.getByTestId("chat").locator("textarea"), "Where?");
const numbers = async (page: Page) => (await page.getByTestId("map-number").allTextContents()).sort();
const outlined = (page: Page) => page.evaluate(() => JSON.stringify((window as any).__map.getFilter("msoa-highlight")));

test.beforeEach(async ({ page }) => {
  await page.addInitScript(() => localStorage.setItem("lix.welcomed", "1"));
  await page.goto("/");
  await expect(page.getByTestId("legend")).toBeAttached({ timeout: 60_000 });
});

test("a new conversation has no list, and the map no numbers", async ({ page }) => {
  await replay(page, (n, { state }) => answer(n, "rank_areas", ranking(NEIGHBOURHOODS), NEIGHBOURHOODS, state));
  await ask(page);
  await expect.poll(() => numbers(page), { timeout: 15_000 }).toEqual(["1", "2", "3"]);
  // Another tab does not take the list from the page
  await page.getByTestId("tab-weights").click();
  await page.waitForTimeout(300);
  expect(await numbers(page)).toEqual(["1", "2", "3"]);
  await page.getByTestId("tab-assistant").click();
  await page.getByRole("button", { name: en.SidePanel.newConversation }).click();
  await expect(page.getByTestId("ranked-list")).toHaveCount(0);
  await expect.poll(() => numbers(page)).toEqual([]);
  // The same list asked for again has them again
  await ask(page);
  await expect.poll(() => numbers(page), { timeout: 15_000 }).toEqual(["1", "2", "3"]);
});

for (const [what, button] of [["a row of the ranking", 0], ["its “Open”", 1]] as const) {
  test(`a comparison of a ranking's areas has no numbers, until ${what} is pressed`, async ({ page }) => {
    await replay(page, (n, { state }) =>
      n === 1
        ? answer(n, "rank_areas", ranking(NEIGHBOURHOODS), NEIGHBOURHOODS, state)
        : answer(n, "compare_areas", comparison(NEIGHBOURHOODS), NEIGHBOURHOODS, state),
    );
    await ask(page);
    await expect.poll(() => numbers(page), { timeout: 15_000 }).toEqual(["1", "2", "3"]);
    await ask(page);
    await expect(page.getByTestId("comparison")).toBeVisible({ timeout: 15_000 });
    await expect.poll(() => numbers(page)).toEqual([]);
    expect(await outlined(page)).toContain(NEIGHBOURHOODS[1]);
    await page.getByTestId("ranked-list").locator("ol li").nth(1).getByRole("button").nth(button).click();
    await expect.poll(() => numbers(page)).toEqual(["1", "2", "3"]);
  });
}

test("a council that is searched for is no first of a list", async ({ page }) => {
  await replay(page, (n, { state }) => answer(n, "rank_areas", ranking([LEEDS]), [LEEDS], state));
  await ask(page);
  await expect.poll(() => numbers(page), { timeout: 15_000 }).toEqual(["1"]);
  await page.getByTestId("search").locator("input").fill("Leeds");
  await page.getByRole("option").filter({ hasText: /^Leeds/ }).filter({ hasText: "Council" }).first().click({ timeout: 15_000 });
  await expect(page.getByRole("listbox")).toBeHidden();
  await expect.poll(() => numbers(page)).toEqual([]);
});
