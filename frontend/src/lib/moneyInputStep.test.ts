import { describe, expect, it } from 'vitest';

// A money input is a `<MoneyInput currency=…>` (decisions §838, §850;
// frontend/docs/component-library.md § MoneyInput), which takes its `step` from
// the amount's currency. A literal `step="0.01"` on a number input makes the
// browser refuse a dinar amount with fils before it is ever sent, while the
// server accepts it, and a hand-rolled `step={moneyInputStep(…)}` is the same
// field built outside the component. This is a source-text guard: a .svelte
// file writes the literal only where the field is not an amount of money in a
// known currency, and says so here; only the component calls the helper.

const RAW = import.meta.glob('/src/**/*.svelte', {
	query: '?raw',
	import: 'default',
	eager: true
}) as Record<string, string>;

const LITERAL = /step=(?:"0\.0?01"|\{0\.0?01\}|\{'0\.0?01'\})/g;

const COUNTS = new Map<string, number>(
	Object.entries(RAW)
		.map(([path, source]): [string, number] => [
			path.replace(/^\/src\//, ''),
			source.match(LITERAL)?.length ?? 0
		])
		.filter(([, count]) => count > 0)
);

/**
 * Every literal that is left, by file: how many, and why none of them is a
 * money amount in a currency the form knows. Exact counts, so a new literal in
 * a listed file fails as surely as one in a new file, and an entry that is no
 * longer needed has to be removed.
 */
const ALLOWED: Record<string, { count: number; why: string }> = {
	'lib/components/modals/AdvancedSearchModal.svelte': {
		count: 2,
		why: 'amount range of a search across invoices of every currency; no one currency in scope'
	},
	'lib/components/modals/BulkNegotiationModal.svelte': {
		count: 1,
		why: 'a discount tier percent'
	},
	'lib/components/modals/ContractModal.svelte': { count: 1, why: 'a line quantity' },
	'lib/components/modals/ExpenseModal.svelte': { count: 1, why: 'mileage, a distance' },
	'lib/components/modals/InvoiceModal.svelte': {
		count: 2,
		why: 'the tax rate percent and a line quantity'
	},
	'lib/components/modals/PolicyModal.svelte': {
		count: 1,
		why: 'the mileage rate, a per-distance rate kept at three places (decisions §838)'
	},
	'routes/workflows/[id]/+page.svelte': {
		count: 1,
		why: 'the auto-approve confidence slider, a ratio'
	}
};

describe('money inputs take their step from the currency', () => {
	it('finds the .svelte sources', () => {
		expect(Object.keys(RAW).length).toBeGreaterThan(100);
	});

	it('no file writes step="0.01" outside the declared non-money fields', () => {
		const found = Object.fromEntries([...COUNTS].sort(([a], [b]) => a.localeCompare(b)));
		const allowed = Object.fromEntries(
			Object.entries(ALLOWED).map(([file, { count }]) => [file, count])
		);
		expect(found).toEqual(allowed);
	});

	it('no .svelte file but MoneyInput builds a step from the helper', () => {
		const handRolled = Object.entries(RAW)
			.filter(([path, source]) => !path.endsWith('/ui/MoneyInput.svelte') && /moneyInputStep\b/.test(source))
			.map(([path]) => path.replace(/^\/src\//, ''))
			.sort();
		expect(handRolled).toEqual([]);
	});

	it('MoneyInput takes its step from moneyInputStep', () => {
		expect(RAW['/src/lib/components/ui/MoneyInput.svelte']).toMatch(
			/step = \$derived\(moneyInputStep\(currency\)\)/
		);
	});

	it('every form that had a literal money step uses MoneyInput', () => {
		for (const file of [
			'lib/components/modals/ApprovalMatrixEditor.svelte',
			'lib/components/modals/BudgetModal.svelte',
			'lib/components/modals/CatalogModal.svelte',
			'lib/components/modals/ContractModal.svelte',
			'lib/components/modals/CreateInvoiceModal.svelte',
			'lib/components/modals/ExpenseModal.svelte',
			'lib/components/modals/IntakeModal.svelte',
			'lib/components/modals/InvoiceModal.svelte',
			'lib/components/modals/PolicyModal.svelte',
			'lib/components/modals/RecurringModal.svelte',
			'lib/components/modals/RequisitionModal.svelte',
			'lib/components/modals/VendorStatementReconModal.svelte',
			'routes/credit-memos/+page.svelte',
			'routes/expenses/+page.svelte',
			'routes/workflows/[id]/+page.svelte'
		]) {
			expect(RAW[`/src/${file}`], file).toMatch(/<MoneyInput\b[^>]*\bcurrency=\{/);
		}
	});
});
