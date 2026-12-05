import { expectNoA11yViolations } from '../a11y/axe-helper';
import { expect, NO_TENANT_BASE, test } from '../fixtures/helpers';
import { acceptSignupTerms, captchaEvent, fillSignupForm, stubCaptcha } from './captchaStub';

/**
 * The signup form enforces the server's rules before the server has to, and
 * puts the server's refusals next to the field they are about (issue #635,
 * finding 17).
 *
 * The rules mirrored here are `backend/app/schemas/signup.py` (both names at
 * least two characters) and `backend/app/utils/slug.py::validate_slug_format`
 * (starts with a letter; no trailing or doubled hyphen). The captcha stub is
 * used only for its endpoint stubs; the sitekey it turns on is answered by a
 * solved widget where a test submits.
 */

test.use({ storageState: { cookies: [], origins: [] }, baseURL: NO_TENANT_BASE });

test.beforeEach(async ({ page }) => {
	await page.addInitScript(() => {
		try {
			localStorage.setItem('feoh_consent_choice', 'accepted');
		} catch {
			// about:blank — ignore
		}
	});
});

const FORM = { company: 'Rules Co', slug: 'rulesco', name: 'Rules Admin', email: 'rules@example.com' };

test('a workspace address that starts with a digit or hyphen is refused at once, in words, with no request', async ({
	page
}) => {
	const checks: string[] = [];
	page.on('request', (r) => {
		if (new URL(r.url()).pathname === '/api/signup/slug-check') checks.push(r.url());
	});
	await page.goto('/signup');
	const slug = page.getByLabel('Workspace URL');
	const submit = page.getByRole('button', { name: 'Send verification email' });

	for (const bad of ['9lives', '-acme']) {
		await slug.fill(bad);
		await expect(page.locator('#slug-hint')).toHaveText('Must start with a letter.');
		await expect(slug).toHaveAttribute('aria-invalid', 'true');
		await expect(submit).toBeDisabled();
	}

	// Fixing it clears the refusal and goes on to the availability check.
	await slug.fill('lives9');
	await expect(slug).toHaveAttribute('aria-invalid', 'false');
	await expect(page.locator('small.hint.ok, small.hint.bad')).toBeVisible();
	expect(checks.every((u) => !/slug=(9lives|-acme)/.test(u))).toBe(true);
});

for (const [value, message] of [
	['acme-', "Can't end with a hyphen."],
	['ac--me', "Can't have two hyphens in a row."]
] as const) {
	test(`"${value}" is refused by the form's own rule, not a round trip`, async ({ page }) => {
		const checks: string[] = [];
		page.on('request', (r) => {
			if (new URL(r.url()).pathname === '/api/signup/slug-check') checks.push(r.url());
		});
		await page.goto('/signup');
		await page.getByLabel('Workspace URL').fill(value);
		await expect(page.locator('#slug-hint')).toHaveText(message);
		await expect(page.getByRole('button', { name: 'Send verification email' })).toBeDisabled();
		expect(checks).toEqual([]);
	});
}

test('a one-character company or person name is stopped by the browser before it is sent', async ({
	page
}) => {
	const { submissions } = await stubCaptcha(page);
	await page.goto('/signup');
	await fillSignupForm(page, { ...FORM, company: 'A', name: 'B' });
	await expect(page.locator('small.hint.ok')).toBeVisible();
	await page.getByRole('button', { name: 'Send verification email' }).click();

	for (const label of ['Company name', 'Your name']) {
		expect(
			await page.getByLabel(label).evaluate((el) => (el as HTMLInputElement).validity.tooShort)
		).toBe(true);
	}
	await expect(page.getByRole('heading', { name: 'Check your email' })).toHaveCount(0);
	expect(submissions).toHaveLength(0);
});

test('a taken address (409) is shown on the address field, which takes focus', async ({ page }) => {
	await stubCaptcha(page, {
		start: () => ({ status: 409, json: { detail: "'rulesco' is already taken." } })
	});
	await page.goto('/signup');
	await fillSignupForm(page, FORM);
	await expect(page.locator('small.hint.ok')).toBeVisible();
	await page.evaluate(() => (window as unknown as { __solveCaptcha: (t: string) => void }).__solveCaptcha('t'));
	await page.getByRole('button', { name: 'Send verification email' }).click();

	const slug = page.getByLabel('Workspace URL');
	await expect(page.locator('#slug-hint')).toHaveText("'rulesco' is already taken.");
	await expect(slug).toHaveAttribute('aria-invalid', 'true');
	// The host suffix is part of the description, so a screen reader hears
	// which address the slug becomes.
	await expect(slug).toHaveAttribute('aria-describedby', 'slug-suffix slug-hint');
	await expect(slug).toBeFocused();
	// Not repeated in the banner at the top.
	await expect(page.locator('.error')).toHaveCount(0);
});

test('a validation refusal (422) lands under the field it names; an unplaceable one stays in the banner', async ({
	page
}) => {
	await stubCaptcha(page, {
		start: (n) =>
			n === 1
				? {
						status: 422,
						json: {
							detail: [
								{
									loc: ['body', 'admin_name'],
									type: 'string_too_short',
									msg: 'String should have at least 2 characters',
									ctx: { min_length: 2 }
								}
							]
						}
					}
				: { status: 422, json: { detail: 'Enter a valid email address.' } }
	});
	await page.goto('/signup');
	await fillSignupForm(page, FORM);
	await expect(page.locator('small.hint.ok')).toBeVisible();
	const solve = () =>
		page.evaluate(() => (window as unknown as { __solveCaptcha: (t: string) => void }).__solveCaptcha('t'));
	await solve();
	const submit = page.getByRole('button', { name: 'Send verification email' });
	await submit.click();

	const name = page.getByLabel('Your name');
	const nameError = page.locator('#signup-name-error');
	// In the reader's language, not Pydantic's "String should have…".
	await expect(nameError).toHaveText('Must be at least 2 characters.');
	await expect(name).toHaveAttribute('aria-invalid', 'true');
	await expect(name).toHaveAttribute('aria-describedby', 'signup-name-error');
	await expect(name).toBeFocused();
	await expect(page.locator('.error')).toHaveCount(0);
	await expectNoA11yViolations(page);
	// The label is still just the label: the error is the field's description.
	await expect(page.getByRole('textbox', { name: 'Your name', exact: true })).toBeVisible();

	// Editing the field clears its error.
	await name.fill('Rules Admin');
	await expect(nameError).toHaveCount(0);
	await expect(name).not.toHaveAttribute('aria-invalid', 'true');

	// A plain-string refusal names no field: it goes in the banner.
	await solve();
	await submit.click();
	await expect(page.locator('.error')).toHaveText('Enter a valid email address.');
});

test('submitting inside the slug check\'s pause still applies the address rule', async ({ page }) => {
	const { submissions } = await stubCaptcha(page);
	await page.goto('/signup');
	await fillSignupForm(page, { ...FORM, slug: 'rules-' });
	// Straight from typing to Enter: the debounced check has not run yet.
	await page.getByLabel('Email').press('Enter');
	await expect(page.locator('#slug-hint')).toHaveText("Can't end with a hyphen.");
	await expect(page.getByLabel('Workspace URL')).toBeFocused();
	expect(submissions).toHaveLength(0);
});

test('a 422 naming the slug lands on the address field; items naming no field stay in the banner beside it', async ({
	page
}) => {
	await stubCaptcha(page, {
		start: () => ({
			status: 422,
			json: {
				detail: [
					{ loc: ['body', 'slug'], type: 'value_error', msg: "'admin' is reserved and cannot be used." },
					{ loc: ['body', 'locale'], type: 'string_too_long', msg: 'too long', ctx: { max_length: 16 } }
				]
			}
		})
	});
	await page.goto('/signup');
	await fillSignupForm(page, FORM);
	await expect(page.locator('small.hint.ok')).toBeVisible();
	await page.evaluate(() => (window as unknown as { __solveCaptcha: (t: string) => void }).__solveCaptcha('t'));
	await page.getByRole('button', { name: 'Send verification email' }).click();

	const slug = page.getByLabel('Workspace URL');
	await expect(page.locator('#slug-hint')).toHaveText("'admin' is reserved and cannot be used.");
	await expect(slug).toHaveAttribute('aria-invalid', 'true');
	await expect(slug).toBeFocused();
	// The left-over keeps its field name, since it is shown away from any field.
	await expect(page.locator('.error')).toHaveText('locale: Must be at most 16 characters.');
});

/**
 * The server's refusals are CODED (`backend/app/api/signup.py`, issue #635
 * finding 18): each carries `params.field`, which puts it under its field, and
 * its code, from which it is stated in the reader's language — never the
 * server's English, and never the word "slug". The bodies below are exactly
 * what `coded_refusal` serializes; the backend half is pinned in
 * `backend/tests/test_signup.py`.
 */
test.describe('coded refusals, read in German', () => {
	test.beforeEach(async ({ page }) => {
		await page.addInitScript(() => {
			try {
				localStorage.setItem('feoh_locale', 'de');
			} catch {
				// about:blank — ignore
			}
		});
	});

	const refusal = (code: string, message: string, params: Record<string, string>) => ({
		detail: { code, message, params }
	});

	test('each lands on its field, in German, and the form sends the locale for the emails', async ({
		page
	}) => {
		const { submissions } = await stubCaptcha(page, {
			start: (n) =>
				[
					{
						status: 409,
						json: refusal('slug_taken', "'rulesco' is already taken.", {
							field: 'slug',
							slug: 'rulesco'
						})
					},
					{
						status: 422,
						json: refusal('signup_email_invalid', 'Enter a valid email address.', {
							field: 'admin_email'
						})
					},
					{
						status: 422,
						json: refusal('signup_name_has_link', "Your name can't contain a web or email address.", {
							field: 'admin_name'
						})
					}
				][n - 1]
		});
		await page.goto('/signup');
		await page.locator('#signup-company').fill(FORM.company);
		await page.locator('#signup-slug').fill(FORM.slug);
		await page.locator('#signup-name').fill(FORM.name);
		await page.locator('#signup-email').fill(FORM.email);
		await acceptSignupTerms(page);
		await expect(page.locator('small.hint.ok')).toBeVisible();
		const submit = page.locator('form.signup-form button[type="submit"]');
		const send = async () => {
			await captchaEvent(page, 'solve', 't');
			await submit.click();
		};

		await send();
		await expect(page.locator('#slug-hint')).toHaveText(
			'„rulesco“ ist bereits vergeben. Wählen Sie eine andere Arbeitsbereichsadresse.'
		);
		await expect(page.locator('#signup-slug')).toBeFocused();
		await expect(page.locator('.error')).toHaveCount(0);
		expect(submissions[0].locale).toBe('de');

		await page.locator('#signup-slug').fill('rulesco2');
		await expect(page.locator('small.hint.ok')).toBeVisible();
		await send();
		await expect(page.locator('#signup-email-error')).toHaveText(
			'Geben Sie eine gültige E-Mail-Adresse ein.'
		);
		await expect(page.locator('#signup-email')).toBeFocused();

		await send();
		await expect(page.locator('#signup-name-error')).toHaveText(
			'Ihr Name darf keine Web- oder E-Mail-Adresse enthalten.'
		);
		await expect(page.locator('#signup-name')).toBeFocused();
		await expect(page.locator('.error')).toHaveCount(0);
		await expect(page.locator('body')).not.toContainText(/slug/i);
	});

	test('the live address check states its refusal in German too', async ({ page }) => {
		await stubCaptcha(page);
		// Registered after the stub's own slug-check route, so it answers first.
		await page.route(
			(url) => url.pathname === '/api/signup/slug-check',
			(route) =>
				route.fulfill({
					json: {
						slug: 'support',
						available: false,
						reason: "'support' is reserved and cannot be used.",
						code: 'slug_reserved'
					}
				})
		);
		await page.goto('/signup');
		await page.locator('#signup-slug').fill('support');
		await expect(page.locator('#slug-hint')).toHaveText(
			'„support“ ist reserviert. Wählen Sie eine andere Arbeitsbereichsadresse.'
		);
	});

	test('an address resting after a workspace closure is "unavailable for a while", not taken', async ({
		page
	}) => {
		// The held slug is one more code on the slug-check's single `code` field
		// (`utils/slug.SLUG_HELD`, decisions §306) — no separate field to read.
		await stubCaptcha(page);
		await page.route(
			(url) => url.pathname === '/api/signup/slug-check',
			(route) =>
				route.fulfill({
					json: {
						slug: 'oldco',
						available: false,
						reason: "'oldco' belonged to a workspace that was closed recently.",
						code: 'signup_slug_held'
					}
				})
		);
		await page.goto('/signup');
		await page.locator('#signup-slug').fill('oldco');
		await expect(page.locator('#slug-hint')).toHaveText(
			'Diese Workspace-Adresse gehörte zu einem Workspace, der kürzlich geschlossen wurde, und ist eine Zeit lang nicht verfügbar. Wählen Sie eine andere Adresse.'
		);
	});

	test('the confirmation is written in German from the address it went to', async ({ page }) => {
		await stubCaptcha(page);
		await page.goto('/signup');
		await page.locator('#signup-company').fill(FORM.company);
		await page.locator('#signup-slug').fill(FORM.slug);
		await page.locator('#signup-name').fill(FORM.name);
		await page.locator('#signup-email').fill(FORM.email);
		await acceptSignupTerms(page);
		await expect(page.locator('small.hint.ok')).toBeVisible();
		await captchaEvent(page, 'solve', 't');
		await page.locator('form.signup-form button[type="submit"]').click();
		// The stub's `message` is English; the page states its own.
		await expect(page.locator('p.lead')).toHaveText(
			`Wir haben einen Bestätigungslink an ${FORM.email} gesendet. Klicken Sie innerhalb von 24 Stunden darauf, um Ihren Arbeitsbereich fertig einzurichten.`
		);
	});

	// The shared limiter's 429 (`backend/app/services/rate_limit.py`) is coded
	// `rate_limited` with the Retry-After wait as a param, so it is stated in
	// German too — in the banner, since it is about no one field — and the
	// wait is said in whole minutes, rounded up. The body is exactly what the
	// limiter serializes (pinned in backend/tests/test_rate_limit_security.py).
	test('a rate-limited submit says how long to wait, in German, in the banner', async ({
		page
	}) => {
		await stubCaptcha(page, {
			start: () => ({
				status: 429,
				json: {
					detail: {
						code: 'rate_limited',
						message: 'Too many requests. Please wait 1790 seconds before trying again.',
						params: { retry_after_seconds: 1790 }
					}
				}
			})
		});
		await page.goto('/signup');
		await page.locator('#signup-company').fill(FORM.company);
		await page.locator('#signup-slug').fill(FORM.slug);
		await page.locator('#signup-name').fill(FORM.name);
		await page.locator('#signup-email').fill(FORM.email);
		await acceptSignupTerms(page);
		await expect(page.locator('small.hint.ok')).toBeVisible();
		await captchaEvent(page, 'solve', 't');
		await page.locator('form.signup-form button[type="submit"]').click();

		await expect(page.locator('.error')).toHaveText(
			'Zu viele Versuche. Warten Sie 30 Minuten und versuchen Sie es dann erneut.'
		);
		await expect(page.locator('body')).not.toContainText('Too many requests');
		// Nothing was refused on a field: every field keeps its value, none is marked.
		await expect(page.locator('#signup-slug')).toHaveValue(FORM.slug);
		await expect(page.locator('[aria-invalid="true"]')).toHaveCount(0);
	});
});

test.describe('the Terms / Privacy accept box', () => {
	test('submitting unticked says so in the app\'s words, focuses the box and sends nothing', async ({
		page
	}) => {
		// `aria-required`, not `required`: a native `required` on a form without
		// `novalidate` let the browser block the submit first with its own
		// bubble, in the browser's language, so the localized message, the
		// `aria-invalid` and the alert never ran.
		const { submissions } = await stubCaptcha(page);
		await page.goto('/signup');
		await page.getByLabel('Company name').fill(FORM.company);
		await page.getByLabel('Workspace URL').fill(FORM.slug);
		await page.getByLabel('Your name').fill(FORM.name);
		await page.getByLabel('Email').fill(FORM.email);
		await expect(page.locator('small.hint.ok')).toBeVisible();
		const box = page.locator('#signup-legal-accept');
		await expect(box).not.toHaveAttribute('required');
		await expect(box).toHaveAttribute('aria-required', 'true');

		await page.getByRole('button', { name: 'Send verification email' }).click();
		await expect(page.locator('#signup-legal-accept-error')).toHaveText(
			'Tick the box to accept the Terms of Service and Privacy Policy.'
		);
		await expect(page.locator('#signup-legal-accept-error')).toHaveAttribute('role', 'alert');
		await expect(box).toHaveAttribute('aria-invalid', 'true');
		await expect(box).toBeFocused();
		expect(await box.evaluate((el) => (el as HTMLInputElement).validity.valid)).toBe(true);
		expect(submissions).toHaveLength(0);
	});

	test('the consent sentence flows as one paragraph beside the box, not a stack of rows', async ({
		page
	}) => {
		// AuthShell lays every form label out as a column flex; on this label
		// that put each text run and link of the sentence on its own row.
		await stubCaptcha(page);
		await page.goto('/signup');
		const consent = page.locator('.legal-consent');
		const label = consent.locator('label');
		await expect(label).toHaveCSS('display', 'block');
		const labelBox = await label.boundingBox();
		const terms = await consent.getByRole('link', { name: 'Terms of Service' }).boundingBox();
		const privacy = await consent.getByRole('link', { name: 'Privacy Policy' }).boundingBox();
		const lineHeight = await label.evaluate((el) => parseFloat(getComputedStyle(el).lineHeight));
		expect(labelBox && terms && privacy).toBeTruthy();
		// "I agree to the Terms of Service" is one line: the link continues the
		// first line rather than starting a row of its own.
		expect(Math.abs(terms!.y - labelBox!.y)).toBeLessThan(lineHeight / 2);
		expect(terms!.x).toBeGreaterThan(labelBox!.x + 10);
		// Privacy is on that line too, or the next one where the sentence wraps
		// at a narrow width — stacked, it was the fourth row down.
		expect(privacy!.y - labelBox!.y).toBeLessThan(lineHeight * 1.5);
	});

	test('a refused TICKED box (the documents changed since load) says so beside it, with a reload', async ({
		page
	}) => {
		// The versions sent are built into the bundle; a tab opened before a
		// deploy that bumped them is refused however often the box is ticked.
		const { submissions } = await stubCaptcha(page, {
			start: () => ({
				status: 422,
				json: {
					detail: {
						code: 'legal_acceptance_required',
						message: 'Please accept the current Terms of Service and Privacy Policy to continue.'
					}
				}
			})
		});
		await page.goto('/signup');
		await fillSignupForm(page, FORM);
		await expect(page.locator('small.hint.ok')).toBeVisible();
		await captchaEvent(page, 'solve', 't');
		await page.getByRole('button', { name: 'Send verification email' }).click();

		const message = page.locator('#signup-legal-accept-error');
		await expect(message).toContainText(
			'The Terms of Service or Privacy Policy changed since this page loaded.'
		);
		await expect(message).toHaveAttribute('role', 'alert');
		const box = page.locator('#signup-legal-accept');
		await expect(box).toBeChecked();
		await expect(box).toBeFocused();
		await expect(box).toHaveAttribute('aria-describedby', 'signup-legal-accept-error');
		// Not the top banner asking for a tick that is already there.
		await expect(page.locator('.error')).toHaveCount(0);
		expect(submissions).toHaveLength(1);

		// The reload is the way forward: it fetches the current documents.
		const reloaded = page.waitForEvent('load');
		await message.getByRole('button', { name: 'Reload page' }).click();
		await reloaded;
		await expect(page.locator('#signup-legal-accept')).not.toBeChecked();
		await expect(page.locator('#signup-legal-accept-error')).toHaveCount(0);
	});
});

test.describe('"I manage the books for other businesses" (decisions §679)', () => {
	test('is optional, off by default, and sends the choice with the form', async ({ page }) => {
		const { submissions } = await stubCaptcha(page);
		await page.goto('/signup');
		await fillSignupForm(page, FORM);
		await expect(page.locator('small.hint.ok')).toBeVisible();

		const choice = page.getByLabel('I manage the books for other businesses');
		await expect(choice).not.toBeChecked();
		await expect(choice).toHaveAccessibleDescription(/Partner Admin/);
		await choice.check();

		await captchaEvent(page, 'solve', 't');
		await page.getByRole('button', { name: 'Send verification email' }).click();
		await expect(page.getByRole('heading', { name: 'Check your email' })).toBeVisible();
		expect(submissions).toHaveLength(1);
		expect(submissions[0].manages_client_books).toBe(true);
	});

	test('left unticked, the form says no', async ({ page }) => {
		const { submissions } = await stubCaptcha(page);
		await page.goto('/signup');
		await fillSignupForm(page, FORM);
		await expect(page.locator('small.hint.ok')).toBeVisible();
		await captchaEvent(page, 'solve', 't');
		await page.getByRole('button', { name: 'Send verification email' }).click();
		await expect(page.getByRole('heading', { name: 'Check your email' })).toBeVisible();
		expect(submissions[0].manages_client_books).toBe(false);
	});
});
