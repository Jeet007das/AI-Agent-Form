import { chromium } from "@playwright/test";
const browser = await chromium.launch({ channel: "chrome", headless: true });
const page = await browser.newPage();
await page.goto("http://localhost:8090/react/");
await page.locator("form-assistant").waitFor({ state: "attached" });

const box = page.getByLabel("Message to the assistant");
await box.fill("Open tender, civil works, in West Bengal, North 24 Parganas. Delivery in 30 days.");
const t = Date.now();
await box.press("Enter");
await page.locator("form-assistant .msg.assistant").first().waitFor({ timeout: 180000 });
console.log(`reply after ${((Date.now() - t) / 1000).toFixed(1)} s:`, await page.locator("form-assistant .msg.assistant").last().textContent());
for (const label of ["Procurement mode", "Work category", "State", "District", "Delivery duration (days)"]) {
  const el = page.getByLabel(label, { exact: true }).first();
  const v = await el.inputValue({ timeout: 2000 }).catch(() => "(not a single input)");
  console.log(`  ${label}: ${v}`);
}
await browser.close();
