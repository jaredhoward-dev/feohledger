import { ensureSlices } from '#lib/i18n/store.svelte.ts';

// The vendor screens and their dialogs render the vendors catalogue slice
// (decisions §300, §893). SvelteKit awaits this before rendering, so the copy
// is in the reader's language on the first frame; `slices.test.ts` fails if a
// slice key is rendered from a route that does not load its slice.
export const load = () => ensureSlices('vendors');
