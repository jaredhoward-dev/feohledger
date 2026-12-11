import type { GuideMeta } from '../types.ts';

// Payments & insights how-tos. English prose; UI labels go through {ui:…} so
// they render in the reader's language (see ../types.ts).
export const PAYMENT_GUIDES: GuideMeta[] = [
	// ---------------------------------------------------------------------------
	{
		id: 'run-payments',
		title: 'Run a payment run',
		summary:
			'Batch approved invoices into a draft payment run, get it signed off, execute it, and follow each payment through to Paid.',
		kind: 'howto',
		roles: ['admin', 'ap_manager', 'cfo'],
		route: '/payments',
		terms: ['payment-run', 'payment-rail', 'cfo-gate', 'segregation-of-duties', 'payment-blocking-exception', 'settlement', 'compliance-hold'],
		related: ['void-payment', 'how-payments-work', 'work-exceptions', 'virtual-cards', 'pay-outside-feohledger']
	},

	// ---------------------------------------------------------------------------
	{
		id: 'pay-outside-feohledger',
		title: 'Record payments made outside FeohLedger',
		summary:
			'Pay suppliers from your own bank or accounting system and record the payments in FeohLedger: one invoice at a time, or a whole run through a NACHA bank file.',
		kind: 'howto',
		roles: ['admin', 'ap_manager', 'cfo'],
		route: '/payments',
		terms: ['record-only', 'nacha-file', 'payment-run', 'segregation-of-duties', 'payment-blocking-exception', 'bank-reconciliation'],
		related: ['run-payments', 'reconcile-bank', 'void-payment']
	},

	// ---------------------------------------------------------------------------
	{
		id: 'void-payment',
		title: 'Void a payment',
		summary:
			'Reverse a payment that should not stand: what voiding does to the payment, the invoice and any virtual card, and who is allowed to do it.',
		kind: 'howto',
		roles: ['admin', 'cfo'],
		route: '/payments',
		terms: ['void', 'permission', 'segregation-of-duties', 'virtual-card', 'audit-trail'],
		related: ['run-payments', 'how-payments-work', 'virtual-cards']
	},

	// ---------------------------------------------------------------------------
	{
		id: 'reconcile-bank',
		title: 'Reconcile payments against your bank statement',
		summary:
			'Import a bank statement and check that every payment you made cleared, and that every debit on the account is one of yours.',
		kind: 'howto',
		roles: ['admin', 'ap_manager', 'ap_clerk', 'cfo'],
		route: '/bank-reconciliation',
		terms: ['bank-reconciliation', 'settlement', 'payment-run', 'entity'],
		related: ['run-payments', 'positive-pay-files', 'vendor-statements', 'how-payments-work']
	},

	// ---------------------------------------------------------------------------
	{
		id: 'positive-pay-files',
		title: 'Send Positive Pay files to your bank',
		summary:
			'Generate the file of checks you issued so your bank refuses altered or forged checks, then process the bank\'s return to flag fraud.',
		kind: 'howto',
		roles: ['admin', 'ap_manager', 'cfo'],
		route: '/positive-pay',
		terms: ['positive-pay', 'payment-rail', 'payment-blocking-exception', 'exception'],
		related: ['run-payments', 'reconcile-bank', 'fraud-controls', 'work-exceptions']
	},

	// ---------------------------------------------------------------------------
	{
		id: 'vendor-statements',
		title: 'Reconcile a vendor statement',
		summary:
			'Check a supplier\'s statement of open items against your own ledger, so you agree on what is owed before you close the period.',
		kind: 'howto',
		roles: ['admin', 'ap_manager', 'ap_clerk', 'cfo'],
		route: '/vendor-statements',
		terms: ['statement-reconciliation', 'vendor', 'bank-reconciliation', 'invoice'],
		related: ['reconcile-bank', 'capture-invoices', 'credit-memos']
	},

	// ---------------------------------------------------------------------------
	{
		id: 'early-payment-discounts',
		title: 'Capture early-payment discounts',
		summary:
			'Review supplier discount offers, accept the ones worth more than your cost of capital, and pay at the discounted amount.',
		kind: 'howto',
		roles: ['admin', 'ap_manager', 'ap_clerk', 'cfo'],
		route: '/discounts',
		terms: ['dynamic-discounting', 'credit-memo', 'payment-run', 'supplier-portal'],
		related: ['run-payments', 'credit-memos', 'use-assistant']
	},

	// ---------------------------------------------------------------------------
	{
		id: 'virtual-cards',
		title: 'Pay vendors by virtual card',
		summary:
			'Pay an invoice with a single-use virtual card, see card details when you need them, and track the rebates cards earn.',
		kind: 'howto',
		roles: ['admin', 'ap_manager', 'cfo'],
		route: '/payments',
		terms: ['virtual-card', 'card-rebate', 'payment-rail', 'void'],
		related: ['run-payments', 'void-payment', 'how-payments-work']
	},

	// ---------------------------------------------------------------------------
	{
		id: 'reports-and-analytics',
		title: 'Reports, analytics and exports',
		summary:
			'Find the figures you need: the dashboard, the Cash-flow analytics page, your own reports in the Report Builder, scheduled email reports and 1099 reporting.',
		kind: 'howto',
		route: '/',
		terms: ['reporting-currency', 'form-1099', 'budget', 'entity', 'fx-rate', 'touchless-rate', 'invoice-aging', 'days-payable-outstanding'],
		related: ['use-assistant', 'start-cfo', 'currencies-and-entities', 'manage-budgets']
	},

	// ---------------------------------------------------------------------------
	{
		id: 'use-assistant',
		title: 'Ask the AI assistant',
		summary:
			'Ask questions about your payables in plain English, understand what the assistant can and can\'t see, and use the Cash-Flow Copilot to plan payments.',
		kind: 'howto',
		route: '/assistant',
		terms: ['ai-assistant', 'audit-trail', 'entity', 'payment-run', 'dynamic-discounting'],
		related: ['ai-in-feohledger', 'reports-and-analytics', 'run-payments', 'early-payment-discounts']
	}
];
