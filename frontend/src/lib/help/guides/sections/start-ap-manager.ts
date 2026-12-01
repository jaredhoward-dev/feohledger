// The sections of the guide `start-ap-manager` (its id, title and summary are in ../start.ts).
// Loaded on its own, by lib/help/guideSections.ts, so a /help page carries
// only the guide it shows (frontend/docs/help-centre.md § Bundles).
import type { GuideSection } from '../../types.ts';

const sections: GuideSection[] = [
	{
		heading: 'What your role covers',
		blocks: [
			{
				type: 'p',
				text: 'As an AP manager you run the payables process day to day. You bring invoices in, review and approve them, clear the [[exception|exceptions]] that hold them up, look after vendors, and prepare [[payment-run|payment runs]].'
			},
			{
				type: 'p',
				text: 'You will live in [[page:/invoices]], [[page:/exceptions]], [[page:/payments]] and [[page:/vendors]], with [[page:/vendors/change-requests]], [[page:/credit-memos]] and [[page:/vendor-statements]] close behind.'
			}
		]
	},
	{
		heading: 'A path through your first week',
		blocks: [
			{
				type: 'steps',
				items: [
					'Read [[guide:getting-around|Getting around FeohLedger]] and [[guide:invoice-lifecycle|The invoice lifecycle]].',
					'Bring invoices in by uploading, creating or importing them: [[guide:capture-invoices|Capture invoices]].',
					'Check what was read from each document and correct it before it moves on: [[guide:review-invoice|Review an invoice]].',
					'Turn on {ui:invoices.filter.myApprovals} on [[page:/invoices]] to see the invoices waiting on you, then work through [[guide:approve-invoices|Approve invoices]].',
					'Clear what is holding invoices back on [[page:/exceptions]]: [[guide:work-exceptions|Work exceptions]].',
					'Select approved invoices on the {ui:payments.tab.queue} tab of [[page:/payments]] and create a draft run: [[guide:run-payments|Run payments]].',
					'Keep supplier records clean, and route any bank-detail change through a second approver: [[guide:add-vendor|Add a vendor]] and [[guide:change-vendor-bank-details|Change vendor bank details]].'
				]
			}
		]
	},
	{
		heading: 'Controls that will stop you, and why',
		blocks: [
			{
				type: 'note',
				tone: 'caution',
				text: 'If your organization requires [[segregation-of-duties]], you cannot approve an invoice you uploaded or helped shape, and you cannot clear a payment-blocking exception on an invoice you were involved in. A second person has to look, which is what stops one person creating and approving a fake invoice.'
			},
			{
				type: 'note',
				tone: 'caution',
				text: 'By default, whoever creates a payment run cannot also execute it, and a run above your organization\'s CFO sign-off threshold waits for a CFO. You cannot approve a vendor bank-detail change you requested. Each of these keeps a second human between a request and money leaving the bank.'
			},
			{
				type: 'note',
				tone: 'role',
				text: 'Voiding a payment is reserved for CFOs and admins, and invoices above your [[approval-threshold]] may need a CFO\'s approval. Workflows, users and organization settings belong to the admin.'
			}
		]
	}
];

export default sections;
