#!/usr/bin/env node
// Tests for the Playwright flaky-test reporter.
// `node --test scripts/playwright_flaky_report.test.mjs`
//
// The reporter is what turns a CI shard's "1 flaky" from a line nobody reads
// into an annotation on the spec and a job-summary section. The cases that
// matter: silence when nothing flaked (a reporter that always writes gets
// ignored), a correct repo-relative path and line (or the annotation lands
// nowhere), escaping (a title with a comma or colon must not break the
// workflow command), and driving it through the reporter class with
// Playwright-shaped objects.

import assert from 'node:assert/strict';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { test } from 'node:test';

import FlakyReporter, { escapeData, escapeProperty, flakyReport } from './playwright_flaky_report.mjs';

const WS = path.join(path.sep, 'ws', 'repo');
const spec = (rel) => path.join(WS, ...rel.split('/'));

test('no flaky tests → no annotations and no summary', () => {
	assert.deepEqual(flakyReport([], { workspace: WS, failOnFlaky: true }), {
		annotations: [],
		summary: ''
	});
});

test('one flaky test → an ::error on its repo-relative line, and a summary row', () => {
	const { annotations, summary } = flakyReport(
		[
			{
				title: 'Invoices › approves',
				file: spec('frontend/tests-e2e/invoices/approve.spec.ts'),
				line: 42,
				statuses: ['failed', 'passed']
			}
		],
		{ workspace: WS, failOnFlaky: true }
	);
	assert.equal(annotations.length, 1);
	assert.match(
		annotations[0],
		/^::error file=frontend\/tests-e2e\/invoices\/approve\.spec\.ts,line=42,title=Flaky test::/
	);
	assert.match(annotations[0], /Invoices › approves passed only on retry \(attempts: failed → passed\)/);
	assert.match(summary, /^### Flaky Playwright tests: 1$/m);
	assert.match(summary, /This fails the job \(`failOnFlakyTests`\)/);
	assert.match(
		summary,
		/^\| `frontend\/tests-e2e\/invoices\/approve\.spec\.ts:42` \| Invoices › approves \| failed → passed \|$/m
	);
});

test('the summary states the real consequence when failOnFlakyTests is off', () => {
	const { summary } = flakyReport(
		[{ title: 't', file: spec('a.spec.ts'), line: 1, statuses: ['timedOut', 'passed'] }],
		{ workspace: WS, failOnFlaky: false }
	);
	assert.match(summary, /nothing failed the run/);
	assert.doesNotMatch(summary, /This fails the job/);
});

test('a title or path with workflow-command metacharacters is escaped', () => {
	assert.equal(escapeData('50% done\r\nnext'), '50%25 done%0D%0Anext');
	assert.equal(escapeProperty('a:b,c'), 'a%3Ab%2Cc');
	const { annotations, summary } = flakyReport(
		[{ title: 'pays 1,000: a|b\nsecond', file: spec('x/a,b.spec.ts'), line: 3, statuses: ['failed', 'passed'] }],
		{ workspace: WS, failOnFlaky: true }
	);
	// Exactly one line, and the property section has no raw comma in the path.
	assert.equal(annotations[0].split('\n').length, 1);
	assert.match(annotations[0], /^::error file=x\/a%2Cb\.spec\.ts,line=3,/);
	assert.match(annotations[0], /pays 1,000: a\|b%0Asecond/);
	// A pipe in the title must not split the summary table's row.
	assert.match(summary, /pays 1,000: a\\\|b/);
});

test('a backslash before a pipe cannot unescape it in the summary table', () => {
	const { summary } = flakyReport(
		[{ title: 'path a\\|b', file: spec('x/c.spec.ts'), line: 1, statuses: ['failed', 'passed'] }],
		{ workspace: WS, failOnFlaky: true }
	);
	// The title `path a\|b` must read as an escaped backslash then an escaped pipe.
	assert.ok(summary.includes('path a\\\\\\|b'), summary);
});

test('the reporter class reads Playwright outcomes and writes the step summary', (t) => {
	const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'flaky-report-'));
	const summaryFile = path.join(dir, 'summary.md');
	const saved = { ws: process.env.GITHUB_WORKSPACE, sum: process.env.GITHUB_STEP_SUMMARY };
	process.env.GITHUB_WORKSPACE = WS;
	process.env.GITHUB_STEP_SUMMARY = summaryFile;
	const logged = [];
	t.mock.method(console, 'log', (line) => logged.push(line));
	t.after(() => {
		process.env.GITHUB_WORKSPACE = saved.ws;
		process.env.GITHUB_STEP_SUMMARY = saved.sum;
		if (saved.ws === undefined) delete process.env.GITHUB_WORKSPACE;
		if (saved.sum === undefined) delete process.env.GITHUB_STEP_SUMMARY;
		fs.rmSync(dir, { recursive: true, force: true });
	});

	const fileSuite = { type: 'file', title: 'invoices/approve.spec.ts', parent: undefined };
	const describe = { type: 'describe', title: 'Invoices', parent: fileSuite };
	const mk = (title, outcome, statuses) => ({
		title,
		parent: describe,
		outcome: () => outcome,
		location: { file: spec('frontend/tests-e2e/invoices/approve.spec.ts'), line: 7 },
		results: statuses.map((status) => ({ status }))
	});
	const tests = [
		mk('stable', 'expected', ['passed']),
		mk('racy', 'flaky', ['failed', 'passed']),
		mk('broken', 'unexpected', ['failed', 'failed'])
	];

	const reporter = new FlakyReporter();
	reporter.onBegin({ failOnFlakyTests: true }, { allTests: () => tests });
	reporter.onEnd({ status: 'failed' });

	assert.equal(logged.length, 1, 'only the flaky test is annotated');
	assert.match(logged[0], /Invoices › racy passed only on retry/);
	const written = fs.readFileSync(summaryFile, 'utf8');
	assert.match(written, /### Flaky Playwright tests: 1/);
	assert.doesNotMatch(written, /stable|broken/);
	assert.equal(reporter.printsToStdio(), false);
});

test('the reporter writes nothing when no test flaked', (t) => {
	const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'flaky-report-'));
	const summaryFile = path.join(dir, 'summary.md');
	const saved = process.env.GITHUB_STEP_SUMMARY;
	process.env.GITHUB_STEP_SUMMARY = summaryFile;
	const logged = [];
	t.mock.method(console, 'log', (line) => logged.push(line));
	t.after(() => {
		if (saved === undefined) delete process.env.GITHUB_STEP_SUMMARY;
		else process.env.GITHUB_STEP_SUMMARY = saved;
		fs.rmSync(dir, { recursive: true, force: true });
	});
	const reporter = new FlakyReporter();
	reporter.onBegin(
		{ failOnFlakyTests: true },
		{ allTests: () => [{ title: 'ok', parent: undefined, outcome: () => 'expected', location: { file: spec('a.spec.ts'), line: 1 }, results: [{ status: 'passed' }] }] }
	);
	reporter.onEnd({ status: 'passed' });
	assert.equal(logged.length, 0);
	assert.equal(fs.existsSync(summaryFile), false);
});
