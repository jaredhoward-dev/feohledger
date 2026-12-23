import { expect, test } from '../fixtures/helpers';

/**
 * The invoice toolbar's dialogs are fetched when their button is pressed
 * (`ui/LazyDialog.svelte`, web bundle budget). A fetch that fails must say so
 * and recover, and the dialog must still return focus to the button that
 * opened it.
 */

/** Any script fetched from now on: hashed chunks in a build, sources in dev. */
const SCRIPTS = (url: URL) =>
	url.pathname.startsWith('/_app/immutable/') || url.pathname.startsWith('/src/lib/');

test.describe('dialogs fetched on demand', () => {
	test('a failed fetch is stated, Escape leaves it, and Retry opens the dialog', async ({
		page
	}) => {
		await page.goto('/invoices');
		const open = page.getByRole('button', { name: 'Advanced search' });
		await expect(open).toBeVisible();

		await page.route(SCRIPTS, (route) => route.abort());
		await open.click();
		const failure = page.getByRole('dialog').filter({ has: page.getByTestId('lazy-dialog-error') });
		await expect(failure).toBeVisible();
		await page.keyboard.press('Escape');
		await expect(failure).toHaveCount(0);
		await expect(open).toBeFocused();

		await open.click();
		await expect(failure).toBeVisible();
		await page.unroute(SCRIPTS);
		await failure.getByRole('button', { name: 'Retry' }).click();
		const dialog = page.getByRole('dialog', { name: 'Advanced search' });
		await expect(dialog.getByTestId('advanced-currency')).toBeVisible();

		await page.keyboard.press('Escape');
		await expect(dialog).toHaveCount(0);
		await expect(open).toBeFocused();
	});
});
