import { ensureSlices } from '#lib/i18n/store.svelte.ts';

// The Android download page renders the marketing catalogue slice, like the
// other public pages (decisions §300, §707). SvelteKit awaits this before
// rendering, so the page is in the reader's language on its first frame.
export const load = () => ensureSlices('marketing');
