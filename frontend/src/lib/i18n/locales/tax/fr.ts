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
	'tax.usdFigures.record': "Saisir",
	'tax.usdFigures.recordAria': "Saisir les montants en dollars US pour {vendor}",
	'tax.usdFigures.open': "Montants USD",
	'tax.usdFigures.openAria': "Montants USD pour {vendor}",
	'tax.usdFigures.title': "Montants en dollars US pour {vendor}, {year}",
	'tax.usdFigures.intro': "Ces paiements ont été effectués dans une autre devise, sans montant en dollars US. Un 1099 se déclare en dollars : chacun n’est compté qu’une fois son montant saisi, avec le taux utilisé.",
	'tax.usdFigures.empty': "Aucun paiement de {year} ne nécessite de montant en dollars US.",
	'tax.usdFigures.otherEntities': "{n, plural, one {# autre paiement sans montant appartient} other {# autres paiements sans montant appartiennent}} à une autre entité. Changez d’entité pour continuer.",
	'tax.usdFigures.otherEntityVendor': "Ce fournisseur appartient à une autre entité. Changez d’entité pour voir ses paiements.",
	'tax.usdFigures.loadFailed': "Impossible de charger les paiements",
	'tax.usdFigures.noInvoiceNumber': "Facture sans numéro",
	'tax.usdFigures.paidOn': "Payé le {date}",
	'tax.usdFigures.missing': "Aucun montant en dollars US",
	'tax.usdFigures.recorded': "{amount} dans le 1099. {source}, taux du {date}.",
	'tax.usdFigures.recordOneAria': "Saisir le montant en dollars US pour {invoice}",
	'tax.usdFigures.change': "Modifier",
	'tax.usdFigures.changeAria': "Modifier le montant en dollars US pour {invoice}",
} satisfies TaxMessages;
