import AxeBuilder from "@axe-core/playwright";
import type { Page } from "@playwright/test";
import { expect, test } from "@playwright/test";

const heading = (page: Page) => page.getByRole("heading", { level: 1 });
const RECEIVED = "/#/e/orders.triggers%3AonOrderReceived";

test("from the overview to what happens when an order arrives", async ({ page }) => {
  // 1. The overview leads to the list of triggers and endpoints.
  await page.goto("/");
  await page.getByRole("link", { name: "What happens when work arrives" }).click();
  await expect(heading(page)).toHaveText("Entry points");
  await expect(page.getByText("4 of 4 shown")).toBeVisible();
  await page.getByLabel("Filter").fill("POST");
  await expect(page.getByText("1 of 4 shown")).toBeVisible();

  // 2. The endpoint: the reviewed text first, then the facts.
  await page.getByRole("link", { name: "orders.rest.order:_post" }).click();
  await expect(heading(page)).toHaveText("orders.rest.order:_post");
  const description = page.getByRole("region", { name: "What happens" });
  await expect(description.getByText("AI-written, approved by a reviewer")).toBeVisible();
  await expect(description.getByText(/Takes a new order over REST/)).toBeVisible();
  await expect(page.getByRole("region", { name: "What comes in" })).toContainText("customerId");
  await expect(page.getByRole("region", { name: "Data and systems touched" })).toContainText(
    "(literal, not exported)",
  );

  // 3. A service it runs opens its page, which leads back.
  const calls = page.getByRole("region", { name: "What runs, in order" });
  await calls.getByRole("link", { name: "orders.db:insertOrder" }).click();
  await expect(heading(page)).toHaveText("insertOrder");
  await page.getByRole("link", { name: "What happens: orders.rest.order:_post" }).click();
  await expect(heading(page)).toHaveText("orders.rest.order:_post");
});

test("an entry point is found by its queue", async ({ page }) => {
  await page.goto("/");
  await expect(heading(page)).toBeVisible();
  const search = page.getByRole("combobox", { name: "Search services, packages and tables" });
  await search.fill("CancelQueue");
  const option = page.getByRole("option", { name: /onOrderCancelled/ });
  await expect(option).toContainText("Entry point · JMS trigger · queue orders/CancelQueue");
  await option.click();
  await expect(heading(page)).toHaveText("orders.triggers:onOrderCancelled");
  await expect(page.getByText("AI draft, not reviewed")).toBeVisible();
});

test("decisions are nested below the service that takes them", async ({ page }) => {
  await page.goto(RECEIVED);
  await expect(heading(page)).toHaveText("orders.triggers:onOrderReceived");
  await expect(page.getByText(/No reviewed description for this entry point/)).toBeVisible();
  const decision = page
    .getByRole("region", { name: "Decisions" })
    .getByRole("listitem")
    .filter({ hasText: "decision 1, in orders.api:processOrder" })
    .first();
  await expect(decision.getByRole("listitem")).toHaveCount(3);
  await expect(decision).toContainText("ACTIVE: runs orders.api:validateOrder");
});

test("the package page lists its entry points", async ({ page }) => {
  await page.goto("/#/p/OrdersApi");
  const entries = page.getByRole("region", { name: "Entry points" });
  await entries.getByRole("link", { name: "orders.triggers:onOrderReceived" }).click();
  await expect(heading(page)).toHaveText("orders.triggers:onOrderReceived");
});

test("an unknown entry point says so", async ({ page }) => {
  await page.goto("/#/e/no.such%3Atrigger");
  await expect(heading(page)).toHaveText("Not in this export");
});

for (const [name, path] of [
  ["list", "/#/e"],
  ["page", RECEIVED],
] as const) {
  test(`the entry point ${name} has no accessibility violations`, async ({ page }) => {
    await page.goto(path);
    await expect(heading(page)).toBeVisible();
    await expect(page.getByRole("region").first()).toBeVisible();
    const results = await new AxeBuilder({ page }).analyze();
    expect(results.violations).toEqual([]);
  });
}
