import { type Locator, type Page, type Route, expect, test } from "@playwright/test";
import cy from "../messages/cy.json" with { type: "json" };
import en from "../messages/en.json" with { type: "json" };
import ga from "../messages/ga.json" with { type: "json" };
import gd from "../messages/gd.json" with { type: "json" };
import { expectReachable } from "./reach";
import { replay, say, toolCall } from "./replay";
import { send } from "./send";
import { largeText } from "./text";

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
      const said = page.getByText(says).first();
      await expect(said).toBeVisible({ timeout: 15_000 });
      // To be read, not only there: the search's lay under the map
      await said.scrollIntoViewIfNeeded();
      await expect.poll(() => said.evaluate((p) => {
        const { left, top, width, height } = p.getBoundingClientRect();
        return p.contains(document.elementFromPoint(left + width / 2, top + height / 2));
      })).toBe(true);
      await expect(page.getByTestId("tab-assistant")).toBeVisible();
      await expect(page.getByTestId("legend")).toBeVisible();
      await page.unroute(url);
    }
    // Nothing of it was kept
    expect(await page.evaluate(() => localStorage.getItem("lix.profile"))).toBeNull();
  });
}

test("the Area card is asked for again, unless there is no such area", async ({ page }) => {
  const AREA = "**/api/v1/areas/**";
  let status = 502;
  await page.route(AREA, (route) => route.fulfill({ status, contentType: "application/json", body: JSON.stringify({ detail: "No area 'X'" }) }));
  await open(page, hash({ s: LSOA }));
  await page.getByTestId("tab-area").click();
  const panel = page.locator("#panel-area");
  const again = panel.getByRole("button", { name: en.Failure.retry });
  await expect(panel).toContainText(start(en.AreaPanel.error));
  await again.click();
  await expect(again).toBeEnabled(); // refused again: it can be pressed again
  status = 404;
  await again.click();
  await expect(panel).toContainText("No area 'X'");
  await expect(again).toHaveCount(0);

  status = 502;
  await page.reload();
  await page.getByTestId("tab-area").click();
  await expect(again).toBeVisible({ timeout: 30_000 });
  await page.unroute(AREA);
  await again.click();
  await expect(panel.getByTestId("area-profile")).toBeVisible();
  await expect(page.getByTestId("tab-area")).toBeFocused();
});

test("the search's error closes as its list does, and the search runs again on the way back", async ({ page }) => {
  await open(page);
  const SEARCH = "**/api/v1/search?**";
  await page.route(SEARCH, (route) => route.fulfill({ status: 503, body: "" }));
  const box = page.getByTestId("search").locator("input");
  const error = page.getByTestId("search").getByText(en.Search.unavailable);
  await box.fill("Leeds");
  await expect(error).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(error).toHaveCount(0);
  await expect(box).toHaveValue("Leeds");

  await box.fill("Leed");
  await expect(error).toBeVisible();
  await box.fill("");
  await expect(error).toHaveCount(0);

  await box.fill("Leeds");
  await expect(error).toBeVisible();
  // A press elsewhere; the legend is the one thing that the list never covers
  await page.getByTestId("legend").click();
  await expect(error).toHaveCount(0);

  // Emptied while the search is still on its way
  await page.unroute(SEARCH);
  let refuse = () => {};
  const held = new Promise<void>((resolve) => (refuse = resolve));
  await page.route(SEARCH, async (route) => {
    await held;
    await route.fulfill({ status: 503, body: "" });
  });
  const asked = page.waitForRequest(SEARCH);
  await box.fill("Leed");
  await asked;
  await box.fill("");
  const answered = page.waitForResponse(SEARCH);
  refuse();
  await answered;
  await page.waitForTimeout(300);
  await expect(page.getByTestId("search").getByRole("listbox")).toHaveCount(0);
  await box.fill("Leeds");
  await expect(error).toBeVisible();
  await page.keyboard.press("Escape");
  await page.getByTestId("legend").click();

  await page.unroute(SEARCH);
  await box.click();
  await expect(page.getByRole("option").first()).toContainText("Leeds");
  await expect(error).toHaveCount(0);
});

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
  await page.waitForURL(/methodology/);
  await expect(page.getByRole("link", { name: en.Docs.backToMap })).toBeVisible();
  const seen = await refuse(page, MANIFEST);
  await page.getByRole("link", { name: en.Docs.backToMap }).click();
  await expect(page.getByTestId("legend")).toBeVisible({ timeout: 30_000 });
  // Until the page has given up on it: its tries take three seconds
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
  // Five tries, 15 seconds of pauses (#500)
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
  await expect.poll(() => seen.refused, { timeout: 20_000 }).toBe(before + 5);
  await expect(again).toHaveText(en.Failure.retry);
  await expect(again).toBeFocused();

  await page.unroute(SCORES);
  await page.keyboard.press("Enter");
  await expect(page.getByTestId("legend")).toBeVisible({ timeout: 30_000 });
  await expect(failure).toHaveCount(0);
  await expect(page.getByTestId("search").locator("input")).toBeFocused();
  await expect(page.getByTestId("area-profile")).toBeVisible();
});

/** The areas drawn in the middle of the map, once it has come to rest there. */
async function areasAt(page: Page, tier: string, zoom: number, [lng, lat] = [-1.55, 53.8]) {
  await page.evaluate(([lng, lat, zoom]) => {
    (window as unknown as { __map: { jumpTo: (to: object) => void } }).__map.jumpTo({ center: [lng, lat], zoom });
  }, [lng, lat, zoom]);
  return () =>
    page.evaluate((layer) => {
      const map = (window as unknown as { __map: { getCanvas: () => HTMLCanvasElement; queryRenderedFeatures: (at: number[][], o: object) => { state: { v?: number } }[] } }).__map;
      const [x, y] = [map.getCanvas().clientWidth / 2, map.getCanvas().clientHeight / 2];
      return map.queryRenderedFeatures([[x - 5, y - 5], [x + 5, y + 5]], { layers: [`${layer}-fill`] }).filter((f) => f.state.v != null).length;
    }, tier);
}
const tiles = (tier: string) => `**/data/tiles/${tier}.pmtiles`;

test("with the scores and shapes refused one message is there, and its button asks for both", async ({ page }) => {
  await welcomed(page);
  await refuse(page, SCORES);
  await refuse(page, tiles("lad"));
  await page.goto("/");
  const failure = page.getByTestId("load-failure");
  await expect(failure).toContainText(en.Failure.noScores, { timeout: 40_000 });
  // The shapes have been given up by then too, and are the smaller loss
  await page.waitForTimeout(3_000);
  await expect(failure).toHaveCount(1);
  await expect(failure).toContainText(en.Failure.noScores);
  await page.unroute(SCORES);
  await page.unroute(tiles("lad"));
  await failure.getByRole("button", { name: en.Failure.retry }).click();
  await expect(failure).toHaveCount(0, { timeout: 15_000 });
  await expect.poll(await areasAt(page, "lad", 5), { timeout: 20_000 }).toBeGreaterThan(0);
});


for (const [tier, zoom] of [["lad", 5], ["lsoa", 12]] as const) {
  test(`the first request for the ${tier} shapes is refused, and they come without a word`, async ({ page }) => {
    await welcomed(page);
    // Two: see the manifest's test above
    const seen = await refuse(page, tiles(tier), 502, 2);
    await open(page);
    await expect.poll(await areasAt(page, tier, zoom), { timeout: 20_000 }).toBeGreaterThan(0);
    expect(seen.refused).toBe(2);
    await expect(page.getByTestId("load-failure")).toHaveCount(0);
  });
}

test("shapes refused in the middle of a visit come after all", async ({ page }) => {
  await welcomed(page);
  await open(page);
  await expect.poll(await areasAt(page, "lsoa", 12), { timeout: 20_000 }).toBeGreaterThan(0);
  // All that the next view asks for, and then the server is well again
  const seen = await refuse(page, tiles("lsoa"));
  const areas = await areasAt(page, "lsoa", 12, [-0.14, 50.83]);
  await expect.poll(() => seen.refused, { timeout: 15_000 }).toBeGreaterThan(0);
  await page.waitForTimeout(500);
  await page.unroute(tiles("lsoa"));
  expect(await areas()).toBe(0);
  await expect.poll(areas, { timeout: 20_000 }).toBeGreaterThan(0);
  await expect(page.getByTestId("load-failure")).toHaveCount(0);
});

test("without two of the files of shapes the page says so, and another try brings them", async ({ page }) => {
  await welcomed(page);
  await refuse(page, tiles("lad"));
  await refuse(page, tiles("lsoa"));
  await open(page);
  const failure = page.getByTestId("load-failure");
  await expect(failure).toContainText(en.Failure.noShapes, { timeout: 40_000 });
  // The rest of the map, and of the page
  await expect.poll(await areasAt(page, "msoa", 9), { timeout: 20_000 }).toBeGreaterThan(0);
  await page.getByTestId("tab-weights").click();
  await expect(page.getByTestId("preset-select")).toBeVisible();

  await page.unroute(tiles("lad"));
  await page.unroute(tiles("lsoa"));
  const again = failure.getByRole("button", { name: en.Failure.retry });
  await again.focus();
  await page.keyboard.press("Enter");
  await expect(failure).toHaveCount(0, { timeout: 15_000 });
  await expect(page.getByTestId("search").locator("input")).toBeFocused();
  await expect.poll(await areasAt(page, "lsoa", 12), { timeout: 20_000 }).toBeGreaterThan(0);
  await expect.poll(await areasAt(page, "lad", 5), { timeout: 20_000 }).toBeGreaterThan(0);
});

// A request whose map was taken away was asked again on the page of text, and the message was
// about a map that nobody had any more
for (const [what, tier, zoom, up] of [
  ["for the first view, with the message up", "lad", 5, true],
  ["in the middle of a visit, with the message up", "lsoa", 12, true],
  ["in the middle of a visit, before the message", "lsoa", 12, false],
] as const) {
  test(`shapes refused ${what} are not spoken of after a page of text`, async ({ page }) => {
    await welcomed(page);
    if (tier === "lad") await refuse(page, tiles(tier));
    await open(page);
    if (tier === "lsoa") {
      const seen = await refuse(page, tiles(tier));
      await areasAt(page, tier, zoom);
      await expect.poll(() => seen.refused, { timeout: 15_000 }).toBeGreaterThan(0);
    }
    const failure = page.getByTestId("load-failure");
    if (up) await expect(failure).toBeVisible({ timeout: 40_000 });
    await page.getByRole("link", { name: en.Header.howScoresWork }).click();
    // Without a limit of its own: the page draws the map it has just been moved to first, which
    // takes the test's browser, with no graphics chip, seconds on a busy machine (#607)
    await page.waitForURL(/methodology/);
    // As long as the tries that were left would take, with the server as it was
    if (!up) await page.waitForTimeout(17_000);
    await page.unroute(tiles(tier));
    // The tests' way to the map leads to the last one made
    await page.evaluate(() => delete (window as unknown as { __map?: unknown }).__map);
    await page.getByRole("link", { name: en.Docs.backToMap }).click();
    await page.waitForFunction(() => "__map" in window);
    await expect.poll(await areasAt(page, tier, zoom), { timeout: 20_000 }).toBeGreaterThan(0);
    await expect(failure).toHaveCount(0);
  });
}

/** Whether two things on the page have a part in common. */
async function overlap(a: Locator, b: Locator) {
  const [p, q] = [(await a.boundingBox())!, (await b.boundingBox())!];
  return p.x < q.x + q.width && q.x < p.x + p.width && p.y < q.y + q.height && q.y < p.y + p.height;
}

// In a row of its own the message took the map a third of its height. The tile at the edge was
// not wanted any more, so the message went, the map grew and asked for the tile again
test("on a phone the message about shapes stays until it is pressed, and leaves the map as it is", async ({ page }) => {
  await welcomed(page);
  await page.setViewportSize({ width: 390, height: 844 });
  await open(page);
  await expect.poll(await areasAt(page, "lsoa", 12), { timeout: 20_000 }).toBeGreaterThan(0);
  await page.waitForTimeout(1_000);
  const height = await page.locator(".maplibregl-canvas").evaluate((canvas) => canvas.clientHeight);
  const seen = await refuse(page, tiles("lsoa"));
  await page.evaluate(() => {
    (window as unknown as { __map: { panBy: (by: number[], o: object) => void } }).__map.panBy([0, 360], { duration: 200 });
  });
  const failure = page.getByTestId("load-failure");
  await expect(failure).toBeVisible({ timeout: 40_000 });
  const { refused } = seen;
  await page.waitForTimeout(3_000);
  await expect(failure).toBeVisible();
  expect(seen.refused).toBe(refused);
  expect(await page.locator(".maplibregl-canvas").evaluate((canvas) => canvas.clientHeight)).toBe(height);

  // Nothing that is pressed lies under it, in the longest words too
  const credits = page.locator(".maplibregl-ctrl-attrib");
  for (const [language, { Failure }] of Object.entries({ cy, ga, gd, en })) {
    await page.getByTestId("locale-toggle").selectOption(language);
    await expect(failure).toContainText(Failure.noShapes);
    for (const other of [page.locator(".maplibregl-ctrl-group"), page.getByTestId("legend"), credits]) {
      expect(await overlap(failure, other), language).toBe(false);
    }
  }
  // The open credits lie over it
  await credits.locator(".maplibregl-ctrl-attrib-button").click();
  const words = credits.locator(".maplibregl-ctrl-attrib-inner");
  await expect(words).toBeVisible();
  if (await overlap(failure, words)) {
    expect(
      await words.evaluate((el) => {
        const { left, top } = el.getBoundingClientRect();
        return el.contains(document.elementFromPoint(left + 5, top + 5));
      }),
    ).toBe(true);
  }
  await credits.locator(".maplibregl-ctrl-attrib-button").click();

  await page.unroute(tiles("lsoa"));
  await failure.getByRole("button", { name: en.Failure.retry }).click();
  await expect(failure).toHaveCount(0, { timeout: 15_000 });
});

for (const large of [false, true]) {
  test(`on a small phone the legend is clear of the message and its button${large ? ", in large text" : ""}`, async ({ page }) => {
    test.setTimeout(240_000);
    await welcomed(page);
    if (large) await largeText(page);
    const failure = page.getByTestId("load-failure");
    const legend = page.getByTestId("legend");
    for (const [width, height] of [[360, 640], [320, 568]]) {
      await page.setViewportSize({ width, height });
      await refuse(page, tiles("lad"));
      await refuse(page, tiles("msoa"));
      // A link that can't be read takes a row of the map's part as well
      for (const path of ["/", "/#%7Bnot-a-view"]) {
        await page.goto("about:blank");
        await page.goto(path);
        await expect(failure).toBeVisible({ timeout: 40_000 });
        for (const [language, { Failure }] of Object.entries({ cy, ga, gd, en })) {
          const where = `${language} ${width}×${height} ${path}`;
          await page.getByTestId("locale-toggle").selectOption(language);
          await expect(failure).toContainText(Failure.noShapes);
          // Where the map is too low for both, the message has it
          if (width === 360 && !large) await expect(legend, where).toBeVisible();
          if (await legend.isVisible()) expect(await overlap(failure, legend), where).toBe(false);
          await expectReachable(failure.getByRole("button"));
        }
      }
      await page.unroute(tiles("lad"));
      await page.unroute(tiles("msoa"));
      await failure.getByRole("button", { name: en.Failure.retry }).click();
      await expect(failure).toHaveCount(0, { timeout: 15_000 });
      await expect(legend).toBeVisible();
    }
  });
}

test("the message leaves by itself, and whoever was on its button is in the search box", async ({ page }) => {
  await welcomed(page);
  await open(page);
  await expect.poll(await areasAt(page, "msoa", 9), { timeout: 20_000 }).toBeGreaterThan(0);
  await refuse(page, tiles("lsoa"));
  await areasAt(page, "lsoa", 12);
  const failure = page.getByTestId("load-failure");
  await expect(failure).toBeVisible({ timeout: 40_000 });
  await failure.getByRole("button", { name: en.Failure.retry }).focus();
  // Out to where nobody needs those shapes
  await areasAt(page, "msoa", 9);
  await expect(failure).toHaveCount(0, { timeout: 15_000 });
  await expect(page.getByTestId("search").locator("input")).toBeFocused();
});

// MapLibre's "load" and "idle" come when no request is left
test("while a file of shapes is waited for, the credits open and the legend and the hover follow the view", async ({ page }) => {
  await welcomed(page);
  await refuse(page, tiles("lad"));
  await open(page);
  const credits = page.locator(".maplibregl-ctrl-attrib");
  const words = credits.locator(".maplibregl-ctrl-attrib-inner");
  await expect(credits).toBeVisible();
  await expect(words).toBeHidden();
  for (const see of ["toBeVisible", "toBeHidden", "toBeVisible"] as const) {
    await credits.locator(".maplibregl-ctrl-attrib-button").click();
    await page.waitForTimeout(500);
    await expect(words)[see]({ timeout: 100 });
  }
  await credits.locator(".maplibregl-ctrl-attrib-button").click();

  // Northern Ireland's neighbourhoods are small areas, and the legend says so (#358). The mouse stays where
  // it is, and the shapes come under it after the map has stopped
  const map = (await page.getByTestId("map").boundingBox())!;
  await page.mouse.move(map.x + map.width / 2, map.y + map.height / 2);
  await expect.poll(await areasAt(page, "msoa", 9.3, [-5.93, 54.6]), { timeout: 20_000 }).toBeGreaterThan(0);
  await expect(page.getByTestId("legend-tier")).toHaveText(en.Legend.level.msoaOwn);
  await expect(page.getByTestId("map-hover")).toHaveText(/: better than \d+% of /);
  await areasAt(page, "msoa", 8, [-1.55, 53.8]);
  await expect(page.getByTestId("legend-tier")).toHaveText(en.Legend.level.msoa);
  await expect(page.getByTestId("map-hover")).toHaveText(/: better than \d+% of (neighbourhoods in|the demo's areas)/);
});

const input = (page: Page) => page.getByTestId("chat").locator("textarea");

test("a card that cannot be drawn is one line in the chat, and the conversation goes on", async ({ page }) => {
  await welcomed(page);
  // How CopilotKit's runtime closes a call when the assistant is cut off in it; and a result
  // that has what the card is recognised by, and rows that are none
  const closed = '{"status":"error","reason":"missing_terminal_event","message":"Run ended without emitting a terminal event"}';
  await replay(page, (n) =>
    n === 1
      ? [
          ...toolCall("a", "rank_areas", {}, closed),
          ...toolCall("b", "get_area_profile", {}, closed),
          ...toolCall("c", "nearest_pois", {}, JSON.stringify({ category: "pubs", pois: [null] })),
          { type: "RUN_ERROR", message: "Run ended without emitting a terminal event", code: "INCOMPLETE_STREAM" },
        ]
      : say("d", "Leeds is in Yorkshire."),
  );
  const said: string[] = [];
  page.on("console", (message) => said.push(message.text()));
  await open(page);
  await send(input(page), "Where is Leeds?");
  const chat = page.getByTestId("chat");
  for (const name of ["rank_areas", "get_area_profile", "nearest_pois"]) {
    await expect(chat.getByText(en.Registry.noResult.replace("{name}", name))).toBeVisible({ timeout: 15_000 });
  }
  // For whoever looks into it
  expect(said.join("\n")).toContain("rank_areas: there is no card for this result");
  await send(input(page), "And now?");
  await expect(chat).toContainText("Leeds is in Yorkshire.", { timeout: 15_000 });
  await expect(page.getByTestId("legend")).toBeVisible();
});

test("a panel that cannot be drawn says so in its own place, and can be tried again", async ({ page }) => {
  await welcomed(page);
  await open(page);
  await page.evaluate(() => {
    const real = Number.prototype.toFixed;
    Object.assign(window, { mend: () => (Number.prototype.toFixed = real) });
    Number.prototype.toFixed = () => {
      throw new Error("no such weight");
    };
  });
  await page.getByTestId("tab-weights").click();
  const failure = page.getByTestId("failure-panel");
  await expect(failure).toContainText(en.Failure.panel);
  await expect(page.getByTestId("legend")).toBeVisible();
  // Another tab is not touched by it, and coming back tries again
  await page.getByTestId("tab-shortlist").click();
  await expect(page.getByText(start(en.Shortlist.empty))).toBeVisible();
  await page.getByTestId("tab-weights").click();
  await expect(failure).toBeVisible();
  const again = failure.getByRole("button", { name: en.Failure.retry });
  await again.click();
  await expect(failure).toBeVisible();
  await page.evaluate(() => void (window as unknown as { mend: () => void }).mend());
  await again.focus();
  await page.keyboard.press("Enter");
  await expect(page.getByTestId("preset-select")).toBeVisible();
  await expect(failure).toHaveCount(0);
  await expect(page.getByTestId("tab-weights")).toBeFocused();
});

test("an area whose card cannot be drawn does not stand in the way of the next one", async ({ page }) => {
  await welcomed(page);
  // A reply that has what a profile is recognised by, and a theme that is none
  await page.route(`**/api/v1/areas/${LSOA}?**`, async (route) => {
    const response = await route.fetch();
    await route.fulfill({ response, json: { ...(await response.json()), themes: [null] } });
  });
  await open(page, hash({ s: LSOA }));
  const failure = page.getByTestId("failure-panel");
  await expect(failure).toBeVisible({ timeout: 15_000 });
  // Chosen in the search box, which leaves the tab as it is
  await page.getByTestId("search").locator("input").fill("E01011351");
  await page.getByTestId("search").getByRole("option").first().click();
  await expect(page.getByTestId("area-profile")).toContainText("Leeds 034B", { timeout: 15_000 });
  await expect(failure).toHaveCount(0);
});

/** No WebGL: an old graphics driver, or a browser that was told not to use it. */
const noWebGL = (page: Page) =>
  page.addInitScript(() => {
    const real = HTMLCanvasElement.prototype.getContext;
    Object.assign(window, { mend: () => (HTMLCanvasElement.prototype.getContext = real) });
    HTMLCanvasElement.prototype.getContext = function (this: HTMLCanvasElement, kind: string, ...rest: unknown[]) {
      return kind.startsWith("webgl") ? null : (real as (...a: unknown[]) => unknown).call(this, kind, ...rest);
    } as typeof real;
  });

test("on a phone without a map and without the scores both are said, one above the other", async ({ page }) => {
  await welcomed(page);
  await page.setViewportSize({ width: 390, height: 844 });
  await noWebGL(page);
  await refuse(page, SCORES);
  await page.goto("/");
  await expect(page.getByTestId("load-failure")).toContainText(en.Failure.noScores, { timeout: 40_000 });
  await expect(page.getByTestId("failure-map")).toContainText(en.Failure.map);
  expect(await overlap(page.getByTestId("load-failure"), page.getByTestId("failure-map"))).toBe(false);
});

test("on the smallest phone both messages keep to the map's part, and the tabs are free", async ({ page }) => {
  await welcomed(page);
  await page.setViewportSize({ width: 320, height: 568 });
  await noWebGL(page);
  await refuse(page, SCORES);
  await page.goto("/");
  const map = page.getByTestId("failure-map");
  await expect(map).toContainText(en.Failure.map, { timeout: 40_000 });
  await expect(page.getByTestId("load-failure")).toContainText(en.Failure.noScores, { timeout: 40_000 });
  for (const tab of ["weights", "area", "shortlist", "assistant"]) {
    await expectReachable(page.getByTestId(`tab-${tab}`));
    await page.getByTestId(`tab-${tab}`).click();
  }
  const again = map.getByRole("button", { name: en.Failure.retry });
  await expect(again).toBeEnabled();
  await again.scrollIntoViewIfNeeded();
  const [button, column] = [(await again.boundingBox())!, (await page.getByTestId("map-column").boundingBox())!];
  expect(button.y + button.height).toBeLessThanOrEqual(column.y + column.height);
  await expectReachable(again);
});

test("a browser that cannot draw the map keeps the search, the cards and the panel", async ({ page }) => {
  await welcomed(page);
  await noWebGL(page);
  await page.goto("/");
  const failure = page.getByTestId("failure-map");
  await expect(failure).toContainText(en.Failure.map, { timeout: 30_000 });
  await page.getByTestId("search").locator("input").fill(LSOA);
  await page.getByTestId("search").getByRole("option").first().click();
  await expect(page.getByTestId("area-profile")).toBeVisible({ timeout: 15_000 });
  await page.evaluate(() => void (window as unknown as { mend: () => void }).mend());
  await failure.getByRole("button", { name: en.Failure.retry }).click();
  await expect(page.getByTestId("legend")).toBeVisible({ timeout: 30_000 });
  await expect(page.getByTestId("area-profile")).toBeVisible();
});

test("a map whose program did not arrive comes with another try", async ({ page }) => {
  await welcomed(page);
  // The map is a file of its own, asked for after the page is drawn, and again at once when
  // it does not come
  let lose = true;
  await page.route("**/_next/static/chunks/**", async (route) => {
    const response = await route.fetch();
    if (lose && (await response.text()).includes("map-hover")) return route.abort();
    await route.fulfill({ response });
  });
  await page.goto("/");
  const failure = page.getByTestId("failure-map");
  await expect(failure).toBeVisible({ timeout: 30_000 });
  await expect(page.getByTestId("tab-weights")).toBeVisible();
  lose = false;
  await failure.getByRole("button", { name: en.Failure.retry }).click();
  await expect(page.getByTestId("legend")).toBeVisible({ timeout: 30_000 });
});

test("a failure outside the map and the panel can be tried again too", async ({ page }) => {
  await welcomed(page);
  await open(page);
  // The search box, when the page's language changes
  await page.evaluate(() => {
    const real = Element.prototype.setAttribute;
    Object.assign(window, { mend: () => (Element.prototype.setAttribute = real) });
    Element.prototype.setAttribute = function (name, value) {
      if (this instanceof HTMLInputElement && name === "placeholder") throw new Error("no such words");
      real.call(this, name, value);
    };
  });
  await page.getByTestId("locale-toggle").selectOption("cy");
  const failure = page.getByTestId("failure-page");
  await expect(failure).toContainText("Methwyd dangos y dudalen hon.", { timeout: 15_000 });
  await page.evaluate(() => void (window as unknown as { mend: () => void }).mend());
  await failure.getByRole("button").click();
  await expect(page.getByTestId("legend")).toBeVisible({ timeout: 30_000 });
});

// Each of these replaced the whole page in v0.7.2, when its tab was opened or its row was
// pressed, and stood in the way again after a reload (#383)
test("nothing that was kept in the browser stops a tab, whatever became of it", async ({ page }) => {
  const row = { code: LSOA, name: "Leeds 034A", note: null, centre: null };
  const weights = (v: unknown) => ({ name: "Mine", description: "", rationale: "", preset: "balanced", theme_weights: { safety: v }, indicator_weights: {} });
  const values: [string, unknown][] = [
    ["lix.profile", weights("high")],
    ["lix.profile", weights({ a: 1 })],
    ["lix.shortlist", [{ ...row, name: { a: 1 } }]],
    ["lix.shortlist", [{ ...row, note: { a: 1 } }]],
    ["lix.shortlist", [{ ...row, centre: "53.8, -1.5" }]],
    ["lix.shortlist", [{ ...row, centre: { lat: 538, lon: -1.5 } }]],
  ];
  await welcomed(page);
  for (const [key, value] of values) {
    await page.goto("/about");
    await page.evaluate(([k, v]) => {
      localStorage.removeItem("lix.profile");
      localStorage.removeItem("lix.shortlist");
      localStorage.setItem(k, v);
    }, [key, JSON.stringify(value)]);
    await open(page);
    await page.getByTestId("tab-weights").click();
    await expect(page.getByTestId("weight-safety"), JSON.stringify(value)).toHaveValue("1");
    await page.getByTestId("tab-shortlist").click();
    if (key === "lix.shortlist") {
      await page.getByTestId("shortlist").getByRole("button").first().click();
      await expect(page.getByTestId("area-profile"), JSON.stringify(value)).toBeVisible({ timeout: 15_000 });
    }
    await expect(page.getByTestId("legend")).toBeVisible();
    await expect(page.getByTestId("failure-panel")).toHaveCount(0);
  }
});
