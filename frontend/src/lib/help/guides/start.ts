import type { GuideMeta } from '../types.ts';

export const START_GUIDES: GuideMeta[] = [
	{
		id: 'getting-around',
		title: 'Getting around FeohLedger',
		summary:
			'Find your way around the sidebar, the entity switcher, notifications and your profile menu, and learn which links you can bookmark or share.',
		kind: 'start',
		route: '/',
		terms: ['entity', 'role', 'organization', 'permission', 'mfa'],
		related: ['secure-your-account', 'start-ap-clerk', 'start-ap-manager', 'start-cfo']
	},
	{
		id: 'start-ap-clerk',
		title: 'Your first week as an AP clerk',
		summary:
			'What an AP clerk does in FeohLedger, which pages you will use, and what is reserved for other roles and why.',
		kind: 'start',
		roles: ['ap_clerk'],
		route: '/invoices',
		terms: ['invoice', 'purchase-order', 'gl-coding', 'requisition', 'segregation-of-duties'],
		related: ['getting-around', 'invoice-lifecycle', 'capture-invoices', 'raise-requisition', 'submit-expenses']
	},
	{
		id: 'start-ap-manager',
		title: 'Your first week as an AP manager',
		summary:
			'What an AP manager owns in FeohLedger, the pages you will live in, and a path through capturing, approving and paying invoices.',
		kind: 'start',
		roles: ['ap_manager'],
		route: '/invoices',
		terms: ['approval-chain', 'exception', 'payment-run', 'bank-change-request', 'segregation-of-duties', 'cfo-gate'],
		related: ['approve-invoices', 'work-exceptions', 'run-payments', 'segregation-of-duties']
	},
	{
		id: 'start-cfo',
		title: 'Your first week as a CFO',
		summary:
			'What a CFO signs off in FeohLedger, where to watch cash and spend, and the controls that keep your approval meaningful.',
		kind: 'start',
		roles: ['cfo'],
		route: '/cfo',
		terms: ['cfo-gate', 'approval-threshold', 'payment-run', 'void', 'budget', 'audit-trail', 'cash-position', 'days-payable-outstanding'],
		related: ['approve-invoices', 'run-payments', 'void-payment', 'reports-and-analytics']
	},
	{
		id: 'start-admin',
		title: 'Setting up your organization',
		summary:
			'Set up a new FeohLedger organization in a sensible order, from company details and entities to users, sign-in security, your accounting system, workflows and vendors.',
		kind: 'start',
		roles: ['admin'],
		route: '/organization',
		terms: ['organization', 'workspace-owner', 'entity', 'role', 'permission', 'workflow', 'erp-sync'],
		related: ['configure-organization', 'manage-users-roles', 'connect-erp', 'design-workflows']
	}
];
