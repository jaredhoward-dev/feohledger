import { goto } from '$app/navigation';
import { getApiBase, getTenantSlug } from '#lib/tenant.ts';
import { getSelectedEntityId } from '#lib/entity.ts';
import { apiErrorCode, formatApiDetail } from '#lib/utils/apiError.ts';
import { loadRefusalRegistry, localizeApiDetail } from '#lib/api/refusalRegistry.svelte.ts';
import { AssistantBudgetError, assistantBudgetError } from '#lib/api/assistantBudget.ts';
import { employeeAcceptanceRefusal } from '#lib/api/acceptanceRefusal.ts';
import {
	loginPathFor,
	revokeRejectedSession,
	sessionRejection
} from '#lib/api/sessionRejection.ts';
import { localeReady, m } from '#lib/i18n/store.svelte.ts';
import { storageGet, storageRemove, storageSet } from '#lib/utils/safeStorage.ts';
import { clockOffsetFor } from '#lib/utils/sessionClock.ts';

// Re-exported so callers that already import from `#lib/api` (e.g. the
// hand-rolled fetch in `api/expenses.ts`) don't need a second import path.
export { formatApiDetail };

// The API origin is resolved PER REQUEST, not frozen in a module-level const,
// because it depends on the host the SPA is being served from: the build-time
// `PUBLIC_API_URL` on a platform host, same-origin (`''`) on a tenant's vanity
// custom domain, where only a same-origin request carries the vanity hostname
// in `Host` for the backend to resolve the tenant from. One owner —
// `#lib/tenant.ts::getApiBase` — so no call site re-derives it.

/** Raised by `request()` on any non-OK HTTP response. Carries the status code
 *  so a caller can branch on a specific status (e.g. a 409 "stale state"
 *  conflict) without parsing the message text — `AssistantBudgetError`
 *  already established the "extend Error with structured fields" pattern for
 *  its own special-cased 429; this is the general-purpose counterpart for
 *  everything routed through the shared `request()` helper. */
/** Mirrors `backend/app/services/storage.py::MAX_FILE_SIZE` (25 MiB), the
 *  largest single file any upload route accepts. A drift test pins the two. */
export const MAX_UPLOAD_BYTES = 25 * 1024 * 1024;

/** The refusal for a file over `MAX_UPLOAD_BYTES`, or `null`. Every upload
 *  client (`api.upload`, `portalApi.upload`) refuses before sending: a body over
 *  the server's request ceiling is answered by the framework (or the proxy)
 *  with a 413 that carries no CORS headers, which the browser reports as a
 *  network failure instead of a readable reason (decisions §658). The backend
 *  stays authoritative. */
export function oversizeUploadRefusal(file: File): ApiError | null {
	if (file.size <= MAX_UPLOAD_BYTES) return null;
	return new ApiError(
		m('common.upload.tooLarge', { mb: MAX_UPLOAD_BYTES / (1024 * 1024) }),
		413,
		'file_too_large'
	);
}

export class ApiError extends Error {
	status: number;
	/** The refusal's machine-readable code when the backend sent a coded
	 *  `detail` (`{code, message, params}`), else `null`. `message` is the
	 *  rendered sentence — localized already for a refusal the
	 *  `api/codedRefusals.ts` registry knows, otherwise the server's English.
	 *  BRANCH on this, never on `message`: the message is localized, so a
	 *  substring match on the English fails in every other locale
	 *  (`InvoiceModal`'s stale-edit prompt keys on `INVOICE_STALE_EDIT`). */
	code: string | null;
	/** The coded refusal's params; empty when there are none. */
	params: Record<string, unknown>;
	/** The response's raw `detail`, for a caller that needs its STRUCTURE.
	 *  `undefined` when the body carried none. */
	detail: unknown;
	constructor(
		message: string,
		status: number,
		code: string | null = null,
		params: Record<string, unknown> = {},
		detail?: unknown
	) {
		super(message);
		this.name = 'ApiError';
		this.status = status;
		this.code = code;
		this.params = params;
		this.detail = detail;
	}
}

/**
 * Build the `ApiError` for a non-OK response body. The message is the
 * reader's-language sentence when the `detail` is a structured refusal this
 * build can localize (`api/codedRefusals.ts::localizeApiDetail`), otherwise
 * `formatApiDetail`'s rendering of whatever the server sent — done HERE, once,
 * so every write path's toast is localized without a per-call-site change
 * (`frontend/CLAUDE.md` § Internationalization). Code / params / raw detail
 * ride along. Shared with `portalApi.ts`, so the two clients cannot disagree on
 * how a `detail` becomes an error.
 */
export function apiErrorFromBody(
	body: { detail?: unknown },
	fallback: string,
	status: number
): ApiError {
	const { code, params } = apiErrorCode(body.detail);
	const message = localizeApiDetail(body.detail, m) ?? formatApiDetail(body.detail, fallback);
	return new ApiError(message, status, code, params, body.detail);
}

/**
 * {@link apiErrorFromBody}, once the preloaded refusal catalogue and the lazy
 * coded-refusal registry that states it (`api/refusalRegistry.svelte.ts`) have landed.
 * The message is baked into the error when it is built, so a refusal answered
 * before that slice arrived (a page whose very first request is refused, such
 * as `/verify`'s completion) would otherwise keep the server's English
 * sentence for good. Only the error path waits; a successful response never
 * does, and the wait is already resolved after startup.
 */
export async function localizedApiError(
	body: { detail?: unknown },
	fallback: string,
	status: number
): Promise<ApiError> {
	await Promise.all([localeReady(), loadRefusalRegistry()]);
	return apiErrorFromBody(body, fallback, status);
}

// Through the guarded helpers: a browser that blocks site storage throws on
// the bare `localStorage` read, and `hasToken()` runs at module load in the
// auth store, so an unguarded read blanked the whole app (decisions §514).
// No storage reads as signed out; a token that cannot be stored is dropped.
export function getToken(): string | null {
	return storageGet('auth_token');
}

/** Where the browser's clock stood against the server's when the stored
 *  token arrived (`utils/sessionClock.ts::clockOffsetFor`), so the session
 *  keeper times its renewals and warnings on this machine's clock. */
const TOKEN_CLOCK_KEY = 'auth_token_clock';

export function setToken(token: string) {
	storageSet('auth_token', token);
	storageSet(TOKEN_CLOCK_KEY, String(clockOffsetFor(token, Date.now())));
}

export function clearToken() {
	storageRemove('auth_token');
	storageRemove(TOKEN_CLOCK_KEY);
}

/** Seconds the local clock runs ahead of the server's (0 when unknown). */
export function getTokenClockOffset(): number {
	const raw = Number(storageGet(TOKEN_CLOCK_KEY));
	return Number.isFinite(raw) ? raw : 0;
}

export function hasToken(): boolean {
	return !!getToken();
}

/**
 * End the signed-in session when a refused response says it is over: a 401,
 * or a 403 coded `token_tenant_mismatch` (a token for another workspace than
 * this page's — `api/sessionRejection.ts`). Clears the token and sends the user
 * to this host's `/login`, with the reason in the URL for the second — whose
 * token is also revoked on the server first, best-effort, since it is still
 * live in its own workspace (`revokeRejectedSession`). Returns
 * whether it did. Every client of the backend calls this on a refused response
 * — `request()`, the blob downloads, the SSE stream and `api/expenses.ts`'s
 * hand-rolled submit — so none of them can leave a dead session behind a
 * screen where every call fails.
 *
 * Being the one hook every client calls on a refusal, it also hands the
 * Terms / Privacy gate's 403 `legal_acceptance_required` to the auth store
 * (`api/acceptanceRefusal.ts`, decisions §505), which puts the accept step up;
 * that refusal does not end the session.
 */
export function endSessionIfRejected(status: number, detail: unknown): boolean {
	const code = apiErrorCode(detail).code;
	employeeAcceptanceRefusal.notice(status, code);
	const rejection = sessionRejection(status, code);
	if (!rejection) return false;
	// A token for another workspace is still live there — revoke it on the
	// server too, best-effort, before forgetting it here.
	revokeRejectedSession(rejection, getToken(), getApiBase(), (url, init) => fetch(url, init));
	clearToken();
	// `next` brings the user back to the page they were on once they sign in
	// again (`#lib/utils/postLoginRedirect.ts` validates it on both ends).
	bounceToLogin(loginPathFor(rejection, window.location.pathname + window.location.search));
	return true;
}

/** The bounce to `/login` in flight, if any: one per ended session. */
let bounce: Promise<void> | null = null;

/**
 * Take the user to `path` (a `/login` URL) once the session has ended — a
 * client-side navigation, not a document load (decisions §783).
 *
 * The refusal that ends a session arrives on a background call: a poll, a
 * page's own load, the session keeper's renewal. A document load fired from
 * there (`window.location.href = …`, as this was) cancels whatever navigation
 * the browser already has in flight, so a page whose session went bad aborted
 * the very load it was in the middle of (`net::ERR_ABORTED`, PR #868). A
 * SvelteKit `goto` changes the route inside the running app, and so never
 * aborts a navigation it did not start. `replace`, because the page the
 * session died on is no place to come Back to: it would only bounce again.
 *
 * Once per ended session: every call still in flight on that page answers 401
 * too, and each would otherwise queue a navigation of its own. So nothing
 * starts while a bounce is in flight, and nothing starts once the page is
 * `/login` itself — a refusal landing after the bounce arrived has nowhere
 * further to send anyone (and would only nest `/login` in `next`). The steps
 * under `/login` still bounce: an SSO callback whose new token is refused
 * must reach the form. A later expiry, after the user signs in again,
 * bounces as the first did.
 *
 * Signing the account out of the app's state is the root layout's job once
 * `/login` is reached (`auth.forgetEndedSession`), not this function's: here
 * the session's page may still be on screen, and an unsaved-changes guard
 * (`stores/unsavedChanges.svelte.ts`) can hold this navigation so the reader
 * keeps their edits. A full reload used to reset every store as a side
 * effect; now the next sign-in in this document opens the app as a fresh
 * document instead (`auth.openApp`).
 *
 * `goto` is the SvelteKit router's, and it refuses (rejects) where there is no
 * started router to navigate with — a call made before the app has mounted, or
 * a route chunk a newer deploy has removed. Only then does this fall back to a
 * document load, `location.replace`: nothing of the app is running to abort,
 * and the user must still reach sign-in rather than sit on a dead session.
 */
function bounceToLogin(path: string): void {
	if (bounce || window.location.pathname === '/login') return;
	bounce = goto(path, { replace: true })
		.catch(() => window.location.replace(path))
		.finally(() => {
			bounce = null;
		});
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
	const token = getToken();
	const inHeaders = (init?.headers ?? {}) as Record<string, string>;
	const headers: Record<string, string> = {
		...( init?.body instanceof FormData ? {} : { 'Content-Type': 'application/json' }),
		...inHeaders,
	};
	if (token) {
		headers['Authorization'] = `Bearer ${token}`;
	}
	const tenant = getTenantSlug();
	if (tenant) {
		headers['X-Tenant-Slug'] = tenant;
	}
	// Multi-entity: scope to the selected subsidiary. Absent = consolidated.
	const entity = getSelectedEntityId();
	if (entity) {
		headers['X-Entity-ID'] = entity;
	}

	const res = await fetch(`${getApiBase()}${path}`, { ...init, headers });

	if (!res.ok) {
		const body = await res.json().catch(() => ({}));
		// Auto-redirect only fires when an existing session is over (expired,
		// or minted for another workspace). For anonymous requests (e.g.
		// /api/auth/login itself), a 401 means "wrong credentials" — let the
		// caller's catch handle it so forms can render error banners instead
		// of being torn down mid-render by a navigation.
		if (token) endSessionIfRejected(res.status, body.detail);
		throw await localizedApiError(
			body,
			res.status === 401 ? 'Unauthorized' : `API error ${res.status}`,
			res.status
		);
	}

	if (res.status === 204) return undefined as T;
	return res.json();
}

async function fetchBlob(path: string): Promise<string> {
	// For binary endpoints (image / PDF) that <img src> and <iframe src>
	// can't reach because they don't carry the Bearer token. Caller is
	// responsible for `URL.revokeObjectURL` on the returned URL.
	const blob = await downloadBlob(path);
	return URL.createObjectURL(blob);
}

/** Shared tail of every blob download: the session-ending clear-and-bounce
 *  `request()` performs (`endSessionIfRejected`), the backend's own `detail`
 *  when it sent one, then the body as a Blob. One owner so the GET and POST
 *  helpers can't drift on either. */
async function blobFromResponse(res: Response): Promise<Blob> {
	if (!res.ok) {
		const body = await res.json().catch(() => ({}));
		if (endSessionIfRejected(res.status, body.detail) && res.status === 401) {
			throw new ApiError('Unauthorized', 401);
		}
		throw await localizedApiError(body, `Failed to load file: ${res.status}`, res.status);
	}
	return res.blob();
}

async function downloadBlob(path: string): Promise<Blob> {
	return blobFromResponse(await fetch(`${getApiBase()}${path}`, { headers: authHeaders() }));
}

/**
 * POST a JSON body and read the response back as a `Blob` — the file-returning
 * counterpart of `api.post`, for endpoints that take a selection in the body
 * and answer with a document (`POST /api/invoices/bulk/export`).
 *
 * Exists because `downloadBlob` is GET-only, which pushed such callers into
 * hand-rolling `fetch` — and a hand-rolled request silently loses whatever the
 * shared client does for everyone else. `/invoices`' bulk export lost two
 * things that way: `X-Entity-ID` (so the export wasn't scoped to the
 * subsidiary the selection was made under) and the 401 clear-and-bounce (an
 * expired session produced a cryptic failure toast instead of a re-login).
 * Composed from the same `authHeaders()` as `request` / `downloadBlob` / the
 * SSE stream helper, so it cannot drift from them again.
 *
 * Always resolves a `Blob` — a JSON-returning export is a `Blob` of JSON.
 * Callers that want the parsed value (e.g. to re-serialize it pretty-printed
 * for the downloaded file) read `await blob.text()`; formatting a download is a
 * presentation decision and stays with the caller, not in the transport layer.
 */
async function downloadBlobPost(path: string, body: unknown): Promise<Blob> {
	return blobFromResponse(
		await fetch(`${getApiBase()}${path}`, {
			method: 'POST',
			headers: { 'Content-Type': 'application/json', ...authHeaders() },
			body: JSON.stringify(body)
		})
	);
}

/** Compose the auth + tenant + entity headers shared by `request`, the blob
 *  helpers, and the SSE stream helper. Single source of truth so the streaming
 *  path can't drift from the JSON path (EventSource can't set these headers,
 *  which is why streaming uses `fetch` + a body reader instead). */
function authHeaders(): Record<string, string> {
	const headers: Record<string, string> = {};
	const token = getToken();
	if (token) headers['Authorization'] = `Bearer ${token}`;
	const tenant = getTenantSlug();
	if (tenant) headers['X-Tenant-Slug'] = tenant;
	const entity = getSelectedEntityId();
	if (entity) headers['X-Entity-ID'] = entity;
	return headers;
}

// The budget refusal and its recogniser live in a pure module (vitest reaches
// it); re-exported so the chat pages keep importing from `#lib/api`.
export { AssistantBudgetError, assistantBudgetError };

/** The budget refusal an error from either chat path carries, or `null`: the
 *  stream throws `AssistantBudgetError` itself, while the non-streaming
 *  fallback goes through `request()` and so arrives as an `ApiError` whose raw
 *  `detail` holds the budget. Branches on the structure, never the message
 *  (which is localized). */
export function budgetErrorOf(err: unknown): AssistantBudgetError | null {
	if (err instanceof AssistantBudgetError) return err;
	if (err instanceof ApiError && err.status === 429) return assistantBudgetError(err.detail);
	return null;
}

export interface StreamCallbacks {
	onTool?: (frame: { tool: string; args: Record<string, unknown>; result: Record<string, unknown> | null; error: string | null }) => void;
	onDelta?: (text: string) => void;
	onDone?: (payload: { conversation_id: string; answer: string; tool_invocations: unknown[]; usage: { input_tokens: number; output_tokens: number } }) => void;
	onError?: (frame: { code?: string; detail?: string; [k: string]: unknown }) => void;
}

/**
 * Stream a turn from `POST /api/assistant/chat/stream` (`text/event-stream`).
 *
 * Uses `fetch` + a `ReadableStream` reader (NOT `EventSource`, which can't set
 * the Authorization / tenant / entity headers). Parses SSE frames
 * (`event: <name>\ndata: <json>\n\n`) and dispatches to the callbacks.
 *
 * Throws `AssistantBudgetError` on a pre-stream HTTP 429 whose body carries
 * the AI budget, an `ApiError` (localized, `code` set) on any other 429 — the
 * shared limiter's `rate_limited` — and a plain `Error` on any other non-OK
 * status / network failure / missing-body. Only the plain `Error` means the
 * stream is unavailable; the caller falls back to the non-streaming `/chat`
 * endpoint for that one, not for a refusal `/chat` would repeat.
 * Resolves once the stream ends (after a `done` or `error` frame).
 */
export async function streamAssistantChat(
	body: { message: string; conversation_id?: string },
	cb: StreamCallbacks,
	signal?: AbortSignal
): Promise<void> {
	return streamChatTurn('/api/assistant/chat/stream', body, cb, signal);
}

/**
 * Stream a turn from the AI Cash-Flow Copilot (`POST /api/cash-flow/copilot/stream`).
 *
 * The copilot rides the SAME orchestrator + SSE contract as the assistant
 * (`tool`/`delta`/`done`/`error` frames), so it reuses the exact SSE parser and
 * header logic below — only the endpoint path differs. Throws exactly what
 * `streamAssistantChat` throws (budget 429, other 429 as `ApiError`, plain
 * `Error`) — the `/cash-flow` page falls back to the non-streaming `/copilot`
 * on the plain `Error` only.
 */
export async function streamCashFlowCopilot(
	body: { message: string; conversation_id?: string },
	cb: StreamCallbacks,
	signal?: AbortSignal,
	// `consolidated` runs the turn across every entity instead of the one
	// selected in the sidebar — a treasury question is usually a group
	// question. It rides the URL (not the body) because the backend reads it as
	// a query flag on both copilot routes.
	opts?: { consolidated?: boolean }
): Promise<void> {
	const path = opts?.consolidated
		? '/api/cash-flow/copilot/stream?consolidated=true'
		: '/api/cash-flow/copilot/stream';
	return streamChatTurn(path, body, cb, signal);
}

/** Shared SSE streaming client for the assistant + cash-flow copilot turns —
 *  one parser, one header path, so the two surfaces can't drift. */
async function streamChatTurn(
	path: string,
	body: { message: string; conversation_id?: string },
	cb: StreamCallbacks,
	signal?: AbortSignal
): Promise<void> {
	const headers: Record<string, string> = { 'Content-Type': 'application/json', ...authHeaders() };
	const res = await fetch(`${getApiBase()}${path}`, {
		method: 'POST',
		headers,
		body: JSON.stringify(body),
		signal
	});

	if (res.status === 401) {
		endSessionIfRejected(res.status, undefined);
		throw new Error('Unauthorized');
	}
	if (res.status === 403) {
		// A token for another workspace ends the session here too; any other
		// 403 falls through to the plain stream error below.
		const j = (await res.json().catch(() => ({}))) as { detail?: unknown };
		if (endSessionIfRejected(res.status, j.detail)) throw new Error('Unauthorized');
	}
	if (res.status === 429) {
		// Two different refusals share this status: the AI token budget (a
		// detail carrying `budget`) and the shared rate limiter's coded
		// `rate_limited`. Only the first is a budget error; the second goes
		// through `apiErrorFromBody` so it is localized like every other
		// coded refusal (`api/codedRefusals.ts`).
		const j = (await res.json().catch(() => ({}))) as { detail?: unknown };
		throw assistantBudgetError(j.detail) ?? (await localizedApiError(j, m('assistant.error.generic'), 429));
	}
	if (!res.ok || !res.body) {
		throw new Error(`Stream error ${res.status}`);
	}

	const reader = res.body.getReader();
	const decoder = new TextDecoder();
	let buffer = '';

	const dispatch = (raw: string) => {
		// One SSE event block: lines of `event:` / `data:`. Multiple `data:`
		// lines concatenate with a newline (SSE spec); we expect single-line
		// JSON but handle the multi-line case defensively.
		let event = 'message';
		const dataLines: string[] = [];
		for (const line of raw.split('\n')) {
			if (line.startsWith('event:')) event = line.slice(6).trim();
			else if (line.startsWith('data:')) dataLines.push(line.slice(5).replace(/^ /, ''));
		}
		if (dataLines.length === 0) return;
		let parsed: Record<string, unknown>;
		try {
			parsed = JSON.parse(dataLines.join('\n'));
		} catch {
			return; // ignore unparseable frame (e.g. a stray keep-alive comment)
		}
		switch (event) {
			case 'tool':
				cb.onTool?.(parsed as Parameters<NonNullable<StreamCallbacks['onTool']>>[0]);
				break;
			case 'delta':
				cb.onDelta?.(String(parsed.text ?? ''));
				break;
			case 'done':
				cb.onDone?.(parsed as Parameters<NonNullable<StreamCallbacks['onDone']>>[0]);
				break;
			case 'error':
				cb.onError?.(parsed);
				break;
		}
	};

	for (;;) {
		const { done, value } = await reader.read();
		if (done) break;
		buffer += decoder.decode(value, { stream: true });
		// SSE frames are separated by a blank line. Process every complete
		// frame in the buffer; keep the trailing partial for the next read.
		let sep: number;
		while ((sep = buffer.indexOf('\n\n')) !== -1) {
			const frame = buffer.slice(0, sep);
			buffer = buffer.slice(sep + 2);
			if (frame.trim()) dispatch(frame);
		}
	}
	// Flush any trailing frame not terminated by a blank line.
	if (buffer.trim()) dispatch(buffer);
}

export const api = {
	// `init.credentials`: send and accept cookies on the API host. Every other
	// request is bearer-only, so this stays opt-in per call.
	get: <T>(path: string, init?: Pick<RequestInit, 'credentials'>) => request<T>(path, init),
	// `headers` is for the few writes that carry a per-request header of their
	// own — today the `Idempotency-Key` on recording a goods receipt.
	post: <T>(
		path: string,
		body: unknown,
		headers?: Record<string, string>,
		init?: Pick<RequestInit, 'credentials'>
	) =>
		request<T>(path, {
			method: 'POST',
			body: JSON.stringify(body),
			...(headers ? { headers } : {}),
			...init
		}),
	patch: <T>(path: string, body: unknown) => request<T>(path, { method: 'PATCH', body: JSON.stringify(body) }),
	put: <T>(path: string, body: unknown) => request<T>(path, { method: 'PUT', body: JSON.stringify(body) }),
	// `body` is optional — most DELETEs don't carry one, but a few need
	// credentials in the body rather than the URL (e.g. the passkey-delete
	// step-up password, which must never land in a query string / access log).
	delete: <T = void>(path: string, body?: unknown, init?: Pick<RequestInit, 'credentials'>) =>
		request<T>(path, {
			method: 'DELETE',
			...(body === undefined ? {} : { body: JSON.stringify(body) }),
			...init
		}),
	upload: <T>(
		path: string,
		file: File,
		fields?: Record<string, string | string[] | undefined>,
		method: 'POST' | 'PUT' = 'POST'
	) => {
		const tooLarge = oversizeUploadRefusal(file);
		if (tooLarge) return Promise.reject(tooLarge);
		const form = new FormData();
		form.append('file', file);
		// Optional extra multipart form fields (e.g. chat attachment body /
		// mention ids). Arrays repeat the key so FastAPI binds them to a
		// `list[str]` Form param; undefined / empty values are skipped.
		if (fields) {
			for (const [key, value] of Object.entries(fields)) {
				if (value === undefined) continue;
				if (Array.isArray(value)) {
					for (const v of value) form.append(key, v);
				} else {
					form.append(key, value);
				}
			}
		}
		return request<T>(path, {
			method,
			body: form,
			headers: {},  // let browser set Content-Type with boundary
		});
	},
	fetchBlob,
	downloadBlob,
	downloadBlobPost,
};
