import { expectNoA11yViolations, narrowTo320 } from '../a11y/axe-helper';
import { expect, signInAndWait, test } from '../fixtures/helpers';

/**
 * /invoices → "Or email bills to <address>" under the page header (#797).
 *
 * The bookkeeper who forwards a client's bills is an AP clerk or manager and
 * never opens Organization settings, which used to be the only place the
 * intake address was shown — and `GET /api/organization/email-intake` was
 * admin-only besides. The line is the clerk's surface for it.
 *
 * The committed dev config has no `FEOH_EMAIL_INTAKE_DOMAIN`, so the real
 * backend answers `domain_configured: false` for every org and the line
 * renders nothing: that state is asserted against the live API. The address
 * and no-token-yet states replay the route's real shape through
 * `page.route`, the same split `organization/email-intake.spec.ts` draws.
 *
 * The clerk is the WORKER's clerk (`tenantClerk`), never the seeded acme one:
 * `baseURL` is the worker's own tenant origin, and a sign-in there with
 * another tenant's user never redirects to `/` — which is how every test
 * here timed out in `signInAndWait` in CI.
 */

const CONFIGURED = 'invoices+a1b2c3d4@ap.example.test';

type Page = import('@playwright/test').Page;

async function mockIntake(page: Page, status: { address: string | null; enabled: boolean }) {
	await page.route('**/api/organization/email-intake', (route) =>
		route.fulfill({
			status: 200,
			contentType: 'application/json',
			body: JSON.stringify({ domain_configured: true, ...status })
		})
	);
}

const COPY = { name: 'Copy the address for emailed bills' };

test.describe('/invoices email intake line', () => {
	test('a clerk sees the address beside Upload, with copy and no rotate', async ({
		page,
		tenantClerk
	}) => {
		await signInAndWait(page, tenantClerk);
		await mockIntake(page, { address: CONFIGURED, enabled: true });
		await page.goto('/invoices');

		const line = page.getByTestId('invoices-email-intake');
		await expect(line).toBeVisible();
		await expect(line).toContainText('Or email bills to');
		await expect(page.getByTestId('invoices-email-intake-address')).toHaveText(CONFIGURED);
		await expect(line.getByRole('button', COPY)).toBeEnabled();
		// Rotation is the admin's call and lives in settings; nothing here
		// offers it.
		await expect(page.getByRole('button', { name: /rotate/i })).toHaveCount(0);
	});

	test('copy writes the address to the clipboard and says so', async ({ page, tenantClerk }) => {
		await signInAndWait(page, tenantClerk);
		await page.context().grantPermissions(['clipboard-read', 'clipboard-write']);
		await mockIntake(page, { address: CONFIGURED, enabled: true });
		await page.goto('/invoices');

		const line = page.getByTestId('invoices-email-intake');
		await line.getByRole('button', COPY).click();
		await expect(page.getByTestId('toast').filter({ hasText: 'Address for emailed bills copied' })).toBeVisible();
		// The button's text turns to "Copied" and drops its aria-label, so the
		// visible text IS the accessible name now (WCAG 2.5.3).
		await expect(line.getByRole('button', { name: 'Copied' })).toBeVisible();
		expect(await page.evaluate(() => navigator.clipboard.readText())).toBe(CONFIGURED);
	});

	test('a denied clipboard says to copy by hand instead of nothing', async ({
		page,
		tenantClerk
	}) => {
		await signInAndWait(page, tenantClerk);
		// Chromium's headless clipboard is permission-gated; stand in for the
		// denial itself so the test does not depend on the browser's default.
		await page.addInitScript(() => {
			Object.defineProperty(navigator, 'clipboard', {
				configurable: true,
				value: { writeText: () => Promise.reject(new DOMException('denied', 'NotAllowedError')) }
			});
		});
		await mockIntake(page, { address: CONFIGURED, enabled: true });
		await page.goto('/invoices');

		const line = page.getByTestId('invoices-email-intake');
		await line.getByRole('button', COPY).click();
		await expect(
			page.getByTestId('toast').filter({ hasText: 'Could not copy. Select the address and copy it by hand.' })
		).toBeVisible();
		// Not "Copied": nothing was.
		await expect(line.getByRole('button', COPY)).toBeVisible();
	});

	test('with no address yet, a clerk is told an administrator creates one', async ({
		page,
		tenantClerk
	}) => {
		await signInAndWait(page, tenantClerk);
		await mockIntake(page, { address: null, enabled: false });
		await page.goto('/invoices');

		await expect(page.getByTestId('invoices-email-intake-unprovisioned')).toBeVisible();
		await expect(page.getByTestId('invoices-email-intake')).toHaveCount(0);
		// No create control either: the clerk cannot mint a token.
		await expect(page.getByRole('button', { name: /create intake address/i })).toHaveCount(0);
	});

	test('a failed read offers Retry, and the retry lands the address', async ({
		page,
		tenantClerk
	}) => {
		await signInAndWait(page, tenantClerk);
		let failed = false;
		await page.route('**/api/organization/email-intake', (route) => {
			if (!failed) {
				failed = true;
				return route.fulfill({
					status: 500,
					contentType: 'application/json',
					body: JSON.stringify({ detail: 'boom' })
				});
			}
			return route.fulfill({
				status: 200,
				contentType: 'application/json',
				body: JSON.stringify({ domain_configured: true, address: CONFIGURED, enabled: true })
			});
		});
		await page.goto('/invoices');

		const error = page.getByTestId('invoices-email-intake-error');
		await expect(error).toBeVisible();
		await expect(page.getByTestId('invoices-email-intake')).toHaveCount(0);
		await error.getByRole('button', { name: 'Retry' }).click();
		await expect(page.getByTestId('invoices-email-intake-address')).toHaveText(CONFIGURED);
		await expect(error).toHaveCount(0);
	});

	test('a deployment without an intake domain shows no line at all', async ({
		page,
		tenantClerk
	}) => {
		// Real end to end: the dev backend has no intake domain, and the read is
		// now open to a clerk, so this proves both the 200 and the silence.
		await signInAndWait(page, tenantClerk);
		const read = page.waitForResponse('**/api/organization/email-intake');
		await page.goto('/invoices');
		expect((await read).status()).toBe(200);

		await expect(page.getByTestId('invoices-email-intake')).toHaveCount(0);
		await expect(page.getByTestId('invoices-email-intake-unprovisioned')).toHaveCount(0);
		await expect(page.getByTestId('invoices-email-intake-error')).toHaveCount(0);
	});

	test('at 320px the address breaks and the copy button stays on screen', async ({
		page,
		tenantClerk
	}) => {
		await signInAndWait(page, tenantClerk);
		await mockIntake(page, { address: CONFIGURED, enabled: true });
		await page.goto('/invoices');
		await expect(page.getByTestId('invoices-email-intake')).toBeVisible();
		await narrowTo320(page);

		const line = page.getByTestId('invoices-email-intake');
		const copy = line.getByRole('button', COPY);
		await expect(copy).toBeVisible();
		for (const locator of [line, page.getByTestId('invoices-email-intake-address'), copy]) {
			const box = await locator.boundingBox();
			expect(box, 'laid out').not.toBeNull();
			expect(box!.x).toBeGreaterThanOrEqual(0);
			expect(box!.x + box!.width).toBeLessThanOrEqual(320);
		}
	});

	test('the page with the line rendered has no WCAG AA violations', async ({
		page,
		tenantClerk
	}) => {
		await signInAndWait(page, tenantClerk);
		await mockIntake(page, { address: CONFIGURED, enabled: true });
		await page.goto('/invoices');
		await expect(page.getByTestId('invoices-email-intake')).toBeVisible();
		await expectNoA11yViolations(page);
	});
});
