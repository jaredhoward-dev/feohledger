// Each employee guide's sections, loaded on demand. A guide's id, title,
// summary and links are in guides/<area>.ts (joined by content.ts), which every
// /help page imports; its sections — the prose, ~95% of the text — are one
// lazy chunk per guide, so a /help page carries only the guide it shows
// (frontend/docs/help-centre.md § Bundles):
//
//  - /help/guides/[id]'s +page.ts awaits `loadGuide` for its own guide, so the
//    guide is whole on the first frame;
//  - /help/search's +page.ts awaits `loadGuides` for all of them, because
//    search reads the prose.
//
// The map is written out (not import.meta.glob) so slices.test.ts's import
// scan sees each body's {ui:…} references reached from here; content.test.ts
// fails if a guide has no entry or an entry no guide.

import type { Guide, GuideMeta, GuideSection } from './types.ts';

type Loader = () => Promise<{ default: GuideSection[] }>;

export const GUIDE_SECTIONS: Record<string, Loader> = {
	'getting-around': () => import('./guides/sections/getting-around.ts'),
	'start-ap-clerk': () => import('./guides/sections/start-ap-clerk.ts'),
	'start-ap-manager': () => import('./guides/sections/start-ap-manager.ts'),
	'start-cfo': () => import('./guides/sections/start-cfo.ts'),
	'start-admin': () => import('./guides/sections/start-admin.ts'),
	'capture-invoices': () => import('./guides/sections/capture-invoices.ts'),
	'review-invoice': () => import('./guides/sections/review-invoice.ts'),
	'approve-invoices': () => import('./guides/sections/approve-invoices.ts'),
	'match-invoices': () => import('./guides/sections/match-invoices.ts'),
	'work-exceptions': () => import('./guides/sections/work-exceptions.ts'),
	'credit-memos': () => import('./guides/sections/credit-memos.ts'),
	'recurring-invoices': () => import('./guides/sections/recurring-invoices.ts'),
	'run-payments': () => import('./guides/sections/run-payments.ts'),
	'pay-outside-feohledger': () => import('./guides/sections/pay-outside-feohledger.ts'),
	'void-payment': () => import('./guides/sections/void-payment.ts'),
	'reconcile-bank': () => import('./guides/sections/reconcile-bank.ts'),
	'positive-pay-files': () => import('./guides/sections/positive-pay-files.ts'),
	'vendor-statements': () => import('./guides/sections/vendor-statements.ts'),
	'early-payment-discounts': () => import('./guides/sections/early-payment-discounts.ts'),
	'virtual-cards': () => import('./guides/sections/virtual-cards.ts'),
	'reports-and-analytics': () => import('./guides/sections/reports-and-analytics.ts'),
	'use-assistant': () => import('./guides/sections/use-assistant.ts'),
	'add-vendor': () => import('./guides/sections/add-vendor.ts'),
	'change-vendor-bank-details': () => import('./guides/sections/change-vendor-bank-details.ts'),
	'review-screening': () => import('./guides/sections/review-screening.ts'),
	'raise-requisition': () => import('./guides/sections/raise-requisition.ts'),
	'purchase-orders-receipts': () => import('./guides/sections/purchase-orders-receipts.ts'),
	'submit-expenses': () => import('./guides/sections/submit-expenses.ts'),
	'manage-contracts': () => import('./guides/sections/manage-contracts.ts'),
	'manage-budgets': () => import('./guides/sections/manage-budgets.ts'),
	'secure-your-account': () => import('./guides/sections/secure-your-account.ts'),
	'work-in-several-workspaces': () => import('./guides/sections/work-in-several-workspaces.ts'),
	'manage-users-roles': () => import('./guides/sections/manage-users-roles.ts'),
	'workspace-ownership': () => import('./guides/sections/workspace-ownership.ts'),
	'accounting-firms': () => import('./guides/sections/accounting-firms.ts'),
	'configure-organization': () => import('./guides/sections/configure-organization.ts'),
	'manage-subscription': () => import('./guides/sections/manage-subscription.ts'),
	'connect-erp': () => import('./guides/sections/connect-erp.ts'),
	'design-workflows': () => import('./guides/sections/design-workflows.ts'),
	'manage-entities': () => import('./guides/sections/manage-entities.ts'),
	'api-and-webhooks': () => import('./guides/sections/api-and-webhooks.ts'),
	'audit-and-compliance': () => import('./guides/sections/audit-and-compliance.ts'),
	'invoice-lifecycle': () => import('./guides/sections/invoice-lifecycle.ts'),
	'segregation-of-duties': () => import('./guides/sections/segregation-of-duties.ts'),
	'how-matching-works': () => import('./guides/sections/how-matching-works.ts'),
	'fraud-controls': () => import('./guides/sections/fraud-controls.ts'),
	'how-payments-work': () => import('./guides/sections/how-payments-work.ts'),
	'currencies-and-entities': () => import('./guides/sections/currencies-and-entities.ts'),
	'ai-in-feohledger': () => import('./guides/sections/ai-in-feohledger.ts'),
};

/** The guide, sections and all; rejects if `meta` has no sections module. */
export async function loadGuide(meta: GuideMeta): Promise<Guide> {
	const load = GUIDE_SECTIONS[meta.id];
	if (!load) throw new Error(`no sections for guide ${meta.id}`);
	return { ...meta, sections: (await load()).default };
}

/** Every guide in `metas`, sections and all, in the same order. */
export const loadGuides = (metas: readonly GuideMeta[]): Promise<Guide[]> => Promise.all(metas.map(loadGuide));
