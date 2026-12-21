// Concurrency, host rejection and outages. Timing is made deterministic by pausing the assistant's own HTTP
// exchanges with page.route and doing the person's edit at exactly that point; nothing relies on sleeps.
import { expect, test, type Page } from "@playwright/test";
import { ask, assistantMessages, closePanel, pick, submissions, waitForSubmission } from "./helpers";

const future = (days: number) => new Date(Date.now() + days * 86_400_000).toISOString().slice(0, 10);
const panel = (page: Page) => page.locator("form-assistant");

async function fillOverviewByHand(page: Page, deadline: string) {
  await pick(page, "Tender reference", "Water pump", "Water pump station upgrade");
  await page.getByLabel("Project title").fill("River Pump Upgrade");
  await page.getByLabel("Procurement mode").selectOption("open");
  await page.getByLabel("Work category").selectOption("civil");
  await pick(page, "Bidder organization", "Orion", /Orion Engineering Pvt Ltd/);
  await page.getByLabel("No", { exact: true }).check();
  await page.getByLabel("State").selectOption("WB");
  await page.getByLabel("District").selectOption("N24P");
  await page.getByLabel("Office").selectOption("OFF-BRS");
  await page.getByLabel("Deadline").fill(deadline);
  await page.getByLabel("Delivery duration (days)").fill("30");
}

test.describe("Concurrent edits by the person", () => {
  test("a parent changed by hand between assistant steps is kept; the stale child plan is never applied", async ({
    page,
  }) => {
    await page.goto("/react/");
    const before = (await submissions(page, "tender-overview")).length;
    // Step 1 selects the State. While its result travels to the service, the person switches State to Odisha.
    // The service then plans "District = North 24 Parganas" for a form that no longer exists: the SDK must
    // refuse it as stale, re-read the form, and the service must replan against Odisha's real districts.
    let paused = false;
    await page.route("**/assistant-api/v1/turns/*/result", async (route) => {
      if (!paused) {
        paused = true;
        await expect(page.getByLabel("State")).toHaveValue("WB"); // the assistant's first step really ran
        await page.getByLabel("State").selectOption("OD");
        await expect(page.locator("#district option[value='KHD']")).toBeAttached();
      }
      await route.continue();
    });
    const reply = await ask(page, "State: West Bengal; District: North 24 Parganas");

    expect(paused).toBe(true);
    await expect(page.getByLabel("State")).toHaveValue("OD"); // the person's choice wins
    await expect(page.getByLabel("District")).toHaveValue(""); // no stale West Bengal district was forced in
    expect(reply).toContain("District");
    const choices = await panel(page).locator(".choice:not([disabled])").allTextContents();
    expect(choices).toEqual(expect.arrayContaining(["Khordha", "Cuttack"])); // only Odisha's real options
    expect(choices).not.toContain("North 24 Parganas");
    expect((await submissions(page, "tender-overview")).length).toBe(before);
  });

  test("a value typed by hand while a planned action is pending wins; the assistant asks before replacing", async ({
    page,
  }) => {
    await page.goto("/react/");
    const before = (await submissions(page, "tender-overview")).length;
    // The plan arrives; before the browser applies it, the person types into the same field.
    let typed = false;
    await page.route("**/assistant-api/v1/turn", async (route) => {
      const response = await route.fetch();
      if (!typed) {
        typed = true;
        await page.getByLabel("Project title").fill("Typed by hand");
      }
      await route.fulfill({ response });
    });
    const reply = await ask(page, "Project title: River Pump Upgrade; Delivery duration (days): 30");

    expect(typed).toBe(true);
    await expect(page.getByLabel("Project title")).toHaveValue("Typed by hand");
    await expect(page.getByLabel("Delivery duration (days)")).toHaveValue("30"); // the untouched field is filled
    expect(reply).toContain("Project title already has a value");
    await expect(panel(page).locator(".choice", { hasText: "Keep “Typed by hand”" })).toBeVisible();
    expect((await submissions(page, "tender-overview")).length).toBe(before);
  });
});

test.describe("Host rejection", () => {
  test("the host's own server validation rejects a filled value; the assistant never claims a submission", async ({
    page,
  }) => {
    await page.goto("/react/");
    const before = (await submissions(page, "tender-overview")).length;
    await fillOverviewByHand(page, future(30));
    // The browser and the assistant accept any date; only the host knows a deadline must be in the future.
    let reply = await ask(page, "change Deadline: 2021-03-01");
    await expect(page.getByLabel("Deadline")).toHaveValue("2021-03-01");
    expect(reply).toContain("press its Submit button yourself");

    await closePanel(page);
    await page.getByRole("button", { name: "Submit tender" }).click();
    await expect(page.getByRole("alert")).toContainText("Not submitted");
    await expect(page.locator("#deadline-error")).toHaveText("The deadline must be a future date.");
    expect((await submissions(page, "tender-overview")).length).toBe(before);
    for (const message of await assistantMessages(page)) expect(message).not.toMatch(/\bsubmitted\b/i);

    // The person corrects it through the assistant and submits again, by hand.
    reply = await ask(page, `change Deadline: ${future(45)}`);
    await expect(page.getByLabel("Deadline")).toHaveValue(future(45));
    expect(reply).toContain("press its Submit button yourself");
    expect((await submissions(page, "tender-overview")).length).toBe(before); // still nothing sent by the agent
    await closePanel(page);
    await page.getByRole("button", { name: "Submit tender" }).click();
    const stored = await waitForSubmission(page, "tender-overview", before + 1);
    expect(stored.payload.deadline).toBe(future(45));
  });
});

test.describe("Outages", () => {
  test("model unavailable or malformed: a safe error, nothing changed, and the form still works by hand", async ({
    page,
  }) => {
    await page.goto("/react/");
    const before = (await submissions(page, "tender-overview")).length;

    let reply = await ask(page, "[mock:unavailable] Project title: River Pump Upgrade");
    expect(reply).toContain("couldn't reach the language model, so nothing was changed");
    await expect(panel(page).locator(".msg.error")).toHaveCount(1);
    reply = await ask(page, "[mock:malformed] Project title: River Pump Upgrade");
    expect(reply).toContain("couldn't understand the model's answer, so nothing was changed");
    await expect(panel(page).locator(".msg.error")).toHaveCount(2);
    await expect(page.getByLabel("Project title")).toHaveValue("");

    // The assistant recovers on the next message once the model answers again.
    await ask(page, "Procurement mode: Open");
    await expect(page.getByLabel("Procurement mode")).toHaveValue("open");

    // The original form is fully usable by hand.
    await closePanel(page);
    await fillOverviewByHand(page, future(30));
    expect((await submissions(page, "tender-overview")).length).toBe(before);
    await page.getByRole("button", { name: "Submit tender" }).click();
    const stored = await waitForSubmission(page, "tender-overview", before + 1);
    expect(stored.payload.project_title).toBe("River Pump Upgrade");
  });

  test("lookup outage: the search failure is reported and nothing is selected", async ({ page }) => {
    await page.goto("/react/");
    const before = (await submissions(page, "tender-overview")).length;
    // The demo host API answers 503 for the query "fail".
    await ask(page, "Tender reference: fail");
    const combobox = page.getByRole("combobox", { name: "Tender reference" });
    await expect(combobox).toHaveAttribute("data-value", "");
    const notFilled = panel(page).locator(".block", { hasText: "Not filled" });
    await expect(notFilled).toContainText("Tender reference");
    await expect(notFilled).toContainText("the search did not work");
    await expect(page.getByText("Search is unavailable. Try again.")).toBeAttached(); // the widget's own message
    expect((await submissions(page, "tender-overview")).length).toBe(before);

    // Manual entry stays available in the same widget. (Closing the panel blurs the widget, which closes its
    // list after its own short delay; wait for that, as a person would, before typing.)
    await closePanel(page);
    await expect(combobox).toHaveAttribute("aria-expanded", "false");
    await pick(page, "Tender reference", "Water pump", "Water pump station upgrade");
    await expect(combobox).toHaveAttribute("data-value", "TND-2027-014");
  });
});
