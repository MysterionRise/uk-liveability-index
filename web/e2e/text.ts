import type { Page } from "@playwright/test";

/** Shows the pages of a test in a wide font, a tenth larger or by the per cent given. The font of an Android phone, and
 * of GitHub's machines, is wider than a Mac's, and rows wrap there that fit here; many people
 * also read larger text on a phone. Verdana is on a Mac, and DejaVu Sans, as wide, on Linux. */
export async function largeText(page: Page, percent = 110) {
  await page.addInitScript((size) => {
    const sheet = new CSSStyleSheet();
    sheet.replaceSync(`html { font-size: ${size}% } * { font-family: Verdana, "DejaVu Sans", sans-serif !important }`);
    document.adoptedStyleSheets = [sheet];
  }, percent);
}
