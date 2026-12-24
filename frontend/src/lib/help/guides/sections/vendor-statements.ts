// The sections of the guide `vendor-statements` (its id, title and summary are in ../payments.ts).
// Loaded on its own, by lib/help/guideSections.ts, so a /help page carries
// only the guide it shows (frontend/docs/help-centre.md § Bundles).
import type { GuideSection } from '../../types.ts';

const sections: GuideSection[] = [
	{
		heading: 'Start a reconciliation',
		blocks: [
			{
				type: 'p',
				text: 'Vendor statement reconciliation happens before money moves: does the supplier agree with you on which invoices are still open? (Bank reconciliation is the check after money moves.) Your side is every invoice from that vendor that isn\'t yet paid.'
			},
			{
				type: 'steps',
				items: [
					'Open [[page:/vendor-statements]] and click {ui:vendorStatements.new}.',
					'Choose the {ui:vendorStatements.modal.vendor} and enter the {ui:vendorStatements.modal.statementDate}, plus the supplier\'s {ui:vendorStatements.modal.statementReference} if it has one, and the {ui:vendorStatements.modal.currency}.',
					'Choose how the statement is arriving: {ui:vendorStatements.modal.intakeModePaste} (invoice number, date and amount per line) or {ui:vendorStatements.modal.intakeModeFile} as a CSV or PDF.',
					'Click {ui:vendorStatements.modal.reconcile}.'
				]
			},
			{
				type: 'note',
				tone: 'tip',
				text: 'A PDF statement is read by AI and only works if your organization has set this up. If the reader can\'t read a row without guessing, it skips the row and tells you how many it skipped. Upload a CSV if you need every line.'
			},
			{
				type: 'note',
				tone: 'role',
				text: 'Everyone can view reconciliations. Only admins and AP managers can create them and resolve lines.'
			}
		]
	},
	{
		heading: 'Read the results',
		blocks: [
			{
				type: 'p',
				text: 'Each statement line is matched to one of your invoices by invoice number first (spacing, dashes and capitals are ignored). If that fails, it is matched by an exact amount within a few days of the invoice date. Every line gets one of four results:'
			},
			{
				type: 'list',
				items: [
					'{ui:vendorStatements.classification.matched}: same invoice, amounts agree to the cent.',
					'{ui:vendorStatements.classification.amountMismatch}: same invoice, different amount. You need to act on this.',
					'{ui:vendorStatements.classification.missingOurSide}: the supplier billed it and you have no invoice. You need to act on this, because it is a payable you aren\'t tracking.',
					'{ui:vendorStatements.classification.missingTheirSide}: you have an open invoice the supplier didn\'t list, usually because of timing. This is for information only.'
				]
			}
		]
	},
	{
		heading: 'Clear the differences and check close readiness',
		blocks: [
			{
				type: 'steps',
				items: [
					'Chase each difference with the supplier or fix your own records, for example by capturing a missing invoice.',
					'Mark the line {ui:vendorStatements.modal.resolve} once it is sorted, or {ui:vendorStatements.modal.ignore} if it needs no action.',
					'When every line you need to act on is cleared, the reconciliation shows as resolved.'
				]
			},
			{
				type: 'p',
				text: 'The {ui:vendorStatements.kpi.closeReadiness} card looks at each vendor\'s latest reconciliation. A vendor whose unresolved differences add up to more than the materiality threshold blocks the period close until they are cleared. The threshold is shown on the card, which says whether it is the default or your workspace\'s own figure. An administrator sets that figure under {ui:org.section.closeMateriality} in {ui:org.title}. It is an amount of your reporting currency at the time it was set, and is converted into each statement\'s currency at the current exchange rate. A vendor whose statement is in a currency with no exchange rate blocks the close until a rate is available.'
			}
		]
	}
];

export default sections;
