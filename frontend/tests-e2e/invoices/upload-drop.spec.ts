import { expect, test } from '../fixtures/helpers';

/**
 * /invoices — drag-and-drop upload. Files dragged over the page raise a drop
 * zone; a drop goes through the Upload button's own path (`uploadFiles`): the
 * same `POST /api/invoices/upload`, the same `INVOICE_FILE_ACCEPT` type list
 * (a type the picker would not offer is refused before it is sent) and the
 * same grouped failure toasts.
 *
 * The upload is stubbed, as in `upload-localization.spec.ts`: the code under
 * test is the drop path, and stubbing keeps a real extraction out of the tenant.
 */

async function dragFiles(
	page: import('@playwright/test').Page,
	type: 'dragenter' | 'drop',
	files: { name: string; type: string }[]
) {
	const transfer = await page.evaluateHandle((specs) => {
		const dt = new DataTransfer();
		for (const spec of specs) dt.items.add(new File(['%PDF-1.4'], spec.name, { type: spec.type }));
		return dt;
	}, files);
	await page.dispatchEvent('body', type, { dataTransfer: transfer });
}

test.describe('/invoices drag-and-drop upload', () => {
	test('a drop uploads the invoice files and refuses a type the picker would not offer', async ({
		page
	}) => {
		const uploaded: string[] = [];
		await page.route('**/api/invoices/upload', async (route) => {
			const body = (route.request().postDataBuffer() ?? Buffer.alloc(0)).toString('latin1');
			uploaded.push(body.match(/filename="([^"]+)"/)?.[1] ?? '?');
			return route.fulfill({
				status: 200,
				contentType: 'application/json',
				body: JSON.stringify({ id: '00000000-0000-0000-0000-000000000797', status: 'ready_for_review' })
			});
		});
		await page.goto('/invoices');
		await expect(page.locator('button.btn-upload')).toBeEnabled();

		const files = [
			{ name: 'drop.pdf', type: 'application/pdf' },
			{ name: 'photo.gif', type: 'image/gif' }
		];
		await dragFiles(page, 'dragenter', files);
		const zone = page.getByTestId('invoice-drop-zone');
		await expect(zone).toBeVisible();
		await expect(zone).toContainText('Drop invoice files to upload');

		await dragFiles(page, 'drop', files);
		await expect(zone).toHaveCount(0);
		await expect.poll(() => uploaded).toEqual(['drop.pdf']);

		const toasts = page.locator('.toast-text');
		await expect(toasts.filter({ hasText: 'photo.gif' })).toContainText(
			"this file type can't be uploaded as an invoice"
		);
		await expect(toasts.filter({ hasText: 'Uploaded 1 of 2 invoices (1 failed)' })).toBeVisible();
	});
});
