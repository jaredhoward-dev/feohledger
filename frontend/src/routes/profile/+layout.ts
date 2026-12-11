import { ensureSlices } from '#lib/i18n/store.svelte.ts';

// /profile renders the workspaces catalogue slice: the "Your workspaces" card,
// the per-workspace wording of its sessions panel, and the out-of-office
// scope note (#614 Phase 4). SvelteKit awaits this before rendering, so the
// page is in the reader's language on its first frame; `slices.test.ts` fails
// if a slice key is rendered from a route that does not load its slice.
export const load = () => ensureSlices('workspaces');
