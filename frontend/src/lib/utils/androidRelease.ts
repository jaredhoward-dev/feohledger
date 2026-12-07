/**
 * The Android app offered as a download on the website (decisions §707).
 *
 * The signed APK is a GitHub Release asset on this public repo; which version
 * is current is ONE static file the release workflow publishes
 * (`mobile/scripts/publish_android_manifest.sh`): `android/latest.json` on the
 * `mobile-releases` branch, served by GitHub with `Access-Control-Allow-Origin: *`.
 * The /download page reads it from the visitor's browser, and the website
 * build of the app reads the same file for its "new version" prompt, so the
 * page and the prompt cannot disagree.
 *
 * Reading it sends the visitor's IP address and browser user agent to GitHub,
 * as following the download link does anyway; nothing else (no cookie, no
 * referrer, no query string). The page says so beside the link.
 *
 * Pure — no `$app/*`, no store — so the node vitest config reaches it.
 */

/** The `/download` page: public on every host, signed in or not. */
export const DOWNLOAD_PATH = '/download';

/** This repo's release-manifest file (see above). */
export const ANDROID_RELEASE_MANIFEST_URL =
	'https://raw.githubusercontent.com/jaredhoward-dev/feohledger/mobile-releases/android/latest.json';

/** Where every published APK lives: this repo's release downloads. */
export const ANDROID_RELEASE_DOWNLOAD_PREFIX =
	'https://github.com/jaredhoward-dev/feohledger/releases/download/';

/** One published website APK, as the manifest (schema 1) describes it. */
export interface AndroidRelease {
	version: string;
	versionCode: number;
	apkUrl: string;
	sha256: string;
	publishedAt: string | null;
}

/** `true` when `path` is the download page (a trailing slash still counts). */
export function isDownloadPage(path: string): boolean {
	return (path.length > 1 ? path.replace(/\/+$/, '') : path) === DOWNLOAD_PATH;
}

/**
 * The manifest as an {@link AndroidRelease}, or `null` when it is not one this
 * page can stand behind. A link the page offers points only at this repo's
 * own release downloads, over https, with a well-formed SHA-256 beside it: a
 * tampered or malformed manifest shows "not available", never a link to
 * somewhere else.
 */
export function parseAndroidRelease(raw: unknown): AndroidRelease | null {
	if (!raw || typeof raw !== 'object') return null;
	const m = raw as Record<string, unknown>;
	if (m.schema !== 1) return null;
	const { version, version_code: versionCode, apk_url: apkUrl, sha256 } = m;
	if (typeof version !== 'string' || !/^\d+\.\d+\.\d+$/.test(version)) return null;
	if (typeof versionCode !== 'number' || !Number.isInteger(versionCode) || versionCode < 1) {
		return null;
	}
	if (typeof apkUrl !== 'string' || !apkUrl.startsWith(ANDROID_RELEASE_DOWNLOAD_PREFIX)) return null;
	let parsed: URL;
	try {
		parsed = new URL(apkUrl);
	} catch {
		return null;
	}
	// `startsWith` alone would accept `…/download/../../elsewhere`.
	if (parsed.href !== apkUrl || !parsed.pathname.endsWith('.apk')) return null;
	if (typeof sha256 !== 'string' || !/^[0-9a-f]{64}$/.test(sha256)) return null;
	const publishedAt = typeof m.published_at === 'string' ? m.published_at : null;
	return { version, versionCode, apkUrl, sha256, publishedAt };
}

/** What a read of the manifest found. */
export type AndroidReleaseRead =
	| { kind: 'ready'; release: AndroidRelease }
	| { kind: 'none' } // nothing published yet, or a manifest this page refuses
	| { kind: 'error' }; // the read itself failed: say so and offer Retry

/**
 * Read the manifest. A plain GET: no credentials, no referrer, no query
 * string, so GitHub learns nothing but what any request carries.
 */
export async function fetchAndroidRelease(
	fetcher: typeof fetch = fetch,
	url: string = ANDROID_RELEASE_MANIFEST_URL
): Promise<AndroidReleaseRead> {
	let res: Response;
	try {
		res = await fetcher(url, {
			credentials: 'omit',
			referrerPolicy: 'no-referrer',
			cache: 'no-cache'
		});
	} catch {
		return { kind: 'error' };
	}
	// No release has been published yet: the branch or file does not exist.
	if (res.status === 404) return { kind: 'none' };
	if (!res.ok) return { kind: 'error' };
	let body: unknown;
	try {
		body = await res.json();
	} catch {
		return { kind: 'none' };
	}
	const release = parseAndroidRelease(body);
	return release ? { kind: 'ready', release } : { kind: 'none' };
}
