// The sections of the guide `change-vendor-bank-details` (its id, title and summary are in ../vendors.ts).
// Loaded on its own, by lib/help/guideSections.ts, so a /help page carries
// only the guide it shows (frontend/docs/help-centre.md § Bundles).
import type { GuideSection } from '../../types.ts';

const sections: GuideSection[] = [
	{
		heading: 'Why a bank change needs two people',
		blocks: [
			{
				type: 'p',
				text: 'The most common way AP departments lose money is a fake "we\'ve changed banks" email. A fraudster poses as a real supplier, or takes over their mailbox, and asks you to send future payments to a new account. This is known as business email compromise, or invoice-redirection fraud. The invoices are genuine, so nothing else looks wrong.'
			},
			{
				type: 'p',
				text: 'So in FeohLedger a bank-detail change never applies when it is entered. It becomes a [[bank-change-request]] that waits in [[page:/vendors/change-requests]] until a *second* person approves it. This is [[segregation-of-duties]] applied to the riskiest edit in AP.'
			},
			{
				type: 'diagram',
				id: 'bank-change-dual-control',
				caption:
					'The vendor keeps its current bank details until a second person approves. Approval re-screens the vendor and holds its unpaid invoices for one more look, so a forged change cannot pay out unnoticed.'
			}
		]
	},
	{
		heading: 'Request the change',
		blocks: [
			{
				type: 'steps',
				items: [
					'On [[page:/vendors]], select the vendor\'s {ui:vendors.row.bank} action.',
					'Choose the {ui:vendors.bank.destinationCountry}, then enter the {ui:vendors.bank.bankName} and the numbers that country uses: for a US bank, the {ui:vendors.bank.routingNumber} and the full {ui:vendors.bank.accountNumber}. Afterwards only the last 4 digits are ever shown. Add a {ui:vendors.bank.mailingAddressSection} if you pay this vendor by check.',
					'Only if you pay through a connected payment processor: open {ui:vendors.bank.advanced} and enter the {ui:vendors.bank.counterpartyId}.',
					'Select {ui:common.save}. The change is submitted for approval, and the vendor\'s current details stay in force until it is approved.'
				]
			},
			{
				type: 'p',
				text: 'Suppliers who use the [[supplier-portal]] can request a bank or tax ID change themselves. Theirs land in the same queue, marked {ui:vendors.changeRequests.requester.supplier} in the {ui:vendors.changeRequests.col.requestedBy} column, and need the same approval.'
			}
		]
	},
	{
		heading: 'Approve or reject a change',
		blocks: [
			{
				type: 'steps',
				items: [
					'Open [[page:/vendors/change-requests]]. It shows {ui:vendors.changeRequests.status.pending} requests first.',
					'Open a request to see the full proposed value.',
					'Before you approve, call the supplier on a phone number you *already had on file*. Never use a number from the email or letter that asked for the change. Note what you did in {ui:vendors.changeRequests.modal.reviewNote}. The supplier never sees that note. Anything they should read, such as what to send instead, goes in {ui:vendors.changeRequests.modal.supplierMessage}: it is emailed to them and shown in their portal.',
					'Select {ui:vendors.changeRequests.row.approve}, then {ui:vendors.changeRequests.row.confirmApprove}. If anything doesn\'t check out, select {ui:vendors.changeRequests.row.reject} and then {ui:vendors.changeRequests.row.confirmReject}. Rejecting leaves the vendor unchanged.'
				]
			},
			{
				type: 'note',
				tone: 'caution',
				text: 'You can\'t approve a change you requested yourself: {ui:vendors.changeRequests.row.approve} is disabled on that row, with the reason beside it. You also can\'t approve a portal request from a supplier login that you invited or whose password you reset, because you could have made that request yourself. Another approver has to sign it off. This is deliberate: one person alone should never be able to redirect where money goes.'
			}
		]
	},
	{
		heading: 'What happens after approval',
		blocks: [
			{
				type: 'list',
				items: [
					'The new details apply to the vendor, and the approval is recorded in the [[audit-trail]] with only the last four digits.',
					'The vendor is screened against sanctions lists again, using the new details.',
					'Every invoice from that vendor that is already waiting to be paid gets a {ui:exceptions.type.fraudFlag} exception. That keeps those invoices out of payment runs until someone has looked at them in [[page:/exceptions]].'
				]
			},
			{
				type: 'note',
				tone: 'role',
				text: 'Admins and AP managers can request changes and open the approval queue. Approving needs the "Approve vendor bank / tax changes" permission, which admins and AP managers have by default. Your admin can give it to fewer people. Without it you can still review and reject.'
			}
		]
	}
];

export default sections;
