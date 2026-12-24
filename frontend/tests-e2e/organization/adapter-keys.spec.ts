import { API_BASE, authedTenantHeaders, expect, test } from '../fixtures/helpers';
import { expectNoA11yViolations } from '../a11y/axe-helper';
import type { ProviderCredentialStatus } from '#lib/types/providerCredentials.ts';

/**
 * /organization → Provider keys: the sealed key of a single-key adapter block
 * (decisions §659, §895), entered, replaced and removed on the page.
 *
 * What this pins is what only the browser can show: a saved key leaves the
 * field empty and appears in no response, the punch-out secret and its host go
 * together, and a key no provider uses can still be removed. The server rules
 * are pytest's; which providers are offered is
 * `lib/components/organization/adapterKeys.test.ts`.
 *
 * The provider itself is chosen on the page too (decisions §936).
 *
 * Every value is fake and nothing here calls a provider.
 */

type Page = import('@playwright/test').Page;

const FX_KEY = 'fake-e2e-fx-key-0001';
const FX_KEY_2 = 'fake-e2e-fx-key-0002';
const PUNCHOUT_SECRET = 'fake-e2e-punchout-secret-0001';
const KEEP = 'Leave blank to keep the stored value';

const jsonHeaders = async (page: Page) => ({
	...(await authedTenantHeaders(page)),
	'Content-Type': 'application/json'
});

async function patchSettings(page: Page, settings: Record<string, unknown>): Promise<void> {
	const resp = await page.request.patch(`${API_BASE}/api/organization`, {
		headers: await jsonHeaders(page),
		data: { settings }
	});
	expect(resp.status()).toBe(200);
}

async function stored(page: Page): Promise<ProviderCredentialStatus> {
	const resp = await page.request.get(`${API_BASE}/api/organization/credentials`, {
		headers: await authedTenantHeaders(page)
	});
	expect(resp.status()).toBe(200);
	return (await resp.json()) as ProviderCredentialStatus;
}

/** Drop the block's key and put its provider back to the built-in mock. Not for
 *  `qms`: any `settings.qms` block opts the tenant into the inspection sync. */
async function reset(page: Page, block: 'fx' | 'punchout' | 'peppol'): Promise<void> {
	await removeKey(page, block);
	await patchSettings(page, { [block]: { provider: 'mock' } });
}

async function removeKey(page: Page, block: 'fx' | 'punchout' | 'peppol' | 'qms'): Promise<void> {
	const resp = await page.request.delete(`${API_BASE}/api/organization/credentials/${block}`, {
		headers: await authedTenantHeaders(page)
	});
	expect(resp.status()).toBe(200);
}

const saved = (page: Page, block: string, method: 'PUT' | 'DELETE') =>
	page.waitForResponse(
		(r) =>
			r.url().endsWith(`/api/organization/credentials/${block}`) &&
			r.request().method() === method &&
			r.status() === 200
	);

test.describe('/organization provider keys', () => {
	test('a key is entered, replaced and removed, and never read back', async ({ page }) => {
		await patchSettings(page, { fx: { provider: 'openexchangerates' } });
		try {
			await page.goto('/organization?section=provider-keys');
			const field = page.getByTestId('adapter-keys-fx-secret');
			const save = page.getByTestId('adapter-keys-fx-save');
			await expect(field).toHaveValue('');

			// Nothing typed: said in place, and nothing sent.
			await save.click();
			await expect(page.getByTestId('adapter-keys-fx-error')).toContainText('Nothing to save');

			for (const key of [FX_KEY, FX_KEY_2]) {
				await field.fill(key);
				const put = saved(page, 'fx', 'PUT');
				await save.click();
				expect(await (await put).text()).not.toContain(key);
				await expect(field).toHaveValue('');
				await expect(field).toHaveAttribute('placeholder', KEEP);
				expect((await stored(page)).fx).toEqual(['api_key']);
			}

			await page.getByTestId('adapter-keys-fx-secret-clear').check();
			const removed = saved(page, 'fx', 'PUT');
			await save.click();
			await removed;
			await expect(page.getByTestId('adapter-keys-fx-secret-clear')).toHaveCount(0);
			expect((await stored(page)).fx).toEqual([]);
		} finally {
			await reset(page, 'fx');
		}
	});

	test('a provider is chosen, keyed, and turned off, which removes its key', async ({ page }) => {
		await reset(page, 'fx');
		try {
			await page.goto('/organization?section=provider-keys');
			const picker = page.getByTestId('adapter-provider-fx');
			const save = page.getByTestId('adapter-provider-fx-save');
			const drop = page.getByTestId('adapter-provider-fx-drop');
			const secret = page.getByTestId('adapter-keys-fx-secret');
			const providerSaved = () =>
				page.waitForResponse(
					(r) =>
						r.url().endsWith('/api/organization/adapter-providers/fx') &&
						r.request().method() === 'PUT' &&
						r.status() === 200
				);

			await expect(picker).toHaveValue('');
			await expect(secret).toHaveCount(0);

			await picker.selectOption('openexchangerates');
			const on = providerSaved();
			await save.click();
			await on;
			// The key field arrives with the provider that uses it.
			await secret.fill(FX_KEY);
			const put = saved(page, 'fx', 'PUT');
			await page.getByTestId('adapter-keys-fx-save').click();
			await put;
			expect((await stored(page)).fx).toEqual(['api_key']);

			// Said before the save is pressed, and gone if the choice is undone.
			await expect(drop).toHaveText('');
			await picker.selectOption('');
			await expect(drop).toContainText('removes the stored key');
			await picker.selectOption('openexchangerates');
			await expect(drop).toHaveText('');

			await picker.selectOption('');
			const off = providerSaved();
			await save.click();
			await off;
			await expect(secret).toHaveCount(0);
			await expect(page.getByTestId('adapter-keys-fx-remove')).toHaveCount(0);
			expect((await stored(page)).fx).toEqual([]);
		} finally {
			await reset(page, 'fx');
		}
	});

	test('a refusal is beside its field, and a key waits for the provider', async ({ page }) => {
		await reset(page, 'peppol');
		try {
			await page.goto('/organization?section=provider-keys');
			const picker = page.getByTestId('adapter-provider-peppol');
			const url = page.getByTestId('adapter-provider-peppol-gateway_url');
			const scheme = page.getByTestId('adapter-provider-peppol-sender_scheme');
			const save = page.getByTestId('adapter-provider-peppol-save');
			const note = page.getByTestId('adapter-provider-peppol-drop');
			const secret = page.getByTestId('adapter-keys-peppol-secret');

			await save.click();
			await expect(page.getByTestId('adapter-provider-peppol-error')).toContainText('not changed');

			await picker.selectOption('as4_gateway');
			await expect(note).toContainText('Save the provider first');
			await expect(secret).toHaveCount(0);

			await url.fill('https://ap.example.com/?key=1');
			await save.click();
			await expect(url).toHaveAttribute('aria-invalid', 'true');
			await expect(url).toBeFocused();
			await expect(url).toHaveAccessibleDescription(/web address/);
			await expect(scheme).not.toHaveAttribute('aria-invalid');

			await url.fill('http://localhost:9');
			await expect(url).not.toHaveAttribute('aria-invalid');
			await scheme.fill('9930');
			await save.click();
			await expect(scheme).toBeFocused();
			await expect(scheme).toHaveAttribute('aria-invalid', 'true');
			// With an error and the note showing, at phone width.
			await page.setViewportSize({ width: 390, height: 844 });
			await expectNoA11yViolations(page);
			await page.setViewportSize({ width: 1280, height: 720 });

			// A choice not saved yet outlives a look at another section.
			await page.goto('/organization?section=provider-keys');
			await picker.selectOption('as4_gateway');
			await url.fill('http://localhost:9');
			await page.getByRole('link', { name: 'Company Profile' }).click();
			await expect(url).toHaveCount(0);
			await page.goBack();
			await expect(url).toHaveValue('http://localhost:9');

			await save.click();
			await expect(secret).toBeVisible();
			await expect(note).toHaveText('');
			// A new address takes the key field away again until it is saved.
			await url.fill('http://localhost:10');
			await expect(secret).toHaveCount(0);
			await url.fill('http://localhost:9');
			await expect(secret).toBeVisible();
		} finally {
			await reset(page, 'peppol');
		}
	});

	test('the punch-out secret is saved only together with its supplier host', async ({ page }) => {
		await patchSettings(page, { punchout: { provider: 'cxml' } });
		try {
			await page.goto('/organization?section=provider-keys');
			const secret = page.getByTestId('adapter-keys-punchout-secret');
			const host = page.getByTestId('adapter-keys-punchout-host');
			const save = page.getByTestId('adapter-keys-punchout-save');
			const error = page.getByTestId('adapter-keys-punchout-error');

			await secret.fill(PUNCHOUT_SECRET);
			await save.click();
			await expect(error).toContainText('together');
			// Refused before anything was sent, so the typed secret is still there.
			await expect(secret).toHaveValue(PUNCHOUT_SECRET);
			expect((await stored(page)).punchout).toEqual([]);

			await host.fill('catalog.example.com');
			await expect(error).toHaveText('');
			const put = saved(page, 'punchout', 'PUT');
			await save.click();
			expect(await (await put).text()).not.toContain(PUNCHOUT_SECRET);
			await expect(secret).toHaveValue('');
			await expect(host).toHaveValue('');
			expect((await stored(page)).punchout).toEqual(['shared_secret', 'shared_secret_host']);
		} finally {
			await reset(page, 'punchout');
		}
	});

	test('a key an unfinished integration cannot use is only removable', async ({ page }) => {
		const put = await page.request.put(`${API_BASE}/api/organization/credentials/qms`, {
			headers: await jsonHeaders(page),
			data: { set: { api_key: 'fake-e2e-qms-key-0001' } }
		});
		expect(put.status()).toBe(200);
		try {
			await page.goto('/organization?section=provider-keys');
			const group = page.getByTestId('adapter-keys-qms');
			await expect(group).toContainText('not finished yet');
			await expect(group.locator('input')).toHaveCount(0);

			const remove = page.getByTestId('adapter-keys-qms-remove');
			await remove.click();
			await expect(remove).toHaveText('Confirm: remove stored key');
			const removed = saved(page, 'qms', 'DELETE');
			await remove.click();
			await removed;
			await expect(remove).toHaveCount(0);
			// The button is gone; focus stays in its group (WCAG 2.4.3).
			await expect(group).toBeFocused();
			expect((await stored(page)).qms).toEqual([]);
		} finally {
			await removeKey(page, 'qms');
		}
	});
});
