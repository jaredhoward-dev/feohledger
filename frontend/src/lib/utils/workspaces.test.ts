import { describe, expect, it } from 'vitest';
import { wantsResume } from './postLoginRedirect.ts';
import {
	MAX_NAME_LENGTH,
	MAX_WORKSPACES,
	entryUrl,
	httpUrl,
	parseMemberships,
	pickerWorkspaces,
	workspaceHost
} from './workspaces.ts';

/** A stand-in for `tenant.ts::isPlatformWorkspaceHost` on `example.com`. */
const onPlatform = (hostname: string) => /^[a-z0-9-]+\.example\.com$/.test(hostname);

// What the browser makes of the two workspace lists the server sends
// (`GET /api/auth/memberships`, a `wrong_workspace` refusal's
// `params.workspaces`; #614 Phase 4). Everything here ends up as a link or a
// label, so the tests are about what may become an `href`.

describe('httpUrl', () => {
	it('keeps an absolute http(s) URL', () => {
		expect(httpUrl('https://acme.example.com/login')).toBe('https://acme.example.com/login');
		expect(httpUrl('http://acme.localhost:7777/login')).toBe('http://acme.localhost:7777/login');
	});

	it('refuses everything that is not one', () => {
		for (const raw of [
			'javascript:alert(1)',
			'data:text/html,<script>1</script>',
			'/login',
			'acme.example.com/login',
			// Credentials in a URL: it reads as one host and goes to another.
			'https://acme.example.com@evil.example/login',
			'https://user:pw@acme.example.com/login',
			'',
			null,
			undefined,
			42,
			{ href: 'https://acme.example.com' }
		]) {
			expect(httpUrl(raw)).toBeNull();
		}
	});
});

describe('entryUrl', () => {
	it('asks a /login page to resume, keeping the rest of its query', () => {
		expect(entryUrl('https://acme.example.com/login')).toBe(
			'https://acme.example.com/login?resume=1'
		);
		expect(entryUrl('https://acme.example.com/login?email=a%40b.example')).toBe(
			'https://acme.example.com/login?email=a%40b.example&resume=1'
		);
	});

	it('marks exactly /login, the one path the layout forwards from', () => {
		// A marker on a path that is never forwarded would hold that page's
		// form back for nothing.
		expect(entryUrl('https://acme.example.com/login/')).toBe('https://acme.example.com/login/');
		expect(entryUrl('https://acme.example.com/Login')).toBe('https://acme.example.com/Login');
	});

	it('drops a link to a host the caller does not allow', () => {
		expect(entryUrl('https://acme.example.com/login', onPlatform)).toBe(
			'https://acme.example.com/login?resume=1'
		);
		for (const url of [
			'https://evil.example/login',
			'https://acme.example.com.evil.example/login',
			'https://example.com/login',
			'https://ap.customer-domain.example/login'
		]) {
			expect(entryUrl(url, onPlatform)).toBeNull();
		}
	});

	it('links any other page as the server gave it', () => {
		expect(entryUrl('https://acme.example.com/')).toBe('https://acme.example.com/');
		expect(entryUrl('https://acme.example.com/login/mfa')).toBe(
			'https://acme.example.com/login/mfa'
		);
	});

	it('is null for anything that is not an http(s) URL', () => {
		expect(entryUrl('javascript:alert(1)')).toBeNull();
		expect(entryUrl(null)).toBeNull();
	});
});

describe('wantsResume', () => {
	it('reads only resume=1', () => {
		expect(wantsResume('?resume=1')).toBe(true);
		expect(wantsResume('?next=%2Fvendors&resume=1')).toBe(true);
		expect(wantsResume(new URLSearchParams('resume=1'))).toBe(true);
		for (const search of ['', '?resume=0', '?resume=true', '?resume', '?next=%2F%3Fresume%3D1']) {
			expect(wantsResume(search)).toBe(false);
		}
	});
});

const ACME = {
	name: 'Acme Corp',
	slug: 'acme',
	sign_in_url: 'https://acme.example.com/login',
	current: true,
	is_owner: true,
	role_names: ['admin', 'cfo']
};
const GLOBEX = {
	name: 'Globex',
	slug: 'globex',
	sign_in_url: 'https://globex.example.com/login',
	current: false,
	is_owner: false,
	role_names: []
};

describe('parseMemberships', () => {
	it('reads the listing, the current workspace first, links ready to follow', () => {
		expect(parseMemberships([GLOBEX, ACME])).toEqual([
			{ ...ACME, sign_in_url: 'https://acme.example.com/login?resume=1' },
			{ ...GLOBEX, sign_in_url: 'https://globex.example.com/login?resume=1' }
		]);
	});

	it('shows a workspace with no sign-in page without a link', () => {
		expect(parseMemberships([{ ...GLOBEX, sign_in_url: null }])[0].sign_in_url).toBeNull();
	});

	it('never turns a non-http(s) URL into a link', () => {
		const [row] = parseMemberships([{ ...GLOBEX, sign_in_url: 'javascript:alert(document.domain)' }]);
		expect(row.name).toBe('Globex');
		expect(row.sign_in_url).toBeNull();
	});

	it('keeps roles for the current workspace only, whatever a response claims', () => {
		const rows = parseMemberships([ACME, { ...GLOBEX, role_names: ['admin'] }]);
		expect(rows[0].role_names).toEqual(['admin', 'cfo']);
		expect(rows[1].role_names).toEqual([]);
	});

	it('marks at most one workspace current', () => {
		const rows = parseMemberships([ACME, { ...GLOBEX, current: true, role_names: ['admin'] }]);
		expect(rows.map((r) => r.current)).toEqual([true, false]);
		expect(rows[1].role_names).toEqual([]);
	});

	it('drops rows it cannot name and answers that are not a list', () => {
		expect(parseMemberships([{ ...GLOBEX, name: '  ' }, null, 'acme', { slug: 'x' }])).toEqual([]);
		for (const raw of [null, undefined, {}, 'acme', { items: [ACME] }]) {
			expect(parseMemberships(raw)).toEqual([]);
		}
	});

	it('keeps a link only on a workspace host when told which those are', () => {
		const rows = parseMemberships(
			[ACME, { ...GLOBEX, sign_in_url: 'https://globex.evil.example/login' }],
			onPlatform
		);
		expect(rows[0].sign_in_url).toBe('https://acme.example.com/login?resume=1');
		// Still listed, by name; just not somewhere to go.
		expect(rows[1].name).toBe('Globex');
		expect(rows[1].sign_in_url).toBeNull();
	});

	it('lists a workspace once, and cuts a name no real workspace has', () => {
		const rows = parseMemberships([ACME, GLOBEX, { ...GLOBEX, name: 'Globex again' }]);
		expect(rows.map((r) => r.name)).toEqual(['Acme Corp', 'Globex']);
		const [long] = parseMemberships([{ ...GLOBEX, name: 'x'.repeat(500) }]);
		expect(long.name).toHaveLength(MAX_NAME_LENGTH);
		expect(long.name.endsWith('…')).toBe(true);
	});

	it('cuts a list longer than the server ever sends', () => {
		const many = Array.from({ length: MAX_WORKSPACES + 10 }, (_, i) => ({
			...GLOBEX,
			slug: `w${i}`,
			name: `Workspace ${i}`
		}));
		expect(parseMemberships(many)).toHaveLength(MAX_WORKSPACES);
	});
});

describe('pickerWorkspaces', () => {
	it('reads the workspaces a wrong-workspace refusal names', () => {
		expect(
			pickerWorkspaces({
				sign_in_url: null,
				workspaces: [
					{ name: 'Acme Corp', sign_in_url: 'https://acme.example.com/login?email=a%40b.example' },
					{ name: 'Globex', sign_in_url: 'https://globex.example.com/login' }
				]
			})
		).toEqual([
			{
				name: 'Acme Corp',
				sign_in_url: 'https://acme.example.com/login?email=a%40b.example&resume=1'
			},
			{ name: 'Globex', sign_in_url: 'https://globex.example.com/login?resume=1' }
		]);
	});

	it('is empty when the refusal names none', () => {
		expect(pickerWorkspaces({ sign_in_url: null, workspaces: [] })).toEqual([]);
		expect(pickerWorkspaces({})).toEqual([]);
		expect(pickerWorkspaces({ workspaces: 'acme' })).toEqual([]);
	});

	it('drops a link off the platform, and a repeated one', () => {
		expect(
			pickerWorkspaces(
				{
					workspaces: [
						{ name: 'Globex', sign_in_url: 'https://globex.example.com/login' },
						{ name: 'Globex (copy)', sign_in_url: 'https://globex.example.com/login' },
						{ name: 'Acme Corp', sign_in_url: 'https://acme.evil.example/login' }
					]
				},
				onPlatform
			)
		).toEqual([{ name: 'Globex', sign_in_url: 'https://globex.example.com/login?resume=1' }]);
	});

	it('drops a workspace with no usable link or no name', () => {
		expect(
			pickerWorkspaces({
				workspaces: [
					{ name: 'No link', sign_in_url: null },
					{ name: 'Script', sign_in_url: 'javascript:alert(1)' },
					{ name: '', sign_in_url: 'https://x.example.com/login' },
					{ name: 'Globex', sign_in_url: 'https://globex.example.com/login' }
				]
			})
		).toEqual([{ name: 'Globex', sign_in_url: 'https://globex.example.com/login?resume=1' }]);
	});
});

describe('a picker name', () => {
	it('drops control, direction and separator characters a stored name may carry', () => {
		// A trailing U+202E would reverse the "(host)" printed after the name.
		expect(
			pickerWorkspaces({
				workspaces: [
					{ name: 'Acme\u202e', sign_in_url: 'https://acme.example.com/login' },
					{ name: 'Glo\u200bbex\r\nCo\u2028Ltd', sign_in_url: 'https://globex.example.com/login' },
					{ name: '\u202e\u200b', sign_in_url: 'https://x.example.com/login' }
				]
			}).map((w) => w.name)
		).toEqual(['Acme', 'Glo bex Co Ltd']);
	});
});

describe('workspaceHost', () => {
	it('is the address a picker prints beside a typed name', () => {
		expect(workspaceHost('https://acme.example.com/login?resume=1')).toBe('acme.example.com');
		expect(workspaceHost('http://acme.localhost:7777/login')).toBe('acme.localhost:7777');
	});

	it('is empty for anything that is not an http(s) URL', () => {
		expect(workspaceHost('javascript:alert(1)')).toBe('');
		expect(workspaceHost('not a url')).toBe('');
	});
});
