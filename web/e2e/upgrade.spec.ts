import { expect, test } from "@playwright/test";

import { CHECKOUT_STUB, signedWebhook } from "./helpers";

// E2E-3 "Upgrade" (Detailed Design 7.7, task 3.4): a Free user opens checkout (the Razorpay
// popup is replaced by a stub here and checked by hand in test mode), the script posts a
// signed subscription.activated to the webhook, the page leaves "Processing payment" on the
// plan.changed message, shows Pro, and a commodity chart opens.

const email = process.env.E2E_UPGRADE_EMAIL ?? "upgrade@e2e.test";
const password = process.env.E2E_PASSWORD ?? "";
const secret = process.env.E2E_WEBHOOK_SECRET ?? "";
const planId = process.env.E2E_MONTHLY_PLAN_ID ?? "";

test("E2E-3: Free user pays, the webhook makes them Pro, a commodity chart opens", async ({
  page,
  request,
}) => {
  await page.route("https://checkout.razorpay.com/v1/checkout.js", (route) =>
    route.fulfill({ contentType: "application/javascript", body: CHECKOUT_STUB }),
  );
  await page.goto("/login");
  await page.getByLabel("Email").fill(email);
  await page.getByLabel("Password", { exact: true }).fill(password);
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page).toHaveURL(/\/scanner$/);
  await expect(page.getByTestId("plan-chip")).toContainText("Free");

  await page.getByRole("link", { name: "Upgrade" }).first().click();
  await expect(page).toHaveURL(/\/upgrade$/);
  await expect(page.getByTestId("founder-card")).toContainText("of 100 left");
  await page.locator('select[name="billing_country"]').selectOption("US");
  await expect(page.getByTestId("usd-soon")).toContainText("Online payment in USD coming soon");
  await page.locator('select[name="billing_country"]').selectOption("IN");
  await page.getByRole("button", { name: "Monthly" }).click();

  const checkout = page.waitForResponse(
    (r) => r.url().endsWith("/api/v1/billing/checkout") && r.status() === 201,
  );
  await page.getByRole("button", { name: /Pay ₹999 with Razorpay/ }).click();
  const made = await (await checkout).json();
  await expect(page.getByTestId("processing")).toContainText("Processing payment");
  await expect(page.getByTestId("plan-chip")).toContainText("Free"); // the browser is not trusted

  const now = Math.floor(Date.now() / 1000);
  const body = {
    entity: "event",
    event: "subscription.activated",
    contains: ["subscription"],
    payload: {
      subscription: {
        entity: {
          id: made.razorpay_subscription_id,
          plan_id: planId,
          status: "active",
          current_start: now,
          current_end: now + 30 * 86400,
          paid_count: 1,
        },
      },
    },
    created_at: now,
  };
  const bad = signedWebhook(body, "not-the-secret");
  const refused = await request.post("/api/v1/webhooks/razorpay", {
    data: bad.data,
    headers: { "Content-Type": "application/json", "X-Razorpay-Signature": bad.signature },
  });
  expect(refused.status()).toBe(400);
  const good = signedWebhook(body, secret);
  const accepted = await request.post("/api/v1/webhooks/razorpay", {
    data: good.data,
    headers: {
      "Content-Type": "application/json",
      "X-Razorpay-Signature": good.signature,
      "X-Razorpay-Event-Id": `evt_e2e_${now}`,
    },
  });
  expect(accepted.status()).toBe(200);

  await expect(page.getByTestId("upgrade-done")).toContainText("You are on Pro monthly", {
    timeout: 20_000,
  });
  await expect(page.getByTestId("plan-chip")).toContainText("Pro monthly");
  await page.goto("/chart/XAU_USD/1h");
  await expect(page.locator(".chart-area [data-testid=chart]")).toBeVisible();
  await expect(page.getByTestId("chart-locked")).toHaveCount(0);

  await page.goto("/account/subscription");
  await expect(page.getByTestId("subscription-card")).toContainText("Pro monthly · Active");
});
