// The sections of the guide `add-vendor` (its id, title and summary are in ../vendors.ts).
// Loaded on its own, by lib/help/guideSections.ts, so a /help page carries
// only the guide it shows (frontend/docs/help-centre.md § Bundles).
import type { GuideSection } from '../../types.ts';

const sections: GuideSection[] = [
	{
		heading: 'Where vendors come from',
		blocks: [
			{
				type: 'p',
				text: 'A [[vendor]] is the payee every invoice and payment points at, so the vendor list is worth keeping clean. Vendors reach [[page:/vendors]] in four ways:'
			},
			{
				type: 'list',
				items: [
					'You create one by hand with {ui:vendors.action.newVendor}. It starts as {ui:vendors.status.active}.',
					'{ui:vendors.action.syncErp} pulls the vendor master from your connected accounting system, if your organization has one.',
					'{ui:vendors.action.importCsv} loads a list from a spreadsheet, which is the quickest way to start a new organization. Imported vendors start as {ui:vendors.status.unverified}, so verify them before you pay them.',
					'When an invoice arrives from a supplier FeohLedger can\'t match to an existing vendor, it creates the vendor for you as {ui:vendors.status.unverified}. The {ui:vendors.col.source} column shows {ui:vendors.source.aiExtracted} for these.'
				]
			}
		]
	},
	{
		heading: 'Create a vendor',
		blocks: [
			{
				type: 'steps',
				items: [
					'Open [[page:/vendors]] and select {ui:vendors.action.newVendor}.',
					'Fill in {ui:vendors.createModal.field.name}, and add {ui:vendors.createModal.field.code}, {ui:vendors.createModal.field.taxId}, {ui:vendors.createModal.field.email}, {ui:vendors.createModal.field.phone} and {ui:vendors.createModal.field.address} if you have them.',
					'Select {ui:vendors.createModal.create}. The vendor is screened against sanctions lists straight away, and the result shows in the {ui:vendors.col.screening} column.',
					'Add the vendor\'s bank details separately with the row\'s {ui:vendors.row.bank} action. That change waits for a second approver before it applies; see [[guide:change-vendor-bank-details|Change a vendor\'s bank details]].'
				]
			},
			{
				type: 'note',
				tone: 'tip',
				text: 'If the same supplier ends up on the list twice, {ui:vendors.mergeDuplicates} folds them into one record, so their spend and invoices aren\'t split across two.'
			}
		]
	},
	{
		heading: 'Verify vendors found on invoices',
		blocks: [
			{
				type: 'p',
				text: 'An unverified vendor was created from what was printed on an invoice, or from a spreadsheet import, and nobody has confirmed it is a real supplier you do business with. Invoices from it carry a {ui:invoices.warning.unverifiedVendor} warning and an exception in the queue, and it can\'t be paid, in a payment run or by card, until someone verifies it.'
			},
			{
				type: 'steps',
				items: [
					'On [[page:/vendors]], select the {ui:vendors.filter.unverified} filter.',
					'Open each vendor and check it against what you know: the name, tax ID and address on file, and the invoices linked to it.',
					'Select {ui:vendors.row.verify} if it is genuine, or {ui:vendors.row.reject} if it is a duplicate or not a real supplier. To act on several at once, tick their rows and use the same buttons in the bar that appears.'
				]
			}
		]
	},
	{
		heading: 'Invite a supplier to the portal',
		blocks: [
			{
				type: 'p',
				text: 'The [[supplier-portal]] lets a supplier submit invoices, follow their payments and keep their own details up to date, which cuts down the "where is my payment?" email.'
			},
			{
				type: 'steps',
				items: [
					'On the vendor\'s row, select {ui:vendors.row.invite}.',
					'Enter the supplier contact\'s {ui:vendors.invite.field.fullName} and {ui:vendors.invite.field.email}, then select {ui:vendors.invite.send}.',
					'The supplier is emailed a link to choose their own password. It is never shown to you, so no one in AP ever knows a supplier\'s password. If the link expires, or they later forget their password, they can select {ui:auth.login.forgotPassword} on the portal sign-in page to be emailed a new link. You can also send one: select {ui:vendors.row.portalUsers} on the vendor\'s row, then {ui:vendors.portalUsers.reset} beside the person.',
					'In the portal the supplier is asked to upload their W-9 (or W-8) and to send their tax ID and bank details. The tax ID and bank details wait on [[page:/vendors/change-requests]] for a second person to approve before they apply.'
				]
			},
			{
				type: 'p',
				text: 'To take a supplier contact\'s access away, for example when they leave the supplier or their mailbox was compromised, select {ui:vendors.row.portalUsers} on the vendor\'s row, then {ui:vendors.portalUsers.deactivate} beside the person. They are signed out and can no longer sign in. Their invoices, messages and change requests stay on record, so a login is never deleted. {ui:vendors.portalUsers.reactivate} gives the same person their access back; if their mailbox was compromised, reset their password afterwards.'
			},
			{
				type: 'note',
				tone: 'role',
				text: 'Admins and AP managers can create, verify, reject and invite vendors. CFOs can view the vendor list; AP clerks don\'t see it.'
			}
		]
	}
];

export default sections;
