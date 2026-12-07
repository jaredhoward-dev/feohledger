import { describe, expect, it } from 'vitest';

import { enAudit } from '#lib/i18n/locales/audit/en.ts';
import {
	EXTRACTION_FAILURE_REASONS,
	extractionFailureReasonKey,
	isExtractionFailure,
	latestExtractionFailure
} from './extractionFailure.ts';

// The backend's code set, read from source so the two cannot drift.
const BACKEND = import.meta.glob('../../../../backend/app/services/extraction_adapters/base.py', {
	query: '?raw',
	import: 'default',
	eager: true
}) as Record<string, string>;
const backendBase = Object.values(BACKEND)[0] ?? '';

describe('extraction failure reason', () => {
	it('knows exactly the codes the backend can write (INVOICE_REASON_*)', () => {
		const backend = [...backendBase.matchAll(/^INVOICE_REASON_\w+ = "(\w+)"$/gm)].map((m) => m[1]);
		expect(backend.length).toBeGreaterThan(0);
		expect([...EXTRACTION_FAILURE_REASONS].sort()).toEqual([...backend].sort());
	});

	it('localizes every code through an English message that exists', () => {
		for (const code of EXTRACTION_FAILURE_REASONS) {
			const key = extractionFailureReasonKey({ details: { reason_code: code } });
			expect(enAudit[key as keyof typeof enAudit], code).toBeTruthy();
		}
	});

	it('reads a missing, unknown or non-string code as unknown, never as raw text', () => {
		const unknown = 'audit.extractionReason.unknown';
		expect(extractionFailureReasonKey({ details: null })).toBe(unknown);
		expect(extractionFailureReasonKey({ details: { error: 'Claude API error 529' } })).toBe(unknown);
		expect(extractionFailureReasonKey({ details: { reason_code: 'toString' } })).toBe(unknown);
		expect(extractionFailureReasonKey({ details: { reason_code: 42 } })).toBe(unknown);
	});

	it('treats every failure action as a failure, and nothing else', () => {
		expect(isExtractionFailure({ action: 'invoice.extraction_failed' })).toBe(true);
		expect(isExtractionFailure({ action: 'invoice.extraction_failed_fallback' })).toBe(true);
		expect(isExtractionFailure({ action: 'invoice.extraction_reaped' })).toBe(true);
		expect(isExtractionFailure({ action: 'invoice.extraction_completed' })).toBe(false);
	});

	it('picks the newest failure whatever the list order', () => {
		const rows = [
			{ id: 'a', action: 'invoice.extraction_failed', created_at: '2026-12-01T10:00:00Z' },
			{ id: 'b', action: 'invoice.extraction_completed', created_at: '2026-12-01T12:00:00Z' },
			{ id: 'c', action: 'invoice.extraction_reaped', created_at: '2026-12-01T11:00:00Z' }
		];
		expect(latestExtractionFailure(rows)?.id).toBe('c');
		expect(latestExtractionFailure([...rows].reverse())?.id).toBe('c');
		expect(latestExtractionFailure([rows[1]])).toBeNull();
	});
});
