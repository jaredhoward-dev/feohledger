import { describe, expect, it } from 'vitest';
import { stripMarkupComments } from './markupComments.ts';

describe('stripMarkupComments', () => {
	it('drops each comment and keeps the text between them', () => {
		expect(stripMarkupComments('a<!-- x -->b<!--y-->c')).toBe('abc');
	});
	it('cannot splice a new comment opener out of nested text', () => {
		expect(stripMarkupComments('<!<!-- x -->-- y -->z')).not.toContain('<!--');
	});
	it('reads an unclosed comment to the end', () => {
		expect(stripMarkupComments('keep<!-- never closed')).toBe('keep');
	});
	it('leaves markup without comments alone', () => {
		expect(stripMarkupComments('<p class="x">hi</p>')).toBe('<p class="x">hi</p>');
	});
});
