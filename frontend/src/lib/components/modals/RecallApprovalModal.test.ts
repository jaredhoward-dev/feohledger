import { render } from 'svelte/server';
import { describe, expect, it, vi } from 'vitest';
import invoiceModalSource from './InvoiceModal.svelte?raw';

vi.mock('$app/env', () => ({ browser: false, dev: false, building: false }));
vi.mock('$app/env/public', () => ({
	PUBLIC_API_URL: 'http://localhost:8000',
	PUBLIC_PLATFORM_DOMAINS: '',
	PUBLIC_SITE_URL: ''
}));
vi.mock('$app/navigation', () => ({ goto: vi.fn() }));

import RecallApprovalModal from './RecallApprovalModal.svelte';

/**
 * A recall that leads to approval steps nobody can read (decisions §1006): the
 * dialog says an admin has to replace them, from the server's
 * `recall_needs_new_steps` alone.
 */
function html(needsNewSteps?: boolean): string {
	return render(RecallApprovalModal, {
		props: { invoiceId: 'inv-1', needsNewSteps, onclose: () => {}, onrecalled: () => {} }
	}).body;
}

describe('RecallApprovalModal', () => {
	it('says an admin must replace the steps, naming the action', () => {
		expect(html(true)).toContain('data-testid="recall-needs-new-steps"');
		expect(html(true)).toContain('until an admin opens it and chooses Replace Approval Steps.');
	});

	it('says nothing of it otherwise', () => {
		expect(html(false)).not.toContain('recall-needs-new-steps');
		expect(html()).not.toContain('recall-needs-new-steps');
	});

	it('is told by the server verdict', () => {
		expect(invoiceModalSource).toContain(
			'needsNewSteps={verdicts?.recall_needs_new_steps === true}'
		);
	});
});
