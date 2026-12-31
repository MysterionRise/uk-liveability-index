import { type Locator, type Page, expect, test } from "@playwright/test";
import cy from "../messages/cy.json" with { type: "json" };
import en from "../messages/en.json" with { type: "json" };
import ga from "../messages/ga.json" with { type: "json" };
import gd from "../messages/gd.json" with { type: "json" };
import { gate, replay, say, toolCall } from "./replay";
import { send } from "./send";
import { largeText } from "./text";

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

// One in each nation. Tollcross and Kylemore are each in two councils
for (const code of [LSOA, "W01001694", "S01014692", "N21000161", "I01017925"]) {
  test(`the assistant's tools find the area by the name in the suggestions: ${code}`, async ({ page, request }) => {
    const answer = page.waitForResponse((r) => r.url().includes(`/api/v1/areas/${code}`) && r.ok());
    await open(page, hash({ s: code }));
    const api = new URL((await answer).url()).origin;
    const runs = await replay(page, () => say("a", "It is so."));
    await chips(page).getByRole("button", { name: en.SidePanel.aboutArea.near }).click({ timeout: 15_000 });
    await expect.poll(() => runs.length, { timeout: 15_000 }).toBe(1);
    const [before, after] = en.SidePanel.aboutArea.askNear.split("{name}");
    const name = runs[0].messages.at(-1)!.content!.slice(before.length, -after.length);
    // By the search that they use: "Couldn't find" was the answer for most small areas
    const found = await request.get(`${api}/api/v1/areas/${encodeURIComponent(name)}`);
    expect(await found.json(), name).toMatchObject({ lsoa21cd: code });
  });
}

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
    // In GitHub's wide font the words take two lines on a phone
    await largeText(page, 100);
    const { answered, lists, area, words } = await askOfTenby(page);
    // A click in the box for the next question is no scrolling, though the box can scroll
    await chat(page).locator("textarea").click();
    answered.open();
    // The words begin above the box for the next question, and the question kept its place
    await expect(words).toBeInViewport({ timeout: 15_000 });
    const firstLine = () => words.evaluate((p) => {
      const line = document.createRange();
      line.setStart(p.firstChild!, 0);
      line.setEnd(p.firstChild!, 10);
      return line.getBoundingClientRect().bottom;
    });
    const box = async () => (await chat(page).locator("textarea").boundingBox())!.y;
    await expect.poll(async () => (await firstLine()) <= (await box())).toBe(true);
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

  for (const how of ["scrolled to", "in use"]) {
    test(`a card ${how} when the words come stays open, and where it is, at ${width}×${height}`, async ({ page }) => {
      await page.setViewportSize({ width, height });
      const { answered, lists, words } = await askOfTenby(page, 20);
      // The third list, or the middle of the second, with cards over it that would fold
      const read = how === "in use" ? lists.nth(2) : lists.nth(1).getByRole("listitem").nth(9);
      if (how === "in use") await read.getByRole("heading").click();
      else {
        await lists.first().hover();
        await expect(async () => {
          await page.mouse.wheel(0, 200);
          await expect(read).toBeInViewport({ ratio: 1, timeout: 200 });
        }).toPass({ timeout: 15_000 });
      }
      const top = async () => (await read.boundingBox())!.y;
      // The wheel's last turn has run out
      await expect.poll(async () => { const at = await top(); await page.waitForTimeout(200); return (await top()) - at; }).toBe(0);
      const before = await top();
      answered.open();
      await expect(words).toBeAttached({ timeout: 15_000 });
      await page.waitForTimeout(500);
      await expect(header(lists.nth(1))).toHaveCount(0);
      await expect(lists.nth(1).getByRole("listitem")).toHaveCount(20);
      expect(Math.abs((await top()) - before)).toBeLessThan(2);

      // The next question lets go of it, and stands at the top of the chat
      await send(chat(page).locator("textarea"), "And there?");
      await expect(header(lists.nth(1))).toHaveAttribute("aria-expanded", "false", { timeout: 15_000 });
      await expect(page.getByTestId("copilot-user-message").nth(1)).toBeInViewport();
    });
  }
}
