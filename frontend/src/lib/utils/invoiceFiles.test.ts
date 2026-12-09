import { describe, expect, it } from 'vitest';
import { groupUploadFailures, isInvoiceFile } from './invoiceFiles.ts';

describe('groupUploadFailures', () => {
	it('groups files by reason, in first-seen order', () => {
		const wrongType = "This file type isn't accepted. Upload a PDF, PNG, JPEG, TIFF or XML file.";
		expect(
			groupUploadFailures([
				{ name: 'a.gif', reason: wrongType },
				{ name: 'b.pdf', reason: 'Too large' },
				{ name: 'c.webp', reason: wrongType },
				{ name: 'd.pdf', reason: null }
			])
		).toEqual([
			{ names: ['a.gif', 'c.webp'], reason: wrongType },
			{ names: ['b.pdf'], reason: 'Too large' },
			{ names: ['d.pdf'], reason: null }
		]);
	});

	it('is empty for no failures', () => {
		expect(groupUploadFailures([])).toEqual([]);
	});
});

describe('isInvoiceFile', () => {
	it('takes what the pickers offer, case-insensitively', () => {
		for (const name of ['a.pdf', 'scan.PNG', 'b.jpg', 'c.JPEG', 'd.tiff', 'ubl.xml']) {
			expect(isInvoiceFile({ name })).toBe(true);
		}
	});

	it('takes both TIFF spellings — a scanner usually writes `.tif`', () => {
		for (const name of ['scan.tif', 'SCAN.TIF', 'scan.tiff']) {
			expect(isInvoiceFile({ name })).toBe(true);
		}
	});

	it('refuses a type the pickers would not offer, and a name with no extension', () => {
		for (const name of ['photo.gif', 'sheet.xlsx', 'README', 'archive.pdf.zip']) {
			expect(isInvoiceFile({ name })).toBe(false);
		}
	});
});
