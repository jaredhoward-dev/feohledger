import type { TaxMessages } from '../../messages';

// Japanese tax slice. Lazy-loaded by `ensureSlices('tax')`; `satisfies TaxMessages`
// makes a missing or extra key a compile error.
export const messages = {
	'tax.filedMarks.chip': "申告後に変更",
	'tax.filedMarks.formOwed': "要申告",
	'tax.filedMarks.formOwedWhy': "このフォームはこの年に申告されましたが、この取引先の分は受理されておらず、現在は必要です。",
	'tax.filedMarks.owedLine': "{form}: 未申告",
	'tax.filedMarks.differs': "申告額が相違",
	'tax.filedMarks.differsWhy': "申告した金額が、現在申告する場合の金額と異なります。",
	'tax.filedMarks.differsLine': "{form}: 申告済み {filed}、現在 {current}",
	'tax.filedMarks.summary': "{year}年の 1099 の申告後に {n, plural, other {# 件}}の取引先で変更がありました。要申告: {owed}。申告額が相違: {differs}。訂正版の 1099 はここでは申告できません。",
} satisfies TaxMessages;
