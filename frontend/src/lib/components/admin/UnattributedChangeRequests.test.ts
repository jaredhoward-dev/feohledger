import { render } from 'svelte/server';
import { beforeAll, describe, expect, it, vi } from 'vitest';

vi.mock('$app/env', () => ({ browser: false }));

import { ensureSlices } from '#lib/i18n/store.svelte.ts';
import UnattributedChangeRequests from './UnattributedChangeRequests.svelte';

const REQUESTS = [
	{
		request_id: '11111111-aaaa-4aaa-8aaa-000000000001',
		vendor_id: '22222222-bbbb-4bbb-8bbb-000000000002',
		change_type: 'bank_details',
		status: 'approved'
	},
	{
		request_id: '33333333-cccc-4ccc-8ccc-000000000003',
		vendor_id: '22222222-bbbb-4bbb-8bbb-000000000002',
		change_type: 'email',
		status: 'superseded'
	}
];

const html = (props: Record<string, unknown>) =>
	render(UnattributedChangeRequests, { props: { testId: 'notice', ...props } as never }).body;

/**
 * The notice an erasure leaves for change requests it could not attribute:
 * after the erasure with its list, and on a history row, where a row written
 * before the list was kept has the count alone (decisions §963).
 */
describe('UnattributedChangeRequests', () => {
	beforeAll(async () => {
		await ensureSlices('settings');
	});

	it('lists each request by type and id, linked at its own status', () => {
		const body = html({ requests: REQUESTS });
		expect(body).toContain('data-request-id="11111111-aaaa-4aaa-8aaa-000000000001"');
		expect(body).toContain('href="/vendors/change-requests?status=approved"');
		expect(body).toContain('<code>11111111</code>');
		// A status the change-requests page has no tab for opens the whole list.
		expect(body).toContain('href="/vendors/change-requests?status=all"');
		expect(body).toContain('<code>33333333</code>');
	});

	it('shows the count alone for a row that kept no list', () => {
		const body = html({ requests: null, count: 3 });
		expect(body).toContain('data-testid="notice"');
		expect(body).not.toContain('data-request-id');
		expect(body).toContain('href="/vendors/change-requests"');
	});

	it('renders nothing when there is nothing to check', () => {
		expect(html({ requests: null, count: 0 })).not.toContain('data-testid="notice"');
		expect(html({ requests: [] })).not.toContain('data-testid="notice"');
	});

	it('is announced after an erasure, not on a history row', () => {
		expect(html({ requests: REQUESTS, live: true })).toContain('role="status"');
		expect(html({ requests: REQUESTS })).not.toContain('role="status"');
	});
});
