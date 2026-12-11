// The sections of the guide `invoice-lifecycle` (its id, title and summary are in ../concepts.ts).
// Loaded on its own, by lib/help/guideSections.ts, so a /help page carries
// only the guide it shows (frontend/docs/help-centre.md § Bundles).
import type { GuideSection } from '../../types.ts';

const sections: GuideSection[] = [
	{
		heading: 'The lifecycle at a glance',
		blocks: [
			{ type: 'lifecycle' },
			{
				type: 'p',
				text: 'Every [[invoice]] has exactly one status, and it can only move along the paths shown above. A move the diagram does not allow is refused, so an invoice can never skip approval or jump straight to paid. Every status change is written to the [[audit-trail]] with who made it and when.'
			},
			{
				type: 'p',
				text: 'Which stages an invoice actually passes through depends on your organization\'s [[workflow]]. If your admin has turned off a step (for example, there is no accounting system to send to), the invoice simply skips that stage. The workflow is frozen onto each invoice when it is created, so editing the workflow later never changes the rules for invoices already in flight.'
			}
		]
	},
	{
		heading: 'From capture to approval',
		blocks: [
			{
				type: 'list',
				items: [
					'{ui:invoices.status.new}: the invoice record exists but nothing has been read from it yet. An invoice entered by hand can go straight to review from here.',
					'{ui:invoices.status.pending}: a file was attached and [[extraction]] is reading it. This usually takes seconds. If it has not finished within a few minutes, the invoice is marked failed so it never sits silently; the reason is shown in its {ui:invoices.modal.activity.title} section. If an AP clerk uploaded it, or your plan\'s AI reading allowance has run out, it comes back to {ui:invoices.status.new} instead of going to review: check the fields and click {ui:invoices.modal.submit.forReview}.',
					'{ui:invoices.status.readyForReview}: the data is in and waiting for a person. A reviewer checks and corrects the fields, looks at any warnings and the PO match, then approves or rejects.',
					'{ui:invoices.status.approved}: the invoice has been signed off. Its amount and other financial fields are now locked, because the approval was given for exactly those figures. To correct them, the approval is recalled, which sends the invoice back for review.'
				]
			},
			{
				type: 'p',
				text: 'If your admin has switched on auto-approval, a small invoice, or one read with very high [[confidence-score|confidence]], can go from {ui:invoices.status.pending} straight to {ui:invoices.status.approved}. It still has to pass the same money checks a person would: anything over the [[cfo-gate|CFO threshold]] or the maximum invoice amount falls back to a human reviewer.'
			}
		]
	},
	{
		heading: 'Rejection and rework',
		blocks: [
			{
				type: 'p',
				text: 'A reviewer who finds a problem clicks {ui:invoices.modal.review.reject} and must give a reason. The invoice moves to {ui:invoices.status.rejected}, and the reason is recorded in the audit trail and raised in the exception queue so someone follows it up. If the invoice came from the supplier portal, the supplier sees the reason too.'
			},
			{
				type: 'list',
				items: [
					'Once the problem is fixed, a rejected invoice can go back to {ui:invoices.status.readyForReview} for another round of review.',
					'If it needs to start over (for example, the wrong document was uploaded), it can go back to {ui:invoices.status.new} instead.'
				]
			}
		]
	},
	{
		heading: 'Sending to your accounting system, failures and retries',
		blocks: [
			{
				type: 'p',
				text: 'If your organization sends invoices to an accounting system, an approved invoice moves to {ui:invoices.status.sendingToErp} while it is being sent, then {ui:invoices.status.sentToErp} once the accounting system confirms it arrived, and {ui:invoices.status.postedInErp} once it reports it has been booked. Each send carries a unique reference, so the accounting system can recognize a retry instead of booking a second bill.'
			},
			{
				type: 'p',
				text: '{ui:invoices.status.failed} means a stage could not finish. It is never a dead end:'
			},
			{
				type: 'list',
				items: [
					'If extraction failed, open the invoice and click {ui:invoices.modal.reExtract} to try again. You can also correct the fields by hand.',
					'If the send to your accounting system failed on an invoice that was already approved, click {ui:invoices.modal.erp.retrySend}. Short network hiccups are retried automatically first; you only see this when the accounting system refused the invoice or kept failing.'
				]
			}
		]
	},
	{
		heading: 'Payment, voids and done',
		blocks: [
			{
				type: 'list',
				items: [
					'{ui:invoices.status.paymentScheduled}: the invoice is in a payment run that has been executed, and the money is on its way.',
					'{ui:invoices.status.paid}: the payment processor confirmed the money moved, and the amount it reported covers the invoice. If the processor reports less than was authorized, the invoice stays at {ui:invoices.status.paymentScheduled} until someone looks into it.',
					'{ui:invoices.status.done}: the workflow is closed. This is the final status, and a done invoice can no longer be changed.'
				]
			},
			{
				type: 'p',
				text: 'You do not need an accounting system connected to pay. Without one, an invoice goes straight from {ui:invoices.status.approved} to {ui:invoices.status.paymentScheduled}, and is still marked {ui:invoices.status.paid} when the payment settles.'
			},
			{
				type: 'p',
				text: 'If a payment has to be reversed, [[void|voiding]] it sends the invoice from {ui:invoices.status.paymentScheduled} or {ui:invoices.status.paid} back to {ui:invoices.status.approved}. It keeps its approval and re-enters the payment queue. If the payment had settled or might still settle, it is held by a payment-reconciliation exception until someone other than the voider resolves it. The original payment and the void both stay on record.'
			}
		]
	}
];

export default sections;
