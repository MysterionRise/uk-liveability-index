import { type Page, expect, test } from "@playwright/test";
import en from "../messages/en.json" with { type: "json" };
import { replay, say, toolCall } from "./replay";
import { send } from "./send";

/** A Shortlist holds 100 areas (#601). The saved ones are no areas of any build; Headingley is in
 * the demo dataset and in a full one. */

const HEADINGLEY = "E02002373";
const saved = (count: number) =>
  Array.from({ length: count }, (_, i) => ({ code: `E019${String(i).padStart(5, "0")}`, name: `Place ${i + 1}, Leeds`, centre: { lat: 53.8, lon: -1.5 } }));
const words = (text: string, values: Record<string, string>) => text.replace(/\{(\w+)[^}]*\}/g, (_, key) => values[key] ?? "");
const FULL = "The Shortlist has 100 areas, which is the most. Remove one to save another.";

async function open(page: Page, list: object[]) {
  await page.addInitScript((items) => {
    localStorage.setItem("lix.welcomed", "1");
    if (!localStorage.getItem("lix.shortlist")) localStorage.setItem("lix.shortlist", JSON.stringify(items));
  }, list);
  await page.goto("/");
  await expect(page.getByTestId("legend")).toBeAttached({ timeout: 60_000 });
}
const stored = (page: Page): Promise<string[]> =>
  page.evaluate(() => JSON.parse(localStorage.getItem("lix.shortlist") ?? "[]").map((i: { code: string }) => i.code));
const button = (page: Page, text: string, name: string) => page.getByRole("button", { name: words(text, { name }), exact: true });
const full = (page: Page) => page.getByTestId("shortlist-full");
const line = (page: Page, name: string) => page.getByTestId("shortlist").locator("li").filter({ hasText: name });
async function search(page: Page, text: string) {
  await page.getByTestId("search").locator("input").fill(text);
  await expect(button(page, en.Actions.saveNamed, text)).toBeVisible({ timeout: 15_000 });
}

test("a row's Save says that the Shortlist is full, and leads to it", async ({ page }) => {
  await open(page, saved(100));
  await replay(page, () => [
    ...toolCall("r", "rank_areas", {}, JSON.stringify({
      level: "msoa", within: "Leeds", place: "Leeds", preset: "balanced", theme_weights: {}, sort_by: "overall", direction: "best", filters: [], shown: [],
      not_checked: [], near_misses: [], hardest: null, total: 107, candidates: 1,
      results: [{
        rank: 1, level: "msoa", code: HEADINGLEY, name: "Headingley", local_authority: "Leeds", overall: 71, overall_percentile: null, themes: {},
        median_price: null, population: 8000, centre: { lat: 53.82, lon: -1.57 }, measures: {},
      }],
    })),
    ...say("a", "Headingley."),
  ]);
  await send(page.getByTestId("chat").locator("textarea"), "Where?");
  const save = button(page, en.Actions.saveNamed, "Headingley");
  await save.click({ timeout: 15_000 });
  await expect(full(page)).toContainText(FULL);
  await expect(page.getByTestId("shortlist-full-told")).toHaveRole("status");
  await expect(full(page)).toBeInViewport();
  await expect(save).toBeVisible();
  expect(await stored(page)).toHaveLength(100);
  await full(page).getByRole("button", { name: en.Shortlist.openList }).click();
  await expect(page.getByTestId("tab-shortlist")).toHaveAttribute("aria-selected", "true");
  await expect(page.getByTestId("tab-shortlist")).toBeFocused();
  await expect(full(page)).toBeEmpty();
  // With room again it saves, and says nothing
  await line(page, "Place 7,").getByRole("button", { name: en.Shortlist.remove }).click();
  await page.getByTestId("tab-assistant").click();
  await save.click();
  await expect(button(page, en.Actions.savedNamed, "Headingley")).toBeVisible();
  await expect(full(page)).toBeEmpty();
  expect((await stored(page)).at(-1)).toBe(HEADINGLEY);
});

test("every refused Save is said to a screen reader, and the line on the page stays as it is", async ({ page }) => {
  await open(page, saved(100));
  await search(page, "Headingley");
  await page.evaluate(() => {
    const said = ((window as any).__said = { told: [] as string[], line: [] as string[] });
    const watch = (el: Element, texts: string[]) =>
      new MutationObserver(() => texts.push(el.textContent!)).observe(el, { subtree: true, childList: true, characterData: true });
    watch(document.querySelector('[role="status"][data-testid^="shortlist-full"]')!, said.told);
    watch(document.querySelector('[data-testid="shortlist-full"]')!, said.line);
  });
  const said = () => page.evaluate(() => (window as any).__said);
  const expected = [FULL];
  for (let press = 1; press <= 3; press++) {
    if (press > 1) expected.push("", FULL);
    await button(page, en.Actions.saveNamed, "Headingley").click();
    await expect.poll(async () => (await said()).told).toEqual(expected);
  }
  expect((await said()).line).toHaveLength(1);
  // And nothing is left to be found by a screen reader once there is no such line
  await page.keyboard.press("Escape");
  await page.getByTestId("tab-weights").click();
  await expect(full(page)).toBeEmpty();
  await expect(page.getByTestId("shortlist-full-told")).toBeEmpty();
});

test("so does the star of a card", async ({ page }) => {
  await open(page, saved(100));
  await search(page, "Headingley");
  await button(page, en.Actions.openNamed, "Headingley").click();
  const star = page.locator("#panel-area").getByRole("button", { name: words(en.Actions.saveNamed, { name: "Headingley, Leeds" }) });
  await star.click({ timeout: 30_000 });
  await expect(full(page)).toContainText(FULL);
  // Another tab is another matter
  await page.getByTestId("tab-weights").click();
  await expect(full(page)).toBeEmpty();
  await page.getByTestId("tab-area").click();
  await expect(full(page)).toBeEmpty();
});

for (const [width, height] of [[1400, 900], [390, 844]] as const) {
  test(`the search list, which can lie over the panel, says it itself, at ${width}×${height}`, async ({ page }) => {
    await page.setViewportSize({ width, height });
    await open(page, saved(100));
    await search(page, "Headingley");
    await button(page, en.Actions.saveNamed, "Headingley").click();
    const said = page.getByTestId("search").getByText(FULL);
    await expect(said).toBeInViewport({ ratio: 1 });
    expect(await stored(page)).toHaveLength(100);
    await page.getByTestId("search").getByRole("button", { name: en.Shortlist.openList }).click();
    await expect(page.getByTestId("tab-shortlist")).toHaveAttribute("aria-selected", "true");
    await expect(said).toBeHidden();
  });
}

test("Undo does not push out what was saved since", async ({ page }) => {
  await open(page, saved(100));
  await page.getByTestId("tab-shortlist").click();
  await line(page, "Place 7,").getByRole("button", { name: en.Shortlist.remove }).click();
  await search(page, "Headingley");
  await button(page, en.Actions.saveNamed, "Headingley").click();
  const undo = button(page, en.Shortlist.undoNamed, "Place 7, Leeds");
  await undo.click();
  await expect(full(page)).toContainText(FULL);
  await expect(full(page).getByRole("button")).toHaveCount(0);
  expect((await stored(page)).at(-1)).toBe(HEADINGLEY);
  expect(await stored(page)).toHaveLength(100);
  // Its line is still there: with one more taken out, it can come back to its place
  await line(page, "Place 9,").getByRole("button", { name: en.Shortlist.remove }).click();
  await expect(full(page)).toBeEmpty();
  await undo.click();
  await expect.poll(async () => (await stored(page))[6]).toBe("E01900006");
  expect(await stored(page)).toHaveLength(100);
});

test("a key that is held down on Remove does not open the next area", async ({ page }) => {
  await open(page, [...saved(1), { code: HEADINGLEY, name: "Headingley, Leeds", centre: { lat: 53.82, lon: -1.57 } }]);
  await page.getByTestId("tab-shortlist").click();
  await line(page, "Place 1,").getByRole("button", { name: en.Shortlist.remove }).focus();
  for (let held = 0; held < 4; held++) await page.keyboard.down("Enter");
  await page.keyboard.up("Enter");
  await expect(line(page, "Headingley").getByRole("button").first()).toBeFocused();
  await expect(page.getByTestId("tab-shortlist")).toHaveAttribute("aria-selected", "true");
  expect(await stored(page)).toEqual([HEADINGLEY]);
});

test("a removed area can be put back for eight seconds, whatever tab is open", async ({ page }) => {
  await open(page, saved(3));
  await page.getByTestId("tab-shortlist").click();
  await line(page, "Place 2,").getByRole("button", { name: en.Shortlist.remove }).click();
  const at = Date.now();
  await page.getByTestId("tab-weights").click();
  await page.waitForTimeout(500);
  await page.getByTestId("tab-shortlist").click();
  await button(page, en.Shortlist.undoNamed, "Place 2, Leeds").click();
  expect(await stored(page)).toEqual(["E01900000", "E01900001", "E01900002"]);
  expect(Date.now() - at).toBeLessThan(8_000);
  // Eight seconds from when it went, not from when the tab was opened again
  await line(page, "Place 2,").getByRole("button", { name: en.Shortlist.remove }).click();
  await page.getByTestId("tab-weights").click();
  await page.waitForTimeout(8_200);
  await page.getByTestId("tab-shortlist").click();
  await expect(page.getByTestId("shortlist").locator("li")).toHaveText([/^Place 1,/, /^Place 3,/]);
});
