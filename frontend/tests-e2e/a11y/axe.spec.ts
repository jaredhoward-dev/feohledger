import type { Page } from '@playwright/test';

import type { EligibleInvoice } from '#lib/types/creditMemo.ts';
import {
	acceptConsent,
	API_BASE,
	authedTenantHeaders,
	expect,
	invoicePicker,
	NO_TENANT_BASE,
	stubPartnerWorkspace,
	test,
	vendorPicker
} from '../fixtures/helpers';
import { expectNoA11yViolations } from './axe-helper';

/**
 * Automated accessibility regression guard (WCAG 2.2 Level AA).
 *
 * Runs axe-core against the key surfaces of the app at the WCAG 2.0/2.1/2.2
 * A + AA tag set and asserts zero violations. This is the automated leg of the
 * conformance posture documented in `docs/accessibility.md` /
 * `docs/accessibility-vpat.md` — it catches the machine-detectable regressions
 * (missing labels, contrast, ARIA misuse, landmark/heading structure, target
 * size) so a future change can't silently undo the a11y fixes this initiative
 * landed. Manual screen-reader passes (VoiceOver / NVDA / TalkBack) cover the
 * criteria axe can't assert; see the docs.
 *
 * Pattern: reuses the per-worker `e2e<N>` tenant + storage-state fixtures from
 * `fixtures/helpers.ts` exactly like every other spec — the authenticated specs
 * inherit the default admin storage state; the unauthenticated surfaces
 * (the AP and supplier-portal sign-in and password-recovery pages, the legal
 * pages) opt out of it.
 *
 * It is auto-discovered by the normal `pnpm test:e2e` run (the config's
 * `testDir: '.'` walks recursively), so CI catches a11y regressions on every
 * push. `pnpm test:e2e:a11y` (frontend/package.json) targets just this folder
 * for a fast focused run.
 */

/**
 * Authenticated surfaces — the core invoice → approve → pay flow plus a
 * representative sample of the rest of the app shell. Each navigates as the
 * worker's admin (default storage state) and asserts axe-clean.
 *
 * `ready` is the page's own `<h1>`, waited on **in addition to** the sidebar.
 * The sidebar renders before a route's own fetch resolves, so on a page that
 * loads its data (every `/admin` route, `/vendor-statements`) the sidebar alone
 * would let axe scan a loading frame — passing on markup no user ever sees.
 * Omit it for the routes that render their shell synchronously.
 */
/**
 * `/organization` shows ONE panel at a time now, selected by `?section=<slug>`
 * from a left rail — so a single `/organization` entry scans the Getting-started
 * card and nothing else, and the ~16 panels of forms, armed destructive actions
 * and one-time secret reveal that motivated adding this route in the first place
 * would go unscanned. One entry per panel restores that, and each panel's own
 * `<h2>` is a STRONGER `ready` signal than the route's `<h1>` was: the `<h1>`
 * renders immediately, while every panel sits inside the page's `{#if org}`
 * gate, and Fraud Detection additionally waits on the admin-only
 * `…/fraud-rules/defaults`.
 *
 * Slug → heading mirrors `SECTION_GROUPS` in `routes/organization/+page.svelte`;
 * `tests-e2e/organization/settings.spec.ts` is what fails if the page grows a
 * panel this table has not heard about.
 */
const ORG_PANELS: [slug: string, heading: string][] = [
	['getting-started', 'Getting started'],
	['company', 'Company Profile'],
	['defaults', 'Invoice Defaults'],
	['branding', 'Branding'],
	['custom-domains', 'Custom Domains'],
	['erp', 'Accounting system'],
	['commerce', 'Commerce & inventory'],
	['extraction', 'AI Extraction'],
	['email-intake', 'Email Intake'],
	['chat', 'Chat Notifications'],
	['data-sync', 'Data Sync'],
	['provider-keys', 'Provider keys'],
	['payments', 'Payments (ACH / Wire / RTP)'],
	['cards', 'Virtual Cards'],
	['security', 'Security'],
	['sso', 'Single Sign-On'],
	['scim', 'SCIM provisioning'],
	['fraud', 'Fraud Detection'],
	['match-rules', 'PO match rules'],
	['close-materiality', 'Close-readiness threshold'],
	['line-total-check', 'Line-total check'],
	['exception-agents', 'Exception agents'],
	['residency', 'Data Residency'],
	['privacy-contact', 'Privacy contact'],
	['plan', 'Plan'],
	['partner-access', 'Partner access'],
	['partner-link', 'Join a partner'],
	['close', 'Close this workspace']
];

const AUTHED_ROUTES: {
	path: string;
	name: string;
	ready?: string;
	/** Network stubs registered before navigation, for a page the worker tenant cannot reach as seeded. */
	setup?: (page: Page) => Promise<void>;
}[] = [
	{ path: '/', name: 'dashboard' },
	{ path: '/invoices', name: 'invoices list' },
	{ path: '/vendors', name: 'vendors list' },
	{ path: '/payments', name: 'payments' },
	{ path: '/exceptions', name: 'exceptions queue' },
	// The `/admin` section carries the app's densest cluster of a11y-sensitive
	// controls — modal dialogs, armed two-click destructive actions, and
	// one-time secret reveals whose focus management is the only thing standing
	// between a user and a credential they can never see again. It had no axe
	// coverage at all, which is exactly where a labelling or focus regression is
	// most costly and least likely to be noticed.
	{ path: '/admin', name: 'admin users', ready: 'Users & Roles' },
	{ path: '/admin?tab=roles', name: 'admin roles', ready: 'Custom roles' },
	{ path: '/admin/api-keys', name: 'admin API keys', ready: 'API Keys' },
	{ path: '/admin/webhooks', name: 'admin webhooks', ready: 'Webhooks' },
	// The page opens only for a workspace the operator made a partner and
	// bounces every other one (decisions §574). No e2e tenant is a partner, so
	// the capability and an empty overview are stubbed and the real page —
	// heading, attach button, child table — is what axe scans.
	{ path: '/admin/partner', name: 'admin partner', ready: 'Partner Admin', setup: stubPartnerWorkspace },
	// Its create modal has since gained a radio fieldset/legend intake picker, a
	// file input and a persistent role="alert" refusal region — new interactive
	// controls that had never seen an axe pass. (The list page is scanned here;
	// the modal itself is covered by the dedicated test below.)
	{ path: '/vendor-statements', name: 'vendor statements', ready: 'Statements' },
	// The four routes the guard had been trailing. Widening it to `/admin` +
	// `/vendor-statements` last round caught a real `serious` contrast failure
	// (--text-muted on --surface-2, 4.34:1) — and fixing that turned up the
	// SAME defect on /billing's proration box, found by reading rather than by
	// the guard, because /billing wasn't in this list. These are the pages with
	// saved-card metadata, money readouts and a plan-change dialog, which is
	// exactly where a labelling or contrast regression is worth catching.
	//
	// The headings are the ones the existing specs for these routes already
	// select on (`tests-e2e/{billing,reports,cfo}/`), so a title change breaks
	// them together rather than silently skipping the scan here.
	{ path: '/billing', name: 'billing', ready: 'Subscription' },
	{ path: '/reports', name: 'report builder', ready: 'Report Builder' },
	{ path: '/experiments', name: 'workflow experiments', ready: 'Workflow Experiments' },
	{ path: '/cfo', name: 'cash flow', ready: 'Cash Flow' },
	// Round 22's surfaces. Each shipped with an axe scan inside its own spec,
	// which proves the page was clean the day it landed but does not keep it
	// clean: this list is what re-scans every route on every run. `/organization`
	// in particular had never been scanned at all despite carrying ~10 panels of
	// forms, armed destructive actions and a one-time secret reveal — which is
	// why it is now one entry per panel (see `ORG_PANELS` above) rather than one
	// entry that would only ever see the default card.
	...ORG_PANELS.map(([slug, panelHeading]) => ({
		path: `/organization?section=${slug}`,
		name: `organization settings → ${panelHeading}`,
		ready: panelHeading
	})),
	{ path: '/adaptive', name: 'adaptive workflows', ready: 'Adaptive Workflows' },
	{ path: '/goods-receipts', name: 'goods receipts', ready: 'Goods Receipts' },
	{ path: '/admin/entities', name: 'admin entities', ready: 'Entities' },
	{ path: '/admin/health', name: 'admin sweep health', ready: 'Sweep Health' },
	// `/gl-accounts` — a new route in this round, scanned from the day it
	// landed rather than "when someone widens the list". Its own controls are
	// the ones this suite exists for: a checkbox filter whose only label is the
	// text beside it, a column set that changes shape with that checkbox, and
	// two `<Badge>` tint pairs in the Scope / Status cells.
	{ path: '/gl-accounts', name: 'chart of accounts', ready: 'Chart of Accounts' },
	// The help centre (docs/decisions.md §244): its own disclosure contents,
	// role chips, the lifecycle tab list, and long prose with `lang` switches.
	// One guide carries the lifecycle walkthrough, another a diagram.
	{ path: '/help', name: 'help centre', ready: 'Follow an invoice' },
	{ path: '/help/guides/invoice-lifecycle', name: 'help guide with the lifecycle walkthrough', ready: 'How an invoice moves through FeohLedger' },
	{ path: '/help/guides/run-payments', name: 'help guide with a diagram', ready: 'Run a payment run' },
	{ path: '/help/glossary', name: 'help glossary', ready: 'Glossary' },
	{ path: '/help/pages', name: 'help page directory', ready: 'Page by page' },
	{ path: '/help/search?q=payment', name: 'help search', ready: 'Search' }
];

test.describe('accessibility — authenticated app (WCAG 2.2 AA)', () => {
	for (const { path, name, ready, setup } of AUTHED_ROUTES) {
		test(`${name} (${path}) has no axe violations`, async ({ page }) => {
			await setup?.(page);
			await page.goto(path);
			// The sidebar means we're inside the authenticated app shell;
			// waiting on it ensures axe scans the rendered page, not a
			// mid-redirect / pre-hydration frame.
			await expect(page.locator('aside.sidebar').first()).toBeVisible();
			await expect(page).not.toHaveURL(/\/login/);
			if (ready) {
				// `exact` because several of these headings are substrings of
				// another on the same page ("Webhooks" vs "Webhook deliveries").
				await expect(page.getByRole('heading', { name: ready, exact: true })).toBeVisible();
			}
			await expectNoA11yViolations(page);
		});
	}

	// The single-setting panels draw their heading before their setting
	// arrives, so the ORG_PANELS entries above may scan the loading frame. These
	// wait for the loaded form (its save button) and scan that.
	for (const [slug, testId] of [
		['close-materiality', 'close-materiality'],
		['privacy-contact', 'privacy-contact'],
		['line-total-check', 'line-total'],
		['exception-agents', 'agent-autonomy']
	] as const) {
		test(`organization settings → ${slug}, loaded form, has no axe violations`, async ({
			page
		}) => {
			await page.goto(`/organization?section=${slug}`);
			await expect(page.locator('aside.sidebar').first()).toBeVisible();
			await expect(page.getByTestId(`${testId}-save`)).toBeVisible();
			await expectNoA11yViolations(page);
		});
	}

	// The page a mailed address-change link opens (decisions §952), with the
	// change waiting: its read is stubbed, and nothing is confirmed.
	test('confirm a new address (/profile/confirm-email) has no axe violations', async ({ page }) => {
		await page.route(
			(url) => url.pathname === '/api/auth/account/email',
			(route) =>
				route.fulfill({
					json: {
						can_change: true,
						reason: null,
						pending: { new_email: 'ada@new.example', expires_at: '2099-01-01T00:00:00+00:00' }
					}
				})
		);
		await page.goto('/profile/confirm-email?token=mailed-token');
		await expect(page.getByTestId('confirm-email-btn')).toBeVisible();
		await expectNoA11yViolations(page);
	});

	// Profile → Out of office, loaded and with a refused submit's field errors
	// showing — at desktop width and at the 390px phone width. The worker admin
	// holds `invoice.approve`, so the section is offered; its two reads are
	// stubbed (off, one candidate) so the form is there to refuse, and nothing
	// is saved.
	for (const width of [1280, 390]) {
		test(`profile → out of office at ${width}px, loaded and with field errors, has no axe violations`, async ({
			page
		}) => {
			await page.route(
				(url) => url.pathname === '/api/auth/delegation',
				(route) =>
					route.request().method() === 'GET'
						? route.fulfill({
								json: { delegate_to_id: null, delegate_to_name: null, until: null, is_active: false }
							})
						: route.fallback()
			);
			await page.route(
				(url) => url.pathname === '/api/auth/delegation/candidates',
				(route) => route.fulfill({ json: [{ id: 'axe-candidate', full_name: 'Axe Candidate' }] })
			);
			await page.setViewportSize({ width, height: 900 });
			await page.goto('/profile?section=delegation');
			const panel = page.getByTestId('delegation-panel');
			await expect(panel.getByTestId('delegation-status')).toBeVisible();
			await expectNoA11yViolations(page);
			await panel.getByTestId('delegation-save').click();
			await expect(panel.getByLabel('Delegate')).toHaveAttribute('aria-invalid', 'true');
			await expectNoA11yViolations(page);
		});
	}

	// The suspended-settings page's group of payment controls to review, and the
	// confirm dialog over it (decisions §948), at a phone and a laptop width. The
	// list is answered here: only an offboarding makes one.
	for (const width of [390, 1280]) {
		test(`payment controls to review at ${width}px, and the confirm dialog, have no axe violations`, async ({
			page
		}) => {
			const control = {
				kind: 'control',
				label: null,
				target: 'off',
				written_by_id: '00000000-0000-4000-8000-000000000002',
				written_by_name: 'Pat Staffer',
				written_by_email: 'pat@firm.example',
				suspended_at: null,
				suspended: false,
				flagged: true,
				reason: 'partner_staff_removed'
			};
			const items = [
				{ item_key: 'cfo_approval_above', target: null, amount: '5000', currency: 'USD' },
				{ item_key: 'run_segregation' },
				{ item_key: 'workflow:00000000-0000-4000-8000-000000000003', label: 'AP', target: null },
				{
					item_key: 'payment_rail',
					target: null,
					rails: [
						{ rail: 'payments', provider: 'increase', environment: 'live', mode: 'processor' }
					]
				}
			].map((item, i) => ({ ...control, id: `00000000-0000-4000-8000-00000000001${i}`, ...item }));
			await page.route(
				(url) => url.pathname === '/api/organization/suspended-config',
				(route) =>
					route.fulfill({ json: { items, can_confirm: true, owner_name: null, owner_email: null } })
			);
			await page.setViewportSize({ width, height: 844 });
			await page.goto('/organization/suspended-config');
			await expect(page.getByTestId('suspended-config-flagged')).toBeVisible();
			await expect(page.getByTestId('suspended-config-item')).toHaveCount(items.length);
			await expectNoA11yViolations(page);
			await page.getByRole('button', { name: 'Confirm', exact: true }).nth(1).click();
			await expect(page.getByTestId('suspended-config-dialog')).toBeVisible();
			await expectNoA11yViolations(page);
		});
	}

	// The round-41 panels at phone width (390px): the match-rules panel with its
	// rule form open (the scope radios, vendor picker and two-field row are
	// what wrap), and the SCIM panel's loaded body. axe at that width, plus no
	// sideways document scroll (WCAG 1.4.10; `reflow.spec.ts` walks every
	// section at 320px with the panel closed).
	test('organization settings → match-rules and scim at 390px have no axe violations', async ({
		page
	}) => {
		await page.setViewportSize({ width: 390, height: 844 });
		await page.goto('/organization?section=match-rules');
		await expect(page.locator('aside.sidebar').first()).toBeVisible();
		await expect(page.getByTestId('match-rules-org-save')).toBeVisible();
		await page.getByTestId('match-rule-add').click();
		await expect(page.getByTestId('match-rule-form')).toBeVisible();
		await expectNoA11yViolations(page);
		expect(
			await page.evaluate(
				() => document.documentElement.scrollWidth - document.documentElement.clientWidth
			)
		).toBeLessThanOrEqual(1);

		await page.goto('/organization?section=scim');
		await expect(page.getByTestId('scim-status')).toBeVisible();
		await expectNoA11yViolations(page);
		expect(
			await page.evaluate(
				() => document.documentElement.scrollWidth - document.documentElement.clientWidth
			)
		).toBeLessThanOrEqual(1);
	});

	// The SCIM panel's loaded body (its status line) and its one-time reveal
	// dialog, whose token must be readable and copyable by keyboard.
	test('organization settings → scim, loaded and with the token dialog open, has no axe violations', async ({
		page
	}) => {
		// Start from no token, so the panel offers Generate.
		const cleared = await page.request.delete(`${API_BASE}/api/organization/sso/scim-token`, {
			headers: await authedTenantHeaders(page)
		});
		expect(cleared.status()).toBe(204);
		await page.goto('/organization?section=scim');
		await expect(page.getByTestId('scim-status')).toBeVisible();
		await expectNoA11yViolations(page);
		await page.getByTestId('scim-generate').click();
		await expect(page.getByTestId('scim-token-value')).toBeVisible();
		await expectNoA11yViolations(page);
	});

	test('vendor-statement create modal (open state) has no axe violations', async ({ page }) => {
		// The modal, not the list, is where this surface's interactive controls
		// live: a radio fieldset/legend intake picker, a file input, and a
		// persistent role="alert" region the backend's refusal message lands in.
		// Scanning only the list would report the page clean while every one of
		// those went unchecked.
		await page.goto('/vendor-statements');
		await expect(page.getByRole('heading', { name: 'Statements', exact: true })).toBeVisible();
		await page.getByRole('button', { name: '+ New reconciliation' }).click();

		// Same dialog + control selectors the dedicated recon spec uses, so the
		// two can't drift apart on a label change.
		const modal = page.getByRole('dialog', { name: 'New vendor statement reconciliation' });
		await expect(modal).toBeVisible();
		// The vendor picker is populated from a fetch — wait for it so the scan
		// covers the fully rendered form rather than a half-built one.
		await expect(vendorPicker(modal)).toBeVisible();

		await expectNoA11yViolations(page);
	});

	test('credit-memo Apply dialog with the invoice picker open has no axe violations', async ({
		page
	}) => {
		// The picker is the dialog's whole interactive surface: a combobox, its
		// listbox of options (two-line when a prior credit has eaten into the
		// invoice), and a live count line wired in as the field's description.
		// Both reads are stubbed on their EXACT pathnames (docs/decisions.md
		// §190), so the scan covers a populated popup on any tenant.
		const memoId = '00000000-0000-4000-b000-0000000000c1';
		await page.route(
			(url) => url.pathname === '/api/credit-memos',
			(route) =>
				route.fulfill({
					json: {
						items: [
							{
								id: memoId,
								memo_number: 'CM-AXE-1',
								vendor_id: '00000000-0000-4000-b001-0000000000c1',
								vendor_name: 'Axe Supplies',
								invoice_id: null,
								invoice_number: null,
								amount: 75,
								currency: 'USD',
								issued_date: '2026-01-01',
								reason: null,
								status: 'open',
								applied_at: null,
								applied_by: null,
								created_at: '2026-01-01T00:00:00Z',
								// The caller's verdicts (`memo_action_refusals`): the page
								// offers Apply from these alone (issue #575).
								actions: { apply: null, edit: null, void: null }
							}
						],
						total: 1,
						page: 1,
						page_size: 20
					}
				})
		);
		const eligible = [
			{
				id: '00000000-0000-4000-b002-0000000000c1',
				invoice_number: 'AXE-INV-1',
				vendor_name: 'Axe Supplies',
				status: 'approved',
				due_date: '2026-02-01',
				amount: 500,
				currency: 'USD',
				creditable_balance: 500
			},
			{
				id: '00000000-0000-4000-b002-0000000000c2',
				invoice_number: 'AXE-INV-2',
				vendor_name: 'Axe Supplies',
				status: 'approved',
				due_date: null,
				amount: 300,
				currency: 'USD',
				creditable_balance: 120
			}
		] satisfies EligibleInvoice[];
		await page.route(
			(url) => url.pathname === `/api/credit-memos/${memoId}/eligible-invoices`,
			(route) => route.fulfill({ json: { items: eligible, total: 2, page: 1, page_size: 25 } })
		);

		await page.goto('/credit-memos');
		await page
			.locator('table tbody tr', { hasText: 'CM-AXE-1' })
			.getByRole('button', { name: 'Apply', exact: true })
			.click();
		const dialog = page.getByRole('dialog', { name: 'Apply credit memo' });
		await expect(dialog).toBeVisible();
		await invoicePicker(dialog, 'Invoice').click();
		await expect(page.getByRole('listbox', { name: 'Invoice' }).getByRole('option')).toHaveCount(2);
		await expect(dialog.getByText('All matches shown (2)')).toBeVisible();

		await expectNoA11yViolations(page);
	});

	test('invoice detail modal (open state) has no axe violations', async ({ page }) => {
		// The invoice detail modal is the most interactive authenticated
		// surface (dialog semantics, focus trap, labelled form fields, the
		// Activity timeline). Open it the same way the detail spec does —
		// click the first row's "Edit invoice …" RowLink — then scan.
		await page.goto('/invoices');
		await expect(page.locator('table tbody tr').first()).toBeVisible();
		await page.locator('table tbody tr').first().getByRole('button', { name: 'Edit' }).click();

		const modal = page.locator('div.modal[role="dialog"]');
		await expect(modal).toBeVisible();
		// Wait for the Activity timeline to load so the scan covers the fully
		// populated modal, not a loading frame.
		await expect(modal.locator('.line-items-title')).toHaveText('Line Items');

		await expectNoA11yViolations(page);
	});
});

/**
 * The Terms / Privacy accept step (`layout/LegalAcceptStep`, decisions §497),
 * forced the way `tests-e2e/auth/legal-reprompt.spec.ts` forces it: the real
 * `/me` with `legal_acceptance_required` switched on, so the worker admin's
 * acceptance rows are never touched. The accept POST is stubbed with the
 * versions-changed 422, which no live backend gives on demand. Scanned in the
 * two states that add markup — the unticked-box error and the versions-changed
 * alert — at desktop width and at 390px, the phone width it must hold at.
 * The step replaces the app shell, so it also has to carry the page's one
 * `<main>` itself; axe's landmark rules are best-practice, not WCAG-tagged, so
 * that is asserted directly.
 */
test.describe('accessibility — Terms / Privacy accept step (WCAG 2.2 AA)', () => {
	for (const width of [1280, 390]) {
		test(`accept step, unticked error and versions changed, at ${width}px, has no axe violations`, async ({
			page
		}) => {
			await page.setViewportSize({ width, height: 900 });
			await page.route(
				(url) => url.pathname === '/api/auth/me',
				async (route) => {
					const real = await route.fetch();
					const body = (await real.json()) as Record<string, unknown>;
					await route.fulfill({ response: real, json: { ...body, legal_acceptance_required: true } });
				}
			);
			await page.route(
				(url) => url.pathname === '/api/auth/legal-acceptance',
				(route) =>
					route.fulfill({
						status: 422,
						json: {
							detail: {
								code: 'legal_acceptance_required',
								message: 'Please accept the current Terms of Service and Privacy Policy to continue.',
								params: {}
							}
						}
					})
			);
			await page.goto('/');
			const step = page.locator('[data-testid="legal-accept-step"]');
			await expect(step).toBeVisible();
			await expect(page.getByRole('main')).toHaveCount(1);

			// Unticked: the box is marked and the error is stated.
			await page.getByRole('button', { name: 'Accept and continue' }).click();
			const box = page.getByRole('checkbox', { name: /I agree to the Terms of Service/ });
			await expect(box).toHaveAttribute('aria-invalid', 'true');
			await expectNoA11yViolations(page);

			// Ticked and refused as stale: the documents-changed alert and its reload.
			await box.check();
			await page.getByRole('button', { name: 'Accept and continue' }).click();
			await expect(step.getByRole('button', { name: 'Reload page' })).toBeVisible();
			await expectNoA11yViolations(page);
		});
	}
});

/**
 * The supplier portal's Privacy Policy step (`layout/LegalAcceptStep` with
 * `documents="privacy"`, decisions §500), forced the way
 * `tests-e2e/portal/legal-reprompt.spec.ts` forces it: the real portal `/me`
 * with `legal_acceptance_required` switched on, so the seeded supplier's
 * acknowledgement row is never touched. Scanned twice, because the step draws
 * the tenant's mark in place of ours: once on the platform brand and once with
 * a white-label logo (the public `GET /api/portal/branding` answered here, so
 * the worker tenant's brand is not written). Each scan also covers the
 * unticked-box error state.
 */
const PORTAL_SUPPLIER = { email: 'supplier@portal.test', password: 'demo' };
const PORTAL_AXE_LOGO = 'https://cdn.e2e.test/axe-portal-logo.png';

async function portalSignInForAxe(page: Page): Promise<void> {
	await acceptConsent(page);
	await page.goto('/portal/login');
	await page.locator('input[type="email"]').fill(PORTAL_SUPPLIER.email);
	await page.locator('input[type="password"]').fill(PORTAL_SUPPLIER.password);
	await page.locator('button[type="submit"]').click();
	await expect(page).toHaveURL(/\/portal\/?$/);
}

test.describe('accessibility — supplier portal Privacy step (WCAG 2.2 AA)', () => {
	test.use({ storageState: { cookies: [], origins: [] } });

	for (const branded of [false, true]) {
		test(`portal Privacy step${branded ? ' with a white-label logo' : ''}, and its unticked error, has no axe violations`, async ({
			page
		}) => {
			if (branded) {
				await page.route(
					(url) => url.pathname === '/api/portal/branding',
					(route) =>
						route.fulfill({
							json: {
								product_name: 'Axe Portal Brand',
								logo_url: PORTAL_AXE_LOGO,
								accent_color: '',
								accent_strong_color: '',
								support_url: '',
								legal_url: ''
							}
						})
				);
			}
			await page.route(
				(url) => url.pathname === '/api/portal/auth/me',
				async (route) => {
					const real = await route.fetch();
					const body = (await real.json()) as Record<string, unknown>;
					await route.fulfill({
						response: real,
						json: { ...body, legal_acceptance_required: true }
					});
				}
			);
			await portalSignInForAxe(page);

			const step = page.locator('[data-testid="legal-accept-step"]');
			await expect(step).toBeVisible();
			await expect(page.getByRole('main')).toHaveCount(1);
			if (branded) {
				await expect(step.locator(`img[src="${PORTAL_AXE_LOGO}"]`)).toBeVisible();
			}
			await expectNoA11yViolations(page);

			await page.getByRole('button', { name: 'Confirm and continue' }).click();
			await expect(
				page.getByRole('checkbox', { name: /I have read the Privacy Policy/ })
			).toHaveAttribute('aria-invalid', 'true');
			await expectNoA11yViolations(page);
		});
	}
});

test.describe('accessibility — supplier portal help (WCAG 2.2 AA)', () => {
	test.use({ storageState: { cookies: [], origins: [] } });

	// The supplier help (decisions §508): the landing (guides + the glossary a
	// guide's term links land on) and a guide with every block type a supplier
	// guide uses — steps, a list, tip and caution notes, the terms and
	// related-guide blocks.
	for (const path of ['/portal/help', '/portal/help/portal-getting-started']) {
		test(`${path} has no axe violations`, async ({ page }) => {
			await portalSignInForAxe(page);
			await page.goto(path);
			await expect(page.locator('h1')).toBeVisible();
			await expectNoA11yViolations(page);
		});
	}
});

test.describe('accessibility — public surfaces on the no-tenant origin (WCAG 2.2 AA)', () => {
	test.use({ storageState: { cookies: [], origins: [] }, baseURL: NO_TENANT_BASE });

	// Scanned under `prefers-reduced-motion: reduce`, deliberately. Both pages
	// animate text in — the landing's scroll reveals and hero sequence, the
	// auth shell's entrance stagger — and axe's colour-contrast rule measures
	// whatever alpha a node has at the instant it runs, so a scan mid-fade
	// reports a failure no reader ever sees at rest, or passes on a frame
	// before the text is drawn. Reduced motion puts every element in its final
	// state before the scan (the reveal action never hides anything; app.css
	// collapses every animation to its last frame), which is the state the
	// contrast criterion is about. The moving states themselves are covered
	// by tests-e2e/marketing/landing.spec.ts.
	test.beforeEach(async ({ page }) => {
		await page.emulateMedia({ reducedMotion: 'reduce' });
		await page.addInitScript(() => {
			try {
				localStorage.setItem('feoh_consent_choice', 'accepted');
			} catch {
				// about:blank — ignore
			}
		});
	});

	test('marketing landing (/) has no axe violations', async ({ page }) => {
		await page.goto('/');
		await expect(page.getByRole('heading', { level: 1 })).toBeVisible();
		await expect(page.locator('.stat-value').first()).toHaveText('12');
		await expectNoA11yViolations(page);
	});

	test('self-service signup (/signup) has no axe violations', async ({ page }) => {
		await page.goto('/signup');
		await expect(page.getByRole('heading', { name: 'Create your workspace' })).toBeVisible();
		await expectNoA11yViolations(page);
	});
});

test.describe('accessibility — unauthenticated surfaces (WCAG 2.2 AA)', () => {
	// These surfaces have no signed-in user: drop the default admin storage
	// state so the page renders its real unauthenticated UI.
	test.use({ storageState: { cookies: [], origins: [] } });

	test('AP login page (/login) has no axe violations', async ({ page }) => {
		// Reduced motion for the same reason as the no-tenant block above: the
		// auth shell staggers its fields in, and a scan mid-fade measures a
		// transient alpha rather than the resting contrast.
		await page.emulateMedia({ reducedMotion: 'reduce' });
		await page.goto('/login');
		await expect(page.locator('input[type="email"]')).toBeVisible();
		await expectNoA11yViolations(page);
	});

	test('forgot password (/login/forgot-password) has no axe violations', async ({ page }) => {
		await page.emulateMedia({ reducedMotion: 'reduce' });
		await page.goto('/login/forgot-password');
		await expect(page.locator('input[type="email"]')).toBeVisible();
		await expectNoA11yViolations(page);
	});

	test('supplier portal login (/portal/login) has no axe violations', async ({ page }) => {
		await page.goto('/portal/login');
		await expect(page.locator('input[type="email"]')).toBeVisible();
		await expectNoA11yViolations(page);
	});

	test('supplier portal forgot password (/portal/forgot-password) has no axe violations', async ({
		page
	}) => {
		await page.goto('/portal/forgot-password');
		await expect(page.locator('input[type="email"]')).toBeVisible();
		await expectNoA11yViolations(page);
	});

	test('supplier portal set-password link (/portal/reset-password) has no axe violations', async ({
		page
	}) => {
		// A real token needs the invite email (backend tests mint one); a
		// stubbed check renders the live form, the state with the most to scan —
		// an invite's, with the Privacy Policy box (decisions §499).
		await page.route(
			(url) => url.pathname === '/api/portal/auth/reset-password/check',
			(route) =>
				route.fulfill({
					json: { email: 'supplier@vendor.example', legal_acceptance_required: true }
				})
		);
		await page.goto('/portal/reset-password?token=axe-scan-token');
		await expect(page.locator('input[type="password"]').first()).toBeVisible();
		await expect(page.getByRole('checkbox', { name: /I have read the Privacy Policy/ })).toBeVisible();
		await expectNoA11yViolations(page);
	});

	// The published legal documents. Unauthenticated by design and long-form,
	// so they carry the two things this sweep catches most often in prose:
	// heading order (every section is an h2 under one h1) and link/text
	// contrast against the page background. They are also the surfaces a
	// screen-reader user is most likely to arrive at cold, from an external
	// link, with no app chrome to orient them.
	for (const path of [
		'/legal',
		'/legal/privacy',
		'/legal/terms',
		'/legal/dpa',
		'/legal/sub-processors',
		'/legal/accessibility',
		'/legal/cookies'
	]) {
		test(`${path} has no axe violations`, async ({ page }) => {
			await page.goto(path);
			await expect(page.getByRole('heading', { level: 1 })).toBeVisible();
			await expectNoA11yViolations(page);
		});
	}
});
