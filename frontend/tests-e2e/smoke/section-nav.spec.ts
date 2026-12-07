import { clickSectionTab, expect, sectionTabHrefs, test } from '../fixtures/helpers';

/**
 * Grouped sidebar navigation + the per-page section sub-tab bar.
 *
 * Lower-traffic routes are folded behind group rows (Procurement / Treasury /
 * Insights / Automation / Governance / Settings — see `#lib/nav`). A group row
 * lands on its first child; the page then shows the group's children as a
 * section tab bar that round-trips navigation and tracks the active route. Run
 * as admin (sees every group).
 *
 * The bar folds whatever does not fit into a More menu (`decisions §174`), and
 * Treasury's 8 children overflow the default 1280px viewport — so a "which tabs
 * does this group have" assertion goes through `sectionTabHrefs`, which reads
 * the row AND the menu. Asserting the row alone would only pin what fits.
 */
test.describe('grouped sidebar navigation', () => {
	test('admin sidebar shows the expected top-level entries', async ({ page }) => {
		await page.goto('/');
		await expect(page.locator('aside.sidebar')).toBeVisible();
		const labels = await page
			.locator('nav.nav-main a.nav-item .nav-label')
			.allInnerTexts();
		expect(labels).toEqual([
			'Dashboard',
			'Invoices',
			'Payments',
			'Vendors',
			'Screening',
			// Vendor bank / tax ID / contact-email change-approval queue — the
			// dual-control BEC gate's only UI. admin | ap_manager, mirroring the
			// backend list gate.
			'Vendor Changes',
			'Exceptions',
			// 1099 / W-9 tracking is its own row, not an Insights child, so a
			// bookkeeper chasing W-9s finds it (sandbox finding F13, decisions §701).
			'1099 Reporting',
			'Procurement',
			// "Treasury", not "Billing" (decisions §314): it holds the payables
			// money tools, and our own subscription moved to Settings.
			'Treasury',
			'Insights',
			'Automation',
			'Governance',
			'Settings'
		]);
	});

	test('a group row lands on its first child and shows the section tabs', async ({ page }) => {
		await page.goto('/');
		await page.locator('aside.sidebar a.nav-item', { hasText: 'Treasury' }).click();

		// Treasury → Bank Reconciliation (first child): the page its name
		// promises, not Contracts (sandbox finding F18, decisions §702).
		await expect(page).toHaveURL(/\/bank-reconciliation$/);
		// Row + More menu, in nav order — all eight are offered whether or not
		// they fit (Treasury is the widest group and does not, at 1280px).
		expect(await sectionTabHrefs(page)).toEqual([
			'/bank-reconciliation',
			'/positive-pay',
			'/vendor-statements',
			'/credit-memos',
			'/discounts',
			'/recurring',
			'/expenses',
			'/contracts'
		]);
		// The landing tab is the active one.
		await expect(page.locator('.section-tab.active')).toHaveText('Bank Reconciliation');
		// The sidebar group row reflects the active section.
		await expect(page.locator('aside.sidebar a.nav-item.active')).toHaveText('Treasury');
	});

	test('our own subscription is a Settings tab beside Organization', async ({ page }) => {
		await page.goto('/billing');
		await expect(page.locator('aside.sidebar a.nav-item.active')).toHaveText('Settings');
		const tabs = await sectionTabHrefs(page);
		expect(tabs.slice(0, 2)).toEqual(['/organization', '/billing']);
	});

	test('section tabs navigate and the active tab + group follow the route', async ({ page }) => {
		await page.goto('/contracts');
		await clickSectionTab(page, 'Discounts');

		await expect(page).toHaveURL(/\/discounts$/);
		await expect(page.locator('.section-tab.active')).toHaveText('Discounts');
		// Still inside the Treasury group → sidebar Treasury row stays active.
		await expect(page.locator('aside.sidebar a.nav-item.active')).toHaveText('Treasury');
	});

	test('deep-linking straight to a group child restores the right active tab', async ({ page }) => {
		await page.goto('/catalogs');
		await expect(page.locator('aside.sidebar')).toBeVisible();
		await expect(page.locator('.section-tab.active')).toHaveText('Catalogs');
		await expect(page.locator('aside.sidebar a.nav-item.active')).toHaveText('Procurement');
	});

	test('top-level routes render no section tab bar', async ({ page }) => {
		await page.goto('/invoices');
		await expect(page.locator('aside.sidebar')).toBeVisible();
		await expect(page.locator('.section-tabs')).toHaveCount(0);
	});
});
