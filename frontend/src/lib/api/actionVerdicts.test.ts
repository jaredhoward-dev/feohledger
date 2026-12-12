/**
 * The page side of the action verdicts (issue #575): a control is offered from
 * the server's answer alone, an unanswered verdict offers nothing, and a
 * refusal is stated in the reader's language when this build knows its code.
 */
import { beforeAll, describe, expect, it } from 'vitest';
import { en as enMain } from '../i18n/locales/en';
import { enRefusal } from '../i18n/locales/refusal/en';
import { interpolate } from '../i18n/interpolate';
import type { MessageKey } from '../i18n/messages';
import {
	ROLE_NOT_PERMITTED,
	isAllowed,
	isOffered,
	isSoleUserSegregation,
	offersBulk,
	refusalText,
	tallyBulkVerdicts,
	verdictWait
} from './actionVerdicts';
import { loadRefusalRegistry } from './refusalRegistry.svelte';

// The registry is a lazy chunk the root layout loads at startup
// (`refusalRegistry.svelte.ts`); these cases are about after it has landed.
beforeAll(() => loadRefusalRegistry());

const en = { ...enMain, ...enRefusal };

const t = (key: MessageKey, params?: Record<string, string | number>) =>
	interpolate((en as Record<string, string>)[key], params, 'en');

const sod = { code: 'payment_run_segregation', message: 'server English', params: {} };

describe('isAllowed', () => {
	it('is true only for an explicit null — the server said yes', () => {
		expect(isAllowed(null)).toBe(true);
		expect(isAllowed(sod)).toBe(false);
	});

	it('fails closed on a verdict that never arrived', () => {
		expect(isAllowed(undefined)).toBe(false);
	});
});

describe('isOffered', () => {
	it('renders a control the reader may press, or one refused for a reason they can act on', () => {
		expect(isOffered(null)).toBe(true);
		expect(isOffered(sod)).toBe(true);
	});

	it('hides a control the reader’s role can never use, and one with no verdict yet', () => {
		expect(isOffered({ code: ROLE_NOT_PERMITTED, message: 'x' })).toBe(false);
		expect(isOffered(undefined)).toBe(false);
	});
});

describe('refusalText', () => {
	it('localizes a code this build knows', () => {
		expect(refusalText(sod, t)).toBe(en['refusal.paymentRunSegregation']);
		expect(
			refusalText({ code: 'vendor_change_self_provisioned', message: 'x', params: {} }, t)
		).toBe(en['refusal.vendorChangeSelfProvisioned']);
		expect(refusalText({ code: 'invoice_not_in_review', message: 'x', params: {} }, t)).toBe(
			en['refusal.invoiceNotInReview']
		);
	});

	it('localizes the invoice modal’s Submit / Retry ERP refusals', () => {
		// `GET /api/invoices/{id}/review-actions` → `complete` / `send_to_erp` /
		// `retry_erp` (api/workflow.workflow_action_refusals).
		const cases: [string, keyof typeof en][] = [
			['invoice_not_completable', 'refusal.invoiceNotCompletable'],
			['invoice_entry_window_closed', 'refusal.invoiceEntryWindowClosed'],
			['invoice_not_erp_sendable', 'refusal.invoiceNotErpSendable'],
			['invoice_not_erp_retryable', 'refusal.invoiceNotErpRetryable']
		];
		for (const [code, key] of cases) {
			expect(refusalText({ code, message: 'x', params: { status: 'paid' } }, t)).toBe(en[key]);
		}
		// The ERP export gate's codes keep the ERP panel's own sentence.
		expect(
			refusalText(
				{
					code: 'exception_blocks_erp_export',
					message: 'x',
					params: { exception_type: 'duplicate' }
				},
				t
			)
		).not.toBe('x');
	});

	it('localizes the invoice modal’s file and financial-lock refusals', () => {
		// `GET /api/invoices/{id}/review-actions` → `manage_file` /
		// `edit_financials` (api/invoice_entry, decisions §363 / §370).
		expect(
			refusalText({ code: 'invoice_document_locked', message: 'x', params: { status: 'failed' } }, t)
		).toBe(en['refusal.invoiceDocumentLocked']);
		expect(
			refusalText(
				{ code: 'invoice_financially_locked', message: 'x', params: { status: 'failed' } },
				t
			)
		).toBe(en['refusal.invoiceFinanciallyLocked']);
	});

	it('treats an unanswered financial-lock verdict as locked', () => {
		// The modal derives `financiallyLocked` as `!isAllowed(verdict)`: until
		// the server answers, the money fields are not edited or sent.
		const lock = { code: 'invoice_financially_locked', message: 'x', params: {} };
		expect(!isAllowed(undefined)).toBe(true);
		expect(!isAllowed(lock)).toBe(true);
		expect(!isAllowed(null)).toBe(false);
	});

	it('falls back to the server sentence for a code it predates', () => {
		expect(refusalText({ code: 'some_future_code', message: 'Server says no.' }, t)).toBe(
			'Server says no.'
		);
	});

	it('is empty for no refusal', () => {
		expect(refusalText(null, t)).toBe('');
	});
});

describe('tallyBulkVerdicts (decisions §507)', () => {
	const refusal = { code: 'contract_status_refused', message: 'no', params: {} };
	const rows = [
		{ id: 'a', v: null },
		{ id: 'b', v: refusal },
		{ id: 'c', v: undefined }
	] as const;
	const of = (r: (typeof rows)[number]) => r.v;

	it('counts allowed, refused (incl. an unanswered verdict) and unloaded ids', () => {
		expect(tallyBulkVerdicts(['a', 'b', 'c', 'zz'], rows, of)).toEqual({
			allowed: 1,
			refused: 2,
			unknown: 1
		});
	});

	it('offers an action only when some selected row takes it or is not loaded', () => {
		expect(offersBulk(tallyBulkVerdicts(['b', 'c'], rows, of))).toBe(false);
		expect(offersBulk(tallyBulkVerdicts(['a', 'b'], rows, of))).toBe(true);
		expect(offersBulk(tallyBulkVerdicts(['b', 'zz'], rows, of))).toBe(true);
		expect(offersBulk(tallyBulkVerdicts([], rows, of))).toBe(false);
	});
});

describe('isSoleUserSegregation', () => {
	it('is true only for a segregation refusal flagged sole_user', () => {
		const seg = { code: 'approval_segregation', message: 'x' };
		expect(isSoleUserSegregation({ ...seg, params: { sole_user: true } })).toBe(true);
		expect(isSoleUserSegregation({ ...seg, params: {} })).toBe(false);
		expect(isSoleUserSegregation(seg)).toBe(false);
		expect(
			isSoleUserSegregation({ code: 'approval_segregation_receiver', message: 'x', params: { sole_user: true } })
		).toBe(false);
		expect(isSoleUserSegregation(null)).toBe(false);
		expect(isSoleUserSegregation(undefined)).toBe(false);
	});
});

describe('verdictWait (a write shaped by the verdicts waits for them)', () => {
	it('waits while the verdicts are on their way', () => {
		expect(verdictWait(undefined, false, true)).toBe('loading');
	});

	it('stays closed when the read failed, never falling back to enabled', () => {
		expect(verdictWait(undefined, true, true)).toBe('failed');
		// A failure wins over a stale answer still held: the modal drops it on
		// failure, but the gate does not rely on that.
		expect(verdictWait({ edit_financials: null }, true, true)).toBe('failed');
	});

	it('lets the write go once the server has answered, refusals included', () => {
		expect(verdictWait({ edit_financials: null }, false, true)).toBeNull();
		// A refused `edit_financials` still allows Save: it sends the
		// non-financial fields only. The wait is about having an answer.
		expect(
			verdictWait({ edit_financials: { code: 'invoice_financially_locked', message: 'x' } }, false, true)
		).toBeNull();
	});

	it('does not wait when nothing was asked', () => {
		expect(verdictWait(undefined, false, false)).toBeNull();
	});
});
