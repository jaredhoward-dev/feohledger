import { describe, expect, it } from 'vitest';
import {
	DEFERRED_NEXT_KEYS,
	deferredHolds,
	answerDueKey,
	askedByPerson,
	extensionOffered,
	extensionReady,
	extensionToldKey,
	extensionWindow,
	openDeferrals,
	DSAR_COUNTED_SECTIONS,
	DSAR_COUNT_LABEL_KEYS,
	SUBJECT_IDENTIFIER_HINT_KEYS,
	SUBJECT_TYPES,
	SUBJECT_TYPE_LABEL_KEYS,
	dsarCountLines,
	subjectTypeLabelKey
} from './privacy';
import { EN_ALL, loadAllMessages } from '#lib/i18n/allMessages.ts';
import { interpolate } from '#lib/i18n/interpolate.ts';
import { SUPPORTED_LOCALES } from '#lib/i18n/locale.ts';
import { OPEN_RECORD_KINDS } from '#lib/utils/accountPrivacy.ts';

/**
 * `/admin/privacy` summarises a DSAR export from the response's typed
 * `record_counts`, never from server prose (decisions §360). The section names
 * are the backend's; this file holds the frontend's labels to them.
 */
const BACKEND = import.meta.glob('../../../../backend/app/services/privacy_export.py', {
	query: '?raw',
	import: 'default',
	eager: true
}) as Record<string, string>;

function backendSections(): string[] {
	const source = Object.values(BACKEND)[0] ?? '';
	const tuple = source.match(/DSAR_COUNTED_SECTIONS:[^=]*=\s*\(([\s\S]*?)\)/);
	return tuple ? [...tuple[1].matchAll(/"([a-z_]+)"/g)].map((x) => x[1]) : [];
}

describe('DSAR record-count sections', () => {
	it('reads the backend tuple', () => {
		expect(backendSections().length).toBeGreaterThan(10);
	});

	it('mirrors privacy_export.DSAR_COUNTED_SECTIONS exactly, in order', () => {
		expect([...DSAR_COUNTED_SECTIONS]).toEqual(backendSections());
	});

	it('labels every section with a pluralised {n} message in all six locales', async () => {
		expect(Object.keys(DSAR_COUNT_LABEL_KEYS).sort()).toEqual([...DSAR_COUNTED_SECTIONS].sort());
		for (const loc of SUPPORTED_LOCALES) {
			const dict = await loadAllMessages(loc);
			for (const key of Object.values(DSAR_COUNT_LABEL_KEYS)) {
				expect(dict[key], `${loc} lacks ${key}`).toMatch(/\{n, plural,/);
				for (const n of [0, 1, 2, 5]) {
					const out = interpolate(dict[key], { n }, loc);
					expect(out, `${loc} ${key} n=${n}`).toContain(String(n));
					expect(out).not.toMatch(/[{}#]/);
				}
			}
		}
	});
});

describe('dsarCountLines', () => {
	it('lists only the sections the export carries, in catalogue order', () => {
		const lines = dsarCountLines({ documents: 2, roles: 1, related_invoices: 0 });
		expect(lines.map((l) => [l.section, l.n])).toEqual([
			['roles', 1],
			['related_invoices', 0],
			['documents', 2]
		]);
		expect(lines[0].key).toBe('admin.privacy.count.roles');
	});

	it('skips a section this build has no label for, and a missing payload', () => {
		expect(dsarCountLines({ some_future_section: 4 })).toEqual([]);
		expect(dsarCountLines(undefined)).toEqual([]);
	});
});

describe('subject-type labels', () => {
	it('covers every subject type, with the English the page always showed', () => {
		expect(Object.keys(SUBJECT_TYPE_LABEL_KEYS).sort()).toEqual([...SUBJECT_TYPES].sort());
		expect(Object.keys(SUBJECT_IDENTIFIER_HINT_KEYS).sort()).toEqual([...SUBJECT_TYPES].sort());
		expect(EN_ALL[SUBJECT_TYPE_LABEL_KEYS.user]).toBe('AP-team user');
		expect(EN_ALL[SUBJECT_TYPE_LABEL_KEYS.vendor_contact]).toBe('Vendor contact details');
	});

	it('has no key for a stored type this build predates', () => {
		expect(subjectTypeLabelKey('vendor_user')).toBe('admin.privacy.subject.vendorUser');
		expect(subjectTypeLabelKey('something_new')).toBeNull();
	});
});

describe('the erasure summary', () => {
	// Built from the response's typed counts, with ICU plurals in place of the
	// old hand-built "field(s)".
	it('renders both counts in every locale with no placeholder left', async () => {
		for (const loc of SUPPORTED_LOCALES) {
			const dict = await loadAllMessages(loc);
			for (const [fields, documents] of [
				[1, 0],
				[3, 1],
				[7, 2]
			]) {
				const out = interpolate(dict['admin.privacy.toast.erased'], { fields, documents }, loc);
				expect(out, `${loc} ${fields}/${documents}`).not.toMatch(/[{}#]/);
				expect(out).toContain(String(fields));
			}
			const incomplete = interpolate(dict['admin.privacy.toast.erasureIncomplete'], { failed: 2 }, loc);
			expect(incomplete).toContain('2');
			expect(incomplete).not.toMatch(/[{}#]/);
		}
	});

	it('reads one field, three fields in English', () => {
		expect(interpolate(EN_ALL['admin.privacy.toast.erased'], { fields: 1, documents: 2 }, 'en')).toBe(
			'Erased: 1 field redacted, 2 documents deleted.'
		);
	});
});

describe('extending the time to answer a deferred erasure (decisions §867)', () => {
	const row = {
		status: 'deferred' as const,
		answer_due: '2027-01-31',
		extension_tell_by: '2027-01-31',
		extendable_until: '2027-03-31'
	};

	it('offers the day after the date in force through the server limit', () => {
		expect(extensionWindow(row)).toEqual({
			from: '2027-02-01',
			to: '2027-03-31',
			tellBy: '2027-01-31'
		});
		// Extended once already: later than that, and still told by the first month's end.
		expect(extensionWindow({ ...row, answer_due: '2027-02-28' })).toEqual({
			from: '2027-03-01',
			to: '2027-03-31',
			tellBy: '2027-01-31'
		});
	});

	it('offers nothing when the server takes no extension', () => {
		expect(extensionWindow({ ...row, extendable_until: null })).toBeNull();
		expect(extensionWindow({ ...row, answer_due: '2027-03-31' })).toBeNull();
		expect(extensionWindow({ ...row, status: 'superseded' })).toBeNull();
		// An older server sends none of these.
		expect(extensionWindow({ status: 'deferred', answer_due: '2027-01-31' })).toBeNull();
	});

	it('is ready with a real reason and a date inside the window', () => {
		const window = extensionWindow(row)!;
		const reason = 'A dispute is still open.';
		expect(extensionReady(reason, '2027-02-01', window)).toBe(true);
		expect(extensionReady(reason, '2027-03-31', window)).toBe(true);
		for (const due of ['', '2027-01-31', '2027-04-01']) {
			expect(extensionReady(reason, due, window), due).toBe(false);
		}
		expect(extensionReady('   too short   ', '2027-02-01', window)).toBe(false);
	});

	it('tells the person’s own request from the workspace’s', () => {
		expect(askedByPerson({ subject_id: 'p', requested_by: 'p' })).toBe(true);
		expect(askedByPerson({ subject_id: 'p', requested_by: 'admin' })).toBe(false);
		expect(askedByPerson({ subject_id: 'p', requested_by: null })).toBe(false);
		expect(askedByPerson({ subject_id: null, requested_by: null })).toBe(false);
	});

	it('states a due or an overdue answer on the server’s word alone', () => {
		const long = '2020-01-01T00:00:00Z';
		expect(answerDueKey({})).toBe('admin.privacy.deferred.answerDue');
		expect(answerDueKey({ answer_overdue: false, extended_at: long })).toBe(
			'admin.privacy.deferred.answerDueExtended'
		);
		expect(answerDueKey({ answer_overdue: true })).toBe('admin.privacy.deferred.answerOverdue');
		expect(answerDueKey({ answer_overdue: true, extended_at: long })).toBe(
			'admin.privacy.deferred.answerOverdueExtended'
		);
	});

	it('renders Extend unless no verdict came or the request is already carried out', () => {
		const because = (code: string) => ({ code, message: '' });
		expect(extensionOffered(null)).toBe(true);
		expect(extensionOffered(because('erasure_extension_too_late'))).toBe(true);
		expect(extensionOffered(because('erasure_extension_at_limit'))).toBe(true);
		expect(extensionOffered(because('erasure_extension_not_deferred'))).toBe(false);
		expect(extensionOffered(undefined)).toBe(false);
	});

	it('says the person was emailed only when the server says so (decisions §874)', () => {
		const own = { subject_id: 'p', requested_by: 'p', extended_at: '2027-01-05T00:00:00Z' };
		const sent = '2027-01-05T00:00:01Z';
		expect(extensionToldKey({ ...own, extension_emailed_at: sent })).toBe(
			'admin.privacy.deferred.emailed'
		);
		// Failed, or an older server that says nothing.
		expect(extensionToldKey({ ...own, extension_emailed_at: null })).toBe(
			'admin.privacy.deferred.tellBy'
		);
		expect(extensionToldKey(own)).toBe('admin.privacy.deferred.tellBy');
		expect(extensionToldKey({ ...own, extended_at: null })).toBeNull();
		// The workspace's own request emails nobody and asks for nothing.
		expect(extensionToldKey({ ...own, requested_by: 'admin' })).toBeNull();
	});

	it('says when to tell the person, in all six locales', async () => {
		const params = { date: 'D1', when: 'D2', reason: 'R', from: 'F', to: 'T', tellBy: 'B', id: 'I' };
		for (const loc of SUPPORTED_LOCALES) {
			const dict = await loadAllMessages(loc);
			for (const [key, named] of [
				['admin.privacy.deferred.answerDueExtended', ['D1', 'D2']],
				['admin.privacy.deferred.extensionReason', ['R']],
				['admin.privacy.deferred.answerOverdue', ['D1']],
				['admin.privacy.deferred.answerOverdueExtended', ['D1', 'D2']],
				['admin.privacy.deferred.nameOwn', ['I', 'D1']],
				['admin.privacy.deferred.nameWorkspace', ['I', 'D1']],
				['admin.privacy.deferred.tellBy', ['D1']],
				['admin.privacy.extension.bodyOwn', ['D1']],
				['admin.privacy.extension.bodyWorkspace', ['D1']],
				['admin.privacy.extension.range', ['F', 'T', 'B']],
				['admin.privacy.toast.extendedWorkspace', ['D1']],
				['admin.privacy.toast.extended', ['D1']],
				['admin.privacy.toast.extendedNotEmailed', ['D1', 'B']],
				['admin.privacy.deferred.emailed', ['D1']]
			] as const) {
				const out = interpolate(dict[key], params, loc);
				for (const value of named) expect(out, `${loc} ${key}`).toContain(value);
				expect(out, `${loc} ${key}`).not.toMatch(/[{}]/);
			}
		}
	});
});

describe('a deferred erasure', () => {
	it('says how each kind of open record is cleared, in all six locales', async () => {
		for (const kind of OPEN_RECORD_KINDS) expect(DEFERRED_NEXT_KEYS[kind], kind).toBeTruthy();
		for (const loc of SUPPORTED_LOCALES) {
			const dict = await loadAllMessages(loc);
			for (const key of Object.values(DEFERRED_NEXT_KEYS)) {
				expect(dict[key], `${loc} lacks ${key}`).toBeTruthy();
				expect(dict[key]).not.toMatch(/[{}]/);
			}
		}
	});

	it('says a failed payment run cannot be cancelled and that an override passes it (decisions §859)', () => {
		expect(EN_ALL[DEFERRED_NEXT_KEYS.open_payment_runs]).toMatch(/cannot be cancelled/);
		expect(EN_ALL[DEFERRED_NEXT_KEYS.open_payment_runs]).toMatch(/override this erasure/);
	});

	it('reads the held kinds and counts from the stored record, in the server order', () => {
		const row = {
			status: 'deferred' as const,
			record_counts: { held_by: { open_payment_runs: 1, open_invoices: 3, unknown_kind: 2, open_expenses: 0 } }
		};
		expect(deferredHolds(row)).toEqual([
			{ kind: 'open_invoices', count: 3 },
			{ kind: 'open_payment_runs', count: 1 }
		]);
	});

	it('holds nothing for a row that is not waiting, or one with no counts', () => {
		expect(deferredHolds({ status: 'completed', record_counts: { held_by: { open_invoices: 1 } } })).toEqual([]);
		expect(deferredHolds({ status: 'superseded', record_counts: { held_by: { open_invoices: 1 } } })).toEqual([]);
		expect(deferredHolds({ status: 'deferred', record_counts: null })).toEqual([]);
	});

	it('holds nothing for someone no longer a member (decisions §876)', () => {
		const row = { status: 'deferred' as const, record_counts: { held_by: { open_invoices: 1 } } };
		expect(deferredHolds({ ...row, subject_removed: true })).toEqual([]);
		expect(deferredHolds({ ...row, subject_removed: false })).toHaveLength(1);
	});

	it('explains only the newest deferral of each person, and none that was carried out', () => {
		const rows = [
			{ id: 'r5', status: 'deferred' as const, subject_id: 'a' },
			{ id: 'r4', status: 'completed' as const, subject_id: 'b' },
			{ id: 'r3', status: 'superseded' as const, subject_id: 'b' },
			{ id: 'r2', status: 'deferred' as const, subject_id: 'a' },
			{ id: 'r1', status: 'deferred' as const, subject_id: null }
		];
		expect([...openDeferrals(rows)]).toEqual(['r5']);
	});
});
