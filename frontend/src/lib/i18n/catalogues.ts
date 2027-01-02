import { en } from './locales/en';
import type { Messages, SliceMessages, SliceName } from './messages';
import type { Locale } from './locale';

// One loader per supported locale, typed `Record<Locale, …>` so adding a
// locale to SUPPORTED_LOCALES without a catalogue here is a compile error.
// English resolves synchronously (it is the static fallback dict + the
// prerender default); every other locale is a dynamic import() so it
// splits into its own chunk and only downloads when actually selected —
// the i18n layer adds ~nothing to the initial payload.
//
// Used by the runtime (store.svelte.ts) to switch locale and by
// messages_parity.test.ts to validate every shipped catalogue without
// hard-coding the locale list.
export const CATALOGUE_LOADERS: Record<Locale, () => Promise<Messages>> = {
	en: () => Promise.resolve(en),
	de: () => import('./locales/de').then((m) => m.messages),
	fr: () => import('./locales/fr').then((m) => m.messages),
	es: () => import('./locales/es').then((m) => m.messages),
	'pt-BR': () => import('./locales/pt-BR').then((m) => m.messages),
	ja: () => import('./locales/ja').then((m) => m.messages),
};

// The lazy catalogue slices: keys only a bounded part of the app renders, one
// more chunk per locale each, loaded by `ensureSlices()`. They exist because
// the largest catalogue kept reaching the 100 KB per-chunk budget in
// web-bundle-budget.yml.
//
//   help     — glossary, guide chrome, diagram labels. Loaded by /help and by
//              every ⓘ HelpTip (decisions §261).
//   settings — org / SSO / admin / billing / sweep-health screens, and the
//              /adaptive and /experiments automation screens. Loaded by
//              /organization, /admin, /billing, /adaptive, /experiments and
//              /help (§300).
//   portal   — the supplier portal. Loaded by /portal (§300).
//   marketing — the apex landing page's copy and /find-workspace. Loaded by
//              `Landing.svelte` (which the root layout renders on the apex, so
//              no route load reaches it — it awaits the slice before it draws)
//              and by /find-workspace's `+layout.ts`. The pricing grid's
//              `marketing.pricing.*` keys stay in the main catalogue, which
//              `m()` reads first: `pricing.test.ts` holds them to the main
//              catalogues by import.
//   refusal  — the coded-refusal sentences (`api/codedRefusals.ts`) and the
//              refused-ERP-push ones (`erpRefusal.*`, `api/erpRefusals.ts`). A
//              refusal can follow any API call on any page, so no route can
//              gate it: it is PRELOADED (below) — `initLocale` asks for it with
//              the main catalogue at startup — and its two readers treat a key
//              that does not resolve yet as "cannot state this"
//              (`api/resolvedOnly.ts`), so the caller shows the server's
//              sentence (or the stored `last_error`) instead. A `refusal.*`
//              key a page renders through `m()` directly stays in the main
//              catalogue (`refusal.expenseReportForeignLine`,
//              `refusal.expenseCardMatchedField`).
//   audit    — the /audit console's action labels (`audit.action.*`, one per
//              AuditLog.action token, and `audit.actionPattern.*`). Loaded by
//              /audit's `+layout.ts`, and by InvoiceModal itself for its
//              Activity timeline, which opens on several routes (§522). The console's own chrome (`audit.col.*`,
//              `audit.verify.*`, …) stays in the main catalogue.
//   workspaces — the sidebar's workspace switcher, the profile's "Your
//              workspaces" card and the per-workspace notes on its sessions
//              and out-of-office panels (#614 Phase 4, §739). Loaded by
//              /profile's `+layout.ts`, and by `layout/WorkspaceSwitcher`
//              itself, which the sidebar mounts only for an account with
//              somewhere to switch to and which draws nothing until the
//              slice lands.
//   vendors  — the /vendors screens (list, change requests, screening, portal
//              logins), their dialogs, and /vendor-statements (`vendors.*`,
//              `vendorStatements.*`). Loaded by the `+layout.ts` of /vendors
//              and /vendor-statements (§893). A `vendors.*` key a shared
//              component renders on other routes (the vendor picker, the
//              screening badge, the vendor modal opened from an invoice) stays
//              in the main catalogue.
//   tax      — /tax's marks of what changed after a year was filed
//              (`tax.filedMarks.*`, §905), its filed batches with their status
//              (`tax.filings.*`, §914) and its list of a vendor's
//              payments that need a US-dollar figure (`tax.usdFigures.*`,
//              §910). Loaded by /tax's `+layout.ts`.
//              The rest of `tax.*` stays in the main catalogue.
//   payments — the /payments screens (queue, runs, payment history, cards,
//              rebates) and their dialogs (`payments.*`, `paymentRuns.*`).
//              Loaded by /payments' `+layout.ts` and by /help's (§959). A
//              key shared code renders elsewhere (the payment status labels
//              in lib/types/payment.ts, the run-retry wording, the USD-figure
//              dialogs /tax opens, the help PaymentRun diagram) stays in the
//              main catalogue.
//   expenses — the /expenses screens: expenses, reports, pre-approvals,
//              policies and corporate cards (`expenses.*`). Loaded by
//              /expenses' `+layout.ts` and by /help's (§998). The status
//              and method labels in lib/types/expense.ts, which the
//              coded-refusal registry reads, stay in the main catalogue,
//              as do the dialogs' own `expenseModal.*` / `policyModal.*`.
//
// Every slice is lazy in EVERY locale, English included: keeping English out of
// the entry chunk is half of what the split buys. A route-scoped slice
// (settings, portal, marketing, audit, workspaces, vendors, tax, payments,
// expenses) is awaited by the route's `+layout.ts` before it renders, so nothing ever reads it unloaded.
// A HelpTip renders on any page with no route load to wait on, so it shows the
// term in plain words, and says its definition is loading, until help lands.
//
// `slices.test.ts` proves every key of a slice is rendered only where that
// slice is loaded; messages_parity.test.ts holds each slice to the same parity
// rules as the main catalogue.
export const SLICE_LOADERS: { [S in SliceName]: Record<Locale, () => Promise<SliceMessages[S]>> } = {
	help: {
		en: () => import('./locales/help/en').then((m) => m.enHelp),
		de: () => import('./locales/help/de').then((m) => m.messages),
		fr: () => import('./locales/help/fr').then((m) => m.messages),
		es: () => import('./locales/help/es').then((m) => m.messages),
		'pt-BR': () => import('./locales/help/pt-BR').then((m) => m.messages),
		ja: () => import('./locales/help/ja').then((m) => m.messages),
	},
	settings: {
		en: () => import('./locales/settings/en').then((m) => m.enSettings),
		de: () => import('./locales/settings/de').then((m) => m.messages),
		fr: () => import('./locales/settings/fr').then((m) => m.messages),
		es: () => import('./locales/settings/es').then((m) => m.messages),
		'pt-BR': () => import('./locales/settings/pt-BR').then((m) => m.messages),
		ja: () => import('./locales/settings/ja').then((m) => m.messages),
	},
	portal: {
		en: () => import('./locales/portal/en').then((m) => m.enPortal),
		de: () => import('./locales/portal/de').then((m) => m.messages),
		fr: () => import('./locales/portal/fr').then((m) => m.messages),
		es: () => import('./locales/portal/es').then((m) => m.messages),
		'pt-BR': () => import('./locales/portal/pt-BR').then((m) => m.messages),
		ja: () => import('./locales/portal/ja').then((m) => m.messages),
	},
	marketing: {
		en: () => import('./locales/marketing/en').then((m) => m.enMarketing),
		de: () => import('./locales/marketing/de').then((m) => m.messages),
		fr: () => import('./locales/marketing/fr').then((m) => m.messages),
		es: () => import('./locales/marketing/es').then((m) => m.messages),
		'pt-BR': () => import('./locales/marketing/pt-BR').then((m) => m.messages),
		ja: () => import('./locales/marketing/ja').then((m) => m.messages),
	},
	refusal: {
		en: () => import('./locales/refusal/en').then((m) => m.enRefusal),
		de: () => import('./locales/refusal/de').then((m) => m.messages),
		fr: () => import('./locales/refusal/fr').then((m) => m.messages),
		es: () => import('./locales/refusal/es').then((m) => m.messages),
		'pt-BR': () => import('./locales/refusal/pt-BR').then((m) => m.messages),
		ja: () => import('./locales/refusal/ja').then((m) => m.messages),
	},
	audit: {
		en: () => import('./locales/audit/en').then((m) => m.enAudit),
		de: () => import('./locales/audit/de').then((m) => m.messages),
		fr: () => import('./locales/audit/fr').then((m) => m.messages),
		es: () => import('./locales/audit/es').then((m) => m.messages),
		'pt-BR': () => import('./locales/audit/pt-BR').then((m) => m.messages),
		ja: () => import('./locales/audit/ja').then((m) => m.messages),
	},
	workspaces: {
		en: () => import('./locales/workspaces/en').then((m) => m.enWorkspaces),
		de: () => import('./locales/workspaces/de').then((m) => m.messages),
		fr: () => import('./locales/workspaces/fr').then((m) => m.messages),
		es: () => import('./locales/workspaces/es').then((m) => m.messages),
		'pt-BR': () => import('./locales/workspaces/pt-BR').then((m) => m.messages),
		ja: () => import('./locales/workspaces/ja').then((m) => m.messages),
	},
	vendors: {
		en: () => import('./locales/vendors/en').then((m) => m.enVendors),
		de: () => import('./locales/vendors/de').then((m) => m.messages),
		fr: () => import('./locales/vendors/fr').then((m) => m.messages),
		es: () => import('./locales/vendors/es').then((m) => m.messages),
		'pt-BR': () => import('./locales/vendors/pt-BR').then((m) => m.messages),
		ja: () => import('./locales/vendors/ja').then((m) => m.messages),
	},
	tax: {
		en: () => import('./locales/tax/en').then((m) => m.enTax),
		de: () => import('./locales/tax/de').then((m) => m.messages),
		fr: () => import('./locales/tax/fr').then((m) => m.messages),
		es: () => import('./locales/tax/es').then((m) => m.messages),
		'pt-BR': () => import('./locales/tax/pt-BR').then((m) => m.messages),
		ja: () => import('./locales/tax/ja').then((m) => m.messages),
	},
	payments: {
		en: () => import('./locales/payments/en').then((m) => m.enPayments),
		de: () => import('./locales/payments/de').then((m) => m.messages),
		fr: () => import('./locales/payments/fr').then((m) => m.messages),
		es: () => import('./locales/payments/es').then((m) => m.messages),
		'pt-BR': () => import('./locales/payments/pt-BR').then((m) => m.messages),
		ja: () => import('./locales/payments/ja').then((m) => m.messages),
	},
	expenses: {
		en: () => import('./locales/expenses/en').then((m) => m.enExpenses),
		de: () => import('./locales/expenses/de').then((m) => m.messages),
		fr: () => import('./locales/expenses/fr').then((m) => m.messages),
		es: () => import('./locales/expenses/es').then((m) => m.messages),
		'pt-BR': () => import('./locales/expenses/pt-BR').then((m) => m.messages),
		ja: () => import('./locales/expenses/ja').then((m) => m.messages),
	},
};

/**
 * Each slice's key prefixes. A key the main catalogue lacks belongs to the
 * slice whose prefix it starts with; a key under one of these prefixes that
 * shared code renders stays in the main catalogue, which `m()` reads first.
 * Lets the runtime place a key without bundling the slice's key list.
 * `slices.test.ts` proves every slice key carries one of its slice's prefixes
 * and that no prefix is claimed twice.
 */
export const SLICE_PREFIXES: Record<SliceName, readonly string[]> = {
	help: ['help.'],
	settings: ['org.', 'orgSso.', 'admin.', 'billing.', 'sweepHealth.', 'adaptive.', 'experiments.'],
	portal: ['portal.'],
	marketing: ['marketing.'],
	refusal: ['refusal.', 'erpRefusal.'],
	audit: ['audit.action.', 'audit.actionPattern.', 'audit.extractionReason.', 'audit.via'],
	workspaces: ['workspaces.'],
	vendors: ['vendors.', 'vendorStatements.'],
	tax: ['tax.filedMarks.', 'tax.filings.', 'tax.usdFigures.'],
	payments: ['payments.', 'paymentRuns.'],
	expenses: ['expenses.'],
};

/**
 * Slices no route can gate, because shared code anywhere may need them: the
 * store asks for them with the main catalogue as the app starts (`initLocale`),
 * so they arrive with the reader's language rather than when a route loads.
 * They are NOT awaited before the first paint, so whatever reads one must cope
 * with it being absent — `slices.test.ts` allows their keys only in the files
 * listed in its PRELOADED_READERS, which do.
 */
export const PRELOADED_SLICES: readonly SliceName[] = ['refusal'];

export const SLICE_NAMES = Object.keys(SLICE_LOADERS) as SliceName[];

/** The slice a key not in the main catalogue lives in, by prefix. */
export function sliceOf(key: string): SliceName | undefined {
	for (const name of SLICE_NAMES) if (SLICE_PREFIXES[name].some((p) => key.startsWith(p))) return name;
	return undefined;
}
