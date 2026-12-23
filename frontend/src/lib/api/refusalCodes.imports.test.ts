/**
 * A page that only BRANCHES on a refusal code imports it from
 * `refusalCodes.ts`, never from the registry `codedRefusals.ts`.
 *
 * The registry is a lazy chunk the app shell loads at startup
 * (`refusalRegistry.svelte.ts`); a route that imports it statically for a
 * string constant (or for `codedRefusalText`, which the shell-loaded reader
 * also exports) carries all of it again in its own chunk. That is how
 * `/organization` grew by about 20 KB gzipped in one round and took the gated
 * web bundle over its budget (`.github/workflows/web-bundle-budget.yml`).
 */
import { readFileSync, readdirSync, statSync } from 'node:fs';
import { join, relative } from 'node:path';
import { describe, expect, it } from 'vitest';
import * as refusalCodes from './refusalCodes.ts';

const SRC = new URL('../../', import.meta.url).pathname;
const REGISTRY_IMPORT =
	/import\s*\{([^}]*)\}\s*from\s*['"](?:#lib|\$lib)\/api\/codedRefusals(?:\.ts)?['"]/g;

function sources(dir: string): string[] {
	const out: string[] = [];
	for (const name of readdirSync(dir)) {
		const full = join(dir, name);
		if (statSync(full).isDirectory()) out.push(...sources(full));
		else if (/\.(svelte|ts)$/.test(name) && !/\.test\.ts$/.test(name)) out.push(full);
	}
	return out;
}

describe('refusal codes are imported without the registry', () => {
	it('no source imports a refusalCodes.ts constant from codedRefusals.ts', () => {
		const constants = new Set(Object.keys(refusalCodes));
		expect(constants.has('WORKSPACE_NAME_INVALID')).toBe(true);
		const offenders: string[] = [];
		for (const file of sources(SRC)) {
			const text = readFileSync(file, 'utf8');
			for (const match of text.matchAll(REGISTRY_IMPORT)) {
				const names = match[1]
					.split(',')
					.map((n) => n.trim().replace(/^type\s+/, '').split(/\s+as\s+/)[0])
					.filter(Boolean);
				for (const name of names) {
					if (constants.has(name)) offenders.push(`${relative(SRC, file)}: ${name}`);
				}
			}
		}
		expect(offenders, 'import these from #lib/api/refusalCodes.ts instead').toEqual([]);
	});

	it('only the known pages bundle the registry statically', () => {
		// Each of these uses a registry FUNCTION beyond the shell-loaded reader
		// (`refusalRegistry.svelte.ts`), or pairs its rows with that reader's
		// result by position: signup's `refusalField`, the privacy page's
		// `openRecordParts`. Move one to the reader, or to a small module,
		// before adding a page here: the gated budget counts the heaviest route.
		const allowed = new Set([
			'routes/admin/privacy/+page.svelte',
			'routes/signup/+page.svelte'
		]);
		const importers = sources(SRC)
			.filter((file) => [...readFileSync(file, 'utf8').matchAll(REGISTRY_IMPORT)].length > 0)
			.map((file) => relative(SRC, file))
			.filter((file) => !file.startsWith('lib/api/'));
		expect(importers.filter((file) => !allowed.has(file))).toEqual([]);
	});
});
