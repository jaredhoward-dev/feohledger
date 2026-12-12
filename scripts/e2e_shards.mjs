#!/usr/bin/env node
// The committed e2e shard map: which of CI's 14 Playwright shards runs each
// spec file (docs/decisions.md §781, amending §775). Plain node, no deps.
//
//   node scripts/e2e_shards.mjs [gen]            rewrite frontend/tests-e2e/shards.json
//   node scripts/e2e_shards.mjs check            the drift guard (CI's Frontend job)
//   node scripts/e2e_shards.mjs args <N>         shard N's file filters, one per line (CI's e2e job)
//   node scripts/e2e_shards.mjs refit --from-reports <dir> | --from-logs <dir>
//                                                rewrite the durations, then gen
//
// Inputs:
//   * the spec files the default config collects: `playwright test --list
//     --reporter=json` (lists, runs nothing), or `--list-json <file>`;
//   * frontend/tests-e2e/shard-durations.json: measured seconds per spec file.
//
// Packing is greedy longest-first (LPT): measured files, longest first (ties in
// path order), each onto the currently lightest shard (ties to the lowest id).
// Deterministic, so the same durations always give the same map. A collected
// spec with NO measured duration is not in the map: `args` places it at run
// time, in path order, onto the lightest shard at the median measured weight —
// so adding a spec never fails the guard and never moves another file.
//
// Baseline (2026-12-11): per-file seconds from the list reporter's timestamps
// in the 14 e2e job logs of CI run 48830601156 (feat/round-2026-12-11-2, the
// first run of §775's weights; no JSON report was uploaded then). Each result
// line's gap from the previous one is charged to its file, so beforeAll/afterAll
// hooks and fixture setup count, but each shard's first gap starts at Playwright's
// "Running N tests" line (webServer boot and globalSetup are per shard, not per
// file). Refit: `pnpm gen:e2e-shards refit --from-logs <dir of `gh run view
// --job <id> --log` files>`, or better, from the `e2e-durations-shard-*`
// artifacts the e2e job now uploads: `gh run download <run> -p 'e2e-durations-*'
// -D <dir>` then `pnpm gen:e2e-shards refit --from-reports <dir>`.

import { spawnSync } from 'node:child_process';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

export const SHARD_COUNT = 14;
const rootDir = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const e2eDir = path.join(rootDir, 'frontend', 'tests-e2e');
export const MAP_PATH = path.join(e2eDir, 'shards.json');
export const DURATIONS_PATH = path.join(e2eDir, 'shard-durations.json');
const REFIT_HINT =
	'Refit: pnpm gen:e2e-shards (after a spec is added or removed), or pnpm gen:e2e-shards refit ' +
	'--from-reports <dir> with the e2e-durations-shard-* artifacts of a green run ' +
	'(frontend/tests-e2e/README.md § CI).';

const round1 = (n) => Math.round(n * 10) / 10;
const byPath = (a, b) => (a < b ? -1 : a > b ? 1 : 0);

/** Greedy longest-first packing. `durations`: {file: seconds}. Returns {file: shard id}. */
export function pack(durations, shardCount = SHARD_COUNT) {
	const loads = new Array(shardCount).fill(0);
	const map = {};
	const files = Object.keys(durations).sort(
		(a, b) => durations[b] - durations[a] || byPath(a, b)
	);
	for (const file of files) {
		const i = lightest(loads);
		map[file] = i + 1;
		loads[i] += durations[file];
	}
	return map;
}

function lightest(loads) {
	let best = 0;
	for (let i = 1; i < loads.length; i++) if (loads[i] < loads[best]) best = i;
	return best;
}

export function median(values) {
	if (values.length === 0) return 1;
	const s = [...values].sort((a, b) => a - b);
	const m = Math.floor(s.length / 2);
	return s.length % 2 ? s[m] : (s[m - 1] + s[m]) / 2;
}

/**
 * The effective assignment: the map, plus every collected spec the map lacks
 * (unmeasured, so unmapped), in path order onto the lightest shard at the
 * median measured weight. Returns {assignment, loads, unmapped}.
 */
export function assign(map, durations, collected, shardCount = SHARD_COUNT) {
	const loads = new Array(shardCount).fill(0);
	const assignment = {};
	for (const [file, id] of Object.entries(map)) {
		assignment[file] = id;
		loads[id - 1] += durations[file] ?? 0;
	}
	const fallback = median(Object.values(durations));
	const unmapped = [...collected].filter((f) => !(f in map)).sort(byPath);
	for (const file of unmapped) {
		const i = lightest(loads);
		assignment[file] = i + 1;
		loads[i] += fallback;
	}
	return { assignment, loads, unmapped };
}

/** The map the generator emits: pack the measured durations of collected specs. */
export function buildMap(durations, collected) {
	const measured = {};
	for (const f of [...collected].sort(byPath)) if (f in durations) measured[f] = durations[f];
	const map = pack(measured);
	const sorted = {};
	for (const f of Object.keys(map).sort(byPath)) sorted[f] = map[f];
	return { map: sorted, measured };
}

export function render(map, measured) {
	const loads = new Array(SHARD_COUNT).fill(0);
	for (const [f, id] of Object.entries(map)) loads[id - 1] += measured[f];
	return (
		JSON.stringify(
			{
				_generated:
					'By scripts/e2e_shards.mjs from shard-durations.json; do not edit. ' +
					'docs/decisions.md §781.',
				predictedSeconds: loads.map(round1),
				shards: map
			},
			null,
			'\t'
		) + '\n'
	);
}

/** Problems with a committed map against the collected specs and the durations. */
export function verify(committed, durations, collected) {
	const errors = [];
	const map = committed?.shards ?? {};
	const coll = new Set(collected);
	for (const [file, id] of Object.entries(map)) {
		if (!Number.isInteger(id) || id < 1 || id > SHARD_COUNT)
			errors.push(`${file}: shard ${JSON.stringify(id)} is not an integer in 1..${SHARD_COUNT}`);
		if (!coll.has(file)) errors.push(`${file}: in shards.json but not collected (stale entry)`);
	}
	for (const file of Object.keys(durations))
		if (!coll.has(file)) errors.push(`${file}: in shard-durations.json but not collected (stale entry)`);
	const { map: expected, measured } = buildMap(durations, collected);
	if (render(expected, measured) !== render(map, measured))
		errors.push('shards.json differs from what the generator emits from shard-durations.json');
	// Exactly one shard per collected spec, and each CI filter matches only its own file.
	const { assignment } = assign(map, durations, collected);
	for (const file of collected) {
		if (!(file in assignment)) errors.push(`${file}: collected but in no shard`);
		const re = filterRegExp(file);
		const hits = collected.filter((other) => {
			re.lastIndex = 0;
			return re.test(`/x/frontend/tests-e2e/${other}`);
		});
		if (hits.length !== 1) errors.push(`${file}: its CI filter matches ${hits.length} files`);
	}
	return errors;
}

const escapeRe = (s) => s.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
/** Playwright reads a positional argument as an unanchored regex over the absolute path. */
export const filterArg = (file) => `/tests-e2e/${escapeRe(file)}$`;
const filterRegExp = (file) => new RegExp(filterArg(file), 'gi');

// --- duration sources ----------------------------------------------------------------

const RESULT_RE = /^\s+(?:✓|✘|-|°)\s+\d+ \[[^\]]+\] › tests-e2e\/(\S+?\.spec\.ts):\d+:\d+ ›/;
const LOG_LINE_RE = /^(?:[^\t]*\t){2}(\d{4}-\d\d-\d\dT[\d:.]+Z) (.*)$/;

/** Per-file seconds from `gh run view --job <id> --log` text (list reporter lines). */
export function durationsFromLog(text) {
	const out = {};
	let prev = null;
	for (const raw of text.split('\n')) {
		const m = LOG_LINE_RE.exec(raw);
		if (!m) continue;
		const t = Date.parse(m[1]);
		const body = m[2].replace(/\x1b\[[0-9;]*m/g, '');
		if (/^Running \d+ tests? using/.test(body)) {
			prev = t;
			continue;
		}
		const r = RESULT_RE.exec(body);
		if (!r || prev === null) continue;
		out[r[1]] = (out[r[1]] ?? 0) + (t - prev) / 1000;
		prev = t;
	}
	return out;
}

/** Per-file seconds from a Playwright JSON report (first attempt of each test). */
export function durationsFromReport(report) {
	const out = {};
	const walk = (suite, file) => {
		const f = suite.file ?? file;
		for (const spec of suite.specs ?? [])
			for (const test of spec.tests ?? []) {
				const first = test.results?.[0];
				if (first) out[f] = (out[f] ?? 0) + first.duration / 1000;
			}
		for (const child of suite.suites ?? []) walk(child, f);
	};
	for (const s of report.suites ?? []) walk(s, s.file);
	return out;
}

function readDir(dir, ext) {
	const found = [];
	for (const entry of fs.readdirSync(dir, { withFileTypes: true, recursive: true }))
		if (entry.isFile() && entry.name.endsWith(ext))
			found.push(path.join(entry.parentPath ?? entry.path, entry.name));
	return found.sort();
}

function mergeInto(total, part) {
	for (const [f, s] of Object.entries(part)) total[f] = (total[f] ?? 0) + s;
}

// --- collection ----------------------------------------------------------------------

function collect(listJson) {
	let text;
	if (listJson) text = fs.readFileSync(listJson, 'utf8');
	else {
		const env = { ...process.env };
		delete env.PLAYWRIGHT_JSON_OUTPUT_FILE; // else the JSON goes to that file, not stdout
		const res = spawnSync(
			'pnpm',
			['exec', 'playwright', 'test', '--config=tests-e2e/playwright.config.ts', '--list', '--reporter=json'],
			{ cwd: path.join(rootDir, 'frontend'), env, encoding: 'utf8', maxBuffer: 256 * 1024 * 1024 }
		);
		if (res.status !== 0) {
			process.stderr.write(res.stderr ?? '');
			throw new Error(`playwright --list exited ${res.status}`);
		}
		text = res.stdout;
	}
	const report = JSON.parse(text);
	if (report.errors?.length) throw new Error(`playwright --list reported errors: ${JSON.stringify(report.errors)}`);
	return [...new Set((report.suites ?? []).map((s) => s.file))].sort(byPath);
}

const readJson = (p, fallback) => (fs.existsSync(p) ? JSON.parse(fs.readFileSync(p, 'utf8')) : fallback);

function writeDurations(durations) {
	const sorted = {};
	for (const f of Object.keys(durations).sort(byPath)) sorted[f] = round1(durations[f]);
	fs.writeFileSync(DURATIONS_PATH, JSON.stringify(sorted, null, '\t') + '\n');
	return sorted;
}

function gen(collected) {
	const all = readJson(DURATIONS_PATH, {});
	const kept = {};
	for (const f of collected) if (f in all) kept[f] = all[f];
	const durations = writeDurations(kept);
	const { map, measured } = buildMap(durations, collected);
	fs.writeFileSync(MAP_PATH, render(map, measured));
	const { loads, unmapped } = assign(map, durations, collected);
	console.log(`wrote ${path.relative(rootDir, MAP_PATH)}: ${Object.keys(map).length} files`);
	console.log(`predicted seconds per shard: ${loads.map(Math.round).join(' ')}`);
	if (unmapped.length) console.log(`unmeasured (placed at run time): ${unmapped.join(', ')}`);
}

function main(argv) {
	const opt = (name) => {
		const i = argv.indexOf(name);
		return i >= 0 ? argv[i + 1] : undefined;
	};
	const cmd = argv[0] && !argv[0].startsWith('--') ? argv[0] : 'gen';
	const listJson = opt('--list-json');
	if (cmd === 'gen') return gen(collect(listJson));
	if (cmd === 'refit') {
		const fromReports = opt('--from-reports');
		const fromLogs = opt('--from-logs');
		if (!fromReports === !fromLogs) throw new Error('refit needs exactly one of --from-reports <dir> / --from-logs <dir>');
		const total = {};
		const files = fromReports ? readDir(fromReports, '.json') : readDir(fromLogs, '.log');
		if (files.length !== SHARD_COUNT)
			throw new Error(`expected ${SHARD_COUNT} shard files in ${fromReports ?? fromLogs}, found ${files.length}`);
		for (const f of files) {
			const text = fs.readFileSync(f, 'utf8');
			mergeInto(total, fromReports ? durationsFromReport(JSON.parse(text)) : durationsFromLog(text));
		}
		writeDurations(total);
		return gen(collect(listJson));
	}
	if (cmd === 'args') {
		const n = Number(argv[1]);
		if (!Number.isInteger(n) || n < 1 || n > SHARD_COUNT) throw new Error(`args needs a shard id in 1..${SHARD_COUNT}`);
		const collected = collect(listJson);
		const { assignment } = assign(readJson(MAP_PATH, {}).shards ?? {}, readJson(DURATIONS_PATH, {}), collected);
		const files = Object.keys(assignment).filter((f) => assignment[f] === n && collected.includes(f));
		if (files.length === 0) throw new Error(`shard ${n} has no spec files`);
		for (const f of files.sort(byPath)) console.log(filterArg(f));
		return;
	}
	if (cmd === 'check') {
		const collected = collect(listJson);
		const durations = readJson(DURATIONS_PATH, {});
		const errors = verify(readJson(MAP_PATH, null), durations, collected);
		if (errors.length) {
			for (const e of errors) console.error(`e2e shards: ${e}`);
			console.error(REFIT_HINT);
			process.exit(1);
		}
		const { loads, unmapped } = assign(readJson(MAP_PATH).shards, durations, collected);
		console.log(`e2e shards OK: ${collected.length} spec files in ${SHARD_COUNT} shards`);
		if (unmapped.length)
			console.log(`${unmapped.length} unmeasured spec(s) placed at run time at the median weight: ${unmapped.join(', ')}. ${REFIT_HINT}`);
		console.log(`predicted seconds per shard: ${loads.map(Math.round).join(' ')}`);
		return;
	}
	throw new Error(`unknown command ${cmd}`);
}

if (process.argv[1] && path.resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
	try {
		main(process.argv.slice(2));
	} catch (err) {
		console.error(`e2e shards: ${err.message}`);
		process.exit(1);
	}
}
