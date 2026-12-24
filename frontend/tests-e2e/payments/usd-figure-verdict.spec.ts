import { expect, test } from '../fixtures/helpers';

/**
 * /payments, History tab: the US-dollar figure action follows the server's
 * verdict on each row (`usd_figure_refusal`), and the "No USD figure" filter
 * asks the server for the payments the 1099 leaves out (decisions §912).
 *
 * The History payload is driven through `page.route()`, as
 * `usd-figure.spec.ts` does. That the verdict is the rule the `PUT` applies is
 * the backend's test (`tests/test_payment_action_verdicts.py`).
 */

const PAYMENT_ID = '44444444-4444-4444-4444-444444444444';

const RECORDED = {
	usd_reported_amount: '2190.00',
	usd_reported_rate_source: 'Bank of Canada daily rate',
	usd_reported_as_of: '2026-07-01',
	usd_reported_at: '2026-07-02T10:00:00Z'
};

function payment(overrides: Record<string, unknown> = {}) {
	return {
		id: PAYMENT_ID,
		correlation_id: null,
		invoice_id: '55555555-5555-5555-5555-555555555555',
		payment_run_id: null,
		amount: '3000.00',
		currency: 'CAD',
		method: 'wire',
		status: 'completed',
		reference: 'E2E-USD-REF',
		created_at: '2026-07-01T00:00:00Z',
		updated_at: null,
		completed_at: '2026-07-01T00:00:00Z',
		vendor_name: 'E2E Maple Vendor',
		invoice_number: 'E2E-USD-001',
		card_last_four: null,
		card_provider: null,
		card_id: null,
		usd_reported_amount: null,
		usd_reported_rate_source: null,
		usd_reported_as_of: null,
		usd_reported_at: null,
		usd_figure_refusal: null,
		...overrides
	};
}

type Page = import('@playwright/test').Page;

/** Serves the History list and its counts, recording each list request's URL. */
async function mockHistory(page: Page, row: () => unknown, seen: string[] = []) {
	await page.route(/\/api\/payments\?/, (r) => {
		seen.push(r.request().url());
		return r.fulfill({
			status: 200,
			contentType: 'application/json',
			body: JSON.stringify({ items: [row()], total: 1, page: 1, page_size: 20 })
		});
	});
	await page.route('**/api/payments/counts**', (r) =>
		r.fulfill({
			status: 200,
			contentType: 'application/json',
			body: JSON.stringify({ total: 1, by_status: { completed: 1 } })
		})
	);
	return seen;
}

test.describe('/payments: the US-dollar figure follows the row verdict', () => {
	test('a payment with no figure offers "USD figure"', async ({ page }) => {
		await mockHistory(page, () => payment());
		await page.goto('/payments?tab=history');
		const action = page.getByRole('button', { name: 'USD figure — invoice E2E-USD-001' });
		await expect(action).toBeEnabled();
		await expect(action).toHaveText('USD figure');
	});

	test('a recorded figure is offered as "Correct USD figure"', async ({ page }) => {
		await mockHistory(page, () => payment(RECORDED));
		await page.goto('/payments?tab=history');
		const action = page.getByRole('button', {
			name: 'Correct USD figure — invoice E2E-USD-001'
		});
		await expect(action).toBeEnabled();
		await expect(action).toHaveText('Correct USD figure');
		await action.click();
		await expect(page.getByTestId('usd-figure-submit')).toHaveText('Save correction');
	});

	test('a correction in a filed year is shown disabled with its reason', async ({ page }) => {
		await mockHistory(page, () =>
			payment({
				...RECORDED,
				usd_figure_refusal: {
					code: 'payment_usd_figure_year_filed',
					message:
						"1099s for 2026 have been filed, so this payment's recorded US-dollar figure can no longer be changed.",
					params: { tax_year: 2026 }
				}
			})
		);
		await page.goto('/payments?tab=history');
		const action = page.getByRole('button', {
			name: 'Correct USD figure — invoice E2E-USD-001'
		});
		await expect(action).toBeDisabled();
		const reason = page.locator(`#usd-figure-reason-${PAYMENT_ID}`);
		await expect(reason).toContainText('2026');
		await expect(action).toHaveAttribute('aria-describedby', new RegExp(`usd-figure-reason-${PAYMENT_ID}`));
	});

	test('a payment that already has a dollar leg is not offered the action', async ({ page }) => {
		await mockHistory(page, () =>
			payment({
				usd_figure_refusal: {
					code: 'payment_usd_figure_established',
					message:
						'This payment already has a US-dollar figure: the amount debited when it was sent.',
					params: { basis: 'source_amount' }
				}
			})
		);
		await page.goto('/payments?tab=history');
		await expect(page.getByRole('button', { name: 'Remittance' })).toBeVisible();
		await expect(page.getByRole('button', { name: /USD figure — invoice/ })).toHaveCount(0);
	});

	test('a row without a verdict offers nothing', async ({ page }) => {
		await mockHistory(page, () => {
			const { usd_figure_refusal: _dropped, ...row } = payment();
			return row;
		});
		await page.goto('/payments?tab=history');
		await expect(page.getByRole('button', { name: 'Remittance' })).toBeVisible();
		await expect(page.getByRole('button', { name: /USD figure — invoice/ })).toHaveCount(0);
	});
});

test.describe('/payments: the "No USD figure" filter', () => {
	test('the chip asks the server, and the address keeps it', async ({ page }) => {
		const seen = await mockHistory(page, () => payment());
		await page.goto('/payments?tab=history');
		const chip = page.getByTestId('needs-usd-figure-filter');
		await expect(chip).toHaveAttribute('aria-pressed', 'false');
		await chip.click();
		await expect(chip).toHaveAttribute('aria-pressed', 'true');
		await expect(page).toHaveURL(/needs_usd_figure=true/);
		await expect.poll(() => seen.some((u) => u.includes('needs_usd_figure=true'))).toBe(true);

		await chip.click();
		await expect(chip).toHaveAttribute('aria-pressed', 'false');
		await expect(page).not.toHaveURL(/needs_usd_figure/);
	});

	test('a link that names the filter opens History with it on', async ({ page }) => {
		const seen = await mockHistory(page, () => payment());
		await page.goto('/payments?tab=history&needs_usd_figure=true');
		await expect(page.getByTestId('needs-usd-figure-filter')).toHaveAttribute(
			'aria-pressed',
			'true'
		);
		await expect.poll(() => seen.length).toBeGreaterThan(0);
		expect(seen.every((u) => u.includes('needs_usd_figure=true'))).toBe(true);
	});
});
