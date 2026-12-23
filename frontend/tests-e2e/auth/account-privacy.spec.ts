import type { Page, Route } from '@playwright/test';
import { ACME_BASE, expect, test } from '../fixtures/helpers';

/**
 * Profile → Account → **Your data**: the person's own "Download my data" and
 * "Delete my account" (`POST /api/auth/account/export`, `POST
 * /api/auth/account/erasure`; #614 Phase 5).
 *
 * Both endpoints are stubbed: a real export needs nothing faked but writes an
 * audit row per run, and a real erasure would delete the worker's seeded
 * admin. Their rules are pytest's (`test_privacy_two_workspaces.py`); this
 * pins what the page sends and what it does with each answer.
 *
 * The stubbed answers carry every field the route sends. `params` of the
 * blocked refusal, the step-up refusal and the success body are pinned whole
 * in `backend/tests/test_privacy_two_workspaces.py` and
 * `test_erasure_open_records.py`: a field that changes there changes here.
 */

async function stubMe(page: Page) {
	await page.route(
		(url) => url.pathname === '/api/auth/me',
		async (route) => {
			if (route.request().method() !== 'GET') return route.fallback();
			const real = await route.fetch();
			await route.fulfill({
				response: real,
				json: {
					...(await real.json()),
					has_password: true,
					password_sign_in_closed: false,
					mfa_enabled: false
				}
			});
		}
	);
}

const refusal = (code: string, params: Record<string, unknown> = {}, extra = {}) => ({
	detail: { code, message: 'server English', params, ...extra }
});

async function json(route: Route, status: number, body: unknown) {
	await route.fulfill({ status, contentType: 'application/json', body: JSON.stringify(body) });
}

async function openCard(page: Page) {
	await stubMe(page);
	await page.goto('/profile?section=account');
	const card = page.getByTestId('account-privacy');
	await expect(card).toContainText('Your account is yours');
	return card;
}

test.describe('/profile — Your data', () => {
	test('Download my data posts the step-up and saves the file', async ({ page }) => {
		const posted: unknown[] = [];
		await page.route(
			(url) => url.pathname === '/api/auth/account/export',
			(route) => {
				posted.push(route.request().postDataJSON());
				return route.fulfill({
					status: 200,
					contentType: 'application/json',
					headers: { 'Content-Disposition': 'attachment; filename="account-x.json"' },
					body: JSON.stringify({ export: 'account', data: {} })
				});
			}
		);
		const card = await openCard(page);
		await card.getByTestId('account-export-open').click();
		const dialog = page.getByRole('dialog', { name: 'Download my data?' });
		await dialog.getByLabel('Your password').fill('demo');
		const download = page.waitForEvent('download');
		await dialog.getByTestId('account-step-up-confirm').click();
		expect((await download).suggestedFilename()).toBe('account-data.json');
		await expect(dialog).toHaveCount(0);
		await expect(page.getByText('Your data was downloaded.')).toBeVisible();
		expect(posted).toEqual([{ step_up: { password: 'demo' } }]);
	});

	test('a session that cannot prove the account is told so, in the dialog', async ({ page }) => {
		await page.route(
			(url) => url.pathname === '/api/auth/account/export',
			(route) => json(route, 403, refusal('account_proof_required'))
		);
		const card = await openCard(page);
		await card.getByTestId('account-export-open').click();
		const dialog = page.getByRole('dialog', { name: 'Download my data?' });
		await dialog.getByLabel('Your password').fill('demo');
		await dialog.getByTestId('account-step-up-confirm').click();
		const error = dialog.getByTestId('account-step-up-error');
		await expect(error).toContainText('This needs a session you started with your own password');
		await expect(error).not.toContainText('server English');
		await expect(dialog).toBeVisible();
	});

	test('Delete my account lists what still holds the account before asking for a password', async ({
		page
	}) => {
		const posted: unknown[] = [];
		await page.route(
			(url) => url.pathname === '/api/auth/account/erasure',
			(route) => {
				posted.push(route.request().postDataJSON());
				return json(
					route,
					409,
					refusal('account_erasure_blocked', {
						blockers: [
							{
								kind: 'workspace_member',
								name: 'Acme Corp',
								slug: 'acme',
								is_owner: false,
								sign_in_url: 'javascript:alert(1)'
							},
							{ kind: 'workspace_owner', name: 'Globex', slug: 'globex' },
							{ kind: 'last_admin', name: 'Initech', slug: 'initech' }
						],
						deferrals: []
					})
				);
			}
		);
		const card = await openCard(page);
		await card.getByTestId('account-erase-open').click();
		const blocked = card.getByTestId('account-erase-blocked');
		await expect(blocked).toContainText("Your account can't be deleted yet:");
		await expect(blocked).toContainText('Acme Corp: you are still a member.');
		await expect(blocked).toContainText('Globex: you own it.');
		await expect(blocked).toContainText('Initech: you are its last admin.');
		await expect(blocked).not.toContainText('server English');
		// A link that is not a workspace's http(s) sign-in page is never drawn.
		await expect(blocked.getByRole('link')).toHaveCount(0);
		// No password was asked for, and none was sent.
		await expect(page.getByRole('dialog')).toHaveCount(0);
		expect(posted).toEqual([{ confirm: true }]);
	});

	test('open records that still name the person are counted, with the way out', async ({
		page
	}) => {
		const posted: unknown[] = [];
		await page.route(
			(url) => url.pathname === '/api/auth/account/erasure',
			(route) => {
				posted.push(route.request().postDataJSON());
				return json(
					route,
					409,
					refusal('account_erasure_blocked', {
						blockers: [
							{ kind: 'open_invoices', count: 2, name: 'Acme Corp', slug: 'acme' },
							{ kind: 'open_approvals', count: 1, name: 'Acme Corp', slug: 'acme' },
							// A kind this build does not know is left out, not half-stated.
							{ kind: 'open_something_else', count: 7, name: 'Acme Corp', slug: 'acme' },
							// Workspaces that ended the membership and whose records still
							// name the person: a deferral answers for each blocker's
							// workspace, and for no other.
							{ kind: 'open_exceptions', count: 1, name: 'Globex', slug: 'globex' },
							{ kind: 'open_payment_runs', count: 3, name: 'Initech', slug: 'initech' }
						],
						deferrals: [
							{
								name: 'Acme Corp',
								slug: 'acme',
								recorded: true,
								answer_due: '2027-01-12',
								extended: false,
								extension_reason: null
							},
							{
								name: 'Globex',
								slug: 'globex',
								recorded: true,
								answer_due: '2027-03-12',
								extended: true,
								extension_reason: 'The carrier disputes this invoice.'
							},
							{
								name: 'Initech',
								slug: 'initech',
								recorded: false,
								answer_due: null,
								extended: false,
								extension_reason: null
							}
						]
					})
				);
			}
		);
		const card = await openCard(page);
		await card.getByTestId('account-erase-open').click();
		const blocked = card.getByTestId('account-erase-blocked');
		await expect(blocked).toContainText("Your account can't be deleted yet:");
		await expect(blocked).toContainText(
			'Acme Corp: 2 unpaid invoices you entered, changed or approved.'
		);
		await expect(blocked).toContainText('Acme Corp: 1 invoice is waiting on you.');
		await expect(blocked).toContainText(
			'Globex: 1 open payment hold raised by something you did.'
		);
		await expect(blocked).toContainText(
			"Initech: 3 payment runs you created aren't finished."
		);
		await expect(blocked.getByRole('list').first().getByRole('listitem')).toHaveCount(4);
		// When each workspace's answer is due, only as the server dated it (§867).
		const answers = card.getByTestId('account-erase-deferrals').getByRole('listitem');
		await expect(answers).toHaveCount(3);
		await expect(answers.nth(0)).toContainText('Acme Corp: your request was received');
		await expect(answers.nth(0)).toContainText('Jan 12, 2027');
		await expect(answers.nth(1)).toContainText('extended the time to answer to Mar 12, 2027');
		await expect(answers.nth(1)).toContainText('The carrier disputes this invoice.');
		await expect(answers.nth(2)).toContainText('Initech: your request could not be recorded');
		await expect(answers.nth(2)).not.toContainText('2027');
		await expect(card.getByTestId('account-erase-rights')).toContainText(
			'right to complain to a data protection supervisory authority'
		);
		await expect(card.getByTestId('account-erase-way-out')).toContainText(
			'an admin of the workspace can deactivate you, which ends your access at once'
		);
		await expect(blocked).not.toContainText('server English');
		await expect(blocked.getByRole('link')).toHaveCount(0);
		// Stated before any password is asked for.
		await expect(page.getByRole('dialog')).toHaveCount(0);
		expect(posted).toEqual([{ confirm: true }]);
	});

	test('with something else in the way too, says no workspace was sent the request', async ({
		page
	}) => {
		await page.route(
			(url) => url.pathname === '/api/auth/account/erasure',
			(route) =>
				json(
					route,
					409,
					refusal('account_erasure_blocked', {
						blockers: [
							{ kind: 'open_invoices', count: 2, name: 'Acme Corp', slug: 'acme' },
							{ kind: 'last_admin', name: 'Initech', slug: 'initech' }
						],
						deferrals: []
					})
				)
		);
		const card = await openCard(page);
		await card.getByTestId('account-erase-open').click();
		await expect(card.getByTestId('account-erase-not-sent')).toContainText(
			'your request was not sent to any workspace'
		);
		await expect(card.getByTestId('account-erase-deferrals')).toHaveCount(0);
		await expect(card.getByTestId('account-erase-rights')).toHaveCount(0);
	});

	test('a blocker in a workspace still joined links to that workspace’s sign-in page', async ({
		page
	}) => {
		await page.route(
			(url) => url.pathname === '/api/auth/account/erasure',
			(route) =>
				json(
					route,
					409,
					refusal('account_erasure_blocked', {
						blockers: [
							{
								kind: 'workspace_member',
								name: 'Acme Corp',
								slug: 'acme',
								is_owner: false,
								sign_in_url: `${ACME_BASE}/login`
							}
						],
						deferrals: []
					})
				)
		);
		const card = await openCard(page);
		await card.getByTestId('account-erase-open').click();
		await expect(
			card.getByTestId('account-erase-blocked').getByRole('link', { name: 'Sign in to Acme Corp' })
		).toHaveAttribute('href', `${ACME_BASE}/login?resume=1`);
	});

	test('a session that cannot prove the account is told so on the card, with no password asked', async ({
		page
	}) => {
		await page.route(
			(url) => url.pathname === '/api/auth/account/erasure',
			(route) => json(route, 403, refusal('account_proof_required'))
		);
		const card = await openCard(page);
		const open = card.getByTestId('account-erase-open');
		await open.click();
		const error = card.getByTestId('account-erase-error');
		await expect(error).toContainText('This needs a session you started with your own password');
		await expect(error).not.toContainText('server English');
		await expect(page.getByRole('dialog')).toHaveCount(0);
		await expect(open).toHaveText('Delete my account…');
	});

	test('a workspace joined between the check and the confirmation goes back to the list', async ({
		page
	}) => {
		await page.route(
			(url) => url.pathname === '/api/auth/account/erasure',
			(route) => {
				const body = route.request().postDataJSON() as { step_up?: unknown };
				return body.step_up
					? json(route, 409, refusal('account_erasure_blocked', { blockers: [], deferrals: [] }))
					: json(route, 403, refusal('account_step_up_required', {}, { needs: ['password'] }));
			}
		);
		const card = await openCard(page);
		await card.getByTestId('account-erase-open').click();
		const dialog = page.getByRole('dialog', { name: 'Delete your account?' });
		await dialog.getByLabel('Your password').fill('demo');
		await dialog.getByTestId('account-step-up-confirm').click();
		await expect(dialog).toHaveCount(0);
		await expect(card.getByTestId('account-erase-blocked')).toContainText(
			'Something changed while this was checked. Try again.'
		);
		await expect(page).toHaveURL(/\/profile/);
	});

	test('with nothing holding it, deleting asks for the password, then lands on sign-in', async ({
		page
	}) => {
		const posted: { confirm?: boolean; step_up?: unknown }[] = [];
		await page.route(
			(url) => url.pathname === '/api/auth/account/erasure',
			(route) => {
				const body = route.request().postDataJSON() as { step_up?: unknown };
				posted.push(body);
				if (!body.step_up) {
					return json(
						route,
						403,
						refusal('account_step_up_required', {}, { needs: ['password'] })
					);
				}
				return json(route, 200, {
					status: 'completed',
					completed_at: '2026-12-12T09:30:00+00:00',
					passkeys_deleted: 0,
					sessions_revoked: 1,
					documents_failed: 0,
					orphaned_objects_failed: 0
				});
			}
		);
		const card = await openCard(page);
		await card.getByTestId('account-erase-open').click();
		const dialog = page.getByRole('dialog', { name: 'Delete your account?' });
		await expect(dialog).toContainText('It cannot be undone.');
		// Nothing is deleted until the dialog is confirmed with the password.
		expect(posted).toEqual([{ confirm: true }]);
		await dialog.getByLabel('Your password').fill('demo');
		await dialog.getByTestId('account-step-up-confirm').click();
		await expect(page).toHaveURL(/\/login\?reason=account_deleted$/);
		await expect(page.getByText('Your account has been deleted.')).toBeVisible();
		expect(await page.evaluate(() => localStorage.getItem('auth_token'))).toBeNull();
		expect(posted[1]).toEqual({ confirm: true, step_up: { password: 'demo' } });
	});
});
