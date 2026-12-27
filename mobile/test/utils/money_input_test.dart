import 'dart:io';

import 'package:flutter_test/flutter_test.dart';

import 'package:feohledger_mobile/utils/money_input.dart';

// decisions §838: what an amount field may carry is what the server accepts
// (`backend/app/utils/minor_units.py::input_places`), decided in one helper.

TextEditingValue _v(String text) => TextEditingValue(text: text);

String _typed(String? currency, String before, String after) =>
    MoneyInputFormatter(currency: currency)
        .formatEditUpdate(_v(before), _v(after))
        .text;

void main() {
  group('a comma', () {
    String typedComma(String? currency, String before, String after) =>
        MoneyInputFormatter(
          currency: currency,
          decimalComma: true,
        ).formatEditUpdate(_v(before), _v(after)).text;

    test('is the decimal point where the locale writes one', () {
      expect(typedComma('EUR', '12', '12,'), '12.');
      expect(typedComma('EUR', '12.', '12,5'), '12.5');
      expect(typedComma('EUR', '12.5', '12.5,'), '12.5');
      expect(typedComma('EUR', '1.23', '1,234'), '1.23');
    });

    test('is refused elsewhere, so 12,500 dinars is never read as 12.5', () {
      expect(_typed('KWD', '', '12,500'), '');
      expect(_typed('USD', '1', '1,'), '1');
    });
  });

  group('moneyInputPlaces', () {
    test('three places for the three-decimal currencies', () {
      for (final code in ['KWD', 'BHD', 'OMR', 'JOD', 'TND', 'LYD', 'IQD']) {
        expect(moneyInputPlaces(code), 3, reason: code);
      }
      expect(moneyInputPlaces(' kwd '), 3);
    });

    test('two for every other, the zero-decimal ones included', () {
      // The server takes 100.50 JPY as it always has, so the field does too.
      for (final code in [
        'USD', 'EUR', 'GBP', 'ZAR', 'JPY', 'KRW', 'PKR', 'RSD', //
      ]) {
        expect(moneyInputPlaces(code), 2, reason: code);
      }
    });

    test('two with no usable code', () {
      for (final code in [null, '', 'dinar', 'KW']) {
        expect(moneyInputPlaces(code), 2, reason: '$code');
      }
    });

    test('holds exactly the backend three-decimal set', () {
      // The drift guard (tests run from `mobile/`): a currency added to the
      // backend table without its row here would lose its third place on the
      // phone alone.
      final source = File('../backend/app/utils/minor_units.py')
          .readAsStringSync();
      final table = RegExp(r'_MINOR_UNIT_EXPONENTS[^=]*=\s*\{([\s\S]*?)\n\}')
          .firstMatch(source);
      expect(table, isNotNull, reason: 'the exponent table in minor_units.py');
      final rows = RegExp(r'"([A-Z]{3})":\s*(\d+)')
          .allMatches(table!.group(1)!);
      expect(rows.length, greaterThan(10));
      final backend = {
        for (final row in rows)
          if (int.parse(row.group(2)!) >= 3) row.group(1)!,
      };
      expect(backend, threeDecimalCurrencies);
    });
  });

  group('isMoneyInputText', () {
    test('judges the places by the currency', () {
      expect(isMoneyInputText('12.345', 'KWD'), isTrue);
      expect(isMoneyInputText('12.345', 'USD'), isFalse);
      expect(isMoneyInputText('12.345', null), isFalse);
      expect(isMoneyInputText('12.3456', 'KWD'), isFalse);
      expect(isMoneyInputText('12.34', 'USD'), isTrue);
      expect(isMoneyInputText('12', 'JPY'), isTrue);
      expect(isMoneyInputText('12.50', 'JPY'), isTrue);
    });

    test('refuses anything that is not a finished plain decimal', () {
      for (final bad in [
        '',
        '12.',
        '.5',
        '-1',
        '1e3',
        '1,000',
        '1.2.3',
        'abc',
      ]) {
        expect(isMoneyInputText(bad, 'USD'), isFalse, reason: bad);
      }
    });
  });

  group('MoneyInputFormatter', () {
    test('lets an amount be typed up to the currency places', () {
      expect(_typed('USD', '', '1'), '1');
      expect(_typed('USD', '12', '12.'), '12.');
      expect(_typed('USD', '12.3', '12.34'), '12.34');
      expect(_typed('KWD', '12.34', '12.345'), '12.345');
      expect(_typed('USD', '1', ''), '');
    });

    test('refuses the place past the currency and keeps the old text', () {
      expect(_typed('USD', '12.34', '12.345'), '12.34');
      expect(_typed(null, '12.34', '12.345'), '12.34');
      expect(_typed('KWD', '12.345', '12.3456'), '12.345');
      // A paste is one edit and is judged the same way.
      expect(_typed('USD', '', '99.999'), '');
    });

    test('refuses a second point, a sign and letters', () {
      expect(_typed('USD', '12.3', '12.3.'), '12.3');
      expect(_typed('USD', '', '-'), '');
      expect(_typed('USD', '1', '1e'), '1');
    });

    test('always lets over-precise text be shortened', () {
      // A row the server holds at 10.1255 in USD can be corrected by deleting.
      expect(_typed('USD', '10.1255', '10.125'), '10.125');
      expect(_typed('USD', '10.125', '10.12'), '10.12');
    });
  });

  group('compareMoneyInputText', () {
    test('orders a fils apart where one double holds both', () {
      expect(9999999999999.998 == 9999999999999.999, isTrue);
      expect(compareMoneyInputText('9999999999999.998', '9999999999999.999'),
          lessThan(0));
      expect(compareMoneyInputText('9999999999999.999', '9999999999999.998'),
          greaterThan(0));
    });

    test('reads leading and trailing zeros as the same amount', () {
      expect(compareMoneyInputText('012.50', '12.5'), 0);
      expect(compareMoneyInputText('100', '100.000'), 0);
      expect(compareMoneyInputText('0', '0.00'), 0);
    });

    test('compares whole parts by size before digits', () {
      expect(compareMoneyInputText('99.999', '100'), lessThan(0));
      expect(compareMoneyInputText('1000', '999.99'), greaterThan(0));
      expect(compareMoneyInputText('12.3', '12.25'), greaterThan(0));
    });
  });
}
