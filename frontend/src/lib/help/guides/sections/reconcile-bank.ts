// The sections of the guide `reconcile-bank` (its id, title and summary are in ../payments.ts).
// Loaded on its own, by lib/help/guideSections.ts, so a /help page carries
// only the guide it shows (frontend/docs/help-centre.md § Bundles).
import type { GuideSection } from '../../types.ts';

const sections: GuideSection[] = [
	{
		heading: 'Import a statement',
		blocks: [
			{
				type: 'steps',
				items: [
					'Download a CSV statement for the account from your bank.',
					'Open [[page:/bank-reconciliation]] and click {ui:bankRecon.action.import}.',
					'Fill in the {ui:bankRecon.import.account} (a label for the account, such as its last four digits), {ui:bankRecon.import.periodStart}, {ui:bankRecon.import.periodEnd} and {ui:bankRecon.import.currency}, and choose the {ui:bankRecon.import.file}.',
					'Click {ui:bankRecon.import.submit}. FeohLedger reads the debits and matches them to your payments straight away.'
				]
			},
			{
				type: 'note',
				tone: 'tip',
				text: 'Importing the same file twice opens the statement you already imported instead of creating a duplicate. Common bank column names (Date, Amount or Debit/Credit, Reference, Payee) are recognized automatically.'
			},
			{
				type: 'note',
				tone: 'role',
				text: 'Everyone can see reconciliation results. Only admins and AP managers can import, match, clear or delete.'
			}
		]
	},
	{
		heading: 'How lines are matched',
		blocks: [
			{
				type: 'list',
				items: [
					'{ui:bankRecon.method.provider_id}: the bank line carries the payment\'s own reference (trace, check or wire number). This match is certain.',
					'{ui:bankRecon.method.amount_date}: exactly one payment has that amount around that date.',
					'{ui:bankRecon.method.fuzzy_vendor}: only the payee name looks similar. This is marked {ui:bankRecon.state.suggested}, which is a guess, not a fact, until someone clicks {ui:bankRecon.action.confirmMatch} or {ui:bankRecon.action.clearMatch}.'
				]
			},
			{
				type: 'p',
				text: 'Knowing which payment a line belongs to isn\'t the same as the line reconciling. A line is a discrepancy, and is not counted as reconciled, when the bank took a different amount ({ui:bankRecon.method.amount_mismatch}), a different currency ({ui:bankRecon.method.currency_mismatch}), or took money for a payment FeohLedger shows as failed, voided or never sent ({ui:bankRecon.method.status_conflict}).'
			}
		]
	},
	{
		heading: 'Work the Outstanding tab',
		blocks: [
			{
				type: 'p',
				text: 'The {ui:bankRecon.tab.outstanding} tab is your month-end worksheet, across every statement you have imported. Each payment appears in exactly one list:'
			},
			{
				type: 'list',
				items: [
					'{ui:bankRecon.section.uncleared}: you sent it, but no bank line shows it yet. Payments in transit belong here. Use the age filter to find the old ones.',
					'{ui:bankRecon.section.unmatched}: money left the account with no payment of yours behind it. Investigate these first.',
					'{ui:bankRecon.section.discrepancies}: the payment was identified, but the bank line doesn\'t reconcile with it.'
				]
			},
			{
				type: 'steps',
				items: [
					'To match a line yourself, open its statement from the {ui:bankRecon.tab.statements} tab.',
					'Click {ui:bankRecon.action.match} on the line and pick the payment from the uncleared list.',
					'If the amounts disagree, the line stays linked and listed as a discrepancy, so the difference isn\'t lost.'
				]
			},
			{
				type: 'note',
				tone: 'tip',
				text: 'Bank reconciliation covers the whole organization and is not split by [[entity]], because a bank account is shared across your entities.'
			}
		]
	}
];

export default sections;
