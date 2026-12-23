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
} satisfies TaxMessages;
