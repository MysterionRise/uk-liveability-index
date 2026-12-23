/** What the cards of a list say about it, and what the map beside them shows (v0.7.4). The
 * scripted assistant makes one call for each question; the sentences are the page's own. */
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
  // "24 matched" said neither of how many nor by what (#356)
  await expect(card).toContainText(/\d+ of \d+ · Typical house price £300,000 or less · weighting: Balanced/);
});

test("a price limit nothing meets is a sentence, not a top 0", async ({ page }) => {
  await ask(page, "What are the best areas in Leeds under £5k?");
  const card = page.getByTestId("ranked-list").first();
  await expect(card).toBeVisible({ timeout: 30_000 });
  await expect(card.getByRole("heading")).toHaveText("No matching areas in Leeds");
  await expect(card).toContainText("0 of");
  await expect(card).toContainText("No area here meets every condition above");
});

test("a price limit where no area has a price is refused with the reason, without a card", async ({ page }) => {
  await ask(page, "What are the best areas in Dublin under £300k?");
  await expect(page.getByTestId("chat")).toContainText("Typical house price is not available in Ireland", {
    timeout: 30_000,
  });
  await expect(page.getByTestId("ranked-list")).toHaveCount(0);
});
