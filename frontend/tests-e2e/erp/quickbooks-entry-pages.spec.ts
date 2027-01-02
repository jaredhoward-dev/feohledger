import type { Page } from '@playwright/test';

import {
	API_BASE,
	NO_TENANT_BASE,
	authedTenantHeaders,
	currentTenantSlug,
	expect,
	signInAndWait,
	tenantBase,
	test
} from '../fixtures/helpers';
import { SERVICES, skipUnlessReachable } from '../fixtures/services';
import { expectNoA11yViolations, narrowTo320 } from '../a11y/axe-helper';
import { FAKE_ERP_BASE } from './helpers';

/**
 * The two URLs registered with Intuit for the production QuickBooks Online app
 * (decisions §692, backend/docs/erp-integration.md § QuickBooks production app
 * assessment):
 *
 *   - Disconnect URL  `/erp/quickbooks/disconnected` — static, signed-out, on
 *     the apex or any workspace host; Intuit may append `?realmId=`, which the
 *     page drops unread and never sends anywhere.
 *   - Connect/Reconnect URL  `/erp/quickbooks/connect` — on the apex, find your
 *     workspace (carried as `?next=`); on a workspace host, sign in, then the
 *     ERP settings with the reconnect intent, which tests a connection the
 *     server still calls live (a consent removed inside QuickBooks fails it and
 *     flips the panel to Reconnect) or puts focus on Connect. The link itself
 *     never starts a connect.
 *
 * The first two groups need nothing but the app; the last needs fake-erp's
 * replayed sandbox company (CI's ERP e2e job), and skips without it.
 */

const REALM = '9130350000000001';
const TEMPLATE = 'https://{slug}.feoh.example';

async function stubPublicConfig(page: Page) {
	await page.route(
		(url) => url.pathname === '/api/public-config',
		(route) =>
			route.fulfill({ json: { hcaptcha_sitekey: '', tenant_url_template: TEMPLATE, signup_enabled: true } })
	);
}

/** Every request the page makes whose URL carries the realm id. */
function realmLeaks(page: Page): string[] {
	const leaks: string[] = [];
	page.on('request', (req) => {
		if (req.url().includes(REALM)) leaks.push(req.url());
	});
	return leaks;
}

test.describe('QuickBooks entry pages on the main domain', () => {
	test.use({ storageState: { cookies: [], origins: [] }, baseURL: NO_TENANT_BASE });

	test('the disconnect page explains, offers the reconnect, and drops the realm id unread', async ({
		page
	}) => {
		const leaks = realmLeaks(page);
		await page.goto(`/erp/quickbooks/disconnected?realmId=${REALM}`);

		await expect(
			page.getByRole('heading', { level: 1, name: 'QuickBooks Online is disconnected from FeohLedger' })
		).toBeVisible();
		await expect(page).toHaveURL(/\/erp\/quickbooks\/disconnected$/);
		const body = page.getByTestId('erp-disconnected');
		await expect(body).toContainText('can be deleted');
		// The page cannot know whether this server deletes automatically, so it
		// promises no date (decisions §1040).
		await expect(body).not.toContainText(/\d+ days/);
		await expect(page.getByTestId('erp-disconnected-reconnect')).toHaveAttribute(
			'href',
			'/erp/quickbooks/connect'
		);
		await expect(page.getByRole('link', { name: 'support@feohledger.com' })).toHaveAttribute(
			'href',
			'mailto:support@feohledger.com'
		);
		// Not the marketing page, and no sign-in form.
		await expect(page.locator('.landing')).toHaveCount(0);
		await expect(page.locator('form.login-form')).toHaveCount(0);
		expect(leaks.filter((u) => !u.includes('/erp/quickbooks/disconnected'))).toEqual([]);
		await expectNoA11yViolations(page);
	});

	test('the disconnect page reflows at 320px without sideways scrolling (WCAG 1.4.10)', async ({
		page
	}) => {
		await narrowTo320(page);
		await page.goto('/erp/quickbooks/disconnected');
		await expect(page.getByRole('heading', { level: 1 })).toBeVisible();
		const overflow = await page.evaluate(
			() => document.documentElement.scrollWidth - document.documentElement.clientWidth
		);
		expect(overflow).toBeLessThanOrEqual(1);
	});

	test("the connect entry asks for the workspace and carries itself to that workspace's sign-in", async ({
		page
	}) => {
		await stubPublicConfig(page);
		await page.route('https://acme.feoh.example/**', (route) =>
			route.fulfill({ contentType: 'text/html', body: '<title>acme</title>' })
		);
		await page.goto(`/erp/quickbooks/connect?realmId=${REALM}`);

		await expect(page).toHaveURL(/\/find-workspace\?next=%2Ferp%2Fquickbooks%2Fconnect$/);
		await expect(page.getByTestId('find-workspace-subtitle')).toContainText(
			'To connect QuickBooks Online to FeohLedger'
		);
		await page.getByLabel('Workspace address', { exact: true }).fill('acme');
		await page.getByRole('button', { name: 'Continue' }).click();
		await page.waitForURL('https://acme.feoh.example/login?next=%2Ferp%2Fquickbooks%2Fconnect');
	});

	test('a next that is not a path on the workspace is dropped, not followed', async ({ page }) => {
		await stubPublicConfig(page);
		await page.route('https://acme.feoh.example/**', (route) =>
			route.fulfill({ contentType: 'text/html', body: '<title>acme</title>' })
		);
		await page.goto('/find-workspace?next=https%3A%2F%2Fevil.example%2F');
		await expect(page.getByTestId('find-workspace-subtitle')).toContainText(
			'Each company signs in at its own workspace address'
		);
		await page.getByLabel('Workspace address', { exact: true }).fill('acme');
		await page.getByRole('button', { name: 'Continue' }).click();
		await page.waitForURL('https://acme.feoh.example/login');
	});
});

test.describe('QuickBooks entry pages on a workspace host, signed out', () => {
	test.use({ storageState: { cookies: [], origins: [] } });

	test('the disconnect page renders for a visitor nobody signed in', async ({ page }) => {
		await page.goto('/erp/quickbooks/disconnected');
		await expect(
			page.getByRole('heading', { level: 1, name: 'QuickBooks Online is disconnected from FeohLedger' })
		).toBeVisible();
		await expect(page).toHaveURL(/\/erp\/quickbooks\/disconnected$/);
		await expect(page.locator('form.login-form')).toHaveCount(0);
	});

	test('the connect entry signs the visitor in first, without Intuit’s query', async ({ page }) => {
		await page.goto(`/erp/quickbooks/connect?realmId=${REALM}`);
		await page.waitForURL((url) => url.pathname === '/login');
		expect(new URL(page.url()).search).toBe('?next=%2Ferp%2Fquickbooks%2Fconnect');
		await expect(page.locator('form.login-form')).toBeVisible();
	});
});

/** fake-erp's replayed QuickBooks sandbox company (tools/fake-erp/qbo_sandbox.py). */
const SANDBOX_ADMIN = `${FAKE_ERP_BASE}/qbo/_admin/sandbox`;

async function sandbox(action: string): Promise<void> {
	const resp = await fetch(`${SANDBOX_ADMIN}/${action}`, {
		method: 'POST',
		headers: { 'Content-Type': 'application/json' },
		body: '{}'
	});
	expect(resp.ok, `${action}: ${resp.status}`).toBe(true);
}

/** Connect the tenant to the sandbox company through the real OAuth chain. */
async function connectSandbox(page: Page): Promise<void> {
	const headers = await authedTenantHeaders(page);
	const start = await page.request.get(
		`${API_BASE}/api/organization/erp/oauth/quickbooks_online/authorize`,
		{ headers }
	);
	expect(start.status(), await start.text()).toBe(200);
	const consentUrl = new URL((await start.json()).authorize_url);
	consentUrl.searchParams.set('fake_company', 'sandbox');
	const consent = await page.request.get(consentUrl.toString(), { maxRedirects: 0 });
	expect(consent.status()).toBe(302);
	const landed = await page.request.get(consent.headers()['location'], { maxRedirects: 0 });
	expect(landed.status()).toBe(302);
	expect(new URL(landed.headers()['location']).searchParams.get('erp_error')).toBeNull();
}

async function clearErp(page: Page): Promise<void> {
	const headers = await authedTenantHeaders(page);
	await page.request.post(`${API_BASE}/api/organization/erp/oauth/disconnect`, { headers });
	await page.request.patch(`${API_BASE}/api/organization`, {
		headers: { ...headers, 'Content-Type': 'application/json' },
		data: { settings: { erp: null } }
	});
}

test.describe('QuickBooks connect entry, signed in (fake-erp)', () => {
	test.beforeEach(async ({ page }) => {
		await skipUnlessReachable(SERVICES.fakeErp);
		await sandbox('reset');
		await clearErp(page);
	});

	// Other suites assume the seeded org has NO ERP configured.
	test.afterAll(async ({ browser }) => {
		const context = await browser.newContext({ baseURL: tenantBase(currentTenantSlug()) });
		const page = await context.newPage();
		await signInAndWait(page);
		await clearErp(page);
		await context.close();
	});

	test('with nothing connected it opens the ERP settings on QuickBooks, focused on Connect', async ({
		page
	}) => {
		await page.goto('/erp/quickbooks/connect');
		await page.waitForURL((url) => url.pathname === '/organization');
		const connect = page.getByTestId('erp-oauth-connect');
		await expect(connect).toHaveText('Connect to QuickBooks Online');
		await expect(connect).toBeFocused();
		await expect(page.getByTestId('erp-status')).toHaveText(
			'Connect QuickBooks Online to this workspace to send it invoices again.'
		);
		// The intent is spent: a reload does not repeat it.
		await expect(page).toHaveURL(/\/organization\?section=erp$/);
	});

	test('a consent removed inside QuickBooks turns the panel to Reconnect', async ({ page }) => {
		await connectSandbox(page);
		await page.goto('/organization?section=erp');
		await expect(page.getByTestId('erp-oauth-state')).toContainText('Connected to QuickBooks Online');
		await expect(page.getByRole('button', { name: 'Disconnect from QuickBooks Online' })).toBeVisible();

		// The user disconnects FeohLedger from their company inside QuickBooks.
		await sandbox('revoke-consent');

		await page.goto('/erp/quickbooks/connect');
		await page.waitForURL((url) => url.pathname === '/organization');
		// The saved connection is tested on arrival; Intuit refuses the refresh,
		// the server marks it `needs_reconnect`, and the panel says so.
		await expect(page.getByTestId('erp-oauth-state')).toHaveText(
			'The connection to QuickBooks Online was disconnected or revoked in QuickBooks Online. Reconnect to keep sending invoices and syncing payments.'
		);
		await expect(page.getByTestId('erp-oauth-connect')).toHaveText('Reconnect to QuickBooks Online');
		await expect(page.getByTestId('erp-status')).toHaveClass(/failure/);
		await expect(page).toHaveURL(/\/organization\?section=erp$/);
	});
});
