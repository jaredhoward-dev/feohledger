// Playwright reporter: names every FLAKY test in CI, so a pass that needed a retry
// is a diagnosed failure rather than a green check.
//
// Why: `tests-e2e/playwright.config.ts` keeps `retries: 1` on CI and sets
// `failOnFlakyTests` there. The retry is kept for the DIAGNOSIS — a test that
// failed and then passed is reported as "flaky", which says "race", where a
// plain failure with retries off cannot tell a race from a regression — and
// `failOnFlakyTests` makes that verdict fail the run (root CLAUDE.md guard rail:
// never rely on Playwright's retries to mask a race). Before this, a green main
// run carried "1 flaky" and the CI gate passed (#800 C3).
//
// `failOnFlakyTests` decides the exit code; this reporter only says WHY, in the
// two places a reader of a red job looks: an `::error` annotation per flaky test
// (on the spec's line in the PR diff) and a section in the job summary. It never
// changes the run's status itself, so the two cannot disagree.
//
// Registered by path in the config's CI reporter list; the pure functions are
// exported for `node --test scripts/playwright_flaky_report.test.mjs`.

import fs from 'node:fs';
import path from 'node:path';

/** Escape a workflow-command message (GitHub's `escapeData`). */
export function escapeData(s) {
	return String(s).replace(/%/g, '%25').replace(/\r/g, '%0D').replace(/\n/g, '%0A');
}

/** Escape a workflow-command property value (GitHub's `escapeProperty`). */
export function escapeProperty(s) {
	return escapeData(s).replace(/:/g, '%3A').replace(/,/g, '%2C');
}

/**
 * Build the annotations and summary for a run's flaky tests.
 *
 * @param {Array<{title: string, file: string, line: number, statuses: string[]}>} flaky
 *   One entry per flaky test: its title path (" › "-joined), absolute spec path,
 *   line, and each attempt's status in order (e.g. `['failed', 'passed']`).
 * @param {{workspace: string, failOnFlaky: boolean}} opts
 *   `workspace` is the repo root annotation paths are made relative to;
 *   `failOnFlaky` mirrors the config so the summary states the consequence truly.
 * @returns {{annotations: string[], summary: string}} both empty when nothing flaked.
 */
export function flakyReport(flaky, { workspace, failOnFlaky }) {
	if (flaky.length === 0) return { annotations: [], summary: '' };
	const annotations = flaky.map((t) => {
		const file = path.relative(workspace, t.file).split(path.sep).join('/');
		const attempts = t.statuses.join(' → ');
		return (
			`::error file=${escapeProperty(file)},line=${t.line},title=${escapeProperty('Flaky test')}::` +
			escapeData(`${t.title} passed only on retry (attempts: ${attempts}). Fix the race; do not raise retries or timeouts.`)
		);
	});
	const consequence = failOnFlaky
		? 'This fails the job (`failOnFlakyTests`): a pass that needed a retry is a race, not a pass.'
		: 'Retries absorbed these; nothing failed the run.';
	const rows = flaky.map((t) => {
		const file = path.relative(workspace, t.file).split(path.sep).join('/');
		const title = t.title.replace(/\\/g, '\\\\').replace(/\|/g, '\\|');
		return `| \`${file}:${t.line}\` | ${title} | ${t.statuses.join(' → ')} |`;
	});
	const summary = [
		`### Flaky Playwright tests: ${flaky.length}`,
		'',
		consequence,
		'',
		'| Spec | Test | Attempts |',
		'|---|---|---|',
		...rows,
		''
	].join('\n');
	return { annotations, summary };
}

/** The test's describe-block titles and its own, without the project / file
 *  prefix `titlePath()` carries (the annotation already names the file). */
function titleWithinFile(test) {
	const parts = [test.title];
	for (let s = test.parent; s && s.type === 'describe'; s = s.parent) parts.unshift(s.title);
	return parts.join(' › ');
}

/** Playwright reporter wrapping `flakyReport` (registered from the e2e config). */
export default class FlakyReporter {
	onBegin(config, suite) {
		this.config = config;
		this.suite = suite;
	}

	onEnd() {
		if (!this.suite) return;
		const flaky = this.suite
			.allTests()
			.filter((t) => t.outcome() === 'flaky')
			.map((t) => ({
				title: titleWithinFile(t),
				file: t.location.file,
				line: t.location.line,
				statuses: t.results.map((r) => r.status)
			}));
		const { annotations, summary } = flakyReport(flaky, {
			workspace: process.env.GITHUB_WORKSPACE || process.cwd(),
			failOnFlaky: Boolean(this.config?.failOnFlakyTests)
		});
		for (const line of annotations) console.log(line);
		if (summary && process.env.GITHUB_STEP_SUMMARY) {
			fs.appendFileSync(process.env.GITHUB_STEP_SUMMARY, summary + '\n');
		}
	}

	printsToStdio() {
		// The `list` / `github` reporters own stdout; the annotations above are a
		// few lines at the end, so this must not suppress them.
		return false;
	}
}
