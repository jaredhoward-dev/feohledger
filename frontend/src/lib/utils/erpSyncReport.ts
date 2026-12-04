/**
 * What an ERP chart / vendor sync tells the person who ran it.
 *
 * `POST /api/gl-accounts/sync-erp` and `POST /api/vendors/sync-erp` return
 * counts plus what they REFUSED to link (`backend/app/services/
 * gl_account_sync.py`, `vendor_sync.py`, docs/decisions.md §284): an ERP code
 * two accounts share, or a vendor name that matches more than one vendor, is
 * never linked to either, and a chart row whose code stopped identifying one
 * ERP account loses its link; a record retired because the ERP made it
 * inactive, or synced with a value too long to store (or a name stored
 * shortened, `backend/app/services/erp_record_names.py`), is reported too, as is
 * an existing vendor's ERP email staged for a second approver or held back
 * (decisions §643). Those
 * are the lines an operator has to act on —
 * recode the invoices, link the vendor by hand — so they are stated as
 * warnings, apart from the success line, rather than folded into the server's
 * English summary.
 *
 * Pure (the caller passes `m`) so vitest's node config reaches it.
 */
import type { MessageKey } from '#lib/i18n/messages.ts';
import { formatList } from '#lib/utils/list.ts';

type Translate = (key: MessageKey, params?: Record<string, string | number>) => string;

export interface SyncReportLine {
	text: string;
	tone: 'success' | 'warning';
}

/** The GL sync response's fields this reads. */
export interface GlSyncReport {
	created: number;
	updated: number;
	conflicts?: ReadonlyArray<{ code: string }>;
	unlinked?: ReadonlyArray<string>;
	deactivated?: ReadonlyArray<string>;
	/** Codes synced without their parent, whose code did not fit the column. */
	parent_code_dropped?: ReadonlyArray<string>;
	/** Codes synced with a shortened name, the ERP's did not fit. */
	names_shortened?: ReadonlyArray<string>;
}

/** The vendor sync response's fields this reads. */
export interface VendorSyncReport {
	created: number;
	updated: number;
	unchanged: number;
	conflicts?: ReadonlyArray<{ name: string }>;
	/** Vendors whose link this pull could not confirm, so dropped. */
	unlinked?: ReadonlyArray<string>;
	/** How many vendors were retired because the ERP made them inactive. */
	deactivated?: number;
	/** Vendors synced with a field too long to store left at its old value. */
	values_too_long?: ReadonlyArray<{ name: string }>;
	/** Vendors stored under a shortened name (`name` is the stored form). */
	names_shortened?: ReadonlyArray<{ name: string }>;
	/** Existing vendors whose new ERP email now waits for a second approver
	 * (decisions §643). */
	email_changes_staged?: number;
	/** Vendors whose ERP email was neither written nor staged; never the address. */
	email_changes_held?: ReadonlyArray<{
		name: string;
		reason: 'other_request_pending' | 'invalid_email';
	}>;
}

export function glSyncReportLines(result: GlSyncReport, t: Translate): SyncReportLine[] {
	const lines: SyncReportLine[] = [
		{
			text: t('glAccounts.toast.synced', { created: result.created, updated: result.updated }),
			tone: 'success'
		}
	];
	const conflicts = (result.conflicts ?? []).map((c) => c.code);
	if (conflicts.length) {
		lines.push({
			text: t('glAccounts.toast.syncConflicts', { codes: formatList(conflicts) }),
			tone: 'warning'
		});
	}
	const unlinked = result.unlinked ?? [];
	if (unlinked.length) {
		lines.push({
			text: t('glAccounts.toast.syncUnlinked', { codes: formatList([...unlinked]) }),
			tone: 'warning'
		});
	}
	const deactivated = result.deactivated ?? [];
	if (deactivated.length) {
		lines.push({
			text: t('glAccounts.toast.syncDeactivated', { codes: formatList([...deactivated]) }),
			tone: 'warning'
		});
	}
	const parentDropped = result.parent_code_dropped ?? [];
	if (parentDropped.length) {
		lines.push({
			text: t('glAccounts.toast.syncParentDropped', { codes: formatList([...parentDropped]) }),
			tone: 'warning'
		});
	}
	const shortened = result.names_shortened ?? [];
	if (shortened.length) {
		lines.push({
			text: t('glAccounts.toast.syncNamesShortened', { codes: formatList([...shortened]) }),
			tone: 'warning'
		});
	}
	return lines;
}

export function vendorSyncReportLines(result: VendorSyncReport, t: Translate): SyncReportLine[] {
	const lines: SyncReportLine[] = [
		{
			text: t('vendors.toast.synced', {
				created: result.created,
				updated: result.updated,
				unchanged: result.unchanged
			}),
			tone: 'success'
		}
	];
	const names = (result.conflicts ?? []).map((c) => c.name);
	if (names.length) {
		lines.push({
			text: t('vendors.toast.syncConflicts', { names: formatList(names) }),
			tone: 'warning'
		});
	}
	const unlinked = result.unlinked ?? [];
	if (unlinked.length) {
		lines.push({
			text: t('vendors.toast.syncUnlinked', { names: formatList([...unlinked]) }),
			tone: 'warning'
		});
	}
	if (result.deactivated) {
		lines.push({
			text: t('vendors.toast.syncDeactivated', { n: result.deactivated }),
			tone: 'warning'
		});
	}
	const tooLong = (result.values_too_long ?? []).map((v) => v.name);
	if (tooLong.length) {
		lines.push({
			text: t('vendors.toast.syncValuesTooLong', { names: formatList(tooLong) }),
			tone: 'warning'
		});
	}
	// Counted, not named: each name is up to the column's full width.
	const shortened = result.names_shortened?.length ?? 0;
	if (shortened) {
		lines.push({
			text: t('vendors.toast.syncNamesShortened', { n: shortened }),
			tone: 'warning'
		});
	}
	// An existing vendor's email is changed by a second approver, never by the
	// sync (decisions §643): say how many now wait, and which were not staged.
	if (result.email_changes_staged) {
		lines.push({
			text: t('vendors.toast.syncEmailStaged', { n: result.email_changes_staged }),
			tone: 'warning'
		});
	}
	const held = result.email_changes_held ?? [];
	const heldFor = (reason: string) => held.filter((h) => h.reason === reason).map((h) => h.name);
	const pending = heldFor('other_request_pending');
	if (pending.length) {
		lines.push({
			text: t('vendors.toast.syncEmailHeldPending', { names: formatList(pending) }),
			tone: 'warning'
		});
	}
	const invalid = heldFor('invalid_email');
	if (invalid.length) {
		lines.push({
			text: t('vendors.toast.syncEmailHeldInvalid', { names: formatList(invalid) }),
			tone: 'warning'
		});
	}
	return lines;
}
