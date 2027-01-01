import { type Browser, type Page, expect, test } from "@playwright/test";
import cy from "../messages/cy.json" with { type: "json" };
import en from "../messages/en.json" with { type: "json" };

/** The address of the map, and the links made from it. Every case holds on the demo dataset,
 * which CI runs on, and on a full build. */

// Leeds 034A, in both
const LSOA = "E01011350";
// Headingley, in both
const OTHER = "E02002373";
const hash = (view: object) => `#${encodeURIComponent(JSON.stringify(view))}`;
const VIEW = { p: "family", w: { safety: 3 }, l: "theme:safety", s: LSOA, c: "nation" };

/** The view that the address holds; what cannot be read comes as text. */
const viewIn = (address: string) => {
  const text = decodeURIComponent(new URL(address).hash.slice(1));
  try {
    return JSON.parse(text);
  } catch {
    return text;
  }
};

/** A visitor of their own, whose clipboard keeps what is copied. */
async function visitor(browser: Browser, locale: string, storage: Record<string, string> = {}) {
  const context = await browser.newContext({ locale });
  await context.addInitScript((entries) => {
    localStorage.setItem("lix.welcomed", "1");
    for (const [k, v] of Object.entries(entries)) localStorage.setItem(k, v);
    Object.defineProperty(navigator, "clipboard", {
      value: { writeText: async (text: string) => void Object.assign(window, { copied: text }) },
    });
  }, storage);
  return context.newPage();
}

const drawn = (page: Page) => expect(page.getByTestId("legend")).toBeVisible({ timeout: 30_000 });
const status = (page: Page) => page.getByTestId("link-unread");

for (const [g, lang, browserLocale, stored] of [
  ["cy", "cy-GB", "en-GB", null],
  ["ga", "ga-IE", "en-GB", null],
  ["cy", "cy-GB", "en-GB", "gd"],
  ["gd", "gd-GB", "cy-GB", null],
] as const) {
  test(`a link made in ${g} opens in it: a browser in ${browserLocale}${stored ? `, ${stored} stored` : ""}`, async ({ browser }) => {
    const page = await visitor(browser, browserLocale, stored ? { "lix.locale": stored } : {});
    // Before the first paint too: the script in the head has the same rule
    await page.addInitScript(() =>
      document.addEventListener("DOMContentLoaded", () => Object.assign(window, { first: document.documentElement.lang })),
    );
    await page.goto(`/${hash({ p: "balanced", g })}`);
    await drawn(page);
    await expect(page.locator("html")).toHaveAttribute("lang", lang);
    expect(await page.evaluate(() => (window as unknown as { first: string }).first)).toBe(lang);
    await expect(page.getByTestId("locale-toggle")).toHaveValue(g);
    expect(viewIn(page.url())).toEqual({ p: "balanced", g });
    // The browser's own choice stands, for the next visit
    expect(await page.evaluate(() => localStorage.getItem("lix.locale"))).toBe(stored);
    // The visitor's choice still wins over the link's
    await page.getByTestId("locale-toggle").selectOption("en");
    await expect(page.locator("html")).toHaveAttribute("lang", "en-GB");
    await expect.poll(() => viewIn(page.url())).toEqual({ p: "balanced" });
    await page.context().close();
  });
}

test("a link in a language the page does not have opens in the browser's", async ({ browser }) => {
  const page = await visitor(browser, "cy-GB");
  await page.goto(`/${hash({ p: "balanced", g: "fr" })}`);
  await drawn(page);
  await expect(page.locator("html")).toHaveAttribute("lang", "cy-GB");
  await page.context().close();
});

test("the address holds the view again after a page of text, and a copied link is that view", async ({ browser }) => {
  const page = await visitor(browser, "en-GB");
  await page.goto(`/${hash(VIEW)}`);
  await drawn(page);
  const card = page.getByTestId("area-profile");
  await expect(card).toBeVisible({ timeout: 30_000 });
  for (const back of ["link", "browser"]) {
    await page.getByRole("link", { name: en.Header.howScoresWork }).click();
    await page.waitForURL(/\/methodology$/);
    if (back === "link") await page.getByRole("link", { name: en.Docs.backToMap }).click();
    else await page.goBack();
    await drawn(page);
    await expect.poll(() => viewIn(page.url()), back).toEqual(VIEW);
    if (!(await card.isVisible())) await page.getByTestId("tab-area").click();
    await card.getByRole("button", { name: en.Profile.copyLink }).click();
    const copied = await page.waitForFunction(() => (window as unknown as { copied?: string }).copied);
    expect(await copied.jsonValue()).toBe(page.url());
    await page.evaluate(() => void delete (window as unknown as { copied?: string }).copied);
    await page.waitForTimeout(2_100); // the button says "copied" for two seconds
  }
  await page.context().close();
});

test("a copied link is of the place that the neighbourhood was opened for", async ({ browser }) => {
  // By the neighbourhood's code alone the card leads to another small area (#661)
  const page = await visitor(browser, "en-GB");
  await page.goto("/");
  await drawn(page);
  await page.getByTestId("search").locator("input").fill("Kirkstall");
  await page.getByRole("option").filter({ hasText: "Suburb" }).filter({ hasText: /^Kirkstall/ }).first().click({ timeout: 30_000 });
  const way = page.locator("#panel-area").getByTestId("other-level");
  await expect(way).toContainText("the small area at the centre of Kirkstall", { timeout: 30_000 });
  const said = await way.innerText();
  await page.getByTestId("area-profile").getByRole("button", { name: en.Profile.copyLink }).click();
  const copied = await page.waitForFunction(() => (window as unknown as { copied?: string }).copied);
  const link = (await copied.jsonValue())!;
  expect(viewIn(link).o).toMatch(/^osgb/);
  const reader = await visitor(browser, "en-GB");
  await reader.goto(link);
  await expect(reader.locator("#panel-area").getByTestId("other-level")).toHaveText(said, { timeout: 60_000 });
  await reader.context().close();
  await page.context().close();
});

test("a link that comes just as the page writes its own view to the address is followed", async ({ browser }) => {
  // The browser tells the page of a link some milliseconds after the address has it. The page wrote
  // the view before over it in between, and stayed where it was (#674)
  const page = await visitor(browser, "en-GB");
  await page.goto(`/${hash(VIEW)}`);
  await drawn(page);
  const star = page.getByTestId("area-profile").getByRole("button", { name: en.Profile.addToShortlist });
  await expect(star).toBeVisible({ timeout: 30_000 });
  // Both in one task, so the page has written before the event can come
  await star.evaluate((button: HTMLElement, link) => {
    location.hash = link;
    button.click();
  }, hash({ p: "balanced", l: "theme:safety", s: OTHER }));
  await expect.poll(() => viewIn(page.url())).toEqual({ p: "balanced", l: "theme:safety", s: OTHER });
  await expect.poll(() => page.evaluate(() => localStorage.getItem("lix.shortlist"))).toContain(LSOA);
  // And what the visitor does next is in the address again
  await page.getByTestId("tab-weights").click();
  await expect(page.getByTestId("preset-select")).toHaveValue("balanced");
  await page.getByTestId("preset-select").selectOption("family");
  await expect.poll(() => viewIn(page.url())).toEqual({ p: "family", l: "theme:safety", s: OTHER });
  await page.context().close();
});

for (const moment of ["the page has read its address", "the page begins to listen"]) {
  test(`a link that comes just ${moment === "the page begins to listen" ? "before" : "after"} ${moment} is followed`, async ({ browser }) => {
    // Nobody heard of it, and Next.js wrote the address that it began with over it (#674)
    const page = await visitor(browser, "en-GB");
    await page.addInitScript(
      ([link, first]) => {
        let come = () => {
          come = () => {};
          location.hash = link;
        };
        // The saved profile is read right after the address; Next.js writes as the page is mounted
        const { getItem } = Storage.prototype;
        const { replaceState } = History.prototype;
        if (first) {
          Storage.prototype.getItem = function (key) {
            if (key === "lix.profile") come();
            return getItem.call(this, key);
          };
        } else {
          History.prototype.replaceState = function (...entry) {
            come();
            return replaceState.apply(this, entry);
          };
        }
      },
      [hash({ p: "balanced", l: "theme:safety", s: OTHER }), moment === "the page has read its address"] as const,
    );
    await page.goto(`/${hash(VIEW)}`);
    await drawn(page);
    await expect(page.getByTestId("area-profile")).toContainText("Headingley", { timeout: 30_000 });
    await expect.poll(() => viewIn(page.url())).toEqual({ p: "balanced", l: "theme:safety", s: OTHER });
    await page.getByTestId("tab-weights").click();
    await page.getByTestId("preset-select").selectOption("family");
    await expect.poll(() => viewIn(page.url())).toEqual({ p: "family", l: "theme:safety", s: OTHER });
    await page.context().close();
  });
}

test("of two links that come while the page starts the newer one is followed", async ({ browser }) => {
  // The older had been told of, and went over the newer, which had not (#681)
  const page = await visitor(browser, "en-GB");
  await page.addInitScript(
    ([older, newer]) => {
      // The saved profile is read right after the address, and the saved list as the page is mounted
      const links: Record<string, string> = { "lix.profile": older, "lix.shortlist": newer };
      const { getItem } = Storage.prototype;
      Storage.prototype.getItem = function (key) {
        const link = links[key];
        delete links[key];
        if (link) location.hash = link;
        return getItem.call(this, key);
      };
    },
    [hash({ p: "family", s: LSOA }), hash({ p: "balanced", l: "theme:safety", s: OTHER })] as const,
  );
  await page.goto("/");
  await drawn(page);
  await expect(page.getByTestId("area-profile")).toContainText("Headingley", { timeout: 30_000 });
  await expect.poll(() => viewIn(page.url())).toEqual({ p: "balanced", l: "theme:safety", s: OTHER });
  await page.context().close();
});

for (const step of ["Back", "Forward"] as const) {
  test(`${step} is not lost when the page writes its own view to the address`, async ({ browser }) => {
    // The browser changes the address, and tells of its text some milliseconds later. The page
    // wrote the view before over the step in between, and stayed where it was (#681)
    const page = await visitor(browser, "en-GB");
    await page.goto(`/${hash(VIEW)}`);
    await drawn(page);
    const other = { p: "balanced", l: "theme:safety", s: OTHER };
    await page.evaluate((link) => void (location.hash = link), hash(other));
    await expect(page.getByTestId("area-profile")).toContainText("Headingley", { timeout: 30_000 });
    if (step === "Forward") {
      await page.goBack();
      await expect.poll(() => viewIn(page.url())).toEqual(VIEW);
      await expect(page.getByTestId("area-profile")).toContainText("Chapel Allerton", { timeout: 30_000 });
    }
    // The press of a control that comes right after the step, and has the page write
    await page.getByTestId("analyst-toggle").evaluate((toggle: HTMLElement, by) => {
      window.addEventListener("popstate", () => toggle.click(), { once: true });
      history.go(by);
    }, step === "Back" ? -1 : 1);
    await expect(page.getByTestId("area-profile")).toContainText(step === "Back" ? "Chapel Allerton" : "Headingley", { timeout: 30_000 });
    await expect.poll(() => viewIn(page.url())).toEqual(step === "Back" ? VIEW : other);
    await expect(page.getByTestId("analyst-toggle")).toBeChecked();
    await page.context().close();
  });
}

test("the address follows the page in an entry that lost the notes of Next.js", async ({ browser }) => {
  // By that the page knows a new link, which it leaves alone until it is told of it. This one has
  // the address that the page wrote, and nobody will tell of it (#681)
  const page = await visitor(browser, "en-GB");
  await page.goto(`/${hash({ p: "balanced" })}`);
  await drawn(page);
  await page.getByTestId("tab-weights").click();
  // The browser's own function: Next.js puts its notes into what goes through `history`
  await page.evaluate(() => History.prototype.replaceState.call(history, null, "", location.href));
  expect(await page.evaluate(() => history.state)).toBeNull();
  await page.getByTestId("preset-select").selectOption("family");
  await expect.poll(() => viewIn(page.url())).toEqual({ p: "family" });
  await page.context().close();
});

for (const [what, view] of [["an area selected", VIEW], ["none selected", { p: "family", l: "theme:safety" }]] as const) {
  test(`the map and the tab are as they were left after a page of text, with ${what}`, async ({ page }) => {
    type Map = { jumpTo: (to: object) => void; isMoving: () => boolean; getCenter: () => { toArray: () => number[] }; getZoom: () => number };
    const map = <T>(look: (map: Map) => T) => page.evaluate(`(${look})(window.__map)`) as Promise<T>;
    const place = () => map((m) => [...m.getCenter().toArray(), m.getZoom()].map((n) => +n.toFixed(4)));
    await page.addInitScript(() => localStorage.setItem("lix.welcomed", "1"));
    await page.goto(`/${hash(view)}`);
    await drawn(page);
    if ("s" in view) await expect(page.getByTestId("area-profile")).toBeVisible({ timeout: 30_000 });
    // The flight to the area has begun, and ended
    if ("s" in view) await expect.poll(() => map((m) => m.getZoom()), { timeout: 20_000 }).toBeGreaterThan(10);
    await expect.poll(() => map((m) => m.isMoving())).toBe(false);
    await page.getByTestId("tab-weights").click();
    await map((m) => m.jumpTo({ center: [-3.2, 55.9], zoom: 8.5 }));
    const before = await place();
    for (const back of ["link", "browser"]) {
      await page.getByRole("link", { name: en.Header.howScoresWork }).click();
      await page.waitForURL(/\/methodology$/);
      await page.evaluate(() => delete (window as unknown as { __map?: unknown }).__map);
      if (back === "link") await page.getByRole("link", { name: en.Docs.backToMap }).click();
      else await page.goBack();
      await drawn(page);
      await page.waitForFunction(() => "__map" in window);
      // As the HTML standard has it on the way back, and no browser yet
      await page.evaluate(() => window.dispatchEvent(new HashChangeEvent("hashchange")));
      // Longer than a flight takes to begin
      await page.waitForTimeout(1_500);
      expect(await place(), back).toEqual(before);
      await expect(page.getByTestId("tab-weights"), back).toHaveAttribute("aria-selected", "true");
    }
  });
}

for (const [path, link] of [["methodology", en.Header.howScoresWork], ["about", en.Header.sources]]) {
  test(`Back and Forward go between the map and /${path}, and keep the view`, async ({ page }) => {
    type Map = { jumpTo: (to: object) => void; getCenter: () => { lng: number } };
    await page.addInitScript(() => localStorage.setItem("lix.welcomed", "1"));
    // A first visit: the page writes the view into the entry that Next.js keeps its own notes in
    await page.goto("/");
    await drawn(page);
    const [map, text] = [page.getByTestId("map"), page.locator(".doc").first()];
    for (const view of [{ p: "balanced" }, { p: "family" }]) {
      if (view.p === "family") {
        await page.getByTestId("tab-weights").click();
        await page.getByTestId("preset-select").selectOption("family");
        await page.evaluate(() => (window as unknown as { __map: Map }).__map.jumpTo({ center: [-3.2, 55.9], zoom: 8.5 }));
      }
      await expect.poll(() => viewIn(page.url())).toEqual(view);
      await page.getByRole("link", { name: link }).click();
      for (const _again of [1, 2]) {
        await page.waitForURL(new RegExp(`/${path}$`));
        await expect(text).toBeVisible({ timeout: 15_000 });
        await expect(map).toHaveCount(0);
        await page.goBack();
        await expect(map).toBeVisible({ timeout: 15_000 });
        await expect(text).toHaveCount(0);
        await expect.poll(() => viewIn(page.url())).toEqual(view);
        await page.goForward();
      }
      await expect(text).toBeVisible({ timeout: 15_000 });
      await page.goBack();
      await drawn(page);
    }
    await expect.poll(() => page.evaluate(() => (window as unknown as { __map: Map }).__map.getCenter().lng)).toBeCloseTo(-3.2, 2);
    await expect(page.getByTestId("tab-weights")).toHaveAttribute("aria-selected", "true");
  });
}

test("Back returns to the view of a link that was pasted into the open tab", async ({ page }) => {
  await page.addInitScript(() => localStorage.setItem("lix.welcomed", "1"));
  await page.goto("/");
  await drawn(page);
  const [map, text] = [page.getByTestId("map"), page.locator(".doc").first()];
  await page.evaluate((h) => void (window.location.hash = h), hash(VIEW));
  await expect(page.getByTestId("area-profile")).toBeVisible({ timeout: 30_000 });
  await page.getByRole("link", { name: en.Header.howScoresWork }).click();
  for (const _again of [1, 2]) {
    await expect(text).toBeVisible({ timeout: 15_000 });
    await page.goBack();
    await expect(map).toBeVisible({ timeout: 15_000 });
    await expect(text).toHaveCount(0);
    expect(viewIn(page.url())).toEqual(VIEW);
    await page.goForward();
  }
});

test("Back returns to a heading of a page of text that a link there led to", async ({ page }) => {
  await page.addInitScript(() => localStorage.setItem("lix.welcomed", "1"));
  await page.goto("/");
  await drawn(page);
  const [map, text] = [page.getByTestId("map"), page.locator(".doc").first()];
  await page.getByRole("link", { name: en.Header.howScoresWork }).click();
  const heading = page.locator('.doc a[href^="#"]').first();
  // Twice: the second time the address is the same
  for (const _again of [1, 2]) await heading.click();
  await expect(page).toHaveURL(/\/methodology#.+/);
  await page.getByRole("link", { name: en.Docs.backToMap }).click();
  await expect(map).toBeVisible({ timeout: 15_000 });
  for (const address of [/\/methodology#.+/, /\/methodology$/]) {
    await page.goBack();
    await expect(page).toHaveURL(address);
    await expect(text).toBeVisible({ timeout: 15_000 });
    await expect(map).toHaveCount(0);
  }
  await page.goBack();
  await expect(map).toBeVisible({ timeout: 15_000 });
  await expect(text).toHaveCount(0);
});

test("what is no view makes way for the view on show, and the page says so", async ({ browser }) => {
  const page = await visitor(browser, "en-GB");
  await page.goto(`/${hash(VIEW)}`);
  await drawn(page);
  await expect(page.getByTestId("area-profile")).toBeVisible({ timeout: 30_000 });
  const cut = hash({ ...VIEW, p: "retiree" }).slice(0, 40);
  for (const bad of ["#not json", "#[1,2]", cut, '#{"p":NaN}']) {
    await page.evaluate((h) => void (location.hash = h), bad);
    await expect(status(page), bad).toHaveText(en.Header.linkUnread);
    expect(viewIn(page.url()), bad).toEqual(VIEW);
    // Until the view changes
    await page.getByTestId("tab-weights").click();
    await page.getByTestId("weight-safety").fill("2");
    await expect(status(page)).toBeEmpty();
    await page.getByTestId("weight-safety").fill("3");
    await expect.poll(() => viewIn(page.url())).toEqual(VIEW);
  }
  // Nothing at all is no broken link: the address gets its view back without a word
  await page.evaluate(() => void (location.hash = ""));
  await expect.poll(() => viewIn(page.url())).toEqual(VIEW);
  await expect(status(page)).toBeEmpty();
  await page.context().close();
});

test("a link that was cut short in a message is told apart from one that opens the default map", async ({ browser }) => {
  // A saved shortlist and another language change the state right after the page opens
  const page = await visitor(browser, "cy-GB", {
    "lix.shortlist": JSON.stringify([{ code: LSOA, name: "Leeds 034A", note: null, centre: null }]),
  });
  await page.goto(`/${hash(VIEW).slice(0, 40)}`);
  await drawn(page);
  await expect(status(page)).toHaveText(cy.Header.linkUnread);
  expect(viewIn(page.url())).toEqual({ p: "balanced", g: "cy" });
  await page.goto("/about");
  await page.goto("/");
  await drawn(page);
  await expect(status(page)).toBeEmpty();
  await page.context().close();
});

test("a page of text keeps its own address: a heading's, or none", async ({ page }) => {
  for (const path of ["/methodology#6-nations", "/about", "/methodology/validation", "/nope"]) {
    await page.goto(path);
    await expect(page.getByRole("heading").first()).toBeVisible({ timeout: 30_000 });
    // As long as the page's first effects and the manifest take
    await page.waitForTimeout(2_000);
    expect(new URL(page.url()).pathname + new URL(page.url()).hash).toBe(path);
  }
});
