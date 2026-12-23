import { expect, test } from '../fixtures/helpers';

/**
 * /tax: what changed after a year's 1099s were filed (decisions §905).
 *
 * The report response is patched on its way in, as `box-allocation.spec.ts`
 * does: a filed batch would be shared with `vendor-actions.spec.ts`. Which
 * filing gives which mark is `backend/tests/test_tax_1099_filed_state.py`'s to
 * prove; what is under test is the page's reading of the marks.
 */

type Json = Record<string, unknown>;

async function loadWithMarks(page: import('@playwright/test').Page, marks: Json, summary: Json) {
	let marked = '';
	await page.route('**/api/tax/1099-report**', async (route) => {
		const response = await route.fetch();
		const body = (await response.json()) as { rows: Json[] } & Json;
		body.rows = body.rows.map((row, i) => ({
			...row,
			changed_since_filing: i === 0 && marks.changed_since_filing === true,
			forms_owed_after_filing: i === 0 ? marks.forms_owed_after_filing : [],
			filed_amount_differences: i === 0 ? marks.filed_amount_differences : []
		}));
		marked = String(body.rows[0].vendor_name);
		await route.fulfill({ response, json: { ...body, ...summary } });
	});
	await page.goto('/tax');
	await expect(page.locator('tbody tr').first()).toContainText(marked);
}

test.describe('/tax: changes after the year was filed', () => {
	test('says per form what was filed and what it is now, and narrows to those vendors', async ({
		page
	}) => {
		await loadWithMarks(
			page,
			{
				changed_since_filing: true,
				forms_owed_after_filing: ['1099-MISC'],
				filed_amount_differences: [
					{ form_type: '1099-NEC', filed_amount: '2100.00', current_amount: '5000.00' }
				]
			},
			{
				filing_in_force: true,
				vendor_count_changed_since_filing: 1,
				vendor_count_form_owed_after_filing: 1,
				vendor_count_filed_amount_differs: 1
			}
		);

		const marks = page.getByTestId('tax-row-filed-marks');
		await expect(marks).toHaveCount(1);
		await expect(marks).toContainText('Form owed');
		await expect(marks).toContainText('1099-MISC: not filed');
		await expect(marks).toContainText('Filed amount differs');
		await expect(marks).toContainText('1099-NEC: filed $2,100.00, now $5,000.00');
		await expect(page.getByTestId('tax-changed-since-filing')).toContainText(
			`1 vendor has changed since ${new Date().getFullYear()} 1099s were filed`
		);

		const chip = page.locator('.filter-chip', { hasText: 'Changed since filing' });
		await expect(chip).toContainText('1');
		await chip.click();
		await expect(page.locator('tbody tr')).toHaveCount(1);
		await expect(page).toHaveURL(/filter=changed_since_filing/);
	});

	test('a filing that kept no amount is neither marked nor called unchanged', async ({ page }) => {
		// The backend's answer for such a filing: in force, and nothing to compare.
		await loadWithMarks(
			page,
			{ changed_since_filing: false, forms_owed_after_filing: [], filed_amount_differences: [] },
			{
				filing_in_force: true,
				vendor_count_changed_since_filing: 0,
				vendor_count_form_owed_after_filing: 0,
				vendor_count_filed_amount_differs: 0
			}
		);
		await expect(page.getByTestId('tax-row-filed-marks')).toHaveCount(0);
		await expect(page.getByTestId('tax-changed-since-filing')).toHaveCount(0);

		// The chip counts marks only, and its empty table claims nothing more.
		const chip = page.locator('.filter-chip', { hasText: 'Changed since filing' });
		await expect(chip).toContainText('0');
		await chip.click();
		await expect(page.getByText('No vendors match this filter.')).toBeVisible();
	});

	test('changing a vendor in Manage reads the marks again', async ({ page }) => {
		let saved = false;
		await page.route('**/api/tax/1099-report**', async (route) => {
			const response = await route.fetch();
			const body = (await response.json()) as { rows: Json[] } & Json;
			body.rows = body.rows.map((row, i) => ({
				...row,
				changed_since_filing: i === 0 && saved,
				forms_owed_after_filing: i === 0 && saved ? ['1099-NEC'] : [],
				filed_amount_differences: []
			}));
			const count = saved ? 1 : 0;
			await route.fulfill({
				response,
				json: {
					...body,
					filing_in_force: true,
					vendor_count_changed_since_filing: count,
					vendor_count_form_owed_after_filing: count,
					vendor_count_filed_amount_differs: 0
				}
			});
		});
		// Stubbed: an eligible vendor would join `vendor-actions.spec.ts`'s batch.
		await page.route('**/api/tax/vendors/*/w9', async (route) => {
			saved = true;
			await route.fulfill({
				json: {
					vendor_id: new URL(route.request().url()).pathname.split('/')[4],
					tax_id: null,
					tax_classification: null,
					is_1099_eligible: true,
					w9_received_date: null,
					w9_on_file: false,
					tin_verified_at: null
				}
			});
		});

		await page.goto('/tax');
		const row = page.locator('tbody tr').first();
		await row.getByRole('button', { name: 'Manage' }).click();
		const manage = page.getByRole('dialog');
		await manage.getByRole('checkbox').check();
		await manage.getByRole('button', { name: 'Save', exact: true }).click();

		await expect(row.getByTestId('tax-row-filed-marks')).toContainText('1099-NEC: not filed');
		await expect(page.getByTestId('tax-changed-since-filing')).toContainText('Owed a form: 1');
		await expect(page.locator('.filter-chip', { hasText: 'Changed since filing' })).toContainText(
			'1'
		);
	});
});
