import { readFileSync } from 'node:fs';
import { beforeEach, describe, expect, it, vi } from 'vitest';

// `api.upload` refuses a file over the server's per-file cap before sending:
// the server's own 413 for an over-ceiling body carries no CORS headers, so
// the browser would report it as a network failure (decisions §658).
// `api.ts` bounces an ended session with SvelteKit's `goto` (decisions §783).
vi.mock('$app/navigation', () => ({ goto: vi.fn() }));
vi.mock('#lib/tenant.ts', () => ({
	getApiBase: () => 'http://api.test',
	getTenantSlug: () => 'acme'
}));
vi.mock('#lib/entity.ts', () => ({ getSelectedEntityId: () => null }));
vi.mock('#lib/i18n/store.svelte.ts', () => ({
	m: (key: string) => `[${key}]`,
	localeReady: () => Promise.resolve()
}));

const fetchMock = vi.fn();

beforeEach(() => {
	fetchMock.mockReset();
	vi.stubGlobal('fetch', fetchMock);
});

function fileOfSize(bytes: number): File {
	const f = new File(['x'], 'big.pdf', { type: 'application/pdf' });
	Object.defineProperty(f, 'size', { value: bytes });
	return f;
}

describe('api.upload size cap', () => {
	it('refuses a file over the cap without calling fetch', async () => {
		const { api, ApiError, MAX_UPLOAD_BYTES } = await import('#lib/api.ts');
		const err = await api.upload('/invoices/upload', fileOfSize(MAX_UPLOAD_BYTES + 1)).catch((e: unknown) => e);
		if (!(err instanceof ApiError)) throw new Error('expected an ApiError');
		expect(err.status).toBe(413);
		expect(err.code).toBe('file_too_large');
		expect(err.message).toBe('[common.upload.tooLarge]');
		expect(fetchMock).not.toHaveBeenCalled();
	});

	it('sends a file exactly at the cap', async () => {
		const { api, MAX_UPLOAD_BYTES } = await import('#lib/api.ts');
		fetchMock.mockResolvedValueOnce(
			new Response('{}', { status: 200, headers: { 'Content-Type': 'application/json' } })
		);
		await api.upload('/invoices/upload', fileOfSize(MAX_UPLOAD_BYTES));
		expect(fetchMock).toHaveBeenCalledTimes(1);
	});

	it('the supplier portal refuses the same file without calling fetch', async () => {
		const { ApiError, MAX_UPLOAD_BYTES } = await import('#lib/api.ts');
		const { portalApi } = await import('#lib/portalApi.ts');
		const err = await portalApi
			.upload('/portal/invoices/upload', fileOfSize(MAX_UPLOAD_BYTES + 1))
			.catch((e: unknown) => e);
		if (!(err instanceof ApiError)) throw new Error('expected an ApiError');
		expect(err.status).toBe(413);
		expect(err.code).toBe('file_too_large');
		expect(fetchMock).not.toHaveBeenCalled();
	});

	it('mirrors the backend per-file cap', async () => {
		const { MAX_UPLOAD_BYTES } = await import('#lib/api.ts');
		const storage = readFileSync(
			new URL('../../../../backend/app/services/storage.py', import.meta.url),
			'utf8'
		);
		const m = storage.match(/^MAX_FILE_SIZE = (\d+) \* (\d+) \* (\d+)/m);
		expect(m).not.toBeNull();
		expect(Number(m![1]) * Number(m![2]) * Number(m![3])).toBe(MAX_UPLOAD_BYTES);
	});
});
