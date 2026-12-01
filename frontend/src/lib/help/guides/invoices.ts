// How-to guides for the invoice side of AP: getting invoices in, reviewing,
// approving, matching, working exceptions, credit memos and recurring bills.
// Prose is English; UI labels go through `{ui:…}` (see ../types.ts).

import type { GuideMeta } from '../types.ts';

export const INVOICE_GUIDES: GuideMeta[] = [
	{
		id: 'capture-invoices',
		title: 'Get invoices into FeohLedger',
		summary:
			'Upload invoice files, give vendors an email address to send to, import open AP from a spreadsheet, and know what happens to each invoice next.',
		kind: 'howto',
		roles: ['admin', 'ap_manager', 'ap_clerk', 'cfo'],
		route: '/invoices',
		terms: ['extraction', 'confidence-score', 'email-intake', 'e-invoice', 'supplier-portal', 'peppol'],
		related: ['review-invoice', 'invoice-lifecycle', 'recurring-invoices', 'ai-in-feohledger']
	},
	{
		id: 'review-invoice',
		title: 'Review and correct an invoice',
		summary:
			'Check what was read from an invoice, fix fields and line items, code it to the right GL accounts, and understand the warnings before sending it for approval.',
		kind: 'howto',
		roles: ['admin', 'ap_manager', 'ap_clerk', 'cfo'],
		route: '/invoices',
		terms: ['confidence-score', 'gl-coding', 'line-item', 'line-total-mismatch', 'duplicate-invoice', 'exception', 'audit-trail'],
		related: ['capture-invoices', 'approve-invoices', 'match-invoices', 'fraud-controls']
	},
	{
		id: 'approve-invoices',
		title: 'Approve or reject invoices',
		summary:
			'Work your approval queue, approve or reject with a reason, follow multi-level approval chains, and understand why some approvals are refused.',
		kind: 'howto',
		roles: ['ap_manager', 'cfo', 'admin'],
		route: '/invoices',
		terms: ['approval-chain', 'approval-threshold', 'cfo-gate', 'segregation-of-duties', 'workflow'],
		related: ['review-invoice', 'segregation-of-duties', 'design-workflows', 'run-payments']
	},
	{
		id: 'match-invoices',
		title: 'Match invoices to purchase orders',
		summary:
			'See how an invoice compares with its purchase order, goods received and quality inspection, and what to do when they don\'t agree.',
		kind: 'howto',
		route: '/invoices',
		terms: ['purchase-order', 'goods-receipt', 'three-way-match', 'four-way-match', 'match-tolerance', 'quality-inspection'],
		related: ['how-matching-works', 'purchase-orders-receipts', 'work-exceptions', 'review-invoice']
	},
	{
		id: 'work-exceptions',
		title: 'Work the exceptions queue',
		summary:
			'Resolve, dismiss or escalate flagged problems, clear the ones that block payment, and let AI agents handle routine cases.',
		kind: 'howto',
		roles: ['admin', 'ap_manager'],
		route: '/exceptions',
		terms: ['exception', 'payment-blocking-exception', 'fraud-flag', 'line-total-mismatch', 'escalation', 'exception-agent', 'segregation-of-duties'],
		related: ['fraud-controls', 'segregation-of-duties', 'review-invoice', 'run-payments']
	},
	{
		id: 'credit-memos',
		title: 'Record and apply credit memos',
		summary:
			'Record money a vendor owes you back and apply it to one of their unpaid invoices, so the next payment is reduced by the credit.',
		kind: 'howto',
		route: '/credit-memos',
		terms: ['credit-memo', 'vendor', 'entity', 'audit-trail'],
		related: ['run-payments', 'vendor-statements', 'currencies-and-entities']
	},
	{
		id: 'recurring-invoices',
		title: 'Set up recurring invoices',
		summary:
			'Create a template for a fixed bill like rent or a subscription, set its schedule, and generate each period\'s invoice ready for approval.',
		kind: 'howto',
		route: '/recurring',
		terms: ['recurring-invoice', 'gl-coding', 'segregation-of-duties', 'approval-chain'],
		related: ['capture-invoices', 'approve-invoices', 'run-payments']
	}
];
