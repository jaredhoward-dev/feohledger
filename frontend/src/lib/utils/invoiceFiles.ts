/**
 * The file types an invoice upload accepts, as the `accept` attribute of every
 * invoice file picker (the /invoices upload button and empty state, the create
 * modal, the invoice modal's replace-file, and the supplier portal's submit and
 * resubmit).
 *
 * The server's list is `ALLOWED_CONTENT_TYPES` in `backend/app/services/storage.py`;
 * `backend/tests/test_invoice_upload_types.py` fails when the two disagree. They
 * did: the pickers listed PDF and images only, so a structured e-invoice — a UBL
 * or CII `.xml`, which the server parses deterministically with no AI key
 * (`backend/docs/e-invoicing.md`) — could not be chosen in the file dialog at all,
 * and the one extraction path that works on a fresh production install with no
 * provider key was unreachable from the UI (#575).
 *
 * Both TIFF spellings are listed: a scanner's default is often `.tif`, the
 * browser sends `image/tiff` for either, and the server's list is MIME-based —
 * so listing `.tiff` alone refused nothing the server would and still kept the
 * file out of the dialog and off the drop target.
 */
export const INVOICE_FILE_ACCEPT = '.pdf,.png,.jpg,.jpeg,.tif,.tiff,.xml';

/** Whether ``file``'s extension is one {@link INVOICE_FILE_ACCEPT} offers —
 *  the check a picker's `accept` makes, for a file dropped on the page, which
 *  no `accept` attribute filters. */
export function isInvoiceFile(file: { name: string }): boolean {
	const dot = file.name.lastIndexOf('.');
	if (dot < 0) return false;
	return INVOICE_FILE_ACCEPT.split(',').includes(file.name.slice(dot).toLowerCase());
}

/** One file an upload batch could not take, with the reason the server (or
 *  the network) gave, `null` when there was none to state. */
export interface UploadFailure {
	name: string;
	reason: string | null;
}

/**
 * The failures of one upload batch grouped by reason, in first-seen order, so
 * the page raises ONE toast per distinct reason naming every file it hit —
 * not a stack of identical toasts, one per file, when ten GIFs are dropped.
 */
export function groupUploadFailures(
	failures: readonly UploadFailure[]
): { names: string[]; reason: string | null }[] {
	const groups = new Map<string | null, string[]>();
	for (const { name, reason } of failures) {
		const names = groups.get(reason);
		if (names) names.push(name);
		else groups.set(reason, [name]);
	}
	return [...groups].map(([reason, names]) => ({ names, reason }));
}
