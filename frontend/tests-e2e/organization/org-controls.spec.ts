import type { Page } from '@playwright/test';
import {
	API_BASE,
	authedTenantHeaders,
	currentTenantSlug,
	expect,
	signInAndWait,
	tenantBase,
	test
} from '../fixtures/helpers';

/**
 * /organization → Line-total check and Exception agents (decisions §502), and
 * the close-readiness threshold (decisions §919), and the privacy contact (§950).
 *
 * Each panel reads and writes one key through its own audited endpoint
 * (`backend/app/api/organization_controls.py`); the server-side audit row,
 * validation and the generic PATCH's carry/refuse are proven in
 * `backend/tests/test_organization_controls.py`. What this spec holds is the
 * page's side: the panel loads the stored value, a change saves, a reload
 * shows it, and a non-admin gets the notice and no request at all.
 *
 * Every test starts from, and the suite leaves, the defaults (check on,
 * `conservative`), since the e2e tenant is shared by every spec on a worker.
 */

const LINE_TOTAL = '/api/organization/line-total-check';
const AUTONOMY = '/api/organization/exception-agents/autonomy';
const CLOSE_MATERIALITY = '/api/organization/close-materiality';
const PRIVACY_CONTACT = '/api/organization/privacy-contact';

async function resetControls(page: Page): Promise<void> {
	const headers = await authedTenantHeaders(page);
	const a = await page.request.put(`${API_BASE}${LINE_TOTAL}`, {
		headers,
		data: { enabled: true }
	});
	expect(a.ok()).toBe(true);
	const b = await page.request.put(`${API_BASE}${AUTONOMY}`, {
		headers,
		data: { autonomy_level: 'conservative' }
	});
	expect(b.ok()).toBe(true);
	const c = await page.request.put(`${API_BASE}${CLOSE_MATERIALITY}`, {
		headers,
		data: { materiality: null }
	});
	expect(c.ok()).toBe(true);
	const d = await page.request.put(`${API_BASE}${PRIVACY_CONTACT}`, {
		headers,
		data: { email: null }
	});
	expect(d.ok()).toBe(true);
}

function savedResponse(page: Page, path: string) {
	return page.waitForResponse(
		(r) => new URL(r.url()).pathname === path && r.request().method() === 'PUT'
	);
}

test.describe('/organization — single-setting panels', () => {
	test.beforeEach(async ({ page }) => {
		await resetControls(page);
	});

	test.afterAll(async ({ browser }) => {
		const ctx = await browser.newContext({ baseURL: tenantBase(currentTenantSlug()) });
		const page = await ctx.newPage();
		try {
			await signInAndWait(page);
			await resetControls(page);
		} finally {
			await ctx.close();
		}
	});

	test('line-total check: turning it off saves, and a reload shows it off', async ({ page }) => {
		await page.goto('/organization?section=line-total-check');
		const panel = page.getByTestId('line-total-panel');
		const toggle = panel.getByTestId('line-total-toggle');
		const save = panel.getByTestId('line-total-save');

		await expect(toggle).toBeChecked();
		// Nothing to save until something changes.
		await expect(save).toBeDisabled();

		await toggle.uncheck();
		await expect(panel.getByTestId('line-total-off-warning')).toBeVisible();
		const saved = savedResponse(page, LINE_TOTAL);
		await save.click();
		expect((await saved).status()).toBe(200);
		await expect(save).toBeDisabled();

		await page.reload();
		await expect(page.getByTestId('line-total-toggle')).not.toBeChecked();
	});

	test('autonomy: choosing Balanced saves, and a reload shows it chosen', async ({ page }) => {
		await page.goto('/organization?section=exception-agents');
		const panel = page.getByTestId('agent-autonomy-panel');
		const save = panel.getByTestId('agent-autonomy-save');

		await expect(panel.getByTestId('agent-autonomy-conservative')).toBeChecked();
		await expect(save).toBeDisabled();

		await panel.getByRole('radio', { name: /^Balanced/ }).check();
		const saved = savedResponse(page, AUTONOMY);
		await save.click();
		expect((await saved).status()).toBe(200);
		await expect(save).toBeDisabled();

		await page.reload();
		await expect(page.getByTestId('agent-autonomy-balanced')).toBeChecked();
	});

	test('close-readiness threshold: a figure saves, a reload shows it, the default can be restored', async ({
		page
	}) => {
		await page.goto('/organization?section=close-materiality');
		const panel = page.getByTestId('close-materiality-panel');
		const figure = panel.getByTestId('close-materiality-figure');
		const save = panel.getByTestId('close-materiality-save');
		const clear = panel.getByTestId('close-materiality-clear');

		// The label names the reporting currency the figure is entered in.
		await expect(panel.getByLabel(/^Threshold \([A-Z]{3}\)$/)).toHaveValue('');
		await expect(save).toBeDisabled();
		await expect(clear).toHaveCount(0);

		await figure.fill('2500');
		let saved = savedResponse(page, CLOSE_MATERIALITY);
		await save.click();
		expect((await saved).status()).toBe(200);
		await expect(clear).toBeVisible();

		await page.reload();
		await expect(figure).toHaveValue('2500.00');
		await expect(save).toBeDisabled();

		saved = savedResponse(page, CLOSE_MATERIALITY);
		await clear.click();
		expect((await saved).status()).toBe(200);
		await expect(clear).toHaveCount(0);
		await expect(figure).toHaveValue('');
		await expect(figure).toBeFocused();
	});

	test('close-readiness threshold: a figure set in another currency is stated in it, not offered for editing', async ({
		page
	}) => {
		await page.route(
			(url) => url.pathname === CLOSE_MATERIALITY,
			(route) =>
				route.fulfill({
					status: 200,
					contentType: 'application/json',
					body: JSON.stringify({
						materiality: '1500.00',
						currency: 'USD',
						reporting_currency: 'EUR',
						platform_default: '1000.00'
					})
				})
		);
		await page.goto('/organization?section=close-materiality');
		const panel = page.getByTestId('close-materiality-panel');
		await expect(panel.getByTestId('close-materiality-state')).toContainText('$1,500.00 still applies');
		await expect(panel.getByLabel('Threshold (EUR)')).toHaveValue('');
		await expect(panel.getByTestId('close-materiality-clear')).toBeVisible();
	});

	test('privacy contact: an address saves, a reload shows it, and it can be removed', async ({
		page
	}) => {
		await page.goto('/organization?section=privacy-contact');
		const panel = page.getByTestId('privacy-contact-panel');
		const email = panel.getByLabel('Email address');
		const save = panel.getByTestId('privacy-contact-save');
		const remove = panel.getByTestId('privacy-contact-remove');

		await expect(email).toHaveValue('');
		await expect(save).toBeDisabled();
		await expect(remove).toHaveCount(0);

		// The browser's own check admits an address with no dot; the server's
		// refusal is stated on the field.
		await email.fill('dpo@localhost');
		await save.click();
		await expect(panel.getByText('Enter a valid email address.')).toBeVisible();
		await expect(email).toHaveAttribute('aria-invalid', 'true');

		await email.fill('dpo@customer.example');
		let saved = savedResponse(page, PRIVACY_CONTACT);
		await save.click();
		expect((await saved).status()).toBe(200);
		await expect(remove).toBeVisible();

		await page.reload();
		await expect(email).toHaveValue('dpo@customer.example');
		await expect(save).toBeDisabled();

		saved = savedResponse(page, PRIVACY_CONTACT);
		await remove.click();
		expect((await saved).status()).toBe(200);
		await expect(remove).toHaveCount(0);
		await expect(email).toHaveValue('');
		await expect(email).toBeFocused();
	});

	test('saving Fraud Detection leaves the line-total check as the panel set it', async ({
		page
	}) => {
		const headers = await authedTenantHeaders(page);
		await page.request.put(`${API_BASE}${LINE_TOTAL}`, { headers, data: { enabled: false } });

		await page.goto('/organization?section=fraud');
		const card = page.locator('section.card', { hasText: 'Fraud Detection' });
		await expect(card).toBeVisible();
		const patched = page.waitForResponse(
			(r) => r.url().endsWith('/api/organization') && r.request().method() === 'PATCH'
		);
		await card.getByRole('button', { name: 'Save' }).click();
		expect((await patched).status()).toBe(200);

		const after = await page.request.get(`${API_BASE}${LINE_TOTAL}`, { headers });
		expect(await after.json()).toEqual({ enabled: false });
	});

	for (const [section, testId, path] of [
		['line-total-check', 'line-total', LINE_TOTAL],
		['exception-agents', 'agent-autonomy', AUTONOMY],
		['close-materiality', 'close-materiality', CLOSE_MATERIALITY],
		['privacy-contact', 'privacy-contact', PRIVACY_CONTACT]
	] as const) {
		test(`a failed ${section} read shows the error with Retry, and Retry loads it`, async ({
			page
		}) => {
			// Only the first GET fails, so Retry reaches the real endpoint.
			let failed = false;
			await page.route(
				(url) => url.pathname === path,
				async (route) => {
					if (route.request().method() === 'GET' && !failed) {
						failed = true;
						await route.fulfill({
							status: 500,
							contentType: 'application/json',
							body: JSON.stringify({ detail: 'boom' })
						});
						return;
					}
					await route.continue();
				}
			);
			await page.goto(`/organization?section=${section}`);

			const panel = page.getByTestId(`${testId}-panel`);
			const error = panel.getByTestId(`${testId}-load-error`);
			await expect(error).toBeVisible();
			await expect(panel.getByTestId(`${testId}-save`)).toHaveCount(0);

			await error.getByRole('button', { name: 'Retry' }).click();
			await expect(error).toHaveCount(0);
			await expect(panel.getByTestId(`${testId}-save`)).toBeDisabled();
		});
	}

	for (const [section, testId, path] of [
		['line-total-check', 'line-total', LINE_TOTAL],
		['exception-agents', 'agent-autonomy', AUTONOMY],
		['close-materiality', 'close-materiality', CLOSE_MATERIALITY],
		['privacy-contact', 'privacy-contact', PRIVACY_CONTACT]
	] as const) {
		test(`a non-admin sees the ${section} notice and the page asks the server nothing`, async ({
			page,
			tenantClerk
		}) => {
			let asked = 0;
			page.on('request', (r) => {
				if (new URL(r.url()).pathname === path) asked += 1;
			});
			await signInAndWait(page, tenantClerk);
			await page.goto(`/organization?section=${section}`);

			const panel = page.getByTestId(`${testId}-panel`);
			await expect(panel.getByTestId(`${testId}-admin-only`)).toBeVisible();
			await expect(panel.getByTestId(`${testId}-save`)).toHaveCount(0);
			expect(asked).toBe(0);
		});
	}
});
