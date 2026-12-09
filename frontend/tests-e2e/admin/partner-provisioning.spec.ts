import { API_BASE, currentTenantSlug, expect, signInAndWait, test } from '../fixtures/helpers';

/**
 * Partner link provisioning — the consent side and the privilege boundary.
 *
 * Two-sided consent: a partner can only attach an org whose own admin minted a
 * link code. Minting is NOT a partner act, so it lives in Organization settings
 * (`POST /api/organization/partner-link-code`, any admin — decisions §574);
 * redeeming it (`POST /api/partner/children`) needs the operator-granted
 * partner capability on top of the admin role.
 *
 * A code consents to ONE named partner (decisions §679): the admin enters
 * that partner's workspace address. No e2e tenant is a partner, so a real mint
 * would be refused `partner_link_unknown_partner` — which the third spec holds
 * against the real backend — and the UI round trip stubs the mint.
 *
 * These specs assert (a) any admin mints a code naming a partner from
 * Organization → Join a partner, (b) a refusal is stated under the field from
 * its code, (c) the "Managed by" line, and (d) a workspace that is not a
 * partner cannot adopt anyone. The partner-side
 * round-trip (attach, re-parent guard, single use, detach, self-adopt) is held
 * by the backend pytest suite against two real tenants.
 */

test.describe('partner link provisioning (admin)', () => {
	test.use({ storageState: { cookies: [], origins: [] } });

	test.beforeEach(async ({ page }) => {
		await signInAndWait(page);
	});

	test('an admin mints a link code naming a partner from Organization settings', async ({
		page
	}) => {
		const posted: unknown[] = [];
		await page.route(
			(url) => url.pathname === '/api/organization/partner-link-code',
			(route) => {
				posted.push(route.request().postDataJSON());
				return route.fulfill({
					status: 200,
					json: { link_code: 'stubbed.partner-link-code', expires_in_minutes: 30 }
				});
			}
		);
		await page.goto('/organization?section=partner-link');
		await expect(page.getByRole('heading', { name: 'Join a partner' })).toBeVisible();
		await expect(page.getByTestId('link-code-panel')).toBeVisible();

		const generate = page.getByRole('button', { name: 'Generate link code' });
		// No address: the form says so and sends nothing.
		await generate.click();
		await expect(page.getByTestId('partner-link-failure')).toHaveText(
			"Enter your partner's workspace address."
		);
		expect(posted).toEqual([]);

		await page.getByLabel("Partner's workspace address").fill(' LedgerCo ');
		await generate.click();
		// Shown once in the shared SecretReveal dialog: focus moves into it, the
		// copy is acknowledged, and the code leaves the page on Done.
		const dialog = page.getByRole('dialog', { name: 'New link code' });
		await expect(dialog).toBeVisible();
		const minted = dialog.getByTestId('minted-link-code');
		await expect(minted).not.toBeEmpty();
		await expect(dialog.locator(':focus')).toHaveCount(1);
		await dialog.getByRole('button', { name: 'Done' }).click();
		await expect(page.getByTestId('minted-link-code')).toHaveCount(0);
		await expect(generate).toBeFocused();
		expect(posted).toEqual([{ partner_slug: 'ledgerco' }]);
	});

	test('an address that is not a partner is refused under the field, from its code', async ({
		page
	}) => {
		await page.goto('/organization?section=partner-link');
		// The real backend: no e2e tenant has partner access.
		await page.getByLabel("Partner's workspace address").fill(currentTenantSlug());
		await page.getByRole('button', { name: 'Generate link code' }).click();
		const failure = page.getByTestId('partner-link-failure');
		await expect(failure).toHaveText(
			'No partner workspace has that address. Check it with your partner: it is the first part of the address they sign in at.'
		);
		await expect(page.getByLabel("Partner's workspace address")).toHaveAttribute(
			'aria-invalid',
			'true'
		);
		await expect(page.getByTestId('minted-link-code')).toHaveCount(0);
	});

	test('the section says which partner manages this workspace', async ({ page }) => {
		await page.route(
			(url) => url.pathname === '/api/organization/partner',
			(route) => route.fulfill({ status: 200, json: { managed_by: 'Ledger & Co' } })
		);
		await page.goto('/organization?section=partner-link');
		await expect(page.getByTestId('partner-link-managed-by')).toHaveText('Managed by Ledger & Co');
	});

	test('a standalone workspace shows no "Managed by" line', async ({ page }) => {
		const read = page.waitForResponse(
			(r) => new URL(r.url()).pathname === '/api/organization/partner'
		);
		await page.goto('/organization?section=partner-link');
		expect(await (await read).json()).toEqual({ managed_by: null });
		await expect(page.getByTestId('partner-link-managed-by')).toHaveCount(0);
	});

	test('a refused mint is stated from its code, not the server English', async ({ page }) => {
		await page.route(
			(url) => url.pathname === '/api/organization/partner-link-code',
			(route) =>
				route.fulfill({
					status: 503,
					json: {
						detail: {
							code: 'partner_linking_disabled',
							message: 'server English',
							params: {}
						}
					}
				})
		);
		await page.goto('/organization?section=partner-link');
		await page.getByLabel("Partner's workspace address").fill('ledgerco');
		const generate = page.getByRole('button', { name: 'Generate link code' });
		await generate.click();
		const sentence =
			'Partner linking is not enabled on this platform yet, so no link code can be generated. Contact support (support@feohledger.com).';
		await expect(page.getByTestId('partner-link-failure')).toHaveText(sentence);
		await expect(generate).toHaveAccessibleDescription(sentence);
		await expect(page.getByTestId('minted-link-code')).toHaveCount(0);
	});

	test('a workspace that is not a partner cannot redeem a code', async ({ page }) => {
		const token = await page.evaluate(() => localStorage.getItem('auth_token'));
		const headers = {
			Authorization: `Bearer ${token}`,
			'X-Tenant-Slug': currentTenantSlug(),
			'Content-Type': 'application/json'
		};
		// It cannot even name itself as a partner (it is not one)…
		const mint = await page.request.post(`${API_BASE}/api/organization/partner-link-code`, {
			headers,
			data: { partner_slug: currentTenantSlug() }
		});
		expect(mint.status()).toBe(422);
		expect(((await mint.json()) as { detail: { code: string } }).detail.code).toBe(
			'partner_link_unknown_partner'
		);

		// …and redeeming anything is refused for the capability first.
		const attach = await page.request.post(`${API_BASE}/api/partner/children`, {
			headers,
			data: { link_code: 'x.y' }
		});
		expect(attach.status()).toBe(403);
		const body = (await attach.json()) as { detail: { code: string } };
		expect(body.detail.code).toBe('partner_capability_required');
	});
});

test.describe('partner link provisioning (clerk — not authorized)', () => {
	test.use({ storageState: { cookies: [], origins: [] } });

	test('a clerk cannot mint a link code or attach a child (403)', async ({ page, tenantClerk }) => {
		await signInAndWait(page, tenantClerk);
		const token = await page.evaluate(() => localStorage.getItem('auth_token'));
		const headers = {
			Authorization: `Bearer ${token}`,
			'X-Tenant-Slug': currentTenantSlug(),
			'Content-Type': 'application/json'
		};
		const mint = await page.request.post(`${API_BASE}/api/organization/partner-link-code`, {
			headers,
			data: { partner_slug: 'ledgerco' }
		});
		expect(mint.status()).toBe(403);
		const attach = await page.request.post(`${API_BASE}/api/partner/children`, {
			headers,
			data: { link_code: 'x.y' }
		});
		expect(attach.status()).toBe(403);
	});
});
