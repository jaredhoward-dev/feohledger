// The sections of the guide `submit-expenses` (its id, title and summary are in ../vendors.ts).
// Loaded on its own, by lib/help/guideSections.ts, so a /help page carries
// only the guide it shows (frontend/docs/help-centre.md § Bundles).
import type { GuideSection } from '../../types.ts';

const sections: GuideSection[] = [
	{
		heading: 'Log your expenses',
		blocks: [
			{
				type: 'steps',
				items: [
					'Open [[page:/expenses]] and, on the {ui:expenses.tab.expenses} tab, select {ui:expenses.action.newExpense}.',
					'Fill in the {ui:expenseModal.field.date}, {ui:expenseModal.field.merchant}, {ui:expenseModal.field.category}, {ui:expenseModal.field.amount} and {ui:expenseModal.field.currency}, and choose the {ui:expenseModal.field.paymentMethod}. For a car trip, enter the {ui:expenseModal.field.mileageMiles}; the amount is checked against your policy\'s mileage rate.',
					'Under {ui:expenseModal.receipt.title}, select {ui:expenseModal.receipt.attach} and add a photo or PDF of the receipt.',
					'Select {ui:expenseModal.create}.'
				]
			}
		]
	},
	{
		heading: 'Get pre-approval when policy needs it',
		blocks: [
			{
				type: 'p',
				text: 'Your organization\'s expense policies (the {ui:expenses.tab.policies} tab) can require a receipt above one amount and a pre-approval above another. Ask before you spend: on the {ui:expenses.tab.preapprovals} tab, select {ui:expenses.action.newRequest}, then describe the spend and its estimated amount. An admin or AP manager other than you approves or rejects it.'
			}
		]
	},
	{
		heading: 'Group them into a report and submit',
		blocks: [
			{
				type: 'steps',
				items: [
					'On the {ui:expenses.tab.reports} tab, select {ui:expenses.action.newReport}, give it a title and select {ui:expenses.newReport.create}.',
					'Open the report. In {ui:expenses.reports.attachLabel}, search for one of your expenses by merchant, description or category, pick it, and select {ui:expenses.reports.attach}. The list shows only your own expenses that are not on a report yet. The total adds up the lines, converting any foreign-currency line into the report\'s currency.',
					'To add several at once, tick them on the {ui:expenses.tab.expenses} tab, choose the report under {ui:expenses.bulk.chooseReport} in the bar that appears, and select **Add to report**. If any one of them can\'t go on the report, none is added and the message says why.',
					'Select {ui:expenses.reports.submit}.'
				]
			},
			{
				type: 'note',
				tone: 'caution',
				text: 'Submission is refused while a line is missing a receipt your policy requires, or needs a pre-approval you don\'t have. You\'ll see {ui:expenses.reports.submitBlocked} followed by the problems. Once submitted, the report and its lines are locked, so the total the approver signs off is the total that gets paid.'
			},
			{
				type: 'p',
				text: 'Only you can add lines to, edit or submit a report you created, whatever your role.'
			}
		]
	},
	{
		heading: 'Approve or reject a report',
		blocks: [
			{
				type: 'steps',
				items: [
					'On the {ui:expenses.tab.reports} tab, open a report in {ui:expenses.reports.status.submitted}.',
					'Check each line, its receipt and any policy warnings.',
					'Select {ui:expenses.reports.approve}, or {ui:expenses.reports.reject} with a reason. Rejecting sends the lines back to {ui:expenses.status.draft} so the owner can fix them and report them again.'
				]
			},
			{
				type: 'note',
				tone: 'caution',
				text: 'You can\'t approve your own report. A report above your organization\'s [[cfo-gate|CFO threshold]] can only be approved by a CFO or admin. The threshold is compared in your reporting currency, so filing in a different currency doesn\'t avoid it.'
			},
			{
				type: 'note',
				tone: 'role',
				text: 'Admins, AP managers and AP clerks log expenses and submit reports. Admins, AP managers and CFOs approve reports; admins and AP managers reject them, decide pre-approvals and manage policies. CFOs can view everything here but not create expenses.'
			}
		]
	}
];

export default sections;
