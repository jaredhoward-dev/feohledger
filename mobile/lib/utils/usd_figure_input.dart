/// The form behind "Record USD figure" on a payment-history row: the request
/// body of `PUT /api/payments/{id}/usd-reported-amount` built from its three
/// fields, and the body that confirms a figure the server asked about
/// (backend decisions §901, §908; the phone's form, §942). The mirror of the
/// web's `utils/paymentUsdFigure.ts`. Pure, so it is tested without a widget.
///
/// The amount is the exact text typed, checked as text and sent as a string:
/// it never passes through a `double`.
library;

/// `RecordUsdFigureRequest.rate_source`'s `max_length`.
const usdFigureSourceMax = 200;

enum UsdFigureField { amount, source, asOf }

class UsdFigureBody {
  /// Dollars and cents, as typed.
  final String usdAmount;

  /// Where the rate came from, in the person's words.
  final String rateSource;

  /// The calendar day the rate is of, `YYYY-MM-DD`.
  final String rateAsOf;

  /// The person has seen the server's plausibility question about exactly
  /// this figure and says it is right (backend decisions §908).
  final bool acknowledgeImplausible;

  const UsdFigureBody({
    required this.usdAmount,
    required this.rateSource,
    required this.rateAsOf,
    this.acknowledgeImplausible = false,
  });

  /// The same figure, confirmed.
  UsdFigureBody acknowledged() => UsdFigureBody(
        usdAmount: usdAmount,
        rateSource: rateSource,
        rateAsOf: rateAsOf,
        acknowledgeImplausible: true,
      );

  /// Whether [other] states the same amount, source and date.
  bool sameFigure(UsdFigureBody other) =>
      usdAmount == other.usdAmount &&
      rateSource == other.rateSource &&
      rateAsOf == other.rateAsOf;

  /// The wire body. The acknowledgement is sent only when given.
  Map<String, dynamic> toJson() => {
        'usd_amount': usdAmount,
        'rate_source': rateSource,
        'rate_as_of': rateAsOf,
        if (acknowledgeImplausible) 'acknowledge_implausible': true,
      };
}

/// Either the [body] to send, or the fields that cannot be sent.
class UsdFigureResult {
  final UsdFigureBody? body;
  final Set<UsdFigureField> errors;
  const UsdFigureResult.ok(UsdFigureBody this.body) : errors = const {};
  const UsdFigureResult.invalid(this.errors) : body = null;
}

// Dollars and cents, at most 13 integer digits: what the server's
// `usd_amount` accepts. Plain digits only, so `1e3` is not sent.
final _amount = RegExp(r'^\d{1,13}(\.\d{1,2})?$');
final _zero = RegExp(r'^[0.]+$');
final _isoDate = RegExp(r'^\d{4}-\d{2}-\d{2}$');

/// The request body, or the fields in error. [asOf] is `YYYY-MM-DD`, or `''`
/// when no date is chosen; [today] is the reader's own calendar day in the
/// same form. The server refuses a rate dated after tomorrow (UTC), which a
/// local "today or earlier" always satisfies; the date's window around the
/// payment is the server's to state.
UsdFigureResult usdFigureBody({
  required String amount,
  required String source,
  required String asOf,
  required String today,
}) {
  final errors = <UsdFigureField>{};
  final figure = amount.trim();
  if (!_amount.hasMatch(figure) || _zero.hasMatch(figure)) {
    errors.add(UsdFigureField.amount);
  }
  final from = source.trim();
  if (from.isEmpty || from.length > usdFigureSourceMax) {
    errors.add(UsdFigureField.source);
  }
  // ISO dates of one width compare as text.
  if (!_isoDate.hasMatch(asOf) || asOf.compareTo(today) > 0) {
    errors.add(UsdFigureField.asOf);
  }
  if (errors.isNotEmpty) return UsdFigureResult.invalid(errors);
  return UsdFigureResult.ok(
    UsdFigureBody(usdAmount: figure, rateSource: from, rateAsOf: asOf),
  );
}

/// The body that confirms a figure refused as
/// `payment_usd_figure_implausible`, or `null` when there is nothing to
/// confirm. [refused] is the exact body the server judged: the confirmation
/// stands only while the form ([now]) still states it, so a figure edited
/// since is checked like any other and never acknowledged unseen.
UsdFigureBody? usdFigureConfirmBody(
  UsdFigureResult now,
  UsdFigureBody? refused,
) {
  final body = now.body;
  if (refused == null || body == null || !body.sameFigure(refused)) {
    return null;
  }
  return refused.acknowledged();
}
