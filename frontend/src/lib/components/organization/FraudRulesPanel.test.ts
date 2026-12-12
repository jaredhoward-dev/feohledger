import { render } from 'svelte/server';
import { stripMarkupComments } from '#lib/testing/markupComments.ts';
import { beforeAll, describe, expect, it, vi } from 'vitest';

// The i18n store reads `$app/env`, which has no module outside SvelteKit;
// rendered on the server path, `m()` answers from the English catalogue.
vi.mock('$app/env', () => ({ browser: false }));

import { ensureSlices } from '#lib/i18n/store.svelte.ts';
import FraudRulesPanel from './FraudRulesPanel.svelte';
import type { FraudRules } from './panelState.ts';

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
function html(r: FraudRules): string {
	return normalize(render(FraudRulesPanel, {
		props: {
			rules: r,
			personalEmailDomainsText: r.personal_email_domains.join('\n'),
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
