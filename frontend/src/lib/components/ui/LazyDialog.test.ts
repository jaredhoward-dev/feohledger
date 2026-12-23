import { createRawSnippet } from 'svelte';
import { render } from 'svelte/server';
import { describe, expect, it, vi } from 'vitest';

vi.mock('$app/env', () => ({ browser: false }));

import LazyDialog from './LazyDialog.svelte';
import source from './LazyDialog.svelte?raw';
import invoicesPage from '../../../routes/invoices/+page.svelte?raw';

/**
 * The wait and the failure around a dialog fetched on demand. The server
 * renders an `{#await}`'s pending branch, so that is what is asserted on
 * markup; the failure dialog, Retry and focus return run in a browser
 * (`tests-e2e/invoices/lazy-dialogs.spec.ts`).
 */

const children = createRawSnippet(() => ({ render: () => '<p>dialog</p>' }));

describe('LazyDialog', () => {
	it('announces a long wait, and is not a modal while it waits', () => {
		const { body } = render(LazyDialog, {
			props: {
				load: () => new Promise<{ default: unknown }>(() => {}),
				title: 'Create',
				onclose: () => {},
				children
			}
		});
		expect(source).toMatch(/\{#await chunk\}\s*\{#if slow\}[\s\S]*?<LoadingState/);
		// A pending `Modal` would take focus from the opening button, which is
		// where the real dialog has to return it.
		expect(body).not.toMatch(/aria-modal/);
		expect(body).not.toContain('<p>dialog</p>');
	});

	it('states a failed fetch', () => {
		expect(source).toMatch(/\{:catch\}\s*<Modal[\s\S]*<LoadError/);
	});
});

describe('the invoices page (web bundle budget)', () => {
	const DIALOGS = [
		'InvoiceModal',
		'CreateInvoiceModal',
		'AdvancedSearchModal',
		'BulkRecodeGLModal',
		'ImportCsvModal'
	];
	it.each(DIALOGS)('%s is fetched on demand, never with the page', (name) => {
		const path = `#lib/components/modals/${name}.svelte`;
		expect(invoicesPage).toContain(`import('${path}')`);
		expect(invoicesPage).not.toMatch(
			new RegExp(`^\\s*import\\s+(?!type\\b)[^;(]*from\\s*'${path.replaceAll('.', '\\.')}'`, 'm')
		);
	});
});
