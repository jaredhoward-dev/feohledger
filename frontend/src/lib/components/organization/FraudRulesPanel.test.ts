import { render } from 'svelte/server';
import { stripMarkupComments } from '#lib/testing/markupComments.ts';
import { beforeAll, describe, expect, it, vi } from 'vitest';

// The i18n store reads `$app/env`, which has no module outside SvelteKit;
// rendered on the server path, `m()` answers from the English catalogue.
vi.mock('$app/env', () => ({ browser: false }));

import { ensureSlices } from '#lib/i18n/store.svelte.ts';
import FraudRulesPanel from './FraudRulesPanel.svelte';
import type { FraudRules } from './panelState.ts';
import type {
	BillingDriftThresholdErrors,
	BillingDriftThresholds,
	BillingDriftThresholdSpecs
} from './billingDriftThresholds.ts';

/**
 * Organization → Fraud detection carries the vendor billing-drift switches
 * (issue #803, decisions §686) beside the older rules. They were settable only
 * through `PATCH /api/organization` before; the panel round-trips them because
 * its form is the defaults with the org's overrides spread over them.
 */

const BILLING_DRIFT_KEYS = [
	'new_charge_line_enabled',
	'fee_increase_enabled',
	'late_fee_on_time_enabled',
	'late_fee_grace_days',
	'charge_not_in_contract_enabled'
] as const;

const PY = import.meta.glob('../../../../../backend/app/services/invoice_warnings.py', {
	query: '?raw',
	import: 'default',
	eager: true
}) as Record<string, string>;

function rules(overrides: Partial<FraudRules> = {}): FraudRules {
	return {
		round_amount_enabled: true,
		future_date_enabled: true,
		bank_change_enabled: true,
		stat_anomaly_enabled: true,
		rush_payment_enabled: true,
		new_vendor_large_enabled: true,
		personal_email_enabled: true,
		llm_anomaly_enabled: false,
		round_amount_min: '1000',
		rush_payment_max_days: 3,
		new_vendor_max_age_days: 30,
		new_vendor_large_amount: '10000',
		stat_anomaly_sigma: 2,
		stat_anomaly_min_history: 3,
		personal_email_domains: ['gmail.com'],
		new_charge_line_enabled: true,
		fee_increase_enabled: true,
		late_fee_on_time_enabled: true,
		late_fee_grace_days: 0,
		charge_not_in_contract_enabled: true,
		...overrides
	};
}

/** The server render with Svelte's hydration comments and scoping classes
 *  stripped, so the assertions read the markup as written. */
function html(
	r: FraudRules,
	drift: {
		thresholds?: BillingDriftThresholds | null;
		thresholdSpecs?: BillingDriftThresholdSpecs | null;
		thresholdErrors?: BillingDriftThresholdErrors;
	} = {}
): string {
	return normalize(render(FraudRulesPanel, {
		props: {
			rules: r,
			personalEmailDomainsText: r.personal_email_domains.join('\n'),
			...drift,
			readOnly: false,
			saving: false,
			onsave: () => {},
			onreset: () => {}
		}
	}).body);
}

function normalize(body: string): string {
	return stripMarkupComments(body)
		.replace(/\s+class="svelte-[\w-]+"/g, '')
		.replace(/ svelte-[\w-]+/g, '');
}

/** The `<label class="switch-row">` whose `<strong>` names `title`. */
function switchRow(body: string, title: string): string {
	const rows = body.match(/<label class="switch-row[^"]*"[^>]*>[\s\S]*?<\/label>/g) ?? [];
	const row = rows.find((r) => r.includes(`<strong>${title}</strong>`));
	expect(row, `no switch row titled ${title}`).toBeDefined();
	return row!;
}

function isChecked(row: string): boolean {
	return /<input[^>]*type="checkbox"[^>]*\schecked/.test(row);
}

describe('FraudRulesPanel — vendor billing drift', () => {
	// The panel's words live in the settings slice, which a route loads first.
	beforeAll(() => ensureSlices('settings'));

	it('renders the group heading and its warning-only explanation', () => {
		const body = html(rules());
		expect(body).toContain('data-testid="fraud-billing-drift"');
		expect(body).toContain('Vendor billing drift');
		expect(body).toContain('never a hold');
	});

	it.each([
		['New charge line', 'new_charge_line_enabled'],
		['Fee increase', 'fee_increase_enabled'],
		['Late fee after an on-time payment', 'late_fee_on_time_enabled'],
		['Charge not in the contract', 'charge_not_in_contract_enabled']
	] as const)('the %s switch reflects %s', (title, key) => {
		expect(isChecked(switchRow(html(rules({ [key]: true })), title))).toBe(true);
		expect(isChecked(switchRow(html(rules({ [key]: false })), title))).toBe(false);
	});

	it('shows the grace days and disables them while the late-fee check is off', () => {
		const grace = (body: string) => {
			const field = body.match(
				/<label[^>]*>\s*<span>Grace days after the due date<\/span>\s*<input[^>]*>/
			);
			expect(field, 'no grace-days field').not.toBeNull();
			return field![0];
		};
		const on = grace(html(rules({ late_fee_grace_days: 5 })));
		expect(on).toMatch(/value="5"/);
		expect(on).not.toMatch(/\sdisabled/);
		expect(grace(html(rules({ late_fee_on_time_enabled: false })))).toMatch(/\sdisabled/);
	});

	it('binds only keys the warning engine defaults (DEFAULT_FRAUD_RULES)', () => {
		const py = Object.values(PY)[0];
		expect(py, 'invoice_warnings.py not found through import.meta.glob').toBeDefined();
		const block = /DEFAULT_FRAUD_RULES[^=]*=\s*\{([\s\S]*?)\n\}/.exec(py!);
		expect(block, 'DEFAULT_FRAUD_RULES not found — did it move?').not.toBeNull();
		for (const key of BILLING_DRIFT_KEYS) expect(block![1]).toContain(`"${key}"`);
	});
});

/** The specs as `GET /api/organization/billing-drift-thresholds/defaults` serves them. */
const SPECS: BillingDriftThresholdSpecs = {
	new_charge_min_prior_invoices: { default: 3, min: 0, min_inclusive: true, max: 100 },
	charge_match_similarity: { default: 0.85, min: 0, min_inclusive: false, max: 1 },
	fee_increase_tolerance_pct: { default: 5, min: 0, min_inclusive: true, max: 1000 }
};

describe('FraudRulesPanel — billing-drift thresholds (decisions §797)', () => {
	beforeAll(() => ensureSlices('settings'));

	const values: BillingDriftThresholds = {
		new_charge_min_prior_invoices: 6,
		charge_match_similarity: 0.9,
		fee_increase_tolerance_pct: 7.5
	};

	function field(body: string, key: string): string {
		const f = body.match(
			new RegExp(`<label data-testid="drift-threshold-${key}">[\\s\\S]*?</label>`)
		);
		expect(f, `no threshold field ${key}`).not.toBeNull();
		return f![0];
	}

	it('is absent until the thresholds and their defaults have loaded', () => {
		const body = html(rules());
		expect(body).not.toContain('drift-threshold-');
	});

	it('shows each threshold with its value, range and default', () => {
		const body = html(rules(), { thresholds: values, thresholdSpecs: SPECS });
		const count = field(body, 'new_charge_min_prior_invoices');
		expect(count).toContain('Earlier invoices needed before a line reads as new');
		expect(count).toMatch(/value="6"/);
		expect(count).toMatch(/step="1"/);
		expect(count).toContain('Default: 3');
		const ratio = field(body, 'charge_match_similarity');
		expect(ratio).toMatch(/value="0.9"/);
		expect(ratio).toMatch(/max="1"/);
		expect(ratio).toContain('Default: 0.85');
		const pct = field(body, 'fee_increase_tolerance_pct');
		expect(pct).toContain('(%)');
		expect(pct).toMatch(/value="7.5"/);
		expect(pct).toContain('Default: 5');
	});

	it('disables a threshold while every check that reads it is off', () => {
		const off = html(rules({ new_charge_line_enabled: false }), {
			thresholds: values,
			thresholdSpecs: SPECS
		});
		expect(field(off, 'new_charge_min_prior_invoices')).toMatch(/\sdisabled/);
		// the match ratio is still read by the fee-increase check
		expect(field(off, 'charge_match_similarity')).not.toMatch(/\sdisabled/);
		const bothOff = html(rules({ new_charge_line_enabled: false, fee_increase_enabled: false }), {
			thresholds: values,
			thresholdSpecs: SPECS
		});
		expect(field(bothOff, 'charge_match_similarity')).toMatch(/\sdisabled/);
		expect(field(bothOff, 'fee_increase_tolerance_pct')).toMatch(/\sdisabled/);
	});

	it('marks a refused field and says why', () => {
		const body = html(rules(), {
			thresholds: { ...values, charge_match_similarity: 1.5 },
			thresholdSpecs: SPECS,
			thresholdErrors: { charge_match_similarity: 'Enter a number above 0, up to 1.' }
		});
		const ratio = field(body, 'charge_match_similarity');
		expect(ratio).toMatch(/aria-invalid="true"/);
		expect(ratio).toContain('role="alert"');
		expect(ratio).toContain('Enter a number above 0, up to 1.');
		expect(ratio).toMatch(/aria-describedby="[^"]*drift-threshold-charge_match_similarity-error/);
		expect(field(body, 'fee_increase_tolerance_pct')).not.toContain('aria-invalid');
	});
});
