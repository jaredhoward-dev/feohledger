/**
 * The vendor billing-drift thresholds (`settings.enrichment`, decisions §798):
 * how many earlier invoices a vendor needs before a line reads as a new
 * charge, how close two descriptions must be to count as the same charge, and
 * how far a fee may rise before it warns. A count, a ratio and a percent —
 * none is an amount, so none carries a currency.
 *
 * The defaults and ranges come from the server
 * (`GET /api/organization/billing-drift-thresholds/defaults`), never from
 * here, so the panel cannot show a default the warning engine does not use.
 * A value equal to its default is not stored: a later change to a default
 * reaches every tenant that kept it.
 *
 * They have their own audited writer, `PATCH /api/organization/billing-drift-thresholds`
 * (decisions §804), which merges only these three keys into the block under
 * the organization row lock. The generic `PATCH /api/organization` carries
 * them and refuses a change, so the panel never sends `enrichment` there.
 */
import { getActiveFormatLocale } from '#lib/i18n/formatLocale.ts';

export const BILLING_DRIFT_THRESHOLD_KEYS = [
	'new_charge_min_prior_invoices',
	'charge_match_similarity',
	'fee_increase_tolerance_pct'
] as const;

export type BillingDriftThresholdKey = (typeof BILLING_DRIFT_THRESHOLD_KEYS)[number];

export interface BillingDriftThresholdSpec {
	default: number;
	min: number;
	/** `false` when `min` itself is refused (the match ratio must be above 0). */
	min_inclusive: boolean;
	max: number;
}

export type BillingDriftThresholdSpecs = Record<BillingDriftThresholdKey, BillingDriftThresholdSpec>;

/** The field values as typed; `null` is a cleared field (the default applies). */
export type BillingDriftThresholds = Record<BillingDriftThresholdKey, number | null>;

export type BillingDriftThresholdErrors = Partial<Record<BillingDriftThresholdKey, string>>;

/** The refusal code the thresholds' writer answers an out-of-range one with. */
export const BILLING_DRIFT_THRESHOLD_INVALID = 'billing_drift_threshold_invalid';

const INTEGER_KEYS: ReadonlySet<BillingDriftThresholdKey> = new Set([
	'new_charge_min_prior_invoices'
]);

export function isBillingDriftThresholdKey(key: unknown): key is BillingDriftThresholdKey {
	return (BILLING_DRIFT_THRESHOLD_KEYS as readonly unknown[]).includes(key);
}

function asNumber(raw: unknown): number | null {
	if (typeof raw === 'number') return Number.isFinite(raw) ? raw : null;
	if (typeof raw === 'string' && raw.trim() !== '') {
		const n = Number(raw);
		return Number.isFinite(n) ? n : null;
	}
	return null;
}

/** Whether `value` is one the server accepts for `key` (same rule as
 *  `billing_drift.BILLING_DRIFT_THRESHOLD_BOUNDS`). `null` (cleared) is valid. */
export function thresholdInRange(
	key: BillingDriftThresholdKey,
	value: number | null,
	spec: BillingDriftThresholdSpec
): boolean {
	if (value === null) return true;
	if (!Number.isFinite(value)) return false;
	if (INTEGER_KEYS.has(key) && !Number.isInteger(value)) return false;
	if (value > spec.max) return false;
	return spec.min_inclusive ? value >= spec.min : value > spec.min;
}

/**
 * The form: each stored override the engine reads, else the default.
 *
 * The engine reads stored values more leniently than a save accepts them
 * (`billing_drift.billing_drift_settings`, decisions §798): a count of 150 or
 * a tolerance of 2000% saved before the range check still applies. Such a
 * value is shown as stored, not replaced by the default, so the form says
 * what the engine does; the save then asks for an in-range one.
 */
export function composeThresholds(
	specs: BillingDriftThresholdSpecs,
	storedEnrichment: unknown
): BillingDriftThresholds {
	const stored =
		storedEnrichment && typeof storedEnrichment === 'object'
			? (storedEnrichment as Record<string, unknown>)
			: {};
	const out = {} as BillingDriftThresholds;
	for (const key of BILLING_DRIFT_THRESHOLD_KEYS) {
		const n = asNumber(stored[key]);
		out[key] = n !== null && engineReads(key, n) ? n : specs[key].default;
	}
	return out;
}

/** Whether the engine's reader keeps a stored `value` (not the save's range). */
function engineReads(key: BillingDriftThresholdKey, value: number): boolean {
	if (key === 'charge_match_similarity') return value > 0 && value <= 1;
	return value >= 0;
}

/**
 * The out-of-range fields, before a save is sent. With `only`, just those
 * keys: the save checks the fields it sends, so a stored value from before
 * the range existed, left untouched, does not block saving the rules.
 */
export function thresholdProblems(
	values: BillingDriftThresholds,
	specs: BillingDriftThresholdSpecs,
	only?: Iterable<string>
): BillingDriftThresholdKey[] {
	const keys = only ? new Set(only) : null;
	return BILLING_DRIFT_THRESHOLD_KEYS.filter(
		(key) =>
			(!keys || keys.has(key)) && !thresholdInRange(key, asNumber(values[key]), specs[key])
	);
}

/** The partial body of `PATCH /api/organization/billing-drift-thresholds`. */
export type BillingDriftThresholdChanges = Partial<BillingDriftThresholds>;

/** A field as it would be stored: `null` when cleared or equal to its default. */
function storedForm(key: BillingDriftThresholdKey, raw: unknown, specs: BillingDriftThresholdSpecs) {
	const n = asNumber(raw);
	return n !== null && n !== specs[key].default ? n : null;
}

/**
 * The body of `PATCH /api/organization/billing-drift-thresholds`: only the
 * keys whose stored form differs from what the form was loaded with, `null`
 * where the field is cleared or equal to its default (no override is stored,
 * so a later change to a default reaches this tenant). `null` when nothing
 * changed. A key the admin did not touch is never sent, so a value another
 * admin saved after this page loaded is not written back over (decisions §804).
 */
export function thresholdsForSave(
	values: BillingDriftThresholds,
	specs: BillingDriftThresholdSpecs,
	loaded: BillingDriftThresholds
): BillingDriftThresholdChanges | null {
	const out: BillingDriftThresholdChanges = {};
	for (const key of BILLING_DRIFT_THRESHOLD_KEYS) {
		const now = storedForm(key, values[key], specs);
		if (now !== storedForm(key, loaded[key], specs)) out[key] = now;
	}
	return Object.keys(out).length ? out : null;
}

/**
 * The page's copy of `settings.enrichment` after the thresholds' writer
 * answered: its other keys as they were, the three thresholds as the writer
 * reports them stored (`null` = no override, so the key is dropped). Keeps a
 * later re-compose of the form from showing pre-save values when the rules
 * save after it failed and no fresh organization read replaced the copy.
 */
export function enrichmentWithStoredThresholds(
	storedEnrichment: unknown,
	stored: Partial<Record<BillingDriftThresholdKey, unknown>>
): Record<string, unknown> {
	const out: Record<string, unknown> =
		storedEnrichment && typeof storedEnrichment === 'object'
			? { ...(storedEnrichment as Record<string, unknown>) }
			: {};
	for (const key of BILLING_DRIFT_THRESHOLD_KEYS) {
		delete out[key];
		const value = stored[key];
		if (value !== null && value !== undefined) out[key] = value;
	}
	return out;
}

/**
 * The thresholds were saved but the rules after them were not: the caller
 * says which half landed instead of a bare "save failed". `cause` is the
 * rules save's own error.
 */
export class FraudRulesNotSavedError extends Error {
	readonly cause: unknown;
	constructor(cause: unknown) {
		super('The billing-drift thresholds were saved; the fraud rules were not.');
		this.name = 'FraudRulesNotSavedError';
		this.cause = cause;
	}
}

/**
 * The Fraud Detection save: two writers, one after the other (decisions §804).
 *
 * The changed thresholds go first, through their own audited writer. The panel has
 * already range-checked them with the server's rule, so the one refusal a user
 * can cause there is rare, and when it happens nothing at all is saved: the
 * field is marked and the rules are untouched. The rules follow through the
 * generic PATCH; if that fails, the thresholds stay saved (they are a complete,
 * audited change on their own) and a `FraudRulesNotSavedError` says so. With
 * no `thresholds` (none changed, or the group did not load) only the rules
 * are sent.
 */
export async function saveFraudDetection<T>(
	io: {
		saveThresholds: (body: BillingDriftThresholdChanges) => Promise<unknown>;
		patchRules: () => Promise<T>;
	},
	thresholds: BillingDriftThresholdChanges | null
): Promise<T> {
	if (thresholds === null) return io.patchRules();
	await io.saveThresholds(thresholds);
	try {
		return await io.patchRules();
	} catch (err) {
		throw new FraudRulesNotSavedError(err);
	}
}

/** A threshold or default for display, in the in-app locale's digits ("0,85" in German). */
export function formatThreshold(value: number): string {
	try {
		return new Intl.NumberFormat(getActiveFormatLocale(), { maximumFractionDigits: 2 }).format(value);
	} catch {
		return new Intl.NumberFormat(undefined, { maximumFractionDigits: 2 }).format(value);
	}
}
