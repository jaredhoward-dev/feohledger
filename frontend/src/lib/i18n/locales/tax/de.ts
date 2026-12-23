import type { TaxMessages } from '../../messages';

// German tax slice. Lazy-loaded by `ensureSlices('tax')`; `satisfies TaxMessages`
// makes a missing or extra key a compile error.
export const messages = {
	'tax.filedMarks.chip': "Seit Einreichung geändert",
	'tax.filedMarks.formOwed': "Formular fehlt",
	'tax.filedMarks.formOwedWhy': "Dieses Formular wurde für das Jahr eingereicht, aber keines wurde für diesen Lieferanten angenommen, der jetzt eines benötigt.",
	'tax.filedMarks.owedLine': "{form}: nicht eingereicht",
	'tax.filedMarks.differs': "Gemeldeter Betrag weicht ab",
	'tax.filedMarks.differsWhy': "Der gemeldete Betrag entspricht nicht dem, der jetzt gemeldet würde.",
	'tax.filedMarks.differsLine': "{form}: gemeldet {filed}, jetzt {current}",
	'tax.filedMarks.summary': "{n, plural, one {# Lieferant hat} other {# Lieferanten haben}} sich geändert, seit die 1099 für {year} eingereicht wurden. Formular fehlt: {owed}. Gemeldeter Betrag weicht ab: {differs}. Korrigierte 1099 können hier nicht eingereicht werden.",
	'tax.usdFigures.record': "Erfassen",
	'tax.usdFigures.recordAria': "US-Dollar-Beträge für {vendor} erfassen",
	'tax.usdFigures.open': "USD-Beträge",
	'tax.usdFigures.openAria': "USD-Beträge für {vendor}",
	'tax.usdFigures.title': "US-Dollar-Beträge für {vendor}, {year}",
	'tax.usdFigures.intro': "Diese Zahlungen erfolgten in einer anderen Währung ohne US-Dollar-Betrag. Ein 1099 wird in Dollar eingereicht und zählt jede erst, wenn Sie ihren Betrag mit dem verwendeten Kurs erfassen.",
	'tax.usdFigures.empty': "Keine Zahlung aus {year} benötigt einen US-Dollar-Betrag.",
	'tax.usdFigures.otherEntities': "{n, plural, one {# weitere Zahlung ohne Betrag gehört} other {# weitere Zahlungen ohne Betrag gehören}} zu einer anderen Einheit. Wechseln Sie die Einheit, um sie zu erfassen.",
	'tax.usdFigures.otherEntityVendor': "Dieser Lieferant gehört zu einer anderen Einheit. Wechseln Sie die Einheit, um seine Zahlungen zu sehen.",
	'tax.usdFigures.loadFailed': "Die Zahlungen konnten nicht geladen werden",
	'tax.usdFigures.noInvoiceNumber': "Rechnung ohne Nummer",
	'tax.usdFigures.paidOn': "Bezahlt am {date}",
	'tax.usdFigures.missing': "Kein US-Dollar-Betrag",
	'tax.usdFigures.recorded': "{amount} im 1099. {source}, Kurs vom {date}.",
	'tax.usdFigures.recordOneAria': "US-Dollar-Betrag für {invoice} erfassen",
	'tax.usdFigures.change': "Ändern",
	'tax.usdFigures.changeAria': "US-Dollar-Betrag für {invoice} ändern",
} satisfies TaxMessages;
