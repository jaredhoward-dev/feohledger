import { render } from 'svelte/server';
import { afterEach, describe, expect, it, vi } from 'vitest';

vi.mock('$app/env', () => ({ browser: false }));

import Toast, { dismiss, toast } from './Toast.svelte';

/**
 * The toast's action button markup (`docs/ui-patterns.md` § Toast actions): a
 * real `<button type="button">` carrying the localized label, inside the same
 * live container as the message (so the announcement is the toast, as before),
 * and before the dismiss button in the Tab order. Pressing it — run the action,
 * then dismiss — and the focus that follows are browser behaviour, covered by
 * `tests-e2e/invoices/extraction-failure-toast.spec.ts`; the timing rule
 * (an action toast never times out) is `utils/toastQueue.test.ts`.
 */

const shown: number[] = [];

function html(): string {
	return render(Toast).body;
}

function lastId(body: string): number {
	const ids = [...body.matchAll(/data-toast-id="(\d+)"/g)].map((m) => Number(m[1]));
	return ids[ids.length - 1];
}

afterEach(() => {
	// The queue is module state: clear what each test raised.
	for (const id of shown.splice(0)) dismiss(id);
});

describe('Toast action', () => {
	it('renders the action as a real button before the dismiss button', () => {
		toast('Extraction failed. Timed out.', 'error', {
			action: { label: 'Show', onclick: () => {} }
		});
		const body = html();
		shown.push(lastId(body));
		const item = body.slice(body.indexOf('data-toast-id'));
		const action = item.match(/<button\b([^>]*class="toast-action[^"]*"[^>]*)>([\s\S]*?)<\/button>/);
		expect(action, 'an action <button>').not.toBeNull();
		expect(action![1]).toMatch(/type="button"/);
		// Svelte's SSR leaves `<!---->` markers around text: read the text only.
		expect(action![2].replace(/<!--[\s\S]*?-->/g, '').trim()).toBe('Show');
		expect(item.indexOf('toast-action')).toBeLessThan(item.indexOf('toast-dismiss'));
	});

	it('puts an error with an action in the assertive region, like any error', () => {
		toast('Extraction failed.', 'error', { action: { label: 'Show', onclick: () => {} } });
		const body = html();
		shown.push(lastId(body));
		const assertive = body.slice(
			body.indexOf('aria-live="assertive"'),
			body.indexOf('aria-live="polite"')
		);
		expect(assertive).toContain('Extraction failed.');
		expect(assertive).toContain('toast-action');
	});

	it('renders no action button on a plain toast, and still takes a bare duration', () => {
		toast('Saved', 'success', 3000);
		const body = html();
		shown.push(lastId(body));
		expect(body).toContain('Saved');
		expect(body).not.toContain('toast-action');
	});
});
