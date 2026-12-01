import type { PageLoad } from './$types';
import { guideFor } from '#lib/help/content.ts';
import { loadGuide } from '#lib/help/guideSections.ts';
import { loadDiagrams } from '#lib/components/help/diagrams/Diagram.svelte';

// A guide's sections and its drawings are lazy chunks (`guideSections.ts`,
// `Diagram.svelte`); SvelteKit awaits this before rendering, so the guide is
// whole, drawings included, on its first frame — as it was when every guide
// and drawing was bundled into the route.
export const load: PageLoad = async ({ params }) => {
	const meta = guideFor(params.id);
	if (!meta) return { guide: undefined };
	const guide = await loadGuide(meta);
	await loadDiagrams(
		guide.sections.flatMap((s) => s.blocks.flatMap((b) => (b.type === 'diagram' ? [b.id] : [])))
	);
	return { guide };
};
