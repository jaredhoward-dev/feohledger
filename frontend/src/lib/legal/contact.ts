// The published contact addresses (re-exported by `operator.ts`, the legal
// pages' fact registry). A module of its own so `i18n/interpolate.ts` can
// fill `{supportEmail}` without pulling the rest of the operator facts into
// the app shell.

/**
 * Addresses the legal pages tell people to write to. Listing one here is a
 * commitment that it is monitored — creating each alias is an operator
 * checklist item tracked in `docs/followups.md`. A published `mailto:` that
 * bounces is worse than no address at all, because a data subject who writes to
 * it reasonably believes the request has been made and the Art 12(3) clock has
 * started.
 */
export const CONTACT = {
	/** Data-protection enquiries, DSARs, erasure requests. */
	privacy: 'privacy@feohledger.com',
	/** Vulnerability reports and security incidents. */
	security: 'security@feohledger.com',
	/** Contract, Terms and DPA execution. */
	legal: 'legal@feohledger.com',
	/** General product support. */
	support: 'support@feohledger.com',
	/**
	 * Enterprise/commercial enquiries. Published on the pricing page's
	 * Enterprise call-to-action, which previously pointed at
	 * `sales@feohledger.example` — the reserved `.example` TLD, so that
	 * button could never deliver a message to anyone.
	 */
	sales: 'sales@feohledger.com',
} as const;
