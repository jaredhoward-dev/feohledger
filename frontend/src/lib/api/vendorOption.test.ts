import { beforeEach, describe, expect, it, vi } from 'vitest';

const get = vi.hoisted(() => vi.fn());
vi.mock('#lib/api.ts', () => ({ api: { get } }));

import { getVendorOption } from './vendors.ts';

const ID = '3f2b8c1e-9a4d-4e5f-8a7b-1c2d3e4f5a6b';

describe('getVendorOption', () => {
	// Braces: a returned function is run as the teardown, and this one is the mock.
	beforeEach(() => {
		get.mockReset();
	});

	// `GET /api/vendors/{id}` audits a view of the vendor's bank and tax
	// fields; naming a filter must not write one.
	it('asks the list route for one vendor, never the audited detail route', async () => {
		get.mockResolvedValue({ items: [{ id: ID, name: 'Acme', code: 'V-1' }], total: 1 });
		expect(await getVendorOption(ID)).toMatchObject({ id: ID, name: 'Acme' });
		expect(get).toHaveBeenCalledExactlyOnceWith(`/api/vendors?id=${ID}&page_size=1`);
	});

	it('is null when no such vendor is in reach, and lets a failure through', async () => {
		get.mockResolvedValue({ items: [], total: 0 });
		expect(await getVendorOption(ID)).toBeNull();
		get.mockRejectedValue(new Error('403'));
		await expect(getVendorOption(ID)).rejects.toThrow('403');
	});
});
