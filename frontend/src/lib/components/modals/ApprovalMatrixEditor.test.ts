import { render } from 'svelte/server';
import { describe, expect, it, vi } from 'vitest';

// SvelteKit virtual modules the plain vitest config does not provide, reached
// through the i18n store and the API client.
vi.mock('$app/env', () => ({ browser: false }));
vi.mock('$app/env/public', () => ({
	PUBLIC_API_URL: '',
	PUBLIC_PLATFORM_DOMAINS: '',
	PUBLIC_SITE_URL: ''
}));
vi.mock('$app/navigation', () => ({ goto: vi.fn() }));
vi.mock('$app/state', () => ({ page: { url: new URL('http://localhost/'), params: {} } }));

import { en } from '#lib/i18n/locales/en.ts';
import ApprovalMatrixEditor from './ApprovalMatrixEditor.svelte';

/**
 * How the chain editor draws a level the server would refuse (decisions §921).
 * A list that cannot be read must never look like an empty one, which opens the
 * level to every approver.
 */
const ANN = '00000000-0000-0000-0000-000000000001';

function html(level: unknown): string {
	const users = [{ id: ANN, full_name: 'Ann Ode', email: 'ann@example.com', is_active: true }];
	return render(ApprovalMatrixEditor, {
		props: { chain: [level], users, onchange: () => {} } as never
	}).body;
}

const sound = {
	name: 'First',
	min_amount: null,
	max_amount: null,
	approver_ids: [ANN],
	required_approvals: 1,
	parallel_mode: 'any',
	routing_rules: [],
	escalation_hours: null,
	escalation_to_user_ids: []
};

describe('ApprovalMatrixEditor', () => {
	it('opens on an approver list that cannot be read, and asks for a choice', () => {
		for (const level of [{ ...sound, approver_ids: null }, { ...sound, approver_ids: 0 }, null]) {
			const out = html(level);
			expect(out).toContain('data-testid="approvers-unreadable"');
			expect(out).toContain(en['approvalMatrix.anyApprover']);
			expect(out).toContain('Ann Ode');
			expect(out).not.toContain(en['approvalMatrix.noApprovers']);
		}
	});

	it('says that an empty list is open to everyone', () => {
		for (const level of [{ ...sound, approver_ids: [] }, { name: 'No keys' }]) {
			const out = html(level);
			expect(out).toContain(en['approvalMatrix.noApprovers']);
			expect(out).not.toContain('approvers-unreadable');
			expect(out).not.toContain(en['approvalMatrix.anyApprover']);
		}
	});

	it('opens on the other lists of a level when they cannot be read', () => {
		for (const key of ['routing_rules', 'escalation_to_user_ids']) {
			const out = html({ ...sound, escalation_hours: 4, [key]: null });
			expect(out).toContain(en['approvalMatrix.unreadable']);
		}
	});

	it('says under the level what would stop it from being saved', () => {
		expect(html(sound)).not.toContain('field-warning');
		const short = html({ ...sound, required_approvals: 2 });
		expect(short).toContain('data-testid="approvers-short"');
		expect(short).toContain('field-warning');
		expect(html({ ...sound, min_amount: '9', max_amount: '1' })).toContain(
			en['approvalMatrix.bandEmpty']
		);
	});
});
