// Setup & governance how-tos: securing your own account, people and roles,
// organization settings, the ERP connection, workflows, entities, the
// developer API + webhooks, and the audit / compliance surfaces.
// Authoring rules: lib/help/types.ts (schema) and lib/help/inline.ts (markup).

import type { GuideMeta } from '../types.ts';

export const SETUP_GUIDES: GuideMeta[] = [
	// -------------------------------------------------------------------------
	{
		id: 'secure-your-account',
		title: 'Secure your account',
		summary:
			'Set a strong password, add two-factor authentication or a passkey, sign out devices you no longer use, and pick your language.',
		kind: 'howto',
		route: '/profile',
		terms: ['step-up', 'mfa', 'role', 'organization'],
		related: ['getting-around', 'manage-users-roles', 'configure-organization']
	},

	// -------------------------------------------------------------------------
	{
		id: 'work-in-several-workspaces',
		title: 'Work in more than one workspace',
		summary:
			'Use one sign-in for several workspaces, such as each client you keep the books for: accept an invitation, sign in to each workspace, and leave one.',
		kind: 'howto',
		terms: ['organization', 'membership', 'role', 'workspace-owner', 'partner'],
		related: ['secure-your-account', 'getting-around', 'manage-users-roles', 'accounting-firms']
	},

	// -------------------------------------------------------------------------
	{
		id: 'workspace-ownership',
		title: 'Workspace ownership',
		summary:
			'Who owns a workspace, how to hand it on, how an owner restores their admin access, and how an admin claims ownership when the owner has left.',
		kind: 'howto',
		roles: ['admin'],
		route: '/admin?tab=users',
		terms: ['workspace-owner', 'ownership-claim', 'organization', 'step-up'],
		related: ['manage-users-roles', 'accounting-firms', 'work-in-several-workspaces']
	},

	// -------------------------------------------------------------------------
	{
		id: 'accounting-firms',
		title: 'Accounting firms and their clients',
		summary:
			'For bookkeeping and accounting firms: set up partner access, create or link client workspaces, give your team access, and what a client sees and confirms.',
		kind: 'howto',
		roles: ['admin'],
		route: '/admin/partner',
		terms: ['partner', 'membership', 'workspace-owner', 'organization'],
		related: ['work-in-several-workspaces', 'workspace-ownership', 'configure-organization']
	},

	// -------------------------------------------------------------------------
	{
		id: 'manage-users-roles',
		title: 'Manage users and roles',
		summary:
			'Invite people, give them the right roles, split sensitive duties with custom roles, and deactivate access when someone leaves.',
		kind: 'howto',
		roles: ['admin'],
		route: '/admin',
		terms: ['role', 'permission', 'segregation-of-duties', 'access-review', 'audit-trail'],
		related: ['secure-your-account', 'segregation-of-duties', 'audit-and-compliance', 'start-admin']
	},

	// -------------------------------------------------------------------------
	{
		id: 'configure-organization',
		title: 'Configure your organization',
		summary:
			'Set your company profile, invoice defaults, branding, email intake, sign-in rules and data residency from one settings page.',
		kind: 'howto',
		roles: ['admin'],
		route: '/organization',
		terms: ['organization', 'email-intake', 'cfo-gate', 'reporting-currency', 'payment-run', 'data-residency'],
		related: ['start-admin', 'connect-erp', 'manage-users-roles', 'fraud-controls']
	},

	// -------------------------------------------------------------------------
	{
		id: 'manage-subscription',
		title: 'Manage your FeohLedger subscription',
		summary:
			'See your plan and usage, change plan with the price shown before anything is charged, and control AI reading with its monthly allowance and spending cap.',
		kind: 'howto',
		roles: ['admin', 'cfo'],
		route: '/billing',
		terms: ['extraction', 'organization'],
		related: ['configure-organization', 'capture-invoices', 'ai-in-feohledger']
	},

	// -------------------------------------------------------------------------
	{
		id: 'connect-erp',
		title: 'Connect your accounting system',
		summary:
			'Link FeohLedger to your accounting system so approved invoices post there, payments sync back, and master data stays in step.',
		kind: 'howto',
		roles: ['admin'],
		route: '/organization',
		terms: ['erp-sync', 'gl-coding', 'purchase-order', 'vendor', 'workflow'],
		related: ['configure-organization', 'design-workflows', 'invoice-lifecycle', 'run-payments']
	},

	// -------------------------------------------------------------------------
	{
		id: 'design-workflows',
		title: 'Design approval workflows',
		summary:
			'Build the steps every invoice goes through, set who approves and at what amounts, and test changes safely before they go live.',
		kind: 'howto',
		roles: ['admin'],
		route: '/workflows',
		terms: ['workflow', 'approval-chain', 'approval-threshold', 'cfo-gate', 'escalation', 'adaptive-workflow', 'workflow-experiment'],
		related: ['approve-invoices', 'segregation-of-duties', 'invoice-lifecycle', 'manage-entities']
	},

	// -------------------------------------------------------------------------
	{
		id: 'manage-entities',
		title: 'Set up legal entities',
		summary:
			'Run several subsidiaries in one workspace: create entities, switch between them, route inter-company invoices and report across them.',
		kind: 'howto',
		roles: ['admin'],
		route: '/admin/entities',
		terms: ['entity', 'intercompany', 'reporting-currency', 'gl-coding'],
		related: ['currencies-and-entities', 'design-workflows', 'configure-organization', 'reports-and-analytics']
	},

	// -------------------------------------------------------------------------
	{
		id: 'api-and-webhooks',
		title: 'Connect other systems with API keys and webhooks',
		summary:
			'Give a script or integration read access with an API key, and push invoice, payment and exception events to your own systems with webhooks.',
		kind: 'howto',
		roles: ['admin'],
		route: '/admin/api-keys',
		terms: ['api-key', 'webhook', 'exception', 'settlement'],
		related: ['configure-organization', 'connect-erp', 'start-admin']
	},

	// -------------------------------------------------------------------------
	{
		id: 'audit-and-compliance',
		title: 'Audit trail and compliance',
		summary:
			'Pull audit evidence, verify approval signatures, review who holds elevated access, set retention windows and answer data-subject requests.',
		kind: 'howto',
		roles: ['admin', 'cfo'],
		route: '/audit',
		terms: ['audit-trail', 'access-review', 'retention-policy', 'dsar', 'step-up', 'segregation-of-duties', 'data-residency'],
		related: ['manage-users-roles', 'segregation-of-duties', 'secure-your-account', 'start-cfo']
	}
];
