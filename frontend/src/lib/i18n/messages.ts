// Type-only imports: the settings, portal, marketing, refusal, audit, workspaces, vendors, tax, payments and expenses slices are lazy in every locale,
// English included, so nothing here may pull them into the entry chunk.
import type { en } from './locales/en';
import type { enHelp } from './locales/help/en';
import type { enPortal } from './locales/portal/en';
import type { enSettings } from './locales/settings/en';
import type { enMarketing } from './locales/marketing/en';
import type { enRefusal } from './locales/refusal/en';
import type { enAudit } from './locales/audit/en';
import type { enWorkspaces } from './locales/workspaces/en';
import type { enVendors } from './locales/vendors/en';
import type { enTax } from './locales/tax/en';
import type { enPayments } from './locales/payments/en';
import type { enExpenses } from './locales/expenses/en';

// The catalogue shape: every locale module is `... satisfies Messages`,
// so a missing or extra key is a compile error. Values are plain strings
// (en's value type widens to `string`, not literals) — translations are
// free to differ.
export type Messages = typeof en;

// The lazily loaded catalogue slices: keys only a bounded set of routes (or,
// for help, the ⓘ HelpTip) renders, shipped as one more chunk per locale and
// loaded by `ensureSlices()` (decisions §261, §300). Every slice locale module
// is `... satisfies <Name>Messages`.
export type HelpMessages = typeof enHelp;
export type SettingsMessages = typeof enSettings;
export type PortalMessages = typeof enPortal;
export type MarketingMessages = typeof enMarketing;
export type RefusalMessages = typeof enRefusal;
export type AuditMessages = typeof enAudit;
export type WorkspacesMessages = typeof enWorkspaces;
export type VendorsMessages = typeof enVendors;
export type TaxMessages = typeof enTax;
export type PaymentsMessages = typeof enPayments;
export type ExpensesMessages = typeof enExpenses;

/** Each slice's shape, by name. Adding a slice starts here. */
export type SliceMessages = {
	help: HelpMessages;
	settings: SettingsMessages;
	portal: PortalMessages;
	marketing: MarketingMessages;
	refusal: RefusalMessages;
	audit: AuditMessages;
	workspaces: WorkspacesMessages;
	vendors: VendorsMessages;
	tax: TaxMessages;
	payments: PaymentsMessages;
	expenses: ExpensesMessages;
};

export type SliceName = keyof SliceMessages;

/** A key of the main catalogue, which every page has. */
export type MainMessageKey = keyof Messages;

/** A key of one of the lazy slices. */
export type SliceMessageKey = { [S in SliceName]: keyof SliceMessages[S] }[SliceName];

/** Any key `m()` can resolve: the main catalogue or a slice. */
export type MessageKey = MainMessageKey | SliceMessageKey;
