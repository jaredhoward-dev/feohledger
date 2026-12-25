import 'package:flutter/foundation.dart';

import 'package:feohledger_mobile/api/api_client.dart';
import 'package:feohledger_mobile/api/endpoints.dart';
import 'package:feohledger_mobile/models/payment.dart';
import 'package:feohledger_mobile/services/offline_store.dart';
import 'package:feohledger_mobile/stores/payment_queue_store.dart' show RecordOutcome;
import 'package:feohledger_mobile/utils/paged_fetch.dart';
import 'package:feohledger_mobile/utils/sequenced_fetch.dart';
import 'package:feohledger_mobile/utils/usd_figure_input.dart';

/// Payment history — `GET /api/payments` — for the Payments screen.
///
/// The screen used to hold this list in `setState`, call the API itself, keep
/// no offline copy, and let a slow pull-to-refresh overwrite a newer one. The
/// store owns all three: [fetch] is ordered by [SequencedFetch], served from
/// the offline cache when the network fails ([fromCache]), and its failure is
/// [loadError] — the caught error, which the screen words through
/// `describeLoadError`.
///
/// The list is server-paged ([PagedFetch]): [fetch] reads page 1, [loadMore]
/// appends the next, and [total] is the server's count for the current
/// filter, not the rows held. Under the "needs a US-dollar figure" filter
/// that count is how many payments still lack one, however many are loaded
/// (decisions §965). Only page 1 is kept offline; a saved copy is not paged.
///
/// One action lives here: [recordUsdFigure], the US-dollar figure a person
/// states for the 1099 on a payment made in another currency, with
/// [needsUsdFigure], the server-side filter to the payments that still lack
/// one (decisions §942). Its refusal goes back to the form that asked, as a
/// [RecordOutcome], and never into [loadError]: a refused figure is not a
/// failed refresh. [actionError] stays for an action with no form of its own.
///
/// Money stays a display string end to end ([Payment.amountDisplay]); the
/// store never sums it.
class PaymentStore extends ChangeNotifier
    with SequencedFetch, PagedFetch<Payment> {
  static final PaymentStore instance = PaymentStore._();
  PaymentStore._();

  static const _cacheKey = 'payments_all';

  // The filtered list is a different list: under one key, the payments that
  // need a figure would be served offline as the whole history.
  static const _needsUsdFigureCacheKey = 'payments_needs_usd_figure';

  bool _loading = false;
  Object? _loadError;
  String? _actionError;
  bool _fromCache = false;
  bool _needsUsdFigure = false;

  /// Whether the list is filtered to the completed payments the 1099 leaves
  /// out for want of a US-dollar figure (`GET /api/payments
  /// ?needs_usd_figure=true`, the 1099's own predicate on the server).
  bool get needsUsdFigure => _needsUsdFigure;

  List<Payment> get payments => pages.items;
  bool get loading => _loading;

  /// The last **fetch** failure, as caught, when no cached copy could stand
  /// in for it. Drives the list's error state and its "couldn't refresh"
  /// banner, and nothing else.
  Object? get loadError => _loadError;

  /// The last failed action on a payment, as a sentence. Kept apart from
  /// [loadError] so a refused action is never reported as a failed refresh.
  String? get actionError => _actionError;

  /// The rows on screen came from the offline cache, not the server.
  bool get fromCache => _fromCache;

  /// Drop all in-memory state. Called on logout / forced logout through
  /// `SessionManager.endSession`, so one account's payments are never in
  /// memory for the next. Tests use it to decouple from run order.
  void reset() {
    pages.clear();
    _loading = false;
    _loadError = null;
    _actionError = null;
    _fromCache = false;
    _needsUsdFigure = false;
    debugResetSequence();
  }

  /// Turn the "needs a US-dollar figure" filter on or off and re-read. The
  /// rows of the other list are dropped first, so they are never on screen
  /// under a filter they do not answer to.
  Future<void> setNeedsUsdFigure(bool value) async {
    if (_needsUsdFigure == value) return;
    _needsUsdFigure = value;
    pages.clear();
    _fromCache = false;
    await fetch();
  }

  /// Record, or correct, [paymentId]'s US-dollar figure — `PUT
  /// /api/payments/{id}/usd-reported-amount`. Moves no money. On success the
  /// list is re-read from page 1: the row now carries the figure and a fresh
  /// verdict, and under the filter it leaves the list, which moves every later
  /// row up one, so pages already appended no longer line up with the
  /// server's and the next page would skip a row. A refusal (the plausibility
  /// question included) comes back as the outcome for the form to state, and
  /// nothing here changes.
  Future<RecordOutcome> recordUsdFigure(
    String paymentId,
    UsdFigureBody body,
  ) async {
    try {
      await PaymentApi.recordUsdFigure(paymentId, body.toJson());
    } catch (e) {
      return RecordOutcome.failed(e);
    }
    await fetch();
    return const RecordOutcome.recorded();
  }

  /// One page of the history at the current filter: [fetch] reads page 1,
  /// [loadMore] the rest.
  @override
  Future<PagedResult<Payment>> fetchPage(int page) =>
      PaymentApi.list(needsUsdFigure: _needsUsdFigure, page: page);

  @override
  Object? pageItemKey(Payment item) => item.id;

  /// A next page is read only over a settled first page: while a fetch is in
  /// flight the rows on screen are about to be replaced.
  @override
  Future<void> loadMore() async {
    if (_loading) return;
    await super.loadMore();
  }

  Future<void> fetch() async {
    // See SequencedFetch — a response superseded by a newer fetch() is
    // discarded rather than written over the newer list.
    final token = nextRequestToken();
    final needsUsdFigure = _needsUsdFigure;
    _loading = true;
    _loadError = null;
    pages.restart();
    notifyListeners();

    try {
      // The first page is what is kept offline; a saved copy carries no
      // server total and cannot be paged.
      final result = await OfflineStore.instance
          .cachedFetch<PagedResult<Payment>>(
        key: needsUsdFigure ? _needsUsdFigureCacheKey : _cacheKey,
        fetch: () => fetchPage(1),
        fromCache: (json) {
          final items = (json as List)
              .map((j) => Payment.fromJson(j as Map<String, dynamic>))
              .toList();
          return PagedResult(items, items.length);
        },
        toCache: (page) => page.items.map((p) => p.toJson()).toList(),
      );
      if (!isCurrentRequest(token)) return;
      if (result.fromCache) {
        pages.setCached(result.data.items);
      } else {
        pages.setFirstPage(result.data);
      }
      _fromCache = result.fromCache;
    } catch (e) {
      if (!isCurrentRequest(token)) return;
      // No cached copy to stand in. Rows already on screen stay (the screen
      // says "couldn't refresh" over them); they are no longer a cache copy.
      _fromCache = false;
      _loadError = e;
    }
    _loading = false;
    notifyListeners();
  }
}
