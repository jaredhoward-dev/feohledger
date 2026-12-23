import type { Page, Route } from '@playwright/test';
import { expect, test } from '../fixtures/helpers';

/**
 * Backed ownership claims and ownership disputes (decisions §709).
 *
 *   - the claimant sees the TXT record to publish on the owner's email domain
 *     and backs the claim with it, confirmed with their account step-up;
 *   - another of the workspace's own admins co-signs, and once the claim is
 *     backed nobody is offered a Cancel;
 *   - the owner of a backed claim sees on every page who backed it and how,
 *     with no Cancel;
 *   - a claimant who cannot back their claim asks support to decide, with a
 *     statement, the step-up and a document;
 *   - platform support reads the dispute and grants it with a reason and its
 *     step-up.
 *
 * Who the signed-in account is to the page (`/api/auth/me`) and the claim,
 * dispute and support routes are answered here so the shared workspace keeps
 * its owner; the rules (who may back, co-sign, file or decide; the DNS read;
 * the majority; the holds; the audit rows) are pinned by
 * backend/tests/test_owner_claims_backed.py.
 */

const CLAIM_URL = '/api/organization/owner/claim';
const DISPUTE_URL = '/api/organization/owner/dispute';
const SUPPORT_URL = '/api/platform-support/ownership-disputes';
const ME = '00000000-0000-4000-8000-0000000000aa';

const CLAIM = {
	claimant_user_id: ME,
	claimant_name: 'Pat Claimant',
	started_at: '2030-01-01T09:00:00Z',
	completes_at: '2030-01-15T09:00:00Z',
	expedited: false,
	backing: null,
	backed_at: null,
	backing_domain: null,
	cosigners: [],
	cosign_signed: 1,
	cosign_eligible: 1,
	cosign_needed: 2,
	owner_domain: 'example-owner.test',
	domain_record_name: '_feohledger-claim.example-owner.test',
	domain_record_value: 'feohledger-claim=abc123',
	can_cosign: false,
	cancellable: true,
	owner_departed: false,
	owner_roles_held: false
};

async function meAs(page: Page, patch: Record<string, unknown>) {
	await page.route(
		(url) => url.pathname === '/api/auth/me',
		async (route) => {
			const real = await route.fetch();
			const body = await real.json();
			await route.fulfill({ response: real, json: { ...body, ...patch } });
		}
	);
}

async function noDispute(page: Page, patch: Record<string, unknown> = {}) {
	await page.route(
		(url) => url.pathname === DISPUTE_URL,
		(route) =>
			route.fulfill({
				json: { available: true, can_file: false, dispute: null, response_business_days: 5, ...patch }
			})
	);
}

test.describe('backed ownership claim', () => {
	/**
	 * The page re-reads `/api/auth/me`, which `meAs` answers through
	 * `route.fetch()`, after an action. That re-read can still be in flight when
	 * the last assertion resolves, and the teardown then disposes the response
	 * under the handler. Retire the handlers first, as
	 * `a11y/target-size.spec.ts` explains.
	 */
	test.afterEach(async ({ page }) => {
		await page.unrouteAll({ behavior: 'ignoreErrors' });
	});

	test('the claimant backs the claim with a DNS record on the owner’s domain', async ({ page }) => {
		await meAs(page, { id: ME, is_owner: false, has_password: true, mfa_enabled: false });
		await noDispute(page);
		let backed = false;
		const posted: unknown[] = [];
		await page.route(
			(url) => url.pathname.startsWith(CLAIM_URL),
			async (route: Route) => {
				if (route.request().url().endsWith('/back-domain')) {
					posted.push(route.request().postDataJSON());
					backed = true;
				}
				const claim = backed
					? {
							...CLAIM,
							backing: 'domain',
							backed_at: '2030-01-02T09:00:00Z',
							backing_domain: 'example-owner.test',
							cancellable: false,
							owner_roles_held: true,
							domain_record_name: null,
							domain_record_value: null
						}
					: CLAIM;
				return route.fulfill({ json: { claim } });
			}
		);
		await page.goto('/admin');
		const panel = page.getByTestId('owner-claim-pending');
		await expect(panel).toContainText('Pat Claimant has claimed ownership.');
		const back = panel.getByTestId('owner-claim-back');
		await expect(back).toContainText('Prove you speak for example-owner.test');
		await expect(back.getByTestId('owner-claim-txt-name')).toHaveText('_feohledger-claim.example-owner.test');
		await expect(back.getByTestId('owner-claim-txt-value')).toHaveText('feohledger-claim=abc123');
		// One admin is not enough for an admin backing.
		await expect(back).toContainText('that takes at least two people');

		await back.getByRole('button', { name: 'Check DNS record' }).click();
		const dialog = page.getByTestId('owner-claim-back-dialog');
		await expect(page.getByRole('dialog', { name: 'Back the claim with your DNS record' })).toBeVisible();
		await dialog.getByLabel('Your password').fill('the-password');
		await dialog.getByTestId('account-step-up-confirm').click();
		await expect(page.getByText('The claim is backed. The owner has been emailed.')).toBeVisible();
		expect(posted).toEqual([{ step_up: { password: 'the-password' } }]);
		await expect(panel).toContainText("Pat Claimant's claim is backed, so it cannot be cancelled.");
		await expect(panel.getByTestId('owner-claim-backing')).toContainText(
			"Backed by a DNS record on example-owner.test, the owner's email domain."
		);
		await expect(panel.getByTestId('owner-claim-back')).toHaveCount(0);
		await expect(panel.getByRole('button', { name: 'Cancel claim' })).toHaveCount(0);
	});

	test('another of the workspace’s own admins co-signs and the claim is backed', async ({ page }) => {
		await meAs(page, { id: '00000000-0000-4000-8000-0000000000bb', is_owner: false, has_password: true, mfa_enabled: false });
		await noDispute(page);
		let signed = false;
		const posted: unknown[] = [];
		await page.route(
			(url) => url.pathname.startsWith(CLAIM_URL),
			async (route) => {
				if (route.request().url().endsWith('/cosign')) {
					posted.push(route.request().postDataJSON());
					signed = true;
				}
				const claim = signed
					? {
							...CLAIM,
							backing: 'admins',
							cosigners: [{ user_id: '00000000-0000-4000-8000-0000000000bb', name: 'Sam Cosigner' }],
							cosign_signed: 2,
							cosign_eligible: 2,
							cancellable: false,
							can_cosign: false
						}
					: { ...CLAIM, cosign_eligible: 2, can_cosign: true };
				return route.fulfill({ json: { claim } });
			}
		);
		await page.goto('/admin');
		const panel = page.getByTestId('owner-claim-pending');
		await expect(panel.getByTestId('owner-claim-cosigns')).toHaveText(
			'1 of the 2 admins needed to back it have signed.'
		);
		// Not the claimant: no TXT record, no withdraw.
		await expect(panel.getByTestId('owner-claim-back')).toHaveCount(0);
		await expect(panel.getByRole('button', { name: 'Withdraw claim' })).toHaveCount(0);
		await panel.getByRole('button', { name: 'Co-sign claim' }).click();
		const dialog = page.getByTestId('owner-claim-cosign-dialog');
		await expect(dialog).toContainText('You confirm that Pat Claimant speaks for the business.');
		await dialog.getByLabel('Your password').fill('the-password');
		await dialog.getByTestId('account-step-up-confirm').click();
		await expect(page.getByText('The claim is backed. The owner has been emailed.')).toBeVisible();
		expect(posted).toEqual([{ step_up: { password: 'the-password' } }]);
		await expect(panel.getByTestId('owner-claim-backing')).toHaveText(
			"Backed by a majority of the workspace's own admins: Pat Claimant and Sam Cosigner."
		);
		await expect(panel.getByRole('button', { name: 'Co-sign claim' })).toHaveCount(0);
	});

	test('the owner of a backed claim sees who backed it and has no cancel', async ({ page }) => {
		await meAs(page, {
			is_owner: true,
			owner_claim_by: 'Pat Claimant',
			owner_claim_completes_at: CLAIM.completes_at,
			owner_claim_backing: 'admins',
			owner_claim_backers: ['Sam Cosigner', 'Lee Cosigner'],
			owner_claim_backing_domain: null,
			owner_claim_cancellable: false
		});
		await noDispute(page);
		await page.route(
			(url) => url.pathname === CLAIM_URL,
			(route) =>
				route.fulfill({
					json: {
						claim: {
							...CLAIM,
							claimant_user_id: '00000000-0000-4000-8000-0000000000cc',
							backing: 'admins',
							cosigners: [
								{ user_id: '1', name: 'Sam Cosigner' },
								{ user_id: '2', name: 'Lee Cosigner' }
							],
							cancellable: false
						}
					}
				})
		);
		await page.goto('/admin');
		const notice = page.getByTestId('owner-claim-notice');
		await expect(notice).toContainText(
			'Pat Claimant has claimed ownership of this workspace, and the claim cannot be cancelled.'
		);
		await expect(notice.getByTestId('owner-claim-notice-backing')).toHaveText(
			"A majority of the workspace's own admins backed it: Sam Cosigner and Lee Cosigner co-signed."
		);
		await expect(notice.getByTestId('owner-claim-cancel')).toHaveCount(0);
		await expect(
			page.getByTestId('owner-claim-pending').getByRole('button', { name: 'Cancel claim' })
		).toHaveCount(0);
	});

	test('a claimant who cannot back the claim asks support to decide', async ({ page }) => {
		await meAs(page, { id: ME, is_owner: false, has_password: true, mfa_enabled: false });
		await page.route(
			(url) => url.pathname === CLAIM_URL,
			(route) =>
				route.fulfill({
					json: {
						claim: { ...CLAIM, owner_domain: null, domain_record_name: null, domain_record_value: null }
					}
				})
		);
		const filed: unknown[] = [];
		const attached: string[] = [];
		const open = {
			id: 'd1',
			requester_user_id: ME,
			requester_name: 'Pat Claimant',
			status: 'open',
			statement: 'I run the business; the owner left in March.',
			filed_at: '2030-01-03T09:00:00Z',
			respond_by: '2030-01-10T09:00:00Z',
			decided_at: null,
			decision_note: null,
			documents: [] as { id: string; filename: string }[]
		};
		let state: Record<string, unknown> = {
			available: true,
			can_file: true,
			dispute: null,
			response_business_days: 5
		};
		await page.route(
			(url) => url.pathname.startsWith(DISPUTE_URL),
			async (route) => {
				const url = route.request().url();
				if (route.request().method() === 'POST' && url.endsWith('/documents')) {
					attached.push(route.request().headers()['content-type'] ?? '');
					open.documents = [
						{
							id: 'doc1',
							filename: 'papers.pdf',
							content_type: 'application/pdf',
							size_bytes: 9,
							uploaded_at: '2030-01-03T10:00:00Z'
						} as never
					];
					state = { ...state, can_file: false, dispute: open };
				} else if (route.request().method() === 'POST') {
					filed.push(route.request().postDataJSON());
					state = { ...state, can_file: false, dispute: open };
				}
				return route.fulfill({ status: 200, json: state });
			}
		);
		await page.goto('/admin');
		await expect(page.getByTestId('owner-claim-back')).toContainText(
			'The owner signs in with a public mail address, so the claim cannot be backed by domain proof.'
		);
		const form = page.getByTestId('ownership-dispute-file-form');
		await expect(form).toContainText('Support answers within 5 business days.');
		const send = form.getByRole('button', { name: 'Send to support' });
		await expect(send).toBeDisabled();
		await form.getByTestId('ownership-dispute-statement').fill('I run the business; the owner left in March.');
		await send.click();
		const dialog = page.getByTestId('ownership-dispute-dialog');
		await expect(dialog).toContainText('The owner is emailed that you asked.');
		await dialog.getByLabel('Your password').fill('the-password');
		await dialog.getByTestId('account-step-up-confirm').click();
		await expect(page.getByText('Sent to FeohLedger support. The owner has been emailed.')).toBeVisible();
		expect(filed).toEqual([
			{ statement: 'I run the business; the owner left in March.', step_up: { password: 'the-password' } }
		]);
		const dispute = page.getByTestId('ownership-dispute');
		await expect(dispute).toContainText('You asked FeohLedger support to decide who owns this workspace on');
		await dispute.getByTestId('ownership-dispute-file').setInputFiles({
			name: 'papers.pdf',
			mimeType: 'application/pdf',
			buffer: Buffer.from('%PDF-1.4 x')
		});
		await expect(page.getByText('Document attached.')).toBeVisible();
		expect(attached[0]).toContain('multipart/form-data');
		await expect(dispute.getByTestId('ownership-dispute-documents')).toHaveText('papers.pdf');
		await expect(page.getByTestId('ownership-dispute-file-form')).toHaveCount(0);
	});
});

test.describe('platform support’s ownership disputes', () => {
	const DISPUTE = {
		id: 'd1',
		organization_name: 'Client Co',
		organization_slug: 'client-co',
		requester_name: 'Pat Claimant',
		requester_email: 'pat@client-co.test',
		owner_name: 'Olive Owner',
		owner_email: 'olive@gmail.test',
		statement: 'I run the business; the owner left in March.',
		status: 'open',
		filed_at: '2030-01-03T09:00:00Z',
		respond_by: '2030-01-10T09:00:00Z',
		decided_at: null,
		decision_note: null,
		documents: [
			{ id: 'doc1', filename: 'papers.pdf', content_type: 'application/pdf', size_bytes: 9, uploaded_at: '2030-01-03T10:00:00Z' }
		]
	};

	test('support reads a dispute and grants it with a reason and its step-up', async ({ page }) => {
		await meAs(page, { is_platform_support: true, has_password: true, mfa_enabled: false });
		const decided: unknown[] = [];
		await page.route(
			(url) => url.pathname.startsWith(SUPPORT_URL),
			async (route) => {
				const url = route.request().url();
				if (url.endsWith('/decide')) {
					decided.push(route.request().postDataJSON());
					return route.fulfill({
						json: { ...DISPUTE, status: 'granted', decision_note: 'Papers name the requester.' }
					});
				}
				if (url.includes('/documents/')) {
					return route.fulfill({ body: '%PDF-1.4 x', contentType: 'application/pdf' });
				}
				return route.fulfill({ json: { items: [DISPUTE] } });
			}
		);
		await page.goto('/admin/ownership-disputes');
		await expect(page.getByRole('heading', { name: 'Ownership disputes' })).toBeVisible();
		const card = page.getByTestId('support-dispute');
		await expect(card).toContainText('Client Co');
		await expect(card).toContainText('pat@client-co.test');
		await expect(card).toContainText('I run the business; the owner left in March.');
		const download = page.waitForEvent('download');
		await card.getByRole('button', { name: 'Download papers.pdf' }).click();
		expect((await download).suggestedFilename()).toBe('papers.pdf');

		const grant = card.getByRole('button', { name: 'Grant ownership' });
		await expect(grant).toBeDisabled();
		await card.getByTestId('support-dispute-note').fill('Papers name the requester.');
		await grant.click();
		const dialog = page.getByTestId('support-dispute-dialog');
		await expect(dialog).toContainText('Pat Claimant becomes the owner of Client Co at once.');
		await dialog.getByLabel('Your password').fill('the-password');
		await dialog.getByTestId('account-step-up-confirm').click();
		await expect(page.getByText('Ownership granted. Both sides have been emailed.')).toBeVisible();
		expect(decided).toEqual([
			{ decision: 'grant', note: 'Papers name the requester.', step_up: { password: 'the-password' } }
		]);
		await expect(page.getByTestId('support-dispute')).toHaveCount(0);
	});

	test('anyone else is sent away', async ({ page }) => {
		await meAs(page, { is_platform_support: false });
		await page.goto('/admin/ownership-disputes');
		await expect(page).not.toHaveURL(/ownership-disputes/);
	});
});
