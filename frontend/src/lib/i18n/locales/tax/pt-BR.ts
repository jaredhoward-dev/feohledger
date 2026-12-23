import type { TaxMessages } from '../../messages';

// Brazilian Portuguese tax slice. Lazy-loaded by `ensureSlices('tax')`; `satisfies TaxMessages`
// makes a missing or extra key a compile error.
export const messages = {
	'tax.filedMarks.chip': "Alterado após o envio",
	'tax.filedMarks.formOwed': "Formulário devido",
	'tax.filedMarks.formOwedWhy': "Este formulário foi enviado para o ano, mas nenhum foi aceito para este fornecedor, que agora precisa de um.",
	'tax.filedMarks.owedLine': "{form}: não enviado",
	'tax.filedMarks.differs': "Valor declarado diferente",
	'tax.filedMarks.differsWhy': "O valor declarado não é o que seria declarado agora.",
	'tax.filedMarks.differsLine': "{form}: declarado {filed}, agora {current}",
	'tax.filedMarks.summary': "{n, plural, one {# fornecedor mudou} other {# fornecedores mudaram}} desde o envio dos 1099 de {year}. Formulário devido: {owed}. Valor declarado diferente: {differs}. Não é possível enviar 1099 corrigidos aqui.",
	'tax.usdFigures.record': "Registrar",
	'tax.usdFigures.recordAria': "Registrar valores em dólares de {vendor}",
	'tax.usdFigures.open': "Valores USD",
	'tax.usdFigures.openAria': "Valores USD de {vendor}",
	'tax.usdFigures.title': "Valores em dólares de {vendor}, {year}",
	'tax.usdFigures.intro': "Estes pagamentos foram feitos em outra moeda, sem valor em dólares. O 1099 é declarado em dólares, então cada um só conta depois que você registra o valor e a taxa usada.",
	'tax.usdFigures.empty': "Nenhum pagamento de {year} precisa de um valor em dólares.",
	'tax.usdFigures.otherEntities': "{n, plural, one {Mais # pagamento sem valor pertence} other {Mais # pagamentos sem valor pertencem}} a outra entidade. Troque de entidade para continuar.",
	'tax.usdFigures.otherEntityVendor': "Este fornecedor pertence a outra entidade. Troque de entidade para ver os pagamentos.",
	'tax.usdFigures.loadFailed': "Não foi possível carregar os pagamentos",
	'tax.usdFigures.noInvoiceNumber': "Fatura sem número",
	'tax.usdFigures.paidOn': "Pago em {date}",
	'tax.usdFigures.missing': "Sem valor em dólares",
	'tax.usdFigures.recorded': "{amount} no 1099. {source}, taxa de {date}.",
	'tax.usdFigures.recordOneAria': "Registrar o valor em dólares de {invoice}",
	'tax.usdFigures.change': "Alterar",
	'tax.usdFigures.changeAria': "Alterar o valor em dólares de {invoice}",
} satisfies TaxMessages;
