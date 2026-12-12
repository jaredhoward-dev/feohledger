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
//
// A trash action that deletes a saved record is the two-click confirm, and
// arming it renames it: its `ariaLabel` switches on the `armed` condition
// ("Delete for X" → "Confirm for X"), since at rest the icon is all a sighted
// user sees and the name is all a screen-reader user hears (decisions §797).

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

/** Every `<RowAction …>…</RowAction>` in one file, reading the opening tag
 *  with brace / quote awareness (its handlers hold `=>`). */
function parseRowActions(file: string, src: string): Use[] {
	const out: Use[] = [];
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
	return out;
}

function rowActions(): Use[] {
	return Object.entries(RAW).flatMap(([path, src]) =>
		parseRowActions(path.replace(/^\/src\//, ''), src)
	);
}

/** The `{…}` expression of attribute `name` on an opening tag, braces
 *  balanced, whitespace collapsed; `null` when the tag does not set it. */
function attrExpr(open: string, name: string): string | null {
	const at = new RegExp(`\\b${name}=\\{`).exec(open);
	if (!at) return null;
	const begin = at.index + at[0].length - 1;
	let depth = 0;
	for (let i = begin; i < open.length; i++) {
		if (open[i] === '{') depth++;
		else if (open[i] === '}' && --depth === 0) {
			return open.slice(begin + 1, i).replace(/\s+/g, ' ').trim();
		}
	}
	return null;
}

const isTrash = (u: Use) => /\btrash\b/.test(u.open);

/**
 * A trash button shows only its icon at rest and its label once armed, so the
 * accessible name is the ONLY thing that can tell a screen-reader user the
 * second press deletes. Its `ariaLabel` must switch on the same condition as
 * `armed` ("Delete for X" → "Confirm for X"); one that reads the same either
 * way arms silently (WCAG 2.5.3 / 4.1.2). Returns the offenders.
 */
function armsWithoutRenaming(uses: Use[]): string[] {
	return uses
		.filter((u) => isTrash(u))
		.filter((u) => {
			const armed = attrExpr(u.open, 'armed');
			if (armed === null) return false;
			const label = attrExpr(u.open, 'ariaLabel') ?? '';
			return !(label.includes(armed) && label.includes('?'));
		})
		.map((u) => `${u.file}:${u.line}`);
}

/** Trash buttons that remove a row from an UNSAVED draft the reader is still
 *  editing (a report definition's fields): nothing is deleted until they press
 *  Save, so a second click would only slow the editing down. */
const DRAFT_REMOVE: string[] = [
	'lib/components/reports/MeasureEditor.svelte',
	'lib/components/reports/DimensionEditor.svelte',
	'lib/components/reports/FilterEditor.svelte'
];

/** A trash button that deletes a saved record is the two-click confirm
 *  (ui-patterns.md § Per-row actions): it must pass `armed`. */
function deletesOnOneClick(uses: Use[]): string[] {
	return uses
		.filter((u) => isTrash(u) && !DRAFT_REMOVE.includes(u.file))
		.filter((u) => attrExpr(u.open, 'armed') === null)
		.map((u) => `${u.file}:${u.line}`);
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

	it('every armed trash RowAction renames itself when armed', () => {
		expect(armsWithoutRenaming(rowActions())).toEqual([]);
	});

	it('every trash RowAction that deletes a saved record arms first', () => {
		expect(deletesOnOneClick(rowActions())).toEqual([]);
	});

	it('every draft-remove exemption still holds a trash button (no dead exemptions)', () => {
		const trashFiles = new Set(rowActions().filter(isTrash).map((u) => u.file));
		expect(DRAFT_REMOVE.filter((f) => !trashFiles.has(f))).toEqual([]);
	});

	it('the armed checks catch the shapes that slipped through', () => {
		// The scheduled-reports button before its fix: armed, but one fixed name.
		const fixedName = parseRowActions(
			'x.svelte',
			`<RowAction variant="danger" trash armed={confirmId === s.id}
				ariaLabel={m('scheduledReports.deleteAria', { name: s.name })}
				onclick={(e) => { e.stopPropagation(); confirmId = s.id; }}
			>{confirmId === s.id ? m('x.confirm') : m('x.delete')}</RowAction>`
		);
		expect(armsWithoutRenaming(fixedName)).toEqual(['x.svelte:1']);
		// The row-name wrapper with a fixed action is the same defect.
		const fixedAction = parseRowActions(
			'x.svelte',
			`<RowAction variant="danger" trash armed={confirmId === s.id}
				ariaLabel={m('common.rowActionAria', { action: m('x.delete'), name: s.name })}
			>{m('x.delete')}</RowAction>`
		);
		expect(armsWithoutRenaming(fixedAction)).toEqual(['x.svelte:1']);
		// Switched on the armed condition: passes.
		const switched = parseRowActions(
			'x.svelte',
			`<RowAction variant="danger" trash armed={confirmId === s.id}
				ariaLabel={m('common.rowActionAria', {
					action: confirmId === s.id ? m('x.confirm') : m('x.delete'),
					name: s.name
				})}
			>{confirmId === s.id ? m('x.confirm') : m('x.delete')}</RowAction>`
		);
		expect(armsWithoutRenaming(switched)).toEqual([]);
		// The workflows button before its fix: a trash delete with no armed step.
		const oneClick = parseRowActions(
			'routes/x/+page.svelte',
			`<RowAction variant="danger" onclick={() => handleDelete(wf)} ariaLabel={m('common.rowActionAria', { action: m('x.delete'), name: wf.name })} trash>{m('x.delete')}</RowAction>`
		);
		expect(deletesOnOneClick(oneClick)).toEqual(['routes/x/+page.svelte:1']);
		expect(deletesOnOneClick(switched)).toEqual([]);
	});

	it('the scan is live (it reaches the invoice table)', () => {
		expect(dangerUses().some((u) => u.file === 'routes/invoices/+page.svelte')).toBe(true);
	});
});
