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
	'tax.usdFigures.record': "記録",
	'tax.usdFigures.recordAria': "{vendor} の米ドル額を記録",
	'tax.usdFigures.open': "米ドル額",
	'tax.usdFigures.openAria': "{vendor} の米ドル額",
	'tax.usdFigures.title': "{vendor} の米ドル額（{year}年）",
	'tax.usdFigures.intro': "これらの支払いは他の通貨で行われ、米ドル額がありません。1099 は米ドルで申告するため、使用した為替レートとともに米ドル額を記録するまで集計されません。",
	'tax.usdFigures.empty': "{year}年に米ドル額が必要な支払いはありません。",
	'tax.usdFigures.otherEntities': "米ドル額のない支払いがほかに {n, plural, other {#件}} 、別の事業体にあります。記録するには事業体を切り替えてください。",
	'tax.usdFigures.otherEntityVendor': "この取引先は別の事業体に属しています。支払いを表示するには事業体を切り替えてください。",
	'tax.usdFigures.loadFailed': "支払いを読み込めませんでした",
	'tax.usdFigures.noInvoiceNumber': "番号のない請求書",
	'tax.usdFigures.paidOn': "支払日 {date}",
	'tax.usdFigures.missing': "米ドル額なし",
	'tax.usdFigures.recorded': "1099 では {amount}。{source}、{date} のレート。",
	'tax.usdFigures.recordOneAria': "{invoice} の米ドル額を記録",
	'tax.usdFigures.change': "変更",
	'tax.usdFigures.changeAria': "{invoice} の米ドル額を変更",
} satisfies TaxMessages;
