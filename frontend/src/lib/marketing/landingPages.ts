/**
 * The landing pages for the searches buyers actually make (#858).
 *
 * DRAFT FOR OPERATOR APPROVAL. Every sentence here is a claim about the
 * product, and each was checked against the code when it was written (the
 * sources are noted per page below). Change a claim only with the code in
 * front of you: `docs/marketing-substantiation.md` governs figures, and this
 * copy deliberately carries none — no counts, prices, percentages or
 * durations — so a plan or limit change cannot make it false. Prices live on
 * `/pricing`, generated from the plan catalogue.
 *
 * English only, like the help centre's guide prose (docs/decisions.md §244,
 * §711): these pages answer English-language searches, the prerendered HTML a
 * crawler reads is English for every public page, and draft copy translated
 * five times over would have to be re-translated with every revision. The
 * page chrome around them (header, footer, call to action) is catalogued in
 * all six locales; `LandingArticle.svelte` marks the article `lang="en"` and
 * tells a reader in another locale that it is English. Translating them, once
 * the copy is approved, is a follow-up in `docs/followups.md`.
 *
 * Pure data: `landingPages.test.ts` checks every page has its route, links
 * only to real pages, and stays free of figures and placeholder markers.
 */
import type { LandingPagePath } from '#lib/seo/sitePages.ts';

export interface LandingSection {
	heading: string;
	/** Paragraphs. */
	body: readonly string[];
	/** An optional list under the paragraphs. */
	points?: readonly string[];
}

export interface LandingQuestion {
	question: string;
	answer: string;
}

export interface LandingPageCopy {
	path: LandingPagePath;
	/** `<title>`, product name included. */
	title: string;
	/** Meta description: what a search result shows. */
	description: string;
	eyebrow: string;
	/** The page's one `<h1>`. */
	heading: string;
	lede: string;
	sections: readonly LandingSection[];
	questions: readonly LandingQuestion[];
	/** Links to the other public pages that answer the next question. */
	related: readonly { href: string; label: string }[];
}

// The accounting systems with a real adapter, as their makers name them
// (backend/app/services/erp_adapters/, backend/docs/adapter-patterns.md).
const ERP_NAMES =
	'QuickBooks Online, Xero, NetSuite, Microsoft Dynamics 365 Business Central, Sage Business Cloud Accounting, Sage Intacct and SYSPRO';

// Sources: backend/app/api/partner.py, services/partner_capability.py,
// docs/white-label.md § Partner / reseller admin, decisions §679, §703;
// multi-workspace sign-in decisions §682, §698, §703; database-per-tenant
// docs/multi-tenancy.md.
const bookkeepingFirms: LandingPageCopy = {
	path: '/bookkeeping-firms',
	title: 'Accounts payable software for bookkeeping firms | FeohLedger',
	description:
		'Run accounts payable for every client from one firm account: create a workspace per client or link one a client already has, and post approved bills to QuickBooks Online, Xero and more.',
	eyebrow: 'For bookkeeping firms',
	heading: 'Accounts payable software for bookkeeping firms',
	lede: 'Turn on partner access and your firm can create a workspace for each client, or link one a client already runs. Every client’s bills, vendors and approvals stay in that client’s own workspace, and your staff work in it with the access the client allows.',
	sections: [
		{
			heading: 'One firm account, a workspace for each client',
			body: [
				'Partner access is a setting your firm’s admin turns on, confirmed with a second factor. From then on your partner page lists every client workspace your firm manages.',
			],
			points: [
				'Create a new workspace for a client from the partner page.',
				'Link a workspace a client already has: the client’s admin creates a single-use code for your firm, and the client’s admins are told when the link is made.',
				'Set each client’s branding, and detach a client when the engagement ends.',
			],
		},
		{
			heading: 'Your staff, with the access each client allows',
			body: [
				'Invite your own staff into a client’s workspace. In a workspace your firm created, they can hold any role. In one a client linked to you, they join as an AP clerk, and only the client’s own admin can give them more.',
				'One login can belong to several workspaces. Each client has its own workspace address, and your staff sign in there with the same account.',
			],
		},
		{
			heading: 'Client books stay separate',
			body: [
				'Each workspace keeps its data in a database of its own, so one client’s vendors, bills and payments never sit beside another’s. Approval rules, approvers and the accounting-system connection are set per client.',
			],
		},
		{
			heading: 'The payables work itself',
			points: [
				'AI reads each invoice — PDFs, scans and photos — into vendor, amounts, dates and line items, and suggests the GL coding for a person to confirm.',
				'Every workspace has its own email address for invoices, so a client’s vendors can send bills straight in.',
				'Approval rules by amount, with several levels, a required CFO sign-off above a limit, and segregation of duties: whoever entered a bill cannot approve it.',
				'Possible duplicates and other warnings are raised for a person to review before anything is paid.',
				`Approved bills post to the client’s accounting system: ${ERP_NAMES}.`,
			],
			body: [],
		},
	],
	questions: [
		{
			question: 'How is a client workspace priced?',
			answer:
				'Each workspace is on its own plan: a flat monthly price with unlimited users. The plans and what each includes are on the pricing page.',
		},
		{
			question: 'Can a client see the other clients my firm works for?',
			answer:
				'No. A client workspace holds only that client’s data, and only your firm’s partner page lists the workspaces it manages.',
		},
		{
			question: 'What happens if a client leaves my firm?',
			answer:
				'Your firm can detach the workspace. The client keeps its workspace and all of its data; your staff who joined through your firm leave with the link.',
		},
	],
	related: [
		{ href: '/multi-client-accounts-payable', label: 'Multi-client accounts payable' },
		{ href: '/approve-bills-by-email', label: 'Approve bills from email' },
		{ href: '/pricing', label: 'Pricing' },
	],
};

// Sources: decisions §682, §698, §703 (one login, several workspaces; no
// switcher yet — docs/followups.md); backend/docs/email-intake.md (an address
// per workspace); backend/docs/workflow-design.md; erp_adapters/.
const multiClient: LandingPageCopy = {
	path: '/multi-client-accounts-payable',
	title: 'Multi-client accounts payable for bookkeepers | FeohLedger',
	description:
		'Keep every client’s payables in its own workspace — its own invoice inbox, approval rules and accounting connection — and work across all of them with one login.',
	eyebrow: 'For bookkeepers with several clients',
	heading: 'Multi-client accounts payable, one client at a time',
	lede: 'Each client gets a workspace of its own: its own address for invoices, its own approval rules and its own connection to the client’s accounting system. You work across them with one login, and nothing from one client ever lands in another’s books.',
	sections: [
		{
			heading: 'A separate workspace for every client',
			body: [
				'A workspace is a client’s whole accounts payable: vendors, bills, approvals, payments and the audit trail. Each keeps its data in a database of its own, and each has its own web address.',
			],
		},
		{
			heading: 'One login across your clients',
			body: [
				'The same account can belong to several workspaces. A client invites you, you accept while signed in, and that workspace is added to your account. Sign in at each client’s workspace address with the same email and password.',
			],
		},
		{
			heading: 'Bills come in on their own',
			body: [
				'Every workspace has its own email address for invoices. Forward a client’s bills there, or have the client’s vendors send them straight in. AI reads each one — PDFs, scans and photos — and suggests the GL coding for you to confirm.',
			],
		},
		{
			heading: 'Each client’s rules, each client’s approvers',
			body: [
				'Set approval rules per client: amount bands, several levels, a required CFO sign-off above a limit. The client’s own approver can approve or reject from the approval email without signing in, and segregation of duties holds throughout.',
			],
		},
		{
			heading: 'Posted to the client’s own ledger',
			body: [
				`Connect each workspace to the client’s accounting system — ${ERP_NAMES}. Approved bills post there, and vendors and the chart of accounts come back from it.`,
			],
		},
	],
	questions: [
		{
			question: 'Is there a switcher between clients?',
			answer:
				'Not yet. Today you sign in at each client’s workspace address, with the same account for all of them.',
		},
		{
			question: 'Do my clients need to pay for extra users?',
			answer:
				'No. Every plan has unlimited users, priced per workspace. See the pricing page for what each plan includes.',
		},
		{
			question: 'I run a firm with staff. Is there more?',
			answer:
				'Yes: partner access lets a firm create client workspaces, link existing ones and invite its staff into them.',
		},
	],
	related: [
		{ href: '/bookkeeping-firms', label: 'For bookkeeping firms' },
		{ href: '/approve-bills-by-email', label: 'Approve bills from email' },
		{ href: '/pricing', label: 'Pricing' },
	],
};

// Sources: backend/app/api/email_actions.py, services/email_action_token.py
// (signed, single-use, bound to the invoice as it stood; a confirm page so a
// link scanner cannot act; the normal review path, so SoD, limits and the CFO
// gate apply); payment status back from QuickBooks Online and Xero
// (payment_erp_sync.py, decisions §317); email intake.
const approveByEmail: LandingPageCopy = {
	path: '/approve-bills-by-email',
	title: 'Approve bills from email, then post to QuickBooks or Xero | FeohLedger',
	description:
		'Approvers approve or reject a bill straight from the approval email — no sign-in — with every approval rule still enforced, and the approved bill posts to QuickBooks Online or Xero.',
	eyebrow: 'Approvals by email',
	heading: 'Approve bills from email, then post them to QuickBooks or Xero',
	lede: 'When a bill needs someone’s approval, the email they receive has Approve and Reject links. One click and a confirmation, and the decision is recorded — no password to remember, and none of the approval rules relaxed.',
	sections: [
		{
			heading: 'How an email approval works',
			points: [
				'Your approval rules decide who approves a bill, and that person gets an email with Approve and Reject links and a link to the bill in the app.',
				'Approve or Reject opens a confirmation page. Nothing changes until the approver confirms there, so a mail scanner that opens links cannot approve anything.',
				'A rejection asks for the reason, which goes back with the bill.',
				'The approved bill posts to your accounting system.',
			],
			body: [],
		},
		{
			heading: 'The same rules as approving in the app',
			body: [
				'An email approval goes through exactly the checks an approval in the app does: the approver’s limit, a required CFO sign-off above it, and segregation of duties — whoever entered a bill cannot approve it. It is recorded in the audit trail under the approver’s name.',
			],
		},
		{
			heading: 'Links that cannot be reused',
			body: [
				'Each link is signed for one approver, one bill and one decision, and it expires. Using either link of an email spends both. If the bill changes after the email was sent, the link stops working and the approver is asked to look at it again.',
			],
		},
		{
			heading: 'Into QuickBooks Online or Xero, and back',
			body: [
				`Approved bills post to QuickBooks Online, Xero and the other systems FeohLedger connects to (${ERP_NAMES}). When a bill is paid in QuickBooks Online or Xero, the payment comes back and the invoice shows as paid.`,
			],
		},
		{
			heading: 'Bills arrive by email too',
			body: [
				'Your workspace has its own email address for invoices. AI reads each bill that lands there — PDFs, scans and photos — so it reaches the approver already filled in.',
			],
		},
	],
	questions: [
		{
			question: 'Does the approver need to sign in?',
			answer:
				'Not to approve or reject from the email. They need an account in your workspace, because approvals are recorded under a person, and they can open the bill in the app from the same email.',
		},
		{
			question: 'What if the email is forwarded?',
			answer:
				'The link acts as the approver it was sent to, under that approver’s limits, and only once. Treat an approval email like any other that carries a decision.',
		},
		{
			question: 'Can approvals come from Slack or Microsoft Teams?',
			answer:
				'Chat messages tell people a bill is waiting and link to it; the decision itself is made in the app or from the approval email.',
		},
	],
	related: [
		{ href: '/bookkeeping-firms', label: 'For bookkeeping firms' },
		{ href: '/multi-client-accounts-payable', label: 'Multi-client accounts payable' },
		{ href: '/pricing', label: 'Pricing' },
	],
};

export const LANDING_PAGES: readonly LandingPageCopy[] = [bookkeepingFirms, multiClient, approveByEmail];

/** The copy for one landing page; total over {@link LandingPagePath}. */
export function landingPage(path: LandingPagePath): LandingPageCopy {
	const found = LANDING_PAGES.find((p) => p.path === path);
	if (!found) throw new Error(`no landing page copy for ${path}`);
	return found;
}
