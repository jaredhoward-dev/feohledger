// The sections of the guide `match-invoices` (its id, title and summary are in ../invoices.ts).
// Loaded on its own, by lib/help/guideSections.ts, so a /help page carries
// only the guide it shows (frontend/docs/help-centre.md § Bundles).
import type { GuideSection } from '../../types.ts';

const sections: GuideSection[] = [
	{
		heading: 'How an invoice gets matched',
		blocks: [
			{
				type: 'p',
				text: 'When an invoice carries a PO number, FeohLedger finds that [[purchase-order]] in the same entity and compares them. How far the check goes depends on what exists:'
			},
			{
				type: 'list',
				items: [
					'[[two-way-match|Two-way]] — the invoice against the purchase order: vendor and amount.',
					'[[three-way-match|Three-way]] — adds the [[goods-receipt]]: were the quantities billed actually delivered?',
					'[[four-way-match|Four-way]] — adds a [[quality-inspection]]: were the goods delivered actually accepted?'
				]
			},
			{
				type: 'p',
				text: 'There is nothing to start — matching runs on its own when the invoice is read and again whenever it is corrected.'
			}
		]
	},
	{
		heading: 'Read the match on an invoice',
		blocks: [
			{
				type: 'p',
				text: 'Open the invoice and find the {ui:invoices.modal.poMatch.title} panel. It shows the PO number, the PO total, the {ui:invoices.modal.poMatch.variance} and one of these results:'
			},
			{
				type: 'list',
				items: [
					'{ui:invoices.modal.poMatch.matched} — the amounts agree within your [[match-tolerance]].',
					'{ui:invoices.modal.poMatch.mismatch} — the amount is outside tolerance, the currencies differ, or a quality inspection failed.',
					'{ui:invoices.modal.poMatch.partial} — only part of the order has been received or accepted so far.',
					'{ui:invoices.modal.poMatch.notFound} — no purchase order with that number exists in this entity.'
				]
			},
			{
				type: 'p',
				text: 'Tolerance is 5% unless your organization has set its own, and it can be tighter for particular vendors or GL accounts. Receiving more than was ordered is flagged even when the amount matches.'
			}
		]
	},
	{
		heading: 'When it doesn\'t match',
		blocks: [
			{
				type: 'steps',
				items: [
					'Check the PO number on the invoice first. A typo is the most common cause of {ui:invoices.modal.poMatch.notFound}.',
					'For an amount difference, compare the invoice with the order in [[page:/purchase-orders]]. Correct the invoice if it was read wrongly; otherwise query the vendor.',
					'For a partial receipt, check [[page:/goods-receipts]]. If the rest of the goods are on their way, the match updates once they are received.',
					'A mismatch that could over-pay (no PO found, a different currency, or billing above the PO or above what has been received, beyond tolerance) also opens a {ui:exceptions.type.poMismatch} exception, which holds payment. It lifts by itself once the goods are received or the invoice is corrected; otherwise resolve it with a note once you have settled the difference. See [[guide:work-exceptions|Work the exceptions queue]].'
				]
			}
		]
	},
	{
		heading: 'Record a quality inspection',
		blocks: [
			{
				type: 'steps',
				items: [
					'Open [[page:/goods-receipts]] and the {ui:goodsReceipts.tabs.inspections} tab.',
					'Click {ui:goodsReceipts.inspections.action.record}, choose the receipt, and record pass, fail or partial. For partial, enter how much was accepted.'
				]
			},
			{
				type: 'p',
				text: 'A pass leaves the match alone. A fail turns it into a mismatch and opens a {ui:exceptions.type.qualityHold} exception; a partial acceptance records the quantity accepted. Whether an inspection is required at all depends on your organization\'s settings, the vendor and the GL account.'
			},
			{
				type: 'note',
				tone: 'role',
				text: 'Admins and AP managers record inspections. Everyone can see them.'
			}
		]
	}
];

export default sections;
