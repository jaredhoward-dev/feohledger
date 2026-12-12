import 'dart:async';

import 'package:flutter/foundation.dart';

import 'package:feohledger_mobile/api/api_client.dart';
import 'package:feohledger_mobile/api/endpoints.dart';
import 'package:feohledger_mobile/config.dart';
import 'package:feohledger_mobile/l10n/ambient_localizations.dart';
import 'package:feohledger_mobile/legal_versions.generated.dart';
import 'package:feohledger_mobile/models/invoice.dart';
import 'package:feohledger_mobile/models/mfa_challenge.dart';
import 'package:feohledger_mobile/models/user.dart';
import 'package:feohledger_mobile/models/workspace.dart';
import 'package:feohledger_mobile/services/biometric_service.dart';
import 'package:feohledger_mobile/services/push_service.dart';
import 'package:feohledger_mobile/services/session.dart';
import 'package:feohledger_mobile/services/sign_in_prefill.dart';
import 'package:feohledger_mobile/utils/sequenced_fetch.dart';

/// Outcome of [AuthStore.login] / [AuthStore.completeMfa].
enum LoginOutcome {
  /// Fully signed in — a real access token is stored and the user is loaded.
  success,

  /// Password accepted but a second factor is required. [LoginResult.challenge]
  /// carries the challenge token + offered methods; the UI routes to the MFA
  /// code-entry screen.
  mfaRequired,

  /// Login failed (bad credentials, transport error, etc.). [AuthStore.error]
  /// holds the user-facing message.
  failure,
}

/// The result of a login attempt. [challenge] is non-null only when
/// [outcome] is [LoginOutcome.mfaRequired].
class LoginResult {
  final LoginOutcome outcome;
  final MFAChallenge? challenge;

  const LoginResult(this.outcome, [this.challenge]);

  bool get isSuccess => outcome == LoginOutcome.success;
}

/// Outcome of [AuthStore.acceptLegalDocuments].
enum LegalAcceptOutcome {
  /// Recorded; the profile was refreshed and no longer requires acceptance.
  accepted,

  /// The server refused the versions this build carries (422
  /// `legal_acceptance_required`): the Terms or Privacy Policy changed after
  /// the app was built. Asking again would send the same versions, so the
  /// screen says to update the app instead (decisions §498).
  appOutdated,

  /// Anything else (429, transport, 5xx): [AuthStore.legalError] holds the
  /// app's standard message for it.
  failed,
}

/// The coded refusal `POST /api/auth/legal-acceptance` answers a stale version
/// with (`backend/app/services/legal_acceptance.LEGAL_ACCEPTANCE_REQUIRED`).
const kLegalAcceptanceRequiredCode = 'legal_acceptance_required';

class AuthStore extends ChangeNotifier with SequencedFetch {
  static final AuthStore instance = AuthStore._();
  AuthStore._();

  User? _user;
  bool _loading = false;
  String? _error;
  Object? _errorDetail;

  User? get user => _user;
  bool get loading => _loading;
  String? get error => _error;

  /// The raw decoded `detail` behind [error] when the server coded it — the
  /// sign-in challenge's wrong code (`mfa_code_invalid`), which the code
  /// screen states through `localizeCodedRefusal` with [error] as the
  /// fallback. Cleared with [error].
  Object? get errorDetail => _errorDetail;
  bool get loggedIn => _user != null;

  SignInRefusal? _signInRefusal;

  /// Set when the last [login] was refused because the account does not
  /// belong on the workspace typed (403 `wrong_workspace`), or named none
  /// while belonging to several (400 `workspace_required`). The sign-in
  /// screen lists what the server named under [error]. Cleared with [error].
  SignInRefusal? get signInRefusal => _signInRefusal;

  bool _switching = false;

  /// A [switchWorkspace] is ending this session.
  bool get switching => _switching;

  bool _acceptingLegal = false;

  /// The request token of the accept that set [_acceptingLegal], so a stale
  /// accept resolving after a newer one started never lowers the newer one's
  /// flag.
  int? _acceptToken;
  String? _legalError;

  /// The signed-in user has not accepted the Terms / Privacy versions in force
  /// (`/me`'s `legal_acceptance_required`). `AuthGate` shows the blocking
  /// accept screen instead of the app shell while this holds (§498).
  bool get legalAcceptanceRequired => _user?.legalAcceptanceRequired ?? false;

  /// A `POST /api/auth/legal-acceptance` is in flight.
  bool get acceptingLegal => _acceptingLegal;

  /// The standard error text for a [LegalAcceptOutcome.failed] accept.
  String? get legalError => _legalError;

  bool get isAdmin => _user?.isAdmin ?? false;
  bool get isManager => _user?.isManager ?? false;
  bool get isCfo => _user?.isCfo ?? false;
  bool get isClerkOnly => _user?.isClerkOnly ?? false;
  // Exception-queue actions and contract lifecycle — both
  // require_roles(ROLE_ADMIN, ROLE_AP_MANAGER) on the backend. NOT the invoice
  // approve gate; that is [canApproveInvoice].
  bool get canApprove => isAdmin || isManager;
  // Approving / rejecting an invoice — POST /api/invoices/{id}/{approve,reject}
  // are require_permission(PERM_INVOICE_APPROVE), which the CFO holds by
  // default and a custom role can be granted. Gating this on admin/ap_manager
  // hid the Approvals tab and the Approve button from the CFO — the one role
  // the `require_cfo_above` gate (services/review.py) demands for a high-value
  // invoice — so such an invoice could not be approved from mobile at all.
  //
  // It gates the Approvals TAB only (`home_screen`): whether this user reviews
  // invoices at all, the permission the server lists on `/auth/me`. Whether to
  // offer Approve / Reject on a given invoice is the server's per-invoice
  // verdict (`GET /api/invoices/{id}/review-actions`), read by the detail
  // screen and the approvals queue; never gate those buttons on this.
  bool get canApproveInvoice => _user?.can(kPermInvoiceApprove) ?? false;
  bool get canViewPayments => isAdmin || isManager || isCfo;
  // Vendor verify/reject + ERP sync — mirrors the backend gate on those
  // routes (require_roles(ROLE_ADMIN, ROLE_AP_MANAGER)). Vendor *reads* are
  // open to CFO too, but the mutating actions are not.
  bool get canManageVendors => isAdmin || isManager;
  // Creating / executing payment runs — backend gate is admin/ap_manager/cfo
  // (same as viewing payments). CFO sign-off on over-threshold runs is a
  // separate server-side gate surfaced via `requires_cfo_approval`.
  bool get canManagePayments => isAdmin || isManager || isCfo;
  // CFO sign-off on an over-threshold payment run has no getter here: the
  // Runs tab offers it from the run detail's `actions.approve` verdict, which
  // carries the strict cfo role AND maker-checker (the CFO who created the
  // run is refused) — a role check alone offered that CFO an Approve that
  // could only 403.
  // Recording a payment made outside FeohLedger — `POST
  // /api/payments/record-outside` is require_permission(PERM_PAYMENT_RECORD_
  // EXTERNAL), held by admin / ap_manager / cfo by default and grantable to a
  // custom role, so it is the permission, never a role list. It gates whether
  // the queue shows "Record as paid" at all; whether a given row may be
  // recorded is that row's server verdict (`record_outside_refusal`), and a
  // run's is the run detail's `actions.record_outside`.
  bool get canRecordExternalPayment =>
      _user?.can(kPermPaymentRecordExternal) ?? false;
  // Invoice field editing at any editable status — the manage roles
  // (admin / ap_manager / cfo) of `backend/app/api/invoice_entry.py`.
  bool get canEditInvoice => isAdmin || isManager || isCfo;
  // Invoice ENTRY — PATCH /api/invoices/{id}, upload and the other entry
  // routes take `ap_clerk` too (INVOICE_ENTRY_ROLES), but hold a caller with
  // none of the manage roles to the entry window ([Invoice.inEntryWindow]),
  // which closes at submit. Use [canEditInvoiceRow] for a specific invoice.
  bool get canEnterInvoice =>
      canEditInvoice || (_user?.hasRole('ap_clerk') ?? false);
  // Whether the edit affordance applies to [invoice]: a manager edits up to
  // the immutable statuses, an entry-only caller only inside the window.
  bool canEditInvoiceRow(Invoice invoice) =>
      invoice.status.isEditable &&
      canEnterInvoice &&
      (canEditInvoice || invoice.inEntryWindow);
  // Bulk invoice operations — mobile's selection mode carries delete and the
  // full status-target list, so it is gated on the manage roles
  // (POST /api/invoices/bulk/delete is admin/ap_manager/cfo). A clerk's
  // narrower bulk/status reach (submit / resubmit only) is web-only.
  bool get canBulkEditInvoices => isAdmin || isManager || isCfo;
  // Admin surfaces — user management + organization settings. Both backend
  // surfaces (/api/admin/*, PATCH /api/organization) are admin-only.
  bool get isOrgAdmin => isAdmin;
  // Predictive cash-flow forecast — mirrors the backend analytics gate
  // (_CFO_ROLES = admin, cfo on /analytics/cashflow_forecast + /cash_position).
  // Note: ap_manager is deliberately excluded (it's a privileged CFO surface).
  bool get canViewCashFlow => isAdmin || isCfo;
  // Workflow management (read-only on mobile) — mirrors the web nav
  // `roles: ['admin']`. The GET /api/workflows reads are open to any authed
  // user, so this is a UI gate matching the desktop entry point, not a security
  // boundary.
  bool get canViewWorkflows => isAdmin;
  // Adaptive AI workflows (read) — mirrors the backend `_READ_ROLES` on every
  // /api/adaptive route (admin / ap_manager / cfo). Clerks are excluded there,
  // so the Settings entry point is hidden for them rather than handing them a
  // guaranteed 403 on first paint.
  bool get canViewAdaptive => isAdmin || isManager || isCfo;
  // Recording a quality inspection — mirrors
  // require_roles(ROLE_ADMIN, ROLE_AP_MANAGER) on POST /api/inspections. The
  // inspection *list* and detail are `get_current_user` (role-open), so every
  // role can read the queue and only these two get the record affordance —
  // the same split the web /goods-receipts Inspections tab applies.
  bool get canRecordInspection => isAdmin || isManager;
  // Recording a goods receipt — mirrors `RECEIPT_ENTRY_ROLES`
  // (require_roles(ROLE_ADMIN, ROLE_AP_MANAGER, ROLE_AP_CLERK)) on
  // POST /api/goods-receipts. A CFO is not offered the form: receiving is a
  // duty segregated from approval (backend decisions §267).
  bool get canRecordGoodsReceipt =>
      isAdmin || isManager || (_user?.hasRole('ap_clerk') ?? false);

  /// Drop all in-memory state. Called on logout / forced logout through
  /// `SessionManager.endSession` — this is a process-lifetime singleton, so
  /// without this a signed-out user would still be `loggedIn` for the next
  /// account on the device. Tests use it to decouple from run order.
  void reset() {
    _user = null;
    _loading = false;
    _error = null;
    _errorDetail = null;
    _signInRefusal = null;
    _acceptingLegal = false;
    _legalError = null;
    // A profile refresh still in flight belongs to the session that just
    // ended; bumping the sequence drops its answer.
    nextRequestToken();
    notifyListeners();
  }

  /// Restore a persisted session on app start. Returns whether the stored
  /// token still resolves to a usable profile.
  ///
  /// Only an actual auth **rejection** tears the session down. A transport
  /// failure (offline, DNS, timeout) says nothing about the token's validity,
  /// and tearing down on one would clear the credentials AND wipe the offline
  /// cache — destroying exactly the data offline mode exists to serve, at
  /// precisely the moment it's needed. So on a transport failure the token and
  /// the cache are left intact; the user re-authenticates when connectivity is
  /// back and `_loadUser` re-installs the same scope over the same rows.
  Future<bool> init() async {
    await ApiClient().init();
    if (!ApiClient().hasToken) return false;
    try {
      await _loadUser();
      notifyListeners();
      return true;
    } on ApiException catch (e) {
      // The 401 handler in ApiClient already ran clearSession(); this is
      // belt-and-braces for any other path that surfaces a 401. A device
      // session still held was not refused (decisions §796): its trade got
      // no answer, and the session waits for the next one.
      if (e.statusCode == 401 && !ApiClient().hasDeviceSession) {
        await ApiClient().clearSession();
      }
      return false;
    } catch (_) {
      // Transport failure — keep credentials and cache.
      return false;
    }
  }

  /// Password login. On a clean login this stores the JWT and loads the user
  /// ([LoginOutcome.success]). When the backend returns an MFA challenge
  /// instead of a token, NO token is stored and the result carries the
  /// [MFAChallenge] so the UI can route to the code-entry screen
  /// ([LoginOutcome.mfaRequired]). Errors set [error] and return
  /// [LoginOutcome.failure].
  Future<LoginResult> login(String email, String password, String tenant) async {
    _loading = true;
    _error = null;
    _errorDetail = null;
    _signInRefusal = null;
    notifyListeners();

    try {
      await ApiClient().setTenant(tenant);
      final data = await AuthApi.login(email, password);

      // MFA challenge — the password was accepted but a second factor is
      // required. Don't store a token; hand the challenge back to the UI.
      if (MFAChallenge.isChallenge(data)) {
        _loading = false;
        notifyListeners();
        return LoginResult(
          LoginOutcome.mfaRequired,
          MFAChallenge.fromJson(data),
        );
      }

      await _finishAuth(data);
      _loading = false;
      notifyListeners();
      return const LoginResult(LoginOutcome.success);
    } catch (e) {
      _loading = false;
      _signInRefusal = e is ApiException
          ? SignInRefusal.fromDetail(e.statusCode, e.detail)
          : null;
      _error = _signInError(e, _signInRefusal);
      notifyListeners();
      return const LoginResult(LoginOutcome.failure);
    }
  }

  /// The sentence for a failed sign-in.
  ///
  /// A refusal that names where the sign-in belongs says so: the server only
  /// sends one after the password was right. One that names nothing keeps
  /// the wrong-password sentence, as every other refusal does, so the screen
  /// tells a stranger nothing a wrong password would not. An ended membership
  /// is the person's own state in the workspace they typed, stated plainly.
  static String _signInError(Object e, SignInRefusal? refusal) {
    if (e is! ApiException) return describeApiError(e);
    final l = ambientLocalizations();
    if (refusal != null && refusal.workspaces.isNotEmpty) {
      return l.loginWrongWorkspace(refusal.workspaces.length);
    }
    return sessionRefusalMessage(e.detail) ?? l.authInvalidCredentials;
  }

  /// Complete the MFA step: trade the challenge token + a code for the real
  /// access token via `POST /api/auth/mfa/verify`, then load the user — exactly
  /// the same token-storage tail as the no-MFA login path. [method] is `totp`
  /// or `email`. A wrong / expired code surfaces a friendly [error] and returns
  /// [LoginOutcome.failure] (the UI keeps the user on the code screen to retry).
  Future<LoginResult> completeMfa({
    required String challengeToken,
    required String code,
    required String method,
  }) async {
    _loading = true;
    _error = null;
    _errorDetail = null;
    notifyListeners();

    try {
      final data = await AuthApi.verifyMfa(
        challengeToken: challengeToken,
        code: code,
        method: method,
      );
      await _finishAuth(data);
      _loading = false;
      notifyListeners();
      return const LoginResult(LoginOutcome.success);
    } catch (e) {
      _loading = false;
      // 401 = wrong/expired code or a stale challenge. Anything else is a
      // transport problem. Neither leaks why (no enumeration).
      _error = e is ApiException
          ? (e.statusCode == 401
              ? ambientLocalizations().authInvalidCode
              : ambientLocalizations().authVerifyCodeFailed)
          : describeApiError(e);
      _errorDetail = e is ApiException && e.statusCode == 401 ? e.detail : null;
      notifyListeners();
      return const LoginResult(LoginOutcome.failure);
    }
  }

  /// Ask the backend to email a one-time code (email-OTP backup factor).
  /// Returns true on success; on failure sets [error] and returns false so the
  /// code screen can show a retry affordance.
  Future<bool> requestEmailOtp(String challengeToken) async {
    _error = null;
    _errorDetail = null;
    try {
      await AuthApi.requestEmailOtp(challengeToken);
      return true;
    } catch (e) {
      _error = e is ApiException
          ? ambientLocalizations().authEmailCodeFailed
          : describeApiError(e);
      notifyListeners();
      return false;
    }
  }

  /// Shared token-storage tail for both the no-MFA login and the post-MFA
  /// verify paths: persist the JWT (and the device credential, when the
  /// server granted a device session) to secure storage and load the profile.
  ///
  /// A device session turns the device check on by default (decisions §796):
  /// a phone that stays signed in for weeks asks for Face ID, a fingerprint
  /// or the device PIN when it is opened, unless the person has already
  /// chosen in Settings.
  Future<void> _finishAuth(Map<String, dynamic> data) async {
    final api = ApiClient();
    final answered = data['device_token'];
    final deviceToken = answered is String && answered.isNotEmpty
        ? answered
        : null;
    // Always, also with none: a sign-in through the device-check lock finds
    // the locked session's credential still stored.
    await api.setDeviceToken(deviceToken);
    await api.setToken(data['access_token'] as String);
    if (deviceToken != null) {
      await BiometricService.instance.enableByDefault();
    }
    await _loadUser();
  }

  /// Load the profile and bind the device's local state (offline cache + store
  /// singletons) to this `(tenant, user)` BEFORE publishing the user — a
  /// different session than the cache last saw purges it, and that purge also
  /// resets the stores. Assigning [_user] afterwards keeps it from being
  /// cleared by its own sign-in.
  Future<void> _loadUser() async {
    final user = await AuthApi.me();
    final tenantSlug = AppConfig.tenantSlug;
    if (tenantSlug == null || tenantSlug.isEmpty) {
      // Tenant unknown (shouldn't happen — login sets it, restore reads it
      // back). Rather than mint a scope every tenant with this user would
      // share, leave the cache torn down and inert: the app still works
      // online, it just can't cache.
      await SessionManager.endSession();
    } else {
      await SessionManager.beginSession(
        tenantSlug: tenantSlug,
        userId: user.id,
      );
    }
    // A workspace offered to a sign-in screen that never opened is not the
    // next sign-out's to find.
    SignInPrefill.take();
    _user = user;
  }

  /// Re-read `GET /api/auth/me` for the signed-in user — on app resume, so a
  /// Terms / Privacy version bump (or an acceptance made on the web) reaches a
  /// session that stayed open. Best-effort: a transport failure keeps the
  /// profile already held, and a 401 has already ended the session inside
  /// `ApiClient`. A newer refresh or an acceptance supersedes this one
  /// ([SequencedFetch]), so a `/me` read that started before the user accepted
  /// cannot put the accept screen back after it.
  ///
  /// It never supersedes an acceptance already in flight: the accept's own
  /// response is the fresher profile, and taking a newer token here would
  /// discard it and leave the accept screen stuck "accepting".
  Future<void> refreshProfile() async {
    final current = _user;
    if (current == null || _acceptingLegal) return;
    final token = nextRequestToken();
    try {
      final fresh = await AuthApi.me();
      if (!isCurrentRequest(token) || _user?.id != current.id) return;
      _user = fresh;
      notifyListeners();
    } catch (_) {
      // Keep the held profile; see above.
    }
  }

  /// A call was refused by the server-side Terms / Privacy gate (403
  /// `legal_acceptance_required`, decisions §505) — the documents changed
  /// while this session stayed open. Re-read the profile, whose flag then puts
  /// `LegalAcceptScreen` up. Once the flag is already set the step is showing,
  /// so a burst of refused calls costs one `/me`, not one each.
  void legalAcceptanceRefused() {
    if (_user == null || legalAcceptanceRequired) return;
    unawaited(refreshProfile());
  }

  /// Accept the Terms of Service and Privacy Policy versions this build was
  /// generated with (`lib/legal_versions.generated.dart`, from the backend's
  /// `CURRENT_LEGAL_VERSIONS`). On success the profile is replaced by the
  /// response, whose `legal_acceptance_required` is false, so `AuthGate`
  /// moves on to the app shell.
  Future<LegalAcceptOutcome> acceptLegalDocuments() async {
    if (_user == null || _acceptingLegal) return LegalAcceptOutcome.failed;
    final token = nextRequestToken();
    _acceptingLegal = true;
    _acceptToken = token;
    _legalError = null;
    notifyListeners();
    try {
      final fresh = await AuthApi.acceptLegalDocuments(
        termsVersion: kTermsVersion,
        privacyVersion: kPrivacyVersion,
      );
      if (!isCurrentRequest(token)) return _supersededAccept(token);
      _user = fresh;
      _acceptingLegal = false;
      notifyListeners();
      return LegalAcceptOutcome.accepted;
    } catch (e) {
      if (!isCurrentRequest(token)) return _supersededAccept(token);
      _acceptingLegal = false;
      if (_isStaleVersionRefusal(e)) {
        notifyListeners();
        return LegalAcceptOutcome.appOutdated;
      }
      _legalError = describeApiError(e);
      notifyListeners();
      return LegalAcceptOutcome.failed;
    }
  }

  /// A newer request (a sign-out's [reset]) took the sequence while the accept
  /// was in flight. Its response is discarded, but the in-flight flag it set
  /// must still come down: left up, the screen stays on its busy state and the
  /// guard at the top of [acceptLegalDocuments] refuses every retry.
  LegalAcceptOutcome _supersededAccept(int token) {
    if (_acceptingLegal && _acceptToken == token) {
      _acceptingLegal = false;
      notifyListeners();
    }
    return LegalAcceptOutcome.failed;
  }

  static bool _isStaleVersionRefusal(Object e) {
    if (e is! ApiException || e.statusCode != 422) return false;
    final detail = e.detail;
    return detail is Map && detail['code'] == kLegalAcceptanceRequiredCode;
  }

  /// Sign out. The local teardown (offline cache + every store singleton) runs
  /// inside `ApiClient.clearSession()`, which `AuthApi.logout` calls — the same
  /// chokepoint a 401-forced logout goes through.
  ///
  /// The device's push registration belongs to the membership being left, so
  /// it is removed first, while the token that may remove it still works
  /// (best effort; `PushService.unregisterFromBackend`). The sign-out itself
  /// then names the device (`PushService.signOutDevice`), so the server
  /// removes the registration with the session when that first call was
  /// lost. [switchWorkspace] ends the session through here too: there is one
  /// way out.
  ///
  /// A second call while one is under way (a double tap, a switch started
  /// during a sign-out) joins the first instead of ending the session twice.
  Future<void> logout() => _loggingOut ??= _logout();

  Future<void>? _loggingOut;

  Future<void> _logout() async {
    try {
      await PushService.instance.unregisterFromBackend();
      await AuthApi.logout(device: PushService.instance.signOutDevice);
    } finally {
      _loggingOut = null;
      notifyListeners();
    }
  }

  /// Leave this workspace for [workspace].
  ///
  /// There is no in-place switch: entering another workspace is a sign-in on
  /// that workspace, meeting its own requirements (password, second factor),
  /// and a token issued for one workspace is never sent with another's name
  /// (decisions §698). So this ends the session exactly as [logout] does and
  /// leaves the sign-in screen that workspace and the person's own e-mail
  /// address to start from ([SignInPrefill]); the password is typed again.
  Future<void> switchWorkspace(Workspace workspace) async {
    if (_user == null || _switching || workspace.current) return;
    if (!workspace.canSignIn) return;
    _switching = true;
    notifyListeners();
    SignInPrefill.offer(
      SignInPrefill(workspace: workspace.slug, email: _user?.email),
    );
    try {
      await logout();
    } finally {
      _switching = false;
      notifyListeners();
    }
  }
}
