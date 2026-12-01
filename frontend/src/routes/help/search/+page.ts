import type { PageLoad } from './$types';
import { GUIDES } from '#lib/help/content.ts';
import { loadGuides } from '#lib/help/guideSections.ts';

// Search reads every guide's prose, which is one lazy chunk per guide
// (`guideSections.ts`) so the other /help pages never carry it. SvelteKit
// awaits this before rendering, so the first frame already ranks every guide.
// It reads no URL state, so typing in the search box (`?q=`) does not re-run it.
export const load: PageLoad = async () => ({ guides: await loadGuides(GUIDES) });
