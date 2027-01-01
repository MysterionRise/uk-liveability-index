import { type Page, expect, test } from "@playwright/test";
import en from "../messages/en.json" with { type: "json" };

/** A suburb in the search box is the neighbourhood of its name, as the assistant and a
 * comparison have it (#565). These two are in the demo's cities and on a full build. */
async function choose(page: Page, name: string, type: string) {
  await page.getByTestId("search").locator("input").fill(name);
  await page.getByRole("option").filter({ hasText: name }).filter({ hasText: type }).first().click({ timeout: 15_000 });
  await expect(page.getByRole("listbox")).toBeHidden();
}

test.beforeEach(async ({ page }) => {
  await page.addInitScript(() => localStorage.setItem("lix.welcomed", "1"));
  await page.goto("/");
  await expect(page.getByTestId("legend")).toBeVisible({ timeout: 60_000 });
});

test("a suburb in the search box opens the neighbourhood of its name", async ({ page }) => {
  // The card's own area, as the page asks for it
  const asked = page.waitForResponse((r) => /\/api\/v1\/areas\/[EWSNI]\d+/.test(r.url()) && r.ok());
  await choose(page, "Alwoodley", en.Search.types.suburb);
  const card = page.locator("#panel-area").getByTestId("area-profile");
  await expect(card).toContainText("Alwoodley, Leeds", { timeout: 30_000 });
  await expect(card).not.toContainText("Moor Allerton");
  // All of it, and not one small area (#256). The suburb's own point lies beside it
  await expect(card.getByTestId("other-level")).toContainText("the small area nearest its middle");
  await expect(card.getByTestId("resolved-from")).toHaveCount(0);
  // The map is over the area that the card is of
  const { centre } = await (await asked).json();
  const inView = () => page.evaluate(({ lon, lat }) => Boolean((window as any).__map?.getBounds().contains([lon, lat])), centre);
  await expect.poll(inView, { timeout: 15_000 }).toBe(true);
});

test("a small place whose centre is next door is not said to have it in the card's area", async ({ page }) => {
  await choose(page, "Portslade-by-Sea", en.Search.types.other);
  const card = page.locator("#panel-area").getByTestId("area-profile");
  await expect(card).toContainText("Portslade by Sea", { timeout: 30_000 });
  await expect(card).not.toContainText("The centre of");
});
