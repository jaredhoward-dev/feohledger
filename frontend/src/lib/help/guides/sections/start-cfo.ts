// The sections of the guide `start-cfo` (its id, title and summary are in ../start.ts).
// Loaded on its own, by lib/help/guideSections.ts, so a /help page carries
// only the guide it shows (frontend/docs/help-centre.md § Bundles).
import type { GuideSection } from '../../types.ts';

const sections: GuideSection[] = [
	{
		heading: 'What your role covers',
		blocks: [
			{
				type: 'p',
				text: 'As CFO you are the senior sign-off. You approve high-value invoices and payment runs that cross your organization\'s thresholds, can void a payment when something has gone wrong, own budgets, and watch cash, spend and liabilities.'
			},
			{
				type: 'p',
				text: 'You will spend most of your time in [[page:/]], [[page:/cfo]], [[page:/payments]], [[page:/budgets]], [[page:/reports]] and the [[page:/audit]].'
			}
		]
	},
	{
		heading: 'A path through your first week',
		blocks: [
			{
				type: 'steps',
				items: [
					'Read [[guide:getting-around|Getting around FeohLedger]] and set up two-factor sign-in with [[guide:secure-your-account|Secure your account]].',
					'Read [[guide:segregation-of-duties|Segregation of duties]] to see which sign-offs land with you and why.',
					'Approve the invoices that need you on [[page:/invoices]]. If your workflow sets a CFO approval amount, invoices above it can only be approved by someone with the CFO role. {ui:invoices.filter.myApprovals} narrows the list to the invoices waiting for your decision. See [[guide:approve-invoices|Approve invoices]].',
					'On the {ui:payments.tab.runs} tab of [[page:/payments]], open any run marked {ui:paymentRuns.runDetail.awaitingCfo} and use {ui:paymentRuns.runDetail.approveAsCfo}. Approving moves no money; execution is a separate step. See [[guide:run-payments|Run payments]].',
					'Learn when and how to reverse a payment: [[guide:void-payment|Void a payment]].',
					'Review cash, spend and aging on [[page:/cfo]] and build the views you need: [[guide:reports-and-analytics|Reports and analytics]].',
					'Set spending limits on [[page:/budgets]]: [[guide:manage-budgets|Manage budgets]].',
					'Use [[page:/audit]] and [[page:/admin/access-review]] for audit evidence: [[guide:audit-and-compliance|Audit and compliance]].'
				]
			}
		]
	},
	{
		heading: 'Controls that apply to you too',
		blocks: [
			{
				type: 'note',
				tone: 'caution',
				text: 'You cannot CFO-approve or execute a payment run you created yourself, and segregation rules on invoices apply to you as to anyone else. A sign-off you can give yourself is not a sign-off.'
			},
			{
				type: 'note',
				tone: 'role',
				text: 'Exceptions, vendor bank-detail approvals and vendor maintenance are handled by AP managers and admins, and [[page:/exceptions]] and [[page:/vendors/change-requests]] do not appear in your sidebar. Workflows, users and organization settings belong to the admin.'
			}
		]
	}
];

export default sections;
