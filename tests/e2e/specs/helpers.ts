import { expect, type Locator, type Page } from "@playwright/test";

/** Opens the assistant panel, sends a message and waits for the reply (the mock model is deterministic). */
export async function ask(page: Page, text: string): Promise<string> {
  const replies = page.locator("form-assistant .msg.assistant");
  const before = await replies.count();
  const launcher = page.getByRole("button", { name: "Fill with assistant" });
  const box = page.getByLabel("Message to the assistant");
  // Hosts mount the assistant when their form is ready; wait for it, then open it if it is closed.
  await page.locator("form-assistant").waitFor({ state: "attached", timeout: 20_000 });
  if (await launcher.isVisible()) await launcher.click();
  await box.fill(text);
  await box.press("Enter");
  await expect(replies).toHaveCount(before + 1, { timeout: 60_000 });
  return (await replies.last().textContent()) ?? "";
}

export async function choose(page: Page, label: string | RegExp): Promise<string> {
  const replies = page.locator("form-assistant .msg.assistant");
  const before = await replies.count();
  await page.locator("form-assistant .choice:not([disabled])", { hasText: label }).first().click();
  await expect(replies).toHaveCount(before + 1, { timeout: 60_000 });
  return (await replies.last().textContent()) ?? "";
}

/** The panel floats over the page; close it before using the host's own buttons. */
export async function closePanel(page: Page) {
  const close = page.getByRole("button", { name: "Close assistant" });
  if (await close.isVisible()) await close.click();
}

/** A user picking from a host combobox by typing and clicking, like a person would. */
export async function pick(page: Page, inputLabel: string | RegExp, query: string, option: string | RegExp) {
  const input = page.getByRole("combobox", { name: inputLabel });
  await input.fill(query);
  await page.getByRole("option", { name: option }).first().click();
}

/** Like `pick`, for a combobox located some other way (grid cells have no label of their own). The option is
 * taken from that combobox's own listbox, so same-named <option>s elsewhere on the page never match. */
export async function pickIn(page: Page, input: Locator, query: string, option: string | RegExp) {
  await input.fill(query);
  const listbox = page.locator(`[id="${await input.getAttribute("aria-controls")}"]`);
  await listbox.getByRole("option", { name: option }).first().click();
}

/** Every assistant message in the panel so far (replies and errors). */
export async function assistantMessages(page: Page): Promise<string[]> {
  return page.locator("form-assistant .msg.assistant").allTextContents();
}

export async function submissions(
  page: Page,
  form: string,
): Promise<Array<{ reference: string; payload: Record<string, unknown> }>> {
  const response = await page.request.get(`/host-api/v1/submissions?form=${form}&limit=200`);
  return response.json();
}

export async function waitForSubmission(page: Page, form: string, count: number) {
  await expect.poll(async () => (await submissions(page, form)).length, { timeout: 15_000 }).toBe(count);
  return (await submissions(page, form))[0]!;
}
