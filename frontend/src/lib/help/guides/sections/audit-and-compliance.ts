// The sections of the guide `audit-and-compliance` (its id, title and summary are in ../setup.ts).
// Loaded on its own, by lib/help/guideSections.ts, so a /help page carries
// only the guide it shows (frontend/docs/help-centre.md § Bundles).
import type { GuideSection } from '../../types.ts';

const sections: GuideSection[] = [
	{
		heading: 'Search and export the audit trail',
		blocks: [
			{
				type: 'p',
				text: 'The [[audit-trail]] records who did what and when: every status change, approval, payment and settings change. Entries can be added but never edited or deleted, so it is reliable evidence for auditors.'
			},
			{
				type: 'steps',
				items: [
					'Open [[page:/audit]] under {ui:nav.group.governance}.',
					'Choose {ui:audit.mode.dateRange} and set {ui:audit.field.from} and {ui:audit.field.to}, optionally narrowing {ui:audit.field.entity} to one kind of record such as invoice, payment or vendor. Or choose {ui:audit.mode.byInvoice} to see one invoice’s full history.',
					'Click {ui:audit.runQuery}.',
					'Click {ui:audit.downloadCsv} to save exactly what is on screen for your auditors.'
				]
			},
			{
				type: 'note',
				tone: 'role',
				text: 'Admins and CFOs can open the audit trail and the access review. Retention and privacy requests are for administrators only.'
			}
		]
	},
	{
		heading: 'Verify approval signatures',
		blocks: [
			{
				type: 'p',
				text: 'Each approval is signed when it is given. Under {ui:audit.verify.title}, pick a period and click {ui:audit.verify.run} to check every approval still matches its signature. {ui:audit.verify.verdict.invalid} means the amount, approver or time changed after the fact, so investigate that row. {ui:audit.verify.verdict.unsigned} means there was nothing to check, which is not by itself a sign of tampering.'
			}
		]
	},
	{
		heading: 'Run the periodic access review',
		blocks: [
			{
				type: 'p',
				text: '[[page:/admin/access-review]] lists everyone holding an elevated role or a sensitive permission, and highlights those who have not made a change with it recently. Only changes count. Viewing records does not. This is the [[access-review]] SOX auditors expect.'
			},
			{
				type: 'steps',
				items: [
					'Go through the list, starting with the people marked dormant.',
					'Remove access nobody needs on [[page:/admin?tab=users]].',
					'Click {ui:admin.accessReview.action.acknowledge} to record that the review was done for this period.'
				]
			}
		]
	},
	{
		heading: 'Set retention and handle privacy requests',
		blocks: [
			{
				type: 'p',
				text: '[[page:/admin/retention]] sets, in months, how long finished invoices and audit-log entries are kept under your [[retention-policy]]. When the platform\'s enforcement sweep is on (the page shows whether it is), finished invoices past the window are archived rather than deleted. Audit-log entries are never deleted at all.'
			},
			{
				type: 'p',
				text: '[[page:/admin/privacy]] handles [[dsar|data-subject requests]] for a person on your team, a supplier-portal login, or a vendor contact.'
			},
			{
				type: 'list',
				items: [
					'{ui:admin.privacy.action.export} gathers everything held about that person into one bundle. Bank details are masked unless you tick {ui:privacyDsar.includeBanking}, which needs a written reason, permission to approve vendor bank changes, and an authenticator code or passkey. The on-screen result lists at most a thousand of any one kind of record; when it had to cut a list it says so, and {ui:admin.privacy.export.download} saves the whole bundle, every record included, as a file to send the person.',
					'{ui:admin.privacy.action.erase} permanently redacts the person’s personal details. Invoice and payment amounts and the audit trail are kept, so your financial records stay complete. Erasure cannot be undone.'
				]
			},
			{
				type: 'p',
				text: 'An erasure of someone on your team waits while open records still rest on their account: unpaid invoices they entered or approved, approvals waiting on them, an unfinished payment run they created. Nothing is erased; the request appears in the history as {ui:admin.privacy.status.deferred}, with what is open, how many, and how each kind is cleared. Deactivate the person meanwhile, which ends their access, settle the records, then use {ui:common.tryAgain} on that row. You still owe the person an answer inside the legal deadline, so tell them the request is waiting and why. One hold has no way out you control today: a payment run that failed or was only partly paid cannot be cancelled, and has to be retried by someone else until it completes.'
			},
			{
				type: 'list',
				items: [
					'The workspace’s last active admin cannot be erased until someone else is an admin, and its owner cannot be erased until ownership is transferred.',
					'For someone who has already left the workspace, enter their account id instead of their email address. {ui:admin.privacy.copyId} in the request history copies it; it is also shown in full on the audit trail row that removed them.',
					'In the audit export, a person who was removed or who left is shown by the email address they had here. A person you have erased is shown by account id only.'
				]
			}
		]
	}
];

export default sections;
