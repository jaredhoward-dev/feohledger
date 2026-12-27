import { render } from 'svelte/server';
import { beforeEach, describe, expect, it, vi } from 'vitest';

vi.mock('$app/env', () => ({ browser: false, dev: false, building: false }));
vi.mock('$app/env/public', () => ({
	PUBLIC_API_URL: 'http://localhost:8000',
	PUBLIC_PLATFORM_DOMAINS: '',
	PUBLIC_SITE_URL: ''
}));
vi.mock('$app/navigation', () => ({
	goto: vi.fn(),
	beforeNavigate: vi.fn(),
	afterNavigate: vi.fn(),
	replaceState: vi.fn()
}));
vi.mock('$app/paths', () => ({
	base: '',
	asset: (path: string) => path,
	resolve: (path: string) => path
}));
vi.mock('$app/state', () => ({
	page: { url: new URL('http://acme.localhost/invoices'), params: {}, route: { id: null } }
}));

import InvoiceModal from './InvoiceModal.svelte';
import { auth } from '#lib/stores/auth.svelte.ts';
import { en } from '#lib/i18n/locales/en.ts';
import type { Invoice } from '#lib/types/invoice.ts';

/**
 * The invoice modal while the AI reads the document (backend decisions §996).
 *
 * The read replaces the fields when it lands and the server refuses an edit
 * until then (409 `invoice_still_extracting`), so the form is held read-only
 * and says why. The refill when the read lands is a browser interaction:
 * `tests-e2e/invoices/extraction-poll-orphan.spec.ts`.
 */

function html(status: Invoice['status']): string {
	const invoice = {
		id: 'i1',
		invoice_number: 'INV-1',
		vendor: 'Acme',
		amount: '10.00',
		currency: 'USD',
		status,
		warnings: null,
		file_url: null
	} as unknown as Invoice;
	return render(InvoiceModal, { props: { invoice, onclose: () => {} } as never }).body;
}

function fieldsDisabled(body: string): boolean {
	const fieldset = body.match(/<fieldset\b[^>]*class="form-fields[^>]*>/);
	if (!fieldset) throw new Error('no header fieldset');
	return /\bdisabled\b/.test(fieldset[0]);
}

describe('InvoiceModal during an AI read', () => {
	beforeEach(() => {
		vi.spyOn(auth, 'hasAnyRole').mockReturnValue(true);
	});

	it('holds the fields and states the reason', () => {
		const body = html('pending');
		expect(fieldsDisabled(body)).toBe(true);
		expect(body).toContain(en['invoices.modal.extraction.banner']);
		// The way out of a read that never lands.
		expect(body).toContain(en['invoices.modal.reset']);
	});

	it.each(['new', 'failed'] as const)('opens the fields once the read is over (%s)', (status) => {
		const body = html(status);
		expect(fieldsDisabled(body)).toBe(false);
		expect(body).not.toContain(en['invoices.modal.extraction.banner']);
	});
});
