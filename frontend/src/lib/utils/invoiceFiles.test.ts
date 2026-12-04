import { describe, expect, it } from 'vitest';
import { groupUploadFailures } from './invoiceFiles.ts';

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
