import { describe, expect, it } from 'vitest';
import {
	composeThresholds,
	FraudRulesNotSavedError,
	enrichmentWithStoredThresholds,
	saveFraudDetection,
	thresholdsForSave,
	isBillingDriftThresholdKey,
	thresholdProblems,
	type BillingDriftThresholdSpecs
} from './billingDriftThresholds.ts';

const PY = import.meta.glob('../../../../../backend/app/services/billing_drift.py', {
	query: '?raw',
	import: 'default',
	eager: true
}) as Record<string, string>;

const SPECS: BillingDriftThresholdSpecs = {
	new_charge_min_prior_invoices: { default: 3, min: 0, min_inclusive: true, max: 100 },
	charge_match_similarity: { default: 0.85, min: 0, min_inclusive: false, max: 1 },
	fee_increase_tolerance_pct: { default: 5, min: 0, min_inclusive: true, max: 1000 }
};

describe('billing-drift thresholds (decisions §798)', () => {
	it('composes the stored overrides over the defaults, and a bad stored value reads as its default', () => {
		expect(composeThresholds(SPECS, undefined)).toEqual({
			new_charge_min_prior_invoices: 3,
			charge_match_similarity: 0.85,
			fee_increase_tolerance_pct: 5
		});
		expect(
			composeThresholds(SPECS, {
				new_charge_min_prior_invoices: '6',
				charge_match_similarity: 1.5, // the engine ignores it, so the form does too
				fee_increase_tolerance_pct: 0
			})
		).toEqual({
			new_charge_min_prior_invoices: 6,
			charge_match_similarity: 0.85,
			fee_increase_tolerance_pct: 0
		});
	});

	it('shows a stored value the engine still reads even when a save would refuse it', () => {
		const values = composeThresholds(SPECS, {
			new_charge_min_prior_invoices: 150,
			fee_increase_tolerance_pct: 2000
		});
		expect(values.new_charge_min_prior_invoices).toBe(150);
		expect(values.fee_increase_tolerance_pct).toBe(2000);
		expect(thresholdProblems(values, SPECS)).toEqual([
			'new_charge_min_prior_invoices',
			'fee_increase_tolerance_pct'
		]);
	});

	it('flags exactly the values the server refuses', () => {
		expect(
			thresholdProblems(
				{ new_charge_min_prior_invoices: 2.5, charge_match_similarity: 0, fee_increase_tolerance_pct: 1001 },
				SPECS
			)
		).toEqual(['new_charge_min_prior_invoices', 'charge_match_similarity', 'fee_increase_tolerance_pct']);
		expect(
			thresholdProblems(
				{ new_charge_min_prior_invoices: 0, charge_match_similarity: 1, fee_increase_tolerance_pct: null },
				SPECS
			)
		).toEqual([]);
	});

	it('sends only the keys the admin changed, null where cleared or equal to its default', () => {
		const loaded = {
			new_charge_min_prior_invoices: 6,
			charge_match_similarity: 0.85,
			fee_increase_tolerance_pct: 7.5
		};
		// Untouched: nothing to send, so a value another admin saved since
		// this page loaded is never written back over (§804).
		expect(thresholdsForSave({ ...loaded }, SPECS, loaded)).toBeNull();
		expect(
			thresholdsForSave(
				{ new_charge_min_prior_invoices: 3, charge_match_similarity: 0.85, fee_increase_tolerance_pct: 8 },
				SPECS,
				loaded
			)
		).toEqual({ new_charge_min_prior_invoices: null, fee_increase_tolerance_pct: 8 });
		expect(
			thresholdsForSave({ ...loaded, charge_match_similarity: 0.9, new_charge_min_prior_invoices: null }, SPECS, loaded)
		).toEqual({ charge_match_similarity: 0.9, new_charge_min_prior_invoices: null });
	});

	it('checks only the fields being sent when asked to', () => {
		// A stored count of 150 predates the range; untouched, it does not block.
		const values = { new_charge_min_prior_invoices: 150, charge_match_similarity: 1.5, fee_increase_tolerance_pct: 5 };
		expect(thresholdProblems(values, SPECS, ['charge_match_similarity'])).toEqual([
			'charge_match_similarity'
		]);
		expect(thresholdProblems(values, SPECS, [])).toEqual([]);
	});

	it('knows the same keys the warning engine reads', () => {
		const py = Object.values(PY)[0];
		expect(py, 'billing_drift.py not found through import.meta.glob').toBeDefined();
		const block = /BILLING_DRIFT_THRESHOLD_BOUNDS[^=]*=\s*\{([\s\S]*?)\n\}/.exec(py!);
		expect(block, 'BILLING_DRIFT_THRESHOLD_BOUNDS not found — did it move?').not.toBeNull();
		const keys = [...block![1].matchAll(/"(\w+)":/g)].map((x) => x[1]);
		expect(keys).toEqual([
			'new_charge_min_prior_invoices',
			'charge_match_similarity',
			'fee_increase_tolerance_pct'
		]);
		expect(keys.every(isBillingDriftThresholdKey)).toBe(true);
	});
});

describe('the Fraud Detection save (decisions §804)', () => {
	const THRESHOLDS = { new_charge_min_prior_invoices: 6, fee_increase_tolerance_pct: null };

	function recorder(opts: { putFails?: unknown; patchFails?: unknown } = {}) {
		const calls: string[] = [];
		const io = {
			saveThresholds: async (body: unknown) => {
				calls.push(`put ${JSON.stringify(body)}`);
				if (opts.putFails) throw opts.putFails;
			},
			patchRules: async () => {
				calls.push('patch');
				if (opts.patchFails) throw opts.patchFails;
				return 'org';
			}
		};
		return { calls, io };
	}

	it('writes the thresholds through their own writer first, then the rules', async () => {
		const { calls, io } = recorder();
		await expect(saveFraudDetection(io, THRESHOLDS)).resolves.toBe('org');
		expect(calls).toEqual([`put ${JSON.stringify(THRESHOLDS)}`, 'patch']);
	});

	it('saves nothing else when the thresholds are refused', async () => {
		const refused = new Error('billing_drift_threshold_invalid');
		const { calls, io } = recorder({ putFails: refused });
		await expect(saveFraudDetection(io, THRESHOLDS)).rejects.toBe(refused);
		expect(calls).toEqual([`put ${JSON.stringify(THRESHOLDS)}`]);
	});

	it('says the thresholds landed when the rules save fails after them', async () => {
		const cause = new Error('rules refused');
		const { io } = recorder({ patchFails: cause });
		const err = await saveFraudDetection(io, THRESHOLDS).catch((e: unknown) => e);
		expect(err).toBeInstanceOf(FraudRulesNotSavedError);
		expect((err as FraudRulesNotSavedError).cause).toBe(cause);
	});

	it('sends only the rules when no threshold changed or the group did not load', async () => {
		const { calls, io } = recorder();
		await saveFraudDetection(io, null);
		expect(calls).toEqual(['patch']);
	});
});

describe("the page's enrichment copy after the thresholds' writer answers (§804)", () => {
	it('takes the stored thresholds from the answer and keeps every other key', () => {
		const before = {
			provider: 'mock',
			price_tolerance_pct: 20,
			new_charge_min_prior_invoices: 3,
			fee_increase_tolerance_pct: 7.5
		};
		const after = enrichmentWithStoredThresholds(before, {
			new_charge_min_prior_invoices: 6,
			charge_match_similarity: 0.9,
			fee_increase_tolerance_pct: null
		});
		expect(after).toEqual({
			provider: 'mock',
			price_tolerance_pct: 20,
			new_charge_min_prior_invoices: 6,
			charge_match_similarity: 0.9
		});
		expect(before.fee_increase_tolerance_pct).toBe(7.5); // not mutated
		// Re-composing from the refreshed copy shows what was saved, not the load.
		expect(composeThresholds(SPECS, after)).toEqual({
			new_charge_min_prior_invoices: 6,
			charge_match_similarity: 0.9,
			fee_increase_tolerance_pct: 5
		});
	});

	it('starts from an empty block when none was stored', () => {
		expect(enrichmentWithStoredThresholds(undefined, { charge_match_similarity: 0.7 })).toEqual({
			charge_match_similarity: 0.7
		});
	});

	it('has the refreshed copy in place before a failing rules save is reported', async () => {
		let copy: Record<string, unknown> = { fee_increase_tolerance_pct: 7.5 };
		const err = await saveFraudDetection(
			{
				saveThresholds: async () => {
					copy = enrichmentWithStoredThresholds(copy, {
						new_charge_min_prior_invoices: null,
						charge_match_similarity: null,
						fee_increase_tolerance_pct: 9
					});
				},
				patchRules: async () => {
					throw new Error('rules refused');
				}
			},
			{ fee_increase_tolerance_pct: 9 }
		).catch((e: unknown) => e);
		expect(err).toBeInstanceOf(FraudRulesNotSavedError);
		expect(copy).toEqual({ fee_increase_tolerance_pct: 9 });
	});
});
