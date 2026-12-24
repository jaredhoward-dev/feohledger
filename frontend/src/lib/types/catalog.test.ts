import { describe, it, expect } from 'vitest';
import {
	CATALOG_TYPES,
	CATALOG_TYPE_LABEL_KEYS,
	GUIDED_BUYING_REASON_LABEL_KEYS,
	catalogTypeLabelKey,
	guidedBuyingReasonLabelKey,
	PUNCHOUT_STATUS_LABEL_KEYS,
	PUNCHOUT_STATUS_TONES,
	punchoutStatusLabelKey,
	resumablePunchoutSessions,
	type PunchoutSessionStatus
} from './catalog';
import { EN_ALL } from '#lib/i18n/allMessages.ts';
import punchoutModal from '#lib/components/modals/PunchoutModal.svelte?raw';
import type { PunchoutSessionSummary } from './catalog.ts';

/**
 * Map-completeness guard for the punch-out session-status labels.
 *
 * `Record<PunchoutSessionStatus, MessageKey>` already fails `pnpm check` when
 * a status joins the union with no key — but a key naming nothing in the
 * catalogue typechecks fine and renders the raw key string in the badge
 * (`m()` falls back key → raw). This is the runtime half.
 */
const PUNCHOUT_STATUSES: PunchoutSessionStatus[] = [
	'pending',
	'returned',
	'converted',
	'expired',
	'cancelled'
];

describe('PUNCHOUT_STATUS_LABEL_KEYS', () => {
	it('names a real catalogue key for every session status', () => {
		for (const status of PUNCHOUT_STATUSES) {
			const key = PUNCHOUT_STATUS_LABEL_KEYS[status];
			expect(key, `${status} has no label key`).toBeTruthy();
			expect(Object.keys(EN_ALL), `${status} → "${key}" is not in the catalogue`).toContain(key);
			expect(EN_ALL[key]).not.toBe(status);
		}
	});

	it('resolves a known status and returns null otherwise', () => {
		for (const status of PUNCHOUT_STATUSES) {
			expect(punchoutStatusLabelKey(status)).toBe(PUNCHOUT_STATUS_LABEL_KEYS[status]);
		}
		// `PunchoutSession.status` is a bare string on the wire, so the modal
		// renders the raw value rather than a blank badge for one this build
		// does not know.
		expect(punchoutStatusLabelKey('abandoned')).toBeNull();
	});

	it('labels every status the tone map tints', () => {
		// The two are read one after the other on the same badge — a status
		// with a tone but no label renders a coloured pill with no text.
		for (const status of Object.keys(PUNCHOUT_STATUS_TONES)) {
			expect(punchoutStatusLabelKey(status), `${status} has a tone but no label`).toBeTruthy();
		}
	});
});

describe('CATALOG_TYPE_LABEL_KEYS', () => {
	it('names a real catalogue key for every catalog type', () => {
		for (const type of CATALOG_TYPES) {
			const key = CATALOG_TYPE_LABEL_KEYS[type];
			expect(key, `${type} has no label key`).toBeTruthy();
			expect(Object.keys(EN_ALL), `${type} → "${key}" is not in the catalogue`).toContain(key);
		}
	});

	it('resolves a known type and returns null otherwise', () => {
		expect(catalogTypeLabelKey('punchout')).toBe('catalogs.type.punchout');
		expect(catalogTypeLabelKey('marketplace')).toBeNull();
	});
});

describe('GUIDED_BUYING_REASON_LABEL_KEYS', () => {
	it('names a real catalogue key for every reason', () => {
		for (const key of Object.values(GUIDED_BUYING_REASON_LABEL_KEYS)) {
			expect(Object.keys(EN_ALL), `"${key}" is not in the catalogue`).toContain(key);
		}
	});

	it('returns null for a reason the backend adds first', () => {
		// The card renders the raw code in that case — a reason nobody can read
		// is still better evidence for steering a buyer than no reason at all.
		expect(guidedBuyingReasonLabelKey('active_contract')).toBe(
			'catalogs.guided.reason.activeContract'
		);
		expect(guidedBuyingReasonLabelKey('volume_discount')).toBeNull();
	});
});

/**
 * The panel's own rules for a session that has waited for its cart (decisions
 * §916). What it does with the server's answer runs in a browser:
 * `tests-e2e/catalogs/punchout-currency.spec.ts`.
 */
describe('PunchoutModal, a session that has waited', () => {
	it('takes the wait from the server, never from a clock of its own', () => {
		expect(punchoutModal).not.toMatch(/Date\.now|new Date\(|created_at|setInterval/);
		expect(punchoutModal.match(/setTimeout\(/g)).toHaveLength(1);
		expect(punchoutModal).toContain('return () => clearTimeout(timer);');
	});

	it('has its sentence in the catalogue', () => {
		expect(EN_ALL['catalogs.punchout.cartNotArrived']).toBeTruthy();
	});
});

/**
 * The way back to a session the buyer left (decisions §939). The server lists
 * the caller's own open sessions; the panel offers exactly the ones it can do
 * something with.
 */
describe('resuming a punch-out session', () => {
	const row = (id: string, status: string): PunchoutSessionSummary => ({
		id,
		catalog_id: 'c1',
		status,
		cart_line_count: 0,
		cart_total: null,
		currency: null,
		created_at: '2026-12-24T10:00:00+00:00',
		returned_at: null
	});

	it('offers the sessions still waiting for a cart or holding one, in the order given', () => {
		const rows = [row('a', 'returned'), row('b', 'pending'), row('c', 'pending')];
		expect(resumablePunchoutSessions(rows).map((r) => r.id)).toEqual(['a', 'b', 'c']);
	});

	it('offers nothing it could not act on, whatever the server sends', () => {
		const rows = [row('a', 'converted'), row('b', 'expired'), row('c', 'abandoned')];
		expect(resumablePunchoutSessions(rows)).toEqual([]);
	});

	it('opens a session through the session read, which states the wait', () => {
		// A session the panel started and one it resumed are read the same way,
		// so the overdue note needs nothing of its own (§916).
		expect(punchoutModal).toMatch(/async function resume\([^)]*\)[^}]*getPunchoutSession\(/);
		expect(punchoutModal).toContain('listOpenPunchoutSessions(catalog.id)');
	});
});
