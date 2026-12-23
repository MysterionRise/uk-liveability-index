import { type Page, expect, test } from "@playwright/test";
import en from "../messages/en.json" with { type: "json" };

/**
 * The map, its hover and its legend (v0.7.4). Every case holds on the demo dataset, which
 * CI runs on, and on a full build.
 */

// Leeds 034A, in both
const LSOA = "E01011350";
const LEEDS: [number, number] = [-1.55, 53.82];
const BELFAST: [number, number] = [-5.93, 54.6];
const EDINBURGH: [number, number] = [-3.19, 55.94];

const hash = (view: object) => `/#${encodeURIComponent(JSON.stringify(view))}`;

/** Opens the page, by default on its opening view, and waits for the areas' colours. */
async function open(page: Page, path = "/") {
  await page.goto(path);
  await expect(page.getByTestId("legend")).toBeVisible({ timeout: 30_000 });
  await page.waitForFunction(
    (code) => {
      const m = (window as any).__map;
      return m?.getSource("lsoa") && "v" in (m.getFeatureState({ source: "lsoa", sourceLayer: "lsoa", id: code }) ?? {});
    },
    LSOA,
    { timeout: 30_000 },
  );
  const skip = page.getByTestId("onboarding").getByRole("button", { name: en.Onboarding.skip });
  if (await skip.isVisible()) await skip.click();
}

/** The map at rest: nothing moving, every tile in view here. */
async function settled(page: Page) {
  await page.waitForFunction(() => {
    const m = (window as any).__map;
    return !m.isMoving() && ["lad", "msoa", "lsoa"].every((s) => m.isSourceLoaded(s));
  });
  // One more frame: the tiles that have just come are drawn
  await page.evaluate(() => new Promise((done) => requestAnimationFrame(() => requestAnimationFrame(done))));
}

async function look(page: Page, center: [number, number], zoom: number) {
  // (The braces: a map handed back would be copied out of the page, which takes seconds)
  await page.evaluate((to) => {
    (window as any).__map.jumpTo(to);
  }, { center, zoom });
  await settled(page);
}

/** Puts the mouse a little off the map's centre, where the areas in view have settled. */
async function pointAtCentre(page: Page) {
  const box = (await page.getByTestId("map").boundingBox())!;
  const [x, y] = [Math.round(box.width / 2) + 6, Math.round(box.height / 2) + 4];
  await page.mouse.move(box.x + x - 3, box.y + y);
  await page.mouse.move(box.x + x, box.y + y);
  return { x, y };
}

/** The name of the area drawn at a point of the map, read from the map itself. */
const nameAt = (page: Page, { x, y }: { x: number; y: number }) =>
  page.evaluate(
    (at) =>
      (window as any).__map.queryRenderedFeatures(at, { layers: ["lad-fill", "msoa-fill", "lsoa-fill"] })[0]?.properties
        .name as string | undefined,
    [x, y] as [number, number],
  );

const valueOf = (page: Page, code: string) =>
  page.evaluate((id) => (window as any).__map.getFeatureState({ source: "lsoa", sourceLayer: "lsoa", id }).v as number, code);

const literal = (text: string) => text.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");

test("the hover names the area under a still pointer after a click, a new layer, a new base and a flight", async ({ page }) => {
  await open(page);
  await page.getByTestId("tab-weights").click();
  const hover = page.getByTestId("map-hover");
  await look(page, LEEDS, 6.5);
  const at = await pointAtCentre(page);
  await expect(hover).toHaveText(/^Leeds: /);

  // From here on the mouse does not move (#360). A click on a council goes to its
  // neighbourhoods: the text named the council over one of them
  await page.mouse.down();
  await page.mouse.up();
  await page.waitForFunction(() => (window as any).__map.getZoom() > 7.9);
  await settled(page);
  const neighbourhood = (await nameAt(page, at))!;
  expect(neighbourhood).not.toBe("Leeds");
  await expect(hover).toHaveText(new RegExp(`^${literal(neighbourhood)}: `));

  // A new layer and a new base are in the text as they are in the legend
  await page.getByTestId("layer-select").selectOption("theme:safety");
  await expect(hover).toHaveText(new RegExp(`^${literal(neighbourhood)} · Safety: `));
  await page.getByTestId("compare-within").selectOption("urban_rural");
  await expect(hover).toHaveText(/similar urban\/rural areas$/);

  // On its way to another city the map says nothing of the area it left
  await page.evaluate((center) => {
    (window as any).__map.easeTo({ center, zoom: 12, duration: 3000 });
  }, EDINBURGH);
  await expect(hover).toBeHidden({ timeout: 2_000 });
  await page.waitForFunction(() => !(window as any).__map.isMoving());
  await settled(page);
  await expect(hover).toHaveText(new RegExp(`^${literal((await nameAt(page, at))!)} · Safety: `));

  // And the pointer leaving the map takes the text with it
  await page.mouse.move(5, 5);
  await expect(hover).toBeHidden();
});

test("an area with no data on the layer is named, and said to have none", async ({ page }) => {
  // Northern Ireland publishes too little for the schools theme
  await open(page, hash({ p: "balanced", l: "theme:education" }));
  await page.getByTestId("tab-weights").click();
  const hover = page.getByTestId("map-hover");
  await look(page, BELFAST, 6.5);
  await pointAtCentre(page);
  await expect(hover).toHaveText("Belfast: no data for Schools & childcare");
  // The overall leaves that theme out there, and has a figure
  await page.getByTestId("layer-select").selectOption("overall");
  await expect(hover).toHaveText(/^Belfast: .*better than \d+%/);
});

test.describe("by touch", () => {
  test.use({ hasTouch: true, viewport: { width: 390, height: 844 } });

  test("a tap leaves no hover text on the map", async ({ page }) => {
    await open(page);
    await look(page, LEEDS, 12);
    const box = (await page.getByTestId("map").boundingBox())!;
    await page.touchscreen.tap(box.x + box.width / 2, box.y + box.height / 2);
    // The tap did its work: the area's card is open
    await expect(page.getByTestId("area-profile")).toBeVisible({ timeout: 30_000 });
    // The browser follows a tap with a mousemove, and with no mouseout: the text stayed,
    // and slid over the next area as the map was dragged
    await page.evaluate(() => {
      (window as any).__map.panBy([60, 0], { animate: false });
    });
    await settled(page);
    await expect(page.getByTestId("map-hover")).toHaveCount(0);
  });
});

test("a council's and a neighbourhood's hover is an average, and the legend names the tier drawn", async ({ page }) => {
  await open(page);
  const hover = page.getByTestId("map-hover");
  const legend = page.getByTestId("legend");
  // Leeds's own figure beats 71% of councils, and the text said "better than 60%" of
  // everywhere: 60 is the mean of its small areas' percentiles (#358)
  await look(page, LEEDS, 5);
  await expect(legend).toContainText(en.Legend.level.lad);
  await look(page, LEEDS, 6.5);
  await pointAtCentre(page);
  await expect(hover).toHaveText(/^Leeds: its small areas average better than \d+% of /);
  await look(page, LEEDS, 8);
  await expect(legend).toContainText(en.Legend.level.msoa);
  await expect(legend).not.toContainText(en.Legend.level.lad);
  await expect(hover).toHaveText(/: its small areas average better than \d+% of /);
  await look(page, LEEDS, 11);
  await expect(legend).toContainText(en.Legend.level.lsoa);
  await expect(legend).not.toContainText("average");
  await expect(hover).toHaveText(/^Leeds \d+\w: better than \d+% of /);
  // Northern Ireland has no tier between: its areas are the same ones at both zooms
  await look(page, BELFAST, 8);
  await expect(hover).toHaveText(/^[^:]+: better than \d+% of /);
});

/** Types into the search box and takes the first result of a kind ("Council", "Place"). */
async function choose(page: Page, text: string, kind: string) {
  const input = page.getByTestId("search").locator("input");
  await input.fill(text);
  await page.getByRole("option").filter({ hasText: kind }).first().click({ timeout: 15_000 });
  await expect(page.getByRole("listbox")).toBeHidden();
}

test("a council chosen in the search box leaves no other area's card open", async ({ page }) => {
  await open(page);
  await choose(page, "LS6 3AA", en.Search.kinds.postcode);
  const panel = page.locator("#panel-area");
  await expect(panel.getByTestId("area-profile")).toBeVisible({ timeout: 30_000 });
  // A postcode is in its own small area: nothing larger was asked for
  await expect(panel.getByTestId("resolved-from")).toHaveCount(0);

  // The map went to Edinburgh and the card stayed Leeds's (#353)
  await choose(page, "Edinburgh", "Council area");
  await expect(panel.getByTestId("area-profile")).toHaveCount(0);
  await expect(panel).toHaveText(en.AreaPanel.emptyFor.replace("{name}", "City of Edinburgh"));
  // Neither the address nor the map keeps the old area
  expect(decodeURIComponent(page.url())).not.toContain('"s":');
  const outlined = await page.evaluate(() => JSON.stringify((window as any).__map.getFilter("lsoa-highlight")));
  expect(outlined).toContain("S12000036");
  expect(outlined).not.toMatch(/E01\d{6}/);

  // A small area chosen next has its card, with nothing of the council in it
  await choose(page, "EH3 9SR", en.Search.kinds.postcode);
  await expect(panel.getByTestId("area-profile")).toBeVisible({ timeout: 30_000 });
  await expect(panel).not.toContainText(en.AreaPanel.emptyFor.split(": ")[1]);
});

test("a card opened by a district or a place says what was searched for", async ({ page }) => {
  await open(page);
  const line = page.locator("#panel-area").getByTestId("resolved-from");
  await choose(page, "LS6", en.Search.kinds.postcode_district);
  await expect(line).toHaveText("This is one small area of LS6.", { timeout: 30_000 });
  await choose(page, "Headingley", en.Search.types.suburb);
  await expect(line).toHaveText("This is one small area of Headingley, Leeds.", { timeout: 30_000 });
  // The same small area clicked on the map is not an answer to that search
  await page.getByTestId("tab-weights").click();
  await look(page, [-1.5433, 53.8288], 13);
  const box = (await page.getByTestId("map").boundingBox())!;
  await page.mouse.click(box.x + box.width / 2, box.y + box.height / 2);
  await expect(page.locator("#panel-area").getByTestId("area-profile")).toContainText("Chapel Allerton", { timeout: 30_000 });
  await expect(line).toHaveCount(0);
});

test("the search box says why an Eircode finds nothing, and stops at what the API reads", async ({ page }) => {
  await open(page);
  const input = page.getByTestId("search").locator("input");
  await input.fill("D02 X285");
  await expect(page.getByRole("listbox")).toHaveText(en.Search.eircode, { timeout: 15_000 });
  await input.fill("Qwertyville");
  await expect(page.getByRole("listbox")).not.toHaveText(en.Search.eircode, { timeout: 15_000 });
  // The API refuses more than 200 characters, which the box called "Search is unavailable"
  await input.fill("");
  await input.pressSequentially("ab ".repeat(70), { delay: 0 });
  expect((await input.inputValue()).length).toBe(200);
});

test("the legend and the hover name the nations that have a figure on the layer", async ({ page }) => {
  await open(page);
  await page.getByTestId("tab-weights").click();
  const legend = page.getByTestId("legend");
  const hover = page.getByTestId("map-hover");
  const layer = (id: string) => page.getByTestId("layer-select").selectOption(id);
  const against = legend.getByTestId("legend-against");
  await look(page, LEEDS, 6.5);
  await pointAtCentre(page);

  // Neither Northern Ireland nor Ireland has the schools theme (#357)
  await layer("theme:education");
  await expect(against).toHaveText(/ in England, Wales and Scotland$/);
  await expect(hover).toHaveText(/% of areas in England, Wales and Scotland$/);
  await layer("theme:housing");
  await expect(against).toHaveText(/ in the UK$/);
  // One nation's measure: named once
  await layer("indicator:persons_per_room");
  await expect(against).toHaveText(/ in Ireland$/);
  await expect(against).not.toContainText("·");
  await layer("overall");
  await expect(against).toContainText(" · Ireland: against areas in Ireland");

  // With weight on schools alone the overall is those three nations' as well
  for (const theme of ["safety", "environment", "health", "transport", "amenities", "housing", "community", "climate"]) {
    await page.getByTestId(`weight-${theme}`).fill("0");
  }
  await expect(against).toHaveText(/ in England, Wales and Scotland$/);
});

test("a measure the map cannot draw gives way to the overall, on the overall's own base", async ({ page }) => {
  const lines = async () => (await page.getByTestId("legend-against").textContent())!;
  await open(page);
  const [overall, value] = [await lines(), await valueOf(page, LSOA)];
  // A diagnostic measure, ranked within each nation: the map took the overall's colours and
  // that measure's base, so Leeds was ranked in England under "the overall score" (#357)
  await page.goto("about:blank");
  await open(page, hash({ p: "balanced", l: "indicator:iod_crime" }));
  await expect(page.getByTestId("legend")).toContainText("showing the overall score");
  expect(await lines()).toBe(overall);
  expect(await valueOf(page, LSOA)).toBe(value);
});
