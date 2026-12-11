// The sections of the guide `how-matching-works` (its id, title and summary are in ../concepts.ts).
// Loaded on its own, by lib/help/guideSections.ts, so a /help page carries
// only the guide it shows (frontend/docs/help-centre.md § Bundles).
import type { GuideSection } from '../../types.ts';

const sections: GuideSection[] = [
	{
		heading: 'Two-, three- and four-way matching',
		blocks: [
			{
				type: 'p',
				text: 'Matching checks that you are only paying for what was ordered and delivered. When an invoice carries a PO number, FeohLedger finds that [[purchase-order]] and compares them automatically, and it re-checks whenever the invoice changes. How far the comparison goes depends on what documents exist:'
			},
			{
				type: 'list',
				items: [
					'[[two-way-match|Two-way]]: the invoice against the PO. Does the amount agree, within tolerance?',
					'[[three-way-match|Three-way]]: adds the [[goods-receipt|goods receipts]] booked against the PO. Have the quantities actually arrived? Several deliveries against one PO are added together.',
					'[[four-way-match|Four-way]]: adds a [[quality-inspection]]. Did the goods that arrived pass inspection? Inspections are recorded on [[page:/goods-receipts]].'
				]
			},
			{
				type: 'diagram',
				id: 'three-way-match',
				caption:
					'Each variant adds one document to the comparison. Whatever the variant, the result is either a match the approver sees, or a mismatch that flags the invoice and opens an [[exception]] for someone to work.'
			},
			{
				type: 'p',
				text: 'Matching only looks at POs and receipts belonging to the invoice\'s own entity. Two subsidiaries that both use a number like PO-1001 can never be matched against each other\'s orders.'
			}
		]
	},
	{
		heading: 'Reading the match result',
		blocks: [
			{
				type: 'p',
				text: 'The invoice shows a {ui:invoices.modal.poMatch.title} panel with one of these results:'
			},
			{
				type: 'list',
				items: [
					'{ui:invoices.modal.poMatch.matched}: the PO was found and the amounts agree within tolerance (and, where receipts exist, everything ordered has arrived).',
					'{ui:invoices.modal.poMatch.mismatch}: the amounts differ by more than the tolerance, the invoice and PO are in different currencies, or the goods failed inspection.',
					'{ui:invoices.modal.poMatch.partial}: only part of the order has been received, or inspection accepted only part of it.',
					'{ui:invoices.modal.poMatch.notFound}: the invoice names a PO number that does not exist in this entity. An invoice with no PO number is simply not matched.'
				]
			},
			{
				type: 'p',
				text: 'The [[match-tolerance]] is 5% unless your organization has changed it, and an administrator can set a different one for particular vendors or GL accounts under {ui:org.section.matchRules}. An invoice and a PO in different currencies are never treated as a match, because comparing euros with dollars at face value would mean nothing.'
			}
		]
	},
	{
		heading: 'When something does not match',
		blocks: [
			{
				type: 'p',
				text: 'A mismatch adds a warning to the invoice. When paying it could pay more than the purchase order supports, it also opens a {ui:exceptions.type.poMismatch} [[payment-blocking-exception]]: the PO can\'t be found, has been cancelled, hasn\'t been issued in your accounting system yet, or its total couldn\'t be confirmed when it was last synced from there; the currencies differ; or the invoice bills more than the PO, or more than has been received so far, by more than your tolerance. Billing less than the PO (the first invoice on a split order, say) and differences inside the tolerance stay warnings and don\'t hold payment. Receiving more than was ordered is flagged as a warning even when the amount agrees, because extra quantities are how an invoice for goods nobody authorized gets a receipt to support it. A failed inspection, or a missing one when your organization requires inspections, opens a {ui:exceptions.type.qualityHold}, which also holds payment.'
			},
			{
				type: 'p',
				text: 'Match results inform the reviewer; they do not decide on their own. A reviewer sees the result before approving. A held invoice is released when someone resolves the exception, or on its own once the missing receipts or a passing inspection arrive and the check no longer finds a problem. A pass or a receipt that someone who entered, shaped or approved the invoice typed in by hand doesn\'t release it on its own, and those people can\'t clear the hold from the exceptions queue either; another person has to. Some PO mismatches can be worked by an AI exception agent if your organization has enabled them. See [[guide:ai-in-feohledger|AI in FeohLedger]].'
			},
			{
				type: 'note',
				tone: 'tip',
				text: 'Most mismatches come from a PO that was changed after the invoice was issued, or a receipt that has not been booked yet. Check [[page:/purchase-orders]] and [[page:/goods-receipts]] before rejecting the invoice.'
			}
		]
	}
];

export default sections;
