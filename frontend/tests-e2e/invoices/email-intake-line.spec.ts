import { ACME_CLERK, expect, signInAndWait, test } from '../fixtures/helpers';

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
 */

const CONFIGURED = 'invoices+a1b2c3d4@ap.example.test';

async function mockIntake(
	page: import('@playwright/test').Page,
	status: { address: string | null; enabled: boolean }
) {
	await page.route('**/api/organization/email-intake', (route) =>
		route.fulfill({
			status: 200,
			contentType: 'application/json',
			body: JSON.stringify({ domain_configured: true, ...status })
		})
	);
}

test.describe('/invoices email intake line', () => {
	test('a clerk sees the address beside Upload, with copy and no rotate', async ({ page }) => {
		await signInAndWait(page, ACME_CLERK);
		await mockIntake(page, { address: CONFIGURED, enabled: true });
		await page.goto('/invoices');

		const line = page.getByTestId('invoices-email-intake');
		await expect(line).toBeVisible();
		await expect(line).toContainText('Or email bills to');
		await expect(page.getByTestId('invoices-email-intake-address')).toHaveText(CONFIGURED);
		await expect(
			line.getByRole('button', { name: 'Copy the address for emailed bills' })
		).toBeVisible();
		// Rotation is the admin's call and lives in settings; nothing here
		// offers it.
		await expect(page.getByRole('button', { name: /rotate/i })).toHaveCount(0);
	});

	test('with no address yet, a clerk is told an administrator creates one', async ({ page }) => {
		await signInAndWait(page, ACME_CLERK);
		await mockIntake(page, { address: null, enabled: false });
		await page.goto('/invoices');

		await expect(page.getByTestId('invoices-email-intake-unprovisioned')).toBeVisible();
		await expect(page.getByTestId('invoices-email-intake')).toHaveCount(0);
		// No create control either: the clerk cannot mint a token.
		await expect(page.getByRole('button', { name: /create intake address/i })).toHaveCount(0);
	});

	test('a deployment without an intake domain shows no line at all', async ({ page }) => {
		// Real end to end: the dev backend has no intake domain, and the read is
		// now open to a clerk, so this proves both the 200 and the silence.
		await signInAndWait(page, ACME_CLERK);
		const read = page.waitForResponse('**/api/organization/email-intake');
		await page.goto('/invoices');
		expect((await read).status()).toBe(200);

		await expect(page.getByTestId('invoices-email-intake-loading')).toHaveCount(0);
		await expect(page.getByTestId('invoices-email-intake')).toHaveCount(0);
		await expect(page.getByTestId('invoices-email-intake-unprovisioned')).toHaveCount(0);
		await expect(page.getByTestId('invoices-email-intake-error')).toHaveCount(0);
	});
});
