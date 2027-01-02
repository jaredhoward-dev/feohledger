<script lang="ts">
	import { tick, type Component } from 'svelte';
	import { WORKSPACE_NAME_INVALID } from '#lib/api/refusalCodes.ts';
	import HelpTip from '#lib/components/help/HelpTip.svelte';
	import { page } from '$app/state';
	import { api, ApiError } from '#lib/api.ts';
	import { toast } from '#lib/components/ui/Toast.svelte';
	import PageHeader from '#lib/components/ui/PageHeader.svelte';
	import SecretReveal from '#lib/components/ui/SecretReveal.svelte';
	import { CREDENTIAL_BLOCK_UNOPENABLE } from '#lib/api/refusalCodes.ts';
	import {
		getProviderCredentials,
		updateProviderCredentials
	} from '#lib/api/providerCredentials.ts';
	import {
		credentialUpdate,
		type CredentialBlock,
		type ProviderCredentialStatus
	} from '#lib/types/providerCredentials.ts';
	import type { ProviderDraft } from '#lib/components/organization/adapterKeys.ts';
	import SettingsRail from '#lib/components/ui/SettingsRail.svelte';
	import { normalizeCurrencyCode, currencyCodeProblem } from '#lib/utils/currencyCode.ts';
	import { m } from '#lib/i18n/store.svelte.ts';
	import LoadingState from '#lib/components/ui/LoadingState.svelte';
	import { auth } from '#lib/stores/auth.svelte.ts';
	import { orgCurrency } from '#lib/stores/orgSettings.svelte.ts';
	import type { MessageKey } from '#lib/i18n/messages.ts';
	import {
		getChatNotifications,
		revokeChatWebhook,
		rotateChatWebhook,
		updateChatNotifications
	} from '#lib/api/chatNotifications.ts';
	import { getEmailIntake, rotateEmailIntakeToken } from '#lib/api/emailIntake.ts';
	import type { ChatNotificationStatus } from '#lib/types/chatNotifications.ts';
	import { getSsoSettings, updateSsoSettings } from '#lib/api/ssoSettings.ts';
	import { isStepUpCancelled } from '#lib/utils/sensitiveStepUp.ts';
	import { ssoRefusalText } from '#lib/api/ssoRefusal.ts';
	import type { SsoSettingsStatus } from '#lib/types/ssoSettings.ts';
	import { formatList } from '#lib/utils/list.ts';
	import LoadError from '#lib/components/ui/LoadError.svelte';
	import { errorMessage } from '#lib/utils/apiError.ts';
	import { setupStepDone, setupStepHref, type SetupStepId } from '#lib/utils/onboarding.ts';
	import type { OnboardingResponse } from '#lib/types/analytics.ts';
	import LineTotalCheckPanel from '#lib/components/organization/LineTotalCheckPanel.svelte';
	import AgentAutonomyPanel from '#lib/components/organization/AgentAutonomyPanel.svelte';
	import CompanyProfilePanel from '#lib/components/organization/CompanyProfilePanel.svelte';
	import EmailIntakePanel from '#lib/components/organization/EmailIntakePanel.svelte';
	import ChatNotificationsPanel from '#lib/components/organization/ChatNotificationsPanel.svelte';
	import PaymentsPanel from '#lib/components/organization/PaymentsPanel.svelte';
	import ExtractionPanel from '#lib/components/organization/ExtractionPanel.svelte';
	import CardsPanel from '#lib/components/organization/CardsPanel.svelte';
	import SecurityPanel from '#lib/components/organization/SecurityPanel.svelte';
	import {
		deviceSessionForm,
		deviceSessionPatch,
		type DeviceSessionForm,
		type SecuritySettings
	} from '#lib/types/deviceSessions.ts';
	import PlanPanel from '#lib/components/organization/PlanPanel.svelte';
	import DataSyncPanel from '#lib/components/organization/DataSyncPanel.svelte';
	import GettingStartedPanel from '#lib/components/organization/GettingStartedPanel.svelte';
	import InvoiceDefaultsPanel from '#lib/components/organization/InvoiceDefaultsPanel.svelte';
	import {
		cardAutoProvider,
		companyRefusalField,
		extractionProviderLabel,
		type BrandingFields,
		type CardsFields,
		type ChatFields,
		type CompanyContactField,
		type CompanyFields,
		type ExtractionFields,
		type NachaFields,
		type PaymentsFields,
		type AiProcessing,
		type ResidencyAlignment,
		type SsoFields,
		type FraudRules,
		type InvoiceDefaultsFields
	} from '#lib/components/organization/panelState.ts';
	import { withoutOwnedFraudKeys } from '#lib/types/orgControls.ts';
	// Types only: the module itself rides the Fraud Detection panel's lazy
	// chunk (`drift` below), so it costs this route's budget nothing.
	import type {
		BillingDriftThresholdErrors,
		BillingDriftThresholdKey,
		BillingDriftThresholds,
		BillingDriftThresholdSpecs
	} from '#lib/components/organization/billingDriftThresholds.ts';
	import type { StoredErpConfig } from '#lib/types/erpConnection.ts';
	import {
		FEATURE_ERP_INTEGRATIONS,
		FEATURE_ERP_MERGE
	} from '#lib/types/planFeatures.ts';
	import {
		NACHA_FIELD_LABEL_KEYS,
		nachaForSave,
		nachaProblems
	} from '#lib/types/paymentExecution.ts';

	interface CompanyProfile {
		address: string;
		phone: string;
		website: string;
		tax_id: string;
		logo_url: string;
		vat_registration_number?: string;
		companies_house_number?: string;
		// Structured address + contact email (decisions §817); absent on a
		// profile saved before them.
		city?: string;
		postal_code?: string;
		country_code?: string;
		email?: string;
	}

	interface InvoiceDefaults {
		currency: string;
		payment_terms: string;
		number_prefix: string;
		default_gl_account: string;
		default_cost_center: string;
	}

	interface OrgSettings {
		company: CompanyProfile;
		invoice_defaults: InvoiceDefaults;
		erp?: StoredErpConfig;
		fraud_rules?: Partial<FraudRules>;
		security?: SecuritySettings;
	}

	interface OrgResponse {
		id: string;
		name: string;
		slug: string;
		plan: string;
		settings: OrgSettings;
		created_at: string;
		// The server's own resolved reporting currency (all four rungs of
		// `currency_conversion.resolve_reporting_currency`, admin or not). This
		// page doesn't render it directly — it reloads the `orgCurrency` store
		// after a save instead (see `orgCurrency.reset()` below) — but the field
		// is always present, so the type stays honest with the wire shape.
		resolved_reporting_currency: string;
	}

	let org = $state<OrgResponse | null>(null);
	// Set when `GET /api/organization` fails, so the page says so and offers a
	// retry. `org` is only ever set on success, so without this the template's
	// fallback branch read "Loading…" forever after a failed load (#635).
	let orgLoadFailed = $state(false);
	// Editable fields
	// Each panel's fields are one object, owned here and bound into the panel
	// component, so an unsaved edit survives a panel switch (`panelState.ts`).
	let company = $state<CompanyFields>({
		name: '',
		address: '',
		phone: '',
		website: '',
		taxId: '',
		vatNumber: '',
		companiesHouseNumber: '',
		city: '',
		postalCode: '',
		countryCode: '',
		email: ''
	});
	let invoiceDefaults = $state<InvoiceDefaultsFields>({
		currency: 'USD',
		currencyTouched: false,
		paymentTerms: 'Net 30',
		numberPrefix: 'INV-',
		defaultGl: '',
		defaultCostCenter: ''
	});
	// Provider credentials are write-only (`/api/organization/credentials`). Each
	// secret input on the payments, cards and extraction panels (the ERP panel keeps its own,
	// `ErpConnectionPanel`) starts EMPTY and holds
	// only what the admin types — a blank one keeps the stored value. `creds`
	// lists which paths the server holds (names only); `secretClear` is each
	// field's "remove" toggle, keyed `block.path`.
	let creds = $state<ProviderCredentialStatus | null>(null);
	// Every key a `SecretField` binds is present from the start: Svelte 5 refuses
	// `bind:` of `undefined` to a prop that declares a fallback.
	let secretClear = $state<Record<string, boolean>>({
		'payments.api_key': false,
		'payments.webhook_secret': false,
		'cards.api_key': false,
		'cards.client_secret': false,
		'cards.webhook_signing_secret': false,
		'extraction.api_key': false,
		'extraction.aws_secret_access_key': false
	});
	const isStored = (block: CredentialBlock, path: string): boolean =>
		creds?.[block]?.includes(path) ?? false;

	async function loadCredentials() {
		try {
			creds = await getProviderCredentials();
		} catch {
			// Non-fatal: the fields then say nothing is stored, and a blank field
			// still keeps whatever is — the server decides, not this flag.
		}
	}

	/**
	 * Save one block's typed secrets / remove toggles, after its configuration
	 * PATCH. No request when nothing secret changed; throws (for the caller's
	 * toast) when the server refuses, leaving the typed values in place.
	 */
	async function saveSecrets(block: CredentialBlock, typed: Record<string, string>): Promise<void> {
		const body = credentialUpdate(
			Object.fromEntries(
				Object.entries(typed).map(([path, value]) => [
					path,
					{ value, clear: secretClear[`${block}.${path}`] ?? false }
				])
			)
		);
		if (!body) return;
		creds = await updateProviderCredentials(block, body);
		// Another admin's save keeps a paused block paused (§703).
		if (creds.paused_blocks?.includes(block)) toast(m('org.paused.savedStillPaused'), 'warning');
		for (const path of Object.keys(typed)) secretClear[`${block}.${path}`] = false;
	}
	// A block whose stored value can no longer be opened: every save of it
	// answers 503 `credential_block_unopenable` (the server must open it to
	// merge), so its panel offers clearing it instead (`CredentialResetPrompt`,
	// decisions §464). Set from the refusal's own `params.block` — a PATCH that
	// drops a rail's keys names the block it could not open.
	let unopenable = $state<Partial<Record<CredentialBlock, boolean>>>({});
	function noteUnopenable(err: unknown): void {
		if (!(err instanceof ApiError) || err.code !== CREDENTIAL_BLOCK_UNOPENABLE) return;
		const block = err.params.block;
		if (block === 'payments' || block === 'cards' || block === 'extraction') {
			unopenable[block] = true;
		}
	}
	function onCredentialsCleared(block: CredentialBlock, status: ProviderCredentialStatus): void {
		creds = status;
		unopenable[block] = false;
		for (const key of Object.keys(secretClear)) {
			if (key.startsWith(`${block}.`)) secretClear[key] = false;
		}
	}
	// Extraction
	let extractionFields = $state<ExtractionFields>({
		programType: 'platform',
		provider: 'claude_vision',
		apiKey: '',
		awsKeyId: '',
		awsSecret: '',
		awsRegion: 'us-east-1',
		ollamaUrl: 'http://localhost:11434',
		ollamaModel: 'llama3.2-vision:11b',
		keyInvalid: false
	});
	let savingExtraction = $state(false);
	// The provider the stored key belongs to — as loaded, then as last saved
	// (`null`: the block names none). A save that changes it drops the sealed
	// key server-side (`extraction_secrets_to_drop`, decisions §444), so the
	// key field reads "stored" only while the dropdown still shows this one.
	let extractionSavedProvider = $state<string | null>(null);
	const extractionProviderChanged = $derived(extractionFields.provider !== extractionSavedProvider);
	const extractionKeyStored = (path: string): boolean =>
		!extractionProviderChanged && isStored('extraction', path);
	// A key is stored for the saved provider, and this save would drop it.
	const extractionSwitchDropsKey = $derived(
		extractionProviderChanged &&
			(isStored('extraction', 'api_key') || isStored('extraction', 'aws_secret_access_key'))
	);
	/** The secret path a provider needs, or `null` (Ollama runs keyless). */
	const extractionSecretPath = (provider: string): 'api_key' | 'aws_secret_access_key' | null =>
		provider === 'aws_textract'
			? 'aws_secret_access_key'
			: provider === 'claude_vision' || provider === 'openai_vision'
				? 'api_key'
				: null;
	let testingExtraction = $state(false);
	let extractionTestResult = $state<{ success: boolean; message: string } | null>(null);

	async function testExtraction() {
		testingExtraction = true;
		extractionTestResult = null;
		try {
			extractionTestResult = await api.post<{ success: boolean; message: string }>('/api/organization/test-extraction', {
				provider: extractionFields.programType === 'platform' ? 'claude_vision' : extractionFields.provider,
				api_key: extractionFields.apiKey,
				aws_access_key_id: extractionFields.awsKeyId,
				aws_secret_access_key: extractionFields.awsSecret,
				aws_region: extractionFields.awsRegion,
				base_url: extractionFields.ollamaUrl,
				model: extractionFields.ollamaModel,
			});
		} catch (err) {
			extractionTestResult = { success: false, message: errorMessage(err, m('org.toast.testFailed')) };
		} finally {
			testingExtraction = false;
		}
	}

	// Cards
	let cardsFields = $state<CardsFields>({
		enabled: false,
		programType: 'platform',
		provider: '',
		region: 'US',
		apiKey: '',
		clientId: '',
		clientSecret: '',
		webhookSigningSecret: '',
		customerHashId: '',
		walletHashId: '',
		expiryDays: 30,
		sandbox: true
	});
	let savingCards = $state(false);
	// ── Read-only mode for non-admins ───────────────────────────────────
	// Every mutating endpoint behind this page is `require_roles(ROLE_ADMIN)`
	// — the server is and stays the authority. What was missing was any
	// client-side acknowledgement of that: a clerk navigating straight here got
	// a fully editable form across ~10 panels whose every Save 403s, which
	// reads as a broken product rather than a permission boundary.
	//
	// `auth.user` starts null while `GET /api/auth/me` is in flight, and
	// `isAdmin` is false until it lands — so gate on the user having RESOLVED,
	// otherwise the banner flashes on every admin's page load and the form is
	// briefly disabled under them.
	const userLoaded = $derived(auth.user !== null);
	const readOnly = $derived(userLoaded && !auth.isAdmin);
	// Plan gates (decisions §253/§258). The server refuses each with a 402
	// (`plan_feature_required`) whatever this page shows; these only swap a
	// control that would be refused for the upgrade prompt. What a save would
	// turn OFF is never gated, so a downgraded tenant can still switch SSO or
	// "require SSO" off.
	const erpEntitled = $derived(auth.hasFeature(FEATURE_ERP_INTEGRATIONS));
	const erpMergeEntitled = $derived(auth.hasFeature(FEATURE_ERP_MERGE));

	// ── Section navigation ────────────────────────────────────────────────
	// Fifteen panels' worth of unrelated concerns — company identity, DNS, chat
	// webhooks, an AI model choice, ACH rails, fraud thresholds, the billing
	// plan — share this route because they share `PATCH /api/organization`.
	// Stacked on one scroll that made the page a book with no contents page: ten
	// of the fifteen were reachable only by scrolling and reading. So one panel
	// shows at a time, picked from `ui/SettingsRail.svelte` and addressed by
	// `?section=`, the same URL-backed shape `/admin?tab=` already uses (and
	// which `lib/nav.ts` already deep-links into).
	//
	// Field state stays here, at page level, deliberately: only the MARKUP is
	// conditional, so an unsaved edit in one panel survives a trip to another
	// and is still there — with its Save button — on the way back.
	//
	// A slug is part of the URL contract: it lands in bookmarks, in the
	// Getting-started links below, and in the docs. Renaming one breaks those.
	type SectionGroup = {
		/** Omitted for the lead-in panel, which stands outside the grouping. */
		labelKey?: MessageKey;
		items: { slug: string; labelKey: MessageKey }[];
	};

	const SECTION_GROUPS: SectionGroup[] = [
		{ items: [{ slug: 'getting-started', labelKey: 'org.gettingStarted.title' }] },
		{
			labelKey: 'org.rail.group.company',
			items: [
				{ slug: 'company', labelKey: 'org.section.company' },
				{ slug: 'defaults', labelKey: 'org.section.defaults' },
				{ slug: 'branding', labelKey: 'org.section.branding' },
				{ slug: 'custom-domains', labelKey: 'org.section.customDomains' }
			]
		},
		{
			labelKey: 'org.rail.group.integrations',
			items: [
				{ slug: 'erp', labelKey: 'org.section.erp' },
				{ slug: 'commerce', labelKey: 'org.section.commerce' },
				{ slug: 'extraction', labelKey: 'org.section.extraction' },
				{ slug: 'email-intake', labelKey: 'org.section.emailIntake' },
				{ slug: 'chat', labelKey: 'org.section.chat' },
				{ slug: 'data-sync', labelKey: 'org.section.dataSync' },
				{ slug: 'provider-keys', labelKey: 'org.section.adapterKeys' }
			]
		},
		{
			labelKey: 'org.rail.group.money',
			items: [
				// The rail's own short label: the panel heading is "Payments (ACH /
				// Wire / RTP)", which does not sit in a 200px column.
				{ slug: 'payments', labelKey: 'org.rail.payments' },
				{ slug: 'cards', labelKey: 'org.section.cards' },
				// Its own audited writer (decisions §512).
				{ slug: 'match-rules', labelKey: 'org.section.matchRules' },
				// Its own audited writer (decisions §919).
				{ slug: 'close-materiality', labelKey: 'org.section.closeMateriality' }
			]
		},
		{
			labelKey: 'org.rail.group.compliance',
			items: [
				{ slug: 'security', labelKey: 'org.section.security' },
				{ slug: 'sso', labelKey: 'orgSso.title' },
				{ slug: 'scim', labelKey: 'org.section.scim' },
				{ slug: 'fraud', labelKey: 'org.section.fraud' },
				// Their own audited writers (decisions §502).
				{ slug: 'line-total-check', labelKey: 'org.section.lineTotal' },
				{ slug: 'exception-agents', labelKey: 'org.section.agentAutonomy' },
				{ slug: 'residency', labelKey: 'org.section.dataResidency' },
				// Its own audited writer (decisions §950).
				{ slug: 'privacy-contact', labelKey: 'org.section.privacyContact' }
			]
		},
		{
			labelKey: 'org.rail.group.account',
			items: [
				{ slug: 'plan', labelKey: 'org.section.plan' },
				// Turning partner access on for this workspace: an admin, with a
				// second factor (decisions §679).
				{ slug: 'partner-access', labelKey: 'org.partnerAccess.heading' },
				// Consenting to be adopted by a partner / reseller: any admin, no
				// partner capability needed (decisions §574).
				{ slug: 'partner-link', labelKey: 'org.partnerLink.heading' },
				// Deleting an unused workspace, which frees its addresses
				// (decisions §306). Last: the one irreversible panel.
				{ slug: 'close', labelKey: 'org.section.close' }
			]
		}
	];

	const SECTION_SLUGS = new Set(SECTION_GROUPS.flatMap((g) => g.items.map((i) => i.slug)));
	const DEFAULT_SECTION = 'getting-started';

	// The five anchors the page was navigated by before it had panels. They live
	// in the Getting-started card, and outside this repo in whatever bookmarks
	// and links people already hold, so they have to keep working.
	const LEGACY_HASH_SECTIONS: Record<string, string> = {
		'org-company': 'company',
		'org-defaults': 'defaults',
		'org-branding': 'branding',
		'org-email-intake': 'email-intake',
		'org-payments': 'payments'
	};

	// An unknown slug falls back rather than rendering an empty page — the same
	// treatment `/admin` gives a stale `?tab=`.
	//
	// A legacy anchor is resolved HERE, by derivation, rather than by rewriting
	// the URL to `?section=` in an effect. Rewriting was the first version and is
	// the wrong shape for this: `replaceState` throws if it runs before the
	// SvelteKit router has initialised, and an effect on first hydration is
	// exactly that window — so the tidier URL came at the cost of a failure mode
	// on the one path whose whole job is to still work for a link someone saved
	// a year ago. Deriving it cannot fail, needs no import, and the stale `#hash`
	// clears itself on the first rail click (`SettingsRail`'s hrefs are
	// query-only). Precedence is query-before-hash so an explicit `?section=`
	// always wins over an anchor that happens to be along for the ride.
	const section = $derived.by(() => {
		const slug = page.url.searchParams.get('section');
		if (slug && SECTION_SLUGS.has(slug)) return slug;
		return LEGACY_HASH_SECTIONS[page.url.hash.replace(/^#/, '')] ?? DEFAULT_SECTION;
	});

	const railGroups = $derived(
		SECTION_GROUPS.map((g) => ({
			label: g.labelKey ? m(g.labelKey) : undefined,
			items: g.items.map((i) => ({ slug: i.slug, label: m(i.labelKey) }))
		}))
	);

	// The page's EAGER read. `GET /api/organization` alone fills the company,
	// defaults, ERP, cards, security, fraud-override, payments and extraction
	// forms plus the plan card, and the whole template is gated on it, so it has
	// no panel to be lazy about.
	//
	// Every other read belongs to exactly one panel and now waits for it — seven
	// requests on arrival became two, and an admin who came to change the ACH
	// cut-off no longer pays for a DNS lookup, a residency read and a chat-webhook
	// probe on the way. Each is `once()`-guarded so returning to a panel does not
	// refetch, and the three admin-only ones keep their own role gate: a doomed
	// request is not a way to find out what your role is.
	$effect(() => {
		loadOrg();
		// `payments.cfo_approval_above` is a bare number denominated in the org's
		// reporting currency (`payment_controls.cfo_approval_decision`), so the
		// field names that currency instead of hardcoding a dollar sign.
		orgCurrency.ensureLoaded();
	});

	/**
	 * Panel-scoped loads, fired the first time their panel is shown.
	 *
	 * `requestedPanels` is keyed by panel rather than by a per-loader boolean so the
	 * set is visible in one place; a loader that also needs `auth` keeps its own
	 * effect below, because folding those in would make every panel's read
	 * re-run the moment `/me` resolves.
	 */
	const requestedPanels = new Set<string>();

	/**
	 * Getting started — the settings a new workspace configures first, each
	 * ticked from the same server-side facts as the dashboard's setup checklist
	 * (`GET /api/dashboard/onboarding`, `docs/decisions.md` §315). Read again
	 * each time the panel is shown, so a step saved on another panel is ticked
	 * on the way back. Admin-only: a non-admin, or a read that fails, gets the
	 * same links with no done state at all — an unknown is never drawn as
	 * unfinished.
	 */
	let onboarding = $state<OnboardingResponse | null>(null);
	const GETTING_STARTED: { id: SetupStepId; labelKey: MessageKey }[] = [
		{ id: 'company', labelKey: 'org.gettingStarted.company' },
		{ id: 'defaults', labelKey: 'org.gettingStarted.defaults' },
		{ id: 'users', labelKey: 'org.gettingStarted.users' },
		{ id: 'security', labelKey: 'org.gettingStarted.security' },
		{ id: 'erp', labelKey: 'org.gettingStarted.erp' },
		{ id: 'vendors', labelKey: 'org.gettingStarted.vendors' },
		// Invoice approval thresholds (auto-approve, CFO above, maximum) live on
		// the workflow's approval step, not on this page; the Payments panel's
		// only threshold is the CFO sign-off for a payment RUN, which is its own
		// step (#635).
		{ id: 'workflow', labelKey: 'org.gettingStarted.approvals' },
		{ id: 'payments', labelKey: 'org.gettingStarted.paymentRunSignoff' },
		{ id: 'email_intake', labelKey: 'org.gettingStarted.emailIntake' },
		{ id: 'branding', labelKey: 'org.gettingStarted.branding' }
	];
	const gettingStartedSteps = $derived(
		GETTING_STARTED.map(({ id, labelKey }) => ({
			id,
			label: m(labelKey),
			href: setupStepHref(id, '/organization'),
			done: setupStepDone(id, onboarding)
		}))
	);
	$effect(() => {
		if (section !== 'getting-started' || !userLoaded || !auth.isAdmin) return;
		api.get<OnboardingResponse>('/api/dashboard/onboarding').then(
			(res) => (onboarding = res),
			() => (onboarding = null)
		);
	});

	// The dashboard's setup card, hidden or shown for the workspace from here
	// (decisions §672). The switch draws the server's answer, so a failed save
	// leaves it where the server says it is.
	let savingDashboardGuide = $state(false);
	async function setDashboardGuideShown(shown: boolean) {
		if (!onboarding) return;
		savingDashboardGuide = true;
		try {
			const res = await api.put<{ hidden: boolean }>('/api/dashboard/setup-guide', {
				hidden: !shown
			});
			onboarding = { ...onboarding, setup_guide_hidden: res.hidden };
		} catch (err) {
			toast(errorMessage(err, m('org.toast.saveFailed')), 'error');
		} finally {
			savingDashboardGuide = false;
		}
	}

	function once(slug: string, load: () => void) {
		if (section !== slug || requestedPanels.has(slug)) return;
		requestedPanels.add(slug);
		load();
	}

	$effect(() => {
		// `/api/public-config` (public) and
		// `/api/organization/branding/custom-domains` + `/data-residency` (both
		// `get_current_user`) answer a clerk with real tenant data, so these three
		// need no role gate — only their panel.
		once('branding', loadPlatformTenantUrl);
		once('custom-domains', loadCustomDomains);
		once('residency', loadResidency);
	});

	async function loadOrg() {
		orgLoadFailed = false;
		try {
			const data = await api.get<OrgResponse>('/api/organization');
			org = data;
			company = {
				name: data.name,
				address: data.settings.company.address,
				phone: data.settings.company.phone,
				website: data.settings.company.website,
				taxId: data.settings.company.tax_id,
				vatNumber: data.settings.company.vat_registration_number ?? '',
				companiesHouseNumber: data.settings.company.companies_house_number ?? '',
				city: data.settings.company.city ?? '',
				postalCode: data.settings.company.postal_code ?? '',
				countryCode: data.settings.company.country_code ?? '',
				email: data.settings.company.email ?? ''
			};
			invoiceDefaults = {
				currency: data.settings.invoice_defaults.currency,
				currencyTouched: true,
				paymentTerms: data.settings.invoice_defaults.payment_terms,
				numberPrefix: data.settings.invoice_defaults.number_prefix,
				defaultGl: data.settings.invoice_defaults.default_gl_account,
				defaultCostCenter: data.settings.invoice_defaults.default_cost_center
			};
			// Cards
			const cards = (data.settings as unknown as Record<string, unknown>).cards as Record<string, unknown> | undefined;
			if (cards) {
				cardsFields.enabled = (cards.enabled as boolean) ?? false;
				cardsFields.programType = (cards.program_type as string) || 'platform';
				cardsFields.provider = (cards.provider as string) || '';
				cardsFields.region = (cards.region as string) || 'US';
				cardsFields.clientId = (cards.client_id as string) || '';
				cardsFields.customerHashId = (cards.customer_hash_id as string) || '';
				cardsFields.walletHashId = (cards.wallet_hash_id as string) || '';
				cardsFields.expiryDays = (cards.default_expiry_days as number) || 30;
				// A stored block with no `sandbox` key runs LIVE: the card adapters
				// read `config.get("sandbox", False)`. Showing it as testing made the
				// next save silently move the block to sandbox (and, since §464,
				// drop its keys). A block never configured keeps the declared
				// default above.
				cardsFields.sandbox = typeof cards.sandbox === 'boolean' ? cards.sandbox : false;
			}
			// Security (MFA enforcement)
			const mfaCfg = (data.settings as unknown as Record<string, unknown>).mfa as
				| Record<string, unknown>
				| undefined;
			mfaRequired = (mfaCfg?.required as boolean) ?? false;
			// The phone's device session (decisions §818).
			deviceSessions = deviceSessionForm(data.settings.security);

			// Fraud rules — this read carries only the org's OVERRIDES. The
			// canonical defaults they layer onto come from an admin-only endpoint
			// fetched in its own role-gated effect, so the two halves can land in
			// either order and whichever arrives second composes the form.
			fraudOverrides =
				((data.settings as unknown as Record<string, unknown>).fraud_rules as
					| Partial<FraudRules>
					| undefined) ?? {};
			composeFraud();
			// Payments
			const pmt = (data.settings as unknown as Record<string, unknown>).payments as
				| Record<string, unknown>
				| undefined;
			if (pmt) {
				loadPaymentsExtras(pmt);
				paymentsFields.provider = (pmt.provider as string) || 'mock';
				paymentsProgramType = (pmt.program_type as string) || 'byok';
				paymentsFields.orgId = (pmt.org_id as string) || '';
				paymentsFields.originatingAccount = (pmt.originating_account_id as string) || '';
				paymentsFields.sandbox = (pmt.sandbox as boolean) ?? true;
				paymentsFields.cfoThreshold = (pmt.cfo_approval_above as number | null) ?? null;
			}
			// Extraction
			const extraction = (data.settings as unknown as Record<string, unknown>).extraction as Record<string, unknown> | undefined;
			if (extraction) {
				extractionFields.programType = (extraction.program_type as string) || 'platform';
				extractionFields.provider = (extraction.provider as string) || 'claude_vision';
				extractionSavedProvider =
					typeof extraction.provider === 'string' && extraction.provider.trim()
						? extraction.provider.trim()
						: null;
				// The BYOK key / AWS secret are sealed and never read back: their
				// fields start empty ("leave blank to keep"), like every SecretField.
				extractionFields.awsKeyId = (extraction.aws_access_key_id as string) || '';
				extractionFields.awsRegion = (extraction.aws_region as string) || 'us-east-1';
				extractionFields.ollamaUrl = (extraction.base_url as string) || 'http://localhost:11434';
				extractionFields.ollamaModel = (extraction.model as string) || 'llama3.2-vision:11b';
			}
			// Branding (white-label)
			const brandCfg = (data.settings as unknown as Record<string, unknown>).brand as
				| Record<string, unknown>
				| undefined;
			if (brandCfg) {
				branding.productName = (brandCfg.product_name as string) || '';
				branding.logoUrl = (brandCfg.logo_url as string) || '';
				branding.accentColor = (brandCfg.accent_color as string) || '';
				branding.accentStrongColor = (brandCfg.accent_strong_color as string) || '';
				branding.supportUrl = (brandCfg.support_url as string) || '';
				branding.legalUrl = (brandCfg.legal_url as string) || '';
				branding.tenantUrlTemplate = (brandCfg.tenant_url_template as string) || '';
				branding.tenantUrlConfirmed = brandCfg.tenant_url_template_operator_set === true;
				branding.ssoCallbackBaseUrl = (brandCfg.sso_callback_base_url as string) || '';
			}
		} catch {
			// In place, not a toast: the toast faded and left the loading line.
			orgLoadFailed = true;
		}
	}

	let savingProfile = $state(false);
	/** The server's refusal of the workspace name, shown under the field (decisions §809). */
	let companyNameError = $state('');
	let companyFieldErrors = $state<Partial<Record<CompanyContactField, string>>>({});
	let savingDefaults = $state(false);

	// Security
	let mfaRequired = $state(false);
	let deviceSessions = $state<DeviceSessionForm>(deviceSessionForm(undefined));
	// The platform's limits a workspace may shorten (admin read only).
	let deviceSessionLimits = $derived(org?.settings.security?.device_session_limits);
	let savingSecurity = $state(false);
	// Advisory, computed server-side on every read (never persisted) — whether
	// "require MFA" is actually enforced right now, or a silent no-op because
	// the platform master switch (FEOH_MFA_ENABLED) is off. Derived off `org`
	// (not a plain load-time assignment) so it stays correct after
	// `saveSecurity()` replaces `org` with the PATCH response too. See
	// backend/app/api/organization.py's `_org_response`.
	let mfaEnforcementActive = $derived(
		((org?.settings as unknown as Record<string, unknown> | undefined)?.mfa as
			| Record<string, unknown>
			| undefined)?.enforcement_active === true
	);

	// Fraud detection — defaults loaded once from the backend; the form
	// reflects (defaults ⊕ org overrides) so a stale UI can't drift from
	// what the warning engine actually evaluates.
	let fraudDefaults = $state<FraudRules | null>(null);
	let fraud = $state<FraudRules | null>(null);
	let personalEmailDomainsText = $state('');
	let savingFraud = $state(false);
	// The org's stored overrides, held on their own because the two halves of
	// this form arrive from two endpoints with two different gates: the overrides
	// ride the role-open `GET /api/organization`, the defaults come from an
	// admin-only route. `null` is "the org read has not landed", which is NOT the
	// same fact as `{}` ("this org overrides nothing").
	let fraudOverrides = $state<Partial<FraudRules> | null>(null);

	// The billing-drift thresholds live in `settings.enrichment`, beside the
	// price-variance knobs, not in `fraud_rules` (decisions §798). Their
	// defaults and ranges come from their own admin-only route.
	let drift: typeof import('#lib/components/organization/billingDriftThresholds.ts') | null =
		null;
	let driftSpecs = $state<BillingDriftThresholdSpecs | null>(null);
	let driftThresholds = $state<BillingDriftThresholds | null>(null);
	// What the form was composed from (or last saved): the save sends only the
	// thresholds that differ from it, never one the admin did not touch (§804).
	let driftLoaded: BillingDriftThresholds | null = null;
	let driftErrors = $state<BillingDriftThresholdErrors>({});

	function storedEnrichment(): unknown {
		return (org?.settings as unknown as Record<string, unknown> | undefined)?.enrichment;
	}

	/** Compose the form from (defaults ⊕ overrides), once both have landed. */
	function composeFraud() {
		if (!fraudDefaults || fraudOverrides === null) return;
		fraud = { ...fraudDefaults, ...fraudOverrides };
		personalEmailDomainsText = fraud.personal_email_domains.join('\n');
		if (drift && driftSpecs) {
			driftThresholds = drift.composeThresholds(driftSpecs, storedEnrichment());
			driftLoaded = { ...driftThresholds };
		}
	}

	$effect(() => {
		// `GET /api/organization/fraud-rules/defaults` is admin-only, so this is
		// gated on the role like the chat and email-intake reads rather than fired
		// and swallowed. For a non-admin the panel renders the admin-only hint, so
		// the request was not merely refused — it was pointless.
		//
		// `fraudDefaults` is its own already-loaded guard, so this one needs no
		// `once()` — the panel can be revisited without refetching.
		if (section !== 'fraud' || !userLoaded || !auth.isAdmin || fraudDefaults) return;
		loadFraudDefaults();
	});

	$effect(() => {
		// Admin-only, like the fraud defaults: a clerk sees the read-only banner
		// and has no secret field to describe.
		if (!userLoaded || !auth.isAdmin || creds) return;
		loadCredentials();
	});

	async function loadFraudDefaults() {
		try {
			// A failed thresholds read leaves only that group absent (the
			// panel renders it only with its specs), not the whole panel.
			const [rules, specs, lib] = await Promise.all([
				api.get<FraudRules>('/api/organization/fraud-rules/defaults'),
				api
					.get<BillingDriftThresholdSpecs>('/api/organization/billing-drift-thresholds/defaults')
					.catch(() => null),
				import('#lib/components/organization/billingDriftThresholds.ts').catch(() => null)
			]);
			drift = lib;
			driftSpecs = lib ? specs : null;
			fraudDefaults = rules;
			composeFraud();
		} catch {
			// Non-fatal, and deliberately not substituted: a hardcoded client-side
			// default would render switches claiming a rule set nobody configured,
			// beside a Reset button with nothing true to reset to. The panel stays
			// absent instead.
		}
	}

	// Payments
	// `mode` starts at "processor": see the execution-mode note below.
	let adapterDrafts = $state<Record<string, ProviderDraft | undefined>>({});
	let paymentsFields = $state<PaymentsFields>({
		mode: 'processor',
		provider: 'mock',
		apiKey: '',
		orgId: '',
		originatingAccount: '',
		webhookSecret: '',
		sandbox: true,
		cfoThreshold: null
	});
	let paymentsProgramType = $state('byok'); // mock = no key; modern_treasury = byok keys
	let savingPayments = $state(false);

	// --- Payment execution mode + NACHA bank file (issue #517) ----------------
	// `mode` absent means "processor" by default, but the backend still forces
	// record-only on a deployed tenant with no real processor
	// (`services/payment_execution_mode`) — so an absent mode is re-sent absent
	// unless the admin changes it, rather than written as an explicit choice
	// nobody made. An unknown stored value shows as record-only, which is what
	// the server resolves it to (fail closed).
	let paymentsModeStored = $state<string | null>(null);
	let nachaFields = $state<NachaFields>({
		companyName: '',
		companyId: '',
		odfiRouting: '',
		bankName: '',
		offsetRouting: '',
		offsetAccount: '',
		offsetAccountType: ''
	});
	// The balanced-file offset account (decisions §432). The account number
	// reads back masked (`****1234`), so the input starts blank with the mask as
	// its placeholder; saving it blank keeps the stored number.
	let nachaOffsetAccountMask = $state('');
	// The stored offset's bank, while an account number is on file: a blank
	// account is "keep it" only at that same bank (`nachaProblems`).
	let nachaOffsetOnFile = $state<{ offset_routing: string; offset_account_type: string } | null>(
		null
	);
	function rememberNachaOnFile(block: Record<string, unknown> | null | undefined): void {
		nachaOffsetOnFile =
			typeof block?.offset_account === 'string' && block.offset_account !== ''
				? {
						offset_routing: typeof block.offset_routing === 'string' ? block.offset_routing : '',
						offset_account_type:
							typeof block.offset_account_type === 'string' ? block.offset_account_type : ''
					}
				: null;
	}
	// Every OTHER key of the stored `settings.payments` block. The save is a
	// shallow replace of the whole block, so a key this form does not manage —
	// `require_run_segregation`, `home_currency`, anything newer than this
	// build — would be erased by a save that did not carry it back.
	let paymentsExtras = $state<Record<string, unknown>>({});

	const PAYMENTS_FORM_KEYS = new Set([
		'provider',
		'program_type',
		'api_key',
		'org_id',
		'originating_account_id',
		'webhook_secret',
		'sandbox',
		'cfo_approval_above',
		'mode',
		'nacha'
	]);

	function loadPaymentsExtras(pmt: Record<string, unknown>) {
		paymentsExtras = Object.fromEntries(
			Object.entries(pmt).filter(([key]) => !PAYMENTS_FORM_KEYS.has(key))
		);
		const mode = pmt.mode;
		paymentsModeStored = typeof mode === 'string' ? mode : null;
		paymentsFields.mode =
			paymentsModeStored === null || paymentsModeStored === 'processor' ? 'processor' : 'record_only';
		const nacha = (pmt.nacha ?? {}) as Record<string, unknown>;
		nachaFields.companyName = typeof nacha.company_name === 'string' ? nacha.company_name : '';
		nachaFields.companyId = typeof nacha.company_id === 'string' ? nacha.company_id : '';
		nachaFields.odfiRouting = typeof nacha.odfi_routing === 'string' ? nacha.odfi_routing : '';
		nachaFields.bankName = typeof nacha.bank_name === 'string' ? nacha.bank_name : '';
		nachaFields.offsetRouting = typeof nacha.offset_routing === 'string' ? nacha.offset_routing : '';
		nachaFields.offsetAccount = '';
		nachaOffsetAccountMask =
			typeof nacha.offset_account === 'string' ? nacha.offset_account : '';
		rememberNachaOnFile(nacha);
		nachaFields.offsetAccountType =
			typeof nacha.offset_account_type === 'string' ? nacha.offset_account_type : '';
	}
	let testingPayments = $state(false);
	let paymentsTestResult = $state<{ success: boolean; message: string } | null>(null);

	async function testPayments() {
		testingPayments = true;
		paymentsTestResult = null;
		try {
			paymentsTestResult = await api.post<{ success: boolean; message: string }>(
				'/api/organization/test-payments',
				{
					provider: paymentsFields.provider,
					api_key: paymentsFields.apiKey,
					org_id: paymentsFields.orgId,
					originating_account_id: paymentsFields.originatingAccount,
					sandbox: paymentsFields.sandbox,
				}
			);
		} catch (err) {
			paymentsTestResult = {
				success: false,
				message: errorMessage(err, m('org.toast.testFailed')),
			};
		} finally {
			testingPayments = false;
		}
	}

	/** PATCH the org's settings. No toast: a save with a credential PUT after
	 *  it toasts once, when both have settled. */
	async function patchOrg(partial: Record<string, unknown>) {
		const data = await api.patch<OrgResponse>('/api/organization', {
			...(partial.company ? { name: company.name.trim() } : {}),
			settings: partial,
		});
		org = data;
	}

	async function patchSettings(section: string, partial: Record<string, unknown>) {
		await patchOrg(partial);
		toast(m('org.toast.sectionSaved', { section }), 'success');
	}

	async function saveProfile() {
		savingProfile = true;
		companyNameError = '';
		companyFieldErrors = {};
		try {
			await patchSettings(m('org.section.companySaved'), {
				company: {
					address: company.address,
					phone: company.phone,
					website: company.website,
					tax_id: company.taxId,
					vat_registration_number: company.vatNumber,
					companies_house_number: company.companiesHouseNumber,
					city: company.city,
					postal_code: company.postalCode,
					country_code: company.countryCode,
					email: company.email,
					logo_url: org?.settings.company.logo_url ?? '',
				},
			});
		} catch (err) {
			if (err instanceof ApiError && err.code === WORKSPACE_NAME_INVALID) {
				// On the field it is about, announced by focusing it (WCAG 3.3.1).
				companyNameError = errorMessage(err, m('org.toast.saveFailed'));
				await tick();
				document.getElementById('org-company-name')?.focus();
				return;
			}
			const field = err instanceof ApiError ? companyRefusalField(err) : null;
			if (field) {
				// Under the field it names, focused (WCAG 3.3.1, decisions §817).
				companyFieldErrors = { [field]: errorMessage(err, m('org.toast.saveFailed')) };
				await tick();
				document.getElementById(`org-company-${field}`)?.focus();
				return;
			}
			toast(errorMessage(err, m('org.toast.saveFailed')), 'error');
		} finally {
			savingProfile = false;
		}
	}

	async function saveDefaults() {
		// The section has no <form>, so the field's own validity cannot block
		// the save: refuse here with the same words the field shows.
		const code = normalizeCurrencyCode(invoiceDefaults.currency);
		if (code === null) {
			invoiceDefaults.currencyTouched = true;
			toast(
				currencyCodeProblem(invoiceDefaults.currency) === 'required'
					? m('common.currencyCode.required')
					: m('common.currencyCode.invalid', { value: invoiceDefaults.currency.trim() }),
				'error'
			);
			return;
		}
		invoiceDefaults.currency = code;
		savingDefaults = true;
		try {
			await patchSettings(m('org.section.defaultsSaved'), {
				invoice_defaults: {
					currency: invoiceDefaults.currency,
					payment_terms: invoiceDefaults.paymentTerms,
					number_prefix: invoiceDefaults.numberPrefix,
					default_gl_account: invoiceDefaults.defaultGl,
					default_cost_center: invoiceDefaults.defaultCostCenter,
				},
			});
			// `invoice_defaults.currency` is a rung of the reporting-currency
			// chain, and the store is session-cached: re-resolve it, or every
			// label on this page (the CFO threshold's included) keeps naming the
			// answer from before the save until a reload.
			orgCurrency.reset();
			void orgCurrency.ensureLoaded();
		} catch (err) {
			toast(errorMessage(err, m('org.toast.saveFailed')), 'error');
		} finally {
			savingDefaults = false;
		}
	}

	async function saveExtraction() {
		const byok = extractionFields.programType === 'byok';
		// Platform mode hides the provider dropdown: resend the saved one, so a
		// choice the admin can no longer see cannot drop the stored key.
		const provider = byok ? extractionFields.provider : (extractionSavedProvider ?? extractionFields.provider);
		// Refuse a switch that would leave BYOK keyless: the stored key goes
		// with the old provider, so the new one's must be typed in this save.
		const needed = byok ? extractionSecretPath(provider) : null;
		const typed = { api_key: extractionFields.apiKey, aws_secret_access_key: extractionFields.awsSecret };
		if (extractionSwitchDropsKey && needed && typed[needed].trim() === '') {
			extractionFields.keyInvalid = true;
			toast(
				m('org.extraction.switchNeedsKey', { provider: extractionProviderLabel(provider) }),
				'error'
			);
			document
				.getElementById(needed === 'api_key' ? 'extraction-api-key' : 'extraction-aws-secret')
				?.focus();
			return;
		}
		extractionFields.keyInvalid = false;
		savingExtraction = true;
		try {
			// Configuration first: a save that switches provider drops the old
			// provider's sealed key server-side, so the key typed for the new one
			// must be written after it.
			await patchOrg({
				extraction: {
					program_type: extractionFields.programType,
					provider,
					aws_access_key_id: extractionFields.awsKeyId,
					aws_region: extractionFields.awsRegion,
					base_url: extractionFields.ollamaUrl,
					model: extractionFields.ollamaModel,
				},
			});
			extractionSavedProvider = provider;
			// …and the panel re-reads what is stored, since that save may have
			// dropped a key the page still believes is there.
			await loadCredentials();
			await saveSecrets('extraction', typed);
			extractionFields.apiKey = extractionFields.awsSecret = '';
			toast(
				m('org.toast.sectionSaved', { section: m('org.section.extractionSaved') }),
				'success'
			);
			unopenable.extraction = false;
		} catch (err) {
			noteUnopenable(err);
			toast(errorMessage(err, m('org.toast.saveFailed')), 'error');
		} finally {
			savingExtraction = false;
		}
	}

	async function saveCards() {
		savingCards = true;
		try {
			await patchOrg({
				cards: {
					enabled: cardsFields.enabled,
					program_type: cardsFields.programType,
					provider: cardsFields.provider || cardAutoProvider(cardsFields.region),
					region: cardsFields.region,
					client_id: cardsFields.clientId,
					customer_hash_id: cardsFields.customerHashId,
					wallet_hash_id: cardsFields.walletHashId,
					default_expiry_days: cardsFields.expiryDays,
					sandbox: cardsFields.sandbox,
				},
			});
			await saveSecrets('cards', {
				api_key: cardsFields.apiKey,
				client_secret: cardsFields.clientSecret,
				webhook_signing_secret: cardsFields.webhookSigningSecret
			});
			cardsFields.apiKey = cardsFields.clientSecret = cardsFields.webhookSigningSecret = '';
			toast(m('org.toast.sectionSaved', { section: m('org.section.cardsSaved') }), 'success');
			unopenable.cards = false;
		} catch (err) {
			noteUnopenable(err);
			toast(errorMessage(err, m('org.toast.saveFailed')), 'error');
		} finally {
			savingCards = false;
		}
	}

	async function saveSecurity() {
		savingSecurity = true;
		try {
			await patchSettings(m('org.section.securitySaved'), {
				mfa: { required: mfaRequired },
				security: { device_sessions: deviceSessionPatch(deviceSessions) },
			});
		} catch (err) {
			toast(errorMessage(err, m('org.toast.saveFailed')), 'error');
		} finally {
			savingSecurity = false;
		}
	}

	/** The sentence a refused threshold field shows, in the reader's language. */
	function driftRangeMessage(key: BillingDriftThresholdKey): string {
		const spec = driftSpecs![key];
		const params = { min: drift!.formatThreshold(spec.min), max: drift!.formatThreshold(spec.max) };
		if (key === 'new_charge_min_prior_invoices') return m('org.fraud.thresholdRangeWhole', params);
		return spec.min_inclusive
			? m('org.fraud.thresholdRange', params)
			: m('org.fraud.thresholdRangeAbove', params);
	}

	async function saveFraud() {
		if (!fraud) return;
		driftErrors = {};
		// Refuse here with the server's own rule, beside the field; the
		// server's 422 is mapped onto the same field below.
		// Only the thresholds the admin changed are sent (and checked).
		const thresholds =
			drift && driftSpecs && driftThresholds && driftLoaded
				? drift.thresholdsForSave(driftThresholds, driftSpecs, driftLoaded)
				: null;
		if (drift && driftSpecs && driftThresholds && thresholds) {
			const bad = drift.thresholdProblems(driftThresholds, driftSpecs, Object.keys(thresholds));
			if (bad.length) {
				driftErrors = Object.fromEntries(bad.map((k) => [k, driftRangeMessage(k)]));
				toast(m('org.toast.saveFailed'), 'error');
				return;
			}
		}
		savingFraud = true;
		try {
			const domains = personalEmailDomainsText
				.split(/[\n,]+/)
				.map((d) => d.trim().toLowerCase())
				.filter((d) => d.length > 0);
			const payload: FraudRules = { ...fraud, personal_email_domains: domains };
			// Two writers (decisions §804): the changed thresholds through their own
			// audited one, which merges only those keys into
			// `settings.enrichment` under the org row lock, then the rules
			// through the PATCH. The line-total switch has its own panel and
			// writer; the server carries its stored value across this save
			// (decisions §502), and carries the thresholds the same way.
			const patchRules = () =>
				patchSettings(m('org.section.fraudSaved'), {
					fraud_rules: withoutOwnedFraudKeys(payload)
				});
			if (drift)
				await drift.saveFraudDetection(
					{
						saveThresholds: async (body) => {
							const stored = await api.patch<
								Partial<Record<BillingDriftThresholdKey, unknown>>
							>('/api/organization/billing-drift-thresholds', body);
							// Refresh the page's copy of the block from the writer's answer,
							// so it holds what is stored even if the rules save fails next.
							if (org && drift)
								org = {
									...org,
									settings: {
										...org.settings,
										enrichment: drift.enrichmentWithStoredThresholds(storedEnrichment(), stored)
									} as typeof org.settings
								};
							if (driftThresholds) driftLoaded = { ...driftThresholds };
						},
						patchRules
					},
					thresholds
				);
			else await patchRules();
			fraud = payload;
		} catch (err) {
			if (drift && err instanceof drift.FraudRulesNotSavedError) {
				toast(
					m('org.fraud.rulesNotSaved', {
						reason: errorMessage(err.cause, m('org.toast.saveFailed'))
					}),
					'error'
				);
				return;
			}
			if (
				drift &&
				driftSpecs &&
				err instanceof ApiError &&
				err.code === drift.BILLING_DRIFT_THRESHOLD_INVALID &&
				drift.isBillingDriftThresholdKey(err.params.field)
			) {
				driftErrors = { [err.params.field]: driftRangeMessage(err.params.field) };
			}
			toast(errorMessage(err, m('org.toast.saveFailed')), 'error');
		} finally {
			savingFraud = false;
		}
	}

	function resetFraudToDefaults() {
		if (!fraudDefaults) return;
		fraud = { ...fraudDefaults };
		personalEmailDomainsText = fraudDefaults.personal_email_domains.join('\n');
		if (drift && driftSpecs) driftThresholds = drift.composeThresholds(driftSpecs, {});
		driftErrors = {};
	}

	async function savePayments() {
		const nacha = nachaForSave({
			company_name: nachaFields.companyName,
			company_id: nachaFields.companyId,
			odfi_routing: nachaFields.odfiRouting,
			bank_name: nachaFields.bankName,
			offset_routing: nachaFields.offsetRouting,
			offset_account: nachaFields.offsetAccount,
			offset_account_type: nachaFields.offsetAccountType
		});
		if (nacha) {
			// The server 422s the same fields (`services/nacha.originator_problems`);
			// naming them here keeps the admin on the form with the reason.
			const problems = nachaProblems(nacha, {
				onFile: nachaOffsetOnFile
			});
			if (problems.length > 0) {
				toast(
					m('org.payments.nachaInvalid', {
						fields: formatList(problems.map((f) => m(NACHA_FIELD_LABEL_KEYS[f])))
					}),
					'error'
				);
				return;
			}
		}
		// Re-send an absent mode as absent unless the admin chose one.
		const sendMode = paymentsModeStored !== null || paymentsFields.mode !== 'processor';
		savingPayments = true;
		try {
			await patchOrg({
				payments: {
					...paymentsExtras,
					...(sendMode ? { mode: paymentsFields.mode } : {}),
					nacha,
					provider: paymentsFields.provider,
					program_type: paymentsProgramType,
					org_id: paymentsFields.orgId,
					originating_account_id: paymentsFields.originatingAccount,
					sandbox: paymentsFields.sandbox,
					cfo_approval_above: paymentsFields.cfoThreshold,
				},
			});
			if (sendMode) paymentsModeStored = paymentsFields.mode;
			// The typed offset account number is now on file: show it as the
			// server does, masked, and clear the input.
			const savedNacha = (
				(org?.settings as unknown as Record<string, unknown> | undefined)?.payments as
					| Record<string, unknown>
					| undefined
			)?.nacha as Record<string, unknown> | null | undefined;
			nachaOffsetAccountMask =
				typeof savedNacha?.offset_account === 'string' ? savedNacha.offset_account : '';
			rememberNachaOnFile(savedNacha);
			nachaFields.offsetAccount = '';
			await saveSecrets('payments', {
				api_key: paymentsFields.apiKey,
				webhook_secret: paymentsFields.webhookSecret
			});
			paymentsFields.apiKey = paymentsFields.webhookSecret = '';
			toast(m('org.toast.sectionSaved', { section: m('org.section.paymentsSaved') }), 'success');
			unopenable.payments = false;
		} catch (err) {
			noteUnopenable(err);
			toast(errorMessage(err, m('org.toast.saveFailed')), 'error');
		} finally {
			savingPayments = false;
		}
	}

	// ── White-label branding ────────────────────────────────────────────
	import { brand } from '#lib/stores/brand.svelte.ts';

	let branding = $state<BrandingFields>({
		productName: '',
		logoUrl: '',
		accentColor: '',
		accentStrongColor: '',
		supportUrl: '',
		legalUrl: '',
		tenantUrlTemplate: '',
		tenantUrlConfirmed: false,
		ssoCallbackBaseUrl: ''
	});
	let savingBranding = $state(false);

	// The PLATFORM default (`FEOH_TENANT_URL_TEMPLATE`), read from the public
	// config route so the panel can show an admin what "leave this blank"
	// actually resolves to rather than describing it in the abstract. The org
	// override is what we save; this is only ever displayed.
	let platformTenantUrlTemplate = $state('');

	async function loadPlatformTenantUrl() {
		try {
			const cfg = await api.get<{ tenant_url_template?: string }>('/api/public-config');
			platformTenantUrlTemplate = cfg.tenant_url_template ?? '';
		} catch {
			// Non-fatal: the field still saves, we just can't show the default.
			platformTenantUrlTemplate = '';
		}
	}

	const HEX_RE = /^#(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{6})$/;

	async function saveBranding() {
		// Client-side validation mirroring the backend BrandConfig guards, so a
		// typo surfaces inline instead of as a 422.
		if (branding.accentColor.trim() && !HEX_RE.test(branding.accentColor.trim())) {
			toast(m('org.branding.toast.accentInvalid'), 'error');
			return;
		}
		if (branding.accentStrongColor.trim() && !HEX_RE.test(branding.accentStrongColor.trim())) {
			toast(m('org.branding.toast.accentStrongInvalid'), 'error');
			return;
		}
		for (const [label, val] of [
			[m('org.branding.label.logoUrl'), branding.logoUrl],
			[m('org.branding.label.supportUrl'), branding.supportUrl],
			[m('org.branding.label.legalUrl'), branding.legalUrl],
			[m('org.branding.label.tenantUrl'), branding.tenantUrlTemplate],
			[m('org.branding.label.ssoCallback'), branding.ssoCallbackBaseUrl],
		] as const) {
			if (val.trim() && !/^https?:\/\//i.test(val.trim())) {
				toast(m('org.branding.toast.urlInvalid', { label }), 'error');
				return;
			}
		}
		savingBranding = true;
		try {
			await api.put('/api/organization/branding', {
				product_name: branding.productName.trim(),
				logo_url: branding.logoUrl.trim(),
				accent_color: branding.accentColor.trim(),
				accent_strong_color: branding.accentStrongColor.trim(),
				support_url: branding.supportUrl.trim(),
				legal_url: branding.legalUrl.trim(),
				tenant_url_template: branding.tenantUrlTemplate.trim(),
				// Sent explicitly on every save. The backend carries an OMITTED
				// value forward precisely so a client that doesn't know about this
				// field can't wipe an IdP-registered callback; since this panel
				// does know about it, sending the current value keeps "clear the
				// box and save" working as the documented rollback.
				sso_callback_base_url: branding.ssoCallbackBaseUrl.trim(),
			});
			// Refresh the live brand store so the sidebar logo/name + theme update
			// without a reload.
			brand.reset();
			await brand.ensureLoadedAndApply();
			toast(m('org.branding.toast.saved'), 'success');
		} catch (err) {
			toast(errorMessage(err, m('org.toast.saveFailed')), 'error');
		} finally {
			savingBranding = false;
		}
	}

	// ── Custom domains (white-label vanity hostnames) ───────────────────
	// Manages settings.brand.custom_domains — the list the backend resolver
	// matches an inbound Host against (with the JWT org-claim cross-check still
	// gating access). See docs/white-label.md § Custom domains.
	let customDomains = $state<string[]>([]);
	// Hosts suspended because the partner team member who added them left
	// (decisions §703): marked on the panel until they are confirmed.
	let pausedDomains = $state<string[]>([]);
	let newDomain = $state('');
	let loadingDomains = $state(true);
	let domainsError = $state('');
	let savingDomains = $state(false);
	// The host being removed is armed for a confirm-on-second-click.
	let confirmRemoveDomain = $state<string | null>(null);
	// A REFUSED add/remove, rendered as a persistent inline alert rather than a
	// toast that fades. The backend's refusals are specific and actionable — a
	// host already claimed by another tenant (409), or a host under the
	// platform's own domain — and that message is the whole value of the
	// response, so it stays on screen next to the field that caused it.
	let domainSaveError = $state('');

	// Mirror of the backend normalize_custom_domain: bare, lowercase hostname,
	// no scheme / path / port / spaces. Returns null when there's nothing usable.
	function normalizeDomain(raw: string): string | null {
		let h = (raw || '').trim().toLowerCase();
		if (!h) return null;
		if (h.startsWith('[')) return null; // IPv6 literal — never a custom domain
		// Strip a scheme if the user pasted a full URL.
		h = h.replace(/^https?:\/\//, '');
		// Drop a path/query and a :port suffix.
		h = h.split('/')[0].split('?')[0].split(':')[0];
		if (!h || h.includes(' ')) return null;
		// UX guard, intentionally STRICTER than the backend: require a dotted
		// hostname (label.label…), since a real vanity domain always has a TLD.
		// The backend `normalize_custom_domain` is the authority and accepts a
		// bare single-label host too; this only spares the operator an obvious
		// typo client-side (the safe direction — backend still validates).
		if (!/^[a-z0-9](?:[a-z0-9-]*[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]*[a-z0-9])?)+$/.test(h)) {
			return null;
		}
		return h;
	}

	// One answer for every panel's failed READ. A 4xx carries a refusal the
	// server wrote for this reader (already localized when it is coded), so it
	// is worth showing. A 5xx's message is only its status reason — a 500 read
	// "Internal Server Error" — and a network failure's is the browser's
	// ("Failed to fetch"); neither says more than the panel's own translated
	// fallback, and both are English in five locales.
	function panelLoadError(err: unknown, fallback: string): string {
		if (err instanceof ApiError && err.status >= 400 && err.status < 500) {
			return errorMessage(err, fallback);
		}
		return fallback;
	}

	async function loadCustomDomains() {
		loadingDomains = true;
		domainsError = '';
		try {
			const data = await api.get<{ custom_domains: string[]; paused_domains?: string[] }>(
				'/api/organization/branding/custom-domains'
			);
			customDomains = data.custom_domains ?? [];
			pausedDomains = data.paused_domains ?? [];
		} catch (err) {
			domainsError = panelLoadError(err, m('org.customDomains.toast.loadFailed'));
		} finally {
			loadingDomains = false;
		}
	}

	// PUT replaces the whole list (the backend endpoint is a full replace),
	// re-reads the normalized result, and refreshes local state.
	async function saveCustomDomains(next: string[]) {
		savingDomains = true;
		domainSaveError = '';
		try {
			const data = await api.put<{ custom_domains: string[]; paused_domains?: string[] }>(
				'/api/organization/branding/custom-domains',
				{ custom_domains: next }
			);
			customDomains = data.custom_domains ?? [];
			pausedDomains = data.paused_domains ?? [];
			return true;
		} catch (err) {
			// `ApiError.message` is already `formatApiDetail`'d, so a 409
			// ("already registered to another organization") or the
			// platform-domain refusal reads as itself instead of a generic
			// "Failed to save".
			domainSaveError = errorMessage(err, m('org.customDomains.toast.saveFailed'));
			return false;
		} finally {
			savingDomains = false;
		}
	}

	async function addCustomDomain() {
		const host = normalizeDomain(newDomain);
		if (!host) {
			domainSaveError = m('org.customDomains.toast.invalid');
			return;
		}
		if (customDomains.includes(host)) {
			domainSaveError = m('org.customDomains.toast.duplicate');
			return;
		}
		const ok = await saveCustomDomains([...customDomains, host]);
		if (ok) {
			newDomain = '';
			toast(m('org.customDomains.toast.added'), 'success');
		}
	}

	// ── Data residency (GDPR/CCPA region pin) ───────────────────────────
	// Manages settings.residency.region plus the backend's advisory
	// configured-vs-deployed `alignment` verdict — which is the whole point of
	// showing this here: the pin is a commitment, and an admin should be able to
	// see whether the platform is physically honouring it yet. Nothing on this
	// panel blocks; the region never moves data by itself.
	// See docs/data-residency.md.
	interface ResidencyResponse {
		region: string;
		chosen: boolean;
		default_region: string;
		supported_regions: string[];
		placement: Record<string, string>;
		alignment: ResidencyAlignment;
		ai_processing: AiProcessing;
	}

	let residencyRegion = $state(''); // the select's bound value
	let residencySavedRegion = $state(''); // last persisted effective region
	let residencyChosen = $state(true); // false: the saved region is only the default
	let residencyDefault = $state('');
	let residencyRegions = $state<string[]>([]);
	let residencyPlacement = $state<Record<string, string>>({});
	let residencyAlignment = $state<ResidencyAlignment | null>(null);
	let residencyAi = $state<AiProcessing | null>(null);
	let loadingResidency = $state(true);
	let residencyError = $state('');
	let savingResidency = $state(false);

	function applyResidency(data: ResidencyResponse) {
		residencyRegion = data.region;
		residencySavedRegion = data.region;
		residencyChosen = data.chosen ?? true;
		residencyDefault = data.default_region;
		residencyRegions = data.supported_regions ?? [];
		residencyPlacement = data.placement ?? {};
		residencyAlignment = data.alignment ?? null;
		residencyAi = data.ai_processing ?? null;
	}

	async function loadResidency() {
		loadingResidency = true;
		residencyError = '';
		try {
			applyResidency(await api.get<ResidencyResponse>('/api/organization/data-residency'));
		} catch (err) {
			residencyError = panelLoadError(err, m('org.residency.toast.loadFailed'));
		} finally {
			loadingResidency = false;
		}
	}

	// The PUT answers with the same payload as the GET, alignment included, so
	// the verdict for the region just pinned lands without a second round trip.
	async function saveResidency() {
		savingResidency = true;
		try {
			applyResidency(
				await api.put<ResidencyResponse>('/api/organization/data-residency', {
					region: residencyRegion
				})
			);
			toast(m('org.residency.toast.saved'), 'success');
		} catch (err) {
			toast(errorMessage(err, m('org.residency.toast.saveFailed')), 'error');
			// Snap the control back to what is actually persisted, so the panel
			// never shows a region the tenant is not pinned to.
			residencyRegion = residencySavedRegion;
		} finally {
			savingResidency = false;
		}
	}

	async function removeCustomDomain(host: string) {
		// Two-click arm/confirm so a stray click can't drop a live domain.
		if (confirmRemoveDomain !== host) {
			confirmRemoveDomain = host;
			return;
		}
		confirmRemoveDomain = null;
		const ok = await saveCustomDomains(customDomains.filter((d) => d !== host));
		if (ok) toast(m('org.customDomains.toast.removed'), 'success');
	}

	// ── Chat notifications (Slack / Teams) ──────────────────────────────
	// The incoming-webhook URL is the credential for both real providers, and
	// it is WRITE-ONLY end to end: no endpoint returns it, so there is no
	// `chatWebhookUrl` mirror of the persisted value here — only the status the
	// server reports (configured yes/no + the bare host it posts to) and the
	// draft the admin is currently typing. Don't add one.
	// See backend/docs/notifications.md § Rotating the webhook URL.
	let chat = $state<ChatNotificationStatus | null>(null);
	let chatFields = $state<ChatFields>({ enabled: false, provider: 'mock', events: {}, newWebhook: '' });
	let loadingChat = $state(true);
	let chatError = $state('');
	let savingChat = $state(false);
	let savingChatWebhook = $state(false);
	let confirmRemoveChatWebhook = $state(false);

	function applyChat(data: ChatNotificationStatus) {
		chat = data;
		chatFields.enabled = data.enabled;
		chatFields.provider = data.provider ?? 'mock';
		// A missing per-event key means "on" (the backend's opt-out default), so
		// materialize the full map here rather than letting an unchecked box
		// mean "unset".
		chatFields.events = Object.fromEntries(
			(data.supported_events ?? []).map((e) => [e, data.events?.[e] ?? true])
		);
	}

	$effect(() => {
		// Its own effect, the same shape as the email-intake one below and for the
		// same reason: `GET /api/organization/chat-notifications` is
		// `require_roles(ROLE_ADMIN)`, so asking as a clerk has exactly one
		// possible answer — a 403, which this panel then rendered as a
		// `role="alert"` reading "Your role does not permit this action.". That is
		// the anti-pattern the comment above says this design avoids, reached by
		// the one read that was not gated on the role it requires.
		//
		// The role branch still has to run for a non-admin who opens the panel:
		// `loadingChat` starts true, and without clearing it the panel would sit
		// on its loading hint instead of reaching the admin-only one below it.
		if (section !== 'chat' || !userLoaded) return;
		if (!auth.isAdmin) {
			loadingChat = false;
			return;
		}
		once('chat', loadChat);
	});

	async function loadChat() {
		loadingChat = true;
		chatError = '';
		try {
			applyChat(await getChatNotifications());
		} catch (err) {
			chatError = panelLoadError(err, m('org.chat.toast.loadFailed'));
		} finally {
			loadingChat = false;
		}
	}

	async function saveChat() {
		savingChat = true;
		try {
			// The response is authoritative — in particular it re-reports
			// `webhook_configured`, which this save deliberately does not touch.
			applyChat(
				await updateChatNotifications({
					enabled: chatFields.enabled,
					provider: chatFields.provider,
					events: chatFields.events
				})
			);
			toast(m('org.chat.toast.saved'), 'success');
		} catch (err) {
			toast(errorMessage(err, m('org.chat.toast.saveFailed')), 'error');
		} finally {
			savingChat = false;
		}
	}

	async function saveChatWebhook() {
		const url = chatFields.newWebhook.trim();
		if (!url) {
			toast(m('org.chat.webhook.toast.empty'), 'error');
			return;
		}
		savingChatWebhook = true;
		try {
			applyChat(await rotateChatWebhook(url));
			// Drop the credential from component state the moment it is stored —
			// it is never re-fetchable, so keeping it around buys nothing.
			chatFields.newWebhook = '';
			toast(m('org.chat.webhook.toast.saved'), 'success');
		} catch (err) {
			toast(errorMessage(err, m('org.chat.webhook.toast.saveFailed')), 'error');
		} finally {
			savingChatWebhook = false;
		}
	}

	async function removeChatWebhook() {
		// Two-click arm/confirm — revoking silently stops every approval post.
		if (!confirmRemoveChatWebhook) {
			confirmRemoveChatWebhook = true;
			return;
		}
		confirmRemoveChatWebhook = false;
		savingChatWebhook = true;
		try {
			applyChat(await revokeChatWebhook());
			toast(m('org.chat.webhook.toast.removed'), 'success');
		} catch (err) {
			toast(
				errorMessage(err, m('org.chat.webhook.toast.removeFailed')),
				'error'
			);
		} finally {
			savingChatWebhook = false;
		}
	}

	// ── Single sign-on (OIDC / SAML) ─────────────────────────────────────
	// `settings.sso` has one writer, `PUT /api/organization/sso` (the generic
	// PATCH refuses the key), and its OIDC client secret is write-only: no read
	// returns it, so there is no `ssoClientSecret` mirror of the stored value
	// here — only the field the admin types a NEW secret into, sent when
	// non-blank. Leaving it blank keeps the stored one; removing it is the
	// explicit checkbox. The PUT replaces every other key, so the form round-
	// trips everything the GET served, including the certificate list it has
	// no field for.
	let sso = $state<SsoSettingsStatus | null>(null);
	let loadingSso = $state(true);
	let ssoLoadError = $state('');
	let ssoSaveError = $state('');
	let savingSso = $state(false);
	let ssoFields = $state<SsoFields>({
		enabled: false,
		only: false,
		protocol: 'oidc',
		provider: 'oidc',
		domains: '',
		discoveryUrl: '',
		clientId: '',
		newClientSecret: '',
		clearClientSecret: false,
		idpEntityId: '',
		idpSsoUrl: '',
		idpCert: '',
		idpSloUrl: '',
		spEntityId: ''
	});

	function applySso(data: SsoSettingsStatus) {
		sso = data;
		ssoFields.enabled = data.enabled;
		ssoFields.only = data.sso_only;
		ssoFields.protocol = data.protocol;
		ssoFields.provider = data.provider ?? data.protocol;
		// A list of machine identifiers re-split on save, so a literal comma
		// separator — not `formatList` (see `utils/list.ts`).
		ssoFields.domains = data.allowed_email_domains.join(', ');
		ssoFields.discoveryUrl = data.discovery_url ?? '';
		ssoFields.clientId = data.client_id ?? '';
		ssoFields.newClientSecret = '';
		ssoFields.clearClientSecret = false;
		ssoFields.idpEntityId = data.idp_entity_id ?? '';
		ssoFields.idpSsoUrl = data.idp_sso_url ?? '';
		ssoFields.idpCert = data.idp_x509_cert ?? '';
		ssoFields.idpSloUrl = data.idp_slo_url ?? '';
		ssoFields.spEntityId = data.sp_entity_id ?? '';
	}

	$effect(() => {
		// Same role gate as the chat panel: the GET is admin-only, so a clerk is
		// never sent to collect a 403.
		if (section !== 'sso' || !userLoaded) return;
		if (!auth.isAdmin) {
			loadingSso = false;
			return;
		}
		once('sso', loadSso);
	});

	async function loadSso() {
		loadingSso = true;
		ssoLoadError = '';
		try {
			applySso(await getSsoSettings());
		} catch (err) {
			ssoLoadError = panelLoadError(err, m('orgSso.toast.loadFailed'));
		} finally {
			loadingSso = false;
		}
	}

	function nullable(value: string): string | null {
		const trimmed = value.trim();
		return trimmed ? trimmed : null;
	}

	async function saveSso() {
		if (!sso) return;
		savingSso = true;
		ssoSaveError = '';
		try {
			const secret = ssoFields.newClientSecret.trim();
			applySso(
				await updateSsoSettings({
					enabled: ssoFields.enabled,
					sso_only: ssoFields.only,
					protocol: ssoFields.protocol,
					provider: nullable(ssoFields.provider),
					allowed_email_domains: ssoFields.domains
						.split(/[\s,]+/)
						.map((d) => d.trim())
						.filter(Boolean),
					discovery_url: nullable(ssoFields.discoveryUrl),
					client_id: nullable(ssoFields.clientId),
					...(secret ? { client_secret: secret } : {}),
					...(ssoFields.clearClientSecret && !secret ? { clear_client_secret: true } : {}),
					idp_entity_id: nullable(ssoFields.idpEntityId),
					idp_sso_url: nullable(ssoFields.idpSsoUrl),
					idp_x509_cert: nullable(ssoFields.idpCert),
					idp_x509_cert_multi: sso.idp_x509_cert_multi,
					sp_entity_id: nullable(ssoFields.spEntityId),
					idp_slo_url: nullable(ssoFields.idpSloUrl)
				})
			);
			// Another admin's save keeps a paused configuration paused (§703).
			if (sso?.paused) toast(m('org.paused.savedStillPaused'), 'warning');
			else toast(m('orgSso.toast.saved'), 'success');
		} catch (err) {
			// Stated beside Save (role="alert"), and only there: one error, one
			// signal (`docs/ui-patterns.md` § Toast).
			ssoSaveError =
				err instanceof ApiError
					? (ssoRefusalText(err, m) ?? err.message)
					: isStepUpCancelled(err)
						? err.message
						: m('orgSso.toast.saveFailed');
		} finally {
			savingSso = false;
		}
	}

	// ── Email intake (per-tenant invoices+<token>@ address) ─────────────
	// The address is what vendors mail invoices to, and its `+<token>` part is
	// a BEARER SECRET — anyone holding it can drop a payable into this tenant's
	// queue, and the inbound webhook answers every outcome with the same opaque
	// ack precisely so the token can't be ground out from outside. That makes
	// rotation the only containment for a leak, which is why it ships here
	// rather than living as an endpoint with no caller.
	//
	// `GET` is admin-only, so a non-admin is never asked for it: the panel says
	// so instead of rendering a load failure the reader can't act on.
	let intakeAddress = $state<string | null>(null);
	let intakeEnabled = $state(false);
	// Suspended until the owner or an independent admin confirms it (§703).
	let intakePaused = $state(false);
	// Operator config, not tenant data: false means NO org on this deployment
	// can have an intake address, whatever its token says.
	let intakeDomainConfigured = $state(true);
	let loadingIntake = $state(true);
	let intakeError = $state('');
	let rotatingIntake = $state(false);
	// Armed two-click on Rotate — the same arm/confirm the domain and chat
	// panels use, because the confirm IS the whole safety here: rotating is
	// irreversible and silently breaks every vendor still mailing the old
	// address.
	let confirmRotateIntake = $state(false);
	// The freshly-minted address, shown once through the shared SecretReveal so
	// the admin gets a copy affordance at the one moment it matters. Unlike an
	// API key this value IS re-readable from this page — the reveal's copy says
	// what actually happened (the old address is dead) rather than claiming the
	// value is unrecoverable.
	let rotatedIntakeAddress = $state<string | null>(null);
	let intakeCopied = $state(false);

	$effect(() => {
		// Deliberately its own effect rather than a line in the page's main
		// loader: this one depends on the auth store, and folding it in would
		// make every other panel re-fetch the moment `/me` resolves.
		// Every employee role may read the address (#797): a non-admin loads it
		// too, and the panel withholds only the create / rotate controls.
		if (section !== 'email-intake' || !userLoaded) return;
		once('email-intake', loadEmailIntake);
	});

	async function loadEmailIntake() {
		loadingIntake = true;
		intakeError = '';
		try {
			const data = await getEmailIntake();
			intakeAddress = data.address;
			intakeEnabled = data.enabled;
			intakePaused = data.paused ?? false;
			// `?? true` is the documented degradation: an older backend that does
			// not send the field must leave the panel assuming the deployment is
			// available, not silently reporting a working one as switched off.
			intakeDomainConfigured = data.domain_configured ?? true;
		} catch (err) {
			intakeError = panelLoadError(err, m('org.emailIntake.toast.loadFailed'));
		} finally {
			loadingIntake = false;
		}
	}

	/**
	 * Whether this deployment can serve an intake address at all.
	 *
	 * `GET` returns `address: null` for two different reasons — the platform has
	 * no intake domain (`FEOH_EMAIL_INTAKE_DOMAIN` unset, the committed default,
	 * so the whole channel is off) or this org simply has no token yet — and
	 * they call for opposite copy. `domain_configured` answers it on the first
	 * read; before that field existed the panel could only find out by minting a
	 * throwaway token, which is a write to answer a question.
	 *
	 * `enabled && address === null` is kept as a second, weaker signal: it stays
	 * true against an older backend that doesn't send the field (the client
	 * defaults it to `true`, i.e. assume-available), so the panel degrades to
	 * the previous behaviour rather than mis-reporting a working deployment.
	 */
	const intakeUnavailable = $derived(
		!intakeDomainConfigured || (intakeEnabled && intakeAddress === null)
	);
	const intakeUnprovisioned = $derived(
		intakeDomainConfigured && !intakeEnabled && intakeAddress === null
	);

	async function copyIntakeAddress() {
		if (!intakeAddress) return;
		try {
			await navigator.clipboard.writeText(intakeAddress);
			intakeCopied = true;
			toast(m('org.emailIntake.toast.copied'), 'success');
		} catch {
			// Clipboard access can be denied (permissions, insecure context).
			// The address stays selectable in the DOM, so say so rather than
			// failing silently.
			toast(m('org.emailIntake.toast.copyFailed'), 'error');
		}
	}

	/** First-time provisioning. Invalidates nothing — there is nothing to invalidate. */
	async function generateIntakeAddress() {
		await mintIntakeToken(m('org.emailIntake.toast.created'), false);
	}

	/** Rotation. Armed two-click: the first click only arms + explains. */
	async function rotateIntakeAddress() {
		if (!confirmRotateIntake) {
			confirmRotateIntake = true;
			return;
		}
		confirmRotateIntake = false;
		await mintIntakeToken(m('org.emailIntake.toast.rotated'), true);
	}

	async function mintIntakeToken(successMessage: string, reveal: boolean) {
		rotatingIntake = true;
		intakeError = '';
		try {
			const data = await rotateEmailIntakeToken();
			intakeAddress = data.address;
			intakePaused = data.paused ?? false;
			if (intakePaused) toast(m('org.paused.savedStillPaused'), 'warning');
			// The token is now provisioned and enabled whatever the address came
			// back as. Recording that is what turns a null address from "unknown"
			// into the proven "this deployment has no intake domain" state.
			intakeEnabled = true;
			intakeCopied = false;
			if (data.address === null) {
				// The write succeeded; there is still no address to hand out.
				// Fall through to the unavailable panel rather than toasting a
				// success that produced nothing usable.
				return;
			}
			if (reveal) rotatedIntakeAddress = data.address;
			toast(successMessage, 'success');
		} catch (err) {
			toast(
				errorMessage(err, m('org.emailIntake.toast.rotateFailed')),
				'error'
			);
		} finally {
			rotatingIntake = false;
		}
	}

	// "Paused: needs confirmation" (decisions §703), loaded only when something
	// on this page is paused: most workspaces never are, and this route is the
	// heaviest the bundle budget counts.
	let PausedMarker = $state<Component<{
		item?: string | null;
		compact?: boolean;
		testId?: string;
	}> | null>(null);
	const anyPaused = $derived(
		pausedDomains.length > 0 ||
			intakePaused ||
			(creds?.paused_blocks?.length ?? 0) > 0 ||
			sso?.paused === true
	);
	$effect(() => {
		if (!anyPaused || PausedMarker) return;
		import('#lib/components/organization/PausedMarker.svelte').then(
			(mod) => (PausedMarker = mod.default),
			() => {}
		);
	});
</script>

<svelte:window
	onclick={(e) => {
		// Un-arm a pending domain-remove confirm when clicking elsewhere.
		if (confirmRemoveDomain && !(e.target as HTMLElement)?.closest?.('.domain-remove')) {
			confirmRemoveDomain = null;
		}
		// Same for the chat-webhook revoke.
		if (
			confirmRemoveChatWebhook &&
			!(e.target as HTMLElement)?.closest?.('.chat-webhook-remove')
		) {
			confirmRemoveChatWebhook = false;
		}
		// Same for the email-intake rotate — an armed rotate left behind is a
		// loaded gun, and this one breaks every vendor's mail path.
		if (confirmRotateIntake && !(e.target as HTMLElement)?.closest?.('.intake-rotate')) {
			confirmRotateIntake = false;
		}
	}}
/>

<PageHeader title={m('org.title')}>
	{#if org}
		{#if readOnly}
			<p class="readonly-banner" data-testid="org-readonly-banner">
				{m('org.readOnly.banner')}
			</p>
		{/if}
		<div class="settings-layout">
			<SettingsRail groups={railGroups} active={section} label={m('org.rail.label')} />

			{#snippet customDomainsIntro()}
				<h2>{m('org.section.customDomains')}</h2>
				<p class="card-hint">
					{m('org.customDomains.hint', { example: 'ap.acmecorp.com', slug: org?.slug ?? 'tenant' })}
				</p>
				<p class="card-hint">
					{m('org.customDomains.setupHint', {
						runbook: 'docs/founder-runbooks/custom-domain-provisioning.md'
					})}
				</p>
			{/snippet}
			{#snippet residencyIntro()}
				<div class="help-row">
					<h2>{m('org.section.dataResidency')}</h2>
					<HelpTip term="data-residency" />
				</div>
				<p class="card-hint">{m('org.residency.hint')}</p>
			{/snippet}

			<!-- A panel a non-admin READS renders here, OUTSIDE the lock below.
			     A disabled <fieldset> disables every descendant control with no
			     per-control opt-out, so inside it a non-admin was shown a Retry
			     they could not press. Retry only re-reads, so custom domains
			     and residency lift just their LoadError out. Email intake lifts
			     the WHOLE panel out: every employee role loads the address
			     (#797) and its copy button is part of that read, while the
			     panel itself withholds create / rotate on `readOnly` — inside
			     the lock a non-admin saw a copy button and a Retry that looked
			     live but were disabled and out of the tab order. Chat, SSO and
			     the close panel make no read for a non-admin (they show their
			     admin-only note instead), so their LoadError can never meet
			     the lock. A new panel a non-admin loads joins this chain, not
			     the fieldset. -->
			{#if section === 'custom-domains' && !loadingDomains && domainsError}
				<div class="sections">
					<section class="card">
						{@render customDomainsIntro()}
						<LoadError message={domainsError} onretry={loadCustomDomains} testId="custom-domains-load-error" />
					</section>
				</div>
			{:else if section === 'residency' && !loadingResidency && residencyError}
				<div class="sections">
					<section class="card">
						{@render residencyIntro()}
						<LoadError message={residencyError} onretry={loadResidency} testId="residency-load-error" />
					</section>
				</div>
			{:else if section === 'email-intake'}
				<div class="sections">
					{#if intakePaused && PausedMarker}<PausedMarker testId="paused-marker-email-intake" />{/if}
					<EmailIntakePanel
						{readOnly}
						{userLoaded}
						loading={loadingIntake}
						loadError={intakeError}
						onretry={loadEmailIntake}
						unavailable={intakeUnavailable}
						unprovisioned={intakeUnprovisioned}
						address={intakeAddress}
						copied={intakeCopied}
						oncopy={copyIntakeAddress}
						rotating={rotatingIntake}
						confirmRotate={confirmRotateIntake}
						ongenerate={generateIntakeAddress}
						onrotate={rotateIntakeAddress}
					/>
				</div>
			{:else}
			<!-- A single disabled <fieldset> is the whole read-only mode: the
			     attribute natively disables every descendant control, so a panel
			     added later is covered without anyone remembering to gate it.
			     Doing this per-input across ~10 panels is exactly how a gap gets
			     left behind. The server still enforces admin on every write. -->
			<fieldset class="sections" disabled={readOnly}>
				{#if section === 'getting-started'}
					<GettingStartedPanel
						steps={gettingStartedSteps}
						dashboardGuideShown={onboarding ? !onboarding.setup_guide_hidden : null}
						saving={savingDashboardGuide}
						onDashboardGuideChange={setDashboardGuideShown}
					/>
				{/if}

				{#if section === 'company'}
					<CompanyProfilePanel
						bind:fields={company}
						bind:nameError={companyNameError}
						bind:fieldErrors={companyFieldErrors}
						saving={savingProfile}
						onsave={saveProfile}
					/>
				{/if}

				{#if section === 'defaults'}
					<InvoiceDefaultsPanel bind:fields={invoiceDefaults} saving={savingDefaults} onsave={saveDefaults} />
				{/if}

				{#if section === 'branding'}
					<!-- Lazy, like the panels further down: rarely opened, and kept off
					     the route's budgeted static weight (web-bundle-budget.yml). -->
					{#await import('#lib/components/organization/BrandingPanel.svelte') then { default: Panel }}
						<Panel
							bind:fields={branding}
							slug={org?.slug ?? ''}
							{platformTenantUrlTemplate}
							saving={savingBranding}
							onsave={saveBranding}
						/>
					{/await}
				{/if}

				{#if section === 'custom-domains'}
					{#each pausedDomains as host (host)}
						{#if PausedMarker}<PausedMarker item={host} testId="paused-marker-custom-domain" />{/if}
					{/each}
					{#await import('#lib/components/organization/CustomDomainsPanel.svelte') then { default: Panel }}
						<Panel
							bind:newDomain
							intro={customDomainsIntro}
							domains={customDomains}
							loading={loadingDomains}
							saving={savingDomains}
							saveError={domainSaveError}
							confirmRemove={confirmRemoveDomain}
							onremove={removeCustomDomain}
							onadd={addCustomDomain}
						/>
					{/await}
				{/if}

				{#if section === 'chat'}
					<ChatNotificationsPanel
						bind:fields={chatFields}
						status={chat}
						{readOnly}
						{userLoaded}
						loading={loadingChat}
						loadError={chatError}
						onretry={loadChat}
						saving={savingChat}
						onsave={saveChat}
						savingWebhook={savingChatWebhook}
						confirmRemoveWebhook={confirmRemoveChatWebhook}
						onsetwebhook={saveChatWebhook}
						onremovewebhook={removeChatWebhook}
					/>
				{/if}

				<!-- Email intake renders ABOVE this fieldset: see the chain's note. -->

				{#if section === 'residency'}
					{#await import('#lib/components/organization/ResidencyPanel.svelte') then { default: Panel }}
						<Panel
							bind:region={residencyRegion}
							intro={residencyIntro}
							loading={loadingResidency}
							savedRegion={residencySavedRegion}
							chosen={residencyChosen}
							defaultRegion={residencyDefault}
							regions={residencyRegions}
							placement={residencyPlacement}
							alignment={residencyAlignment}
							aiProcessing={residencyAi}
							saving={savingResidency}
							onsave={saveResidency}
						/>
					{/await}
				{/if}

				{#if section === 'extraction'}
					<!-- The six panels from here to Fraud Detection have NO non-admin data
					     to show. `services/org_settings_view.py::NON_ADMIN_SETTINGS` is an
					     allow-list and admits none of `extraction`, `cards`, `mfa`,
					     `fraud_rules`, the ERP credentials or the payments credentials —
					     deliberately: most of them ARE third-party credentials (an ERP client
					     secret, a processor credential set, a card API key) and the rest have
					     no non-admin consumer. So for a non-admin those blocks arrive ABSENT
					     and every field falls back to its initializer, which is a platform
					     default wearing the tenant's clothes: Extraction reads "Claude Vision
					     / Platform" whatever the tenant bought, Payments reads "Mock",
					     Security reads MFA-not-required, and Fraud Detection disappeared
					     entirely. A disabled <fieldset> around a wrong value is still a wrong
					     value.

					     Each therefore replaces its BODY with the same admin-only hint the
					     Email Intake panel already uses, keeping its heading and its
					     description. Hiding the sections outright was rejected: the heading
					     is true (the setting exists, and knowing who to ask is the useful
					     part), Getting Started links to the Payments panel, and the page would
					     otherwise carry two vocabularies for one fact — a hint here, silence
					     there. Widening the projection to fill the fields was rejected
					     outright: that is the credential leak `org_settings_view` exists to
					     close.

					     ONE exception inside these six, recorded so nobody reads the hint as
					     a stronger claim than it is: the allow-list does admit
					     `erp.integration_method`, so the ERP panel's routing-mode select
					     alone could honestly be shown. It is not, because the panel is the
					     unit and the field beside it (ERP system) plus every credential below
					     are absent — one live select among fourteen missing ones would be a
					     THIRD treatment for the same fact, and this page has just finished
					     getting down to one. That key's declared non-admin consumer is the
					     workflow builder's ERP hint, which still reads it.
					     decisions §153. -->
					{#if creds?.paused_blocks?.includes('extraction')}
						{#if PausedMarker}<PausedMarker testId="paused-marker-credential" />{/if}
					{/if}
					<ExtractionPanel
						bind:fields={extractionFields}
						bind:secretClear
						{readOnly}
						keyStored={extractionKeyStored}
						switchDropsKey={extractionSwitchDropsKey}
						unopenable={unopenable.extraction ?? false}
						oncleared={(status) => onCredentialsCleared('extraction', status)}
						saving={savingExtraction}
						onsave={saveExtraction}
						testing={testingExtraction}
						testResult={extractionTestResult}
						ontest={testExtraction}
					/>
				{/if}

				{#if section === 'erp'}
					{#if creds?.paused_blocks?.includes('erp')}
						{#if PausedMarker}<PausedMarker testId="paused-marker-credential" />{/if}
					{/if}
					<!-- Lazy: the route's largest panel, kept off its budgeted static
					     weight (web-bundle-budget.yml, 2026-12-12 entry). -->
					{#await import('#lib/components/organization/ErpConnectionPanel.svelte') then { default: Panel }}
						<Panel
							stored={org?.settings.erp}
							{readOnly}
							{userLoaded}
							entitled={erpEntitled}
							mergeEntitled={erpMergeEntitled}
							onsaved={(data) => {
								if (org) org = { ...org, settings: data.settings as unknown as OrgSettings };
							}}
						/>
					{/await}
				{/if}

				{#if section === 'commerce'}
					{#if creds?.paused_blocks?.includes('commerce')}
						{#if PausedMarker}<PausedMarker testId="paused-marker-credential" />{/if}
					{/if}
					<!-- Lazy, like the panels below: rarely opened, and kept off the
					     route's budgeted static weight (web-bundle-budget.yml). -->
					{#await import('#lib/components/organization/CommerceConnectionPanel.svelte') then { default: Panel }}
						<Panel {readOnly} {userLoaded} />
					{/await}
				{/if}

				{#if section === 'provider-keys'}
					<!-- Lazy, like the panels around it. It marks a paused block itself. -->
					{#await import('#lib/components/organization/AdapterKeysPanel.svelte') then { default: Panel }}
						<Panel
							settings={org?.settings}
							{readOnly}
							{userLoaded}
							initialStatus={creds}
							bind:drafts={adapterDrafts}
							onstatus={(status) => (creds = status)}
						/>
					{/await}
				{/if}

				{#if section === 'payments'}
					{#if creds?.paused_blocks?.includes('payments')}
						{#if PausedMarker}<PausedMarker testId="paused-marker-credential" />{/if}
					{/if}
					<PaymentsPanel
						bind:fields={paymentsFields}
						bind:nacha={nachaFields}
						bind:secretClear
						offsetAccountMask={nachaOffsetAccountMask}
						{org}
						{readOnly}
						{isStored}
						unopenable={unopenable.payments ?? false}
						oncleared={(status) => onCredentialsCleared('payments', status)}
						saving={savingPayments}
						onsave={savePayments}
						testing={testingPayments}
						testResult={paymentsTestResult}
						ontest={testPayments}
					/>
				{/if}

				{#if section === 'cards'}
					{#if creds?.paused_blocks?.includes('cards')}
						{#if PausedMarker}<PausedMarker testId="paused-marker-credential" />{/if}
					{/if}
					<CardsPanel
						bind:fields={cardsFields}
						bind:secretClear
						{org}
						{readOnly}
						{isStored}
						unopenable={unopenable.cards ?? false}
						oncleared={(status) => onCredentialsCleared('cards', status)}
						saving={savingCards}
						onsave={saveCards}
					/>
				{/if}

				{#if section === 'security'}
					<SecurityPanel
						bind:mfaRequired
						bind:deviceSessions
						{deviceSessionLimits}
						enforcementActive={mfaEnforcementActive}
						{readOnly}
						saving={savingSecurity}
						onsave={saveSecurity}
					/>
				{/if}

				{#if section === 'sso'}
					{#if sso?.paused && PausedMarker}<PausedMarker testId="paused-marker-sso" />{/if}
					{#await import('#lib/components/organization/SsoPanel.svelte') then { default: Panel }}
						<Panel
							bind:fields={ssoFields}
							status={sso}
							{readOnly}
							{userLoaded}
							loading={loadingSso}
							loadError={ssoLoadError}
							onretry={loadSso}
							saveError={ssoSaveError}
							saving={savingSso}
							onsave={saveSso}
						/>
					{/await}
				{/if}

				{#if section === 'scim'}
					{#await import('#lib/components/organization/ScimTokenPanel.svelte') then { default: Panel }}
						<Panel {readOnly} {userLoaded} />
					{/await}
				{/if}

				{#if section === 'fraud'}
					<!-- Lazy, like Branding: its billing-drift group pushed the route
					     past the gated budget (web-bundle-budget.yml). -->
					{#await import('#lib/components/organization/FraudRulesPanel.svelte') then { default: Panel }}
						<Panel
							bind:rules={fraud}
							bind:personalEmailDomainsText
							bind:thresholds={driftThresholds}
							thresholdSpecs={driftSpecs}
							thresholdErrors={driftErrors}
							{readOnly}
							saving={savingFraud}
							onsave={saveFraud}
							onreset={resetFraudToDefaults}
						/>
					{/await}
				{/if}

				{#if section === 'data-sync'}
					<DataSyncPanel />
				{/if}

				{#if section === 'plan'}
					<PlanPanel {org} />
				{/if}

				{#if section === 'match-rules'}
					{#await import('#lib/components/organization/MatchRulesPanel.svelte') then { default: Panel }}
						<Panel {readOnly} {userLoaded} />
					{/await}
				{/if}

				{#if section === 'close-materiality'}
					{#await import('#lib/components/organization/CloseMaterialityPanel.svelte') then { default: Panel }}
						<Panel {readOnly} {userLoaded} />
					{/await}
				{/if}

				{#if section === 'privacy-contact'}
					{#await import('#lib/components/organization/PrivacyContactPanel.svelte') then { default: Panel }}
						<Panel {readOnly} {userLoaded} />
					{/await}
				{/if}

				{#if section === 'line-total-check'}
					<LineTotalCheckPanel {readOnly} {userLoaded} />
				{/if}

				{#if section === 'exception-agents'}
					<AgentAutonomyPanel {readOnly} {userLoaded} />
				{/if}

				{#if section === 'partner-access'}
					{#await import('#lib/components/organization/PartnerAccessPanel.svelte') then { default: Panel }}
						<Panel {readOnly} />
					{/await}
				{/if}

				{#if section === 'partner-link'}
					{#await import('#lib/components/organization/PartnerLinkPanel.svelte') then { default: Panel }}
						<Panel {readOnly} />
					{/await}
				{/if}

				{#if section === 'close'}
					{#await import('#lib/components/organization/CloseWorkspacePanel.svelte') then { default: Panel }}
						<Panel {readOnly} {userLoaded} />
					{/await}
				{/if}
			</fieldset>
			{/if}
		</div>
	{:else if orgLoadFailed}
		<LoadError message={m('org.error.loadFailed')} onretry={loadOrg} testId="org-load-error" />
	{:else}
		<LoadingState label={m('org.loading')} />
	{/if}
</PageHeader>

<!-- The freshly-rotated address, through the same one-time reveal an API-key
     mint and a webhook secret rotation use. The value is re-readable from the
     panel above, so the copy says what is actually irreversible — the OLD
     address is dead — instead of the "shown once" warning those two carry. -->
<SecretReveal
	open={rotatedIntakeAddress !== null}
	ariaLabel={m('org.emailIntake.rotated.aria')}
	heading={m('org.emailIntake.rotated.heading')}
	warningStrong={m('org.emailIntake.rotated.warningStrong')}
	warning={m('org.emailIntake.rotated.warning')}
	secret={rotatedIntakeAddress ?? ''}
	testId="email-intake-address-rotated"
	copyLabel={m('org.emailIntake.copy')}
	copiedLabel={m('org.emailIntake.copied')}
	copiedToast={m('org.emailIntake.toast.copied')}
	copyFailedToast={m('org.emailIntake.toast.copyFailed')}
	doneLabel={m('org.emailIntake.rotated.done')}
	onclose={() => (rotatedIntakeAddress = null)}
/>

<style>
	/* Page-specific styling; shared design-system CSS lives in app.css. */
	/* A <fieldset> for the read-only mode's native `disabled` cascade — the UA
	   border/padding/margin have to be reset so it lays out exactly as the
	   <div> it replaced. `min-width: 0` stops the fieldset's default
	   min-content sizing forcing the page wider than its container. */
	/* Rail beside panel. One column on a phone, where the rail collapses to its
	   own disclosure (`ui/SettingsRail.svelte`) and sits above the panel.
	   `minmax(0, 1fr)` rather than `1fr` for the panel track: a grid item's
	   default `min-width: auto` is its CONTENT width, so the widest form in any
	   panel — the ERP credential grid — would push the track past the viewport
	   and scroll the document sideways (WCAG 1.4.10), which is the same trap
	   `.sections`' own `min-width: 0` is there for. */
	.settings-layout {
		display: grid;
		/* Explicit, and `minmax(0, …)` in the ONE-column case too, not just in
		   the two-column rule below. An implicit grid column is auto-sized and a
		   grid item's default `min-width: auto` is its CONTENT width, so the
		   widest panel pushed the document 43px past a 320px viewport — a real
		   WCAG 1.4.10 failure, caught by `tests-e2e/a11y/reflow.spec.ts`.
		   `/organization` only escaped it because its `.sections` fieldset
		   already carried `min-width: 0` for an unrelated reason, which is
		   exactly the kind of accident not to rely on. */
		grid-template-columns: minmax(0, 1fr);
		gap: 20px;
	}

	@media (min-width: 1024px) {
		.settings-layout {
			grid-template-columns: 200px minmax(0, 1fr);
			gap: 28px;
			/* Not `stretch`: the rail is sticky, and a stretched grid item is as
			   tall as the row, which leaves it nothing to stick within. */
			align-items: start;
		}

	}

	.sections {
		display: flex;
		flex-direction: column;
		gap: 16px;
		border: 0;
		padding: 0;
		margin: 0;
		min-width: 0;
	}

	/* Non-admins get the page read-only rather than a form whose every Save
	   403s. Informational, not an error — the muted tint, not danger. */
	.readonly-banner {
		margin: 0 0 16px;
		padding: 10px 12px;
		border-radius: 6px;
		font-size: 0.85rem;
		background: var(--muted-tint);
		color: var(--muted-on-tint);
	}

	.card {
		background: var(--surface);
		border: 1px solid var(--border);
		border-radius: 8px;
		padding: 20px 24px;
	}

	/* `:global(.card)`: the intro snippets (`customDomainsIntro`,
	   `residencyIntro`) render this page's <h2> inside a panel component's
	   card, which carries the component's scope, not this page's. */
	:global(.card) h2 {
		font-size: 1rem;
		font-weight: 600;
		margin: 0 0 4px;
	}

	.card-hint {
		font-size: 0.82rem;
		color: var(--text-muted);
		margin: 0 0 14px;
	}
</style>
