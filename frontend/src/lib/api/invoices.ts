// Typed helpers for the invoice routes that are not already reached through
// `stores/invoices.svelte.ts` (list/CRUD) or the modal's inline `api` calls.
// Routes through the shared `api` client (Bearer + X-Tenant-Slug + X-Entity-ID
// + 401-bounce) — never raw fetch. Backend: `backend/app/api/invoices.py`.
import { api } from '#lib/api.ts';
import type { Invoice } from '#lib/types/invoice.ts';
import type { ActionRefusal } from '#lib/api/actionVerdicts.ts';

/**
 * The invoice modal's workflow actions, each the server's verdict for the
 * caller: `null` when the endpoint would accept them, else the coded refusal it
 * would answer with.
 */
export type InvoiceActionVerdicts = {
	/** `POST /approve` — `review.review_refusals`. */
	approve: ActionRefusal;
	/** `POST /reject` — `review.review_refusals`. */
	reject: ActionRefusal;
	/** `POST /complete` (Submit / Send to ERP / Mark Complete) —
	 *  `api/workflow.workflow_action_refusals`, incl. the ERP export gate on an
	 *  approved invoice. Not covered: the required-fields check, which judges
	 *  what the reader has typed. */
	complete: ActionRefusal;
	/** `POST /send-to-erp` — the same push gates. */
	send_to_erp: ActionRefusal;
	/** `POST /retry-erp` — the same push gates, from `failed`. */
	retry_erp: ActionRefusal;
	/** `POST /resubmit` ("Resubmit for review") — `api/workflow.resubmit_refusal`:
	 *  the entry roles, a `rejected` invoice only, the clerk's entry window. */
	resubmit: ActionRefusal;
	/** `POST` / `PUT` / `DELETE /file` (Upload / Replace / Delete) —
	 *  `api/invoice_entry.manage_file_refusal`: the entry roles, the entry
	 *  window, and the document lock from `approved` on (decisions §363). */
	manage_file: ActionRefusal;
	/** `PATCH` carrying a financial field (amount, payee, …) and
	 *  `PUT /line-items` — `api/invoice_entry.edit_financials_refusal`: the
	 *  entry roles, the entry window, no AI read under way ({@link
	 *  INVOICE_STILL_EXTRACTING}), and the financial lock (from `approved`
	 *  on, and at a failed ERP push after approval — decisions §370). The
	 *  modal edits and sends the financial fields only while this is `null`. */
	edit_financials: ActionRefusal;
	/** The payment freeze on the money (decisions §857, §863) —
	 *  `paid_invoice_freeze.paid_edit_verdicts`: `invoice_amounts_have_payments`
	 *  when a payment row exists in any status, else `null`. Freezes the header
	 *  amounts, tax rate, currency and line figures; read with
	 *  `utils/invoicePaidFreeze.ts`. */
	edit_amounts: ActionRefusal;
	/** The same freeze on the payee (vendor, remittance address, payment
	 *  method): `invoice_payee_has_payments`, else `null`. */
	edit_payee: ActionRefusal;
	/** `POST /recall-approval` ("Recall approval") — `services/review.recall_refusal`:
	 *  `invoice.approve`, an approved invoice or one whose ERP push failed after
	 *  approval, no bill the ERP may hold, no live payment or virtual card
	 *  (decisions §374). */
	recall_approval: ActionRefusal;
	/** Not a refusal: `true` only while the recall is allowed and the invoice's
	 *  own approval steps can't be read, so an admin must replace them
	 *  (`replace_steps`) before anyone can approve it again (decisions §1006).
	 *  The recall dialog says so. */
	recall_needs_new_steps?: true;
	/** `GET /erp-orphan-bill` ("Find it in the ERP") — `erp_bill_void.
	 *  orphan_lookup_verdict`: `payment.void`, then an adapter with a lookup.
	 *  Present only on a failed push that may have left a bill in the ERP
	 *  (decisions §556 / §560); absent, nothing is offered. */
	erp_orphan_lookup_refusal?: ActionRefusal;
	/** `GET /erp-bill-confirmation` + `POST /confirm-erp-bill` ("This bill is
	 *  this invoice's…") — `erp_bill_confirm.confirm_lookup_refusal`:
	 *  `payment.void` and a role that may retry the push, then an ERP whose
	 *  bill key may be shared. Present only on a push last refused
	 *  `erp_bill_key_shared` (decisions §587); absent, nothing is offered. */
	erp_bill_confirm_refusal?: ActionRefusal;
	/** `POST /void-erp` ("Void Bill in ERP") — `erp_bill_void.invoice_void_refusal`:
	 *  `payment.void` and a role that may push, a confirmed bill at
	 *  `sent_to_erp` / `posted_in_erp`, an ERP able to void it, no void already
	 *  running (decisions §595). `erp_void_no_bill` hides the control. */
	void_erp: ActionRefusal;
	/** `POST /replace-approval-steps` ("Replace Approval Steps") —
	 *  `services/approval_steps_repair`: an admin, and an active workflow that
	 *  can take over. Present only on an invoice in review that nobody can
	 *  approve because its own steps can't be read (decisions §945); absent,
	 *  nothing is offered. */
	replace_steps?: ActionRefusal;
};

/** `invoice_not_completable` — `/complete` from a status it does not advance
 *  (anything but `new` / `approved`). About the status, not something the
 *  reader can act on, so the modal hides Submit rather than explaining it. */
export const INVOICE_NOT_COMPLETABLE = 'invoice_not_completable';
/** `invoice_not_erp_sendable` — `/send-to-erp` on an invoice not `approved`. */
export const INVOICE_NOT_ERP_SENDABLE = 'invoice_not_erp_sendable';
/** `invoice_not_erp_retryable` — `/retry-erp` on anything but an approved
 *  invoice's failed push. Hidden, like {@link INVOICE_NOT_COMPLETABLE}. */
export const INVOICE_NOT_ERP_RETRYABLE = 'invoice_not_erp_retryable';
/** `invoice_not_resubmittable` — `/resubmit` on anything but a `rejected`
 *  invoice. Hidden, like {@link INVOICE_NOT_COMPLETABLE}. */
export const INVOICE_NOT_RESUBMITTABLE = 'invoice_not_resubmittable';
/** `invoice_document_locked` — the `/file` routes on an approved invoice. */
export const INVOICE_DOCUMENT_LOCKED = 'invoice_document_locked';
/** `invoice_financially_locked` — `PATCH` (a financial field) or
 *  `PUT /line-items` on an approved invoice, or on one whose ERP push failed
 *  after approval (`models/invoice_status.financially_locked`, decisions §370). */
export const INVOICE_FINANCIALLY_LOCKED = 'invoice_financially_locked';
/** `invoice_still_extracting` — `PATCH` or `PUT /line-items` on an invoice an
 *  AI read is under way for: the read would replace the edit (decisions §996). */
export const INVOICE_STILL_EXTRACTING = 'invoice_still_extracting';
/** `invoice_not_recallable` — `/recall-approval` on an invoice holding no
 *  approval to take back. Hidden, like {@link INVOICE_NOT_COMPLETABLE}. */
export const INVOICE_NOT_RECALLABLE = 'invoice_not_recallable';
/** `erp_void_no_bill` — `/void-erp` on an invoice holding no bill in the ERP.
 *  Hidden, like {@link INVOICE_NOT_COMPLETABLE}. */
export const ERP_VOID_NO_BILL = 'erp_void_no_bill';

/**
 * The server's verdicts on the caller's workflow actions for this invoice
 * (`GET /api/invoices/{id}/review-actions`), computed from the gates each
 * endpoint enforces. The modal offers Approve / Reject / Submit / Retry ERP
 * from this and nothing else — see `#lib/api/actionVerdicts.ts`.
 */
export function getReviewActions(invoiceId: string): Promise<InvoiceActionVerdicts> {
	return api.get(`/api/invoices/${invoiceId}/review-actions`);
}

/**
 * Recall an invoice's approval (`POST /api/invoices/{id}/recall-approval`):
 * back to `ready_for_review`, so its frozen figures can be corrected and
 * approved again through the whole chain. The reason is required and lands on
 * the `invoice.approval_recalled` audit row. Offered from the `recall_approval`
 * verdict only (decisions §374).
 */
export function recallApproval(invoiceId: string, reason: string): Promise<Invoice> {
	return api.post<Invoice>(`/api/invoices/${invoiceId}/recall-approval`, { reason });
}

/**
 * Replace an invoice's unreadable approval steps with the active workflow's
 * (`POST /api/invoices/{id}/replace-approval-steps`, decisions §945). Offered
 * from the `replace_steps` verdict only.
 */
export function replaceApprovalSteps(invoiceId: string): Promise<Invoice> {
	return api.post<Invoice>(`/api/invoices/${invoiceId}/replace-approval-steps`, {});
}

/** What `POST /void-erp` answers: 201 on a void, 200 `replayed` on a repeat. */
export type VoidErpResult = {
	invoice_id: string;
	erp_document_id: string;
	invoice_status: string;
	replayed: boolean;
};

/**
 * Void, in the ERP, the bill a push created for this invoice
 * (`POST /api/invoices/{id}/void-erp`, decisions §595): the invoice returns to
 * `approved`, so its approval can be recalled. `erpDocumentId` is the bill the
 * reader saw — the server refuses `erp_void_bill_changed` if the invoice now
 * holds another, so a repeat never voids a bill nobody chose. Offered from the
 * `void_erp` verdict only.
 */
export function voidErpBill(
	invoiceId: string,
	erpDocumentId: string,
	reason: string
): Promise<VoidErpResult> {
	return api.post<VoidErpResult>(`/api/invoices/${invoiceId}/void-erp`, {
		erp_document_id: erpDocumentId,
		reason
	});
}

/**
 * Route an inter-company charge — generate the mirror **payable** under the
 * counterparty entity (`POST /api/invoices/{id}/route-intercompany`).
 *
 * Returns the MIRROR invoice, not the origin: the origin's own
 * `intercompany_mirror_id` is set by the same call, so a caller that renders
 * the origin must re-read it (or the list) afterwards rather than assuming the
 * response is the row it started from.
 *
 * Gated `admin` / `ap_manager` (clerks and CFO excluded — see the router's
 * `require_roles`). The backend refuses a counterparty equal to the invoice's
 * own entity with a 400 ("an entity cannot bill itself") and an unknown entity
 * id with a 404; both arrive as an `ApiError` carrying the backend's own
 * PII-free `detail`, so render `e.message` rather than inventing copy.
 *
 * Idempotent by construction: the origin is row-locked, the service
 * short-circuits on an existing `intercompany_mirror_id` and returns the SAME
 * mirror, and `uq_invoice_intercompany_mirror` turns a genuine race into a
 * clean 409. A second deliberate call is therefore never how the UI should
 * behave — once `intercompany_mirror_id` is set, show the routed state.
 * See `backend/docs/inter-company.md`.
 */
export function routeIntercompany(
	invoiceId: string,
	counterpartyEntityId: string
): Promise<Invoice> {
	return api.post<Invoice>(`/api/invoices/${invoiceId}/route-intercompany`, {
		counterparty_entity_id: counterpartyEntityId
	});
}
