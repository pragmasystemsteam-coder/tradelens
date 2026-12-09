import { expect, type Page, test } from "@playwright/test";

import { totp } from "./helpers";

// E2E-6 "Admin refund" (Detailed Design 7.7, task 3.6) on the admin app: Support records a
// refund for a paying customer, Admin approves it, the activity log shows both.

const ADMIN_URL = process.env.E2E_ADMIN_URL ?? "http://localhost:3101";
const password = process.env.E2E_PASSWORD ?? "";
const customer = process.env.E2E_REFUND_EMAIL ?? "refund@e2e.test";

async function staffSignIn(page: Page, email: string, secret: string) {
  await page.goto(`${ADMIN_URL}/login`);
  await page.getByLabel("Email").fill(email);
  await page.getByLabel("Password").fill(password);
  await page.getByLabel("6-digit code from your authenticator").fill(totp(secret));
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page.getByTestId("staff-email")).toHaveText(email);
}

test("E2E-6: Support records a refund, Admin approves it, the audit log shows both", async ({
  browser,
}) => {
  const supportContext = await browser.newContext();
  const adminContext = await browser.newContext();
  const support = await supportContext.newPage();
  await staffSignIn(support, process.env.E2E_SUPPORT_EMAIL!, process.env.E2E_SUPPORT_TOTP!);
  await support.goto(`${ADMIN_URL}/refunds`);
  await support.getByRole("button", { name: "Record a request" }).click();
  await support.getByLabel("Customer email").fill(customer);
  await support.getByRole("button", { name: "Find" }).click();
  await support.locator('select[name="customer"]').selectOption({ label: customer });
  await expect(support.locator('select[name="payment"]')).toContainText("pay_e2erefund0001");
  await support.locator('textarea[name="reason"]').fill("Customer says the plan does not fit.");
  await support.getByRole("button", { name: "Record request" }).click();
  const detail = support.getByTestId("refund-detail");
  await expect(detail).toContainText(customer);
  await expect(detail.getByTestId("refund-status")).toHaveText("requested");
  await expect(detail.getByRole("button", { name: "Approve refund" })).toBeDisabled();
  await expect(detail).toContainText("Only an Admin can decide.");

  const admin = await adminContext.newPage();
  await staffSignIn(admin, process.env.E2E_ADMIN_EMAIL!, process.env.E2E_ADMIN_TOTP!);
  await admin.goto(`${ADMIN_URL}/refunds`);
  const row = admin.getByTestId("refund-queue").getByRole("row").filter({ hasText: customer });
  await expect(row).toContainText("Within 7 days");
  await row.click();
  const panel = admin.getByTestId("refund-detail");
  await expect(panel.locator('input[name="amount"]')).toHaveValue("999.00");
  await panel.getByRole("button", { name: "Approve refund" }).click();
  await expect(panel).toContainText("Approved. Razorpay is sending the refund.");
  await expect(panel.getByTestId("refund-status")).toHaveText("approved");

  await admin.goto(`${ADMIN_URL}/audit-log`);
  const log = admin.getByTestId("audit-log");
  await expect(log.getByRole("row").filter({ hasText: "refund.record" })).toContainText(
    "support@e2e.test",
  );
  await expect(log.getByRole("row").filter({ hasText: "refund.approve" })).toContainText(
    "admin@e2e.test",
  );

  await admin.goto(`${ADMIN_URL}/customers`);
  await admin.getByLabel("Search by email (3+ characters)").fill("refund@");
  await admin.getByRole("button", { name: "Search" }).click();
  await admin.getByRole("link", { name: customer }).click();
  await expect(admin.getByTestId("customer-plan")).toHaveText("Free"); // full refund: Free now
  await supportContext.close();
  await adminContext.close();
});
