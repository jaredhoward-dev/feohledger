// The sections of the guide `configure-organization` (its id, title and summary are in ../setup.ts).
// Loaded on its own, by lib/help/guideSections.ts, so a /help page carries
// only the guide it shows (frontend/docs/help-centre.md § Bundles).
import type { GuideSection } from '../../types.ts';

const sections: GuideSection[] = [
	{
		heading: 'Find your way around the settings page',
		blocks: [
			{
				type: 'p',
				text: 'Open [[page:/organization]] under {ui:nav.group.settings}. A section list down the left groups the settings: {ui:org.rail.group.company}, {ui:org.rail.group.integrations}, {ui:org.rail.group.money}, {ui:org.rail.group.compliance} and {ui:org.rail.group.account}. Each section saves on its own button.'
			},
			{
				type: 'p',
				text: 'New here? Start with {ui:org.gettingStarted.title}, which links to the settings most organizations configure first.'
			},
			{
				type: 'note',
				tone: 'role',
				text: 'Only administrators can change organization settings.'
			}
		]
	},
	{
		heading: 'Company profile, invoice defaults and branding',
		blocks: [
			{
				type: 'list',
				items: [
					'{ui:org.section.company}: your legal name, tax and registration numbers, address and contact details.',
					'{ui:org.section.defaults}: the {ui:org.defaults.currency}, {ui:org.defaults.paymentTerms}, {ui:org.defaults.numberPrefix}, {ui:org.defaults.defaultGl} and {ui:org.defaults.defaultCostCenter} applied to new invoices. Unless a separate reporting currency has been set up, this currency is also what dashboards total in.',
					'{ui:org.section.branding}: your own {ui:org.branding.productName}, logo and accent colors. The app rethemes as soon as you save, and generated PDFs and outbound emails carry your brand too.',
					'{ui:org.section.customDomains}: serve the app under your own web address. Your IT team handles the DNS and certificate. Registering the address here tells the platform which organization it belongs to.'
				]
			}
		]
	},
	{
		heading: 'Integrations: accounting system, extraction and email intake',
		blocks: [
			{
				type: 'list',
				items: [
					'{ui:org.section.erp}: connect your accounting system. See [[guide:connect-erp|Connect your accounting system]].',
					'{ui:org.section.extraction}: choose how invoice data is read from uploaded files, either the platform’s AI (charged per extraction) or your own provider key.',
					'{ui:org.section.emailIntake}: create your organization’s [[email-intake]] address. Vendors email invoices to it and each attachment becomes an invoice. Treat it like a password: if it leaks, click {ui:org.emailIntake.rotate}, and give vendors the new address, because mail to the old one is dropped.',
					'{ui:org.section.chat}: post approval events to a Slack or Microsoft Teams channel.',
					'{ui:org.section.adapterKeys}: enter, replace or remove the key of an outside service, such as {ui:org.adapterKeys.block.sanctions} or {ui:org.adapterKeys.block.fx}. For company data, exchange rates, PEPPOL and supplier catalogs, choose the provider there first and save it, then enter its key. Changing the provider or its address removes the stored key. Sanctions screening is turned on by FeohLedger support. A saved key is never shown again, and saving one asks for your second factor. For {ui:org.adapterKeys.block.punchout}, enter the secret together with the supplier’s host: it is sent only there.'
				]
			}
		]
	},
	{
		heading: 'Money settings and the CFO sign-off threshold',
		blocks: [
			{
				type: 'p',
				text: 'Under {ui:org.rail.payments}, pick the payment provider that moves money when a payment run is executed, and set the CFO sign-off threshold. A [[payment-run]] above that total waits for someone with the CFO role to sign it off and cannot be executed until they do. That is the [[cfo-gate]]. {ui:org.section.cards} turns on virtual cards for invoice payments. {ui:org.section.matchRules} sets how far an invoice may differ from its purchase order and still match (the [[match-tolerance]]) and whether a [[quality-inspection]] must be recorded first, for the whole organization and per vendor or GL account. A vendor rule comes first, then the invoice’s GL account, then the organization setting, each setting on its own. A rule looser than the organization is marked, and every change is recorded in the audit trail. {ui:org.section.closeMateriality} sets how much a vendor’s latest statement may still disagree with your books before it blocks the period close. The figure stays in the reporting currency it was entered in, and {ui:org.closeMateriality.useDefault} removes it. Every change is recorded in the audit trail.'
			}
		]
	},
	{
		heading: 'Sign-in rules, fraud checks and data residency',
		blocks: [
			{
				type: 'list',
				items: [
					'{ui:org.section.security}: tick {ui:org.security.requireMfa}. People without a second factor are asked to set one up at their next sign-in.',
					'{ui:orgSso.title}: let people sign in through your identity provider, over OpenID Connect or SAML. Copy the values under {ui:orgSso.register.title} into your provider, limit which email domains may create accounts, and once sign-in works you can tick {ui:orgSso.ssoOnly}. Every change here is recorded in the audit trail.',
					'{ui:org.section.scim}: let your identity provider create, update and deactivate users for you. Click {ui:org.scim.generate}, then paste the token and the {ui:org.scim.endpointLabel} into your provider’s SCIM connector. The token is shown once: if it is lost, click {ui:org.scim.rotate}, which stops the old one at once. {ui:org.scim.revoke} disconnects the provider. Generating, rotating and revoking are each recorded in the audit trail.',
					'{ui:org.section.fraud}: switch individual fraud checks on or off and tune their limits, such as round amounts, rush payments, or a large invoice from a brand-new vendor.',
					'{ui:org.section.lineTotal}: turn on or off the check that an invoice’s line totals add up to its amount. While it is on, an invoice whose lines do not add up gets an [[exception]] that keeps it out of payment runs until someone resolves it. Every change is recorded in the audit trail.',
					'{ui:org.section.agentAutonomy}: choose whether exception agents may fix an invoice and approve it on their own when they are confident enough. {ui:org.agentAutonomy.conservative} keeps every decision with a person. The higher levels let an agent correct an invoice’s amount, purchase order or GL account and approve it, but only with the roles of the person who ran it, so CFO sign-off and approval limits still apply. Every change of level is recorded in the audit trail.',
					'{ui:org.section.dataResidency}: record the region where your data must live. This records the requirement and shows whether the deployment already runs there. It does not move any data by itself.',
					'{ui:org.section.privacyContact}: record an address for your data protection officer or privacy team. When we add or change a sub-processor that handles your data, the notice goes to this address as well as to every active administrator. Every change is recorded in the audit trail.'
				]
			},
			{
				type: 'note',
				tone: 'caution',
				text: 'Requiring SSO closes password sign-in for everyone, so it only saves once your identity-provider settings are complete. Test a real SSO sign-in before you turn it on.'
			}
		]
	},
	{
		heading: 'Managing the books for other businesses',
		blocks: [
			{
				type: 'p',
				text: 'If your firm keeps the books for clients, turn on {ui:org.partnerAccess.heading}. It adds [[page:/admin/partner]], where you create a workspace for each client, link a client’s existing workspace, give your team access and set the client’s branding. You can also tick {ui:auth.signup.clientBooks} when you sign up. Turning it on asks for a code from your authenticator app or a passkey.'
			},
			{
				type: 'p',
				text: 'If you are the client, {ui:org.partnerLink.heading} generates the link code a firm needs to manage your existing workspace. You enter the firm’s workspace address when you generate it, and only that firm can use the code.'
			},
			{
				type: 'p',
				text: 'See [[guide:accounting-firms|Accounting firms and their clients]] for the whole setup, and for what a client confirms.'
			}
		]
	},
	{
		heading: 'Closing a workspace you no longer need',
		blocks: [
			{
				type: 'p',
				text: '{ui:org.section.close} permanently deletes the workspace: its invoices, vendors, documents and settings, and everyone’s access to it. An account that belongs only to this workspace is deleted with it; an account that also belongs to another workspace is kept and still works there. It is meant for a workspace that was never really used, such as an abandoned trial.'
			},
			{
				type: 'p',
				text: 'The section first checks whether the workspace can be closed here. It cannot while other people have active accounts in it (a supplier\'s portal login counts until you deactivate it under {ui:vendors.row.portalUsers}), or once it holds anything that must be kept: approved invoices, payments, payment runs, virtual cards, applied credit memos, approved expense reports, card transactions, bank statements, tax records, Positive Pay files, e-invoices, goods receipts, contracts that have been in force, or accepted discounts. It also cannot while it has a paid subscription, a partner relationship or a custom domain. In those cases the section lists the reasons, and support closes the workspace instead. Otherwise it lists what closing would delete, such as how many invoices and vendors, before it asks you to confirm.'
			},
			{
				type: 'note',
				tone: 'caution',
				text: 'Only the workspace’s [[workspace-owner|owner]] can close it. Closing cannot be undone. You type the workspace’s address to confirm, and where two-factor sign-in is on you also confirm a code or a passkey. Export anything you want to keep first.'
			}
		]
	}
];

export default sections;
