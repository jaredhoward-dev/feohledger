// The sections of the guide `recurring-invoices` (its id, title and summary are in ../invoices.ts).
// Loaded on its own, by lib/help/guideSections.ts, so a /help page carries
// only the guide it shows (frontend/docs/help-centre.md § Bundles).
import type { GuideSection } from '../../types.ts';

const sections: GuideSection[] = [
	{
		heading: 'Create a template',
		blocks: [
			{
				type: 'p',
				text: 'A [[recurring-invoice]] template holds everything about a predictable bill — vendor, amount, currency, coding and schedule — so you don\'t upload and check the same invoice every month.'
			},
			{
				type: 'steps',
				items: [
					'Open [[page:/recurring]] and click {ui:recurring.action.new}.',
					'Give it a name, choose the vendor and enter the amount and currency.',
					'Add the GL account and any cost center, department, project, PO number or payment terms. Every invoice it generates carries them.',
					'Set the {ui:recurring.modal.field.cadence} ({ui:recurring.cadence.monthly}, {ui:recurring.cadence.quarterly} or {ui:recurring.cadence.annual}), the {ui:recurring.modal.field.dayOfPeriod}, and a {ui:recurring.modal.field.startDate}. Add an {ui:recurring.modal.field.endDate} if the agreement ends.',
					'Click {ui:recurring.modal.create}.'
				]
			},
			{
				type: 'note',
				tone: 'role',
				text: 'Admins and AP managers manage templates. Everyone else can view them.'
			}
		]
	},
	{
		heading: 'How invoices are generated',
		blocks: [
			{
				type: 'p',
				text: 'On each run date FeohLedger generates that period\'s invoice and sends it straight to {ui:invoices.status.readyForReview} — it is already coded, so there is nothing to read. It never generates the same period twice, and it never pays anything: the invoice still needs approval and a payment run like any other.'
			},
			{
				type: 'list',
				items: [
					'Open a template to see its {ui:recurring.modal.upcoming.title} and its {ui:recurring.modal.history.title}.',
					'{ui:recurring.row.generateNow} creates this period\'s invoice immediately, for example when the bill is due early.'
				]
			},
			{
				type: 'note',
				tone: 'caution',
				text: 'Whoever generates the invoice, wrote the template, or later changed its vendor, amount, currency, coding or schedule can\'t approve the invoices it produces. A standing instruction is still a bill someone raised, so a second person signs it off.'
			}
		]
	},
	{
		heading: 'Pause, resume or end',
		blocks: [
			{
				type: 'list',
				items: [
					'{ui:recurring.row.pause} stops generation for now; {ui:recurring.row.resume} starts it again.',
					'{ui:recurring.row.end} stops the template for good. It can\'t be restarted.',
					'After the end date, the template generates nothing.'
				]
			},
			{
				type: 'p',
				text: 'If a template is missing its vendor or amount, it can\'t generate, and its row shows {ui:recurring.skip.pill}. Fill in what is missing. After three missed periods in a row it is paused automatically.'
			}
		]
	},
	{
		heading: 'When the real bill differs',
		blocks: [
			{
				type: 'p',
				text: 'If an invoice from that vendor arrives for a different amount than the template — a price rise, an extra seat — it is flagged with a warning for the reviewer. Set how much difference is acceptable with {ui:recurring.modal.field.varianceTolerance}; leave it empty to use your organization\'s default. The flag is advice, not a block: the reviewer decides.'
			}
		]
	}
];

export default sections;
