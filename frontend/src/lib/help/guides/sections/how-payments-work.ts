// The sections of the guide `how-payments-work` (its id, title and summary are in ../concepts.ts).
// Loaded on its own, by lib/help/guideSections.ts, so a /help page carries
// only the guide it shows (frontend/docs/help-centre.md § Bundles).
import type { GuideSection } from '../../types.ts';

const sections: GuideSection[] = [
	{
		heading: 'From approved invoice to payment run',
		blocks: [
			{
				type: 'p',
				text: 'Approved invoices that are not yet paid wait in the {ui:payments.tab.queue} tab on [[page:/payments]], soonest due first. Paying them happens in two deliberate steps, so someone can review exactly what is about to go out before any money moves.'
			},
			{
				type: 'diagram',
				id: 'payment-run',
				caption:
					'From approved invoice to {ui:invoices.status.paid}. Sanctions screening and the blocked-vendor check happen at execution, and blocking exceptions are checked again there, so a flag raised while a draft run waits still stops that payment.'
			},
			{
				type: 'steps',
				items: [
					'Select invoices in the queue and click {ui:payments.queue.reviewAndPay}. Choose a [[payment-rail]] for each one: ACH, wire, check or virtual card.',
					'Create the draft run. This books the payments as pending; no money has moved yet.',
					'If the run is above your organization\'s CFO threshold, a CFO reviews it and clicks {ui:paymentRuns.runDetail.approveAsCfo}.',
					'A different person from the one who created the run clicks **Execute**. Only now are payments sent.'
				]
			},
			{
				type: 'list',
				items: [
					'One run holds one currency. Mixing currencies would make the run total, and the CFO threshold check on it, meaningless.',
					'The CFO threshold is set in your organization\'s [[reporting-currency]]. A run in another currency is converted at the rate already locked on its invoices, and if it cannot be converted it is treated as needing sign-off.',
					'[[credit-memo|Credit memos]] applied to an invoice are netted off before it is paid.',
					'A queue row that cannot be paid yet (for example, it has a [[payment-blocking-exception]]) says why, so you can clear it or leave it out.'
				]
			}
		]
	},
	{
		heading: 'What happens at execution',
		blocks: [
			{
				type: 'p',
				text: 'Just before each payment is sent, FeohLedger re-checks it: that the invoice is still payable, that no blocking exception has appeared since the run was drafted, and that the vendor passes [[sanctions-screening]]. A payment that fails screening is refused or put on {ui:payments.status.pendingCompliance}, and the rest of the run carries on.'
			},
			{
				type: 'p',
				text: 'Each payment is sent with its own unique reference, so if a request is repeated the processor recognizes it and does not pay twice. Invoices in the run move to {ui:invoices.status.paymentScheduled}.'
			}
		]
	},
	{
		heading: 'Settlement and marking invoices paid',
		blocks: [
			{
				type: 'p',
				text: 'A payment is {ui:payments.status.submitted} or {ui:payments.status.processing} until the processor confirms it, then {ui:payments.status.completed}. On completion FeohLedger checks the [[settlement]] amount and currency against what you authorized, then marks the invoice {ui:invoices.status.paid} and, if you have an accounting system connected, records the payment there.'
			},
			{
				type: 'list',
				items: [
					'If the processor reports a different amount or currency, a fraud flag is raised.',
					'If it reports less than the invoice needed, the invoice stays at {ui:invoices.status.paymentScheduled} until someone accepts the settlement or voids the payment.',
					'Without an accounting system connected, invoices are still marked paid; there is just nothing to send.'
				]
			}
		]
	},
	{
		heading: 'Failures, retries and voids',
		blocks: [
			{
				type: 'p',
				text: 'Each payment that fails keeps its reason, which you can see in the run. Retrying failed payments books a new attempt rather than overwriting the old one, so the history of both attempts is kept. A payment is only retried when FeohLedger can tell it never reached the processor.'
			},
			{
				type: 'p',
				text: 'To reverse a payment, use {ui:payments.history.void} in the {ui:payments.tab.history} tab and give a reason. The payment becomes {ui:payments.status.voided} and the invoice returns to {ui:invoices.status.approved}. If money may already have moved, a payment-reconciliation hold keeps it out of runs until a second person confirms the money is back. Voiding a virtual card payment also closes the card. The original settlement date is preserved on the record.'
			},
			{
				type: 'note',
				tone: 'role',
				text: 'By default, admins, AP managers and CFOs can create and execute payment runs, only CFOs can give the CFO sign-off, and only admins and CFOs can void a payment. Your admin may have split these duties differently with custom roles. AP clerks do not see the payments page.'
			}
		]
	}
];

export default sections;
