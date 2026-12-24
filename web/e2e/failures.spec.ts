import { type Page, type Route, expect, test } from "@playwright/test";
import en from "../messages/en.json" with { type: "json" };

/**
 * One failed request does not end the visit (v0.7.4). Every case holds on the demo dataset,
 * which CI runs on, and on a full build.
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

/** A catalogue's sentence up to its first blank, which is what the page says before a detail. */
const start = (text: string) => text.split("{")[0].trim();

const ROUTES: Record<string, { url: string; act: (page: Page) => Promise<void>; says: string }> = {
  search: {
    url: "**/api/v1/search?**",
    act: (page) => page.getByTestId("search").locator("input").fill("Leeds"),
    says: en.Search.unavailable,
  },
  "the Area card": {
    url: "**/api/v1/areas/**",
    act: (page) => page.evaluate((view) => void (location.hash = view), hash({ s: LSOA }).slice(1)),
    says: start(en.AreaPanel.error),
  },
  "the comparison": {
    url: "**/api/v1/compare?**",
    act: async (page) => {
      await page.getByTestId("tab-shortlist").click();
      await page.getByTestId("compare-shortlist").click();
    },
    says: start(en.Shortlist.compareError),
  },
  "the Analyst's SQL": {
    url: "**/api/v1/sql",
    act: async (page) => {
      await page.getByTestId("analyst-toggle").check();
      await page.getByTestId("tab-analyst").click();
      await page.getByRole("button", { name: en.Analyst.run }).click();
    },
    says: "HTTP",
  },
  "the profile box": {
    url: "**/api/v1/profile",
    act: async (page) => {
      await page.getByTestId("tab-weights").click();
      await page.getByTestId("profile-box").getByTestId("profile-input").fill("We have two small children");
      await page.getByTestId("profile-build").click();
    },
    says: start(en.Weights.profileError),
  },
};

for (const [name, { url, act, says }] of Object.entries(ROUTES)) {
  test(`a reply that cannot be read is an error of ${name} alone, as a refused one is`, async ({ page }) => {
    await page.addInitScript((codes) => {
      if (!localStorage.getItem("lix.shortlist")) {
        localStorage.setItem("lix.shortlist", JSON.stringify(codes.map((code) => ({ code, name: code, note: null, centre: null }))));
      }
    }, [LSOA, "E01011351"]);
    // The real reply, cut at half: the status is still 200. It took the whole page with it (#365)
    const cut = async (route: Route) => {
      const reply = await route.fetch();
      const body = await reply.text();
      await route.fulfill({ response: reply, body: body.slice(0, body.length / 2) });
    };
    for (const spoil of [cut, (route: Route) => route.fulfill({ status: 502, body: "<h1>Bad gateway</h1>" })]) {
      await open(page);
      await page.route(url, spoil);
      await act(page);
      await expect(page.getByText(says).first()).toBeVisible({ timeout: 15_000 });
      await expect(page.getByTestId("tab-assistant")).toBeVisible();
      await expect(page.getByTestId("legend")).toBeVisible();
      await page.unroute(url);
    }
    // Nothing of it was kept
    expect(await page.evaluate(() => localStorage.getItem("lix.profile"))).toBeNull();
  });
}

const MANIFEST = "**/data/manifest.json*";
const SCORES = "**/data/scores.parquet*";

/** Refuses a file of the pack `times` times (for good by default), and counts. */
async function refuse(page: Page, url: string, status = 502, times = Infinity) {
  const seen = { refused: 0 };
  await page.route(url, async (route) => {
    if (seen.refused >= times) return route.continue();
    seen.refused++;
    await route.fulfill({ status, body: "<h1>Bad gateway</h1>" });
  });
  return seen;
}

/** The welcome card is not what these are about. */
const welcomed = (page: Page) => page.addInitScript(() => localStorage.setItem("lix.welcomed", "1"));

test("a manifest refused once is asked for again, and the map comes without a word", async ({ page }) => {
  await welcomed(page);
  // In development React runs an effect twice, and the first ask is dropped: refuse two
  const seen = await refuse(page, MANIFEST, 502, 2);
  await page.goto("/");
  await expect(page.getByTestId("legend")).toBeVisible({ timeout: 30_000 });
  await expect(page.getByTestId("load-failure")).toHaveCount(0);
  expect(seen.refused).toBe(2);
});

test("a map that is drawn outlives a manifest refused on the way back from a page of text", async ({ page }) => {
  await welcomed(page);
  await open(page);
  await page.getByRole("link", { name: en.Header.howScoresWork }).click();
  await expect(page).toHaveURL(/methodology/);
  await expect(page.getByRole("link", { name: en.Docs.backToMap })).toBeVisible();
  const seen = await refuse(page, MANIFEST);
  await page.getByRole("link", { name: en.Docs.backToMap }).click();
  await expect(page.getByTestId("legend")).toBeVisible({ timeout: 30_000 });
  // Until the page has given up on it: its tries take four seconds
  await expect.poll(() => seen.refused, { timeout: 15_000 }).toBeGreaterThan(0);
  await page.waitForTimeout(6_000);
  await expect(page.getByTestId("legend")).toBeVisible();
  await expect(page.getByRole("main").getByRole("alert")).toHaveCount(0);
});

for (const [what, status, says] of [
  ["refused", 502, "make up"],
  ["gone", 404, "make down"],
  ["of another layout", 200, "Data pack schema v999 is newer"],
] as const) {
  test(`with the manifest ${what} the page offers nothing that needs it, and says what to do`, async ({ page }) => {
    await welcomed(page);
    if (status === 200) {
      await page.route(MANIFEST, async (route) => {
        const response = await route.fetch();
        await route.fulfill({ response, json: { ...(await response.json()), schema_version: 999 } });
      });
    } else await refuse(page, MANIFEST, status);
    await page.goto("/");
    const failure = page.getByTestId("load-failure");
    await expect(failure).toContainText(en.Failure.noData, { timeout: 20_000 });
    await expect(failure).toContainText(says);
    await expect(page.getByTestId("search")).toHaveCount(0);
    await expect(page.getByRole("tab")).toHaveCount(0);
    await expect(page.locator("header")).not.toContainText("0 neighbourhoods");
    // The pages of text need no data
    await expect(page.getByRole("link", { name: en.Header.howScoresWork })).toBeVisible();

    await page.unroute(MANIFEST);
    const again = failure.getByRole("button", { name: en.Failure.retry });
    await again.focus();
    await page.keyboard.press("Enter");
    await expect(page.getByTestId("legend")).toBeVisible({ timeout: 30_000 });
    await expect(failure).toHaveCount(0);
    // The button went; the focus is not on nothing (#372)
    await expect(page.getByTestId("search").locator("input")).toBeFocused();
  });
}

test("without the scores the map has no colours, the rest works, and another try brings them", async ({ page }) => {
  await welcomed(page);
  const seen = await refuse(page, SCORES);
  await page.goto("/");
  const failure = page.getByTestId("load-failure");
  // Four tries, 13 seconds of pauses (#500)
  await expect(failure).toContainText(en.Failure.noScores, { timeout: 40_000 });
  await expect(page.getByTestId("map-loading")).toHaveCount(0);
  await expect(page.locator(".maplibregl-canvas")).toBeVisible();
  await page.getByTestId("search").locator("input").fill("E01011350");
  await page.getByTestId("search").getByRole("option").first().click();
  await expect(page.getByTestId("area-profile")).toBeVisible({ timeout: 15_000 });

  // A try that fails leaves the message, and the button as it was
  const before = seen.refused;
  const again = failure.getByRole("button");
  await again.focus();
  await page.keyboard.press("Enter");
  await expect(again).toHaveText(en.Failure.retrying);
  await expect.poll(() => seen.refused, { timeout: 20_000 }).toBe(before + 4);
  await expect(again).toHaveText(en.Failure.retry);
  await expect(again).toBeFocused();

  await page.unroute(SCORES);
  await page.keyboard.press("Enter");
  await expect(page.getByTestId("legend")).toBeVisible({ timeout: 30_000 });
  await expect(failure).toHaveCount(0);
  await expect(page.getByTestId("search").locator("input")).toBeFocused();
  await expect(page.getByTestId("area-profile")).toBeVisible();
});
