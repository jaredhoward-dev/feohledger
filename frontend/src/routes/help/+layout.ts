import { ensureSlices } from '#lib/i18n/store.svelte.ts';

// Every /help route renders the help-centre catalogue slice (decisions §261),
// and the guides name the settings screens' controls with `{ui:org.…}` /
// `{ui:admin.…}`, so they render the settings slice too (§300); two guides
// name the workspace switcher's and the profile's `{ui:workspaces.…}` labels,
// so the workspaces slice as well; and the vendor guides name the vendor
// screens' controls with `{ui:vendors.…}`, so the vendors slice (§893); and the
// payment guides name the /payments controls with `{ui:payments.…}`, so the
// payments slice (§959); and the expense guide names `{ui:expenses.…}`, so
// the expenses slice (§998).
// SvelteKit awaits this before rendering, so all six are in the reader's language on the first frame; `slices.test.ts`
// fails if a slice key is rendered from a route that does not load its slice.
export const load = () => ensureSlices('help', 'settings', 'workspaces', 'vendors', 'payments', 'expenses');
