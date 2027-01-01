import { type Locator, type Page, expect, test } from "@playwright/test";
import cy from "../messages/cy.json" with { type: "json" };
import en from "../messages/en.json" with { type: "json" };
import ga from "../messages/ga.json" with { type: "json" };
import gd from "../messages/gd.json" with { type: "json" };
import { expectReachable } from "./reach";
import { gate, replay, say, toolCall } from "./replay";
import { send } from "./send";
import { largeText } from "./text";

/**
 * The page on a phone, where the map and the conversation share one column (v0.7.4). Every
 * case holds on the demo dataset, which CI runs on, and on a full build.
 */

const LOCALES = ["en", "cy", "gd", "ga"];
const LEEDS: [number, number, number, number] = [-1.8, 53.7, -1.29, 53.95];
const HEADINGLEY: [number, number] = [-1.577, 53.82];
// Headingley's neighbourhood, in the demo dataset and in a full build
const NEIGHBOURHOOD = "E02002373";
const hash = (view: object) => `/#${encodeURIComponent(JSON.stringify(view))}`;

test.use({ hasTouch: true, viewport: { width: 390, height: 664 } });

async function open(page: Page, { locale = "en", path = "/", welcomed = true } = {}) {
  await page.addInitScript(
    ([l, w]) => {
      localStorage.setItem("lix.locale", l);
      if (w) localStorage.setItem("lix.welcomed", w);
    },
    [locale, welcomed ? "1" : ""],
  );
  await page.goto(path);
  await expect(page.getByTestId("legend")).toBeAttached({ timeout: 30_000 });
}

const box = (page: Page) => page.getByTestId("chat").locator("textarea");
const map = (page: Page) => page.getByTestId("map");
const fold = (page: Page) => page.getByTestId("map-fold");

/** The lines of the newest answer's text, and which of them a visitor can read: they are not
 * cut, nothing lies on them, and they end above the box. What is below the box shows through
 * the disclaimer there, which lets a press through and so is not found at a point. */
const lines = (page: Page) =>
  page.getByTestId("copilot-assistant-message").last().locator("p").first().evaluate((text) => {
    const range = document.createRange();
    range.selectNodeContents(text);
    const all = [...range.getClientRects()].filter((r) => r.width > 40);
    const clear = (x: number, y: number) => text.contains(document.elementFromPoint(x, y));
    const foot = document.querySelector('[data-testid="copilot-chat-input"]')!.getBoundingClientRect().top;
    const read = all.map((r) => r.bottom <= foot && [r.left + 4, r.left + r.width / 2, r.right - 4].every((x) => clear(x, r.top + 3) && clear(x, r.bottom - 3)));
    return { all: all.length, read };
  });

/** The lines that can be read somewhere on the way from the top of the chat to its end. */
async function readByScrolling(page: Page) {
  const seen = new Set<number>();
  const pane = page.getByTestId("copilot-assistant-message").last();
  for (let at = 0, end = 1; at <= end; at += 20) {
    end = await pane.evaluate((el, y) => {
      let up = el.parentElement!;
      while (getComputedStyle(up).overflowY !== "auto") up = up.parentElement!;
      up.scrollTop = y;
      return up.scrollHeight - up.clientHeight;
    }, at);
    (await lines(page)).read.forEach((is, n) => is && seen.add(n));
  }
  return seen.size;
}

const ANSWER = "Leeds is in Yorkshire, and it has many parks. ".repeat(12);

for (const [width, height, atOnce, large] of [
  [360, 640, 3],
  [375, 667, 3],
  [390, 664, 3],
  [412, 732, 3],
  [390, 844, 3],
  [320, 568, 3],
  // On its side
  [667, 375, 3],
  [740, 360, 2],
  // And wider than 768 px, as most phones are: there was no line at all (#568)
  [812, 375, 3],
  [844, 390, 3],
  [932, 430, 3],
  // The languages with the longest words, in larger letters
  [360, 640, 3, true],
  [320, 568, 0, true],
  [667, 375, 2, true],
  [844, 390, 3, true],
] as [number, number, number, boolean?][]) {
  test(`an answer can be read at ${width}×${height}, ${large ? "in large text" : "in every language"}`, async ({ page }) => {
    test.setTimeout(120_000);
    await page.setViewportSize({ width, height });
    if (large) await largeText(page);
    for (const locale of large ? ["cy", "gd"] : LOCALES) {
      await open(page, { locale });
      const runs = await replay(page, (n) => say(`${locale}${n}`, ANSWER));
      await send(box(page), "Is Leeds a good place to live with children?");
      await expect.poll(() => runs.length, { timeout: 15_000 }).toBe(1);
      await expect(page.getByTestId("copilot-assistant-message")).toContainText("Yorkshire", { timeout: 15_000 });
      // The question is brought to the top with a smooth scroll
      await page.waitForTimeout(600);
      const { all, read } = await lines(page);
      expect(all, `lines in ${locale}`).toBeGreaterThan(5);
      expect(read.filter(Boolean).length, `lines in view at once, ${locale}`).toBeGreaterThanOrEqual(atOnce);
      // CopilotKit's round arrow would lie on two of them
      await expect(page.getByTestId("copilot-scroll-to-bottom"), locale).toBeHidden();
      expect(await readByScrolling(page), `lines in view by scrolling, ${locale}`).toBe(all);
      // A new visit, without the conversation
      await page.goto("about:blank");
    }
  });
}

/** Whether something is on screen between the top of the chat and the box for the next question. */
const inReach = (page: Page, what: Locator) =>
  expect.poll(async () => {
    const [seen, row, foot] = [await what.boundingBox(), await fold(page).boundingBox(), await page.getByTestId("copilot-chat-input").boundingBox()];
    if (!seen || !foot) return "not there";
    return seen.y >= (row ? row.y + row.height : 0) && seen.y + seen.height <= foot.y ? "in reach" : `${seen.y} to ${seen.y + seen.height}, and the box is at ${foot.y}`;
  }, { timeout: 10_000 });

// The last is a window of 1280×800 at 200%
for (const [width, height] of [[390, 844], [375, 667], [667, 375], [640, 400]]) {
  test(`the name, the score and the band of an area are in view once it is asked for, at ${width}×${height}`, async ({ page }) => {
    test.setTimeout(120_000);
    await page.setViewportSize({ width, height });
    await largeText(page, 100);
    for (const locale of LOCALES) {
      // As the assistant has it for "Tell me about Headingley": a line more than for a small area
      const profile = page.waitForResponse((r) => r.url().includes(`/api/v1/areas/${NEIGHBOURHOOD}`) && r.ok());
      await open(page, { locale, path: hash({ s: NEIGHBOURHOOD }) });
      const card = await (await profile).text();
      await replay(page, () => [...toolCall("c", "get_area_profile", {}, card), ...say("a", ANSWER)]);
      await page.getByTestId("tab-assistant").click();
      await send(box(page), "What is it like here?");
      const area = page.getByTestId("chat").getByTestId("area-profile");
      await expect(area).toBeVisible({ timeout: 15_000 });
      await inReach(page, area.getByRole("heading").first()).toBe("in reach");
      await inReach(page, area.getByTestId("overall")).toBe("in reach");
      await inReach(page, area.getByTestId("band")).toBe("in reach");
      await page.goto("about:blank");
    }
  });
}

/** The two texts are the same in every language that the page has; the cards are few and short. */
const PLACES = JSON.stringify({
  category: "pharmacy", origin_label: "Tenby", origin: { lat: 51.67, lon: -4.7 }, max_km: 5, within: 2,
  pois: [120, 240].map((distance_m, i) => ({
    name: `Place ${i + 1}`, category: "pharmacy", point: { lat: 51.67, lon: -4.7 }, distance_m, detail: {}, source: "OpenStreetMap", licence: "ODbL",
  })),
});
const NOTE = { en, cy, gd, ga };

test("a short answer is all in view under the four cards of its reply", async ({ page }) => {
  test.setTimeout(120_000);
  await page.setViewportSize({ width: 390, height: 844 });
  // It takes two lines in the font of an Android phone, and the second was behind the box
  await largeText(page, 100);
  for (const locale of LOCALES) {
    await open(page, { locale });
    await replay(page, () => [
      ...toolCall("s", "search_place", { query: "Tenby" }, JSON.stringify([{ kind: "place", name: "Tenby" }])),
      ...["p", "q", "r", "t"].flatMap((id) => toolCall(id, "nearest_pois", {}, PLACES)),
      ...say("a", "Tenby has a pharmacy in the middle of the town."),
    ]);
    await send(box(page), "Tenby: GP, chemist, buses?");
    await inReach(page, page.getByText("in the middle of the town")).toBe("in reach");
    await page.goto("about:blank");
  }
});

test("that the assistant can be wrong is said once: under the box, or on a phone at the end of its answer", async ({ page }) => {
  for (const [width, height, locale] of [[390, 844, "en"], [390, 844, "gd"], [844, 390, "cy"], [1400, 900, "ga"]] as const) {
    await page.setViewportSize({ width, height });
    await open(page, { locale });
    await page.getByTestId("tab-assistant").click();
    const note = page.getByText(NOTE[locale].SidePanel.chatDisclaimer).filter({ visible: true });
    await expect(note).toHaveCount(1);
    await replay(page, () => say("a", "Leeds is in Yorkshire."));
    await send(box(page), "Where is Leeds?");
    const answer = page.getByTestId("copilot-assistant-message");
    await expect(answer).toContainText("Yorkshire", { timeout: 15_000 });
    await expect(note).toHaveCount(1);
    await expect(note).toBeInViewport({ ratio: 1 });
    const [said, input] = [(await note.boundingBox())!, (await page.getByTestId("copilot-chat-input").boundingBox())!];
    // The ring around the box, when it has the focus, is on the screen too
    expect(input.y + input.height).toBeLessThanOrEqual(height - 4);
    if (width === 1400) expect(said.y).toBeGreaterThan(input.y + input.height - 1);
    else expect(said.y + said.height).toBeLessThanOrEqual(input.y);
    await page.goto("about:blank");
  }
});

const LONG = "Where can we live with two children, near a good school and a park? ".repeat(59).slice(0, 4000);

for (const [width, height, large] of [[1400, 900], [390, 844], [375, 667], [360, 640], [320, 568], [667, 375], [640, 400], [360, 640, true]] as [number, number, boolean?][]) {
  test(`the answer to a long question begins in view, at ${width}×${height}${large ? ", in large text" : ""}`, async ({ page }) => {
    await page.setViewportSize({ width, height });
    await largeText(page, large ? 110 : 100);
    await open(page);
    await page.getByTestId("tab-assistant").click();
    await replay(page, (n) => say(`a${n}`, n > 1 ? "Yes." : ANSWER));
    await send(box(page), LONG);
    await expect(page.getByTestId("copilot-assistant-message")).toContainText("Yorkshire", { timeout: 15_000 });
    await expect.poll(async () => (await lines(page)).read[0], { timeout: 10_000 }).toBe(true);
    const asked = page.getByTestId("copilot-user-message").first();
    const less = (await asked.boundingBox())!.height;

    // All of it is there, for who asks for it
    const more = asked.getByRole("button", { name: en.SidePanel.showMore });
    await expect(more).toHaveAttribute("aria-expanded", "false");
    await more.click();
    await expect.poll(async () => (await asked.boundingBox())!.height).toBeGreaterThan(less * 3);
    const fewer = asked.getByRole("button", { name: en.SidePanel.showLess });
    await expect(fewer).toHaveAttribute("aria-expanded", "true");
    await fewer.press("Enter");
    await expect.poll(async () => (await asked.boundingBox())!.height).toBe(less);

    // One that fits is all on show, and has no button
    await send(box(page), "And in York?");
    await expect(page.getByTestId("copilot-user-message")).toHaveCount(2);
    await expect(page.getByTestId("copilot-user-message").last().getByRole("button", { name: en.SidePanel.showMore })).toHaveCount(0);
    // Gone before its place was taken, the chat has it there when it comes back
    await page.getByTestId("tab-weights").click();
    await page.waitForTimeout(500);
    await page.getByTestId("tab-assistant").click();
    await inReach(page, page.getByTestId("copilot-user-message").last().getByText("And in York?")).toBe("in reach");
  });
}

for (const [width, height] of [[1400, 900], [390, 844]]) {
  test(`a long question that is closed again is in view, at ${width}×${height}`, async ({ page }) => {
    await page.setViewportSize({ width, height });
    await open(page);
    await page.getByTestId("tab-assistant").click();
    // Its answer is longer than the panel, so that the end of the chat is far from the question
    await replay(page, () => say("a1", ANSWER.repeat(8)));
    await send(box(page), LONG);
    await expect(page.getByTestId("copilot-assistant-message")).toContainText("Yorkshire", { timeout: 15_000 });
    const asked = page.getByTestId("copilot-user-message");
    await asked.getByRole("button", { name: en.SidePanel.showMore }).click();
    await asked.getByRole("button", { name: en.SidePanel.showLess }).click();
    const more = asked.getByRole("button", { name: en.SidePanel.showMore });
    await expect(more).toBeFocused();
    await expect(more).toBeInViewport({ ratio: 1 });
    await expect(asked.getByText("Where can we live")).toBeInViewport();
  });
}

test("a web address in a question is shown whole on a phone", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await open(page);
  await page.getByTestId("tab-assistant").click();
  await replay(page, () => say("a1", ANSWER));
  await send(box(page), `Is this a good place? https://example.org/${"homes".repeat(30)}`);
  const text = page.getByTestId("copilot-user-message").getByText("Is this a good place?");
  await expect(text).toBeVisible();
  expect(await text.evaluate((e) => e.scrollWidth - e.clientWidth)).toBeLessThanOrEqual(1);
});

/** Whether the map is on show, and holds still over a place. */
const shows = (page: Page, at: [number, number]) =>
  page.evaluate((place) => {
    const m = (window as any).__map;
    return !m.isMoving() && m.getZoom() > 8 && m.getBounds().contains(place);
  }, at);

/** Whether the map, in sight or not, has come to rest and is near a place that is all on it. */
const hasAll = (page: Page, place: number[]) =>
  page.evaluate(([west, south, east, north]) => {
    const m = (window as any).__map;
    const on = m.getBounds();
    return !m.isMoving() && m.getZoom() > 6 && on.contains([west, south]) && on.contains([east, north]);
  }, place);

/** An answer that sends the map to Leeds, as a ranking or a card of an area does. */
const toLeeds = (state: { map: object }) => ({ type: "STATE_SNAPSHOT", snapshot: { ...state, map: { ...state.map, bbox: LEEDS } } });

test("the map comes back with one press, at the place that the answer sent it to", async ({ page }) => {
  await open(page);
  await page.evaluate(() => void ((window as any).__first = (window as any).__map));
  const moves = gate();
  await replay(page, async function* (n, { state }) {
    yield* say(`a${n}`, n > 1 ? ANSWER : "Leeds is in Yorkshire.");
    if (n > 1) return;
    await moves.passed;
    yield toLeeds(state);
  });
  await expect(fold(page)).toHaveCount(0);
  const title = page.getByRole("heading", { level: 1, name: en.Header.title });
  const titleHeight = async () => (await title.boundingBox())!.height;
  expect(await titleHeight()).toBeGreaterThan(15);
  await send(box(page), "Where is Leeds?");
  await expect(page.getByTestId("copilot-assistant-message")).toBeVisible({ timeout: 15_000 });
  await expect(map(page)).toBeHidden();
  // The title gives its row to the answer, and is still there for a screen reader
  expect(await titleHeight()).toBeLessThan(2);
  // Nor can its buttons be reached with the Tab key, or by a screen reader
  await expect(page.getByRole("button", { name: "Zoom in" })).toHaveCount(0);
  const show = page.getByRole("button", { name: en.SidePanel.showMap, expanded: false });
  await expect(show).toBeVisible();
  const status = page.getByRole("status").and(page.getByTestId("map-moved"));
  await expect(status).toHaveText("");
  moves.open();
  await expect(status).toHaveText(en.SidePanel.mapMoved);

  await show.focus();
  await page.keyboard.press("Enter");
  await expect(map(page)).toBeVisible();
  await expect(status).toHaveText("");
  const hide = page.getByRole("button", { name: en.SidePanel.hideMap, expanded: true });
  await expect(hide).toBeFocused();
  expect(await titleHeight()).toBeGreaterThan(15);
  await expect.poll(() => shows(page, HEADINGLEY)).toBe(true);
  // The same map: it has not been made again
  expect(await page.evaluate(() => (window as any).__first === (window as any).__map)).toBe(true);
  // At the height it has beside an empty chat, and with the answer's place all in it
  expect((await map(page).boundingBox())!.height).toBeCloseTo(0.45 * 664, -1);
  const [west, south, east, north] = await page.evaluate(() => (window as any).__map.getBounds().toArray().flat());
  expect([west < LEEDS[0], south < LEEDS[1], east > LEEDS[2], north > LEEDS[3]]).toEqual([true, true, true, true]);

  await hide.press("Enter");
  await expect(map(page)).toBeHidden();
  // What the visitor has seen is no news
  await expect(status).toHaveText("");
  // The map stays while it is asked for, and goes for the next answer, which has it to the top
  await fold(page).tap();
  await expect(map(page)).toBeVisible();
  await send(box(page), "And where is Yorkshire?");
  await expect(map(page)).toBeHidden({ timeout: 15_000 });
  const asked = page.getByTestId("copilot-user-message").last();
  await expect(asked).toContainText("And where");
  await expect(page.getByTestId("copilot-assistant-message").last()).toContainText("Yorkshire", { timeout: 15_000 });
  const row = (await fold(page).boundingBox())!;
  await expect.poll(async () => (await asked.getByText("And where").boundingBox())!.y - row.y - row.height).toBeLessThan(40);
  expect((await lines(page)).read.filter(Boolean).length).toBeGreaterThanOrEqual(3);

  // A new conversation has nothing to read yet
  await page.getByTestId("new-conversation").tap();
  await expect(map(page)).toBeVisible();
  await expect(fold(page)).toHaveCount(0);
  // The box would bring the keyboard up
  await expect(page.getByTestId("tab-assistant")).toBeFocused();
});

for (const [width, height, percent, locale] of [
  [360, 640],
  [375, 553],
  [320, 568],
  [667, 375],
  [740, 360],
  [812, 375],
  [932, 430],
  [360, 640, 110, "gd"],
  [320, 568, 110, "gd"],
  [667, 375, 110, "gd"],
  [844, 390, 110, "gd"],
  // There the tabs take three rows
  [320, 568, 130, "cy"],
  [320, 568, 130, "gd"],
  [360, 640, 150, "gd"],
] as [number, number, number?, string?][]) {
  test(`with the map brought back, the row above the chat can be pressed at ${width}×${height}${percent ? `, in ${locale} at ${percent}%` : ""}`, async ({ page }) => {
    await page.setViewportSize({ width, height });
    if (percent) await largeText(page, percent);
    await open(page, { locale });
    // Before the first question too
    await expectReachable(box(page));
    await box(page).click();
    const runs = await replay(page, (n) => say(`a${n}`, ANSWER));
    await send(box(page), "Is Leeds a good place to live with children?");
    await expect(page.getByTestId("copilot-assistant-message")).toContainText("Yorkshire", { timeout: 15_000 });
    await fold(page).tap();
    await expect(map(page)).toBeVisible();
    // Nothing is out of reach, and the box has no place in common with the row, however long the text in it
    const [again, pill] = [page.getByTestId("new-conversation"), page.getByTestId("copilot-chat-input")];
    await box(page).fill("Where can we live with two children, near a good school and a park? ".repeat(4));
    for (const control of [box(page), page.getByTestId("tab-weights"), fold(page), again]) await expectReachable(control);
    const [row, foot] = [(await fold(page).boundingBox())!, (await pill.boundingBox())!];
    expect(row.y + row.height).toBeLessThanOrEqual(foot.y);
    await fold(page).tap();
    await expect(map(page)).toBeHidden();
    await fold(page).tap();
    await expect(map(page)).toBeVisible();
    await expectReachable(again);
    await again.tap();
    await expect(page.getByTestId("copilot-user-message")).toHaveCount(0);
    expect(runs).toHaveLength(1);
  });
}

for (const percent of [100, 110]) {
  test(`with the map brought back on the smallest phone, the whole box is in view, in every language at ${percent}%`, async ({ page }) => {
    test.setTimeout(120_000);
    await page.setViewportSize({ width: 320, height: 568 });
    await largeText(page, percent);
    for (const locale of LOCALES) {
      await open(page, { locale });
      await replay(page, async function* (n, { state }) {
        yield* say(`${locale}${n}`, ANSWER);
        yield toLeeds(state);
      });
      await send(box(page), "Where is Leeds?");
      await expect(page.getByTestId("map-moved"), locale).not.toHaveText("", { timeout: 15_000 });
      await expect.poll(() => hasAll(page, LEEDS), { message: locale, timeout: 15_000 }).toBe(true);
      await fold(page).tap();
      await expect(map(page)).toBeVisible();
      await expect(page.getByTestId("copilot-chat-input"), locale).toBeInViewport({ ratio: 1 });
      // The map is lower for it, and still has all of the place that the answer sent it to
      expect((await map(page).boundingBox())!.height, locale).toBeGreaterThan(100);
      await expect.poll(() => hasAll(page, LEEDS), locale).toBe(true);
      await page.goto("about:blank");
    }
  });
}

for (const [width, height, percent, locale] of [[320, 568, 110, "gd"], [320, 568, 130, "gd"], [568, 320, 100, "en"]] as const) {
  const upright = height > width;
  test(`the map is ${upright ? "lower for the box of a conversation, and for nothing else," : "as high with a conversation as without"} at ${width}×${height}, in ${locale} at ${percent}%`, async ({ page }) => {
    await page.setViewportSize({ width, height });
    await largeText(page, percent);
    await open(page, { locale });
    const high = async () => (await map(page).boundingBox())!.height;
    const before = await high();
    await replay(page, (n) => say(`a${n}`, ANSWER));
    await send(box(page), "Where is Leeds?");
    await expect(page.getByTestId("copilot-assistant-message")).toContainText("Yorkshire", { timeout: 15_000 });
    await fold(page).tap();
    await expect(map(page)).toBeVisible();
    if (upright) {
      expect(await high()).toBeLessThan(before - 10);
      // They share what is left: where there is not enough for both, the box is not whole
      expect(await high()).toBeGreaterThan(before / 2);
    } else expect(await high()).toBeCloseTo(before, 0);
    await page.getByTestId("tab-weights").tap();
    await expect(page.getByTestId("weights")).toBeVisible();
    expect(await high()).toBeCloseTo(before, 0);
  });
}

/** A question with its answer on show, and the map folded away for it. */
async function talk(page: Page, options = {}) {
  await open(page, options);
  await send(box(page), "What are the best areas in Leeds?");
  await expect(page.getByTestId("ranked-list").first()).toBeVisible({ timeout: 30_000 });
  await expect(map(page)).toBeHidden();
}

for (const [width, height, percent] of [[568, 320], [640, 360], [667, 375], [740, 360], [667, 375, 110], [740, 360, 110]]) {
  test(`the open legend stays on the map at ${width}×${height}${percent ? `, in ${percent}% text` : ""}`, async ({ page }) => {
    await page.setViewportSize({ width, height });
    if (percent) await largeText(page, percent);
    await open(page);
    const [toggle, legend] = [page.getByTestId("legend-toggle"), page.getByTestId("legend")];
    // Folded below 640 pixels, and only once the page knows its width: so wait for the button
    if (width < 640) await toggle.tap();
    else await expect(toggle).toHaveCount(0);
    await expect(page.getByTestId("legend-body")).toBeVisible();
    const header = page.locator("main header");
    for (const link of await header.getByRole("link").all()) await expectReachable(link);
    await expectReachable(page.getByTestId("locale-toggle"));
    await expectReachable(header.getByTestId("search").locator("input"));
    const [on, of] = [(await legend.boundingBox())!, (await map(page).boundingBox())!];
    expect(on.y).toBeGreaterThanOrEqual(of.y);
    expect(on.y + on.height).toBeLessThanOrEqual(of.y + of.height);
    // Its last line can be scrolled to
    const last = legend.getByText(en.Legend.noData);
    await last.scrollIntoViewIfNeeded();
    const line = (await last.boundingBox())!;
    expect(line.y + line.height).toBeLessThanOrEqual(on.y + on.height);
  });
}

for (const [width, height] of [[667, 375], [844, 390]]) {
  test(`on a phone on its side the header goes with the map, and comes back with it, at ${width}×${height}`, async ({ page }) => {
    await page.setViewportSize({ width, height });
    await talk(page);
    await expect(page.locator("main header")).toBeHidden();
    await fold(page).tap();
    await expect(page.getByTestId("search").locator("input")).toBeInViewport();
    await expect(page.getByTestId("locale-toggle")).toBeInViewport();
    await fold(page).tap();
    await expect(page.locator("main header")).toBeHidden();
    await page.getByTestId("tab-weights").tap();
    await expect(page.locator("main header")).toBeVisible();
    await expect(map(page)).toBeVisible();
  });
}

test("on a wide phone on its side the map comes back beside the conversation, with the answer's place all in it", async ({ page }) => {
  await page.setViewportSize({ width: 844, height: 390 });
  // In Gaelic the header has two rows, and leaves the map the least room
  await open(page, { locale: "gd" });
  const panel = page.getByTestId("side-panel");
  const [before, beside] = [(await map(page).boundingBox())!, (await panel.boundingBox())!];
  expect(beside.x).toBeCloseTo(before.x + before.width);
  await page.evaluate(() => void ((window as any).__first = (window as any).__map));
  await replay(page, function* (n, { state }) {
    yield* say(`a${n}`, ANSWER);
    yield toLeeds(state);
  });
  await send(box(page), "Where is Leeds?");
  await expect(page.getByTestId("copilot-assistant-message")).toContainText("Yorkshire", { timeout: 15_000 });
  await expect(map(page)).toBeHidden();
  // The whole width is the conversation's
  expect((await panel.boundingBox())!.width).toBe(844);
  await expect(page.getByTestId("map-moved")).toHaveText(gd.SidePanel.mapMoved);
  await fold(page).tap();
  await expect(map(page)).toBeVisible();
  expect([await map(page).boundingBox(), await panel.boundingBox()]).toEqual([before, beside]);
  await expect.poll(() => shows(page, HEADINGLEY)).toBe(true);
  expect(await page.evaluate(() => (window as any).__first === (window as any).__map)).toBe(true);
  const [west, south, east, north] = await page.evaluate(() => (window as any).__map.getBounds().toArray().flat());
  expect([west < LEEDS[0], south < LEEDS[1], east > LEEDS[2], north > LEEDS[3]]).toEqual([true, true, true, true]);
});

for (const [width, height] of [[568, 320], [667, 375]]) {
  test(`on a small phone on its side the map comes back with the answer's place all in it, at ${width}×${height}`, async ({ page }) => {
    await page.setViewportSize({ width, height });
    await open(page);
    await replay(page, async function* (n, { state }) {
      yield* say(`a${n}`, ANSWER);
      yield toLeeds(state);
    });
    await send(box(page), "Where is Leeds?");
    await expect(page.getByTestId("map-moved")).not.toHaveText("", { timeout: 15_000 });
    await expect.poll(() => hasAll(page, LEEDS), { timeout: 15_000 }).toBe(true);
    await fold(page).tap();
    await expect(map(page)).toBeVisible();
    await expect.poll(() => hasAll(page, LEEDS)).toBe(true);
  });
}

test("another tab has the map, and the conversation has its room again after it", async ({ page }) => {
  await talk(page);
  await page.getByTestId("tab-weights").tap();
  await expect(map(page)).toBeVisible();
  await page.getByTestId("tab-assistant").tap();
  await expect(map(page)).toBeHidden();
});

test("what the visitor asks to see on the map brings it back", async ({ page }) => {
  await talk(page);
  const input = page.getByTestId("search").locator("input");
  const found = page.getByTestId("search").getByRole("option");
  // A council has no card of its own, so no tab opens for it
  await input.fill("Cardiff");
  await found.filter({ hasText: /council|unitary|authority/i }).first().click();
  await expect(map(page)).toBeVisible();
  await expect(page.getByTestId("tab-assistant")).toHaveAttribute("aria-selected", "true");
  await expect.poll(() => shows(page, [-3.18, 51.48])).toBe(true);
  // A row of the ranking
  await fold(page).tap();
  await expect(map(page)).toBeHidden();
  await page.getByTestId("ranked-list").getByRole("button").first().tap();
  await expect(map(page)).toBeVisible();
  await expect.poll(() => shows(page, HEADINGLEY)).toBe(false);
  // The search box again, for a small area: its card opens under the map
  await page.getByTestId("tab-assistant").tap();
  await fold(page).tap();
  await expect(map(page)).toBeHidden();
  await input.fill("LS6 3AA");
  await found.first().click();
  await expect(page.getByTestId("tab-area")).toHaveAttribute("aria-selected", "true");
  await expect(map(page)).toBeVisible();
});

test("a link followed in an open tab brings the map back, readable or not", async ({ page }) => {
  await talk(page);
  await page.evaluate((h) => void (location.hash = h), hash({ p: "family" }).slice(2));
  await expect(map(page)).toBeVisible();
  await expect(page.getByTestId("tab-assistant")).toHaveAttribute("aria-selected", "true");
  await fold(page).tap();
  await expect(map(page)).toBeHidden();
  await page.evaluate(() => void (location.hash = "%7B%22p"));
  await expect(page.getByTestId("link-unread")).toHaveText(en.Header.linkUnread);
  await expect(page.getByTestId("link-unread")).toBeVisible();
});

test("a link to an area opens on its card, with the map", async ({ page }) => {
  await open(page, { path: hash({ s: "E01011350" }) });
  await expect(page.getByTestId("tab-area")).toHaveAttribute("aria-selected", "true");
  await expect(map(page)).toBeVisible();
});

test("shapes refused behind a conversation are spoken of on the map, and not over the answer", async ({ page }) => {
  let refused = 0;
  await page.route("**/data/tiles/lsoa.pmtiles", (route) => {
    refused++;
    return route.fulfill({ status: 502 });
  });
  await talk(page);
  // The ranking has sent the map to where the small areas are drawn
  await expect.poll(() => refused, { timeout: 15_000 }).toBeGreaterThan(2);
  const message = page.getByTestId("load-failure");
  await expect(message).toBeAttached({ timeout: 15_000 });
  await expect(message).toBeHidden();
  await expect(page.getByTestId("ranked-list").first()).toBeVisible();
  await fold(page).tap();
  await expect(message).toBeVisible();
  await expect(page.getByRole("alert").filter({ hasText: en.Failure.noShapes })).toBeVisible();
  await message.getByRole("button", { name: en.Failure.retry }).click({ trial: true });
});

test("the map stays under the welcome card until that is closed", async ({ page }) => {
  await open(page, { welcomed: false });
  await replay(page, (n) => say(`a${n}`, ANSWER));
  await send(box(page), "Where is Leeds?");
  await expect(page.getByTestId("copilot-assistant-message")).toBeAttached({ timeout: 15_000 });
  await expect(page.getByTestId("onboarding")).toBeVisible();
  await page.getByTestId("onboarding").getByRole("button", { name: en.Onboarding.skip }).click();
  await expect(map(page)).toBeHidden();
});

test("the chat's box is one row on a phone, and grows with the text", async ({ page }) => {
  await open(page);
  // CopilotKit gives it a second row here, for the button alone, and our rule goes by its names
  const pill = page.getByTestId("copilot-chat-input");
  const height = async () => (await pill.boundingBox())!.height;
  await expect.poll(height).toBeLessThan(72);
  const [text, button] = [(await box(page).boundingBox())!, (await page.getByTestId("copilot-send-button").boundingBox())!];
  expect(button.x).toBeGreaterThanOrEqual(text.x + text.width - 1);
  await box(page).fill("Where can we live with two children, near a good school and a park, for less than £300,000?");
  await expect.poll(height).toBeGreaterThan(90);
  const foot = (await page.getByTestId("copilot-send-button").boundingBox())!;
  const whole = (await pill.boundingBox())!;
  expect(whole.y + whole.height - (foot.y + foot.height)).toBeLessThan(20);
});

test("the chat's box stays one row on the smallest phone in large text", async ({ page }) => {
  await page.setViewportSize({ width: 320, height: 568 });
  await largeText(page);
  for (const locale of LOCALES) {
    await open(page, { locale });
    await expect(box(page)).toBeVisible();
    await expect.poll(async () => (await page.getByTestId("copilot-chat-input").boundingBox())!.height, locale).toBeLessThan(80);
    await page.goto("about:blank");
  }
});

test.describe("in a narrow window, with a mouse", () => {
  test.use({ hasTouch: false });

  test("a question's copy button is at its side, and takes no room from the answer", async ({ page }) => {
    await page.setViewportSize({ width: 320, height: 568 });
    await open(page);
    await replay(page, (n) => say(`a${n}`, ANSWER));
    await send(box(page), "Is Leeds a good place to live with children, or is York a better one?");
    const [question, answer] = [page.getByTestId("copilot-user-message"), page.getByTestId("copilot-assistant-message")];
    await expect(answer).toContainText("Yorkshire", { timeout: 15_000 });
    const copy = question.getByTestId("copilot-user-copy-button");
    await expect(copy).toBeHidden();
    await question.hover();
    await expect(copy).toBeVisible();
    await copy.click({ trial: true });
    const [button, bubble] = [(await copy.boundingBox())!, (await question.locator("> div").first().boundingBox())!];
    expect(button.x).toBeGreaterThanOrEqual(0);
    expect(button.x + button.width).toBeLessThanOrEqual(bubble.x);
    expect((await answer.boundingBox())!.y - bubble.y - bubble.height).toBeLessThan(12);
  });
});

test.describe("with a keyboard on the screen", () => {
  test.use({ isMobile: true });

  for (const [width, height] of [[390, 664], [844, 390]]) {
    test(`a question that is sent lets go of the box, so that the keyboard goes, at ${width}×${height}`, async ({ page }) => {
      await page.setViewportSize({ width, height });
      await open(page);
      const runs = await replay(page, (n) => say(`a${n}`, ANSWER));
      // The first one is asked in the box of the empty chat, which goes away
      for (const [n, text] of ["Where is Leeds?", "And where is Yorkshire?"].entries()) {
        await box(page).tap();
        await expect(box(page)).toBeFocused();
        await send(box(page), text);
        await expect.poll(() => runs.length, { timeout: 15_000 }).toBe(n + 1);
        await expect(box(page)).not.toBeFocused();
      }
    });
  }
});

// A tablet and a low laptop window are no phones on their side
for (const [width, height] of [[768, 1024], [1024, 768], [1280, 600], [1400, 900]]) {
  test(`the map stays beside a conversation at ${width}×${height}`, async ({ page }) => {
    await page.setViewportSize({ width, height });
    await open(page);
    await send(box(page), "What are the best areas in Leeds?");
    await expect(page.getByTestId("ranked-list").first()).toBeAttached({ timeout: 30_000 });
    await expect(map(page)).toBeVisible();
    await expect(page.locator("main header")).toBeVisible();
    await expect(page.getByTestId("new-conversation")).toBeVisible();
    await expect(fold(page)).toBeHidden();
  });
}

const card = (page: Page) => page.getByTestId("onboarding");
const shade = (page: Page) => page.getByTestId("onboarding-shade");
const SKIP: Record<string, string> = { en: en.Onboarding.skip, cy: cy.Onboarding.skip, gd: gd.Onboarding.skip, ga: ga.Onboarding.skip };

for (const [width, height] of [
  [320, 568],
  [360, 640],
  [375, 667],
  [390, 664],
  [390, 844],
  [430, 932],
  // On its side
  [667, 375],
  [844, 390],
]) {
  test(`the welcome card is a sheet inside the screen at ${width}×${height}, in every language`, async ({ page }) => {
    await page.setViewportSize({ width, height });
    for (const locale of LOCALES) {
      await open(page, { locale, welcomed: false });
      const skip = card(page).getByRole("button", { name: SKIP[locale] });
      // The page behind it, and the tabs that the card used to cover, look out of use
      await expect(shade(page), locale).toBeVisible();
      // As it opens: the whole card, with its title and the way out of it
      await expect(card(page), locale).toBeInViewport({ ratio: 1 });
      await expect(card(page).getByRole("heading"), locale).toBeInViewport({ ratio: 1 });
      await expect(skip, locale).toBeInViewport({ ratio: 1 });
      expect(await page.evaluate(() => document.scrollingElement!.scrollHeight - innerHeight), locale).toBeLessThanOrEqual(0);
      const [first, all] = [card(page).getByTestId(/^persona-/), card(page).locator("button, textarea")];
      await expect(first, locale).toHaveCount(5);
      for (const control of await all.all()) {
        await control.scrollIntoViewIfNeeded();
        await expect(control, locale).toBeInViewport({ ratio: 0.95 });
        // Nothing lies on it
        expect(await control.evaluate((el) => {
          const r = el.getBoundingClientRect();
          return el.contains(document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2));
        }), locale).toBe(true);
      }
      await expect(skip, locale).toBeInViewport({ ratio: 1 });
      // A new visit
      await page.goto("about:blank");
    }
  });
}

test("a tap beside the welcome card changes nothing, and once it is closed the tabs are free", async ({ page }) => {
  await open(page, { welcomed: false });
  await expect(shade(page)).toBeVisible();
  const [weights, chat] = [page.getByTestId("tab-weights"), box(page)];
  // Where each of them can be seen beside the sheet, or under it
  for (const behind of [weights, chat, page.getByTestId("search").locator("input")]) {
    const { x, y, width, height } = (await behind.boundingBox())!;
    const on = await page.evaluate(([a, b]) => document.elementFromPoint(a, b)?.closest('[data-testid^="onboarding"]')?.tagName, [x + width / 2, y + height / 2]);
    expect(on).toBe("DIV");
  }
  await page.touchscreen.tap(4, 660);
  await page.touchscreen.tap(386, 4);
  await expect(card(page)).toBeVisible();
  await expect(page.getByTestId("tab-assistant")).toHaveAttribute("aria-selected", "true");
  expect(await page.evaluate(() => localStorage.getItem("lix.welcomed"))).toBeNull();
  await expect(card(page).getByTestId("persona-family")).toBeFocused();

  await card(page).getByRole("button", { name: en.Onboarding.skip }).tap();
  await expect(card(page)).toHaveCount(0);
  await expect(shade(page)).toHaveCount(0);
  await expect(page.getByTestId("search").locator("input")).toBeFocused();
  for (const tab of ["weights", "area", "shortlist", "assistant"]) {
    await page.getByTestId(`tab-${tab}`).tap();
    await expect(page.getByTestId(`tab-${tab}`)).toHaveAttribute("aria-selected", "true");
  }
});

for (const [width, height] of [[390, 664], [844, 390]]) {
  test(`a city of the demo closes the sheet that lies over the map, at ${width}×${height}`, async ({ page }) => {
    await page.setViewportSize({ width, height });
    await open(page, { welcomed: false });
    const city = card(page).getByTestId("demo-city-leeds");
    test.skip(!(await city.count()), "the full build has no cities on its card");
    await city.tap();
    await expect(card(page)).toHaveCount(0);
    await expect.poll(() => shows(page, HEADINGLEY)).toBe(true);
  });
}

test("on a larger page the welcome card lies on the map, however low the window is", async ({ page }) => {
  for (const height of [800, 520]) {
    await page.setViewportSize({ width: 1024, height });
    await open(page, { locale: "gd", welcomed: false });
    await expect(shade(page)).toBeHidden();
    const [on, within] = [(await card(page).boundingBox())!, (await map(page).boundingBox())!];
    expect(on.x + on.width).toBeLessThan(within.x + within.width);
    expect(on.y + on.height).toBeLessThanOrEqual(height);
    await page.getByTestId("tab-weights").click();
    await expect(page.getByTestId("tab-weights")).toHaveAttribute("aria-selected", "true");
    await expect(card(page)).toBeVisible();
    await page.goto("about:blank");
  }
});
