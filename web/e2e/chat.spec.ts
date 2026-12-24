import { type Page, expect, test } from "@playwright/test";
import en from "../messages/en.json" with { type: "json" };
import { gate, replay, say, toolCall } from "./replay";
import { send } from "./send";

/**
 * A long conversation, a new one, and one that was stopped (v0.7.4). The assistant is a
 * stand-in, so every case holds on the demo dataset, which CI runs on, and on a full build.
 */

// Leeds 034A, in both
const LSOA = "E01011350";
const hash = (view: object) => `/#${encodeURIComponent(JSON.stringify(view))}`;

async function open(page: Page, path = "/") {
  await page.goto(path);
  await expect(page.getByTestId("legend")).toBeVisible({ timeout: 30_000 });
  const skip = page.getByTestId("onboarding").getByRole("button", { name: en.Onboarding.skip });
  if (await skip.isVisible()) await skip.click();
}

const box = (page: Page) => page.getByTestId("chat").locator("textarea");
const button = (page: Page) => page.getByTestId("copilot-send-button");
const question = (page: Page, text: string) => page.getByTestId("copilot-user-message").filter({ hasText: text });

/** Asks, and waits until the run that answers it is over. */
async function ask(page: Page, text: string, runs: unknown[]) {
  const before = runs.length;
  await send(box(page), text);
  await expect.poll(() => runs.length, { timeout: 15_000 }).toBe(before + 1);
  await expect(button(page)).toHaveAttribute("aria-label", en.SidePanel.send, { timeout: 15_000 });
}

for (const [width, height] of [[1400, 900], [390, 844]]) {
  test(`the newest question is in view in a long conversation, at ${width}×${height}`, async ({ page }) => {
    test.setTimeout(240_000);
    await page.setViewportSize({ width, height });
    // A question whose answer draws a card is four messages, so that the thirteenth takes the
    // conversation past the fifty from which CopilotKit keeps only a part of it in the page
    const reply = page.waitForResponse("**/api/v1/areas/**");
    await open(page, hash({ s: LSOA }));
    const card = await (await reply).text();
    const runs = await replay(page, (n) => [
      ...toolCall(`c${n}`, "get_area_profile", { place: LSOA }, card),
      ...say(`a${n}`, `This is answer ${n}.`),
    ]);
    await page.getByTestId("tab-assistant").click();
    const last = 17;
    for (let n = 1; n <= last; n++) {
      await ask(page, `Question ${n}?`, runs);
      // Its place is taken with a smooth scroll
      await page.waitForTimeout(400);
      await expect(question(page, `Question ${n}?`), `question ${n}`).toBeInViewport({ timeout: 5_000 });
    }
    // Read back to the start, then away to another tab, and to a page of text
    await question(page, "Question 1?").scrollIntoViewIfNeeded();
    await page.getByTestId("tab-weights").click();
    await page.getByTestId("tab-assistant").click();
    await expect(question(page, `Question ${last}?`)).toBeInViewport({ timeout: 5_000 });

    // Without the browser's own hold on what is in view, which not every browser has
    await page.addStyleTag({ content: "* { overflow-anchor: none !important }" });
    await page.locator("header").getByRole("link", { name: en.Header.howScoresWork }).click();
    await page.getByRole("link", { name: en.Docs.backToMap }).click();
    await page.getByTestId("tab-assistant").click();
    const newest = question(page, `Question ${last}?`);
    await expect(newest).toBeInViewport({ timeout: 15_000 });
    // As long as the texts take to be drawn
    await page.waitForTimeout(1_500);
    await expect(newest).toBeInViewport();

    // Who reads back is not taken to the end again when the messages change their height. The
    // question's padding is above the edge of the chat, and over its middle there can be
    // CopilotKit's "Scroll to bottom"
    const { x, y } = (await newest.boundingBox())!;
    await page.mouse.move(x + 10, y + 50);
    await page.mouse.wheel(0, -3_000);
    await expect(newest).not.toBeInViewport();
    await page.setViewportSize({ width: width > 1000 ? 700 : 360, height });
    await page.waitForTimeout(500);
    await expect(newest).not.toBeInViewport();
  });
}

/** What the page sends the assistant of its state, without what differs from run to run. */
const view = ({ state }: { state: Record<string, unknown> & { map: Record<string, unknown> } }) => {
  const { preset, theme_weights, indicator_weights, shortlist, locale, map } = state;
  return { preset, theme_weights, indicator_weights, shortlist, locale, selected: map.selected, layer: map.layer };
};

test("a new conversation starts from the panel and keeps the page as it is", async ({ page }) => {
  const runs = await replay(page, (n) => say(`a${n}`, `This is answer ${n}.`));
  await open(page, hash({ p: "family", s: LSOA }));
  await page.getByTestId("tab-assistant").click();
  const start = page.getByTestId("new-conversation");
  await expect(start).toBeHidden();
  await ask(page, "First question?", runs);
  await ask(page, "Second question?", runs);
  expect(runs[1].messages.filter((m) => m.role === "user")).toHaveLength(2);

  await start.click();
  await expect(page.getByTestId("copilot-user-message")).toHaveCount(0);
  await expect(box(page)).toBeFocused();
  await expect(start).toBeHidden();
  await ask(page, "Another matter?", runs);
  expect(runs[2].messages.map((m) => m.content)).toEqual(["Another matter?"]);
  expect(runs[2].threadId).not.toBe(runs[1].threadId);
  expect(view(runs[2])).toEqual(view(runs[1]));
  expect(view(runs[2])).toMatchObject({ preset: "family", selected: LSOA });
  await expect(page.getByTestId("chat")).toContainText("This is answer 3.");
});

test("a new conversation is not told the end of an answer to the one before", async ({ page }) => {
  const later = gate();
  const runs = await replay(page, async function* (n) {
    if (n === 1) {
      yield* say("a1", "It begins");
      await later.passed;
    }
    yield* say(`b${n}`, `This is answer ${n}.`);
  });
  await open(page);
  await send(box(page), "A long question?");
  await expect(page.getByTestId("chat")).toContainText("It begins");
  await page.getByTestId("new-conversation").click();
  later.open();
  await expect(page.getByTestId("copilot-user-message")).toHaveCount(0);
  await ask(page, "Another matter?", runs);
  expect(runs[1].messages.map((m) => m.content)).toEqual(["Another matter?"]);
  await expect(page.getByTestId("chat")).toContainText("This is answer 2.");
  await expect(page.getByTestId("chat")).not.toContainText("This is answer 1.");
});

test("at its last question a conversation gives way to a new one", async ({ page }) => {
  await page.route("**/health", async (route) => {
    const response = await route.fetch();
    const health = await response.json();
    health.assistant.limits = { ...health.assistant.limits, session_turns: 2 };
    await route.fulfill({ response, json: health });
  });
  // The box goes with the end of the last answer, so that waits until the question has left it
  const sent = gate();
  const runs = await replay(page, async function* (n) {
    if (n === 2) await sent.passed;
    yield* say(`a${n}`, `This is answer ${n}.`);
  });
  await open(page);
  await ask(page, "First question?", runs);
  await expect(page.getByTestId("chat-full")).toBeHidden();
  await send(box(page), "Second question?");
  sent.open();
  const full = page.getByTestId("chat-full");
  await expect(full).toContainText(en.SidePanel.chatFull.replace("{turns}", "2"), { timeout: 15_000 });
  await expect(page.getByTestId("chat")).toContainText("This is answer 2.");
  await expect(box(page)).toHaveCount(0);
  // The box went with the focus in it
  await expect(full.getByTestId("new-conversation")).toBeFocused();
  await page.keyboard.press("Enter");
  await expect(full).toBeHidden();
  await expect(box(page)).toBeFocused();
  await ask(page, "Another matter?", runs);
  expect(runs[2].messages.map((m) => m.content)).toEqual(["Another matter?"]);
});
