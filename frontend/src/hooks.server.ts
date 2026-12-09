/**
 * Server hooks. There is no server at runtime — the build is static files on
 * S3 + CloudFront (docs/decisions.md §10, §278) — so this runs only where
 * SvelteKit renders: while `pnpm build` prerenders the public pages and writes
 * the SPA fallback, and under `vite dev` / `vite preview`.
 *
 * Its one job: a prerendered page that brought its own description and Open
 * Graph tags drops `app.html`'s generic ones (`lib/seo/headTags.ts`, §711).
 */
import type { Handle } from '@sveltejs/kit/hooks';
import { withPageSeo } from '#lib/seo/headTags.ts';

export const handle: Handle = ({ event, resolve }) =>
	resolve(event, { transformPageChunk: ({ html }) => withPageSeo(html) });
