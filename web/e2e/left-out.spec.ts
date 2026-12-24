import { expect, test } from "@playwright/test";
import cy from "../messages/cy.json" with { type: "json" };
import en from "../messages/en.json" with { type: "json" };
import ga from "../messages/ga.json" with { type: "json" };
import gd from "../messages/gd.json" with { type: "json" };
import { send } from "./send";

/** A theme's score that is without one of its measures says which (#524). Leeds 041C has a GP
 * nearby and no ratings for its patients' practices, on the demo dataset and on a full build. */
const LSOA = "E01011723";
const words = { en, cy, gd, ga };

for (const locale of ["en", "cy", "gd", "ga"] as const) {
  test(`the card says which measure a score is without, in ${locale}`, async ({ page }) => {
    await page.addInitScript((l) => {
      localStorage.setItem("lix.welcomed", "1");
      localStorage.setItem("lix.locale", l);
    }, locale);
    await page.goto(`/#${encodeURIComponent(JSON.stringify({ p: "balanced", s: LSOA }))}`);
    const line = page.getByTestId("area-profile").getByTestId("left-out");
    await expect(line).toHaveCount(1, { timeout: 30_000 });
    const [before] = words[locale].Profile.leftOut.split("{measures}");
    await expect(line).toContainText(before);
    // The measure has its name in the page's language
    if (locale === "en") await expect(line).toHaveText(`${before}GP practice ratings`);
    else await expect(line).not.toContainText("GP practice ratings");
  });
}

test("a comparison marks the score and says which measure it is without", async ({ page }) => {
  await page.addInitScript(() => localStorage.setItem("lix.welcomed", "1"));
  await page.goto("/");
  await expect(page.getByTestId("legend")).toBeAttached({ timeout: 30_000 });
  await send(page.getByTestId("chat").locator("textarea"), `Compare ${LSOA} and Headingley`);
  const card = page.getByTestId("comparison");
  await expect(card).toBeVisible({ timeout: 30_000 });
  await expect(card.getByTestId("left-out")).toHaveCount(1);
  await expect(card.getByTestId("left-out")).toHaveText(/^\* Leeds 041C.*, Health services: left out, no data: GP practice ratings$/);
  await expect(card.getByRole("row", { name: "Health services" })).toContainText(/\d\*/);
  await expect(card.getByRole("row", { name: "Safety" })).not.toContainText("*");
});

test("the explanation of a score says it before the theme is opened", async ({ page }) => {
  await page.addInitScript(() => localStorage.setItem("lix.welcomed", "1"));
  await page.goto("/");
  await expect(page.getByTestId("legend")).toBeAttached({ timeout: 30_000 });
  await send(page.getByTestId("chat").locator("textarea"), `Why this score for ${LSOA}`);
  const card = page.getByTestId("explainer");
  await expect(card).toBeVisible({ timeout: 30_000 });
  await expect(card.getByTestId("left-out")).toHaveText("Left out, no data here: GP practice ratings");
});
