/**
 * The landing pages for the searches buyers actually make (#858).
 *
 * This file is the pages' SHAPE: which catalogue key sits where. The words are
 * in the `marketing` catalogue slice, in all six locales (`marketing.landing.*`
 * in `lib/i18n/locales/marketing/`), since the operator approved the English
 * wording on 2026-12-09 (docs/decisions.md §716). The prerendered HTML a
 * crawler reads is still English, as it is for every public page (§711): the
 * build knows no visitor, and the reader's locale is applied after hydration.
 *
 * Every sentence is a claim about the product, and each was checked against
 * the code when it was written (the sources are noted per page below). Change
 * a claim only with the code in front of you, and change it in every locale in
 * the same commit: `docs/marketing-substantiation.md` governs figures, and
 * this copy deliberately carries none — no counts, prices, percentages or
 * durations — so a plan or limit change cannot make it false. Prices live on
 * `/pricing`, generated from the plan catalogue.
 *
 * Pure data, no `$app/*` and no store: `landingPages.test.ts` reads it against
 * the six catalogues and checks every page has its route, links only to real
 * pages, and stays free of figures and placeholder markers in every locale.
 */
import type { MessageKey } from '#lib/i18n/messages.ts';
import type { LandingPagePath } from '#lib/seo/sitePages.ts';

export interface LandingSection {
	heading: MessageKey;
	/** Paragraphs. */
	body: readonly MessageKey[];
	/** An optional list under the paragraphs. */
	points?: readonly MessageKey[];
}

export interface LandingQuestion {
	question: MessageKey;
	answer: MessageKey;
}

export interface LandingPageCopy {
	path: LandingPagePath;
	/** `<title>`, product name included. */
	title: MessageKey;
	/** Meta description: what a search result shows. */
	description: MessageKey;
	eyebrow: MessageKey;
	/** The page's one `<h1>`. */
	heading: MessageKey;
	lede: MessageKey;
	sections: readonly LandingSection[];
	questions: readonly LandingQuestion[];
	/** Links to the other public pages that answer the next question. */
	related: readonly { href: string; label: MessageKey }[];
}

/**
 * The accounting systems with a real adapter, as their makers name them
 * (backend/app/services/erp_adapters/, backend/docs/adapter-patterns.md), as
 * one list per locale so each language joins it its own way. Sentences that
 * name the systems carry an `{erps}` placeholder; every landing string is
 * rendered with this key's text as that parameter.
 */
export const LANDING_ERP_NAMES_MESSAGE = 'marketing.landing.erpNames' satisfies MessageKey;

// Sources: backend/app/api/partner.py, services/partner_capability.py,
// docs/white-label.md § Partner / reseller admin, decisions §679, §703;
// multi-workspace sign-in decisions §682, §698, §703; database-per-tenant
// docs/multi-tenancy.md.
const bookkeepingFirms: LandingPageCopy = {
	path: '/bookkeeping-firms',
	title: 'marketing.landing.firms.title',
	description: 'marketing.landing.firms.description',
	eyebrow: 'marketing.landing.firms.eyebrow',
	heading: 'marketing.landing.firms.heading',
	lede: 'marketing.landing.firms.lede',
	sections: [
		{
			heading: 'marketing.landing.firms.s1.h',
			body: ['marketing.landing.firms.s1.p1'],
			points: [
				'marketing.landing.firms.s1.li1',
				'marketing.landing.firms.s1.li2',
				'marketing.landing.firms.s1.li3',
			],
		},
		{
			heading: 'marketing.landing.firms.s2.h',
			body: ['marketing.landing.firms.s2.p1', 'marketing.landing.firms.s2.p2'],
		},
		{
			heading: 'marketing.landing.firms.s3.h',
			body: ['marketing.landing.firms.s3.p1'],
		},
		{
			heading: 'marketing.landing.firms.s4.h',
			body: [],
			points: [
				'marketing.landing.firms.s4.li1',
				'marketing.landing.firms.s4.li2',
				'marketing.landing.firms.s4.li3',
				'marketing.landing.firms.s4.li4',
				'marketing.landing.firms.s4.li5',
			],
		},
	],
	questions: [
		{ question: 'marketing.landing.firms.q1', answer: 'marketing.landing.firms.a1' },
		{ question: 'marketing.landing.firms.q2', answer: 'marketing.landing.firms.a2' },
		{ question: 'marketing.landing.firms.q3', answer: 'marketing.landing.firms.a3' },
	],
	related: [
		{ href: '/multi-client-accounts-payable', label: 'marketing.landing.link.multi' },
		{ href: '/approve-bills-by-email', label: 'marketing.landing.link.email' },
		{ href: '/pricing', label: 'marketing.nav.pricing' },
	],
};

// Sources: decisions §682, §698, §703 (one login, several workspaces; no
// switcher yet — docs/followups.md); backend/docs/email-intake.md (an address
// per workspace); backend/docs/workflow-design.md; erp_adapters/.
const multiClient: LandingPageCopy = {
	path: '/multi-client-accounts-payable',
	title: 'marketing.landing.multi.title',
	description: 'marketing.landing.multi.description',
	eyebrow: 'marketing.landing.multi.eyebrow',
	heading: 'marketing.landing.multi.heading',
	lede: 'marketing.landing.multi.lede',
	sections: [
		{
			heading: 'marketing.landing.multi.s1.h',
			body: ['marketing.landing.multi.s1.p1'],
		},
		{
			heading: 'marketing.landing.multi.s2.h',
			body: ['marketing.landing.multi.s2.p1'],
		},
		{
			heading: 'marketing.landing.multi.s3.h',
			body: ['marketing.landing.multi.s3.p1'],
		},
		{
			heading: 'marketing.landing.multi.s4.h',
			body: ['marketing.landing.multi.s4.p1'],
		},
		{
			heading: 'marketing.landing.multi.s5.h',
			body: ['marketing.landing.multi.s5.p1'],
		},
	],
	questions: [
		{ question: 'marketing.landing.multi.q1', answer: 'marketing.landing.multi.a1' },
		{ question: 'marketing.landing.multi.q2', answer: 'marketing.landing.multi.a2' },
		{ question: 'marketing.landing.multi.q3', answer: 'marketing.landing.multi.a3' },
	],
	related: [
		{ href: '/bookkeeping-firms', label: 'marketing.footer.bookkeepingFirms' },
		{ href: '/approve-bills-by-email', label: 'marketing.landing.link.email' },
		{ href: '/pricing', label: 'marketing.nav.pricing' },
	],
};

// Sources: backend/app/api/email_actions.py, services/email_action_token.py
// (signed, single-use, bound to the invoice as it stood; a confirm page so a
// link scanner cannot act; the normal review path, so SoD, limits and the CFO
// gate apply); payment status back from QuickBooks Online and Xero
// (payment_erp_sync.py, decisions §317); email intake.
const approveByEmail: LandingPageCopy = {
	path: '/approve-bills-by-email',
	title: 'marketing.landing.email.title',
	description: 'marketing.landing.email.description',
	eyebrow: 'marketing.landing.email.eyebrow',
	heading: 'marketing.landing.email.heading',
	lede: 'marketing.landing.email.lede',
	sections: [
		{
			heading: 'marketing.landing.email.s1.h',
			body: [],
			points: [
				'marketing.landing.email.s1.li1',
				'marketing.landing.email.s1.li2',
				'marketing.landing.email.s1.li3',
				'marketing.landing.email.s1.li4',
			],
		},
		{
			heading: 'marketing.landing.email.s2.h',
			body: ['marketing.landing.email.s2.p1'],
		},
		{
			heading: 'marketing.landing.email.s3.h',
			body: ['marketing.landing.email.s3.p1'],
		},
		{
			heading: 'marketing.landing.email.s4.h',
			body: ['marketing.landing.email.s4.p1'],
		},
		{
			heading: 'marketing.landing.email.s5.h',
			body: ['marketing.landing.email.s5.p1'],
		},
	],
	questions: [
		{ question: 'marketing.landing.email.q1', answer: 'marketing.landing.email.a1' },
		{ question: 'marketing.landing.email.q2', answer: 'marketing.landing.email.a2' },
		{ question: 'marketing.landing.email.q3', answer: 'marketing.landing.email.a3' },
	],
	related: [
		{ href: '/bookkeeping-firms', label: 'marketing.footer.bookkeepingFirms' },
		{ href: '/multi-client-accounts-payable', label: 'marketing.landing.link.multi' },
		{ href: '/pricing', label: 'marketing.nav.pricing' },
	],
};

export const LANDING_PAGES: readonly LandingPageCopy[] = [bookkeepingFirms, multiClient, approveByEmail];

/** The copy for one landing page; total over {@link LandingPagePath}. */
export function landingPage(path: LandingPagePath): LandingPageCopy {
	const found = LANDING_PAGES.find((p) => p.path === path);
	if (!found) throw new Error(`no landing page copy for ${path}`);
	return found;
}

/** Every catalogue key a page renders, in reading order. */
export function landingKeys(page: LandingPageCopy): MessageKey[] {
	return [
		page.title,
		page.description,
		page.eyebrow,
		page.heading,
		page.lede,
		...page.sections.flatMap((s) => [s.heading, ...s.body, ...(s.points ?? [])]),
		...page.questions.flatMap((q) => [q.question, q.answer]),
		...page.related.map((r) => r.label),
	];
}
