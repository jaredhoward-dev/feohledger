import 'package:flutter_test/flutter_test.dart';

import 'package:feohledger_mobile/utils/money.dart';

/// 12345.6 as the web writes it: `new Intl.NumberFormat(locale, {style:
/// 'currency', currency}).format(12345.6)` in Node 26 (CLDR 49). Not typed by
/// hand and not to be edited to match the phone: a row that differs is a
/// figure that reads differently on the two (decisions §989).
const _webFigures = {
  'en': {
    'USD': '\$12,345.60',
    'CAD': 'CA\$12,345.60',
    'AUD': 'A\$12,345.60',
    'NZD': 'NZ\$12,345.60',
    'HKD': 'HK\$12,345.60',
    'SGD': 'SGD\u00a012,345.60',
    'MXN': 'MX\$12,345.60',
    'JPY': '¥12,346',
    'CNY': 'CN¥12,345.60',
    'GBP': '£12,345.60',
    'EGP': 'EGP\u00a012,345.60',
    'SEK': 'SEK\u00a012,345.60',
    'NOK': 'NOK\u00a012,345.60',
    'CHF': 'CHF\u00a012,345.60',
    'ZAR': 'ZAR\u00a012,345.60',
    'BRL': 'R\$12,345.60',
    'INR': '₹12,345.60',
    'EUR': '€12,345.60',
    'KWD': 'KWD\u00a012,345.600',
    'PKR': 'PKR\u00a012,345.60',
    'RSD': 'RSD\u00a012,345.60',
  },
  'de': {
    'USD': '12.345,60\u00a0\$',
    'CAD': '12.345,60\u00a0CA\$',
    'AUD': '12.345,60\u00a0AU\$',
    'NZD': '12.345,60\u00a0NZ\$',
    'HKD': '12.345,60\u00a0HK\$',
    'SGD': '12.345,60\u00a0SGD',
    'MXN': '12.345,60\u00a0MX\$',
    'JPY': '12.346\u00a0¥',
    'CNY': '12.345,60\u00a0CN¥',
    'GBP': '12.345,60\u00a0£',
    'EGP': '12.345,60\u00a0EGP',
    'SEK': '12.345,60\u00a0SEK',
    'NOK': '12.345,60\u00a0NOK',
    'CHF': '12.345,60\u00a0CHF',
    'ZAR': '12.345,60\u00a0ZAR',
    'BRL': '12.345,60\u00a0R\$',
    'INR': '12.345,60\u00a0₹',
    'EUR': '12.345,60\u00a0€',
    'KWD': '12.345,600\u00a0KWD',
    'PKR': '12.345,60\u00a0PKR',
    'RSD': '12.345,60\u00a0RSD',
  },
  'es': {
    'USD': '12.345,60\u00a0US\$',
    'CAD': '12.345,60\u00a0CAD',
    'AUD': '12.345,60\u00a0AUD',
    'NZD': '12.345,60\u00a0NZD',
    'HKD': '12.345,60\u00a0HKD',
    'SGD': '12.345,60\u00a0SGD',
    'MXN': '12.345,60\u00a0MXN',
    'JPY': '12.346\u00a0JPY',
    'CNY': '12.345,60\u00a0CNY',
    'GBP': '12.345,60\u00a0GBP',
    'EGP': '12.345,60\u00a0EGP',
    'SEK': '12.345,60\u00a0SEK',
    'NOK': '12.345,60\u00a0NOK',
    'CHF': '12.345,60\u00a0CHF',
    'ZAR': '12.345,60\u00a0ZAR',
    'BRL': '12.345,60\u00a0BRL',
    'INR': '12.345,60\u00a0INR',
    'EUR': '12.345,60\u00a0€',
    'KWD': '12.345,600\u00a0KWD',
    'PKR': '12.345,60\u00a0PKR',
    'RSD': '12.345,60\u00a0RSD',
  },
  'fr': {
    'USD': '12\u202f345,60\u00a0\$US',
    'CAD': '12\u202f345,60\u00a0\$CA',
    'AUD': '12\u202f345,60\u00a0\$AU',
    'NZD': '12\u202f345,60\u00a0\$NZ',
    'HKD': '12\u202f345,60\u00a0HKD',
    'SGD': '12\u202f345,60\u00a0\$SG',
    'MXN': '12\u202f345,60\u00a0\$MX',
    'JPY': '12\u202f346\u00a0JPY',
    'CNY': '12\u202f345,60\u00a0CNY',
    'GBP': '12\u202f345,60\u00a0£GB',
    'EGP': '12\u202f345,60\u00a0EGP',
    'SEK': '12\u202f345,60\u00a0SEK',
    'NOK': '12\u202f345,60\u00a0NOK',
    'CHF': '12\u202f345,60\u00a0CHF',
    'ZAR': '12\u202f345,60\u00a0ZAR',
    'BRL': '12\u202f345,60\u00a0R\$',
    'INR': '12\u202f345,60\u00a0₹',
    'EUR': '12\u202f345,60\u00a0€',
    'KWD': '12\u202f345,600\u00a0KWD',
    'PKR': '12\u202f345,60\u00a0PKR',
    'RSD': '12\u202f345,60\u00a0RSD',
  },
  'ja': {
    'USD': '\$12,345.60',
    'CAD': 'CA\$12,345.60',
    'AUD': 'A\$12,345.60',
    'NZD': 'NZ\$12,345.60',
    'HKD': 'HK\$12,345.60',
    'SGD': 'SGD\u00a012,345.60',
    'MXN': 'MX\$12,345.60',
    'JPY': '￥12,346',
    'CNY': '元\u00a012,345.60',
    'GBP': '£12,345.60',
    'EGP': 'EGP\u00a012,345.60',
    'SEK': 'SEK\u00a012,345.60',
    'NOK': 'NOK\u00a012,345.60',
    'CHF': 'CHF\u00a012,345.60',
    'ZAR': 'ZAR\u00a012,345.60',
    'BRL': 'R\$12,345.60',
    'INR': '₹12,345.60',
    'EUR': '€12,345.60',
    'KWD': 'KWD\u00a012,345.600',
    'PKR': 'PKR\u00a012,345.60',
    'RSD': 'RSD\u00a012,345.60',
  },
  'pt_BR': {
    'USD': 'US\$\u00a012.345,60',
    'CAD': 'CA\$\u00a012.345,60',
    'AUD': 'AU\$\u00a012.345,60',
    'NZD': 'NZ\$\u00a012.345,60',
    'HKD': 'HK\$\u00a012.345,60',
    'SGD': 'SGD\u00a012.345,60',
    'MXN': 'MX\$\u00a012.345,60',
    'JPY': 'JP¥\u00a012.346',
    'CNY': 'CN¥\u00a012.345,60',
    'GBP': '£\u00a012.345,60',
    'EGP': 'EGP\u00a012.345,60',
    'SEK': 'SEK\u00a012.345,60',
    'NOK': 'NOK\u00a012.345,60',
    'CHF': 'CHF\u00a012.345,60',
    'ZAR': 'ZAR\u00a012.345,60',
    'BRL': 'R\$\u00a012.345,60',
    'INR': '₹\u00a012.345,60',
    'EUR': '€\u00a012.345,60',
    'KWD': 'KWD\u00a012.345,600',
    'PKR': 'PKR\u00a012.345,60',
    'RSD': 'RSD\u00a012.345,60',
  },
};

/// Every currency the web's `Intl` lists, by the decimal places it writes: in
/// Node 26 (CLDR 49), `Intl.supportedValuesOf('currency')` and each one's
/// `resolvedOptions().maximumFractionDigits`. Printed, not typed.
const _webDecimalPlaces = {
  0: '''
  AFN ALL BIF CLP COP DJF GNF HUF IDR IQD IRR ISK JPY KMF
  KPW KRW LAK LBP MGA MMK PYG RWF SLL SOS SYP UGX VND VUV
  XAF XOF XPF YER''',
  2: '''
  AED AMD ANG AOA ARS AUD AWG AZN BAM BBD BDT BGN BMD BND
  BOB BRL BSD BTN BWP BYN BZD CAD CDF CHF CNY CRC CUC CUP
  CVE CZK DKK DOP DZD EGP ERN ETB EUR FJD FKP GBP GEL GHS
  GIP GMD GTQ GYD HKD HNL HRK HTG ILS INR JMD KES KGS KHR
  KYD KZT LKR LRD LSL MAD MDL MKD MNT MOP MRU MUR MVR MWK
  MXN MYR MZN NAD NGN NIO NOK NPR NZD PAB PEN PGK PHP PKR
  PLN QAR RON RSD RUB SAR SBD SCR SDG SEK SGD SHP SLE SRD
  SSP STN SVC SZL THB TJS TMT TOP TRY TTD TWD TZS UAH USD
  UYU UZS VES WST XCD XCG XDR XSU ZAR ZMW ZWG ZWL''',
  3: '''
  BHD JOD KWD LYD OMR TND''',
};

/// The formatter every money figure in the app goes through.
///
/// The behaviour under test is as much about what it REFUSES to do — invent a
/// symbol, round a figure it cannot represent — as about what it prints. Nine
/// call sites each used to hold their own `NumberFormat.currency(symbol: '\$')`.
void main() {
  // Currencies `intl`'s own table writes with a `$`, `£`, `¥` or `kr` in
  // common with another.
  const sharedSymbolCodes = [
    'USD', 'CAD', 'AUD', 'NZD', 'HKD', 'SGD', 'TWD', 'MXN', 'ARS', 'CLP', //
    'COP', 'UYU', 'JMD', 'TTD', 'XCD', 'GBP', 'GIP', 'EGP', 'JPY', 'CNY', //
    'SEK', 'NOK', 'DKK', 'ISK', 'KWD', 'BHD', 'JOD',
  ];

  group('normalizeCurrencyCode', () {
    test('accepts and upper-cases a 3-letter code', () {
      expect(normalizeCurrencyCode('usd'), 'USD');
      expect(normalizeCurrencyCode(' eur '), 'EUR');
      expect(normalizeCurrencyCode('ZAR'), 'ZAR');
    });

    test('refuses anything that is not provably a code', () {
      // A 2- or 4-character value in a currency field is a misconfiguration,
      // and formatting against it would put an invented symbol on a real
      // figure. Mirrors `frontend/src/lib/utils/reportingCurrency.ts`.
      expect(normalizeCurrencyCode(null), isNull);
      expect(normalizeCurrencyCode(''), isNull);
      expect(normalizeCurrencyCode('  '), isNull);
      expect(normalizeCurrencyCode('US'), isNull);
      expect(normalizeCurrencyCode('USDD'), isNull);
    });
  });

  group('formatMoney symbol, placement and minor units', () {
    test('USD renders the dollar symbol with two decimals', () {
      expect(formatMoney(1234.5, currency: 'USD', locale: 'en'), r'$1,234.50');
    });

    test('EUR renders the euro symbol, not a dollar', () {
      expect(formatMoney(1234.5, currency: 'EUR', locale: 'en'), '€1,234.50');
    });

    test('JPY renders ZERO decimal places, which is the trap', () {
      // The yen has no minor unit. A formatter that hardcodes two decimals
      // prints "¥1,234.50" — a figure that cannot exist — and one that
      // hardcodes `$` prints a US figure for a Japanese tenant. Both were
      // live before this change.
      expect(formatMoney(1234, currency: 'JPY', locale: 'en'), '¥1,234');
      expect(formatMoney(1234.5, currency: 'JPY', locale: 'en'), '¥1,235');
    });

    test('the locale drives grouping and placement, the code drives the symbol',
        () {
      // A EUR figure is "€1,234.50" to an en reader and "1.234,50 €" to a de
      // one; both are correct, and the distinction is why `locale` is a
      // separate parameter from `currency`.
      // `\u00a0` is the non-breaking space CLDR puts before the trailing
      // symbol in de — asserting a plain space here passes visual inspection
      // and fails the comparison.
      expect(
        formatMoney(1234.5, currency: 'EUR', locale: 'de'),
        '1.234,50\u00a0€',
      );
    });

    test('an unlisted code degrades to naming itself, never to a symbol', () {
      expect(formatMoney(10, currency: 'XTS', locale: 'en'), contains('XTS'));
    });
  });

  group('the symbol says which currency, as on the web', () {
    for (final MapEntry(key: locale, value: figures) in _webFigures.entries) {
      test('in $locale', () {
        for (final MapEntry(key: code, value: figure) in figures.entries) {
          expect(
            formatMoney(12345.6, currency: code, locale: locale),
            figure,
            reason: '$code in $locale',
          );
          expect(
            formatMoneyString('12345.60', currency: code, locale: locale),
            figure,
            reason: '$code in $locale, from a string',
          );
        }
      });

      test('no two currencies share a symbol in $locale', () {
        final seen = <String, String>{};
        for (final code in sharedSymbolCodes) {
          final figure = formatMoney(1, currency: code, locale: locale);
          final symbol = figure.replaceAll(RegExp(r'[\d.,\s]'), '');
          expect(seen[symbol], isNull, reason: '$code and ${seen[symbol]}');
          seen[symbol] = code;
        }
      });
    }

    test('a negative figure keeps the sign outside the symbol', () {
      expect(formatMoney(-5, currency: 'CAD', locale: 'en'), r'-CA$5.00');
      expect(formatMoney(-5, currency: 'SEK', locale: 'en'), '-SEK\u00a05.00');
    });

    test('with no locale set, the English symbols', () {
      expect(formatMoney(5, currency: 'CAD'), r'CA$5.00');
    });

    test('every currency keeps the decimal places the web gives it', () {
      // `intl`'s table and CLDR's differ, and move apart on an upgrade: PKR
      // had two places in one patch release and none in the next (§1000).
      var compared = 0;
      for (final MapEntry(key: places, value: codes)
          in _webDecimalPlaces.entries) {
        for (final code in codes.trim().split(RegExp(r'\s+'))) {
          final figure = formatMoney(1, currency: code, locale: 'en');
          final decimals = RegExp(r'1(?:\.(0+))?$').firstMatch(figure)!.group(1);
          expect(decimals?.length ?? 0, places, reason: code);
          compared++;
        }
      }
      expect(compared, 162);
    });

    test('the symbol leaves the decimal places alone', () {
      expect(formatMoney(5, currency: 'KRW', locale: 'en'), '₩5');
      expect(formatMoney(5, currency: 'KWD', locale: 'en'), 'KWD\u00a05.000');
      expect(formatMoney(5, currency: 'KWD', locale: 'es'), '5,000\u00a0KWD');
    });
  });

  group('formatMoney with no provable currency', () {
    test('renders the grouped figure with NO symbol', () {
      // Not a fallback — the answer. `PaymentResponse.currency` states the
      // contract: a null code "is NOT a licence to substitute a default …
      // Render the bare figure rather than a code that cannot be proven".
      expect(formatMoney(1234.5, currency: null, locale: 'en'), '1,234.50');
      expect(formatMoney(1234.5, currency: 'US', locale: 'en'), '1,234.50');
    });

    test('keeps the digits identical to the formatted form', () {
      // The symbol is the only thing withheld: an unresolved currency must not
      // also change the number, or a figure would appear to move while a
      // second request was in flight.
      expect(
        formatMoney(1234.5, currency: 'USD', locale: 'en'),
        r'$' + formatMoney(1234.5, currency: null, locale: 'en'),
      );
    });
  });

  group('formatMoney with no figure', () {
    test('renders the no-figure glyph, not a zero', () {
      // Coercing an absent amount to 0 states a fact the server never sent.
      expect(formatMoney(null), moneyNoFigure);
      expect(formatMoney(null, currency: 'EUR'), moneyNoFigure);
      expect(formatMoney(null, placeholder: 'n/a'), 'n/a');
    });

    test('zero is a figure and renders as one', () {
      expect(formatMoney(0, currency: 'USD', locale: 'en'), r'$0.00');
    });
  });

  group('formatMoneyString keeps the server exact decimal', () {
    test('formats a decimal string against its currency', () {
      expect(
        formatMoneyString('1234.50', currency: 'EUR', locale: 'en'),
        '€1,234.50',
      );
      expect(
        formatMoneyString('1234', currency: 'JPY', locale: 'en'),
        '¥1,234',
      );
    });

    test('returns the string verbatim when there is no provable currency', () {
      // The server's own digit count says more about its precision than a
      // re-grouped guess would.
      expect(formatMoneyString('1234.50', currency: null), '1234.50');
    });

    test('returns a non-numeric value verbatim rather than dropping it', () {
      expect(formatMoneyString('n/a', currency: 'USD'), 'n/a');
    });

    test('passes through a figure too large to survive a double', () {
      // A silently rounded cent is worse than an unformatted figure. 16
      // significant digits cannot round-trip through the `double`
      // `NumberFormat` takes, so the exact string is what renders.
      const huge = '12345678901234567.89';
      expect(formatMoneyString(huge, currency: 'USD', locale: 'en'), huge);
      // Just inside the limit still formats.
      expect(
        formatMoneyString('123456789012.34', currency: 'USD', locale: 'en'),
        r'$123,456,789,012.34',
      );
    });

    test('leading zeros do not count against the precision budget', () {
      expect(
        formatMoneyString('000000000000000000012.34',
            currency: 'USD', locale: 'en'),
        r'$12.34',
      );
    });

    test('an empty or absent string is no figure', () {
      expect(formatMoneyString(null, currency: 'USD'), moneyNoFigure);
      expect(formatMoneyString('', currency: 'USD'), moneyNoFigure);
      expect(formatMoneyString('   ', currency: 'USD'), moneyNoFigure);
    });
  });

  group('formatMoneyCompact', () {
    test('abbreviates with the currency symbol', () {
      expect(
        formatMoneyCompact(1200000, currency: 'EUR', locale: 'en'),
        '€1.2M',
      );
    });

    test('names the currency as the full figure does', () {
      expect(formatMoneyCompact(1200000, currency: 'CAD', locale: 'en'),
          r'CA$1.2M');
      expect(formatMoneyCompact(1200000, currency: 'SEK', locale: 'en'),
          'SEK\u00a01.2M');
      expect(formatMoneyCompact(1200000, currency: 'CAD', locale: 'de'),
          '1,2\u00a0Mio.\u00a0CA\$');
      expect(formatMoneyCompact(1200000, currency: 'CAD', locale: 'fr'),
          '1,2\u00a0M\u00a0\$CA');
      expect(formatMoneyCompact(1200000, currency: 'JPY', locale: 'pt_BR'),
          'JP¥\u00a01,2\u00a0mi');
      expect(formatMoneyCompact(1200000, currency: 'JPY', locale: 'ja'),
          '￥120万');
    });

    test('a figure too small to abbreviate keeps its decimal places', () {
      expect(formatMoneyCompact(5.5, currency: 'USD', locale: 'en'), r'$5.50');
      for (final code in ['PKR', 'RSD']) {
        expect(
          formatMoneyCompact(5.5, currency: code, locale: 'en'),
          '$code\u00a05.50',
        );
      }
    });

    test('abbreviates with no symbol when the currency is unproven', () {
      expect(formatMoneyCompact(1200000, currency: null, locale: 'en'), '1.2M');
    });

    test('renders the no-figure glyph for an absent amount', () {
      expect(formatMoneyCompact(null, currency: 'EUR'), moneyNoFigure);
    });
  });
}
