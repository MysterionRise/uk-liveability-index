import { type Locator, type Page, expect, test } from "@playwright/test";
import en from "../messages/en.json" with { type: "json" };
import gd from "../messages/gd.json" with { type: "json" };
import { gate } from "./replay";
import { send } from "./send";
import { largeText } from "./text";

/**
 * Lists that lead somewhere (#405): a row of a ranking, a neighbourhood in the search list and a
 * saved area each open a card of their own, and keep their own code. Every case holds on the
 * demo dataset, which CI runs on, and on a full build.
 */

const HEADINGLEY = "E02002373";
const LEEDS = "E08000035";
// Leeds 034A, a small area of Chapel Allerton
const LSOA = "E01011350";
const hash = (view: object) => `/#${encodeURIComponent(JSON.stringify(view))}`;
const say = (text: string, values: Record<string, string>) => text.replace(/\{(\w+)[^}]*\}/g, (_, key) => values[key] ?? "");

async function open(page: Page, { path = "/", saved = [] as object[], locale = "en" } = {}) {
  await page.addInitScript(
    ([l, list]) => {
      localStorage.setItem("lix.locale", l as string);
      localStorage.setItem("lix.welcomed", "1");
      if (!localStorage.getItem("lix.shortlist")) localStorage.setItem("lix.shortlist", JSON.stringify(list));
    },
    [locale, saved] as const,
  );
  await page.goto(path);
  await expect(page.getByTestId("legend")).toBeAttached({ timeout: 60_000 });
}

const ask = (page: Page, text: string) => send(page.getByTestId("chat").locator("textarea").first(), text);

/** The ranking of Leeds, and what its rows say. */
async function ranking(page: Page) {
  await ask(page, "What are the best areas in Leeds?");
  const list = page.getByTestId("ranked-list").last();
  await expect(list).toBeVisible({ timeout: 30_000 });
  return list.locator("li");
}

const nameOf = (row: Locator) => row.locator("button .font-medium").innerText();
const button = (within: Locator | Page, text: string, name: string) => within.getByRole("button", { name: say(text, { name }), exact: true });
const card = (page: Page) => page.locator("#panel-area").getByTestId("area-profile");
/** The area that the address holds as the open one. */
const opened = (page: Page) => page.evaluate(() => JSON.parse(decodeURIComponent(location.hash.slice(1) || "{}")).s);
const stored = (page: Page) => page.evaluate(() => JSON.parse(localStorage.getItem("lix.shortlist") ?? "[]"));
const outlined = (page: Page, tier: string) => page.evaluate((t) => JSON.stringify((window as any).__map.getFilter(`${t}-highlight`)), tier);
const numbers = async (page: Page) => (await page.getByTestId("map-number").allTextContents()).map(Number).sort((a, b) => a - b);
const saved = (page: Page) => page.getByTestId("shortlist").locator("li:not([data-removed])");

test("a row of a ranking opens the card of its own area, and not of one small area of it", async ({ page }) => {
  await open(page);
  const row = (await ranking(page)).nth(1);
  const name = await nameOf(row);
  const score = await row.locator(".text-base").innerText();
  const answer = page.waitForResponse((r) => /\/api\/v1\/areas\/E02/.test(r.url()) && r.ok());
  await button(row, en.Actions.openNamed, name).click();
  const profile = await (await answer).json();
  expect(profile.code).toMatch(/^E02/);
  await expect(page.getByTestId("tab-area")).toHaveAttribute("aria-selected", "true");
  // The button went out of sight with the chat
  await expect(page.getByTestId("tab-area")).toBeFocused();
  // The row's figure heads it, over the themes of all of the neighbourhood (#256)
  await expect(card(page).getByTestId("overall")).toHaveText(score);
  const themes = (await card(page).getByTestId("theme-bars").innerText()).replace(/\s+/g, " ");
  for (const { label, score: figure } of profile.themes) expect(themes).toContain(`${label} ${figure === null ? "–" : Math.round(figure)}`);
  await expect(card(page).getByTestId("resolved-from")).toHaveCount(0);
  // The row's own code is what the page holds and the map outlines
  await expect.poll(() => opened(page)).toBe(profile.code);
  await expect.poll(() => outlined(page, "msoa")).toContain(profile.code);
  expect(await outlined(page, "lsoa")).not.toContain(profile.lsoa21cd);
  // The card's own star keeps the neighbourhood too
  await card(page).getByRole("button", { name: en.Profile.addToShortlist }).click();
  expect((await stored(page)).map((i: { code: string }) => i.code)).toEqual([profile.code]);
  // The small area nearest its middle is one press away, with a card that says what it is a part of
  const part = profile.centre_part;
  const figure = (c: Locator) => c.getByTestId("overall");
  const other = card(page).getByTestId("other-level");
  await expect(other).toContainText(`${part.name}, the small area nearest its middle (scores ${part.overall.toFixed(0)})`);
  await other.click();
  await expect(card(page).getByTestId("resolved-from")).toHaveText(`This is one small area of ${name}, which scores ${score} as a whole.`, { timeout: 30_000 });
  await expect(card(page)).toContainText(part.name);
  await expect(figure(card(page))).toHaveText(part.overall.toFixed(0));
  await expect(page.getByTestId("tab-area")).toBeFocused();
  expect(await opened(page)).toBe(part.code);
  // And so is the way back
  await other.click();
  await expect(figure(card(page))).toHaveText(score, { timeout: 30_000 });
  await expect.poll(() => opened(page)).toBe(profile.code);
  // Among all small areas, the histogram marks the neighbourhood's figure
  await page.getByTestId("analyst-toggle").check();
  await page.getByTestId("tab-analyst").click();
  await expect(page.getByTestId("histogram")).toContainText(say(en.Histogram.selected, { value: String(Math.round(profile.overall)) }));
});

test("a place has one card: in the chat, in the Area tab, and for whoever gets the link", async ({ page }) => {
  // Kirkstall's centre is not in the small area in the middle of its neighbourhood. The page holds
  // the neighbourhood's code, and by that alone it named another one (#256)
  await open(page);
  await ask(page, "Tell me about Kirkstall");
  const chat = page.getByTestId("chat").getByTestId("area-profile").last();
  await expect(chat).toContainText("Kirkstall, Leeds", { timeout: 30_000 });
  const way = async (where: Locator) => where.getByTestId("other-level").innerText();
  const said = await way(chat);
  expect(said).toContain("the small area at the centre of Kirkstall (scores ");
  await page.getByTestId("tab-area").click();
  await expect(card(page).getByTestId("other-level")).toHaveText(said, { timeout: 30_000 });
  // There and back again
  await card(page).getByTestId("other-level").click();
  await expect(card(page).getByTestId("other-level")).toHaveText("See Kirkstall as a whole", { timeout: 30_000 });
  await card(page).getByTestId("other-level").click();
  await expect(card(page).getByTestId("other-level")).toHaveText(said, { timeout: 30_000 });
  // The address is the link
  const code = await opened(page);
  await expect.poll(() => page.url()).toContain("osgb");
  await page.reload();
  await expect(card(page).getByTestId("other-level")).toHaveText(said, { timeout: 60_000 });
  // By the neighbourhood's code it is another one, and the words are others
  await page.evaluate((h) => void (location.hash = h), hash({ s: code }).slice(2));
  await expect(card(page).getByTestId("other-level")).toContainText("the small area nearest its middle", { timeout: 30_000 });
  expect((await way(card(page))).split(",")[0]).not.toBe(said.split(",")[0]);
});

test("a place that is searched before the scores are there is opened as its neighbourhood too", async ({ page }) => {
  // It was opened as one small area, and stayed so (#653)
  let go = () => {};
  const held = new Promise<void>((resolve) => (go = resolve));
  await page.route("**/data/scores.parquet*", async (route) => {
    await held;
    await route.continue();
  });
  await page.addInitScript(() => localStorage.setItem("lix.welcomed", "1"));
  await page.goto("/");
  await page.getByTestId("search").locator("input").fill("Kirkstall");
  await page.getByRole("option").filter({ hasText: "Suburb" }).filter({ hasText: /^Kirkstall/ }).first().click({ timeout: 30_000 });
  await expect.poll(() => opened(page), { timeout: 15_000 }).toMatch(/^E02/);
  go();
  await expect(card(page).getByTestId("other-level")).toContainText("the small area at the centre of Kirkstall", { timeout: 60_000 });
});

test("Belfast from the search box has the city's own scores, and its copied link has them too", async ({ page }) => {
  // Its centre is in a small area that is its own neighbourhood: nothing stood beside the scores of that (#653)
  await open(page);
  await page.getByTestId("search").locator("input").fill("Belfast");
  await page.getByRole("option").filter({ hasText: /^Belfast/ }).filter({ hasText: "City" }).first().click({ timeout: 30_000 });
  await expect(card(page).getByTestId("resolved-from")).toContainText(/one small area of Belfast, which scores \d+ as a whole/, { timeout: 30_000 });
  const both = card(page).getByTestId("part-and-whole");
  await expect(both).toContainText("Whole: Belfast.");
  const said = await both.innerText();
  await expect.poll(() => page.url()).toContain("#");
  await page.goto("about:blank");
  await page.goBack();
  await expect.poll(() => both.innerText(), { timeout: 60_000 }).toBe(said);
});

test("the card of a city's centre has the city's own scores, and the chat's card leads to it", async ({ page }) => {
  // Leeds was a neighbourhood from the search box and the council in the chat (#653)
  await open(page);
  await page.getByTestId("search").locator("input").fill("Leeds");
  await page.getByRole("option").filter({ hasText: /^Leeds/ }).filter({ hasText: "City" }).first().click({ timeout: 30_000 });
  const line = card(page).getByTestId("resolved-from");
  await expect(line).toContainText(/The centre of Leeds is in this neighbourhood\. Leeds scores \d+ as a whole\./, { timeout: 30_000 });
  await expect(card(page).getByTestId("part-and-whole")).toContainText("the neighbourhood on this card. Whole: Leeds.");
  const code = await opened(page);
  const whole = (await line.innerText()).match(/scores (\d+) as a whole/)![1];
  await page.getByTestId("tab-assistant").click();
  await ask(page, "Tell me about Leeds");
  const chat = page.getByTestId("chat").getByTestId("area-profile").last();
  await expect(chat.getByTestId("resolved-from")).toContainText(`one small area of Leeds, which scores ${whole} as a whole`, { timeout: 30_000 });
  await chat.getByTestId("other-level").click();
  await expect.poll(() => opened(page), { timeout: 30_000 }).toBe(code);
});

test("an opened neighbourhood is still open after the assistant's next answer", async ({ page }) => {
  await open(page, { path: hash({ s: HEADINGLEY }) });
  await expect(card(page).getByTestId("other-level")).toContainText("the small area nearest its middle", { timeout: 30_000 });
  // A link to one takes the map there
  await expect.poll(() => page.evaluate(() => (window as any).__map.getZoom()), { timeout: 15_000 }).toBeGreaterThan(10);
  await page.getByTestId("tab-assistant").click();
  await ranking(page);
  await expect.poll(async () => (await numbers(page)).length).toBeGreaterThan(1);
  await page.getByTestId("tab-area").click();
  await expect(card(page).getByTestId("other-level")).toContainText("the small area nearest its middle", { timeout: 30_000 });
  expect(await opened(page)).toBe(HEADINGLEY);
});

test("an area opened since does not make way for the one that was to be shown on the map", async ({ page }) => {
  // A council's card is of one small area of it, and its button shows the council
  await open(page, { path: hash({ s: LEEDS }) });
  await expect(card(page).getByTestId("resolved-from")).toContainText("one small area of Leeds", { timeout: 30_000 });
  await expect.poll(() => page.evaluate(() => (window as any).__map.getZoom()), { timeout: 15_000 }).toBeGreaterThan(8);
  // Where it lies is asked for on the press, and the answer is slow
  const late = gate();
  let asked = 0;
  await page.route(new RegExp(`q=${LEEDS}`), async (route) => {
    asked++;
    await late.passed;
    await route.continue();
  });
  await card(page).getByRole("button", { name: en.Profile.showOnMap }).click();
  await expect.poll(() => asked).toBe(1);
  await page.evaluate((h) => void (location.hash = h), hash({ s: LSOA }).slice(2));
  await expect(card(page)).toContainText("Leeds 034A", { timeout: 15_000 });
  const answer = page.waitForResponse((r) => r.url().includes(`q=${LEEDS}`));
  late.open();
  await (await answer).finished();
  await page.waitForTimeout(500);
  expect(await opened(page)).toBe(LSOA);
  await expect(card(page)).toContainText("Leeds 034A");
});

test("the outlines on the map have the numbers of the rows", async ({ page }) => {
  await open(page);
  const rows = await ranking(page);
  const all = Array.from({ length: await rows.count() }, (_, i) => i + 1);
  await expect.poll(() => numbers(page), { timeout: 15_000 }).toEqual(all);
  // A row that is shown on the map leaves the rest of the list outlined, and is under its number
  await rows.nth(2).getByRole("button").first().click();
  const off = () =>
    page.evaluate(() => {
      const [map, number] = [...document.querySelectorAll('[data-testid="map"], [data-testid="map-number"]')]
        .filter((el) => el.matches('[data-testid="map"]') || el.textContent === "3")
        .map((el) => el.getBoundingClientRect());
      return Math.hypot(number.x + number.width / 2 - map.x - map.width / 2, number.y + number.height / 2 - map.y - map.height / 2);
    });
  await expect.poll(off, { timeout: 15_000 }).toBeLessThan(5);
  expect(await numbers(page)).toEqual(all);
  // A number does not take the press from the area under it
  await page.getByTestId("tab-weights").click();
  const box = (await page.getByTestId("map").boundingBox())!;
  await page.mouse.click(box.x + box.width / 2, box.y + box.height / 2);
  await expect(card(page)).toBeVisible({ timeout: 30_000 });
  // The areas of a comparison are not in an order
  await page.getByTestId("tab-assistant").click();
  await ask(page, "Compare Headingley and Chapel Allerton");
  await expect(page.getByTestId("comparison")).toBeVisible({ timeout: 30_000 });
  await expect.poll(() => numbers(page)).toEqual([]);
});

test("a saved row has its score, price and level in the Shortlist, and its own code", async ({ page }) => {
  await open(page);
  const row = (await ranking(page)).first();
  const name = await nameOf(row);
  const score = await row.locator(".text-base").innerText();
  const price = (await row.innerText()).match(/typical price £[\d,]+/)![0];
  const save = button(row, en.Actions.saveNamed, name);
  await save.click();
  const kept = button(row, en.Actions.savedNamed, name);
  await expect(kept).toHaveText(en.Actions.saved);
  const [{ code }] = await stored(page);
  expect(code).toMatch(/^E02/);
  // It takes the area out again
  await kept.click();
  await expect(save).toHaveText(en.Actions.save);
  expect(await stored(page)).toEqual([]);
  await save.click();

  await page.getByTestId("tab-shortlist").click();
  const line = saved(page);
  await expect(line).toHaveCount(1);
  await expect(line).toContainText(`${name}, Leeds`);
  await expect(line.getByTestId("saved-score").locator("[aria-hidden]")).toHaveText(score);
  await expect(line.getByTestId("saved-facts")).toContainText("neighbourhood");
  await expect(line.getByTestId("saved-facts")).toContainText(price);
  // Pressed, it opens as the row does
  await line.getByRole("button").first().click();
  await expect(card(page)).toContainText(`${name}, Leeds`, { timeout: 30_000 });
  await expect(card(page).getByTestId("overall")).toHaveText(score);
  expect(await opened(page)).toBe(code);
});

test("the Shortlist's scores are those of the weights on the page", async ({ page }) => {
  // A small area, a neighbourhood whose name lacks the council, and one that the build has not
  const list = [
    { code: LSOA, name: "Chapel Allerton North, Leeds", centre: { lat: 53.83, lon: -1.54 } },
    { code: HEADINGLEY, name: "Headingley", centre: { lat: 53.82, lon: -1.58 } },
    { code: "E01099999", name: "Gone, Leeds", centre: { lat: 53.83, lon: -1.54 } },
  ];
  // The figures of the API under the same weights
  const weights = { safety: 3, transport: 0 };
  const figures = async (view: object) => {
    const [small, large] = [LSOA, HEADINGLEY].map((code) => page.waitForResponse((r) => r.url().includes(`/api/v1/areas/${code}`) && r.ok()));
    await page.goto("about:blank");
    await open(page, { path: hash(view), saved: list });
    await page.getByTestId("tab-shortlist").click();
    const [s, l] = [await (await small).json(), await (await large).json()];
    return { small: s, large: l };
  };
  await figures({ p: "balanced" });
  const scores = () => saved(page).getByTestId("saved-score").locator("[aria-hidden]").allTextContents();
  const api = async (theme_weights: object) => {
    const url = (code: string) => `${apiUrl}/api/v1/areas/${code}?preset=balanced&theme_weights=${encodeURIComponent(JSON.stringify(theme_weights))}`;
    const [s, l] = await Promise.all([LSOA, HEADINGLEY].map(async (code) => (await page.request.get(url(code))).json()));
    return [s.overall.toFixed(0), l.overall.toFixed(0)];
  };
  const apiUrl = await page.evaluate(() => performance.getEntriesByType("resource").map((e) => e.name).find((n) => n.includes("/api/v1/areas/"))!.split("/api/v1/")[0]);
  const before = await api({});
  await expect.poll(scores).toEqual(before);
  await expect(page.getByTestId("shortlist-weighting")).toHaveText(say(en.Comparison.subtitle, { preset: "Balanced" }));
  // The council stands where the name lacks it, and the word for the size of each
  await expect(saved(page).nth(0).getByTestId("saved-facts")).toHaveText(/^small areatypical price £[\d,]+$/);
  await expect(saved(page).nth(1).getByTestId("saved-facts")).toHaveText(/^neighbourhoodLeedstypical price £[\d,]+$/);
  // An area that the build does not have is a name alone
  await expect(saved(page).nth(2)).toHaveText(`Gone, Leeds${en.Shortlist.remove}`);

  await page.evaluate((h) => void (location.hash = h), hash({ p: "balanced", w: weights }).slice(2));
  const after = await api(weights);
  expect(after).not.toEqual(before);
  await expect.poll(scores).toEqual(after);
  await expect(page.getByTestId("shortlist-weighting")).toContainText(en.Weights.adjusted);
});

const THREE = [
  { code: LSOA, name: "First, Leeds", centre: { lat: 53.83, lon: -1.54 } },
  { code: "E01011351", name: "Second, Leeds", centre: { lat: 53.83, lon: -1.54 } },
  { code: "E01011352", name: "Third, Leeds", centre: { lat: 53.83, lon: -1.54 } },
];
const names = (page: Page) => page.getByTestId("shortlist").locator("li .font-medium").allTextContents();

test("a removed area can be put back where it was", async ({ page }) => {
  await open(page, { saved: THREE });
  await page.getByTestId("tab-shortlist").click();
  const list = page.getByTestId("shortlist").locator("li");
  const remove = (name: string) => list.filter({ hasText: name }).getByRole("button", { name: en.Shortlist.remove });
  await remove("First").click();
  await expect(list.nth(0)).toHaveText(`First, Leeds${en.Shortlist.removed} ·${en.Shortlist.undo}`);
  await expect(page.locator("#panel-shortlist").getByRole("status")).toHaveText("Removed: First, Leeds");
  expect((await stored(page)).length).toBe(2);
  // Two at once, and put back in the order they went
  await remove("Second").click();
  expect(await names(page)).toEqual(["Third, Leeds"]);
  await button(page, en.Shortlist.undoNamed, "First, Leeds").focus();
  await page.keyboard.press("Enter");
  // The button is gone: its area has the focus
  await expect(list.nth(0).getByRole("button").first()).toBeFocused();
  await button(page, en.Shortlist.undoNamed, "Second, Leeds").click();
  await expect.poll(() => names(page)).toEqual(THREE.map((i) => i.name));
  expect((await stored(page)).map((i: { name: string }) => i.name)).toEqual(THREE.map((i) => i.name));
});

test("a screen reader is told of what was removed, until it is back", async ({ page }) => {
  await open(page, { saved: [...THREE.slice(0, 2), { code: HEADINGLEY, name: "Headingley, Leeds", centre: { lat: 53.82, lon: -1.58 } }] });
  await page.getByTestId("tab-shortlist").click();
  const list = page.getByTestId("shortlist").locator("li");
  const remove = (name: string) => list.filter({ hasText: name }).getByRole("button", { name: en.Shortlist.remove }).click();
  const told = page.locator("#panel-shortlist").getByRole("status");
  // The line goes by itself after eight seconds, so it has to be gone before that
  const goesAtOnce = { timeout: 5_000 };
  await remove("First");
  await remove("Second");
  await expect(told).toHaveText("Removed: Second, Leeds");
  // Not of the first one again, which is what it said
  await button(page, en.Shortlist.undoNamed, "Second, Leeds").click();
  await expect(saved(page)).toHaveCount(2);
  await expect(told).toHaveText("", goesAtOnce);
  // And saved again from the search list
  await remove("Headingley");
  await expect(told).toHaveText("Removed: Headingley, Leeds");
  const search = page.getByTestId("search");
  await search.locator("input").fill("Headingley");
  await button(search, en.Actions.saveNamed, "Headingley").click({ timeout: 15_000 });
  await expect(list.filter({ hasText: "Headingley" }).getByRole("button", { name: en.Shortlist.remove })).toHaveCount(1);
  await expect(told).toHaveText("", goesAtOnce);
});

test("the line of a removed area keeps its place when an earlier line goes", async ({ page }) => {
  await open(page, { saved: THREE });
  await page.getByTestId("tab-shortlist").click();
  const list = page.getByTestId("shortlist").locator("li");
  const remove = (name: string) => list.filter({ hasText: name }).getByRole("button", { name: en.Shortlist.remove }).click();
  await remove("First");
  await page.waitForTimeout(4_000);
  await remove("Second");
  await expect(list).toHaveText([/^First, .*Undo$/, /^Second, .*Undo$/, /^Third/]);
  await expect(list).toHaveText([/^Second, .*Undo$/, /^Third/], { timeout: 7_000 });
});

test("the line of a removed area goes after eight seconds, and gives its focus on", async ({ page }) => {
  await open(page, { saved: THREE.slice(0, 2) });
  await page.getByTestId("tab-shortlist").click();
  const list = page.getByTestId("shortlist").locator("li");
  await list.nth(0).getByRole("button", { name: en.Shortlist.remove }).click();
  const at = Date.now();
  await button(page, en.Shortlist.undoNamed, "First, Leeds").focus();
  await expect(list).toHaveCount(1, { timeout: 12_000 });
  expect(Date.now() - at).toBeGreaterThan(7_000);
  await expect(list.getByRole("button").first()).toBeFocused();
  // The last one's line stands in an empty list, and then the list says that it is empty
  await list.getByRole("button", { name: en.Shortlist.remove }).click();
  await expect(list).toHaveText(`Second, Leeds${en.Shortlist.removed} ·${en.Shortlist.undo}`);
  await button(page, en.Shortlist.undoNamed, "Second, Leeds").focus();
  await expect(page.locator("#panel-shortlist")).toHaveText(en.Shortlist.empty, { timeout: 12_000 });
  await expect(page.getByTestId("tab-shortlist")).toBeFocused();
});

test("a neighbourhood in the search list can be opened and saved", async ({ page }) => {
  await open(page);
  const input = page.getByTestId("search").locator("input");
  await input.fill("Headingley");
  const option = page.getByRole("option").filter({ hasText: /^Headingley/ }).filter({ hasText: "Neighbourhood" });
  await expect(option).toHaveCount(1, { timeout: 15_000 });
  const search = page.getByTestId("search");
  // An option can hold no button: they lie on its row
  await expect(page.getByRole("listbox").getByRole("button")).toHaveCount(0);
  const [row, save] = [(await option.boundingBox())!, (await button(search, en.Actions.saveNamed, "Headingley").boundingBox())!];
  expect(save.y).toBeGreaterThanOrEqual(row.y);
  expect(save.y + save.height).toBeLessThanOrEqual(row.y + row.height + 0.5);
  // Saving leaves the list open, to save another
  await button(search, en.Actions.saveNamed, "Headingley").click();
  await expect(button(search, en.Actions.savedNamed, "Headingley")).toBeVisible();
  await page.waitForTimeout(300);
  await expect(option).toBeVisible();
  expect((await stored(page)).map(({ code, name }: { code: string; name: string }) => [code, name])).toEqual([[HEADINGLEY, "Headingley, Leeds"]]);
  // From the keyboard: Tab goes to the list's buttons, and Escape back to the box
  await input.focus();
  await page.keyboard.press("Tab");
  await expect(button(search, en.Actions.openNamed, "Headingley")).toBeFocused();
  await page.waitForTimeout(300);
  await expect(option).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(page.getByRole("listbox")).toBeHidden();
  await expect(input).toBeFocused();
  // The button opens the card, as a press on the row does
  await input.press("End");
  await input.pressSequentially(" ");
  await expect(option).toBeVisible({ timeout: 15_000 });
  await button(search, en.Actions.openNamed, "Headingley").focus();
  await page.keyboard.press("Enter");
  await expect(card(page).getByTestId("other-level")).toContainText("the small area nearest its middle", { timeout: 30_000 });
  await expect(page.getByTestId("tab-area")).toBeFocused();
  expect(await opened(page)).toBe(HEADINGLEY);
  await input.fill("Chapel Allerton");
  await page.getByRole("option").filter({ hasText: "Neighbourhood" }).first().click({ timeout: 15_000 });
  await expect(card(page).getByTestId("other-level")).toContainText("the small area nearest its middle", { timeout: 30_000 });
  expect(await opened(page)).toMatch(/^E02/);
});

test.describe("on a phone", () => {
  test.use({ hasTouch: true, isMobile: true, viewport: { width: 320, height: 1400 } });

  /** No word of these is cut, and none is outside the box they are in. */
  const whole = (within: Locator) =>
    within.evaluateAll((boxes) =>
      boxes.flatMap((box) => {
        const { left, right } = box.getBoundingClientRect();
        return [...box.querySelectorAll("*")]
          .filter((el) => !el.closest(".sr-only") && !el.closest("[aria-hidden]"))
          .filter((el) => {
            const at = el.getBoundingClientRect();
            const cut = getComputedStyle(el).overflow !== "visible" && (el.scrollWidth > el.clientWidth + 1 || el.scrollHeight > el.clientHeight + 1);
            return cut || at.left < left - 1 || at.right > right + 1;
          })
          .map((el) => el.outerHTML.slice(0, 200));
      }),
    );
  const sizes = (buttons: Locator) =>
    buttons.evaluateAll((all) => all.map((el) => el.getBoundingClientRect()).map(({ width, height }) => Math.min(width, height)));

  for (const large of [false, true]) {
    test(`the buttons are large enough and the rows can be read in Gaelic${large ? ", in larger text" : ""}`, async ({ page }) => {
      if (large) await largeText(page);
      await open(page, { locale: "gd" });
      const rows = await ranking(page);
      const name = await nameOf(rows.first());
      const save = button(rows.first(), gd.Actions.saveNamed, name);
      const kept = button(rows.first(), gd.Actions.savedNamed, name);
      const at = (await save.boundingBox())!;
      await save.tap();
      await expect(kept).toBeVisible();
      // The word is longer now, and the button is where the finger is
      const now = (await kept.boundingBox())!;
      expect([now.y, now.x + now.width]).toEqual([at.y, at.x + at.width]);
      expect(await whole(rows)).toEqual([]);
      expect(Math.min(...(await sizes(page.getByTestId("ranked-list").getByTestId("area-actions").getByRole("button"))))).toBeGreaterThanOrEqual(44);
      await page.getByTestId("tab-shortlist").tap();
      await expect(saved(page).getByTestId("saved-facts")).toContainText("£", { timeout: 15_000 });
      expect(await whole(saved(page))).toEqual([]);
      const remove = saved(page).getByRole("button", { name: gd.Shortlist.remove });
      expect(Math.min(...(await sizes(remove)))).toBeGreaterThanOrEqual(44);
      await remove.tap();
      const undo = page.getByTestId("shortlist").getByRole("button");
      expect(Math.min(...(await sizes(undo)))).toBeGreaterThanOrEqual(44);
      await undo.tap();
      await expect(saved(page)).toHaveCount(1);
      // The search list, whose rows have less room
      await page.getByTestId("search").locator("input").fill("Headingley");
      const found = page.getByTestId("search").getByTestId("area-actions");
      await expect(found.first()).toBeVisible({ timeout: 15_000 });
      expect(Math.min(...(await sizes(found.getByRole("button"))))).toBeGreaterThanOrEqual(44);
      await button(page.getByTestId("search"), gd.Actions.openNamed, "Headingley").tap();
      const other = card(page).getByTestId("other-level");
      await expect(other).toBeVisible({ timeout: 30_000 });
      expect(Math.min(...(await sizes(other)))).toBeGreaterThanOrEqual(44);
      expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(320);
    });
  }
});
