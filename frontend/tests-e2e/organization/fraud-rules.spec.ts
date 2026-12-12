import {
	API_BASE,
	authedTenantHeaders,
	currentTenantSlug,
	expect,
	signInAndWait,
	tenantBase,
	test
} from '../fixtures/helpers';

interface FraudRules {
	round_amount_enabled: boolean;
	future_date_enabled: boolean;
	bank_change_enabled: boolean;
	stat_anomaly_enabled: boolean;
	rush_payment_enabled: boolean;
	new_vendor_large_enabled: boolean;
	personal_email_enabled: boolean;
	llm_anomaly_enabled: boolean;
	round_amount_min: string;
	rush_payment_max_days: number;
	new_vendor_max_age_days: number;
	new_vendor_large_amount: string;
	stat_anomaly_sigma: number;
	stat_anomaly_min_history: number;
	personal_email_domains: string[];
	new_charge_line_enabled: boolean;
	fee_increase_enabled: boolean;
	late_fee_on_time_enabled: boolean;
	late_fee_grace_days: number;
	charge_not_in_contract_enabled: boolean;
}

interface OrgResponse {
	settings: { fraud_rules?: Partial<FraudRules>; enrichment?: Record<string, unknown> | null };
}

const THRESHOLDS_PATH = '/api/organization/billing-drift-thresholds';

const DRIFT_THRESHOLD_KEYS = [
	'new_charge_min_prior_invoices',
	'charge_match_similarity',
	'fee_increase_tolerance_pct'
];

async function getOrg(page: import('@playwright/test').Page): Promise<OrgResponse> {
	const resp = await page.request.get(`${API_BASE}/api/organization`, {
		headers: await authedTenantHeaders(page)
	});
	return (await resp.json()) as OrgResponse;
}

async function getFraudDefaults(page: import('@playwright/test').Page): Promise<FraudRules> {
	const resp = await page.request.get(
		`${API_BASE}/api/organization/fraud-rules/defaults`,
		{ headers: await authedTenantHeaders(page) }
	);
	return (await resp.json()) as FraudRules;
}

async function clearFraudOverrides(page: import('@playwright/test').Page): Promise<void> {
	// Setting fraud_rules to {} drops every override and the engine falls
	// back to defaults.
	await page.request.patch(`${API_BASE}/api/organization`, {
		headers: await authedTenantHeaders(page),
		data: { settings: { fraud_rules: {} } }
	});
	// The billing-drift thresholds have their own writer, which clears only
	// those three keys of `settings.enrichment` (§803).
	await page.request.patch(`${API_BASE}/api/organization/billing-drift-thresholds`, {
		headers: await authedTenantHeaders(page),
		data: Object.fromEntries(DRIFT_THRESHOLD_KEYS.map((key) => [key, null]))
	});
	// …and the marker value the thresholds spec plants, never a seeded one.
	// The PATCH carries the (now cleared) thresholds across this save.
	const enrichment = { ...((await getOrg(page)).settings.enrichment ?? {}) };
	if (enrichment.price_tolerance_pct === 17) {
		delete enrichment.price_tolerance_pct;
		await page.request.patch(`${API_BASE}/api/organization`, {
			headers: await authedTenantHeaders(page),
			data: { settings: { enrichment } }
		});
	}
}

/**
 * /organization Fraud Detection panel. The org-level toggles + thresholds
 * are checked by the warning engine on every invoice mutation
 * (`services/invoice_warnings.refresh_warnings`); these specs assert the
 * UI reads/writes the right shape so a stale UI can't drift away from
 * `DEFAULT_FRAUD_RULES`.
 *
 * `?section=fraud` because the route shows one panel at a time now (the slug
 * is part of its URL contract) — and this panel is the one that has to be
 * asked for by name: `GET /api/organization/fraud-rules/defaults` only fires
 * once the panel is shown, and the card does not render at all until it
 * answers.
 */

test.describe('/organization — fraud rules', () => {
	test.beforeEach(async ({ page }) => {
		await clearFraudOverrides(page);
		await page.goto('/organization?section=fraud');
	});

	test.afterAll(async ({ browser }) => {
		// Leave the tenant in a clean state for the next run. The new
		// context needs the worker's tenant baseURL since it's outside
		// the per-test fixture.
		const ctx = await browser.newContext({ baseURL: tenantBase(currentTenantSlug()) });
		const page = await ctx.newPage();
		try {
			await signInAndWait(page);
			await clearFraudOverrides(page);
		} finally {
			await ctx.close();
		}
	});

	test('GET /api/organization/fraud-rules/defaults returns the canonical shape', async ({
		page
	}) => {
		const defaults = await getFraudDefaults(page);
		expect(defaults).toMatchObject({
			round_amount_enabled: true,
			future_date_enabled: true,
			bank_change_enabled: true,
			stat_anomaly_enabled: true,
			rush_payment_enabled: true,
			new_vendor_large_enabled: true,
			personal_email_enabled: true,
			llm_anomaly_enabled: false,
			new_charge_line_enabled: true,
			fee_increase_enabled: true,
			late_fee_on_time_enabled: true,
			late_fee_grace_days: 0,
			charge_not_in_contract_enabled: true
		});
		expect(Array.isArray(defaults.personal_email_domains)).toBe(true);
		expect(defaults.personal_email_domains).toContain('gmail.com');
	});

	test('Fraud Detection card renders with all 8 rules and their hints', async ({ page }) => {
		const card = page.locator('section.card', { hasText: 'Fraud Detection' });
		await expect(card).toBeVisible({ timeout: 5_000 });

		// Each rule's name renders inside a <strong> in the switch-row's
		// label — exact-match on that strong tag avoids the textarea label
		// re-matching "Personal email domain".
		for (const label of [
			'Round amounts',
			'Future invoice date',
			'Rush payment',
			'New vendor + large amount',
			'Bank / remit-to change',
			'Personal email domain',
			'Statistical amount anomaly',
			'LLM-based anomaly check'
		]) {
			await expect(card.locator('strong', { hasText: label })).toBeVisible();
		}
	});

	test('toggling round amounts off + saving persists to settings', async ({ page }) => {
		const card = page.locator('section.card', { hasText: 'Fraud Detection' });
		const roundAmountSwitch = card
			.locator('label.switch-row', { hasText: 'Round amounts' })
			.locator('input[type="checkbox"]');

		// Default is on — flip off.
		await expect(roundAmountSwitch).toBeChecked();
		await roundAmountSwitch.uncheck();

		const saved = page.waitForResponse(
			(r) => r.url().endsWith('/api/organization') && r.request().method() === 'PATCH'
		);
		await card.getByRole('button', { name: 'Save' }).click();
		await saved;

		// The settings now carry the override.
		const after = await getOrg(page);
		expect(after.settings.fraud_rules?.round_amount_enabled).toBe(false);
	});

	test('threshold input round-trips: bumping rush_payment_max_days', async ({ page }) => {
		const card = page.locator('section.card', { hasText: 'Fraud Detection' });
		const rushDaysInput = card
			.locator('.threshold-row', { hasText: 'Max days between invoice + due' })
			.locator('input[type="number"]');

		await rushDaysInput.fill('7');

		const saved = page.waitForResponse(
			(r) => r.url().endsWith('/api/organization') && r.request().method() === 'PATCH'
		);
		await card.getByRole('button', { name: 'Save' }).click();
		await saved;

		const after = await getOrg(page);
		expect(after.settings.fraud_rules?.rush_payment_max_days).toBe(7);
	});

	test('personal email domains: editing the textarea persists as a list', async ({ page }) => {
		const card = page.locator('section.card', { hasText: 'Fraud Detection' });
		const textarea = card.locator('textarea');

		// Replace the default block with a smaller, distinctive list.
		await textarea.fill('throwaway.test\nfraud-test.example, demo.invalid');

		const saved = page.waitForResponse(
			(r) => r.url().endsWith('/api/organization') && r.request().method() === 'PATCH'
		);
		await card.getByRole('button', { name: 'Save' }).click();
		await saved;

		const after = await getOrg(page);
		// Both newline AND comma separators are split into discrete entries.
		expect(after.settings.fraud_rules?.personal_email_domains).toEqual([
			'throwaway.test',
			'fraud-test.example',
			'demo.invalid'
		]);
	});

	test('billing-drift switches and grace days save through the panel (§686)', async ({
		page
	}) => {
		const card = page.locator('section.card', { hasText: 'Fraud Detection' });
		await expect(card.getByTestId('fraud-billing-drift')).toBeVisible();

		const sw = (title: string) =>
			card.locator('label.switch-row', { hasText: title }).locator('input[type="checkbox"]');
		for (const title of [
			'New charge line',
			'Fee increase',
			'Late fee after an on-time payment',
			'Charge not in the contract'
		]) {
			await expect(sw(title)).toBeChecked();
		}

		const grace = card
			.locator('.threshold-row', { hasText: 'Grace days after the due date' })
			.locator('input[type="number"]');
		await expect(grace).toHaveValue('0');
		await grace.fill('5');
		await sw('Fee increase').uncheck();
		await sw('Charge not in the contract').uncheck();

		const saved = page.waitForResponse(
			(r) => r.url().endsWith('/api/organization') && r.request().method() === 'PATCH'
		);
		await card.getByRole('button', { name: 'Save' }).click();
		expect((await saved).ok()).toBe(true);

		const after = (await getOrg(page)).settings.fraud_rules;
		expect(after?.fee_increase_enabled).toBe(false);
		expect(after?.charge_not_in_contract_enabled).toBe(false);
		expect(after?.new_charge_line_enabled).toBe(true);
		expect(after?.late_fee_on_time_enabled).toBe(true);
		expect(after?.late_fee_grace_days).toBe(5);

		// Turning the late-fee check off disables its grace days.
		await sw('Late fee after an on-time payment').uncheck();
		await expect(grace).toBeDisabled();
	});

	test('billing-drift thresholds show their defaults, refuse a bad value and save (§797, §803)', async ({
		page
	}) => {
		const card = page.locator('section.card', { hasText: 'Fraud Detection' });
		const field = (key: string) => card.getByTestId(`drift-threshold-${key}`);
		const input = (key: string) => field(key).locator('input[type="number"]');

		await expect(input('new_charge_min_prior_invoices')).toHaveValue('3');
		await expect(field('new_charge_min_prior_invoices')).toContainText('Default: 3');
		await expect(input('charge_match_similarity')).toHaveValue('0.85');
		await expect(field('charge_match_similarity')).toContainText('Default: 0.85');
		await expect(input('fee_increase_tolerance_pct')).toHaveValue('5');
		await expect(field('fee_increase_tolerance_pct')).toContainText('Default: 5');

		// Out of range: marked on its field, and nothing is sent.
		let writes = 0;
		page.on('request', (r) => {
			if (r.method() === 'PATCH' && r.url().endsWith('/api/organization')) writes += 1;
			if (r.method() === 'PATCH' && r.url().endsWith(THRESHOLDS_PATH)) writes += 1;
		});
		await input('charge_match_similarity').fill('1.5');
		await card.getByRole('button', { name: 'Save' }).click();
		await expect(input('charge_match_similarity')).toHaveAttribute('aria-invalid', 'true');
		await expect(field('charge_match_similarity').getByRole('alert')).toHaveText(
			'Enter a number above 0, up to 1.'
		);
		expect(writes).toBe(0);

		await input('charge_match_similarity').fill('0.85');
		await input('new_charge_min_prior_invoices').fill('6');
		await input('fee_increase_tolerance_pct').fill('7.5');
		// Another admin changes a price-variance knob while this panel is open.
		// The panel never sends `enrichment` whole: the thresholds' own writer
		// merges only its three keys under the org row lock, so that change is
		// kept, not reverted to what the page loaded (§803).
		const before = {
			...((await getOrg(page)).settings.enrichment ?? {}),
			price_tolerance_pct: 17
		};
		await page.request.patch(`${API_BASE}/api/organization`, {
			headers: await authedTenantHeaders(page),
			data: { settings: { enrichment: before } }
		});
		const thresholdsSaved = page.waitForResponse(
			(r) => r.url().endsWith(THRESHOLDS_PATH) && r.request().method() === 'PATCH'
		);
		const rulesSaved = page.waitForResponse(
			(r) => r.url().endsWith('/api/organization') && r.request().method() === 'PATCH'
		);
		await card.getByRole('button', { name: 'Save' }).click();
		const thresholdsResp = await thresholdsSaved;
		expect(thresholdsResp.ok()).toBe(true);
		// Only the changed keys are sent; the match ratio was put back to its
		// loaded default, so it is not.
		expect(thresholdsResp.request().postDataJSON()).toEqual({
			new_charge_min_prior_invoices: 6,
			fee_increase_tolerance_pct: 7.5
		});
		const patch = await rulesSaved;
		expect(patch.ok()).toBe(true);
		expect(patch.request().postDataJSON().settings).not.toHaveProperty('enrichment');
		await expect(input('charge_match_similarity')).not.toHaveAttribute('aria-invalid', 'true');

		const after = (await getOrg(page)).settings.enrichment ?? {};
		expect(after.new_charge_min_prior_invoices).toBe(6);
		expect(after.fee_increase_tolerance_pct).toBe(7.5);
		// A value equal to its default is not stored as an override.
		expect(after).not.toHaveProperty('charge_match_similarity');
		expect(after.price_tolerance_pct).toBe(17);
		// The rest of the block is left as stored.
		for (const [key, value] of Object.entries(before)) {
			if (!DRIFT_THRESHOLD_KEYS.includes(key)) expect(after[key]).toEqual(value);
		}

		// The fee tolerance is off with the fee-increase check.
		await card
			.locator('label.switch-row', { hasText: 'Fee increase' })
			.locator('input[type="checkbox"]')
			.uncheck();
		await expect(input('fee_increase_tolerance_pct')).toBeDisabled();
	});

	test('Reset to defaults reverts the form (without saving)', async ({ page }) => {
		const card = page.locator('section.card', { hasText: 'Fraud Detection' });

		// First save an override so we can see the reset undo it.
		const rushDaysInput = card
			.locator('.threshold-row', { hasText: 'Max days between invoice + due' })
			.locator('input[type="number"]');
		await rushDaysInput.fill('14');

		// Click reset — form value flips back to the canonical default (3).
		await card.getByRole('button', { name: 'Reset to defaults' }).click();
		await expect(rushDaysInput).toHaveValue('3');
	});

	test('clerk role gets 403 from the defaults endpoint', async ({ page, tenantClerk }) => {
		await signInAndWait(page, tenantClerk);
		const resp = await page.request.get(
			`${API_BASE}/api/organization/fraud-rules/defaults`,
			{ headers: await authedTenantHeaders(page) }
		);
		expect(resp.status()).toBe(403);
	});
});
