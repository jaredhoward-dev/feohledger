import 'package:flutter/services.dart';

import 'package:feohledger_mobile/utils/money.dart';

/// What a money ENTRY field may carry, by the amount's currency.
///
/// The one place the app decides how many decimal places a typed amount may
/// have. It mirrors the backend's `minor_units.input_places`
/// (`backend/app/utils/minor_units.py`) so a field refuses exactly what the
/// server would: three places for the dinar-family currencies, two for every
/// other, the zero-decimal ones and a missing code included (decisions §838).
/// A screen never writes its own decimal regex for an amount.

/// The currencies whose amounts keep a third decimal on entry. The backend's
/// `THREE_DECIMAL_CURRENCIES`; `test/utils/money_input_test.dart` reads the
/// backend table and compares, so the two cannot drift.
///
/// A table, not `intl`'s digit count: CLDR gives the Iraqi dinar no display
/// digits, while the ledger stores and accepts its fils.
const Set<String> threeDecimalCurrencies = {
  'BHD',
  'IQD',
  'JOD',
  'KWD',
  'LYD',
  'OMR',
  'TND',
};

/// Most decimal places an amount typed in [currency] may carry: 3 for a
/// three-decimal currency, 2 otherwise.
int moneyInputPlaces(String? currency) {
  final code = normalizeCurrencyCode(currency);
  return code != null && threeDecimalCurrencies.contains(code) ? 3 : 2;
}

/// Whether [text] is a plain non-negative decimal with no more places than
/// [currency] allows. An unfinished entry (`''`, `12.`) is not: use
/// [MoneyInputFormatter] for text still being typed.
bool isMoneyInputText(String text, String? currency) {
  final match = _plainDecimal.firstMatch(text);
  if (match == null) return false;
  return (match.group(1)?.length ?? 0) <= moneyInputPlaces(currency);
}

final _plainDecimal = RegExp(r'^\d+(?:\.(\d+))?$');

/// Compares two plain non-negative decimals ([isMoneyInputText]'s shape, any
/// number of places) exactly, as text: negative when [a] < [b], zero when
/// equal, positive when [a] > [b]. A `double` cannot: 9999999999999.999 and
/// 9999999999999.998 are one double (decisions §855).
int compareMoneyInputText(String a, String b) {
  List<String> split(String v) {
    final parts = v.split('.');
    var whole = parts[0].replaceFirst(RegExp(r'^0+'), '');
    final frac = parts.length > 1 ? parts[1].replaceFirst(RegExp(r'0+$'), '') : '';
    return [whole, frac];
  }

  final x = split(a);
  final y = split(b);
  if (x[0].length != y[0].length) return x[0].length.compareTo(y[0].length);
  final whole = x[0].compareTo(y[0]);
  if (whole != 0) return whole;
  final width = x[1].length > y[1].length ? x[1].length : y[1].length;
  return x[1].padRight(width, '0').compareTo(y[1].padRight(width, '0'));
}
final _typing = RegExp(r'^\d*(?:\.(\d*))?$');

/// Holds an amount field to digits, one decimal point and the decimal places
/// of its currency, as it is typed or pasted.
///
/// An edit that would leave anything else is refused and the field keeps what
/// it had, the way a number input with a `step` behaves on the web. An edit
/// that SHORTENS the text is always let through, so an amount the server
/// already holds with more places than the currency (an old row) can still be
/// corrected one character at a time.
class MoneyInputFormatter extends TextInputFormatter {
  const MoneyInputFormatter({
    required this.currency,
    this.decimalComma = false,
  });

  /// Whether the active locale writes its decimal separator as a comma
  /// (`localeWritesDecimalComma` in `utils/numbers.dart`). Only then is a typed comma the point.
  final bool decimalComma;

  /// The ISO 4217 code the amount is denominated in, or `null` when the
  /// screen has none (two places).
  final String? currency;

  @override
  TextEditingValue formatEditUpdate(
    TextEditingValue oldValue,
    TextEditingValue newValue,
  ) {
    // A decimal keypad types `,` in the locales that write one (de, fr, es,
    // pt). The field holds the plain form the API takes, so there a comma
    // becomes the point. Anywhere else a comma groups thousands, and reading
    // a pasted `12,500` dinars as 12.500 would understate it a thousandfold,
    // so it is refused like any other stray character.
    final edit = decimalComma && newValue.text.contains(',')
        ? newValue.copyWith(text: newValue.text.replaceAll(',', '.'))
        : newValue;
    final match = _typing.firstMatch(edit.text);
    if (match == null) return oldValue;
    final places = match.group(1)?.length ?? 0;
    if (places <= moneyInputPlaces(currency)) return edit;
    return edit.text.length < oldValue.text.length ? edit : oldValue;
  }
}
