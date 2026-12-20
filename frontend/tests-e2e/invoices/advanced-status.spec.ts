import { expect, test } from '../fixtures/helpers';

/**
 * Advanced Search status filter ↔ inline chips share ONE selection.
 *
 * The inline chip row shows a quick, high-traffic subset (New / Extracting /
 * Ready for Review / Rejected / Approved / Failed). The Advanced Search modal offers the FULL
 * status set. Selecting a status that's only in the modal must (a) filter
 * the table and (b) surface as an active inline chip — and the two controls
 * must never clobber each other's selection (the old `buildParams` bug, where
 * the modal's `status=` silently overwrote the chip's).
 *
 * Seed (`seed_tenant`) gives every e2e tenant invoices in new, pending,
 * ready_for_review, approved, posted_in_erp — so `Posted in accounting system` is a real
 * modal-only status with rows behind it.
 */

test.describe('/invoices advanced status filter', () => {
	test.beforeEach(async ({ page }) => {
		await page.goto('/invoices');
	});

	test('the clerk queues are quick chips; the ERP and payment stages are not', async ({ page }) => {
		// Anchor on a chip that MUST be there first. The absence check below is
		// satisfied by an empty page — asserting it before the chip row has
		// rendered would pass for the wrong reason.
		await expect(page.locator('.filter-chip', { hasText: /^New\s/ })).toBeVisible();
		// Extracting is what a clerk waits on after an upload, and Rejected is
		// their rework queue (the seed tenant runs an approval step).
		await expect(page.locator('.filter-chip', { hasText: /^Extracting\s/ })).toBeVisible();
		await expect(page.locator('.filter-chip', { hasText: /^Rejected\s/ })).toBeVisible();
		// Posted in accounting system lives in the modal, not inline — even though the seed has
		// invoices in that state.
		await expect(page.locator('.filter-chip', { hasText: /^Posted in accounting system/ })).toHaveCount(0);
	});

	test('a modal-only status filters the table and surfaces as an active chip', async ({ page }) => {
		await page.locator('.advanced-btn').click();
		const modal = page.getByRole('dialog', { name: 'Advanced search' });
		await expect(modal).toBeVisible();

		const filtered = page.waitForResponse(
			(res) => res.url().includes('/api/invoices') && res.url().includes('status=posted_in_erp')
		);
		await modal.locator('.status-chip', { hasText: /^Posted in accounting system$/ }).click();
		await modal.locator('.btn-apply').click();
		await filtered;

		// Surfaces as an active inline chip — an active filter is never invisible.
		const chip = page.locator('.filter-chip', { hasText: /^Posted in accounting system/ });
		await expect(chip).toBeVisible();
		await expect(chip).toHaveClass(/active/);

		// Table narrowed to posted_in_erp (status badge is fifth-to-last column —
		// Assigned To, Description, PO # and Actions follow it).
		const badges = await page.locator('table tbody tr td:nth-last-child(5)').allTextContents();
		expect(badges.length).toBeGreaterThan(0);
		expect(badges.every((b) => b.toLowerCase().includes('posted'))).toBe(true);
	});

	test('inline chip selection is reflected in the modal (shared state, no clobber)', async ({
		page,
	}) => {
		// Pick Approved on an inline chip.
		const filtered = page.waitForResponse(
			(res) => res.url().includes('/api/invoices') && res.url().includes('status=approved')
		);
		await page.locator('.filter-chip', { hasText: /^Approved\s/ }).click();
		await filtered;

		// Open the modal — Approved must already read as selected there (the open
		// handler seeds the modal from the live selection), proving one source of
		// truth rather than two filters that fight.
		await page.locator('.advanced-btn').click();
		const modal = page.getByRole('dialog', { name: 'Advanced search' });
		await expect(modal.locator('.status-chip.selected', { hasText: /^Approved$/ })).toBeVisible();
	});
});

/**
 * Advanced search takes a currency beside the amount range (decisions §855).
 *
 * The range is in that currency: both bounds step at its places (0.001 for
 * KWD, so a fils bound passes the browser's own step check), the list and the
 * counts narrow to it, and it counts on the filters-set badge. A partial code
 * blocks Apply through the field's own validity; a blank field is every
 * currency and sends nothing.
 *
 * Every assertion waits on the request itself or on DOM state: the seed has no
 * KWD invoices, so the rows say nothing, and the params are the contract.
 */
test.describe('/invoices advanced search currency', () => {
	const isList = (url: URL) => url.pathname.endsWith('/api/invoices');
	const isCounts = (url: URL) => url.pathname.endsWith('/api/invoices/counts');

	/** The first `/api/invoices` (or `/counts`) response whose query passes `match`. */
	function waitForInvoices(
		page: import('@playwright/test').Page,
		which: (url: URL) => boolean,
		match: (params: URLSearchParams) => boolean
	) {
		return page.waitForResponse((res) => {
			const url = new URL(res.url());
			return which(url) && match(url.searchParams);
		});
	}

	const kwdRange = (p: URLSearchParams) =>
		p.get('currency') === 'KWD' && p.get('amount_min') === '1.005';

	test.beforeEach(async ({ page }) => {
		await page.goto('/invoices');
		await expect(page.locator('.advanced-btn')).toBeVisible();
	});

	test('a KWD range steps at fils and is sent with the currency to the list and the counts', async ({
		page,
	}) => {
		await page.locator('.advanced-btn').click();
		const modal = page.getByRole('dialog', { name: 'Advanced search' });
		await expect(modal).toBeVisible();

		const min = modal.getByTestId('advanced-amount-min');
		const max = modal.getByTestId('advanced-amount-max');
		// No currency yet: the bounds step at two places.
		await expect(min).toHaveAttribute('step', '0.01');
		await expect(max).toHaveAttribute('step', '0.01');

		await modal.getByTestId('advanced-currency').fill('KWD');
		await expect(min).toHaveAttribute('step', '0.001');
		await expect(max).toHaveAttribute('step', '0.001');

		await min.fill('1.005');
		await max.fill('2.250');
		// A fils bound is valid at the KWD step (at 0.01 the browser would refuse it).
		expect(await min.evaluate((el: HTMLInputElement) => el.validity.valid)).toBe(true);

		const list = waitForInvoices(page, isList, kwdRange);
		const counts = waitForInvoices(page, isCounts, kwdRange);
		await modal.locator('.btn-apply').click();

		for (const res of [await list, await counts]) {
			const params = new URL(res.url()).searchParams;
			expect(params.get('currency')).toBe('KWD');
			expect(params.get('amount_min')).toBe('1.005');
			// The bound field is a number input, so the text is the number's own
			// form ("2.25"); the value is what the range means.
			expect(Number(params.get('amount_max'))).toBe(2.25);
			expect(res.ok()).toBe(true);
		}
		await expect(modal).toBeHidden();

		// Currency, minimum, maximum: three fields set.
		await expect(page.getByTestId('advanced-filters-set')).toHaveText('3 filters set');
		await expect(page.locator('.advanced-btn')).toHaveAttribute(
			'aria-describedby',
			'advanced-filters-set'
		);
	});

	test('a partial currency code blocks Apply and sends nothing', async ({ page }) => {
		const sentCurrencies: string[] = [];
		page.on('request', (req) => {
			const url = new URL(req.url());
			if (!isList(url) && !isCounts(url)) return;
			const code = url.searchParams.get('currency');
			if (code !== null) sentCurrencies.push(code);
		});

		await page.locator('.advanced-btn').click();
		const modal = page.getByRole('dialog', { name: 'Advanced search' });
		const currency = modal.getByTestId('advanced-currency');
		await currency.fill('KW');
		await modal.locator('.btn-apply').click();

		// The field's own validity refused the submit: the modal is still open,
		// the reason is in words beside the field, and no badge appeared.
		await expect(modal).toBeVisible();
		expect(await currency.evaluate((el: HTMLInputElement) => el.validity.valid)).toBe(false);
		await expect(currency).toHaveAttribute('aria-invalid', 'true');
		await expect(modal.getByTestId('advanced-currency-error')).toBeVisible();
		await expect(page.getByTestId('advanced-filters-set')).toHaveCount(0);
		expect(sentCurrencies).toEqual([]);

		// Completing the code applies, and the only currency ever sent is KWD.
		const list = waitForInvoices(page, isList, (p) => p.get('currency') === 'KWD');
		await currency.fill('KWD');
		await expect(modal.getByTestId('advanced-currency-error')).toHaveCount(0);
		await modal.locator('.btn-apply').click();
		await list;
		await expect(modal).toBeHidden();
		expect(sentCurrencies.length).toBeGreaterThan(0);
		expect(sentCurrencies.every((c) => c === 'KWD')).toBe(true);
	});

	test('clearing the currency sends no currency and keeps the range', async ({ page }) => {
		await page.locator('.advanced-btn').click();
		let modal = page.getByRole('dialog', { name: 'Advanced search' });
		await modal.getByTestId('advanced-currency').fill('KWD');
		// 1.25, not a fils bound: valid at both steps, so the range survives the
		// currency being cleared (a fils bound would then fail the 0.01 step and
		// block Apply until it is re-entered).
		await modal.getByTestId('advanced-amount-min').fill('1.25');
		const narrowed = waitForInvoices(
			page,
			isList,
			(p) => p.get('currency') === 'KWD' && p.get('amount_min') === '1.25'
		);
		await modal.locator('.btn-apply').click();
		await narrowed;
		await expect(page.getByTestId('advanced-filters-set')).toHaveText('2 filters set');

		// Reopen: the modal is seeded with the applied currency.
		await page.locator('.advanced-btn').click();
		modal = page.getByRole('dialog', { name: 'Advanced search' });
		const currency = modal.getByTestId('advanced-currency');
		await expect(currency).toHaveValue('KWD');

		await currency.fill('');
		// Blank is every currency: valid, and the bounds fall back to two places.
		await expect(modal.getByTestId('advanced-currency-error')).toHaveCount(0);
		await expect(modal.getByTestId('advanced-amount-min')).toHaveAttribute('step', '0.01');

		const unscoped = (p: URLSearchParams) => !p.has('currency') && p.get('amount_min') === '1.25';
		const list = waitForInvoices(page, isList, unscoped);
		const counts = waitForInvoices(page, isCounts, unscoped);
		await modal.locator('.btn-apply').click();
		for (const res of [await list, await counts]) {
			expect(new URL(res.url()).searchParams.has('currency')).toBe(false);
			expect(res.ok()).toBe(true);
		}
		await expect(page.getByTestId('advanced-filters-set')).toHaveText('1 filter set');
	});
});
