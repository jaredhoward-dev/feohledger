import { describe, expect, it } from 'vitest';
import {
	composeThresholds,
	enrichmentForSave,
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

describe('billing-drift thresholds (decisions §797)', () => {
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

	it('sends the rest of the stored block back and stores only what differs from a default', () => {
		const stored = { price_tolerance_pct: 20, provider: 'mock', charge_match_similarity: 0.9 };
		expect(
			enrichmentForSave(
				stored,
				{ new_charge_min_prior_invoices: 3, charge_match_similarity: 0.85, fee_increase_tolerance_pct: 8 },
				SPECS
			)
		).toEqual({ price_tolerance_pct: 20, provider: 'mock', fee_increase_tolerance_pct: 8 });
		// a cleared field drops its override
		expect(
			enrichmentForSave(
				{ new_charge_min_prior_invoices: 6 },
				{ new_charge_min_prior_invoices: null, charge_match_similarity: 0.85, fee_increase_tolerance_pct: 5 },
				SPECS
			)
		).toEqual({});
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
