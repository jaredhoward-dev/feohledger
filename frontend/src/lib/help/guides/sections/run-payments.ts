// The sections of the guide `run-payments` (its id, title and summary are in ../payments.ts).
// Loaded on its own, by lib/help/guideSections.ts, so a /help page carries
// only the guide it shows (frontend/docs/help-centre.md § Bundles).
import type { GuideSection } from '../../types.ts';

const sections: GuideSection[] = [
	{
		heading: 'Build a draft run from the queue',
		blocks: [
			{
				type: 'p',
				text: 'Every invoice that is approved (or already posted to your accounting system) and not yet paid appears on the {ui:payments.tab.queue} tab of [[page:/payments]], soonest due date first. Overdue invoices are highlighted, and invoices with an early-payment discount show what you save by paying before the discount date.'
			},
			{
				type: 'steps',
				items: [
					'Open [[page:/payments]] and stay on the {ui:payments.tab.queue} tab.',
					'Tick the invoices you want to pay. The bar at the bottom shows how many you picked and their total.',
					'Click {ui:payments.queue.reviewAndPay}.',
					'Choose a payment method for each invoice: ACH, Wire, Check or Virtual Card.',
					'Click **Create Draft Run**. The run opens as a {ui:paymentRuns.status.draft}. No money has moved yet.'
				]
			},
			{
				type: 'note',
				tone: 'caution',
				text: 'One run pays one currency. If your selection mixes currencies, {ui:payments.queue.reviewAndPay} is disabled. A run has a single total, and that total is what the CFO sign-off threshold is checked against. Adding a dollar total to a euro total would make that check meaningless.'
			},
			{
				type: 'note',
				tone: 'role',
				text: 'Admins, AP managers and CFOs can create a run. AP clerks don\'t see the Payments page.'
			}
		]
	},
	{
		heading: 'Get the run signed off and execute it',
		blocks: [
			{
				type: 'p',
				text: 'A draft run waits for a second person. FeohLedger applies two controls before money moves:'
			},
			{
				type: 'list',
				items: [
					'**Maker-checker.** The person who created the run cannot execute it or give CFO sign-off on it. Someone else has to. This is on by default; an admin can turn it off for a single-operator organization.',
					'**CFO sign-off above a threshold.** If your organization has set a CFO approval amount and the run total is above it, the run shows {ui:paymentRuns.runDetail.awaitingCfo} until a user with the CFO role clicks {ui:paymentRuns.runDetail.approveAsCfo}. The threshold is in your organization\'s [[reporting-currency]], so a foreign-currency run is converted at the rate locked on its invoices before the comparison. If that can\'t be done, the run is treated as over the threshold.'
				]
			},
			{
				type: 'steps',
				items: [
					'Open the run from the {ui:payments.tab.runs} tab.',
					'If it needs CFO sign-off, a CFO (not the run\'s creator) clicks {ui:paymentRuns.runDetail.approveAsCfo}.',
					'A user allowed to execute payments clicks **Execute**, then clicks again to confirm. The second click sends the payments.'
				]
			},
			{
				type: 'note',
				tone: 'role',
				text: 'Only a user who actually holds the CFO role can give CFO sign-off. Admins can\'t, because a sign-off you can grant yourself isn\'t a control. By default admins, AP managers and CFOs can execute.'
			},
			{
				type: 'p',
				text: 'Changed your mind before executing? {ui:paymentRuns.runDetail.cancelRun} discards the draft and returns its invoices to the queue.'
			},
			{
				type: 'note',
				tone: 'tip',
				text: 'Don\'t see **Execute**? Your organization pays its suppliers from its own bank or accounting system, and FeohLedger only records the payments ([[record-only]]). See [[guide:pay-outside-feohledger|Record payments made outside FeohLedger]].'
			}
		]
	},
	{
		heading: 'What can stop a payment',
		blocks: [
			{
				type: 'p',
				text: 'Some invoices appear in the queue with a reason instead of a checkbox. Others clear the queue but are stopped when the run executes.'
			},
			{
				type: 'diagram',
				id: 'payment-run',
				caption:
					'The path a run takes, and the three gates that can stop a payment on it. Both sign-off and execution need someone other than the run\'s creator, and CFO sign-off is only needed above your organization\'s threshold.'
			},
			{
				type: 'list',
				items: [
					'**Unresolved exceptions.** An open [[payment-blocking-exception]], such as a possible duplicate, a fraud flag, a line-total mismatch or an earlier payment that never confirmed, keeps the invoice out of every run until someone resolves or dismisses the exception on [[page:/exceptions]]. An escalated exception still blocks, because someone is still working on it. The check runs again at execution, so a flag raised while the draft was waiting also stops the payment.',
					'**Sanctions screening at payment time.** Each payment is screened just before it is sent. If screening needs a human review, the payment stops at {ui:payments.status.pendingCompliance} and a compliance exception opens. On the {ui:payments.tab.history} tab, {ui:payments.history.complianceRelease} runs the same checks again (it never skips them), and {ui:payments.history.complianceDismiss} gives up on the payment without sending anything.',
					'**A blocked vendor or a sanctions match.** Payments to a vendor blocked on [[page:/vendors/screening]], or a vendor that matches a sanctions list, are refused and marked {ui:payments.status.failed}.',
					'**Credit memos.** Applied [[credit-memo|credit memos]] are subtracted from the payment. An invoice they fully cover has nothing left to pay and is blocked.',
					'**A live virtual card.** If a card has already been issued for the invoice, the invoice can only be paid by that card.'
				]
			},
			{
				type: 'note',
				tone: 'caution',
				text: 'Approving an invoice doesn\'t clear these flags. The payment run is the last check before money moves, so the flag has to be resolved on its own. Someone involved in creating the invoice can\'t clear a payment-blocking flag on it.'
			}
		]
	},
	{
		heading: 'From executed to Paid',
		blocks: [
			{
				type: 'p',
				text: 'After execution each payment moves through {ui:payments.status.submitted} and {ui:payments.status.processing} to {ui:payments.status.completed}. A payment is only marked {ui:payments.status.completed} when the payment processor confirms it. FeohLedger never assumes money moved. The invoice shows {ui:invoices.status.paymentScheduled} and moves to {ui:invoices.status.paid} when its payment settles. If you have an accounting system connected, the payment is also sent to it at that point.'
			},
			{
				type: 'list',
				items: [
					'**Some payments failed.** The run shows {ui:paymentRuns.status.partial} or {ui:paymentRuns.status.failed}, and each failed payment shows why. Open the run and click {ui:paymentRuns.runDetail.retryFailed}, then {ui:paymentRuns.runDetail.confirmRetryFailed}. Only a payment that provably never reached the processor is sent again. A payment that might have gone through is skipped for a person to check with the processor, so a retry can\'t pay twice. The run says which payments were skipped and why. The button is turned off, with the reason beside it, if you created the run, if it is still waiting for CFO sign-off, or if every failure needs checking first.',
					'**The processor settled less than you authorized.** The invoice stays at {ui:invoices.status.paymentScheduled}. Once you have agreed the shortfall with the vendor, {ui:payments.history.settlementAccept} on the {ui:payments.tab.history} tab releases it to {ui:invoices.status.paid}. A settled amount that differs from what you authorized also raises a fraud flag.',
					'**An invoice is stuck at Payment Scheduled after the money moved.** {ui:payments.runs.erpSync} on the {ui:payments.tab.runs} tab runs the sync-back again. It doesn\'t move any money, and it\'s safe to repeat. Beside each run\'s status, {ui:payments.runs.recorded.all} says every settled payment reached your accounting system; otherwise the line counts how many did.'
				]
			}
		]
	}
];

export default sections;
