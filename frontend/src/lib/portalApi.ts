/**
 * Supplier-portal HTTP client. Parallel to #lib/api.ts but scoped to a
 * separate token key so the AP app and the portal can't stomp on each other's
 * localStorage (opening both in the same browser would otherwise clobber one).
 */
import { localizedApiError, oversizeUploadRefusal } from '#lib/api.ts';
import { createSignInBounce, isSignInRequest } from '#lib/api/signInBounce.ts';
import type { ActionRefusal } from '#lib/api/actionVerdicts.ts';
import { portalAcceptanceRefusal } from '#lib/api/acceptanceRefusal.ts';
import { apiErrorCode } from '#lib/utils/apiError.ts';
import { portalLoginPath } from '#lib/utils/postLoginRedirect.ts';
import { clockOffsetFor } from '#lib/utils/sessionClock.ts';
import { getApiBase, getTenantSlug } from '#lib/tenant.ts';
import { storageGet, storageRemove, storageSet } from '#lib/utils/safeStorage.ts';

// Resolved per request, not frozen at module load — see the note in
// `#lib/api.ts`. The supplier portal is served from the SAME hosts as the AP
// app (including a tenant's vanity custom domain), so it must resolve its API
// origin through the same owner rather than keeping a second spelling.
export const PORTAL_TOKEN_KEY = 'portal_auth_token';
const TOKEN_KEY = PORTAL_TOKEN_KEY;
/** The portal twin of `#lib/api.ts`'s `auth_token_clock`: local minus server
 *  seconds measured as the stored token arrived, so the portal's session
 *  keeper (`stores/portalSessionKeeper.svelte.ts`, decisions §780) times its
 *  renewals and warnings on this machine's clock. */
const TOKEN_CLOCK_KEY = 'portal_auth_token_clock';

// Guarded like `#lib/api.ts`'s: blocked site storage reads as signed out
// rather than throwing out of the portal layout's boot (decisions §514).
function getToken(): string | null {
	return storageGet(TOKEN_KEY);
}

/** The stored supplier token, or `null` — for the session keeper only. */
export function getPortalToken(): string | null {
	return getToken();
}

export function setPortalToken(token: string) {
	storageSet(TOKEN_KEY, token);
	storageSet(TOKEN_CLOCK_KEY, String(clockOffsetFor(token, Date.now())));
}

export function clearPortalToken() {
	storageRemove(TOKEN_KEY);
	storageRemove(TOKEN_CLOCK_KEY);
}

/** Seconds the local clock runs ahead of the server's (0 when unknown). */
export function getPortalTokenClockOffset(): number {
	const raw = Number(storageGet(TOKEN_CLOCK_KEY));
	return Number.isFinite(raw) ? raw : 0;
}

export function hasPortalToken(): boolean {
	return !!getToken();
}

/** The bounce to `/portal/login`: client-side, once per ended session, never
 *  once the page is `/portal/login` itself — the employee client's mechanism
 *  (`api/signInBounce.ts`, decisions §782, §783). Also the portal session
 *  keeper's own expiry (`portalSessionKeeper.svelte.ts`, §785). */
export const bounceToPortalLogin = createSignInBounce('/portal/login');

/**
 * The requests that sign a supplier in: the password POST and its MFA steps.
 * A 401 from one of them is about the credentials it carried (a wrong
 * password, a stale challenge), not the stored session, so it never ends a
 * session even when a stale token rode along (`isSignInRequest`).
 */
export const PORTAL_SIGN_IN_ENDPOINTS = [
	'/api/portal/auth/login',
	'/api/portal/auth/mfa/challenge',
	'/api/portal/auth/mfa/challenge/email'
] as const;

/**
 * End a supplier session the server refused (a 401 on a request that carried
 * the token): forget the token and go to `/portal/login`, with `?next=` naming
 * the portal page and query the supplier was on, so signing in again returns
 * them there (`utils/postLoginRedirect.ts::portalLoginPath` — portal pages
 * only, validated again by the sign-in that follows it). A client-side `goto`,
 * so a background call's 401 cannot abort a navigation already in flight
 * (`api/signInBounce.ts`). Signing the supplier out of the portal's state is
 * the portal layout's job once `/portal/login` shows
 * (`portalAuth.forgetEndedSession`). The caller then throws an `ApiError` with
 * status 401, as `#lib/api.ts` does for an employee, so the portal session
 * keeper reads the failure as "session already over" rather than a renewal it
 * should retry (decisions §782).
 */
function endPortalSession(): void {
	clearPortalToken();
	if (typeof window === 'undefined') return;
	bounceToPortalLogin(portalLoginPath(window.location.pathname + window.location.search));
}

/** Whether a 401 on `path`, sent with or without `token`, means the stored
 *  supplier session is over. */
function sessionEnded(token: string | null, path: string): boolean {
	return !!token && !isSignInRequest(path, PORTAL_SIGN_IN_ENDPOINTS);
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
	const token = getToken();
	const inHeaders = (init?.headers ?? {}) as Record<string, string>;
	const headers: Record<string, string> = {
		...(init?.body instanceof FormData ? {} : { 'Content-Type': 'application/json' }),
		...inHeaders,
	};
	if (token) headers['Authorization'] = `Bearer ${token}`;
	const tenant = getTenantSlug();
	if (tenant) headers['X-Tenant-Slug'] = tenant;

	const res = await fetch(`${getApiBase()}${path}`, { ...init, headers });

	if (res.status === 401) {
		const body = await res.json().catch(() => ({}));
		// Only a 401 on a request that CARRIED a token is a session expiry,
		// and never one on a sign-in request: a wrong password at the login
		// POST (a stale token may still ride along) must surface to the caller
		// so the login page can render the error, not bounce it away.
		if (sessionEnded(token, path)) {
			endPortalSession();
			throw await localizedApiError(body, 'Unauthorized', 401);
		}
		throw await localizedApiError(body, 'Invalid credentials', res.status);
	}

	if (!res.ok) {
		const body = await res.json().catch(() => ({}));
		// The Privacy acknowledgement gate's 403 puts the portal's step up
		// (`api/acceptanceRefusal.ts`, decisions §505).
		portalAcceptanceRefusal.notice(res.status, apiErrorCode(body.detail).code);
		throw await localizedApiError(body, `API error ${res.status}`, res.status);
	}

	if (res.status === 204) return undefined as T;
	return res.json();
}

async function download(path: string): Promise<Blob> {
	// The remittance endpoint returns application/pdf, not JSON, so it can't go
	// through `request<T>` (which assumes a JSON body). Same auth + tenant
	// headers, but we read the response as a Blob and let the caller save it.
	const token = getToken();
	const headers: Record<string, string> = {};
	if (token) headers['Authorization'] = `Bearer ${token}`;
	const tenant = getTenantSlug();
	if (tenant) headers['X-Tenant-Slug'] = tenant;

	const res = await fetch(`${getApiBase()}${path}`, { headers });
	if (res.status === 401 && sessionEnded(token, path)) {
		const body = await res.json().catch(() => ({}));
		endPortalSession();
		throw await localizedApiError(body, 'Unauthorized', 401);
	}
	if (!res.ok) {
		const body = await res.json().catch(() => ({}));
		// The Privacy acknowledgement gate's 403 puts the portal's step up
		// (`api/acceptanceRefusal.ts`, decisions §505).
		portalAcceptanceRefusal.notice(res.status, apiErrorCode(body.detail).code);
		throw await localizedApiError(body, `API error ${res.status}`, res.status);
	}
	return res.blob();
}

export const portalApi = {
	get: <T>(path: string) => request<T>(path),
	post: <T>(path: string, body: unknown) =>
		request<T>(path, { method: 'POST', body: JSON.stringify(body) }),
	patch: <T>(path: string, body: unknown) =>
		request<T>(path, { method: 'PATCH', body: JSON.stringify(body) }),
	delete: (path: string) => request<void>(path, { method: 'DELETE' }),
	download,
	upload: <T>(path: string, file: File, fields?: Record<string, string | undefined>) => {
		const tooLarge = oversizeUploadRefusal(file);
		if (tooLarge) return Promise.reject(tooLarge);
		const form = new FormData();
		form.append('file', file);
		// Optional extra multipart form fields (e.g. a chat attachment body).
		if (fields) {
			for (const [key, value] of Object.entries(fields)) {
				if (value === undefined) continue;
				form.append(key, value);
			}
		}
		return request<T>(path, { method: 'POST', body: form, headers: {} });
	},
};

// ---------------------------------------------------------------------------
// Paged list reads
//
// Every portal list endpoint returns the canonical envelope
// `{items, total, page, page_size}` (`backend/app/api/pagination.py` —
// `page` is 1-based, `page_size` defaults to 20 and is capped at 100). The
// portal pages read `total` and append the next page through the shared
// Load-More control, exactly like the AP app: raising `page_size` alone would
// only move the truncation cliff to `MAX_PAGE_SIZE`, leaving a supplier with
// 101 invoices unable to reach the tail.
// ---------------------------------------------------------------------------

export interface PortalPage<T> {
	items: T[];
	total: number;
	page: number;
	page_size: number;
}

/** Rows a portal list requests per page. Matches the backend default so a
 *  bare `GET /api/portal/<list>` and the UI's first page return the same rows. */
export const PORTAL_PAGE_SIZE = 20;

export interface PortalListParams {
	page?: number;
	page_size?: number;
}

/** GET a paged portal list, threading `?page=&page_size=` (plus any extra
 *  per-list filter) onto the path. Empty / undefined params are dropped; an
 *  array value is appended once per element (e.g. `?status=a&status=b`). */
function portalList<T>(
	path: string,
	params: Record<string, string | number | string[] | undefined> = {},
): Promise<PortalPage<T>> {
	const qs = new URLSearchParams();
	for (const [key, value] of Object.entries(params)) {
		if (value === undefined || value === '') continue;
		if (Array.isArray(value)) {
			for (const v of value) if (v !== '') qs.append(key, String(v));
		} else {
			qs.set(key, String(value));
		}
	}
	const query = qs.toString();
	return portalApi.get<PortalPage<T>>(query ? `${path}?${query}` : path);
}

/** Shared page/page_size pair, defaulted, for a list request. */
function pageParams(params: PortalListParams): { page: number; page_size: number } {
	return { page: params.page ?? 1, page_size: params.page_size ?? PORTAL_PAGE_SIZE };
}

// Money arrives as a JSON number or an exact decimal string depending on the
// field — never parse it, hand it to `formatMoney` / `<Money>`.
export interface PortalInvoiceListItem {
	id: string;
	invoice_number: string;
	amount: number | string;
	/** `null` until extraction reads a currency off the document. */
	currency: string | null;
	status: string;
	invoice_date: string | null;
	due_date: string | null;
	submitted_at: string;
	file_url: string | null;
	/** AP's reason, present only while `status === 'rejected'` — what to fix
	 *  before resubmitting. Plain text; render escaped, never as HTML. */
	rejection_reason: string | null;
	/** Vendor-facing "what is this waiting on" bucket — `'review' | 'processing'
	 *  | 'erp'` while the invoice is in a processing phase, else null. Rendered
	 *  via `portal.invoices.waitingOn.<bucket>` + `waiting_on_days`. */
	waiting_on: 'review' | 'processing' | 'erp' | null;
	waiting_on_days: number | null;
	/** When to expect payment (`YYYY-MM-DD`): the current payment-schedule
	 *  date, else the due date. Set only once approved and not yet paid. */
	expected_payment_date?: string | null;
}

export interface PortalPaymentListItem {
	id: string;
	invoice_id: string;
	invoice_number: string;
	amount: number | string;
	/** `null` when the paid invoice records no currency (decisions §473). */
	currency: string | null;
	method: string | null;
	status: string;
	reference: string | null;
	submitted_at: string | null;
	completed_at: string | null;
	/** Same rule as the invoice's; set only while the payment has not settled. */
	expected_payment_date?: string | null;
}

export interface PortalPOListItem {
	id: string;
	po_number: string;
	status: string;
	/** `null` while `total_unverifiable` — the buyer's ERP could not confirm it (decisions §323). */
	total: number | string | null;
	total_unverifiable: boolean;
	/** The PO's own code; `null` when no source recorded one, and `<Money>`
	 *  then renders the total bare. It used to arrive as `"USD"` for every PO,
	 *  a schema default the handler never overrode (decisions §197). */
	currency: string | null;
	line_item_count: number;
	created_at: string;
	/** The server's verdict on "Create invoice" (`api/portal.py::po_flip_refusal`):
	 *  `null` = allowed. Absent (an older backend) reads as a refusal: fail closed. */
	flip_verdict?: ActionRefusal | null;
}

/** Filter params for the signed-in vendor's own invoice list. `status` carries
 *  the raw internal `InvoiceStatus` values behind a vendor-facing phase chip
 *  (see `#lib/types/portalStatus.PORTAL_INVOICE_PHASES`); `search` is a
 *  substring match on the invoice number. */
export interface PortalInvoiceListParams extends PortalListParams {
	status?: string[];
	search?: string;
	/** `YYYY-MM-DD` inclusive bounds on the submitted date. */
	date_from?: string;
	date_to?: string;
}

/** Revise & resubmit a REJECTED invoice with a corrected file — reuses the
 *  same invoice row (no duplicate flag) and sends it back to AP review. */
export function resubmitPortalInvoice(invoiceId: string, file: File) {
	return portalApi.upload<{ id: string; status: string; message: string }>(
		`/api/portal/invoices/${invoiceId}/resubmit`,
		file
	);
}

/** The signed-in vendor's own invoices (newest first). */
export function listPortalInvoices(params: PortalInvoiceListParams = {}) {
	return portalList<PortalInvoiceListItem>('/api/portal/invoices', {
		...pageParams(params),
		status: params.status,
		search: params.search,
		date_from: params.date_from,
		date_to: params.date_to,
	});
}

/** Filter params for the signed-in vendor's payment history. `status` carries
 *  the raw `payments.status` values behind a vendor-facing phase chip (see
 *  `#lib/types/portalStatus.PORTAL_PAYMENT_PHASES`); `search` matches the paid
 *  invoice's number. */
export interface PortalPaymentListParams extends PortalListParams {
	status?: string[];
	search?: string;
	/** `YYYY-MM-DD` inclusive bounds on the payment-created date. */
	date_from?: string;
	date_to?: string;
}

/** Payments on the signed-in vendor's invoices (newest first). */
export function listPortalPayments(params: PortalPaymentListParams = {}) {
	return portalList<PortalPaymentListItem>('/api/portal/payments', {
		...pageParams(params),
		status: params.status,
		search: params.search,
		date_from: params.date_from,
		date_to: params.date_to,
	});
}

/** Purchase orders owned by the signed-in vendor (newest first). */
export function listPortalPurchaseOrders(params: PortalListParams = {}) {
	return portalList<PortalPOListItem>('/api/portal/purchase-orders', pageParams(params));
}

// ---------------------------------------------------------------------------
// Early-payment discount offers (portal side)
//
// Mirrors the AP-side dynamic-discounting types, but vendor-scoped and without
// any internal actor ids. Money + percent arrive as JSON numbers. Accepting an
// offer only flips its status — it never moves money (the CFO-gated payment run
// still funds it). See backend/docs/dynamic-discounting.md § Supplier portal.
// ---------------------------------------------------------------------------

export type PortalOfferStatus = 'offered' | 'accepted' | 'captured' | 'declined' | 'expired';

export interface PortalDiscountTier {
	days: number;
	percent: number;
	savings: number;
}

export interface PortalDiscountOffer {
	id: string;
	status: PortalOfferStatus;
	scope: 'invoice' | 'vendor';
	invoice_id: string | null;
	invoice_number: string | null;
	base_amount: number;
	currency: string;
	tiers: PortalDiscountTier[];
	best_tier: PortalDiscountTier | null;
	valid_from: string | null;
	valid_until: string | null;
	accepted_tier: PortalDiscountTier | null;
	accepted_at: string | null;
	captured_amount: number | null;
	captured_at: string | null;
	notes: string | null;
	created_at: string;
}

export type PortalDiscountOfferPage = PortalPage<PortalDiscountOffer>;

/** List early-payment discount offers relevant to the signed-in vendor.
 *  `status` is the backend's optional comma-separated `?status=` filter. */
export function listPortalDiscountOffers(
	status?: string,
	params: PortalListParams = {},
): Promise<PortalDiscountOfferPage> {
	return portalList<PortalDiscountOffer>('/api/portal/discount-offers', {
		...pageParams(params),
		status,
	});
}

/** Accept an offer (optionally at a specific tier). Flips status only. */
export function acceptPortalDiscountOffer(
	id: string,
	tierDays?: number,
): Promise<PortalDiscountOffer> {
	return portalApi.post<PortalDiscountOffer>(`/api/portal/discount-offers/${id}/accept`, {
		tier_days: tierDays ?? null,
	});
}

/** Decline an offer. */
export function declinePortalDiscountOffer(id: string): Promise<PortalDiscountOffer> {
	return portalApi.post<PortalDiscountOffer>(`/api/portal/discount-offers/${id}/decline`, {});
}

// --- Notification preferences -------------------------------------------------

/** Vendor-controlled email preferences for their own invoices' lifecycle. */
export interface PortalNotificationPreferences {
	email_on_payment: boolean;
	email_on_rejection: boolean;
}

export function getPortalNotificationPreferences() {
	return portalApi.get<PortalNotificationPreferences>('/api/portal/notification-preferences');
}

/** Partial update — omit a field to leave that preference unchanged. */
export function updatePortalNotificationPreferences(
	update: Partial<PortalNotificationPreferences>
) {
	return portalApi.patch<PortalNotificationPreferences>(
		'/api/portal/notification-preferences',
		update
	);
}

// --- Home summary -------------------------------------------------------------

/** One currency's slice of a portal money rollup.
 *
 *  `total` is an EXACT decimal string from the backend — never parsed into a
 *  number, never added to another currency's total. Hand it to `<Money>`. */
export interface PortalCurrencyTotal {
	currency: string;
	total: string;
	count: number;
}

/** The at-a-glance figures the portal home renders.
 *
 *  Whole-set and vendor-scoped: the counts describe every invoice this supplier
 *  has, not the 20 rows the list page happens to have loaded. Buckets mirror
 *  the collapsed phases in `#lib/types/portalStatus` — a supplier never sees a
 *  raw workflow status. */
export interface PortalSummary {
	invoices_total: number;
	/** Rejected — the only bucket the supplier can move (resubmit). */
	invoices_action_required: number;
	/** Sitting with the customer. */
	invoices_in_progress: number;
	invoices_paid: number;
	invoices_completed: number;
	/** Value still owed, per currency. Deliberately not a "paid" total — that
	 *  figure belongs to the payments page. */
	outstanding_by_currency: PortalCurrencyTotal[];
	open_discount_offers: number;
	pending_change: {
		id: string;
		change_type: string;
		status: string;
		created_at: string;
	} | null;
	/** The "Finish setting up" checklist. Absent from an older backend. */
	setup?: PortalSetupStatus;
}

export interface PortalSetupStatus {
	has_bank_details: boolean;
	has_tax_id: boolean;
	has_tax_form: boolean;
	bank_change_pending: boolean;
	tax_id_change_pending: boolean;
}

export function getPortalSummary(): Promise<PortalSummary> {
	return portalApi.get<PortalSummary>('/api/portal/summary');
}
