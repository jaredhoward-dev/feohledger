// The sections of the guide `manage-contracts` (its id, title and summary are in ../vendors.ts).
// Loaded on its own, by lib/help/guideSections.ts, so a /help page carries
// only the guide it shows (frontend/docs/help-centre.md § Bundles).
import type { GuideSection } from '../../types.ts';

const sections: GuideSection[] = [
	{
		heading: 'Add a contract',
		blocks: [
			{
				type: 'steps',
				items: [
					'Open [[page:/contracts]] and select {ui:contracts.action.new}.',
					'Fill in the {ui:contracts.modal.field.contractNumber}, {ui:contracts.modal.field.title}, {ui:contracts.modal.field.type} and {ui:contracts.modal.field.vendor}, plus the {ui:contracts.modal.field.startDate} and {ui:contracts.modal.field.endDate}.',
					'Set the {ui:contracts.modal.field.totalValue} and, to cap cumulative spend, a {ui:contracts.modal.field.spendLimit}. Tick {ui:contracts.modal.field.notToExceed} if going over must be treated as a hard breach rather than a warning.',
					'For renewals, set {ui:contracts.modal.field.autoRenew}, the {ui:contracts.modal.field.renewalTerm} and the {ui:contracts.modal.field.renewalNotice}. Add line items if you\'ll create purchase orders from the contract.',
					'Select {ui:contracts.modal.create}. The contract starts in {ui:contracts.status.draft}. Open it to upload the signed {ui:contracts.modal.document.title}, then select {ui:contracts.modal.lifecycle.activate} once it is in force.'
				]
			}
		]
	},
	{
		heading: 'Track spend and compliance',
		blocks: [
			{
				type: 'p',
				text: 'Spend counts against a contract once an invoice is linked to it. Link one from the invoice\'s detail, under {ui:invoices.modal.contract.label}, with {ui:invoices.modal.contract.link}. The contract\'s {ui:contracts.modal.spend.title} then shows the {ui:contracts.modal.spend.invoiced} amount, the {ui:contracts.modal.spend.limit} and what is {ui:contracts.modal.spend.remaining}. Rejected invoices don\'t count.'
			},
			{
				type: 'p',
				text: 'A linked invoice raises an [[exception]] when it falls outside the contract:'
			},
			{
				type: 'list',
				items: [
					'it is dated before the contract starts or after it ends;',
					'the contract has been terminated or cancelled;',
					'it comes from a different vendor than the contract\'s;',
					'it is coded to a GL account the contract doesn\'t allow;',
					'cumulative spend has gone over the spend limit. With not-to-exceed set, this is an error rather than a warning.'
				]
			}
		]
	},
	{
		heading: 'Renew, end or buy against a contract',
		blocks: [
			{
				type: 'list',
				items: [
					'{ui:contracts.modal.lifecycle.renew} sets a {ui:contracts.modal.renew.newEndDate} and makes the contract active again.',
					'{ui:contracts.modal.lifecycle.terminate} ends an active or expired contract early. {ui:contracts.modal.lifecycle.cancel} voids a draft or active one.',
					'{ui:contracts.modal.lifecycle.createPo} creates a [[purchase-order]] from a draft or active contract, copying its vendor, line items and currency.',
					'A contract moves to {ui:contracts.status.expired} on its own once its end date passes.'
				]
			},
			{
				type: 'p',
				text: 'If your organization has renewal alerts turned on, the contract\'s owner and the AP managers are notified once a contract enters its renewal notice window.'
			},
			{
				type: 'note',
				tone: 'role',
				text: 'Admins and AP managers create, edit and change the status of contracts. AP clerks and CFOs can view them. Linking an invoice to a contract is open to admins, AP managers and CFOs.'
			}
		]
	}
];

export default sections;
