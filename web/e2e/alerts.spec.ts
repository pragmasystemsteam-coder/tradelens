import { expect, type Page, test } from "@playwright/test";

// E2E-5 "Alert" (Detailed Design 7.7, task 3.7): a user creates a "setup confirmed" alert on
// EUR/USD 1H, a development-only fake close stores a bullish setup scored 75, the bell count
// and toast arrive over SSE, the notification is listed, and the alert e-mail is queued in
// the outbox. Pause, resume and delete work from the list.

const password = process.env.E2E_PASSWORD ?? "";
const email = process.env.E2E_ALERTS_EMAIL ?? "alerts@e2e.test";

async function post(page: Page, path: string, body: unknown) {
  return page.evaluate(
    async ({ path, body }) => {
      const hit = document.cookie.split("; ").find((c) => c.startsWith("__Host-tl_csrf="));
      const token = hit ? decodeURIComponent(hit.split("=").slice(1).join("=")) : "";
      const r = await fetch(`/api/v1${path}`, {
        method: "POST",
        credentials: "include",
        headers: { "Content-Type": "application/json", "X-CSRF-Token": token },
        body: JSON.stringify(body),
      });
      return { status: r.status, body: await r.json() };
    },
    { path, body },
  );
}

test("E2E-5: an alert fires on a fake close: bell, toast, notification and e-mail", async ({
  page,
}) => {
  await page.goto("/login");
  await page.getByLabel("Email").fill(email);
  await page.getByLabel("Password", { exact: true }).fill(password);
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page).toHaveURL(/\/scanner$/);

  await page.getByRole("link", { name: "Alerts" }).first().click();
  await expect(page).toHaveURL(/\/alerts$/);
  await page.getByRole("button", { name: "New alert" }).click();
  await page.locator('select[name="template"]').selectOption("setup_confirmed");
  await page.getByTestId("alert-instrument-EUR_USD").click();
  await page.locator('select[name="timeframe"]').selectOption("1h");
  await page.locator('input[name="min_score"]').fill("60");
  await page.getByRole("button", { name: "Create alert" }).click();
  const row = page.getByTestId("alert-row").first();
  await expect(row).toContainText("EUR/USD");
  await expect(page.getByTestId("alert-count")).toContainText("1 of 20 active rules");

  // Pause and resume from the list.
  await row.getByRole("button", { name: "Pause" }).click();
  await expect(row.getByRole("button", { name: "Resume" })).toBeVisible();
  await row.getByRole("button", { name: "Resume" }).click();
  await expect(row.getByRole("button", { name: "Pause" })).toBeVisible();

  // The bell's SSE stream is open; a fake close fires the alert.
  await expect(page.getByTestId("bell")).toBeVisible();
  await page.waitForTimeout(1000);
  const fired = await post(page, "/dev/fake-close", {
    instrument: "EUR_USD",
    timeframe: "1h",
    direction: "bull",
    score: 75,
  });
  expect(fired.status).toBe(200);
  expect(fired.body.delivered).toBeGreaterThan(0);

  await expect(page.getByTestId("toast")).toContainText(/setup confirmed/i);
  await expect(page.getByTestId("bell-count")).toHaveText("1");

  await page.goto("/notifications");
  await expect(page.getByTestId("notification").first()).toContainText(/setup confirmed/i);
  await expect(page.getByTestId("unread-count")).toHaveText("1 unread");
  await page.getByRole("button", { name: "Mark all read" }).click();
  await expect(page.getByTestId("unread-count")).toHaveText("0 unread");

  // The alert e-mail is queued (no mailbox in development).
  const outbox = await page.evaluate(async () => {
    const r = await fetch("/api/v1/dev/outbox", { credentials: "include" });
    return (await r.json()).items as { kind: string; subject: string }[];
  });
  expect(outbox.some((m) => /setup confirmed/i.test(m.subject))).toBe(true);

  await page.goto("/alerts/history");
  await expect(page.getByTestId("history-row").first()).toBeVisible();

  // Delete: the rule goes, its history stays.
  await page.goto("/alerts");
  await page
    .getByTestId("alert-row")
    .first()
    .getByRole("button", { name: /Delete alert/ })
    .click();
  // Day 9 (report issue 11): a delete asks first.
  const dialog = page.getByTestId("confirm-dialog");
  await expect(dialog).toBeVisible();
  await expect(page.getByTestId("alert-row")).toHaveCount(1);
  await dialog.getByRole("button", { name: "Delete alert" }).click();
  await expect(page.getByTestId("alert-row")).toHaveCount(0);
  await page.goto("/alerts/history");
  await expect(page.getByTestId("history-row").first()).toContainText("Deleted rule");
});
