import { type Page, expect, test } from "@playwright/test";
import en from "../messages/en.json" with { type: "json" };
import { send } from "./send";
import { LIMIT, type Pair, another, ratioOf } from "./speed";

// A known LSOA (Leeds 034A, Chapel Allerton) to watch the map colour of; it is in both
// the full build and the demo dataset (Leeds + Brighton) CI runs on
const LSOA = "E01011350";

async function mapReady(page: Page) {
  await page.goto("/");
  await expect(page.getByTestId("legend")).toBeVisible({ timeout: 30_000 });
  await page.waitForFunction(
    (code) => {
      const m = (window as any).__map;
      return (
        m &&
        m.getSource("lsoa") &&
        m.getFeatureState({ source: "lsoa", sourceLayer: "lsoa", id: code })
          ?.v != null
      );
    },
    LSOA,
    { timeout: 30_000 },
  );
}

/** Whether the data is the demo dataset (CI's, and `make up-demo`'s) rather than a full
 * build: the header says so once the manifest is in, which mapReady waits for. */
const onDemo = (page: Page) => page.getByTestId("demo-badge").isVisible();

const featureValue = (page: Page, code: string) =>
  page.evaluate(
    (c) =>
      (window as any).__map.getFeatureState({
        source: "lsoa",
        sourceLayer: "lsoa",
        id: c,
      })?.v,
    code,
  );

async function ask(page: Page, text: string) {
  await send(page.getByTestId("chat").locator("textarea").first(), text);
}

test("moving a weight slider recolours the map", async ({ page }) => {
  await mapReady(page);
  const before = await featureValue(page, LSOA);
  await page.getByTestId("tab-weights").click();
  // Only safety counts
  for (const theme of [
    "environment",
    "health",
    "education",
    "transport",
    "amenities",
    "housing",
    "community",
    "climate",
  ]) {
    await page.getByTestId(`weight-${theme}`).fill("0");
  }
  await expect.poll(() => featureValue(page, LSOA)).not.toBe(before);
});

// A limit in milliseconds said more of the machine than of the page (#563): 170 ms on a quiet Mac
// were 350 on a busy one, with the same code. So the work is counted, and its time is set against
// other work of the same size in the same page
test("recolouring all areas is fast", async ({ page }) => {
  test.setTimeout(240_000);
  await mapReady(page);
  await page.getByTestId("tab-weights").click();
  await page.evaluate(() => {
    const map = (window as any).__map;
    const set = map.setFeatureState;
    const coloured: string[] = ((window as any).__coloured = []);
    map.setFeatureState = function (area: { source: string; id: string }, state: object) {
      if ("v" in state) coloured.push(`${area.source} ${area.id}`);
      return set.call(this, area, state);
    };
  });
  const recolourings = () => page.evaluate(() => performance.getEntriesByName("lix-recolour").length);
  const pairs: Pair[] = [];
  while (another(pairs)) {
    const before = await recolourings();
    await page.evaluate(() => void ((window as any).__coloured.length = 0));
    await page.getByTestId("weight-safety").fill(["3", "1", "2"][pairs.length % 3]);
    await expect.poll(recolourings, { timeout: 30_000 }).toBeGreaterThan(before);
    await page.waitForTimeout(500);
    expect(await recolourings(), "recolourings of one move").toBe(before + 1);
    const { areas, twice, work, yardstick } = await page.evaluate(() => {
      const coloured = (window as any).__coloured as string[];
      const areas = coloured.filter((area) => area.startsWith("lsoa ")).length;
      const last = (name: string) => performance.getEntriesByName(name).at(-1)!.duration;
      // Each area's number, twenty times over, put in order: ten times, for the shortest to be its
      // true time. Once with each move, 3 of 38 runs on GitHub had so slow a yardstick that a page
      // three times as slow would have passed (#688)
      const sorting = Array.from({ length: 10 }, () => {
        const start = performance.now();
        const values = new Float64Array(areas);
        for (let round = 0, x = 1; round < 20; round++) {
          for (let i = 0; i < areas; i++) values[i] = x = (x * 16_807) % 2_147_483_647;
          values.sort();
        }
        return performance.now() - start;
      });
      return { areas, twice: coloured.length - new Set(coloured).size, work: last("lix-score") + last("lix-rank") + last("lix-recolour"), yardstick: Math.min(...sorting) };
    });
    expect(areas).toBeGreaterThan(100);
    expect(twice, "areas coloured more than once in one move").toBe(0);
    pairs.push({ work, yardstick });
  }
  const ratio = ratioOf(pairs);
  const ms = (of: keyof Pair) => pairs.map((p) => Math.round(p[of])).join(" ");
  console.log("recolouring ms", ms("work"), "| yardstick ms", ms("yardstick"), "| ratio", ratio.toFixed(2));
  // 1.7 to 2.4 on the demo and on a full build: on an idle Mac, beside twenty busy programs and at a
  // sixth of its speed. Made 1.5 times as slow the page passes, at 1.75 one run in three fails, and
  // at twice as slow every run, idle and busy. GitHub's machines have a lower ratio, and by the
  // pairs of those 38 runs it takes some 2.5 there
  expect(ratio).toBeLessThan(LIMIT);
});

test("the assistant's set_weights moves the sliders", async ({ page }) => {
  await mapReady(page);
  await ask(page, "Use family weights please");
  await expect(page.getByText(en.Registry.weightsSet)).toBeVisible({
    timeout: 30_000,
  });
  await page.getByTestId("tab-weights").click();
  await expect(page.getByTestId("preset-select")).toHaveValue("family");
  // Family preset weights education 2.5
  await expect(page.getByTestId("weight-education")).toHaveValue("2.5");
});

test("the chat input keeps the focus after the first message and has no dead + button", async ({ page }) => {
  await mapReady(page);
  // The add menu had nothing to offer and only ever rendered disabled (#231)
  await expect(page.getByTestId("copilot-add-menu-button")).toHaveCount(0);
  // The first message swaps the welcome layout for the chat layout and a new input (#231)
  await ask(page, "Use family weights please");
  await expect(page.getByText(en.Registry.weightsSet)).toBeVisible({ timeout: 30_000 });
  await expect(page.getByTestId("chat").locator("textarea").first()).toBeFocused();
});

test("a ranking renders a card and outlines the areas on the map", async ({
  page,
}) => {
  await mapReady(page);
  await ask(page, "What are the best areas in Leeds?");
  const card = page.getByTestId("ranked-list");
  await expect(card).toBeVisible({ timeout: 30_000 });
  await expect(card.locator("li")).toHaveCount(5);
  await expect
    .poll(() =>
      page.evaluate(() =>
        JSON.stringify((window as any).__map.getFilter("msoa-highlight")),
      ),
    )
    .toMatch(/E02\d{6}/);
  // Clicking a result selects it and opens nothing else in the chat
  await card.locator("li button").first().click();
  await expect
    .poll(() => page.evaluate(() => (window as any).__map.getZoom()))
    .toBeGreaterThan(10);
});

test("a county's ranking says which councils it took in", async ({ page }) => {
  await mapReady(page);
  const demo = await onDemo(page);
  await ask(page, "What are the best areas in West Yorkshire?");
  const card = page.getByTestId("ranked-list").first();
  await expect(card.locator("li")).toHaveCount(5, { timeout: 30_000 });
  // The demo has one of its five councils; RankedList.test.ts has Yorkshire's sixteen (#413)
  const covers = card.getByTestId("covers");
  await expect(covers).toContainText(demo ? "Covers 1 council: Leeds" : "Covers 5 councils");
  if (!demo) {
    await covers.locator("summary").click();
    await expect(covers.getByText("Bradford · Calderdale · Kirklees · Leeds · Wakefield")).toBeVisible();
  }
});

test("a ranking cut inside a tie says how many areas have the last one's figure", async ({ page }) => {
  await mapReady(page);
  // Eight of Belfast's areas have no one over the noise threshold; five are listed (#334)
  await ask(page, "Which areas have the least noise in Belfast?");
  const card = page.getByTestId("ranked-list").first();
  await expect(card.locator("li")).toHaveCount(5, { timeout: 30_000 });
  await expect(card.getByTestId("tie-note")).toHaveText(
    "Before rounding, 8 areas have exactly the same figure as the last one here; 5 of them are listed.",
  );
});

test("a comparison across a border marks the rows that are not one measure, and no others, and says why", async ({ page }) => {
  await mapReady(page);
  await ask(page, "Compare Headingley and Cathays");
  const card = page.getByTestId("comparison").first();
  await expect(card).toBeVisible({ timeout: 30_000 });
  const mark = page.getByTestId("across-nations-mark");
  // Three are of each nation's own deprivation index, and a school in Wales has no grade or
  // results of its own
  const own = ["Income deprivation", "Health and disability", "Good secondary schools nearby", "Housing condition"];
  await expect(card.getByRole("row").filter({ has: mark }).locator("td:first-child")).toHaveText(own.map((label) => `${label} †`));
  // These come from one source for both (#332)
  for (const label of ["Typical house price", "Overall connectivity", "Violent and sexual offences"]) {
    await expect(card.getByRole("row", { name: label }), label).toHaveCount(1);
    await expect(card.getByRole("row", { name: label }).getByTestId("across-nations-mark"), label).toHaveCount(0);
  }
  const why = card.getByTestId("across-nations");
  await expect(why.locator("summary")).toContainText(en.Comparison.acrossNations);
  await why.locator("summary").click();
  const [index, schools] = [/England: English Indices.* Wales: Welsh Index of Multiple Deprivation/, /England: .* Wales: Schools in Wales/];
  await expect(why.locator("li")).toContainText([index, index, schools, index]);
  await expect(why.locator("li")).toContainText(own);
});

test("area profile, comparison and pubs render as components", async ({
  page,
}) => {
  await mapReady(page);
  await ask(page, "Tell me about Headingley");
  await expect(page.getByTestId("area-profile").first()).toContainText(
    "Headingley",
    { timeout: 30_000 },
  );
  // A named place is profiled as all of it (#256), with the score that the comparison then
  // shows for it (#228: two numbers for one name)
  const profile = page.getByTestId("area-profile").first();
  await expect(profile.getByTestId("other-level")).toContainText("the small area at the centre of Headingley");
  const said = (await profile.getByTestId("overall").textContent())!;
  await ask(page, "Compare Headingley and Chapel Allerton");
  await expect(page.getByTestId("comparison")).toContainText(
    en.Comparison.title,
    { timeout: 30_000 },
  );
  await expect(
    page
      .getByTestId("comparison")
      .getByRole("row", { name: en.Comparison.overall })
      .getByRole("cell")
      .nth(1),
  ).toHaveText(said);
  await ask(page, "Show me well-run pubs near LS6 3AA");
  await expect(page.getByTestId("poi-list")).toContainText(
    en.Poi.titles.well_run_pub,
    { timeout: 30_000 },
  );
  await expect
    .poll(() =>
      page.evaluate(
        () =>
          (window as any).__map.getSource("pois").serialize().data.features
            .length,
      ),
    )
    .toBeGreaterThan(0);
});

test("analyst mode runs guarded SQL", async ({ page }) => {
  await mapReady(page);
  await page.getByTestId("analyst-toggle").check();
  await page.getByTestId("tab-analyst").click();
  await expect(page.getByTestId("histogram")).toBeVisible();
  await page.getByRole("button", { name: en.Analyst.run }).click();
  await expect(page.getByTestId("sql-result")).toContainText("rows", {
    timeout: 15_000,
  });
  await page.locator("#sql").fill("COPY lsoa TO '/tmp/x.csv'");
  await page.getByRole("button", { name: en.Analyst.run }).click();
  await expect(page.getByTestId("analyst").getByRole("alert")).toContainText(
    "Only SELECT",
  );
});

async function openFromSearch(page: Page, text: string) {
  const input = page.getByTestId("search").locator("input");
  await input.fill(text);
  await expect(page.getByRole("option").first()).toContainText(text, {
    timeout: 15_000,
  });
  await input.press("Enter");
}

test("searching a postcode opens its profile with benchmarks", async ({
  page,
}) => {
  await mapReady(page);
  await openFromSearch(page, "LS6 3AA");
  await expect(page.getByTestId("tab-area")).toHaveAttribute(
    "aria-selected",
    "true",
  );
  const bars = page.getByTestId("theme-bars");
  await expect(bars).toBeVisible({ timeout: 30_000 });
  await expect(bars).toContainText(en.Profile.ukMedian.replace("{in}", "").trim());
  // A postcode is in its own small area: the card says only which neighbourhood that is in
  // (#404), and nothing of the postcode
  await expect(page.getByTestId("resolved-from")).toHaveText(/^This is one small area of [^.]+, which scores \d+ as a whole\.$/);
});

test("the welcome card's personas set the weights", async ({ page }) => {
  await mapReady(page);
  await page.getByTestId("persona-retiree").click();
  await expect(page.getByTestId("onboarding")).toBeHidden();
  await page.getByTestId("tab-weights").click();
  await expect(page.getByTestId("preset-select")).toHaveValue("retiree");
  // Dismissed for good in this browser
  await page.reload();
  await expect(page.getByTestId("legend")).toBeVisible({ timeout: 30_000 });
  await expect(page.getByTestId("onboarding")).toBeHidden();
});

test("two shortlisted areas can be compared", async ({ page }) => {
  await mapReady(page);
  for (const postcode of ["LS6 3AA", "LS7 3DJ"]) {
    await openFromSearch(page, postcode);
    await page
      .getByTestId("area-profile")
      .getByRole("button", { name: en.Profile.addToShortlist })
      .click();
  }
  await page.getByTestId("tab-shortlist").click();
  await page.getByTestId("compare-shortlist").click();
  await expect(page.getByTestId("comparison")).toContainText(
    en.Comparison.title,
    { timeout: 15_000 },
  );
});

test("the method and sources pages render the docs", async ({ page }) => {
  await page.goto("/methodology");
  await expect(page.getByRole("heading", { level: 1 })).toContainText(
    "Methodology",
  );
  await page.getByRole("link", { name: en.Docs.sources }).click();
  // The sources page renders 140-odd registry entries: the dev server's first compile
  // of the route takes longer than the default expectation on a CI runner
  await expect(
    page.getByRole("heading", { name: "Data licence" }),
  ).toBeVisible({ timeout: 30_000 });
  await expect(
    page.getByRole("heading", { name: "Data sources" }),
  ).toBeVisible({ timeout: 30_000 });
  await expect(page.locator("article").nth(1)).toContainText("OGL-3.0");
  await expect(page.getByTestId("build-info")).toContainText(
    /Version \d+\.\d+\.\d+ · data built/,
  );
});

test.describe("on a phone", () => {
  test.use({ viewport: { width: 390, height: 844 } });

  test("fits the screen and search still opens a profile", async ({ page }) => {
    await mapReady(page);
    const overflow = await page.evaluate(
      () => document.documentElement.scrollWidth - window.innerWidth,
    );
    expect(overflow).toBeLessThanOrEqual(0);
    await page.getByRole("button", { name: en.Onboarding.skip }).click();
    await openFromSearch(page, "LS6 3AA");
    await expect(page.getByTestId("area-profile")).toBeVisible({
      timeout: 30_000,
    });
  });
});

test("a Scottish postcode opens a data zone profile", async ({ page }) => {
  await mapReady(page);
  await openFromSearch(page, "EH3 9SR");
  await expect(page.getByTestId("tab-area")).toHaveAttribute(
    "aria-selected",
    "true",
  );
  const bars = page.getByTestId("theme-bars");
  await expect(bars).toBeVisible({ timeout: 30_000 });
  await expect(bars).toContainText(en.Profile.ukMedian.replace("{in}", "").trim());
  // Area tiers are named by the nation's words from the manifest
  const input = page.getByTestId("search").locator("input");
  await input.fill("Marchmont");
  await expect(
    page.getByRole("option").filter({ hasText: "Intermediate zone" }).first(),
  ).toBeVisible({
    timeout: 15_000,
  });
});

test("the interface switches to Gàidhlig", async ({ page }) => {
  await mapReady(page);
  await page.getByTestId("locale-toggle").selectOption("gd");
  await expect(page.locator("html")).toHaveAttribute("lang", "gd-GB");
  await expect(page.locator("main header h1")).toContainText(
    "Clàr-amais Càileachd Beatha na RA",
  );
  await expect(page.getByTestId("legend")).toContainText("An aghaidh");
  // Data labels and the tier words come from the Gaelic catalogue in the manifest
  await page.getByTestId("tab-weights").click();
  await expect(page.getByTestId("weights")).toContainText("Sàbhailteachd");
  const input = page.getByTestId("search").locator("input");
  await input.fill("Marchmont");
  await expect(
    page
      .getByRole("option")
      .filter({ hasText: "Sòn eadar-mheadhanach" })
      .first(),
  ).toBeVisible({
    timeout: 15_000,
  });
  // Documentation stays English, and says so in Gaelic
  await page
    .getByRole("link", { name: "Mar a dh'obraicheas na sgòran" })
    .click();
  await expect(page.getByTestId("english-only")).toContainText("Bheurla");
  await page.goto("/");
  await page.getByTestId("locale-toggle").selectOption("en");
});

test("the interface switches to Cymraeg", async ({ page }) => {
  await mapReady(page);
  await page.getByTestId("locale-toggle").selectOption("cy");
  await expect(page.locator("html")).toHaveAttribute("lang", "cy-GB");
  await expect(page.locator("main header h1")).toContainText(
    "Mynegai Byw yn y DU",
  );
  await expect(page.getByTestId("legend")).toContainText("Yn erbyn");
  await expect(page.getByTestId("locale-toggle")).toHaveValue("cy");
  // Data labels come from the Welsh catalogue in the manifest
  await page.getByTestId("tab-weights").click();
  await expect(page.getByTestId("weights")).toContainText("Diogelwch");
  // Documentation stays English, and says so in Welsh
  await page
    .getByRole("link", { name: "Sut mae'r sgoriau'n gweithio" })
    .click();
  await expect(page.getByTestId("english-only")).toContainText("Saesneg");
  // The choice is remembered
  await page.goto("/");
  await expect(page.locator("html")).toHaveAttribute("lang", "cy-GB");
  await page.getByTestId("locale-toggle").selectOption("en");
});

// A description of the user becomes a named weighting profile (the scripted model's
// server builds it by matching words)
const DESCRIPTION = "I'm a young professional with one child going into primary school and I have a sun deficit";

/** The profile this browser keeps, as stored. */
const savedProfile = (page: Page) =>
  page.evaluate(() => JSON.parse(localStorage.getItem("lix.profile") ?? "null"));

test("a sentence about yourself builds a profile that survives a reload and a link", async ({ page, browser }) => {
  await mapReady(page);
  await page.getByTestId("tab-weights").click();
  // The welcome card has a box of its own on a first visit: use the panel's
  const box = page.getByTestId("profile-box");
  await box.getByTestId("profile-input").fill(DESCRIPTION);
  await box.getByTestId("profile-build").click();
  await expect(page.getByTestId("preset-select")).toHaveValue("__profile__", { timeout: 15_000 });
  await expect(page.getByTestId("profile-card")).toContainText("Young professional");
  // young_professional education 0.25 + 1 for the primary school, climate 0.25 + 1 for the sun
  await expect(page.getByTestId("weight-education")).toHaveValue("1.25");
  await expect(page.getByTestId("weight-climate")).toHaveValue("1.25");
  expect(page.url()).toContain(encodeURIComponent('"n":'));
  expect(decodeURIComponent(page.url())).not.toContain("sun deficit");

  // Kept in this browser
  await page.reload();
  await expect(page.getByTestId("legend")).toBeVisible({ timeout: 30_000 });
  await page.getByTestId("tab-weights").click();
  await expect(page.getByTestId("preset-select")).toHaveValue("__profile__");
  await expect(page.getByTestId("weight-education")).toHaveValue("1.25");

  // The link carries the weights and the name to a browser that has never seen it: they
  // are shown there as somebody else's, and saved only when the reader says so (#341)
  const fresh = await browser.newContext();
  const other = await fresh.newPage();
  await other.goto(page.url());
  await expect(other.getByTestId("legend")).toBeVisible({ timeout: 30_000 });
  await other.getByTestId("tab-weights").click();
  await expect(other.getByTestId("preset-select")).toHaveValue("__profile__");
  await expect(other.getByTestId("weight-climate")).toHaveValue("1.25");
  const option = other.getByTestId("preset-select").locator("option[value='__profile__']");
  await expect(option).toContainText(/^Shared profile: Young professional/);
  expect(await savedProfile(other)).toBeNull();
  await other.getByTestId("profile-keep").click();
  await expect(option).toContainText(/^My profile: Young professional/);
  expect((await savedProfile(other)).theme_weights.education).toBe(1.25);
  await fresh.close();

  // Clearing it goes back to the base preset
  await page.getByTestId("profile-clear").click();
  await expect(page.getByTestId("preset-select")).toHaveValue("young_professional");
  await expect(page.getByTestId("weight-education")).toHaveValue("0.25");
});

test("a link that names a profile is shown beside your own and never replaces it", async ({ page }) => {
  await mapReady(page);
  await page.getByTestId("tab-weights").click();
  await page.getByTestId("profile-box").getByTestId("profile-input").fill(DESCRIPTION);
  await page.getByTestId("profile-box").getByTestId("profile-build").click();
  await expect(page.getByTestId("profile-card")).toContainText("Young professional", { timeout: 15_000 });
  const sentence = (await page.getByTestId("profile-card").textContent())!;
  await page.getByTestId("weight-safety").fill("3");
  await expect(page.getByTestId("weights-reset")).toBeEnabled();
  const mine = await savedProfile(page);
  expect(mine.tweaks.theme_weights.safety).toBe(3);

  // Pasted into the open tab, then in a fresh load, then with a slider moved
  const link = (name: string, w: Record<string, number>) =>
    `/#${encodeURIComponent(JSON.stringify({ p: "family", w, n: name }))}`;
  const option = page.getByTestId("preset-select").locator("option[value='__profile__']");
  await page.evaluate((hash) => { window.location.hash = hash; }, link("Ann and Joe", { health: 2.5 }).slice(2));
  await expect(option).toHaveText("Shared profile: Ann and Joe");
  await expect(page.getByTestId("weight-health")).toHaveValue("2.5");
  await page.reload();
  await expect(page.getByTestId("legend")).toBeVisible({ timeout: 30_000 });
  await page.getByTestId("tab-weights").click();
  await expect(option).toHaveText("Shared profile: Ann and Joe");
  // It has no sentence of its own, and the preset's is about other weights
  await expect(page.getByTestId("profile-card")).not.toContainText("Good schools");
  await page.getByTestId("weight-health").fill("1");
  await page.getByTestId("weights-reset").click();
  await expect(page.getByTestId("weight-health")).toHaveValue("2.5");
  expect(await savedProfile(page)).toEqual(mine);

  // ... and one of the same name, from before my last slider
  await page.goto("about:blank");
  await page.goto(link(mine.name, { education: 1 }));
  await expect(page.getByTestId("legend")).toBeVisible({ timeout: 30_000 });
  await page.getByTestId("tab-weights").click();
  await expect(option).toHaveText(`Shared profile: ${mine.name}`);
  expect(await savedProfile(page)).toEqual(mine);

  // Back to my own: its sentence, its sliders and its Reset
  await page.getByTestId("profile-back").click();
  await expect(option).toHaveText(`My profile: ${mine.name}`);
  await expect(page.getByTestId("profile-card")).toHaveText(sentence);
  await expect(page.getByTestId("weight-safety")).toHaveValue("3");
  await page.getByTestId("weights-reset").click();
  await expect(page.getByTestId("weight-safety")).toHaveValue("1");
});

test("the assistant answering over a shared profile does not save it", async ({ page }) => {
  await page.goto(`/#${encodeURIComponent(JSON.stringify({ p: "family", w: { health: 2.5 }, n: "Ann and Joe" }))}`);
  await expect(page.getByTestId("legend")).toBeVisible({ timeout: 30_000 });
  await ask(page, "What are the best areas in Leeds?");
  await expect(page.getByTestId("ranked-list").first()).toBeVisible({ timeout: 30_000 });
  await page.getByTestId("tab-weights").click();
  await expect(page.getByTestId("preset-select").locator("option[value='__profile__']")).toHaveText("Shared profile: Ann and Joe");
  expect(await savedProfile(page)).toBeNull();
});

test("the welcome card's description box builds a profile and opens the weights", async ({ page }) => {
  await mapReady(page);
  const box = page.getByTestId("onboarding").getByTestId("profile-input");
  await box.fill("Retired, my wife has asthma, we want somewhere quiet");
  await box.press("Enter");
  await expect(page.getByTestId("onboarding")).toBeHidden({ timeout: 15_000 });
  await expect(page.getByTestId("tab-weights")).toHaveAttribute("aria-selected", "true");
  await expect(page.getByTestId("preset-select")).toHaveValue("__profile__");
  // retiree environment 1.5 + 1 for the asthma
  await expect(page.getByTestId("weight-environment")).toHaveValue("2.5");
});

test("the assistant builds a profile from how you describe yourself", async ({ page }) => {
  await mapReady(page);
  await ask(page, "I'm retired and have asthma");
  await expect(page.getByText(en.Registry.profileSet)).toBeVisible({ timeout: 30_000 });
  await page.getByTestId("tab-weights").click();
  await expect(page.getByTestId("preset-select")).toHaveValue("__profile__");
  await expect(page.getByTestId("weight-environment")).toHaveValue("2.5");
  await expect(page.getByTestId("profile-card")).toContainText("Retired");
});

test("an indicator only one nation has is compared among that nation's areas", async ({ page }) => {
  await mapReady(page);
  // The demo dataset ranks its areas among themselves, and its legend says so (#239)
  const base = (await onDemo(page)) ? en.Legend.againstDemo : "Against every area";
  await page.getByTestId("tab-weights").click();
  // Domestic rates exist only in Northern Ireland: the legend says so (#136)
  await page.getByTestId("layer-select").selectOption("indicator:domestic_rates");
  await expect(page.getByTestId("legend")).toContainText(`${base} in Northern Ireland`);
  await page.getByTestId("layer-select").selectOption("overall");
  await expect(page.getByTestId("legend")).not.toContainText("in Northern Ireland");
  await expect(page.getByTestId("legend")).toContainText(base);
});

test("a context measure colours the map and says so in the legend", async ({ page }) => {
  await mapReady(page);
  await page.getByTestId("tab-weights").click();
  // Context indicators ride in the browser table under their own group (#133)
  await page.getByTestId("layer-select").selectOption("indicator:rainfall");
  await expect(page.getByTestId("legend")).toContainText(/rain/i);
  await page.getByTestId("layer-select").selectOption("overall");
  await expect(page.getByTestId("legend")).toContainText("Overall");
});

test("a rent is higher or lower than in its own nation, on the legend and the hover", async ({ page }) => {
  await mapReady(page);
  const demo = await onDemo(page);
  await page.getByTestId("tab-weights").click();
  // Cardiff, whose dear rents are ranked in Wales and count toward no score (#335)
  await page.evaluate(() => (window as any).__map.jumpTo({ center: [-3.179, 51.488], zoom: 12 }));
  const legend = page.getByTestId("legend");
  const hint = page.getByText(en.Weights.compareHint.own_nation);
  const hovered = async () => {
    await page.waitForFunction(() => (window as any).__map.loaded() && !(window as any).__map.isMoving());
    const box = (await page.getByTestId("map").boundingBox())!;
    await page.mouse.move(box.x + box.width / 2 + 5, box.y + box.height / 2);
    await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2);
    return page.getByTestId("map-hover");
  };
  const wales = demo ? "the demo's areas in Wales" : "Wales";

  await page.getByTestId("layer-select").selectOption("indicator:private_rent");
  const shown: (string | null)[] = [];
  for (const base of ["uk", "nation", "urban_rural"]) {
    await page.getByTestId("compare-within").selectOption(base);
    await expect(legend).toContainText(demo ? en.Legend.eachNationDemo : en.Legend.eachNation);
    await expect(legend).toContainText(/higher.*lower.*100.*0/);
    await expect(legend).not.toContainText(/better|worse|similar/);
    await expect(hint).toBeVisible();
    await expect(await hovered()).toHaveText(new RegExp(`^Cardiff .* · Private rent.*: higher than \\d+% of ${wales}(, level with \\d+%)?$`));
    shown.push(await (await hovered()).textContent());
  }
  // The same figure each time: ranked again among several nations, the rents of Wales moved
  expect(new Set(shown).size, shown.join(" | ")).toBe(1);
  // ... and the right one: the demo's Wales is Cardiff alone, with one rent. It read "higher
  // than 50%" of areas that all have the same (#680)
  if (demo) expect(shown[0]).toContain(`higher than 0% of ${wales}, level with 100%`);

  // A scored measure of the same kind keeps "better", and an ordinary one its base
  await page.getByTestId("layer-select").selectOption("indicator:crime_violence");
  await expect(legend).toContainText(/worse.*better.*0.*100/);
  await expect(await hovered()).toHaveText(new RegExp(`^Cardiff .* · .*: better than \\d+% of ${wales}$`));
  await page.getByTestId("layer-select").selectOption("theme:safety");
  await expect(hint).toBeHidden();
  await expect(await hovered()).toHaveText(/^Cardiff .* · Safety: better than \d+% of similar urban\/rural areas$/);
  await page.getByTestId("layer-select").selectOption("overall");
  await expect(await hovered()).toHaveText(/^Cardiff [^·]*: better than \d+% of similar urban\/rural areas$/);
});

test("a profile compared against its urban/rural class says so", async ({ page }) => {
  await mapReady(page);
  await openFromSearch(page, "LS6 3AA");
  await expect(page.getByTestId("theme-bars")).toBeVisible({ timeout: 30_000 });
  await page.getByTestId("tab-weights").click();
  await page.getByTestId("compare-within").selectOption("urban_rural");
  await page.getByTestId("tab-area").click();
  // The card follows "compare against" for the class as it does for the nation (#131)
  await expect(page.getByText("similar urban/rural areas").first()).toBeVisible();
});

// --- the v0.6.0 QA pass's browser findings ---------------------------------------------

const ALL_ZERO = { safety: 0, environment: 0, health: 0, education: 0, transport: 0, amenities: 0, housing: 0, community: 0, climate: 0 };
const encode = (h: object) => `#${encodeURIComponent(JSON.stringify(h))}`;

test("every theme at 0 leaves the map blank with a notice, never an error", async ({ page }) => {
  // A shared or bookmarked all-zero state used to throw inside the scorer (#181)
  await page.goto(`/${encode({ p: "balanced", w: ALL_ZERO })}`);
  await expect(page.getByTestId("legend")).toBeVisible({ timeout: 30_000 });
  await expect(page.getByTestId("legend")).toContainText(en.Map.noWeights);
  await expect(page.getByText(/couldn't load/i)).toHaveCount(0);
  // The sliders cannot reach it: the last theme with weight stays at a quarter
  await page.goto("/");
  await expect(page.getByTestId("legend")).toBeVisible({ timeout: 30_000 });
  await page.getByTestId("tab-weights").click();
  for (const theme of Object.keys(ALL_ZERO)) await page.getByTestId(`weight-${theme}`).fill("0");
  await expect(page.getByTestId("weight-climate")).toHaveValue("0.25");
});

const SAVED = [
  { code: "E01011350", name: "Leeds 034A", centre: { lat: 53.829, lon: -1.539 } },
  { code: "I01018469", name: "Rathmines East D 005", centre: { lat: 53.326, lon: -6.256 } },
  { code: "N21000251", name: "Botanic A", centre: { lat: 54.584, lon: -5.934 } },
];

/** What the page sends the assistant from here on, as text. */
function sent(page: Page): string[] {
  const bodies: string[] = [];
  page.on("request", (r) => {
    if (r.method() === "POST" && r.url().includes("/agent/")) bodies.push(r.postData() ?? "");
  });
  return bodies;
}

/** An area opens and the assistant ranks, as they do with nothing unknown in the state. */
async function areaAndAssistantWork(page: Page, tab = true) {
  if (tab) await page.getByTestId("tab-area").click();
  await expect(page.getByTestId("area-profile")).toBeVisible({ timeout: 30_000 });
  await page.getByTestId("tab-assistant").click();
  await ask(page, "What are the best areas in Leeds?");
  await expect(page.getByTestId("ranked-list").first()).toBeVisible({ timeout: 30_000 });
}

test("the page keeps only the themes, measures, presets and layers it knows", async ({ page }) => {
  const bodies = sent(page);
  // One pack's link in another: a measure, a theme and a preset that this one lacks
  const link = { p: "zz_preset", w: { zz_theme: 3, safety: 2 }, i: { zz_measure: 2, sunshine: 2 }, n: "Ann and Joe", l: "indicator:zz_layer", s: LSOA };
  await page.goto(`/${encode(link)}`);
  await expect(page.getByTestId("legend")).toBeVisible({ timeout: 30_000 });
  await areaAndAssistantWork(page);
  await expect(page.getByTestId("legend")).toContainText("Overall");
  const address = JSON.parse(decodeURIComponent(page.url().split("#")[1]));
  expect(address).toEqual({ p: "balanced", w: { safety: 2 }, i: { sunshine: 2 }, n: "Ann and Joe", s: LSOA });
  // Kept as the reader's own, it is kept without them too
  await page.getByTestId("tab-weights").click();
  await expect(page.getByTestId("weight-safety")).toHaveValue("2");
  await page.getByTestId("profile-keep").click();
  expect(await savedProfile(page)).toMatchObject({ theme_weights: { safety: 2 }, indicator_weights: { sunshine: 2 } });
  expect(await page.evaluate(() => JSON.stringify({ ...localStorage }))).not.toContain("zz_");
  // ... and so is one pasted into the open tab
  await page.evaluate((hash) => { window.location.hash = hash; }, encode({ ...link, w: { zz_theme: 3, health: 2.5 }, n: "Bea" }).slice(1));
  await areaAndAssistantWork(page, false);
  await expect(page.getByTestId("ranked-list")).toHaveCount(2, { timeout: 30_000 });
  await page.getByTestId("tab-weights").click();
  await expect(page.getByTestId("weight-health")).toHaveValue("2.5");
  expect(decodeURIComponent(page.url())).not.toContain("zz_");
  expect((await savedProfile(page)).name).toBe("Ann and Joe");
  expect(bodies.length).toBeGreaterThan(1);
  expect(bodies.join("")).not.toContain("zz_");
});

test("a preset, a theme and a layer the data has nothing under open the page without them", async ({ page }) => {
  await page.goto(`/${encode({ p: "constructor", w: { constructor: 3 }, l: "theme:constructor", s: LSOA })}`);
  await expect(page.getByTestId("legend")).toContainText("Overall", { timeout: 30_000 });
  await areaAndAssistantWork(page);
  await page.getByTestId("tab-weights").click();
  await expect(page.getByTestId("preset-select")).toHaveValue("balanced");
});

test("a profile's name is cut between characters, and the assistant still answers", async ({ page }) => {
  const name = `${"a".repeat(39)}🌞`;
  const bodies = sent(page);
  await page.goto(`/${encode({ p: "family", w: { safety: 2 }, n: `${name}🌞`, s: LSOA })}`);
  await expect(page.getByTestId("legend")).toBeVisible({ timeout: 30_000 });
  await areaAndAssistantWork(page);
  expect(bodies.join("")).toContain(name);
  await page.getByTestId("tab-weights").click();
  await expect(page.getByTestId("preset-select").locator("option[value='__profile__']")).toHaveText(`Shared profile: ${name}`);
});

test("a profile and a shortlist saved with something unknown in them still work", async ({ page }) => {
  const bodies = sent(page);
  await page.addInitScript(() => {
    if (localStorage.getItem("lix.profile")) return;
    const profile = {
      name: "Sunny parent", description: "two kids", rationale: "Sun and schools.", engine: "rules", preset: "family",
      theme_weights: { education: 2, zz_theme: 3 }, indicator_weights: { sunshine: 2, zz_measure: 1 },
      tweaks: { theme_weights: { education: 2, safety: "high", zz_theme: 3 }, indicator_weights: { sunshine: 2, zz_measure: 1 } },
    };
    localStorage.setItem("lix.profile", JSON.stringify(profile));
    localStorage.setItem("lix.shortlist", JSON.stringify([{ code: "E01011350", name: { zz: 1 }, note: { zz: 1 }, centre: "x" }]));
  });
  await page.goto("/");
  await expect(page.getByTestId("legend")).toBeVisible({ timeout: 30_000 });
  await page.getByTestId("tab-weights").click();
  await expect(page.getByTestId("profile-card")).toContainText("Sun and schools.");
  await expect(page.getByTestId("weight-education")).toHaveValue("2");
  // Nothing was moved, so there is nothing to reset
  await expect(page.getByTestId("weights-reset")).toBeDisabled();
  await page.getByTestId("tab-shortlist").click();
  await page.getByTestId("shortlist").getByRole("button", { name: LSOA }).click();
  await areaAndAssistantWork(page, false);
  expect(bodies.length).toBeGreaterThan(0);
  expect(bodies.join("")).not.toContain("zz");
  expect(await page.evaluate(() => localStorage.getItem("lix.shortlist"))).not.toContain("zz");
  // The profile stays whole for the pack that has the rest of it, and there is no budget in its words
  const whole = {
    conditions: [],
    name: "Sunny parent", description: "two kids", rationale: "Sun and schools.", engine: "rules", preset: "family",
    theme_weights: { education: 2, zz_theme: 3 }, indicator_weights: { sunshine: 2, zz_measure: 1 },
  };
  expect(await savedProfile(page)).toEqual(whole);
  // ... and is the reader's own after a slider and a reload, with its sentence and its Reset
  await page.getByTestId("tab-weights").click();
  await page.getByTestId("weight-safety").fill("3");
  await page.reload();
  await expect(page.getByTestId("legend")).toBeVisible({ timeout: 30_000 });
  await page.getByTestId("tab-weights").click();
  await expect(page.getByTestId("profile-card")).toContainText("Sun and schools.");
  await expect(page.getByTestId("weight-safety")).toHaveValue("3");
  await page.getByTestId("weights-reset").click();
  await expect(page.getByTestId("weight-safety")).toHaveValue("2");
  await expect(page.getByTestId("weights-reset")).toBeDisabled();
  expect(await savedProfile(page)).toEqual(whole);
});

test("a saved shortlist survives adding an area before the tab is opened", async ({ page }) => {
  // Seeded once: the app's own writes must survive the reload below
  await page.addInitScript((saved) => {
    if (!localStorage.getItem("lix.shortlist")) localStorage.setItem("lix.shortlist", JSON.stringify(saved));
  }, SAVED);
  await mapReady(page);
  // The tab counts the saved areas from the start (#182)
  await expect(page.getByTestId("tab-shortlist")).toContainText("3");
  // A saved area's card knows it is saved; a new one can be added before the tab is opened
  await openFromSearch(page, "LS7 3DJ");
  await expect(page.getByTestId("area-profile")).toContainText(en.Profile.inShortlist, { timeout: 30_000 });
  await openFromSearch(page, "LS6 3AA");
  await page.getByTestId("area-profile").getByRole("button", { name: en.Profile.addToShortlist }).click();
  await page.getByTestId("tab-shortlist").click();
  await expect(page.getByTestId("shortlist").locator("li")).toHaveCount(4);
  await page.reload();
  await expect(page.getByTestId("legend")).toBeVisible({ timeout: 30_000 });
  await expect(page.getByTestId("tab-shortlist")).toContainText("4");
});

test("shortlisted Irish and Northern Irish areas select on click", async ({ page }) => {
  await page.addInitScript((saved) => {
    if (!localStorage.getItem("lix.shortlist")) localStorage.setItem("lix.shortlist", JSON.stringify(saved));
  }, SAVED);
  await mapReady(page);
  await page.getByTestId("tab-shortlist").click();
  for (const [index, code] of [[1, "I01018469"], [2, "N21000251"]] as const) {
    await page.getByTestId("shortlist").locator("li").nth(index).locator("button").first().click();
    // The code test accepted E01/W01/S01/N01 only (#183)
    await expect.poll(() => decodeURIComponent(page.url().split("#")[1] ?? "")).toContain(code);
    await expect(page.getByTestId("tab-area")).toHaveAttribute("aria-selected", "true");
    await page.getByTestId("tab-shortlist").click();
  }
});

test("a shared link with an area opens its profile there, in Ireland's own terms", async ({ page }) => {
  // The hash carries no view: the recipient used to land on the default map (#184)
  await page.goto(`/${encode({ p: "balanced", s: "I01018469" })}`);
  await expect(page.getByTestId("tab-area")).toHaveAttribute("aria-selected", "true", { timeout: 30_000 });
  const profile = page.getByTestId("area-profile");
  await expect(profile).toContainText("Rathmines East D", { timeout: 30_000 });
  await expect.poll(() => page.evaluate(() => (window as any).__map?.getZoom?.() ?? 0), { timeout: 30_000 }).toBeGreaterThan(8);
  // An Irish area's headline compares within Ireland (#147); a Leeds one across the
  // build. The demo says what its percentiles are among: its own areas (#239)
  const demo = await onDemo(page);
  await expect(profile).toContainText(demo ? "of the demo's areas in Ireland" : "of Ireland");
  await page.goto(`/${encode({ p: "balanced", s: "E01011350" })}`);
  await expect(page.getByTestId("area-profile")).toContainText(
    demo ? "of the demo's areas" : "of the UK and Ireland",
    { timeout: 30_000 },
  );
  if (demo) await expect(page.getByTestId("area-profile")).not.toContainText("in Ireland");
});

test("the assistant connecting while a shared link's area is looked up keeps the flight", async ({ page }) => {
  // #252: CopilotKit hands the page a placeholder agent until its runtime answers /info,
  // then a different one. The lookup that finds the area's position used to write it to
  // whichever agent it had started with, and the page then took the new agent's echo of
  // the older state as news: the profile opened and the map stayed on the whole country.
  // It failed about one CI run in seven. This forces that order instead of waiting for it.
  const CODE = "I01018469";
  // 1. /info waits until the page has asked where the area is, so the lookup starts
  //    while the placeholder agent is current
  let sent!: () => void;
  const lookupSent = new Promise<void>((resolve) => (sent = resolve));
  page.on("request", (r) => {
    if (r.url().includes("/api/v1/search") && r.url().includes(CODE)) sent();
  });
  await page.route("**/api/copilotkit/info", async (route) => {
    await lookupSent;
    await route.continue();
  });
  // 2. The lookup's answer is held in the page until the runtime's agent has been handed
  //    the page's state (still without a position), then delivered in the same turn of
  //    the event loop, before the page renders again
  await page.addInitScript((code) => {
    const w = window as any;
    let release!: () => void;
    const gate = new Promise<void>((resolve) => (release = resolve));
    let infoAnswered = false;
    const clone = w.structuredClone.bind(w);
    // An agent's setState clones what it is given
    w.structuredClone = (value: any, options?: any) => {
      if (infoAnswered && value?.map?.selected === code && value.map.bbox == null) release();
      return clone(value, options);
    };
    const realFetch = w.fetch.bind(w);
    w.fetch = async (input: any, init?: any) => {
      const url = String(input?.url ?? input);
      if (url.includes("/api/copilotkit/info")) {
        const response = await realFetch(input, init);
        infoAnswered = true;
        return response;
      }
      if (url.includes("/api/v1/search") && url.includes(code)) {
        const data = await (await realFetch(input, init)).json();
        await gate;
        return { ok: true, status: 200, json: async () => data };
      }
      return realFetch(input, init);
    };
  }, CODE);
  await page.goto(`/${encode({ p: "balanced", s: CODE })}`);
  await expect(page.getByTestId("area-profile")).toContainText("Rathmines East D", { timeout: 30_000 });
  await expect
    .poll(() => page.evaluate(() => (window as any).__map?.getZoom?.() ?? 0), { timeout: 15_000 })
    .toBeGreaterThan(8);
});

test("the first click on the map opens the area's profile", async ({ page }) => {
  await mapReady(page);
  await page.evaluate(() => (window as any).__map.jumpTo({ center: [-1.539, 53.829], zoom: 12 }));
  await page.waitForFunction(() => (window as any).__map.loaded() && !(window as any).__map.isMoving());
  await page.waitForTimeout(1500);
  const box = (await page.getByTestId("map").boundingBox())!;
  await page.mouse.click(box.x + box.width / 2, box.y + box.height / 2);
  // The Assistant tab was open: the profile still shows (#184)
  await expect(page.getByTestId("tab-area")).toHaveAttribute("aria-selected", "true", { timeout: 15_000 });
  await expect(page.getByTestId("area-profile")).toBeVisible({ timeout: 30_000 });
});

test("in-page anchors in the docs resolve", async ({ page }) => {
  // Headings carried no ids, so the methodology's own "#…" links went nowhere (#163)
  await page.goto("/methodology");
  await expect(page.locator("article.doc h2").first()).toBeVisible({ timeout: 30_000 });
  const missing = await page.evaluate(() =>
    [...document.querySelectorAll<HTMLAnchorElement>("article.doc a[href^='#']")]
      .map((a) => decodeURIComponent(a.getAttribute("href")!.slice(1)))
      .filter((id) => id && !document.getElementById(id)),
  );
  expect(missing).toEqual([]);
});

test("the map credits the Irish boundaries", async ({ page }) => {
  await mapReady(page);
  // The attribution control is built from the manifest's boundary sources (#186)
  await expect(page.locator(".maplibregl-ctrl-attrib")).toContainText("Tailte Éireann", { timeout: 15_000 });
});

// ---------------------------------------------------------------- v0.6.3

test("the Welsh interface shows no English in a profile, the search list or the build date", async ({ page }) => {
  await mapReady(page);
  await page.getByTestId("locale-toggle").selectOption("cy");
  await expect(page.locator("html")).toHaveAttribute("lang", "cy-GB");
  // Search results word the settlement type and the council in Welsh (#187)
  const input = page.getByTestId("search").locator("input");
  await input.fill("Cardiff");
  const options = page.getByRole("option");
  await expect(options.first()).toBeVisible({ timeout: 15_000 });
  await expect(options.first()).not.toContainText(/\b(City|Town|Village)\b/);
  await input.fill("");
  // The card's subtitle carries the urban/rural class from the Welsh catalogue
  await openFromSearch(page, "LS6 3AA");
  const card = page.getByTestId("area-profile");
  await expect(card).toBeVisible({ timeout: 30_000 });
  await expect(card).not.toContainText(/\bUrban: |\bRural: /);
  await expect(card).toContainText(/Trefol|Gwledig/);
  // Dates print from the catalogue's month names, whatever the browser knows
  await page.goto("/about");
  await expect(page.getByTestId("build-info")).toContainText(/\d/);
  await expect(page.getByTestId("build-info")).not.toContainText(
    /January|February|March|April|May|June|July|August|September|October|November|December/,
  );
  await page.goto("/");  // the toggle lives on the map page
  await page.getByTestId("locale-toggle").selectOption("en");
});

test("the About page loads without the scores file", async ({ page }) => {
  const parquet: string[] = [];
  page.on("request", (r) => {
    if (r.url().includes("scores.parquet")) parquet.push(r.url());
  });
  await page.goto("/about");
  await expect(page.getByTestId("build-info")).toContainText(/data built/, { timeout: 30_000 });
  expect(parquet, "the docs pages must not download the pack (#188)").toEqual([]);
});

test("printing hides the map chrome and keeps the cards", async ({ page }) => {
  await mapReady(page);
  await expect(page.getByTestId("copilot-chat-input")).toBeVisible();
  await page.emulateMedia({ media: "print" });
  await expect(page.getByTestId("search")).toBeHidden();
  // CopilotKit 1.83 dropped the class names the print rule used to target (#231)
  await expect(page.getByTestId("copilot-chat-input")).toBeHidden();
  // The map prints as a blank (WebGL), so it and its legend are left out
  await expect(page.getByTestId("legend")).toBeHidden();
  await expect(page.getByTestId("side-panel")).toBeVisible();
  await page.emulateMedia({ media: "screen" });
});

test("a postcode district opens a neighbourhood inside it", async ({ page }) => {
  await mapReady(page);
  const input = page.getByTestId("search").locator("input");
  await input.fill("LS6");
  const option = page.getByRole("option").first();
  await expect(option).toBeVisible({ timeout: 15_000 });
  await expect(option).toContainText(en.Search.kinds.postcode_district);
  await option.click();
  await expect(page.getByTestId("area-profile")).toBeVisible({ timeout: 30_000 });
});

test.describe("on a phone, the legend", () => {
  test.use({ viewport: { width: 390, height: 844 } });

  test("starts folded and opens on a tap", async ({ page }) => {
    await mapReady(page);
    // The welcome card covers the legend at this width until it is dismissed
    await page.getByTestId("onboarding").getByRole("button", { name: en.Onboarding.skip }).click();
    await expect(page.getByTestId("onboarding")).toBeHidden();
    await expect(page.getByTestId("legend-body")).toBeHidden();
    await page.getByTestId("legend-toggle").click();
    await expect(page.getByTestId("legend-body")).toBeVisible();
    await expect(page.getByTestId("legend-toggle")).toHaveAttribute("aria-expanded", "true");
  });
});

// ---------------------------------------------------------------- v0.7.2

// A newcomer's first run is `make up-demo`: six cities, which the page now says where it
// used to speak for the UK and Ireland (#239). CI runs on that dataset; a run on a full
// build skips these.
test.describe("on the demo dataset", () => {
  const CITIES = ["Leeds", "Brighton", "Cardiff", "Edinburgh", "Belfast", "Dublin"];

  test.beforeEach(async ({ page }) => {
    await mapReady(page);
    test.skip(!(await onDemo(page)), "the data is a full build");
  });

  /** Whether the map has come to rest zoomed in around a point. */
  const mapShows = (page: Page, lon: number, lat: number) =>
    page.evaluate(
      ([x, y]) => {
        const m = (window as any).__map;
        return !m.isMoving() && m.getZoom() > 9 && m.getBounds().contains([x, y]);
      },
      [lon, lat],
    );

  test("a place outside the demo is said to be outside it, with the cities it has", async ({ page }) => {
    // The README's own example
    await page.getByTestId("search").locator("input").fill("Hebden Bridge");
    const results = page.getByRole("listbox");
    await expect(results).toHaveText(`Not in the demo: it covers ${CITIES.slice(0, 5).join(", ")} and Dublin`, {
      timeout: 15_000,
    });
    await expect(results.getByRole("option")).toHaveCount(0);
  });

  test("a profile and the welcome card speak for the demo, not for two countries", async ({ page }) => {
    await expect(page.getByTestId("welcome-blurb")).toContainText("A demo: 6 cities");
    await page.getByTestId("onboarding").getByRole("button", { name: en.Onboarding.skip }).click();
    await openFromSearch(page, "LS6 3AA");
    const card = page.getByTestId("area-profile").first();
    await expect(card).toBeVisible({ timeout: 30_000 });
    // "Better than N% of the UK and Ireland" was said of a percentile among six cities
    await expect(card).toContainText(en.Demo.ofAreas);
    await expect(card).not.toContainText("of the UK and Ireland");
  });

  test("the legend compares against the demo's areas", async ({ page }) => {
    const legend = page.getByTestId("legend");
    await expect(legend).toContainText("Against the demo's areas");
    await expect(legend).not.toContainText("Against every area");
  });

  test("the welcome card's cities take the map there, by mouse or keyboard", async ({ page }) => {
    const card = page.getByTestId("onboarding");
    await expect(card.getByTestId("demo-cities").getByRole("button")).toHaveText(CITIES);
    // The opening view is both countries, with nothing to read at that zoom
    expect(await page.evaluate(() => (window as any).__map.getZoom())).toBeLessThan(7);
    await card.getByRole("button", { name: "Leeds" }).click();
    await expect.poll(() => mapShows(page, -1.55, 53.8), { timeout: 15_000 }).toBe(true);
    // The card stays, for who is looking; from the first persona the cities are one
    // Shift+Tab back, and the focus shows
    await page.getByTestId("persona-family").focus();
    await page.keyboard.press("Shift+Tab");
    const dublin = card.getByRole("button", { name: "Dublin" });
    await expect(dublin).toBeFocused();
    expect(await dublin.evaluate((el) => el.matches(":focus-visible") && getComputedStyle(el).outlineStyle)).toBe("solid");
    await page.keyboard.press("Enter");
    await expect.poll(() => mapShows(page, -6.26, 53.35), { timeout: 15_000 }).toBe(true);
    await expect(dublin).toHaveAttribute("aria-pressed", "true");
    await expect(card.getByRole("button", { name: "Leeds" })).toHaveAttribute("aria-pressed", "false");
    await expect(card).toBeVisible();
  });

  test("the cities take their Welsh, Gaelic and Irish names where they have one", async ({ page }) => {
    const toggle = page.getByTestId("locale-toggle");
    const cities = page.getByTestId("demo-cities").getByRole("button");
    const input = page.getByTestId("search").locator("input");
    // The search box joins the same names with the language's own "and"
    for (const [locale, names, ending] of [
      ["cy", ["Leeds", "Brighton", "Caerdydd", "Edinburgh", "Belfast", "Dublin"], "Belfast a Dublin"],
      ["gd", ["Leeds", "Brighton", "Cardiff", "Dùn Èideann", "Belfast", "Dublin"], "Belfast agus Dublin"],
      ["ga", ["Leeds", "Brighton", "Cardiff", "Edinburgh", "Béal Feirste", "Baile Átha Cliath"], "Béal Feirste agus Baile Átha Cliath"],
    ] as const) {
      await toggle.selectOption(locale);
      await expect(cities).toHaveText([...names]);
      await input.fill(`Hebden Bridge ${locale}`);
      await expect(page.getByRole("listbox")).toContainText(`${names.slice(0, 4).join(", ")}, ${ending}`, {
        timeout: 15_000,
      });
    }
    await toggle.selectOption("en");
  });
});

// The chat panel (#236, #231, #239)

test("Enter on an empty box leaves a reply on its way alone, and the button says what it does", async ({ page }) => {
  await mapReady(page);
  // Hold the run until the test is done with it, so that the second Enter and the click
  // land while the reply is on its way: held for two seconds, the reply came first on a
  // loaded machine and the button had nothing left to stop. Held here it has not reached
  // the runtime, so a stop cancels nothing: what tells is whether a stop was asked for
  let release = () => {};
  const held = new Promise<void>((resolve) => (release = resolve));
  await page.route("**/api/copilotkit/**", async (route) => {
    const request = route.request();
    if (request.method() === "POST" && request.url().endsWith("/run")) await held;
    await route.continue();
  });
  const stops: string[] = [];
  page.on("request", (request) => {
    if (request.method() === "POST" && new URL(request.url()).pathname.includes("/stop/")) {
      stops.push(request.url());
    }
  });
  const send = page.getByTestId("copilot-send-button");
  await expect(send).toHaveAttribute("aria-label", en.SidePanel.send);
  await ask(page, "What are the best areas in Leeds?");
  // One button, two jobs: while the reply is on its way it stops it, and is named so
  await expect(send).toHaveAttribute("aria-label", en.SidePanel.stop);
  // The box is empty now. CopilotKit read Enter here as "stop": on a real model the
  // question stayed, the answer never came, and nothing said why
  await page.getByTestId("chat").locator("textarea").first().press("Enter");
  await page.waitForTimeout(500);
  expect(stops).toHaveLength(0);
  // The button still stops
  await send.click();
  await expect.poll(() => stops.length).toBe(1);
  release();
});

test("an explanation of a named place is of all of it", async ({ page }) => {
  await mapReady(page);
  await ask(page, "Why is the score low in Headingley?");
  const card = page.getByTestId("explainer").first();
  await expect(card).toBeVisible({ timeout: 30_000 });
  // As the profile is (#256)
  await expect(card.getByRole("heading").first()).toHaveText(/^Why Headingley scores \d+$/);
  await expect(card.getByTestId("resolved-from")).toHaveCount(0);
  // The columns are named, and a measure "(not scored)" has no score beside it (#411)
  await card.getByRole("button", { name: /^Housing/ }).click();
  await expect(card.getByRole("columnheader")).toHaveText([en.Explainer.measure, en.Explainer.value, en.Explainer.score]);
  const unscored = card.getByRole("row").filter({ hasText: en.Explainer.notScored }).first();
  await expect(unscored.getByRole("cell").nth(2)).toBeEmpty();
  const price = card.getByRole("row").filter({ hasText: "Typical house price" });
  await expect(price.getByRole("cell").nth(2)).toHaveText(/^\d+$/);
});

test("recorded answers are marked as recordings", async ({ page }) => {
  // The suite's API runs the scripted model, which is not a recording
  await mapReady(page);
  await expect(page.getByTestId("chat-recorded")).toHaveCount(0);
  // Started without a model key, the API reports that only recordings answer
  await page.route("**/health", async (route) => {
    const response = await route.fetch();
    const health = await response.json();
    await route.fulfill({
      response,
      json: { ...health, assistant: { ...health.assistant, recorded_only: true } },
    });
  });
  await page.reload();
  await expect(page.getByTestId("chat-recorded")).toHaveText(en.SidePanel.chatRecorded);
});

test.describe("on a phone, a reply", () => {
  test.use({ viewport: { width: 390, height: 844 } });

  test("opens at the question, not at the end of a tall card", async ({ page }) => {
    await mapReady(page);
    await page.getByTestId("onboarding").getByRole("button", { name: en.Onboarding.skip }).click();
    await ask(page, "Tell me about Headingley");
    const card = page.getByTestId("area-profile").first();
    await expect(card).toBeVisible({ timeout: 30_000 });
    // The question is pinned to the top of the panel and the reply starts under it.
    // Following the bottom of the reply, as the default does, left its last lines on
    // show and the question and the card's heading a scroll away
    const chat = page.getByTestId("chat");
    await expect(chat.getByText("Tell me about Headingley")).toBeInViewport();
    await expect(card.getByRole("heading").first()).toBeInViewport();
    await expect
      .poll(async () => {
        const [panel, reply] = [await chat.boundingBox(), await card.boundingBox()];
        return reply!.y > panel!.y && reply!.y < panel!.y + panel!.height;
      })
      .toBe(true);
    await expect(card.getByText(en.Profile.note)).not.toBeInViewport();
  });
});
