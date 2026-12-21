import { expect, test, type Page } from "@playwright/test";

// Each test runs as a fresh dev user, so sessions never leak between tests.
test.beforeEach(async ({ page }, info) => {
  await page.route("**/api/**", (route) =>
    route.continue({
      headers: { ...route.request().headers(), "x-dev-user": `e2e-${info.testId.slice(0, 12)}` },
    }),
  );
  await page.goto("/");
  await expect(page.getByText("Live")).toBeVisible();
});

async function say(page: Page, text: string) {
  const box = page.getByLabel("Message to the assistant");
  await box.fill(text);
  await box.press("Enter");
}

const FIRST =
  "project name: North Field Survey; type: survey; start: 2027-01-10; end: 2027-02-20; regions: North Sea, West Africa; owner: Priya";

test("message → patch → clarification → review → confirm submits exactly once", async ({ page }) => {
  await say(page, FIRST);

  await expect(page.getByLabel("Project name")).toHaveValue("North Field Survey");
  await expect(page.getByLabel("Start date")).toHaveValue("2027-01-10");
  await expect(page.getByLabel("Project owner")).toHaveValue("Priya Nair");
  await expect(page.getByText("Filled by assistant").first()).toBeVisible();
  await expect(page.getByText("Which activities does the project include?").last()).toBeVisible();

  await say(page, "Seismic scan 5 days, Data processing 10 days");
  await expect(page.getByLabel("Activity, row Seismic scan")).toHaveValue("Seismic scan");
  await expect(page.getByText("Everything required is filled in.").first()).toBeVisible();

  await page.getByRole("button", { name: "Review & submit" }).first().click();
  const dialog = page.getByRole("dialog", { name: "Review and submit" });
  await expect(dialog.getByText("Priya Nair")).toBeVisible();
  await expect(dialog.getByText("North Sea, West Africa")).toBeVisible();
  await dialog.getByRole("button", { name: "Confirm & submit" }).click();

  await expect(page.getByText(/Reference PRJ-/).first()).toBeVisible();
  await expect(page.getByLabel("Project name")).toBeDisabled();

  // The session resumes after a reload, still submitted.
  await page.reload();
  await expect(page.locator(".submitted-banner")).toContainText("PRJ-");
});

test("an ambiguous date is answered with one tap", async ({ page }) => {
  await say(page, "project name: Delta Survey; start: 03/04/2027");
  await expect(page.getByLabel("Project name")).toHaveValue("Delta Survey");
  await page.getByRole("button", { name: "3 April 2027" }).click();
  await expect(page.getByLabel("Start date")).toHaveValue("2027-04-03");
});

test("a correction needs explicit approval and can be refused", async ({ page }) => {
  await say(page, "project name: Alpha Project");
  await expect(page.getByLabel("Project name")).toHaveValue("Alpha Project");
  await expect(page.getByText("What is the start date?").last()).toBeVisible();

  await say(page, "actually change it; project name: Beta Project");
  const card = page.getByRole("region", { name: "Proposed changes" });
  await expect(card.locator("del")).toHaveText("Alpha Project");
  await expect(card.locator("ins")).toHaveText("Beta Project");
  await card.getByRole("button", { name: "Keep current values" }).click();

  await expect(page.getByText("Okay, I left the form as it was.").first()).toBeVisible();
  await expect(page.getByLabel("Project name")).toHaveValue("Alpha Project");
});

test("manual edits are saved and the conditional field appears", async ({ page }) => {
  await page.getByLabel("Project type").selectOption("drilling");
  await expect(page.getByLabel("Target drilling depth (m)")).toBeVisible();
  await page.getByLabel("Project name").fill("Hand typed project");
  await expect(page.getByText(/Rev [1-9]/)).toBeVisible();
  await expect(page.getByText("unsaved")).toHaveCount(0);

  await say(page, "depth: 3200");
  await expect(page.getByLabel("Target drilling depth (m)")).toHaveValue("3200");
  await expect(page.getByLabel("Project name")).toHaveValue("Hand typed project");
});

test("invented options and unknown fields never reach the form", async ({ page }) => {
  await say(page, "type: mining; admin_override: true");
  await expect(page.getByText("Which project type should it be?").last()).toBeVisible();
  await expect(page.getByLabel("Project type")).toHaveValue("");
  await expect(page.getByRole("button", { name: "Survey" })).toBeVisible();
});
