import { describe, expect, it } from 'vitest';

/**
 * Source-scan ratchet: every page that completes a sign-in opens the app
 * through `auth.openApp` / `portalAuth.openApp`, never a bare `goto`. A `goto`
 * on these pages may only move between the sign-in steps themselves (to the
 * MFA step, back to the password form) — `SIGN_IN_STEPS` below.
 *
 * A session that ends on a refused call bounces to the sign-in page with a
 * client-side navigation (`api/signInBounce.ts`, decisions §782, §783), so the
 * list stores and caches the ended session loaded are still in memory. Only
 * `openApp` knows to start the next session in a fresh document; a sign-in
 * page that navigates with `goto` itself would hand the next person — on a
 * shared machine, perhaps someone else — the last one's state. The SSO / SAML
 * callback (`AuthCallback.svelte`) is in the set even though its IdP round
 * trip is a document load today: nothing should depend on that staying so.
 *
 * Read through Vite's `import.meta.glob`, like `authRoutesErrorText.test.ts`.
 */
const SIGN_IN_PAGES = import.meta.glob(
	[
		'/src/routes/login/+page.svelte',
		'/src/routes/login/mfa/+page.svelte',
		'/src/lib/components/auth/AuthCallback.svelte',
		'/src/routes/portal/login/+page.svelte'
	],
	{ query: '?raw', import: 'default', eager: true }
) as Record<string, string>;

/** Code only: `//` line comments and `<!-- -->` markup comments dropped, so
 *  prose about `goto` is not a hit. Markup comments are cut by position, not
 *  by a single regex pass, so removing one can never splice a new `<!--`
 *  together from what surrounds it. */
function code(src: string): string {
	let out = '';
	let at = 0;
	for (;;) {
		const open = src.indexOf('<!--', at);
		if (open === -1) break;
		const close = src.indexOf('-->', open + 4);
		out += src.slice(at, open);
		at = close === -1 ? src.length : close + 3;
	}
	out += src.slice(at);
	return out.replace(/^\s*\/\/.*$/gm, '').replace(/^\s*\*.*$/gm, '');
}

/** The argument openings a sign-in page's own `goto` may have: steps within
 *  sign-in, where no session has been opened yet. */
const SIGN_IN_STEPS = [/^signInHref\b/, /^withNext\('\/login\/mfa'/];

describe('sign-in pages open the app through openApp', () => {
	it('a bare goto to the app is caught (so a green run means something)', () => {
		const target = "goto(postLoginTarget(next));".match(/\bgoto\(\s*([^\n]*)/)![1];
		expect(SIGN_IN_STEPS.some((step) => step.test(target))).toBe(false);
	});

	it('scans every page that mints a session', () => {
		expect(Object.keys(SIGN_IN_PAGES).sort()).toEqual([
			'/src/lib/components/auth/AuthCallback.svelte',
			'/src/routes/login/+page.svelte',
			'/src/routes/login/mfa/+page.svelte',
			'/src/routes/portal/login/+page.svelte'
		]);
	});

	for (const [path, src] of Object.entries(SIGN_IN_PAGES)) {
		it(`${path} navigates after sign-in only through openApp`, () => {
			const body = code(src);
			expect(body).toMatch(/\b(?:auth|portalAuth)\.openApp\(/);
			const targets = [...body.matchAll(/\bgoto\(\s*([^\n]*)/g)].map((match) => match[1]);
			expect(targets.filter((t) => !SIGN_IN_STEPS.some((step) => step.test(t)))).toEqual([]);
		});
	}
});
