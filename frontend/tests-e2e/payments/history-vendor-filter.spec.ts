import { expect, selectVendorInPicker, test } from '../fixtures/helpers';

/**
 * /payments, History tab: the vendor control (`?vendor_id=`, decisions §915).
 * The list and the chip counts are asked for the same vendor, the address
 * keeps it, a link that carries only the id names the vendor, and clearing it
 * asks for every payment again. That both routes apply the filter is the
 * backend's test (`tests/test_payment_counts.py`).
 */

const VENDOR = { id: '66666666-6666-4666-8666-666666666666', name: 'E2E Maple Vendor', code: null };

type Page = import('@playwright/test').Page;

async function mockHistory(page: Page) {
	const lists: URL[] = [];
	const counts: URL[] = [];
	await page.route(/\/api\/payments\?/, (r) => {
		lists.push(new URL(r.request().url()));
		return r.fulfill({ json: { items: [], total: 0, page: 1, page_size: 20 } });
	});
	await page.route('**/api/payments/counts**', (r) => {
		counts.push(new URL(r.request().url()));
		return r.fulfill({ json: { total: 0, by_status: {} } });
	});
	await page.route(/\/api\/vendors\?/, (r) =>
		r.fulfill({ json: { items: [VENDOR], total: 1, page: 1, page_size: 25 } })
	);
	const vendorOf = (seen: URL[]) => seen.at(-1)?.searchParams.get('vendor_id');
	return { list: () => vendorOf(lists), counts: () => vendorOf(counts) };
}

test.describe('/payments: the History vendor filter', () => {
	test('choosing a vendor narrows the list and the counts; clearing restores both', async ({
		page
	}) => {
		const last = await mockHistory(page);
		await page.goto('/payments?tab=history');
		const picker = page.getByRole('combobox', { name: 'Filter by vendor' });
		await selectVendorInPicker(picker, VENDOR.name);

		await expect(page).toHaveURL(new RegExp(`vendor_id=${VENDOR.id}`));
		await expect.poll(last.list).toBe(VENDOR.id);
		await expect.poll(last.counts).toBe(VENDOR.id);
		await expect(page.getByText('No payments match your filters.')).toBeVisible();

		// The choice survives leaving the tab, and the address drops it there.
		await page.getByRole('tab', { name: 'Runs' }).click();
		await expect(page).not.toHaveURL(/vendor_id/);
		await page.getByRole('tab', { name: 'History' }).click();
		await expect(picker).toHaveValue(VENDOR.name);

		await page
			.getByTestId('history-vendor-filter-field')
			.getByRole('button', { name: /clear/i })
			.click();
		await expect(page).not.toHaveURL(/vendor_id/);
		await expect.poll(last.list).toBeNull();
		await expect.poll(last.counts).toBeNull();
	});

	test('a link that carries the id opens History filtered, with the vendor named', async ({
		page
	}) => {
		const last = await mockHistory(page);
		await page.goto(`/payments?tab=history&vendor_id=${VENDOR.id}`);
		await expect(page.getByRole('combobox', { name: 'Filter by vendor' })).toHaveValue(VENDOR.name);
		await expect.poll(last.list).toBe(VENDOR.id);
		await expect.poll(last.counts).toBe(VENDOR.id);
	});
});
