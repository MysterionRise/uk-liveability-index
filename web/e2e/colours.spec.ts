import { type Locator, expect, test } from "@playwright/test";

import { send } from "./send";

/** The colours of the app's cards inside the chat, which is CopilotKit's (v0.7.4). Every case
 * holds on the demo dataset, which CI runs on, and on a full build. */

/** What a card is drawn with: the colours' own names, its edge, its lines and its buttons. */
const colours = (card: Locator) =>
  card.evaluate((el) => {
    const of = (part: Element | null, name: string) => part && getComputedStyle(part).getPropertyValue(name).trim();
    return {
      accent: of(el, "--accent"),
      border: of(el, "--border"),
      edge: of(el, "border-top-color"),
      line: of(el.querySelector(".border-t"), "border-top-color"),
      button: of(el.querySelector(".btn"), "border-top-color"),
      buttonEdge: of(el.querySelector(".btn"), "border-top-width"),
    };
  });

/** The contrast of a score's bar against the track it lies on, as they are seen: a colour that
 * lets the one below through is mixed with it. */
const barContrast = (card: Locator) =>
  card.locator("ol li").first().evaluate((row) => {
    const bar = [...row.querySelectorAll<HTMLElement>("span")].find((s) => s.style.width.endsWith("%"))!;
    const pen = document.createElement("canvas").getContext("2d", { willReadFrequently: true })!;
    const light = (...layers: Element[]) => {
      for (const layer of layers) {
        pen.fillStyle = getComputedStyle(layer).backgroundColor;
        pen.fillRect(0, 0, 1, 1);
      }
      const [r, g, b] = [...pen.getImageData(0, 0, 1, 1).data].map((c) => (c / 255 <= 0.04045 ? c / 255 / 12.92 : ((c / 255 + 0.055) / 1.055) ** 2.4));
      return 0.2126 * r + 0.7152 * g + 0.0722 * b;
    };
    const page = row.closest("section")!;
    const [track, over] = [light(page, bar.parentElement!), light(page, bar.parentElement!, bar)];
    return (Math.max(track, over) + 0.05) / (Math.min(track, over) + 0.05);
  });

for (const colorScheme of ["light", "dark"] as const) {
  test(`a card in the chat has the colours of the same card in the Area tab, in ${colorScheme}`, async ({ page }) => {
    await page.emulateMedia({ colorScheme });
    await page.addInitScript(() => localStorage.setItem("lix.welcomed", "1"));
    await page.goto("/");
    await expect(page.getByTestId("legend")).toBeVisible({ timeout: 30_000 });
    const chat = page.getByTestId("chat");

    await send(chat.locator("textarea").first(), "What are the best areas in Leeds?");
    const ranking = chat.getByTestId("ranked-list");
    await expect(ranking).toBeVisible({ timeout: 30_000 });
    // 71 and 64 looked alike: 1.09 to 1 in light and 1.15 to 1 in dark (#567)
    expect(await barContrast(ranking)).toBeGreaterThan(3);

    await send(chat.locator("textarea").first(), "Tell me about LS6 3AA");
    const card = chat.getByTestId("area-profile");
    await expect(card).toBeVisible({ timeout: 30_000 });
    const [listed, inChat] = [await colours(ranking), await colours(card)];
    await page.getByTestId("tab-area").click();
    const own = page.locator("#panel-area").getByTestId("area-profile");
    await expect(own).toBeVisible({ timeout: 30_000 });
    const inTab = await colours(own);
    // Its lines were black, in dark white, and its buttons had none
    expect(inChat).toEqual(inTab);
    expect([listed.accent, listed.border, listed.edge]).toEqual([inTab.accent, inTab.border, inTab.edge]);
    // Neither is a name that stands for nothing
    expect([inTab.accent, inTab.border]).not.toContain("");
  });
}
