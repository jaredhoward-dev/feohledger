import { describe, expect, it } from 'vitest';
import { EN_ALL } from '#lib/i18n/allMessages.ts';
import { interpolate } from '../i18n/interpolate';
import type { MessageKey } from '../i18n/messages';
import { glSyncReportLines, vendorSyncReportLines } from './erpSyncReport';

const t = (key: MessageKey, params?: Record<string, string | number>) =>
	interpolate(EN_ALL[key], params, 'en');

describe('glSyncReportLines', () => {
	it('is one success line when nothing was refused', () => {
		expect(glSyncReportLines({ created: 89, updated: 0, conflicts: [], unlinked: [] }, t)).toEqual([
			{ text: 'Synced 89 new and 0 updated accounts.', tone: 'success' }
		]);
	});

	it('warns, apart, about refused codes and unlinked rows', () => {
		const lines = glSyncReportLines(
			{ created: 1, updated: 0, conflicts: [{ code: '6100' }], unlinked: ['Job Materials'] },
			t
		);
		expect(lines.map((l) => l.tone)).toEqual(['success', 'warning', 'warning']);
		expect(lines[1].text).toContain(': 6100.');
		expect(lines[2].text).toContain('recode their invoices: Job Materials.');
	});

	it('warns about accounts retired because the ERP made them inactive', () => {
		const lines = glSyncReportLines(
			{ created: 0, updated: 1, conflicts: [], unlinked: [], deactivated: ['Bank Charges'] },
			t
		);
		expect(lines[1]).toEqual({
			text: 'Retired, because the ERP made them inactive: Bank Charges.',
			tone: 'warning'
		});
	});
});

describe('glSyncReportLines — parents', () => {
	it('names accounts synced without a parent that did not fit', () => {
		const lines = glSyncReportLines({ created: 1, updated: 0, parent_code_dropped: ['6100'] }, t);
		expect(lines[1]).toEqual({
			text: "Synced without their parent account, because the parent's code is too long to store: 6100.",
			tone: 'warning'
		});
	});

	it('names accounts synced with a shortened name', () => {
		const lines = glSyncReportLines({ created: 1, updated: 0, names_shortened: ['6100'] }, t);
		expect(lines[1]).toEqual({
			text: "Synced with a shortened name, because the ERP's name is too long to store: 6100.",
			tone: 'warning'
		});
	});
});

describe('vendorSyncReportLines', () => {
	it('names the vendors left unlinked by an ambiguous name', () => {
		const lines = vendorSyncReportLines(
			{ created: 0, updated: 0, unchanged: 2, conflicts: [{ name: 'Acme' }] },
			t
		);
		expect(lines[0]).toEqual({
			text: 'Synced 0 new, 0 updated and 2 unchanged vendors.',
			tone: 'success'
		});
		expect(lines[1]).toEqual({
			text: 'Not linked, because the name matches more than one vendor: Acme.',
			tone: 'warning'
		});
	});

	it('names the vendors whose link this pull could not confirm', () => {
		const lines = vendorSyncReportLines(
			{ created: 1, updated: 1, unchanged: 0, conflicts: [], unlinked: ['Acme'] },
			t
		);
		expect(lines.map((l) => l.tone)).toEqual(['success', 'warning']);
		expect(lines[1].text).toContain('no longer matches them by name or tax ID');
		expect(lines[1].text).toContain(': Acme.');
	});

	it('counts retired vendors and names those with a value too long to store', () => {
		const lines = vendorSyncReportLines(
			{
				created: 0,
				updated: 1,
				unchanged: 0,
				deactivated: 1,
				values_too_long: [{ name: 'Northwind' }]
			},
			t
		);
		expect(lines.slice(1)).toEqual([
			{ text: '1 vendor retired, because the ERP made them inactive.', tone: 'warning' },
			{
				text: 'Synced, but some details were too long to store and kept their old values: Northwind.',
				tone: 'warning'
			}
		]);
	});

	it('counts the vendors stored under a shortened name', () => {
		const lines = vendorSyncReportLines(
			{ created: 2, updated: 0, unchanged: 0, names_shortened: [{ name: 'A…' }, { name: 'B…' }] },
			t
		);
		expect(lines[1]).toEqual({
			text: "2 vendors synced with a shortened name, because the ERP's name is too long to store.",
			tone: 'warning'
		});
	});

	it('adds nothing about email when the sync staged and held none', () => {
		const lines = vendorSyncReportLines(
			{ created: 0, updated: 1, unchanged: 0, email_changes_staged: 0, email_changes_held: [] },
			t
		);
		expect(lines).toEqual([
			{ text: 'Synced 0 new, 1 updated and 0 unchanged vendors.', tone: 'success' }
		]);
	});

	it('counts the email changes now waiting for a second approver', () => {
		const lines = vendorSyncReportLines(
			{ created: 0, updated: 0, unchanged: 2, email_changes_staged: 2 },
			t
		);
		expect(lines[1]).toEqual({
			text: "2 email changes are waiting for a second approver, because an existing vendor's email changes only once someone else approves it.",
			tone: 'warning'
		});
	});

	it('names the vendors whose ERP email was held back, by reason, never the address', () => {
		const lines = vendorSyncReportLines(
			{
				created: 0,
				updated: 0,
				unchanged: 3,
				email_changes_held: [
					{ name: 'Acme', reason: 'other_request_pending' },
					{ name: 'Globex', reason: 'invalid_email' },
					{ name: 'Initech', reason: 'other_request_pending' }
				]
			},
			t
		);
		expect(lines.slice(1)).toEqual([
			{
				text: 'Email not changed, because another email change is already waiting for approval: Acme, Initech.',
				tone: 'warning'
			},
			{
				text: "Email not changed, because the ERP's value is not an email address: Globex.",
				tone: 'warning'
			}
		]);
	});
});
