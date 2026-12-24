import { type Page, expect, test } from "@playwright/test";
import en from "../messages/en.json" with { type: "json" };
import { CUT, gate, replay, say, toolCall } from "./replay";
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
  const stopped: string[] = [];
  await page.route("**/api/copilotkit/agent/default/stop/**", async (route) => {
    stopped.push(decodeURIComponent(route.request().url().split("/stop/")[1]));
    await route.fulfill({ json: { stopped: true } });
  });
  await open(page);
  await send(box(page), "A long question?");
  await expect(page.getByTestId("chat")).toContainText("It begins");
  await page.getByTestId("new-conversation").click();
  // Nobody will read the rest of it, and it would go on and cost what it costs
  await expect.poll(() => stopped).toEqual([runs[0].threadId]);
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

for (const [when, begun] of [
  ["before anything had come", []],
  ["in the middle of a tool", toolCall("c1", "set_profile", { description: "young, nightlife" })],
] as const) {
  test(`a question that was stopped ${when} is not answered with the next one`, async ({ page }) => {
    const stop = gate();
    const runs = await replay(page, async function* (n, { messages, state }) {
      if (n === 1) {
        yield* begun;
        await stop.passed;
        // How CopilotKit's runtime ends a run that was stopped
        yield { type: "RUN_ERROR", message: "This operation was aborted", code: "abort" };
        return;
      }
      // Claude Haiku answered both questions when it found the first without an answer, and its
      // tools set the weights of the stopped one
      if (messages.at(-2)?.role !== "assistant" || messages.at(-2)?.toolCalls?.length) {
        yield { type: "STATE_SNAPSHOT", snapshot: { ...state, preset: "young_professional" } };
      }
      yield* say(`a${n}`, "The nearest one is 300 m away.");
    });
    await page.route("**/api/copilotkit/agent/default/stop/**", async (route) => {
      stop.open();
      await route.fulfill({ json: { stopped: true } });
    });
    await open(page, hash({ p: "family" }));
    const chat = page.getByTestId("chat");
    await send(box(page), "I'm young and like nightlife. Where?");
    if (begun.length) await expect(chat).toContainText(en.Registry.working.set_profile);
    await expect(button(page)).toHaveAttribute("aria-label", en.SidePanel.stop);
    await button(page).click();
    await expect(chat).toContainText(en.SidePanel.stopped);
    await expect(page.getByTestId("chat-unreachable")).toBeHidden();
    await expect(chat.locator(".animate-pulse")).toHaveCount(0);

    await ask(page, "Where is the nearest GP?", runs);
    await expect(chat).toContainText("The nearest one is 300 m away.");
    expect(runs[1].messages.map(({ role, content }) => [role, content])).toEqual([
      ["user", "I'm young and like nightlife. Where?"],
      ["assistant", en.SidePanel.stopped],
      ["user", "Where is the nearest GP?"],
    ]);
    // The API tells the model that the question is withdrawn where it finds this id
    expect(runs[1].messages[1].id).toBe(`${runs[0].messages[0].id}-closed`);
    expect(decodeURIComponent(page.url())).toContain('"p":"family"');
  });
}

test("what an answer still says after Stop comes before the word that it was stopped", async ({ page }) => {
  const stop = gate();
  const runs = await replay(page, async function* (n) {
    if (n > 1) return yield* say(`a${n}`, "The nearest one is 300 m away.");
    const [start, first] = say("a1", "Leeds is");
    yield start;
    yield first;
    await stop.passed;
    yield { ...first, delta: " in Yorkshire" };
    yield { type: "RUN_ERROR", message: "This operation was aborted", code: "abort" };
  });
  await page.route("**/api/copilotkit/agent/default/stop/**", async (route) => {
    stop.open();
    await route.fulfill({ json: { stopped: true } });
  });
  await open(page);
  const chat = page.getByTestId("chat");
  await send(box(page), "Where is Leeds?");
  await expect(chat).toContainText("Leeds is");
  await button(page).click();
  await expect(chat).toContainText(new RegExp(`Leeds is in Yorkshire.*${en.SidePanel.stopped}`));
  await ask(page, "Where is the nearest GP?", runs);
  expect(runs[1].messages.map(({ role, content }) => [role, content])).toEqual([
    ["user", "Where is Leeds?"],
    ["assistant", "Leeds is in Yorkshire"],
    ["assistant", en.SidePanel.stopped],
    ["user", "Where is the nearest GP?"],
  ]);
});

test("a question sent before the stopped one has let go finds its turn closed", async ({ page }) => {
  const stop = gate();
  const runs = await replay(page, async function* (n) {
    if (n === 1) {
      await stop.passed;
      yield { type: "RUN_ERROR", message: "This operation was aborted", code: "abort" };
      return;
    }
    yield* say(`a${n}`, "The nearest one is 300 m away.");
  });
  await page.route("**/api/copilotkit/agent/default/stop/**", (route) => route.fulfill({ json: { stopped: true } }));
  await open(page);
  await send(box(page), "I'm young and like nightlife. Where?");
  await expect(button(page)).toHaveAttribute("aria-label", en.SidePanel.stop);
  await button(page).click();
  await send(box(page), "Where is the nearest GP?");
  expect(runs).toHaveLength(1);
  stop.open();
  await expect(page.getByTestId("chat")).toContainText("The nearest one is 300 m away.", { timeout: 15_000 });
  expect(runs[1].messages.map(({ role }) => role)).toEqual(["user", "assistant", "user"]);
  expect(runs[1].messages[1].id).toBe(`${runs[0].messages[0].id}-closed`);
  // In the order in which they were said
  await expect(page.getByTestId("chat")).toContainText(new RegExp(`Where\\?${en.SidePanel.stopped}.*nearest GP\\?The nearest one`));
});

for (const [how, events] of [
  ["ends without a word", []],
  ["breaks off in the middle of a tool", [...toolCall("c1", "rank_areas", {}), ...toolCall("c2", "set_profile", {}), CUT]],
] as const) {
  test(`a question whose reply ${how} is said to have no answer, and no tool goes on beating`, async ({ page }) => {
    const later = gate();
    const runs = await replay(page, async function* (n) {
      if (n > 1) return yield* say(`a${n}`, "Leeds is in Yorkshire.");
      for (const event of events) {
        if (event === CUT) await later.passed;
        yield event;
      }
    });
    await open(page);
    const chat = page.getByTestId("chat");
    await send(box(page), "Where is Leeds?");
    if (events.length) await expect(chat.locator(".animate-pulse")).toHaveCount(2);
    later.open();
    await expect(page.getByTestId("chat-unreachable")).toBeVisible({ timeout: 15_000 });
    await expect(chat.locator(".animate-pulse")).toHaveCount(0);
    if (events.length) await expect(chat).toContainText(en.Registry.noResult.replace("{name}", "rank_areas"));

    await ask(page, "And now?", runs);
    await expect(chat).toContainText("Leeds is in Yorkshire.");
    await expect(page.getByTestId("chat-unreachable")).toBeHidden();
    await expect(chat.locator(".animate-pulse")).toHaveCount(0);
  });
}
