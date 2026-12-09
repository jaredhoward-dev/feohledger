// The sections of the guide `virtual-cards` (its id, title and summary are in ../payments.ts).
// Loaded on its own, by lib/help/guideSections.ts, so a /help page carries
// only the guide it shows (frontend/docs/help-centre.md § Bundles).
import type { GuideSection } from '../../types.ts';

const sections: GuideSection[] = [
	{
		heading: 'Pay an invoice by card',
		blocks: [
			{
				type: 'p',
				text: 'A [[virtual-card]] is a card number issued for one invoice, with a spending limit equal to the amount being paid. The vendor charges it like any card payment. Cards can earn your organization a [[card-rebate]].'
			},
			{
				type: 'steps',
				items: [
					'Make sure your admin has turned on virtual cards for your organization. Without that, card payments fail and can be retried once cards are set up.',
					'Build a payment run as usual and choose Virtual Card as the method for the invoice (see [[guide:run-payments|Run a payment run]]).',
					'When the run executes, the card is issued and the vendor is emailed a link to view the card details. The link expires after 7 days and works once. The vendor needs an email address on their vendor record.'
				]
			},
			{
				type: 'p',
				text: 'You can also issue a card for one approved invoice outside a run: on the {ui:payments.tab.cards} tab, click {ui:payments.cards.generate}. It runs the same checks a payment run does and needs the payment-execute permission. Card payments are not offered when your organization records payments made outside FeohLedger instead of sending them.'
			},
			{
				type: 'note',
				tone: 'caution',
				text: 'An invoice can have only one live card. If one already exists, the invoice can only be paid by that card, so the vendor isn\'t paid twice. A card that has already been charged can\'t pay a second payment.'
			}
		]
	},
	{
		heading: 'Track cards and see card details',
		blocks: [
			{
				type: 'p',
				text: 'Card payments appear on the {ui:payments.tab.history} tab of [[page:/payments]] like any other payment. The {ui:payments.tab.cards} tab lists every card with its limit and what has been charged.'
			},
			{
				type: 'steps',
				items: [
					'On the {ui:payments.tab.cards} tab, find the card and click {ui:payments.cards.reveal}.',
					'The full number, expiry and CVV are fetched from the card provider at that moment. FeohLedger never stores them.'
				]
			},
			{
				type: 'note',
				tone: 'role',
				text: 'Admins, AP managers and CFOs can see card details. Every time someone views them, it is recorded on the [[audit-trail]].'
			},
			{
				type: 'p',
				text: 'To cancel a card paid through a run, void its payment (see [[guide:void-payment|Void a payment]]). That closes the card and reverses the payment together, so your books and the card provider stay in agreement. A card issued with {ui:payments.cards.generate} has no payment to void: select {ui:payments.cards.cancel} on its row in {ui:payments.tab.cards}. That closes the card at the card provider and leaves the invoice ready to pay another way. The action is refused for a card that has been charged or whose payment is still live. Blocking or deactivating the vendor also cancels their open cards.'
			}
		]
	},
	{
		heading: 'Record rebates',
		blocks: [
			{
				type: 'p',
				text: '{ui:payments.cards.rebatesThisMonth} and {ui:payments.cards.rebatesYtd} only count rebates that have been confirmed or paid out. Rebates still waiting for confirmation are shown separately so they don\'t inflate the total.'
			},
			{
				type: 'steps',
				items: [
					'When the card provider\'s statement confirms a rebate, click {ui:payments.rebates.confirm} on it in the Rebates table.',
					'When the rebate money arrives, click {ui:payments.rebates.markPaid}.'
				]
			},
			{
				type: 'note',
				tone: 'tip',
				text: 'Neither button moves money. They record what the card provider has already done.'
			}
		]
	}
];

export default sections;
