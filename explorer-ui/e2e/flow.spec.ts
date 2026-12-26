import AxeBuilder from "@axe-core/playwright";
import type { Locator, Page } from "@playwright/test";
import { expect, test } from "@playwright/test";

// How orders.api:processOrder runs (synthetic demo): two BRANCHes, a literal MAPSET that is
// never exported, and an EXIT $flow with a failure message that is never shown.
const PROCESS = "/#/s/orders.api%3AprocessOrder";

async function openService(page: Page): Promise<Locator> {
  await page.goto(PROCESS);
  await expect(page.getByRole("heading", { level: 1 })).toHaveText("processOrder");
  return page.getByRole("region", { name: "How it runs" });
}

async function openFlow(page: Page): Promise<Locator> {
  const section = await openService(page);
  await section.getByText(/Show the steps in order/).click();
  await expect(section.locator(".flow-steps").first()).toBeVisible();
  return section;
}

test("the flow loads only when opened and follows a call to its service", async ({ page }) => {
  const requests: string[] = [];
  page.on("request", (request) => requests.push(request.url()));
  const section = await openService(page);
  await expect(section.getByText(/2 decisions, 5 calls/)).toBeVisible();
  expect(requests.filter((url) => url.includes("/data/flows/"))).toEqual([]);

  await section.getByText(/Show the steps in order/).click();
  const steps = section.locator(".flow-steps").first();
  await expect(steps).toBeVisible();
  expect(requests.filter((url) => url.includes("/data/flows/"))).toHaveLength(1);

  await expect(steps.getByText("Depending on /order/status:")).toBeVisible();
  await expect(steps.getByText("ACTIVE", { exact: true })).toBeVisible();
  await expect(steps.getByText("otherwise:")).toBeVisible();
  // The second BRANCH has no $default, so it also says what happens when no case matches.
  await expect(steps.getByText("any other value:")).toBeVisible();
  await expect(steps.getByText("Leaves the service with failure")).toBeVisible();

  await steps.getByRole("link", { name: "orders.api:validateOrder" }).click();
  await expect(page.getByRole("heading", { level: 1 })).toHaveText("validateOrder");
});

test("the flow shows no ids of the analysis and no literal", async ({ page }) => {
  const section = await openFlow(page);

  await expect(section.getByText(/a fixed value set in this service/)).toBeVisible();
  const shown = await section.innerText();
  expect(shown).not.toMatch(/\b(?:D\d+(?:\.c\d+)?|C\d+|E\d+|S\d+)\b/);
  await expect(page.getByText("UNCHECKED")).toHaveCount(0);
  await expect(page.getByText(/Rejected/)).toHaveCount(0);
});

test("the flow works by keyboard", async ({ page }) => {
  const section = await openService(page);
  await section.locator("summary").first().focus();
  await page.keyboard.press("Enter");
  const branch = section.locator(".flow-steps summary", { hasText: "/order/status" }).first();
  await expect(branch).toBeVisible();

  await expect(section.getByText("otherwise:")).toBeVisible();
  await branch.focus();
  await page.keyboard.press("Enter");
  await expect(section.getByText("otherwise:")).toBeHidden();
});

test("the open flow has no CSP and no serious accessibility violations", async ({ page }) => {
  await page.addInitScript(() => {
    const seen: string[] = [];
    (window as unknown as { __violations: string[] }).__violations = seen;
    document.addEventListener("securitypolicyviolation", (event) => {
      seen.push(event.violatedDirective);
    });
  });
  await openFlow(page);
  const results = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa"]).analyze();
  const serious = results.violations
    .filter((violation) => violation.impact === "serious" || violation.impact === "critical")
    .map((violation) => `${violation.id}: ${violation.nodes.map((n) => n.target).join(" | ")}`);
  expect(serious).toEqual([]);
  const violations = await page.evaluate(
    () => (window as unknown as { __violations: string[] }).__violations,
  );
  expect(violations).toEqual([]);
});
