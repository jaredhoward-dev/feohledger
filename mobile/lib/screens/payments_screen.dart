import 'package:material_ui/material_ui.dart';
import 'package:flutter/scheduler.dart';

import 'package:feohledger_mobile/l10n/coded_refusal_messages.dart';
import 'package:feohledger_mobile/l10n/enum_labels.dart';
import 'package:feohledger_mobile/l10n/gen/app_localizations.dart';
import 'package:feohledger_mobile/l10n/load_error_messages.dart';
import 'package:feohledger_mobile/models/payment.dart';
import 'package:feohledger_mobile/stores/auth_store.dart';
import 'package:feohledger_mobile/stores/payment_store.dart';
import 'package:feohledger_mobile/utils/a11y.dart';
import 'package:feohledger_mobile/utils/dates.dart';
import 'package:feohledger_mobile/utils/money.dart';
import 'package:feohledger_mobile/widgets/async_list_body.dart';
import 'package:feohledger_mobile/widgets/filter_chip_bar.dart';
import 'package:feohledger_mobile/widgets/record_usd_figure_dialog.dart';

/// Payment history: the Pay tab's History page, a page of
/// `PaymentQueueScreen`'s tab view, so it has no app bar of its own. The
/// list, its offline copy and its request ordering live in [PaymentStore];
/// the body is [AsyncListBody], so a failed first load offers Retry and a
/// failed refresh over a loaded list says so. The list is paged: "Load more"
/// under the rows, with the server's count of every payment the filter
/// matches (decisions §965).
///
/// The US-dollar figure for the 1099 (decisions §942): a "No USD figure" chip
/// filters, on the server, to the completed payments that lack one, for
/// whoever holds `payment.record_external`; a row offers "Record USD figure"
/// from its own server verdict ([Payment.usdFigureVerdict]) and opens
/// `showRecordUsdFigureDialog`.
class PaymentsScreen extends StatefulWidget {
  const PaymentsScreen({super.key});

  @override
  State<PaymentsScreen> createState() => _PaymentsScreenState();
}

class _PaymentsScreenState extends State<PaymentsScreen> {
  @override
  void initState() {
    super.initState();
    // After the first frame: fetch() notifies, which must not happen while
    // the tree is still building.
    SchedulerBinding.instance.addPostFrameCallback((_) {
      PaymentStore.instance.fetch();
    });
  }

  // The refusals that mean the action does not apply to the row at all, so
  // it is not shown (the reader's role is left out by `isOffered` itself): a
  // payment that has not completed, and one that already states its dollars.
  // Any other refusal is about a figure shown on the row (a correction in a
  // filed tax year): the action stays, disabled, with the reason.
  static const _usdFigureNotApplicable = {
    'payment_usd_figure_not_completed',
    'payment_usd_figure_established',
  };

  Future<void> _recordUsdFigure(Payment p) async {
    final recorded = await showRecordUsdFigureDialog(context, p);
    if (recorded != true || !mounted) return;
    final message = AppLocalizations.of(context).usdFigureDone;
    ScaffoldMessenger.of(context).showSnackBar(
      SnackBar(content: Text(message)),
    );
    A11y.announce(context, message);
  }

  @override
  Widget build(BuildContext context) {
    final l = AppLocalizations.of(context);
    return ListenableBuilder(
      listenable: Listenable.merge([PaymentStore.instance, AuthStore.instance]),
      builder: (context, _) {
        final store = PaymentStore.instance;
        final loadError = store.loadError;
        // The filter is for whoever may record a figure
        // (`payment.record_external`, the route's own permission). While it
        // is on it stays, so it can always be turned off.
        final showFilter = store.needsUsdFigure ||
            AuthStore.instance.canRecordExternalPayment;
        final list = AsyncListBody<Payment>(
          items: store.payments,
          loading: store.loading,
          hasError: loadError != null,
          fromCache: store.fromCache,
          errorMessage: loadError == null
              ? ''
              : describeLoadError(l, loadError, l.paymentsLoadErrorPrefix),
          onRefresh: store.fetch,
          // Paged: the footer counts from the server's total for the current
          // filter, so under "No USD figure" it says how many payments still
          // need one, not how many are loaded.
          onLoadMore: store.loadMore,
          hasMore: store.hasMore,
          loadingMore: store.loadingMore,
          loadMoreFailed: store.loadMoreError != null,
          total: store.total,
          empty: Text(
            store.needsUsdFigure
                ? l.paymentsNeedsUsdFigureEmpty
                : l.paymentsEmpty,
            textAlign: TextAlign.center,
          ),
          itemBuilder: (context, p) => _row(l, p),
        );
        if (!showFilter) return list;
        // Outside the list body, which draws nothing of its own above a
        // spinner, an error or an empty state: the chip must outlast all
        // three.
        return Column(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            FilterChipBar(
              children: [
                Padding(
                  padding: const EdgeInsets.symmetric(horizontal: 4),
                  child: FilterChip(
                    key: const ValueKey('needs-usd-figure-filter'),
                    label: Text(l.paymentsFilterNeedsUsdFigure),
                    selected: store.needsUsdFigure,
                    onSelected: store.setNeedsUsdFigure,
                  ),
                ),
              ],
            ),
            Expanded(child: list),
          ],
        );
      },
    );
  }

  /// "Record USD figure" under a row, from the server's verdict on it; `null`
  /// when nothing is offered: no verdict (an older server, a saved copy), a
  /// caller without the permission, or a payment the figure does not apply
  /// to. Outside the row's merged announcement, so it is a button of its own
  /// to a screen reader, named for its payment.
  Widget? _usdFigureAction(AppLocalizations l, Payment p, String reference) {
    final verdict = p.usdFigureVerdict;
    if (!AuthStore.instance.canRecordExternalPayment ||
        !verdict.isOffered(hiddenCodes: _usdFigureNotApplicable)) {
      return null;
    }
    final label =
        p.hasUsdFigure ? l.paymentsUsdFigureCorrect : l.paymentsUsdFigureRecord;
    // Why it cannot be pressed, in the reader's language, never the server's.
    final reason = verdict.allowed
        ? null
        : localizeCodedRefusal(l, verdict.refusal) ??
            l.paymentsUsdFigureUnavailable;
    final onPressed = verdict.allowed ? () => _recordUsdFigure(p) : null;
    return Padding(
      padding: const EdgeInsetsDirectional.only(start: 72, end: 16, bottom: 8),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Semantics(
            // A node of its own: without `container` its name and tap are
            // merged into the row's announcement above it.
            container: true,
            button: true,
            enabled: onPressed != null,
            label: '$label, $reference',
            excludeSemantics: true,
            onTap: onPressed,
            child: TextButton(
              key: ValueKey('usd-figure-action-${p.id}'),
              onPressed: onPressed,
              child: Text(label),
            ),
          ),
          if (reason != null)
            Text(
              reason,
              style: TextStyle(
                color: Theme.of(context).colorScheme.onSurfaceVariant,
                fontSize: 12,
              ),
            ),
        ],
      ),
    );
  }

  Widget _row(AppLocalizations l, Payment p) {
    final reference = p.reference ?? p.id.substring(0, 8);
    // The AUTHORIZED figure, in the currency the joined invoice carries.
    // `payments` has no currency column of its own, and a null code renders
    // the bare figure — the org's reporting currency is not what this
    // payment moved. Formatted from the served string: never a double.
    final amount = formatMoneyString(p.amountDisplay, currency: p.currency);
    // Why it failed or is held — the server's CODE, localized, never the
    // free-text reason (backend decisions §669).
    final reason = paymentFailureLabel(l, p.failureCode);
    final usdFigure = _usdFigureLines(l, p);
    final detail = '${paymentMethodLabel(l, p.method)} • $reference';
    final noteStyle = TextStyle(
      color: Theme.of(context).colorScheme.onSurfaceVariant,
      fontSize: 12,
    );
    // Beside enlarged text the chip leaves the figure no width (a tile gives
    // its trailing widget all it asks for), so it goes under it instead.
    final chipBelow = MediaQuery.textScalerOf(context).scale(14) / 14 > 1.15;
    final plain = reason == null && usdFigure.isEmpty && !chipBelow;
    final usdAction = _usdFigureAction(l, p, reference);
    // One merged announcement for the whole payment row.
    final row = Semantics(
      label:
          '$amount, '
          '${paymentMethodLabel(l, p.method)}, $reference, '
          '${paymentStatusLabel(l, p.status)}'
          '${reason == null ? '' : ', $reason'}'
          '${usdFigure.map((line) => ', $line').join()}',
      excludeSemantics: true,
      child: ListTile(
        leading: _methodIcon(p.method),
        title: Text(
          amount,
          style: const TextStyle(fontWeight: FontWeight.w600),
        ),
        subtitle: plain
            ? Text(detail)
            : Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Text(detail),
                  if (reason != null)
                    Text(
                      reason,
                      key: const ValueKey('payment-failure-reason'),
                      style: noteStyle,
                    ),
                  for (final line in usdFigure) Text(line, style: noteStyle),
                  if (chipBelow)
                    Padding(
                      padding: const EdgeInsets.only(top: 4),
                      child: _statusChip(l, p.status),
                    ),
                ],
              ),
        isThreeLine: !plain,
        trailing: chipBelow ? null : _statusChip(l, p.status),
      ),
    );
    if (usdAction == null) return row;
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      mainAxisSize: MainAxisSize.min,
      children: [row, usdAction],
    );
  }

  /// The US-dollar figure recorded for the 1099 on a completed payment made in
  /// another currency, with the rate's source and date as the person stated
  /// them (backend decisions §901, §915). Empty when none is recorded, and on a
  /// payment that did not complete or was voided: the 1099 counts neither.
  List<String> _usdFigureLines(AppLocalizations l, Payment p) {
    final figure = p.usdReportedAmountDisplay;
    if (p.status != PaymentStatus.completed || figure == null) return const [];
    final source = p.usdReportedRateSource;
    final asOf = p.usdReportedAsOf;
    // A date with no time: parsed as local midnight, it keeps its day.
    final day = asOf == null ? null : DateTime.tryParse(asOf);
    return [
      // Dollars by definition of the field, whatever the payment moved.
      l.paymentsUsdReported(formatMoneyString(figure, currency: 'USD')),
      if (source != null) l.paymentsUsdRateSource(source),
      if (day != null) l.paymentsUsdRateDate(formatDate(day)),
    ];
  }

  Widget _methodIcon(PaymentMethod method) {
    final (icon, color) = switch (method) {
      PaymentMethod.ach => (Icons.account_balance, Colors.blue),
      PaymentMethod.wire => (Icons.bolt, Colors.orange),
      PaymentMethod.check => (Icons.description, Colors.grey),
      PaymentMethod.virtualCard => (Icons.credit_card, Colors.purple),
    };
    return CircleAvatar(
      backgroundColor: color.withValues(alpha: 0.15),
      child: Icon(icon, color: color, size: 20),
    );
  }

  Widget _statusChip(AppLocalizations l, PaymentStatus status) {
    // Tint drives the background/border; text uses a darkened variant so the
    // 12px bold label clears AA contrast (≥4.5:1) over the pale tint
    // (WCAG 1.4.3). Orange can't reach 4.5:1 as a true orange, so `pending`
    // uses a dark brown that reads as deep amber.
    final (color, textColor) = switch (status) {
      PaymentStatus.pending ||
      PaymentStatus.pendingCompliance => (Colors.orange, Colors.brown.shade800),
      // Same tones as the web's `PAYMENT_STATUS_TONES`: sent-and-waiting
      // shares processing's blue, reversed shares cancelled's grey.
      PaymentStatus.submitted ||
      PaymentStatus.processing => (Colors.blue, Colors.blue.shade800),
      PaymentStatus.completed => (Colors.green, Colors.green.shade900),
      PaymentStatus.failed => (Colors.red, Colors.red.shade900),
      PaymentStatus.cancelled ||
      PaymentStatus.voided => (Colors.grey, Colors.grey.shade800),
    };
    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 4),
      decoration: BoxDecoration(
        color: color.withValues(alpha: 0.15),
        borderRadius: BorderRadius.circular(12),
      ),
      child: Text(
        paymentStatusLabel(l, status),
        style: TextStyle(
          color: textColor,
          fontSize: 12,
          fontWeight: FontWeight.w600,
        ),
      ),
    );
  }
}
