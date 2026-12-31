/** What the cards of a list say about it, and what the map beside them shows (v0.7.4). The
 * scripted assistant makes one call for each question; the sentences are the page's own. */
import { type ChildProcess, spawn } from "node:child_process";
import { readFileSync } from "node:fs";
import { createServer } from "node:net";

import { type Page, expect, test } from "@playwright/test";

import { send } from "./send";

async function ask(page: Page, text: string) {
  await send(page.getByTestId("chat").locator("textarea").first(), text);
}

test.beforeEach(async ({ page }) => {
  await page.goto("/");
  await expect(page.getByTestId("legend")).toBeVisible({ timeout: 30_000 });
});

test("a ranking with a price limit names it and counts what is left", async ({ page }) => {
  await ask(page, "What are the best areas in Leeds under £300k?");
  const card = page.getByTestId("ranked-list").first();
  await expect(card).toBeVisible({ timeout: 30_000 });
  // "24 matched" said neither of how many nor by what (#356); the limit has a line of its own (#489)
  await expect(card).toContainText(/\d+ of \d+ · 5 listed · weighting: Balanced/);
  await expect(card.getByTestId("conditions").getByRole("listitem")).toHaveText(/^Typical house price £300,000 or less\d+/);
});

test("a price limit nothing meets is a sentence, not a top 0", async ({ page }) => {
  await ask(page, "What are the best areas in Leeds under £5k?");
  const card = page.getByTestId("ranked-list").first();
  await expect(card).toBeVisible({ timeout: 30_000 });
  await expect(card.getByRole("heading", { level: 3 })).toHaveText("No matching areas in Leeds");
  await expect(card).toContainText("0 of");
  await expect(card).toContainText("No area here meets every condition above");
});

test("a price limit where no area has a price is said not to be checked, above the list", async ({ page }) => {
  await ask(page, "What are the best areas in Dublin under £300k?");
  const card = page.getByTestId("ranked-list").first();
  await expect(card).toBeVisible({ timeout: 30_000 });
  // The five areas stood there as if each were under £300,000 (#489)
  await expect(card.getByTestId("not-checked")).toHaveText(
    "Not checked: “Typical house price” is not available in Ireland.",
  );
  await expect(card.locator("ol > li")).toHaveCount(5);
  await expect(card.locator("ol")).not.toContainText("typical price");
  await expect(card).not.toContainText("£");
});

test("a list of the nearest places says how many there are", async ({ page }) => {
  await ask(page, "Show me well-run pubs near LS6 3AA");
  const card = page.getByTestId("poi-list").first();
  await expect(card).toBeVisible({ timeout: 30_000 });
  // "8 found" was the list's limit (#355)
  await expect(card).toContainText(/8 nearest of \d+ within 1\.5 km/);
  await expect(card.getByRole("listitem")).toHaveCount(8);
});

test("well-run pubs in Ireland are said to have no ratings", async ({ page }) => {
  await ask(page, "Show me well-run pubs near Ranelagh");
  const card = page.getByTestId("poi-list").first();
  await expect(card).toBeVisible({ timeout: 30_000 });
  await expect(card).toContainText("The index has no food hygiene ratings for pubs in Ireland");
  await expect(card).not.toContainText("larger radius");
});

/** The map's markers, and whether the middle of every named point is on the map. */
const markers = (page: Page) =>
  page.evaluate(() => (window as any).__map.getSource("pois").serialize().data.features.length);
const inView = (page: Page, points: [number, number][]) =>
  page.evaluate((at) => {
    const m = (window as any).__map;
    return !m.isMoving() && at.every((p) => m.getBounds().contains(p));
  }, points);

test("the map follows a comparison, and a ranking by the overall score colours it so", async ({ page }) => {
  const HEADINGLEY: [number, number] = [-1.577, 53.82];
  const CARDIFF_BAY: [number, number] = [-3.165, 51.465];
  await ask(page, "Where is the least noise in Leeds?");
  await expect(page.getByTestId("legend")).toContainText("noise", { timeout: 30_000 });
  await ask(page, "Show me well-run pubs near LS6 3AA");
  await expect.poll(() => markers(page), { timeout: 30_000 }).toBeGreaterThan(0);
  await expect.poll(() => inView(page, [HEADINGLEY])).toBe(true);
  expect(await inView(page, [CARDIFF_BAY])).toBe(false);

  await ask(page, "Compare Headingley and Cardiff Bay");
  await expect(page.getByTestId("comparison")).toBeVisible({ timeout: 30_000 });
  // The map stayed at the pubs, with neither area outlined in view (#361)
  await expect.poll(() => inView(page, [HEADINGLEY, CARDIFF_BAY]), { timeout: 15_000 }).toBe(true);
  expect(await markers(page)).toBe(0);
  await expect(page.getByTestId("legend")).toContainText("noise");

  // A pub in the older card went to a map without a marker on it
  await page.getByTestId("poi-list").getByRole("listitem").first().getByRole("button").click();
  await expect.poll(() => markers(page)).toBe(8);
  await expect.poll(() => inView(page, [CARDIFF_BAY])).toBe(false);

  await ask(page, "What are the best areas in Leeds?");
  await expect(page.getByTestId("ranked-list")).toHaveCount(2, { timeout: 30_000 });
  await expect(page.getByTestId("legend")).toContainText("Overall");
  await expect(page.getByTestId("legend")).not.toContainText("noise");
});

test("a comparison across the border says which themes each overall leaves out", async ({ page }) => {
  await ask(page, "Compare Dublin and Belfast");
  const card = page.getByTestId("comparison").first();
  await expect(card).toBeVisible({ timeout: 30_000 });
  // 72 stood in bold beside 62, and the 72 was of seven themes (#410)
  await expect(card.getByTestId("overall-excludes")).toHaveText([
    "Ireland: the overall leaves out Schools & childcare and Housing & affordability.",
    "Northern Ireland: the overall leaves out Schools & childcare.",
  ]);
  const overall = card.getByRole("row", { name: "Overall" }).first().getByRole("cell");
  for (const i of [1, 2]) await expect(overall.nth(i)).not.toHaveClass(/font-semibold/);

  await ask(page, "Compare Headingley and Cardiff Bay");
  const same = page.getByTestId("comparison").nth(1);
  await expect(same).toBeVisible({ timeout: 30_000 });
  await expect(same.getByTestId("overall-excludes")).toHaveCount(0);
  await expect(same.locator("tbody tr").first().locator("td.font-semibold")).toHaveCount(1);
});

test.describe("without a model key", () => {
  let api: ChildProcess;
  let base: string;

  // The suite's API answers from a script, which makes a new id for each call. This one plays
  // the recordings, as an API without a key does
  test.beforeAll(async () => {
    test.setTimeout(120_000);
    const port = await new Promise<number>((resolve) => {
      const free = createServer().listen(0, "127.0.0.1", () => {
        const { port } = free.address() as { port: number };
        free.close(() => resolve(port));
      });
    });
    base = `http://127.0.0.1:${port}`;
    api = spawn("uv", ["run", "--frozen", "lix-api"], {
      cwd: "..",
      env: { ...process.env, LIX_MODEL: "replay", LIX_PORT: String(port) },
      stdio: "ignore",
    });
    await expect
      .poll(() => fetch(`${base}/health`).then((r) => r.ok, () => false), { timeout: 100_000 })
      .toBe(true);
  });
  test.afterAll(() => {
    api.kill();
  });

  test("a recorded question asked twice has its card both times", async ({ page }) => {
    await page.route("**/api/copilotkit/agent/default/run", async (route) => {
      const response = await route.fetch({ url: `${base}/agent` });
      await route.fulfill({ response });
    });
    // Its own words, as they are recorded: they change with every recording
    const recordings: Record<string, { parts: { part_kind: string; content?: string }[] }[]> = JSON.parse(
      readFileSync("../config/demo_cassettes.json", "utf8"),
    );
    const reply = recordings["compare far headingley and chapel allerton"].at(-1)!.parts.find((p) => p.part_kind === "text")!;
    const words = reply.content!.split(/[*\n]/).find((run) => run.length > 40)!.slice(0, 40).trim();
    for (const n of [1, 2]) {
      await ask(page, "Compare Far Headingley and Chapel Allerton");
      // The answer is there in any case; the second one's card was missing (#487)
      await expect(page.getByTestId("copilot-assistant-message").filter({ hasText: words })).toHaveCount(n, {
        timeout: 30_000,
      });
      await expect(page.getByTestId("comparison")).toHaveCount(n);
    }
  });
});
