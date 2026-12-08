import 'package:flutter/foundation.dart';

import 'package:feohledger_mobile/api/endpoints.dart';
import 'package:feohledger_mobile/models/organization.dart';
import 'package:feohledger_mobile/utils/sequenced_fetch.dart';

/// The org's reporting (base) currency, for **aggregate** figures the server
/// denominates in it without naming it.
///
/// The mobile counterpart of the web `orgCurrency` store
/// (`frontend/src/lib/stores/orgSettings.svelte.ts`). Both read
/// `GET /api/organization`, whose top-level `resolved_reporting_currency` is
/// the server's own answer — `currency_conversion.resolve_reporting_currency`,
/// all four rungs included — and reaches every role identically, since it
/// sits outside the role-projected `settings` block. The three client-visible
/// settings rungs (`reporting_currency`, `payments.home_currency`,
/// `invoice_defaults.currency` — admitted to every role by
/// `backend/app/services/org_settings_view.py` for precisely this consumer)
/// stay as the fallback for a pre-upgrade or cached response that omits the
/// field. See [OrgSettings.resolvedReportingCurrency].
///
/// **Not for per-row amounts.** An invoice, a contract, a payment and a
/// payment-queue row each carry their own `currency`; formatting those with
/// this code would relabel a USD invoice as GBP for a GBP-reporting tenant.
/// It is for the figures with no row to read from — today the adaptive
/// approval-patterns per-vendor averages, and the cash-flow forecast leg when
/// its cash-position sibling did not land a currency.
///
/// [currency] is `null` until resolved, and stays `null` for an org that
/// declares nothing usable. That is deliberate and is the whole reason this
/// store exists in this shape: a value substituted here would be indistinguishable
/// from one the tenant actually configured, and the figure it labelled would
/// look exactly as authoritative as a correct one (`docs/decisions.md` §119).
/// Callers pass it straight to `utils/money.dart`, which renders a bare
/// grouped figure for a `null` code.
///
/// **It also keeps the organization's display [name]** from the same read, for
/// the workspace bar every tab root carries (`WorkspaceAppBar`). No response
/// the app receives at sign-in or session restore names the organization
/// (`/auth/me` carries only its id), and this is the one read of
/// `GET /api/organization` every role makes — the route is
/// `get_current_user`, and `name` sits outside the role-projected `settings`.
/// The home shell loads it once per session start (`HomeScreen.initState`).
///
/// Not offline-cached: it is one small field on a privileged configuration
/// read, re-resolved per session, and a stale currency code mislabels every
/// figure on the screen rather than merely ageing it. The name follows the
/// same rule, so an offline launch shows the bar's fallback, the tenant slug.
class OrgCurrencyStore extends ChangeNotifier {
  static final OrgCurrencyStore instance = OrgCurrencyStore._();
  OrgCurrencyStore._();

  String? _currency;
  String? _name;
  Future<void>? _inflight;
  bool _loaded = false;

  /// The session a load belongs to. [reset] moves it on, so a read still in
  /// flight when the session ended lands on nothing: its org's name and
  /// currency never reach the next account on the device.
  final RequestSequence _session = RequestSequence();

  /// The resolved ISO 4217 code, or `null` for "not proven" — either not
  /// loaded yet or genuinely unset on the org.
  String? get currency => _currency;

  /// Has a successful load settled the question? False while in flight and
  /// after a failure, so a later screen can retry.
  bool get loaded => _loaded;

  /// The organization's display name (`GET /api/organization`'s `name`), or
  /// `null` until a load lands, after a failed one, or when the server sent a
  /// blank name. Callers fall back to the tenant slug.
  String? get name => _name;

  /// Resolve once per session. Safe to call from any screen's `initState`;
  /// concurrent callers share the one in-flight request.
  ///
  /// A failure is swallowed and does NOT mark the store loaded: the figures
  /// render bare (honest) and the next screen that needs a currency tries
  /// again. Throwing here would take down a dashboard over a label.
  Future<void> ensureLoaded() {
    if (_loaded) return Future.value();
    return _inflight ??= _load();
  }

  Future<void> _load() async {
    final session = _session.current;
    try {
      final settings = await OrganizationApi.get();
      // The session ended while this was in flight: it answers for an
      // account that is gone.
      if (!_session.isCurrent(session)) return;
      _currency = settings.resolvedReportingCurrency;
      final name = settings.name.trim();
      _name = name.isEmpty ? null : name;
      _loaded = true;
      notifyListeners();
    } catch (_) {
      // Transient failure, or a signed-out race. Keep `null` — a figure with
      // no symbol is the correct rendering of "we were never told", and a bar
      // with no name shows the tenant slug.
    } finally {
      // A newer session may already have a load of its own in flight.
      if (_session.isCurrent(session)) _inflight = null;
    }
  }

  /// Drop all in-memory state. Called on logout / forced logout through
  /// `SessionManager.endSession` — these are process-lifetime singletons, so
  /// without this the next account on the device would format its figures in
  /// the previous tenant's currency. Tests use it to decouple from run order.
  ///
  /// Moves [_session] on rather than rewinding it, so the token a stale load
  /// holds can never come round again for the next session's load.
  void reset() {
    _session.next();
    _currency = null;
    _name = null;
    _loaded = false;
    _inflight = null;
    notifyListeners();
  }
}
