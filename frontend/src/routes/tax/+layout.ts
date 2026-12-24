import { ensureSlices } from '#lib/i18n/store.svelte.ts';

// /tax renders the tax catalogue slice (`SLICE_PREFIXES.tax`, decisions §300).
// SvelteKit awaits this before rendering, so the copy is in the reader's
// language on the first frame; `slices.test.ts` fails if a slice key is
// rendered from a route that does not load its slice.
export const load = () => ensureSlices('tax');
