import { expect, test } from '../fixtures/helpers';

/**
 * `/profile` when the session is not one the person opened with their own
 * password (the workspace's single sign-on established it).
 *
 * **Name.** The account's name is changed only from the person's own session:
 * `PATCH /api/auth/me` answers `403 account_proof_required` to any other, and
 * `GET /api/auth/me` says beforehand which this session is
 * (`account_profile_editable`). The Account card then shows the name read-only
 * with who can change it, no field and no Save, so a person with no password is never
 * told to sign in with one. A refusal that arrives anyway is stated in a
 * sentence, never the raw code or the server's English.
 *
 * **Passkeys.** Such a session is listed only the passkeys this host can use,
 * so the list can be empty on an account that holds a passkey elsewhere. The
 * server still asks for a proof before adding one; its refusal is the cue for
 * the card to show the proof field it had no reason to show before.
 *
 * Both answers are mocked here: what the server answers to which session is
 * pinned in `backend/tests/test_account_profile_proof.py` and
 * `backend/tests/test_passkey_list_scope.py`.
 */
test.describe('/profile — a session the person did not open with their own password', () => {
	test('a refused rename is stated plainly', async ({ page }) => {
		await page.route('**/api/auth/me', async (route) => {
			if (route.request().method() !== 'PATCH') {
				await route.continue();
				return;
			}
			await route.fulfill({
				status: 403,
				contentType: 'application/json',
				body: JSON.stringify({
					detail: {
						code: 'account_proof_required',
						message:
							'Sign in with your own password or passkey to change your name or language.',
						params: {}
					}
				})
			});
		});

		await page.goto('/profile?section=account');
		const card = page.locator('section.card', { hasText: 'Account' });
		const nameInput = card.locator('input[autocomplete="name"]');
		await expect(nameInput).not.toHaveValue('');
		await nameInput.fill('Someone Else');
		await card.getByRole('button', { name: 'Save' }).click();

		await expect(
			page.getByText(
				"This needs a session you started with your own password, not your organization's sign-in provider. If you have a password, sign in again with it and try again. If you don't, ask a workspace administrator."
			)
		).toBeVisible();
		await expect(page.getByText('account_proof_required')).toHaveCount(0);
	});

	/** `/api/auth/me` as the server answers it, with the given fields changed. */
	async function meWith(page: import('@playwright/test').Page, patch: Record<string, unknown>) {
		let patched = 0;
		await page.route('**/api/auth/me', async (route) => {
			if (route.request().method() === 'PATCH') {
				patched += 1;
				await route.abort();
				return;
			}
			const response = await route.fetch();
			await route.fulfill({ response, json: { ...(await response.json()), ...patch } });
		});
		return () => patched;
	}

	test('a person with no password sees who manages their name, and no Save', async ({ page }) => {
		const patched = await meWith(page, { account_profile_editable: false, has_password: false });
		await page.goto('/profile?section=account');
		const card = page.locator('section.card', { hasText: 'Account' }).first();
		// The name is shown with the other read-only facts: no field, no Save.
		await expect(card.getByTestId('profile-name-readonly')).not.toHaveText('—');
		await expect(card.locator('input[autocomplete="name"]')).toHaveCount(0);
		await expect(card.getByTestId('profile-name-locked')).toHaveText(
			"Your name is managed by your organization's sign-in provider. Ask an administrator to change it. If you also belong to another workspace, an administrator can't change it, and without a password of your own you can't yet either."
		);
		await expect(card.getByRole('button', { name: 'Save' })).toHaveCount(0);
		expect(patched()).toBe(0);
	});

	test('a person whose password this workspace does not take is pointed where it works', async ({
		page
	}) => {
		await meWith(page, {
			account_profile_editable: false,
			has_password: true,
			password_sign_in_closed: true
		});
		await page.goto('/profile?section=account');
		const card = page.locator('section.card', { hasText: 'Account' }).first();
		await expect(card.getByTestId('profile-name-locked')).toHaveText(
			"Your name is managed by your organization's sign-in provider here. Ask an administrator to change it. If you also belong to another workspace, sign in there with your own password to change it yourself."
		);
		await expect(card.getByRole('button', { name: 'Save' })).toHaveCount(0);
	});

	test('a person with a password is told to sign in with it', async ({ page }) => {
		await meWith(page, {
			account_profile_editable: false,
			has_password: true,
			password_sign_in_closed: false
		});
		await page.goto('/profile?section=account');
		const card = page.locator('section.card', { hasText: 'Account' }).first();
		await expect(card.getByTestId('profile-name-locked')).toHaveText(
			'To change your name, sign in again with your own password, and your second factor if you have one.'
		);
		await expect(card.getByRole('button', { name: 'Save' })).toHaveCount(0);
	});

	test('the passkey card asks for a proof once the server does', async ({ page }) => {
		await page.route('**/api/auth/mfa/passkey', async (route) => {
			await route.fulfill({
				status: 200,
				contentType: 'application/json',
				body: JSON.stringify([])
			});
		});
		await page.route('**/api/auth/mfa/passkey/register', async (route) => {
			await route.fulfill({
				status: 400,
				contentType: 'application/json',
				body: JSON.stringify({
					detail: {
						code: 'step_up_failed',
						message:
							'Confirm your password, a current authenticator code, or a registered passkey to change your two-factor settings.',
						params: {}
					}
				})
			});
		});

		await page.goto('/profile?section=passkeys');
		const card = page.locator('section.card', { hasText: 'Passkeys' }).first();
		await expect(card.getByText('No passkeys yet')).toBeVisible();
		// Nothing on the account, as far as this session is shown: no proof field.
		await expect(card.locator('input[type="password"]')).toHaveCount(0);

		await card.getByRole('button', { name: 'Add a passkey' }).click();
		await expect(card.locator('input[type="password"]')).toBeVisible();
	});
});
