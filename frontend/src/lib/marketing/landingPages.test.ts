import { describe, expect, it } from 'vitest';
import { LANDING_PAGES } from '#lib/marketing/landingPages.ts';
import { LANDING_PAGE_PATHS, SITE_PAGES, isApexAppRoute } from '#lib/seo/sitePages.ts';

// The landing pages' copy (DRAFT, #858). Each page is a list of claims about
// the product; what can be checked mechanically is checked here.

function allText(page: (typeof LANDING_PAGES)[number]): string[] {
	return [
		page.title,
		page.description,
		page.eyebrow,
		page.heading,
		page.lede,
		...page.sections.flatMap((s) => [s.heading, ...s.body, ...(s.points ?? [])]),
		...page.questions.flatMap((q) => [q.question, q.answer]),
		...page.related.map((r) => r.label),
	];
}

describe('landing page copy', () => {
	it('has exactly one page per landing route', () => {
		expect(LANDING_PAGES.map((p) => p.path).sort()).toEqual([...LANDING_PAGE_PATHS].sort());
	});

	it('links only to pages that exist', () => {
		for (const page of LANDING_PAGES) {
			for (const link of page.related) {
				expect(SITE_PAGES.includes(link.href) || isApexAppRoute(link.href), link.href).toBe(true);
				expect(link.href).not.toBe(page.path);
			}
		}
	});

	it('carries no figures: no counts, prices, percentages or durations to substantiate', () => {
		// docs/marketing-substantiation.md: every number on a public page needs
		// a derivation. This copy has none to need.
		for (const page of LANDING_PAGES) {
			for (const text of allText(page)) {
				// A product's own name is not a figure.
				const withoutNames = text.replaceAll('Dynamics 365', 'Dynamics');
				expect(withoutNames, `${page.path}: "${text}"`).not.toMatch(/\d/);
			}
		}
	});

	it('carries no placeholder or drafting markers', () => {
		for (const page of LANDING_PAGES) {
			for (const text of allText(page)) {
				expect(text, `${page.path}: "${text}"`).not.toMatch(/TODO|TBD|XXX|lorem|\[[^\]]*\]|\{[^}]*\}/i);
			}
		}
	});

	it('gives each page a search-sized title and description', () => {
		for (const page of LANDING_PAGES) {
			expect(page.title.length, page.path).toBeLessThanOrEqual(75);
			expect(page.description.length, page.path).toBeGreaterThanOrEqual(80);
			expect(page.description.length, page.path).toBeLessThanOrEqual(200);
		}
	});

	it('gives each page a unique title and heading', () => {
		expect(new Set(LANDING_PAGES.map((p) => p.title)).size).toBe(LANDING_PAGES.length);
		expect(new Set(LANDING_PAGES.map((p) => p.heading)).size).toBe(LANDING_PAGES.length);
	});
});
