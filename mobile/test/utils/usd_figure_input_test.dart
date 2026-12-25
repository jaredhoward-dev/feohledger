import 'package:flutter_test/flutter_test.dart';

import 'package:feohledger_mobile/utils/usd_figure_input.dart';

void main() {
  const today = '2026-12-24';

  UsdFigureResult build({
    String amount = '2190.00',
    String source = 'Bank daily rate',
    String asOf = '2026-07-01',
  }) =>
      usdFigureBody(amount: amount, source: source, asOf: asOf, today: today);

  test('a complete form gives the body, the amount as the text typed', () {
    final result = build(amount: ' 2190.10 ', source: '  Bank daily rate ');
    expect(result.errors, isEmpty);
    expect(result.body!.toJson(), {
      'usd_amount': '2190.10',
      'rate_source': 'Bank daily rate',
      'rate_as_of': '2026-07-01',
    });
  });

  test('an amount no double holds is sent digit for digit', () {
    final result = build(amount: '9999999999999.99');
    expect(result.body!.usdAmount, '9999999999999.99');
  });

  test('the amount is dollars and cents, more than zero, at most 13 digits',
      () {
    for (final bad in [
      '',
      '0',
      '0.00',
      '.5',
      '1.234',
      '1e3',
      '-5',
      '1,000.00',
      '12345678901234',
    ]) {
      expect(
        build(amount: bad).errors,
        contains(UsdFigureField.amount),
        reason: bad,
      );
    }
    expect(build(amount: '0.01').errors, isEmpty);
  });

  test('the source is required and at most 200 characters', () {
    expect(build(source: '   ').errors, {UsdFigureField.source});
    expect(build(source: 'x' * 201).errors, {UsdFigureField.source});
    expect(build(source: 'x' * usdFigureSourceMax).errors, isEmpty);
  });

  test('the rate date is a calendar day, today or earlier', () {
    expect(build(asOf: '').errors, {UsdFigureField.asOf});
    expect(build(asOf: '2026-12-25').errors, {UsdFigureField.asOf});
    expect(build(asOf: today).errors, isEmpty);
  });

  test('every field that cannot be sent is named, and no body is built', () {
    final result = build(amount: '', source: '', asOf: '');
    expect(result.body, isNull);
    expect(result.errors, UsdFigureField.values.toSet());
  });

  group('confirming a figure the server asked about', () {
    final refused = build().body!;

    test('stands while the form still states the refused figure', () {
      final confirm = usdFigureConfirmBody(build(), refused);
      expect(confirm!.toJson(), {
        'usd_amount': '2190.00',
        'rate_source': 'Bank daily rate',
        'rate_as_of': '2026-07-01',
        'acknowledge_implausible': true,
      });
    });

    test('falls away when any field has changed since', () {
      expect(usdFigureConfirmBody(build(amount: '2190.01'), refused), isNull);
      expect(usdFigureConfirmBody(build(source: 'Other'), refused), isNull);
      expect(usdFigureConfirmBody(build(asOf: '2026-07-02'), refused), isNull);
      expect(usdFigureConfirmBody(build(amount: ''), refused), isNull);
    });

    test('there is nothing to confirm before a refusal', () {
      expect(usdFigureConfirmBody(build(), null), isNull);
    });
  });
}
