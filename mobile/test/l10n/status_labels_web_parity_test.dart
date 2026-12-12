import 'dart:convert';
import 'dart:io';

import 'package:flutter_test/flutter_test.dart';

// The invoice and payment status labels name the same states on the phone as
// on the web, in every locale. The web catalogues are the reference: the chip
// wording is decided there (decisions §778, §784) and the phone follows.
// Drift had already happened twice — German read "Ausstehend"/"Freigegeben"
// where the web read "Wird extrahiert"/"Genehmigt", and every locale's
// `pending` invoice read "Pending" where the web reads "Extracting" — so this
// reads both catalogues straight off disk and compares them, as
// `coded_refusal_messages_test.dart` reads the backend source.

const _webLocales = '../frontend/src/lib/i18n/locales';

/// Web locale file → the ARB catalogues that must say the same. `pt` is the
/// base fallback gen-l10n requires beside `pt_BR`; it carries pt-BR's text.
const _catalogues = <String, List<String>>{
  'en.ts': ['app_en.arb'],
  'de.ts': ['app_de.arb'],
  'es.ts': ['app_es.arb'],
  'fr.ts': ['app_fr.arb'],
  'ja.ts': ['app_ja.arb'],
  'pt-BR.ts': ['app_pt_BR.arb', 'app_pt.arb'],
};

/// Web key prefix → ARB key prefix (`invoices.status.readyForReview` →
/// `invoiceStatusReadyForReview`).
const _families = <String, String>{
  'invoices.status.': 'invoiceStatus',
  'payments.status.': 'paymentStatus',
};

/// Every `'<prefix><name>': '<text>'` entry in a web locale module, as ARB
/// key → text. Both quote styles occur in those files.
Map<String, String> _webLabels(String source, String webPrefix, String arbPrefix) {
  final entry = RegExp(
    "^\\s*'${RegExp.escape(webPrefix)}([A-Za-z]+)':\\s*"
    r"""(?:'((?:[^'\\]|\\.)*)'|"((?:[^"\\]|\\.)*)")""",
    multiLine: true,
  );
  return {
    for (final m in entry.allMatches(source))
      '$arbPrefix${m.group(1)![0].toUpperCase()}${m.group(1)!.substring(1)}':
          (m.group(2) ?? m.group(3)!).replaceAllMapped(
        RegExp(r'\\(.)'),
        (e) => e.group(1)!,
      ),
  };
}

void main() {
  for (final MapEntry(key: webFile, value: arbFiles) in _catalogues.entries) {
    final source = File('$_webLocales/$webFile').readAsStringSync();
    for (final arbFile in arbFiles) {
      final arb = jsonDecode(File('lib/l10n/$arbFile').readAsStringSync())
          as Map<String, dynamic>;
      for (final MapEntry(key: webPrefix, value: arbPrefix)
          in _families.entries) {
        test('$arbFile $arbPrefix* says what $webFile $webPrefix* says', () {
          final web = _webLabels(source, webPrefix, arbPrefix);
          // The web names every status; an empty read means the pattern no
          // longer matches the file, not that there is nothing to compare.
          expect(web.length, greaterThanOrEqualTo(6), reason: webFile);
          final mobile = {
            for (final e in arb.entries)
              if (RegExp('^$arbPrefix[A-Z][A-Za-z]*\$').hasMatch(e.key))
                e.key: e.value as String,
          };
          expect(mobile.keys.toSet(), web.keys.toSet(),
              reason: 'the phone and the web name different states');
          for (final key in web.keys) {
            expect(mobile[key], web[key], reason: '$arbFile $key');
          }
        });
      }
    }
  }
}
