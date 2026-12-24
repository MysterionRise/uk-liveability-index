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
