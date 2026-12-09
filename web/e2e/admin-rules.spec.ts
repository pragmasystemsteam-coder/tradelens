import { expect, type Page, test } from "@playwright/test";

import { totp } from "./helpers";

// Admin operations (Detailed Design 5.3, task 3.5b): Support sees the 11 x 5 data-health grid
// and one series' gap history and the read-only plans page but not the rules; Admin creates
// r1.1 from the active rules and asks to activate it with a reason (the worker switches it).

const ADMIN_URL = process.env.E2E_ADMIN_URL ?? "http://localhost:3101";
const password = process.env.E2E_PASSWORD ?? "";

async function staffSignIn(page: Page, email: string, secret: string) {
  await page.goto(`${ADMIN_URL}/login`);
  await page.getByLabel("Email").fill(email);
  await page.getByLabel("Password").fill(password);
  await page.getByLabel("6-digit code from your authenticator").fill(totp(secret));
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page.getByTestId("staff-email")).toHaveText(email);
}

test("admin: data health, plans and official rules", async ({ browser }) => {
  // Staff codes are single use and E2E-6 signs the same staff in just before: start in a
  // fresh 30-second TOTP window.
  test.setTimeout(90_000);
  await new Promise((r) => setTimeout(r, 30_000 - (Date.now() % 30_000) + 500));
  const support = await (await browser.newContext()).newPage();
  await staffSignIn(support, process.env.E2E_SUPPORT_EMAIL!, process.env.E2E_SUPPORT_TOTP!);
  await expect(support.getByRole("link", { name: "Rules" })).toHaveCount(0);
  await support.getByRole("link", { name: "Data health" }).click();
  await expect(support.getByTestId("health-summary")).toContainText("55 series");
  await expect(support.getByTestId("health-grid").locator(".health-cell")).toHaveCount(55);
  await support.getByRole("button", { name: /^EUR\/USD 1H/ }).click();
  await expect(support.getByRole("complementary", { name: "Series detail" })).toContainText(
    "Gap history",
  );
  await support.getByRole("link", { name: "Plans" }).click();
  await expect(support.getByTestId("founder-slots")).toContainText("of 100 slots used");

  const admin = await (await browser.newContext()).newPage();
  await staffSignIn(admin, process.env.E2E_ADMIN_EMAIL!, process.env.E2E_ADMIN_TOTP!);
  await admin.getByRole("link", { name: "Rules" }).click();
  await expect(admin.getByTestId("rule-version").first()).toContainText("r1.0");
  await expect(admin.getByTestId("rule-presets").getByRole("row")).toHaveCount(5);
  await admin.getByRole("button", { name: "New from active" }).click();
  await admin.locator('input[name="version"]').fill("r1.1");
  await admin.locator('input[name="note"]').fill("Swing preset FVG 0.5 ATR");
  await admin
    .locator('textarea[name="changes"]')
    .fill('{"presets": {"swing": {"fvg_min_m": 500}}}');
  await admin.getByRole("button", { name: "Create version" }).click();
  await expect(admin.getByText("Created r1.1 (not active).")).toBeVisible();
  await admin.locator('input[name="reason"]').fill("E2E check of the activation request");
  await admin.getByRole("button", { name: "Activate", exact: true }).click();
  await expect(admin.getByText(/r1\.1 is warming up/)).toBeVisible();

  await admin.getByRole("link", { name: "Activity log" }).click();
  await expect(admin.getByTestId("audit-log")).toContainText("rules.activate");
  await expect(admin.getByTestId("audit-log")).toContainText("rules.create");
});
