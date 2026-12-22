import { expect, type Locator } from "@playwright/test";

/** Put a question in the chat's box and send it as a person does: Enter before the chat has
 * connected to its server is ignored and leaves the question in the box (a freshly started
 * server took a second, #461), so press again. */
export async function send(input: Locator, text: string) {
  await input.fill(text);
  await expect(async () => {
    await input.press("Enter");
    await expect(input).toHaveValue("", { timeout: 2_000 });
  }).toPass({ timeout: 20_000 });
}
