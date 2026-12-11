// Vendors & procurement how-tos. English prose (rendered lang="en" under any
// UI locale); UI labels are catalogue references so they follow the reader's
// language and any rename. Grammar: ../types.ts.

import type { GuideMeta } from '../types.ts';

export const VENDOR_GUIDES: GuideMeta[] = [
	{
		id: 'add-vendor',
		title: 'Add and verify a vendor',
		summary: 'Create a vendor, bring vendors in from your accounting system or a CSV, verify the ones found on invoices, and invite a supplier to the portal.',
		kind: 'howto',
		roles: ['admin', 'ap_manager'],
		route: '/vendors',
		terms: ['vendor', 'supplier-portal', 'sanctions-screening', 'erp-sync', 'bank-change-request', 'form-w9', 'tin-verification'],
		related: ['change-vendor-bank-details', 'review-screening', 'connect-erp', 'capture-invoices']
	},
	{
		id: 'change-vendor-bank-details',
		title: 'Change a vendor\'s bank details',
		summary: 'Request a bank-detail change and have a second person approve it before any payment goes to the new account.',
		kind: 'howto',
		roles: ['admin', 'ap_manager'],
		route: '/vendors/change-requests',
		terms: ['bank-change-request', 'segregation-of-duties', 'supplier-portal', 'payment-blocking-exception', 'audit-trail'],
		related: ['add-vendor', 'review-screening', 'work-exceptions', 'fraud-controls']
	},
	{
		id: 'review-screening',
		title: 'Review sanctions screening',
		summary: 'Work the screening review queue, understand each screening status, and block or unblock payments to a vendor.',
		kind: 'howto',
		route: '/vendors/screening',
		terms: ['sanctions-screening', 'vendor-risk', 'vendor', 'audit-trail', 'compliance-hold'],
		related: ['add-vendor', 'change-vendor-bank-details', 'fraud-controls', 'run-payments']
	},
	{
		id: 'raise-requisition',
		title: 'Request a purchase',
		summary: 'Ask for non-PO spend with an intake form, raise a purchase requisition, get it approved and turn it into a purchase order, or shop a supplier\'s catalog.',
		kind: 'howto',
		route: '/requisitions',
		terms: ['intake-request', 'requisition', 'purchase-order', 'punch-out', 'segregation-of-duties', 'budget'],
		related: ['purchase-orders-receipts', 'manage-budgets', 'manage-contracts', 'segregation-of-duties']
	},
	{
		id: 'purchase-orders-receipts',
		title: 'Work with purchase orders and goods receipts',
		summary: 'Find purchase orders and the invoices billed against them, record and check what was delivered, and record the quality inspections behind 4-way matching.',
		kind: 'howto',
		route: '/purchase-orders',
		terms: ['purchase-order', 'goods-receipt', 'quality-inspection', 'three-way-match', 'four-way-match', 'erp-sync'],
		related: ['match-invoices', 'how-matching-works', 'raise-requisition', 'connect-erp']
	},
	{
		id: 'submit-expenses',
		title: 'Submit and approve expenses',
		summary: 'Log expenses with receipts, group them into a report, get pre-approval where policy needs it, and approve or reject other people\'s reports.',
		kind: 'howto',
		route: '/expenses',
		terms: ['expense-report', 'expense-policy', 'spend-preapproval', 'cfo-gate', 'segregation-of-duties', 'reporting-currency', 'fx-rate'],
		related: ['currencies-and-entities', 'segregation-of-duties', 'virtual-cards', 'reports-and-analytics']
	},
	{
		id: 'manage-contracts',
		title: 'Manage vendor contracts',
		summary: 'Store vendor contracts, track spend against them, get warned when an invoice breaks the terms, and renew or end them.',
		kind: 'howto',
		roles: ['admin', 'ap_manager'],
		route: '/contracts',
		terms: ['contract', 'purchase-order', 'exception', 'vendor'],
		related: ['raise-requisition', 'purchase-orders-receipts', 'work-exceptions', 'review-invoice']
	},
	{
		id: 'manage-budgets',
		title: 'Track spend against budgets',
		summary: 'Set a budget for a department, project, cost center or GL account, and see how much of it is committed, spent and left.',
		kind: 'howto',
		roles: ['admin', 'cfo', 'ap_manager'],
		route: '/budgets',
		terms: ['budget', 'requisition', 'purchase-order', 'gl-coding', 'entity'],
		related: ['raise-requisition', 'reports-and-analytics', 'start-cfo', 'currencies-and-entities']
	}
];
