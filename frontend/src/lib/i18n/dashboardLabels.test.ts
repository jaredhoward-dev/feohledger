import { test, expect } from 'vitest';
import { en } from './locales/en';

// Issue #131 part 2, as amended by decisions §693. The dashboard's money KPI
// (routes/+page.svelte, `reporting.total_amount` from `GET /api/dashboard`)
// and the CFO analytics "total spend" (`GET /api/analytics/cfo`, a trailing
// `period_days` window) still measure different populations, so the label
// must not read as a spend total. Since §693 the figure adds only bills
// someone owes (no rejected, no failed read nobody approved, no suspected
// duplicate) and is named for that; "All Invoices" would now be false.
// Backend side: backend/tests/test_dashboard_total_billed.py and
// test_analytics_rejected_exclusion.py.
test('dashboard money KPI is named for what it adds up — bills, not all invoices', () => {
	expect(en['dashboard.kpi.totalAmount']).toBe('Total billed');
	expect(en['dashboard.kpi.totalAmount']).not.toMatch(/all invoices|spend/i);
});

// Sandbox finding F06: "Pending" read as "bills pending review" while it is
// the payments in flight (`PENDING_PAYMENT_STATUSES`), so it sat at $0 beside
// a bill waiting for approval.
test('the in-flight payments KPI says it is about payments', () => {
	expect(en['dashboard.kpi.pending']).toBe('Payments in progress');
});
