// The sections of the guide `ai-in-feohledger` (its id, title and summary are in ../concepts.ts).
// Loaded on its own, by lib/help/guideSections.ts, so a /help page carries
// only the guide it shows (frontend/docs/help-centre.md § Bundles).
import type { GuideSection } from '../../types.ts';

const sections: GuideSection[] = [
	{
		heading: 'Reading invoices',
		blocks: [
			{
				type: 'p',
				text: '[[extraction|Extraction]] reads an uploaded invoice and fills in the vendor, amounts, dates, line items and a suggested GL code. Each field carries a [[confidence-score]], and fields the AI was unsure of are marked for you to check.'
			},
			{
				type: 'list',
				items: [
					'Structured e-invoices (such as those arriving over PEPPOL) are read exactly from their data, with no AI guesswork.',
					'Before finishing, extraction checks its own work: do the subtotal and tax add up to the total, is the due date after the invoice date, do the lines add up? A failed check lowers confidence and adds a warning.',
					'Once your chart of accounts is set up, a suggested GL code must exist in the invoice\'s own chart. Codes the AI invents are dropped and flagged.',
					'When you correct a field for a vendor, that correction can be reused on the vendor\'s next invoice for fields the AI was unsure of. These appear under {ui:invoices.modal.priors.cacheGroupTitle}.',
					'If the vendor is not recognized, a new vendor record is created as unverified and the invoice is flagged so someone checks it.'
				]
			},
			{
				type: 'note',
				tone: 'caution',
				text: 'Extracted invoices go to a person for review. Your admin can switch on auto-approval for very high-confidence invoices, but it is off by default, and it never applies to an invoice that needs CFO approval or exceeds the maximum amount.'
			}
		]
	},
	{
		heading: 'Answering questions',
		blocks: [
			{
				type: 'p',
				text: 'The [[ai-assistant]] on [[page:/assistant]] answers plain-language questions such as "what is waiting for my approval?" or "what do we owe next month?". It can only look things up: it lists invoices, finds invoices by description, shows vendor spend, shows the approval queue and, for admins, AP managers and CFOs, forecasts upcoming payments. It cannot change anything.'
			},
			{
				type: 'p',
				text: 'It only sees your organization\'s data, and only the entity you have selected. The [[page:/cash-flow]] copilot goes one step further for finance leaders: it can propose a payment plan and create a *draft* payment run from it. A draft moves no money; it still needs the normal sign-offs and a person to execute it.'
			}
		]
	},
	{
		heading: 'Working exceptions',
		blocks: [
			{
				type: 'p',
				text: '[[exception-agent|Exception agents]] can work certain exceptions for you: a small PO amount mismatch, an invoice missing its PO link, or a missing GL code that the vendor\'s history makes obvious. An agent only runs when a person clicks {ui:exceptions.agents.run.action} on the {ui:exceptions.tab.agents} tab of [[page:/exceptions]].'
			},
			{
				type: 'list',
				items: [
					'By default agents are set to the most cautious level, where they never act on their own: they explain what they found and escalate to a person. Your admin can allow them to act when they are highly confident.',
					'When an agent does act, it may correct the invoice and approve it, but only with the authority of the person who started it. Every normal check still applies: segregation of duties, named approvers, the CFO threshold and the maximum amount. If any check would refuse that person, the agent escalates instead.',
					'Agents never clear suspected duplicates or fraud flags. Those always go to a person.',
					'Every agent decision, with its confidence and reasoning, is logged on the {ui:exceptions.tab.agents} tab, and any change it makes is also in the audit trail.'
				]
			}
		]
	},
	{
		heading: 'Suggestions from your history',
		blocks: [
			{
				type: 'p',
				text: 'Several features learn from your own past invoices and approvals. These use plain statistics, not an AI model, and they only suggest:'
			},
			{
				type: 'list',
				items: [
					'**Data enrichment** suggests the GL code, cost center or payment terms a vendor usually has, flags unit prices far from that vendor\'s norm, and points out vendor records that look like duplicates. It never overwrites a value already on the invoice, and duplicate vendors are only merged when a person confirms.',
					'[[adaptive-workflow|Adaptive workflows]] on [[page:/adaptive]] spot unusual invoices, recommend which approver to route an invoice to, and suggest raising the auto-approve limit when vendors\' approval history supports it. Nothing changes until a person clicks to apply a suggestion, and raising the auto-approve limit is admin-only and recorded like any other workflow change.'
				]
			}
		]
	},
	{
		heading: 'What AI never does',
		blocks: [
			{
				type: 'list',
				items: [
					'It never moves money: no AI feature executes a payment run or sends a payment.',
					'It never approves a vendor bank change, blocks or unblocks a vendor, or changes who has access.',
					'It never bypasses segregation of duties, the CFO threshold or any other approval control. Where it acts, it acts as the person who asked, with that person\'s limits.',
					'It never clears a payment-blocking exception.',
					'It never reads another organization\'s data.'
				]
			},
			{
				type: 'note',
				tone: 'tip',
				text: 'If an AI result looks wrong, correct it. Corrections to extracted fields are recorded and help the next invoice from the same vendor.'
			}
		]
	}
];

export default sections;
