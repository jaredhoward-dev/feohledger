import { parse } from 'svelte/compiler';
import { describe, expect, it } from 'vitest';

/**
 * Static guard: a tab bar exposes which tab is selected (WCAG 4.1.2).
 *
 * `/payments` and `/expenses` each hand-rolled their tab bar as plain
 * `<button class="tab" class:active={…}>` elements. The selected state lived
 * only in that class — a colour and an underline — so a screen reader
 * announced "Queue, button; History, button; …" and never which list was on
 * screen, and arrow keys did nothing. `ui/Tabs.svelte` already implemented the
 * WAI-ARIA tablist (role=tab, aria-selected, aria-controls, roving tabindex,
 * Arrow/Home/End), and both pages now use it.
 *
 * The rule: a `<button>` carrying the `tab` class outside `ui/Tabs.svelte` must
 * itself carry `role="tab"` and `aria-selected`. Prefer the component.
 *
 * And no file hand-rolls a `role="tablist"` at all: `ui/Tabs.svelte` is the
 * one tablist, so every view switcher shares its keyboard contract and its
 * segmented look. `/audit`'s mode toggle (a pressed-button group with its
 * own filled styling) was the last view switcher on a route that was not
 * `<Tabs>`; it is now `<Tabs>` in its header. Anything legitimately different is listed in
 * OWN_TABLIST with the reason.
 *
 * Placement (decisions §593): `ui/Tabs.svelte` is a segmented control that
 * sits BESIDE the page title, in `PageHeader`'s `views` snippet. In the page
 * body, under the title, it read as a second `layout/SectionTabs.svelte` bar
 * (route tabs, above the title) — two near-identical rows meaning different
 * things. A route that renders `<Tabs>` outside a `views` snippet fails here
 * unless it is listed in BODY_PLACEMENT with the reason.
 */

const RAW = import.meta.glob('/src/**/*.svelte', {
	query: '?raw',
	import: 'default',
	eager: true
}) as Record<string, string>;

const files = Object.entries(RAW)
	.map(([path, source]) => ({ path: path.replace(/^\/src\//, ''), source }))
	.sort((a, b) => a.path.localeCompare(b.path));

const TABS_COMPONENT = 'lib/components/ui/Tabs.svelte';

/**
 * Routes whose `<Tabs>` still sits in the page body, each with its reason. Do
 * not add one to make a red run green: a page whose views do not fit beside
 * its title gets a mockup first (issue #776).
 */
const BODY_PLACEMENT: Record<string, string> = {
	'routes/adaptive/+page.svelte':
		'six views with long labels ("Auto-approve threshold", "Approval patterns") do not fit beside the title; awaiting a mockup'
};

/**
 * Files allowed their own `role="tablist"`, each with the reason. Not for a
 * view switcher on a page: that is `ui/Tabs.svelte` in PageHeader's `views`.
 */
const OWN_TABLIST: Record<string, string> = {
	'lib/components/help/InvoiceLifecycle.svelte':
		'a help-centre diagram, not a page view: a numbered stage rail over one shared panel, drawn as the lifecycle itself'
};

interface Attribute {
	type: string;
	name: string;
	value: unknown;
}
interface Element {
	type: string;
	name: string;
	start: number;
	attributes: Attribute[];
}

function collectElements(node: unknown, out: Element[] = []): Element[] {
	if (node === null || typeof node !== 'object') return out;
	if (Array.isArray(node)) {
		for (const child of node) collectElements(child, out);
		return out;
	}
	const record = node as Record<string, unknown>;
	if (record.type === 'RegularElement') out.push(record as unknown as Element);
	for (const [key, value] of Object.entries(record)) {
		if (key === 'parent') continue;
		collectElements(value, out);
	}
	return out;
}

interface Node {
	type: string;
	name?: string;
	expression?: { name?: string };
	start: number;
}

/** Every `<Tabs>` component in the tree, with whether a `{#snippet views()}`
 *  encloses it. */
function tabsPlacements(source: string): { line: number; inViews: boolean }[] {
	if (!/<Tabs\b/.test(source)) return [];
	const ast = parse(source, { modern: true });
	const out: { line: number; inViews: boolean }[] = [];
	const walk = (node: unknown, inViews: boolean) => {
		if (node === null || typeof node !== 'object') return;
		if (Array.isArray(node)) {
			for (const child of node) walk(child, inViews);
			return;
		}
		const n = node as Node & Record<string, unknown>;
		const here = inViews || (n.type === 'SnippetBlock' && n.expression?.name === 'views');
		if (n.type === 'Component' && n.name === 'Tabs') {
			out.push({ line: source.slice(0, n.start).split('\n').length, inViews: here });
		}
		for (const [key, value] of Object.entries(n)) {
			if (key === 'parent') continue;
			walk(value, here);
		}
	};
	walk(ast.fragment, false);
	return out;
}

function attr(el: Element, name: string): Attribute | undefined {
	return el.attributes.find((a) => a.type === 'Attribute' && a.name === name);
}

function staticText(a: Attribute | undefined): string | null {
	if (!a || !Array.isArray(a.value)) return null;
	return (a.value as { type: string; data?: string }[])
		.map((part) => (part.type === 'Text' ? (part.data ?? '') : ''))
		.join('');
}

function unlabelledTabs(path: string, source: string): string[] {
	// Cheap pre-check before the compiler parse, which is the whole cost of a
	// tree scan (~250 files: past vitest's 5 s budget under a parallel run).
	// A flagged button carries a static `tab` class token, so skipping a file without it cannot hide a finding; the inline
	// self-tests go through this line too.
	if (!/\btab\b/.test(source)) return [];
	const ast = parse(source, { modern: true });
	return collectElements(ast.fragment)
		.filter((el) => el.name === 'button')
		.filter((el) => (staticText(attr(el, 'class')) ?? '').split(/\s+/).includes('tab'))
		.filter((el) => staticText(attr(el, 'role')) !== 'tab' || !attr(el, 'aria-selected'))
		.map((el) => `${path}:${source.slice(0, el.start).split('\n').length}`);
}

describe('tab bars expose their selected tab (WCAG 4.1.2)', () => {
	it('the scanner flags a class-only tab and accepts a real one', () => {
		expect(unlabelledTabs('t', `<button class="tab" class:active={a}>A</button>`)).toHaveLength(1);
		expect(
			unlabelledTabs('t', `<button class="tab" role="tab" aria-selected={a}>A</button>`)
		).toEqual([]);
	});

	it('the shared component is the real thing', () => {
		const source = files.find((f) => f.path === TABS_COMPONENT)!.source;
		expect(unlabelledTabs(TABS_COMPONENT, source)).toEqual([]);
	});

	it('no page hand-rolls a class-only tab bar', () => {
		const offenders = files
			.filter((f) => f.path !== TABS_COMPONENT)
			.flatMap((f) => unlabelledTabs(f.path, f.source));
		expect(offenders, 'use ui/Tabs.svelte').toEqual([]);
	});
});

/** Every element with a static `role="tablist"` in `source`, as `path:line`. */
function ownTablists(path: string, source: string): string[] {
	if (!/role\s*=\s*["']tablist["']/.test(source)) return [];
	const ast = parse(source, { modern: true });
	return collectElements(ast.fragment)
		.filter((el) => staticText(attr(el, 'role')) === 'tablist')
		.map((el) => `${path}:${source.slice(0, el.start).split('\n').length}`);
}

describe('ui/Tabs is the only tablist', () => {
	it('the scanner flags a hand-rolled tablist and ignores other roles', () => {
		expect(ownTablists('t', `<div role="tablist"><button role="tab">A</button></div>`)).toEqual([
			't:1'
		]);
		expect(ownTablists('t', `<div role="group"><button aria-pressed={a}>A</button></div>`)).toEqual(
			[]
		);
	});

	it('no route or component hand-rolls a role="tablist"', () => {
		const offenders = files
			.filter((f) => f.path !== TABS_COMPONENT && !(f.path in OWN_TABLIST))
			.flatMap((f) => ownTablists(f.path, f.source));
		expect(offenders, 'use ui/Tabs.svelte in PageHeader\'s views snippet').toEqual([]);
	});

	it('an allow-listed tablist is still real', () => {
		for (const path of Object.keys(OWN_TABLIST)) {
			const source = files.find((f) => f.path === path)?.source ?? '';
			expect(
				ownTablists(path, source).length,
				`${path} no longer has its own tablist: drop it from OWN_TABLIST`
			).toBeGreaterThan(0);
		}
	});
});

describe('the view switcher sits beside the title (decisions §593)', () => {
	it('the scanner tells a views snippet from the body', () => {
		const inBody = `<PageHeader title="x"><Tabs tabs={[]} active="a" /></PageHeader>`;
		const inViews = `<PageHeader title="x">{#snippet views()}<Tabs tabs={[]} active="a" />{/snippet}</PageHeader>`;
		expect(tabsPlacements(inBody)).toEqual([{ line: 1, inViews: false }]);
		expect(tabsPlacements(inViews)).toEqual([{ line: 1, inViews: true }]);
	});

	it('PageHeader renders a views snippet inside the title row', () => {
		const source = files.find((f) => f.path === 'lib/components/ui/PageHeader.svelte')!.source;
		const title = source.indexOf('class="toolbar-title"');
		const views = source.indexOf('{@render views()}');
		const actions = source.indexOf('class="toolbar-actions"');
		expect(title).toBeGreaterThan(-1);
		expect(views, 'views renders after the title opens').toBeGreaterThan(title);
		expect(views, 'views renders inside the title row, before the actions').toBeLessThan(actions);
	});

	it('every route puts its Tabs in PageHeader\'s views snippet', () => {
		const routes = files.filter((f) => f.path.startsWith('routes/'));
		const offenders = routes.flatMap((f) =>
			tabsPlacements(f.source)
				.filter((p) => !p.inViews && !(f.path in BODY_PLACEMENT))
				.map((p) => `${f.path}:${p.line}`)
		);
		expect(offenders, 'pass <Tabs> as {#snippet views()} of <PageHeader>').toEqual([]);
		// The set this issue moved, so a refactor cannot quietly drop one.
		for (const path of [
			'routes/exceptions/+page.svelte',
			'routes/payments/+page.svelte',
			'routes/expenses/+page.svelte',
			'routes/goods-receipts/+page.svelte',
			'routes/bank-reconciliation/+page.svelte',
			'routes/audit/+page.svelte'
		]) {
			const source = files.find((f) => f.path === path)!.source;
			expect(tabsPlacements(source), path).toEqual([
				expect.objectContaining({ inViews: true })
			]);
		}
	});

	it('an allow-listed body placement is still real', () => {
		for (const path of Object.keys(BODY_PLACEMENT)) {
			const source = files.find((f) => f.path === path)?.source ?? '';
			expect(
				tabsPlacements(source).some((p) => !p.inViews),
				`${path} no longer renders Tabs in its body: drop it from BODY_PLACEMENT`
			).toBe(true);
		}
	});

	it('the selected segment is marked by an --accent edge, not colour alone', () => {
		const source = files.find((f) => f.path === TABS_COMPONENT)!.source;
		const active = /\.tab\.active\s*\{([^}]*)\}/.exec(source)?.[1] ?? '';
		expect(active).toMatch(/border-color:\s*var\(--accent\)/);
		expect(active).toMatch(/background:\s*var\(--surface\)/);
		expect(active).toMatch(/font-weight:\s*600/);
		// The hover edge must not imitate the selected one.
		const hover = /\.tab:hover\s*\{([^}]*)\}/.exec(source)?.[1] ?? '';
		expect(hover).not.toMatch(/--accent/);
	});
});
