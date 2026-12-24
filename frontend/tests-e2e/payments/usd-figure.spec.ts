import { expect, signInAndWait, test } from '../fixtures/helpers';

/**
 * /payments, History tab: recording a completed payment's US-dollar figure
 * for the 1099 (`PUT /api/payments/{id}/usd-reported-amount`, decisions §901,
 * §907).
 *
 * The History payload is driven through `page.route()`, as
 * `recovery-exits.spec.ts` does: a completed payment in another currency with
 * no dollar leg depends on rows the shared e2e tenant does not hold. The
 * server's own gates are covered by the backend's tests.
 */

const PAYMENT_ID = '44444444-4444-4444-4444-444444444444';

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
		// The server's verdict on recording a figure for this reader: `null`
		// offers the action (decisions §912; `usd-figure-verdict.spec.ts`).
		usd_figure_refusal: null,
		...overrides
	};
}

const RECORDED = {
	usd_reported_amount: '2190.00',
	usd_reported_rate_source: 'Bank of Canada daily rate',
	usd_reported_as_of: '2026-07-01',
	usd_reported_at: '2026-07-02T10:00:00Z'
};

async function mockHistory(page: import('@playwright/test').Page, row: () => unknown) {
	await page.route(/\/api\/payments\?/, (r) =>
		r.fulfill({
			status: 200,
			contentType: 'application/json',
			body: JSON.stringify({ items: [row()], total: 1, page: 1, page_size: 20 })
		})
	);
	await page.route('**/api/payments/counts**', (r) =>
		r.fulfill({
			status: 200,
			contentType: 'application/json',
			body: JSON.stringify({ total: 1, by_status: { completed: 1 } })
		})
	);
}

async function openHistory(page: import('@playwright/test').Page) {
	await page.goto('/payments?tab=history');
}

// By accessible name: the row action's `aria-label` starts with its visible
// label (WCAG 2.5.3). The name's "— invoice" part keeps the "No USD figure"
// filter chip above the table out of the match.
const usdAction = (page: import('@playwright/test').Page) =>
	page.getByRole('button', { name: /USD figure — invoice/ });

test.describe('/payments: a completed payment’s US-dollar figure', () => {
	test('records the figure as typed and shows it on the row', async ({ page }) => {
		let row = payment();
		await mockHistory(page, () => row);
		let sent: Record<string, unknown> | null = null;
		await page.route(`**/api/payments/${PAYMENT_ID}/usd-reported-amount`, async (route) => {
			expect(route.request().method()).toBe('PUT');
			sent = route.request().postDataJSON() as Record<string, unknown>;
			row = payment(RECORDED);
			await route.fulfill({
				status: 200,
				contentType: 'application/json',
				body: JSON.stringify(row)
			});
		});

		await openHistory(page);
		await expect(page.getByTestId('payment-usd-figure')).toHaveCount(0);
		await usdAction(page).click();

		const dialog = page.getByRole('dialog', { name: 'US-dollar figure for the 1099' });
		await expect(dialog.getByTestId('usd-figure-paid')).toContainText('3,000');
		await expect(dialog.getByTestId('usd-figure-current')).toHaveCount(0);

		await dialog.getByTestId('usd-figure-amount').fill('2190.00');
		await dialog.getByTestId('usd-figure-source').fill('Bank of Canada daily rate');
		await dialog.getByTestId('usd-figure-as-of').fill('2026-07-01');
		await dialog.getByTestId('usd-figure-submit').click();

		await expect
			.poll(() => sent)
			.toEqual({
				usd_amount: '2190.00',
				rate_source: 'Bank of Canada daily rate',
				rate_as_of: '2026-07-01'
			});
		await expect(dialog).toHaveCount(0);
		await expect(page.getByTestId('payment-usd-figure')).toContainText('$2,190.00');
	});

	test('an empty form names each field and sends nothing', async ({ page }) => {
		await mockHistory(page, () => payment());
		let calls = 0;
		await page.route(`**/api/payments/${PAYMENT_ID}/usd-reported-amount`, (r) => {
			calls += 1;
			return r.abort();
		});

		await openHistory(page);
		await usdAction(page).click();
		await page.getByTestId('usd-figure-submit').click();

		await expect(page.getByTestId('usd-figure-amount-error')).toBeVisible();
		await expect(page.getByTestId('usd-figure-amount')).toBeFocused();
		await expect(page.getByTestId('usd-figure-source')).toHaveAttribute('aria-invalid', 'true');
		await expect(page.getByTestId('usd-figure-as-of')).toHaveAttribute('aria-invalid', 'true');
		expect(calls).toBe(0);
	});

	test('a recorded figure opens as a correction on its own values', async ({ page }) => {
		await mockHistory(page, () => payment(RECORDED));
		await openHistory(page);
		await expect(page.getByTestId('payment-usd-figure')).toContainText('$2,190.00');
		await usdAction(page).click();

		await expect(page.getByTestId('usd-figure-current')).toContainText('Bank of Canada daily rate');
		await expect(page.getByTestId('usd-figure-amount')).toHaveValue('2190.00');
		await expect(page.getByTestId('usd-figure-source')).toHaveValue('Bank of Canada daily rate');
		await expect(page.getByTestId('usd-figure-as-of')).toHaveValue('2026-07-01');
		await expect(page.getByTestId('usd-figure-submit')).toHaveText('Save correction');
	});

	test('a refusal stays in the dialog with what was typed', async ({ page }) => {
		await mockHistory(page, () => payment());
		await page.route(`**/api/payments/${PAYMENT_ID}/usd-reported-amount`, (r) =>
			r.fulfill({
				status: 409,
				contentType: 'application/json',
				body: JSON.stringify({ detail: 'e2e: the server refused this figure' })
			})
		);

		await openHistory(page);
		await usdAction(page).click();
		await page.getByTestId('usd-figure-amount').fill('2190.00');
		await page.getByTestId('usd-figure-source').fill('Bank rate');
		await page.getByTestId('usd-figure-as-of').fill('2026-07-01');
		await page.getByTestId('usd-figure-submit').click();

		await expect(page.getByTestId('usd-figure-error')).toContainText('the server refused');
		await expect(page.getByTestId('usd-figure-source')).toHaveValue('Bank rate');
	});

	test('a coded refusal is localized in the dialog', async ({ page }) => {
		await mockHistory(page, () => payment());
		await page.route(`**/api/payments/${PAYMENT_ID}/usd-reported-amount`, (r) =>
			r.fulfill({
				status: 409,
				contentType: 'application/json',
				body: JSON.stringify({
					detail: {
						code: 'payment_usd_figure_established',
						message: 'server English',
						params: { basis: 'source_amount' }
					}
				})
			})
		);

		await openHistory(page);
		await usdAction(page).click();
		await page.getByTestId('usd-figure-amount').fill('2190.00');
		await page.getByTestId('usd-figure-source').fill('Bank rate');
		await page.getByTestId('usd-figure-as-of').fill('2026-07-01');
		await page.getByTestId('usd-figure-submit').click();

		const error = page.getByTestId('usd-figure-error');
		await expect(error).toContainText('the amount debited when it was sent');
		await expect(error).not.toContainText('server English');
	});

	test('a figure far from the known rate is asked about, and saved only once confirmed', async ({
		page
	}) => {
		let row = payment();
		await mockHistory(page, () => row);
		const sent: Record<string, unknown>[] = [];
		await page.route(`**/api/payments/${PAYMENT_ID}/usd-reported-amount`, async (route) => {
			const body = route.request().postDataJSON() as Record<string, unknown>;
			sent.push(body);
			if (body.acknowledge_implausible !== true) {
				await route.fulfill({
					status: 409,
					contentType: 'application/json',
					body: JSON.stringify({
						detail: {
							code: 'payment_usd_figure_implausible',
							message: 'server English',
							params: { expected_amount: '2190.00', rate: '0.73', rate_as_of: '2026-07-01' }
						}
					})
				});
				return;
			}
			row = payment({ ...RECORDED, usd_reported_amount: body.usd_amount });
			await route.fulfill({
				status: 200,
				contentType: 'application/json',
				body: JSON.stringify(row)
			});
		});

		await openHistory(page);
		await usdAction(page).click();
		const amount = page.getByTestId('usd-figure-amount');
		const save = page.getByTestId('usd-figure-submit');
		const error = page.getByTestId('usd-figure-error');
		await amount.fill('21900.00');
		await page.getByTestId('usd-figure-source').fill('Bank rate');
		await page.getByTestId('usd-figure-as-of').fill('2026-07-01');
		await save.click();

		// The question, in place, with focus back on the button that answers it.
		await expect(error).toContainText('$2,190.00');
		await expect(error).toHaveRole('alert');
		await expect(save).toHaveText('Save $21,900.00 anyway');
		await expect(save).toBeFocused();
		await expect(save).toHaveAccessibleDescription(/\$2,190\.00/);

		// Editing withdraws it: the new figure is checked like any other.
		await amount.fill('22000.00');
		await expect(error).toHaveCount(0);
		await expect(save).toHaveText('Record figure');
		await save.click();
		await expect(save).toHaveText('Save $22,000.00 anyway');
		await save.click();

		await expect(page.getByTestId('payment-usd-figure')).toContainText('$22,000.00');
		expect(sent.map((b) => [b.usd_amount, b.acknowledge_implausible])).toEqual([
			['21900.00', undefined],
			['22000.00', undefined],
			['22000.00', true]
		]);
	});

	test('an edit made while the figure is being checked is never confirmed', async ({ page }) => {
		await mockHistory(page, () => payment());
		const sent: Record<string, unknown>[] = [];
		let answer = () => {};
		const held = new Promise<void>((resolve) => (answer = resolve));
		await page.route(`**/api/payments/${PAYMENT_ID}/usd-reported-amount`, async (route) => {
			sent.push(route.request().postDataJSON() as Record<string, unknown>);
			await held;
			await route.fulfill({
				status: 409,
				contentType: 'application/json',
				body: JSON.stringify({
					detail: {
						code: 'payment_usd_figure_implausible',
						message: 'server English',
						params: { expected_amount: '2190.00', rate: '0.73', rate_as_of: '2026-07-01' }
					}
				})
			});
		});

		await openHistory(page);
		await usdAction(page).click();
		const amount = page.getByTestId('usd-figure-amount');
		const save = page.getByTestId('usd-figure-submit');
		await amount.fill('21900.00');
		await page.getByTestId('usd-figure-source').fill('Bank rate');
		await page.getByTestId('usd-figure-as-of').fill('2026-07-01');
		await save.click();
		await expect.poll(() => sent.length).toBe(1);
		await expect(save).toBeDisabled();
		await amount.fill('22000.00');
		answer();

		// The answer was about 21,900: nothing offers to confirm 22,000.
		await expect(page.getByTestId('usd-figure-error')).toContainText('Not saved');
		await expect(save).toHaveText('Record figure');
		await save.click();
		await expect(save).toHaveText('Save $22,000.00 anyway');
		expect(sent.map((b) => [b.usd_amount, b.acknowledge_implausible])).toEqual([
			['21900.00', undefined],
			['22000.00', undefined]
		]);
	});

	test('a payment in US dollars is not offered the action', async ({
		page
	}) => {
		await mockHistory(page, () =>
			payment({
				currency: 'USD',
				usd_figure_refusal: {
					code: 'payment_usd_figure_established',
					message: 'This payment was made in US dollars, so its own amount is the figure.',
					params: { basis: 'invoice_currency' }
				}
			})
		);
		await openHistory(page);
		await expect(page.getByRole('button', { name: 'Remittance' })).toBeVisible();
		await expect(usdAction(page)).toHaveCount(0);
	});

	test('a role without payment.record_external is not offered the action', async ({
		page,
		tenantClerk
	}) => {
		await signInAndWait(page, tenantClerk);
		await mockHistory(page, () =>
			payment({
				usd_figure_refusal: {
					code: 'role_not_permitted',
					message: 'Your role does not permit this action.'
				}
			})
		);
		await openHistory(page);
		await expect(page.getByText('E2E-USD-001').first()).toBeVisible();
		await expect(usdAction(page)).toHaveCount(0);
	});
});
