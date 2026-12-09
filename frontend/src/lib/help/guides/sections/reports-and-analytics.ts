// The sections of the guide `reports-and-analytics` (its id, title and summary are in ../payments.ts).
// Loaded on its own, by lib/help/guideSections.ts, so a /help page carries
// only the guide it shows (frontend/docs/help-centre.md § Bundles).
import type { GuideSection } from '../../types.ts';

const sections: GuideSection[] = [
	{
		heading: 'The dashboard',
		blocks: [
			{
				type: 'p',
				text: 'The [[page:/]] starts with {ui:dashboard.todo.heading}: the bills waiting for your approval or another approver\'s, bills that could not be read or sent, and exceptions that need a decision, each a link to the list that holds them. Below it is the state of your payables: {ui:dashboard.kpi.invoices}, {ui:dashboard.kpi.totalAmount} (what the bills add up to, leaving out rejected bills, bills that could not be read and were never approved, and suspected duplicates), {ui:dashboard.kpi.paid}, {ui:dashboard.kpi.pending}, {ui:dashboard.kpi.touchlessRate}, open {ui:dashboard.kpi.exceptions} and {ui:dashboard.kpi.staleApprovals}, plus charts for the {ui:dashboard.chart.pipeline}, {ui:dashboard.chart.aging} (approved bills not yet paid, by how overdue they are), {ui:dashboard.chart.topVendors} and early-payment discounts.'
			},
			{
				type: 'list',
				items: [
					'All totals are shown in your organization\'s [[reporting-currency]]. Amounts in other currencies are converted at the rate locked on each invoice. A bill with no rate yet is added to {ui:dashboard.kpi.totalAmount} at its own amount, and a payment with no rate is left out of {ui:dashboard.kpi.paid} and {ui:dashboard.kpi.pending}; either way a line under the figures says how many.',
					'If your organization has several [[entity|entities]], the figures follow the entity selected in the sidebar.'
				]
			}
		]
	},
	{
		heading: 'Cash-flow analytics (for CFOs and admins)',
		blocks: [
			{
				type: 'p',
				text: '[[page:/cfo]] looks ahead at what you will pay out:'
			},
			{
				type: 'list',
				items: [
					'Projected outflows by day, week or month, split into {ui:cfo.kpi.committed} (approved and later) and {ui:cfo.kpi.pipeline}.',
					'{ui:cfo.position.title}: enter an {ui:cfo.control.openingBalance} and an optional {ui:cfo.control.minBalance} to see your running balance and any period that drops below it.',
					'{ui:cfo.whatif.title}: what paying early, on time or late does to outflow and discounts.',
					'{ui:cfo.budgets.title} across the organization, and {ui:cfo.forecastVariance.title} for months you have entered a forecast for.',
					'{ui:cfo.exportCsv} downloads the forecast.'
				]
			}
		]
	},
	{
		heading: 'Build your own report',
		blocks: [
			{
				type: 'steps',
				items: [
					'Open [[page:/reports]] and pick a {ui:reports.dataSource}: {ui:reports.source.invoices}, {ui:reports.source.payments}, {ui:reports.source.vendors} or {ui:reports.source.expenses}.',
					'Add {ui:reports.dims.title} dimensions, at least one measure (a sum, count or average), and any filters.',
					'Click {ui:reports.action.run}.',
					'Click {ui:reports.action.save} to keep it. A saved report can be run again or exported with {ui:reports.action.exportCsv} or {ui:reports.action.exportPdf}.'
				]
			},
			{
				type: 'note',
				tone: 'tip',
				text: 'Money measures are always grouped by currency, so a report never adds dollars and euros together.'
			},
			{
				type: 'note',
				tone: 'role',
				text: 'Everyone can run reports and open saved ones. Admins, AP managers and CFOs can save, change and delete them.'
			}
		]
	},
	{
		heading: 'Scheduled reports and 1099s',
		blocks: [
			{
				type: 'p',
				text: '{ui:scheduledReports.heading}, at the bottom of [[page:/cfo]], emails a report (AP aging snapshot, cash-flow forecast, invoice, payment or expense register, or vendor spend) daily, weekly or monthly to up to 20 recipients. A schedule always covers the whole organization, not just one entity. A schedule that keeps failing stops itself and says why. CFOs can see schedules; only admins can create or change them.'
			},
			{
				type: 'p',
				text: '[[page:/tax]] lists each vendor\'s payments for the tax year and flags the ones that need a [[form-1099]]. Filters highlight vendors that are {ui:tax.filter.missingW9}, {ui:tax.filter.tinUnverified}, or {ui:tax.filter.needsReview}: paid, but with no W-9 or 1099 classification on file, so FeohLedger can\'t tell whether they need a 1099. Suppliers you invite to the portal can upload their own W-9. Card payments are left out, because the card processor reports those on a 1099-K.'
			},
			{
				type: 'steps',
				items: [
					'Pick the {ui:tax.taxYear} and work through the vendors that need attention.',
					'Use {ui:tax.action.manage} on a vendor to record their W-9, verify their TIN or download a working-copy 1099 PDF.',
					'When the year is complete, click {ui:tax.fileButton}, choose the form, and confirm.'
				]
			},
			{
				type: 'note',
				tone: 'caution',
				text: 'E-filing sends the forms to the IRS and can\'t be undone, which is why it asks you to confirm twice. Admins and AP managers can manage vendors and file. CFOs can view the page. E-filing only reaches the IRS if your organization has set up an e-filing provider.'
			}
		]
	}
];

export default sections;
