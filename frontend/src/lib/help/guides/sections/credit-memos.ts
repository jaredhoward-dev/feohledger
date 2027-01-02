// The sections of the guide `credit-memos` (its id, title and summary are in ../invoices.ts).
// Loaded on its own, by lib/help/guideSections.ts, so a /help page carries
// only the guide it shows (frontend/docs/help-centre.md § Bundles).
import type { GuideSection } from '../../types.ts';

const sections: GuideSection[] = [
	{
		heading: 'Create a credit memo',
		blocks: [
			{
				type: 'p',
				text: 'A [[credit-memo]] records money a vendor owes you back — a return, an overcharge, a rebate. Once applied to an unpaid invoice, the payment for that invoice is reduced by the credit.'
			},
			{
				type: 'steps',
				items: [
					'Open [[page:/credit-memos]] and click {ui:creditMemos.new}.',
					'Choose the vendor and enter the memo number, amount, currency and reason.',
					'Optionally pick an invoice under {ui:creditMemos.createModal.invoice} to apply the credit straight away, or leave it as {ui:creditMemos.createModal.noInvoice}.',
					'Click {ui:creditMemos.createModal.create}. An unapplied memo is {ui:creditMemos.status.open}.'
				]
			},
			{
				type: 'p',
				text: 'The same vendor, memo number and amount can be recorded only once, so a credit is never taken twice. To spread one credit note over two invoices, record a memo for each part; two equal parts need different numbers.'
			},
			{
				type: 'note',
				tone: 'role',
				text: 'Admins and AP managers create, apply, edit and void credit memos. Everyone else can view them.'
			}
		]
	},
	{
		heading: 'Apply it to an invoice',
		blocks: [
			{
				type: 'steps',
				items: [
					'Find the open memo and click {ui:creditMemos.row.apply}.',
					'Pick the invoice. The list only offers invoices that can take this credit.',
					'Confirm. The memo becomes {ui:creditMemos.status.applied}.'
				]
			},
			{
				type: 'p',
				text: 'An invoice can take a credit only when it is from the same vendor, in the same entity and the same currency, isn\'t yet paid or closed, has no payment already sent and no virtual card out, and has at least the memo\'s amount still uncredited. Credits can never add up to more than the invoice.'
			},
			{
				type: 'note',
				tone: 'caution',
				text: 'Once a credit is applied, FeohLedger refuses invoice edits that would break it — changing the vendor or currency, or lowering the amount below the credits already applied. Otherwise one vendor\'s credit could end up reducing another vendor\'s payment.'
			}
		]
	},
	{
		heading: 'Correct or void a memo',
		blocks: [
			{
				type: 'list',
				items: [
					'{ui:creditMemos.row.edit} — fix an open memo that has never been applied. Every change is recorded.',
					'{ui:creditMemos.row.void} — cancel an open memo you no longer need. Click once, then {ui:creditMemos.row.confirm}.',
					'An applied memo can\'t be edited or voided. It has already changed what the vendor is owed, so it stays as it is for the audit record.'
				]
			},
			{
				type: 'note',
				tone: 'tip',
				text: 'If the list says no invoice can take the credit, the vendor has no invoice in that currency that is still to be paid with enough left — keep the memo open for their next invoice.'
			}
		]
	}
];

export default sections;
