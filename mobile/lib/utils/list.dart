/// Names quoted and joined in the reader's locale — the mobile twin of the
/// web `utils/list.ts::formatQuotedList`, and the client half of the
/// invoice-warning catalogue's `list` parameter kind (decisions §612).
///
/// The server sends bare names, so no locale inherits the English fallback's
/// `“…”` and `, `. Dart's `intl` has no `ListFormat`, so the separators are
/// the CLDR `narrow` conjunction the web uses (`Intl.ListFormat`, `plain`
/// style): `A, B, C` in en / fr / pt, `A, B und C` in de, `A, B y C` in es,
/// `A、B、C` in ja. Quotes are each language's CLDR delimiters.
library;

import 'package:feohledger_mobile/utils/format_locale.dart';
import 'package:intl/intl.dart';

const Map<String, (String, String)> _quotes = {
  'en': ('“', '”'),
  'de': ('„', '“'),
  'fr': ('« ', ' »'),
  'es': ('«', '»'),
  'pt': ('“', '”'),
  'ja': ('「', '」'),
};

/// `(separator, final separator)` — the last pair of a list joins with the
/// second, which is a word in German and Spanish.
const Map<String, (String, String)> _joins = {
  'de': (', ', ' und '),
  'es': (', ', ' y '),
  'ja': ('、', '、'),
};

String _language(String? locale) =>
    (locale ?? activeFormatLocale ?? Intl.getCurrentLocale())
        .toLowerCase()
        .split(RegExp('[-_]'))
        .first;

/// [text] in the locale's quotation marks; English marks for a language
/// without an entry.
String quoteText(String text, {String? locale}) {
  final (open, close) = _quotes[_language(locale)] ?? _quotes['en']!;
  return '$open$text$close';
}

/// [items] quoted and joined in the locale's list punctuation.
String formatQuotedList(List<String> items, {String? locale}) {
  final quoted = [for (final i in items) quoteText(i, locale: locale)];
  if (quoted.length < 2) return quoted.join();
  final (sep, last) = _joins[_language(locale)] ?? (', ', ', ');
  return '${quoted.sublist(0, quoted.length - 1).join(sep)}$last${quoted.last}';
}
