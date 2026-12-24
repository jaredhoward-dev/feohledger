/** Exact comparison of two decimal strings (no float). Signed, because an
 *  out-of-range stored tolerance ("-5") can reach it. */
export function compareDecimal(a: string, b: string): number {
	const negA = a.startsWith('-');
	const negB = b.startsWith('-');
	if (negA || negB) {
		const magA = negA ? a.slice(1) : a;
		const magB = negB ? b.slice(1) : b;
		const zeroA = !/[1-9]/.test(magA);
		const zeroB = !/[1-9]/.test(magB);
		if (negA && negB) return compareMagnitude(magB, magA);
		if (negA) return zeroA && zeroB ? 0 : -1;
		return zeroA && zeroB ? 0 : 1;
	}
	return compareMagnitude(a, b);
}

function compareMagnitude(a: string, b: string): number {
	const [ai, af = ''] = a.split('.');
	const [bi, bf = ''] = b.split('.');
	const intA = ai.replace(/^0+(?=\d)/, '');
	const intB = bi.replace(/^0+(?=\d)/, '');
	if (intA.length !== intB.length) return intA.length < intB.length ? -1 : 1;
	if (intA !== intB) return intA < intB ? -1 : 1;
	const width = Math.max(af.length, bf.length);
	const fa = af.padEnd(width, '0');
	const fb = bf.padEnd(width, '0');
	if (fa === fb) return 0;
	return fa < fb ? -1 : 1;
}
