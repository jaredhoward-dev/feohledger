/**
 * Why an invoice's extraction failed, in the reader's language.
 *
 * The backend records each failure on an audit row (`invoice.extraction_failed`,
 * or `invoice.extraction_failed_fallback` / `invoice.extraction_reaped`) with
 * `details.reason_code`: one of a closed set of PII-free codes
 * (`backend/app/services/extraction_adapters/base.py` `INVOICE_REASON_*`). The
 * row's `details.error` is the provider's raw text — it can quote the document,
 * so it is never shown here (decisions §358). A row without a code (written
 * before codes existed) or with one this client does not know reads as
 * `unknown`, never as raw text.
 *
 * The messages live in the lazy `audit` slice (`audit.extractionReason.*`),
 * which the invoice modal loads for its Activity labels: a reader awaits
 * `ensureSlices('audit')` before rendering one.
 */
import type { MessageKey } from '#lib/i18n/messages.ts';
import type { AuditEntry } from '#lib/types/audit.ts';

/** Every audit action that records an extraction ending in `failed`. */
export const EXTRACTION_FAILURE_ACTIONS: ReadonlySet<string> = new Set([
	'invoice.extraction_failed',
	'invoice.extraction_failed_fallback',
	'invoice.extraction_reaped'
]);

/** Code → message. Mirrors the backend's `INVOICE_FAILURE_REASONS`. */
const REASON_KEYS = {
	empty_file: 'audit.extractionReason.emptyFile',
	file_missing: 'audit.extractionReason.fileMissing',
	file_too_large: 'audit.extractionReason.fileTooLarge',
	unreadable_file: 'audit.extractionReason.unreadableFile',
	not_an_invoice: 'audit.extractionReason.notAnInvoice',
	ai_unavailable: 'audit.extractionReason.aiUnavailable',
	timed_out: 'audit.extractionReason.timedOut',
	ai_unusable_answer: 'audit.extractionReason.aiUnusableAnswer',
	ai_not_configured: 'audit.extractionReason.aiNotConfigured',
	unknown: 'audit.extractionReason.unknown'
} as const satisfies Record<string, MessageKey>;

export type ExtractionFailureReason = keyof typeof REASON_KEYS;

export const EXTRACTION_FAILURE_REASONS = Object.keys(REASON_KEYS) as ExtractionFailureReason[];

export function isExtractionFailure(entry: Pick<AuditEntry, 'action'>): boolean {
	return EXTRACTION_FAILURE_ACTIONS.has(entry.action);
}

/** The message key for a failure row's reason; `unknown` when it has none we know. */
export function extractionFailureReasonKey(entry: Pick<AuditEntry, 'details'>): MessageKey {
	const code = entry.details?.reason_code;
	return typeof code === 'string' && Object.hasOwn(REASON_KEYS, code)
		? REASON_KEYS[code as ExtractionFailureReason]
		: REASON_KEYS.unknown;
}

/** The most recent extraction-failure row, or null. Order-independent. */
export function latestExtractionFailure<T extends Pick<AuditEntry, 'action' | 'created_at'>>(
	entries: readonly T[]
): T | null {
	let latest: T | null = null;
	for (const e of entries) {
		if (!isExtractionFailure(e)) continue;
		if (!latest || Date.parse(e.created_at) > Date.parse(latest.created_at)) latest = e;
	}
	return latest;
}
