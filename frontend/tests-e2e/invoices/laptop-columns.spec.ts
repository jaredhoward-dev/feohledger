import { expect, test } from '../fixtures/helpers';

/**
 * The invoices table at a common laptop width (production sandbox findings
 * F15 / F16). The table keeps every column and scrolls inside its region past
 * its 1380px floor (decisions §590); what changed is which columns that scroll
 * hides, and where the "no match" message sits.
 *
 * - F15: Status and Assigned to were the 8th and 9th columns, so at 1280-1440px
 *   they were the ones scrolled out of sight. They now follow the due date.
 * - F16: the empty-filter message was centred across the full table width,
 *   off-screen to the right of the region, and the table looked broken. It is
 *   pinned to the visible region now (`ui/DataTable.svelte`).
 */
test.describe('/invoices at a laptop width', () => {
	// The region is the window less the expanded sidebar and the gutters
	// (~276px): ~1004px at 1280, ~1090px at 1366. Status ends ~886px into the
	// table and Assigned to ~1026px, so at 1280 Status is whole and Assigned
	// to mostly in view; from 1366 both are whole.
	for (const [width, whole] of [
		[1280, ['Status']],
		[1366, ['Status', 'Assigned To']]
	] as const) {
		test(`at ${width}px, ${whole.join(' and ')} need no sideways scroll`, async ({ page }) => {
			await page.setViewportSize({ width, height: 800 });
			await page.goto('/invoices');
			await expect(page.locator('table tbody tr').first()).toBeVisible();
			const region = page.locator('.inv-table .grid-container');
			expect(await region.evaluate((el) => el.scrollLeft)).toBe(0);

			for (const name of whole) {
				const header = page.locator('.inv-table thead th').filter({ hasText: name });
				await expect(header).toBeInViewport({ ratio: 1 });
			}
			await expect(
				page.locator('.inv-table thead th').filter({ hasText: 'Assigned To' })
			).toBeInViewport({ ratio: 0.75 });
		});
	}

	test('a search that matches nothing says so where the reader can see it', async ({ page }) => {
		await page.setViewportSize({ width: 1280, height: 800 });
		await page.goto('/invoices?search=zzqx-nomatch-e2e');
		const message = page.getByTestId('table-empty');
		await expect(message).toHaveText('No invoices match your filters.');
		await expect(message.locator('.empty-message')).toBeInViewport({ ratio: 1 });
	});
});
