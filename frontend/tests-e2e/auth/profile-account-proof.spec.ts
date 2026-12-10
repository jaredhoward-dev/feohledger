import { expect, test } from '../fixtures/helpers';

/**
 * `/profile` when the session is not one the person opened with their own
 * password (the workspace's single sign-on established it).
 *
 * **Name.** The account's name is changed only from the person's own session:
 * `PATCH /api/auth/me` answers `403 account_proof_required` to any other. The
 * Account card states that in a sentence, never the raw code or the server's
 * English, and the stored name stays on screen.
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
				"This needs a session you started with your own password, not your company's single sign-on. Sign in again with your password, then try again."
			)
		).toBeVisible();
		await expect(page.getByText('account_proof_required')).toHaveCount(0);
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
