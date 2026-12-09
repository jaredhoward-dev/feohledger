// The sections of the guide `early-payment-discounts` (its id, title and summary are in ../payments.ts).
// Loaded on its own, by lib/help/guideSections.ts, so a /help page carries
// only the guide it shows (frontend/docs/help-centre.md § Bundles).
import type { GuideSection } from '../../types.ts';

const sections: GuideSection[] = [
	{
		heading: 'Find the offers worth taking',
		blocks: [
			{
				type: 'p',
				text: '[[dynamic-discounting|Dynamic discounting]] tracks offers like "pay within 5 days for 3% off", from suppliers or from the invoice\'s own payment terms. [[page:/discounts]] shows what you have {ui:discounts.status.captured}, what you {ui:discounts.chip.missed}, and what is still open.'
			},
			{
				type: 'steps',
				items: [
					'Open [[page:/discounts]] and filter to {ui:discounts.status.offered}.',
					'In the {ui:discounts.opt.heading} panel, optionally enter a {ui:discounts.opt.budgetLabel} and click {ui:discounts.opt.optimize}.',
					'The optimizer ranks open offers by annualized return compared with your organization\'s cost of capital and picks the best set that fits your budget. An offer with no net due date can\'t be ranked and is listed separately.'
				]
			},
			{
				type: 'note',
				tone: 'tip',
				text: 'A 2% discount for paying 20 days early is worth about 37% a year. That is usually far more than your cash earns elsewhere, which is why discounts are worth acting on.'
			}
		]
	},
	{
		heading: 'Accept, decline or propose',
		blocks: [
			{
				type: 'steps',
				items: [
					'Click {ui:discounts.row.accept} on an offer, choose the tier (pay by this date, save this much) and click {ui:discounts.modal.acceptOffer}.',
					'Or click {ui:discounts.row.decline} if you won\'t pay early.',
					'To ask a supplier for a discount across all their open invoices, click {ui:discounts.bulk.open}. The offer is created as {ui:discounts.status.offered} and the supplier responds in the supplier portal.'
				]
			},
			{
				type: 'note',
				tone: 'role',
				text: 'Everyone can see offers and run the optimizer. Admins, AP managers and CFOs can accept or decline. Only admins and AP managers can propose an offer to a vendor.'
			}
		]
	},
	{
		heading: 'Pay at the discounted amount',
		blocks: [
			{
				type: 'note',
				tone: 'caution',
				text: 'Once you accept an offer, the next payment for that invoice pays the discounted amount, as long as it is paid by the tier\'s pay-by date. The payment queue and the run show the accepted offer beside the invoice. You don\'t need a [[guide:credit-memos|credit memo]] for the discount. A credit memo counts as the discount only when it was recorded against the offer itself; any other credit, such as a return, is an ordinary credit whatever its amount, and the discount still comes off. If the pay-by date passes before a run is executed, that payment fails as changed rather than being re-priced, and you build a fresh run at the full amount. The offer is marked {ui:discounts.status.captured} when the discounted payment settles. A card issued with {ui:payments.cards.generate} is never discounted, so decide on the discount before you issue one.'
			},
			{
				type: 'list',
				items: [
					'Pay before the tier\'s pay-by date. After that the offer shows {ui:discounts.status.expired}.',
					'You can\'t accept a discount on an invoice that is already paid.',
					'If the payment is later voided, the discount goes back from {ui:discounts.status.captured} to {ui:discounts.status.accepted}.'
				]
			}
		]
	}
];

export default sections;
