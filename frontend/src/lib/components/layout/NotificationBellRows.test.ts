import { render } from 'svelte/server';
import { describe, expect, it, vi } from 'vitest';

vi.mock('$app/env', () => ({ browser: false }));

import type { Notification } from '#lib/types/notification.ts';
import NotificationBellRows from './NotificationBellRows.svelte';
import bell from './NotificationBell.svelte?raw';

/** The bell popover's rows, and that every page does not carry them. */

const row = (over: Partial<Notification>): Notification => ({
	id: 'n1',
	event_type: 'invoice_assigned',
	entity_type: 'invoice',
	entity_id: 'i1',
	title: 'Invoice INV-1 assigned to you',
	body: null,
	read_at: null,
	created_at: '2026-01-01T00:00:00Z',
	...over
});

const html = (items: Notification[]) =>
	render(NotificationBellRows, { props: { items, onopen: () => {}, onmark: () => {} } }).body;

describe('NotificationBellRows', () => {
	it('renders a row with a destination as a button', () => {
		const body = html([row({})]);
		expect(body).toMatch(/<button[^>]*class="bell-item[^"]*unread/);
		expect(body).toContain('Invoice INV-1 assigned to you');
	});

	it('renders a row with nowhere to go as text, with its own mark-read control while unread', () => {
		const nowhere = { event_type: 'contract_renewal_due', entity_type: 'contract', entity_id: null } as const;
		const unread = html([row(nowhere)]);
		expect(unread).toMatch(/<div[^>]*data-testid="bell-item-static"/);
		expect(unread).toMatch(/<button[^>]*class="bell-item-mark/);
		expect(html([row({ ...nowhere, read_at: '2026-01-02T00:00:00Z' })])).not.toContain('bell-item-mark');
	});

	it('is fetched when the popover opens, not with every page', () => {
		expect(bell).toMatch(/import\('\.\/NotificationBellRows\.svelte'\)/);
		expect(bell).not.toMatch(/^\s*import\s+(?!type\b)[^;(]*NotificationBellRows/m);
		// A failed fetch lands in the popover's one error state, with Retry.
		expect(bell).toMatch(/Promise\.all\(\[notificationStore\.fetchList\(\), loadRows\(\)\]\)/);
	});
});
