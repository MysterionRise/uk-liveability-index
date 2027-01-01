import { type Page, expect, test } from "@playwright/test";
import en from "../messages/en.json" with { type: "json" };
import { gate, replay } from "./replay";
import { send } from "./send";

/**
 * The map, its hover and its legend (v0.7.4). Every case holds on the demo dataset, which
 * CI runs on, and on a full build; the demo's own buttons are looked for on the demo only.
 */

// Leeds 034A, in both
const LSOA = "E01011350";
const LEEDS: [number, number] = [-1.55, 53.82];
const BELFAST: [number, number] = [-5.93, 54.6];
const EDINBURGH: [number, number] = [-3.19, 55.94];

const hash = (view: object) => `/#${encodeURIComponent(JSON.stringify(view))}`;

/** Opens the page, by default on its opening view, and waits for the areas' colours. The
 * welcome card is closed, unless it is asked for. */
async function open(page: Page, path = "/", { welcome = false } = {}) {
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
  if (welcome) return;
  const skip = page.getByTestId("onboarding").getByRole("button", { name: en.Onboarding.skip });
  if (await skip.isVisible()) await skip.click();
}

const frames = (page: Page) =>
  page.evaluate(() => new Promise<void>((done) => requestAnimationFrame(() => requestAnimationFrame(() => done()))));

/** The map at rest: nothing moving, every tile in view here, and drawn. The map asks for the
 * tiles of a new view with its next frame, so before that one they all seem to be here. */
async function settled(page: Page) {
  await page.waitForFunction(() => !(window as any).__map.isMoving());
  await frames(page);
  await page.waitForFunction(() => ["lad", "msoa", "lsoa"].every((s) => (window as any).__map.isSourceLoaded(s)));
  await frames(page);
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

/** The name of the area drawn at a point of the map, read from the map itself. With an area
 * open its tier has to be said: small areas are found from below the zoom that shows them. */
const nameAt = (page: Page, { x, y }: { x: number; y: number }, ...tiers: string[]) =>
  page.evaluate(
    ([at, layers]) => (window as any).__map.queryRenderedFeatures(at, { layers })[0]?.properties.name as string | undefined,
    [[x, y], (tiers.length ? tiers : ["lad", "msoa", "lsoa"]).map((tier) => `${tier}-fill`)] as const,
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

  // On its way to another city the map says nothing of the area it left, nor of those it
  // passes: at no frame, once the page has drawn the start of the flight
  const flight = await page.evaluate(
    (center) =>
      new Promise<{ frames: number; named: number }>((done) => {
        const map = (window as any).__map;
        const seen = { frames: 0, named: 0 };
        map.easeTo({ center, zoom: 12, duration: 3000 });
        const start = performance.now();
        const look = () => {
          if (!map.isMoving()) return done(seen);
          if (performance.now() - start > 500) {
            seen.frames++;
            if (document.querySelector('[data-testid="map-hover"]')) seen.named++;
          }
          requestAnimationFrame(look);
        };
        look();
      }),
    EDINBURGH,
  );
  expect(flight.frames).toBeGreaterThan(2);
  expect(flight.named).toBe(0);
  await settled(page);
  await expect(hover).toHaveText(new RegExp(`^${literal((await nameAt(page, at))!)} · Safety: `));

  // And the pointer leaving the map takes the text with it
  await page.mouse.move(5, 5);
  await expect(hover).toBeHidden();
});

test("with an area open the neighbourhoods' map still answers for neighbourhoods", async ({ page }) => {
  // The open area's outline loads the small areas' shapes from below the zoom that they are
  // coloured at (#362), and the hover and the click took those (#564)
  await open(page, hash({ p: "balanced", s: LSOA }));
  await expect(page.getByTestId("area-profile")).toBeVisible({ timeout: 30_000 });
  await look(page, LEEDS, 9.3);
  await expect(page.getByTestId("legend-tier")).toHaveText(en.Legend.level.msoa);
  const at = await pointAtCentre(page);
  const drawn = (await nameAt(page, at, "msoa"))!;
  expect(drawn).toBeTruthy();
  await expect(page.getByTestId("map-hover")).toHaveText(new RegExp(`^${literal(drawn)}: better than \\d+% of `));
  expect(await page.evaluate(() => (window as any).__map.getCanvas().style.cursor)).toBe("pointer");
  // The outline itself is where it was
  expect(await marked(page)).toEqual([LSOA]);

  // A click goes nearer, and the card stays that of the area that was open
  await page.mouse.down();
  await page.mouse.up();
  await expect.poll(() => page.evaluate(() => (window as any).__map.getZoom()), { timeout: 10_000 }).toBeCloseTo(10.5);
  await settled(page);
  expect(decodeURIComponent(page.url())).toContain(`"s":"${LSOA}"`);
  // From there on it is the small areas that answer
  await expect(page.getByTestId("map-hover")).toHaveText(new RegExp(`^${literal((await nameAt(page, at))!)}: better than \\d+% of `));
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

test("a council's hover is an average, a neighbourhood's is its own place, and the legend names the tier drawn", async ({ page }) => {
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
  await expect(legend).not.toContainText("average");
  await expect(hover).toHaveText(/^[^:]+: better than \d+% of (neighbourhoods in|the demo's areas)/);
  await look(page, LEEDS, 11);
  await expect(legend).toContainText(en.Legend.level.lsoa);
  await expect(hover).toHaveText(/^Leeds \d+\w: better than \d+% of /);
  // Northern Ireland has no tier between: its areas are the same ones at both zooms, and the
  // legend says so of all in view, or of its own where others are beside them
  const mixed = en.Legend.level.msoaMixed.replace("{coverageIn}", en.Nations.in_N);
  await look(page, BELFAST, 8);
  await expect(hover).toHaveText(/^[^:]+: better than \d+% of /);
  await look(page, [-6.5, 54.8], 9.3);
  await expect(legend.getByTestId("legend-tier")).toHaveText(en.Legend.level.msoaOwn);
  // On a layer that Northern Ireland has no data for, its areas have no figure at all
  await page.getByTestId("tab-weights").click();
  await page.getByTestId("layer-select").selectOption("theme:education");
  await expect(legend.getByTestId("legend-tier")).toHaveText(en.Legend.level.msoa);
  await page.getByTestId("layer-select").selectOption("overall");
  await look(page, [-6.2, 53.9], 7.6);
  await expect(legend.getByTestId("legend-tier")).toHaveText(mixed);
  await look(page, LEEDS, 8);
  await expect(legend.getByTestId("legend-tier")).toHaveText(en.Legend.level.msoa);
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
  await expect(panel.getByTestId("resolved-from")).not.toContainText("LS6");

  // The map went to Edinburgh and the card stayed Leeds's (#353)
  await choose(page, "Edinburgh", "Council area");
  await expect(panel.getByTestId("area-profile")).toHaveCount(0);
  await expect(panel).toHaveText(en.AreaPanel.emptyFor.replace("{name}", "City of Edinburgh"));
  // Neither the address nor the map keeps the old area
  expect(decodeURIComponent(page.url())).not.toContain('"s":');
  const outlined = await page.evaluate(() =>
    JSON.stringify(["lad", "msoa", "lsoa"].map((tier) => (window as any).__map.getFilter(`${tier}-highlight`))),
  );
  expect(outlined).toContain("S12000036");
  expect(outlined).not.toMatch(/E01\d{6}/);

  // Once the assistant has marked something else, the line is not about the council any more
  await reply(page, { highlighted: ["E02002373"], selected: null });
  await expect.poll(() => page.evaluate(() => JSON.stringify((window as any).__map.getFilter("msoa-highlight")))).toContain("E02002373");
  await page.getByTestId("tab-area").click();
  await expect(panel).toHaveText(en.AreaPanel.empty);

  // A small area chosen next has its card, with nothing of the council in it
  await choose(page, "EH3 9SR", en.Search.kinds.postcode);
  await expect(panel.getByTestId("area-profile")).toBeVisible({ timeout: 30_000 });
  await expect(panel).not.toContainText(en.AreaPanel.emptyFor.split(": ")[1]);
});

test("a county chosen in the search box leaves neither a card nor an outline behind", async ({ page }) => {
  await open(page);
  const panel = page.locator("#panel-area");
  const outlined = () =>
    page.evaluate(() => JSON.stringify(["lad", "msoa", "lsoa"].map((tier) => (window as any).__map.getFilter(`${tier}-highlight`))));
  // The list says "County", in the page's language, and not the API's word for it
  const input = page.getByTestId("search").locator("input");
  await input.fill("West Yorkshire");
  await expect(page.getByRole("option").first()).toHaveText(`West Yorkshire${en.Search.kinds.county}`, { timeout: 15_000 });
  // After a small area's card, and after a council, which the map outlines
  await choose(page, "LS6 3AA", en.Search.kinds.postcode);
  await expect(panel.getByTestId("area-profile")).toBeVisible({ timeout: 30_000 });
  await choose(page, "Edinburgh", "Council area");
  await expect.poll(outlined).toContain("S12000036");
  await choose(page, "West Yorkshire", en.Search.kinds.county);
  await expect(panel).toHaveText(en.AreaPanel.emptyFor.replace("{name}", "West Yorkshire"));
  await expect.poll(outlined).not.toMatch(/[ESWNI]\d{8}/);
  // It has no code to outline, but the map goes there
  await expect
    .poll(() => page.evaluate(() => { const at = (window as any).__map.getCenter(); return Math.abs(at.lng + 1.6) < 0.6 && Math.abs(at.lat - 53.7) < 0.4; }), { timeout: 15_000 })
    .toBe(true);
  // A region is said and outlined by its name, and has no card either
  await choose(page, "Yorkshire", en.Search.kinds.region);
  await expect(panel).toHaveText(en.AreaPanel.emptyFor.replace("{name}", "Yorkshire and The Humber"));
  await expect(panel.getByTestId("area-profile")).toHaveCount(0);
});

test("a card opened by a district or a place says what was searched for", async ({ page }) => {
  await open(page);
  const line = page.locator("#panel-area").getByTestId("resolved-from");
  await choose(page, "LS6", en.Search.kinds.postcode_district);
  // What was asked for, then the neighbourhood in the card's title
  await expect(line).toHaveText(/^This is one small area of LS6\. [^.]+ scores \d+ as a whole\.$/, { timeout: 30_000 });
  // A suburb is its neighbourhood, whose name says it already (#256)
  const other = page.locator("#panel-area").getByTestId("other-level");
  await choose(page, "Headingley", en.Search.types.suburb);
  await expect(other).toContainText("the small area at the centre of Headingley (scores ", { timeout: 30_000 });
  await expect(line).toHaveCount(0);
  // A village is in a neighbourhood of another name, and the press leads to the small area that
  // it is in, and not to the one in the middle of the neighbourhood
  const found = page.waitForResponse((r) => r.url().includes("/api/v1/search") && r.url().includes("Bramhope"));
  const asked = page.waitForResponse((r) => /\/api\/v1\/areas\/E02/.test(r.url()) && r.url().includes("place="));
  await choose(page, "Bramhope", en.Search.types.village);
  await expect(line).toHaveText("The centre of Bramhope is in this neighbourhood.", { timeout: 30_000 });
  await expect(other).toContainText("the small area at the centre of Bramhope (scores ");
  const village = (await (await found).json()).find((p: { place_type: string }) => p.place_type === "Village");
  expect((await (await asked).json()).centre_part.code).toBe(village.lsoa21cd);
  // The same small area clicked on the map is not an answer to that search
  await page.getByTestId("tab-weights").click();
  await look(page, [-1.5433, 53.8288], 13);
  const box = (await page.getByTestId("map").boundingBox())!;
  await page.mouse.click(box.x + box.width / 2, box.y + box.height / 2);
  await expect(page.locator("#panel-area").getByTestId("area-profile")).toContainText("Chapel Allerton", { timeout: 30_000 });
  await expect(line).toHaveText(/^This is one small area of Chapel Allerton/);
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

test("a build without Ireland says nothing of Eircodes", async ({ page }) => {
  await page.route("**/data/manifest.json*", async (route) => {
    const response = await route.fetch();
    const manifest = await response.json();
    manifest.geography.active = manifest.geography.active.filter((nation: string) => nation !== "I");
    await route.fulfill({ response, json: manifest });
  });
  await open(page);
  await page.getByTestId("search").locator("input").fill("D02 X285");
  const list = page.getByRole("listbox");
  // "No matches", in the words of the build or of the demo
  await expect(list).toContainText(/No matches|demo/i, { timeout: 15_000 });
  await expect(list).not.toContainText("Eircode");
});

test("a neighbourhood has the place on the map that it has on its card", async ({ page }) => {
  test.setTimeout(120_000);
  const card = page.waitForRequest("**/api/v1/areas/**");
  await open(page, hash({ p: "balanced", s: LSOA }));
  const api = (await card).url().split("/areas/")[0];
  // Some of each nation's that are in view, with the one under the mouse
  const codes: string[] = [];
  for (const city of [LEEDS, [-3.18, 51.49], EDINBURGH, BELFAST, [-6.26, 53.35]] as [number, number][]) {
    await look(page, city, 9);
    const inView = await page.evaluate(() => (window as any).__map.queryRenderedFeatures({ layers: ["msoa-fill"] }).map((f: { id: string }) => f.id) as string[]);
    const all = [...new Set(inView)].sort();
    codes.push(...all.filter((_, i) => i % Math.ceil(all.length / 12) === 0));
  }
  expect(new Set(codes.map((code) => code[0]))).toEqual(new Set("EWSNI"));

  type Place = Record<"percentile" | "percentile_nation" | "percentile_urban_rural", number | null>;
  const safety = { uk: "percentile", nation: "percentile_nation", urban_rural: "percentile_urban_rural" } as const;
  let [same, all] = [0, 0];
  for (const { p, w } of [{ p: "family", w: {} }, { p: "balanced", w: { safety: 3, education: 0.25 } }]) {
    const cards = new Map<string, Record<string, number | null> & { themes: (Place & { theme: string })[] }>();
    for (const code of codes) {
      const reply = await page.request.get(`${api}/areas/${code}`, { params: { preset: p, theme_weights: JSON.stringify(w) } });
      if (reply.ok()) cards.set(code, await reply.json());
    }
    expect(cards.size).toBeGreaterThan(30);
    for (const [c, key] of Object.entries(safety)) for (const l of ["overall", "theme:safety"]) {
      const before = await page.evaluate(() => performance.getEntriesByName("lix-recolour").length);
      await page.evaluate((view) => void (location.hash = encodeURIComponent(JSON.stringify(view))), { p, w, l, ...(c === "uk" ? {} : { c }) });
      await page.waitForFunction((n) => performance.getEntriesByName("lix-recolour").length > n, before);
      const places = await page.evaluate((ids) => ids.map((id) => (window as any).__map.getFeatureState({ source: "msoa", sourceLayer: "msoa", id }).v as number | null), [...cards.keys()]);
      [...cards].forEach(([code, card], i) => {
        const said = l === "overall" ? card[`overall_${key}`] : card.themes.find(({ theme }) => theme === "safety")![key];
        const place = places[i] == null ? null : Math.min(99, Math.floor(places[i] + 0.5));
        const what = `${code}, ${p}, ${c}, ${l}: ${place} on the map, ${said} on the card`;
        if (said === null || place === null) return expect(place, what).toBe(said);
        // The page's copy of the data has two decimals, which now and then moves one by a place
        expect(Math.abs(place - said), what).toBeLessThanOrEqual(1);
        all++;
        if (place === said) same++;
      });
    }
  }
  expect(same / all).toBeGreaterThan(0.95);
});

test("a neighbourhood has the place on a measure's map that the explanation of its score has", async ({ page }) => {
  const card = page.waitForRequest("**/api/v1/areas/**");
  await open(page, hash({ p: "balanced", s: LSOA }));
  const api = (await card).url().split("/areas/")[0];
  await look(page, LEEDS, 9);
  const inView = await page.evaluate(() => (window as any).__map.queryRenderedFeatures({ layers: ["msoa-fill"] }).map((f: { id: string }) => f.id) as string[]);
  const some = [...new Set(inView)].sort().filter((_, i, all) => i % Math.ceil(all.length / 24) === 0);

  type Places = { id: string; percentile: number | null; percentile_nation: number | null; percentile_urban_rural: number | null };
  const told = new Map<string, Map<string, Places>>();
  for (const code of some) {
    const reply = await page.request.get(`${api}/explain/${code}`);
    if (!reply.ok()) continue; // the demo draws some of its cities' neighbours, without data
    const why = await reply.json();
    told.set(code, new Map(why.contributions.flatMap((c: { indicators: Places[] }) => c.indicators).map((v: Places) => [v.id, v])));
  }
  const codes = [...told.keys()];
  expect(codes.length).toBeGreaterThan(8);
  // One that is ranked within each nation on every setting, one of three nations, and two where
  // many areas are level, which the third decimal set apart (#668)
  for (const id of ["crime_violence", "rail_service", "gp_quality", "no2"]) {
    for (const [c, key] of [["uk", "percentile"], ["nation", "percentile_nation"], ["urban_rural", "percentile_urban_rural"]] as const) {
      const before = await page.evaluate(() => performance.getEntriesByName("lix-recolour").length);
      await page.evaluate((view) => void (location.hash = encodeURIComponent(JSON.stringify(view))), { l: `indicator:${id}`, ...(c === "uk" ? {} : { c }) });
      await page.waitForFunction((n) => performance.getEntriesByName("lix-recolour").length > n, before);
      const places = await page.evaluate((ids) => ids.map((of) => (window as any).__map.getFeatureState({ source: "msoa", sourceLayer: "msoa", id: of }).v as number | null), codes);
      const onMap = places.map((v) => (v == null ? null : Math.min(99, Math.floor(v + 0.5))));
      expect(onMap, `${id}, ${c}`).toEqual(codes.map((code) => told.get(code)!.get(id)![key]));
    }
  }
});

test("the text of a neighbourhood says among which areas its place is", async ({ page }) => {
  // The demo's text speaks of "the demo's areas" for all of them: as on a full build here
  await page.route("**/manifest.json*", async (route) => {
    const reply = await route.fetch();
    await route.fulfill({ response: reply, json: { ...(await reply.json()), demo: undefined } });
  });
  await open(page);
  await page.getByTestId("tab-weights").click();
  const hover = page.getByTestId("map-hover");
  const layer = (id: string) => page.getByTestId("layer-select").selectOption(id);
  const against = (base: string) => page.getByTestId("compare-within").selectOption(base);
  await look(page, LEEDS, 9);
  await pointAtCentre(page);
  await expect(hover).toHaveText(/: better than \d+% of neighbourhoods in the UK and Ireland$/);
  // A measure that three of the nations have
  await layer("indicator:rail_service");
  await expect(hover).toHaveText(/: better than \d+% of neighbourhoods in England, Wales and Scotland$/);
  // And one that is ranked within each nation, on every setting
  await layer("indicator:crime_violence");
  for (const base of ["nation", "urban_rural", "uk"]) {
    await against(base);
    await expect(hover).toHaveText(/: better than \d+% of neighbourhoods in England$/);
  }

  // Northern Ireland's are its small areas, and have the place of those
  await layer("overall");
  await look(page, BELFAST, 9);
  await expect(hover).toHaveText(/^[^:]+: better than \d+% of the UK and Ireland$/);
  await against("nation");
  await expect(hover).toHaveText(/^[^:]+: better than \d+% of its nation$/);
  await layer("indicator:crime_violence");
  await expect(hover).toHaveText(/: better than \d+% of Northern Ireland$/);
});

test("the text of a neighbourhood and its card say the same of it", async ({ page }) => {
  await open(page);
  await page.getByTestId("tab-weights").click();
  await look(page, LEEDS, 9);
  const { x, y } = await pointAtCentre(page);
  const hover = page.getByTestId("map-hover");
  const code = await page.evaluate((at) => (window as any).__map.queryRenderedFeatures(at, { layers: ["msoa-fill"] })[0].id as string, [x, y]);
  const place = (text: string | null) => {
    const [, pct, among] = text!.match(/better than (\d+)% (of .*)$/)!;
    return { pct: Number(pct), among };
  };
  const view = (c?: string) => hash({ p: "balanced", s: code, ...(c ? { c } : {}) });
  for (const [base, among] of [["uk", ""], ["nation", "in England"], ["urban_rural", "similar urban/rural areas"]]) {
    await page.getByTestId("compare-within").selectOption(base);
    await expect(hover).toContainText(among);
    const onMap = place(await hover.textContent());
    const other = await page.context().newPage();
    await other.goto(view(base === "uk" ? undefined : base));
    const band = other.getByTestId("area-profile").getByTestId("band");
    await expect(band).toContainText("better than", { timeout: 30_000 });
    const onCard = place(await band.textContent());
    await other.close();
    expect(onCard.among).toBe(onMap.among);
    expect(Math.abs(onCard.pct - onMap.pct), `${onMap.pct} on the map, ${onCard.pct} on the card`).toBeLessThanOrEqual(1);
  }
});

// Each of these cards names a measure with many equals, on the demo and on a full build. Ireland
// compares its areas among themselves
for (const [what, code, zoom] of [["a small area", "E01011273", 11], ["a small area of Ireland", "I01016883", 11], ["a neighbourhood", "E02002347", 9]] as const) {
  test(`the text of ${what} and its card say how many are level with it`, async ({ page }) => {
    // Nitrogen dioxide was "better than 66%" where 33% are behind and the rest are level (#680)
    const tier = zoom > 10 ? "lsoa" : "msoa";
    const request = page.waitForRequest(`**/api/v1/areas/${code}*`);
    await open(page, hash({ p: "balanced", s: code }));
    const { centre, strengths, weaknesses } = await (await page.request.get((await request).url())).json();
    const measure = [...strengths, ...weaknesses].find((v) => v.level_with);
    expect(measure.better_than).toBeLessThan(measure.percentile);
    const named = page.locator("#panel-area").getByTestId("area-profile").locator(`[title^="${measure.label}: "]`);
    await expect(named).toBeVisible({ timeout: 30_000 });
    // The flight to the area is over before the map is moved
    await expect.poll(() => page.evaluate(() => (window as any).__map.getZoom()), { timeout: 20_000 }).toBeGreaterThan(9.6);
    await settled(page);
    await look(page, [centre.lon, centre.lat], zoom);
    const at = await page.evaluate(([id, fill]) => {
      const { width, height } = (window as any).__map.getCanvas().getBoundingClientRect();
      for (let r = 0; r < 80; r += 4)
        for (let a = 0; a < 6.3; a += 0.4) {
          const point = [width / 2 + r * Math.cos(a), height / 2 + r * Math.sin(a)];
          if ((window as any).__map.queryRenderedFeatures(point, { layers: [fill] })[0]?.id === id) return point;
        }
      return null;
    }, [code, `${tier}-fill`]);
    const box = (await page.getByTestId("map").boundingBox())!;
    const hover = page.getByTestId("map-hover");
    await page.getByTestId("tab-weights").click();
    await page.getByTestId("layer-select").selectOption(`indicator:${measure.id}`);
    for (const [base, of] of [["nation", "_nation"], ["urban_rural", "_urban_rural"], ["uk", ""]]) {
      await page.getByTestId("compare-within").selectOption(base);
      await page.mouse.move(box.x + at![0] - 1, box.y + at![1]);
      await page.mouse.move(box.x + at![0], box.y + at![1]);
      const equal = measure[`level_with${of}`];
      const said = measure[equal ? `better_than${of}` : `percentile${of}`];
      await expect(hover).toHaveText(new RegExp(`better than ${said}% of ((?!, level with).)*${equal ? `, level with ${equal}%` : ""}$`));
    }
    const text = (await hover.textContent())!.split(" · ")[1];
    await page.getByTestId("tab-area").click();
    expect(await named.getAttribute("title")).toBe(text);
  });
}

test("the text of a council says how many are level with its small areas on average", async ({ page }) => {
  await open(page, hash({ p: "balanced", l: "indicator:rail_service" }));
  await look(page, LEEDS, 6.5);
  const { x, y } = await pointAtCentre(page);
  const hover = page.getByTestId("map-hover");
  await expect(hover).toHaveText(/its small areas average better than \d+% of .*, level with \d+%$/);
  const [, behind, level] = (await hover.textContent())!.match(/better than (\d+)%.* level with (\d+)%$/)!;
  // Its colour is the middle of the two, and weighs the small areas by their residents: without
  // these it is more than a point away
  const colour = await page.evaluate((at) => {
    const map = (window as any).__map;
    const { id } = map.queryRenderedFeatures(at, { layers: ["lad-fill"] })[0];
    return map.getFeatureState({ source: "lad", sourceLayer: "lad", id }).v as number;
  }, [x, y]);
  expect(Math.abs(Number(behind) + Number(level) / 2 - colour)).toBeLessThanOrEqual(0.51);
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

/** Stands in for the basemap's server, which can be told to be down: "all" of it, or its
 * "tiles" with the style still in the browser's cache. */
async function basemapServer(page: Page, down: "all" | "tiles" | null) {
  const server = { down, styles: 0 };
  const host = "https://tiles.openfreemap.org";
  await page.route(`${host}/**`, async (route) => {
    const { pathname } = new URL(route.request().url());
    const style = pathname.startsWith("/styles/");
    if (style) server.styles++;
    if (server.down === "all" || (server.down && !style)) return route.abort("connectionrefused");
    if (style) {
      const colour = pathname.endsWith("dark") ? "#0c0c0c" : "#f2f3f0";
      return route.fulfill({
        json: {
          version: 8,
          glyphs: `${host}/fonts/{fontstack}/{range}.pbf`,
          sources: { openmaptiles: { type: "vector", url: `${host}/planet` } },
          layers: [
            { id: "background", type: "background", paint: { "background-color": colour } },
            { id: "road", type: "line", source: "openmaptiles", "source-layer": "transportation" },
            { id: "street", type: "symbol", source: "openmaptiles", "source-layer": "transportation_name", layout: { "text-field": ["get", "name"] } },
            { id: "sea", type: "symbol", source: "openmaptiles", "source-layer": "water_name", layout: { "text-field": "{name:latin}\n{name:nonlatin}" } },
            { id: "country", type: "symbol", source: "openmaptiles", "source-layer": "place", layout: { "text-field": ["get", "name:latin"] } },
            { id: "town", type: "symbol", source: "openmaptiles", "source-layer": "place", layout: { "text-field": ["get", "name:latin"] } },
            { id: "shield", type: "symbol", source: "openmaptiles", "source-layer": "transportation_name", layout: { "text-field": ["get", "ref"] } },
          ],
        },
      });
    }
    if (pathname === "/planet") {
      return route.fulfill({ json: { tilejson: "3.0.0", tiles: [`${host}/planet/{z}/{x}/{y}.pbf`], minzoom: 0, maxzoom: 14 } });
    }
    return route.fulfill({ status: 204 });
  });
  return server;
}

const areasInView = (page: Page) =>
  page.evaluate(() => (window as any).__map.queryRenderedFeatures({ layers: ["lad-fill", "msoa-fill", "lsoa-fill"] }).length as number);

const layerIds = (page: Page) =>
  page.evaluate(() => (window as any).__map.getStyle().layers.map((l: { id: string }) => l.id) as string[]);

test("without the background map the areas are there to use, and it comes in once its server answers", async ({ page }) => {
  const server = await basemapServer(page, "all");
  await open(page);
  const legend = page.getByTestId("legend");
  const missing = legend.getByText(en.Legend.noBasemap);
  await expect(missing).toBeVisible();
  // The map was a blank rectangle: the areas waited for a style that never came (#366)
  await look(page, LEEDS, 12);
  expect(await areasInView(page)).toBeGreaterThan(20);
  const value = await valueOf(page, LSOA);
  const box = (await page.getByTestId("map").boundingBox())!;
  await page.mouse.click(box.x + box.width / 2, box.y + box.height / 2);
  await expect(page.getByTestId("area-profile")).toBeVisible({ timeout: 30_000 });

  // The theme's colours do not wait for the background either: the legend had the new ones
  const fill = () => page.evaluate(() => JSON.stringify((window as any).__map.getPaintProperty("lsoa-fill", "fill-color")));
  const light = await fill();
  await page.getByTestId("theme-toggle").selectOption("dark");
  await expect.poll(fill).not.toBe(light);
  await expect(missing).toBeVisible();

  // Nobody reloads the page
  server.down = null;
  await expect(missing).toBeHidden({ timeout: 40_000 });
  await expect.poll(() => layerIds(page)).toContain("street");
  const order = await layerIds(page);
  // Over the background's roads, under its labels, with the outlines on top
  expect(order.indexOf("road")).toBeLessThan(order.indexOf("lad-fill"));
  expect(order.indexOf("lsoa-line")).toBeLessThan(order.indexOf("street"));
  expect(order.indexOf("street")).toBeLessThan(order.indexOf("lad-highlight"));
  expect(await page.evaluate(() => (window as any).__map.getPaintProperty("background", "background-color"))).toBe("#0c0c0c");
  // The same areas, coloured as they were
  expect(await areasInView(page)).toBeGreaterThan(20);
  expect(await valueOf(page, LSOA)).toBe(value);
});

test("a background map that is only in the browser's cache is said to be missing too", async ({ page }) => {
  // The style is kept for a day, so for who was here yesterday it answers with its server
  // down, and draws nothing
  const server = await basemapServer(page, "tiles");
  await open(page);
  const missing = page.getByTestId("legend").getByText(en.Legend.noBasemap);
  await expect(missing).toBeVisible();
  server.down = null;
  await expect(missing).toBeHidden({ timeout: 40_000 });
  await expect.poll(() => page.evaluate(() => (window as any).__map.isSourceLoaded("openmaptiles"))).toBe(true);
  // Found, it is not asked for again
  const asked = server.styles;
  await page.waitForTimeout(5_000);
  expect(server.styles).toBe(asked);
});

/** Answers the next question with a view of the map, as a ranking or a comparison does. */
async function reply(page: Page, map: object) {
  await page.route(
    "**/api/copilotkit/**/run",
    async (route) => {
      const { threadId, runId, state } = route.request().postDataJSON();
      const events = [
        { type: "RUN_STARTED", threadId, runId },
        { type: "STATE_SNAPSHOT", snapshot: { ...state, map: { ...state.map, ...map } } },
        { type: "RUN_FINISHED", threadId, runId, outcome: { type: "success" } },
      ];
      await route.fulfill({
        contentType: "text/event-stream",
        body: events.map((e) => `data: ${JSON.stringify(e)}\n\n`).join(""),
      });
    },
    { times: 1 },
  );
  await page.getByTestId("tab-assistant").click();
  await send(page.getByTestId("chat").locator("textarea").first(), "Where?");
}

/** The areas marked on the map right now, by an outline or a dot in its frame. */
const marked = (page: Page) =>
  page.evaluate(() => {
    const m = (window as any).__map;
    const layers = m.getStyle().layers.map((l: { id: string }) => l.id).filter((id: string) => /-(highlight|dot)$/.test(id));
    const found = m.queryRenderedFeatures({ layers }).map((f: any) => f.properties.code ?? f.id);
    return [...new Set(found as string[])].sort();
  });

/** Small areas of Leeds, spread over the city. */
async function smallAreas(page: Page, count: number) {
  await look(page, LEEDS, 11);
  const codes = await page.evaluate(() => {
    const found = (window as any).__map.queryRenderedFeatures({ layers: ["lsoa-fill"] }).map((f: any) => String(f.id));
    return [...new Set(found as string[])].sort();
  });
  expect(codes.length).toBeGreaterThan(count * 5);
  return codes.filter((_, i) => i % Math.floor(codes.length / count) === 0).slice(0, count).sort();
}

const LEEDS_BOX = [-1.8, 53.7, -1.29, 53.95];

for (const [width, height] of [[1280, 800], [375, 667], [667, 375]]) {
  test(`every area of a ranking is marked where its flight lands, at ${width}×${height}`, async ({ page }) => {
    await page.setViewportSize({ width, height });
    await open(page);
    const codes = await smallAreas(page, 10);
    // Outlined from the first zoom their tiles have, not only from where they are coloured:
    // a small map lands between the two (#362)
    await reply(page, { highlighted: codes, bbox: LEEDS_BOX });
    await expect.poll(() => marked(page), { timeout: 20_000 }).toEqual(codes);
    await settled(page);
    expect(await marked(page)).toEqual(codes);
    // All of England and Wales: nothing of a small area is in the tiles there, a dot is
    await reply(page, { highlighted: codes, bbox: [-5.7, 50, 1.8, 55.8] });
    await page.waitForFunction(() => (window as any).__map.getZoom() < 7);
    await expect.poll(() => marked(page), { timeout: 20_000 }).toEqual(codes);
  });
}

test("neighbourhoods far apart are marked on a view of the whole country", async ({ page }) => {
  await open(page);
  // Headingley in Leeds and Cathays in Cardiff
  await reply(page, { highlighted: ["E02002373", "W02000394"] });
  expect(await page.evaluate(() => (window as any).__map.getZoom())).toBeLessThan(6);
  await expect.poll(() => marked(page), { timeout: 20_000 }).toEqual(["E02002373", "W02000394"]);
  // Zoomed in, the outline takes over from the dot
  await look(page, [-1.578, 53.82], 11);
  const dots = await page.evaluate(() => (window as any).__map.queryRenderedFeatures({ layers: ["msoa-dot", "lsoa-dot"] }).length);
  expect(dots).toBe(0);
  expect(await marked(page)).toEqual(["E02002373"]);
});

test("a flight leaves room for the areas on a map a few hundred pixels small", async ({ page }) => {
  // At 400% zoom a 1280×800 window is 320×200, and its map 90 px high: 60 px on each side
  // of the box is more than there is, and MapLibre did not fly at all
  await page.setViewportSize({ width: 320, height: 200 });
  await open(page);
  await reply(page, { bbox: LEEDS_BOX });
  await expect.poll(() => page.evaluate(() => (window as any).__map.getZoom()), { timeout: 10_000 }).toBeGreaterThan(6.5);
  expect(await page.evaluate(() => (window as any).__map.getBounds().contains([-1.55, 53.82]))).toBe(true);
});

const lng = (page: Page) => page.evaluate(() => (window as any).__map.getCenter().lng as number);

/** Takes the map east by most of its width, as a hand would. */
async function dragAway(page: Page) {
  const from = await lng(page);
  const box = (await page.getByTestId("map").boundingBox())!;
  // Between the welcome card and the edge, twice
  for (let i = 0; i < 2; i++) {
    await page.mouse.move(box.x + 760, box.y + 300);
    await page.mouse.down();
    await page.mouse.move(box.x + 400, box.y + 320, { steps: 8 });
    await page.mouse.up();
  }
  await settled(page);
  expect(Math.abs((await lng(page)) - from)).toBeGreaterThan(0.3);
}

test("a place asked for again takes the map back to it, and an answer about something else does not", async ({ page }) => {
  await open(page);
  await choose(page, "Leeds", "Council");
  await expect.poll(() => page.evaluate(() => (window as any).__map.getZoom())).toBeGreaterThan(8);
  await settled(page);
  const leeds = await lng(page);
  await dragAway(page);
  const elsewhere = await lng(page);

  // Every answer carries the whole view, whatever it is about: not a wish to go there (#285)
  await send(page.getByTestId("chat").locator("textarea").first(), "Use family weights please");
  await expect(page.getByText(en.Registry.weightsSet)).toBeVisible({ timeout: 30_000 });
  await page.waitForTimeout(1_200);
  expect(await lng(page)).toBeCloseTo(elsewhere, 5);

  // Choosing Leeds again did nothing, since the map had last flown there
  await choose(page, "Leeds", "Council");
  await expect.poll(() => lng(page), { timeout: 10_000 }).toBeCloseTo(leeds, 2);
});

test("an answer that goes on after its map leaves the map where the reader has moved it", async ({ page }) => {
  // The first tool shows Leeds, and every later one of the same answer sends that view again
  const later = gate();
  await replay(page, async function* (_n, { state }) {
    const shown = { ...state, map: { ...state.map, bbox: LEEDS_BOX } };
    yield { type: "STATE_SNAPSHOT", snapshot: shown };
    await later.passed;
    yield { type: "STATE_SNAPSHOT", snapshot: { ...shown, preset: "family" } };
  });
  await open(page);
  const opening = await lng(page);
  await send(page.getByTestId("chat").locator("textarea").first(), "Where in Leeds?");
  await expect.poll(() => lng(page), { timeout: 10_000 }).not.toBeCloseTo(opening, 1);
  await settled(page);
  await dragAway(page);
  const elsewhere = await lng(page);
  later.open();
  await expect.poll(() => decodeURIComponent(page.url())).toContain('"p":"family"');
  await page.waitForTimeout(1_200);
  expect(await lng(page)).toBeCloseTo(elsewhere, 5);
});

test("a demo city's button takes the map back to the city it was last taken to", async ({ page }) => {
  await open(page, "/", { welcome: true });
  test.skip(!(await page.getByTestId("demo-badge").isVisible()), "the cities are the demo's");
  const leeds = page.getByTestId("onboarding").getByRole("button", { name: "Leeds", exact: true });
  await leeds.click();
  await expect.poll(() => page.evaluate(() => (window as any).__map.getZoom())).toBeGreaterThan(8);
  await settled(page);
  const there = await lng(page);
  await dragAway(page);
  // The button showed pressed and the map stayed (#285)
  await leeds.click();
  await expect.poll(() => lng(page), { timeout: 10_000 }).toBeCloseTo(there, 2);
});

test("the same comparison asked for twice takes the map back to its areas", async ({ page }) => {
  await open(page);
  // Its answer sets the box, equal to the last one or not (#361)
  const comparison = { highlighted: ["E02002373"], bbox: [-3.3, 51.4, -1.5, 53.9] };
  await reply(page, comparison);
  await expect.poll(() => lng(page), { timeout: 10_000 }).toBeCloseTo(-2.4, 1);
  await settled(page);
  const compared = await lng(page);
  await dragAway(page);
  await reply(page, comparison);
  await expect.poll(() => lng(page), { timeout: 10_000 }).toBeCloseTo(compared, 2);
});

for (const [width, height] of [[1280, 800], [800, 900], [390, 844]]) {
  test(`the map's credits open clear of the legend and can be read in full, at ${width}×${height}`, async ({ page }) => {
    await page.setViewportSize({ width, height });
    await open(page);
    const credits = page.locator(".maplibregl-ctrl-attrib");
    const words = credits.locator(".maplibregl-ctrl-attrib-inner");
    // The map closes them while it loads, and leaves them alone from then on
    await expect(async () => {
      if (!(await words.isVisible())) await credits.locator(".maplibregl-ctrl-attrib-button").click();
      await page.waitForTimeout(300);
      expect(await words.isVisible()).toBe(true);
    }).toPass({ timeout: 15_000 });
    for (const theme of ["light", "dark"]) {
      await page.getByTestId("theme-toggle").selectOption(theme);
      await expect(page.locator("html")).toHaveClass(theme === "dark" ? /dark/ : /^((?!dark).)*$/);
      const [box, legend, map] = await Promise.all(
        [credits, page.getByTestId("legend"), page.getByTestId("map")].map(async (l) => (await l.boundingBox())!),
      );
      // Side by side or one over the other, and none of it off the map
      const beside = box.x >= legend.x + legend.width || legend.x >= box.x + box.width;
      const stacked = box.y + box.height <= legend.y || legend.y + legend.height <= box.y;
      expect(beside || stacked).toBe(true);
      expect(box.y).toBeGreaterThanOrEqual(map.y);
      expect(box.x).toBeGreaterThanOrEqual(map.x);
      // What does not fit is a scroll away, down to the last word
      expect(
        await words.evaluate((el) => {
          el.scrollTop = el.scrollHeight;
          const range = document.createRange();
          range.selectNodeContents(el);
          return Math.max(...[...range.getClientRects()].map((r) => r.bottom)) <= el.getBoundingClientRect().bottom + 1;
        }),
      ).toBe(true);
      await words.evaluate((el) => {
        el.scrollTop = 0;
      });
      const contrast = await credits.evaluate((el) => {
        const rgba = (colour: string) => (colour.match(/[\d.]+/g) ?? []).map(Number);
        const back = rgba(getComputedStyle(el).backgroundColor);
        const light = (c: number[]) => {
          const [r, g, b] = c.map((v) => (v / 255 <= 0.04045 ? v / 255 / 12.92 : ((v / 255 + 0.055) / 1.055) ** 2.4));
          return 0.2126 * r + 0.7152 * g + 0.0722 * b;
        };
        return Math.min(
          ...[el, ...el.querySelectorAll("a")].map((text) => {
            const [r, g, b, a = 1] = rgba(getComputedStyle(text).color);
            const seen = [r, g, b].map((v, i) => v * a + back[i] * (1 - a));
            const [hi, lo] = [light(seen), light(back.slice(0, 3))].sort((x, y) => y - x);
            return (hi + 0.05) / (lo + 0.05);
          }),
        );
      });
      expect(contrast, theme).toBeGreaterThan(4.5);
    }
  });
}

test("the map's credits are on top of a legend that is unfolded on a phone", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await open(page);
  const credits = page.locator(".maplibregl-ctrl-attrib");
  const words = credits.locator(".maplibregl-ctrl-attrib-inner");
  await page.getByTestId("legend-toggle").click();
  await expect(page.getByTestId("legend-body")).toBeVisible();
  await expect(async () => {
    if (!(await words.isVisible())) await credits.locator(".maplibregl-ctrl-attrib-button").click();
    await page.waitForTimeout(300);
    expect(await words.isVisible()).toBe(true);
  }).toPass({ timeout: 15_000 });
  const [box, legend] = await Promise.all([words, page.getByTestId("legend")].map(async (l) => (await l.boundingBox())!));
  const [left, right] = [Math.max(box.x, legend.x), Math.min(box.x + box.width, legend.x + legend.width)];
  const [top, bottom] = [Math.max(box.y, legend.y), Math.min(box.y + box.height, legend.y + legend.height)];
  // They do share a part of the map; what is seen and pressed there is the credits
  expect(Math.min(right - left, bottom - top)).toBeGreaterThan(20);
  const over = await page.evaluate(
    ([x, y]) => Boolean(document.elementFromPoint(x, y)?.closest(".maplibregl-ctrl-attrib")),
    [(left + right) / 2, (top + bottom) / 2],
  );
  expect(over).toBe(true);
});

test("the map takes its colours from a scores file that first came cut short", async ({ page }) => {
  // Chromium's cache in a private window gave ranges of the file back empty, with the status
  // and the length of whole ones, and the map had measures with no data or no colours (#500)
  let whole = 0;
  await page.route("**/data/scores.parquet*", async (route) => {
    const reply = await route.fetch();
    const body = await reply.body();
    const ranged = "range" in route.request().headers();
    if (!ranged) whole++;
    const cut = ranged ? Buffer.alloc(0) : whole === 1 ? body.subarray(0, body.length / 2) : body;
    await route.fulfill({ status: reply.status(), headers: { "access-control-allow-origin": "*" }, body: cut });
  });
  await open(page);
  expect(await valueOf(page, LSOA)).toBeGreaterThan(0);
  expect(whole).toBe(2);
});

/** The Area card of a small area, as a click on the map opens it. */
async function openCard(page: Page, code: string, view: object = {}) {
  await open(page, hash({ ...view, s: code }));
  if (!(await page.getByTestId("area-profile").isVisible())) await page.getByTestId("tab-area").click();
  const card = page.getByTestId("area-profile");
  await expect(card).toBeVisible({ timeout: 30_000 });
  return card;
}

// A card had its neighbourhood's name over one small area's figures, and only
// a card that was asked for by name said so (#404)
for (const [where, code, view] of [
  ["England", LSOA, {}],
  ["England under changed weights", LSOA, { p: "family", w: { safety: 3 } }],
  ["Northern Ireland, where it is the council", "N21000161", {}],
] as const) {
  test(`a clicked area's card gives the score of the place it is in, as a comparison does: ${where}`, async ({ page, request }) => {
    const asked = page.waitForResponse((r) => r.url().includes(`/api/v1/areas/${code}`) && r.ok());
    const card = await openCard(page, code, view);
    const area = await (await asked).json();
    // The same weights and language, of the place and not of the small area
    const compare = new URL((await asked).url());
    compare.pathname = "/api/v1/compare";
    compare.searchParams.append("areas", area.neighbourhood ? area.msoa21cd : area.local_authority);
    compare.searchParams.append("areas", code);
    const [place] = (await (await request.get(compare.href)).json()).areas;
    await expect(card.getByTestId("resolved-from")).toHaveText(
      `This is one small area of ${place.name}, which scores ${place.overall.toFixed(0)} as a whole.`,
    );
  });
}

for (const [width, height] of [[1400, 900], [390, 844]]) {
  test(`an area is saved from its card's first row, at ${width}×${height}`, async ({ page }) => {
    await page.setViewportSize({ width, height });
    const card = await openCard(page, LSOA);
    const save = card.getByRole("button", { name: en.Profile.addToShortlist });
    // Under 22 figures it took a scroll of the whole card to save each area (#404)
    await expect(save).toBeInViewport();
    const [title, star] = [(await card.getByRole("heading").boundingBox())!, (await save.boundingBox())!];
    expect(star.x).toBeGreaterThan(title.x + title.width);
    expect(star.y).toBeLessThan(title.y + title.height);
    expect(Math.min(star.width, star.height)).toBeGreaterThanOrEqual(24);
    // The title keeps room to be read beside the three of them
    expect(title.width).toBeGreaterThan(180);
    await save.click();
    await expect(page.getByTestId("tab-shortlist")).toContainText("1");
    await expect(card.getByRole("button", { name: en.Profile.inShortlist })).toBeVisible();
  });
}

test("every name on the map follows a change of language", async ({ page }) => {
  await basemapServer(page, null);
  await open(page);
  /** The language each layer of names asks the tiles for, by layer. */
  const languages = () =>
    page.evaluate(() => {
      const map = (window as any).__map;
      const asked: Record<string, string> = {};
      for (const { id, type } of map.getStyle().layers) {
        if (type !== "symbol" || map.getLayoutProperty(id, "visibility") === "none") continue;
        const field = JSON.stringify(map.getLayoutProperty(id, "text-field") ?? "");
        if (field.includes("name")) asked[id] = /name:(?!latin|nonlatin)(\w+)/.exec(field)?.[1] ?? "none";
      }
      return asked;
    });
  await expect.poll(async () => Object.keys(await languages())).toEqual(expect.arrayContaining(["street", "sea", "country", "lix-place-city"]));
  for (const [locale, language] of [["cy", "cy"], ["gd", "gd"], ["en", "en"]]) {
    await page.getByTestId("locale-toggle").selectOption(locale);
    // Our own names changed and the basemap's stayed: "Llundain" beside "United Kingdom" (#374)
    await expect.poll(async () => [...new Set(Object.values(await languages()))]).toEqual([language]);
  }
  // The basemap's towns stay hidden under ours, and a road's number is no name
  const left = await languages();
  expect(left).not.toHaveProperty("town");
  expect(left).not.toHaveProperty("shield");
});
