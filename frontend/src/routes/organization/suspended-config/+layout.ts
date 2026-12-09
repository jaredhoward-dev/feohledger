import { ensureSlices } from "#lib/i18n/store.svelte.ts";

// The suspended-settings list's copy lives in the settings catalogue slice
// (`org.suspendedConfig.*`, decisions §703). SvelteKit awaits this first.
export const load = () => ensureSlices("settings");
