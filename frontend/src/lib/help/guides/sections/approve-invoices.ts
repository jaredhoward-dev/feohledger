// The sections of the guide `approve-invoices` (its id, title and summary are in ../invoices.ts).
// Loaded on its own, by lib/help/guideSections.ts, so a /help page carries
// only the guide it shows (frontend/docs/help-centre.md § Bundles).
import type { GuideSection } from '../../types.ts';

const sections: GuideSection[] = [
	{
		heading: 'Find what is waiting for you',
		blocks: [
			{
				type: 'steps',
				items: [
					'Open [[page:/invoices]] and click the {ui:invoices.status.readyForReview} filter.',
					'Click {ui:invoices.filter.myApprovals} to see only the invoices waiting for your decision: in review, assigned to you or naming you (or someone you stand in for) at their current approval level, and that you are allowed to approve. Invoices that name nobody, which any approver can take, are included too.',
					'Click an invoice to open it. {ui:invoices.modal.review.approveAndNext} decides it and opens the next one in the list.'
				]
			},
			{
				type: 'note',
				tone: 'role',
				text: 'AP managers, CFOs and admins can approve. AP clerks never see the approve buttons. If an invoice is assigned to someone else, you still get the buttons, with a note naming who it is assigned to, so check with them before you act.'
			}
		]
	},
	{
		heading: 'Approve or reject',
		blocks: [
			{
				type: 'steps',
				items: [
					'Check the fields, line items, warnings and purchase-order match. You can correct fields and save before deciding.',
					'Click {ui:invoices.modal.review.approve}, or',
					'click {ui:invoices.modal.review.reject}, type the reason, and click {ui:invoices.modal.review.confirmReject}. A reason is required.'
				]
			},
			{
				type: 'p',
				text: 'A rejected invoice goes to {ui:invoices.status.rejected} and opens an exception carrying your reason. If the vendor submitted it through the supplier portal, they see the reason and can send a corrected copy. To send a corrected invoice back for review yourself, fix and save it, then on the list select it and use {ui:invoices.bulk.changeStatus} to move it to {ui:invoices.status.readyForReview}.'
			}
		]
	},
	{
		heading: 'Correct an approved invoice',
		blocks: [
			{
				type: 'p',
				text: 'Once an invoice is approved, its amount, payee, invoice number, PO number, payment method and line items are locked: they are what the approver signed off. If they turn out to be wrong, open the invoice, click {ui:invoices.modal.recall.open}, type why, and click {ui:invoices.modal.recall.confirm}. The invoice goes back to {ui:invoices.status.readyForReview}, where an AP manager can correct it, and it then needs a fresh approval through the whole approval chain. The original approval stays in the audit trail.'
			},
			{
				type: 'note',
				tone: 'caution',
				text: '**Recalling counts you as involved in the invoice.** Like whoever entered it, you can\'t then approve it yourself ([[segregation-of-duties]]). The button is disabled, with the reason, while the invoice is in a payment run or has a virtual card (cancel those first), and once the bill may already be in your accounting system, where it can be paid. In that case, {ui:invoices.modal.voidErp.open} on the invoice voids the bill there and takes the invoice back to {ui:invoices.status.approved}; then recall it. Voiding a bill needs the payment-void permission.'
			}
		]
	},
	{
		heading: 'Multi-level approval chains',
		blocks: [
			{
				type: 'p',
				text: 'If your organization uses an [[approval-chain]], an invoice may need several sign-offs, level by level — for example a manager, then a director for larger amounts. The {ui:invoices.modal.chain.title} panel shows each level and how many approvals it still needs. After your approval the invoice stays in {ui:invoices.status.readyForReview} until every level is done, and FeohLedger tells you how many approvals remain.'
			},
			{
				type: 'p',
				text: 'If a level names specific approvers, only they can approve it. You can\'t approve at two different levels of the same invoice.'
			},
			{
				type: 'diagram',
				id: 'approval-chain',
				caption:
					'An example chain. Each level covers a band of amounts, so a larger invoice collects more sign-offs, in order. Above the [[cfo-gate|CFO approval amount]] only a CFO can approve, and above the maximum the invoice is refused. Every amount is compared in your [[reporting-currency]].'
			}
		]
	},
	{
		heading: 'Why an approval can be refused',
		blocks: [
			{
				type: 'note',
				tone: 'caution',
				text: '**You can\'t approve an invoice you brought in.** If you uploaded, created or imported it — or generated it from a recurring template, wrote that template, or changed its vendor, amount, currency, coding or schedule, or recalled its approval — someone else has to approve it. This is [[segregation-of-duties]]: one person should never be able to both raise a bill and sign it off. It is on by default; only an admin can turn it off, for example for a one-person team.'
			},
			{
				type: 'list',
				items: [
					'**[[cfo-gate|CFO sign-off]]** — above an amount your organization sets, only a CFO can approve.',
					'**Maximum amount** — your organization may set an upper limit above which an invoice is refused outright.',
					'Both thresholds are measured in your organization\'s reporting currency, using the exchange rate fixed on the invoice, so a foreign-currency invoice is judged on its real value.'
				]
			}
		]
	},
	{
		heading: 'Decide from the email',
		blocks: [
			{
				type: 'p',
				text: 'When an invoice is assigned to you for review, the email can carry **Approve** and **Reject** links, so you can decide without signing in. Each link opens a page that shows the invoice and asks you to confirm. Rejecting asks for a reason, as it does in the app.'
			},
			{
				type: 'list',
				items: [
					'Every control in the app still applies: segregation of duties, approval limits and the [[cfo-gate|CFO sign-off]].',
					'The Approve link approves only the figures the email showed. If the invoice has changed since, or its approval was recalled or it was rejected and sent back, the page says so and approves nothing: sign in and review it as it is now.',
					'The links are yours alone, work once and expire after about a week.'
				]
			},
			{
				type: 'p',
				text: 'If your organization posts approval requests to Slack or Microsoft Teams, those messages link to the invoice in the app; you decide there.'
			}
		]
	},
	{
		heading: 'When you are away',
		blocks: [
			{
				type: 'steps',
				items: [
					'Open {ui:shell.profileAndSecurity} and click {ui:profile.delegation.heading}.',
					'Choose a {ui:profile.delegation.delegate}. Only active colleagues who can approve invoices are listed.',
					'Pick your {ui:profile.delegation.lastDay} and click {ui:profile.delegation.turnOn}. It starts straight away and ends at the start of the next day. Click {ui:profile.delegation.end} to stop it early.'
				]
			},
			{
				type: 'p',
				text: 'While it is on, invoices assigned to you for approval go to your delegate instead, and where an approval step or chain level names you, your delegate can approve in your place. Invoices already assigned to you stay with you, and you can still approve too.'
			},
			{
				type: 'note',
				tone: 'caution',
				text: '**Your delegate approves as themselves.** Their own [[cfo-gate|CFO sign-off]] and maximum-amount limits apply, and they still can\'t approve an invoice they brought in, received the goods for or inspected ([[segregation-of-duties]]).'
			}
		]
	},
	{
		heading: 'Approve several at once',
		blocks: [
			{
				type: 'steps',
				items: [
					'On [[page:/invoices]], tick the invoices you want.',
					'Click {ui:invoices.bulk.changeStatus}, choose {ui:invoices.status.approved} (or {ui:invoices.status.rejected}, which asks for one reason for all of them), and click {ui:common.apply}.'
				]
			},
			{
				type: 'p',
				text: 'Every control above still applies to each invoice. Any that would be refused are skipped and reported, and the rest go through.'
			}
		]
	}
];

export default sections;
