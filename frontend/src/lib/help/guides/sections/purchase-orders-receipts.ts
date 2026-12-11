// The sections of the guide `purchase-orders-receipts` (its id, title and summary are in ../vendors.ts).
// Loaded on its own, by lib/help/guideSections.ts, so a /help page carries
// only the guide it shows (frontend/docs/help-centre.md § Bundles).
import type { GuideSection } from '../../types.ts';

const sections: GuideSection[] = [
	{
		heading: 'Where purchase orders come from',
		blocks: [
			{
				type: 'p',
				text: 'A [[purchase-order]] is the commitment an invoice is matched against. Purchase orders reach [[page:/purchase-orders]] in three ways: {ui:purchaseOrders.action.syncErp} pulls them from the system your organization has connected; converting an approved requisition creates one; and {ui:contracts.modal.lifecycle.createPo} creates one from a contract.'
			},
			{
				type: 'steps',
				items: [
					'Open [[page:/purchase-orders]]. Filter by {ui:purchaseOrders.filter.open}, {ui:purchaseOrders.filter.closed} or {ui:purchaseOrders.filter.cancelled}, or search by PO number.',
					'Open a purchase order to see its {ui:purchaseOrders.modal.lineItems} and its linked invoices, which are the invoices that quote this PO number.',
					'If a PO your vendor quotes isn\'t listed yet, ask an admin or AP manager to select {ui:purchaseOrders.action.syncErp}.'
				]
			}
		]
	},
	{
		heading: 'Record and check goods receipts',
		blocks: [
			{
				type: 'p',
				text: 'A [[goods-receipt]] records what was actually delivered against a purchase order. When an invoice\'s PO has receipts, matching compares the invoiced quantities with everything received, across every delivery. That is a [[three-way-match]]. Receipts can be recorded here, or arrive from another system; the receipt shows which.'
			},
			{
				type: 'steps',
				items: [
					'Open [[page:/goods-receipts]] and select {ui:goodsReceipts.record.action}.',
					'Search for the purchase order and pick it. Each line shows what was {ui:goodsReceipts.record.ordered}, {ui:goodsReceipts.record.alreadyReceived} and what is {ui:goodsReceipts.record.outstanding}.',
					'Enter {ui:goodsReceipts.record.thisDelivery} for each line that arrived. It starts at the outstanding quantity. Leave a line blank if it wasn\'t in this delivery, or enter 0 if it was expected but didn\'t come.',
					'Set the date it arrived and, if the supplier sent one, the {ui:goodsReceipts.record.number}. Then select {ui:goodsReceipts.record.submit}.'
				]
			},
			{
				type: 'p',
				text: 'Invoices that quote the PO are matched again straight away. An invoice that billed for more than had arrived is released once the rest is received, unless the receipt was recorded by someone who entered, shaped or approved that invoice; then someone else has to release it. Recording a receipt yourself also means you can\'t approve the invoices billed against it. Receiving more than is outstanding is allowed, but the match flags it as an over-receipt.'
			},
			{
				type: 'steps',
				items: [
					'To see a delivery, open it from the {ui:goodsReceipts.tabs.receipts} tab: the {ui:goodsReceipts.modal.lineItemsReceived} and any {ui:goodsReceipts.modal.inspections} recorded for it.',
					'To undo a receipt that was entered by mistake, open it and select {ui:goodsReceipts.modal.cancelReceipt}, then confirm. Matching stops counting it. Only receipts recorded in FeohLedger can be cancelled here.'
				]
			}
		]
	},
	{
		heading: 'Record a quality inspection',
		blocks: [
			{
				type: 'p',
				text: 'For regulated or high-spec goods, receiving them isn\'t enough: they also have to pass inspection. A [[quality-inspection]] is the fourth leg of a [[four-way-match]]. Whether an invoice needs one depends on your organization\'s matching rules, checked by vendor, then by commodity (GL account), then the organization default.'
			},
			{
				type: 'steps',
				items: [
					'Open the receipt and select {ui:goodsReceipts.modal.recordInspection}. Or, on the {ui:goodsReceipts.tabs.inspections} tab, select {ui:goodsReceipts.inspections.action.record} and choose the {ui:goodsReceipts.inspections.record.receipt}.',
					'Choose the {ui:goodsReceipts.inspections.record.result}: {ui:goodsReceipts.inspections.result.pass}, {ui:goodsReceipts.inspections.result.fail} or {ui:goodsReceipts.inspections.result.partial}. A partial acceptance needs the {ui:goodsReceipts.inspections.record.acceptedQuantity}.',
					'Add the inspector, the date and any {ui:goodsReceipts.inspections.record.notes}. On a failure, these notes are quoted on the invoice, so whoever works the hold can see what went wrong.',
					'Select {ui:goodsReceipts.inspections.record.submit}.'
				]
			},
			{
				type: 'p',
				text: 'A pass leaves the match alone. A fail puts the invoice on a quality hold, which holds payment until a later inspection passes or someone resolves it. A partial acceptance marks the match as partial and shows how much was accepted. If your organization uses a quality management system, {ui:goodsReceipts.inspections.action.sync} pulls inspections from it. A synced inspection marked {ui:goodsReceipts.inspections.unlinked} names no receipt or PO that FeohLedger holds, so matching never reads it.'
			},
			{
				type: 'note',
				tone: 'role',
				text: 'Everyone can view purchase orders, receipts and inspections. Admins, AP managers and AP clerks can record and cancel goods receipts. Only admins and AP managers can sync from the accounting system or a quality system, or record an inspection. CFOs see these pages read-only, which is enough to chase a mismatch.'
			}
		]
	}
];

export default sections;
