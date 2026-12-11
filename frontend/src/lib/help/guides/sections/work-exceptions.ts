// The sections of the guide `work-exceptions` (its id, title and summary are in ../invoices.ts).
// Loaded on its own, by lib/help/guideSections.ts, so a /help page carries
// only the guide it shows (frontend/docs/help-centre.md § Bundles).
import type { GuideSection } from '../../types.ts';

const sections: GuideSection[] = [
	{
		heading: 'What lands in the queue',
		blocks: [
			{
				type: 'p',
				text: 'An [[exception]] is a problem FeohLedger found that a person needs to decide on: a likely duplicate, a fraud signal, a purchase-order mismatch, a failed reading, a rejected invoice, a price or contract issue, and so on. Each one links to its invoice and has a severity and a status.'
			},
			{
				type: 'note',
				tone: 'role',
				text: 'The exceptions queue is open to admins and AP managers.'
			}
		]
	},
	{
		heading: 'Resolve, dismiss or escalate',
		blocks: [
			{
				type: 'steps',
				items: [
					'Open [[page:/exceptions]]. The {ui:exceptions.tab.queue} tab shows {ui:exceptions.filter.open} exceptions; use the type and severity filters or search by invoice number or vendor.',
					'Click the invoice link to look at the invoice, and fix the underlying problem if there is one.',
					'Click {ui:exceptions.row.resolve} on the row and write a {ui:exceptions.resolveModal.note} saying what you did.',
					'Choose {ui:exceptions.resolveModal.resolve} when the problem is dealt with, {ui:exceptions.resolveModal.dismiss} when it was a false alarm, or {ui:exceptions.resolveModal.escalate} to hand it to someone more senior.'
				]
			},
			{
				type: 'p',
				text: 'A note is required to resolve or escalate. To handle many at once, tick them and resolve them together — they all get the same note.'
			}
		]
	},
	{
		heading: 'Exceptions that block payment',
		blocks: [
			{
				type: 'p',
				text: 'Six types are [[payment-blocking-exception|payment-blocking]]: {ui:exceptions.type.duplicate}, {ui:exceptions.type.fraudFlag}, {ui:exceptions.type.lineTotalMismatch}, {ui:exceptions.type.paymentReconciliation}, {ui:exceptions.type.poMismatch} and {ui:exceptions.type.qualityHold}. While one is open or escalated, its invoice can\'t go into a payment run, even if it has been approved. Resolving or dismissing it is the sign-off that lets the money move.'
			},
			{
				type: 'diagram',
				id: 'exception-flow',
				caption:
					'Every exception ends resolved or dismissed; escalating only hands it on. A [[payment-blocking-exception|payment-blocking]] one holds its invoice out of every payment run until then.'
			},
			{
				type: 'note',
				tone: 'caution',
				text: 'You can\'t clear a payment-blocking exception on an invoice you brought in or shaped, or one you raised yourself. On a {ui:exceptions.type.poMismatch} or {ui:exceptions.type.qualityHold}, anyone who approved the invoice can\'t clear it either, because those holds wait for a receipt or inspection the approver did not supply. Otherwise one person could create a payable and wave its fraud flag through. Escalate it instead, or ask a colleague. When you resolve several at once, any you are involved in are left open and counted in the result.'
			},
			{
				type: 'p',
				text: 'Two flags can need action in your accounting system as well. When a {ui:exceptions.type.duplicate} or {ui:exceptions.type.fraudFlag} is raised on an invoice whose bill is already in the accounting system, it could still be paid there: the resolve dialog offers {ui:exceptions.erpVoid.open} to void the bill there first (this needs the payment-void permission). When the accounting system reports a bill paid that FeohLedger did not pay, its exception shows what it reported and offers {ui:exceptions.erpPayment.record}, which marks the invoice paid and sends no money.'
			}
		]
	},
	{
		heading: 'Let AI agents take routine cases',
		blocks: [
			{
				type: 'p',
				text: 'The {ui:exceptions.tab.agents} tab shows what the [[exception-agent|exception agents]] have done: how many decisions they made, how often they resolved versus escalated, and a log of {ui:exceptions.agents.log.heading}.'
			},
			{
				type: 'steps',
				items: [
					'Under {ui:exceptions.agents.run.heading}, pick an open or escalated exception and click {ui:exceptions.agents.run.action}.',
					'Confirm. The agent either applies a fix — through the same checks a person faces — or escalates to a human, and records its reasoning either way.'
				]
			},
			{
				type: 'p',
				text: 'Agents act on their own only when your organization has allowed it and they are confident enough. By default every case is escalated to a person. Today agents can fix small purchase-order amount differences, link a missing PO or split an invoice across several POs, and fill in missing GL coding. Duplicates and fraud flags always go to a person.'
			}
		]
	}
];

export default sections;
