import { type Locator, type Page, expect, test } from "@playwright/test";
import cy from "../messages/cy.json" with { type: "json" };
import en from "../messages/en.json" with { type: "json" };
import ga from "../messages/ga.json" with { type: "json" };
import gd from "../messages/gd.json" with { type: "json" };
import { gate, replay, say, toolCall } from "./replay";
import { send } from "./send";

/**
 * Where a conversation starts and how a reply ends (#407): the suggestions are about the area
 * that is open, and are examples otherwise; once a reply has come to its words, its cards after
 * the first are a line each. Holds on the demo dataset, which CI runs on, and on a full build.
 */

const words = { en, cy, gd, ga };
// Leeds 034A, in both
const LSOA = "E01011350";
const hash = (view: object) => `/#${encodeURIComponent(JSON.stringify(view))}`;

async function open(page: Page, path = "/") {
  await page.addInitScript(() => localStorage.setItem("lix.welcomed", "1"));
  await page.goto(path);
  await expect(page.getByTestId("legend")).toBeAttached({ timeout: 30_000 });
  await page.getByTestId("tab-assistant").click();
}

const chips = (page: Page) => page.getByTestId("copilot-suggestions");
const chat = (page: Page) => page.getByTestId("chat");

test("with an area open the suggestions are about that area", async ({ page }) => {
  const answer = page.waitForResponse((r) => r.url().includes(`/api/v1/areas/${LSOA}`) && r.ok());
  await open(page, hash({ s: LSOA }));
  const area = await (await answer).json();
  const runs = await replay(page, () => say("a", "It is so."));
  const group = page.getByRole("group", { name: `${area.neighbourhood}, ${area.local_authority}` });
  await expect(group).toBeVisible({ timeout: 15_000 });
  // The score is the one on the area's card
  const score = area.overall.toFixed(0);
  await expect(group.getByRole("button")).toHaveText([
    en.SidePanel.aboutArea.why.replace("{score}", score), en.SidePanel.aboutArea.near, en.SidePanel.aboutArea.cheaper,
  ]);
  await group.getByRole("button").first().click();
  await expect.poll(() => runs.length, { timeout: 15_000 }).toBe(1);
  const { content } = runs[0].messages.at(-1)!;
  // A question that stands by itself: the area has its name, and its own beside its neighbourhood's
  for (const part of [area.neighbourhood, area.lsoa_name, score]) expect(content).toContain(part);
  expect(content).not.toMatch(/[{}]/);
  expect(runs[0].state.map.selected).toBe(LSOA);
});

test("an area that has no price is not asked for cheaper ones like it", async ({ page }) => {
  // As in Ireland, which publishes none
  await page.route(`**/api/v1/areas/${LSOA}**`, async (route) => {
    const area = await (await route.fetch()).json();
    await route.fulfill({ json: { ...area, key_facts: area.key_facts.filter(({ id }: { id: string }) => id !== "house_price") } });
  });
  await open(page, hash({ s: LSOA }));
  await expect(chips(page).getByRole("button", { name: en.SidePanel.aboutArea.near })).toBeVisible({ timeout: 15_000 });
  await expect(chips(page).getByRole("button")).toHaveCount(2);
});

for (const locale of ["en", "cy", "gd", "ga"] as const) {
  test(`with no area open the suggestions are marked as examples, and ask what they always asked, in ${locale}`, async ({ page }) => {
    await page.addInitScript((l) => localStorage.setItem("lix.locale", l), locale);
    await open(page);
    const { suggestions, examples } = words[locale].SidePanel;
    const runs = await replay(page, () => say("a", "."));
    const group = page.getByRole("group", { name: examples });
    await expect(group.getByText(examples)).toBeVisible({ timeout: 15_000 });
    await expect(group.getByRole("button")).toHaveText([suggestions.familyTitle, suggestions.pubsTitle, suggestions.compareTitle, suggestions.explainTitle]);
    await group.getByRole("button", { name: suggestions.explainTitle }).click();
    await expect.poll(() => runs.length, { timeout: 15_000 }).toBe(1);
    expect(runs[0].messages.at(-1)!.content).toBe(suggestions.explainMessage);
  });
}

test("where only recordings answer, the suggestions stay the ones that are recorded", async ({ page }) => {
  await page.route("**/health", (route) => route.fulfill({ json: { assistant: { recorded_only: true } } }));
  await open(page, hash({ s: LSOA }));
  await expect(page.getByTestId("chat-recorded")).toBeVisible({ timeout: 15_000 });
  await expect(chips(page).getByRole("button").first()).toHaveText(en.SidePanel.suggestions.familyTitle, { timeout: 15_000 });
  // As long as an area's own take to come
  await page.waitForTimeout(1_500);
  await expect(chips(page).getByRole("button")).toHaveCount(4);
});

/** Places near Tenby, as the tool gives them. */
const near = (category: string, count = 2) =>
  JSON.stringify({
    category, origin_label: "Tenby", origin: { lat: 51.67, lon: -4.7 }, max_km: 5, within: count,
    pois: Array.from({ length: count }, (_, i) => ({
      name: `Place ${i + 1}`, category, point: { lat: 51.67, lon: -4.7 }, distance_m: 120 * (i + 1), detail: {}, source: "OpenStreetMap", licence: "ODbL",
    })),
  });

/** Asks a question whose reply has a chip, four cards and then, once `answered` opens, words.
 * The first two cards are lists of `rows`. */
async function askOfTenby(page: Page, rows = 2) {
  const profile = page.waitForResponse((r) => r.url().includes(`/api/v1/areas/${LSOA}`) && r.ok());
  await open(page, hash({ s: LSOA }));
  const card = await (await profile).text();
  const answered = gate();
  await replay(page, async function* () {
    yield* toolCall("s", "search_place", { query: "Tenby" }, JSON.stringify([{ kind: "place", name: "Tenby" }]));
    yield* toolCall("p", "nearest_pois", {}, near("pharmacy", rows));
    yield* toolCall("q", "nearest_pois", {}, near("gp", rows));
    yield* toolCall("r", "get_area_profile", {}, card);
    yield* toolCall("t", "nearest_pois", {}, near("supermarket"));
    await answered.passed;
    yield* say("a", "Tenby has a pharmacy in the middle of the town.");
  });
  await send(chat(page).locator("textarea"), "Tenby: GP, chemist, buses?");
  const lists = chat(page).getByTestId("poi-list");
  const area = chat(page).getByTestId("area-profile");
  // All as they came, while the reply has no words yet
  await expect(lists).toHaveCount(3, { timeout: 15_000 });
  for (const [at, count] of [rows, rows, 2].entries()) await expect(lists.nth(at).getByRole("listitem")).toHaveCount(count);
  await expect(area.getByTestId("theme-bars")).toBeVisible();
  return { answered, lists, area, words: chat(page).getByText("in the middle of the town") };
}

/** The button that a card's title is once the card can be folded */
const header = (card: Locator) => card.getByRole("heading").first().getByRole("button");

for (const [width, height] of [[1400, 900], [390, 844]]) {
  test(`once a reply has its words, its cards after the first are a line each, at ${width}×${height}`, async ({ page }) => {
    await page.setViewportSize({ width, height });
    const { answered, lists, area, words } = await askOfTenby(page);
    answered.open();
    // The words are on show, and the question kept its place above them
    await expect(words).toBeInViewport({ ratio: 1, timeout: 15_000 });
    await expect(page.getByTestId("copilot-user-message")).toBeInViewport();
    for (const folded of [lists.nth(1), area, lists.nth(2)]) {
      await expect(header(folded)).toHaveAttribute("aria-expanded", "false");
      expect((await folded.boundingBox())!.height).toBeLessThanOrEqual(48);
    }
    await expect(header(lists.nth(1))).toHaveAccessibleName(/Tenby.*2/);
    await expect(lists.nth(1).getByRole("listitem")).toHaveCount(0);
    // The first card is as it was
    await expect(lists.first().getByRole("listitem")).toHaveCount(2);
    await expect(header(lists.first())).toHaveCount(0);

    // From the keyboard, and back
    await header(area).focus();
    await page.keyboard.press("Enter");
    await expect(header(area)).toHaveAttribute("aria-expanded", "true");
    await expect(header(area)).toBeFocused();
    await expect(area.getByTestId("theme-bars")).toBeVisible();
    await page.keyboard.press("Space");
    await expect(area.getByTestId("theme-bars")).toBeHidden();
    await expect(header(area)).toBeFocused();
  });

  test(`a card in use when the words come stays open, and where it is, at ${width}×${height}`, async ({ page }) => {
    await page.setViewportSize({ width, height });
    // With long lists, for at its start the chat has nowhere to scroll to
    const { answered, lists, words } = await askOfTenby(page, 20);
    const used = lists.nth(2);
    await used.getByRole("heading").click();
    const top = async () => (await used.boundingBox())!.y;
    const before = await top();
    answered.open();
    await expect(words).toBeAttached({ timeout: 15_000 });
    await expect(header(lists.nth(1))).toHaveAttribute("aria-expanded", "false");
    await expect(used.getByRole("listitem")).toHaveCount(2);
    // What is folded above it does not move it from under the visitor's eyes
    await expect.poll(async () => Math.abs((await top()) - before)).toBeLessThan(2);
    await header(used).click();
    await expect(used.getByRole("listitem")).toHaveCount(0);
  });
}
