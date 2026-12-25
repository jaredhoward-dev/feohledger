import type { Page } from '@playwright/test';
import { expect, test } from '../fixtures/helpers';

/**
 * Settings suspended because a partner's team member who last wrote them
 * left (decisions §703).
 *
 *   - an admin with `suspended_config_count > 0` sees the banner, which opens
 *     the list;
 *   - the owner or an independent admin confirms an item again through a
 *     dialog that names the setting, its target, who last changed it and why
 *     it was paused (single sign-on with a stronger warning), and the list
 *     and the banner follow;
 *   - discarding a webhook says what is deleted, and the item goes;
 *   - a payment control such a person set is listed for review: still in
 *     force, never discarded, and the exception queue's segregation opt-out
 *     says it is treated as on (decisions §948);
 *   - anyone else sees the list without the actions, and is told who can
 *     confirm (the owner, by name).
 *
 * The suspension itself (which writes are tracked, what each reader refuses,
 * who may confirm or discard) is pinned by the backend's
 * `test_config_suspension.py` and `test_config_suspension_review.py`; here
 * `/api/auth/me` and the suspended-config routes are answered so the shared
 * worker workspace is left untouched.
 */

const WRITER = { written_by_name: 'Pat Staffer', written_by_email: 'pat@firm.example' };

const SSO = {
	id: '00000000-0000-4000-8000-000000000001',
	kind: 'sso',
	item_key: 'sso',
	label: 'oidc',
	target: 'https://idp.example.com/.well-known/openid-configuration',
	written_by_id: '00000000-0000-4000-8000-000000000002',
	...WRITER,
	suspended_at: '2026-12-01T10:00:00Z',
	suspended: true,
	reason: 'partner_staff_removed'
};

/** A live item someone who is not one of the workspace's own admins set. */
const LIVE_CREDENTIAL = {
	...SSO,
	id: '00000000-0000-4000-8000-000000000005',
	kind: 'credential',
	item_key: 'payments',
	label: 'payments',
	target: null,
	suspended_at: null,
	suspended: false,
	reason: null
};

const WEBHOOK = {
	...SSO,
	id: '00000000-0000-4000-8000-000000000003',
	kind: 'webhook',
	item_key: '00000000-0000-4000-8000-000000000004',
	label: 'hooks.example.com',
	target: 'https://hooks.example.com/in',
	reason: 'partner_detached'
};

/** A payment control whose writer left: live, listed for review (§948). */
const FLAGGED_THRESHOLD = {
	...SSO,
	id: '00000000-0000-4000-8000-000000000006',
	kind: 'control',
	item_key: 'cfo_approval_above',
	label: null,
	target: null,
	amount: '5000',
	currency: 'EUR',
	suspended_at: null,
	suspended: false,
	flagged: true
};

const FLAGGED_OPT_OUT = {
	...FLAGGED_THRESHOLD,
	id: '00000000-0000-4000-8000-000000000007',
	item_key: 'exception_segregation',
	target: 'off',
	amount: null,
	currency: null
};

const FLAGGED_RUN_OPT_OUT = {
	...FLAGGED_OPT_OUT,
	id: '00000000-0000-4000-8000-000000000008',
	item_key: 'run_segregation'
};

/** A switch from sandbox to live, and cards on the workspace's own keys. */
const FLAGGED_RAILS = {
	...FLAGGED_OPT_OUT,
	id: '00000000-0000-4000-8000-000000000009',
	item_key: 'payment_rail',
	target: null,
	rails: [
		{ rail: 'payments', provider: 'increase', environment: 'live', mode: 'record_only' },
		{ rail: 'cards', provider: 'nium', environment: 'sandbox', program: 'byok', region: 'ZA' }
	]
};

const OWNER = { owner_name: 'Olive Owner', owner_email: 'olive@client.example' };

async function answer(page: Page, items: object[], { canConfirm }: { canConfirm: boolean }) {
	let remaining = [...items] as { id: string }[];
	const list = () => ({ items: remaining, can_confirm: canConfirm, ...OWNER });
	await page.route(
		(url) => url.pathname === '/api/auth/me',
		async (route) => {
			const real = await route.fetch();
			const body = await real.json();
			await route.fulfill({
				response: real,
				json: {
					...body,
					suspended_config_count: (remaining as { suspended?: boolean }[]).filter(
						(i) => i.suspended
					).length,
					config_review_count: (remaining as { flagged?: boolean }[]).filter((i) => i.flagged)
						.length
				}
			});
		}
	);
	await page.route(
		(url) => url.pathname === '/api/organization/suspended-config',
		(route) => route.fulfill({ json: list() })
	);
	await page.route(
		(url) => /^\/api\/organization\/suspended-config\/[^/]+\/(confirm|discard)$/.test(url.pathname),
		async (route) => {
			const id = new URL(route.request().url()).pathname.split('/')[4];
			remaining = remaining.filter((i) => i.id !== id);
			await route.fulfill({ json: list() });
		}
	);
}

test.describe('suspended settings', () => {
	test('the banner opens the list and the owner confirms SSO through the dialog', async ({ page }) => {
		await answer(page, [SSO], { canConfirm: true });
		await page.goto('/');
		const banner = page.getByTestId('suspended-config-notice');
		await expect(banner).toContainText('1 setting is switched off');
		await banner.getByTestId('suspended-config-review').click();
		await expect(page).toHaveURL(/\/organization\/suspended-config$/);

		const item = page.getByTestId('suspended-config-item');
		await expect(item).toHaveCount(1);
		await expect(item).toContainText('Single sign-on');
		await expect(item.getByTestId('suspended-config-target')).toContainText(SSO.target);
		await expect(item.getByTestId('suspended-config-writer')).toHaveText(
			'Last changed by Pat Staffer (pat@firm.example)'
		);
		await item.getByRole('button', { name: 'Confirm again' }).click();

		const dialog = page.getByTestId('suspended-config-dialog');
		await expect(dialog).toHaveAttribute('data-action', 'confirm');
		await expect(page.getByRole('dialog', { name: 'Turn Single sign-on back on?' })).toBeVisible();
		await expect(dialog.getByTestId('suspended-config-dialog-target')).toHaveText(SSO.target);
		await expect(dialog.getByTestId('suspended-config-dialog-writer')).toHaveText(
			'Pat Staffer (pat@firm.example)'
		);
		await expect(dialog.getByTestId('suspended-config-dialog-reason')).toHaveText(
			"The partner team member who last changed it left the partner's team, so their access here ended."
		);
		await expect(dialog.getByTestId('suspended-config-sso-warning')).toContainText(
			'Turn it back on only if you know and trust this identity provider'
		);
		await dialog.getByTestId('suspended-config-dialog-submit').click();
		await expect(page.getByTestId('suspended-config-empty')).toBeVisible();
		await expect(page.getByTestId('suspended-config-notice')).toHaveCount(0);
	});

	test('a webhook is discarded after a dialog that says what goes', async ({ page }) => {
		await answer(page, [WEBHOOK], { canConfirm: true });
		await page.goto('/organization/suspended-config');
		const item = page.getByTestId('suspended-config-item');
		await expect(item).toHaveAttribute('data-kind', 'webhook');

		// Confirming first: the note about missed events, then cancel.
		await item.getByRole('button', { name: 'Confirm again' }).click();
		const dialog = page.getByTestId('suspended-config-dialog');
		await expect(dialog.getByTestId('suspended-config-webhook-note')).toContainText(
			'are not sent again automatically'
		);
		await expect(dialog.getByTestId('suspended-config-sso-warning')).toHaveCount(0);
		await dialog.getByRole('button', { name: 'Cancel' }).click();
		await expect(dialog).toHaveCount(0);

		await item.getByRole('button', { name: 'Discard' }).click();
		await expect(dialog).toHaveAttribute('data-action', 'discard');
		await expect(dialog.getByTestId('suspended-config-dialog-reason')).toContainText(
			'The partner stopped managing this workspace'
		);
		await expect(dialog.getByTestId('suspended-config-discard-body')).toHaveText(
			'The webhook and its delivery log are deleted.'
		);
		await expect(page.getByTestId('suspended-config-notice')).toHaveCount(1);
		await dialog.getByRole('button', { name: 'Discard setting' }).click();
		await expect(page.getByTestId('suspended-config-empty')).toBeVisible();
		// The banner follows once `/me` is read again.
		await expect(page.getByTestId('suspended-config-notice')).toHaveCount(0);
	});

	test('a working setting a partner-added person set is confirmed, never discarded', async ({
		page
	}) => {
		await answer(page, [LIVE_CREDENTIAL], { canConfirm: true });
		await page.goto('/organization/suspended-config');
		await expect(page.getByTestId('suspended-config-unconfirmed')).toHaveText(
			'Working, not yet confirmed'
		);
		// Nothing is paused, so no banner and no Discard.
		await expect(page.getByTestId('suspended-config-notice')).toHaveCount(0);
		const item = page.getByTestId('suspended-config-item');
		await expect(item).toHaveAttribute('data-kind', 'credential');
		await expect(item).not.toContainText('Suspended');
		await expect(item.getByRole('button', { name: 'Discard' })).toHaveCount(0);
		await item.getByRole('button', { name: 'Confirm', exact: true }).click();

		const dialog = page.getByTestId('suspended-config-dialog');
		await expect(
			page.getByRole('dialog', { name: 'Confirm Provider credentials as your own?' })
		).toBeVisible();
		await expect(dialog.getByTestId('suspended-config-dialog-reason')).toHaveCount(0);
		await expect(dialog).toContainText('It keeps working as configured');
		// The page rereads `/me` after a confirm; the test ends once it has.
		const meReread = page.waitForResponse((r) => new URL(r.url()).pathname === '/api/auth/me');
		await dialog.getByTestId('suspended-config-dialog-submit').click();
		await expect(page.getByTestId('suspended-config-empty')).toBeVisible();
		await meReread;
	});

	test("a leaver's payment controls are listed as still in force, and confirmed", async ({
		page
	}) => {
		await answer(page, [FLAGGED_THRESHOLD, FLAGGED_OPT_OUT], { canConfirm: true });
		await page.goto('/');
		const banner = page.getByTestId('suspended-config-notice');
		await expect(banner).toContainText('2 payment controls still apply but need your review');
		await expect(banner).not.toContainText('switched off');
		await banner.getByTestId('suspended-config-review').click();

		await expect(page.getByTestId('suspended-config-flagged')).toHaveText(
			'Still in force, to review'
		);
		await expect(page.getByTestId('suspended-config')).toContainText('are not suspended');
		const items = page.getByTestId('suspended-config-item');
		await expect(items).toHaveCount(2);
		await expect(items.getByRole('button', { name: 'Discard' })).toHaveCount(0);
		const threshold = items.filter({ hasText: 'CFO sign-off threshold for payments' });
		await expect(threshold.getByTestId('suspended-config-target')).toHaveText('Set to: €5,000.00');
		await expect(threshold.getByTestId('suspended-config-held-on')).toHaveCount(0);
		const optOut = items.filter({ hasText: 'Separation of duties on exceptions' });
		await expect(optOut.getByTestId('suspended-config-target')).toHaveText('Set to: Off');
		await expect(optOut.getByTestId('suspended-config-held-on')).toContainText(
			'treated as on until you confirm it'
		);

		const dialog = page.getByTestId('suspended-config-dialog');
		await optOut.getByRole('button', { name: 'Confirm', exact: true }).click();
		await expect(dialog).toContainText('To keep it on, do not confirm it.');
		await dialog.getByRole('button', { name: 'Cancel' }).click();
		await threshold.getByRole('button', { name: 'Confirm', exact: true }).click();
		await expect(dialog).toContainText('It keeps working as configured');
		await dialog.getByTestId('suspended-config-dialog-submit').click();
		await expect(items).toHaveCount(1);
		await expect(banner).toContainText('1 payment control still applies but needs your review');
	});

	test('a changed rail is shown in words, and the run opt-out as held on', async ({ page }) => {
		await answer(page, [FLAGGED_RAILS, FLAGGED_RUN_OPT_OUT], { canConfirm: true });
		await page.goto('/organization/suspended-config');
		const items = page.getByTestId('suspended-config-item');
		await expect(
			items.filter({ hasText: 'Payment and card providers' }).getByTestId('suspended-config-target')
		).toHaveText(
			'Set to: Payments: Increase · Production · Record only; ' +
				'Virtual cards: Nium · Sandbox (testing) · Bring Your Own Keys · South Africa'
		);
		const run = items.filter({ hasText: 'Separation of duties on payment runs' });
		await expect(run.getByTestId('suspended-config-held-on')).toContainText(
			'treated as on until you confirm it'
		);
		await run.getByRole('button', { name: 'Confirm', exact: true }).click();
		await expect(page.getByTestId('suspended-config-dialog')).toContainText(
			'one person can then create, approve and send a run'
		);
	});

	test('an admin who may not confirm sees who can', async ({ page }) => {
		await answer(page, [SSO], { canConfirm: false });
		await page.goto('/organization/suspended-config');
		await expect(page.getByTestId('suspended-config-item')).toHaveCount(1);
		await expect(page.getByTestId('suspended-config-cannot-confirm')).toHaveText(
			"Only the workspace's owner, Olive Owner (olive@client.example), or one of its own admins can confirm these settings."
		);
		await expect(page.getByRole('button', { name: 'Confirm again' })).toHaveCount(0);
		await expect(page.getByRole('button', { name: 'Discard' })).toHaveCount(0);
	});
});
