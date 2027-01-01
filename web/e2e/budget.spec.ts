import { type Page, expect, test } from "@playwright/test";
import cy from "../messages/cy.json" with { type: "json" };
import en from "../messages/en.json" with { type: "json" };
import { gate } from "./replay";
import { send } from "./send";

/**
 * A budget in "tell us who you are" is a limit of every list, and the page says so (#572). The
 * same description capped two rankings of four, and nothing on the page said that the others were
 * not. Every case holds on the demo dataset, which CI runs on, and on a full build.
 */

const FAMILY = "We are a family of four, about £320,000 to buy, near good schools";
const LIMIT = "Typical house price £320,000 or less";

async function open(page: Page, path = "/") {
  await page.goto(path);
  await expect(page.getByTestId("legend")).toBeVisible({ timeout: 30_000 });
  const skip = page.getByTestId("onboarding").getByRole("button", { name: en.Onboarding.skip });
  if (await skip.isVisible()) await skip.click();
}

/** Writes the description in the Weights tab and waits for its profile. */
async function describeYourself(page: Page, text = FAMILY) {
  await page.getByTestId("tab-weights").click();
  const box = page.getByTestId("profile-box");
  await box.getByTestId("profile-input").fill(text);
  await box.getByTestId("profile-build").click();
  await expect(page.getByTestId("profile-card")).toBeVisible({ timeout: 15_000 });
}

/** A browser that saved its profile before v0.8.0, with the budget in its words alone. It is there
 * before any page is: stored from one that was still opening, that one could read it too. */
const savedEarlier = (page: Page, description = FAMILY) =>
  page.addInitScript((words) => {
    if (localStorage.getItem("lix.profile")) return;
    localStorage.setItem("lix.welcomed", "1");
    localStorage.setItem("lix.profile", JSON.stringify({
      name: "Family of four", description: words, rationale: "Schools count more.", engine: "rules", preset: "family", theme_weights: { education: 3 }, indicator_weights: {},
    }));
  }, description);

/** Asks for a list and gives the last one's card. */
async function ask(page: Page, question: string, lists: number) {
  await page.getByTestId("tab-assistant").click();
  await send(page.getByTestId("chat").locator("textarea").first(), question);
  await expect(page.getByTestId("ranked-list")).toHaveCount(lists, { timeout: 30_000 });
  return page.getByTestId("ranked-list").last();
}

test("a budget in the description limits every list until it is taken off", async ({ page }) => {
  await open(page);
  await describeYourself(page);
  const budget = page.getByTestId("budget");
  await expect(budget).toContainText(en.Weights.budget.replace("{limit}", LIMIT));

  await expect(await ask(page, "What are the best areas in Leeds?", 1)).toContainText(LIMIT);
  // The answer sends the page its state back: the budget is still there, and on a reload too
  await page.getByTestId("tab-weights").click();
  await expect(budget).toContainText(LIMIT);
  await page.reload();
  await page.getByTestId("tab-weights").click();
  await expect(budget).toContainText(LIMIT);

  await page.getByRole("button", { name: `${en.Shortlist.remove}: ${LIMIT}` }).click();
  await expect(budget).toHaveCount(0);
  await expect(page.getByTestId("profile-card")).toBeVisible(); // the weights stay
  await page.reload();
  await page.getByTestId("tab-weights").click();
  await expect(page.getByTestId("profile-card")).toBeVisible();
  await expect(budget).toHaveCount(0);
  const list = await ask(page, "What are the best areas in Leeds?", 1);
  await expect(list).not.toContainText("320,000");
});

test("the budget of a profile that was saved before there was one is there when the page opens", async ({ page }) => {
  const asked: string[] = [];
  page.on("request", (r) => r.url().endsWith("/profile/budget") && asked.push(r.postData()!));
  await savedEarlier(page);
  await open(page);
  await page.getByTestId("tab-weights").click();
  const budget = page.getByTestId("budget");
  await expect(budget).toContainText(en.Weights.budget.replace("{limit}", LIMIT));
  // It is saved with the profile now: no other visit asks for it, and taken off it stays away
  for (const lines of [1, 0]) {
    if (!lines) await budget.getByRole("button").click();
    await expect(budget).toHaveCount(lines);
    await page.reload();
    await page.getByTestId("tab-weights").click();
    await expect(page.getByTestId("profile-card")).toBeVisible();
    await expect(budget).toHaveCount(lines);
  }
  expect(asked).toEqual([JSON.stringify({ description: FAMILY })]);
});

/** Holds back the answer to what budget a description has, and says when the page has asked. */
async function heldBudget(page: Page) {
  const [asked, answer] = [gate(), gate()];
  await page.route("**/profile/budget", async (route) => {
    asked.open();
    await answer.passed;
    await route.continue();
  });
  return { asked: asked.passed, answer: async () => {
    const came = page.waitForResponse("**/profile/budget");
    answer.open();
    await (await came).finished();
    // The page has read it
    await page.evaluate(() => new Promise((done) => setTimeout(done, 100)));
  } };
}

test("a budget that is read late is still there for who tried a preset meanwhile", async ({ page }) => {
  await savedEarlier(page);
  const budget = await heldBudget(page);
  await open(page);
  await budget.asked;
  await page.getByTestId("tab-weights").click();
  const picker = page.getByTestId("preset-select");
  await picker.selectOption("retiree");
  await budget.answer();
  await expect(picker).toHaveValue("retiree");
  await expect(page.getByTestId("budget")).toHaveCount(0);
  await picker.selectOption("__profile__");
  await expect(page.getByTestId("budget")).toContainText(LIMIT);
});

test("a budget that is read late is not put on a shared profile that was opened meanwhile", async ({ page }) => {
  await savedEarlier(page);
  const budget = await heldBudget(page);
  await open(page);
  await budget.asked;
  await page.evaluate((view) => void (location.hash = encodeURIComponent(JSON.stringify(view))), { p: "retiree", w: { safety: 2 }, n: "Quiet life" });
  await page.getByTestId("tab-weights").click();
  const chosen = page.getByTestId("preset-select").locator("option:checked");
  await expect(chosen).toContainText("Quiet life");
  await budget.answer();
  await expect(chosen).toContainText("Quiet life");
  await expect(page.getByTestId("budget")).toHaveCount(0);
});

test("a budget that is read late does not come back once it was taken off", async ({ page }) => {
  await savedEarlier(page);
  const budget = await heldBudget(page);
  await open(page);
  await budget.asked;
  // The assistant has read it as well, and the page has it from there
  await ask(page, "What are the best areas in Leeds?", 1);
  await page.getByTestId("tab-weights").click();
  await expect(page.getByTestId("budget")).toContainText(LIMIT);
  await page.getByTestId("budget-remove").click();
  await expect(page.getByTestId("budget")).toHaveCount(0);
  await budget.answer();
  await expect(page.getByTestId("profile-card")).toBeVisible();
  await expect(page.getByTestId("budget")).toHaveCount(0);
});

test("a key that is held down takes off one of two limits", async ({ page }) => {
  await open(page);
  await describeYourself(page, "£200,000 to buy or £1,200 a month to rent");
  const remove = page.getByTestId("budget-remove");
  await expect(remove).toHaveCount(2);
  await remove.first().focus();
  for (let held = 0; held < 4; held++) await page.keyboard.down("Enter");
  await expect(remove).toHaveCount(1);
  await expect(remove).toBeFocused();
  // Pressed again it does its work
  await page.keyboard.up("Enter");
  await page.keyboard.press("Enter");
  await expect(remove).toHaveCount(0);
});

test("who takes the budget off or clears the profile with a key keeps a place on the page", async ({ page }) => {
  await open(page);
  await describeYourself(page, "£200,000 to buy or £1,200 a month to rent");
  const remove = page.getByTestId("budget-remove");
  const picker = page.getByTestId("preset-select");
  // The second of two, and the first: the one that is left has the focus
  for (const nth of [1, 0]) {
    await expect(remove).toHaveCount(2);
    await remove.nth(nth).press("Enter");
    await expect(remove).toHaveCount(1);
    await expect(remove).toBeFocused();
    if (nth) await describeYourself(page, "£200,000 to buy or £1,200 a month to rent");
  }
  await remove.press("Enter");
  await expect(remove).toHaveCount(0);
  await expect(picker).toBeFocused();
  await page.getByTestId("profile-clear").press("Enter");
  await expect(page.getByTestId("profile-clear")).toHaveCount(0);
  await expect(picker).toBeFocused();
});

test("who keeps a shared profile, or goes back to their own, with a key keeps a place on the page", async ({ page, browser }) => {
  await open(page);
  await describeYourself(page);
  await expect(page).toHaveURL(/#/);
  const context = await browser.newContext();
  const other = await context.newPage();
  await open(other);
  await describeYourself(other, "Retired, we want peace and a pharmacy nearby");
  const own = await other.getByTestId("preset-select").locator("option:checked").textContent();
  for (const button of ["profile-back", "profile-keep"]) {
    await other.goto("about:blank");
    await other.goto(page.url());
    await other.getByTestId("tab-weights").click();
    await other.getByTestId(button).press("Enter");
    await expect(other.getByTestId(button)).toHaveCount(0);
    await expect(other.getByTestId("preset-select")).toBeFocused();
    const chosen = other.getByTestId("preset-select").locator("option:checked");
    if (button === "profile-back") await expect(chosen).toHaveText(own!);
    else await expect(chosen).not.toHaveText(own!);
  }
  await context.close();
});

test("who would buy or rent has one line for each, and a list needs one of them", async ({ page }) => {
  const [BUY, RENT] = ["Typical house price £200,000 or less", "Private rent (council average) £1,200 a month or less"];
  await open(page);
  await describeYourself(page, "£200,000 to buy or £1,200 a month to rent");
  const budget = page.getByTestId("budget");
  await expect(budget).toHaveCount(2);
  await expect(budget.first()).toContainText(en.Weights.budget.replace("{limit}", BUY));
  await expect(budget.last()).toContainText(`${en.Ranked.or} ${RENT}`);

  const list = await ask(page, "What are the best areas in Leeds?", 1);
  await expect(list.getByTestId("conditions")).toContainText(`${en.Ranked.or} ${RENT}`);
  // The council's rent is within it, so the dearest places are there too, with the price's limit
  await expect(list.getByTestId("figures").filter({ hasText: "limit £200,000" })).not.toHaveCount(0);
  await expect(list.getByTestId("figures").filter({ hasText: "limit £1,200" })).toHaveCount(0);

  await page.getByTestId("tab-weights").click();
  await page.getByRole("button", { name: `${en.Shortlist.remove}: ${BUY}` }).click();
  await expect(budget).toHaveCount(1);
  await expect(budget).toContainText(en.Weights.budget.replace("{limit}", RENT));
});

test("a shared link does not carry a budget", async ({ page, browser }) => {
  await open(page);
  await describeYourself(page);
  await expect(page.getByTestId("budget")).toBeVisible();
  await expect(page).toHaveURL(/#/);
  expect(decodeURIComponent(page.url())).not.toMatch(/320|house_price/);

  const context = await browser.newContext();
  const other = await context.newPage();
  await open(other, page.url());
  await other.getByTestId("tab-weights").click();
  await expect(other.getByTestId("profile-card")).toBeVisible();
  await expect(other.getByTestId("budget")).toHaveCount(0);
  await context.close();
});

test("the line of the budget fits a phone and is in the page's language", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await open(page);
  await page.getByTestId("locale-toggle").selectOption("cy");
  await expect(page.locator("html")).toHaveAttribute("lang", "cy-GB");
  await describeYourself(page, "Cyllideb o £250,000, dau o blant");
  const budget = page.getByTestId("budget");
  await expect(budget).toContainText(cy.Weights.budget.split("{")[0].trim());
  await expect(budget).toContainText("£250,000");
  const box = (await budget.boundingBox())!;
  expect(box.x + box.width).toBeLessThanOrEqual(390);
});
