import { type Locator, type Page, expect, test } from "@playwright/test";
import cy from "../messages/cy.json" with { type: "json" };
import en from "../messages/en.json" with { type: "json" };
import { send } from "./send";

/**
 * The page's controls at every width and from the keyboard (v0.7.4). Every case holds on the
 * demo dataset, which CI runs on, and on a full build.
 */

// Leeds 034A, in both
const LSOA = "E01011350";
const hash = (view: object) => `/#${encodeURIComponent(JSON.stringify(view))}`;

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

test("areas of one name in one council are listed with what each lies around", async ({ page }) => {
  // Waterford's two Kilmeadans, as the API gives them: no council of the demo repeats a name
  const [lon, lat] = [-7.2, 52.2];
  const area = (code: string, around: string | null, kind = "msoa") => ({
    kind, name: "Kilmeadan", name_en: null, detail: around ? `Waterford (${code})` : "Waterford", place_type: around ? null : "Village", around, code, lsoa21cd: null,
    centre: { lat, lon }, bbox: [lon - 0.1, lat - 0.1, lon + 0.1, lat + 0.1],
  });
  await page.route(/\/search\?/, (route) =>
    route.fulfill({ json: [area("I02002702", "Ballyduff"), area("I02002703", "Portlaw"), area("osm:52268255", null, "place")] }),
  );
  await open(page);
  await page.getByTestId("search").locator("input").pressSequentially("Kilmeadan");
  const rows = page.getByRole("listbox").getByRole("option");
  await expect(rows).toHaveCount(3, { timeout: 15_000 });
  await expect(rows.nth(0)).toContainText("around Ballyduff · Waterford");
  await expect(rows.nth(1)).toContainText("around Portlaw · Waterford");
  await expect(rows.nth(2)).not.toContainText("around");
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

/** What has the focus: nothing (the page itself), or a control and the panel it is in. */
const focus = (page: Page) =>
  page.evaluate(() => {
    const el = document.activeElement;
    if (!el || el === document.body) return "nothing";
    return el.closest('[data-testid="side-panel"]') ? "a control of the panel" : "another control";
  });

const saved = [
  { code: LSOA, name: "Chapel Allerton North, Leeds", centre: { lat: 53.83, lon: -1.54 } },
  { code: "E01011349", name: "The other one, Leeds", centre: { lat: 53.83, lon: -1.54 } },
];

// Pressed from the keyboard, each of these went out of use or away, and took the focus with
// it: the next Tab began at the top of the page or left it (#372)
const CONTROLS: Record<string, { view?: object; tab: string; button: (page: Page) => Locator; done: (page: Page) => Promise<void> }> = {
  "Add to shortlist": {
    view: { s: LSOA },
    tab: "area",
    button: (page) => page.getByTestId("area-profile").getByRole("button", { name: en.Profile.addToShortlist }),
    done: (page) => expect(page.getByTestId("tab-shortlist")).toContainText("3"),
  },
  "Remove, with an area after it": {
    tab: "shortlist",
    button: (page) => page.getByRole("button", { name: en.Shortlist.remove }).first(),
    done: (page) => expect(page.getByTestId("shortlist").locator("li:not([data-removed])")).toHaveCount(1),
  },
  "Remove, on the last row": {
    tab: "shortlist",
    button: (page) => page.getByRole("button", { name: en.Shortlist.remove }).last(),
    done: (page) => expect(page.getByTestId("shortlist").locator("li:not([data-removed])")).toHaveCount(1),
  },
  Reset: {
    view: { p: "balanced", w: { safety: 3 } },
    tab: "weights",
    button: (page) => page.getByTestId("weights-reset"),
    done: (page) => expect(page.getByTestId("weight-safety")).toHaveValue("1"),
  },
  "Build my profile": {
    tab: "weights",
    button: (page) => page.getByTestId("profile-build"),
    done: (page) => expect(page.getByTestId("profile-card")).toBeVisible({ timeout: 30_000 }),
  },
  "Run query": {
    view: { m: "analyst" },
    tab: "analyst",
    button: (page) => page.getByTestId("analyst").getByRole("button", { name: en.Analyst.run }),
    done: (page) => expect(page.getByTestId("sql-result")).toBeVisible({ timeout: 30_000 }),
  },
};

for (const [name, control] of Object.entries(CONTROLS)) {
  test(`the focus stays in the panel after ${name}`, async ({ page }) => {
    await page.addInitScript(([areas]) => {
      if (!localStorage.getItem("lix.shortlist")) localStorage.setItem("lix.shortlist", JSON.stringify(areas));
    }, [name === "Add to shortlist" ? [saved[1], { ...saved[1], code: "E01011351" }] : saved]);
    await open(page, control.view ? hash(control.view) : "/");
    if (control.tab === "analyst") await page.getByTestId("analyst-toggle").check();
    await page.getByTestId(`tab-${control.tab}`).click();
    if (name === "Build my profile") {
      await page.getByTestId("profile-box").getByTestId("profile-input").fill("We have two small children and no car");
    }
    const button = control.button(page);
    await button.focus();
    await page.keyboard.press("Enter");
    await control.done(page);
    // The browser drops the focus of a button that went out of use a frame later
    await page.waitForTimeout(200);
    expect(await focus(page)).toBe("a control of the panel");
  });
}

test("the focus is on the tab when the last saved area is removed", async ({ page }) => {
  await page.addInitScript(([areas]) => localStorage.setItem("lix.shortlist", JSON.stringify(areas)), [saved.slice(0, 1)]);
  await open(page);
  await page.getByTestId("tab-shortlist").click();
  await page.getByRole("button", { name: en.Shortlist.remove }).focus();
  await page.keyboard.press("Enter");
  await expect(page.getByTestId("shortlist").locator("li:not([data-removed])")).toHaveCount(0);
  await expect(page.getByTestId("tab-shortlist")).toBeFocused();
});

test("the focus is in the chat box when a reply ends under the Stop button", async ({ page }) => {
  await open(page);
  const box = page.getByTestId("chat").locator("textarea").first();
  // (The first message brings a new box, which takes the focus by itself)
  await send(box, "Use family weights please");
  await expect(page.getByText(en.Registry.weightsSet)).toBeVisible({ timeout: 30_000 });
  // The reply waits until the button that stops it has the focus
  let release = () => {};
  const held = new Promise<void>((resolve) => (release = resolve));
  await page.route("**/api/copilotkit/**", async (route) => {
    const request = route.request();
    if (request.method() === "POST" && request.url().endsWith("/run")) await held;
    await route.continue();
  });
  await send(box, "Compare Leeds and Edinburgh");
  const button = page.getByTestId("copilot-send-button");
  await expect(button).toHaveAttribute("aria-label", en.SidePanel.stop);
  await button.focus();
  await expect(button).toBeFocused();
  release();
  await expect(page.getByTestId("comparison")).toBeVisible({ timeout: 30_000 });
  await expect(button).toBeDisabled({ timeout: 30_000 });
  await expect(box).toBeFocused();
});

test("a saved area's star takes it out again", async ({ page }) => {
  await open(page, hash({ s: LSOA }));
  const card = page.getByTestId("area-profile");
  await card.getByRole("button", { name: en.Profile.addToShortlist }).click();
  await expect(page.getByTestId("tab-shortlist")).toContainText("1");
  await card.getByRole("button", { name: en.Profile.inShortlist }).click();
  await expect(page.getByTestId("tab-shortlist")).toHaveText(en.SidePanel.tabs.shortlist);
  await expect(card.getByRole("button", { name: en.Profile.addToShortlist })).toBeFocused();
});

/** How many pixels of the focus colour are in a picture of this part of the page. */
async function focusPixels(page: Page, part: Locator) {
  const png = (await page.screenshot({ clip: (await part.boundingBox())! })).toString("base64");
  return page.evaluate(async (data) => {
    const bitmap = await createImageBitmap(new Blob([Uint8Array.from(atob(data), (c) => c.charCodeAt(0))]));
    const canvas = new OffscreenCanvas(bitmap.width, bitmap.height);
    const ctx = canvas.getContext("2d")!;
    ctx.fillStyle = getComputedStyle(document.documentElement).getPropertyValue("--focus").trim();
    const [r, g, b] = [1, 3, 5].map((i) => parseInt((ctx.fillStyle as string).slice(i, i + 2), 16));
    ctx.drawImage(bitmap, 0, 0);
    const { data: px } = ctx.getImageData(0, 0, bitmap.width, bitmap.height);
    let count = 0;
    for (let i = 0; i < px.length; i += 4) {
      if (Math.abs(px[i] - r) < 4 && Math.abs(px[i + 1] - g) < 4 && Math.abs(px[i + 2] - b) < 4) count++;
    }
    return count;
  }, png);
}

for (const colorScheme of ["light", "dark"] as const) {
  test(`the focus can be seen on the map, its buttons, the search list and the chat box, in ${colorScheme}`, async ({ page }) => {
    await page.emulateMedia({ colorScheme });
    await open(page);
    const map = page.getByTestId("map");
    const { width, height } = (await map.boundingBox())!;
    await page.getByTestId("tab-assistant").focus();
    const before = await focusPixels(page, map);

    // From the search box on, as a keyboard comes to it
    await searchBox(page).focus();
    const canvas = page.locator(".maplibregl-canvas");
    for (let i = 0; i < 12 && !(await canvas.evaluate((el) => el === document.activeElement)); i++) await page.keyboard.press("Tab");
    await expect(canvas).toBeFocused();
    // Two pixels along each side, less what the legend and the buttons cover. There were none:
    // the ring was outside the map, which cuts off what is outside it (#373)
    expect.soft((await focusPixels(page, map)) - before).toBeGreaterThan(2 * (width + height));

    const ring = (el: Locator) =>
      el.evaluate((node) => {
        const probe = document.body.appendChild(document.createElement("i"));
        probe.style.color = "var(--focus)";
        const focusColour = getComputedStyle(probe).color;
        probe.remove();
        const s = getComputedStyle(node);
        return { ring: s.outlineStyle !== "none" && parseFloat(s.outlineWidth) >= 2 && s.outlineColor === focusColour, glow: s.boxShadow.includes("0, 150, 255") };
      });
    await page.keyboard.press("Tab");
    await expect(page.locator(".maplibregl-ctrl-zoom-in")).toBeFocused();
    expect.soft(await ring(page.locator(".maplibregl-ctrl-zoom-in"))).toEqual({ ring: true, glow: false });

    // The option that Enter takes is marked by more than a wash
    await search(page, "Leeds");
    const options = page.getByRole("option");
    expect(await options.count()).toBeGreaterThan(1);
    expect.soft(await focusPixels(page, options.nth(0))).toBeGreaterThan(40);
    expect.soft(await focusPixels(page, options.nth(1))).toBe(0);
    await searchBox(page).press("Escape");

    // The chat's ring follows its pill, not the text in it
    const box = page.getByTestId("chat").locator("textarea").first();
    await box.focus();
    expect.soft((await ring(box)).ring).toBe(false);
    expect.soft((await ring(page.getByTestId("copilot-chat-input"))).ring).toBe(true);
  });
}
