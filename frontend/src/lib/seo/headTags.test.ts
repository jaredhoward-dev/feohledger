import { describe, expect, it } from 'vitest';
import { PAGE_SEO_ATTRIBUTE, withPageSeo } from '#lib/seo/headTags.ts';

const TEMPLATE = Object.values(
	import.meta.glob('/src/app.html', { query: '?raw', import: 'default', eager: true }),
)[0] as string;

const metas = (html: string, key: string) =>
	[...html.matchAll(new RegExp(`<meta (?:name|property)="${key}"`, 'g'))].length;

describe('the generic link-preview block in app.html', () => {
	it('wraps exactly the description, og:title and og:description', () => {
		const block = TEMPLATE.match(/<!-- seo:generic -->([\s\S]*?)<!-- \/seo:generic -->/)?.[1] ?? '';
		expect(metas(block, 'description')).toBe(1);
		expect(metas(block, 'og:title')).toBe(1);
		expect(metas(block, 'og:description')).toBe(1);
		expect(metas(block, 'og:image')).toBe(0);
	});

	it('stays in a page that brings no tags of its own (the SPA shell)', () => {
		expect(withPageSeo(TEMPLATE)).toBe(TEMPLATE);
	});

	it('is removed from a page that does, leaving one description and the shared image', () => {
		const page = TEMPLATE.replace(
			'%sveltekit.head%',
			`<meta name="description" content="Own" ${PAGE_SEO_ATTRIBUTE}="">`,
		);
		const out = withPageSeo(page);
		expect(metas(out, 'description')).toBe(1);
		expect(out).toContain('content="Own"');
		expect(metas(out, 'og:title')).toBe(0);
		expect(metas(out, 'og:image')).toBe(1);
		expect(out).not.toContain('seo:generic');
	});
});
