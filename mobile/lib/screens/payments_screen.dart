import 'package:material_ui/material_ui.dart';
import 'package:flutter/scheduler.dart';

import 'package:feohledger_mobile/l10n/enum_labels.dart';
import 'package:feohledger_mobile/l10n/gen/app_localizations.dart';
import 'package:feohledger_mobile/l10n/load_error_messages.dart';
import 'package:feohledger_mobile/models/payment.dart';
import 'package:feohledger_mobile/stores/payment_store.dart';
import 'package:feohledger_mobile/utils/dates.dart';
import 'package:feohledger_mobile/utils/money.dart';
import 'package:feohledger_mobile/widgets/async_list_body.dart';

/// Payment history: the Pay tab's History page, a page of
/// `PaymentQueueScreen`'s tab view, so it has no app bar of its own. The
/// list, its offline copy and its request ordering live in [PaymentStore];
/// the body is [AsyncListBody], so a failed first load offers Retry and a
/// failed refresh over a loaded list says so.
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

  @override
  Widget build(BuildContext context) {
    final l = AppLocalizations.of(context);
    return ListenableBuilder(
      listenable: PaymentStore.instance,
      builder: (context, _) {
        final store = PaymentStore.instance;
        final loadError = store.loadError;
        return AsyncListBody<Payment>(
          items: store.payments,
          loading: store.loading,
          hasError: loadError != null,
          fromCache: store.fromCache,
          errorMessage: loadError == null
              ? ''
              : describeLoadError(l, loadError, l.paymentsLoadErrorPrefix),
          onRefresh: store.fetch,
          empty: Text(l.paymentsEmpty, textAlign: TextAlign.center),
          itemBuilder: (context, p) => _row(l, p),
        );
      },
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
    // One merged announcement for the whole payment row.
    return Semantics(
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
