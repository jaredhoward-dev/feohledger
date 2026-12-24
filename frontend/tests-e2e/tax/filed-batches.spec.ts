import { expect, test } from '../fixtures/helpers';

/**
 * /tax: a filed batch's status, and asking the partner about a pending one
 * (decisions §914).
 *
 * The report and the check are answered here, as `filed-marks.spec.ts` does: a
 * filed batch would be shared with `vendor-actions.spec.ts`. What moves a
 * filing is `backend/tests/test_tax_1099_filing_status.py`'s to prove; what is
 * under test is the page.
 */

const REJECTED = {
	filing_id: '00000000-0000-4000-8000-000000000001',
	year: new Date().getFullYear(),
	form_type: '1099-NEC',
	provider: 'mock',
	status: 'rejected',
	confirmation_number: null as string | null,
	submitted_count: 2,
	accepted_count: 0,
	rejected_count: 2,
	submitted_at: '2026-01-20T12:00:00+00:00',
	attempt: 1,
	replaces_filing_id: null as string | null,
	replaces_submitted_at: null as string | null
};
const PENDING = {
	...REJECTED,
	filing_id: '00000000-0000-4000-8000-000000000002',
	status: 'pending',
	confirmation_number: 'PARTNER-42',
	rejected_count: 0,
	submitted_at: '2026-01-25T12:00:00+00:00',
	attempt: 2,
	replaces_filing_id: REJECTED.filing_id,
	replaces_submitted_at: REJECTED.submitted_at
};
const ACCEPTED = { ...PENDING, status: 'accepted', accepted_count: 2 };

test.describe('/tax: filed batches', () => {
	test('a pending batch is checked with the partner, and its answer replaces the pending one', async ({
		page
	}) => {
		let current = PENDING;
		const answers: ('none' | 'down' | 'final')[] = ['none', 'down', 'final'];
		await page.route('**/api/tax/1099-report**', async (route) => {
			const response = await route.fetch();
			const body = await response.json();
			await route.fulfill({ response, json: { ...body, filings: [REJECTED, current] } });
		});
		await page.route('**/api/tax/1099/filings/*/check-status', async (route) => {
			expect(route.request().method()).toBe('POST');
			expect(route.request().url()).toContain(PENDING.filing_id);
			const answer = answers.shift();
			if (answer === 'down') {
				await route.fulfill({
					status: 502,
					json: {
						detail: { code: 'tax_1099_status_unavailable', message: 'server text', params: {} }
					}
				});
				return;
			}
			if (answer === 'final') current = ACCEPTED;
			await route.fulfill({ json: { ...current, changed: answer === 'final' } });
		});

		await page.goto('/tax');
		const batches = page.getByTestId('tax-filing');
		await expect(batches).toHaveCount(2);
		await expect(batches.nth(0)).toContainText('Rejected');
		await expect(batches.nth(0).getByRole('button')).toHaveCount(0);
		const resent = batches.nth(1);
		await expect(resent).toContainText('Awaiting answer');
		await expect(resent).toContainText('PARTNER-42');
		await expect(resent).toContainText('which the filing partner rejected');
		await expect(page.getByTestId('tax-filings-awaiting')).toContainText('1 filed batch is waiting');

		const check = resent.getByRole('button', { name: /^Check status: 1099-NEC batch/ });
		await check.click();
		await expect(
			page.getByText('The filing partner has not given a final answer yet.')
		).toBeVisible();
		await expect(resent).toContainText('Awaiting answer');

		await check.click();
		await expect(resent.getByRole('alert')).toContainText('could not be reached');

		await check.click();
		await expect(resent).toContainText('2 of 2 forms accepted, 0 rejected');
		await expect(check).toHaveCount(0);
		await expect(resent.getByRole('alert')).toHaveCount(0);
		await expect(page.getByTestId('tax-filings-awaiting')).toHaveCount(0);
		await expect(page.getByRole('heading', { name: 'Filed batches' })).toBeFocused();
	});

	test('the pointer to payments without a dollar figure says its list is not one year', async ({
		page
	}) => {
		await page.route('**/api/tax/1099-report**', async (route) => {
			const response = await route.fetch();
			const body = await response.json();
			await route.fulfill({ response, json: { ...body, unconverted_payment_count: 1 } });
		});
		await page.goto('/tax');
		await expect(page.getByTestId('tax-unconverted-how')).toContainText(
			`That list covers every tax year, not only ${new Date().getFullYear()}`
		);
	});
});
