import { parse } from 'svelte/compiler';
import { describe, expect, it } from 'vitest';
import { extractStyleBlocks } from './cssAudit';

/**
 * A fixed table's cell keeps its pills inside its column (decisions §1028).
 *
 * A fixed column cannot grow, and a pill's own `white-space: nowrap` beats the
 * wrapping a cell would give it. `ui/BadgeRow` is the one place that wraps:
 * the pills onto lines of their own, and each pill's text inside it. So, in
 * the body of every `<DataTable fixed>`:
 *
 *   1. a cell that can show two pills at once shows them in a `BadgeRow`;
 *   2. a page's own pill that says `nowrap` is inside a `BadgeRow` too (a
 *      `<Badge>` needs none when alone: `DataTable` wraps it already);
 *   3. no pill clips its text with an ellipsis: a cut-off status is one a
 *      touch, keyboard or screen-magnifier user cannot read.
 *
 * Read from the markup, so it needs no browser. It cannot see a width: that a
 * column holds the longest word of every locale is measured by
 * `tests-e2e/reactivity/layout-stability.spec.ts`. Nor can it see inside a
 * component a cell renders, beyond the pill components named in `PILLS`.
 */
const RAW = import.meta.glob('/src/**/*.svelte', {
	query: '?raw',
	import: 'default',
	eager: true
}) as Record<string, string>;

/** How many pills each shared component can put in a cell. */
const PILLS: Record<string, number> = {
	Badge: 1,
	StatusBadge: 1,
	ExplainedBadge: 1,
	SubscriptionBadge: 1,
	ScreeningBadge: 3,
	// Brings its own `BadgeRow`.
	ExpenseStatusCell: 0
};
const PILL_CLASS = /(^|-)(badge|chip|pill)$/;

type Node = {
	type: string;
	name?: string;
	start: number;
	attributes?: { type: string; name?: string; value?: unknown }[];
	fragment?: Fragment;
	consequent?: Fragment;
	alternate?: Fragment | null;
	body?: Fragment;
	fallback?: Fragment | null;
};
type Fragment = { nodes: Node[] };

/** The literal class names on an element (`class="a {b}"` gives `a`). */
function classes(node: Node): string[] {
	const value = node.attributes?.find((a) => a.type === 'Attribute' && a.name === 'class')?.value;
	const parts = Array.isArray(value) ? (value as { type: string; data?: string }[]) : [];
	return parts.flatMap((p) => (p.type === 'Text' ? (p.data ?? '').split(/\s+/) : [])).filter(Boolean);
}

const children = (node: Node): Fragment[] =>
	[node.fragment, node.consequent, node.alternate, node.body, node.fallback].filter(
		(f): f is Fragment => !!f && Array.isArray(f.nodes)
	);

/** The most pills `node` can show at once, not counting those in a `BadgeRow`. */
function loosePills(node: Node): number {
	const inside = (f?: Fragment | null) =>
		(f?.nodes ?? []).reduce((sum, child) => sum + loosePills(child), 0);
	if (node.type === 'Component') {
		if (node.name === 'BadgeRow') return 0;
		return PILLS[node.name ?? ''] ?? inside(node.fragment);
	}
	if (node.type === 'IfBlock') return Math.max(inside(node.consequent), inside(node.alternate));
	// A list is as many as it has rows.
	if (node.type === 'EachBlock') return Math.max(inside(node.body) * 2, inside(node.fallback));
	if (node.type === 'RegularElement' && classes(node).some((c) => PILL_CLASS.test(c))) return 1;
	return children(node).reduce((sum, f) => sum + inside(f), 0);
}

/** Every class a rule of `source` gives a declaration matching `declaration`. */
function classesWith(path: string, source: string, declaration: RegExp): Set<string> {
	const found = new Set<string>();
	for (const { css } of extractStyleBlocks(path, source)) {
		for (const [, selector, body] of css
			.replace(/\/\*[\s\S]*?\*\//g, '')
			.matchAll(/([^{}]+)\{([^{}]*)\}/g)) {
			if (!declaration.test(body)) continue;
			for (const [, name] of selector.matchAll(/\.([\w-]+)/g)) found.add(name);
		}
	}
	return found;
}

/** Fixed-table cells of one file that break a rule above, as `path:line why`. */
function audit(path: string, source: string): string[] {
	if (!source.includes('<DataTable')) return [];
	const nowrap = classesWith(path, source, /white-space:\s*nowrap/);
	const clipped = classesWith(path, source, /text-overflow:\s*ellipsis/);
	const found: string[] = [];
	const at = (node: Node, why: string) =>
		found.push(`${path}:${source.slice(0, node.start).split('\n').length} ${why}`);

	function visit(node: Node, fixed: boolean, inCell: boolean, inRow: boolean) {
		if (node.type === 'Component' && node.name === 'DataTable') {
			fixed = !!node.attributes?.some((a) => a.name === 'fixed');
		}
		if (node.type === 'Component' && node.name === 'BadgeRow') inRow = true;
		if (fixed && node.type === 'RegularElement') {
			if (node.name === 'td') {
				inCell = true;
				const pills = loosePills(node);
				if (pills > 1) at(node, `a cell with ${pills} pills outside a BadgeRow`);
			} else if (inCell) {
				for (const c of classes(node).filter((name) => PILL_CLASS.test(name))) {
					if (nowrap.has(c) && !inRow) at(node, `.${c} is nowrap outside a BadgeRow`);
					if (clipped.has(c)) at(node, `.${c} clips its text`);
				}
			}
		}
		for (const f of children(node)) for (const child of f.nodes) visit(child, fixed, inCell, inRow);
	}
	const root = parse(source, { modern: true }).fragment as unknown as Fragment;
	for (const node of root.nodes) visit(node, false, false, false);
	return found;
}

const table = (cell: string, css = '', attrs = 'fixed') =>
	`<DataTable ${attrs}>{#snippet body()}<tr><td>${cell}</td></tr>{/snippet}</DataTable><style>${css}</style>`;

describe('pills in a fixed table stay inside their column', () => {
	it('every fixed-table cell with two pills, or a nowrap pill of its own, uses BadgeRow', () => {
		const files = Object.entries(RAW).filter(([, source]) => /<DataTable\b[^>]*\bfixed\b/.test(source));
		// The scan reached the app, not an empty glob.
		expect(files.length).toBeGreaterThan(15);
		expect(files.flatMap(([path, source]) => audit(path, source))).toEqual([]);
	});

	it('flags the layouts that overflowed', () => {
		// /payments runs before the row: a second badge beside the status.
		const runs = '<Badge>Draft</Badge>{#if cfo}<Badge>Needs CFO</Badge>{/if}';
		expect(audit('x.svelte', table(runs))).toHaveLength(1);
		expect(audit('x.svelte', table(`<div class="run-badges">${runs}</div>`))).toHaveLength(1);
		// /vendors: up to three pills from one component.
		expect(audit('x.svelte', table('<ScreeningBadge {screening} {risk} />'))).toHaveLength(1);
		// The users directory: role names in a private, nowrap pill.
		const role = '{#each roles as r}<span class="role-badge">{r}</span>{/each}';
		expect(audit('x.svelte', table(role, '.role-badge { white-space: nowrap; }'))).toEqual([
			'x.svelte:1 a cell with 2 pills outside a BadgeRow',
			'x.svelte:1 .role-badge is nowrap outside a BadgeRow'
		]);
		// /exceptions: a type name cut off with nothing to read it by.
		const clip = '.type-badge { overflow: hidden; text-overflow: ellipsis; }';
		expect(audit('x.svelte', table('<span class="type-badge">{t}</span>', clip))).toEqual([
			'x.svelte:1 .type-badge clips its text'
		]);
	});

	it('passes a BadgeRow, one badge, either-or badges, and a table that sizes to its content', () => {
		const two = '<Badge>a</Badge><Badge>b</Badge>';
		expect(audit('x.svelte', table(`<BadgeRow>${two}</BadgeRow>`))).toEqual([]);
		expect(audit('x.svelte', table('{#if on}<Badge>a</Badge>{:else}<Badge>b</Badge>{/if}'))).toEqual([]);
		expect(audit('x.svelte', table(two, '', ''))).toEqual([]);
	});

	it('BadgeRow wraps, and a fixed DataTable wraps and breaks the text of its pills', () => {
		const row = RAW['/src/lib/components/ui/BadgeRow.svelte'];
		expect(row).toMatch(/\.badge-row \{[^}]*flex-wrap: wrap/);
		const css = RAW['/src/lib/components/ui/DataTable.svelte'];
		expect(css).toMatch(
			/table\.fixed :global\(td \.badge-row span:not\(\.visually-hidden\)\) \{\s*white-space: normal/
		);
		expect(css).toMatch(
			/table\.fixed :global\(td \.badge\),\s*table\.fixed :global\(td \.badge-row\) \{\s*overflow-wrap: anywhere/
		);
	});
});
