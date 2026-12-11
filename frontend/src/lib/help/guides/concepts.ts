import type { GuideMeta } from '../types.ts';

export const CONCEPT_GUIDES: GuideMeta[] = [
	// ---------------------------------------------------------------------
	{
		id: 'invoice-lifecycle',
		title: 'How an invoice moves through FeohLedger',
		summary:
			'Follow an invoice from capture to done: every status it can hold, what moves it on, and the paths for rejection, failure, voided payments and paying without an accounting system.',
		kind: 'concept',
		route: '/invoices',
		terms: ['invoice', 'workflow', 'extraction', 'erp-sync', 'void', 'audit-trail'],
		related: ['review-invoice', 'approve-invoices', 'how-payments-work', 'void-payment']
	},

	// ---------------------------------------------------------------------
	{
		id: 'segregation-of-duties',
		title: 'Segregation of duties: who may sign off what',
		summary:
			'Understand why FeohLedger sometimes refuses to let you approve, clear or pay something, which people it bars, and how admins split duties with custom roles.',
		kind: 'concept',
		terms: ['segregation-of-duties', 'payment-blocking-exception', 'bank-change-request', 'role', 'permission', 'approval-chain'],
		related: ['approve-invoices', 'manage-users-roles', 'change-vendor-bank-details', 'fraud-controls']
	},

	// ---------------------------------------------------------------------
	{
		id: 'how-matching-works',
		title: 'How PO matching works',
		summary:
			'Learn how FeohLedger compares an invoice with its purchase order, goods receipts and quality inspections, what each match result means, and what happens when they disagree.',
		kind: 'concept',
		route: '/purchase-orders',
		terms: ['purchase-order', 'goods-receipt', 'two-way-match', 'three-way-match', 'four-way-match', 'match-tolerance'],
		related: ['match-invoices', 'purchase-orders-receipts', 'work-exceptions', 'review-invoice']
	},

	// ---------------------------------------------------------------------
	{
		id: 'fraud-controls',
		title: 'The fraud controls that protect your payments',
		summary:
			'See the checks FeohLedger runs between an invoice arriving and money leaving: duplicate and fraud detection, bank-change dual control, sanctions screening, Positive Pay, the audit trail and step-up.',
		kind: 'concept',
		terms: ['duplicate-invoice', 'fraud-flag', 'payment-blocking-exception', 'bank-change-request', 'sanctions-screening', 'positive-pay', 'audit-trail'],
		related: ['segregation-of-duties', 'change-vendor-bank-details', 'review-screening', 'work-exceptions']
	},

	// ---------------------------------------------------------------------
	{
		id: 'how-payments-work',
		title: 'How payments work',
		summary:
			'Understand how approved invoices become a payment run, who must sign off before money moves, what happens at execution, and how settlement, failures and voids are handled.',
		kind: 'concept',
		roles: ['admin', 'ap_manager', 'cfo'],
		route: '/payments',
		terms: ['payment-run', 'payment-rail', 'cfo-gate', 'settlement', 'void', 'reporting-currency'],
		related: ['run-payments', 'void-payment', 'segregation-of-duties', 'currencies-and-entities']
	},

	// ---------------------------------------------------------------------
	{
		id: 'currencies-and-entities',
		title: 'Currencies and entities',
		summary:
			'Learn how FeohLedger labels every amount with its currency, rolls totals into a reporting currency, handles exchange rates, and separates subsidiaries with the entity switcher.',
		kind: 'concept',
		terms: ['reporting-currency', 'fx-rate', 'entity', 'intercompany', 'gl-coding'],
		related: ['manage-entities', 'configure-organization', 'reports-and-analytics', 'how-payments-work']
	},

	// ---------------------------------------------------------------------
	{
		id: 'ai-in-feohledger',
		title: 'AI in FeohLedger: what it does and what it never does',
		summary:
			'Know where AI helps in FeohLedger, how much it is allowed to do on its own, and which decisions always stay with a person.',
		kind: 'concept',
		terms: ['extraction', 'confidence-score', 'ai-assistant', 'exception-agent', 'adaptive-workflow'],
		related: ['review-invoice', 'use-assistant', 'work-exceptions', 'design-workflows']
	}
];
