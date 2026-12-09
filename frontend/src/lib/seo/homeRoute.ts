/**
 * The route the marketing home page is built from. Its URL is `/`, but `/` is
 * also a workspace's dashboard on every workspace host, and the two are one
 * build: on the platform apex `hooks.ts`'s `reroute` sends `/` here, and the
 * prerendered file is `home.html`, which the CloudFront router serves for the
 * apex's `/` (docs/decisions.md §711). Never linked; its canonical URL is `/`.
 *
 * A module of its own, imported by `hooks.ts`, so the reroute — which every
 * page of the app loads — carries this one string and not the page list.
 */
export const MARKETING_HOME_ROUTE = '/home';
