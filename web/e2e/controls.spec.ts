import { type Page, expect, test } from "@playwright/test";
import cy from "../messages/cy.json" with { type: "json" };
import en from "../messages/en.json" with { type: "json" };

/**
 * The page's controls at every width and from the keyboard (v0.7.4). Every case holds on the
 * demo dataset, which CI runs on, and on a full build.
 */

async function open(page: Page, path = "/") {
  await page.goto(path);
  await expect(page.getByTestId("legend")).toBeVisible({ timeout: 30_000 });
  const skip = page.getByTestId("onboarding").getByRole("button", { name: en.Onboarding.skip });
  if (await skip.isVisible()) await skip.click();
}

const searchBox = (page: Page) => page.getByTestId("search").locator("input");

/** Types into the search box and waits for its list. */
async function search(page: Page, text: string) {
  await searchBox(page).fill(text);
  await expect(page.getByRole("option").first()).toBeVisible({ timeout: 15_000 });
}

test("the search list is inside the window at every width", async ({ page }) => {
  await open(page);
  await search(page, "Leeds");
  const list = page.getByRole("listbox");
  const inside = async (width: number) => {
    const box = (await list.boundingBox())!;
    expect(box.x, `left edge at ${width}`).toBeGreaterThanOrEqual(0);
    expect(box.x + box.width, `right edge at ${width}`).toBeLessThanOrEqual(width);
  };
  // It began 64 px off the left edge from 762 px, where the header fits into one row (#364)
  for (const width of [320, 390, 639, 640, 700, 762, 768, 800, 825, 900, 1024, 1280]) {
    // Opened at this width, and open while the window comes to it
    await page.setViewportSize({ width, height: 800 });
    await expect(async () => inside(width)).toPass({ timeout: 2_000 });
    await searchBox(page).press("Escape");
    await expect(list).toBeHidden();
    await searchBox(page).blur();
    // (The box closes its list 150 ms after the focus has left it)
    await page.waitForTimeout(250);
    await searchBox(page).focus();
    await expect(list).toBeVisible();
    await inside(width);
  }
});

test("the search list is there for who is searching, and goes away", async ({ page }) => {
  await open(page);
  const list = page.getByRole("listbox");
  await search(page, "Leeds");

  // A press beside it closes it, also where the box keeps the focus (a touch screen)
  await page.getByTestId("legend").dispatchEvent("pointerdown");
  await expect(list).toBeHidden();
  await expect(searchBox(page)).toBeFocused();

  // So does Escape when there is nothing to choose, and the text stays
  await searchBox(page).fill("Qwertyville");
  await expect(list).toBeVisible({ timeout: 15_000 });
  await searchBox(page).press("Escape");
  await expect(list).toBeHidden();
  await expect(searchBox(page)).toHaveValue("Qwertyville");

  // A choice puts the place's name in the box, which is searched for in its turn
  await search(page, "Headin");
  const again = page.waitForResponse((r) => /\/search\?.*Headingley/.test(r.url()));
  await page.getByRole("option").first().click();
  await again;
  await page.waitForTimeout(300);
  await expect(list).toBeHidden();
});

test("a change of language leaves the search list closed", async ({ page }) => {
  await open(page);
  await search(page, "Leeds");
  await searchBox(page).press("Escape");
  await page.getByTestId("locale-toggle").focus();
  const again = page.waitForResponse((r) => /\/search\?.*locale=cy/.test(r.url()));
  await page.getByTestId("locale-toggle").selectOption("cy");
  await again;
  await page.waitForTimeout(300);
  // It opened over the map, and neither Escape nor a click elsewhere closed it (#364)
  await expect(page.getByRole("listbox")).toBeHidden();
  // The results are in the new language for who comes back to the box
  await searchBox(page).focus();
  await expect(page.getByRole("option").filter({ hasText: cy.Search.kinds.place }).first()).toBeVisible();
});
