import type { APIRequestContext, Browser, BrowserContext, Page, Request } from '@playwright/test';

import { expectNoA11yViolations } from '../a11y/axe-helper';
import {
	ACME_ADMIN,
	ACME_BASE,
	API_BASE,
	TECHFLOW_BASE,
	acceptConsent,
	controlPsql,
	createUserWithKnownPassword,
	currentTenantSlug,
	escapeRegExp,
	expect,
	tenantBase,
	test
} from '../fixtures/helpers';

/**
 * One account in two workspaces, in the browser (#614 Phase 4 and the
 * Playwright line of the issue's Tests section):
 *
 *  - the sidebar's workspace switcher and the profile's "Your workspaces"
 *    card list them, and going to the other one is a sign-in on ITS page;
 *  - the sidebar, the data and the role-gated controls change with the
 *    workspace (admin in one, AP clerk in the other);
 *  - Back, Forward and a second tab never carry one workspace's session into
 *    the other: every API request the browser makes pairs a token with the
 *    workspace it was issued for, and only that one;
 *  - a workspace the browser is already signed in to is entered without a
 *    second sign-in (`/login?resume=1`);
 *  - the wrong-workspace notice on `/login` becomes a picker once a correct
 *    password proves who is asking, and never before;
 *  - "Sign out everywhere" ends the account's sessions in both.
 *
 * The account: a fresh admin of this worker's workspace, invited into `acme`
 * as an AP clerk by acme's admin and accepted with its own session — the
 * product's own route to a second membership (decisions §703), driven over
 * the API here because `workspace-invitation.spec.ts` covers its screens.
 *
 * Every isolation rule itself is pytest's (`test_cross_tenant_matrix.py`,
 * `test_workspace_picker.py`, `test_memberships_listing.py`); this is the
 * browser's half.
 */

const KNOWN_TOKEN = `e2e-switcher-${Date.now()}-${Math.random().toString(36).slice(2, 10)}`;

interface Person {
	id: string;
	email: string;
	password: string;
}

async function submitSignIn(page: Page, creds: { email: string; password: string }) {
	await page.locator('input[type="email"]').fill(creds.email);
	await page.locator('input[type="password"]').fill(creds.password);
	await page.locator('form button[type="submit"]').click();
}

async function apiToken(
	request: APIRequestContext,
	slug: string,
	creds: { email: string; password: string }
): Promise<string> {
	const res = await request.post(`${API_BASE}/api/auth/login`, {
		headers: { 'X-Tenant-Slug': slug },
		data: { email: creds.email, password: creds.password }
	});
	expect(res.status(), `sign-in to ${slug}`).toBe(200);
	return (await res.json()).access_token as string;
}

/**
 * A fresh admin of this worker's workspace who is also an AP clerk in `acme`.
 * Returns the person and a cleanup that removes what it added to `acme`.
 */
async function twoWorkspaceAccount(
	page: Page,
	request: APIRequestContext
): Promise<{ person: Person; cleanup: () => void }> {
	await page.goto('/');
	const person = await createUserWithKnownPassword(page, {
		mustChange: false,
		emailPrefix: 'e2e-switcher',
		roleNames: ['admin']
	});
	const acmeToken = await apiToken(request, 'acme', ACME_ADMIN);
	const invited = await request.post(`${API_BASE}/api/admin/users`, {
		headers: { Authorization: `Bearer ${acmeToken}`, 'X-Tenant-Slug': 'acme' },
		data: { email: person.email, full_name: 'Two Workspaces', role_names: ['ap_clerk'] }
	});
	expect(invited.status()).toBe(201);
	const invitationId = (await invited.json()).id as string;
	const cleanup = () => {
		controlPsql(`DELETE FROM membership_invitations WHERE id = '${invitationId}'`);
		controlPsql(
			`DELETE FROM memberships WHERE user_id = '${person.id}' AND organization_id = ` +
				`(SELECT id FROM organizations WHERE slug = 'acme')`
		);
	};
	try {
		// The invitation email is not readable here, so the stored hash becomes
		// the hash of a token the spec knows — the same row, the same SHA-256.
		controlPsql(
			`UPDATE membership_invitations SET token_hash = encode(sha256(convert_to('${KNOWN_TOKEN}-${invitationId}', 'UTF8')), 'hex') ` +
				`WHERE id = '${invitationId}'`
		);
		const home = currentTenantSlug();
		const homeToken = await apiToken(request, home, person);
		const accepted = await request.post(`${API_BASE}/api/auth/invitations/accept`, {
			headers: { Authorization: `Bearer ${homeToken}`, 'X-Tenant-Slug': home },
			data: { token: `${KNOWN_TOKEN}-${invitationId}` }
		});
		expect(accepted.status()).toBe(200);
	} catch (err) {
		cleanup();
		throw err;
	}
	return { person, cleanup };
}

async function freshTab(browser: Browser): Promise<{ ctx: BrowserContext; tab: Page }> {
	const ctx = await browser.newContext({ storageState: { cookies: [], origins: [] } });
	const tab = await ctx.newPage();
	await acceptConsent(tab);
	return { ctx, tab };
}

/** Every API request a context makes, as (page origin, slug sent, token sent). */
interface SeenRequest {
	pageOrigin: string;
	slug: string | null;
	token: string | null;
	path: string;
}

function recordApiRequests(ctx: BrowserContext): SeenRequest[] {
	const seen: SeenRequest[] = [];
	ctx.on('request', (req: Request) => {
		const url = new URL(req.url());
		if (url.origin !== new URL(API_BASE).origin || !url.pathname.startsWith('/api/')) return;
		const headers = req.headers();
		const frameUrl = req.frame().url();
		seen.push({
			pageOrigin: frameUrl.startsWith('http') ? new URL(frameUrl).origin : '',
			slug: headers['x-tenant-slug'] ?? null,
			token: headers['authorization']?.replace(/^Bearer /, '') ?? null,
			path: url.pathname
		});
	});
	return seen;
}

/** The sign-in page's error banner and its arrival notice. */
const loginError = (page: Page) => page.locator('.login-form .error');
const loginNotice = (page: Page) => page.locator('.login-form .info');

const rootOf = (base: string) => new RegExp(`^${escapeRegExp(base)}/?$`);
const storedToken = (page: Page) => page.evaluate(() => localStorage.getItem('auth_token'));

test.describe('one account, two workspaces', () => {
	test('switching is a sign-in on the other workspace, and no session crosses', async ({
		page,
		browser,
		request
	}) => {
		test.skip(currentTenantSlug() === 'acme', 'needs a worker workspace other than acme');
		const homeSlug = currentTenantSlug();
		const home = tenantBase(homeSlug);
		const { person, cleanup } = await twoWorkspaceAccount(page, request);
		const { ctx, tab } = await freshTab(browser);
		const seen = recordApiRequests(ctx);
		try {
			// --- Workspace A: this worker's, where the account is an admin. ---
			await tab.goto(`${home}/login`);
			await submitSignIn(tab, person);
			await tab.waitForURL(rootOf(home), { timeout: 15_000 });

			// An admin's sidebar: Exceptions is an admin / AP-manager row.
			const nav = tab.getByRole('navigation', { name: 'Primary' });
			await expect(nav.getByRole('link', { name: 'Exceptions' })).toBeVisible();

			// The switcher appears for an account with somewhere to switch to,
			// named for the workspace this session is in.
			const trigger = tab.getByTestId('workspace-switcher-trigger');
			await expect(trigger).toBeVisible();
			await expect(trigger).toContainText('Workspace');
			await expect(trigger).toHaveAttribute('aria-expanded', 'false');

			// Keyboard: Enter opens it, Tab walks into the list, Escape closes
			// it and puts focus back on the trigger.
			await trigger.focus();
			await tab.keyboard.press('Enter');
			const panel = tab.getByTestId('workspace-switcher-panel');
			await expect(panel).toBeVisible();
			await expect(trigger).toHaveAttribute('aria-expanded', 'true');
			await expect(panel.getByTestId('workspace-current')).toContainText('Current');
			const acmeLink = panel.getByTestId('workspace-link');
			await expect(acmeLink).toHaveCount(1);
			await expect(acmeLink).toContainText('Acme Corp');
			// A real link to acme's OWN sign-in page, asking it to use a session
			// this browser already holds there.
			const href = await acmeLink.getAttribute('href');
			expect(href).toBeTruthy();
			const target = new URL(href!);
			expect(target.origin).toBe(ACME_BASE);
			expect(target.pathname).toBe('/login');
			expect(target.searchParams.get('resume')).toBe('1');
			await expect(panel.getByTestId('workspace-lookup')).toBeVisible();
			await tab.keyboard.press('Tab');
			await expect(acmeLink).toBeFocused();
			await tab.keyboard.press('Escape');
			await expect(panel).toHaveCount(0);
			await expect(trigger).toBeFocused();

			// The open state passes axe.
			await trigger.click();
			await expect(panel).toBeVisible();
			await expectNoA11yViolations(tab);

			// The profile card lists the same two: roles here, Open for the other.
			await tab.goto(`${home}/profile?section=account`);
			const card = tab.getByTestId('workspaces-card');
			await expect(card.getByTestId('workspaces-card-current')).toHaveCount(1);
			await expect(card.getByTestId('workspaces-card-roles')).toHaveText('Your roles here: Admin');
			const other = card.getByTestId('workspaces-card-other');
			await expect(other).toHaveCount(1);
			await expect(other).toContainText('Acme Corp');
			// Roles in the other workspace are not told to this session.
			await expect(other).not.toContainText(/clerk/i);
			await expect(card.getByRole('link', { name: 'Open Acme Corp' })).toHaveAttribute(
				'href',
				href!
			);
			await expect(card.getByTestId('workspaces-card-lookup')).toBeVisible();
			// Leaving this workspace sits under it.
			await expect(tab.getByTestId('leave-workspace')).toBeVisible();
			await expectNoA11yViolations(tab);

			const tokenA = await storedToken(tab);
			expect(tokenA).toBeTruthy();

			// --- Go to workspace B (acme): its own sign-in page, no session yet. ---
			await card.getByRole('link', { name: 'Open Acme Corp' }).click();
			await tab.waitForURL((url) => url.origin === ACME_BASE && url.pathname === '/login');
			// Nothing of A's came along: acme's origin holds no token.
			expect(await storedToken(tab)).toBeNull();
			await submitSignIn(tab, person);
			await tab.waitForURL(rootOf(ACME_BASE), { timeout: 15_000 });
			const tokenB = await storedToken(tab);
			expect(tokenB).toBeTruthy();
			expect(tokenB).not.toBe(tokenA);

			// A clerk's sidebar: the admin row is gone, the switcher names acme.
			const navB = tab.getByRole('navigation', { name: 'Primary' });
			await expect(navB.getByRole('link', { name: 'Invoices' })).toBeVisible();
			await expect(navB.getByRole('link', { name: 'Exceptions' })).toHaveCount(0);
			await expect(tab.getByTestId('workspace-switcher-trigger')).toContainText('Acme Corp');
			await tab.goto(`${ACME_BASE}/profile?section=account`);
			await expect(tab.getByTestId('profile-roles')).toHaveText('AP Clerk');
			await expect(tab.getByTestId('workspaces-card-roles')).toHaveText(
				'Your roles here: AP Clerk'
			);
			await expect(
				tab.getByTestId('workspaces-card-current')
			).toContainText('Acme Corp');
			// A role-gated page: an admin-only screen refuses the clerk here,
			// though the same account is an admin in workspace A.
			const adminOnly = await request.get(`${API_BASE}/api/admin/users`, {
				headers: { Authorization: `Bearer ${tokenB}`, 'X-Tenant-Slug': 'acme' }
			});
			expect(adminOnly.status()).toBe(403);

			// --- Back: to A's pages, under A's own session, on A's origin. ---
			await tab.goto(`${ACME_BASE}/invoices`);
			await expect(tab.getByRole('heading', { name: 'Invoices', level: 1 })).toBeVisible();
			await tab.goto(`${home}/invoices`);
			await expect(tab.getByRole('heading', { name: 'Invoices', level: 1 })).toBeVisible();
			expect(await storedToken(tab)).toBe(tokenA);
			await tab.goBack();
			await tab.waitForURL(`${ACME_BASE}/invoices`);
			await expect(tab.getByRole('heading', { name: 'Invoices', level: 1 })).toBeVisible();
			expect(await storedToken(tab)).toBe(tokenB);
			await tab.goForward();
			await tab.waitForURL(`${home}/invoices`);
			await expect(tab.getByRole('heading', { name: 'Invoices', level: 1 })).toBeVisible();
			expect(await storedToken(tab)).toBe(tokenA);

			// --- A second tab holds each origin's own session, nothing else. ---
			const second = await ctx.newPage();
			await second.goto(`${ACME_BASE}/profile?section=account`);
			await expect(second.getByTestId('profile-roles')).toHaveText('AP Clerk');
			await second.goto(`${home}/profile?section=account`);
			await expect(second.getByTestId('profile-roles')).toHaveText('Admin');
			await second.close();

			// --- Already signed in to A: its switcher link needs no second sign-in. ---
			await tab.goto(`${ACME_BASE}/`);
			await tab.getByTestId('workspace-switcher-trigger').click();
			const homeLink = tab.getByTestId('workspace-switcher-panel').getByTestId('workspace-link');
			await expect(homeLink).toHaveAttribute(
				'href',
				new RegExp(`^${escapeRegExp(home)}/login\\?`)
			);
			await homeLink.click();
			await tab.waitForURL(rootOf(home), { timeout: 15_000 });
			await expect(
				tab.getByRole('navigation', { name: 'Primary' }).getByRole('link', { name: 'Exceptions' })
			).toBeVisible();
			expect(await storedToken(tab)).toBe(tokenA);

			// --- The whole journey, request by request. ---
			// A token was only ever sent with the workspace it was issued for,
			// from that workspace's own origin; neither crossed.
			const withToken = seen.filter((r) => r.token === tokenA || r.token === tokenB);
			expect(withToken.length).toBeGreaterThan(10);
			for (const r of withToken) {
				const expected =
					r.token === tokenA ? { slug: homeSlug, origin: home } : { slug: 'acme', origin: ACME_BASE };
				expect(r.slug, `${r.path} sent a token with another workspace's slug`).toBe(expected.slug);
				expect(r.pageOrigin, `${r.path} sent a token from another workspace's page`).toBe(
					expected.origin
				);
			}
			// And the server's own answer, if a client ever did pair them, on a
			// route that reads workspace data.
			const crossed = await request.get(`${API_BASE}/api/invoices?limit=1`, {
				headers: { Authorization: `Bearer ${tokenA}`, 'X-Tenant-Slug': 'acme' }
			});
			expect(crossed.status()).toBe(403);
			expect((await crossed.json()).detail.code).toBe('token_tenant_mismatch');
		} finally {
			await ctx.close();
			cleanup();
		}
	});

	test('the switcher and the card hold at a 320px screen', async ({ page, browser, request }) => {
		test.skip(currentTenantSlug() === 'acme', 'needs a worker workspace other than acme');
		const home = tenantBase(currentTenantSlug());
		const { person, cleanup } = await twoWorkspaceAccount(page, request);
		const ctx = await browser.newContext({
			storageState: { cookies: [], origins: [] },
			viewport: { width: 320, height: 640 }
		});
		const tab = await ctx.newPage();
		await acceptConsent(tab);
		// The other workspace under a name with nowhere to break, as long as a
		// name is ever shown: its admin chooses it, and it must not widen the
		// page. The listing is otherwise the server's own.
		const longName = 'Acme'.padEnd(120, 'WorkspaceWithAVeryLongUnbrokenName');
		await tab.route(
			(url) => url.pathname === '/api/auth/memberships',
			async (route) => {
				const real = await route.fetch();
				const rows = (await real.json()) as { current: boolean; name: string }[];
				await route.fulfill({
					response: real,
					json: rows.map((row) => (row.current ? row : { ...row, name: longName }))
				});
			}
		);
		const noSidewaysScroll = () =>
			tab.evaluate(
				() => document.documentElement.scrollWidth <= document.documentElement.clientWidth
			);
		try {
			await tab.goto(`${home}/login`);
			await submitSignIn(tab, person);
			await tab.waitForURL(rootOf(home), { timeout: 15_000 });

			// The icon rail: the trigger is named for what it is and where you are.
			const trigger = tab.getByTestId('workspace-switcher-trigger');
			await expect(trigger).toBeVisible();
			await expect(trigger).toHaveAccessibleName(/^Workspace: /);
			await trigger.click();
			const panel = tab.getByTestId('workspace-switcher-panel');
			await expect(panel).toBeVisible();
			const box = await panel.boundingBox();
			expect(box).not.toBeNull();
			expect(box!.x).toBeGreaterThanOrEqual(0);
			expect(box!.x + box!.width).toBeLessThanOrEqual(320);
			expect(await noSidewaysScroll()).toBe(true);
			// The name is cut to a length no real workspace has, and wraps.
			const shown = (await panel.getByTestId('workspace-link').innerText()).trim();
			expect(shown.length).toBe(80);
			expect(shown.endsWith('…')).toBe(true);
			await expectNoA11yViolations(tab);
			await tab.keyboard.press('Escape');
			await expect(panel).toHaveCount(0);

			await tab.goto(`${home}/profile?section=account`);
			await expect(tab.getByTestId('workspaces-card-other')).toHaveCount(1);
			expect(await noSidewaysScroll()).toBe(true);
			await expectNoA11yViolations(tab);

			// The same two surfaces in the light theme.
			await tab.evaluate(() => localStorage.setItem('feoh_theme', 'light'));
			await tab.goto(`${home}/`);
			await expect(tab.locator('html')).toHaveAttribute('data-theme', 'light');
			await tab.getByTestId('workspace-switcher-trigger').click();
			await expect(tab.getByTestId('workspace-switcher-panel')).toBeVisible();
			await expectNoA11yViolations(tab);
			await tab.goto(`${home}/profile?section=account`);
			await expect(tab.getByTestId('workspaces-card-other')).toHaveCount(1);
			await expectNoA11yViolations(tab);
		} finally {
			await ctx.close();
			cleanup();
		}
	});

	test('"Sign out everywhere" ends the account’s sessions in both workspaces', async ({
		page,
		browser,
		request
	}) => {
		test.skip(currentTenantSlug() === 'acme', 'needs a worker workspace other than acme');
		const home = tenantBase(currentTenantSlug());
		const { person, cleanup } = await twoWorkspaceAccount(page, request);
		const { ctx, tab } = await freshTab(browser);
		const elsewhere = await freshTab(browser);
		try {
			// A session in acme, on another device.
			await elsewhere.tab.goto(`${ACME_BASE}/login`);
			await submitSignIn(elsewhere.tab, person);
			await elsewhere.tab.waitForURL(rootOf(ACME_BASE), { timeout: 15_000 });

			// And one in this worker's workspace, where the person acts.
			await tab.goto(`${home}/login`);
			await submitSignIn(tab, person);
			await tab.waitForURL(rootOf(home), { timeout: 15_000 });
			await tab.goto(`${home}/profile?section=sessions`);
			const panel = tab
				.locator('section.card')
				.filter({ has: tab.getByRole('heading', { name: 'Signed-in devices' }) });
			// The list is this workspace's: acme's session is not in it.
			await expect(panel.locator('li', { hasText: 'This device' })).toHaveCount(1);
			await expect(panel).toContainText('signed in to this workspace');

			await panel.getByTestId('sign-out-everywhere-open').click();
			const dialog = tab.getByRole('dialog', { name: 'Sign out everywhere?' });
			await expect(dialog).toContainText('in every workspace it belongs to');
			await expectNoA11yViolations(tab);
			await dialog.getByTestId('sign-out-everywhere-confirm').click();
			await expect(dialog).toHaveCount(0);
			await expect(
				tab.getByText(/Signed out \d+ other sessions? across your workspaces/)
			).toBeVisible();
			// Only this device is signed in HERE, and that is all the list says:
			// the account-wide action is still offered, since another workspace
			// may hold a session this list never shows.
			await expect(panel.locator('li')).toHaveCount(1);
			await expect(
				panel.getByRole('button', { name: 'Sign out other sessions in this workspace' })
			).toHaveCount(0);
			await expect(panel.getByTestId('sign-out-everywhere-open')).toBeVisible();

			// This device stays signed in here...
			await tab.goto(`${home}/invoices`);
			await expect(tab).toHaveURL(`${home}/invoices`);
			await expect(tab.getByRole('heading', { name: 'Invoices', level: 1 })).toBeVisible();

			// ...and acme's session, in the other workspace, is dead.
			await elsewhere.tab.goto(`${ACME_BASE}/invoices`);
			await elsewhere.tab.waitForURL(
				(url) => url.origin === ACME_BASE && url.pathname === '/login',
				{ timeout: 15_000 }
			);
			expect(await storedToken(elsewhere.tab)).toBeNull();
		} finally {
			await ctx.close();
			await elsewhere.ctx.close();
			cleanup();
		}
	});

	test('the wrong-workspace notice becomes a picker once the password is right', async ({
		page,
		browser,
		request
	}) => {
		test.skip(currentTenantSlug() === 'acme', 'needs a worker workspace other than acme');
		const home = tenantBase(currentTenantSlug());
		const { person, cleanup } = await twoWorkspaceAccount(page, request);
		const { ctx, tab } = await freshTab(browser);
		try {
			// A workspace the account does NOT belong to. Before any password:
			// the page names its own host and nothing about the account.
			await tab.goto(`${TECHFLOW_BASE}/login`);
			await expect(tab.locator('input[type="email"]')).toBeVisible();
			await expect(tab.getByTestId('workspace-picker')).toHaveCount(0);

			// A wrong password names nothing either.
			await submitSignIn(tab, { email: person.email, password: 'not-the-password' });
			await expect(loginError(tab)).toBeVisible();
			await expect(tab.getByTestId('workspace-picker')).toHaveCount(0);
			await expect(loginError(tab)).not.toContainText('Acme');
			await expect(loginError(tab)).not.toContainText('workspaces');

			// The right one, with no second factor on the account: the two
			// workspaces it opens, each a link to that workspace's sign-in page.
			await submitSignIn(tab, person);
			const picker = tab.getByTestId('workspace-picker');
			await expect(picker).toBeVisible();
			await expect(loginError(tab)).toContainText(
				"Your account isn't in this workspace. It belongs to the workspaces below. Choose one to sign in there."
			);
			const links = picker.getByRole('link');
			await expect(links).toHaveCount(2);
			const hrefs = await links.evaluateAll((els) =>
				els.map((el) => new URL((el as HTMLAnchorElement).href))
					.map((u) => `${u.origin}${u.pathname}`)
					.sort()
			);
			expect(hrefs).toEqual([`${ACME_BASE}/login`, `${home}/login`].sort());
			// The typed name, then the address nobody but us chose (decisions §808).
			await expect(picker.getByRole('link', { name: /^Acme Corp \(.+\)$/ })).toBeVisible();
			// The list can be partial, so the mailbox is offered beside it.
			await expect(
				loginError(tab).getByRole('link', { name: 'Missing one? Email me my workspaces' })
			).toBeVisible();
			await expectNoA11yViolations(tab);

			// Following one lands on that workspace's own sign-in page.
			await picker.getByRole('link', { name: 'Acme Corp' }).click();
			await tab.waitForURL((url) => url.origin === ACME_BASE && url.pathname === '/login');
			await submitSignIn(tab, person);
			await tab.waitForURL(rootOf(ACME_BASE), { timeout: 15_000 });
		} finally {
			await ctx.close();
			cleanup();
		}
	});
});

/** A coded refusal, as the backend sends one. */
const refusal = (code: string, params: Record<string, unknown>) => ({
	detail: { code, message: 'server English', params }
});

test.describe('the sign-in page names no workspace it was not shown proof for', () => {
	// The account's own state is stubbed in these three: enrolling a second
	// factor, or holding a session a workspace's identity provider issued,
	// takes a TOTP secret or an IdP the suite does not have here. What the
	// server answers in each case is pinned in pytest
	// (`test_workspace_picker.py`, `test_memberships_listing.py`); these pin
	// what the page does with that answer.
	test.use({ storageState: { cookies: [], origins: [] } });

	test('an account with a second factor gets no list, and is offered the lookup', async ({
		page
	}) => {
		await acceptConsent(page);
		await page.route(
			(url) => url.pathname === '/api/auth/login',
			(route) =>
				route.fulfill({
					status: 403,
					contentType: 'application/json',
					body: JSON.stringify(refusal('wrong_workspace', { sign_in_url: null, workspaces: [] }))
				})
		);
		await page.goto('/login');
		await submitSignIn(page, { email: 'someone@example.test', password: 'a-password' });
		const alert = loginError(page);
		await expect(alert).toContainText(
			"This account belongs to a different workspace. Sign in on that workspace's own page."
		);
		await expect(alert).not.toContainText('server English');
		await expect(page.getByTestId('workspace-picker')).toHaveCount(0);
		await expect(alert.getByRole('link', { name: /Email me my workspace address/ })).toBeVisible();
	});

	test('a sign-in that names no workspace is offered the lookup', async ({ page }) => {
		await acceptConsent(page);
		await page.route(
			(url) => url.pathname === '/api/auth/login',
			(route) =>
				route.fulfill({
					status: 400,
					contentType: 'application/json',
					body: JSON.stringify(refusal('workspace_required', {}))
				})
		);
		await page.goto('/login');
		await submitSignIn(page, { email: 'someone@example.test', password: 'a-password' });
		const alert = loginError(page);
		await expect(alert).toContainText('This account belongs to more than one workspace.');
		await expect(page.getByTestId('workspace-picker')).toHaveCount(0);
		await expect(alert.getByRole('link', { name: /Email me my workspace address/ })).toBeVisible();
	});

	test('arriving after a session for another workspace lists nothing and offers the lookup', async ({
		page
	}) => {
		await acceptConsent(page);
		await page.goto('/login?reason=other_workspace');
		const notice = loginNotice(page);
		await expect(notice).toContainText(
			'You were signed out because your session belonged to a different workspace.'
		);
		// No session and no password yet: no workspace is named or listed.
		await expect(page.getByTestId('workspace-picker')).toHaveCount(0);
		await expect(notice.getByRole('link', { name: /Email me my workspace address/ })).toBeVisible();
		await expect(page.locator('input[type="email"]')).toBeVisible();
		await expectNoA11yViolations(page);
	});
});

test.describe('an account told of one workspace', () => {
	// The worker's seeded admin belongs to one workspace. A session a
	// workspace's identity provider issued is told exactly this, in this
	// shape, whatever else the account belongs to (decisions §717), so
	// this is all the page ever sees of such a session too.
	test('sees no switcher, and its profile offers the lookup', async ({ page }) => {
		const listed = page.waitForResponse(
			(res) => new URL(res.url()).pathname === '/api/auth/memberships'
		);
		await page.goto('/profile?section=account');
		expect((await (await listed).json()) as unknown[]).toHaveLength(1);
		const card = page.getByTestId('workspaces-card');
		await expect(card.getByTestId('workspaces-card-current')).toHaveCount(1);
		await expect(card.getByTestId('workspaces-card-other')).toHaveCount(0);
		await expect(card.getByTestId('workspaces-card-lookup')).toBeVisible();
		// The list is in, and it is one workspace: nothing to switch to.
		await expect(page.getByTestId('workspace-switcher')).toHaveCount(0);
		await expectNoA11yViolations(page);
	});

	test('a list that could not be read says so, and Retry reads it', async ({ page }) => {
		// The first read fails; the card must not claim "one workspace" or draw
		// an empty list, and the switcher stays out of the way.
		let failed = false;
		await page.route(
			(url) => url.pathname === '/api/auth/memberships',
			(route) => {
				if (failed) return route.fallback();
				failed = true;
				return route.fulfill({ status: 503, contentType: 'application/json', body: '{}' });
			}
		);
		await page.goto('/profile?section=account');
		const card = page.getByTestId('workspaces-card');
		const error = card.getByTestId('workspaces-card-load-failed');
		await expect(error).toContainText("Your workspaces couldn't be loaded.");
		await expect(card.getByTestId('workspaces-card-current')).toHaveCount(0);
		await expect(page.getByTestId('workspace-switcher')).toHaveCount(0);
		await error.getByRole('button', { name: 'Retry' }).click();
		await expect(card.getByTestId('workspaces-card-current')).toHaveCount(1);
		await expect(error).toHaveCount(0);
	});

	test('a session that cannot prove the account is told why "Sign out everywhere" is refused', async ({
		page
	}) => {
		// Stubbed for the same reason as the sign-in cases above: the refusal
		// is what an identity-provider session gets (403 `account_proof_required`).
		const posted: unknown[] = [];
		await page.route(
			(url) => url.pathname === '/api/auth/sessions/revoke-others',
			(route) => {
				posted.push(route.request().postDataJSON());
				return route.fulfill({
					status: 403,
					contentType: 'application/json',
					body: JSON.stringify(refusal('account_proof_required', {}))
				});
			}
		);
		await page.goto('/profile?section=sessions');
		await page.getByTestId('sign-out-everywhere-open').click();
		const dialog = page.getByRole('dialog', { name: 'Sign out everywhere?' });
		await dialog.getByTestId('sign-out-everywhere-confirm').click();
		const error = dialog.getByTestId('sign-out-everywhere-error');
		await expect(error).toContainText(
			'This needs a session you started with your own password'
		);
		await expect(error).not.toContainText('server English');
		await expect(dialog).toBeVisible();
		expect(posted).toEqual([{ scope: 'account' }]);
	});
});
