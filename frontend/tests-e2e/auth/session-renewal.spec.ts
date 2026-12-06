import type { Page } from '@playwright/test';

import { expectNoA11yViolations } from '../a11y/axe-helper';
import { authToken, expect, signInAndWait, test } from '../fixtures/helpers';

// Start unauthenticated and sign in fresh: these specs let a session run out,
// and the worker's cached admin token must not be the one that does.
test.use({ storageState: { cookies: [], origins: [] } });

/**
 * Sessions renew while their user works, and warn before they end (issue
 * #808, decisions §681). The access token lives one idle window (30 minutes);
 * the session keeper (`stores/sessionKeeper.svelte.ts`) renews it on the
 * user's own input, asks an idle user whether they are still there two
 * minutes before it runs out, and at expiry sends them to sign in with the
 * page they were on carried as `?next=`.
 *
 * The browser's clock is Playwright's (`page.clock`), so half an hour passes
 * in a step. The server's clock is real: every token the page holds is still
 * valid there, which is exactly what makes "Stay signed in" a real renewal
 * against the real endpoint. The keeper measures the offset between the two
 * when each token arrives (`utils/sessionClock.ts`), as it would on a laptop
 * whose clock is off. The timing rules themselves are unit-tested in
 * `sessionClock.test.ts`; the backend's limits in `test_session_renewal.py`.
 */

const RENEW_PATH = '/api/auth/session/renew';

function claims(token: string): { jti: string; exp: number; sxp: number } {
	return JSON.parse(Buffer.from(token.split('.')[1], 'base64url').toString('utf8'));
}

/** Count renewal requests from here on. */
function countRenewals(page: Page): { readonly count: number } {
	const seen = { count: 0 };
	page.on('request', (req) => {
		if (new URL(req.url()).pathname === RENEW_PATH) seen.count += 1;
	});
	return seen;
}

/** Seconds the page's clock runs ahead of the server's, as measured when the
 *  stored token arrived. The server's clock is real and the page's is
 *  Playwright's, so a renewal after a fast-forward moves this by about the
 *  fast-forward: the measure that the session's local deadline moved. (The
 *  token's own `exp` may not: in real time the renewal can land in the same
 *  second as the sign-in, minting a byte-identical token.) */
async function clockOffset(page: Page): Promise<number> {
	return Number(await page.evaluate(() => localStorage.getItem('auth_token_clock')));
}

async function submitSignIn(page: Page, creds: { email: string; password: string }) {
	await page.locator('input[type="email"]').fill(creds.email);
	await page.locator('input[type="password"]').fill(creds.password);
	await page.locator('form button[type="submit"]').click();
}

test.describe('session renewal', () => {
	test.beforeEach(async ({ page }) => {
		await page.clock.install();
	});

	test('an idle user is warned, and "Stay signed in" renews the same session', async ({
		page,
		tenantAdmin
	}) => {
		await signInAndWait(page, tenantAdmin);
		await page.goto('/invoices');
		await expect(page.locator('#main-content')).toBeVisible();
		const before = await authToken(page);
		const offsetBefore = await clockOffset(page);
		const renewals = countRenewals(page);

		// Nobody touches the page: no renewal, and no warning until two
		// minutes before the idle window closes.
		await page.clock.fastForward('27:30');
		const dialog = page.getByRole('dialog', { name: 'Are you still there?' });
		await expect(dialog).toBeHidden();
		await page.clock.fastForward('00:45');
		await expect(dialog).toBeVisible();
		await expect(dialog.getByTestId('session-expiry-countdown')).toHaveText(/^1:\d\d$/);
		await expect(dialog.getByRole('button', { name: 'Stay signed in' })).toBeFocused();
		expect(renewals.count).toBe(0);
		await expectNoA11yViolations(page);

		const renewed = page.waitForResponse((r) => new URL(r.url()).pathname === RENEW_PATH);
		await dialog.getByRole('button', { name: 'Stay signed in' }).click();
		expect((await renewed).status()).toBe(200);
		await expect(dialog).toBeHidden();

		// A token for the SAME session (the handle logout and every revocation
		// key on), under the same absolute deadline, whose idle window starts now.
		await expect.poll(() => clockOffset(page)).toBeGreaterThan(offsetBefore + 27 * 60);
		const after = await authToken(page);
		expect(claims(after).jti).toBe(claims(before).jti);
		expect(claims(after).sxp).toBe(claims(before).sxp);

		// The new idle window holds: well past the old expiry, still signed in.
		await page.clock.fastForward('20:00');
		await expect(dialog).toBeHidden();
		await expect(page).toHaveURL(/\/invoices$/);

		// The renewal is on the record the account holder can see: this
		// session's row in Signed-in devices names when and from where it was
		// last renewed (decisions §681).
		await page.goto('/profile?section=sessions');
		const current = page.locator('li', { hasText: 'This device' });
		await expect(current.getByTestId('session-last-renewed')).toContainText('Last renewed');
	});

	test('"Sign out" on the warning signs out, and is not itself a renewal', async ({
		page,
		tenantAdmin
	}) => {
		await signInAndWait(page, tenantAdmin);
		await page.goto('/invoices');
		await expect(page.locator('#main-content')).toBeVisible();
		const renewals = countRenewals(page);

		await page.clock.fastForward('28:15');
		const dialog = page.getByRole('dialog', { name: 'Are you still there?' });
		await expect(dialog).toBeVisible();

		// Input aimed at the dialog is not an answer to it: Tab on the way to
		// "Sign out" leaves the warning up and the session unrenewed, and pressing
		// the button itself signs out rather than renewing and unmounting the
		// dialog under the press.
		await page.keyboard.press('Tab');
		await expect(dialog).toBeVisible();
		await dialog.getByRole('button', { name: 'Sign out' }).click();
		await page.waitForURL((url) => url.pathname === '/login');
		expect(await page.evaluate(() => localStorage.getItem('auth_token'))).toBeNull();
		expect(renewals.count).toBe(0);
	});

	test('activity renews without a prompt', async ({ page, tenantAdmin }) => {
		await signInAndWait(page, tenantAdmin);
		await page.goto('/invoices');
		await expect(page.locator('#main-content')).toBeVisible();
		const offsetBefore = await clockOffset(page);

		await page.clock.fastForward('06:00');
		const renewed = page.waitForResponse((r) => new URL(r.url()).pathname === RENEW_PATH);
		// Any input counts; a click on the page heading changes nothing.
		await page.getByRole('heading', { level: 1 }).first().click();
		expect((await renewed).status()).toBe(200);
		await expect.poll(() => clockOffset(page)).toBeGreaterThan(offsetBefore + 5 * 60);

		// Twenty-seven minutes on — past where the first token would have
		// warned — there is no warning: the renewal moved the deadline.
		await page.clock.fastForward('27:00');
		await expect(page.getByRole('dialog', { name: 'Are you still there?' })).toBeHidden();
	});

	test('at idle expiry the user signs in again and returns to the same page', async ({
		page,
		tenantAdmin
	}) => {
		await signInAndWait(page, tenantAdmin);
		await page.goto('/invoices?status=new');
		await expect(page.locator('#main-content')).toBeVisible();

		await page.clock.fastForward('30:30');

		await page.waitForURL((url) => url.pathname === '/login');
		const params = new URL(page.url()).searchParams;
		expect(params.get('reason')).toBe('idle');
		expect(params.get('next')).toBe('/invoices?status=new');
		await expect(
			page.getByText('You were signed out after a period of inactivity.', { exact: false })
		).toBeVisible();
		expect(await page.evaluate(() => localStorage.getItem('auth_token'))).toBeNull();

		await submitSignIn(page, tenantAdmin);
		await page.waitForURL((url) => url.pathname === '/invoices');
		expect(new URL(page.url()).search).toBe('?status=new');
		await expect(page.locator('#main-content')).toBeVisible();
	});
});
