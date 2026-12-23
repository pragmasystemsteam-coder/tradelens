import { expect, type Page, test } from "@playwright/test";

// Day 9: fixes from the client's demo test reports (stream 429, Free gating, sign-out,
// Setup tab). Uses the throwaway E2E users made by scripts/e2e.py.

const password = process.env.E2E_PASSWORD ?? "";
// Own users: these specs sign in often (5 sign-ins a minute per account).
const proEmail = "day9pro@e2e.test";
const freeEmail = "day9free@e2e.test";

async function signIn(page: Page, email: string) {
  await page.goto("/login");
  await page.getByLabel("Email").fill(email);
  await page.getByLabel("Password").fill(password);
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page).toHaveURL(/\/scanner$/);
}

function streamStatuses(page: Page): number[] {
  const statuses: number[] = [];
  page.on("response", (r) => {
    if (r.url().includes("/api/v1/stream")) statuses.push(r.status());
  });
  return statuses;
}

test("issue 2: 20 rapid instrument switches never get a 429", async ({ page }) => {
  const statuses = streamStatuses(page);
  await signIn(page, proEmail);
  await page.goto("/chart/EUR_USD/1h");
  const panel = page.locator("[data-testid=panel][data-active=true]");
  await expect(panel.getByTestId("chart")).toHaveAttribute("data-painted", "true");
  const select = panel.getByLabel(/Instrument for chart 1/);
  const codes = ["GBP_USD", "USD_JPY", "EUR_USD", "AUD_USD"];
  for (let i = 0; i < 20; i++) {
    await select.selectOption(codes[i % codes.length]);
    await page.waitForTimeout(i % 3 === 0 ? 450 : 60); // some reconnects land, some debounce
  }
  await expect(panel.getByTestId("chart")).toHaveAttribute("data-painted", "true");
  await page.waitForTimeout(1500);
  expect(statuses.filter((s) => s === 429)).toEqual([]);
  await expect(page.getByTestId("reconnecting")).toHaveCount(0);
});

test("issue 2: the 4-chart layout renders all four panes", async ({ page }) => {
  const statuses = streamStatuses(page);
  await signIn(page, proEmail);
  await page.goto("/chart/EUR_USD/1h");
  await expect(page.locator("[data-testid=panel] [data-testid=chart]").first()).toHaveAttribute(
    "data-painted",
    "true",
  );
  await page.keyboard.press("Alt+4");
  await expect(page.getByTestId("panel")).toHaveCount(4);
  for (const chart of await page.locator("[data-testid=panel] [data-testid=chart]").all())
    await expect(chart).toHaveAttribute("data-painted", "true");
  await page.waitForTimeout(1000);
  expect(statuses.filter((s) => s === 429)).toEqual([]);
  await page.keyboard.press("Alt+1");
});

test("issue 2 (BUG-04): Free cannot pick Pro instruments; a Pro URL shows an upgrade card", async ({
  page,
}) => {
  const calls: string[] = [];
  page.on("request", (r) => {
    if (/\/api\/v1\/(charts|analysis)\/XAU_USD|stream\?.*XAU_USD/.test(r.url()))
      calls.push(r.url());
  });
  await signIn(page, freeEmail);
  await page.goto("/chart/EUR_USD/1h");
  const panel = page.locator("[data-testid=panel][data-active=true]");
  await expect(panel.getByTestId("chart")).toHaveAttribute("data-painted", "true");
  const gold = panel.getByLabel(/Instrument for chart 1/).locator("option[value=XAU_USD]");
  await expect(gold).toBeDisabled();

  await page.goto("/chart/XAU_USD/1h");
  await expect(page.getByTestId("chart-locked")).toBeVisible();
  await page.waitForTimeout(800);
  expect(calls).toEqual([]);
});

test("issue 9 (Low): locked Metals chip explains it is on Pro", async ({ page }) => {
  await signIn(page, freeEmail);
  const chip = page.getByTestId("asset-metal");
  await expect(chip).toHaveAttribute("title", /Pro/);
  await chip.click({ force: true }); // aria-disabled: Playwright would wait for it
  await expect(page.getByTestId("asset-upgrade")).toContainText("Pro");
});

test("issue 8: manual sign-out goes to plain /login", async ({ page }) => {
  await signIn(page, freeEmail);
  await page.goto("/chart/EUR_USD/1h");
  await expect(page.getByTestId("panel")).toBeVisible();
  await page.waitForTimeout(600); // the stream is open
  await page.getByRole("button", { name: "Account and settings" }).click();
  await page.getByRole("button", { name: "Sign out" }).click();
  await expect(page).toHaveURL(/\/login$/);
  await expect(page.getByTestId("session-ended")).toHaveCount(0);
});

test("issue 10: the Setup tab clears when the instrument changes", async ({ page }) => {
  await signIn(page, proEmail);
  await page.locator(".scanner-page [data-testid=setup-row]").first().click();
  await expect(page.getByTestId("workspace")).toBeVisible();
  const side = page.getByTestId("side-panel");
  if (!(await side.isVisible()))
    await page.getByRole("button", { name: /side panel|Show setups/ }).click();
  await side.getByRole("tab", { name: "Setup", exact: true }).click();
  await expect(side.getByTestId("setup-panel")).toBeVisible();
  const panel = page.locator("[data-testid=panel][data-active=true]");
  const current = await panel.getAttribute("data-instrument");
  await panel
    .getByLabel(/Instrument for chart 1/)
    .selectOption(current === "USD_CHF" ? "NZD_USD" : "USD_CHF");
  await expect(side.getByTestId("setup-panel")).toHaveCount(0);
});

test("issue 3: a played-out setup shows under Recently ended, not in the ranked list", async ({
  page,
}) => {
  await signIn(page, proEmail);
  const ended = await page.request.get("/api/v1/setups/ended");
  const row = (await ended.json()).items[0];
  expect(row.status).toBe("target_reached");
  const tf = { "15m": /15m/, "1h": /1H/, "4h": /4H/ }[row.timeframe as "15m" | "1h" | "4h"];
  await page
    .getByRole("radio", { name: tf })
    .first()
    .click()
    .catch(() => undefined);
  await page.getByRole("tab", { name: row.direction === "bull" ? "Bullish" : "Bearish" }).click();
  const section = page.getByTestId("recently-ended");
  await section.locator("summary").click();
  await expect(section.getByTestId("ended-label").first()).toHaveText("Target reached");
  await expect(page.locator(`[data-setup-id="${row.id}"]`)).toHaveCount(0);
});

test("issue 7 (watchlists): empty name message, rename, trend columns, delete with confirm", async ({
  page,
}) => {
  await signIn(page, proEmail);
  await page.goto("/watchlists");
  await page.getByRole("button", { name: "Create" }).click();
  await expect(page.locator("#watchlist-name-error")).toHaveText("Enter a name for the watchlist.");
  const name = `Day9 ${Date.now() % 100000}`;
  await page.getByLabel("New watchlist name").fill(name);
  await page.getByRole("button", { name: "Create" }).click();
  await expect(page.getByRole("heading", { name })).toBeVisible();
  await page.getByLabel("Add instrument").selectOption("EUR_USD");
  await expect(page.getByTestId("trend-cell").first()).toHaveText(/Up|Down|Ranging/);
  await expect(page.getByTestId("zone-cell").first()).not.toBeEmpty();
  await page.getByRole("button", { name: "Rename" }).click();
  await page.getByLabel("Watchlist name", { exact: true }).fill(`${name} R`);
  await page.getByRole("button", { name: "Save" }).click();
  await expect(page.getByRole("heading", { name: `${name} R` })).toBeVisible();
  await page.getByRole("button", { name: "Delete", exact: true }).click();
  const dialog = page.getByTestId("confirm-dialog");
  await dialog.getByRole("button", { name: "Delete watchlist" }).click();
  await expect(page.getByRole("heading", { name: `${name} R` })).toHaveCount(0);
});
