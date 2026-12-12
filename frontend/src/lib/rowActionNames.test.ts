import { describe, expect, it } from 'vitest';

// Destructive row actions (decisions §789). Every `<RowAction variant="danger">`
// names its row in its accessible name — `common.rowActionAria`, "Delete for
// INV-20419" — so a screen-reader user tabbing down a table hears WHICH row
// the button acts on, not "Delete, Delete, Delete". And every one that deletes
// or removes the row's record draws the quiet trash icon (`trash`), so the
// pages cannot drift back to a boxed "Delete" one at a time.
//
// The allow-list below is the danger buttons that act on the ONE object a
// page or dialog is about (a dialog's single file, the workspace's ERP
// connection, the bulk bar's whole selection): their visible label is
// already unambiguous, so a row name has nothing to add.

const RAW = import.meta.glob('/src/**/*.svelte', {
	query: '?raw',
	import: 'default',
	eager: true
}) as Record<string, string>;

/** `file` + a substring of the button's markup that singles it out. */
const SINGLE_OBJECT: Array<[string, string]> = [
	['lib/components/admin/UsersPanel.svelte', "admin.users.reset."],
	['lib/components/modals/InvoiceModal.svelte', 'invoices.modal.file.delete'],
	['lib/components/modals/InvoiceModal.svelte', 'invoices.modal.intercompany.'],
	['lib/components/modals/VendorModal.svelte', 'vendors.modal.unbloc'],
	['lib/components/modals/VendorModal.svelte', 'vendors.modal.cancelLiveCards'],
	['lib/components/organization/CommerceConnectionPanel.svelte', 'org.commerce.disconnect'],
	['lib/components/organization/ErpConnectionPanel.svelte', 'org.erp.oauth.disconnect'],
	['routes/admin/privacy/+page.svelte', 'admin.privacy.erase.'],
	['routes/goods-receipts/+page.svelte', 'goodsReceipts.modal.confirmCancel'],
	['routes/vendors/+page.svelte', 'bulkReject']
];

/** Message keys that mean "this deletes / removes the row's record". */
const DELETE_KEY = /\.(delete|remove|removeRule)'\)/;

type Use = { file: string; line: number; open: string; body: string };

/** Every `<RowAction …>…</RowAction>`, reading the opening tag with
 *  brace / quote awareness (its handlers hold `=>`). */
function rowActions(): Use[] {
	const out: Use[] = [];
	for (const [path, src] of Object.entries(RAW)) {
		const file = path.replace(/^\/src\//, '');
		let from = 0;
		for (;;) {
			const start = src.indexOf('<RowAction', from);
			if (start < 0) break;
			let i = start + '<RowAction'.length;
			let depth = 0;
			let quote: string | null = null;
			for (; i < src.length; i++) {
				const c = src[i];
				if (quote) {
					if (c === quote) quote = null;
				} else if (c === '"' || c === "'" || c === '`') quote = c;
				else if (c === '{') depth++;
				else if (c === '}') depth--;
				else if (c === '>' && depth === 0) break;
			}
			const open = src.slice(start, i + 1);
			const rest = src.slice(i + 1);
			const close = rest.search(/<\/RowAction\s*>/);
			const body = open.endsWith('/>') || close < 0 ? '' : rest.slice(0, close);
			out.push({ file, line: src.slice(0, start).split('\n').length, open, body });
			from = i;
		}
	}
	return out;
}

const dangerUses = () =>
	rowActions().filter((u) => /variant="danger"/.test(u.open));

const isSingleObject = (u: Use) =>
	SINGLE_OBJECT.some(([f, marker]) => u.file === f && (u.open + u.body).includes(marker));

describe('destructive row actions (decisions §789)', () => {
	it('every row-level danger RowAction has a row-specific ariaLabel', () => {
		const unnamed = dangerUses()
			.filter((u) => !isSingleObject(u) && !/\bariaLabel=/.test(u.open))
			.map((u) => `${u.file}:${u.line}`);
		expect(unnamed).toEqual([]);
	});

	it('every row-level danger RowAction that deletes draws the trash icon', () => {
		const boxed = dangerUses()
			.filter((u) => !isSingleObject(u) && DELETE_KEY.test(u.body) && !/\btrash\b/.test(u.open))
			.map((u) => `${u.file}:${u.line}`);
		expect(boxed).toEqual([]);
	});

	it('every allow-list entry still matches a danger button (no dead exemptions)', () => {
		const uses = dangerUses();
		const dead = SINGLE_OBJECT.filter(
			([f, marker]) => !uses.some((u) => u.file === f && (u.open + u.body).includes(marker))
		).map(([f, marker]) => `${f} ${marker}`);
		expect(dead).toEqual([]);
	});

	it('the scan is live (it reaches the invoice table)', () => {
		expect(dangerUses().some((u) => u.file === 'routes/invoices/+page.svelte')).toBe(true);
	});
});
