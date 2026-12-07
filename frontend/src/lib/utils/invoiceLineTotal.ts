import { scaleMoney, sumMoneyExact, type MoneyAmount } from './money.ts';

const PLAIN_DECIMAL = /^-?\d+(?:\.\d+)?$/;

/**
 * The total an invoice line's own figures give: quantity × unit price, plus
 * the line's tax when one is entered (the read's convention: a line total is
 * tax-inclusive, `backend/docs/line-total-reconciliation.md`). Exact decimal
 * arithmetic, never float; `null` when the quantity or the unit price is
 * missing or not a plain decimal, so the cell is left for the person to fill.
 *
 * The invoice modal fills a line's Total with this while nobody has typed a
 * total of their own (sandbox journey F17: the Total column never calculated).
 * It is a convenience for keying, never a correction: a total typed by hand,
 * or one the read stored, is kept, and the header amount is never derived
 * from the lines.
 */
export function invoiceLineTotal(
	quantity: MoneyAmount,
	unitPrice: MoneyAmount,
	tax: MoneyAmount = null
): string | null {
	const net = scaleMoney(unitPrice, quantity);
	if (net === null) return null;
	if (tax === null || tax === undefined || tax === '') return net;
	// `sumMoneyExact` skips an unreadable figure; an unreadable tax is no total.
	if (!PLAIN_DECIMAL.test(String(tax).trim())) return null;
	return sumMoneyExact([net, tax]);
}

/** The figures of a line {@link withEditedFigure} reads and writes. */
export interface LineFigures {
	quantity: MoneyAmount;
	unit_price: MoneyAmount;
	tax: MoneyAmount;
	total: MoneyAmount;
}

function sameFigure(a: MoneyAmount, b: MoneyAmount): boolean {
	const x = String(a ?? '').trim();
	const y = String(b ?? '').trim();
	if (!PLAIN_DECIMAL.test(x) || !PLAIN_DECIMAL.test(y)) return false;
	return sumMoneyExact([x]) === sumMoneyExact([y]);
}

/**
 * ``line`` with ``field`` set to ``value``, and its total following its
 * figures when it was following them: blank, or equal to what the figures
 * before this edit gave. A total that says anything else was typed or read,
 * and is kept. Editing the total itself just sets it.
 */
export function withEditedFigure<T extends LineFigures>(
	line: T,
	field: keyof LineFigures,
	value: MoneyAmount
): T {
	const next = { ...line, [field]: value };
	if (field === 'total') return next;
	const before = invoiceLineTotal(line.quantity, line.unit_price, line.tax);
	const blank = line.total === null || line.total === undefined || String(line.total).trim() === '';
	if (!blank && (before === null || !sameFigure(line.total, before))) return next;
	next.total = invoiceLineTotal(next.quantity, next.unit_price, next.tax) ?? (blank ? line.total : null);
	return next;
}
