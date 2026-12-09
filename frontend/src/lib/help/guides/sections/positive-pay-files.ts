// The sections of the guide `positive-pay-files` (its id, title and summary are in ../payments.ts).
// Loaded on its own, by lib/help/guideSections.ts, so a /help page carries
// only the guide it shows (frontend/docs/help-centre.md § Bundles).
import type { GuideSection } from '../../types.ts';

const sections: GuideSection[] = [
	{
		heading: 'Why Positive Pay',
		blocks: [
			{
				type: 'p',
				text: '[[positive-pay|Positive Pay]] is a control at your bank. You send the bank a list of the checks you actually issued, and the bank refuses to clear any check that doesn\'t match it: an altered amount or a check you never wrote. For ACH, a separate file lists the vendors allowed to debit your account.'
			},
			{
				type: 'note',
				tone: 'role',
				text: 'Admins and AP managers generate files and process returns. CFOs can view and download files. AP clerks don\'t have access.'
			}
		]
	},
	{
		heading: 'Generate and send a file',
		blocks: [
			{
				type: 'steps',
				items: [
					'Execute the payment run that issues the checks, or record it as paid if you pay outside FeohLedger. A draft run hasn\'t issued anything, so only executed or recorded runs can be picked.',
					'Open [[page:/positive-pay]] and click {ui:positivePay.action.generate}.',
					'Choose the file type: {ui:positivePay.modal.fileType.checkIssue} or {ui:positivePay.modal.fileType.achAuthorization}.',
					'For a check-issue file, pick the {ui:positivePay.modal.paymentRun}. Choose the {ui:positivePay.modal.bankFormat} your bank expects.',
					'Click {ui:positivePay.modal.generate}, open the file, and use {ui:positivePay.modal.download} to save it for upload to your bank.'
				]
			},
			{
				type: 'note',
				tone: 'tip',
				text: 'Generating the same run in the same format again returns the existing file instead of a second copy.'
			},
			{
				type: 'note',
				tone: 'caution',
				text: 'The file contains full bank account numbers, because the bank needs them. Store and send it as carefully as you would any banking document. FeohLedger deletes the stored file after a retention period (one month by default) but keeps the record that it existed.'
			}
		]
	},
	{
		heading: 'Process the bank\'s return',
		blocks: [
			{
				type: 'p',
				text: 'When the bank reports which checks were presented, record them so FeohLedger can compare them with what you issued.'
			},
			{
				type: 'steps',
				items: [
					'Open the check-issue file on [[page:/positive-pay]].',
					'Under {ui:positivePay.modal.processReturn}, paste the presented items, one per line as check number, amount.',
					'Click {ui:positivePay.modal.processReturnAction}.'
				]
			},
			{
				type: 'p',
				text: 'An altered check (right number, wrong amount) raises a fraud-flag [[exception]] on its invoice. A check you never issued raises a fraud flag of its own on [[page:/exceptions]]. A fraud flag on an invoice blocks it from further payment runs until someone resolves it.'
			}
		]
	}
];

export default sections;
