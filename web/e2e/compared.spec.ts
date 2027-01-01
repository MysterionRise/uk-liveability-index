import { type Page, expect, test } from "@playwright/test";
import en from "../messages/en.json" with { type: "json" };
import gd from "../messages/gd.json" with { type: "json" };
import { replay, say, toolCall } from "./replay";
import { send } from "./send";

/** The rows of a comparison follow the weights it was made with, eight first (#405). The two areas are in
 * the demo dataset and in a full one. */

const AREAS = [
  { code: "E02002373", name: "Headingley, Leeds", centre: { lat: 53.82, lon: -1.57 } },
  { code: "W02000398", name: "Cathays South & Bute Park, Cardiff", centre: { lat: 51.49, lon: -3.18 } },
];
const PHARMACY = "Distance to nearest pharmacy";
const STUDENTS = "Full-time students";
const FLOOD = "Homes at risk of flooding";
const COAST = "Distance to the coast";

async function open(page: Page, locale = "en") {
  await page.addInitScript(([items, l]) => {
    localStorage.setItem("lix.welcomed", "1");
    localStorage.setItem("lix.locale", l as string);
    localStorage.setItem("lix.shortlist", JSON.stringify(items));
  }, [AREAS, locale] as const);
  await page.goto("/");
  await expect(page.getByTestId("legend")).toBeAttached({ timeout: 60_000 });
}
const card = (page: Page) => page.getByTestId("comparison");
const row = (page: Page, label: string) => card(page).getByRole("row").filter({ has: page.getByRole("cell", { name: label }) });
const measures = (page: Page) => card(page).locator("tbody tr td:first-child").allTextContents();
const moreRows = (page: Page) => card(page).getByRole("button", { name: en.Comparison.moreRows });
async function add(page: Page, label: string) {
  await card(page).getByRole("combobox", { name: en.Comparison.anotherMeasure }).selectOption({ label });
  await card(page).getByRole("button", { name: en.Comparison.add }).click();
}
/** What the page asks the API for once a comparison is there, each thing once: in development React
 * asks for everything twice. */
function requests(page: Page) {
  const asked = new Set<string>();
  page.on("request", (r) => {
    const of = new URL(r.url()).searchParams.getAll("measures");
    if (r.url().includes("/api/v1/compare?") && of.length) asked.add(of.join());
  });
  return asked;
}

async function compareAsRetired(page: Page) {
  await page.getByTestId("tab-weights").click();
  await page.getByTestId("preset-select").selectOption("retiree");
  await page.getByTestId("tab-shortlist").click();
  await page.getByTestId("compare-shortlist").click();
  await expect(card(page)).toBeVisible({ timeout: 15_000 });
}

const indicators = { house_price: 262000, no2: 13.3, gp_distance: 341, crime_violence: 30.8, students_share: 57.4, population_density: 9989 };
const result = {
  preset: "balanced",
  areas: AREAS.map(({ code, name }) => ({ code, name, level: "msoa", overall: 60, overall_percentile: null, percentile_within: null, themes: {}, left_out: {}, indicators })),
  rows: [], measures: [], not_checked: [], stand_ins: {}, across_nations: {}, estimated: {}, overall_excludes: {}, theme_labels: {}, note: null,
  indicator_labels: Object.fromEntries(Object.keys(indicators).map((id) => [id, id])),
};
async function compared(page: Page, rest: object = {}) {
  await replay(page, async function* () {
    yield* toolCall("c", "compare_areas", {}, JSON.stringify({ ...result, ...rest }));
    yield* say("a", "Side by side.");
  });
  await send(page.getByTestId("chat").locator("textarea"), "Compare them");
  await expect(card(page)).toBeVisible({ timeout: 30_000 });
}

test("a retired couple's comparison has the pharmacy first and the students behind More rows", async ({ page }) => {
  await open(page);
  await compareAsRetired(page);
  await expect(row(page, PHARMACY)).toContainText(/\d (k?m).*\d (k?m)/);
  await expect(row(page, STUDENTS)).toHaveCount(0);
  const more = moreRows(page);
  await expect(more).toHaveAttribute("aria-expanded", "false");
  await more.focus();
  await page.keyboard.press("Enter");
  await expect(more).toHaveAttribute("aria-expanded", "true");
  await expect(row(page, STUDENTS)).toBeVisible();
});

test("who opens More rows with a key still sees the button that has the focus", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 700 });
  await open(page);
  const others = ["private_rent", "overcrowded_households", "persons_per_room", "under_16", "aged_20_34", "aged_65_plus", "coast_distance", "hilliness"];
  const figures = { ...indicators, ...Object.fromEntries(others.map((id) => [id, 12])) };
  await compared(page, {
    areas: result.areas.map((a) => ({ ...a, indicators: figures })), indicator_labels: Object.fromEntries(Object.keys(figures).map((id) => [id, id])),
  });
  await expect(card(page).locator("tr[aria-busy]")).toHaveCount(0);
  const more = moreRows(page);
  await more.scrollIntoViewIfNeeded();
  await more.focus();
  const rows = (await measures(page)).length;
  for (const key of ["Enter", "Space"]) {
    await page.keyboard.press(key);
    await expect(more).toBeFocused();
    // At its own place, and not behind the box for the next question
    await expect.poll(() => more.evaluate((b) => {
      const { left, top, height } = b.getBoundingClientRect();
      return b.contains(document.elementFromPoint(left + 20, top + height / 2));
    })).toBe(true);
    if (key === "Enter") expect((await measures(page)).length).toBeGreaterThan(rows + 8);
  }
});

test("any other measure can be added to a comparison, and stays when More rows is closed", async ({ page }) => {
  await open(page);
  await compareAsRetired(page);
  const more = moreRows(page);
  await more.click();
  const choice = card(page).getByRole("combobox", { name: en.Comparison.anotherMeasure });
  await choice.selectOption({ label: FLOOD });
  // Chosen is not added yet: the arrow keys go through the list
  await expect(row(page, FLOOD)).toHaveCount(0);
  await card(page).getByRole("button", { name: en.Comparison.add }).click();
  await expect(row(page, FLOOD)).toContainText(/\d%.*\d%/);
  await expect(card(page).getByRole("status")).toHaveText(FLOOD);
  await expect(choice.getByRole("option", { name: FLOOD })).toHaveCount(0);
  await more.click();
  await expect(row(page, STUDENTS)).toHaveCount(0);
  await expect(row(page, FLOOD)).toBeVisible();
});

test("a comparison in the chat reads the rows that it came without, and keeps them in their places", async ({ page }) => {
  await page.setViewportSize({ width: 320, height: 900 });
  await open(page, "gd");
  let answer = () => {};
  const held = new Promise<void>((go) => (answer = go));
  await page.route("**/api/v1/compare?**", async (route) => {
    await held;
    await route.continue();
  });
  await compared(page);
  await expect(card(page).locator("tr[aria-busy]").first()).toContainText("…");
  const before = await measures(page);
  expect(before).toHaveLength(9); // the overall, and eight
  answer();
  await expect(card(page).locator("tr[aria-busy]")).toHaveCount(0);
  const after = await measures(page);
  // A mark of the two nations' measures may be behind a name now
  expect(after.slice(0, 9).map((label, i) => label.startsWith(before[i]))).toEqual(before.map(() => true));
  await expect(card(page)).toContainText(gd.Comparison.byWeight);
  expect(await card(page).evaluate((c) => c.scrollWidth - c.clientWidth)).toBe(0);
});

test("where those cannot be read it says so, and asks for no others until the reader does", async ({ page }) => {
  await open(page);
  const asked = requests(page);
  await page.route("**/api/v1/compare?**", (route) => route.fulfill({ status: 500, body: "{}" }));
  await compared(page);
  await expect(card(page).getByRole("alert")).toContainText("Couldn't compare");
  await expect(card(page).locator("tr[aria-busy]")).toHaveCount(0);
  // Those of its rows that count, and the others behind More rows
  expect((await measures(page)).length).toBe(1 + ["house_price", "crime_violence", "gp_distance", "no2"].length);
  await page.waitForTimeout(500);
  expect(asked.size).toBe(1);
  await moreRows(page).click();
  await expect(row(page, STUDENTS)).toContainText("57%");

  // One that was to be added can be added again
  await add(page, FLOOD);
  await expect.poll(() => asked.size).toBe(2);
  await expect(card(page).locator("tr[aria-busy]")).toHaveCount(0);
  await expect(row(page, FLOOD)).toHaveCount(0);
  await expect(card(page).getByRole("alert")).toBeVisible();
  await page.waitForTimeout(500);
  expect(asked.size).toBe(2);
  await page.unroute("**/api/v1/compare?**");
  await add(page, FLOOD);
  await expect(row(page, FLOOD)).toContainText(/\d%.*\d%/);
  await expect(card(page).getByRole("alert")).toHaveCount(0);
  // And as it answers again, the eight that count most are there
  await moreRows(page).click();
  await expect(row(page, "Health and disability")).toHaveCount(1);
  expect(await measures(page)).toHaveLength(10);
  await expect(card(page).locator("tr[aria-busy]")).toHaveCount(0);
});

test("an answer that comes after the reader has asked for more changes nothing", async ({ page }) => {
  await open(page);
  const late: (() => void)[] = [];
  let down = false;
  await page.route("**/api/v1/compare?**", async (route) => {
    if (route.request().url().includes("flood_risk")) return down ? route.fulfill({ status: 500, body: "{}" }) : route.continue();
    await new Promise<void>((go) => late.push(go));
    // The page has given up this one
    await (down ? route.continue() : route.fulfill({ status: 500, body: "{}" })).catch(() => {});
  });
  await compared(page);
  await expect(card(page).locator("tr[aria-busy]").first()).toBeVisible();
  await moreRows(page).click();
  await add(page, FLOOD);
  await expect(row(page, FLOOD)).toContainText(/\d%.*\d%/);
  const before = await measures(page);
  late.splice(0).forEach((go) => go());
  await page.waitForTimeout(700);
  await expect(card(page).getByRole("alert")).toHaveCount(0);
  expect(await measures(page)).toEqual(before);

  // The other way about: the later one fails, and that is said as long as it is so
  down = true;
  await page.reload();
  await compared(page);
  await expect(card(page).locator("tr[aria-busy]").first()).toBeVisible();
  await moreRows(page).click();
  await add(page, FLOOD);
  await expect(card(page).getByRole("alert")).toBeVisible();
  late.splice(0).forEach((go) => go());
  await page.waitForTimeout(700);
  await expect(card(page).getByRole("alert")).toBeVisible();
});

test("the rows that are read later are marked as those that it came with", async ({ page }) => {
  await open(page);
  const note = "Not one measure. England: this. Wales: that.";
  await page.route("**/api/v1/compare?**", (route) => {
    const ids = new URL(route.request().url()).searchParams.getAll("measures").map((m) => m.replace("indicator:", ""));
    const of = <T>(value: T) => Object.fromEntries(ids.map((id) => [id, value]));
    return route.fulfill({ json: {
      ...result,
      areas: result.areas.map((a, i) => ({ ...a, indicators: of(i ? 1500 : 1200) })),
      rows: ids.map((id) => ({ measure: `indicator:${id}`, label: id, unit: "", better: "lower", best: [AREAS[0].code] })),
      indicator_labels: of("a label"), across_nations: of(note), estimated: of([AREAS[1].code]),
    } });
  });
  await compared(page, { across_nations: { students_share: "Not one measure either." } });
  const tax = row(page, "Health and disability");
  await expect(tax).toHaveCount(1);
  await expect(card(page).locator("tr[aria-busy]")).toHaveCount(0);
  const [better, worse] = [tax.getByRole("cell").nth(1), tax.getByRole("cell").nth(2)];
  await expect(better).toHaveCSS("font-weight", "600");
  await expect(worse).toHaveCSS("font-weight", "400");
  await expect(worse).toContainText(en.Quality.imputed);
  await expect(better).not.toContainText(en.Quality.imputed);
  await expect(tax.getByTestId("across-nations-mark")).toHaveCount(1);
  // The notes are those of the rows that can be seen
  const notes = card(page).getByTestId("across-nations");
  await expect(notes).toContainText(`Health and disability: ${note}`);
  await expect(notes).not.toContainText(STUDENTS);
  await moreRows(page).click();
  await expect(notes).toContainText(`${STUDENTS}: Not one measure either.`);
});

test("the order is that of the weights it was made with, when the reader has others since", async ({ page }) => {
  const theme_weights = { climate: 3, safety: 0 };
  await page.addInitScript((w) => {
    if (!location.hash) history.replaceState(null, "", `#${encodeURIComponent(JSON.stringify({ p: "balanced", w }))}`);
  }, theme_weights);
  await open(page);
  await compared(page, { preset: "balanced (adjusted)", theme_weights });
  await expect(card(page).locator("tr[aria-busy]")).toHaveCount(0);
  const before = await measures(page);
  expect(before[1]).toMatch(/Sunshine|Wet days/);
  expect(before).not.toContain("Violent offences");
  await page.getByTestId("tab-weights").click();
  await page.getByTestId("preset-select").selectOption("commuter");
  await page.getByTestId("tab-assistant").click();
  expect(await measures(page)).toEqual(before);
  // The card is drawn anew when the reader comes back from another page
  await page.getByRole("link", { name: en.Header.howScoresWork }).click();
  await page.waitForURL(/methodology/);
  await page.getByRole("link", { name: en.Docs.backToMap }).first().click();
  await expect(card(page)).toBeVisible({ timeout: 30_000 });
  await expect(card(page).locator("tr[aria-busy]")).toHaveCount(0);
  expect(await measures(page)).toEqual(before);
});

test("a measure that none of the areas has a figure for is said to be so when it is added", async ({ page }) => {
  await open(page);
  // As the API answers for two areas without one
  await page.route("**/api/v1/compare?**flood_risk**", async (route) => {
    const response = await route.fetch();
    const { indicator_labels: { flood_risk: label, ...indicator_labels }, ...body } = await response.json();
    const not_checked = [{ asked: "indicator:flood_risk", measure: "indicator:flood_risk", label, reason: "no_figure", nations: [], instead: null }];
    await route.fulfill({ response, json: { ...body, indicator_labels, not_checked } });
  });
  await compareAsRetired(page);
  await moreRows(page).click();
  await expect(card(page).getByTestId("not-checked")).toHaveCount(0);
  const status = card(page).getByRole("status");
  await add(page, COAST);
  await expect(status).toHaveText(COAST);
  await add(page, FLOOD);
  await expect(card(page).getByTestId("not-checked")).toHaveText("Not checked: no area here has a figure for “Homes at risk of flooding”.");
  await expect(row(page, FLOOD)).toHaveCount(0);
  // It is read out where it stands, and the one before it is not named again
  await expect(card(page).locator("[aria-live=polite]").getByTestId("not-checked")).toHaveCount(1);
  await expect(status).toBeEmpty();

  // Nor is it where the next one cannot be read
  await add(page, "Hilliness around homes");
  await expect(status).toHaveText("Hilliness around homes");
  await page.route("**/api/v1/compare?**", (route) => route.fulfill({ status: 500, body: "{}" }));
  await add(page, "Tree cover around homes");
  await expect(card(page).getByRole("alert")).toBeVisible();
  await expect(status).toBeEmpty();
});
