/**
 * The Android app offered as a download on the website (decisions §707, §708).
 *
 * The signed APK is a GitHub Release asset on this public repo; which version
 * is current is ONE static manifest the release workflow publishes
 * (`mobile/scripts/publish_android_manifest.sh`). The browser never reads it
 * from GitHub: our API does, validates it and serves it at
 * `GET /api/public/mobile/android-latest` (decisions §708), so loading the
 * /download page sends nothing to GitHub. The website build of the app reads
 * the same endpoint for its "new version" prompt, so the page and the prompt
 * cannot disagree.
 *
 * Only following the download link, a click the visitor makes, reaches
 * GitHub; the page says so beside the link.
 *
 * Pure — no `$app/*`, no store — so the node vitest config reaches it.
 */

/** The `/download` page: public on every host, signed in or not. */
export const DOWNLOAD_PATH = '/download';

/** Our API's copy of the release manifest (see above). */
export const ANDROID_RELEASE_API_PATH = '/api/public/mobile/android-latest';

/** The endpoint's full URL on the API origin `apiBase` (`getApiBase()`). */
export function androidReleaseUrl(apiBase: string): string {
	return `${apiBase.replace(/\/+$/, '')}${ANDROID_RELEASE_API_PATH}`;
}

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
 * somewhere else. The API already validates it the same way; this is the
 * second check, so the page never trusts one hop.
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
 * Read the manifest from our API (`androidReleaseUrl(getApiBase())`). A plain
 * GET with no credentials, referrer or query string: the endpoint is public
 * and needs none.
 */
export async function fetchAndroidRelease(
	url: string,
	fetcher: typeof fetch = fetch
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
	// No release has been published yet (the API's 404
	// `android_release_not_published`). A 503 means the API could not read
	// GitHub and holds no good copy: an error, for Retry.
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
