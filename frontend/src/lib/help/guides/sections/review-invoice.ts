// The sections of the guide `review-invoice` (its id, title and summary are in ../invoices.ts).
// Loaded on its own, by lib/help/guideSections.ts, so a /help page carries
// only the guide it shows (frontend/docs/help-centre.md § Bundles).
import type { GuideSection } from '../../types.ts';

const sections: GuideSection[] = [
	{
		heading: 'Check and correct the fields',
		blocks: [
			{
				type: 'steps',
				items: [
					'Open [[page:/invoices]] and click an invoice. The document shows beside the fields read from it.',
					'Compare the vendor, invoice number, amount, dates and terms with the document. Each field read by AI shows how confident the reading was — look hardest at the low ones.',
					'Correct anything that\'s wrong and click {ui:common.save}.',
					'Vendor, invoice number and amount are required before the invoice can move on.'
				]
			},
			{
				type: 'note',
				tone: 'tip',
				text: 'If a reading looks badly off, you can ask FeohLedger to read the file again with {ui:invoices.modal.extract} (or {ui:invoices.modal.reExtract} after a failed reading) while the invoice is still new or failed — or simply type the right values in.'
			},
			{
				type: 'note',
				tone: 'role',
				text: 'AP clerks can correct and code an invoice while it is {ui:invoices.status.new}, {ui:invoices.status.pending}, {ui:invoices.status.failed} or {ui:invoices.status.rejected}, until they submit it. After that, an AP manager, CFO or admin corrects it or rejects it back. A clerk who changes an invoice someone else brought in is recorded on it, so they can never approve it later.'
			}
		]
	},
	{
		heading: 'Code it to the general ledger',
		blocks: [
			{
				type: 'p',
				text: 'Set the {ui:invoices.modal.field.glAccount}, plus cost center, department or project if you use them. If the vendor has approved invoices before, a {ui:invoices.modal.suggestions.title} panel shows what was used last time and how often. Nothing is filled in for you — click {ui:invoices.modal.suggestions.apply} on what you want, then save.'
			},
			{
				type: 'p',
				text: 'Once your chart of accounts is set up, codes are checked against your entity\'s active accounts. A code the AI suggested that isn\'t in your chart is dropped and flagged rather than kept.'
			}
		]
	},
	{
		heading: 'Fix the line items',
		blocks: [
			{
				type: 'steps',
				items: [
					'In {ui:invoices.modal.lineItems.title}, edit a line\'s description, quantity, unit price, tax, total or GL account, or click {ui:invoices.modal.lineItems.addLine}.',
					'Click {ui:invoices.modal.lineItems.save}.'
				]
			},
			{
				type: 'note',
				tone: 'caution',
				text: 'Changing line items never changes the invoice amount — that is the figure that gets paid, and only an explicit edit may move it. If the lines no longer add up to the amount, FeohLedger flags a [[payment-blocking-exception|line-total mismatch]], and the invoice can\'t be paid until the two agree or someone resolves the exception.'
			}
		]
	},
	{
		heading: 'Read the warnings',
		blocks: [
			{
				type: 'p',
				text: 'Warnings appear on the invoice and as an icon on its row in the list. They don\'t stop you saving; they tell you what to check.'
			},
			{
				type: 'list',
				items: [
					'**Duplicates** — the same invoice number from the same vendor, or a [[duplicate-invoice|near-identical invoice]] already on file.',
					'**Fraud signals** — a round amount, a future invoice date, a rush due date, a vendor using a personal email, a new vendor billing a large amount, a changed remit-to address, or an amount far above the vendor\'s usual.',
					'**Matching** — the invoice doesn\'t agree with its purchase order or what was received. See [[guide:match-invoices|Match invoices to purchase orders]].',
					'**Other checks** — prices above the vendor\'s usual, a contract that has expired or been exceeded, amounts that don\'t add up.'
				]
			},
			{
				type: 'note',
				tone: 'caution',
				text: 'A duplicate, a fraud signal or a line-total mismatch also opens an [[exception]] that keeps the invoice out of any payment run until someone resolves or dismisses it. That gives a person the final say before money leaves.'
			}
		]
	},
	{
		heading: 'See who did what, then send it on',
		blocks: [
			{
				type: 'p',
				text: 'The {ui:invoices.modal.activity.title} section lists every step on the invoice — reading, edits, approvals, rejections — with who did it and when. It is part of the [[audit-trail]] and can\'t be edited.'
			},
			{
				type: 'p',
				text: 'When the invoice is right, click {ui:invoices.modal.submit.forReview} (if your organization asks you to, pick the approver first). See [[guide:approve-invoices|Approve or reject invoices]].'
			}
		]
	}
];

export default sections;
