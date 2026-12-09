import { describe, expect, it } from 'vitest';
import {
	APEX_APP_ROUTES,
	SITE_PAGES,
	isApexAppRoute,
	prerenderedFile,
} from '#lib/seo/sitePages.ts';

// The CloudFront Function that decides, per request, "file the build emitted",
// "prerendered public page", "SPA route → /index.html" or "404"
// (infra/cloudfront/spa-router.js, docs/decisions.md §278, §711). It cannot ask
// S3 whether a file exists, so it names the files instead — and a list of
// files drifts. This runs the function's own source against what the build
// actually ships: every file under `static/` (copied verbatim to the build
// root), SvelteKit's `_app/` output, and the public page list the sitemap and
// the prerendered routes come from (`lib/seo/sitePages.ts`).
//
// Files come through `import.meta.glob`, not `node:fs` (see
// socialPreviewCard.test.ts for why).

const SOURCE = Object.values(
	import.meta.glob('../../../../infra/cloudfront/spa-router.js', {
		query: '?raw',
		import: 'default',
		eager: true,
	}),
)[0] as string;

const TERRAFORM = Object.values(
	import.meta.glob('../../../../infra/frontend.tf', {
		query: '?raw',
		import: 'default',
		eager: true,
	}),
)[0] as string;

type Header = { value: string };
type Request = {
	uri: string;
	querystring?: Record<string, unknown>;
	headers?: Record<string, Header>;
};
type Response = {
	statusCode: number;
	headers: Record<string, Header>;
	body: { encoding: string; data: string };
};
type Handler = (event: { request: Request }) => Request | Response;

const APEX = 'example.com';

// CloudFront calls the top-level `handler` by name; the file has no exports.
// Terraform substitutes the apex for the placeholder (frontend.tf); the raw
// source, unsubstituted, has no apex at all.
function load(source: string): Handler {
	return new Function(`${source}\nreturn handler;`)() as Handler;
}
const rawHandler = load(SOURCE);
const handler = load(SOURCE.replaceAll('__APEX_HOST__', APEX));

function request(uri: string, host?: string, forwardedHost?: string): Request {
	const headers: Record<string, Header> = {};
	if (host) headers.host = { value: host };
	if (forwardedHost) headers['x-forwarded-host'] = { value: forwardedHost };
	return { uri, querystring: {}, headers };
}

function isResponse(out: Request | Response): out is Response {
	return 'statusCode' in out;
}

/** The URI the origin is asked for, or the status of a response the function answered itself. */
function route(uri: string, host?: string, forwardedHost?: string, h: Handler = handler): string | number {
	const out = h({ request: request(uri, host, forwardedHost) });
	return isResponse(out) ? out.statusCode : out.uri;
}

// Keys are '/static/<path>'; the build serves each at '/<path>'.
const STATIC_FILES = Object.keys(import.meta.glob('/static/**/*')).map((k) =>
	k.replace(/^\/static/, ''),
);

/** A `var NAME = [...]` / `{...}` literal from the source, evaluated. */
function literal<T>(name: string): T {
	const match = SOURCE.match(new RegExp(`var ${name} = ([\\[{][\\s\\S]*?[\\]}]);`));
	expect(match, `${name} not found in spa-router.js`).not.toBeNull();
	return new Function(`return ${match![1]};`)() as T;
}

describe('spa-router (CloudFront viewer-request)', () => {
	it('has the static tree to check against', () => {
		expect(SOURCE).toContain('function handler');
		expect(STATIC_FILES).toContain('/favicon.svg');
	});

	it('is deployed with the apex substituted for its placeholder', () => {
		expect(SOURCE).toContain("var APEX_HOST = '__APEX_HOST__';");
		expect(TERRAFORM).toMatch(
			/code\s*=\s*replace\(file\("\$\{path\.module\}\/cloudfront\/spa-router\.js"\), "__APEX_HOST__", lower\(var\.domain_name\)\)/,
		);
	});

	describe('agrees with the public page list (lib/seo/sitePages.ts)', () => {
		it('serves every public page, and only those, from its prerendered file', () => {
			const pages = literal<Record<string, string>>('PAGES');
			expect(Object.keys(pages).sort()).toEqual([...SITE_PAGES].sort());
			for (const path of SITE_PAGES) expect(pages[path], path).toBe(prerenderedFile(path));
		});

		it('serves the same apex app routes', () => {
			expect(literal<string[]>('APEX_APP_ROUTES')).toEqual([...APEX_APP_ROUTES]);
		});

		it('names no page that collides with a passed-through prefix or root file', () => {
			for (const path of SITE_PAGES) {
				expect(path.startsWith('/_app/') || path.startsWith('/marketing/'), path).toBe(false);
				expect(STATIC_FILES, path).not.toContain(path);
			}
		});
	});

	describe('built files, on any host', () => {
		it('passes every file the build copies from static/ through untouched', () => {
			for (const host of [undefined, APEX, `acme.${APEX}`]) {
				const rewritten = STATIC_FILES.filter((f) => route(f, host) !== f);
				expect(
					rewritten,
					'these built files would be answered with index.html — add them to ROOT_FILES or FILE_PREFIXES in infra/cloudfront/spa-router.js',
				).toEqual([]);
			}
		});

		it('lists no root file that static/ no longer ships', () => {
			const roots = literal<string[]>('ROOT_FILES');
			expect(roots.length).toBeGreaterThan(0);
			const stale = roots.filter((r) => r !== '/index.html' && !STATIC_FILES.includes(r));
			expect(stale, 'ROOT_FILES entries with no file in frontend/static').toEqual([]);
		});

		it.each(['/_app/version.json', '/_app/immutable/entry/start.Bx1.js', '/_app/env.js', '/index.html'])(
			'passes SvelteKit output %s through',
			(uri) => {
				expect(route(uri, APEX)).toBe(uri);
				expect(route(uri, `acme.${APEX}`)).toBe(uri);
			},
		);

		it('leaves a missing asset under _app/ as a miss, so S3 can 404 it', () => {
			const missing = '/_app/immutable/chunks/deleted-in-this-release.js';
			expect(route(missing, APEX)).toBe(missing);
			expect(route(missing, `acme.${APEX}`)).toBe(missing);
		});
	});

	describe('the platform apex', () => {
		it.each([
			['/', '/home.html'],
			['/pricing', '/pricing.html'],
			['/pricing/', '/pricing.html'],
			['/bookkeeping-firms', '/bookkeeping-firms.html'],
			['/legal', '/legal.html'],
			['/legal/dpa', '/legal/dpa.html'],
		])('serves the public page %s from %s', (uri, file) => {
			expect(route(uri, APEX)).toBe(file);
			expect(route(uri, `${APEX.toUpperCase()}:443`)).toBe(file);
		});

		it.each([
			'/signup',
			'/signup/continue',
			'/verify',
			'/find-workspace',
			'/login',
			'/login/reset-password',
			'/erp/quickbooks/connect',
			'/erp/quickbooks/disconnected',
			'/download',
		])('serves the app route %s as the SPA', (uri) => {
			expect(isApexAppRoute(uri)).toBe(true);
			expect(route(uri, APEX)).toBe('/index.html');
		});

		it.each([
			'/invoices',
			'/no-such-page',
			'/wp-login.php',
			'/pricing.html',
			'/home',
			'/home.html',
			'/portal/login',
			'/signupx',
			'/loginx',
		])('answers %s with a real 404', (uri) => {
			const out = handler({ request: request(uri, APEX) });
			expect(isResponse(out)).toBe(true);
			const res = out as Response;
			expect(res.statusCode).toBe(404);
			expect(res.headers['content-type'].value).toMatch(/^text\/html/);
			expect(res.headers['strict-transport-security'].value).toContain('max-age=31536000');
			expect(res.body.data).toContain('Page not found');
			expect(res.body.data).toContain('<meta name="robots" content="noindex">');
		});

		it('passes its own robots.txt and sitemap.xml through to the build', () => {
			expect(route('/robots.txt', APEX)).toBe('/robots.txt');
			expect(route('/sitemap.xml', APEX)).toBe('/sitemap.xml');
		});

		it('does not touch the query string', () => {
			const qs = { next: { value: '/erp/quickbooks/connect' } };
			const out = handler({ request: { ...request('/find-workspace', APEX), querystring: qs } }) as Request;
			expect(out.querystring).toBe(qs);
		});
	});

	describe('every other host keeps the SPA for every route', () => {
		const hosts: [string, string | undefined, string | undefined][] = [
			['a workspace host', `acme.${APEX}`, undefined],
			['the distribution’s own name', 'd111111abcdef8.cloudfront.net', undefined],
			// The VM's Caddy proxies a vanity host with Host set to the apex and
			// the visitor's host in X-Forwarded-Host.
			['a vanity host, through Caddy', APEX, 'ap.customer.example'],
			['no Host header at all', undefined, undefined],
		];

		describe.each(hosts)('%s', (_label, host, forwarded) => {
			it.each([
				'/',
				'/login',
				'/invoices',
				'/pricing',
				'/legal/privacy',
				// A dot in a route segment is a route, not a file. The rule this
				// replaced ("no extension → index.html") 404s every one of these.
				'/invoices/INV-2026.001',
				'/vendors/acme.inc',
				'/portal/invite/jane.doe@example.com',
			])('rewrites %s to the SPA document', (uri) => {
				expect(route(uri, host, forwarded)).toBe('/index.html');
			});

			it('answers robots.txt with disallow-everything, and has no sitemap', () => {
				const out = handler({ request: request('/robots.txt', host, forwarded) }) as Response;
				expect(out.statusCode).toBe(200);
				expect(out.headers['content-type'].value).toMatch(/^text\/plain/);
				expect(out.body.data).toBe('User-agent: *\nDisallow: /\n');
				expect(route('/sitemap.xml', host, forwarded)).toBe(404);
			});

			it('does not touch the query string', () => {
				const qs = { filter: { value: 'open' } };
				const out = handler({ request: { ...request('/invoices', host, forwarded), querystring: qs } });
				expect((out as Request).querystring).toBe(qs);
			});
		});

		it('treats the apex with a forwarded apex host as the apex', () => {
			expect(route('/', APEX, APEX)).toBe('/home.html');
		});
	});

	it('left unsubstituted, makes no host the apex', () => {
		expect(route('/', '__APEX_HOST__'.replace(/_/g, 'x'), undefined, rawHandler)).toBe('/index.html');
		expect(route('/', APEX, undefined, rawHandler)).toBe('/index.html');
		expect(route('/no-such-page', APEX, undefined, rawHandler)).toBe('/index.html');
	});
});
