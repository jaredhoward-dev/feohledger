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
	'tax.usdFigures.record': "Registrar",
	'tax.usdFigures.recordAria': "Registrar importes en dólares de {vendor}",
	'tax.usdFigures.open': "Importes USD",
	'tax.usdFigures.openAria': "Importes USD de {vendor}",
	'tax.usdFigures.title': "Importes en dólares de {vendor}, {year}",
	'tax.usdFigures.intro': "Estos pagos se hicieron en otra moneda y sin importe en dólares. El 1099 se presenta en dólares, así que cada pago solo cuenta cuando registra su importe y el tipo de cambio que usó.",
	'tax.usdFigures.empty': "Ningún pago de {year} necesita un importe en dólares.",
	'tax.usdFigures.otherEntities': "{n, plural, one {# pago más sin importe pertenece} other {# pagos más sin importe pertenecen}} a otra entidad. Cambie de entidad para continuar.",
	'tax.usdFigures.otherEntityVendor': "Este proveedor pertenece a otra entidad. Cambie de entidad para ver sus pagos.",
	'tax.usdFigures.loadFailed': "No se pudieron cargar los pagos",
	'tax.usdFigures.noInvoiceNumber': "Factura sin número",
	'tax.usdFigures.paidOn': "Pagado el {date}",
	'tax.usdFigures.missing': "Sin importe en dólares",
	'tax.usdFigures.recorded': "{amount} en el 1099. {source}, tipo de cambio del {date}.",
	'tax.usdFigures.recordOneAria': "Registrar el importe en dólares de {invoice}",
	'tax.usdFigures.change': "Cambiar",
	'tax.usdFigures.changeAria': "Cambiar el importe en dólares de {invoice}",
} satisfies TaxMessages;
