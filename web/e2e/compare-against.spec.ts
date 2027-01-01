import { type Page, expect, test } from "@playwright/test";

/** What stands over a strength or a weak spot on the card, and the colour that the map gives the
 * same area for that measure, on each setting of "Compare against" (#579). The colour is the middle
 * of the areas that are level, of which the card speaks where they are many (#680). On the demo
 * dataset, which CI runs on, and on a full build: one area of each nation, in both. */

const AREAS = { E: "E01011350", W: "W01001738", S: "S01014471", N: "N21000201", I: "I01016699" };
const hash = (view: object) => `/#${encodeURIComponent(JSON.stringify(view))}`;

/** The percentile that an area is coloured by. */
const onTheMap = (page: Page, code: string) =>
  page.evaluate(
    (id) => (window as any).__map.getFeatureState({ source: "lsoa", sourceLayer: "lsoa", id })?.v as number,
    code,
  );

for (const [nation, code] of Object.entries(AREAS)) {
  test(`the card and the map give an area of ${nation} the same percentile, on each setting`, async ({ page }) => {
    await page.addInitScript(() => localStorage.setItem("lix.welcomed", "1"));
    await page.goto(hash({ p: "balanced", s: code }));
    const card = page.getByTestId("area-profile");
    await expect(card).toBeVisible({ timeout: 60_000 });
    const seen = new Set<string>();
    for (const base of ["uk", "nation", "urban_rural"]) {
      await page.getByTestId("tab-weights").click();
      await page.getByTestId("compare-within").selectOption(base);
      await page.getByTestId("tab-area").click();
      const standings = card.locator("div[title*=': better than ']");
      await expect(standings.nth(1), base).toBeVisible();
      const titles = await standings.evaluateAll((of) => of.map((d) => (d as HTMLElement).title));
      seen.add(titles.join());
      await page.getByTestId("tab-weights").click();
      // What it is best in, and what it is worst in
      for (const title of [titles[0], titles[titles.length - 1]]) {
        const [, measure, behind, level] = title.match(/^(.*): better than (\d+)% of .*?(?:, level with (\d+)%)?$/)!;
        const middle = Number(behind) + Number(level ?? 0) / 2;
        await page.getByTestId("layer-select").selectOption({ label: measure });
        await expect(page.getByTestId("legend")).toContainText(measure);
        // (The map ranks whole hundredths of a score, which can place an area a point off: #608)
        await expect
          .poll(async () => Math.abs((await onTheMap(page, code)) - middle), { message: `${base}: ${title}` })
          .toBeLessThanOrEqual(1.5);
      }
    }
    // Each setting has its own
    expect(seen.size).toBe(3);
  });
}
