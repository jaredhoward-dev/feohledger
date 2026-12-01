// The sections of the guide `design-workflows` (its id, title and summary are in ../setup.ts).
// Loaded on its own, by lib/help/guideSections.ts, so a /help page carries
// only the guide it shows (frontend/docs/help-centre.md § Bundles).
import type { GuideSection } from '../../types.ts';

const sections: GuideSection[] = [
	{
		heading: 'Create or edit a workflow',
		blocks: [
			{
				type: 'p',
				text: 'A [[workflow]] is the series of steps an invoice follows from capture to your ERP. Open [[page:/workflows]] under {ui:nav.group.automation}.'
			},
			{
				type: 'steps',
				items: [
					'Click {ui:workflows.list.newWorkflow}, or {ui:workflows.list.newFromTemplate} to start from a ready-made design.',
					'Open the workflow. Drag steps from the {ui:workflows.builder.palette.title} onto the canvas, or click one to add it at the end.',
					'Select a step to configure it. The usual backbone is {ui:workflows.list.step.extraction}, {ui:workflows.list.step.approval} and {ui:workflows.list.step.erpExport}. You can add conditions that branch on invoice fields, parallel approvals, emails, webhooks and delays.',
					'Click {ui:common.save}. The toggle beside it switches the workflow between {ui:workflows.builder.status.active} and {ui:workflows.builder.status.inactive}.'
				]
			},
			{
				type: 'note',
				tone: 'role',
				text: 'Only administrators can build and change workflows.'
			}
		]
	},
	{
		heading: 'Set who approves and at what amounts',
		blocks: [
			{
				type: 'p',
				text: 'In an {ui:workflows.list.step.approval} step, choose an {ui:workflows.builder.approval.approverAssignment}: manual assignment per invoice, always the same approver, a multi-level chain, or automatic. A chain lets you define approval levels by amount band and by department, GL account or vendor, with several approvers per level and [[escalation]] to other people if a level waits too long. That is an [[approval-chain]].'
			},
			{
				type: 'list',
				items: [
					'An auto-approve amount: invoices under it skip approval.',
					'A CFO approval amount: invoices over it need someone with the CFO role.',
					'A maximum invoice amount: invoices over it are rejected automatically.',
					'{ui:workflows.builder.approval.requireSegregation}: the person who uploaded an invoice cannot approve it.'
				]
			},
			{
				type: 'p',
				text: 'Every [[approval-threshold]] compares the invoice amount converted to your organization’s reporting currency.'
			},
			{
				type: 'note',
				tone: 'caution',
				text: 'Leave segregation of duties on unless you have a deliberate reason. It is the classic control against someone approving their own invoice, and auditors look for it. See [[guide:segregation-of-duties|Segregation of duties]].'
			}
		]
	},
	{
		heading: 'Changes never touch invoices already in flight',
		blocks: [
			{
				type: 'p',
				text: 'When an invoice is created, it takes a copy of the workflow as it stands at that moment. Editing a workflow later only affects new invoices. Anything already moving finishes on the rules it started with, so nobody can change an invoice’s approval path halfway through.'
			},
			{
				type: 'list',
				items: [
					'{ui:workflows.list.action.simulate} runs a sample invoice through the workflow so you can check the route before you save it.',
					'{ui:workflows.list.action.versions} shows every saved version, compares two of them, and can restore an earlier one.',
					'A workflow cannot be deleted while it is active, while it is the default, or while invoices are still running through it.'
				]
			}
		]
	},
	{
		heading: 'Workflows for each entity',
		blocks: [
			{
				type: 'p',
				text: 'If your organization has more than one [[entity]], each can have its own workflow. A workflow you create belongs to the entity selected in the sidebar switcher. An invoice uses its own entity’s active workflow, and falls back to a shared one if the entity has none. Activating a workflow only switches off the others in the same entity.'
			}
		]
	},
	{
		heading: 'Experiments and adaptive suggestions',
		blocks: [
			{
				type: 'p',
				text: '[[page:/experiments]] runs an A/B test between two versions of a workflow’s rules and compares time to approval, touchless rate, exception rate and rejection rate. Experiments only change routing. They never move money.'
			},
			{
				type: 'p',
				text: '[[page:/adaptive]] learns from your approval history. It flags unusual invoices, proposes routing and workflow changes, and can recommend a higher auto-approve amount for vendors with a clean record. Nothing changes until someone applies a suggestion. Raising the threshold is limited to administrators and, like any edit, affects new invoices only.'
			}
		]
	}
];

export default sections;
