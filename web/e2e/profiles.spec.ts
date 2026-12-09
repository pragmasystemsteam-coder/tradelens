import { expect, test } from "@playwright/test";

// E2E-4 "Custom settings" (Detailed Design 7.7, task 3.7): a Pro user creates a profile, the
// editor opens in Basic mode, they save internal pivot 5 as version 2, the chart shows the
// "Custom settings" badge with that profile while the scanner stays on the official settings,
// and "Reset to official" fills the official values back in.

const password = process.env.E2E_PASSWORD ?? "";
const email = process.env.E2E_PROFILES_EMAIL ?? "profiles@e2e.test";

test("E2E-4: Pro saves a profile with pivot 5, the chart shows it, the scanner does not", async ({
  page,
}) => {
  await page.goto("/login");
  await page.getByLabel("Email").fill(email);
  await page.getByLabel("Password", { exact: true }).fill(password);
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page).toHaveURL(/\/scanner$/);
  await expect(page.getByTestId("row-combined").first()).toBeVisible();
  const scannerBefore = await page.getByTestId("row-combined").allTextContents();

  await page.goto("/settings");
  await page.getByLabel("New profile name").fill("Tight swings");
  await page.getByRole("button", { name: "Create profile" }).click();
  await expect(page.getByTestId("settings-note")).toContainText("version 1");

  // Basic mode first: only the four basic settings are shown.
  await expect(page.getByTestId("mode-basic")).toHaveAttribute("aria-pressed", "true");
  await expect(page.locator('select[name="internal_pivot"]')).toBeVisible();
  await expect(page.locator('select[name="zone_max_age"]')).toHaveCount(0);
  await page.getByTestId("mode-advanced").click();
  await expect(page.locator('select[name="zone_max_age"]')).toBeVisible();
  await page.getByTestId("mode-basic").click();

  await page.locator('select[name="internal_pivot"]').selectOption("5");
  await page.getByRole("button", { name: "Save as version 2" }).click();
  await expect(page.getByTestId("settings-note")).toContainText("Saved as version 2");
  await expect(page.locator('select[name="internal_pivot"]')).toHaveValue("5");

  // Reset to official puts the official values back in the editor (not saved until asked).
  await page.getByRole("button", { name: "Reset to official" }).click();
  await expect(page.locator('select[name="internal_pivot"]')).toHaveValue("null");
  await expect(page.getByRole("button", { name: "Save as version 3" })).toBeEnabled();

  // The chart draws with the profile and says so.
  await page.goto("/scanner");
  await page.locator(".scanner-page [data-testid=setup-row]").first().click();
  await expect(page.getByTestId("workspace")).toBeVisible();
  const chart = page.locator("[data-testid=panel][data-active=true] [data-testid=chart]");
  await expect(chart).toHaveAttribute("data-painted", "true");
  const settings = page.locator('select[name="preset"]');
  const value = await settings
    .locator("option", { hasText: "Tight swings (v2)" })
    .getAttribute("value");
  await settings.selectOption(value!);
  await expect(page.getByTestId("custom-settings-badge").first()).toContainText(
    "Custom settings: Tight swings v2",
  );

  // The scanner did not change: it always uses the official settings.
  await page.goto("/scanner");
  await expect(page.getByTestId("row-combined").first()).toBeVisible();
  expect(await page.getByTestId("row-combined").allTextContents()).toEqual(scannerBefore);
});
