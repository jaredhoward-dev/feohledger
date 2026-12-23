import type { TaxMessages } from '../../messages';

// Spanish tax slice. Lazy-loaded by `ensureSlices('tax')`; `satisfies TaxMessages`
// makes a missing or extra key a compile error.
export const messages = {
	'tax.filedMarks.chip': "Cambios tras la presentación",
	'tax.filedMarks.formOwed': "Falta formulario",
	'tax.filedMarks.formOwedWhy': "Este formulario se presentó para el año, pero no se aceptó ninguno de este proveedor, que ahora necesita uno.",
	'tax.filedMarks.owedLine': "{form}: no presentado",
	'tax.filedMarks.differs': "Importe declarado distinto",
	'tax.filedMarks.differsWhy': "El importe declarado no es el que se declararía ahora.",
	'tax.filedMarks.differsLine': "{form}: declarado {filed}, ahora {current}",
	'tax.filedMarks.summary': "{n, plural, one {# proveedor ha} other {# proveedores han}} cambiado desde que se presentaron los 1099 de {year}. Falta formulario: {owed}. Importe declarado distinto: {differs}. Los 1099 corregidos no se pueden presentar aquí.",
} satisfies TaxMessages;
