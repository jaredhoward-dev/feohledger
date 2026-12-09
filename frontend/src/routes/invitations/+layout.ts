import { ensureSlices } from '#lib/i18n/store.svelte.ts';

// The invitation screen's copy lives in the settings catalogue slice
// (`org.invitation.*`, decisions §703), kept out of the main catalogue's
// chunk budget. SvelteKit awaits this before rendering.
export const load = () => ensureSlices('settings');
