import { describe, expect, it, vi } from 'vitest';
import {
	ANDROID_RELEASE_MANIFEST_URL,
	fetchAndroidRelease,
	isDownloadPage,
	parseAndroidRelease
} from './androidRelease';

const SHA = 'a'.repeat(64);
const GOOD = {
	schema: 1,
	version: '1.0.1',
	version_code: 2,
	tag: 'mobile-v1.0.1',
	published_at: '2026-12-07T12:00:00Z',
	apk_url:
		'https://github.com/jaredhoward-dev/feohledger/releases/download/mobile-v1.0.1/feohledger-1.0.1.apk',
	sha256: SHA,
	size_bytes: 31457280
};

describe('parseAndroidRelease', () => {
	it('reads a schema-1 manifest', () => {
		expect(parseAndroidRelease(GOOD)).toEqual({
			version: '1.0.1',
			versionCode: 2,
			apkUrl: GOOD.apk_url,
			sha256: SHA,
			publishedAt: '2026-12-07T12:00:00Z'
		});
	});

	it.each([
		['not an object', 'nope'],
		['null', null],
		['another schema', { ...GOOD, schema: 2 }],
		['a version that is not X.Y.Z', { ...GOOD, version: '1.0' }],
		['a missing version code', { ...GOOD, version_code: undefined }],
		['a fractional version code', { ...GOOD, version_code: 2.5 }],
		['a zero version code', { ...GOOD, version_code: 0 }],
		['an http link', { ...GOOD, apk_url: GOOD.apk_url.replace('https:', 'http:') }],
		[
			'a link to another repo',
			{ ...GOOD, apk_url: 'https://github.com/someone/else/releases/download/v1/app.apk' }
		],
		[
			'a link that climbs out of the release downloads',
			{
				...GOOD,
				apk_url:
					'https://github.com/jaredhoward-dev/feohledger/releases/download/../../../evil/app.apk'
			}
		],
		['a link that is not an APK', { ...GOOD, apk_url: GOOD.apk_url.replace('.apk', '.zip') }],
		['a short checksum', { ...GOOD, sha256: 'abc' }],
		['an upper-case checksum', { ...GOOD, sha256: 'A'.repeat(64) }]
	])('refuses %s', (_label, raw) => {
		expect(parseAndroidRelease(raw)).toBeNull();
	});
});

describe('fetchAndroidRelease', () => {
	function respond(status: number, body: unknown) {
		return vi.fn(async () =>
			new Response(typeof body === 'string' ? body : JSON.stringify(body), { status })
		);
	}

	it('is a plain GET of the manifest: no credentials, no referrer, no query string', async () => {
		const fetcher = respond(200, GOOD);
		const read = await fetchAndroidRelease(fetcher as unknown as typeof fetch);
		expect(read).toEqual({ kind: 'ready', release: expect.objectContaining({ version: '1.0.1' }) });
		expect(fetcher).toHaveBeenCalledTimes(1);
		const [url, init] = fetcher.mock.calls[0] as unknown as [string, RequestInit];
		expect(url).toBe(ANDROID_RELEASE_MANIFEST_URL);
		expect(new URL(url).search).toBe('');
		expect(init).toEqual({ credentials: 'omit', referrerPolicy: 'no-referrer', cache: 'no-cache' });
		expect(init.headers).toBeUndefined();
	});

	it('says nothing is published yet on a 404', async () => {
		expect(await fetchAndroidRelease(respond(404, 'Not Found') as unknown as typeof fetch)).toEqual({
			kind: 'none'
		});
	});

	it('says nothing is published for a manifest it refuses', async () => {
		const read = await fetchAndroidRelease(
			respond(200, { ...GOOD, sha256: 'x' }) as unknown as typeof fetch
		);
		expect(read).toEqual({ kind: 'none' });
	});

	it('reports a failed read as an error, for Retry', async () => {
		const offline = vi.fn(async () => {
			throw new TypeError('Failed to fetch');
		});
		expect(await fetchAndroidRelease(offline as unknown as typeof fetch)).toEqual({ kind: 'error' });
		expect(await fetchAndroidRelease(respond(503, '') as unknown as typeof fetch)).toEqual({
			kind: 'error'
		});
	});
});

describe('isDownloadPage', () => {
	it('matches the page with or without a trailing slash, and nothing else', () => {
		expect(isDownloadPage('/download')).toBe(true);
		expect(isDownloadPage('/download/')).toBe(true);
		expect(isDownloadPage('/downloads')).toBe(false);
		expect(isDownloadPage('/download/x')).toBe(false);
		expect(isDownloadPage('/')).toBe(false);
	});
});
