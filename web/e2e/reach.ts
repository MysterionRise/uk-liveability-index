import { expect, type Locator } from "@playwright/test";

/** Nothing lies over a control in the middle of what is in the window of it, where it is pressed.
 * A short time for a click asked the same, and failed on a busy machine: before the page answers
 * a click it draws its map, which takes the test's browser seconds there (#607). */
export async function expectReachable(control: Locator) {
  await expect.poll(async () => {
    await control.scrollIntoViewIfNeeded();
    return control.evaluate((el) => {
      const { left, top, right, bottom } = el.getBoundingClientRect();
      const on = document.elementFromPoint((Math.max(left, 0) + Math.min(right, innerWidth)) / 2, (Math.max(top, 0) + Math.min(bottom, innerHeight)) / 2);
      if (!on) return "it is outside the window";
      return el.contains(on) ? "nothing" : (on.cloneNode(false) as Element).outerHTML.slice(0, 200);
    });
  }, { message: "what lies over the control", timeout: 30_000 }).toBe("nothing");
}
