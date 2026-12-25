import { defineConfig, devices } from '@playwright/test';

import { API_ORIGIN, PLATFORM_DOMAIN, TENANT_ORIGIN, WEB_PORT } from './fixtures';

/**
 * The day-one suite (#575): one customer's first day on an install that a
 * deploy has just built from an EMPTY database. It runs against the stack
 * `scripts/day-one/stack.sh` brings up — deploy's own migration step,
 * add-tenant's own provisioning, the production image booted with
 * production-shaped settings — never against `seed.py` data, and never as part
 * of the 14-shard suite (`../playwright.config.ts` ignores this directory).
 *
 * Separate from the main config because that one's `globalSetup` checks the
 * SEEDED tenants' workflows, which on day one do not exist, and because this
 * suite is one ordered journey: one worker, no retries — a retry of a step
 * that already moved money would only be testing a different starting state.
 *
 * Run it: `scripts/day-one/stack.sh all`, then `pnpm test:day-one` from the
 * repo root. See `tests-e2e/README.md` § The day-one suite.
 */
const SERVE_ARGS = ` --port ${WEB_PORT} --strictPort --host 127.0.0.1`;

export default defineConfig({
	testDir: '.',
	testMatch: '*.spec.ts',

	timeout: 30_000,
	expect: { timeout: 10_000 },
	retries: 0,
	workers: 1,
	fullyParallel: false,
	forbidOnly: !!process.env.CI,
	reporter: process.env.CI ? [['github'], ['list']] : 'list',

	webServer: {
		command:
			process.env.FEOH_E2E_USE_PREVIEW === 'true'
				? `pnpm exec vite preview${SERVE_ARGS}`
				: `pnpm exec vite dev${SERVE_ARGS}`,
		url: `http://127.0.0.1:${WEB_PORT}`,
		// Never an everyday dev server that happens to hold the port: its build
		// calls the API by another name, and the QuickBooks connect would fail
		// far from the cause. A held port is an error here.
		reuseExistingServer: false,
		timeout: 60_000,
		stdout: 'ignore',
		stderr: 'pipe',
		env: { PUBLIC_API_URL: API_ORIGIN, PUBLIC_PLATFORM_DOMAINS: PLATFORM_DOMAIN }
	},

	use: {
		baseURL: TENANT_ORIGIN,
		trace: 'retain-on-failure',
		screenshot: 'only-on-failure',
		video: 'retain-on-failure',
		locale: 'en-US',
		timezoneId: 'UTC',
		// The width an operator's laptop has; the overflow checks run here.
		viewport: { width: 1280, height: 800 }
	},

	projects: [{ name: 'chromium', use: { ...devices['Desktop Chrome'], viewport: { width: 1280, height: 800 } } }]
});
