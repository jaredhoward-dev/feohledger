// The sections of the guide `fraud-controls` (its id, title and summary are in ../concepts.ts).
// Loaded on its own, by lib/help/guideSections.ts, so a /help page carries
// only the guide it shows (frontend/docs/help-centre.md § Bundles).
import type { GuideSection } from '../../types.ts';

const sections: GuideSection[] = [
	{
		heading: 'Checks on every invoice',
		blocks: [
			{
				type: 'p',
				text: 'Every invoice is checked when it arrives and again whenever it changes. Findings appear as warnings on the invoice, and the serious ones also open an [[exception]].'
			},
			{
				type: 'list',
				items: [
					'**Duplicates.** Another invoice from the same vendor with the same invoice number is flagged, even if the number is written differently (INV-001 and INV 1 count as the same). A separate check spots near-identical documents, such as a resent invoice with one field changed, including across your entities.',
					'**Suspicious patterns.** Round amounts, unusually short payment terms, a large first invoice from a newly added vendor, an amount far above the vendor\'s normal range, a personal email address, and a remit-to address that differs from the vendor\'s last paid invoice. Your admin can tune or switch off the individual rules.',
					'**Split invoices.** Approval limits are checked against the invoice plus the same vendor\'s other recent invoices (the last 7 days unless changed). Splitting one large bill into several small ones does not get it under the CFO threshold.',
					'**Line totals.** If the line items openly disagree with the invoice total, that is flagged. The total is never quietly recalculated from the lines, because the total is what gets paid and what was approved.',
					'**Vendor billing drift.** A charge line the vendor never billed on an earlier approved invoice, a fee that went up since the last one, a late fee when the previous invoice was paid on time, and a charge the linked contract does not list. These are warnings only: they block no payment, but an invoice carrying one is sent to a person rather than approved automatically. Your admin can switch each one off under {ui:org.section.fraud}, {ui:org.fraud.billingDrift}, and set how many earlier invoices a vendor needs before a line counts as new, how closely two descriptions must match to be the same charge, and how far a fee may rise before it warns; each field shows its default.'
				]
			},
			{
				type: 'p',
				text: 'Suspected duplicates, fraud flags and line-total disagreements are [[payment-blocking-exception|payment-blocking]], as are PO mismatches, quality holds and payment-reconciliation holds (see [[guide:how-matching-works|How matching works]]). An invoice can still be approved, but no payment run will include it until someone who is not implicated in the invoice resolves or dismisses the exception.'
			}
		]
	},
	{
		heading: 'Protecting vendor bank details',
		blocks: [
			{
				type: 'p',
				text: 'Redirecting a vendor\'s payments to a fraudster\'s account is the most damaging attack on accounts payable, so a [[bank-change-request|bank change]] goes through several layers:'
			},
			{
				type: 'steps',
				items: [
					'The change is staged, not applied. Nothing changes until a second person approves it on [[page:/vendors/change-requests]], and the proposer can never approve their own request.',
					'Once approved, the vendor is re-screened against the new details.',
					'Every unpaid invoice for that vendor gets a fraud flag that blocks payment, and the person who approved the change cannot clear it. Someone else confirms before money goes to the new account.'
				]
			},
			{
				type: 'p',
				text: 'Full bank account numbers never appear in the audit trail or in error messages; only the last four digits do.'
			}
		]
	},
	{
		heading: 'Sanctions screening',
		blocks: [
			{
				type: 'p',
				text: 'Vendors are [[sanctions-screening|screened]] against sanctions and watch lists before every payment. Where screening is switched on for your organization, they are also screened when they are created, when their name, tax ID or bank country changes, and on a regular schedule.'
			},
			{
				type: 'list',
				items: [
					'A confirmed match blocks all payments to the vendor. The block stays until someone with permission to block vendors deliberately lifts it.',
					'A result that needs review puts the payment on {ui:payments.status.pendingCompliance} and opens an exception. Releasing it re-runs the same screen, so a hold cannot be pushed through without the underlying problem being fixed.',
					'If screening cannot run at all, the payment is held rather than sent unscreened.'
				]
			},
			{
				type: 'p',
				text: 'Screening results and the review queue are on [[page:/vendors/screening]].'
			}
		]
	},
	{
		heading: 'Checks on the money itself',
		blocks: [
			{
				type: 'list',
				items: [
					'**Positive Pay.** For check payments, you can send your bank a file of the checks you actually issued from [[page:/positive-pay]]. The bank refuses to clear an altered or unknown check, and any such items the bank reports back become fraud flags. See [[positive-pay]].',
					'**Settlement checks.** When a payment processor confirms a payment, FeohLedger compares the amount and currency it reports with what you authorized. A difference raises a fraud flag, and an invoice that was paid short is held back from {ui:invoices.status.paid}.',
					'**Two people per payment run.** The person who creates a run cannot execute it, and runs above your threshold need a CFO\'s sign-off. See [[guide:how-payments-work|How payments work]].'
				]
			}
		]
	},
	{
		heading: 'The audit trail and step-up',
		blocks: [
			{
				type: 'p',
				text: 'Every status change, approval, payment, void, bank change and settings change writes a row to the [[audit-trail]]. Rows can be added but never edited or deleted, so the record of who did what cannot be rewritten after the fact. Admins and CFOs can search it on [[page:/audit]].'
			},
			{
				type: 'p',
				text: '[[step-up|Step-up]] asks you to prove it is really you, with your authenticator code or passkey, before an especially sensitive action, such as changing your own sign-in factors, granting someone an admin role or changing a role\'s permissions, creating an API key, changing single sign-on or payment-provider credentials, closing the workspace, or exporting a privacy request with unmasked bank details. A stolen session on its own is not enough for any of these.'
			}
		]
	}
];

export default sections;
