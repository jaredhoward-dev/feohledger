import { untrack } from 'svelte';
import { replaceState } from '$app/navigation';
import { page } from '$app/state';

/**
 * Replace the address bar's URL with `next` (path + query + hash), keeping the
 * page state — used to drop one-shot query parameters such as an OAuth
 * callback's return, so a reload or a copied link does not repeat the message.
 *
 * SvelteKit's `replaceState` throws until its router has started, which on a
 * first load is after the components mount; a task queued now runs after that
 * start (it awaits only a microtask), so the one retry lands.
 */
export function replaceUrlSoon(next: string, retry = true): void {
	try {
		replaceState(next, untrack(() => page.state));
	} catch {
		if (retry) setTimeout(() => replaceUrlSoon(next, false), 0);
	}
}
