import 'package:feohledger_mobile/models/action_verdict.dart';
import 'package:feohledger_mobile/models/payment_queue.dart';

enum PaymentMethod {
  ach('ach'),
  wire('wire'),
  check('check'),
  virtualCard('virtual_card');

  const PaymentMethod(this.value);
  final String value;

  /// Strict parse — `null` for a rail code this build doesn't know.
  ///
  /// Exists because [fromString]'s ACH fallback is only right where the value
  /// is DISPLAYED. Where the rail is a decision (the payment queue's
  /// `required_method`, which names the ONE rail a run will accept for that
  /// invoice), silently reading an unknown code as `ach` would stage the run
  /// on a rail the backend refuses — the 409 the queue exists to prevent. Such
  /// a row is treated as unselectable instead; see
  /// `PaymentQueueItem.isSelectable`.
  static PaymentMethod? tryFromString(String s) {
    for (final e in PaymentMethod.values) {
      if (e.value == s) return e;
    }
    return null;
  }

  static PaymentMethod fromString(String s) =>
      tryFromString(s) ?? PaymentMethod.ach;

}

enum PaymentStatus {
  pending('pending'),

  /// Held for compliance review (`pending_compliance`): nothing was sent to a
  /// processor, and nothing will be until a person releases or dismisses it
  /// (on the web; backend decisions §669). Read as `pending` before this
  /// value existed, which told the reader money was queued to move when it
  /// was waiting on them.
  pendingCompliance('pending_compliance'),

  /// Handed to the processor (`submitted_at` set), not yet reported back.
  /// Read as `pending` before this value existed, which said nothing had been
  /// sent when it had.
  submitted('submitted'),
  processing('processing'),
  completed('completed'),
  failed('failed'),
  cancelled('cancelled'),

  /// Reversed by a person after it was scheduled or paid (`POST
  /// /api/payments/{id}/void`). Read as `pending` before this value existed,
  /// which told the reader a reversed payment was still on its way.
  voided('voided');

  const PaymentStatus(this.value);
  final String value;

  static PaymentStatus fromString(String s) {
    return PaymentStatus.values.firstWhere(
      (e) => e.value == s,
      orElse: () => PaymentStatus.pending,
    );
  }
}

class Payment {
  final String id;
  final String invoiceId;

  /// The AUTHORIZED figure, exactly as served ([moneyToDisplay]): money is a
  /// display string on the device, never a `double` it could do arithmetic on.
  final String amountDisplay;

  /// What [amountDisplay] is denominated in. `payments` has no currency
  /// column; a payment settles in its invoice's currency, and
  /// `PaymentResponse.currency` joins it through for exactly this reason.
  /// `null` means the invoice carries no code or none was joined, and is NOT
  /// a licence to substitute a default (`docs/decisions.md` §79/§82).
  final String? currency;

  /// The accepted early-payment discount this payment TAKES, already deducted
  /// from [amountDisplay] (`PaymentResponse.discount_amount`, migration 0104).
  /// `null` when the payment moves the full net — never a zero standing in for
  /// "no discount". Never added back on-device: the amount is what was
  /// authorized and what settlement is verified against. The offer's id
  /// (`discount_offer_id`) is deliberately not parsed: no mobile screen links
  /// to a discount offer.
  final String? discountAmountDisplay;

  final PaymentMethod method;
  final PaymentStatus status;
  final String? reference;
  final DateTime createdAt;

  /// Why this payment failed or is held, as the server CODED it
  /// (`PaymentResponse.failure_code`, the fixed vocabulary of
  /// `services/payment_failure_codes.py`). `null` when there is no reason.
  /// The free-text `failure_reason` beside it is deliberately not parsed: it
  /// carries English findings and the voiding user's name (decisions §669).
  /// Stated through `paymentFailureLabel`, never shown raw.
  final String? failureCode;

  /// The US-dollar figure a person recorded for the 1099 on a payment made in
  /// another currency (`PaymentResponse.usd_reported_amount`, backend decisions
  /// §901), as a display string in DOLLARS, never in [currency]. `null` when
  /// none is recorded. Shown on the History row of a completed payment, and
  /// recorded or corrected from it ([usdFigureVerdict]).
  final String? usdReportedAmountDisplay;

  /// Where that figure's rate came from, as the person stated it.
  final String? usdReportedRateSource;

  /// The calendar date the rate is of, `YYYY-MM-DD` as served: a date with no
  /// time, so never a [DateTime] a timezone could move.
  final String? usdReportedAsOf;

  /// When the figure was recorded.
  final DateTime? usdReportedAt;

  /// Whether `PUT /api/payments/{id}/usd-reported-amount` would accept the
  /// signed-in caller on this payment (`PaymentListItem.usd_figure_refusal`:
  /// the permission, then the rule the writer applies, backend decisions
  /// §912). The History row offers "Record USD figure" from this and never
  /// restates the rule. Unanswered, so nothing is offered, on a payload
  /// without the key and on a row read back from the offline cache: a verdict
  /// is about one caller at one moment and is never stored ([toJson]).
  final ActionVerdict usdFigureVerdict;

  /// A figure is recorded, so recording again corrects it.
  bool get hasUsdFigure => usdReportedAmountDisplay != null;

  Payment({
    required this.id,
    required this.invoiceId,
    required this.amountDisplay,
    this.currency,
    this.discountAmountDisplay,
    required this.method,
    required this.status,
    this.reference,
    required this.createdAt,
    this.failureCode,
    this.usdReportedAmountDisplay,
    this.usdReportedRateSource,
    this.usdReportedAsOf,
    this.usdReportedAt,
    this.usdFigureVerdict = ActionVerdict.unanswered,
  });

  factory Payment.fromJson(Map<String, dynamic> json) {
    final discount = json['discount_amount'];
    final usdReported = json['usd_reported_amount'];
    final usdReportedAt = json['usd_reported_at'] as String?;
    return Payment(
      id: json['id'] as String,
      invoiceId: json['invoice_id'] as String,
      amountDisplay: moneyToDisplay(json['amount']),
      currency: json['currency'] as String?,
      discountAmountDisplay: discount == null ? null : moneyToDisplay(discount),
      method: PaymentMethod.fromString(json['method'] as String),
      status: PaymentStatus.fromString(json['status'] as String),
      reference: json['reference'] as String?,
      createdAt: DateTime.parse(json['created_at'] as String),
      failureCode: json['failure_code'] as String?,
      usdReportedAmountDisplay:
          usdReported == null ? null : moneyToDisplay(usdReported),
      usdReportedRateSource: json['usd_reported_rate_source'] as String?,
      usdReportedAsOf: json['usd_reported_as_of'] as String?,
      usdReportedAt:
          usdReportedAt == null ? null : DateTime.parse(usdReportedAt),
      usdFigureVerdict: ActionVerdict.fromVerdicts(json, 'usd_figure_refusal'),
    );
  }

  /// The offline-cache shape: [Payment.fromJson] reads it back unchanged,
  /// except [usdFigureVerdict], which is deliberately left out.
  Map<String, dynamic> toJson() => {
        'id': id,
        'invoice_id': invoiceId,
        'amount': amountDisplay,
        'currency': currency,
        'discount_amount': discountAmountDisplay,
        'method': method.value,
        'status': status.value,
        'reference': reference,
        'created_at': createdAt.toIso8601String(),
        'failure_code': failureCode,
        'usd_reported_amount': usdReportedAmountDisplay,
        'usd_reported_rate_source': usdReportedRateSource,
        'usd_reported_as_of': usdReportedAsOf,
        'usd_reported_at': usdReportedAt?.toIso8601String(),
      };
}

class DashboardData {
  final int totalInvoices;

  /// The whole book, rolled up into the org's reporting currency — the
  /// `reporting.total_amount` the backend computes from each row's rate-locked
  /// `reporting_amount`, NOT the sibling top-level `total_amount`, which is a
  /// naive `SUM(Invoice.amount)` across currencies.
  ///
  /// That distinction is what makes [reportingCurrency] sayable at all: a
  /// mixed-currency sum is a quantity in no currency, so labelling the naive
  /// figure with any code — a `$`, or the org's resolved one — would be a
  /// wrong number wearing a right-looking symbol. Falls back to the naive key
  /// only for a backend predating the `reporting` block, in which case
  /// [reportingCurrency] is null and the figure renders with no symbol.
  final double totalAmount;
  final Map<String, int> pipeline;
  final List<VendorSpend> topVendors;
  final AgingReport aging;
  final List<MonthlyTrend> trends;
  final UpcomingPayments upcoming;

  /// Open AP past its due date, over the WHOLE book (`overdue_count` /
  /// `overdue_total`), counted in SQL by the same predicate the web's /cfo
  /// overdue card reads. Never derived from `upcoming_payments`, which the
  /// server caps at ten rows. `null` against a backend (or an offline cache)
  /// predating the fields: the screen then shows no Overdue figure rather
  /// than a `0` nobody reported.
  final DueRollup? overdue;

  /// Days past due of the OLDEST invoice [overdue] counts
  /// (`overdue_oldest_days`, from the same statement as the count): at least
  /// 1. `null` when nothing is overdue, and against a backend (or cache)
  /// that does not send it, where the screen keeps its generic wording.
  final int? overdueOldestDays;

  /// The same population, due today through seven days out (`due_soon_count`
  /// / `due_soon_total`) — what the Upcoming card means. `null` as above, in
  /// which case Upcoming falls back to the capped list it used to read.
  final DueRollup? dueSoon;

  /// What every money figure on this payload is denominated in, straight from
  /// `reporting.reporting_currency` — the server's own answer, so no client
  /// resolution is involved and there is nothing to disagree with it about.
  /// `null` against a backend with no `reporting` block.
  final String? reportingCurrency;

  /// How many invoices behind [totalAmount] had no exchange rate into
  /// [reportingCurrency] and were added at FACE value instead —
  /// `reporting.unconverted_count`. Non-zero means the total mixes currencies
  /// by that many rows, and the screen has to say so beside it: a fallback
  /// nobody reports is just a wrong number (`docs/decisions.md` §35). `0`
  /// against a backend with no `reporting` block, whose figures render bare.
  final int unconvertedCount;

  DashboardData({
    required this.totalInvoices,
    required this.totalAmount,
    required this.pipeline,
    required this.topVendors,
    required this.aging,
    required this.trends,
    required this.upcoming,
    this.overdue,
    this.overdueOldestDays,
    this.dueSoon,
    this.reportingCurrency,
    this.unconvertedCount = 0,
  });

  factory DashboardData.fromJson(Map<String, dynamic> json) {
    // upcoming_payments is a list of invoices from the API. The total is
    // NOT folded from that list on-device (summing already-lossy per-item
    // floats client-side can produce visible rounding artifacts, e.g. a
    // total ending in `.99999`, and drifts further as more amounts
    // accumulate) — it's a separate server-computed aggregate
    // (`upcoming_total_amount`, summed in Decimal on the backend and
    // converted to float exactly once), mirroring the payment-queue and
    // cash-flow surfaces' "server-supplied total, never client float math"
    // convention.
    final upcomingRaw = json['upcoming_payments'];
    final upcomingList = upcomingRaw is List ? upcomingRaw : [];
    // Every money figure below comes from the reporting-currency counterpart
    // the backend serves beside the face-value one, because only those are in
    // the single currency `reporting_currency` names. `vendor_spend[].amount`
    // is already rolled up at source and needs no `_reporting` sibling.
    final reporting = (json['reporting'] as Map<String, dynamic>?) ?? const {};

    return DashboardData(
      totalInvoices: json['total_invoices'] as int? ?? 0,
      totalAmount: ((reporting['total_amount'] ?? json['total_amount']) as num?)
              ?.toDouble() ??
          0,
      pipeline: (json['pipeline'] as Map<String, dynamic>?)
              ?.map((k, v) => MapEntry(k, v as int)) ??
          {},
      topVendors: (json['vendor_spend'] as List<dynamic>?)
              ?.map((v) => VendorSpend.fromJson(v as Map<String, dynamic>))
              .toList() ??
          [],
      aging: AgingReport.fromJson(
        (json['aging_reporting'] ?? json['aging']) as Map<String, dynamic>? ??
            {},
      ),
      trends: (json['monthly_trend'] as List<dynamic>?)
              ?.map((t) => MonthlyTrend.fromJson(t as Map<String, dynamic>))
              .toList() ??
          [],
      upcoming: UpcomingPayments(
        count: upcomingList.length,
        totalAmount: ((json['upcoming_total_amount_reporting'] ??
                    json['upcoming_total_amount']) as num?)
                ?.toDouble() ??
            0,
        unconvertedCount: unconvertedCountOf(json['upcoming_unconverted_count']),
      ),
      overdue: DueRollup.fromJsonOrNull(
        json['overdue_count'],
        json['overdue_total'],
      ),
      overdueOldestDays: switch (json['overdue_oldest_days']) {
        final int days when days >= 1 => days,
        _ => null,
      },
      dueSoon: DueRollup.fromJsonOrNull(
        json['due_soon_count'],
        json['due_soon_total'],
      ),
      reportingCurrency: reporting['reporting_currency'] as String?,
      unconvertedCount: unconvertedCountOf(reporting['unconverted_count']),
    );
  }
}

class VendorSpend {
  final String vendorName;
  final double totalAmount;
  final int invoiceCount;

  /// This vendor's invoices that had no exchange rate into the reporting
  /// currency and were added to [totalAmount] at FACE value
  /// (`vendor_spend[].unconverted_count`). Non-zero means this row is ranked
  /// on a figure that is not in the same currency as its neighbours'.
  final int unconvertedCount;

  VendorSpend({
    required this.vendorName,
    required this.totalAmount,
    required this.invoiceCount,
    this.unconvertedCount = 0,
  });

  factory VendorSpend.fromJson(Map<String, dynamic> json) {
    return VendorSpend(
      vendorName: (json['vendor'] ?? json['vendor_name']) as String? ?? 'Unknown',
      totalAmount: ((json['amount'] ?? json['total_amount']) as num?)?.toDouble() ?? 0,
      invoiceCount: json['invoice_count'] as int? ?? 0,
      unconvertedCount: unconvertedCountOf(json['unconverted_count']),
    );
  }
}

/// Open AP by days past its effective due date — the API's five bands
/// (`services/open_ap_due.AGING_BANDS`): not yet due, 1–30, 31–60, 61–90 and
/// over 90 days late.
class AgingReport {
  final double current;

  /// 1 to 30 days late (`days_30`).
  final double thirtyDays;

  /// 31 to 60 days late (`days_60`).
  final double sixtyDays;

  /// 61 to 90 days late (`days_90`). The app used to read only the other
  /// four keys, so every invoice in this band was missing from the screen.
  final double ninetyDays;

  /// Over 90 days late (`days_90_plus`).
  final double ninetyPlus;

  /// ONE count for the whole band set (`aging_reporting.unconverted_count`):
  /// open invoices with no exchange rate into the reporting currency, added to
  /// whichever band they fell in at FACE value. The backend deliberately
  /// serves one figure rather than five — "some of these bands mix currencies"
  /// is the actionable fact either way. The legacy face-value `aging` carries
  /// none (it is a cross-currency sum in its entirety), so it parses as `0`.
  final int unconvertedCount;

  AgingReport({
    required this.current,
    required this.thirtyDays,
    required this.sixtyDays,
    this.ninetyDays = 0,
    required this.ninetyPlus,
    this.unconvertedCount = 0,
  });

  factory AgingReport.fromJson(Map<String, dynamic> json) {
    return AgingReport(
      current: (json['current'] as num?)?.toDouble() ?? 0,
      thirtyDays: ((json['days_30'] ?? json['30_days']) as num?)?.toDouble() ?? 0,
      sixtyDays: ((json['days_60'] ?? json['60_days']) as num?)?.toDouble() ?? 0,
      ninetyDays: ((json['days_90'] ?? json['90_days']) as num?)?.toDouble() ?? 0,
      ninetyPlus: ((json['days_90_plus'] ?? json['90_plus']) as num?)?.toDouble() ?? 0,
      unconvertedCount: unconvertedCountOf(json['unconverted_count']),
    );
  }
}

class MonthlyTrend {
  final String month;
  final int count;
  final double amount;

  MonthlyTrend({
    required this.month,
    required this.count,
    required this.amount,
  });

  factory MonthlyTrend.fromJson(Map<String, dynamic> json) {
    return MonthlyTrend(
      month: json['month'] as String? ?? '',
      count: json['count'] as int? ?? 0,
      // Reporting-currency counterpart, for the reason `DashboardData.
      // totalAmount` records: the bare `amount` is a per-month naive sum
      // across currencies, so the trend's own bars would not be comparable
      // with each other, let alone with the `reporting_currency` label.
      amount: ((json['reporting_amount'] ?? json['amount']) as num?)
              ?.toDouble() ??
          0,
    );
  }
}

class UpcomingPayments {
  final int count;
  final double totalAmount;

  /// Of the invoices behind [totalAmount], how many had no exchange rate into
  /// the reporting currency and were added at FACE value
  /// (`upcoming_unconverted_count`) — dropping them would understate what is
  /// due, so the backend keeps them in and counts them instead.
  final int unconvertedCount;

  UpcomingPayments({
    required this.count,
    required this.totalAmount,
    this.unconvertedCount = 0,
  });

  factory UpcomingPayments.fromJson(Map<String, dynamic> json) {
    return UpcomingPayments(
      count: json['count'] as int? ?? 0,
      totalAmount: (json['total_amount'] as num?)?.toDouble() ?? 0,
      unconvertedCount: unconvertedCountOf(json['unconverted_count']),
    );
  }
}

/// A count of invoices and their FACE amount per currency — the dashboard's
/// `overdue_*` and `due_soon_*` pairs.
///
/// Per currency, never one converted total: the backend groups on each
/// invoice's own code, so `€1.2K · $3.4K` is what the figure is. The money is
/// summed on the server; nothing here adds amounts across currencies.
class DueRollup {
  final int count;
  final List<DueByCurrency> byCurrency;

  const DueRollup({required this.count, this.byCurrency = const []});

  /// `null` when the payload carries no count — a backend or cached copy
  /// predating the field, which must not read as "nothing overdue".
  static DueRollup? fromJsonOrNull(Object? count, Object? totals) {
    if (count is! num) return null;
    return DueRollup(
      count: count.toInt(),
      byCurrency: totals is List
          ? totals
                .whereType<Map<String, dynamic>>()
                .map(DueByCurrency.fromJson)
                .toList()
          : const [],
    );
  }

  /// The wire shape [fromJsonOrNull] reads, for the offline cache.
  List<Map<String, dynamic>> totalsToJson() => byCurrency
      .map((c) => {'currency': c.currency, 'amount': c.amount, 'count': c.count})
      .toList();
}

class DueByCurrency {
  /// The invoices' own code; `null` for invoices recording none, whose figure
  /// renders without a symbol rather than a guessed one.
  final String? currency;
  final double amount;
  final int count;

  const DueByCurrency({
    required this.currency,
    required this.amount,
    required this.count,
  });

  factory DueByCurrency.fromJson(Map<String, dynamic> json) => DueByCurrency(
    currency: json['currency'] as String?,
    amount: (json['amount'] as num?)?.toDouble() ?? 0,
    count: (json['count'] as num?)?.toInt() ?? 0,
  );
}

/// A row COUNT off a rollup payload's `unconverted_count`, never money.
///
/// Absent or `null` reads as `0` — a backend predating the field has nothing
/// to disclose, and a disclosure that renders on a missing key would claim a
/// part-converted figure nobody reported. A JSON number of either width is
/// accepted; anything else is not a count and also reads as `0`.
int unconvertedCountOf(Object? raw) => raw is num ? raw.toInt() : 0;
