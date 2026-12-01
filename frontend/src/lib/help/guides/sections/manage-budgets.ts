// The sections of the guide `manage-budgets` (its id, title and summary are in ../vendors.ts).
// Loaded on its own, by lib/help/guideSections.ts, so a /help page carries
// only the guide it shows (frontend/docs/help-centre.md § Bundles).
import type { GuideSection } from '../../types.ts';

const sections: GuideSection[] = [
	{
		heading: 'Create a budget',
		blocks: [
			{
				type: 'steps',
				items: [
					'Open [[page:/budgets]] and select {ui:budgets.action.new}.',
					'Give it a {ui:budgets.modal.field.name} and choose the {ui:budgets.modal.field.dimension} it tracks: {ui:budgets.dimension.department}, {ui:budgets.dimension.project}, {ui:budgets.dimension.costCenter} or {ui:budgets.dimension.glAccount}.',
					'Enter the {ui:budgets.modal.field.dimensionValue} exactly as it is coded on invoices, for example the department name or the GL account number.',
					'Set the {ui:budgets.modal.field.period}, and a {ui:budgets.modal.field.periodStart} and {ui:budgets.modal.field.periodEnd} if spend should only count inside those dates. Then set the {ui:budgets.modal.field.amount} and {ui:budgets.modal.field.currency}, and select {ui:budgets.modal.create}.'
				]
			}
		]
	},
	{
		heading: 'Read a budget',
		blocks: [
			{
				type: 'p',
				text: 'Open a [[budget]] to see four figures. They are worked out fresh each time you look, so they can\'t drift from the underlying invoices and orders.'
			},
			{
				type: 'list',
				items: [
					'{ui:budgets.modal.detail.allocated}: the amount you set.',
					'{ui:budgets.modal.detail.committed}: spend that is promised but not yet invoiced. That means requisitions linked to this budget that are awaiting approval or approved, plus the uninvoiced part of the purchase orders they became.',
					'{ui:budgets.modal.detail.actual}: invoices coded to this department, project, cost center or GL account that have been approved or gone further. When the budget has start and end dates, only invoices dated inside them count.',
					'{ui:budgets.modal.detail.remaining}: allocated minus committed minus actual. A negative figure means the budget is overspent.'
				]
			},
			{
				type: 'note',
				tone: 'tip',
				text: 'A budget only counts spend in its own currency; nothing is converted. A budget set up for one subsidiary only counts that subsidiary\'s invoices.'
			},
			{
				type: 'note',
				tone: 'caution',
				text: 'A budget tracks spend; it doesn\'t stop it. A requisition or invoice that takes a budget over is not refused, so check {ui:budgets.modal.detail.remaining} before you approve.'
			},
			{
				type: 'note',
				tone: 'role',
				text: 'Admins and CFOs create, edit and delete budgets. AP managers can view them. AP clerks don\'t see this page.'
			}
		]
	}
];

export default sections;
