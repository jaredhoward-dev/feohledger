import 'package:feohledger_mobile/models/exception.dart';

/// `GET /api/invoices/counts` — how many invoices a filter matches, and what
/// they are worth per currency.
///
/// [total] and [totals] come from ONE statement on the server, so the
/// `count`s in [totals] add up to [total]: a screen that shows a count and its
/// money reads both off this one response, never the count off a list
/// request that resolves the set separately.
class InvoiceCounts {
  /// Every matching invoice, across statuses.
  final int total;

  /// The money of the [total] invoices, one entry per invoice currency at
  /// FACE value (never converted, never summed across currencies), coded
  /// currencies first in code order and the no-currency group last.
  ///
  /// `null` when the server did not send the field (a backend predating it,
  /// or a cache written from one): there is no figure, which is not the same
  /// as "worth nothing".
  final List<InvoiceTotalByCurrency>? totals;

  const InvoiceCounts({required this.total, this.totals});

  /// Throws [FormatException] when `total` is not a count: a tally the server
  /// did not state is not a number.
  factory InvoiceCounts.fromJson(Map<String, dynamic> json) {
    final total = json['total'];
    if (total is! int) {
      throw const FormatException('invoice counts without a total');
    }
    final raw = json['totals'];
    return InvoiceCounts(
      total: total,
      totals: raw is List
          ? [
              for (final row in raw.whereType<Map<String, dynamic>>())
                ?InvoiceTotalByCurrency.fromJsonOrNull(row),
            ]
          : null,
    );
  }

  /// The wire shape [InvoiceCounts.fromJson] reads, for the offline cache.
  Map<String, dynamic> toJson() => {
    'total': total,
    if (totals case final rows?) 'totals': [for (final t in rows) t.toJson()],
  };
}

/// One currency's share of [InvoiceCounts.totals].
class InvoiceTotalByCurrency {
  /// The invoices' own code; `null` for invoices that record none, whose
  /// figure renders without a symbol rather than a guessed one.
  final String? currency;

  /// The exact decimal string of the face sum (`exactMoneyFromJson`): the wire
  /// sends a string (a number from an older backend), and it never becomes a
  /// `double` here.
  final String amount;

  final int count;

  const InvoiceTotalByCurrency({
    required this.currency,
    required this.amount,
    required this.count,
  });

  /// `null` for a row with no readable amount — dropped, not shown as zero.
  static InvoiceTotalByCurrency? fromJsonOrNull(Map<String, dynamic> json) {
    final amount = exactMoneyFromJson(json['amount']);
    if (amount == null) return null;
    final currency = json['currency'];
    final count = json['count'];
    return InvoiceTotalByCurrency(
      currency: currency is String ? currency : null,
      amount: amount,
      count: count is int ? count : 0,
    );
  }

  Map<String, dynamic> toJson() => {
    'currency': currency,
    'amount': amount,
    'count': count,
  };
}
