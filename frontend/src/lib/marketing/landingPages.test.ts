import { describe, expect, it } from 'vitest';
import { SLICE_LOADERS } from '#lib/i18n/catalogues.ts';
import { interpolate } from '#lib/i18n/interpolate.ts';
import { SUPPORTED_LOCALES, type Locale } from '#lib/i18n/locale.ts';
import { LANDING_ERP_NAMES_MESSAGE, LANDING_PAGES, landingKeys, type LandingPageCopy } from '#lib/marketing/landingPages.ts';
import { LANDING_PAGE_PATHS, SITE_PAGES, isApexAppRoute } from '#lib/seo/sitePages.ts';

// The landing pages' copy (#858), catalogued in all six locales (decisions
// §716). Each page is a list of claims about the product; what can be checked
// mechanically is checked here, in EVERY locale: a claim is one claim in every
// translation (docs/marketing-substantiation.md), so a figure or a drafting
// marker in the German copy is as much a failure as one in the English.

const CATALOGUES = Object.fromEntries(
	await Promise.all(
		SUPPORTED_LOCALES.map(async (loc) => [loc, (await SLICE_LOADERS.marketing[loc]()) as Record<string, string>]),
	),
) as Record<Locale, Record<string, string>>;

/** A key's text as the page renders it: the systems list filled in. */
function text(loc: Locale, key: string): string {
	const dict = CATALOGUES[loc];
	const raw = dict[key];
	expect(raw, `${loc}: no catalogue entry for ${key}`).toBeTypeOf('string');
	return interpolate(raw, { erps: dict[LANDING_ERP_NAMES_MESSAGE] }, loc);
}

const allText = (loc: Locale, page: LandingPageCopy): { key: string; text: string }[] =>
	landingKeys(page).map((key) => ({ key, text: text(loc, key) }));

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

	it('renders every key of the landing namespace, and only keys the catalogue holds', () => {
		// A key the pages stopped rendering would stay in six catalogues unseen.
		const rendered = new Set<string>([LANDING_ERP_NAMES_MESSAGE, ...LANDING_PAGES.flatMap(landingKeys)]);
		const catalogued = Object.keys(CATALOGUES.en).filter((k) => k.startsWith('marketing.landing.'));
		expect(catalogued.length).toBeGreaterThan(0);
		expect(catalogued.filter((k) => !rendered.has(k))).toEqual([]);
		for (const key of rendered) expect(CATALOGUES.en[key], key).toBeTypeOf('string');
	});

	for (const loc of SUPPORTED_LOCALES) {
		describe(loc, () => {
			it('carries no figures: no counts, prices, percentages or durations to substantiate', () => {
				// docs/marketing-substantiation.md: every number on a public page
				// needs a derivation. This copy has none to need, in any script.
				for (const page of LANDING_PAGES) {
					for (const { key, text: t } of allText(loc, page)) {
						// A product's own name is not a figure.
						const withoutNames = t.replaceAll('Dynamics 365', 'Dynamics');
						expect(withoutNames, `${key}: "${t}"`).not.toMatch(/[\d０-９]/);
					}
				}
			});

			it('carries no placeholder or drafting markers, and leaves no parameter unfilled', () => {
				// English keeps the case-blind match it always had. Elsewhere the
				// marker words are matched as written, because "todos" is the
				// Spanish and Portuguese for "all".
				const markers = loc === 'en' ? /TODO|TBD|XXX/i : /\b(?:TODO|TBD|XXX)\b/;
				for (const page of LANDING_PAGES) {
					for (const { key, text: t } of allText(loc, page)) {
						expect(t, `${key}: "${t}"`).not.toMatch(markers);
						expect(t, `${key}: "${t}"`).not.toMatch(/lorem/i);
						expect(t, `${key}: "${t}"`).not.toMatch(/\[[^\]]*\]|\{[^}]*\}/);
					}
				}
			});

			it('names the accounting systems wherever the English does', () => {
				for (const page of LANDING_PAGES) {
					for (const key of landingKeys(page)) {
						expect(CATALOGUES[loc][key].includes('{erps}'), key).toBe(CATALOGUES.en[key].includes('{erps}'));
					}
				}
				for (const name of ['QuickBooks Online', 'Xero', 'NetSuite', 'Microsoft Dynamics 365 Business Central', 'Sage Business Cloud Accounting', 'Sage Intacct', 'SYSPRO']) {
					expect(CATALOGUES[loc][LANDING_ERP_NAMES_MESSAGE], name).toContain(name);
				}
			});

			it('gives each page a unique title and heading, the title carrying the product name', () => {
				const titles = LANDING_PAGES.map((p) => text(loc, p.title));
				const headings = LANDING_PAGES.map((p) => text(loc, p.heading));
				expect(new Set(titles).size).toBe(LANDING_PAGES.length);
				expect(new Set(headings).size).toBe(LANDING_PAGES.length);
				for (const title of titles) expect(title).toMatch(/ \| FeohLedger$/);
			});
		});
	}

	it('gives each page a search-sized English title and description', () => {
		// English is what the prerendered HTML carries, so it is what a search
		// result shows (decisions §711); the other locales' titles replace it
		// only in a hydrated browser tab.
		for (const page of LANDING_PAGES) {
			expect(text('en', page.title).length, page.path).toBeLessThanOrEqual(75);
			expect(text('en', page.description).length, page.path).toBeGreaterThanOrEqual(80);
			expect(text('en', page.description).length, page.path).toBeLessThanOrEqual(200);
		}
	});

	it('keeps the English a crawler reads as the operator approved it', () => {
		// Pinned: these are the prerendered <title> and <h1> of each page, and
		// the e2e spec and the search listing both depend on them.
		expect(LANDING_PAGES.map((p) => [p.path, text('en', p.title), text('en', p.heading)])).toEqual([
			[
				'/bookkeeping-firms',
				'Accounts payable software for bookkeeping firms | FeohLedger',
				'Accounts payable software for bookkeeping firms',
			],
			[
				'/multi-client-accounts-payable',
				'Multi-client accounts payable for bookkeepers | FeohLedger',
				'Multi-client accounts payable, one client at a time',
			],
			[
				'/approve-bills-by-email',
				'Approve bills from email, then post to QuickBooks or Xero | FeohLedger',
				'Approve bills from email, then post them to QuickBooks or Xero',
			],
		]);
	});
});
