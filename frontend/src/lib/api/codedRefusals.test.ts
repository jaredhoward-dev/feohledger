/**
 * The coded money-path / MFA refusals (`backend/app/api/refusals.py::
 * coded_refusal`) are stated in the reader's language from their code and
 * params, and anything this build cannot state completely degrades to `null`
 * so the caller renders the server's English `message`.
 */
import { readFileSync, readdirSync, statSync } from 'node:fs';
import { join } from 'node:path';
import { afterEach, describe, expect, it } from 'vitest';
import { voidCardOutcomeLabelKey } from '#lib/types/payment.ts';
import { en as enMain } from '../i18n/locales/en';
import { enRefusal } from '../i18n/locales/refusal/en';
import { EN_ALL } from '#lib/i18n/allMessages.ts';
import { messages as deMain } from '../i18n/locales/de';
import { messages as deRefusal } from '../i18n/locales/refusal/de';
import { messages as frMain } from '../i18n/locales/fr';
import { messages as frRefusal } from '../i18n/locales/refusal/fr';
import { messages as esMain } from '../i18n/locales/es';
import { messages as esRefusal } from '../i18n/locales/refusal/es';
import { messages as ptBRMain } from '../i18n/locales/pt-BR';
import { messages as ptBRRefusal } from '../i18n/locales/refusal/pt-BR';
import { messages as jaMain } from '../i18n/locales/ja';
import { messages as jaRefusal } from '../i18n/locales/refusal/ja';
// The vendors slice (decisions §893): a refusal names the vendor dialog's own
// section heading, which lives there, so each locale's dict carries it too.
import { enVendors } from '../i18n/locales/vendors/en';
import { messages as deVendors } from '../i18n/locales/vendors/de';
import { messages as frVendors } from '../i18n/locales/vendors/fr';
import { messages as esVendors } from '../i18n/locales/vendors/es';
import { messages as ptBRVendors } from '../i18n/locales/vendors/pt-BR';
import { messages as jaVendors } from '../i18n/locales/vendors/ja';
import { interpolate } from '../i18n/interpolate';
import { setActiveFormatLocale } from '../i18n/formatLocale';
import type { MessageKey } from '../i18n/messages';
import { OPEN_RECORD_KINDS } from '#lib/utils/accountPrivacy.ts';
import { AUTH_REFUSAL_CODES } from './authRefusals';
import {
	CODED_REFUSAL_CODES,
	INVOICE_REQUIRED_FIELDS_MISSING,
	INVOICE_STALE_APPROVAL,
	INVOICE_STALE_EDIT,
	PLAN_FEATURE_REQUIRED,
	RATE_LIMITED,
	SIGNUP_EMAIL_HAS_WORKSPACE,
	codedRefusalText,
	localizeApiDetail,
	openRecordLinks,
	refusalField
} from './codedRefusals';

// The refusal sentences are a catalogue slice (i18n/catalogues.ts); the app
// reads both through `m()`, so the tests read them together.
const en = { ...enMain, ...enRefusal, ...enVendors };
const de = { ...deMain, ...deRefusal, ...deVendors };
const fr = { ...frMain, ...frRefusal, ...frVendors };
const es = { ...esMain, ...esRefusal, ...esVendors };
const ptBR = { ...ptBRMain, ...ptBRRefusal, ...ptBRVendors };
const ja = { ...jaMain, ...jaRefusal, ...jaVendors };
/** A key of the main catalogue or the refusal slice: what these tests index. */
type RefusalTestKey = keyof typeof en;

const translator =
	(messages: Record<string, string>, locale: string) =>
	(key: MessageKey, params?: Record<string, string | number>) =>
		interpolate(messages[key], params, locale);

const enT = translator(en, 'en');
/** A catalogue sentence as the reader sees it: `{supportEmail}` filled in. */
const filled = (s: string) => interpolate(s);
const deT = translator(de, 'de');

afterEach(() => setActiveFormatLocale(undefined));

/** Shaped exactly as `coded_refusal` serializes. */
function detail(code: string, params: Record<string, unknown> = {}, message = 'server English') {
	return { code, message, params };
}

/** The params `review._enforce_approval_thresholds._gate_params` sends. */
function gateParams(overrides: Record<string, unknown> = {}) {
	return {
		amount: '12000.00',
		currency: 'USD',
		limit: '10000.00',
		limit_currency: 'USD',
		recent_spend: null,
		aggregate_amount: null,
		window_days: null,
		expressible: true,
		measured_amount: null,
		...overrides
	};
}

/** Every Python source file under `backend/app/`, read once. */
const BACKEND_SOURCES: string[] = (() => {
	const appDir = new URL('../../../../backend/app/', import.meta.url).pathname;
	const files: string[] = [];
	const walk = (dir: string) => {
		for (const name of readdirSync(dir)) {
			const full = join(dir, name);
			if (statSync(full).isDirectory()) walk(full);
			else if (name.endsWith('.py')) files.push(full);
		}
	};
	walk(appDir);
	return files.map((f) => readFileSync(f, 'utf8'));
})();

/**
 * Every code the backend passes to `coded_refusal(...)`: an inline literal, or
 * a module constant (`NAME = "code"`, imported or not, `module.NAME` too),
 * resolved by name across `backend/app` — the names are unique there, and an
 * ambiguous one fails rather than guessing. A code chosen at run time (a
 * variable holding one of several) is not seen; those families keep their own
 * reverse pins (vendor merge, the state machine, the ERP gate).
 */
function backendRefusalCodes(): Set<string> {
	const constants = new Map<string, Set<string>>();
	for (const src of BACKEND_SOURCES) {
		for (const [, name, value] of src.matchAll(
			/^([A-Z][A-Z0-9_]*)(?:: [^=\n]+)? = "([a-z][a-z0-9_]*)"$/gm
		)) {
			if (!constants.has(name)) constants.set(name, new Set());
			constants.get(name)!.add(value);
		}
	}
	const codes = new Set<string>();
	for (const src of BACKEND_SOURCES) {
		for (const [, arg] of src.matchAll(/\bcoded_refusal\(\s*("[a-z][a-z0-9_]*"|[A-Za-z_][\w.]*)/g)) {
			if (arg.startsWith('"')) {
				codes.add(arg.slice(1, -1));
				continue;
			}
			const name = arg.split('.').pop()!;
			if (!/^[A-Z][A-Z0-9_]*$/.test(name)) continue; // a run-time variable
			const values = constants.get(name);
			expect(values?.size, `coded_refusal(${arg}) resolves to one code`).toBe(1);
			codes.add([...values!][0]);
		}
	}
	return codes;
}

/**
 * Backend refusal codes the transport registry deliberately does not state,
 * each with the reason. A code belongs here only if no browser shows its
 * `message` through `api.ts` — a page that branches on it and states its own
 * copy, a parser of its own, or a caller that is never a browser.
 */
const NOT_STATED_BY_THE_REGISTRY: Record<string, string> = {
	sso_only_idp_unresolved: 'stated by api/ssoRefusal.ts on the SSO panel, which names each field',
	android_release_not_published:
		'the public download page reads it by status (utils/androidRelease.ts) and states its own copy',
	android_release_unavailable:
		'the public download page reads it by status (utils/androidRelease.ts) and states its own copy',
	admin_password_field_removed:
		'answers only a client that still sends the removed `password` field; this build never sends it',
	commerce_secret_in_settings:
		'answers only a caller that puts a secret in the settings body; the commerce panel sends secrets to the credentials route',
	credit_memo_discount_offer_invalid:
		'the discount-offer link is an API affordance with no screen (api/credit_memos.py)',
	credentials_unavailable:
		'the ERP company pick: stated by the ERP panel from types/erpConnection.ts PICK_REFUSAL_KEYS',
	erp_pick_expired:
		'the ERP company pick: stated by the ERP panel from types/erpConnection.ts PICK_REFUSAL_KEYS',
	erp_pick_unknown_company:
		'the ERP company pick: stated by the ERP panel from types/erpConnection.ts PICK_REFUSAL_KEYS',
	erp_connect_platform_host:
		'the ERP panel branches on it (CONNECT_FROM_PLATFORM_HOST) and links the platform host instead',
	role_not_permitted:
		'an action verdict about the reader\'s role: the control is hidden, never explained (api/actionVerdicts.ts)',
	session_renewal_refused:
		'the session keepers branch on it and end the session (stores/sessionKeeper.svelte.ts)',
	token_tenant_mismatch:
		'the transport branches on it and offers the right workspace (api/sessionRejection.ts)'
};

describe('the registry pins the backend', () => {
	it('every code it states is a literal the backend actually emits', () => {
		// Read the backend source rather than re-typing the list: a code renamed
		// on the server leaves a dead entry here, and this fails naming it.
		const source = BACKEND_SOURCES.join('\n');
		for (const code of CODED_REFUSAL_CODES) {
			expect(source, `backend emits no "${code}"`).toContain(`"${code}"`);
		}
	});

	it('every code the backend refuses with is stated here, or declared not shown', () => {
		// The reverse of the pin above: a new `coded_refusal` code with no entry
		// reaches every reader as the server's English. A sentence for each
		// stated code in all six locales is held by the `MessageKey` typing of
		// the builders plus i18n/messages_parity.test.ts.
		const stated = new Set([...CODED_REFUSAL_CODES, ...AUTH_REFUSAL_CODES]);
		const missing = [...backendRefusalCodes()]
			.filter((code) => !stated.has(code) && !(code in NOT_STATED_BY_THE_REGISTRY))
			.sort();
		expect(missing, 'add a codedRefusals.ts entry, or a reason to NOT_STATED_BY_THE_REGISTRY').toEqual([]);
	});

	it('the not-stated list holds no code the backend no longer raises, and none it states', () => {
		const raised = backendRefusalCodes();
		for (const code of Object.keys(NOT_STATED_BY_THE_REGISTRY)) {
			expect(raised.has(code), `"${code}" is no longer raised`).toBe(true);
			expect(CODED_REFUSAL_CODES, `"${code}" is stated after all`).not.toContain(code);
		}
	});

	it('the exception codes are the ones /bulk/resolve reports per row', () => {
		expect(CODED_REFUSAL_CODES).toContain('segregation_raiser');
		expect(CODED_REFUSAL_CODES).toContain('segregation_implicated');
		expect(CODED_REFUSAL_CODES).toContain('segregation_approver');
	});
});

describe('codedRefusalText', () => {
	it.each([
		['approval_segregation', 'refusal.approvalSegregation'],
		['approval_segregation_receiver', 'refusal.approvalSegregationReceiver'],
		['approval_segregation_inspector', 'refusal.approvalSegregationInspector'],
		['expense_report_approval_segregation', 'refusal.expenseReportApprovalSegregation'],
		['expense_preapproval_segregation', 'refusal.expensePreapprovalSegregation'],
		['exception_not_erp_paid_report', 'refusal.exceptionNotErpPaidReport'],
		['admin_password_reset_self', 'refusal.adminPasswordResetSelf'],
		['approval_level_reuse', 'refusal.approvalLevelReuse'],
		['approval_not_named_approver', 'refusal.approvalNotNamedApprover'],
		['approval_max_amount_misconfigured', 'refusal.approvalMaxMisconfigured'],
		['segregation_raiser', 'refusal.exceptionSegregationRaiser'],
		['segregation_implicated', 'refusal.exceptionSegregationImplicated'],
		['segregation_approver', 'refusal.exceptionSegregationApprover'],
		['credit_memo_vendor_mismatch', 'refusal.creditMemoVendorMismatch'],
		['credit_memo_vendor_unresolved', 'refusal.creditMemoVendorUnresolved'],
		['credit_memo_entity_mismatch', 'refusal.creditMemoEntityMismatch'],
		['credit_memo_currency_mismatch', 'refusal.creditMemoCurrencyMismatch'],
		['credit_memo_payment_released', 'refusal.creditMemoPaymentReleased'],
		['credit_memo_live_card', 'refusal.creditMemoLiveCard'],
		['discount_offer_invoice_currency_unknown', 'refusal.discountOfferInvoiceCurrencyUnknown'],
		['invoice_currency_has_payments', 'refusal.invoiceCurrencyHasPayments'],
		['invoice_amounts_have_payments', 'refusal.invoiceAmountsHavePayments'],
		['invoice_payee_has_payments', 'refusal.invoicePayeeHasPayments'],
		['discount_offer_invoice_currency_mismatch', 'refusal.discountOfferInvoiceCurrencyMismatch'],
		['discount_tiers_invalid', 'refusal.discountTiersInvalid'],
		['discount_offer_vendor_currency_required', 'refusal.discountOfferVendorCurrencyRequired'],
		['discount_bulk_no_open_invoices', 'refusal.discountBulkNoOpenInvoices'],
		['discount_bulk_currency_unknown', 'refusal.discountBulkCurrencyUnknown'],
		['discount_bulk_currencies_mixed', 'refusal.discountBulkCurrenciesMixed'],
		['discount_offer_no_capturable_tier', 'refusal.discountOfferNoCapturableTier'],
		['discount_offer_tier_unavailable', 'refusal.discountOfferTierUnavailable'],
		['discount_offer_decline_window_closed', 'refusal.discountOfferDeclineWindowClosed'],
		['organization_home_currency_invalid', 'refusal.organizationHomeCurrencyInvalid'],
		[INVOICE_STALE_EDIT, 'refusal.invoiceStaleEdit'],
		[INVOICE_STALE_APPROVAL, 'refusal.invoiceStaleApproval'],
		['mfa_code_invalid', 'refusal.mfaCodeInvalid'],
		['mfa_email_code_invalid', 'refusal.mfaEmailCodeInvalid'],
		['password_needs_uppercase', 'refusal.passwordNeedsUppercase'],
		['password_needs_lowercase', 'refusal.passwordNeedsLowercase'],
		['password_needs_digit', 'refusal.passwordNeedsDigit'],
		['mfa_challenge_invalid', 'refusal.mfaChallengeInvalid'],
		['passkey_registration_failed', 'refusal.passkeyRegistrationFailed'],
		['sso_session_expired', 'refusal.ssoSessionExpired'],
		['sso_login_rejected', 'refusal.ssoLoginRejected'],
		['sso_token_invalid', 'refusal.ssoTokenInvalid'],
		['sso_link_expired', 'refusal.ssoLinkExpired'],
		['payment_run_awaiting_cfo', 'refusal.paymentRunAwaitingCfo'],
		['payment_cfo_required', 'refusal.paymentCfoRequired'],
		['erp_not_connected', 'erpRefusal.notConnected'],
		['invoice_due_before_date', 'refusal.invoiceDueBeforeDate'],
		['sso_email_in_other_workspace', 'refusal.ssoEmailInOtherWorkspace'],
		['sso_account_inactive', 'refusal.ssoAccountInactive'],
		['sso_email_domain_blocked', 'refusal.ssoEmailDomainBlocked'],
		['sso_email_unusable', 'refusal.ssoEmailUnusable'],
		['sso_email_unverified', 'refusal.ssoEmailUnverified'],
		['mfa_unavailable', 'refusal.mfaUnavailable'],
		['saml_login_unverified', 'refusal.samlLoginUnverified'],
		['saml_not_configured', 'refusal.samlNotConfigured'],
		['email_in_this_workspace', 'refusal.emailInThisWorkspace'],
		['email_in_other_workspace', 'refusal.emailInOtherWorkspace'],
		['email_check_throttled', 'refusal.emailCheckThrottled'],
		['set_password_link_unavailable', 'refusal.setPasswordLinkUnavailable'],
		['set_password_email_failed', 'refusal.setPasswordEmailFailed'],
		['workspace_close_confirmation_mismatch', 'refusal.workspaceCloseConfirmationMismatch'],
		['workspace_close_in_progress', 'refusal.workspaceCloseInProgress'],
		['workspace_close_audit_unavailable', 'refusal.workspaceCloseAuditUnavailable'],
		['workspace_close_incomplete', 'refusal.workspaceCloseIncomplete'],
		['workspace_close_actor_not_admin', 'refusal.workspaceCloseActorNotAdmin'],
		['credential_block_unopenable', 'refusal.credentialBlockUnopenable'],
		['card_webhook_secret_format', 'refusal.cardWebhookSecretFormat'],
		['catalog_not_punchout', 'refusal.punchoutNotPunchout'],
		['catalog_inactive', 'refusal.punchoutCatalogInactive'],
		['no_punchout_url', 'refusal.punchoutNoUrl'],
		['punchout_not_configured', 'refusal.punchoutNotConfigured'],
		['punchout_provider_not_configured', 'refusal.punchoutProviderUnavailable'],
		['punchout_secret_host_unbound', 'refusal.punchoutSecretHostUnbound'],
		['punchout_secret_host_mismatch', 'refusal.punchoutSecretHostMismatch'],
		['invalid_cart_currency', 'refusal.punchoutCartCurrency'],
		['mixed_cart_currency', 'refusal.punchoutCartMixed'],
		['invalid_cart_line', 'refusal.punchoutCartLine'],
		['unreadable_cart', 'refusal.punchoutCartUnreadable'],
		['punchout_cart_not_returned', 'refusal.punchoutCartNotReturned'],
		['punchout_session_not_open', 'refusal.punchoutSessionNotOpen'],
		['catalog_has_punchout_sessions', 'refusal.catalogHasPunchoutSessions'],
		['catalog_items_in_use', 'refusal.catalogItemsInUse'],
		['catalog_item_in_use', 'refusal.catalogItemInUse'],
		['punchout_test_not_signed', 'refusal.punchoutTestNotSigned'],
		['punchout_test_wrong_signature', 'refusal.punchoutTestWrongSignature'],
		['punchout_test_too_large', 'refusal.punchoutTestTooLarge'],
		['punchout_test_cookie_mismatch', 'refusal.punchoutTestCookieMismatch'],
		['punchout_test_secret_not_set', 'refusal.punchoutTestSecretNotSet'],
		['signup_slug_held', 'refusal.signupSlugHeld'],
		['expense_report_not_owner', 'refusal.expenseReportNotOwner'],
		['expense_report_self_reject', 'refusal.expenseReportSelfReject'],
		['card_txn_already_matched', 'refusal.cardTxnAlreadyMatched'],
		['card_txn_not_matched', 'refusal.cardTxnNotMatched'],
		['card_txn_matched_not_ignorable', 'refusal.cardTxnMatchedNotIgnorable'],
		['card_txn_already_ignored', 'refusal.cardTxnAlreadyIgnored'],
		['status_sync_off', 'refusal.statusSyncOff'],
		['status_sync_unsupported', 'refusal.statusSyncUnsupported'],
		['status_sync_needs_reconnect', 'refusal.statusSyncNeedsReconnect'],
		['owner_transfer_target_held', 'refusal.ownerTransferTargetHeld'],
		['member_not_found', 'refusal.memberNotFound'],
		['rehome_owner_unconfirmed', 'refusal.rehomeOwnerUnconfirmed'],
		['rehome_not_partner_member', 'refusal.rehomeNotPartnerMember'],
		['rehome_ownership_claimed', 'refusal.rehomeOwnershipClaimed'],
		['rehome_partner_not_ended', 'refusal.rehomePartnerNotEnded'],
		['billing_provider_unavailable', 'refusal.billingProviderUnavailable'],
		['payment_method_required', 'refusal.paymentMethodRequired'],
		['billing_payment_declined', 'refusal.billingPaymentDeclined'],
		['billing_not_configured', 'refusal.billingNotConfigured'],
		['plan_change_in_progress', 'refusal.planChangeInProgress'],
		['plan_change_preview_stale', 'refusal.planChangePreviewStale'],
		['scheduled_change_already_due', 'refusal.scheduledChangeAlreadyDue'],
		['setup_intent_not_found', 'refusal.setupIntentNotFound'],
		['setup_intent_incomplete', 'refusal.setupIntentIncomplete'],
		['user_roles_required', 'refusal.userRolesRequired'],
		['bank_details_invalid', 'refusal.bankDetailsInvalid']
	] as [string, RefusalTestKey][])('%s is the fixed sentence %s', (code, key) => {
		expect(codedRefusalText(code, {}, deT)).toBe(filled(de[key]));
	});

	it('states the upgrade decline (a 402) as its own sentence, not the plan-feature gate', () => {
		// Both refusals are 402s; the registry keys on the code, so a declined
		// card never reads as "your plan does not include this feature".
		const declined = localizeApiDetail(
			detail('billing_payment_declined', {}, 'Your card was declined.'),
			deT
		);
		expect(declined).toBe(de['refusal.billingPaymentDeclined']);
		expect(declined).not.toBe(
			localizeApiDetail(detail(PLAN_FEATURE_REQUIRED, { feature: 'public_api' }), deT)
		);
	});

	it('states a refused company-profile field by the field it names', () => {
		expect(
			codedRefusalText('organization_company_field_invalid', { field: 'country_code' }, deT)
		).toBe(de['refusal.organizationCompanyFieldInvalid.countryCode']);
		expect(codedRefusalText('organization_company_field_invalid', { field: 'email' }, deT)).toBe(
			de['refusal.organizationCompanyFieldInvalid.email']
		);
		// An unknown field falls back to the server's sentence.
		expect(codedRefusalText('organization_company_field_invalid', { field: 'x' }, deT)).toBeNull();
		expect(codedRefusalText('organization_company_field_invalid', {}, deT)).toBeNull();
	});

	it('states a refused device-session limit with its ceiling', () => {
		expect(
			codedRefusalText(
				'organization_device_sessions_invalid',
				{ field: 'idle_days', max_days: 30 },
				deT
			)
		).toBe(de['refusal.organizationDeviceSessionsInvalid.limit'].replace('{max}', '30'));
		expect(codedRefusalText('organization_device_sessions_invalid', { field: 'device_sessions' }, deT)).toBe(
			de['refusal.organizationDeviceSessionsInvalid.shape']
		);
		// A limit without its ceiling, or an unknown field, falls back to the server's sentence.
		expect(codedRefusalText('organization_device_sessions_invalid', { field: 'idle_days' }, deT)).toBeNull();
		expect(codedRefusalText('organization_device_sessions_invalid', { field: 'x' }, deT)).toBeNull();
	});

	it('states a too-short password with its minimum, and only with one', () => {
		expect(codedRefusalText('password_too_short', { min_length: 12 }, deT)).toBe(
			de['refusal.passwordTooShort'].replace('{min}', '12')
		);
		expect(codedRefusalText('password_too_short', {}, deT)).toBeNull();
		expect(codedRefusalText('password_too_short', { min_length: '12' }, deT)).toBeNull();
	});

	it('states a refused billing-drift threshold with its range, in the reader\'s digits', () => {
		setActiveFormatLocale('de');
		try {
			expect(
				codedRefusalText(
					'billing_drift_threshold_invalid',
					{ field: 'charge_match_similarity', min: 0, max: 1.5 },
					deT
				)
			).toBe(de['refusal.billingDriftThresholdInvalid'].replace('{min}', '0').replace('{max}', '1,5'));
		} finally {
			setActiveFormatLocale(null);
		}
		expect(codedRefusalText('billing_drift_threshold_invalid', { field: 'x' }, deT)).toBeNull();
	});

	it('states how many decimals a close-readiness threshold may have', () => {
		const say = (places: number) =>
			codedRefusalText('close_materiality_places', { currency: 'XYZ', places }, enT);
		expect(say(0)).toBe('An amount in XYZ can have no decimal places.');
		expect(say(2)).toBe('An amount in XYZ can have at most 2 decimal places.');
		expect(codedRefusalText('close_materiality_places', { currency: 'XYZ' }, enT)).toBeNull();
	});

	it('states a refused workspace closure only when it can read the blockers', () => {
		expect(
			codedRefusalText('workspace_close_refused', { blockers: ['payments'] }, deT)
		).toBe(filled(de['refusal.workspaceCloseRefused']));
		expect(codedRefusalText('workspace_close_refused', {}, deT)).toBeNull();
		expect(codedRefusalText('workspace_close_refused', { blockers: [1] }, deT)).toBeNull();
	});

	it('states an incomplete ERP listing by why it stopped', () => {
		const provider = 'QuickBooks Online';
		expect(
			codedRefusalText('erp_listing_incomplete', { provider, gap: 'fetch_failed' }, enT)
		).toBe(
			'QuickBooks Online could not be read in full, so nothing was synced. Try again in a few minutes.'
		);
		expect(codedRefusalText('erp_listing_incomplete', { provider, gap: 'truncated' }, enT)).toBe(
			'QuickBooks Online has more records than one sync can read, so nothing was synced. Contact support (support@feohledger.com).'
		);
		// A gap this build does not know → the server's sentence.
		expect(codedRefusalText('erp_listing_incomplete', { provider, gap: 'other' }, enT)).toBeNull();
	});

	it('says what a partly-read streamed listing already updated (decisions §615)', () => {
		const provider = 'Xero';
		const failed = codedRefusalText(
			'erp_listing_incomplete',
			{ provider, gap: 'fetch_failed', pages_applied: 2 },
			enT
		);
		expect(failed).toBe(
			'Xero could not be read in full, so only records already linked on the 2 pages read were updated; nothing was linked, created or unlinked. Try again in a few minutes.'
		);
		expect(failed).not.toContain('nothing was synced');
		expect(
			codedRefusalText(
				'erp_listing_incomplete',
				{ provider, gap: 'truncated', pages_applied: 1 },
				enT
			)
		).toBe(
			'Xero has more records than one sync can read, so only records already linked on the 1 page read were updated; nothing was linked, created or unlinked. Contact support (support@feohledger.com).'
		);
		// German plural, through the same mapping.
		expect(
			codedRefusalText(
				'erp_listing_incomplete',
				{ provider, gap: 'fetch_failed', pages_applied: 3 },
				deT
			)
		).toContain('den 3 gelesenen Seiten');
		// A zero / malformed count is the one-shot sentence; an unknown gap
		// with pages applied falls back to the server's sentence.
		expect(
			codedRefusalText('erp_listing_incomplete', { provider, gap: 'fetch_failed', pages_applied: 0 }, enT)
		).toContain('nothing was synced');
		expect(
			codedRefusalText('erp_listing_incomplete', { provider, gap: 'fetch_failed', pages_applied: '2' }, enT)
		).toContain('nothing was synced');
		expect(
			codedRefusalText('erp_listing_incomplete', { provider, gap: 'other', pages_applied: 2 }, enT)
		).toBeNull();
	});

	it('points a sign-in on the wrong workspace at the account’s own workspace by host only', () => {
		const url = 'https://example.feohledger.com/login?email=a%40b.c';
		const text = codedRefusalText('wrong_workspace', { sign_in_url: url }, enT);
		expect(text).toBe(
			'This account belongs to another workspace, example.feohledger.com. Sign in there instead.'
		);
		// The link is the page's button; the sentence never repeats the URL,
		// its query string or the (percent-encoded) address in it.
		expect(text).not.toContain('?email=');
		expect(text).not.toContain('a%40b.c');
		expect(text).not.toContain('https://');
		// A port stays: on a laptop the workspace is `acme.localhost:7777`.
		expect(
			codedRefusalText('wrong_workspace', { sign_in_url: 'http://acme.localhost:7777/login' }, enT)
		).toBe('This account belongs to another workspace, acme.localhost:7777. Sign in there instead.');
		const noLink =
			"This account belongs to a different workspace. Sign in on that workspace's own page.";
		expect(codedRefusalText('wrong_workspace', { sign_in_url: null }, enT)).toBe(noLink);
		// Not an http(s) URL → nothing from it is named.
		expect(codedRefusalText('wrong_workspace', { sign_in_url: 'javascript:alert(1)' }, enT)).toBe(
			noLink
		);
		expect(codedRefusalText('wrong_workspace', { sign_in_url: 'not a url' }, enT)).toBe(noLink);
	});

	it('introduces the list when a wrong-workspace refusal names workspaces to choose from', () => {
		const choose =
			"Your account isn't in this workspace. It belongs to the workspaces below. Choose one to sign in there.";
		const workspaces = [
			{ name: 'Acme Corp', sign_in_url: 'https://acme.feohledger.com/login' },
			{ name: 'Globex', sign_in_url: 'https://globex.feohledger.com/login' }
		];
		const text = codedRefusalText('wrong_workspace', { sign_in_url: null, workspaces }, enT);
		expect(text).toBe(choose);
		// The names and links are the page's list, never the sentence's.
		expect(text).not.toContain('Acme');
		expect(text).not.toContain('https://');
		// An empty list, or one with nothing that can be linked, is today's notice.
		const noLink =
			"This account belongs to a different workspace. Sign in on that workspace's own page.";
		expect(codedRefusalText('wrong_workspace', { sign_in_url: null, workspaces: [] }, enT)).toBe(
			noLink
		);
		expect(
			codedRefusalText(
				'wrong_workspace',
				{ sign_in_url: null, workspaces: [{ name: 'X', sign_in_url: 'javascript:alert(1)' }] },
				enT
			)
		).toBe(noLink);
		// One membership keeps the single link (decisions §288): `workspaces` is
		// always present, and empty there.
		expect(
			codedRefusalText(
				'wrong_workspace',
				{ sign_in_url: 'https://acme.feohledger.com/login', workspaces: [] },
				enT
			)
		).toBe('This account belongs to another workspace, acme.feohledger.com. Sign in there instead.');
	});

	it('points a signup for an address that has an account at that workspace', () => {
		const url = 'https://example-co.feohledger.com/login?email=a%40example.com';
		expect(codedRefusalText(SIGNUP_EMAIL_HAS_WORKSPACE, { sign_in_url: url }, enT)).toBe(
			`This email address already has a FeohLedger workspace. Sign in at ${url}.`
		);
		expect(codedRefusalText(SIGNUP_EMAIL_HAS_WORKSPACE, { sign_in_url: null }, enT)).toBe(
			"This email address already has a FeohLedger workspace. Sign in on your workspace's own page."
		);
		// Stated in the reader's language, the link carried through verbatim.
		expect(codedRefusalText(SIGNUP_EMAIL_HAS_WORKSPACE, { sign_in_url: url }, deT)).toBe(
			de['refusal.signupEmailHasWorkspace'].replace('{url}', url)
		);
		// The transport localizes it the same way from the raw `detail`.
		expect(
			localizeApiDetail(
				{
					code: SIGNUP_EMAIL_HAS_WORKSPACE,
					message: 'server English',
					params: { sign_in_url: url }
				},
				enT
			)
		).toBe(`This email address already has a FeohLedger workspace. Sign in at ${url}.`);
	});

	it('states the CFO gate with both figures in their own currencies', () => {
		setActiveFormatLocale('en-US');
		const out = codedRefusalText(
			'approval_cfo_required',
			gateParams({ amount: '9000.00', currency: 'GBP', measured_amount: '11403.00' }),
			enT
		);
		expect(out).toBe(
			'Invoice amount £9,000.00 exceeds $10,000.00. CFO approval required. ' +
				'Measured as $11,403.00 — the limit is set in USD.'
		);
	});

	it('formats the figures for the reader, not the server', () => {
		setActiveFormatLocale('de-DE');
		const out = codedRefusalText('approval_max_amount_exceeded', gateParams(), deT) ?? '';
		expect(out).toContain('12.000,00');
		expect(out).toContain('10.000,00');
		expect(out).not.toContain('server English');
	});

	it('carries the structuring note, pluralised', () => {
		setActiveFormatLocale('en-US');
		const params = gateParams({
			amount: '4000.00',
			recent_spend: '7000.00',
			aggregate_amount: '11000.00',
			window_days: 30
		});
		const out = codedRefusalText('approval_cfo_required', params, enT) ?? '';
		expect(out).toContain('combined with $7,000.00');
		expect(out).toContain('(last 30 days)');
		expect(out).toContain('it totals $11,000.00.');
		expect(codedRefusalText('approval_cfo_required', { ...params, window_days: 1 }, enT)).toContain(
			'(last 1 day)'
		);
	});

	it('states a mixed-currency window in structuring_currency, not the invoice currency', () => {
		setActiveFormatLocale('en-US');
		const out =
			codedRefusalText(
				'approval_cfo_required',
				gateParams({
					amount: '4000.00',
					currency: 'GBP',
					recent_spend: '7620.00',
					aggregate_amount: '12700.00',
					window_days: 30,
					structuring_currency: 'USD'
				}),
				enT
			) ?? '';
		expect(out).toContain('£4,000.00');
		expect(out).toContain('combined with $7,620.00');
		expect(out).toContain('it totals $12,700.00.');
	});

	it('says an inexpressible invoice could not be measured, never a measured figure', () => {
		const out =
			codedRefusalText(
				'approval_cfo_required',
				gateParams({ expressible: false, measured_amount: null }),
				enT
			) ?? '';
		expect(out).toContain('could not be expressed in USD');
		expect(out).not.toContain('Measured as');
	});

	it('names the window, not the invoice, when a sibling could not be priced', () => {
		setActiveFormatLocale('en-US');
		const params = gateParams({
			amount: '100.00',
			limit: null,
			window_days: 30,
			structuring_inexpressible: true
		});
		const out = codedRefusalText('approval_cfo_required', params, enT) ?? '';
		expect(out).toContain('Another invoice from this vendor (last 30 days)');
		expect(out).toContain('could not be expressed in USD');
		expect(out).toContain('CFO approval required.');
		expect(out).not.toContain('This invoice could not be expressed');
		expect(out).not.toContain('exceeds');
		// A malformed window is no sentence at all, never a half-stated one.
		expect(
			codedRefusalText('approval_cfo_required', { ...params, window_days: null }, enT)
		).toBeNull();
	});

	it('states a code-less invoice bare, never in a borrowed currency', () => {
		setActiveFormatLocale('en-US');
		const out =
			codedRefusalText(
				'approval_cfo_required',
				gateParams({
					amount: '4000.00',
					currency: null,
					recent_spend: '7000.00',
					aggregate_amount: '11000.00',
					window_days: 30
				}),
				enT
			) ?? '';
		expect(out).toContain('Invoice amount 4,000.00 exceeds $10,000.00.');
		expect(out).toContain('combined with 7,000.00');
		expect(out).toContain('it totals 11,000.00.');
	});

	it('a malformed CFO threshold names the configured limit', () => {
		const out = codedRefusalText('approval_cfo_required', gateParams({ limit: null }), enT);
		expect(out).toContain('exceeds the configured limit. CFO approval required.');
	});

	it('the max gate has no unknown-limit sentence — a null limit falls back', () => {
		expect(
			codedRefusalText('approval_max_amount_exceeded', gateParams({ limit: null }), enT)
		).toBeNull();
	});

	it('states the expense CFO gate, including the inexpressible total', () => {
		setActiveFormatLocale('en-US');
		const base = { currency: 'USD', limit: '5000.00', report_currency: 'EUR' };
		expect(codedRefusalText('expense_cfo_required', { ...base, amount: '6000.00' }, enT)).toBe(
			'Report total $6,000.00 exceeds $5,000.00. CFO approval required.'
		);
		expect(codedRefusalText('expense_cfo_required', { ...base, amount: null }, enT)).toContain(
			'(no rate from EUR)'
		);
		expect(
			codedRefusalText('expense_cfo_required', { ...base, amount: null, limit: null }, enT)
		).toContain('against the configured limit');
	});

	it('names a status by its label, and an unknown one verbatim', () => {
		expect(
			codedRefusalText('credit_memo_duplicate_number', { memo_number: 'CN-77' }, enT)
		).toContain('CN-77');
		expect(codedRefusalText('credit_memo_invoice_settled', { status: 'paid' }, enT)).toContain(
			`The invoice is ${EN_ALL['invoices.status.paid']}:`
		);
		expect(codedRefusalText('credit_memo_not_applicable', { status: 'void' }, enT)).toContain(
			EN_ALL['creditMemos.status.void']
		);
		expect(
			codedRefusalText('credit_memo_not_editable', { status: 'from_the_future' }, enT)
		).toContain('from_the_future');
	});

	it('names an offer, experiment or suggestion status by its label, and refuses without one', () => {
		expect(codedRefusalText('discount_offer_invoice_settled', { status: 'paid' }, enT)).toContain(
			EN_ALL['invoices.status.paid']
		);
		expect(codedRefusalText('discount_offer_not_open', { status: 'captured' }, enT)).toContain(
			EN_ALL['discounts.status.captured']
		);
		expect(codedRefusalText('experiment_not_startable', { status: 'concluded' }, enT)).toContain(
			EN_ALL['experiments.status.concluded']
		);
		expect(
			codedRefusalText('workflow_suggestion_not_dismissable', { status: 'applied' }, enT)
		).toContain(EN_ALL['adaptive.suggestions.status.applied']);
		expect(codedRefusalText('discount_offer_not_open', {}, enT)).toBeNull();
		expect(codedRefusalText('experiment_not_startable', {}, enT)).toBeNull();
	});

	it('counts the approvers a workflow edit names who are not members (decisions §868)', () => {
		expect(codedRefusalText('workflow_approver_not_member', { count: 1 }, enT)).toBe(
			'These steps name 1 approver who is not an active member of this workspace. Choose active members instead.'
		);
		expect(codedRefusalText('workflow_approver_not_member', { count: 2 }, enT)).toContain(
			'2 approvers who are not active members'
		);
		expect(codedRefusalText('workflow_approver_not_member', {}, enT)).toBeNull();
	});

	it('names the running experiment when its arms name them (decisions §873)', () => {
		for (const [loc, catalogue] of Object.entries({ en, de, es, fr, ja, 'pt-BR': ptBR })) {
			const t = translator(catalogue as typeof en, loc);
			const text = codedRefusalText(
				'workflow_approver_not_member',
				{ count: 2, experiment: 'Faster sign-off' },
				t
			);
			expect(text, loc).toContain('Faster sign-off');
			expect(text, loc).toContain('2');
		}
	});

	it('names the step, level and field of an approval value that is not valid (decisions §883)', () => {
		const code = 'workflow_approval_invalid';
		for (const [loc, catalogue] of Object.entries({ en, de, es, fr, ja, 'pt-BR': ptBR })) {
			const t = translator(catalogue as typeof en, loc);
			const inLevel = codedRefusalText(
				code,
				{ step: 7, level: 3, field: 'required_approvals' },
				t
			);
			for (const part of ['7', '3', 'required_approvals']) {
				expect(inLevel, loc).toContain(part);
			}
			const inStep = codedRefusalText(code, { step: 7, level: null, field: 'approver_ids' }, t);
			for (const part of ['7', 'approver_ids']) expect(inStep, loc).toContain(part);
			// An invoice that keeps its own copy of the steps is entered again (§885).
			const frozen = { step: 7, level: null, field: 'approver_ids', way_out: 'reenter' };
			const again = codedRefusalText(code, frozen, t);
			expect(again, loc).toBe(
				(catalogue as typeof en)['refusal.workflowApprovalEnterAgain'].replace(
					'{problem}',
					inStep as string
				)
			);
			expect(codedRefusalText(code, { ...frozen, way_out: null }, t), loc).toBe(inStep);
			// Unless an admin can replace its steps where it stands (§945).
			const replaced = (catalogue as typeof en)['refusal.workflowApprovalReplaceSteps'];
			const wayOut = { way_out: 'replace_steps' };
			expect(codedRefusalText(code, { ...frozen, ...wayOut }, t), loc).toBe(
				replaced.replace('{problem}', inStep as string)
			);
			const cap = 'approval_max_amount_misconfigured';
			expect(codedRefusalText(cap, wayOut, t), loc).toBe(
				replaced.replace('{problem}', (catalogue as typeof en)['refusal.approvalMaxUnusable'])
			);
			expect(codedRefusalText(cap, { way_out: null }, t), loc).toBe(
				(catalogue as typeof en)['refusal.approvalMaxMisconfigured']
			);
			// The sentence names the button by the label it has in that language.
			expect(replaced, loc).toContain(
				(catalogue as typeof en)['invoices.modal.replaceSteps.open']
			);
		}
		expect(codedRefusalText(code, { level: 1, field: 'approver_ids' }, enT)).toBeNull();
		expect(codedRefusalText(code, { step: 1, level: 1 }, enT)).toBeNull();
	});

	it("says why an invoice's steps can't be replaced (decisions §945)", () => {
		const code = 'invoice_steps_no_replacement';
		for (const [loc, catalogue] of Object.entries({ en, de, es, fr, ja, 'pt-BR': ptBR })) {
			const t = translator(catalogue as typeof en, loc);
			const said = ['missing', 'no_approval', 'unreadable', 'no_approver'].map((reason) =>
				codedRefusalText(code, { reason }, t)
			);
			expect(new Set(said).size, loc).toBe(4);
			expect(said, loc).not.toContain(null);
			expect(codedRefusalText('invoice_steps_not_replaceable', {}, t), loc).toBeTruthy();
		}
		expect(codedRefusalText(code, { reason: 'other' }, enT)).toBeNull();
	});

	it('states what is wrong with approval levels nobody could complete (decisions §921)', () => {
		const together = { step: 7, levels: [2, 5] };
		const cases: [string, Record<string, unknown>, string[]][] = [
			['workflow_level_band_empty', { step: 7, level: 3 }, ['7', '3']],
			[
				'workflow_level_approvers_short',
				{ step: 7, level: 3, required: 9, people: 4 },
				['7', '3', '9', '4']
			],
			['workflow_levels_share_approvers', together, ['7', '2', '5']],
			['workflow_second_approval_step', { step: 7, first: 3 }, ['7', '3']],
			['workflow_levels_may_share_approvers', together, ['7', '2', '5']]
		];
		for (const [code, params, parts] of cases) {
			for (const [loc, catalogue] of Object.entries({ en, de, es, fr, ja, 'pt-BR': ptBR })) {
				const text = codedRefusalText(code, params, translator(catalogue as typeof en, loc));
				for (const part of parts) expect(text, `${code} ${loc}`).toContain(part);
			}
			expect(codedRefusalText(code, { step: 7 }, enT)).toBeNull();
		}
	});

	it.each([
		'workflow_parallel_approval_step', // decisions §944
		'workflow_step_not_run' // decisions §990
	])('names the step %s is about, in all six locales', (code) => {
		for (const [loc, catalogue] of Object.entries({ en, de, es, fr, ja, 'pt-BR': ptBR })) {
			const text = codedRefusalText(code, { step: 7 }, translator(catalogue as typeof en, loc));
			expect(text, loc).toContain('7');
		}
		expect(codedRefusalText(code, {}, enT)).toBeNull();
	});

	it('warns about a level open to everyone past the CFO limit, in all six locales (§940)', () => {
		const code = 'workflow_level_open_without_cfo';
		for (const [loc, catalogue] of Object.entries({ en, de, es, fr, ja, 'pt-BR': ptBR })) {
			const text = codedRefusalText(
				code,
				{ step: 7, level: 3 },
				translator(catalogue as typeof en, loc)
			);
			for (const part of ['7', '3', 'CFO']) expect(text, loc).toContain(part);
			expect(text, loc).not.toContain('{');
		}
		expect(codedRefusalText(code, { step: 7 }, enT)).toBeNull();
	});

	it("names an expense report's status by its label, and refuses without one", () => {
		expect(codedRefusalText('expense_report_not_draft', { status: 'submitted' }, enT)).toContain(
			EN_ALL['expenses.reports.status.submitted']
		);
		expect(
			codedRefusalText('expense_report_not_submitted', { status: 'approved' }, enT)
		).toContain(EN_ALL['expenses.reports.status.approved']);
		expect(codedRefusalText('expense_report_not_submitted', {}, enT)).toBeNull();
	});

	it("names an intake's or a requisition's status by its label, and refuses without one", () => {
		expect(codedRefusalText('intake_status_refused', { status: 'in_review' }, enT)).toContain(
			EN_ALL['intake.status.inReview']
		);
		expect(
			codedRefusalText('requisition_status_refused', { status: 'converted' }, enT)
		).toContain(EN_ALL['requisitions.status.converted']);
		expect(codedRefusalText('requisition_status_refused', { status: 'mystery' }, enT)).toContain(
			'mystery'
		);
		expect(codedRefusalText('intake_status_refused', {}, enT)).toBeNull();
	});

	it("names a contract's status in its lifecycle and delete refusals (decisions §507)", () => {
		expect(codedRefusalText('contract_status_refused', { status: 'expired', action: 'cancel' }, enT)).toContain(
			EN_ALL['contracts.status.expired']
		);
		expect(codedRefusalText('contract_delete_refused', { status: 'active' }, enT)).toContain(
			EN_ALL['contracts.status.active']
		);
		expect(codedRefusalText('contract_status_refused', { status: 'mystery' }, enT)).toContain('mystery');
		expect(codedRefusalText('contract_status_refused', {}, enT)).toBeNull();
		expect(codedRefusalText('contract_delete_refused', {}, enT)).toBeNull();
	});

	it("states a contract's locked figures, PO cap and taken PO number (round 61)", () => {
		expect(codedRefusalText('contract_figures_locked', { status: 'terminated', fields: ['total_value'] }, enT)).toContain(
			EN_ALL['contracts.status.terminated']
		);
		expect(codedRefusalText('contract_figures_locked', {}, enT)).toBeNull();
		const cap = codedRefusalText(
			'contract_po_cap_exceeded',
			{ limit: '100.00', committed: '60.00', requested: '40.01', currency: 'USD' },
			enT
		);
		expect(cap).toContain('40.01');
		expect(cap).toContain('100.00');
		expect(cap).toContain('60.00');
		// A figure with no currency to state it in is never given a borrowed one.
		expect(
			codedRefusalText('contract_po_cap_exceeded', { limit: '1.00', committed: '0', requested: '2.00', currency: null }, enT)
		).toBeNull();
		expect(codedRefusalText('contract_po_cap_unmeasurable', { currency: 'USD' }, enT)).toBe(
			EN_ALL['refusal.contractPoCapUnmeasurable']
		);
		expect(codedRefusalText('contract_po_number_taken', { po_number: 'PO-77' }, enT)).toContain('PO-77');
		expect(codedRefusalText('contract_po_number_taken', {}, enT)).toBeNull();
		expect(codedRefusalText('contract_po_request_key_reused', { po_number: 'PO-K3' }, enT)).toContain('PO-K3');
		expect(codedRefusalText('contract_po_request_key_reused', {}, enT)).toBeNull();
	});

	it('states a recurring generation that raised by its period', () => {
		const text = codedRefusalText('recurring_generation_failed', { period_key: '2026-03', error_class: 'RuntimeError' }, enT);
		expect(text).toContain('2026-03');
		// The class is for the audit trail, not the sentence.
		expect(text).not.toContain('RuntimeError');
		expect(codedRefusalText('recurring_generation_failed', {}, enT)).toBeNull();
	});

	it('says an invoice whose checks never settled was not saved', () => {
		expect(codedRefusalText('invoice_checks_unsettled', {}, enT)).toBe(
			EN_ALL['refusal.invoiceChecksUnsettled']
		);
	});

	it('states the masked-TIN refusal and the understated-1099 refusals by count', () => {
		expect(codedRefusalText('tax_id_masked', {}, enT)).toBe(EN_ALL['refusal.taxIdMasked']);
		const one = codedRefusalText('tax_1099_vendor_unconverted', { count: 1 }, enT);
		expect(one).toContain('1 completed payment to this vendor has');
		expect(codedRefusalText('tax_1099_vendor_unconverted', { count: 0 }, enT)).toBeNull();
		expect(codedRefusalText('tax_1099_vendor_unconverted', {}, enT)).toBeNull();
		const batch = codedRefusalText(
			'tax_1099_batch_unconverted',
			{ vendor_count: 2, payment_count: 3 },
			enT
		);
		expect(batch).toContain('2 1099-eligible vendors hold 3 completed payments');
		expect(
			codedRefusalText('tax_1099_batch_unconverted', { vendor_count: 2 }, enT)
		).toBeNull();
		expect(codedRefusalText('tax_1099_vendor_missing_tin', { vendor_count: 2 }, enT)).toContain(
			'2 vendors to be filed have no TIN on file'
		);
		expect(codedRefusalText('tax_1099_vendor_missing_tin', {}, enT)).toBeNull();
		expect(codedRefusalText('csv_tax_id_masked', {}, enT)).toBe(EN_ALL['refusal.csvTaxIdMasked']);
	});

	it('states each procurement delete refusal in its own sentence', () => {
		expect(codedRefusalText('intake_delete_converted', {}, enT)).toBe(
			EN_ALL['refusal.intakeDeleteConverted']
		);
		expect(codedRefusalText('requisition_delete_converted', {}, enT)).toBe(
			EN_ALL['refusal.requisitionDeleteConverted']
		);
		expect(codedRefusalText('requisition_delete_from_intake', {}, enT)).toBe(
			EN_ALL['refusal.requisitionDeleteFromIntake']
		);
	});

	it('says a requisition, not an invoice, when its requester or editor would approve it', () => {
		const text = codedRefusalText('requisition_approval_segregation', {}, enT);
		expect(text).toBe(EN_ALL['refusal.requisitionApprovalSegregation']);
		expect(text).toContain('requisition');
		expect(text).not.toContain('invoice');
		// The invoice code keeps its own sentence.
		expect(codedRefusalText('approval_segregation', {}, enT)).toContain('invoice');
	});

	describe('an approval-chain segregation conflict (decisions §606)', () => {
		const conflict = {
			chain_conflict: 'approval_chain_segregation_conflict',
			level: 'Finance sign-off'
		};
		const locales = { en, de, fr, es, 'pt-BR': ptBR, ja } as const;

		it('names the level and the remedy, in all six locales', () => {
			for (const [locale, messages] of Object.entries(locales)) {
				const t = translator(messages, locale);
				const text = codedRefusalText('approval_segregation', conflict, t);
				expect(text, locale).toBe(
					interpolate(
						messages['refusal.approvalSegregationChainConflict'],
						{ level: 'Finance sign-off' },
						locale
					)
				);
				expect(text, locale).toContain('Finance sign-off');
				expect(text, locale).not.toBe(codedRefusalText('approval_segregation', {}, t));
			}
			const english = codedRefusalText('approval_segregation', conflict, enT)!;
			// The remedy the `approval_chain_conflict` exception states.
			expect(english).toContain('Reject it');
			expect(english).toContain('workflow definition');
		});

		it('never claims every named approver must sign: `any` levels conflict too (§612)', () => {
			expect(en['refusal.approvalSegregationChainConflict']).not.toMatch(/every named approver/i);
			expect(en['refusal.approvalSegregationChainConflict']).toContain('too few approvers');
		});

		it('localizes the whole refusal detail the approve endpoint answers with', () => {
			expect(
				localizeApiDetail(detail('approval_segregation', conflict), deT)
			).toBe(
				interpolate(de['refusal.approvalSegregationChainConflict'], { level: 'Finance sign-off' }, 'de')
			);
		});

		it('states the base refusal when the marker is unknown or the level is unusable', () => {
			const base = EN_ALL['refusal.approvalSegregation'];
			for (const params of [
				{ chain_conflict: 'something_newer', level: 'L1' },
				{ chain_conflict: 'approval_chain_segregation_conflict' },
				{ chain_conflict: 'approval_chain_segregation_conflict', level: '  ' },
				{ chain_conflict: 'approval_chain_segregation_conflict', level: 3 },
				{ level: 'L1' }
			]) {
				expect(codedRefusalText('approval_segregation', params, enT), JSON.stringify(params)).toBe(
					base
				);
			}
		});
	});

	it('names the later level an approval here would strand, in all six locales (§885)', () => {
		const locales = { en, de, fr, es, 'pt-BR': ptBR, ja } as const;
		const texts = Object.entries(locales).map(([locale, messages]) => {
			const text = codedRefusalText(
				'approval_seat_needed_later',
				{ level: ' CFO sign-off ' },
				translator(messages, locale)
			);
			expect(text, locale).toBe(
				interpolate(
					messages['refusal.approvalSeatNeededLater'],
					{ level: 'CFO sign-off' },
					locale
				)
			);
			expect(text, locale).toContain('CFO sign-off');
			return text;
		});
		expect(new Set(texts).size).toBe(texts.length);
		// No level to name: the server's own sentence is shown instead.
		for (const params of [{}, { level: ' ' }, { level: 2 }]) {
			expect(codedRefusalText('approval_seat_needed_later', params, enT)).toBeNull();
		}
	});

	it('names the level whose escalation needs the approver, in all six locales (§922)', () => {
		const locales = { en, de, fr, es, 'pt-BR': ptBR, ja } as const;
		const texts = Object.entries(locales).map(([locale, messages]) => {
			const text = codedRefusalText(
				'approval_wait_for_escalation',
				{ level: ' CFO sign-off ' },
				translator(messages, locale)
			);
			expect(text, locale).toBe(
				interpolate(
					messages['refusal.approvalWaitForEscalation'],
					{ level: 'CFO sign-off' },
					locale
				)
			);
			expect(text, locale).toContain('CFO sign-off');
			return text;
		});
		expect(new Set(texts).size).toBe(texts.length);
		// No level to name: the server's own sentence is shown instead.
		for (const params of [{}, { level: ' ' }, { level: 2 }]) {
			expect(codedRefusalText('approval_wait_for_escalation', params, enT)).toBeNull();
		}
	});

	it('states a refused upload type from its list, never the raw MIME', () => {
		expect(codedRefusalText('file_type_not_allowed', { kind: 'invoice' }, enT)).toBe(
			EN_ALL['refusal.fileTypeNotAllowed']
		);
		expect(codedRefusalText('file_type_not_allowed', { kind: 'contract' }, enT)).toContain('Word');
		expect(codedRefusalText('file_type_not_allowed', { kind: 'gif' }, enT)).toBeNull();
		expect(codedRefusalText('file_type_not_allowed', { kind: 'invoice' }, deT)).toBe(
			de['refusal.fileTypeNotAllowed']
		);
	});

	describe('a sole-user segregation refusal (decisions §672)', () => {
		const locales = { en, de, fr, es, 'pt-BR': ptBR, ja } as const;

		it('appends the way out to the base sentence, in all six locales', () => {
			for (const [locale, messages] of Object.entries(locales)) {
				const t = translator(messages, locale);
				expect(codedRefusalText('approval_segregation', { sole_user: true }, t), locale).toBe(
					`${messages['refusal.approvalSegregation']} ${messages['refusal.approvalSegregationSoleUser']}`
				);
			}
			expect(codedRefusalText('approval_segregation', { sole_user: true }, enT)).toContain(
				'Invite a second person to approve'
			);
		});

		it('keeps the chain-conflict sentence and appends to it', () => {
			const text = codedRefusalText(
				'approval_segregation',
				{
					sole_user: true,
					chain_conflict: 'approval_chain_segregation_conflict',
					level: 'L1'
				},
				enT
			)!;
			expect(text).toContain('“L1”');
			expect(text.endsWith(EN_ALL['refusal.approvalSegregationSoleUser'])).toBe(true);
		});

		it('adds nothing unless the flag is exactly true', () => {
			for (const sole_user of [false, 'true', 1, null]) {
				expect(codedRefusalText('approval_segregation', { sole_user }, enT)).toBe(
					EN_ALL['refusal.approvalSegregation']
				);
			}
		});
	});

	describe('a segregation refusal says who else can approve (decisions §673)', () => {
		const locales = { en, de, fr, es, 'pt-BR': ptBR, ja } as const;

		it('is written to the reader, in the second person', () => {
			const text = codedRefusalText('approval_segregation', {}, enT)!;
			expect(text.startsWith('You ')).toBe(true);
			expect(text).not.toContain('a user involved');
			expect(codedRefusalText('approval_segregation_receiver', {}, enT)!.startsWith('You ')).toBe(true);
			expect(codedRefusalText('approval_segregation_inspector', {}, enT)!.startsWith('You ')).toBe(true);
		});

		it('appends the count of free named approvers, in all six locales', () => {
			for (const [locale, messages] of Object.entries(locales)) {
				const t = translator(messages, locale);
				expect(codedRefusalText('approval_segregation', { named_others: 2 }, t), locale).toBe(
					`${messages['refusal.approvalSegregation']} ${interpolate(
						messages['refusal.approvalSegregationNamedOthers'],
						{ n: 2 },
						locale
					)}`
				);
				expect(codedRefusalText('approval_segregation', { named_others: 0 }, t), locale).toBe(
					`${messages['refusal.approvalSegregation']} ${messages['refusal.approvalSegregationNoNamedOthers']}`
				);
			}
			expect(codedRefusalText('approval_segregation', { named_others: 1 }, enT)).toContain(
				'1 other named approver can approve it.'
			);
		});

		it('adds nothing for a count that is not a whole number, or beside the sole-user way out', () => {
			for (const named_others of ['2', -1, 1.5, null]) {
				expect(codedRefusalText('approval_segregation', { named_others }, enT)).toBe(
					EN_ALL['refusal.approvalSegregation']
				);
			}
			expect(
				codedRefusalText('approval_segregation', { named_others: 2, sole_user: true }, enT)
			).toBe(
				`${EN_ALL['refusal.approvalSegregation']} ${EN_ALL['refusal.approvalSegregationSoleUser']}`
			);
		});
	});

	it('states the remaining balance with its currency, or bare without one', () => {
		setActiveFormatLocale('en-US');
		expect(
			codedRefusalText('credit_memo_exceeds_balance', { remaining: '40.00', currency: 'EUR' }, enT)
		).toContain('(€40.00)');
		expect(
			codedRefusalText('credit_memo_exceeds_balance', { remaining: '40.00', currency: null }, enT)
		).toContain('(40.00)');
	});

	it('labels the missing invoice fields', () => {
		const out = codedRefusalText(
			INVOICE_REQUIRED_FIELDS_MISSING,
			{ fields: ['vendor', 'amount'] },
			enT
		);
		expect(out).toContain(EN_ALL['invoices.col.vendor']);
		expect(out).toContain(EN_ALL['invoices.col.amount']);
	});

	it.each([
		['an unknown code', 'from_a_newer_backend', {}],
		['a figure that is not an exact decimal', 'approval_cfo_required', gateParams({ amount: 9000 })],
		['a bad currency', 'approval_cfo_required', gateParams({ currency: 'dollars' })],
		[
			'a structuring note missing its window',
			'approval_cfo_required',
			gateParams({ recent_spend: '1.00', aggregate_amount: '2.00' })
		],
		['a status that is not a string', 'credit_memo_invoice_settled', { status: 7 }],
		['a duplicate credit naming no memo', 'credit_memo_duplicate_number', {}],
		['an empty field list', INVOICE_REQUIRED_FIELDS_MISSING, { fields: [] }],
		['a balance with a malformed currency', 'credit_memo_exceeds_balance', { remaining: '1.00', currency: 'x' }]
	])('is null for %s, so the server sentence renders', (_label, code, params) => {
		expect(codedRefusalText(code, params as Record<string, unknown>, enT)).toBeNull();
	});
});

describe('the no-rail pilot refusals (issue #517)', () => {
	it.each([
		['payments_record_only', 'refusal.paymentsRecordOnly'],
		['external_payment_segregation', 'refusal.externalPaymentSegregation'],
		['external_payment_card_live', 'refusal.externalPaymentCardLive'],
		['external_payment_erp_void_in_progress', 'refusal.externalPaymentErpVoidInProgress'],
		['external_payment_credit_conflict', 'refusal.externalPaymentCreditConflict'],
		['external_payment_nothing_to_pay', 'refusal.externalPaymentNothingToPay'],
		['external_payment_paid_on_future', 'refusal.externalPaymentPaidOnFuture'],
		['external_payment_erp_split', 'refusal.externalPaymentErpSplit'],
		['erp_paid_amount_unconfirmed', 'refusal.erpPaidAmountUnconfirmed'],
		['erp_payment_method_required', 'refusal.erpPaymentMethodRequired'],
		['nacha_requires_record_only', 'refusal.nachaRequiresRecordOnly'],
		['nacha_already_exported', 'refusal.nachaAlreadyExported'],
		['nacha_run_not_exportable', 'refusal.nachaRunNotExportable'],
		['nacha_nothing_to_regenerate', 'refusal.nachaNothingToRegenerate'],
		['nacha_nothing_to_export', 'refusal.nachaNothingToExport'],
		['nacha_run_not_exported', 'refusal.nachaRunNotExported'],
		['payment_run_not_recordable', 'refusal.paymentRunNotRecordable'],
		['payment_run_nothing_to_record', 'refusal.paymentRunNothingToRecord'],
		['payment_run_nothing_settled', 'refusal.paymentRunNothingSettled'],
		['payment_run_no_remittance', 'refusal.paymentRunNoRemittance'],
		['payment_settlement_not_completed', 'refusal.paymentSettlementNotCompleted'],
		['payment_settlement_covered', 'refusal.paymentSettlementCovered'],
		['payment_settlement_not_held', 'refusal.paymentSettlementNotHeld']
	] as [string, RefusalTestKey][])('%s is the fixed sentence %s', (code, key) => {
		expect(codedRefusalText(code, {}, deT)).toBe(filled(de[key]));
	});

	it.each([
		[undefined, 'refusal.paymentRunSegregation'],
		['a_newer_step', 'refusal.paymentRunSegregation'],
		['nacha_export', 'refusal.paymentRunSegregationExport'],
		['record_outside', 'refusal.paymentRunSegregationRecord'],
		['compliance_release', 'refusal.paymentRunSegregationRelease']
	] as [string | undefined, RefusalTestKey][])(
		'maker-checker on the %s step names that step (%s)',
		(step, key) => {
			const params = step === undefined ? {} : { step };
			expect(codedRefusalText('payment_run_segregation', params, deT)).toBe(de[key]);
		}
	);

	it('states the record-only refusal whatever the reason it resolved for', () => {
		for (const reason of ['configured', 'unknown_mode', 'no_processor_in_deployed_environment']) {
			expect(codedRefusalText('payments_record_only', { reason }, enT)).toBe(
				EN_ALL['refusal.paymentsRecordOnly']
			);
		}
	});

	it('names the invoice status, the payment status and the exception type by their labels', () => {
		expect(
			codedRefusalText('external_payment_not_payable', { status: 'paid' }, enT)
		).toContain(`(this one is ${EN_ALL['invoices.status.paid']})`);
		expect(
			codedRefusalText('external_payment_payment_live', { payment_status: 'submitted' }, enT)
		).toContain(`(${EN_ALL['payments.status.submitted']})`);
		expect(
			codedRefusalText('external_payment_blocking_exception', { exception_type: 'duplicate' }, enT)
		).toContain(`unresolved ${EN_ALL['exceptions.type.duplicate']} exception`);
		// A type this build predates renders readably rather than falling back.
		expect(
			codedRefusalText('external_payment_blocking_exception', { exception_type: 'brand_new_kind' }, enT)
		).toContain('brand new kind');
	});

	it('names the run an invoice is already in by its short id', () => {
		expect(
			codedRefusalText(
				'external_payment_in_run',
				{ payment_run_id: '0f9e8d7c-1111-2222-3333-444455556666' },
				enT
			)
		).toContain('payment run 0f9e8d7c.');
	});

	it('tells an invoice held by a run AND an ERP split to cancel the run first, from either door', () => {
		const run = '0f9e8d7c-1111-2222-3333-444455556666';
		const exception = '11111111-2222-3333-4444-555555555555';
		// The row's one-click, refused because the invoice is in a run.
		const fromRow = codedRefusalText(
			'external_payment_in_run',
			{ payment_run_id: run, exception_id: exception },
			enT
		);
		// The run-level record, refused because only the row books the split.
		const fromRun = codedRefusalText(
			'external_payment_erp_split',
			{ payment_run_id: run, exception_id: exception },
			enT
		);
		expect(fromRow).toBe(fromRun);
		expect(fromRow).toContain('payment run 0f9e8d7c,');
		expect(fromRow).toContain('Cancel the run first');
		// Without the other half, each door keeps its own sentence.
		expect(codedRefusalText('external_payment_in_run', { payment_run_id: run }, enT)).toBe(
			enT('refusal.externalPaymentInRun', { run: '0f9e8d7c' })
		);
		expect(codedRefusalText('external_payment_erp_split', { exception_id: exception }, enT)).toBe(
			enT('refusal.externalPaymentErpSplit')
		);
	});

	it('states the amount owed with its currency, or bare without one', () => {
		setActiveFormatLocale('en-US');
		expect(
			codedRefusalText('external_payment_amount_mismatch', { amount: '980.00', currency: 'USD' }, enT)
		).toContain('($980.00)');
		expect(
			codedRefusalText('external_payment_amount_mismatch', { amount: '980.00', currency: null }, enT)
		).toContain('(980.00)');
	});

	it('prefixes the invoice a whole-run refusal names', () => {
		// `POST /runs/{id}/record-outside` adds `invoice_number` to the same codes.
		expect(
			codedRefusalText(
				'external_payment_segregation',
				{ invoice_number: 'INV-77' },
				deT
			)
		).toBe(
			interpolate(de['refusal.externalPaymentForInvoice'], {
				invoice: 'INV-77',
				reason: de['refusal.externalPaymentSegregation']
			}, 'de')
		);
		expect(
			codedRefusalText(
				'external_payment_not_payable',
				{ invoice_number: 'INV-78', status: 'approved' },
				enT
			)
		).toMatch(/^Invoice INV-78: Only an approved invoice/);
	});

	it('states a staged amount that changed, with both figures, for the invoice', () => {
		setActiveFormatLocale('en-US');
		const out = codedRefusalText(
			'external_payment_amount_changed',
			{ invoice_number: 'INV-5', staged_amount: '1000.00', amount: '980.00', currency: 'USD' },
			enT
		);
		expect(out).toMatch(/^Invoice INV-5: /);
		expect(out).toContain('($1,000.00 staged, $980.00 owed now)');
		expect(
			codedRefusalText(
				'external_payment_amount_changed',
				{ invoice_number: 'INV-5', staged_amount: '1000.00', amount: 980, currency: 'USD' },
				enT
			)
		).toBeNull();
	});

	it('names the invoice a NACHA file cannot carry', () => {
		for (const [code, key] of [
			['nacha_payment_not_ach', 'refusal.nachaPaymentNotAch'],
			['nacha_vendor_bank_missing', 'refusal.nachaVendorBankMissing'],
			['nacha_currency_not_usd', 'refusal.nachaCurrencyNotUsd'],
			['nacha_amount_too_large', 'refusal.nachaAmountTooLarge'],
			// `params.reason` is a dispatcher machine code — never shown.
			['nacha_payment_not_payable', 'refusal.nachaPaymentNotPayable']
		] as [string, RefusalTestKey][]) {
			expect(
				codedRefusalText(code, { invoice_number: 'INV-9', reason: 'invoice_blocked:fraud_flag' }, deT)
			).toBe(
				interpolate(de[key], { invoice: 'INV-9' }, 'de')
			);
		}
	});

	it('labels the bank-file settings that are missing', () => {
		const out = codedRefusalText(
			'nacha_not_configured',
			{ missing: ['company_id', 'odfi_routing', 'a_field_from_the_future'] },
			enT
		);
		expect(out).toContain(EN_ALL['org.payments.nachaField.companyId']);
		expect(out).toContain(EN_ALL['org.payments.nachaField.odfiRouting']);
		expect(out).toContain('a_field_from_the_future');
	});

	it.each([
		['a not-payable refusal with no status', 'external_payment_not_payable', {}],
		['a blocking refusal with no type', 'external_payment_blocking_exception', {}],
		['an in-run refusal with no run', 'external_payment_in_run', {}],
		['an amount that is not an exact decimal', 'external_payment_amount_mismatch', { amount: 980, currency: 'USD' }],
		['an amount with a malformed currency', 'external_payment_amount_mismatch', { amount: '1.00', currency: 'dollars' }],
		// The run door sends `invoice_number: null` for an invoice with no number;
		// the server's English names it by id, so that is the better sentence.
		['a run refusal whose invoice has no number', 'external_payment_card_live', { invoice_number: null }],
		['a NACHA refusal with no invoice', 'nacha_payment_not_ach', {}],
		['an empty missing-field list', 'nacha_not_configured', { missing: [] }],
		['a missing-field list that is not strings', 'nacha_not_configured', { missing: [1] }]
	])('is null for %s, so the server sentence renders', (_label, code, params) => {
		expect(codedRefusalText(code, params as Record<string, unknown>, enT)).toBeNull();
	});
});

describe('localizeApiDetail', () => {
	it('states nothing while the refusal slice is still loading, so the caller shows the server sentence, never a raw key', () => {
		// `m()` before the preloaded slice lands: the main catalogue resolves,
		// a `refusal.*` key comes back as itself.
		const mainOnly = (key: MessageKey, params?: Record<string, string | number>) =>
			key in enMain ? interpolate((enMain as Record<string, string>)[key], params, 'en') : key;
		expect(localizeApiDetail(detail('cards_not_enabled'), mainOnly)).toBeNull();
		expect(codedRefusalText('approval_segregation', {}, mainOnly)).toBeNull();
		// Once it has landed the same refusal is stated.
		expect(localizeApiDetail(detail('cards_not_enabled'), enT)).toBe(en['refusal.cardsNotEnabled']);
	});

	it('reaches the money-path table from a raw detail', () => {
		expect(localizeApiDetail(detail('approval_segregation'), deT)).toBe(
			de['refusal.approvalSegregation']
		);
	});

	it('still reaches the auth refusals and the GL-chart refusal', () => {
		expect(localizeApiDetail(detail('step_up_failed'), deT)).toBe(de['authRefusal.stepUpFailed']);
		const chart = {
			code: 'gl_codes_outside_chart',
			on_lines: false,
			foreign: ['6000'],
			retired: [],
			unknown: [],
			message: 'x'
		};
		expect(localizeApiDetail(chart, enT)).toContain("'6000'");
	});

	it('is null for anything it cannot state', () => {
		expect(localizeApiDetail('plain string detail', enT)).toBeNull();
		expect(localizeApiDetail(detail('from_a_newer_backend'), enT)).toBeNull();
		expect(localizeApiDetail(undefined, enT)).toBeNull();
	});
});

describe('the plan-feature refusal', () => {
	it('names the feature and the tier that grants it, in the reader’s language', () => {
		expect(codedRefusalText(PLAN_FEATURE_REQUIRED, { feature: 'scim' }, enT)).toBe(
			'SCIM user provisioning is not included in your plan. It is available on the Scale ' +
				'plan — upgrade under Settings → Subscription to use it.'
		);
		const out = codedRefusalText(PLAN_FEATURE_REQUIRED, { feature: 'sso' }, deT) ?? '';
		expect(out).toContain(de['planFeature.sso']);
		expect(out).toContain('Growth');
	});

	it('falls back to the server sentence for a feature this build does not know', () => {
		expect(codedRefusalText(PLAN_FEATURE_REQUIRED, { feature: 'teleportation' }, enT)).toBeNull();
		expect(codedRefusalText(PLAN_FEATURE_REQUIRED, {}, enT)).toBeNull();
	});
});

describe('the goods-receipt refusals', () => {
	// Names the key and params it was asked for. Never the bare key alone, which
	// is what `m()` returns for a key it cannot resolve (`resolvedOnly`).
	const t = (key: string, params?: Record<string, string | number>) =>
		`${key} ${JSON.stringify(params ?? {})}`;

	it('names the PO or the receipt number the refusal is about', () => {
		expect(codedRefusalText('goods_receipt_po_cancelled', { poNumber: 'PO-1042' }, t)).toBe(
			'refusal.goodsReceiptPoCancelled {"poNumber":"PO-1042"}'
		);
		expect(codedRefusalText('goods_receipt_number_taken', { grNumber: 'DN-7' }, t)).toBe(
			'refusal.goodsReceiptNumberTaken {"grNumber":"DN-7"}'
		);
		expect(codedRefusalText('goods_receipt_already_cancelled', { grNumber: 'GR-1' }, t)).toBe(
			'refusal.goodsReceiptAlreadyCancelled {"grNumber":"GR-1"}'
		);
	});

	it('falls back to the server sentence when the number is missing', () => {
		expect(codedRefusalText('goods_receipt_po_cancelled', {}, t)).toBeNull();
		expect(codedRefusalText('goods_receipt_number_taken', { grNumber: '' }, t)).toBeNull();
	});

	it('states the line refusals', () => {
		for (const code of [
			'goods_receipt_line_not_on_po',
			'goods_receipt_line_duplicated',
			'goods_receipt_line_required',
			'goods_receipt_nothing_received',
			'goods_receipt_idempotency_reused',
			'goods_receipt_not_manual'
		]) {
			expect(codedRefusalText(code, {}, t), code).toMatch(/^refusal\.goodsReceipt/);
		}
	});
});

describe('the commerce refusals', () => {
	// Bracketed, since a bare key is what `m()` returns for one it cannot resolve.
	const t = (key: string) => `[${key}]`;

	it('states every commerce connection and sync refusal', () => {
		expect(codedRefusalText('commerce_not_configured', {}, t)).toBe('[refusal.commerceNotConfigured]');
		expect(codedRefusalText('commerce_oauth_not_available', { provider: 'x' }, t)).toBe(
			'[refusal.commerceOauthNotAvailable]'
		);
		expect(codedRefusalText('commerce_sync_not_retryable', { status: 'synced' }, t)).toBe(
			'[refusal.commerceSyncNotRetryable]'
		);
		expect(codedRefusalText('commerce_sync_not_found', {}, t)).toBe('[refusal.commerceSyncNotFound]');
		expect(codedRefusalText('commerce_unknown_entity', {}, t)).toBe('[refusal.commerceUnknownEntity]');
		expect(codedRefusalText('commerce_unknown_provider', {}, t)).toBe(
			'[refusal.commerceUnknownProvider]'
		);
	});
});

describe('the ERP send refused because FeohLedger is already paying the invoice', () => {
	it('states the 409 the send doors answer with, per rail', () => {
		expect(
			localizeApiDetail(detail('payment_blocks_erp_export', { claim: 'payment' }), enT)
		).toBe(EN_ALL['erpRefusal.paymentBlocksExport']);
		expect(codedRefusalText('payment_blocks_erp_export', { claim: 'virtual_card' }, deT)).toBe(
			de['erpRefusal.cardBlocksExport']
		);
		expect(
			codedRefusalText(
				'payment_blocks_erp_export',
				{ claim: 'payment', possibly_posted: true },
				enT
			)
		).toContain('an earlier attempt may already have created the bill in the accounting system');
	});

	it('falls back to the server sentence when the claim is missing', () => {
		expect(codedRefusalText('payment_blocks_erp_export', {}, enT)).toBeNull();
	});
});

describe('closing an invoice refused because FeohLedger is already paying it', () => {
	it('states the /complete 409 and the bulk-done skip, per rail', () => {
		expect(
			localizeApiDetail(detail('payment_blocks_completion', { claim: 'payment' }), enT)
		).toBe(EN_ALL['refusal.paymentBlocksCompletion']);
		expect(codedRefusalText('payment_blocks_completion', { claim: 'virtual_card' }, deT)).toBe(
			de['refusal.cardBlocksCompletion']
		);
		// A `POST /bulk/status` skip row carries the same code beside its reason.
		expect(
			localizeApiDetail(
				{ id: 'x', reason: 'English', code: 'payment_blocks_completion', params: { claim: 'payment' } },
				deT
			)
		).toBe(de['refusal.paymentBlocksCompletion']);
	});

	it('falls back to the server sentence for a claim this build does not know', () => {
		expect(codedRefusalText('payment_blocks_completion', {}, enT)).toBeNull();
		expect(codedRefusalText('payment_blocks_completion', { claim: 'cheque' }, enT)).toBeNull();
	});
});

describe('recalling an approval (decisions §374)', () => {
	const locales = { en, de, fr, es, 'pt-BR': ptBR, ja } as const;

	it('states every refusal the recall door and its verdict answer with, in all six locales', () => {
		for (const [loc, catalogue] of Object.entries(locales)) {
			const t = translator(catalogue as typeof en, loc);
			const cat = catalogue as Record<string, string>;
			expect(codedRefusalText('invoice_not_recallable', { status: 'paid' }, t)).toBe(
				cat['refusal.invoiceNotRecallable']
			);
			expect(codedRefusalText('invoice_recall_in_erp', {}, t)).toBe(
				cat['refusal.invoiceRecallInErp']
			);
			expect(codedRefusalText('invoice_recall_claimed', { claim: 'payment' }, t)).toBe(
				cat['refusal.paymentBlocksRecall']
			);
			for (const [code, key] of [
				['invoice_recall_peppol_transmitted', 'refusal.recallPeppolTransmitted'],
				['invoice_recall_mirror_unsigned', 'refusal.recallMirrorUnsigned'],
				['invoice_recall_mirror_progressed', 'refusal.recallMirrorProgressed'],
				['invoice_recall_is_mirror', 'refusal.recallIsMirror']
			] as const) {
				expect(codedRefusalText(code, { mirror_status: 'approved' }, t)).toBe(cat[key]);
			}
			for (const [reason, key] of [
				['recaller', 'refusal.recallNoApproverRecaller'],
				['departed', 'refusal.recallNoApproverDeparted']
			] as const) {
				expect(codedRefusalText('invoice_recall_no_approver', { reason }, t)).toBe(cat[key]);
			}
			expect(codedRefusalText('invoice_recall_no_approver', {}, t)).toBeNull();
			expect(codedRefusalText('invoice_recall_claimed', { claim: 'virtual_card' }, t)).toBe(
				cat['refusal.cardBlocksRecall']
			);
		}
		expect(localizeApiDetail(detail('invoice_recall_in_erp', {}), deT)).toBe(
			de['refusal.invoiceRecallInErp']
		);
	});

	it('falls back to the server sentence for a claim this build does not know', () => {
		expect(codedRefusalText('invoice_recall_claimed', {}, enT)).toBeNull();
		expect(codedRefusalText('invoice_recall_claimed', { claim: 'cheque' }, enT)).toBeNull();
	});
});

describe('deleting an invoice a rail holds (decisions §577)', () => {
	const locales = { en, de, fr, es, 'pt-BR': ptBR, ja } as const;

	it('states the live-payment and live-card refusals in all six locales', () => {
		for (const [loc, catalogue] of Object.entries(locales)) {
			const t = translator(catalogue as typeof en, loc);
			const cat = catalogue as Record<string, string>;
			expect(cat['refusal.paymentBlocksDelete']).toBeTruthy();
			expect(cat['refusal.cardBlocksDelete']).toBeTruthy();
			expect(codedRefusalText('invoice_delete_claimed', { claim: 'payment' }, t)).toBe(
				cat['refusal.paymentBlocksDelete']
			);
			expect(codedRefusalText('invoice_delete_claimed', { claim: 'virtual_card' }, t)).toBe(
				cat['refusal.cardBlocksDelete']
			);
		}
	});

	it('falls back to the server sentence for a claim this build does not know', () => {
		expect(codedRefusalText('invoice_delete_claimed', {}, enT)).toBeNull();
		expect(codedRefusalText('invoice_delete_claimed', { claim: 'cheque' }, enT)).toBeNull();
	});
});

describe('deleting an invoice with an unfinished ERP reversal or a PEPPOL transmission (decisions §580)', () => {
	const locales = { en, de, fr, es, 'pt-BR': ptBR, ja } as const;

	it('states both refusals in all six locales', () => {
		for (const [loc, catalogue] of Object.entries(locales)) {
			const t = translator(catalogue as typeof en, loc);
			const cat = catalogue as Record<string, string>;
			expect(cat['refusal.erpReversalBlocksDelete']).toBeTruthy();
			expect(cat['refusal.peppolBlocksDelete']).toBeTruthy();
			expect(codedRefusalText('invoice_delete_erp_reversal_pending', {}, t)).toBe(
				cat['refusal.erpReversalBlocksDelete']
			);
			expect(codedRefusalText('invoice_delete_peppol_transmitted', {}, t)).toBe(
				cat['refusal.peppolBlocksDelete']
			);
		}
	});
});

describe('deleting a failed invoice whose ERP push may have posted (decisions §812)', () => {
	const locales = { en, de, fr, es, 'pt-BR': ptBR, ja } as const;

	it('states the refusal in all six locales', () => {
		for (const [loc, catalogue] of Object.entries(locales)) {
			const t = translator(catalogue as typeof en, loc);
			const cat = catalogue as Record<string, string>;
			expect(cat['refusal.erpPossiblyPostedBlocksDelete']).toBeTruthy();
			expect(codedRefusalText('invoice_delete_erp_possibly_posted', {}, t)).toBe(
				cat['refusal.erpPossiblyPostedBlocksDelete']
			);
		}
	});

	it('says a confirmed bill that stands keeps the invoice, in all six locales', () => {
		for (const [loc, catalogue] of Object.entries(locales)) {
			const t = translator(catalogue as typeof en, loc);
			const cat = catalogue as Record<string, string>;
			expect(cat['refusal.erpBillStandsBlocksDelete']).toBeTruthy();
			expect(codedRefusalText('invoice_delete_erp_bill_stands', {}, t)).toBe(
				cat['refusal.erpBillStandsBlocksDelete']
			);
		}
	});
});

describe('deleting an invoice with an open payment-blocking exception (decisions §810)', () => {
	const locales = { en, de, fr, es, 'pt-BR': ptBR, ja } as const;

	it('names the exception type in all six locales', () => {
		for (const [loc, catalogue] of Object.entries(locales)) {
			const t = translator(catalogue as typeof en, loc);
			const cat = catalogue as Record<string, string>;
			expect(cat['refusal.openExceptionBlocksDelete']).toContain('{type}');
			const text = codedRefusalText(
				'invoice_delete_open_exception',
				{ exception_type: 'payment_reconciliation' },
				t
			);
			expect(text).toBeTruthy();
			expect(text).not.toContain('{type}');
			expect(text).not.toContain('payment_reconciliation');
		}
	});

	it('falls back to the server sentence without a type', () => {
		const t = translator(en, 'en');
		expect(codedRefusalText('invoice_delete_open_exception', {}, t)).toBeNull();
	});
});

describe('Partner Admin and the link code (decisions §574)', () => {
	const locales = { en, de, fr, es, 'pt-BR': ptBR, ja } as const;

	it('states the capability and linking-disabled refusals in all six locales', () => {
		for (const [loc, catalogue] of Object.entries(locales)) {
			const t = translator(catalogue as typeof en, loc);
			const cat = catalogue as Record<string, string>;
			for (const [code, key] of [
				['partner_capability_required', 'refusal.partnerCapabilityRequired'],
				['partner_linking_disabled', 'refusal.partnerLinkingDisabled'],
				['partner_access_child_workspace', 'refusal.partnerAccessChildWorkspace'],
				['partner_child_is_partner', 'refusal.partnerChildIsPartner'],
				['partner_link_cycle', 'refusal.partnerLinkCycle'],
				['partner_access_provisioned_workspace', 'refusal.partnerAccessProvisionedWorkspace'],
				['partner_link_unknown_partner', 'refusal.partnerLinkUnknownPartner'],
				['partner_link_from_partner', 'refusal.partnerLinkFromPartner']
			] as const) {
				expect(cat[key], `${loc} ${key}`).toBeTruthy();
				expect(codedRefusalText(code, {}, t)).toBe(filled(cat[key]));
			}
		}
		expect(CODED_REFUSAL_CODES).toContain('partner_capability_required');
		expect(CODED_REFUSAL_CODES).toContain('partner_linking_disabled');
		expect(CODED_REFUSAL_CODES).toContain('partner_access_child_workspace');
		for (const code of [
			'partner_child_is_partner',
			'partner_link_cycle',
			'partner_access_provisioned_workspace',
			'partner_link_unknown_partner',
			'partner_link_from_partner'
		]) {
			expect(CODED_REFUSAL_CODES).toContain(code);
		}
		expect(localizeApiDetail(detail('partner_linking_disabled', {}), deT)).toBe(
			filled(de['refusal.partnerLinkingDisabled'])
		);
	});

	it('states the child-workspace cap with its limit in all six locales (decisions §679)', () => {
		for (const [loc, catalogue] of Object.entries(locales)) {
			const t = translator(catalogue as typeof en, loc);
			const text = codedRefusalText('partner_child_limit_reached', { limit: 5 }, t);
			expect(text, loc).toContain('5');
			expect(text, loc).not.toContain('{limit}');
		}
		expect(CODED_REFUSAL_CODES).toContain('partner_child_limit_reached');
		// Zero is a real limit (the operator stopped creation); a malformed one
		// falls back to the server's sentence.
		expect(codedRefusalText('partner_child_limit_reached', { limit: 0 }, deT)).toContain('0');
		expect(codedRefusalText('partner_child_limit_reached', { limit: 'x' }, deT)).toBeNull();
		expect(codedRefusalText('partner_child_limit_reached', { limit: -1 }, deT)).toBeNull();
	});
});

describe('voiding a flagged bill in the ERP (decisions §539, §542, §545)', () => {
	const locales = { en, de, fr, es, 'pt-BR': ptBR, ja } as const;

	it('states every refusal the void door and its verdict answer with, in all six locales', () => {
		const codes: [string, string][] = [
			['erp_void_not_flagged', 'refusal.erpVoidNotFlagged'],
			['erp_void_no_bill', 'refusal.erpVoidNoBill'],
			['erp_void_claimed', 'refusal.erpVoidClaimed'],
			['erp_void_bill_paid', 'refusal.erpVoidBillPaid'],
			['erp_void_bill_settled', 'refusal.erpVoidBillSettled'],
			['erp_void_draft_only', 'refusal.erpVoidDraftOnly'],
			['erp_void_unsupported', 'refusal.erpVoidUnsupported'],
			['erp_void_rejected', 'refusal.erpVoidRejected'],
			['erp_void_failed', 'refusal.erpVoidFailed'],
			['erp_void_unconfirmed', 'refusal.erpVoidUnconfirmed'],
			['erp_void_in_progress', 'refusal.erpVoidInProgress'],
			['erp_void_not_found', 'refusal.erpVoidNotFound'],
			['erp_void_bill_changed', 'refusal.erpVoidBillChanged'],
			['erp_lookup_not_failed', 'refusal.erpLookupNotFailed'],
			['erp_lookup_unsupported', 'refusal.erpLookupUnsupported'],
			['erp_lookup_failed', 'refusal.erpLookupFailed'],
			['erp_bill_confirm_not_offered', 'refusal.erpBillConfirmNotOffered'],
			['erp_bill_confirm_not_found', 'refusal.erpBillConfirmNotFound'],
			['erp_bill_claimed', 'refusal.erpBillClaimed']
		];
		for (const [loc, catalogue] of Object.entries(locales)) {
			const t = translator(catalogue as typeof en, loc);
			const cat = catalogue as Record<string, string>;
			for (const [code, key] of codes) {
				expect(cat[key], `${loc} ${key}`).toBeTruthy();
				expect(codedRefusalText(code, {}, t)).toBe(filled(cat[key]));
			}
		}
		// An unconfirmed void must not claim nothing changed.
		expect(en['refusal.erpVoidUnconfirmed']).not.toMatch(/nothing was changed/i);
	});
});

describe('the ERP send refused because of the vendor', () => {
	it('states the 409 the send doors answer with, per hold', () => {
		expect(
			localizeApiDetail(detail('vendor_blocks_erp_export', { hold: 'payments_blocked' }), enT)
		).toBe(EN_ALL['erpRefusal.vendorBlocked']);
		expect(codedRefusalText('vendor_blocks_erp_export', { hold: 'sanctions_match' }, deT)).toBe(
			de['erpRefusal.vendorSanctionsMatch']
		);
		expect(
			codedRefusalText(
				'vendor_blocks_erp_export',
				{ hold: 'vendor_rejected', possibly_posted: true },
				enT
			)
		).toBe(
			`${EN_ALL['erpRefusal.vendorRejected']} ${EN_ALL['erpRefusal.vendorHoldPossiblyPosted']}`
		);
	});

	it('falls back to the server sentence when the hold is missing', () => {
		expect(codedRefusalText('vendor_blocks_erp_export', {}, enT)).toBeNull();
	});
});

describe('the ERP send refused for an invoice with no payable currency', () => {
	it('states the 409 the send doors answer with', () => {
		expect(localizeApiDetail(detail('currency_blocks_erp_export', {}), enT)).toBe(
			EN_ALL['erpRefusal.currencyBlocksExport']
		);
		expect(codedRefusalText('currency_blocks_erp_export', {}, deT)).toBe(
			de['erpRefusal.currencyBlocksExport']
		);
		expect(codedRefusalText('currency_blocks_erp_export', { possibly_posted: true }, enT)).toBe(
			`${EN_ALL['erpRefusal.currencyBlocksExport']} ${EN_ALL['erpRefusal.vendorHoldPossiblyPosted']}`
		);
	});
});

describe('the ERP send refused for an open duplicate or fraud exception (§286)', () => {
	it('states the 409 the send doors answer with, in the reader’s language', () => {
		expect(
			localizeApiDetail(
				detail('exception_blocks_erp_export', { exception_type: 'duplicate' }),
				enT
			)
		).toBe(
			`This invoice has an open ${EN_ALL['exceptions.type.duplicate']} exception. Resolve or dismiss it in Exceptions, then send it to the accounting system.`
		);
		expect(
			codedRefusalText('exception_blocks_erp_export', { exception_type: 'fraud_flag' }, deT)
		).toContain(`(${de['exceptions.type.fraudFlag']})`);
	});

	it('falls back to the server sentence when the type is missing', () => {
		expect(codedRefusalText('exception_blocks_erp_export', {}, enT)).toBeNull();
	});

	it('says the bill may already be in the accounting system on a retry after a timed-out push', () => {
		expect(
			codedRefusalText(
				'exception_blocks_erp_export',
				{ exception_type: 'duplicate', possibly_posted: true },
				enT
			)
		).toContain('an earlier attempt may already have created the bill in the accounting system');
	});
});

describe('the self-service signup refusals (issue #635 finding 18)', () => {
	const FIXED: [string, RefusalTestKey][] = [
		['slug_required', 'refusal.slugRequired'],
		['slug_format', 'refusal.slugFormat'],
		['slug_hyphen_edge', 'refusal.slugHyphenEdge'],
		['slug_double_hyphen', 'refusal.slugDoubleHyphen'],
		['signup_email_invalid', 'refusal.signupEmailInvalid'],
		['signup_name_has_link', 'refusal.signupNameHasLink'],
		['captcha_required', 'refusal.captchaRequired'],
		['captcha_unavailable', 'refusal.captchaUnavailable'],
		['captcha_failed', 'refusal.captchaFailed'],
		['signup_email_send_failed', 'refusal.signupEmailSendFailed'],
		['signup_link_invalid', 'refusal.signupLinkInvalid'],
		['workspace_name_invalid', 'refusal.workspaceNameInvalid'],
		['signup_unavailable', 'refusal.signupUnavailable'],
		['signup_provisioning_failed', 'refusal.signupProvisioningFailed'],
		['legal_acceptance_required', 'refusal.legalAcceptanceRequired'],
		['privacy_acknowledgement_required', 'refusal.privacyAcknowledgementRequired']
	];

	it.each(FIXED)('%s is stated in the reader\'s language', (code, key) => {
		expect(codedRefusalText(code, { field: 'slug' }, deT)).toBe(filled(de[key]));
		expect(codedRefusalText(code, {}, enT)).toBe(filled(en[key]));
	});

	it('names the workspace address in the reserved / taken refusals', () => {
		expect(codedRefusalText('slug_taken', { field: 'slug', slug: 'acme' }, enT)).toBe(
			'“acme” is already taken. Choose another workspace address.'
		);
		expect(codedRefusalText('slug_reserved', { slug: 'admin' }, deT)).toBe(
			de['refusal.slugReserved'].replace('{slug}', 'admin')
		);
		// No address to name: the server's sentence, never a blank.
		expect(codedRefusalText('slug_taken', {}, enT)).toBeNull();
	});

	it('never calls the workspace address a "slug" in any locale', () => {
		for (const [, key] of FIXED) expect(en[key].toLowerCase()).not.toContain('slug');
		expect(interpolate(en['refusal.slugTaken'], { slug: 'x' }, 'en')).not.toMatch(/slug/i);
		expect(interpolate(en['refusal.slugReserved'], { slug: 'x' }, 'en')).not.toMatch(/slug/i);
	});

	it('reads the form field a refusal is about', () => {
		expect(refusalField({ field: 'admin_email' })).toBe('admin_email');
		expect(refusalField({})).toBeNull();
		expect(refusalField({ field: 3 })).toBeNull();
	});
});

describe('the run remittance bundle’s 413 (`payment_run_remittance_too_large`)', () => {
	it('names the limit, and falls back to the server sentence without one', () => {
		expect(codedRefusalText('payment_run_remittance_too_large', { limit: 250, count: 300 }, enT)).toBe(
			"This run has too many payments for one download (the limit is 250). Download each payment's advice from its row instead."
		);
		expect(codedRefusalText('payment_run_remittance_too_large', {}, enT)).toBeNull();
		expect(codedRefusalText('payment_run_remittance_too_large', { limit: '250' }, enT)).toBeNull();
	});
});

describe('the shared rate limiter’s 429 (`rate_limited`)', () => {
	it('states the wait in seconds, pluralised, in the reader’s language', () => {
		expect(codedRefusalText(RATE_LIMITED, { retry_after_seconds: 1 }, enT)).toBe(
			'Too many attempts. Wait 1 second and try again.'
		);
		expect(codedRefusalText(RATE_LIMITED, { retry_after_seconds: 42 }, enT)).toBe(
			'Too many attempts. Wait 42 seconds and try again.'
		);
		expect(codedRefusalText(RATE_LIMITED, { retry_after_seconds: 42 }, deT)).toBe(
			'Zu viele Versuche. Warten Sie 42 Sekunden und versuchen Sie es dann erneut.'
		);
	});

	it('rounds a longer wait UP to whole minutes, then whole hours', () => {
		const say = (s: number) => codedRefusalText(RATE_LIMITED, { retry_after_seconds: s }, enT);
		expect(say(60)).toBe('Too many attempts. Wait 1 minute and try again.');
		// 61 s is not "1 minute": the reader would come back too early.
		expect(say(61)).toBe('Too many attempts. Wait 2 minutes and try again.');
		expect(say(3540)).toBe('Too many attempts. Wait 59 minutes and try again.');
		// Rounds to 60 minutes → said as the hour it is.
		expect(say(3541)).toBe('Too many attempts. Wait 1 hour and try again.');
		expect(say(3600)).toBe('Too many attempts. Wait 1 hour and try again.');
		expect(say(3601)).toBe('Too many attempts. Wait 2 hours and try again.');
	});

	it('states it in every shipped locale', () => {
		for (const [locale, messages] of [
			['fr', fr],
			['es', es],
			['pt-BR', ptBR],
			['ja', ja]
		] as const) {
			const t = translator(messages, locale);
			for (const s of [5, 300, 7200]) {
				const text = codedRefusalText(RATE_LIMITED, { retry_after_seconds: s }, t);
				expect(text, `${locale} ${s}s`).toBeTruthy();
				expect(text).not.toContain('{');
				expect(text).not.toContain('Too many');
			}
		}
	});

	it('falls back to the server sentence for a missing or malformed wait', () => {
		for (const bad of [undefined, null, 0, -5, 1.5, '30']) {
			expect(codedRefusalText(RATE_LIMITED, { retry_after_seconds: bad }, enT)).toBeNull();
		}
	});

	it('reaches the transport from a raw limiter detail', () => {
		const raw = {
			code: 'rate_limited',
			message: 'Too many requests. Please wait 90 seconds before trying again.',
			params: { retry_after_seconds: 90 }
		};
		expect(localizeApiDetail(raw, deT)).toBe(
			'Zu viele Versuche. Warten Sie 2 Minuten und versuchen Sie es dann erneut.'
		);
	});
});

describe('the vendor merge refusals (`services/vendor_merge.py`)', () => {
	const MERGE: [string, RefusalTestKey][] = [
		['vendor_merge_self', 'refusal.vendorMergeSelf'],
		['vendor_merge_no_duplicates', 'refusal.vendorMergeNoDuplicates'],
		['vendor_merge_canonical_not_found', 'refusal.vendorMergeCanonicalNotFound'],
		['vendor_merge_duplicate_not_found', 'refusal.vendorMergeDuplicateNotFound'],
		['vendor_merge_invalid_id', 'refusal.vendorMergeInvalidId'],
		['vendor_merge_cross_entity', 'refusal.vendorMergeCrossEntity'],
		['vendor_merge_blocked_duplicate', 'refusal.vendorMergeBlockedDuplicate'],
		['vendor_merge_unresolved_screen', 'refusal.vendorMergeUnresolvedScreen'],
		['vendor_merge_busy', 'refusal.vendorMergeBusy'],
		['vendor_merge_erp_link_conflict', 'refusal.vendorMergeErpLinkConflict']
	];

	it.each(MERGE)('%s is the fixed sentence %s in every shipped locale', (code, key) => {
		expect(CODED_REFUSAL_CODES).toContain(code);
		for (const [locale, messages] of [
			['en', en],
			['de', de],
			['fr', fr],
			['es', es],
			['pt-BR', ptBR],
			['ja', ja]
		] as const) {
			const text = codedRefusalText(code, {}, translator(messages, locale));
			expect(text, `${locale} ${code}`).toBe((messages as Record<string, string>)[key]);
			expect(text, `${locale} ${code}`).toBeTruthy();
		}
	});

	it('reaches the transport from the raw merge detail, in the reader’s language', () => {
		const raw = detail(
			'vendor_merge_blocked_duplicate',
			{},
			'Cannot merge a payments-blocked vendor into an unblocked canonical — resolve the ' +
				"block first (see the vendor's screening review) or exclude it from this merge."
		);
		expect(localizeApiDetail(raw, deT)).toBe(de['refusal.vendorMergeBlockedDuplicate']);
		expect(localizeApiDetail(raw, deT)).not.toContain('payments-blocked');
	});
});

describe('the refusals that name the other vendor of a merge (decisions §988)', () => {
	const CODES = ['vendor_screen_merged', 'vendor_unblock_merged_screen'];

	it.each(CODES)('%s names the vendor in every shipped locale', (code) => {
		expect(CODED_REFUSAL_CODES).toContain(code);
		for (const [locale, messages] of [
			['en', en],
			['de', de],
			['fr', fr],
			['es', es],
			['pt-BR', ptBR],
			['ja', ja]
		] as const) {
			const t = translator(messages, locale);
			const text = codedRefusalText(code, { vendor_id: 'v1', vendor_name: 'Northwind' }, t);
			expect(text, locale).toContain('Northwind');
			expect(text, locale).not.toMatch(/[{}]/);
		}
	});

	it.each(CODES)("%s without a name leaves the server's sentence", (code) => {
		const t = translator(en, 'en');
		for (const params of [{}, { vendor_name: null }, { vendor_name: ' ' }]) {
			expect(codedRefusalText(code, params, t)).toBeNull();
		}
	});
});

describe('a merge refused while a duplicate holds approved unpaid invoices (decisions §379)', () => {
	const LOCALES = [
		['en', en],
		['de', de],
		['fr', fr],
		['es', es],
		['pt-BR', ptBR],
		['ja', ja]
	] as const;

	it('counts them, in every shipped locale', () => {
		expect(CODED_REFUSAL_CODES).toContain('vendor_merge_approved_unpaid');
		for (const [locale, messages] of LOCALES) {
			const t = translator(messages, locale);
			const one = codedRefusalText('vendor_merge_approved_unpaid', { count: 1 }, t);
			const three = codedRefusalText('vendor_merge_approved_unpaid', { count: 3 }, t);
			expect(one, locale).toBeTruthy();
			expect(three, `${locale} names the count`).toContain('3');
			expect(one, locale).not.toBe(three);
			expect(three, locale).not.toMatch(/[{}]/);
		}
		expect(
			localizeApiDetail(detail('vendor_merge_approved_unpaid', { count: 2 }), deT)
		).toContain('2 genehmigte Rechnungen');
	});

	it.each([[{}], [{ count: 0 }], [{ count: '2' }], [{ count: 1.5 }]])(
		'falls back to the server sentence for malformed params %j',
		(params) => {
			expect(codedRefusalText('vendor_merge_approved_unpaid', params, deT)).toBeNull();
		}
	);

	it('states every merge code the backend defines — the reverse of the literal pin', () => {
		const source = readFileSync(
			new URL('../../../../backend/app/services/vendor_merge.py', import.meta.url).pathname,
			'utf8'
		);
		const codes = [...source.matchAll(/= "(vendor_merge_[a-z_]+)"/g)].map((x) => x[1]);
		expect(codes).toContain('vendor_merge_approved_unpaid');
		for (const code of codes) {
			expect(CODED_REFUSAL_CODES, `no sentence for "${code}"`).toContain(code);
		}
	});
});

describe.each([
	['PUNCHOUT_START_MESSAGES', 'punchout_start_refusal_detail', 7, 'punchout_secret_host_mismatch'],
	['PUNCHOUT_CART_MESSAGES', 'punchout_cart_refusal_detail', 5, 'punchout_cart_not_returned'],
	['PUNCHOUT_TEST_MESSAGES', 'punchout_test_problem_detail', 5, 'punchout_test_not_signed']
])('the punch-out refusals in `api/refusals.py` %s', (name, detailFn, count, viaConstant) => {
	// The route passes `coded_refusal` a run-time code, which the registry-wide
	// reverse pin cannot see, so the family is read from its own table.
	const source = readFileSync(
		new URL('../../../../backend/app/api/refusals.py', import.meta.url).pathname,
		'utf8'
	);
	const table = source.slice(
		source.indexOf(`${name}: dict[str, str] = {`),
		source.indexOf(`def ${detailFn}`)
	);
	const constant = (id: string) =>
		new RegExp(`^${id} = "([a-z_]+)"$`, 'm').exec(source)?.[1] ?? id;
	const codes = [...table.matchAll(/^ {4}(?:"([a-z_]+)"|([A-Z_]+)): /gm)].map(
		(x) => x[1] ?? constant(x[2])
	);

	it('states every code the backend defines — the reverse of the literal pin', () => {
		expect(codes).toHaveLength(count);
		expect(codes).toContain(viaConstant);
		for (const code of codes) {
			expect(CODED_REFUSAL_CODES, `no sentence for "${code}"`).toContain(code);
		}
	});

	it.each([
		['en', en],
		['de', de],
		['fr', fr],
		['es', es],
		['pt-BR', ptBR],
		['ja', ja]
	] as const)('states each one in %s, each differently, through the transport', (locale, cat) => {
		const t = translator(cat, locale);
		const said = codes.map((code) =>
			localizeApiDetail({ code, message: 'The server sentence.', params: {} }, t)
		);
		for (const text of said) expect(text).toMatch(/\S/);
		expect(said).not.toContain('The server sentence.');
		expect(new Set(said).size).toBe(codes.length);
		if (locale !== 'en') {
			const english = codes.map((code) => codedRefusalText(code, {}, translator(en, 'en')));
			for (const text of said) expect(english).not.toContain(text);
		}
	});
});

describe('recording a payment’s US-dollar figure (`services/payment_usd_figure.py`, decisions §901)', () => {
	// The route answers `ActionRefusal(coded=True).http()`, whose `coded_refusal`
	// call takes a run-time code the registry-wide reverse pin cannot see, so
	// the family is read from the service's own constants.
	const source = readFileSync(
		new URL('../../../../backend/app/services/payment_usd_figure.py', import.meta.url).pathname,
		'utf8'
	);
	const codes = [...source.matchAll(/^USD_FIGURE_[A-Z_]+ = "([a-z_]+)"$/gm)].map((x) => x[1]);
	const LOCALES = [
		['en', en],
		['de', de],
		['fr', fr],
		['es', es],
		['pt-BR', ptBR],
		['ja', ja]
	] as const;
	/** What each code carries, as `record_usd_figure` sends it. */
	const PARAMS: Record<string, Record<string, unknown>> = {
		payment_usd_figure_not_completed: {},
		payment_usd_figure_established: { basis: 'source_amount' },
		payment_usd_figure_as_of_future: {},
		payment_usd_figure_as_of_out_of_range: { earliest: '2026-01-01', latest: '2027-12-31' },
		payment_usd_figure_year_filed: { tax_year: 2026 },
		payment_usd_figure_filing_in_progress: { tax_year: 2026 },
		payment_usd_figure_implausible: {
			expected_amount: '2190.00',
			rate: '0.7312',
			rate_as_of: '2026-07-01'
		}
	};

	it('states every code the service defines — the reverse of the literal pin', () => {
		expect(codes).toHaveLength(7);
		expect(codes.slice().sort()).toEqual(Object.keys(PARAMS).sort());
		for (const code of codes) {
			expect(CODED_REFUSAL_CODES, `no sentence for "${code}"`).toContain(code);
		}
		// Every `_refusal(` in the service names one of those constants: a code
		// added as a literal would not be read above.
		const called = [...source.matchAll(/return _refusal\(\s*([^,\s)]+)/g)].map((x) => x[1]);
		expect(called).toHaveLength(8);
		for (const arg of called) expect(arg).toMatch(/^USD_FIGURE_[A-Z_]+$/);
	});

	it.each(LOCALES)('states each one in %s, each differently, with nothing raw', (locale, cat) => {
		const t = translator(cat, locale);
		const said = codes.map((code) =>
			localizeApiDetail({ code, message: 'The server sentence.', params: PARAMS[code] }, t)
		);
		for (const text of said) {
			expect(text).toMatch(/\S/);
			expect(text).not.toMatch(/refusal\.|[{}]|\d{4}-\d\d|2,026|2\.026/);
		}
		expect(said).not.toContain('The server sentence.');
		expect(new Set(said).size).toBe(codes.length);
		expect(said[codes.indexOf('payment_usd_figure_year_filed')]).toContain('2026');
		expect(
			said[codes.indexOf('payment_usd_figure_as_of_out_of_range')]?.match(/202[67]/g)
		).toHaveLength(2);
		if (locale !== 'en') {
			const english = codes.map((code) =>
				codedRefusalText(code, PARAMS[code], translator(en, 'en'))
			);
			for (const text of said) expect(english).not.toContain(text);
		}
	});

	it('names the expected dollars, the rate and its date, or leaves it to the server', () => {
		const say = (params: Record<string, unknown>) =>
			codedRefusalText('payment_usd_figure_implausible', params, translator(en, 'en'));
		const whole = PARAMS.payment_usd_figure_implausible;
		const said = say(whole);
		expect(said).toContain('$2,190.00');
		expect(said).toContain('0.7312');
		expect(said).toContain('Jul 1, 2026');
		for (const missing of Object.keys(whole)) {
			expect(say({ ...whole, [missing]: undefined }), missing).toBeNull();
		}
	});

	it.each(LOCALES)('says which figure the payment already has in %s, by `basis`', (locale, cat) => {
		const t = translator(cat, locale);
		const say = (params: Record<string, unknown>) =>
			codedRefusalText('payment_usd_figure_established', params, t);
		const messages = cat as Record<string, string>;
		expect(say({ basis: 'source_amount' })).toBe(
			messages['refusal.usdFigureEstablished.sourceAmount']
		);
		expect(say({ basis: 'invoice_currency' })).toBe(
			messages['refusal.usdFigureEstablished.invoiceCurrency']
		);
		// A basis a newer backend adds, or none, still gets a whole sentence.
		expect(say({ basis: 'something_new' })).toBe(messages['refusal.usdFigureEstablished']);
		expect(say({})).toBe(messages['refusal.usdFigureEstablished']);
		expect(
			new Set([say({ basis: 'source_amount' }), say({ basis: 'invoice_currency' }), say({})]).size
		).toBe(3);
	});

	it('knows both bases the service sends', () => {
		const bases = [...source.matchAll(/basis="([a-z_]+)"/g)].map((x) => x[1]).sort();
		expect(bases).toEqual(['invoice_currency', 'source_amount']);
	});

	it('falls back to the server’s sentence when a date or the year is missing or malformed', () => {
		expect(
			codedRefusalText('payment_usd_figure_as_of_out_of_range', { earliest: '2026-01-01' }, enT)
		).toBeNull();
		expect(
			codedRefusalText(
				'payment_usd_figure_as_of_out_of_range',
				{ earliest: 'soon', latest: '2027-12-31' },
				enT
			)
		).toBeNull();
		expect(codedRefusalText('payment_usd_figure_year_filed', {}, enT)).toBeNull();
		expect(
			codedRefusalText('payment_usd_figure_filing_in_progress', { tax_year: '2026' }, enT)
		).toBeNull();
	});
});

describe('the invoice state machine’s own refusals (`services/workflow_engine.py`)', () => {
	const LOCALES = [
		['en', en],
		['de', de],
		['fr', fr],
		['es', es],
		['pt-BR', ptBR],
		['ja', ja]
	] as const;
	const engineSource = () =>
		readFileSync(
			new URL('../../../../backend/app/services/workflow_engine.py', import.meta.url).pathname,
			'utf8'
		);

	it('states every code the engine defines — the reverse of the literal pin', () => {
		const codes = [...engineSource().matchAll(/^INVOICE_[A-Z_]+ = "(invoice_[a-z_]+)"/gm)].map(
			(x) => x[1]
		);
		expect(codes).toHaveLength(5);
		for (const code of codes) {
			expect(CODED_REFUSAL_CODES, `no sentence for "${code}"`).toContain(code);
		}
	});

	const FIXED: [string, RefusalTestKey][] = [
		['invoice_once_approved_not_reread', 'refusal.invoiceOnceApprovedNotReread'],
		['invoice_once_approved_not_to_draft', 'refusal.invoiceOnceApprovedNotToDraft'],
		[
			'invoice_once_approved_not_closed_from_draft',
			'refusal.invoiceOnceApprovedNotClosedFromDraft'
		]
	];

	it.each(FIXED)('%s is the fixed sentence %s in every shipped locale', (code, key) => {
		for (const [locale, messages] of LOCALES) {
			const text = codedRefusalText(code, {}, translator(messages, locale));
			expect(text, `${locale} ${code}`).toBe((messages as Record<string, string>)[key]);
			expect(text, `${locale} ${code}`).toBeTruthy();
		}
	});

	it.each([['invoice_transition_invalid'], ['invoice_transition_recall_only']])(
		'%s names both statuses by their labels, in every shipped locale',
		(code) => {
			for (const [locale, messages] of LOCALES) {
				const text = codedRefusalText(
					code,
					{ status: 'failed', target: 'ready_for_review' },
					translator(messages, locale)
				);
				const labels = messages as Record<string, string>;
				expect(text, `${locale} ${code}`).toContain(labels['invoices.status.failed']);
				expect(text, `${locale} ${code}`).toContain(labels['invoices.status.readyForReview']);
				expect(text, `${locale} ${code}`).not.toMatch(/[{}]/);
				expect(text, `${locale} ${code}`).not.toContain('ready_for_review');
			}
		}
	);

	it.each([[{}], [{ status: 'new' }], [{ target: 'done' }], [{ status: '', target: 'done' }]])(
		'an edge with a status missing falls back to the server sentence %j',
		(params) => {
			expect(codedRefusalText('invoice_transition_invalid', params, deT)).toBeNull();
			expect(codedRefusalText('invoice_transition_recall_only', params, deT)).toBeNull();
		}
	);

	it('states a `POST /bulk/status` skip row carrying the engine code', () => {
		// The skip is `coded_refusal`'s shape with the invoice id and the English
		// as `reason` (`api/invoices._refused_skip`).
		expect(
			localizeApiDetail(
				{
					id: 'x',
					reason: "This invoice has already been approved, so it can't go back to draft.",
					code: 'invoice_once_approved_not_to_draft',
					params: {}
				},
				deT
			)
		).toBe(de['refusal.invoiceOnceApprovedNotToDraft']);
		expect(
			localizeApiDetail(
				{
					id: 'x',
					reason: "Cannot transition from 'ready_for_review' to 'done'",
					code: 'invoice_transition_invalid',
					params: { status: 'ready_for_review', target: 'done' }
				},
				enT
			)
		).toBe(
			`This invoice can't move from ${EN_ALL['invoices.status.readyForReview']} to ${EN_ALL['invoices.status.done']}.`
		);
	});
});

describe('the vendor ERP unlink refusals (`services/vendor_erp_unlink.py`, decisions §375)', () => {
	const LOCALES = [
		['en', en],
		['de', de],
		['fr', fr],
		['es', es],
		['pt-BR', ptBR],
		['ja', ja]
	] as const;

	it('states the not-found refusal as a fixed sentence in every shipped locale', () => {
		expect(CODED_REFUSAL_CODES).toContain('vendor_erp_link_not_found');
		for (const [locale, messages] of LOCALES) {
			const text = codedRefusalText('vendor_erp_link_not_found', {}, translator(messages, locale));
			expect(text, locale).toBe(messages['refusal.vendorErpLinkNotFound']);
			expect(text, locale).toBeTruthy();
		}
	});

	it('counts the in-flight invoices, in every shipped locale', () => {
		expect(CODED_REFUSAL_CODES).toContain('vendor_erp_unlink_in_flight');
		for (const [locale, messages] of LOCALES) {
			const t = translator(messages, locale);
			const one = codedRefusalText('vendor_erp_unlink_in_flight', { invoices: 1 }, t);
			const three = codedRefusalText('vendor_erp_unlink_in_flight', { invoices: 3 }, t);
			expect(one, locale).toBeTruthy();
			expect(three, `${locale} names the count`).toContain('3');
			expect(one, locale).not.toBe(three);
		}
		expect(codedRefusalText('vendor_erp_unlink_in_flight', { invoices: 2 }, deT)).toContain(
			'2 Rechnungen'
		);
	});

	it.each([[{}], [{ invoices: 0 }], [{ invoices: '2' }], [{ invoices: 1.5 }]])(
		'falls back to the server sentence for malformed params %j',
		(params) => {
			expect(codedRefusalText('vendor_erp_unlink_in_flight', params, deT)).toBeNull();
		}
	);

	it('the merge conflict now points the steward at the unlink, in every locale', () => {
		for (const [locale, messages] of LOCALES) {
			const text = codedRefusalText('vendor_merge_erp_link_conflict', {}, translator(messages, locale));
			// The unlink action's own section heading is named in the sentence.
			expect(text, locale).toContain(messages['vendors.modal.erp.heading']);
		}
	});
});

describe('why /cards/generate minted nothing, and the CSV near-duplicate rows', () => {
	const LOCALES = [
		['en', en],
		['de', de],
		['fr', fr],
		['es', es],
		['pt-BR', ptBR],
		['ja', ja]
	] as const;
	const backendSource = (rel: string) =>
		readFileSync(new URL(`../../../../backend/app/${rel}`, import.meta.url).pathname, 'utf8');

	it('states every code the backend defines — the reverse of the literal pin above', () => {
		const skipCodes = [
			...backendSource('services/card_issuance.py').matchAll(/"(card_skip_[a-z_]+)"/g)
		].map((x) => x[1]);
		const csvCodes = [
			...backendSource('services/csv_import.py').matchAll(/"(csv_invoice_number_[a-z_]+)"/g)
		].map((x) => x[1]);
		expect(skipCodes.length).toBeGreaterThan(10);
		expect(csvCodes).toHaveLength(4);
		for (const code of [...skipCodes, ...csvCodes]) {
			expect(CODED_REFUSAL_CODES, `no sentence for "${code}"`).toContain(code);
		}
	});

	it.each([
		['card_skip_not_found', {}],
		['card_skip_not_payable', { status: 'ready_for_review' }],
		['card_skip_vendor_changed', {}],
		['card_skip_lock_timeout', {}],
		['card_skip_already_carded', { card_id: 'c1' }],
		['card_skip_blocked', { exception_type: 'quality_hold' }],
		['card_skip_vendor_not_payable', { vendor_status: 'unverified' }],
		['card_skip_live_payment', {}],
		['card_skip_erp_void_in_progress', {}],
		['card_skip_credit_conflict', {}],
		['card_skip_nothing_owed', {}],
		['card_skip_vendor_unscreenable', {}],
		['card_skip_compliance_hold', { verdict: 'hold' }],
		['card_skip_erp_bill', { erp_reason: 'erp_bill_not_open' }],
		['card_skip_currency_unknown', {}],
		['card_skip_home_currency_invalid', {}],
		['card_skip_issue_failed', {}],
		['cards_not_enabled', {}]
	] as [string, Record<string, unknown>][])('%s is stated in every shipped locale', (code, params) => {
		for (const [locale, messages] of LOCALES) {
			// A skip is `coded_refusal`'s shape plus the invoice id.
			const out = localizeApiDetail(
				{ invoice_id: 'i1', ...detail(code, params) },
				translator(messages as Record<string, string>, locale)
			);
			expect(out, `${locale} ${code}`).toBeTruthy();
			expect(out, `${locale} ${code}`).not.toContain('{');
			expect(out).not.toBe('server English');
		}
	});

	it('states every card-cancel refusal the backend defines, in every shipped locale', () => {
		const codes = [
			...new Set(
				[
					// The `CARD_CANCEL_* = "…"` constants: the void's outcome tags
					// (`card_cancel_rejected`, …) are audit values, not refusals.
					...backendSource('services/card_issuance.py').matchAll(
						/^CARD_CANCEL_[A-Z_]+ = "(card_cancel_[a-z_]+)"/gm
					),
					...backendSource('api/cards.py').matchAll(/^CARD_CANCEL_[A-Z_]+ = "(card_cancel_[a-z_]+)"/gm)
				].map((x) => x[1])
			)
		].sort();
		expect(codes).toEqual([
			'card_cancel_already_cancelled',
			'card_cancel_payment_live',
			'card_cancel_settlement_refused',
			'card_cancel_spent',
			'card_cancel_unconfirmed'
		]);
		for (const code of codes) {
			const params = code === 'card_cancel_spent' ? { status: 'charged' } : {};
			for (const [locale, messages] of LOCALES) {
				const out = localizeApiDetail(
					detail(code, params),
					translator(messages as Record<string, string>, locale)
				);
				expect(out, `${locale} ${code}`).toBeTruthy();
				expect(out, `${locale} ${code}`).not.toContain('{');
				expect(out).not.toBe('server English');
			}
		}
		// The spent card's status is named by its label, never the raw value.
		expect(codedRefusalText('card_cancel_spent', { status: 'completed' }, enT)).toContain(
			en['payments.cardStatus.completed']
		);
	});

	it('names the issuer of a card the configured provider did not make, in every locale', () => {
		const code = /^CARD_ISSUER_CHANGED = "([a-z_]+)"/m.exec(
			backendSource('services/card_issuance.py')
		)?.[1];
		expect(code).toBe('card_issuer_changed');
		for (const [locale, messages] of LOCALES) {
			const t = translator(messages as Record<string, string>, locale);
			const out = localizeApiDetail(detail('card_issuer_changed', { provider: 'lithic' }), t);
			expect(out, locale).toContain('lithic');
			expect(out, locale).not.toContain('{');
			// The void dialog states the same tag as a card outcome.
			expect(voidCardOutcomeLabelKey('card_issuer_changed')).toBe(
				'payments.void.card.outcome.issuerChanged'
			);
			expect(t('payments.void.card.outcome.issuerChanged'), locale).toBeTruthy();
		}
	});

	it('states every leave-workspace refusal the backend defines, in every shipped locale', () => {
		const codes = [
			...backendSource('api/memberships.py').matchAll(
				/^MEMBERSHIP_LEAVE_[A-Z_]+ = "(membership_leave_[a-z_]+)"/gm
			)
		]
			.map((x) => x[1])
			.sort();
		expect(codes).toEqual([
			'membership_leave_last_admin',
			'membership_leave_only_workspace',
			'membership_leave_unrecorded'
		]);
		// The owner's refusal comes from `services/workspace_owner.py`.
		for (const code of [...codes, 'workspace_owner_protected']) {
			for (const [locale, messages] of LOCALES) {
				const out = localizeApiDetail(
					detail(code),
					translator(messages as Record<string, string>, locale)
				);
				expect(out, `${locale} ${code}`).toBeTruthy();
				expect(out).not.toBe('server English');
			}
		}
	});

	it('states the membership and account-proof refusals in every shipped locale', () => {
		// The backend's literals: a rename on either side fails here.
		expect(backendSource('services/memberships.py')).toContain(
			'MEMBERSHIP_ENDED = "membership_ended"'
		);
		expect(backendSource('api/auth.py')).toContain(
			'ACCOUNT_PROOF_REQUIRED = "account_proof_required"'
		);
		expect(backendSource('api/auth.py')).toContain('WORKSPACE_REQUIRED = "workspace_required"');
		expect(backendSource('api/auth.py')).toContain(
			'MFA_ENROLL_SIGN_IN_AGAIN = "mfa_enroll_sign_in_again"'
		);
		expect(backendSource('api/account_privacy.py')).toContain(
			'ACCOUNT_ERASURE_BLOCKED = "account_erasure_blocked"'
		);
		expect(backendSource('api/account_privacy.py')).toContain(
			'ACCOUNT_EXPORT_UNRECORDED = "account_export_unrecorded"'
		);
		expect(backendSource('api/privacy.py')).toContain('ERASURE_LAST_ADMIN = "erasure_last_admin"');
		const emailChange = [
			'email_change_address_invalid',
			'email_change_same_address',
			'email_change_managed',
			'email_change_ownership_open',
			'email_change_invalid',
			'email_change_unavailable',
			'email_changed_not_signed_out'
		];
		for (const code of emailChange) {
			expect(backendSource('api/account_email.py')).toContain(
				`${code.toUpperCase()} = "${code}"`
			);
		}
		expect(backendSource('api/admin.py')).toContain(
			'OWN_EMAIL_CHANGE_ELSEWHERE = "own_email_change_elsewhere"'
		);
		expect(backendSource('api/admin.py')).toContain(
			'MEMBER_EMAIL_CHANGE_UNAVAILABLE = "member_email_change_unavailable"'
		);
		expect(backendSource('api/admin.py')).toContain(
			'MEMBER_REACTIVATION_UNAVAILABLE = "member_reactivation_unavailable"'
		);
		for (const code of [
			...emailChange,
			'member_email_change_unavailable',
			'member_reactivation_unavailable',
			'membership_ended',
			'account_proof_required',
			'mfa_enroll_sign_in_again',
			'workspace_required',
			'account_erasure_blocked',
			'account_export_unrecorded',
			'erasure_last_admin'
		]) {
			for (const [locale, messages] of LOCALES) {
				const out = localizeApiDetail(
					detail(code),
					translator(messages as Record<string, string>, locale)
				);
				expect(out, `${locale} ${code}`).toBeTruthy();
				expect(out, `${locale} ${code}`).not.toBe('server English');
			}
		}
		for (const [locale, messages] of LOCALES) {
			const out = localizeApiDetail(
				{
					code: 'wrong_workspace',
					message: 'server English',
					params: {
						sign_in_url: null,
						workspaces: [{ name: 'Globex', sign_in_url: 'https://globex.feohledger.com/login' }]
					}
				},
				translator(messages as Record<string, string>, locale)
			);
			expect(out, locale).toBeTruthy();
			expect(out, locale).not.toBe('server English');
			expect(out, locale).not.toContain('Globex');
		}
	});

	it('states a role delete refused while members hold the role, in every locale', () => {
		expect(backendSource('api/refusals.py')).toContain('ROLE_IN_USE = "role_in_use"');
		for (const [locale, messages] of LOCALES) {
			const t = translator(messages as Record<string, string>, locale);
			const out = localizeApiDetail(
				{ code: 'role_in_use', message: 'server English', params: { count: 3 } },
				t
			);
			expect(out, locale).not.toBe('server English');
			expect(out, locale).toContain('3');
			// A count it cannot read states nothing, so the caller shows the server's sentence.
			expect(
				localizeApiDetail({ code: 'role_in_use', message: 'server English', params: {} }, t),
				locale
			).toBeNull();
		}
	});

	it('states an override of a deferred erasure or a delete that is refused, and a report nobody receives, in every locale (decisions §859, §864, §888)', () => {
		for (const code of [
			'erasure_override_blocked',
			'erasure_override_not_deferred',
			'user_delete_override_blocked',
			'scheduled_report_no_recipients',
			'erasure_report_being_sent'
		]) {
			expect(backendSource('api/refusals.py')).toContain(`= "${code}"`);
			for (const [locale, messages] of LOCALES) {
				const out = localizeApiDetail(
					{ code, message: 'server English', params: { blockers: { open_approvals: 1 } } },
					translator(messages as Record<string, string>, locale)
				);
				expect(out, `${locale} ${code}`).toBeTruthy();
				expect(out, `${locale} ${code}`).not.toBe('server English');
				expect(out, `${locale} ${code}`).not.toContain('refusal.');
			}
		}
	});

	it('states a refused extension of an erasure’s answer date, with its dates, in every locale (decisions §867)', () => {
		const cases = [
			['erasure_extension_not_deferred', {}, 0],
			['erasure_extension_too_late', { tell_by: '2027-01-12' }, 1],
			['erasure_extension_at_limit', { latest: '2027-03-12' }, 1],
			['erasure_extension_date_out_of_range', { after: '2027-01-12', latest: '2027-03-12' }, 2]
		] as const;
		for (const [code, params, dates] of cases) {
			expect(backendSource('api/refusals.py')).toContain(`= "${code}"`);
			for (const [locale, messages] of LOCALES) {
				const t = translator(messages as Record<string, string>, locale);
				const out = localizeApiDetail({ code, message: 'server English', params }, t);
				expect(out, `${locale} ${code}`).toBeTruthy();
				expect(out, `${locale} ${code}`).not.toBe('server English');
				expect(out, `${locale} ${code}`).not.toMatch(/refusal\.|[{}]|2027-0/);
				expect(out?.match(/2027/g) ?? [], `${locale} ${code}`).toHaveLength(dates);
			}
		}
		// A date it cannot read is not half-stated: the server's sentence shows.
		const [, en] = LOCALES[0];
		expect(
			localizeApiDetail(
				{ code: 'erasure_extension_too_late', message: 'server English', params: {} },
				translator(en as Record<string, string>, 'en')
			)
		).toBeNull();
	});

	it('lists what holds an erasure or a delete, and always says the way out', () => {
		expect(backendSource('api/refusals.py')).toContain(
			'ERASURE_OPEN_RECORDS = "erasure_open_records"'
		);
		expect(backendSource('api/refusals.py')).toContain(
			'USER_DELETE_OPEN_RECORDS = "user_delete_open_records"'
		);
		// The kinds are the server's, in its order: a kind added there fails here.
		const kinds = [
			...backendSource('services/segregation_holds.py')
				.split('KINDS: tuple[str, ...] = (')[1]
				.split(')')[0]
				.matchAll(/KIND_([A-Z_]+)/g)
		].map((match) => match[1].toLowerCase());
		expect(kinds).toEqual([...OPEN_RECORD_KINDS]);

		const en = translator(LOCALES[0][1] as Record<string, string>, LOCALES[0][0]);
		expect(
			localizeApiDetail(
				{
					code: 'erasure_open_records',
					message: 'server English',
					params: { holds: { open_invoices: 2, open_payment_runs: 1, not_a_kind: 5 } }
				},
				en
			)
		).toBe(
			"This person can't be erased yet. Open records still name them: 2 unpaid invoices they " +
				'entered, changed or approved; 1 unfinished payment run they created. Deactivate ' +
				'them now, which ends their access, and erase them once those records are settled.'
		);
		expect(backendSource('api/refusals.py')).toContain(
			'MEMBERSHIP_LEAVE_OPEN_RECORDS = "membership_leave_open_records"'
		);
		for (const [locale, messages] of LOCALES) {
			const left = localizeApiDetail(
				{ code: 'membership_leave_open_records', message: 'server English', params: {} },
				translator(messages as Record<string, string>, locale)
			);
			expect(left, locale).toBeTruthy();
			expect(left, locale).not.toBe('server English');
			if (locale === 'en') {
				// The person cannot set aside their own hold; an admin can remove
				// them with a reason (decisions §864).
				expect(left).toContain('remove you from the workspace with a recorded reason');
			}
		}
		for (const code of ['erasure_open_records', 'user_delete_open_records']) {
			for (const [locale, messages] of LOCALES) {
				const t = translator(messages as Record<string, string>, locale);
				const every = Object.fromEntries(OPEN_RECORD_KINDS.map((kind, i) => [kind, i + 1]));
				const listed = localizeApiDetail(
					{ code, message: 'server English', params: { holds: every } },
					t
				);
				expect(listed, `${locale} ${code}`).toBeTruthy();
				expect(listed, `${locale} ${code}`).not.toContain('{');
				expect(listed, `${locale} ${code}`).not.toContain('refusal.');
				// A count the page cannot read still gets the way out, not server English.
				const bare = localizeApiDetail({ code, message: 'server English', params: {} }, t);
				expect(bare, `${locale} ${code}`).toBeTruthy();
				expect(bare, `${locale} ${code}`).not.toBe('server English');
				expect(bare, `${locale} ${code}`).not.toBe(listed);
			}
		}
	});

	it('links the kinds a list can show to that list, filtered to the person (decisions §819, §820, §827, §835, §843, §847, §852)', () => {
		const uid = '7d4c2e1a-0000-4000-8000-000000000001';
		const every = Object.fromEntries(OPEN_RECORD_KINDS.map((kind, i) => [kind, i + 1]));
		for (const [locale, messages] of LOCALES) {
			const t = translator(messages as Record<string, string>, locale);
			const links = openRecordLinks(every, uid, t);
			expect(links.map((l) => l.kind), locale).toEqual([
				'open_invoices',
				'open_receiving',
				'open_quality_inspections',
				'open_exceptions',
				'open_approvals',
				'open_approval_steps',
				'workflow_approver',
				'open_payment_runs',
				'open_expenses',
				'open_expense_preapprovals',
				'open_requisitions',
				'open_vendor_changes',
				'open_vendor_reviews',
				'open_portal_logins',
				'recurring_templates',
				'open_intake_requests'
			]);
			expect(links.map((l) => l.href)).toEqual([
				`/invoices?held_by=${uid}`,
				`/goods-receipts?held_by=${uid}`,
				`/goods-receipts?tab=inspections&held_by=${uid}`,
				`/exceptions?status=all&held_by=${uid}`,
				`/invoices?waiting_on=${uid}`,
				`/invoices?steps_on=${uid}`,
				`/workflows?held_by=${uid}`,
				`/payments?tab=runs&held_by=${uid}`,
				`/expenses?tab=reports&held_by=${uid}`,
				`/expenses?tab=preapprovals&held_by=${uid}`,
				`/requisitions?held_by=${uid}`,
				`/vendors/change-requests?held_by=${uid}`,
				`/vendors/screening?held_by=${uid}`,
				`/vendors/portal-logins?held_by=${uid}`,
				`/recurring?held_by=${uid}`,
				`/intake?held_by=${uid}`
			]);
			for (const link of links) {
				expect(link.label, locale).toBeTruthy();
				expect(link.label, locale).not.toContain('refusal.');
			}
		}
		const t = translator(LOCALES[0][1] as Record<string, string>, LOCALES[0][0]);
		// No count of a linkable kind, or no person to filter on: no link.
		expect(openRecordLinks({ open_approval_steps: 0 }, uid, t)).toEqual([]);
		expect(openRecordLinks({ open_invoices: 0 }, uid, t)).toEqual([]);
		expect(openRecordLinks(every, '', t)).toEqual([]);
	});

	it('links exactly the kinds the server can list (segregation_holds.LISTABLE_KINDS)', () => {
		// A kind linked here that the server cannot resolve would 500 its list;
		// one the server lists but this client does not link is a count the
		// admin cannot open.
		const source = backendSource('services/segregation_holds.py');
		const block = source.slice(source.indexOf('LISTABLE_KINDS = {'));
		const constants = [...block.slice(0, block.indexOf('}')).matchAll(/(KIND_[A-Z_]+):/g)].map(
			(x) => x[1]
		);
		const server = constants
			.map((name) => source.match(new RegExp(`^${name} = "([a-z_]+)"`, 'm'))?.[1])
			.sort();
		const uid = '7d4c2e1a-0000-4000-8000-000000000001';
		const every = Object.fromEntries(OPEN_RECORD_KINDS.map((kind) => [kind, 1]));
		const t = translator(LOCALES[0][1] as Record<string, string>, LOCALES[0][0]);
		expect(server.length).toBeGreaterThan(0);
		expect(openRecordLinks(every, uid, t).map((l) => l.kind).sort()).toEqual(server);
	});

	it('states every portal-login refusal the backend defines, in every shipped locale', () => {
		const codes = [
			...backendSource('api/vendors.py').matchAll(/^PORTAL_USER_[A-Z_]+ = "(portal_user_[a-z_]+)"/gm)
		]
			.map((x) => x[1])
			.sort();
		expect(codes).toEqual([
			'portal_user_address_deactivated',
			'portal_user_deactivated',
			'portal_user_erased',
			'portal_user_reactivate_unavailable'
		]);
		for (const code of codes) {
			for (const [locale, messages] of LOCALES) {
				const out = localizeApiDetail(
					detail(code),
					translator(messages as Record<string, string>, locale)
				);
				expect(out, `${locale} ${code}`).toBeTruthy();
				expect(out).not.toBe('server English');
			}
		}
	});

	it('names the invoice status, the exception type and the vendor status by their labels', () => {
		expect(codedRefusalText('card_skip_not_payable', { status: 'ready_for_review' }, enT)).toContain(
			`(this one is ${EN_ALL['invoices.status.readyForReview']})`
		);
		expect(
			codedRefusalText('card_skip_blocked', { exception_type: 'duplicate' }, enT)
		).toContain(EN_ALL['exceptions.type.duplicate']);
		expect(
			codedRefusalText('card_skip_vendor_not_payable', { vendor_status: 'unverified' }, deT)
		).toContain(de['vendors.status.unverified']);
		// A status this build has no label for is named verbatim, never blanked.
		expect(
			codedRefusalText('card_skip_vendor_not_payable', { vendor_status: 'frozen' }, enT)
		).toContain('frozen');
		// A missing param falls back to the server's sentence.
		expect(codedRefusalText('card_skip_blocked', {}, enT)).toBeNull();
		expect(codedRefusalText('card_skip_not_payable', {}, enT)).toBeNull();
	});

	it('states a CSV row that matches an existing invoice, naming both numbers', () => {
		const row = {
			row: 3,
			message: 'server English',
			code: 'csv_invoice_number_matches_existing',
			params: { invoice_number: 'INV-1', existing_invoice_id: 'x', existing_invoice_number: 'INV-001' }
		};
		expect(localizeApiDetail(row, deT)).toBe(
			interpolate(
				de['refusal.csvInvoiceNumberMatchesExisting'],
				{ number: 'INV-1', existing: 'INV-001' },
				'de'
			)
		);
	});

	it('states a match in another entity without naming that entity’s invoice (§40)', () => {
		for (const [locale, messages] of LOCALES) {
			const out = codedRefusalText(
				'csv_invoice_number_matches_other_entity',
				{ invoice_number: 'INV-1' },
				translator(messages as Record<string, string>, locale)
			);
			expect(out, locale).toContain('INV-1');
			expect(out, locale).not.toContain('{');
		}
		expect(codedRefusalText('csv_invoice_number_matches_other_entity', {}, enT)).toBeNull();
	});

	it('states a CSV row that matches an earlier row of the file, naming that row', () => {
		const out = localizeApiDetail(
			{
				row: 3,
				message: 'server English',
				code: 'csv_invoice_number_matches_row',
				params: { invoice_number: '2026 7', other_row: 2, other_invoice_number: '2026-0007' }
			},
			enT
		);
		expect(out).toBe(
			'Invoice number 2026 7 is the same as 2026-0007 on row 2 for this vendor once formatting ' +
				'is ignored, so it was not imported.'
		);
		// A row number that did not arrive as a number falls back.
		expect(
			codedRefusalText(
				'csv_invoice_number_matches_row',
				{ invoice_number: 'a', other_row: '2', other_invoice_number: 'b' },
				enT
			)
		).toBeNull();
	});

	// Every other CSV-import row error is coded too (decisions §372), so the
	// import modal never shows the server's English in another locale.
	const CSV_ROW_ERRORS = [
		['csv_malformed', {}, 'refusal.csvMalformed', {}],
		['csv_vendor_name_required', {}, 'refusal.csvVendorNameRequired', {}],
		['csv_invoice_number_required', {}, 'refusal.csvInvoiceNumberRequired', {}],
		['csv_vendor_required', {}, 'refusal.csvVendorRequired', {}],
		[
			'csv_vendor_code_ambiguous',
			{ value: 'V001' },
			'refusal.csvVendorCodeAmbiguous',
			{ value: 'V001' }
		],
		[
			'csv_vendor_code_is_erp_link',
			{ value: '77', name: 'Acme Corp', vendor: 'Seventy Seven' },
			'refusal.csvVendorCodeIsErpLink',
			{ value: '77', name: 'Acme Corp', vendor: 'Seventy Seven' }
		],
		['csv_amount_invalid', { value: 'ten' }, 'refusal.csvAmountInvalid', { value: 'ten' }],
		['csv_amount_invalid', { value: '' }, 'refusal.csvAmountMissing', {}],
		['csv_currency_required', {}, 'refusal.csvCurrencyRequired', {}],
		['csv_currency_invalid', { value: 'EURO' }, 'refusal.csvCurrencyInvalid', { value: 'EURO' }],
		['csv_status_invalid', { value: 'lost' }, 'refusal.csvStatusInvalid', { value: 'lost' }],
		[
			'csv_status_not_importable',
			{ status: 'approved' },
			'refusal.csvStatusNotImportable',
			{ status: 'approved' }
		],
		[
			'csv_status_records_history',
			{ status: 'paid' },
			'refusal.csvStatusRecordsHistory',
			{ status: 'paid' }
		],
		// The corporate-card feed's own row errors and the statement uploads'
		// currency field (decisions §377).
		['csv_card_amount_invalid', { value: 'n/a' }, 'refusal.csvCardAmountInvalid', { value: 'n/a' }],
		['csv_card_amount_invalid', { value: '' }, 'refusal.csvAmountMissing', {}],
		['csv_date_invalid', { value: '31/31/2026' }, 'refusal.csvDateInvalid', { value: '31/31/2026' }],
		['csv_date_invalid', { value: '' }, 'refusal.csvDateMissing', {}],
		['statement_currency_required', {}, 'refusal.statementCurrencyRequired', {}],
		['statement_currency_invalid', { value: 'EURO' }, 'refusal.statementCurrencyInvalid', { value: 'EURO' }]
	] as const;

	it.each(CSV_ROW_ERRORS)(
		'states CSV row error %s from its params in every shipped locale',
		(code, params, key, vars) => {
			expect(CODED_REFUSAL_CODES).toContain(code);
			for (const [locale, messages] of [
				['en', en],
				['de', de],
				['fr', fr],
				['es', es],
				['pt-BR', ptBR],
				['ja', ja]
			] as const) {
				const table = messages as Record<string, string>;
				const out = localizeApiDetail(
					{ row: 4, message: 'server English', code, params },
					translator(table, locale)
				);
				expect(out, `${locale} ${code}`).toBe(interpolate(table[key], vars, locale));
				expect(out, `${locale} ${code}`).not.toContain('{');
			}
		}
	);

	it('falls back to the server English when a CSV row error lacks the cell it names', () => {
		expect(codedRefusalText('csv_amount_invalid', {}, enT)).toBeNull();
		expect(codedRefusalText('csv_currency_invalid', { value: ' ' }, enT)).toBeNull();
		expect(codedRefusalText('csv_status_invalid', {}, enT)).toBeNull();
		expect(codedRefusalText('csv_status_not_importable', { status: 3 }, enT)).toBeNull();
		expect(codedRefusalText('csv_status_records_history', {}, enT)).toBeNull();
		expect(
			codedRefusalText('csv_vendor_code_is_erp_link', { value: '77', name: 'Acme Corp' }, enT)
		).toBeNull();
	});
});

describe('the expense report and card reconciliation refusals (decisions §348, §361)', () => {
	const LOCALES = [
		['en', en],
		['de', de],
		['fr', fr],
		['es', es],
		['pt-BR', ptBR],
		['ja', ja]
	] as const;
	const controls = readFileSync(
		new URL('../../../../backend/app/services/expense_controls.py', import.meta.url).pathname,
		'utf8'
	);

	it('states every code `expense_controls` defines', () => {
		const codes = [...controls.matchAll(/^[A-Z_]+ = "([a-z_]+)"$/gm)].map((x) => x[1]);
		expect(codes).toContain('expense_report_locked');
		expect(codes).toContain('card_txn_currency_mismatch');
		for (const code of codes) {
			expect(CODED_REFUSAL_CODES, `no sentence for "${code}"`).toContain(code);
		}
	});

	it.each([
		['expense_fx_source_missing', 'refusal.expenseFxSourceMissing'],
		['expense_card_reconciled', 'refusal.expenseCardReconciled'],
		['expense_card_matched_field', 'refusal.expenseCardMatchedField'],
		['card_txn_not_a_charge', 'refusal.cardTxnNotACharge'],
		['expense_not_creator', 'refusal.expenseNotCreator'],
		['expense_report_foreign_line', 'refusal.expenseReportForeignLine'],
		['card_txn_expense_already_matched', 'refusal.cardTxnExpenseAlreadyMatched'],
		['card_txn_entity_mismatch', 'refusal.cardTxnEntityMismatch']
	] as [string, RefusalTestKey][])('%s is the fixed sentence %s in every locale', (code, key) => {
		for (const [locale, messages] of LOCALES) {
			const text = codedRefusalText(code, {}, translator(messages, locale));
			expect(text, `${locale} ${code}`).toBe((messages as Record<string, string>)[key]);
			expect(text, `${locale} ${code}`).toBeTruthy();
		}
	});

	it.each([
		['expense_report_locked', { status: 'approved' }, ['expenses.reports.status.approved']],
		['expense_fx_rate_unavailable', { source_currency: 'xyz', report_currency: 'USD' }, []],
		['card_txn_currency_mismatch', { transaction_currency: 'USD', expense_currency: 'EUR' }, []]
	] as [string, Record<string, unknown>, MessageKey[]][])(
		'%s fills its params in every locale',
		(code, params, labels) => {
			for (const [locale, messages] of LOCALES) {
				const text = codedRefusalText(code, params, translator(messages, locale));
				expect(text, `${locale} ${code}`).toBeTruthy();
				expect(text, `${locale} ${code}`).not.toContain('{');
				for (const v of Object.values(params)) {
					if (labels.length === 0) expect(text).toContain(String(v).toUpperCase());
				}
			}
			for (const label of labels) {
				expect(codedRefusalText(code, params, enT)).toContain(EN_ALL[label]);
			}
		}
	);

	it.each([
		['expense_report_locked', {}],
		['expense_fx_rate_unavailable', { source_currency: 'XYZ' }],
		['expense_fx_rate_unavailable', { source_currency: 'XYZ', report_currency: 'dollars' }],
		['card_txn_currency_mismatch', { transaction_currency: 'USD', expense_currency: null }]
	] as [string, Record<string, unknown>][])(
		'%s with params %j falls back to the server English',
		(code, params) => {
			expect(codedRefusalText(code, params, enT)).toBeNull();
			expect(localizeApiDetail(detail(code, params), deT)).toBeNull();
		}
	);

	it.each([
		['expense_report_policy_blocked', { count: 2 }, 'refusal.expenseReportPolicyBlocked'],
		[
			'expense_report_lines_unconverted',
			{ count: 1, currency: 'eur' },
			'refusal.expenseReportLinesUnconverted'
		]
	] as [string, Record<string, unknown>, RefusalTestKey][])(
		'states submit’s list-shaped 422 %s in every locale (decisions §378)',
		(code, params, key) => {
			const values = { count: params.count as number, currency: 'EUR' };
			for (const [locale, messages] of LOCALES) {
				const text = codedRefusalText(code, params, translator(messages, locale));
				expect(text, `${locale} ${code}`).toBe(
					interpolate((messages as Record<string, string>)[key], values, locale)
				);
				expect(text, `${locale} ${code}`).not.toMatch(/[{}#]/);
				expect(text, `${locale} ${code}`).toContain(String(params.count));
				if (params.currency) expect(text).toContain('EUR');
			}
		}
	);

	it.each([
		['expense_report_policy_blocked', {}],
		['expense_report_policy_blocked', { count: 0 }],
		['expense_report_policy_blocked', { count: '2' }],
		['expense_report_lines_unconverted', { count: 1 }],
		['expense_report_lines_unconverted', { count: 1, currency: 'dollars' }],
		['expense_report_lines_unconverted', { count: 1.5, currency: 'EUR' }]
	] as [string, Record<string, unknown>][])(
		'%s with params %j falls back to the server English',
		(code, params) => {
			expect(codedRefusalText(code, params, enT)).toBeNull();
		}
	);

	it('reaches the transport from the raw endpoint detail, in the reader’s language', () => {
		const raw = detail(
			'card_txn_currency_mismatch',
			{ transaction_currency: 'USD', expense_currency: 'EUR' },
			'Currency mismatch: transaction is USD, expense is EUR.'
		);
		const out = localizeApiDetail(raw, deT);
		expect(out).toBe(
			interpolate(
				de['refusal.cardTxnCurrencyMismatch'],
				{ transactionCurrency: 'USD', expenseCurrency: 'EUR' },
				'de'
			)
		);
		expect(out).not.toContain('Currency mismatch');
	});
});

describe('the invoice bulk-status endpoint’s own skips (`api/invoices.bulk_status_change`)', () => {
	const LOCALES = [
		['en', en],
		['de', de],
		['fr', fr],
		['es', es],
		['pt-BR', ptBR],
		['ja', ja]
	] as const;

	it('states every code the endpoint defines — the reverse of the literal pin', () => {
		const source = readFileSync(
			new URL('../../../../backend/app/api/invoices.py', import.meta.url).pathname,
			'utf8'
		);
		const codes = [...source.matchAll(/^INVOICE_[A-Z_]+ = "(invoice_[a-z_]+)"/gm)].map(
			(x) => x[1]
		);
		// Four bulk-status skips, plus the delete door's claim (decisions §577),
		// its ERP-reversal and PEPPOL refusals (§580), its open-exception
		// refusal (§810), its possibly-posted push refusal and its standing-bill
		// refusal (§812).
		expect(codes).toHaveLength(10);
		for (const code of codes) {
			expect(CODED_REFUSAL_CODES, `no sentence for "${code}"`).toContain(code);
		}
		// The skips that reuse a code stated elsewhere still need theirs here.
		for (const code of [
			'invoice_entry_window_closed',
			// A bulk approve of a row not in review (decisions §418).
			'invoice_not_in_review',
			// An invoice an AI read is under way for (decisions §996).
			'invoice_still_extracting',
			INVOICE_STALE_APPROVAL,
			INVOICE_REQUIRED_FIELDS_MISSING
		]) {
			expect(CODED_REFUSAL_CODES).toContain(code);
		}
	});

	const FIXED: [string, RefusalTestKey][] = [
		['invoice_bulk_not_found', 'refusal.invoiceBulkNotFound'],
		['invoice_still_extracting', 'refusal.invoiceStillExtracting'],
		['invoice_recall_one_at_a_time', 'refusal.invoiceRecallOneAtATime']
	];

	it.each(FIXED)('%s is the fixed sentence %s in every shipped locale', (code, key) => {
		for (const [locale, messages] of LOCALES) {
			const text = codedRefusalText(code, {}, translator(messages, locale));
			expect(text, `${locale} ${code}`).toBe((messages as Record<string, string>)[key]);
			expect(text, `${locale} ${code}`).toBeTruthy();
		}
	});

	it('invoice_status_immutable names the status by its label, in every shipped locale', () => {
		for (const [locale, messages] of LOCALES) {
			const text = codedRefusalText(
				'invoice_status_immutable',
				{ status: 'done' },
				translator(messages, locale)
			);
			expect(text, locale).toContain((messages as Record<string, string>)['invoices.status.done']);
			expect(text, locale).not.toMatch(/[{}]/);
		}
	});

	it('invoice_status_immutable without a status falls back to the server English', () => {
		expect(codedRefusalText('invoice_status_immutable', {}, enT)).toBeNull();
	});

	it('invoice_bulk_refused names the target by its label, in every shipped locale', () => {
		// The backstop for a refusal a service raised without a code (§465).
		for (const [locale, messages] of LOCALES) {
			const text = codedRefusalText(
				'invoice_bulk_refused',
				{ status: 'new' },
				translator(messages, locale)
			);
			expect(text, locale).toContain((messages as Record<string, string>)['invoices.status.new']);
			expect(text, locale).not.toMatch(/[{}]/);
		}
		expect(codedRefusalText('invoice_bulk_refused', {}, enT)).toBeNull();
	});

	it('a skip row localizes through the transport entry point the bulk toast calls', () => {
		const row = {
			id: 'x',
			reason: 'the invoice is still being read; wait for extraction to finish',
			code: 'invoice_still_extracting',
			params: {}
		};
		expect(localizeApiDetail(row, deT)).toBe(de['refusal.invoiceStillExtracting']);
	});

	it('a bulk approve of a draft states the review doors’ own refusal, in every locale', () => {
		// `POST /bulk/status → approved` skips a row not in `ready_for_review`
		// with the code the four single review doors refuse with (§418).
		const row = {
			id: 'x',
			reason: 'This invoice is not awaiting review, so it cannot be approved or rejected.',
			code: 'invoice_not_in_review',
			params: {}
		};
		for (const [locale, messages] of LOCALES) {
			const text = localizeApiDetail(row, translator(messages, locale));
			expect(text, locale).toBe((messages as Record<string, string>)['refusal.invoiceNotInReview']);
			expect(text, locale).toBeTruthy();
		}
	});
});

describe('the hand-made vendor ERP link refusals (`services/vendor_erp_manual_link.py`, decisions §415)', () => {
	const LOCALES = [
		['en', en],
		['de', de],
		['fr', fr],
		['es', es],
		['pt-BR', ptBR],
		['ja', ja]
	] as const;
	const CODES = [
		['vendor_erp_search_unavailable', 'refusal.vendorErpSearchUnavailable'],
		['vendor_erp_link_exists', 'refusal.vendorErpLinkExists'],
		['erp_vendor_already_linked', 'refusal.erpVendorAlreadyLinked'],
		['erp_vendor_not_found', 'refusal.erpVendorNotFound'],
		['erp_vendor_inactive', 'refusal.erpVendorInactive']
	] as const;

	it.each(CODES)('states %s as a fixed sentence in every shipped locale', (code, key) => {
		expect(CODED_REFUSAL_CODES).toContain(code);
		for (const [locale, messages] of LOCALES) {
			const text = codedRefusalText(code, {}, translator(messages, locale));
			expect(text, locale).toBe(messages[key]);
			expect(text, locale).toBeTruthy();
		}
	});
});

describe('/draft-run with nothing stageable in the run currency', () => {
	const LOCALES = [
		['en', en],
		['de', de],
		['fr', fr],
		['es', es],
		['pt-BR', ptBR],
		['ja', ja]
	] as const;

	it('names the currencies found and the invoices with none, in every locale', () => {
		const params = { run_currency: 'USD', currencies: ['EUR', 'GBP'], unknown_count: 2 };
		for (const [locale, messages] of LOCALES) {
			const t = translator(messages as Record<string, string>, locale);
			const text = codedRefusalText('draft_run_no_run_currency', params, t);
			expect(text, locale).not.toBeNull();
			expect(text, locale).toContain('USD');
			expect(text, locale).toContain('EUR');
			expect(text, locale).toContain('GBP');
			expect(text, locale).toContain('2');
			expect(text, locale).not.toMatch(/[{}#]/);
		}
	});

	it('states only the unknown-currency sentence when no other currency is there', () => {
		const text = codedRefusalText(
			'draft_run_no_run_currency',
			{ run_currency: 'USD', currencies: [], unknown_count: 1 },
			enT
		);
		expect(text).toBe(
			interpolate(en['refusal.draftRunCurrencyUnknown'], { count: 1 }, 'en')
		);
	});

	it.each([
		[{ run_currency: 'USD', currencies: [], unknown_count: 0 }],
		[{ run_currency: 'dollars', currencies: ['EUR'], unknown_count: 0 }],
		[{ run_currency: 'USD', currencies: 'EUR', unknown_count: 0 }],
		[{ run_currency: 'USD', currencies: ['EUR'], unknown_count: -1 }],
		[{ run_currency: 'USD', currencies: ['EUR'] }]
	] as [Record<string, unknown>][])('params %j fall back to the server English', (params) => {
		expect(codedRefusalText('draft_run_no_run_currency', params, enT)).toBeNull();
	});
});

describe('PO match rule refusals (decisions §512)', () => {
	it('states the server range through the percent formatter', () => {
		expect(codedRefusalText('match_tolerance_out_of_range', { min: '0', max: '100' }, enT)).toBe(
			'The tolerance must be between 0% and 100%.'
		);
		setActiveFormatLocale('de');
		// German puts a (narrow) no-break space before the sign.
		const de = codedRefusalText('match_tolerance_out_of_range', { min: '0', max: '100' }, deT);
		expect(de?.replace(/[\u00a0\u202f]/g, ' ')).toBe(
			'Die Toleranz muss zwischen 0 % und 100 % liegen.'
		);
	});

	it('falls back to the server sentence on malformed params', () => {
		expect(codedRefusalText('match_tolerance_out_of_range', { min: 0 }, enT)).toBeNull();
		expect(codedRefusalText('match_tolerance_too_precise', { places: '2' }, enT)).toBeNull();
	});

	it('names the precision and the fixed sentences', () => {
		expect(codedRefusalText('match_tolerance_too_precise', { places: 2 }, enT)).toBe(
			'The tolerance can have at most 2 decimal places.'
		);
		expect(localizeApiDetail(detail('match_rule_empty'), enT)).toBe(
			'Set a tolerance, an inspection requirement, or both.'
		);
		expect(localizeApiDetail(detail('match_rule_gl_account_not_found'), enT)).toBe(
			'That GL account is not in the chart of accounts.'
		);
	});
});
