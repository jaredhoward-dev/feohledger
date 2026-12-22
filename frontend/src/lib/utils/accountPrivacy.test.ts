import { describe, expect, it } from 'vitest';
import { erasureBlockers, erasureDeferrals, openRecordCounts } from './accountPrivacy.ts';
import { loadAllMessages } from '#lib/i18n/allMessages.ts';
import { interpolate } from '#lib/i18n/interpolate.ts';
import { SUPPORTED_LOCALES } from '#lib/i18n/locale.ts';
import type { MessageKey } from '#lib/i18n/messages.ts';

const onPlatform = (hostname: string) => hostname.endsWith('.example.com');

describe('erasureBlockers', () => {
	it('reads each kind, with a sign-in link only where the way out is to sign in', () => {
		expect(
			erasureBlockers(
				{
					blockers: [
						{
							kind: 'workspace_member',
							name: 'Acme Corp',
							slug: 'acme',
							is_owner: false,
							sign_in_url: 'https://acme.example.com/login'
						},
						{ kind: 'workspace_owner', name: 'Globex', slug: 'globex' },
						{ kind: 'last_admin', name: 'Initech', slug: 'initech' }
					]
				},
				onPlatform
			)
		).toEqual([
			{
				kind: 'workspace_member',
				name: 'Acme Corp',
				slug: 'acme',
				sign_in_url: 'https://acme.example.com/login?resume=1',
				count: null
			},
			{ kind: 'workspace_owner', name: 'Globex', slug: 'globex', sign_in_url: null, count: null },
			{ kind: 'last_admin', name: 'Initech', slug: 'initech', sign_in_url: null, count: null }
		]);
	});

	it('never links off the platform or to a non-http(s) URL', () => {
		const [a, b] = erasureBlockers(
			{
				blockers: [
					{ kind: 'workspace_member', name: 'A', slug: 'a', sign_in_url: 'javascript:alert(1)' },
					{ kind: 'workspace_member', name: 'B', slug: 'b', sign_in_url: 'https://b.evil.example/login' }
				]
			},
			onPlatform
		);
		expect(a.sign_in_url).toBeNull();
		expect(b.sign_in_url).toBeNull();
	});

	it('drops what it does not recognise, repeats, and over-long names', () => {
		const rows = erasureBlockers({
			blockers: [
				{ kind: 'something_new', name: 'X', slug: 'x' },
				{ kind: 'last_admin', name: '  ', slug: 'y' },
				null,
				{ kind: 'last_admin', name: 'n'.repeat(300), slug: 'z' },
				{ kind: 'last_admin', name: 'again', slug: 'z' }
			]
		});
		expect(rows).toHaveLength(1);
		expect(rows[0].name).toHaveLength(80);
	});

	it('is empty when the refusal lists nothing (the state changed mid-request)', () => {
		expect(erasureBlockers({ blockers: [] })).toEqual([]);
		expect(erasureBlockers({})).toEqual([]);
	});

	it('reads an open-record blocker with its count, and drops one it cannot count', () => {
		expect(
			erasureBlockers({
				blockers: [
					{ kind: 'open_invoices', count: 2, name: 'Acme Corp', slug: 'acme' },
					{ kind: 'open_approvals', count: 1, name: 'Acme Corp', slug: 'acme' },
					// No count, a zero, a fraction, a string: nothing a sentence can state.
					{ kind: 'open_payment_runs', name: 'Acme Corp', slug: 'acme' },
					{ kind: 'open_expenses', count: 0, name: 'Acme Corp', slug: 'acme' },
					{ kind: 'open_requisitions', count: 1.5, name: 'Acme Corp', slug: 'acme' },
					{ kind: 'open_vendor_reviews', count: '3', name: 'Acme Corp', slug: 'acme' },
					// A kind a newer server added.
					{ kind: 'open_something_else', count: 4, name: 'Acme Corp', slug: 'acme' },
					// A sign-in link is never taken from an open-record blocker.
					{
						kind: 'open_receiving',
						count: 1,
						name: 'Acme Corp',
						slug: 'acme',
						sign_in_url: 'https://acme.example.com/login'
					}
				]
			})
		).toEqual([
			{ kind: 'open_invoices', name: 'Acme Corp', slug: 'acme', sign_in_url: null, count: 2 },
			{ kind: 'open_approvals', name: 'Acme Corp', slug: 'acme', sign_in_url: null, count: 1 },
			{ kind: 'open_receiving', name: 'Acme Corp', slug: 'acme', sign_in_url: null, count: 1 }
		]);
	});
});

describe('erasureDeferrals', () => {
	const row = (over: Record<string, unknown>) => ({
		name: 'Acme Corp',
		slug: 'acme',
		recorded: true,
		answer_due: '2027-01-12',
		extended: false,
		extension_reason: null,
		...over
	});

	it('reads the due date, an extension with its reason, and what could not be recorded', () => {
		expect(
			erasureDeferrals({
				deferrals: [
					row({}),
					row({
						slug: 'globex',
						extended: true,
						answer_due: '2027-03-12',
						extension_reason: ' A dispute is open. '
					}),
					row({ slug: 'initech', recorded: false, answer_due: null })
				]
			})
		).toEqual([
			{ name: 'Acme Corp', slug: 'acme', state: 'due', answerDue: '2027-01-12' },
			{
				name: 'Acme Corp',
				slug: 'globex',
				state: 'extended',
				answerDue: '2027-03-12',
				reason: 'A dispute is open.'
			},
			{ name: 'Acme Corp', slug: 'initech', state: 'failed' }
		]);
	});

	it('never states a date the server did not send', () => {
		for (const answer_due of [null, undefined, '', 'soon', 20270112]) {
			expect(erasureDeferrals({ deferrals: [row({ answer_due })] })).toEqual([
				{ name: 'Acme Corp', slug: 'acme', state: 'recorded' }
			]);
		}
		// Not recorded wins over a date beside it.
		expect(erasureDeferrals({ deferrals: [row({ recorded: false })] })[0].state).toBe('failed');
	});

	it('is empty when nothing was recorded, and drops what it cannot read', () => {
		expect(erasureDeferrals({})).toEqual([]);
		expect(erasureDeferrals({ deferrals: [] })).toEqual([]);
		expect(
			erasureDeferrals({ deferrals: [null, 'x', row({ name: ' ' }), row({ recorded: 'yes' })] })
		).toEqual([]);
		expect(erasureDeferrals({ deferrals: [row({}), row({})] })).toHaveLength(1);
	});

	it('is stated in all six locales, and the way out no longer claims a recording', async () => {
		const params = { name: 'Acme', date: '12/01/2027', reason: 'A dispute is open.' };
		for (const loc of SUPPORTED_LOCALES) {
			const dict = await loadAllMessages(loc);
			const say = (key: MessageKey) => interpolate(dict[key], params, loc);
			for (const state of ['due', 'extended', 'recorded', 'failed'] as const) {
				const out = say(`workspaces.account.deferral.${state}`);
				expect(out, `${loc} ${state}`).toContain('Acme');
				expect(out, `${loc} ${state}`).not.toMatch(/[{}]/);
			}
			expect(say('workspaces.account.deferral.due')).toContain(params.date);
			expect(say('workspaces.account.deferral.extended')).toContain(params.reason);
			// Whether it was recorded is said per workspace, never in general.
			expect(dict['workspaces.account.deferral.rights'], loc).toBeTruthy();
		}
		const en = await loadAllMessages('en');
		expect(en['workspaces.account.erase.openRecordsWayOut']).not.toMatch(/recorded/);
		expect(en['workspaces.account.deferral.rights']).toMatch(/supervisory authority/);
	});
});

describe('openRecordCounts', () => {
	it('keeps the kinds it knows, in the server order, with positive whole counts', () => {
		expect(
			openRecordCounts({
				open_payment_runs: 1,
				open_invoices: 3,
				open_expenses: 0,
				open_approvals: -1,
				open_requisitions: '2',
				not_a_kind: 9
			})
		).toEqual([
			{ kind: 'open_invoices', count: 3 },
			{ kind: 'open_payment_runs', count: 1 }
		]);
	});

	it('reads nothing from anything that is not a mapping', () => {
		for (const raw of [null, undefined, 'open_invoices', 3, ['open_invoices']]) {
			expect(openRecordCounts(raw)).toEqual([]);
		}
	});
});
