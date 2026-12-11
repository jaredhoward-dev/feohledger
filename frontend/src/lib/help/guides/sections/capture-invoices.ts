// The sections of the guide `capture-invoices` (its id, title and summary are in ../invoices.ts).
// Loaded on its own, by lib/help/guideSections.ts, so a /help page carries
// only the guide it shows (frontend/docs/help-centre.md § Bundles).
import type { GuideSection } from '../../types.ts';

const sections: GuideSection[] = [
	{
		heading: 'Upload invoice files',
		blocks: [
			{
				type: 'steps',
				items: [
					'Open [[page:/invoices]].',
					'Click {ui:invoices.action.upload} and pick one or more files, or drop them on the list. PDF, PNG, JPEG and TIFF files are accepted, and XML e-invoices, up to 25 MB each. A photo or scan of a paper invoice is read just like a PDF.',
					'Each file becomes its own invoice and starts at {ui:invoices.status.pending} while FeohLedger reads it.',
					'To key in an invoice by hand instead, use {ui:invoices.action.create}.'
				]
			},
			{
				type: 'p',
				text: 'A structured [[e-invoice]] that arrives as a PDF (Factur-X or ZUGFeRD, which carry the invoice data inside the file) is read directly from that data rather than by AI, so every field comes through exactly.'
			},
			{
				type: 'note',
				tone: 'role',
				text: 'Admins, AP managers, CFOs and AP clerks can upload and create invoices. An invoice an AP clerk brings in always goes to a person for approval, even if your workflow would otherwise approve it automatically, and the clerk can never approve it themselves.'
			}
		]
	},
	{
		heading: 'Let vendors email invoices to you',
		blocks: [
			{
				type: 'p',
				text: 'With [[email-intake]], your organization gets a private address. Every PDF, image or XML e-invoice attached to an email sent there becomes an invoice and goes through the same reading and approval as an upload. The email body is kept as the invoice description.'
			},
			{
				type: 'steps',
				items: [
					'An admin opens [[page:/organization]] and finds the {ui:org.section.emailIntake} section.',
					'If there is no address yet, click {ui:org.emailIntake.generate}.',
					'Copy the {ui:org.emailIntake.addressLabel} and give it to your vendors.',
					'Anyone who enters invoices also finds the address on [[page:/invoices]], beside {ui:invoices.action.upload}, so a clerk forwarding a client’s bills never has to open settings.'
				]
			},
			{
				type: 'note',
				tone: 'caution',
				text: 'Treat the address like a password. Anything sent to it lands in your AP queue, and vendors get no reply. If it leaks, an admin clicks {ui:org.emailIntake.rotate}: the old address stops working immediately, so tell your vendors the new one straight away.'
			}
		]
	},
	{
		heading: 'Import open AP from a spreadsheet',
		blocks: [
			{
				type: 'p',
				text: 'When you move to FeohLedger, {ui:invoices.action.importCsv} loads your existing invoices from a CSV file. Each row needs an invoice number, a vendor and an amount; vendors that don\'t exist yet are created as unverified.'
			},
			{
				type: 'list',
				items: [
					'Import invoices that still need paying as {ui:invoices.status.new}, so they go through approval like any other invoice.',
					'Import history that was already settled in your old system as done or paid, so it never re-enters the approval queue.',
					'You can\'t import an invoice straight into an approved or scheduled state — that would skip the second pair of eyes.',
					'The import attaches no files and runs no AI reading. You are recorded as the person who added each invoice, so you can\'t approve them yourself.'
				]
			},
			{
				type: 'note',
				tone: 'role',
				text: 'Admins, AP managers and AP clerks can import. An AP clerk can import only open invoices ({ui:invoices.status.new} or {ui:invoices.status.rejected}); rows that record past payments (paid or done, which is also what a blank status means) are refused for them. CFOs can\'t import.'
			}
		]
	},
	{
		heading: 'Other ways invoices arrive',
		blocks: [
			{
				type: 'list',
				items: [
					'**Supplier portal** — invite a vendor from [[page:/vendors]] with {ui:vendors.row.invite}. They can then upload their own invoices through the [[supplier-portal]], and see why one was rejected so they can send a corrected copy.',
					'**PEPPOL** — if your organization is connected to the [[peppol]] network, e-invoices sent to you that way arrive in the queue on their own.',
					'**Recurring templates** — fixed bills like rent can be generated on a schedule. See [[guide:recurring-invoices|Set up recurring invoices]].'
				]
			}
		]
	},
	{
		heading: 'What happens next',
		blocks: [
			{
				type: 'diagram',
				id: 'capture-channels',
				caption:
					'Uploads, emailed invoices and supplier-portal submissions are read by [[extraction]]; a [[peppol|PEPPOL]] e-invoice is read from its own data. A CSV import arrives already typed in, so nothing is read; its [[duplicate-invoice|duplicate]] and fraud checks run as it’s imported. Rows imported as already paid or done are history and aren’t checked.'
			},
			{
				type: 'p',
				text: 'FeohLedger reads the invoice ([[extraction]]): vendor, amounts, dates, line items and a suggested [[gl-coding|GL code]], each with a [[confidence-score]]. It matches the vendor, checks the invoice against its purchase order if it has one, and looks for duplicates and fraud signals. The invoice then moves to {ui:invoices.status.readyForReview}.'
			},
			{
				type: 'p',
				text: 'If your organization has switched on auto-approval for high-confidence invoices, some may go straight to {ui:invoices.status.approved}, but never one above the amount that needs a CFO.'
			}
		]
	},
	{
		heading: 'When an invoice cannot be read',
		blocks: [
			{
				type: 'p',
				text: 'If reading fails, the invoice shows {ui:invoices.status.failed} and a message says why, for example that the file is empty, too large for the AI to read, or could not be read as an invoice, or that the AI service could not be reached. Click **Show** on the message to jump to the entry in the invoice’s activity log.'
			},
			{
				type: 'list',
				items: [
					'For a temporary problem, such as the AI service being unreachable or taking too long, open the invoice and click {ui:invoices.modal.reExtract} a little later.',
					'For a file the AI cannot read, type the details in yourself. Your first save turns the invoice into a draft ({ui:invoices.status.new}); click {ui:invoices.modal.submit.forReview} when it is complete.',
					'If the message says the AI provider is not set up correctly, ask an admin to check {ui:org.section.extraction} in the organization settings.'
				]
			},
			{
				type: 'note',
				tone: 'tip',
				text: 'When your plan’s monthly allowance of AI-read invoices is used up, reading pauses instead of failing: new invoices arrive at {ui:invoices.status.new} with a warning, ready to be keyed in by hand. See [[guide:manage-subscription|Manage your FeohLedger subscription]].'
			}
		]
	}
];

export default sections;
