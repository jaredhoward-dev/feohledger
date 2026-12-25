/**
 * Tenant provider credentials (`/organization` → ERP, Payments, Virtual cards, Commerce,
 * AI extraction's bring-your-own key, Provider keys),
 * over `GET /api/organization/credentials` and
 * `PUT /api/organization/credentials/{block}`
 * (`backend/app/api/organization_credentials.py`).
 *
 * The secrets are **write-only**: they are stored encrypted server-side and no
 * endpoint returns them, so the status type carries the NAMES of the stored
 * paths and never a value. A save sends only what the admin typed; a blank
 * field keeps what is stored, and removing one is an explicit `clear`. Mirror
 * of `services/provider_credentials.SECRET_FIELDS` — keep the two in step.
 */

export type CredentialBlock =
	| 'erp'
	| 'payments'
	| 'cards'
	| 'commerce'
	| 'extraction'
	| 'sanctions'
	| 'enrichment'
	| 'financing'
	| 'fx'
	| 'qms'
	| 'peppol'
	| 'punchout';

/**
 * Which secret paths are stored, per block. Names only. The single-key adapter
 * blocks (`sanctions` … `punchout`, decisions §659) share one panel,
 * `components/organization/AdapterKeysPanel.svelte`.
 */
export interface ProviderCredentialStatus {
	erp: string[];
	payments: string[];
	cards: string[];
	commerce: string[];
	extraction: string[];
	sanctions?: string[];
	enrichment?: string[];
	financing?: string[];
	fx?: string[];
	qms?: string[];
	peppol?: string[];
	punchout?: string[];
	/** Blocks suspended until the owner or an independent admin confirms them (§703). */
	paused_blocks?: string[];
	/** Provider an adapter block uses when settings name none, where it is live. */
	default_providers?: Record<string, string>;
}

/** One block of `GET /api/organization/adapter-providers` (decisions §936). */
export interface AdapterProviderView {
	/** The workspace's own choice; null when its settings name none. */
	provider: string | null;
	/** The provider in force, and what decided it. */
	in_force: string;
	source: 'workspace' | 'deployment' | 'built_in';
	/** Every name the block can take, `mock` included. */
	available: string[];
	fields: Record<string, string | null>;
}

export interface AdapterProviders {
	blocks: Partial<Record<CredentialBlock, AdapterProviderView>>;
}

export interface ProviderCredentialUpdate {
	set?: Record<string, string>;
	clear?: string[];
}

/** One secret field on the form: what the admin typed, and the remove toggle. */
export interface SecretFieldInput {
	value: string;
	clear: boolean;
}

/**
 * Build the PUT body from the form's secret fields, or `null` when the save
 * changes no secret (so no request is made). Blank values are left out —
 * "leave blank to keep" — and a typed value wins over a stale remove toggle.
 */
export function credentialUpdate(
	fields: Record<string, SecretFieldInput>
): ProviderCredentialUpdate | null {
	const set: Record<string, string> = {};
	const clear: string[] = [];
	for (const [path, { value, clear: remove }] of Object.entries(fields)) {
		const typed = value.trim();
		if (typed) set[path] = typed;
		else if (remove) clear.push(path);
	}
	if (Object.keys(set).length === 0 && clear.length === 0) return null;
	return {
		...(Object.keys(set).length ? { set } : {}),
		...(clear.length ? { clear } : {})
	};
}
