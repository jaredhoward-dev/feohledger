import type { Page } from "@playwright/test";
import {
  API_BASE,
  authedTenantHeaders,
  currentTenantSlug,
  expect,
  signInAndWait,
  tenantBase,
  test,
} from "../fixtures/helpers";

/**
 * /organization → Security → the phone app's device session (decisions §818).
 *
 * A workspace may turn the device session off, or shorten its idle and
 * absolute limits, never lengthen them. The rule and its audit row are pinned
 * server-side (`services/device_session_policy.validate_policy`, its tests);
 * the form's own range check is `src/lib/types/deviceSessions.test.ts`. What
 * this spec holds is the page: a change saves through the panel and a reload
 * reads it back, a value above the platform's limit keeps Save disabled, and a
 * non-admin is shown the admin-only hint with no field at all.
 *
 * Every test starts from, and the suite leaves, the default (on, the
 * platform's limits), since the e2e tenant is shared by every spec on a worker.
 */

interface DeviceSessionsBlock {
  enabled: boolean;
  idle_days: number | null;
  absolute_days: number | null;
}

interface SecurityRead {
  device_sessions?: DeviceSessionsBlock | null;
  device_session_limits?: { idle_days: number; absolute_days: number };
}

async function readSecurity(page: Page): Promise<SecurityRead> {
  const resp = await page.request.get(`${API_BASE}/api/organization`, {
    headers: await authedTenantHeaders(page),
  });
  expect(resp.ok()).toBe(true);
  const body = (await resp.json()) as { settings: { security?: SecurityRead } };
  return body.settings.security ?? {};
}

async function resetDeviceSessions(page: Page): Promise<void> {
  const resp = await page.request.patch(`${API_BASE}/api/organization`, {
    headers: await authedTenantHeaders(page),
    data: {
      settings: {
        security: {
          device_sessions: {
            enabled: true,
            idle_days: null,
            absolute_days: null,
          },
        },
      },
    },
  });
  expect(resp.ok()).toBe(true);
}

function securitySaved(page: Page) {
  return page.waitForResponse(
    (r) =>
      new URL(r.url()).pathname === "/api/organization" &&
      r.request().method() === "PATCH",
  );
}

function securityCard(page: Page) {
  return page.locator("section.card", {
    has: page.getByRole("heading", { name: "Security" }),
  });
}

test.describe("/organization — device session policy", () => {
  test.beforeEach(async ({ page }) => {
    await resetDeviceSessions(page);
  });

  test.afterAll(async ({ browser }) => {
    const ctx = await browser.newContext({
      baseURL: tenantBase(currentTenantSlug()),
    });
    const page = await ctx.newPage();
    try {
      await signInAndWait(page);
      await resetDeviceSessions(page);
    } finally {
      await ctx.close();
    }
  });

  test("turning the device session off saves, and a reload shows it off", async ({
    page,
  }) => {
    await page.goto("/organization?section=security");
    const panel = page.getByTestId("device-sessions");
    const enabled = panel.getByTestId("device-sessions-enabled");
    await expect(enabled).toBeChecked();
    // On, the limit fields are offered.
    await expect(panel.getByTestId("device-idle-days")).toBeVisible();

    await enabled.uncheck();
    // Off keeps no limits, so the fields go.
    await expect(panel.getByTestId("device-idle-days")).toHaveCount(0);
    const saved = securitySaved(page);
    await securityCard(page).getByRole("button", { name: /Save/ }).click();
    expect((await saved).status()).toBe(200);

    expect((await readSecurity(page)).device_sessions).toEqual({
      enabled: false,
      idle_days: null,
      absolute_days: null,
    });

    await page.reload();
    await expect(page.getByTestId("device-sessions-enabled")).not.toBeChecked();
    await expect(page.getByTestId("device-idle-days")).toHaveCount(0);
  });

  test("shortening both limits saves, and a reload pre-fills them", async ({
    page,
  }) => {
    await page.goto("/organization?section=security");
    const panel = page.getByTestId("device-sessions");
    const idle = panel.getByTestId("device-idle-days");
    const absolute = panel.getByTestId("device-absolute-days");
    // Blank reads as "the platform's limit", which the placeholder shows.
    await expect(idle).toHaveValue("");
    await expect(absolute).toHaveValue("");

    await idle.fill("1");
    await absolute.fill("2");
    const saved = securitySaved(page);
    await securityCard(page).getByRole("button", { name: /Save/ }).click();
    expect((await saved).status()).toBe(200);

    expect((await readSecurity(page)).device_sessions).toEqual({
      enabled: true,
      idle_days: 1,
      absolute_days: 2,
    });

    await page.reload();
    await expect(page.getByTestId("device-idle-days")).toHaveValue("1");
    await expect(page.getByTestId("device-absolute-days")).toHaveValue("2");
    await expect(page.getByTestId("device-sessions-enabled")).toBeChecked();
  });

  test("a limit above the platform limit disables Save until it is brought back", async ({
    page,
  }) => {
    const limits = (await readSecurity(page)).device_session_limits;
    // The admin read always carries the advisory limits; without them the
    // form has no ceiling to hold the value against.
    expect(limits).toBeDefined();
    await page.goto("/organization?section=security");
    const panel = page.getByTestId("device-sessions");
    const idle = panel.getByTestId("device-idle-days");
    const save = securityCard(page).getByRole("button", { name: /Save/ });
    await expect(idle).toHaveAttribute(
      "placeholder",
      String(limits!.idle_days),
    );
    await expect(save).toBeEnabled();

    let patched = 0;
    page.on("request", (r) => {
      if (
        new URL(r.url()).pathname === "/api/organization" &&
        r.method() === "PATCH"
      ) {
        patched += 1;
      }
    });

    await idle.fill(String(limits!.idle_days + 1));
    await expect(save).toBeDisabled();
    await expect(idle).toHaveAttribute("aria-invalid", "true");
    await expect(panel.locator("#device-idle-help")).toHaveClass(/field-error/);

    // The same for the absolute limit, with the idle one valid again.
    await idle.fill(String(limits!.idle_days));
    await expect(save).toBeEnabled();
    const absolute = panel.getByTestId("device-absolute-days");
    await absolute.fill(String(limits!.absolute_days + 1));
    await expect(save).toBeDisabled();
    await expect(absolute).toHaveAttribute("aria-invalid", "true");

    // Not a whole number of days is refused the same way.
    await absolute.fill("0");
    await expect(save).toBeDisabled();

    await absolute.fill("");
    await expect(save).toBeEnabled();
    expect(patched).toBe(0);
    // Nothing was stored while the form was out of range.
    expect((await readSecurity(page)).device_sessions).toEqual({
      enabled: true,
      idle_days: null,
      absolute_days: null,
    });
  });

  test("a non-admin is shown the admin-only hint, no field, and the API refuses them", async ({
    page,
    tenantClerk,
  }) => {
    await signInAndWait(page, tenantClerk);
    await page.goto("/organization?section=security");
    await expect(page.getByTestId("security-admin-only")).toBeVisible();
    await expect(page.getByTestId("device-sessions")).toHaveCount(0);
    await expect(page.getByTestId("device-sessions-enabled")).toHaveCount(0);

    const resp = await page.request.patch(`${API_BASE}/api/organization`, {
      headers: await authedTenantHeaders(page),
      data: { settings: { security: { device_sessions: { enabled: false } } } },
    });
    expect(resp.status()).toBe(403);
  });
});
