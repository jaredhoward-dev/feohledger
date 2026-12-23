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
} satisfies TaxMessages;
