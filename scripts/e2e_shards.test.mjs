// node --test scripts/e2e_shards.test.mjs — the packing and parsers behind gen:e2e-shards.
import assert from 'node:assert/strict';
import { test } from 'node:test';

import {
	SHARD_COUNT,
	assign,
	buildMap,
	durationsFromLog,
	durationsFromReport,
	filterArg,
	pack,
	render,
	verify
} from './e2e_shards.mjs';

test('pack puts the longest file first onto the lightest shard', () => {
	const map = pack({ 'a.spec.ts': 10, 'b.spec.ts': 7, 'c.spec.ts': 5, 'd.spec.ts': 3 }, 2);
	// 10 → 1; 7 → 2; 5 → 2 (7 < 10); 3 → 1 (10 < 12)
	assert.deepEqual(map, { 'a.spec.ts': 1, 'b.spec.ts': 2, 'c.spec.ts': 2, 'd.spec.ts': 1 });
});

test('pack breaks equal durations in path order, so it is deterministic', () => {
	const a = pack({ 'z.spec.ts': 1, 'a.spec.ts': 1, 'm.spec.ts': 1 }, 2);
	assert.deepEqual(a, { 'a.spec.ts': 1, 'm.spec.ts': 2, 'z.spec.ts': 1 });
	assert.deepEqual(pack({ 'm.spec.ts': 1, 'z.spec.ts': 1, 'a.spec.ts': 1 }, 2), a);
});

test('every shard id is in 1..14', () => {
	const durations = Object.fromEntries(Array.from({ length: 40 }, (_, i) => [`s${i}.spec.ts`, i + 1]));
	for (const id of Object.values(pack(durations))) assert.ok(id >= 1 && id <= SHARD_COUNT);
});

test('an unmeasured spec lands on the lightest shard and moves nothing else', () => {
	const durations = { 'a.spec.ts': 10, 'b.spec.ts': 4 };
	const map = pack(durations, 2);
	const { assignment, unmapped } = assign(map, durations, ['a.spec.ts', 'b.spec.ts', 'new.spec.ts'], 2);
	assert.deepEqual(unmapped, ['new.spec.ts']);
	assert.equal(assignment['new.spec.ts'], map['b.spec.ts']);
	assert.equal(assignment['a.spec.ts'], map['a.spec.ts']);
});

test('verify accepts the generated map and an unmeasured new spec', () => {
	const durations = { 'a.spec.ts': 10, 'b/c.spec.ts': 4 };
	const collected = ['a.spec.ts', 'b/c.spec.ts'];
	const { map, measured } = buildMap(durations, collected);
	const committed = JSON.parse(render(map, measured));
	assert.deepEqual(verify(committed, durations, collected), []);
	assert.deepEqual(verify(committed, durations, [...collected, 'new.spec.ts']), []);
});

test('verify names stale entries, bad ids and a hand-edited map', () => {
	const durations = { 'a.spec.ts': 10, 'b.spec.ts': 4 };
	const collected = ['a.spec.ts', 'b.spec.ts'];
	const { map, measured } = buildMap(durations, collected);
	const committed = JSON.parse(render(map, measured));

	const stale = verify(committed, durations, ['a.spec.ts']);
	assert.ok(stale.some((e) => e.startsWith('b.spec.ts: in shards.json but not collected')));
	assert.ok(stale.some((e) => e.startsWith('b.spec.ts: in shard-durations.json')));

	const bad = structuredClone(committed);
	bad.shards['a.spec.ts'] = 15;
	assert.ok(verify(bad, durations, collected).some((e) => e.includes('not an integer in 1..14')));

	const moved = structuredClone(committed);
	moved.shards['b.spec.ts'] = moved.shards['a.spec.ts'];
	assert.ok(verify(moved, durations, collected).some((e) => e.includes('differs from what the generator emits')));
});

test('a CI filter matches its own file only', () => {
	const collected = ['discounts.spec.ts', 'discounts/discounts.spec.ts', 'a11y/axe.spec.ts'];
	const durations = { 'discounts.spec.ts': 1, 'discounts/discounts.spec.ts': 1, 'a11y/axe.spec.ts': 1 };
	const { map, measured } = buildMap(durations, collected);
	assert.deepEqual(verify(JSON.parse(render(map, measured)), durations, collected), []);
	assert.equal(filterArg('a11y/axe.spec.ts'), '/tests-e2e/a11y/axe\\.spec\\.ts$');
});

test('durationsFromLog charges each result line its gap from the previous one', () => {
	const pre = 'Frontend e2e (Playwright) — shard 1/14\tUNKNOWN STEP\t';
	const log = [
		`${pre}2026-12-11T17:00:00.0000000Z Running 3 tests using 1 worker, shard 1 of 14`,
		`${pre}2026-12-11T17:00:05.0000000Z   ✓    1 [chromium] › tests-e2e/a11y/x.spec.ts:1:1 › one (4.0s)`,
		`${pre}2026-12-11T17:00:07.5000000Z   -    2 [chromium] › tests-e2e/a11y/x.spec.ts:9:1 › two`,
		`${pre}2026-12-11T17:00:10.0000000Z   ✘    3 [phone] › tests-e2e/journeys/j.spec.ts:3:1 › three (2.0s)`,
		`${pre}2026-12-11T17:00:11.0000000Z   1 passed (11s)`
	].join('\n');
	assert.deepEqual(durationsFromLog(log), { 'a11y/x.spec.ts': 7.5, 'journeys/j.spec.ts': 2.5 });
});

test('durationsFromReport sums the first attempt of each test per file', () => {
	const report = {
		suites: [
			{
				file: 'a.spec.ts',
				specs: [{ tests: [{ results: [{ duration: 1500 }, { duration: 9000 }] }] }],
				suites: [{ specs: [{ tests: [{ results: [{ duration: 500 }] }] }] }]
			}
		]
	};
	assert.deepEqual(durationsFromReport(report), { 'a.spec.ts': 2 });
});
