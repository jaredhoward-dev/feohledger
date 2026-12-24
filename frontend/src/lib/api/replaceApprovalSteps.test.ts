import { beforeEach, describe, expect, it, vi } from 'vitest';
import invoiceModalSource from '#lib/components/modals/InvoiceModal.svelte?raw';

/**
 * Replacing an invoice's unreadable approval steps (decisions §945): the client
 * call, and the seam in the invoice modal that keeps unsaved edits from being
 * lost when the action closes it. The click-through is
 * `tests-e2e/invoices/review-verdict.spec.ts`.
 */
const post = vi.fn();

vi.mock('#lib/api.ts', () => ({
	api: { post: (...args: unknown[]) => post(...args) }
}));

beforeEach(() => post.mockReset());

describe('replaceApprovalSteps', () => {
	it('posts to the invoice door', async () => {
		const { replaceApprovalSteps } = await import('./invoices.ts');
		post.mockResolvedValueOnce({ id: 'inv-1' });
		await replaceApprovalSteps('inv-1');
		expect(post).toHaveBeenCalledWith('/api/invoices/inv-1/replace-approval-steps', {});
	});
});

describe('the control in the invoice modal', () => {
	it('is disabled, with the reason, while there are unsaved edits', () => {
		expect(invoiceModalSource).toMatch(
			/replaceStepsRefusal = \$derived\([\s\S]*?hasUnsavedEdits\s*\?\s*m\('invoices\.modal\.replaceSteps\.saveFirst'\)/
		);
		expect(invoiceModalSource).toMatch(
			/data-testid="replace-steps"\s*disabled=\{[^}]*replaceStepsRefusal !== null\}/
		);
		expect(invoiceModalSource).toMatch(/id="replace-steps-refusal" reason=\{replaceStepsRefusal\}/);
	});
});
