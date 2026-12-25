// Types for the GDPR/CCPA privacy surface (`/admin/privacy`). Mirrors
// `backend/app/schemas/privacy.py` + `backend/app/models/data_subject_request.py`.
import type { StepUpProof } from '#lib/stores/auth.svelte.ts';
import type { ActionRefusal } from '#lib/api/actionVerdicts.ts';
import type { MessageKey } from '#lib/i18n/messages.ts';
import { overrideReasonReady } from '#lib/utils/overrideReason.ts';
import { openRecordCounts, type OpenRecordKind } from '#lib/utils/accountPrivacy.ts';

export const SUBJECT_TYPES = ['user', 'vendor_user', 'vendor_contact'] as const;
export type SubjectType = (typeof SUBJECT_TYPES)[number];

/** The catalogue key naming each subject type (settings slice, `admin.privacy.*`). */
export const SUBJECT_TYPE_LABEL_KEYS: Record<SubjectType, MessageKey> = {
	user: 'admin.privacy.subject.user',
	vendor_user: 'admin.privacy.subject.vendorUser',
	vendor_contact: 'admin.privacy.subject.vendorContact'
};

/** The key for a subject type's label, or `null` for one this build predates
 *  (the caller then shows the stored value verbatim). */
export function subjectTypeLabelKey(t: string): MessageKey | null {
	return SUBJECT_TYPE_LABEL_KEYS[t as SubjectType] ?? null;
}

/** What the identifier field means for each subject type — shown as the
 *  field hint so an admin doesn't have to guess between an email and a UUID. */
export const SUBJECT_IDENTIFIER_HINT_KEYS: Record<SubjectType, MessageKey> = {
	user: 'admin.privacy.identifierHint.user',
	vendor_user: 'admin.privacy.identifierHint.vendorUser',
	vendor_contact: 'admin.privacy.identifierHint.vendorContact'
};

/**
 * The bundle sections the server counts into `DSARResponse.record_counts`, in
 * the order the export summary lists them. Mirrors
 * `backend/app/services/privacy_export.py::DSAR_COUNTED_SECTIONS`;
 * `privacy.test.ts` reads that tuple and fails on drift (decisions §360).
 */
export const DSAR_COUNTED_SECTIONS = [
	'roles',
	'push_devices',
	'passkeys',
	'legal_acceptances',
	'assistant_usage',
	'ownership_disputes',
	'ownership_claims',
	'audit_events',
	'notifications',
	'assistant_conversations',
	'assistant_messages',
	'expense_reports',
	'expenses',
	'related_invoices',
	'related_payments',
	'portal_users',
	'contracts',
	'virtual_cards',
	'chat_messages',
	'vendor_change_requests',
	'sanctions_checks',
	'sanctions_adjudications',
	'privacy_requests',
	'documents'
] as const;
export type DsarCountedSection = (typeof DSAR_COUNTED_SECTIONS)[number];

/** Each counted section's `{n}`-plural label. */
export const DSAR_COUNT_LABEL_KEYS: Record<DsarCountedSection, MessageKey> = {
	roles: 'admin.privacy.count.roles',
	push_devices: 'admin.privacy.count.pushDevices',
	passkeys: 'admin.privacy.count.passkeys',
	legal_acceptances: 'admin.privacy.count.legalAcceptances',
	assistant_usage: 'admin.privacy.count.assistantUsage',
	ownership_disputes: 'admin.privacy.count.ownershipDisputes',
	ownership_claims: 'admin.privacy.count.ownershipClaims',
	audit_events: 'admin.privacy.count.auditEvents',
	notifications: 'admin.privacy.count.notifications',
	assistant_conversations: 'admin.privacy.count.assistantConversations',
	assistant_messages: 'admin.privacy.count.assistantMessages',
	expense_reports: 'admin.privacy.count.expenseReports',
	expenses: 'admin.privacy.count.expenses',
	related_invoices: 'admin.privacy.count.invoices',
	related_payments: 'admin.privacy.count.payments',
	portal_users: 'admin.privacy.count.portalUsers',
	contracts: 'admin.privacy.count.contracts',
	virtual_cards: 'admin.privacy.count.virtualCards',
	chat_messages: 'admin.privacy.count.chatMessages',
	vendor_change_requests: 'admin.privacy.count.vendorChangeRequests',
	sanctions_checks: 'admin.privacy.count.sanctionsChecks',
	sanctions_adjudications: 'admin.privacy.count.sanctionsAdjudications',
	privacy_requests: 'admin.privacy.count.privacyRequests',
	documents: 'admin.privacy.count.documents'
};

/** One summary line per counted section the export carries, in catalogue
 *  order. A section this build has no label for is skipped rather than shown
 *  as a raw identifier — `privacy.test.ts` keeps that set empty. */
export function dsarCountLines(
	counts: Record<string, number> | undefined
): { section: DsarCountedSection; key: MessageKey; n: number }[] {
	if (!counts) return [];
	return DSAR_COUNTED_SECTIONS.filter((s) => typeof counts[s] === 'number').map((section) => ({
		section,
		key: DSAR_COUNT_LABEL_KEYS[section],
		n: counts[section]
	}));
}

/** A second-factor proof for an unmasked export — the server reads `code` or
 *  `assertion` and ignores a password (`require_sensitive_step_up`). */
export type DSARStepUp = StepUpProof;

export interface DSARRequest {
	subject_type: SubjectType;
	identifier: string;
	/** Return bank details unmasked — `vendor_contact` only, needs the
	 *  `vendor.bank_change.approve` permission, a justification and `step_up`. */
	include_banking?: boolean;
	banking_justification?: string;
	step_up?: DSARStepUp;
}

export interface DSARResponse {
	request_id: string;
	subject_type: string;
	subject_id: string;
	generated_at: string;
	banking_disclosure: 'masked' | 'unmasked';
	// Loosely typed by design — a heterogeneous portable PII bundle.
	data: Record<string, unknown>;
	/** Typed per-section record counts of `data` (see `DSAR_COUNTED_SECTIONS`).
	 *  Optional only for a server that predates it. */
	record_counts?: Record<string, number>;
	/** Whether `data` is everything held. Each high-volume section is capped in
	 *  this response; `false` means at least one was cut (named in
	 *  `truncated_sections`) and the whole set is the download at
	 *  `full_bundle_url` (decisions §369). Optional only for an older server. */
	complete?: boolean;
	truncated_sections?: string[];
	/** API-relative path of the complete, uncapped bundle for this request
	 *  (`GET /api/privacy/dsar/{request_id}/bundle`). */
	full_bundle_url?: string | null;
}

export interface ErasureRequest {
	subject_type: SubjectType;
	identifier: string;
	confirm: true;
	note?: string;
}

export interface ErasureResponse {
	request_id: string;
	subject_type: string;
	subject_id: string;
	status: 'completed' | 'noop';
	already_erased: boolean;
	fields_redacted: number;
	record_counts: Record<string, unknown>;
	completed_at: string;
	/** Storage leg: `documents_failed > 0` means the erasure is INCOMPLETE and
	 *  should be re-run (`backend/app/schemas/privacy.py::ErasureResponse`). */
	documents_deleted: number;
	documents_retained: number;
	documents_failed: number;
	/** Deleted invoices' folders not emptied in this pass (decisions §592): may
	 *  hold the subject's document, so `> 0` also means re-run. */
	orphaned_objects_failed?: number;
	/** An override was recorded with it. False from the override route when
	 *  nothing was left to proceed past (decisions §876). */
	override_recorded?: boolean;
	/** Always 0 from an admin's erasure since #614 Phase 5: passkeys belong to
	 *  the account, which only its owner erases. Kept for the wire shape;
	 *  nothing renders it. */
	passkeys_deleted: number;
	sessions_revoked: number;
	/** A merged duplicate's erasure (decisions §954): change requests on the
	 *  vendor it went into whose origin nothing records, left for a person to
	 *  check. Ids and codes only. */
	unattributed_change_requests?: UnattributedChangeRequest[];
}

/** A change request an erasure could not attribute (decisions §954). */
export interface UnattributedChangeRequest {
	request_id: string;
	vendor_id: string;
	change_type: 'bank_details' | 'tax_id' | 'email' | string;
	status: string;
}

export type DataSubjectRequestType = 'dsar_export' | 'erasure';
/** `deferred`: an erasure waiting on open records (decisions §754).
 *  `superseded`: a deferred request the erasure was later carried out for
 *  (decisions §765); `completed_at` is when. */
export type DataSubjectRequestStatus = 'completed' | 'failed' | 'noop' | 'deferred' | 'superseded';

/**
 * What an admin does about each kind of open record holding a deferred
 * erasure: `backend/docs/privacy.md` § Deferred while open records still
 * name the person, the "How it is cleared" column. Keyed by the server's
 * kind name; `privacy.test.ts` holds it to every kind the client knows.
 */
export const DEFERRED_NEXT_KEYS: Readonly<Record<string, MessageKey>> = {
	open_invoices: 'admin.privacy.deferred.next.openInvoices',
	open_receiving: 'admin.privacy.deferred.next.openReceiving',
	open_quality_inspections: 'admin.privacy.deferred.next.openQualityInspections',
	open_exceptions: 'admin.privacy.deferred.next.openExceptions',
	open_approvals: 'admin.privacy.deferred.next.openApprovals',
	open_approval_steps: 'admin.privacy.deferred.next.openApprovalSteps',
	workflow_approver: 'admin.privacy.deferred.next.workflowApprover',
	open_payment_runs: 'admin.privacy.deferred.next.openPaymentRuns',
	open_expenses: 'admin.privacy.deferred.next.openExpenses',
	open_expense_preapprovals: 'admin.privacy.deferred.next.openExpensePreapprovals',
	open_requisitions: 'admin.privacy.deferred.next.openRequisitions',
	open_vendor_changes: 'admin.privacy.deferred.next.openVendorChanges',
	open_vendor_reviews: 'admin.privacy.deferred.next.openVendorReviews',
	open_portal_logins: 'admin.privacy.deferred.next.openPortalLogins',
	recurring_templates: 'admin.privacy.deferred.next.recurringTemplates',
	open_intake_requests: 'admin.privacy.deferred.next.openIntakeRequests'
};

/** The kinds holding a deferred request, with counts, from its stored
 *  `record_counts.held_by`; empty for any other row, and for a person no
 *  longer a member, whom nothing holds any more (decisions §876). */
export function deferredHolds(
	row: Pick<DataSubjectRequestSummary, 'status' | 'record_counts' | 'subject_removed'>
): { kind: OpenRecordKind; count: number }[] {
	return row.status === 'deferred' && !row.subject_removed ? openRecordCounts(row.record_counts?.held_by) : [];
}

/**
 * The deferred rows still to act on: the newest one per subject. An older
 * deferral of the same person says the same thing with staler counts, so the
 * page explains (and offers to ask again on) only the latest. `rows` is
 * newest first, as the API lists them.
 */
export function openDeferrals(
	rows: readonly Pick<DataSubjectRequestSummary, 'id' | 'status' | 'subject_id'>[]
): Set<string> {
	const seen = new Set<string>();
	const out = new Set<string>();
	for (const r of rows) {
		if (r.status !== 'deferred' || !r.subject_id || seen.has(r.subject_id)) continue;
		seen.add(r.subject_id);
		out.add(r.id);
	}
	return out;
}

export interface DataSubjectRequestSummary {
	id: string;
	request_type: DataSubjectRequestType;
	subject_type: string;
	subject_id: string | null;
	status: DataSubjectRequestStatus;
	requested_by: string | null;
	fields_redacted: number;
	record_counts: Record<string, unknown> | null;
	note: string | null;
	/** A merged duplicate's erasure (decisions §954, §963): the change requests
	 *  it could not attribute, kept on the row. Null on a row that stored no
	 *  list; one written before §963 has only
	 *  `record_counts.change_requests_origin_unknown`. Ids and codes only. */
	unattributed_change_requests?: UnattributedChangeRequest[] | null;
	created_at: string | null;
	completed_at: string | null;
	/** A deferred erasure only: the date (YYYY-MM-DD) an answer to the person
	 * is due, one calendar month after it was received or the date an admin
	 * extended it to (decisions §866, §867). */
	answer_due?: string | null;
	/** A deferred erasure only: the day by which the person must have been
	 * told of an extension, one month after receipt. */
	extension_tell_by?: string | null;
	/** A deferred erasure only: the last day to answer has passed, by the
	 * server's UTC date. */
	answer_overdue?: boolean;
	/** A deferred erasure only: the person is no longer a member here, so no
	 * open record holds the request, and what the workspace keeps of them is
	 * still to be erased (decisions §876). */
	subject_removed?: boolean;
	/** Why an extension recorded now would be refused, as the coded refusal the
	 * endpoint answers with; null when one can be recorded. */
	extension_refusal?: ActionRefusal;
	/** The latest date an extension recorded now may set; null when none can
	 * be (the first month is over, or it is at the limit). */
	extendable_until?: string | null;
	/** The extension in force, if one was recorded. */
	extended_due?: string | null;
	extended_at?: string | null;
	extension_reason?: string | null;
	/** When the mail service accepted the email telling the person of the
	 * extension in force (decisions §874); null when it is not known to be
	 * sent, and always on a workspace's own request, which emails nobody. */
	extension_emailed_at?: string | null;
}

/** Whether the person asked for this themselves. A workspace's own erasure of
 *  the same person is another request, with a due date of its own, and only
 *  the person's own request is shown to them (decisions §867). */
export function askedByPerson(
	row: Pick<DataSubjectRequestSummary, 'requested_by' | 'subject_id'>
): boolean {
	return row.subject_id !== null && row.requested_by === row.subject_id;
}

/** The sentence stating when the answer is, or was, due. Overdue is the
 *  server's word, never this client's clock. */
export function answerDueKey(
	row: Pick<DataSubjectRequestSummary, 'answer_overdue' | 'extended_at'>
): MessageKey {
	if (row.answer_overdue) {
		return row.extended_at
			? 'admin.privacy.deferred.answerOverdueExtended'
			: 'admin.privacy.deferred.answerOverdue';
	}
	return row.extended_at
		? 'admin.privacy.deferred.answerDueExtended'
		: 'admin.privacy.deferred.answerDue';
}

/** What to say about telling the person of an extension: that they were
 *  emailed, that the admin still has to, or nothing (`null`) when none is
 *  recorded or the request is the workspace's own. Emailed is the server's
 *  word alone: without it, the admin is asked to tell them. */
export function extensionToldKey(
	row: Pick<
		DataSubjectRequestSummary,
		'requested_by' | 'subject_id' | 'extended_at' | 'extension_emailed_at'
	>
): 'admin.privacy.deferred.emailed' | 'admin.privacy.deferred.tellBy' | null {
	if (!row.extended_at || !askedByPerson(row)) return null;
	return row.extension_emailed_at
		? 'admin.privacy.deferred.emailed'
		: 'admin.privacy.deferred.tellBy';
}

/** Whether Extend is rendered at all, disabled with the server's reason or
 *  not. Hidden while no verdict has arrived, and for a request already carried
 *  out elsewhere, which has no answer left to put off. */
export function extensionOffered(refusal: ActionRefusal | undefined): boolean {
	return refusal !== undefined && refusal?.code !== 'erasure_extension_not_deferred';
}

/** The dates an extension of a deferred erasure may set, inclusive, and the
 *  day by which the person must be told of it. All `YYYY-MM-DD`. */
export interface ExtensionWindow {
	from: string;
	to: string;
	tellBy: string;
}

/** The day after a `YYYY-MM-DD` date, or null for anything else. */
function dayAfter(day: string): string | null {
	const at = /^\d{4}-\d{2}-\d{2}$/.test(day) ? Date.parse(`${day}T00:00:00Z`) : NaN;
	return Number.isNaN(at) ? null : new Date(at + 86_400_000).toISOString().slice(0, 10);
}

/** What an extension of this request may set, or null when the server takes
 *  none: it decides that (`extendable_until`), never this client's clock. */
export function extensionWindow(
	row: Pick<
		DataSubjectRequestSummary,
		'status' | 'answer_due' | 'extension_tell_by' | 'extendable_until'
	>
): ExtensionWindow | null {
	if (row.status !== 'deferred') return null;
	if (!row.answer_due || !row.extension_tell_by || !row.extendable_until) return null;
	const from = dayAfter(row.answer_due);
	if (from === null || from > row.extendable_until) return null;
	return { from, to: row.extendable_until, tellBy: row.extension_tell_by };
}

/** Whether the server would take this reason and date. */
export function extensionReady(reason: string, due: string, window: ExtensionWindow): boolean {
	return overrideReasonReady(reason) && due >= window.from && due <= window.to;
}

export interface DataSubjectRequestList {
	total: number;
	requests: DataSubjectRequestSummary[];
}
