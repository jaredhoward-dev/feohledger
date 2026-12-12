/** One pass: cut each `<!-- … -->` by position. An unclosed comment runs to
 *  the end, as a browser reads it. */
function cutOnce(src: string): string {
	let out = '';
	let at = 0;
	for (;;) {
		const open = src.indexOf('<!--', at);
		if (open === -1) break;
		const close = src.indexOf('-->', open + 4);
		out += src.slice(at, open);
		at = close === -1 ? src.length : close + 3;
	}
	return out + src.slice(at);
}

/**
 * Drop every `<!-- … -->` comment from a string of markup, for tests that read
 * rendered or source markup. One pass can splice a new `<!--` together from the
 * text around a removed comment (`<!<!-- x -->-- y -->`), so passes repeat until
 * nothing changes (CodeQL js/incomplete-multi-character-sanitization).
 */
export function stripMarkupComments(src: string): string {
	let prev = src;
	for (;;) {
		const next = cutOnce(prev);
		if (next === prev) return next;
		prev = next;
	}
}
