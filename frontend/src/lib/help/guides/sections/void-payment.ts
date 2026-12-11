// The sections of the guide `void-payment` (its id, title and summary are in ../payments.ts).
// Loaded on its own, by lib/help/guideSections.ts, so a /help page carries
// only the guide it shows (frontend/docs/help-centre.md § Bundles).
import type { GuideSection } from '../../types.ts';

const sections: GuideSection[] = [
	{
		heading: 'When to void',
		blocks: [
			{
				type: 'p',
				text: 'Void a payment when it went to the wrong place, for the wrong amount, or should never have gone out, and you want the invoice back in the queue. You can void a payment that is {ui:payments.status.submitted}, {ui:payments.status.processing} or {ui:payments.status.completed}.'
			},
			{
				type: 'list',
				items: [
					'A {ui:payments.status.failed} payment never moved money, so there is nothing to void.',
					'A payment on {ui:payments.status.pendingCompliance} is held for a compliance check, so it can\'t be voided. Use {ui:payments.history.complianceDismiss} instead, which also closes its compliance exception. Dismissing needs the same payment-void permission as voiding.',
					'A draft run that hasn\'t been executed is canceled from the run itself with {ui:paymentRuns.runDetail.cancelRun}.'
				]
			},
			{
				type: 'note',
				tone: 'role',
				text: 'Voiding needs the payment-void [[permission]]. Admins and CFOs have it by default. AP managers don\'t: they can send money but not reverse it, so those two duties stay with different people. An admin can give the permission to a custom role.'
			}
		]
	},
	{
		heading: 'Void the payment',
		blocks: [
			{
				type: 'steps',
				items: [
					'Open [[page:/payments]] and go to the {ui:payments.tab.history} tab.',
					'Find the payment (search or the status filters help) and click {ui:payments.history.void}.',
					'Enter a {ui:payments.void.reason}. It is recorded with the void on the [[audit-trail]].',
					'Click {ui:payments.void.confirm}.'
				]
			}
		]
	},
	{
		heading: 'What happens next',
		blocks: [
			{
				type: 'list',
				items: [
					'The payment shows {ui:payments.status.voided}. If it had settled, the original settlement date is kept. The void is recorded separately.',
					'The invoice returns to {ui:invoices.status.approved} and reappears in the payment queue. If the payment had settled, or was still in flight and the processor did not confirm the reversal, a {ui:exceptions.type.paymentReconciliation} exception holds the invoice out of every run until someone other than you resolves it on [[page:/exceptions]], once the money is confirmed back or never left.',
					'If the payment processor supports reversals, FeohLedger asks it to reverse the payment. If it doesn\'t, the void is recorded in FeohLedger only, and someone has to recover the money from the bank or the vendor. If the payment had been recorded in your accounting system, FeohLedger voids it there too.',
					'If an early-payment discount was recorded as captured by this payment, it goes back to {ui:discounts.status.accepted}. Nothing was paid, so nothing was saved.'
				]
			},
			{
				type: 'note',
				tone: 'caution',
				text: 'Voiding a virtual-card payment also tries to close the card. If the card couldn\'t be closed, the void dialog stays open and says so, because the card can still be spent. Use {ui:payments.void.card.retry} to try again. If the vendor has already charged the card, it can\'t be closed and you have to recover the money from the vendor or the card provider.'
			}
		]
	}
];

export default sections;
