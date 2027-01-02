/**
 * Localizing the backend's coded refusals — the one registry the transport
 * consults before it falls back to the server's English.
 *
 * A refusal a user is expected to ACT on arrives as `detail = {code, message,
 * params}` (`backend/app/api/refusals.py::coded_refusal`): a stable `code`, the
 * typed `params` its sentence needs (money as exact decimal strings beside
 * their currency), and the English `message` as the fallback. `api.ts::
 * apiErrorFromBody` calls {@link localizeApiDetail} once per error response, so
 * every toast and banner on every page is stated in the reader's language
 * without a per-call-site change (`docs/decisions.md` §232).
 *
 * The registry, in the order it is tried:
 *
 * 1. the GL-chart refusal (`api/glChartRefusal.ts`) — structured, not
 *    `{code, params}`, so it keeps its own parser;
 * 2. the money-path refusals below — approval segregation and the named
 *    approver / chain-reuse gates, the CFO and max-amount gates (invoice and
 *    expense report), the exception queue's segregation refusal, credit-memo
 *    application, the invoice stale-edit 409, a wrong authenticator code, and
 *    the no-rail pilot's refusals (a record-only tenant's dispatch refusal,
 *    recording a payment made outside FeohLedger, the NACHA bank file), and
 *    the plan-feature 402 every tier gate answers with, recording or
 *    cancelling a goods receipt, an ERP send refused for an open duplicate
 *    or fraud exception or because FeohLedger is already paying the invoice
 *    (both stated by `api/erpRefusals.ts`), an ERP sync
 *    refused because the connection is gone or the listing is incomplete,
 *    and every self-service signup refusal (the workspace address, the
 *    email and name checks, the captcha, the verification link), the
 *    shared rate limiter's 429 on every surface it guards, and every vendor
 *    merge refusal (self-merge, cross-entity, a payments-blocked duplicate,
 *    an ERP company where both are linked to different supplier records, a
 *    duplicate holding approved invoices still to be paid), and the refusals
 *    of the vendor ERP unlink that is that conflict's way through, and the
 *    invoice state machine's own refusals (an edge it has no transition for,
 *    the recall's edges, the once-approved rules);
 * 3. the auth step-up / passkey refusals (`api/authRefusals.ts`).
 *
 * **Anything this build cannot state → `null`**, and the caller renders the
 * server's sentence: an unknown code (a newer backend), a known code whose
 * params are missing or malformed (a sentence with a blank where a figure
 * belongs is worse than the server's complete English one).
 *
 * A client that BRANCHES on a refusal keys on `ApiError.code`, never on the
 * text — the text is localized here, so a substring match would fail in five
 * locales. {@link INVOICE_STALE_EDIT} is the one a page branches on today.
 *
 * Imports nothing from the Svelte runtime or `$app/*` (the caller passes `m`
 * in), so it stays unit-testable under vitest's node environment.
 */
import type { MessageKey } from '#lib/i18n/messages.ts';
import { getActiveFormatLocale } from '#lib/i18n/formatLocale.ts';
import { formatMoney } from '#lib/utils/money.ts';
import { formatPercent } from '#lib/utils/percent.ts';
import { formatDate } from '#lib/utils/time.ts';
import { invoiceStatusLabelKey } from '#lib/types/invoice.ts';
import { cardStatusLabelKey, paymentStatusLabelKey } from '#lib/types/payment.ts';
import { exceptionTypeFallback, exceptionTypeLabelKey } from '#lib/types/exception.ts';
import { nachaFieldLabelKey } from '#lib/types/paymentExecution.ts';
import { localizeGlChartRefusal, parseGlChartRefusal } from '#lib/api/glChartRefusal.ts';
import { authRefusalText } from '#lib/api/authRefusals.ts';
import { ownWorkspaceSignInUrl } from '#lib/api/sessionRejection.ts';
import { pickerWorkspaces } from '#lib/utils/workspaces.ts';
import {
	CURRENCY_BLOCKS_ERP_EXPORT,
	ERP_CALL_BUDGET_EXHAUSTED,
	EXCEPTION_BLOCKS_ERP_EXPORT,
	PAYMENT_BLOCKS_ERP_EXPORT,
	VENDOR_BLOCKS_ERP_EXPORT,
	erpRefusalText
} from '#lib/api/erpRefusals.ts';
import { apiErrorCode } from '#lib/utils/apiError.ts';
import { resolvedOnly } from '#lib/api/resolvedOnly.ts';
import { formatList } from '#lib/utils/list.ts';
import { openRecordCounts, type OpenRecordKind } from '#lib/utils/accountPrivacy.ts';
import { isPlanFeature, planFeatureLabelKey, planTierLabelKey } from '#lib/types/planFeatures.ts';
import { refusalBlockers } from '#lib/types/workspaceClosureRefusal.ts';
import { vendorStatusLabelKey } from '#lib/types/vendor.ts';
import { expenseReportStatusLabelKey } from '#lib/types/expense.ts';
import { intakeStatusLabelKey } from '#lib/types/intake.ts';
import { requisitionStatusLabelKey } from '#lib/types/requisition.ts';
import { contractStatusLabelKey } from '#lib/types/contract.ts';

import {
	COMPANY_FIELD_INVALID,
	CREDENTIAL_BLOCK_UNOPENABLE,
	INVOICE_ENTRY_WINDOW_CLOSED,
	INVOICE_REQUIRED_FIELDS_MISSING,
	INVOICE_STALE_APPROVAL,
	INVOICE_STALE_EDIT,
	SIGNUP_EMAIL_HAS_WORKSPACE,
	USD_FIGURE_IMPLAUSIBLE,
	WORKSPACE_NAME_INVALID
} from '#lib/api/refusalCodes.ts';

// The codes a page branches on live in `refusalCodes.ts`, so a page can key on
// one without bundling this registry (`refusalRegistry.svelte.ts`).
export {
	COMPANY_FIELD_INVALID,
	CREDENTIAL_BLOCK_UNOPENABLE,
	INVOICE_ENTRY_WINDOW_CLOSED,
	INVOICE_REQUIRED_FIELDS_MISSING,
	INVOICE_STALE_APPROVAL,
	INVOICE_STALE_EDIT,
	SIGNUP_EMAIL_HAS_WORKSPACE,
	USD_FIGURE_IMPLAUSIBLE,
	WORKSPACE_NAME_INVALID
};

type Translate = (key: MessageKey, params?: Record<string, string | number>) => string;
type Params = Record<string, unknown>;

/** A plan-feature gate's 402 (`backend/app/api/deps.py::PLAN_FEATURE_REQUIRED`). */
export const PLAN_FEATURE_REQUIRED = 'plan_feature_required';

/** The `params.chain_conflict` an `approval_segregation` refusal carries when
 *  the refused approver holds a seat on a chain level segregation leaves
 *  unable to clear — an `all` level (decisions §606) or an `any` level left
 *  short of `required` (§612)
 *  (`backend/app/services/approval_chain.py::APPROVAL_CHAIN_SEGREGATION_CONFLICT`). */
export const APPROVAL_CHAIN_SEGREGATION_CONFLICT = 'approval_chain_segregation_conflict';





/**
 * The `/api/signup/*` refusals that are about ONE form field carry
 * `params.field`, the `SignupStartRequest` field name, so the signup page can
 * put the (already localized) sentence under that field
 * (`backend/app/api/signup.py`). `null` when the refusal names no field.
 */
export function refusalField(params: Record<string, unknown>): string | null {
	const field = params.field;
	return typeof field === 'string' && field ? field : null;
}


/** The field names that refusal sends, labelled as the invoice table heads them. */
const INVOICE_FIELD_KEYS: Record<string, MessageKey> = {
	vendor: 'invoices.col.vendor',
	invoice_number: 'invoices.col.invoiceNumber',
	amount: 'invoices.col.amount'
};

// --- param readers: `null` means "malformed — fall back to the message" ----

function str(params: Params, key: string): string | null {
	const v = params[key];
	return typeof v === 'string' && v.trim() ? v : null;
}

/** An exact decimal string (`"12000.00"`), as `json_money_string` sends it. */
function moneyStr(params: Params, key: string): string | null {
	const v = str(params, key);
	return v !== null && /^-?\d+(\.\d+)?$/.test(v) ? v : null;
}

function currency(params: Params, key: string): string | null {
	const v = str(params, key);
	return v !== null && /^[A-Za-z]{3}$/.test(v) ? v.toUpperCase() : null;
}

function money(params: Params, amountKey: string, currencyKey: string): string | null {
	const amount = moneyStr(params, amountKey);
	const code = currency(params, currencyKey);
	if (amount === null || code === null) return null;
	return formatMoney(amount, { currency: code });
}

/**
 * A figure in the INVOICE's own currency, which is `null` for an invoice that
 * names none. Then the figure renders bare (the `formatMoney` rule), never with
 * a borrowed symbol; only a currency that is present but malformed falls back.
 */
function invoiceMoney(params: Params, amountKey: string, currencyKey: string): string | null {
	const raw = params[currencyKey];
	if (raw !== null && raw !== undefined) return money(params, amountKey, currencyKey);
	const amount = moneyStr(params, amountKey);
	return amount === null ? null : formatMoney(amount, { currency: null });
}

/** A status named inside a sentence: its label when this build knows it,
 *  otherwise the raw value (visible and searchable, never blank). */
function statusLabel(
	status: string,
	keyFor: (s: string) => MessageKey | null,
	t: Translate
): string {
	const key = keyFor(status);
	return key ? t(key) : status;
}

const CREDIT_MEMO_STATUS_KEYS: Record<string, MessageKey> = {
	open: 'creditMemos.status.open',
	applied: 'creditMemos.status.applied',
	void: 'creditMemos.status.void'
};

const DISCOUNT_OFFER_STATUS_KEYS: Record<string, MessageKey> = {
	offered: 'discounts.status.offered',
	accepted: 'discounts.status.accepted',
	captured: 'discounts.status.captured',
	declined: 'discounts.status.declined',
	expired: 'discounts.status.expired'
};

const EXPERIMENT_STATUS_KEYS: Record<string, MessageKey> = {
	draft: 'experiments.status.draft',
	running: 'experiments.status.running',
	concluded: 'experiments.status.concluded'
};

const SUGGESTION_STATUS_KEYS: Record<string, MessageKey> = {
	open: 'adaptive.suggestions.status.open',
	stale: 'adaptive.suggestions.status.stale',
	applied: 'adaptive.suggestions.status.applied',
	dismissed: 'adaptive.suggestions.status.dismissed'
};

// --- the invoice approval money gates ---------------------------------------

/**
 * The two optional notes a money-gate refusal carries after its sentence: the
 * structuring aggregate (`recent_spend` set) and what was actually measured
 * (`expressible: false`, or a `measured_amount` in the limit's currency). A
 * malformed note → `null` for the whole refusal, never a half-stated one.
 */
function gateNotes(params: Params, t: Translate): string[] | null {
	const notes: string[] = [];
	if (params.recent_spend !== null && params.recent_spend !== undefined) {
		// A window holding another currency is stated in the gate currency,
		// which `structuring_currency` names; absent, the invoice's own.
		const ccy = params.structuring_currency != null ? 'structuring_currency' : 'currency';
		const recent = invoiceMoney(params, 'recent_spend', ccy);
		const aggregate = invoiceMoney(params, 'aggregate_amount', ccy);
		const days = params.window_days;
		if (recent === null || aggregate === null) return null;
		if (typeof days !== 'number' || !Number.isInteger(days) || days < 0) return null;
		notes.push(t('refusal.gateStructuring', { recent, aggregate, days }));
	}
	const limitCurrency = currency(params, 'limit_currency');
	if (limitCurrency === null) return null;
	if (params.expressible === false) {
		notes.push(t('refusal.gateInexpressible', { currency: limitCurrency }));
	} else if (params.measured_amount !== null && params.measured_amount !== undefined) {
		const measured = money(params, 'measured_amount', 'limit_currency');
		if (measured === null) return null;
		notes.push(t('refusal.gateMeasured', { measured, currency: limitCurrency }));
	}
	return notes;
}

function approvalGate(
	params: Params,
	t: Translate,
	withLimit: MessageKey,
	withoutLimit: MessageKey | null
): string | null {
	// The CFO gate escalated because a sibling in the structuring window could
	// not be priced, not because of this invoice's figure: the sentence names
	// the window, never the invoice (backend `_enforce_approval_thresholds`).
	if (params.structuring_inexpressible === true) {
		const limitCurrency = currency(params, 'limit_currency');
		const days = params.window_days;
		if (limitCurrency === null) return null;
		if (typeof days !== 'number' || !Number.isInteger(days) || days < 0) return null;
		return t('refusal.approvalCfoStructuringInexpressible', { currency: limitCurrency, days });
	}
	const amount = invoiceMoney(params, 'amount', 'currency');
	if (amount === null) return null;
	let head: string;
	if (params.limit === null || params.limit === undefined) {
		if (!withoutLimit) return null;
		head = t(withoutLimit, { amount });
	} else {
		const limit = money(params, 'limit', 'limit_currency');
		if (limit === null) return null;
		head = t(withLimit, { amount, limit });
	}
	const notes = gateNotes(params, t);
	return notes === null ? null : [head, ...notes].join(' ');
}

// --- the expense-report CFO gate ---------------------------------------------

function expenseCfoGate(params: Params, t: Translate): string | null {
	const reporting = currency(params, 'currency');
	if (reporting === null) return null;
	const hasLimit = params.limit !== null && params.limit !== undefined;
	const limit = hasLimit ? money(params, 'limit', 'currency') : null;
	if (hasLimit && limit === null) return null;
	if (params.amount === null || params.amount === undefined) {
		const reportCurrency = currency(params, 'report_currency');
		if (reportCurrency === null) return null;
		return limit === null
			? t('refusal.expenseCfoInexpressibleUnknownLimit', { currency: reporting, reportCurrency })
			: t('refusal.expenseCfoInexpressible', { currency: reporting, reportCurrency, limit });
	}
	const amount = money(params, 'amount', 'currency');
	if (amount === null) return null;
	return limit === null
		? t('refusal.expenseCfoRequiredUnknownLimit', { amount })
		: t('refusal.expenseCfoRequired', { amount, limit });
}

// --- the no-rail pilot (issue #517) -------------------------------------------

/**
 * A recording refusal, stated for one invoice or for a whole run. The run-level
 * door (`POST /runs/{id}/record-outside`) refuses the run on its first bad
 * payment and adds `params.invoice_number`, so the sentence is prefixed with
 * the invoice it names. That key PRESENT but null (an invoice with no number —
 * the server then names its id in the English) falls back to the server's
 * sentence rather than dropping which invoice it was.
 */
const forInvoice =
	(build: Builder): Builder =>
	(params, t) => {
		const sentence = build(params, t);
		if (sentence === null || !('invoice_number' in params)) return sentence;
		const invoice = str(params, 'invoice_number');
		return invoice === null ? null : t('refusal.externalPaymentForInvoice', { invoice, reason: sentence });
	};

/** A NACHA refusal that names the invoice whose payment the file can't carry. */
const nachaForInvoice =
	(key: MessageKey): Builder =>
	(params, t) => {
		const invoice = str(params, 'invoice_number');
		return invoice === null ? null : t(key, { invoice });
	};

function nachaNotConfigured(params: Params, t: Translate): string | null {
	const missing = params.missing;
	if (!Array.isArray(missing) || missing.length === 0) return null;
	if (!missing.every((f) => typeof f === 'string' && f)) return null;
	const labels = (missing as string[]).map((f) => {
		const key = nachaFieldLabelKey(f);
		return key ? t(key) : f;
	});
	return t('refusal.nachaNotConfigured', { fields: formatList(labels) });
}

// --- the shared rate limiter ---------------------------------------------------

/** Every 429 the shared limiter answers (`backend/app/services/rate_limit.py`):
 *  sign-in, MFA, password reset, signup, the supplier portal, the public API. */
export const RATE_LIMITED = 'rate_limited';

/**
 * The limiter's wait, said the way a person would: whole seconds under a
 * minute, then whole minutes, then whole hours — each rounded UP, so the
 * reader is never told to come back before the server will let them. The
 * params carry only the `Retry-After` figure; the sentence adds nothing the
 * server did not say (which limit tripped is deliberately not sent).
 */
/** The run remittance bundle's cap (`api/payments.py::MAX_RUN_REMITTANCE_PAYMENTS`),
 *  named by `params.limit`. */
function remittanceTooLarge(params: Params, t: Translate): string | null {
	const limit = params.limit;
	if (typeof limit !== 'number' || !Number.isInteger(limit) || limit < 1) return null;
	return t('refusal.paymentRunRemittanceTooLarge', { limit });
}

/** `partner_child_limit_reached` (decisions §679): the partner's cap on
 *  created child workspaces, `params.limit` (zero allowed). */
function partnerChildLimit(params: Params, t: Translate): string | null {
	const limit = params.limit;
	if (typeof limit !== 'number' || !Number.isInteger(limit) || limit < 0) return null;
	return t('refusal.partnerChildLimitReached', { limit });
}

function rateLimited(params: Params, t: Translate): string | null {
	const seconds = params.retry_after_seconds;
	if (typeof seconds !== 'number' || !Number.isInteger(seconds) || seconds < 1) return null;
	if (seconds < 60) return t('refusal.rateLimitedSeconds', { n: seconds });
	const minutes = Math.ceil(seconds / 60);
	if (minutes < 60) return t('refusal.rateLimitedMinutes', { n: minutes });
	return t('refusal.rateLimitedHours', { n: Math.ceil(seconds / 3600) });
}

/** An engine refusal naming the edge it refused, by the statuses' labels. */
function transitionNamed(key: MessageKey, params: Params, t: Translate): string | null {
	const from = str(params, 'status');
	const to = str(params, 'target');
	if (from === null || to === null) return null;
	return t(key, {
		from: statusLabel(from, invoiceStatusLabelKey, t),
		to: statusLabel(to, invoiceStatusLabelKey, t)
	});
}

// --- the table ---------------------------------------------------------------

type Builder = (params: Params, t: Translate) => string | null;

/** A refusal whose sentence names nothing. */
const COMPANY_FIELD_REFUSAL_KEYS: Record<string, MessageKey> = {
	city: 'refusal.organizationCompanyFieldInvalid.city',
	postal_code: 'refusal.organizationCompanyFieldInvalid.postalCode',
	country_code: 'refusal.organizationCompanyFieldInvalid.countryCode',
	email: 'refusal.organizationCompanyFieldInvalid.email'
};

const fixed =
	(key: MessageKey): Builder =>
	(_params, t) =>
		t(key);

/** A sentence about another vendor, by its name. */
function namingVendor(params: Params, t: Translate, key: MessageKey): string | null {
	const name = params.vendor_name;
	if (typeof name !== 'string' || !name.trim()) return null;
	return t(key, { name });
}

/** `problem`, and what to do when an invoice's own copy of the steps holds it
 *  (`params.way_out`, `services/review._way_out`): correcting the workflow is
 *  not enough then (decisions §885, §945). Null for an import, a restore or a
 *  switch-on. */
function withWayOut(params: Params, t: Translate, problem: string): string {
	if (params.way_out === 'replace_steps') return t('refusal.workflowApprovalReplaceSteps', { problem });
	return params.way_out === 'reenter' ? t('refusal.workflowApprovalEnterAgain', { problem }) : problem;
}

const OPEN_RECORD_KEYS: Record<OpenRecordKind, MessageKey> = {
	open_invoices: 'refusal.openRecords.openInvoices',
	open_receiving: 'refusal.openRecords.openReceiving',
	open_quality_inspections: 'refusal.openRecords.openQualityInspections',
	open_exceptions: 'refusal.openRecords.openExceptions',
	open_approvals: 'refusal.openRecords.openApprovals',
	open_approval_steps: 'refusal.openRecords.openApprovalSteps',
	workflow_approver: 'refusal.openRecords.workflowApprover',
	open_payment_runs: 'refusal.openRecords.openPaymentRuns',
	open_expenses: 'refusal.openRecords.openExpenses',
	open_expense_preapprovals: 'refusal.openRecords.openExpensePreapprovals',
	open_requisitions: 'refusal.openRecords.openRequisitions',
	open_vendor_changes: 'refusal.openRecords.openVendorChanges',
	open_vendor_reviews: 'refusal.openRecords.openVendorReviews',
	open_portal_logins: 'refusal.openRecords.openPortalLogins',
	recurring_templates: 'refusal.openRecords.recurringTemplates',
	open_intake_requests: 'refusal.openRecords.openIntakeRequests'
};

/** The kinds of open record that still name a person, each with its count. */
export function openRecordParts(holds: unknown, t: Translate): string[] {
	return openRecordCounts(holds).map(({ kind, count }) => t(OPEN_RECORD_KEYS[kind], { n: count }));
}

/** The kinds a list page can show for one person, and its label: the
 *  refusal's "show these" link (decisions §819, §820, §827, §835, §843, §847,
 *  §852). The page's filter is resolved by the same server pass that counted
 *  the kind, so the list is exactly the records counted. A kind not here is
 *  stated, not linked. */
const OPEN_RECORD_LISTS: Partial<
	Record<
		OpenRecordKind,
		{
			path: string;
			query?: Record<string, string>;
			/** The list's parameter for the person; `held_by` unless the page
			 *  already uses that for another kind. */
			param?: string;
			label: MessageKey;
		}
	>
> = {
	open_invoices: { path: '/invoices', label: 'refusal.openRecords.showInvoices' },
	// Receipts and inspections are a tab each of /goods-receipts (decisions §843).
	open_receiving: { path: '/goods-receipts', label: 'refusal.openRecords.showGoodsReceipts' },
	open_quality_inspections: {
		path: '/goods-receipts',
		query: { tab: 'inspections' },
		label: 'refusal.openRecords.showQualityInspections'
	},
	// The same page as `open_invoices`, whose `held_by` it cannot share: the
	// invoices waiting on the person are a different set (decisions §835).
	open_approvals: {
		path: '/invoices',
		param: 'waiting_on',
		label: 'refusal.openRecords.showApprovals'
	},
	// The invoices an open approval step of the person's sits on: a third
	// set on the same page, with a parameter of its own (decisions §852).
	open_approval_steps: {
		path: '/invoices',
		param: 'steps_on',
		label: 'refusal.openRecords.showApprovalSteps'
	},
	// Open AND escalated hold; the queue's default chip is Open alone.
	open_exceptions: {
		path: '/exceptions',
		query: { status: 'all' },
		label: 'refusal.openRecords.showExceptions'
	},
	open_payment_runs: {
		path: '/payments',
		query: { tab: 'runs' },
		label: 'refusal.openRecords.showPaymentRuns'
	},
	workflow_approver: { path: '/workflows', label: 'refusal.openRecords.showWorkflows' },
	// Submitted reports and pending pre-approvals are a tab each of /expenses
	// (decisions §835).
	open_expenses: {
		path: '/expenses',
		query: { tab: 'reports' },
		label: 'refusal.openRecords.showExpenseReports'
	},
	open_expense_preapprovals: {
		path: '/expenses',
		query: { tab: 'preapprovals' },
		label: 'refusal.openRecords.showExpensePreapprovals'
	},
	open_requisitions: { path: '/requisitions', label: 'refusal.openRecords.showRequisitions' },
	// Pending is the queue's default chip, and only pending changes hold.
	open_vendor_changes: {
		path: '/vendors/change-requests',
		label: 'refusal.openRecords.showVendorChanges'
	},
	// Every flagged vendor counted is in the screening review queue (§835).
	open_vendor_reviews: {
		path: '/vendors/screening',
		label: 'refusal.openRecords.showVendorReviews'
	},
	// Working logins the person provisioned, across every vendor (§847).
	open_portal_logins: {
		path: '/vendors/portal-logins',
		label: 'refusal.openRecords.showPortalLogins'
	},
	recurring_templates: { path: '/recurring', label: 'refusal.openRecords.showRecurringTemplates' },
	open_intake_requests: { path: '/intake', label: 'refusal.openRecords.showIntakeRequests' }
};

/** "Show these" links for the kinds in `holds` that a list page can show,
 *  filtered to `userId`'s records in this workspace. */
export function openRecordLinks(
	holds: unknown,
	userId: string,
	t: Translate
): { kind: OpenRecordKind; href: string; label: string }[] {
	if (!userId) return [];
	const out: { kind: OpenRecordKind; href: string; label: string }[] = [];
	for (const { kind, count } of openRecordCounts(holds)) {
		const list = OPEN_RECORD_LISTS[kind];
		if (!list) continue;
		const query = new URLSearchParams({ ...list.query, [list.param ?? 'held_by']: userId });
		out.push({ kind, href: `${list.path}?${query}`, label: t(list.label, { n: count }) });
	}
	return out;
}

/** A refusal that lists `params.holds`; `bare` when it holds no kind this client knows. */
const openRecords =
	(listed: MessageKey, bare: MessageKey): Builder =>
	(params, t) => {
		const parts = openRecordParts(params.holds, t);
		// Joined with semicolons: several kinds carry commas of their own.
		return parts.length ? t(listed, { parts: parts.join('; ') }) : t(bare);
	};

/** A workspace-address refusal that names the address (`params.slug`). */
const slugNamed =
	(key: MessageKey): Builder =>
	(params, t) => {
		const slug = str(params, 'slug');
		return slug === null ? null : t(key, { slug });
	};

/** A refusal that names calendar dates (`YYYY-MM-DD` params of these names). */
const datesNamed =
	(key: MessageKey, ...names: string[]): Builder =>
	(params, t) => {
		const dates: Record<string, string> = {};
		for (const name of names) {
			const day = str(params, name);
			const shown = day === null ? '' : formatDate(day, '');
			if (!shown) return null;
			dates[name] = shown;
		}
		return t(key, dates);
	};

/** The figure a payment already has, by `params.basis` (`services/payment_usd_figure`). */
const USD_FIGURE_BASIS_KEYS: Record<string, MessageKey> = {
	source_amount: 'refusal.usdFigureEstablished.sourceAmount',
	invoice_currency: 'refusal.usdFigureEstablished.invoiceCurrency'
};

/** A refusal that names a tax year (`params.tax_year`, an integer), ungrouped. */
const taxYearNamed =
	(key: MessageKey): Builder =>
	(params, t) => {
		const year = params.tax_year;
		return typeof year === 'number' && Number.isInteger(year) && year > 0
			? t(key, { year: String(year) })
			: null;
	};

const BUILDERS: Record<string, Builder> = {
	// `api/portal.py::po_flip_refusal` — a supplier's "Create invoice" on a PO
	// that is cancelled / closed / voided / unissued (`DEAD_PO_STATUSES`).
	po_not_invoiceable: fixed('refusal.poNotInvoiceable'),
	// …and on an open PO this supplier has already invoiced (decisions §468).
	po_already_invoiced: fixed('refusal.poAlreadyInvoiced'),
	// `api/organization_match_rules.py` — the PO match rules panel's saves
	// (decisions §512). The range is the server's, sent as exact decimal
	// strings in percentage points and stated here, never restated.
	match_tolerance_invalid: fixed('refusal.matchToleranceInvalid'),
	match_tolerance_out_of_range: (params, t) => {
		const min = moneyStr(params, 'min');
		const max = moneyStr(params, 'max');
		if (min === null || max === null) return null;
		return t('refusal.matchToleranceOutOfRange', {
			min: formatPercent(min, { maximumFractionDigits: 2 }),
			max: formatPercent(max, { maximumFractionDigits: 2 })
		});
	},
	match_tolerance_too_precise: (params, t) => {
		const places = params.places;
		if (typeof places !== 'number' || !Number.isInteger(places) || places < 0) return null;
		return t('refusal.matchToleranceTooPrecise', { places });
	},
	match_rule_empty: fixed('refusal.matchRuleEmpty'),
	match_rule_vendor_not_found: fixed('refusal.matchRuleVendorNotFound'),
	match_rule_gl_account_not_found: fixed('refusal.matchRuleGlAccountNotFound'),
	// `services/approval_chain.py`
	// A segregation refusal of someone who holds a seat on a chain level it
	// strands (`all` mode, or `any` mode left short of `required`) keeps its
	// code and adds `params.chain_conflict` + `params.level`
	// (`review._identity_gates`, decisions §606, §612): their seat strands the
	// invoice, so the sentence names the level and the remedy the
	// `approval_chain_conflict` exception states. A conflict marker with no
	// usable level still states the base refusal in the reader's language —
	// the server's own English is that same generic sentence, so `null` would
	// only lose the translation.
	// `params.sole_user` (decisions §672): the refused actor is the only active
	// user in the workspace, so the sentence adds the way out — invite a
	// second approver, or turn segregation off in the approval step.
	// `ApprovalRefusal.svelte` renders the two links beside it. Otherwise
	// `params.named_others` adds who else can approve (below).
	approval_segregation: (p, t) => {
		const level = p.level;
		const base =
			p.chain_conflict === APPROVAL_CHAIN_SEGREGATION_CONFLICT &&
			typeof level === 'string' &&
			level.trim()
				? t('refusal.approvalSegregationChainConflict', { level: level.trim() })
				: t('refusal.approvalSegregation');
		if (p.sole_user === true) return `${base} ${t('refusal.approvalSegregationSoleUser')}`;
		// `params.named_others` (decisions §673): how many of the approvers the
		// step names segregation leaves free — a count from the step's own
		// config, never a name, so it shows no user the reader cannot see.
		const others = p.named_others;
		if (typeof others === 'number' && Number.isInteger(others) && others >= 0) {
			return others > 0
				? `${base} ${t('refusal.approvalSegregationNamedOthers', { n: others })}`
				: `${base} ${t('refusal.approvalSegregationNoNamedOthers')}`;
		}
		return base;
	},
	approval_segregation_receiver: fixed('refusal.approvalSegregationReceiver'),
	// `services/storage.UnsupportedFileType` — an upload of a type the target
	// does not take. `params.kind` names the list; the raw MIME string the
	// browser sent is never shown.
	file_type_not_allowed: (p, t) =>
		p.kind === 'contract'
			? t('refusal.fileTypeNotAllowedContract')
			: p.kind === 'invoice'
				? t('refusal.fileTypeNotAllowed')
				: null,
	approval_segregation_inspector: fixed('refusal.approvalSegregationInspector'),
	approval_level_reuse: fixed('refusal.approvalLevelReuse'),
	// `approval_chain.later_level_needing` (decisions §885): a later chain level
	// cannot clear without this signature. `params.level` names that level.
	approval_seat_needed_later: (p, t) =>
		typeof p.level === 'string' && p.level.trim()
			? t('refusal.approvalSeatNeededLater', { level: p.level.trim() })
			: null,
	// `approval_chain.refuse_before_escalation` (decisions §922): this level's
	// escalation needs the same person. `params.level` names the level.
	approval_wait_for_escalation: (p, t) =>
		typeof p.level === 'string' && p.level.trim()
			? t('refusal.approvalWaitForEscalation', { level: p.level.trim() })
			: null,
	approval_not_named_approver: fixed('refusal.approvalNotNamedApprover'),
	// `services/review.py::refuse_unless_in_review`
	invoice_not_in_review: fixed('refusal.invoiceNotInReview'),
	// `api/workflow.py::assign_reviewer` (issue #804): the person named is one
	// segregation of duties refuses as this invoice's approver.
	review_assignee_segregated: fixed('refusal.reviewAssigneeSegregated'),
	// `api/workflow.py` — `/complete`'s status and entry gates, and
	// `services/erp_send.erp_send_status_refusal` for `/send-to-erp` /
	// `/retry-erp`; the invoice modal's Submit / Retry ERP verdicts.
	invoice_not_completable: fixed('refusal.invoiceNotCompletable'),
	[INVOICE_ENTRY_WINDOW_CLOSED]: fixed('refusal.invoiceEntryWindowClosed'),
	invoice_not_erp_sendable: fixed('refusal.invoiceNotErpSendable'),
	invoice_not_erp_retryable: fixed('refusal.invoiceNotErpRetryable'),
	// `api/invoice_entry.document_lock_refusal` (the `/file` routes from
	// `approved` on) and `api/workflow.resubmit_refusal` (decisions §363).
	invoice_document_locked: fixed('refusal.invoiceDocumentLocked'),
	// `api/invoice_entry.financial_lock_refusal` — `PATCH` on a financial field
	// and `PUT /line-items` once the invoice is financially locked, and the
	// modal's `edit_financials` verdict (decisions §370).
	invoice_financially_locked: fixed('refusal.invoiceFinanciallyLocked'),
	invoice_not_resubmittable: fixed('refusal.invoiceNotResubmittable'),
	// `services/review.recall_refusal` — `POST /recall-approval` and the
	// modal's `recall_approval` verdict (decisions §374). `params.claim` names
	// the rail holding the invoice; an unknown one falls back to the server's
	// sentence.
	invoice_not_recallable: fixed('refusal.invoiceNotRecallable'),
	invoice_recall_in_erp: fixed('refusal.invoiceRecallInErp'),
	// The document already went out over PEPPOL, or the invoice is paired
	// inter-company (decisions §573).
	invoice_recall_peppol_transmitted: fixed('refusal.recallPeppolTransmitted'),
	invoice_recall_mirror_unsigned: fixed('refusal.recallMirrorUnsigned'),
	invoice_recall_mirror_progressed: fixed('refusal.recallMirrorProgressed'),
	invoice_recall_is_mirror: fixed('refusal.recallIsMirror'),
	// Someone its frozen steps name can no longer approve here, and nobody else
	// could approve it again (decisions §873). `params.reason` says whether
	// another person's recall would do.
	invoice_recall_no_approver: (p, t) => {
		const reason = str(p, 'reason');
		if (reason === 'recaller') return t('refusal.recallNoApproverRecaller');
		return reason === 'departed' ? t('refusal.recallNoApproverDeparted') : null;
	},
	// Partner Admin (decisions §574, §679): an admin of a workspace without
	// partner access, on any `/api/partner` route; the link-code mint
	// (`POST /api/organization/partner-link-code`) while the platform has no
	// signing key configured (503); and creating a client workspace past the
	// partner's cap (409, `params.limit`).
	partner_capability_required: fixed('refusal.partnerCapabilityRequired'),
	partner_linking_disabled: fixed('refusal.partnerLinkingDisabled'),
	partner_child_limit_reached: partnerChildLimit,
	// A client workspace (a partner's child) turning partner access on for
	// itself (`POST /api/organization/partner-access`, 409, decisions §679).
	partner_access_child_workspace: fixed('refusal.partnerAccessChildWorkspace'),
	// The rest of decisions §679's partner bounds: adopting a workspace that is
	// a partner itself, or one that manages this partner (409s on
	// `POST /api/partner/children`); a workspace another partner created turning
	// partner access on (409); a link code naming no partner workspace (422).
	partner_child_is_partner: fixed('refusal.partnerChildIsPartner'),
	partner_link_cycle: fixed('refusal.partnerLinkCycle'),
	partner_access_provisioned_workspace: fixed('refusal.partnerAccessProvisionedWorkspace'),
	partner_link_unknown_partner: fixed('refusal.partnerLinkUnknownPartner'),
	// A workspace with partner access minting a code to be adopted (409).
	partner_link_from_partner: fixed('refusal.partnerLinkFromPartner'),
	// `services/erp_bill_void` — `POST /api/exceptions/{id}/void-erp-bill` and
	// the queue's `void_erp_bill_refusal` verdict (decisions §539).
	erp_void_not_flagged: fixed('refusal.erpVoidNotFlagged'),
	erp_void_no_bill: fixed('refusal.erpVoidNoBill'),
	erp_void_claimed: fixed('refusal.erpVoidClaimed'),
	erp_void_bill_paid: fixed('refusal.erpVoidBillPaid'),
	erp_void_unsupported: fixed('refusal.erpVoidUnsupported'),
	erp_void_rejected: fixed('refusal.erpVoidRejected'),
	erp_void_failed: fixed('refusal.erpVoidFailed'),
	erp_void_unconfirmed: fixed('refusal.erpVoidUnconfirmed'),
	erp_void_bill_settled: fixed('refusal.erpVoidBillSettled'),
	erp_void_draft_only: fixed('refusal.erpVoidDraftOnly'),
	erp_void_in_progress: fixed('refusal.erpVoidInProgress'),
	// The bill a failed push left in the ERP (decisions §556).
	erp_void_not_found: fixed('refusal.erpVoidNotFound'),
	// The invoice's own void (decisions §595): the bill named is not the one it holds.
	erp_void_bill_changed: fixed('refusal.erpVoidBillChanged'),
	erp_lookup_not_failed: fixed('refusal.erpLookupNotFailed'),
	erp_lookup_unsupported: fixed('refusal.erpLookupUnsupported'),
	erp_lookup_failed: fixed('refusal.erpLookupFailed'),
	// A bill on a shared Xero key, confirmed as this invoice's (decisions §587).
	erp_bill_confirm_not_offered: fixed('refusal.erpBillConfirmNotOffered'),
	erp_bill_confirm_not_found: fixed('refusal.erpBillConfirmNotFound'),
	erp_bill_claimed: fixed('refusal.erpBillClaimed'),
	invoice_recall_claimed: (params, t) => {
		const claim = str(params, 'claim');
		if (claim === 'payment') return t('refusal.paymentBlocksRecall');
		if (claim === 'virtual_card') return t('refusal.cardBlocksRecall');
		return null;
	},
	// `DELETE /api/invoices/{id}` — a live payment or virtual card holds the
	// invoice (decisions §577). `params.claim` names the rail; an unknown one
	// falls back to the server's sentence.
	invoice_delete_claimed: (params, t) => {
		const claim = str(params, 'claim');
		if (claim === 'payment') return t('refusal.paymentBlocksDelete');
		if (claim === 'virtual_card') return t('refusal.cardBlocksDelete');
		return null;
	},
	// `DELETE /api/invoices/{id}` — the ERP side of a void or a discount credit is
	// unfinished, or the invoice went out over PEPPOL (decisions §580).
	invoice_delete_erp_reversal_pending: fixed('refusal.erpReversalBlocksDelete'),
	invoice_delete_peppol_transmitted: fixed('refusal.peppolBlocksDelete'),
	// `DELETE /api/invoices/{id}` — a `failed` push may have left a bill in the
	// ERP, and the cascade would delete its only local record (decisions §812).
	invoice_delete_erp_possibly_posted: fixed('refusal.erpPossiblyPostedBlocksDelete'),
	// ...and a confirmed push's bill that still stands there (§812, amended).
	invoice_delete_erp_bill_stands: fixed('refusal.erpBillStandsBlocksDelete'),
	// `DELETE /api/invoices/{id}` — an open or escalated payment-blocking
	// exception would be cascaded away with the invoice (decisions §810).
	// `params.exception_type` names it; a missing one falls back to the server.
	invoice_delete_open_exception: (p, t) => {
		const type = str(p, 'exception_type');
		if (type === null) return null;
		const key = exceptionTypeLabelKey(type);
		return t('refusal.openExceptionBlocksDelete', {
			type: key ? t(key) : exceptionTypeFallback(type)
		});
	},
	// The state machine's own 409s (`services/workflow_engine.py`), reached
	// through every door that transitions an invoice and through a
	// `POST /bulk/status` row's skip. `params.status` / `params.target` are
	// `InvoiceStatus` values, named by their labels; an edge with either missing
	// falls back to the server's sentence.
	invoice_transition_invalid: (p, t) => transitionNamed('refusal.invoiceTransitionInvalid', p, t),
	invoice_transition_recall_only: (p, t) =>
		transitionNamed('refusal.invoiceTransitionRecallOnly', p, t),
	// A once-approved invoice gets back to approval only through a person
	// (decisions §374, §379).
	invoice_once_approved_not_reread: fixed('refusal.invoiceOnceApprovedNotReread'),
	invoice_once_approved_not_to_draft: fixed('refusal.invoiceOnceApprovedNotToDraft'),
	invoice_once_approved_not_closed_from_draft: fixed(
		'refusal.invoiceOnceApprovedNotClosedFromDraft'
	),
	// `api/invoices.bulk_status_change`'s own skips (decisions §387): an id
	// not found in the entity, an immutable row (`params.status`, named by its
	// label), a `pending` row still being read, and a recall asked of the bulk
	// bar. Its other skips reuse codes stated elsewhere in this table.
	invoice_bulk_not_found: fixed('refusal.invoiceBulkNotFound'),
	invoice_status_immutable: (params, t) => {
		const status = str(params, 'status');
		return status === null
			? null
			: t('refusal.invoiceStatusImmutable', {
					status: statusLabel(status, invoiceStatusLabelKey, t)
				});
	},
	invoice_still_extracting: fixed('refusal.invoiceStillExtracting'),
	invoice_recall_one_at_a_time: fixed('refusal.invoiceRecallOneAtATime'),
	// A row a service or the engine refused without a code (decisions §465):
	// `params.status` is the target it could not reach, named by its label; an
	// unknown one falls back to the server's sentence.
	invoice_bulk_refused: (params, t) => {
		const status = str(params, 'status');
		return status === null
			? null
			: t('refusal.invoiceBulkRefused', {
					status: statusLabel(status, invoiceStatusLabelKey, t)
				});
	},
	// `api/workflow.close_refusals` — `/complete` closing to `done`, and a
	// `POST /bulk/status → done` row's skip, refused while a live payment or
	// virtual card holds the invoice (decisions §357). `params.claim` names
	// the rail; an unknown one falls back to the server's sentence.
	payment_blocks_completion: (params, t) => {
		const claim = str(params, 'claim');
		if (claim === 'payment') return t('refusal.paymentBlocksCompletion');
		if (claim === 'virtual_card') return t('refusal.cardBlocksCompletion');
		return null;
	},
	// `services/payment_controls.py` — the run dialog's `actions` verdict
	// Maker-checker names the step it refuses in `params.step` for the ones
	// that are not approve / execute (`payment_controls._segregation_for`).
	payment_run_segregation: (p, t) => {
		const step = str(p, 'step');
		if (step === 'nacha_export') return t('refusal.paymentRunSegregationExport');
		if (step === 'record_outside') return t('refusal.paymentRunSegregationRecord');
		if (step === 'compliance_release') return t('refusal.paymentRunSegregationRelease');
		return t('refusal.paymentRunSegregation');
	},
	payment_run_awaiting_cfo: fixed('refusal.paymentRunAwaitingCfo'),
	// `api/payments.py::create_payment` — a single payment above the CFO
	// threshold booked outside a run by someone without the CFO role.
	payment_cfo_required: fixed('refusal.paymentCfoRequired'),
	payment_run_nothing_to_retry: fixed('refusal.paymentRunNothingToRetry'),
	payment_run_nothing_settled: fixed('refusal.paymentRunNothingSettled'),
	// `api/payments.py::get_run_remittance` — nothing in the run was sent yet
	payment_run_no_remittance: fixed('refusal.paymentRunNoRemittance'),
	payment_run_remittance_too_large: remittanceTooLarge,
	payment_run_not_recordable: fixed('refusal.paymentRunNotRecordable'),
	payment_run_nothing_to_record: fixed('refusal.paymentRunNothingToRecord'),
	// …and the History row's `accept_settlement_refusal`
	payment_settlement_not_completed: fixed('refusal.paymentSettlementNotCompleted'),
	payment_settlement_covered: fixed('refusal.paymentSettlementCovered'),
	payment_settlement_not_held: fixed('refusal.paymentSettlementNotHeld'),
	// `api/vendors.py::change_request_approve_refusal` — the queue's verdict
	vendor_change_self_requested: fixed('refusal.vendorChangeSelfRequested'),
	vendor_change_self_provisioned: fixed('refusal.vendorChangeSelfProvisioned'),
	// …and its apply step: an email request staged against an address since changed (decisions §639)
	vendor_change_email_changed: fixed('refusal.vendorChangeEmailChanged'),
	vendor_change_vendor_merged: fixed('refusal.vendorChangeVendorMerged'),
	// `services/sanctions_adjudication.py` — the screening queue's verdicts (decisions §477)
	sanctions_adjudication_not_flagged: fixed('refusal.sanctionsAdjudicationNotFlagged'),
	sanctions_adjudication_already_cleared: fixed('refusal.sanctionsAdjudicationAlreadyCleared'),
	sanctions_adjudication_no_screen: fixed('refusal.sanctionsAdjudicationNoScreen'),
	sanctions_adjudication_segregation: fixed('refusal.sanctionsAdjudicationSegregation'),
	sanctions_adjudication_not_active: fixed('refusal.sanctionsAdjudicationNotActive'),
	// `services/merged_vendor_screen.py` — a vendor merged into another (decisions
	// §988). Each names the other vendor; without a name the server's sentence stands.
	vendor_screen_merged: (p, t) => namingVendor(p, t, 'refusal.vendorScreenMerged'),
	vendor_unblock_merged_screen: (p, t) => namingVendor(p, t, 'refusal.vendorUnblockMergedScreen'),
	// `services/review.py::_enforce_approval_thresholds`
	approval_max_amount_exceeded: (p, t) => approvalGate(p, t, 'refusal.approvalMaxExceeded', null),
	// `way_out` as on `workflow_approval_invalid`: only an invoice's own steps
	// need more than correcting the workflow (decisions §945).
	approval_max_amount_misconfigured: (p, t) =>
		p.way_out === 'replace_steps' || p.way_out === 'reenter'
			? withWayOut(p, t, t('refusal.approvalMaxUnusable'))
			: t('refusal.approvalMaxMisconfigured'),
	approval_cfo_required: (p, t) =>
		approvalGate(p, t, 'refusal.approvalCfoRequired', 'refusal.approvalCfoRequiredUnknownLimit'),
	// `services/expense_controls.py` — the report approval CFO gate, and the
	// report / card-transaction gates the expenses page's `actions` verdicts
	// are read from
	expense_cfo_required: expenseCfoGate,
	expense_report_not_owner: fixed('refusal.expenseReportNotOwner'),
	// A line on no report is its creator's, and only its creator may put it on
	// a report (decisions §434).
	expense_not_creator: fixed('refusal.expenseNotCreator'),
	expense_report_foreign_line: fixed('refusal.expenseReportForeignLine'),
	expense_moved_during_upload: fixed('refusal.expenseMovedDuringUpload'),
	expense_report_not_draft: (p, t) => {
		const status = str(p, 'status');
		return status === null
			? null
			: t('refusal.expenseReportNotDraft', {
					status: statusLabel(status, expenseReportStatusLabelKey, t)
				});
	},
	expense_report_not_submitted: (p, t) => {
		const status = str(p, 'status');
		return status === null
			? null
			: t('refusal.expenseReportNotSubmitted', {
					status: statusLabel(status, expenseReportStatusLabelKey, t)
				});
	},
	expense_report_self_reject: fixed('refusal.expenseReportSelfReject'),
	card_txn_already_matched: fixed('refusal.cardTxnAlreadyMatched'),
	card_txn_not_matched: fixed('refusal.cardTxnNotMatched'),
	card_txn_matched_not_ignorable: fixed('refusal.cardTxnMatchedNotIgnorable'),
	card_txn_already_ignored: fixed('refusal.cardTxnAlreadyIgnored'),
	card_txn_not_a_charge: fixed('refusal.cardTxnNotACharge'),
	// `services/procurement_controls.py` — an intake / requisition lifecycle
	// action its status does not allow (the /intake and /requisitions rows'
	// `actions` verdicts are read from the same gates)
	intake_status_refused: (p, t) => {
		const status = str(p, 'status');
		return status === null
			? null
			: t('refusal.intakeStatusRefused', {
					status: statusLabel(status, intakeStatusLabelKey, t)
				});
	},
	// `services/procurement_controls.requisition_approve_refusal` — the
	// requester or a material editor approving it (not the invoice sentence)
	requisition_approval_segregation: fixed('refusal.requisitionApprovalSegregation'),
	// `services/expense_controls` — the owner or a line's author approving an
	// expense report, and the requester deciding their own spend pre-approval
	// (`api/expense_preapprovals._decide`): their own sentences, not the invoice one
	expense_report_approval_segregation: fixed('refusal.expenseReportApprovalSegregation'),
	expense_preapproval_segregation: fixed('refusal.expensePreapprovalSegregation'),
	// `procurement_controls.{intake,requisition}_delete_refusal` — the delete
	// 409s once a conversion links the row to spend downstream
	intake_delete_converted: fixed('refusal.intakeDeleteConverted'),
	requisition_delete_converted: fixed('refusal.requisitionDeleteConverted'),
	requisition_delete_from_intake: fixed('refusal.requisitionDeleteFromIntake'),
	requisition_status_refused: (p, t) => {
		const status = str(p, 'status');
		return status === null
			? null
			: t('refusal.requisitionStatusRefused', {
					status: statusLabel(status, requisitionStatusLabelKey, t)
				});
	},
	// `services/contract_controls.py` — a contract lifecycle action (activate /
	// terminate / cancel / renew / create PO) its status does not allow, and a
	// delete of a contract that is neither draft nor cancelled; the /contracts
	// rows' `actions` verdicts are read from the same gates (decisions §507)
	contract_status_refused: (p, t) => {
		const status = str(p, 'status');
		return status === null
			? null
			: t('refusal.contractStatusRefused', {
					status: statusLabel(status, contractStatusLabelKey, t)
				});
	},
	contract_delete_refused: (p, t) => {
		const status = str(p, 'status');
		return status === null
			? null
			: t('refusal.contractDeleteRefused', {
					status: statusLabel(status, contractStatusLabelKey, t)
				});
	},
	// …a PATCH changing a committed figure of a terminated / cancelled contract
	// (`CONTRACT_LOCKED_FIGURE_FIELDS`), and create-PO's not-to-exceed cap and
	// duplicate number, all under the contract's row lock
	contract_figures_locked: (p, t) => {
		const status = str(p, 'status');
		return status === null
			? null
			: t('refusal.contractFiguresLocked', {
					status: statusLabel(status, contractStatusLabelKey, t)
				});
	},
	contract_po_cap_exceeded: (p, t) => {
		const requested = money(p, 'requested', 'currency');
		const limit = money(p, 'limit', 'currency');
		const committed = money(p, 'committed', 'currency');
		return requested === null || limit === null || committed === null
			? null
			: t('refusal.contractPoCapExceeded', { requested, limit, committed });
	},
	contract_po_cap_unmeasurable: (_p, t) => t('refusal.contractPoCapUnmeasurable'),
	// A generate-now or back-filling resume whose generation raised: nothing was
	// created and the failure is on the template (`api/recurring.py`, 503)
	recurring_generation_failed: (p, t) => {
		const period = str(p, 'period_key');
		return period === null ? null : t('refusal.recurringGenerationFailed', { period });
	},
	// An invoice whose checks got no outside answer that still fits it: a save's
	// 503 (`services/outside_answers.py`, decisions §934), or the skip of a
	// `POST /bulk/status` row (§980)
	invoice_checks_unsettled: (_p, t) => t('refusal.invoiceChecksUnsettled'),
	contract_po_number_taken: (p, t) => {
		const number = str(p, 'po_number');
		return number === null ? null : t('refusal.contractPoNumberTaken', { number });
	},
	// …and an Idempotency-Key replayed with a different total or number: the
	// key already made `po_number`, so this request is refused, not answered
	// with that PO
	contract_po_request_key_reused: (p, t) => {
		const number = str(p, 'po_number');
		return number === null ? null : t('refusal.contractPoRequestKeyReused', { number });
	},
	// …and the endpoints' own refusals that are not in a row's verdict
	// (decisions §361): a line on a locked report, an attached line with no
	// rate into the report currency, deleting a reconciled expense, and
	// `/match`'s checks on the chosen expense.
	expense_report_locked: (p, t) => {
		const status = str(p, 'status');
		return status === null
			? null
			: t('refusal.expenseReportLocked', {
					status: statusLabel(status, expenseReportStatusLabelKey, t)
				});
	},
	expense_fx_source_missing: fixed('refusal.expenseFxSourceMissing'),
	expense_fx_rate_unavailable: (p, t) => {
		const source = currency(p, 'source_currency');
		const target = currency(p, 'report_currency');
		return source === null || target === null
			? null
			: t('refusal.expenseFxRateUnavailable', { source, target });
	},
	expense_card_reconciled: fixed('refusal.expenseCardReconciled'),
	expense_card_matched_field: fixed('refusal.expenseCardMatchedField'),
	card_txn_expense_already_matched: fixed('refusal.cardTxnExpenseAlreadyMatched'),
	card_txn_entity_mismatch: fixed('refusal.cardTxnEntityMismatch'),
	card_txn_currency_mismatch: (p, t) => {
		const transactionCurrency = currency(p, 'transaction_currency');
		const expenseCurrency = currency(p, 'expense_currency');
		return transactionCurrency === null || expenseCurrency === null
			? null
			: t('refusal.cardTxnCurrencyMismatch', { transactionCurrency, expenseCurrency });
	},
	// Report submit's two list-shaped 422s (decisions §378). The lists ride
	// beside the coded keys (`violations`, each stated by
	// `api/policyViolations.ts`, and `expense_ids`); this is the toast's sentence.
	expense_report_policy_blocked: (p, t) => {
		const count = p.count;
		return typeof count === 'number' && Number.isInteger(count) && count > 0
			? t('refusal.expenseReportPolicyBlocked', { count })
			: null;
	},
	expense_report_lines_unconverted: (p, t) => {
		const count = p.count;
		const code = currency(p, 'currency');
		return typeof count === 'number' && Number.isInteger(count) && count > 0 && code !== null
			? t('refusal.expenseReportLinesUnconverted', { count, currency: code })
			: null;
	},
	// `services/vendor_tax_id.py` — a `tax_id` sent as a mask that is not the
	// exact mask of the TIN on file (decisions §655): the vendor create / PATCH
	// and the tax router's W-9 PATCH and TIN-verify override.
	tax_id_masked: fixed('refusal.taxIdMasked'),
	// `api/refusals.py::ROLE_IN_USE` — a role delete refused while members of
	// this workspace (deactivated ones included) still hold the role.
	role_in_use: (p, t) => {
		const count = p.count;
		return typeof count === 'number' && Number.isInteger(count) && count > 0
			? t('refusal.roleInUse', { count })
			: null;
	},
	// `api/tax.py` — a 1099 understated by payments with no US-dollar figure
	// on record. Counts only, never an amount in another currency.
	tax_1099_vendor_unconverted: (p, t) => {
		const count = p.count;
		return typeof count === 'number' && Number.isInteger(count) && count > 0
			? t('refusal.tax1099VendorUnconverted', { count })
			: null;
	},
	tax_1099_vendor_missing_tin: (p, t) => {
		const vendorCount = p.vendor_count;
		return typeof vendorCount === 'number' && Number.isInteger(vendorCount) && vendorCount > 0
			? t('refusal.tax1099VendorMissingTin', { vendorCount })
			: null;
	},
	tax_1099_batch_unconverted: (p, t) => {
		const vendorCount = p.vendor_count;
		const paymentCount = p.payment_count;
		const ok = (v: unknown): v is number =>
			typeof v === 'number' && Number.isInteger(v) && v > 0;
		return ok(vendorCount) && ok(paymentCount)
			? t('refusal.tax1099BatchUnconverted', { vendorCount, paymentCount })
			: null;
	},
	// Recording a completed payment's US-dollar figure for the 1099
	// (`PUT /payments/{id}/usd-reported-amount`, `services/payment_usd_figure`,
	// decisions §901). `basis` says which figure the payment already has; one
	// this build does not know still gets the sentence that names neither.
	// `api/tax.py` — the filing door (decisions §911).
	tax_1099_nothing_to_file: fixed('refusal.tax1099NothingToFile'),
	tax_1099_key_used_for_another_year: fixed('refusal.tax1099KeyUsedForAnotherYear'),
	// Reading a pending filing's status from the partner (decisions §914).
	tax_1099_filing_provider_changed: fixed('refusal.tax1099FilingProviderChanged'),
	tax_1099_status_unsupported: fixed('refusal.tax1099StatusUnsupported'),
	tax_1099_status_unavailable: fixed('refusal.tax1099StatusUnavailable'),
	payment_usd_figure_not_completed: fixed('refusal.usdFigureNotCompleted'),
	payment_usd_figure_established: (p, t) =>
		t(USD_FIGURE_BASIS_KEYS[str(p, 'basis') ?? ''] ?? 'refusal.usdFigureEstablished'),
	payment_usd_figure_as_of_future: fixed('refusal.usdFigureAsOfFuture'),
	payment_usd_figure_as_of_out_of_range: datesNamed(
		'refusal.usdFigureAsOfOutOfRange',
		'earliest',
		'latest'
	),
	payment_usd_figure_year_filed: taxYearNamed('refusal.usdFigureYearFiled'),
	payment_usd_figure_filing_in_progress: taxYearNamed('refusal.usdFigureFilingInProgress'),
	// The dialog branches on this one to offer the confirm (decisions §908).
	[USD_FIGURE_IMPLAUSIBLE]: (p, t) => {
		const amount = moneyStr(p, 'expected_amount');
		const rate = moneyStr(p, 'rate');
		const day = str(p, 'rate_as_of');
		const date = day === null ? '' : formatDate(day, '');
		if (amount === null || rate === null || !date) return null;
		return t('refusal.usdFigureImplausible', {
			expected: formatMoney(amount, { currency: 'USD' }),
			// A rate, not money: its decimals as sent, in the reader's separators.
			rate: new Intl.NumberFormat(getActiveFormatLocale(), {
				maximumFractionDigits: 10
			}).format(Number(rate)),
			date
		});
	},
	// `services/exception_lifecycle.py` — the SAME codes `/bulk/resolve`
	// reports per skipped row, so the two doors agree on the names.
	segregation_raiser: fixed('refusal.exceptionSegregationRaiser'),
	segregation_implicated: fixed('refusal.exceptionSegregationImplicated'),
	segregation_approver: fixed('refusal.exceptionSegregationApprover'),
	// `api/billing.py` — a configured billing provider's read failed (502).
	billing_provider_unavailable: fixed('refusal.billingProviderUnavailable'),
	// `api/billing.py::change_plan` — moving onto a paid plan. The billing page
	// branches on the first two codes to offer the add / update-card flow
	// (`types/billing.ts::planChangeCardAction`). The decline is a 402 that
	// is NOT the plan-feature gate's 402 (`plan_feature_required` above): the
	// registry keys on the code, never the status, so each states its own.
	payment_method_required: fixed('refusal.paymentMethodRequired'),
	billing_payment_declined: fixed('refusal.billingPaymentDeclined'),
	billing_not_configured: fixed('refusal.billingNotConfigured'),
	plan_change_in_progress: fixed('refusal.planChangeInProgress'),
	// The confirmed preview is out of date (decisions §482); the dialog fetches
	// a fresh one so the reader can confirm the new figure.
	plan_change_preview_stale: fixed('refusal.planChangePreviewStale'),
	// "Keep my plan" after the scheduled move to Free took effect (decisions §483).
	scheduled_change_already_due: fixed('refusal.scheduledChangeAlreadyDue'),
	// `api/billing.py` — `POST /payment-method/default` for a SetupIntent that
	// is not this org's (404) or has not succeeded yet (409).
	setup_intent_not_found: fixed('refusal.setupIntentNotFound'),
	setup_intent_incomplete: fixed('refusal.setupIntentIncomplete'),
	// `api/credit_memos.py`
	credit_memo_vendor_mismatch: fixed('refusal.creditMemoVendorMismatch'),
	credit_memo_vendor_unresolved: fixed('refusal.creditMemoVendorUnresolved'),
	credit_memo_entity_mismatch: fixed('refusal.creditMemoEntityMismatch'),
	credit_memo_currency_mismatch: fixed('refusal.creditMemoCurrencyMismatch'),
	credit_memo_invoice_currency_unknown: fixed('refusal.creditMemoInvoiceCurrencyUnknown'),
	credit_memo_payment_released: fixed('refusal.creditMemoPaymentReleased'),
	credit_memo_live_card: fixed('refusal.creditMemoLiveCard'),
	credit_memo_duplicate_number: (p, t) => {
		const number = str(p, 'memo_number');
		return number === null ? null : t('refusal.creditMemoDuplicateNumber', { number });
	},
	// `api/discounts.py` — an invoice-scoped offer on an invoice in no stated currency.
	discount_offer_invoice_currency_unknown: fixed('refusal.discountOfferInvoiceCurrencyUnknown'),
	// `api/discounts.py::create_offer` — an invoice-scoped offer in another
	// currency; a vendor-scoped one whose currency cannot be read off its vendor.
	discount_offer_invoice_currency_mismatch: fixed('refusal.discountOfferInvoiceCurrencyMismatch'),
	// Both create paths: a scale that cannot be stored (decisions §1016).
	discount_tiers_invalid: fixed('refusal.discountTiersInvalid'),
	discount_offer_vendor_currency_required: fixed('refusal.discountOfferVendorCurrencyRequired'),
	// `api/discounts.py::bulk_negotiate` — shown by `BulkNegotiationModal`.
	discount_bulk_no_open_invoices: fixed('refusal.discountBulkNoOpenInvoices'),
	discount_bulk_currency_unknown: fixed('refusal.discountBulkCurrencyUnknown'),
	discount_bulk_currencies_mixed: fixed('refusal.discountBulkCurrenciesMixed'),
	// `api/discounts.py::accept_refusal` / `decline_refusal` — the offer row's
	// `actions.{accept,decline}` verdicts and the endpoints' 409s / 422
	discount_offer_invoice_settled: (p, t) => {
		const status = str(p, 'status');
		return status === null
			? null
			: t('refusal.discountOfferInvoiceSettled', {
					status: statusLabel(status, invoiceStatusLabelKey, t)
				});
	},
	discount_offer_no_capturable_tier: fixed('refusal.discountOfferNoCapturableTier'),
	discount_offer_tier_unavailable: fixed('refusal.discountOfferTierUnavailable'),
	discount_offer_not_open: (p, t) => {
		const status = str(p, 'status');
		return status === null
			? null
			: t('refusal.discountOfferNotOpen', {
					status: statusLabel(status, (s) => DISCOUNT_OFFER_STATUS_KEYS[s] ?? null, t)
				});
	},
	discount_offer_decline_window_closed: fixed('refusal.discountOfferDeclineWindowClosed'),
	// `services/workflow_approvers.py` — saving or restoring workflow steps, or
	// an experiment's, that newly name someone who has left (decisions §868);
	// switching a workflow on or starting an experiment whose steps name one
	// (§873). `params.experiment` names an experiment running on the workflow
	// when it is its arms, not the workflow's own steps, that name them.
	workflow_approver_not_member: (p, t) => {
		if (typeof p.count !== 'number') return null;
		const name = str(p, 'experiment');
		return name === null
			? t('refusal.workflowApproverNotMember', { n: p.count })
			: t('refusal.workflowExperimentApproverNotMember', { n: p.count, name });
	},
	// `services/workflow_builder.py::approval_refusal` — an import, a restore, or
	// steps put in force, with a value on an approval step that no approval
	// could be decided on (decisions §883). `params.field` is the key as the
	// file spells it, so it is shown as is; `params.level` is null for a field
	// of the step itself.
	workflow_approval_invalid: (p, t) => {
		const field = str(p, 'field');
		if (field === null || typeof p.step !== 'number') return null;
		const problem =
			typeof p.level === 'number'
				? t('refusal.workflowApprovalLevelInvalid', { step: p.step, level: p.level, field })
				: t('refusal.workflowApprovalStepInvalid', { step: p.step, field });
		return withWayOut(p, t, problem);
	},
	// `services/approval_steps_repair.py`: replacing the steps of an invoice
	// whose own can't be read (decisions §945).
	invoice_steps_not_replaceable: fixed('refusal.stepsNotReplaceable'),
	invoice_steps_no_replacement: (p, t) => {
		const reason = str(p, 'reason');
		if (reason === 'missing') return t('refusal.stepsReplacementMissing');
		if (reason === 'no_approval') return t('refusal.stepsReplacementNoApproval');
		if (reason === 'unreadable') return t('refusal.stepsReplacementUnreadable');
		return reason === 'no_approver' ? t('refusal.stepsReplacementNoApprover') : null;
	},
	// `services/workflow_signability.py` — steps saved, imported or put in force
	// whose approval levels nobody could complete (decisions §921). The last is
	// a warning on a workflow that was stored (`approval_warnings`).
	workflow_level_band_empty: (p, t) =>
		typeof p.step === 'number' && typeof p.level === 'number'
			? t('refusal.workflowLevelBandEmpty', { step: p.step, level: p.level })
			: null,
	workflow_level_approvers_short: (p, t) =>
		typeof p.step === 'number' &&
		typeof p.level === 'number' &&
		typeof p.required === 'number' &&
		typeof p.people === 'number'
			? t('refusal.workflowLevelApproversShort', {
					step: p.step,
					level: p.level,
					required: p.required,
					people: p.people
				})
			: null,
	workflow_levels_share_approvers: (p, t) =>
		typeof p.step === 'number' && Array.isArray(p.levels)
			? t('refusal.workflowLevelsShareApprovers', {
					step: p.step,
					levels: formatList(p.levels, 'and')
				})
			: null,
	workflow_levels_may_share_approvers: (p, t) =>
		typeof p.step === 'number' && Array.isArray(p.levels)
			? t('refusal.workflowLevelsMayShareApprovers', {
					step: p.step,
					levels: formatList(p.levels, 'and')
				})
			: null,
	// `services/workflow_gates.py` — steps saved, imported or put in force that
	// show an approval nobody would be asked for (decisions §944).
	workflow_second_approval_step: (p, t) =>
		typeof p.step === 'number' && typeof p.first === 'number'
			? t('refusal.workflowSecondApprovalStep', { step: p.step, first: p.first })
			: null,
	workflow_parallel_approval_step: (p, t) =>
		typeof p.step === 'number'
			? t('refusal.workflowParallelApprovalStep', { step: p.step })
			: null,
	// `services/workflow_unrun_steps.py` — a new step of a kind nothing runs
	// (decisions §990).
	workflow_step_not_run: (p, t) =>
		typeof p.step === 'number' ? t('refusal.workflowStepNotRun', { step: p.step }) : null,
	// A warning too (`open_levels_past_cfo_limit`, decisions §940): the level
	// names nobody, reaches past the CFO limit, and the workspace has no CFO.
	workflow_level_open_without_cfo: (p, t) =>
		typeof p.step === 'number' && typeof p.level === 'number'
			? t('refusal.workflowLevelOpenWithoutCfo', { step: p.step, level: p.level })
			: null,
	// `api/workflow_experiments.py::start_refusal` — the row's `actions.start`
	experiment_not_startable: (p, t) => {
		const status = str(p, 'status');
		return status === null
			? null
			: t('refusal.experimentNotStartable', {
					status: statusLabel(status, (s) => EXPERIMENT_STATUS_KEYS[s] ?? null, t)
				});
	},
	// `api/adaptive_workflows.py::dismiss_refusal` — the row's `actions.dismiss`
	workflow_suggestion_not_dismissable: (p, t) => {
		const status = str(p, 'status');
		return status === null
			? null
			: t('refusal.workflowSuggestionNotDismissable', {
					status: statusLabel(status, (s) => SUGGESTION_STATUS_KEYS[s] ?? null, t)
				});
	},
	// `api/organization.py` — `payments.home_currency` that is not a code.
	organization_home_currency_invalid: fixed('refusal.organizationHomeCurrencyInvalid'),
	// `api/organization.py` — a structured company-profile field (city, postal
	// code, country, contact email) that fails its rule (decisions §817);
	// `params.field` names it, and the company panel marks that field.
	[COMPANY_FIELD_INVALID]: (p, t) => {
		const key = COMPANY_FIELD_REFUSAL_KEYS[str(p, 'field') ?? ''];
		return key ? t(key) : null;
	},
	// `api/organization.py` — a mobile-app sign-in policy limit outside 1 to the
	// platform's own (decisions §818): `params.field` names the limit and
	// `params.max_days` its ceiling; a block of the wrong shape names none.
	organization_device_sessions_invalid: (p, t) => {
		const field = str(p, 'field');
		if ((field === 'idle_days' || field === 'absolute_days') && typeof p.max_days === 'number')
			return t('refusal.organizationDeviceSessionsInvalid.limit', { max: p.max_days });
		return field === 'device_sessions' ? t('refusal.organizationDeviceSessionsInvalid.shape') : null;
	},
	// `api/organization_billing_drift.py` — a billing-drift threshold outside
	// its range (decisions §798, §804). The Fraud Detection panel also marks
	// `params.field`; this is the sentence anywhere else.
	billing_drift_threshold_invalid: (p, t) => {
		const { min, max } = p;
		if (typeof min !== 'number' || typeof max !== 'number') return null;
		const fmt = new Intl.NumberFormat(getActiveFormatLocale(), { maximumFractionDigits: 2 });
		return t('refusal.billingDriftThresholdInvalid', {
			min: fmt.format(min),
			max: fmt.format(max)
		});
	},
	// `api/organization_billing_drift.py` — `PATCH /api/organization` naming a
	// billing-drift threshold other than the stored one: the thresholds have
	// their own audited writer (decisions §804).
	billing_drift_threshold_owned: fixed('refusal.billingDriftThresholdOwned'),
	// `api/organization_close_materiality.py` — the close-readiness threshold
	// panel's save, and the generic PATCH naming its block (decisions §919).
	close_materiality_places: (p, t) => {
		const currency = str(p, 'currency');
		return currency !== null && typeof p.places === 'number'
			? t('refusal.closeMaterialityPlaces', { currency, places: p.places })
			: null;
	},
	close_materiality_currency_changed: fixed('refusal.closeMaterialityCurrencyChanged'),
	close_materiality_owned: fixed('refusal.closeMaterialityOwned'),
	// `api/organization_privacy_contact.py` — the privacy contact panel's save,
	// and the generic PATCH naming its block (decisions §950).
	privacy_contact_invalid: fixed('refusal.privacyContactInvalid'),
	privacy_contact_owned: fixed('refusal.privacyContactOwned'),
	credit_memo_invoice_settled: (p, t) => {
		const status = str(p, 'status');
		return status === null
			? null
			: t('refusal.creditMemoInvoiceSettled', {
					status: statusLabel(status, invoiceStatusLabelKey, t)
				});
	},
	credit_memo_not_editable: (p, t) => {
		const status = str(p, 'status');
		return status === null
			? null
			: t('refusal.creditMemoNotEditable', {
					status: statusLabel(status, (s) => CREDIT_MEMO_STATUS_KEYS[s] ?? null, t)
				});
	},
	credit_memo_not_applicable: (p, t) => {
		const status = str(p, 'status');
		return status === null
			? null
			: t('refusal.creditMemoNotApplicable', {
					status: statusLabel(status, (s) => CREDIT_MEMO_STATUS_KEYS[s] ?? null, t)
				});
	},
	credit_memo_exceeds_balance: (p, t) => {
		const remaining = invoiceMoney(p, 'remaining', 'currency');
		return remaining === null ? null : t('refusal.creditMemoExceedsBalance', { remaining });
	},
	// `api/cash_flow.py` — `/draft-run` when nothing in the plan can be staged
	// into a run in the reporting currency: the other currencies found, and how
	// many payable invoices record no currency at all (never read as the run's).
	draft_run_no_run_currency: (p, t) => {
		const runCurrency = currency(p, 'run_currency');
		const found = p.currencies;
		const count = p.unknown_count;
		if (runCurrency === null || !Array.isArray(found)) return null;
		if (!found.every((c) => typeof c === 'string' && /^[A-Za-z]{3}$/.test(c))) return null;
		if (typeof count !== 'number' || !Number.isInteger(count) || count < 0) return null;
		if (found.length === 0 && count === 0) return null;
		const parts: string[] = [];
		if (found.length > 0) {
			parts.push(
				t('refusal.draftRunNoRunCurrency', {
					currency: runCurrency,
					found: formatList((found as string[]).map((c) => c.toUpperCase()))
				})
			);
		}
		if (count > 0) parts.push(t('refusal.draftRunCurrencyUnknown', { count }));
		return parts.join(' ');
	},
	// `api/invoices.py` / `api/workflow.py`
	[INVOICE_STALE_EDIT]: fixed('refusal.invoiceStaleEdit'),
	[INVOICE_STALE_APPROVAL]: fixed('refusal.invoiceStaleApproval'),
	[INVOICE_REQUIRED_FIELDS_MISSING]: (p, t) => {
		const fields = p.fields;
		if (!Array.isArray(fields) || fields.length === 0) return null;
		if (!fields.every((f) => typeof f === 'string' && f)) return null;
		const labels = (fields as string[]).map((f) =>
			INVOICE_FIELD_KEYS[f] ? t(INVOICE_FIELD_KEYS[f]) : f
		);
		return t('refusal.invoiceRequiredFieldsMissing', { fields: formatList(labels) });
	},
	// `api/workflow.py` — `/complete`, `/send-to-erp`, `/retry-erp` refused
	// for an open duplicate / fraud exception. One sentence with the invoice
	// modal's ERP panel, which states the same code off the audit row.
	[EXCEPTION_BLOCKS_ERP_EXPORT]: (p, t) =>
		erpRefusalText({ code: EXCEPTION_BLOCKS_ERP_EXPORT, params: p }, t),
	// ...and for an invoice FeohLedger is already paying (a live payment or
	// virtual card), the same way.
	[PAYMENT_BLOCKS_ERP_EXPORT]: (p, t) =>
		erpRefusalText({ code: PAYMENT_BLOCKS_ERP_EXPORT, params: p }, t),
	// ...and for a vendor the payment path will not pay (blocked,
	// sanctions-held, rejected), the same way.
	[VENDOR_BLOCKS_ERP_EXPORT]: (p, t) =>
		erpRefusalText({ code: VENDOR_BLOCKS_ERP_EXPORT, params: p }, t),
	// ...and for an invoice with no payable currency, the same way.
	[CURRENCY_BLOCKS_ERP_EXPORT]: (p, t) =>
		erpRefusalText({ code: CURRENCY_BLOCKS_ERP_EXPORT, params: p }, t),
	// `api/refusals.py::erp_pull_failure` — a chart / vendor / PO sync whose
	// OAuth connection is gone (the ERP panel's own "not connected" sentence),
	// or whose listing could not be read whole (nothing synced, or — with
	// `pages_applied` — only linked records on the pages read were updated).
	// `api/refusals.py::refuse_due_before_invoice_date` — create / edit.
	invoice_due_before_date: fixed('refusal.invoiceDueBeforeDate'),
	erp_not_connected: fixed('erpRefusal.notConnected'),
	// ...or whose call the ERP's shared API quota refused before it was made
	// (a 429, decisions §322): the push refusal's own sentence.
	[ERP_CALL_BUDGET_EXHAUSTED]: (p, t) =>
		erpRefusalText({ code: ERP_CALL_BUDGET_EXHAUSTED, params: p }, t),
	erp_listing_incomplete: (p, t) => {
		const provider = str(p, 'provider');
		if (provider === null) return null;
		const gap = str(p, 'gap');
		// A streamed walk (decisions §610, §615) commits the updates of linked
		// records on each page it read before it stopped: then "nothing was
		// synced" would be false, so say what was.
		const pages = p.pages_applied;
		if (typeof pages === 'number' && Number.isInteger(pages) && pages > 0) {
			if (gap === 'fetch_failed') return t('erpSync.listingFetchFailedPartial', { provider, pages });
			if (gap === 'truncated') return t('erpSync.listingTruncatedPartial', { provider, pages });
			return null;
		}
		if (gap === 'fetch_failed') return t('erpSync.listingFetchFailed', { provider });
		if (gap === 'truncated') return t('erpSync.listingTruncated', { provider });
		return null;
	},
	// `api/auth.py` + `api/portal_auth.py` — a signed-in factor change
	mfa_code_invalid: fixed('refusal.mfaCodeInvalid'),
	// The sign-in challenge's emailed code missed: wrong, expired or spent.
	mfa_email_code_invalid: fixed('refusal.mfaEmailCodeInvalid'),
	// The auth refusals that used to send an exception's own text
	// (`api/refusals.py` § auth refusals): a password complexity rule (employee
	// and portal), a spent MFA challenge, a passkey that would not register,
	// and the SSO legs (state, code exchange, ID token, SAML handoff link).
	password_too_short: (p, t) =>
		typeof p.min_length === 'number' && p.min_length > 0
			? t('refusal.passwordTooShort', { min: p.min_length })
			: null,
	password_needs_uppercase: fixed('refusal.passwordNeedsUppercase'),
	password_needs_lowercase: fixed('refusal.passwordNeedsLowercase'),
	password_needs_digit: fixed('refusal.passwordNeedsDigit'),
	mfa_challenge_invalid: fixed('refusal.mfaChallengeInvalid'),
	passkey_registration_failed: fixed('refusal.passkeyRegistrationFailed'),
	sso_session_expired: fixed('refusal.ssoSessionExpired'),
	sso_login_rejected: fixed('refusal.ssoLoginRejected'),
	sso_token_invalid: fixed('refusal.ssoTokenInvalid'),
	sso_link_expired: fixed('refusal.ssoLinkExpired'),
	// `api/auth.py::_refuse_other_workspace` — signing in on another
	// workspace's page. `sign_in_url` is the account's own sign-in page, query
	// string (`?email=`) included; the sentence names only its host, which is
	// readable, and leaves the link itself to a button (the login page renders
	// one under the text). A URL that is not a plain http(s) one names nothing.
	// With several workspaces the password opens (`params.workspaces`, #614
	// Phase 4, decisions §718) the sentence introduces the list the login
	// page renders under it, each a link to that workspace's own sign-in page.
	wrong_workspace: (p, t) => {
		if (pickerWorkspaces(p).length > 0) return t('refusal.wrongWorkspaceChoose');
		const url = ownWorkspaceSignInUrl(p);
		return url
			? t('refusal.wrongWorkspace', { workspace: new URL(url).host })
			: t('refusal.wrongWorkspaceNoLink');
	},
	// `api/auth.py::_sign_in_membership` — a sign-in that names no workspace on
	// an account that belongs to several (#614 Phase 2, decisions §698).
	workspace_required: fixed('refusal.workspaceRequired'),
	// `main.py::_shared_account_refusal` — an account-level change (email,
	// password reset, delete, erasure, SSO re-link) on an account other
	// workspaces share (#614, decisions §698).
	account_shared_with_other_workspaces: fixed('refusal.accountSharedWithOtherWorkspaces'),
	// `main.py::_payment_lock_contended` — payments kept being booked on the
	// invoice while a route locked them payment-first (decisions §803).
	// Nothing was saved; sending it again is safe.
	payment_lock_contended: fixed('refusal.paymentLockContended'),
	// `services/memberships.py::MEMBERSHIP_ENDED` — a write to the membership's
	// own settings (notification preferences, push devices, out of office)
	// from a session whose membership ended meanwhile (#614 Phase 5).
	membership_ended: fixed('refusal.membershipEnded'),
	// `api/auth.py::ACCOUNT_PROOF_REQUIRED` — "sign out everywhere" asked of a
	// session the account's own password did not establish (decisions
	// §721); the person's own export and erasure answer it too.
	account_proof_required: fixed('refusal.accountProofRequired'),
	// `api/auth.py::MFA_ENROLL_SIGN_IN_AGAIN` — a first second factor asked
	// for by a session that has not answered the mailed sign-in code, on an
	// account a second factor is required of.
	mfa_enroll_sign_in_again: fixed('refusal.mfaEnrollSignInAgain'),
	// `api/account_privacy.py` — the person's own export and erasure (#614
	// Phase 5). The profile card lists an erasure's blockers itself
	// (`params.blockers`); this is the sentence for anywhere else.
	account_erasure_blocked: fixed('refusal.accountErasureBlocked'),
	account_export_unrecorded: fixed('refusal.accountExportUnrecorded'),
	// `api/account_email.py` — the person changing their own account's address
	// (decisions §952).
	email_change_address_invalid: fixed('refusal.emailChangeAddressInvalid'),
	email_change_same_address: fixed('refusal.emailChangeSameAddress'),
	email_change_managed: fixed('refusal.emailChangeManaged'),
	// An administrator's own address, sent to the Users page's save (decisions §973).
	own_email_change_elsewhere: fixed('refusal.ownEmailChangeElsewhere'),
	// Another member's, when the links in the old mailbox could not be ended (decisions §1004).
	member_email_change_unavailable: fixed('refusal.memberEmailChangeUnavailable'),
	member_reactivation_unavailable: fixed('refusal.memberReactivationUnavailable'),
	email_change_ownership_open: fixed('refusal.emailChangeOwnershipOpen'),
	email_change_invalid: fixed('refusal.emailChangeInvalid'),
	email_change_unavailable: fixed('refusal.emailChangeUnavailable'),
	// The one that says the change WAS made (`utils/emailChange.ts`).
	email_changed_not_signed_out: fixed('refusal.emailChangedNotSignedOut'),
	// `api/privacy.py::ERASURE_LAST_ADMIN` — an admin's erasure of the
	// workspace's last active admin.
	erasure_last_admin: fixed('refusal.erasureLastAdmin'),
	erasure_override_blocked: fixed('refusal.erasureOverrideBlocked'),
	erasure_override_not_deferred: fixed('refusal.erasureOverrideNotDeferred'),
	// `api/scheduled_reports.py` — switching on a report an erasure left with
	// nobody to send to (decisions §888).
	scheduled_report_no_recipients: fixed('refusal.scheduledReportNoRecipients'),
	// An erasure, an admin's or the person's own, that met a report to the
	// person mid-send (decisions §888): nothing was erased, ask again.
	erasure_report_being_sent: fixed('refusal.erasureReportBeingSent'),
	// `api/privacy.py` — an extension of the time to answer a deferred erasure
	// (decisions §867).
	erasure_extension_not_deferred: fixed('refusal.erasureExtensionNotDeferred'),
	erasure_extension_too_late: datesNamed('refusal.erasureExtensionTooLate', 'tell_by'),
	erasure_extension_at_limit: datesNamed('refusal.erasureExtensionAtLimit', 'latest'),
	erasure_extension_date_out_of_range: datesNamed(
		'refusal.erasureExtensionDateOutOfRange',
		'after',
		'latest'
	),
	user_delete_override_blocked: fixed('refusal.userDeleteOverrideBlocked'),
	// `api/refusals.py::ERASURE_OPEN_RECORDS` / `USER_DELETE_OPEN_RECORDS` — an
	// erasure or a delete of someone open records still name (decisions §754).
	// `params.holds` is `{kind: count}`; the sentence lists what it can state
	// and always says the way out (deactivate now, remove once settled).
	// `api/refusals.py::MEMBERSHIP_LEAVE_OPEN_RECORDS` — leaving a workspace
	// whose open records still name the person.
	membership_leave_open_records: fixed('refusal.membershipLeaveOpenRecords'),
	erasure_open_records: openRecords('refusal.erasureOpenRecords', 'refusal.erasureOpenRecordsNoList'),
	user_delete_open_records: openRecords(
		'refusal.userDeleteOpenRecords',
		'refusal.userDeleteOpenRecordsNoList'
	),
	// `api/signup.py::_refuse_if_email_has_account` — a verified signup for an
	// address that already has an account; the link is that account's own
	// sign-in page (decisions §292).
	// With `continue_url` the person signs in to that account and creates the
	// workspace there (#614 Phase 3, decisions §703).
	[SIGNUP_EMAIL_HAS_WORKSPACE]: (p, t) => {
		if (str(p, 'continue_url')) return t('refusal.signupEmailHasAccountContinue');
		const url = str(p, 'sign_in_url');
		return url
			? t('refusal.signupEmailHasWorkspace', { url })
			: t('refusal.signupEmailHasWorkspaceNoLink');
	},
	// `api/invitations.py` — an invitation that cannot be used: unknown,
	// expired, withdrawn, used, or sent to another address (decisions §703).
	invitation_invalid: fixed('refusal.invitationInvalid'),
	// `api/partner.py::PARTNER_MEMBER_ALREADY_IN_CHILD`.
	partner_member_already_in_child: fixed('refusal.partnerMemberAlreadyInChild'),
	// `api/partner.py::PARTNER_ROLE_NEEDS_CHILD_ADMIN` — admin / AP manager /
	// CFO in a child the partner adopted rather than created (decisions §703).
	partner_role_needs_child_admin: fixed('refusal.partnerRoleNeedsChildAdmin'),
	// Decisions §703 (the four reviews of #839).
	partner_member_removed_by_workspace: fixed('refusal.partnerMemberRemovedByWorkspace'),
	tenant_url_template_operator_only: fixed('refusal.tenantUrlTemplateOperatorOnly'),
	// The workspace owner (`services/workspace_owner.py`, decisions §703):
	// nothing removes, deactivates or demotes the owner but the owner; only the
	// owner transfers ownership or restores their own admin access, and that
	// takes the account step-up (`ui/AccountStepUpDialog`, which re-reads the
	// `needs` list off the same refusal).
	workspace_owner_protected: fixed('refusal.workspaceOwnerProtected'),
	workspace_owner_only: fixed('refusal.workspaceOwnerOnly'),
	workspace_owner_already: fixed('refusal.workspaceOwnerAlready'),
	workspace_has_admin: fixed('refusal.workspaceHasAdmin'),
	owner_recovery_invalid: fixed('refusal.ownerRecoveryInvalid'),
	account_step_up_required: fixed('refusal.accountStepUpRequired'),
	// A partner handover in progress (decisions §703): ownership moves when
	// the named client owner accepts, and their invitation is only re-sent.
	workspace_owner_handover_pending: fixed('refusal.workspaceOwnerHandoverPending'),
	workspace_owner_invitation_protected: fixed('refusal.workspaceOwnerInvitationProtected'),
	// `api/partner.py::PARTNER_OWNER_EMAIL_IS_CALLER` — provisioning names the
	// caller as the client's owner.
	partner_owner_email_is_caller: fixed('refusal.partnerOwnerEmailIsCaller'),
	// `api/partner.py::PARTNER_OWNER_EMAIL_IS_STAFF` — the named owner is a
	// member of the partner's own workspace (decisions §703).
	partner_owner_email_is_staff: fixed('refusal.partnerOwnerEmailIsStaff'),
	// Ownership claims (`services/owner_claims.py`, decisions §703): an
	// independent admin claims ownership of a workspace whose owner has left.
	owner_claim_open: fixed('refusal.ownerClaimOpen'),
	owner_claim_not_allowed: fixed('refusal.ownerClaimNotAllowed'),
	owner_claim_none: fixed('refusal.ownerClaimNone'),
	owner_claim_cooldown: fixed('refusal.ownerClaimCooldown'),
	owner_claim_withdrawn_cooldown: fixed('refusal.ownerClaimWithdrawnCooldown'),
	// Backed claims, the IdP signal and ownership disputes (decisions §709).
	owner_claim_backed: fixed('refusal.ownerClaimBacked'),
	owner_claim_owner_departed: fixed('refusal.ownerClaimOwnerDeparted'),
	owner_claim_domain_unavailable: fixed('refusal.ownerClaimDomainUnavailable'),
	owner_claim_domain_not_found: fixed('refusal.ownerClaimDomainNotFound'),
	owner_claim_dns_unavailable: fixed('refusal.ownerClaimDnsUnavailable'),
	owner_claim_cosign_not_allowed: fixed('refusal.ownerClaimCosignNotAllowed'),
	owner_claim_already_cosigned: fixed('refusal.ownerClaimAlreadyCosigned'),
	owner_claim_roles_held: fixed('refusal.ownerClaimRolesHeld'),
	owner_claim_party_protected: fixed('refusal.ownerClaimPartyProtected'),
	ownership_dispute_unavailable: fixed('refusal.ownershipDisputeUnavailable'),
	ownership_dispute_open: fixed('refusal.ownershipDisputeOpen'),
	ownership_dispute_none: fixed('refusal.ownershipDisputeNone'),
	ownership_dispute_not_allowed: fixed('refusal.ownershipDisputeNotAllowed'),
	ownership_dispute_claim_backed: fixed('refusal.ownershipDisputeClaimBacked'),
	ownership_dispute_document_limit: fixed('refusal.ownershipDisputeDocumentLimit'),
	ownership_dispute_document_type: fixed('refusal.ownershipDisputeDocumentType'),
	ownership_dispute_decided: fixed('refusal.ownershipDisputeDecided'),
	ownership_dispute_stale: fixed('refusal.ownershipDisputeStale'),
	ownership_dispute_conflict: fixed('refusal.ownershipDisputeConflict'),
	platform_support_only: fixed('refusal.platformSupportOnly'),
	// Admin independence and suspended settings (decisions §703,
	// `services/admin_independence.py`, `services/config_suspension.py`): only
	// the owner or one of the workspace's own admins confirms either.
	independent_admin_required: fixed('refusal.independentAdminRequired'),
	admin_already_independent: fixed('refusal.adminAlreadyIndependent'),
	config_reconfirm_requires_independent: fixed('refusal.configReconfirmRequiresIndependent'),
	// Round 3 hardening of the owner model (decisions §703): the owner's own
	// account, the owner's confirmation, a partner's member who cannot be
	// confirmed, and a money dispatch refused on a suspended credential (an
	// ERP push's own sentence names the ERP).
	workspace_owner_account_protected: fixed('refusal.workspaceOwnerAccountProtected'),
	workspace_owner_confirmed: fixed('refusal.workspaceOwnerConfirmed'),
	owner_confirm_partner_held: fixed('refusal.ownerConfirmPartnerHeld'),
	// Round 6: an owner's roles are never held, so a transfer to a member whose
	// roles are on hold waits for their confirmation (decisions §703).
	owner_transfer_target_held: fixed('refusal.ownerTransferTargetHeld'),
	partner_member_not_confirmable: fixed('refusal.partnerMemberNotConfirmable'),
	// The owner making a partner's former staffer the workspace's own
	// (`services/partner_rehoming.py`, decisions §949).
	member_not_found: fixed('refusal.memberNotFound'),
	rehome_owner_unconfirmed: fixed('refusal.rehomeOwnerUnconfirmed'),
	rehome_not_partner_member: fixed('refusal.rehomeNotPartnerMember'),
	rehome_ownership_claimed: fixed('refusal.rehomeOwnershipClaimed'),
	rehome_partner_not_ended: fixed('refusal.rehomePartnerNotEnded'),
	credential_suspended: (p, t) =>
		p.block === 'erp' ? t('erpRefusal.credentialSuspended') : t('refusal.credentialSuspended'),
	partner_owner_already_joined: fixed('refusal.partnerOwnerAlreadyJoined'),
	// `membership_invitations.INVITATION_NEEDS_REPLACING`: any re-send of an
	// invitation its person can no longer accept. It never says why
	// (decisions §986).
	invitation_needs_replacing: fixed('refusal.invitationNeedsReplacing'),
	partner_owner_not_nameable: fixed('refusal.partnerOwnerNotNameable'),
	signup_email_account_removed: fixed('refusal.signupEmailAccountRemoved'),
	membership_leave_only_workspace: fixed('refusal.membershipLeaveOnlyWorkspace'),
	// `POST /api/auth/memberships/leave` (`api/memberships.py`): the last active
	// admin's leave, and one the audit trail could not record (profile →
	// Leave this workspace).
	membership_leave_last_admin: fixed('refusal.membershipLeaveLastAdmin'),
	membership_leave_unrecorded: fixed('refusal.membershipLeaveUnrecorded'),
	// `api/vendors.py` — a vendor's supplier-portal logins (Portal users on
	// /vendors): inviting an address this vendor's deactivated login holds, a
	// reset of a deactivated login, and the two refused reactivations.
	portal_user_address_deactivated: fixed('refusal.portalUserAddressDeactivated'),
	portal_user_deactivated: fixed('refusal.portalUserDeactivated'),
	portal_user_erased: fixed('refusal.portalUserErased'),
	portal_user_reactivate_unavailable: fixed('refusal.portalUserReactivateUnavailable'),
	// `api/signup.py` — the self-service signup form and `/verify`. The
	// workspace-address rules are `utils/slug.py`'s (the slug-check reports
	// the same codes, with the address it checked as `slug`); the captcha's
	// are `utils/hcaptcha.py`'s. User-facing text says "workspace address",
	// never "slug".
	slug_required: fixed('refusal.slugRequired'),
	slug_format: fixed('refusal.slugFormat'),
	slug_reserved: slugNamed('refusal.slugReserved'),
	slug_hyphen_edge: fixed('refusal.slugHyphenEdge'),
	slug_double_hyphen: fixed('refusal.slugDoubleHyphen'),
	slug_taken: slugNamed('refusal.slugTaken'),
	// Resting after its workspace was closed (`utils/slug.ensure_slug_not_held`,
	// decisions §306): nobody owns it, so the sentence is not "taken".
	signup_slug_held: fixed('refusal.signupSlugHeld'),
	signup_email_invalid: fixed('refusal.signupEmailInvalid'),
	signup_name_has_link: fixed('refusal.signupNameHasLink'),
	// `services/workspace_names.py` (decisions §809) — signup, the
	// organization settings page and partner provisioning: one line of at
	// most 80 visible characters.
	workspace_name_invalid: fixed('refusal.workspaceNameInvalid'),
	captcha_required: fixed('refusal.captchaRequired'),
	captcha_unavailable: fixed('refusal.captchaUnavailable'),
	captcha_failed: fixed('refusal.captchaFailed'),
	signup_email_send_failed: fixed('refusal.signupEmailSendFailed'),
	signup_link_invalid: fixed('refusal.signupLinkInvalid'),
	signup_unavailable: fixed('refusal.signupUnavailable'),
	signup_provisioning_failed: fixed('refusal.signupProvisioningFailed'),
	// `services/legal_acceptance.acceptance_refusal` — signup, a set-password
	// link and the re-prompt, without the Terms / Privacy versions in force.
	legal_acceptance_required: fixed('refusal.legalAcceptanceRequired'),
	// `services/portal_legal_acceptance.acknowledgement_refusal` — a supplier-
	// portal set-password link without the Privacy Policy version in force
	// (decisions §499; suppliers are not asked to accept the Terms).
	privacy_acknowledgement_required: fixed('refusal.privacyAcknowledgementRequired'),
	// `api/payments.py::_refuse_record_only` — every dispatching endpoint on a
	// tenant whose payments are recorded, never sent. `params.reason` says why
	// the mode resolved so; the sentence is the same for every reason.
	payments_record_only: fixed('refusal.paymentsRecordOnly'),
	// `services/external_payment.py` (+ `api/payments.py` for the date) — both
	// `POST /record-outside` and the run-level door.
	external_payment_not_payable: forInvoice((p, t) => {
		const status = str(p, 'status');
		return status === null
			? null
			: t('refusal.externalPaymentNotPayable', {
					status: statusLabel(status, invoiceStatusLabelKey, t)
				});
	}),
	external_payment_segregation: forInvoice(fixed('refusal.externalPaymentSegregation')),
	external_payment_blocking_exception: forInvoice((p, t) => {
		const type = str(p, 'exception_type');
		if (type === null) return null;
		const key = exceptionTypeLabelKey(type);
		return t('refusal.externalPaymentBlockingException', {
			type: key ? t(key) : exceptionTypeFallback(type)
		});
	}),
	external_payment_card_live: forInvoice(fixed('refusal.externalPaymentCardLive')),
	// A void of the invoice's ERP bill is in progress (decisions §595).
	external_payment_erp_void_in_progress: forInvoice(fixed('refusal.externalPaymentErpVoidInProgress')),
	external_payment_credit_conflict: forInvoice(fixed('refusal.externalPaymentCreditConflict')),
	external_payment_nothing_to_pay: forInvoice(fixed('refusal.externalPaymentNothingToPay')),
	external_payment_payment_live: forInvoice((p, t) => {
		const status = str(p, 'payment_status');
		return status === null
			? null
			: t('refusal.externalPaymentPaymentLive', {
					status: statusLabel(status, paymentStatusLabelKey, t)
				});
	}),
	// With `exception_id` the invoice also holds an ERP split only its exception
	// can book, which the run-level record refuses too: the shared sentence
	// says to cancel the run first (decisions §426, round-13 amendment).
	external_payment_in_run: forInvoice((p, t) => {
		const run = str(p, 'payment_run_id');
		if (run === null) return null;
		return str(p, 'exception_id') === null
			? t('refusal.externalPaymentInRun', { run: run.slice(0, 8) })
			: t('refusal.externalPaymentErpSplitInRun', { run: run.slice(0, 8) });
	}),
	external_payment_amount_mismatch: forInvoice((p, t) => {
		const amount = invoiceMoney(p, 'amount', 'currency');
		return amount === null ? null : t('refusal.externalPaymentAmountMismatch', { amount });
	}),
	// The run-level door only (it always adds `invoice_number`): what the
	// invoice owes moved since the run was staged.
	external_payment_amount_changed: forInvoice((p, t) => {
		const staged = invoiceMoney(p, 'staged_amount', 'currency');
		const amount = invoiceMoney(p, 'amount', 'currency');
		return staged === null || amount === null
			? null
			: t('refusal.externalPaymentAmountChanged', { staged, amount });
	}),
	// A live `paid_not_recorded` row keeps a split over several rails that one
	// rail cannot describe (decisions §426); `params.exception_id` is the row
	// whose one-click books it, which the queue's dialog links to.
	// From the run-level record it also carries `payment_run_id`: the row's
	// one-click refuses an invoice in a run, so the shared sentence says to
	// cancel the run first (round-13 amendment to §426).
	external_payment_erp_split: forInvoice((p, t) => {
		const run = str(p, 'payment_run_id');
		return run === null
			? t('refusal.externalPaymentErpSplit')
			: t('refusal.externalPaymentErpSplitInRun', { run: run.slice(0, 8) });
	}),
	external_payment_paid_on_future: fixed('refusal.externalPaymentPaidOnFuture'),
	// `api/exceptions.py::record_erp_payment` — a kept ERP payment stating no
	// cash figure whose bill could not be read back to confirm one (§393)
	erp_paid_amount_unconfirmed: fixed('refusal.erpPaidAmountUnconfirmed'),
	// The same door, asked with no rail over a payment whose kept breakdown
	// does not stand by itself, so the person's rail is the record (§413)
	erp_payment_method_required: fixed('refusal.erpPaymentMethodRequired'),
	// The same door, asked of an exception that carries no payment the ERP
	// reported (`api/exceptions.py::EXCEPTION_NOT_ERP_PAID_REPORT`)
	exception_not_erp_paid_report: fixed('refusal.exceptionNotErpPaidReport'),
	// `api/payments.py` — `GET /runs/{id}/nacha` (`services/nacha.py`)
	nacha_requires_record_only: fixed('refusal.nachaRequiresRecordOnly'),
	nacha_not_configured: nachaNotConfigured,
	nacha_payment_not_ach: nachaForInvoice('refusal.nachaPaymentNotAch'),
	nacha_vendor_bank_missing: nachaForInvoice('refusal.nachaVendorBankMissing'),
	nacha_currency_not_usd: nachaForInvoice('refusal.nachaCurrencyNotUsd'),
	nacha_amount_too_large: nachaForInvoice('refusal.nachaAmountTooLarge'),
	// `params.reason` is the dispatcher's machine code (`invoice_blocked:…`,
	// `net_amount_changed`, …) — not prose, so it is not shown; the sentence
	// names the invoice and the one remedy, which is the same for every reason.
	nacha_payment_not_payable: nachaForInvoice('refusal.nachaPaymentNotPayable'),
	nacha_already_exported: fixed('refusal.nachaAlreadyExported'),
	// `services/payment_controls.py::run_nacha_export_refusal` /
	// `run_nacha_void_refusal` — the run dialog's bank-file verdicts
	nacha_run_not_exportable: fixed('refusal.nachaRunNotExportable'),
	nacha_nothing_to_regenerate: fixed('refusal.nachaNothingToRegenerate'),
	nacha_nothing_to_export: fixed('refusal.nachaNothingToExport'),
	nacha_run_not_exported: fixed('refusal.nachaRunNotExported'),
	// `run_nacha_void_refusal` on a tenant switched to processor mode since
	// the export, and `run_nacha_verify_refusal` (decisions §362)
	nacha_void_requires_record_only: fixed('refusal.nachaVoidRequiresRecordOnly'),
	nacha_verify_not_exported: fixed('refusal.nachaVerifyNotExported'),
	nacha_nothing_to_verify: fixed('refusal.nachaNothingToVerify'),
	// `api/deps.py::plan_feature_refusal` — every plan-feature gate (decisions
	// §258). `params.feature` is a `FEATURE_*` key; one this build does not
	// know (a newer backend) falls back to the server's sentence.
	[PLAN_FEATURE_REQUIRED]: (p, t) => {
		const feature = p.feature;
		if (!isPlanFeature(feature)) return null;
		return t('refusal.planFeatureRequired', {
			feature: t(planFeatureLabelKey(feature)),
			plan: t(planTierLabelKey(feature))
		});
	},
	// `services/goods_receipts.py` — recording / cancelling a delivery
	goods_receipt_po_cancelled: (p, t) => {
		const poNumber = str(p, 'poNumber');
		return poNumber === null ? null : t('refusal.goodsReceiptPoCancelled', { poNumber });
	},
	goods_receipt_number_taken: (p, t) => {
		const grNumber = str(p, 'grNumber');
		return grNumber === null ? null : t('refusal.goodsReceiptNumberTaken', { grNumber });
	},
	goods_receipt_line_not_on_po: fixed('refusal.goodsReceiptLineNotOnPo'),
	goods_receipt_line_duplicated: fixed('refusal.goodsReceiptLineDuplicated'),
	goods_receipt_line_required: fixed('refusal.goodsReceiptLineRequired'),
	goods_receipt_nothing_received: fixed('refusal.goodsReceiptNothingReceived'),
	goods_receipt_idempotency_reused: fixed('refusal.goodsReceiptIdempotencyReused'),
	goods_receipt_not_manual: fixed('refusal.goodsReceiptNotManual'),
	goods_receipt_already_cancelled: (p, t) => {
		const grNumber = str(p, 'grNumber');
		return grNumber === null ? null : t('refusal.goodsReceiptAlreadyCancelled', { grNumber });
	},
	// The commerce connection and receipt sync (`api/commerce.py`, decisions §273).
	commerce_not_configured: fixed('refusal.commerceNotConfigured'),
	commerce_oauth_not_available: fixed('refusal.commerceOauthNotAvailable'),
	commerce_sync_not_retryable: fixed('refusal.commerceSyncNotRetryable'),
	commerce_sync_not_found: fixed('refusal.commerceSyncNotFound'),
	commerce_unknown_entity: fixed('refusal.commerceUnknownEntity'),
	commerce_unknown_provider: fixed('refusal.commerceUnknownProvider'),
	// Which provider an adapter block uses, and its host
	// (`api/organization_adapter_providers.py`, decisions §936).
	adapter_provider_unknown: fixed('refusal.adapterProviderUnknown'),
	adapter_host_invalid: fixed('refusal.adapterHostInvalid'),
	adapter_host_required: fixed('refusal.adapterHostRequired'),
	adapter_sender_invalid: fixed('refusal.adapterSenderInvalid'),
	// One address, one account, one workspace (decisions §291). An SSO / SAML
	// sign-in whose IdP asserted an address held in another workspace — stated
	// on the callback page, deliberately with no link (`api/refusals.py`) — and
	// a user-manager's create / rename onto a taken address.
	sso_email_in_other_workspace: fixed('refusal.ssoEmailInOtherWorkspace'),
	// The other SSO sign-in refusals, stated by the OIDC callback and the SAML
	// bridge alike, and the SAML bridge's one sentence for every response it
	// could not verify (`api/refusals.py`, decisions §359).
	sso_account_inactive: fixed('refusal.ssoAccountInactive'),
	sso_email_domain_blocked: fixed('refusal.ssoEmailDomainBlocked'),
	sso_email_unusable: fixed('refusal.ssoEmailUnusable'),
	// OIDC only: no verified email and no account bound to the IdP subject (decisions §660).
	sso_email_unverified: fixed('refusal.ssoEmailUnverified'),
	mfa_unavailable: fixed('refusal.mfaUnavailable'),
	saml_login_unverified: fixed('refusal.samlLoginUnverified'),
	saml_not_configured: fixed('refusal.samlNotConfigured'),
	email_in_this_workspace: fixed('refusal.emailInThisWorkspace'),
	email_in_other_workspace: fixed('refusal.emailInOtherWorkspace'),
	// The admin path's other-workspace budget is spent (`api/admin.py`).
	email_check_throttled: fixed('refusal.emailCheckThrottled'),
	// An invite or admin reset that could not mint or mail its set-password
	// link, so nothing was changed (`api/set_password_links.py`, decisions §283).
	set_password_link_unavailable: fixed('refusal.setPasswordLinkUnavailable'),
	set_password_email_failed: fixed('refusal.setPasswordEmailFailed'),
	// An invite naming no role (`api/admin.py::USER_ROLES_REQUIRED`).
	user_roles_required: fixed('refusal.userRolesRequired'),
	// An admin resetting their own password from the user list
	// (`api/admin.py::ADMIN_PASSWORD_RESET_SELF`): theirs is changed from the profile.
	admin_password_reset_self: fixed('refusal.adminPasswordResetSelf'),
	// A supplier-portal bank change with a missing or malformed field
	// (`schemas/portal.py::BANK_DETAILS_INVALID`). `params.fields` maps each
	// field to its error for the bank form, which marks them one by one
	// (`lib/utils/bankForm.ts::serverFieldErrors`); every other
	// caller states this sentence.
	bank_details_invalid: fixed('refusal.bankDetailsInvalid'),
	// Any 429 from the shared limiter (`services/rate_limit.py`).
	[RATE_LIMITED]: rateLimited,
	// A refused vendor merge (`services/vendor_merge.py`; the malformed-id 422
	// is raised by its endpoint, `api/enrichment.py`). The sentence never names
	// a vendor, its tax id or its bank.
	vendor_merge_self: fixed('refusal.vendorMergeSelf'),
	vendor_merge_no_duplicates: fixed('refusal.vendorMergeNoDuplicates'),
	vendor_merge_canonical_not_found: fixed('refusal.vendorMergeCanonicalNotFound'),
	vendor_merge_duplicate_not_found: fixed('refusal.vendorMergeDuplicateNotFound'),
	vendor_merge_invalid_id: fixed('refusal.vendorMergeInvalidId'),
	vendor_merge_cross_entity: fixed('refusal.vendorMergeCrossEntity'),
	vendor_merge_blocked_duplicate: fixed('refusal.vendorMergeBlockedDuplicate'),
	// `params.change_types` names the contested types for the API reader; the
	// sentence does not need them.
	vendor_merge_pending_change_conflict: fixed('refusal.vendorMergePendingChangeConflict'),
	// A duplicate's own sanctions hit nobody has decided (decisions §946).
	vendor_merge_unresolved_screen: fixed('refusal.vendorMergeUnresolvedScreen'),
	// Another request held a row the merge has to move (decisions §1005).
	vendor_merge_busy: fixed('refusal.vendorMergeBusy'),
	// Its `params.realms` names the ERP companies in conflict, for the API
	// reader; the sentence does not need them (decisions §373).
	vendor_merge_erp_link_conflict: fixed('refusal.vendorMergeErpLinkConflict'),
	// A duplicate holds approved invoices still to be paid (decisions §379).
	// `params.count` spans every duplicate; without it the sentence is the
	// server's.
	vendor_merge_approved_unpaid: (p, t) => {
		const n = p.count;
		if (typeof n !== 'number' || !Number.isInteger(n) || n < 1) return null;
		return t('refusal.vendorMergeApprovedUnpaid', { n });
	},
	// Clearing a vendor's ERP link in one company (`services/vendor_erp_unlink.py`,
	// decisions §375). The in-flight count is required: a sentence with no
	// number is the server's job.
	vendor_erp_link_not_found: fixed('refusal.vendorErpLinkNotFound'),
	vendor_erp_unlink_in_flight: (p, t) => {
		const n = p.invoices;
		if (typeof n !== 'number' || !Number.isInteger(n) || n < 1) return null;
		return t('refusal.vendorErpUnlinkInFlight', { n });
	},
	// Linking a vendor to an ERP record by hand (`services/vendor_erp_manual_link.py`,
	// decisions §415). None names a vendor, a record or a tax number.
	vendor_erp_search_unavailable: fixed('refusal.vendorErpSearchUnavailable'),
	vendor_erp_link_exists: fixed('refusal.vendorErpLinkExists'),
	erp_vendor_already_linked: fixed('refusal.erpVendorAlreadyLinked'),
	erp_vendor_not_found: fixed('refusal.erpVendorNotFound'),
	erp_vendor_inactive: fixed('refusal.erpVendorInactive'),
	// Closing a workspace (`api/organization_close.py`, decisions §306). The
	// refusal's blockers are listed by the page itself; the toast is the
	// fixed sentence, and a blocker list this build cannot read falls back.
	workspace_close_confirmation_mismatch: fixed('refusal.workspaceCloseConfirmationMismatch'),
	workspace_close_refused: (p, t) =>
		refusalBlockers(p) === null ? null : t('refusal.workspaceCloseRefused'),
	workspace_close_in_progress: fixed('refusal.workspaceCloseInProgress'),
	workspace_close_actor_not_admin: fixed('refusal.workspaceCloseActorNotAdmin'),
	workspace_close_audit_unavailable: fixed('refusal.workspaceCloseAuditUnavailable'),
	workspace_close_incomplete: fixed('refusal.workspaceCloseIncomplete'),
	// A credential block whose stored value will not open (decisions §464).
	credential_block_unopenable: fixed('refusal.credentialBlockUnopenable'),
	// Why a punch-out session could not start (`POST /catalogs/{id}/punchout/start`,
	// `api/refusals.py` PUNCHOUT_START_MESSAGES, decisions §895). No params: neither
	// host refusal names the host or the URL.
	catalog_not_punchout: fixed('refusal.punchoutNotPunchout'),
	catalog_inactive: fixed('refusal.punchoutCatalogInactive'),
	no_punchout_url: fixed('refusal.punchoutNoUrl'),
	punchout_not_configured: fixed('refusal.punchoutNotConfigured'),
	punchout_provider_not_configured: fixed('refusal.punchoutProviderUnavailable'),
	punchout_secret_host_unbound: fixed('refusal.punchoutSecretHostUnbound'),
	punchout_secret_host_mismatch: fixed('refusal.punchoutSecretHostMismatch'),
	// Why a returned cart was not accepted (the session's `cart_refusal`) or can't
	// be converted (`api/refusals.py` PUNCHOUT_CART_MESSAGES). No params: nothing
	// from the supplier's payload is repeated.
	invalid_cart_currency: fixed('refusal.punchoutCartCurrency'),
	mixed_cart_currency: fixed('refusal.punchoutCartMixed'),
	invalid_cart_line: fixed('refusal.punchoutCartLine'),
	unreadable_cart: fixed('refusal.punchoutCartUnreadable'),
	punchout_cart_not_returned: fixed('refusal.punchoutCartNotReturned'),
	// A discard of a session already converted or expired (decisions §970).
	punchout_session_not_open: fixed('refusal.punchoutSessionNotOpen'),
	// A catalog or item another record was made from can't be deleted (decisions §999).
	catalog_has_punchout_sessions: fixed('refusal.catalogHasPunchoutSessions'),
	catalog_items_in_use: fixed('refusal.catalogItemsInUse'),
	catalog_item_in_use: fixed('refusal.catalogItemInUse'),
	// What was wrong with the return an administrator's test got
	// (PUNCHOUT_TEST_MESSAGES, decisions §991).
	punchout_test_not_signed: fixed('refusal.punchoutTestNotSigned'),
	punchout_test_wrong_signature: fixed('refusal.punchoutTestWrongSignature'),
	punchout_test_too_large: fixed('refusal.punchoutTestTooLarge'),
	punchout_test_cookie_mismatch: fixed('refusal.punchoutTestCookieMismatch'),
	punchout_test_secret_not_set: fixed('refusal.punchoutTestSecretNotSet'),
	// A Lithic card webhook secret without its `whsec_` prefix (decisions §562).
	card_webhook_secret_format: fixed('refusal.cardWebhookSecretFormat'),
	// A CSV invoice row whose number is the same payable as another once
	// formatting is ignored (`services/csv_import`, decisions §77) — a row error.
	csv_invoice_number_matches_existing: (p, t) => {
		const number = str(p, 'invoice_number');
		const existing = str(p, 'existing_invoice_number');
		return number === null || existing === null
			? null
			: t('refusal.csvInvoiceNumberMatchesExisting', { number, existing });
	},
	// The match is another entity's invoice: stated as existence only (§40).
	csv_invoice_number_matches_other_entity: (p, t) => {
		const number = str(p, 'invoice_number');
		return number === null ? null : t('refusal.csvInvoiceNumberMatchesOtherEntity', { number });
	},
	csv_invoice_number_matches_row: (p, t) => {
		const number = str(p, 'invoice_number');
		const other = str(p, 'other_invoice_number');
		const row = p.other_row;
		return number === null || other === null || typeof row !== 'number'
			? null
			: t('refusal.csvInvoiceNumberMatchesRow', { number, other, row });
	},
	// Every other CSV-import row error (`services/csv_import`, decisions §372).
	// `value` / `status` are the cell as written, so the reader can find it in
	// the file; a blank `amount` cell has its own sentence.
	csv_malformed: fixed('refusal.csvMalformed'),
	csv_vendor_name_required: fixed('refusal.csvVendorNameRequired'),
	csv_tax_id_masked: fixed('refusal.csvTaxIdMasked'),
	csv_invoice_number_required: fixed('refusal.csvInvoiceNumberRequired'),
	csv_vendor_required: fixed('refusal.csvVendorRequired'),
	// A `vendor_code` two vendors claim (a code, or an ERP record id), or only
	// an ERP record id: the payee would be a guess, so the row is refused
	// (decisions §491).
	csv_vendor_code_ambiguous: (p, t) => {
		const value = str(p, 'value');
		return value === null ? null : t('refusal.csvVendorCodeAmbiguous', { value });
	},
	// A vendor-import row whose code is only the ERP record id another-named
	// vendor is linked by: not created, and named rather than skipped quietly
	// (decisions §493).
	csv_vendor_code_is_erp_link: (p, t) => {
		const value = str(p, 'value');
		const name = str(p, 'name');
		const vendor = str(p, 'vendor');
		return value === null || name === null || vendor === null
			? null
			: t('refusal.csvVendorCodeIsErpLink', { value, name, vendor });
	},
	csv_amount_invalid: (p, t) => {
		if (typeof p.value !== 'string') return null;
		const value = str(p, 'value');
		return value === null ? t('refusal.csvAmountMissing') : t('refusal.csvAmountInvalid', { value });
	},
	csv_currency_required: fixed('refusal.csvCurrencyRequired'),
	csv_currency_invalid: (p, t) => {
		const value = str(p, 'value');
		return value === null ? null : t('refusal.csvCurrencyInvalid', { value });
	},
	// The corporate-card feed's own row errors (decisions §377): a negative
	// amount is a refund there, so only a non-number is refused, and the date
	// is required. A blank cell has its own sentence, as for `csv_amount_invalid`.
	csv_card_amount_invalid: (p, t) => {
		if (typeof p.value !== 'string') return null;
		const value = str(p, 'value');
		return value === null ? t('refusal.csvAmountMissing') : t('refusal.csvCardAmountInvalid', { value });
	},
	csv_date_invalid: (p, t) => {
		if (typeof p.value !== 'string') return null;
		const value = str(p, 'value');
		return value === null ? t('refusal.csvDateMissing') : t('refusal.csvDateInvalid', { value });
	},
	// An invoice create / edit's currency (`api/refusals.invoice_currency`,
	// decisions §460): the edit form can now change it (§697).
	invoice_currency_required: fixed('refusal.invoiceCurrencyRequired'),
	// Re-coding an invoice that has a payment row (decisions §849).
	invoice_currency_has_payments: fixed('refusal.invoiceCurrencyHasPayments'),
	invoice_amounts_have_payments: fixed('refusal.invoiceAmountsHavePayments'),
	invoice_payee_has_payments: fixed('refusal.invoicePayeeHasPayments'),
	invoice_currency_invalid: (p, t) => {
		const value = str(p, 'value');
		return value === null ? null : t('refusal.invoiceCurrencyInvalid', { value });
	},
	// A statement upload's one currency field (bank reconciliation, vendor
	// statements — `api/refusals.statement_currency`, decisions §377).
	statement_currency_required: fixed('refusal.statementCurrencyRequired'),
	statement_currency_invalid: (p, t) => {
		const value = str(p, 'value');
		return value === null ? null : t('refusal.statementCurrencyInvalid', { value });
	},
	csv_status_invalid: (p, t) => {
		const value = str(p, 'value');
		return value === null ? null : t('refusal.csvStatusInvalid', { value });
	},
	csv_status_not_importable: (p, t) => {
		const status = str(p, 'status');
		return status === null ? null : t('refusal.csvStatusNotImportable', { status });
	},
	csv_status_records_history: (p, t) => {
		const status = str(p, 'status');
		return status === null ? null : t('refusal.csvStatusRecordsHistory', { status });
	},
	// Why `POST /api/cards/generate` minted nothing for one invoice
	// (`services/card_issuance.CARD_SKIP_MESSAGES`) — one per gate.
	card_skip_not_found: fixed('refusal.cardSkipNotFound'),
	card_skip_not_payable: (p, t) => {
		const status = str(p, 'status');
		return status === null
			? null
			: t('refusal.cardSkipNotPayable', {
					status: statusLabel(status, invoiceStatusLabelKey, t)
				});
	},
	card_skip_vendor_changed: fixed('refusal.cardSkipVendorChanged'),
	card_skip_lock_timeout: fixed('refusal.cardSkipLockTimeout'),
	card_skip_already_carded: fixed('refusal.cardSkipAlreadyCarded'),
	card_skip_blocked: (p, t) => {
		const type = str(p, 'exception_type');
		if (type === null) return null;
		const key = exceptionTypeLabelKey(type);
		return t('refusal.cardSkipBlocked', { type: key ? t(key) : exceptionTypeFallback(type) });
	},
	card_skip_vendor_not_payable: (p, t) => {
		const status = str(p, 'vendor_status');
		return status === null
			? null
			: t('refusal.cardSkipVendorNotPayable', {
					status: statusLabel(status, vendorStatusLabelKey, t)
				});
	},
	card_skip_live_payment: fixed('refusal.cardSkipLivePayment'),
	card_skip_erp_void_in_progress: fixed('refusal.cardSkipErpVoidInProgress'),
	card_skip_credit_conflict: fixed('refusal.cardSkipCreditConflict'),
	card_skip_nothing_owed: fixed('refusal.cardSkipNothingOwed'),
	card_skip_vendor_unscreenable: fixed('refusal.cardSkipVendorUnscreenable'),
	card_skip_compliance_hold: fixed('refusal.cardSkipComplianceHold'),
	card_skip_erp_bill: fixed('refusal.cardSkipErpBill'),
	card_skip_currency_unknown: fixed('refusal.cardSkipCurrencyUnknown'),
	card_skip_home_currency_invalid: fixed('refusal.cardSkipHomeCurrencyInvalid'),
	card_skip_issue_failed: fixed('refusal.cardSkipIssueFailed'),
	// The whole `/cards/generate` call, on a tenant whose programme is off.
	cards_not_enabled: fixed('refusal.cardsNotEnabled'),
	// `POST /api/cards/{id}/cancel` (`services/card_issuance.card_cancel_refusal`
	// and `api/cards.py`, decisions §712): why the Cards tab's Cancel did not
	// close the card.
	card_cancel_payment_live: fixed('refusal.cardCancelPaymentLive'),
	card_cancel_spent: (p, t) => {
		const status = str(p, 'status');
		return status === null
			? null
			: t('refusal.cardCancelSpent', { status: statusLabel(status, cardStatusLabelKey, t) });
	},
	card_cancel_already_cancelled: fixed('refusal.cardCancelAlreadyCancelled'),
	card_cancel_settlement_refused: fixed('refusal.cardCancelSettlementRefused'),
	card_cancel_unconfirmed: fixed('refusal.cardCancelUnconfirmed'),
	// The cancel and the PAN read alike (`services/card_issuance.
	// CARD_ISSUER_CHANGED`, decisions §1019). The name is shown as the Cards
	// tab shows it.
	card_issuer_changed: (p, t) => {
		const provider = str(p, 'provider');
		return provider === null ? null : t('refusal.cardIssuerChanged', { provider });
	},
	// `POST /organization/erp/oauth/status-sync` (`api/erp_oauth.py`, §386):
	// why an on-request payment check cannot run.
	status_sync_off: fixed('refusal.statusSyncOff'),
	status_sync_unsupported: fixed('refusal.statusSyncUnsupported'),
	status_sync_needs_reconnect: fixed('refusal.statusSyncNeedsReconnect'),
	// Deleting a disconnected company's data (`api/erp_data_deletion.py`, §1040),
	// and a sync that outlived its connection.
	erp_data_company_connected: fixed('refusal.erpDataCompanyConnected'),
	erp_data_not_found: fixed('refusal.erpDataNotFound'),
	erp_data_deletion_failed: fixed('refusal.erpDataDeletionFailed'),
	erp_disconnected_during_sync: fixed('refusal.erpDisconnectedDuringSync')
};

/** The codes this registry states (the money-path + MFA table; the GL-chart
 *  and auth refusals have their own modules and pins). */
export const CODED_REFUSAL_CODES = Object.keys(BUILDERS);

/**
 * The localized sentence for a `{code, params}` refusal this table knows, or
 * `null` — then the caller renders the server's `message`. Also `null` while
 * the `refusal` slice is still loading (`api/resolvedOnly.ts`). Never throws.
 */
export function codedRefusalText(code: string, params: Params, t: Translate): string | null {
	const build = BUILDERS[code];
	if (!build) return null;
	try {
		return build(params, resolvedOnly(t));
	} catch {
		// A formatter that throws on a value this build did not expect must
		// degrade to the server's sentence, never blank the error.
		return null;
	}
}

/**
 * The localized sentence for any structured error body this build recognises —
 * a response `detail` or a CSV row error — or `null`, in which case the caller
 * renders the server's text. The one entry point `api.ts` and the CSV import
 * modal call, so a new localized refusal joins the registry here rather than
 * at every call site.
 */
export function localizeApiDetail(detail: unknown, t: Translate): string | null {
	const chart = parseGlChartRefusal(detail);
	if (chart) return localizeGlChartRefusal(chart, t);
	const { code, params } = apiErrorCode(detail);
	if (!code) return null;
	const message =
		detail && typeof detail === 'object' && typeof (detail as Params).message === 'string'
			? ((detail as Params).message as string)
			: '';
	return codedRefusalText(code, params, t) ?? authRefusalText({ code, params, message }, t);
}
