import type { TaxMessages } from '../../messages';

// French tax slice. Lazy-loaded by `ensureSlices('tax')`; `satisfies TaxMessages`
// makes a missing or extra key a compile error.
export const messages = {
	'tax.filedMarks.chip': "Modifié depuis la déclaration",
	'tax.filedMarks.formOwed': "Formulaire dû",
	'tax.filedMarks.formOwedWhy': "Ce formulaire a été déclaré pour l’année, mais aucun n’a été accepté pour ce fournisseur, qui doit maintenant en recevoir un.",
	'tax.filedMarks.owedLine': "{form} : non déclaré",
	'tax.filedMarks.differs': "Montant déclaré différent",
	'tax.filedMarks.differsWhy': "Le montant déclaré n’est pas celui qui serait déclaré maintenant.",
	'tax.filedMarks.differsLine': "{form} : déclaré {filed}, désormais {current}",
	'tax.filedMarks.summary': "{n, plural, one {# fournisseur a} other {# fournisseurs ont}} changé depuis la déclaration des 1099 de {year}. Formulaire dû : {owed}. Montant déclaré différent : {differs}. Les 1099 rectificatifs ne peuvent pas être déclarés ici.",
} satisfies TaxMessages;
