// The sections of the guide `segregation-of-duties` (its id, title and summary are in ../concepts.ts).
// Loaded on its own, by lib/help/guideSections.ts, so a /help page carries
// only the guide it shows (frontend/docs/help-centre.md § Bundles).
import type { GuideSection } from '../../types.ts';

const sections: GuideSection[] = [
	{
		heading: 'The idea: no one completes a money path alone',
		blocks: [
			{
				type: 'p',
				text: '[[segregation-of-duties|Segregation of duties]] means the person who creates or shapes a payable is never the person who signs it off. It is the classic accounts payable control, and auditors expect it: if one person can both enter an invoice and approve it, a fictitious or inflated invoice needs no accomplice.'
			},
			{
				type: 'p',
				text: 'FeohLedger enforces this at the point of action, not by policy alone. When a control stops you, the message says which rule applied. That is the system working as intended, not a fault, and the fix is to hand the item to a colleague.'
			},
			{
				type: 'note',
				tone: 'caution',
				text: 'These checks are on by default. An organization with a single operator can switch some of them off, but that is a deliberate admin decision and it is recorded.'
			}
		]
	},
	{
		heading: 'Approving an invoice: the implicated set',
		blocks: [
			{
				type: 'p',
				text: 'You cannot approve an invoice you are *implicated* in. FeohLedger keeps a set of the people who created or shaped each invoice, and refuses approval from anyone in it:'
			},
			{
				type: 'diagram',
				id: 'segregation-of-duties',
				caption:
					'Whoever brought an invoice in or shaped it is refused at approval, with a message naming the rule. A colleague outside that set approves it. The same rule decides who may clear a [[payment-blocking-exception]] on it.'
			},
			{
				type: 'list',
				items: [
					'The person who entered it: whoever uploaded the file, created it by hand, or imported it from a CSV.',
					'For a [[recurring-invoice]], the person who set up the template, plus anyone who later made a material change to it (vendor, amount, currency, GL coding or schedule). One person could otherwise edit a template and approve every invoice it produces.',
					'For an [[intercompany]] mirror payable, everyone implicated in the original invoice. The mirror copies the original\'s terms, so shaping a payable under one entity bars you from approving its mirror under another.',
					'Anyone who typed in the figures of a bill the AI couldn\'t read, an AP clerk who changed an invoice someone else entered, and anyone who recalled an earlier approval of it.'
				]
			},
			{
				type: 'p',
				text: 'Receiving and inspecting are separate duties too: whoever records a goods receipt or a quality inspection by hand for the invoice\'s purchase order can\'t approve the invoices billed against it.'
			},
			{
				type: 'p',
				text: 'In a multi-level [[approval-chain]], one person can also only approve at one level. Signing two levels would turn a two-person check into a one-person one.'
			},
			{
				type: 'p',
				text: 'Some invoices have no employee who created them: ones that arrived by [[email-intake|email]], over [[peppol|PEPPOL]], or from a supplier through the [[supplier-portal]]. Nobody on your team is implicated at the start, so anyone with approval rights may approve them, unless they later keyed its figures by hand or recorded its receipts. Suppliers can never reach an approval, so this does not let a supplier approve their own invoice.'
			}
		]
	},
	{
		heading: 'Clearing a payment-blocking exception',
		blocks: [
			{
				type: 'p',
				text: 'Some exceptions stop an invoice from being paid until a person clears them: suspected duplicates, fraud flags, line totals that do not add up to the header, PO mismatches, quality holds, and payments whose outcome is uncertain. These are [[payment-blocking-exception|payment-blocking exceptions]]. Resolving or dismissing one is effectively a sign-off to pay, so the same rule applies: anyone implicated in the invoice cannot clear its blocking exceptions, and on a PO mismatch or quality hold, neither can whoever approved it.'
			},
			{
				type: 'p',
				text: 'If you are barred, use {ui:exceptions.resolveModal.escalate} instead. Escalating hands the decision to someone else, and the invoice stays blocked until they decide. AI exception agents follow the same rule: an agent run started by a barred person escalates rather than clearing anything.'
			}
		]
	},
	{
		heading: 'Bank changes and payment runs: two people, every time',
		blocks: [
			{
				type: 'list',
				items: [
					'**Vendor bank details.** A change to where a vendor is paid is staged, not applied. A second person must approve it on [[page:/vendors/change-requests]], and the person who proposed it cannot. If a supplier submitted the change through the portal, anyone who set up that supplier\'s portal login (the colleague who invited them, or who reset their password) is also barred. This is the main defence against bank-redirect fraud.',
					'**After a bank change.** Once a change is approved, every unpaid invoice for that vendor gets a fraud flag that blocks payment. The person who approved the change cannot clear those flags, so a third look happens before money goes to the new account.',
					'**Payment runs.** The person who creates a [[payment-run]] cannot execute it or give the CFO sign-off on it. Someone else has to press the button that moves money.'
				]
			}
		]
	},
	{
		heading: 'Splitting duties with custom roles',
		blocks: [
			{
				type: 'p',
				text: 'The four built-in [[role|roles]] bundle duties together. For example, an AP manager can by default both approve vendor bank changes and execute payment runs. If your organization wants those held by different people, an admin can create custom roles on [[page:/admin?tab=roles]] that grant only specific [[permission|permissions]], such as approving bank changes, executing payments or voiding payments.'
			},
			{
				type: 'p',
				text: 'A person\'s access is the combination of all their roles. The CFO sign-off on large payment runs is deliberately kept to the CFO role, so it cannot be handed out through a custom role.'
			},
			{
				type: 'note',
				tone: 'role',
				text: 'Only admins can create and edit roles. Admins and CFOs can review who holds what on [[page:/admin/access-review]].'
			}
		]
	}
];

export default sections;
