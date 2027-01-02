// The sections of the guide `raise-requisition` (its id, title and summary are in ../vendors.ts).
// Loaded on its own, by lib/help/guideSections.ts, so a /help page carries
// only the guide it shows (frontend/docs/help-centre.md § Bundles).
import type { GuideSection } from '../../types.ts';

const sections: GuideSection[] = [
	{
		heading: 'Pick the right starting point',
		blocks: [
			{
				type: 'list',
				items: [
					'**Intake** is for an ask that isn\'t ready to be a purchase yet, such as new software or a services engagement, where reviewers first decide whether to buy at all. An approved intake becomes a requisition.',
					'A [[requisition]] is a request to buy specific items, with quantities and prices. An approved requisition becomes a [[purchase-order]].',
					'**Catalogs** show what to buy and who to buy it from. A [[punch-out]] catalog lets you shop on a supplier\'s own site and bring the cart back as a requisition.'
				]
			}
		]
	},
	{
		heading: 'Submit an intake request',
		blocks: [
			{
				type: 'steps',
				items: [
					'Open [[page:/intake]] and select {ui:intake.action.new}.',
					'Choose the {ui:intake.modal.field.type}: {ui:intake.type.software}, {ui:intake.type.services}, {ui:intake.type.hardware} or {ui:intake.type.other}. Then fill in the title, estimated amount, justification and the questions for that type, and select {ui:intake.modal.create}.',
					'Select {ui:intake.row.submit}. The request moves to {ui:intake.status.inReview}, and its answers can no longer be edited.',
					'A reviewer selects {ui:intake.row.approve} or {ui:intake.row.reject}. If it is rejected, select {ui:intake.row.reopen} to take it back to {ui:intake.status.open}, fix it using the reviewer\'s reason, and submit it again.',
					'Once it is approved, a reviewer selects {ui:intake.row.convertToRequisition}. This creates a draft requisition carrying your amount, vendor and justification, with you as its requester.'
				]
			}
		]
	},
	{
		heading: 'Raise and approve a requisition',
		blocks: [
			{
				type: 'steps',
				items: [
					'Open [[page:/requisitions]] and select {ui:requisitions.action.new}.',
					'Give it a title, then add {ui:requisitions.modal.lineItems} with quantities, unit prices and GL accounts. The total is always calculated from the lines. Select {ui:requisitions.modal.create}.',
					'To count it against a [[budget]], choose one in {ui:requisitions.modal.field.budget} before you save. Only budgets in the requisition\'s currency are listed. If the total would take the budget past its allocation, the form warns you, but you can still save. The requisition counts toward the budget\'s {ui:budgets.modal.kpi.committed} figure once it is submitted. Admins and AP managers can link a budget.',
					'Select {ui:requisitions.row.submit}. The requisition moves to {ui:requisitions.status.pendingApproval} and is locked, so nobody can change the amount while it is being approved.',
					'An approver selects {ui:requisitions.row.approve} or {ui:requisitions.row.reject}. If it is rejected, {ui:requisitions.row.reopen} takes it back to {ui:requisitions.status.draft} so you can rework it.',
					'Once it is approved, an admin or AP manager selects {ui:requisitions.row.convertToPo}. The purchase order is numbered after the requisition, and the requisition moves to {ui:requisitions.status.converted}.'
				]
			},
			{
				type: 'note',
				tone: 'caution',
				text: 'You can\'t approve a requisition you raised, or one where you changed the lines, vendor, currency or budget. Someone who had no hand in shaping the spend has to approve it. Converting twice never creates a second purchase order; the second attempt just shows you the existing one.'
			}
		]
	},
	{
		heading: 'Buy from a catalog',
		blocks: [
			{
				type: 'steps',
				items: [
					'Open [[page:/catalogs]]. To find the preferred source for something, select {ui:catalogs.action.showGuided}, search for the item or category and select {ui:catalogs.guided.find}. You\'ll see {ui:catalogs.guided.preferredVendors}, {ui:catalogs.guided.inContractVendors} and {ui:catalogs.guided.matchingItems}.',
					'To shop a supplier\'s site, select {ui:catalogs.row.punchout} on a {ui:catalogs.filter.punchout} catalog, then {ui:catalogs.punchout.start}. The supplier\'s catalog opens in a new tab.',
					'Check out on the supplier\'s site. Back in FeohLedger, select {ui:catalogs.punchout.refresh} until the cart appears.',
					'Select {ui:catalogs.punchout.convert}. Your cart becomes a draft requisition, which you then submit like any other.'
				]
			},
			{
				type: 'p',
				text: "If you left the supplier's site or closed the tab or the panel before you finished, select {ui:catalogs.row.punchout} on the same catalog again. Under {ui:catalogs.punchout.resume.heading}, the panel lists the sessions you started on that catalog and have not converted yet, and {ui:catalogs.punchout.resume.open} takes you back into one. A cart that has come back waits there, marked {ui:catalogs.punchout.status.returned}, until you turn it into a requisition. The list shows only your own sessions, up to 20 of them, with returned carts first."
			},
			{
				type: 'p',
				text: "If you no longer want a session, select {ui:catalogs.punchout.resume.discard} beside it and confirm. A discarded session can't be reopened, and if its cart had come back, the cart goes with it."
			},
			{
				type: 'p',
				text: "A session with no cart is closed automatically about a day after you started it, and leaves the list. If you still had it open in the panel, selecting {ui:catalogs.punchout.refresh} shows it as {ui:catalogs.punchout.status.expired}. A cart sent from an expired or discarded session is not accepted, so select {ui:catalogs.punchout.start} and shop again. A cart that has already come back never expires."
			},
			{
				type: 'p',
				text: "Punch-out works only with suppliers your organization has set up for it. An admin can check a supplier before anyone shops there: under {ui:catalogs.punchout.test.heading}, in the same panel, a test shows whether the supplier's cart comes back correctly signed. A catalog someone has punched out from can't be deleted, because its sessions are kept as a record. To stop new ones, an admin or AP manager opens the catalog and clears {ui:catalogs.modal.field.active}."
			},
			{
				type: 'note',
				tone: 'role',
				text: 'Anyone can raise an intake request. Admins, AP managers and AP clerks raise requisitions and can punch out. Admins, AP managers and CFOs approve requisitions. Admins and AP managers review intake, convert requisitions to purchase orders and manage catalogs.'
			}
		]
	}
];

export default sections;
