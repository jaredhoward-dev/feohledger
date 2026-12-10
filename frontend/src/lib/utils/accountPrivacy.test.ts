import { describe, expect, it } from 'vitest';
import { erasureBlockers } from './accountPrivacy.ts';

const onPlatform = (hostname: string) => hostname.endsWith('.example.com');

describe('erasureBlockers', () => {
	it('reads each kind, with a sign-in link only where the way out is to sign in', () => {
		expect(
			erasureBlockers(
				{
					blockers: [
						{
							kind: 'workspace_member',
							name: 'Acme Corp',
							slug: 'acme',
							is_owner: false,
							sign_in_url: 'https://acme.example.com/login'
						},
						{ kind: 'workspace_owner', name: 'Globex', slug: 'globex' },
						{ kind: 'last_admin', name: 'Initech', slug: 'initech' }
					]
				},
				onPlatform
			)
		).toEqual([
			{
				kind: 'workspace_member',
				name: 'Acme Corp',
				slug: 'acme',
				sign_in_url: 'https://acme.example.com/login?resume=1'
			},
			{ kind: 'workspace_owner', name: 'Globex', slug: 'globex', sign_in_url: null },
			{ kind: 'last_admin', name: 'Initech', slug: 'initech', sign_in_url: null }
		]);
	});

	it('never links off the platform or to a non-http(s) URL', () => {
		const [a, b] = erasureBlockers(
			{
				blockers: [
					{ kind: 'workspace_member', name: 'A', slug: 'a', sign_in_url: 'javascript:alert(1)' },
					{ kind: 'workspace_member', name: 'B', slug: 'b', sign_in_url: 'https://b.evil.example/login' }
				]
			},
			onPlatform
		);
		expect(a.sign_in_url).toBeNull();
		expect(b.sign_in_url).toBeNull();
	});

	it('drops what it does not recognise, repeats, and over-long names', () => {
		const rows = erasureBlockers({
			blockers: [
				{ kind: 'something_new', name: 'X', slug: 'x' },
				{ kind: 'last_admin', name: '  ', slug: 'y' },
				null,
				{ kind: 'last_admin', name: 'n'.repeat(300), slug: 'z' },
				{ kind: 'last_admin', name: 'again', slug: 'z' }
			]
		});
		expect(rows).toHaveLength(1);
		expect(rows[0].name).toHaveLength(80);
	});

	it('is empty when the refusal lists nothing (the state changed mid-request)', () => {
		expect(erasureBlockers({ blockers: [] })).toEqual([]);
		expect(erasureBlockers({})).toEqual([]);
	});
});
