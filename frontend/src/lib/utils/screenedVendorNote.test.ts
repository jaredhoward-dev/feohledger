import { describe, expect, it } from 'vitest';
import { screenedVendorNote } from './screenedVendorNote.ts';

const t = (key: string, params?: Record<string, string | number>) =>
	params ? `${key}:${params.name}` : key;

describe('screenedVendorNote', () => {
	it("says nothing on the vendor's own screening", () => {
		expect(screenedVendorNote({ screened: 'this', screened_vendor_name: null }, t)).toBeNull();
	});

	it('names the merged vendor a check screened', () => {
		expect(screenedVendorNote({ screened: 'merged', screened_vendor_name: 'Acme' }, t)).toBe(
			'vendors.screening.history.merged:Acme'
		);
		expect(screenedVendorNote({ screened: 'merged', screened_vendor_name: null }, t)).toBe(
			'vendors.screening.history.mergedDeleted'
		);
	});

	it('never passes an unknown origin, or a value it does not know, off as the vendor’s own', () => {
		for (const screened of ['unknown', 'something-new'] as 'unknown'[]) {
			expect(screenedVendorNote({ screened, screened_vendor_name: null }, t)).toBe(
				'vendors.screening.history.unknown'
			);
		}
	});
});
