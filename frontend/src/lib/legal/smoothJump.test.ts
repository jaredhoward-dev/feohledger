import { readFileSync } from 'node:fs';
import { describe, expect, it } from 'vitest';
import {
	REDUCED_MOTION_QUERY,
	SMOOTH_JUMP_FALLBACK_MS,
	smoothNextFragmentJump,
	type JumpWindow
} from './smoothJump.ts';

/** A root element reduced to the one property the helper touches. */
function fakeRoot() {
	const style = {
		scrollBehavior: '',
		removeProperty(name: string) {
			if (name === 'scroll-behavior') style.scrollBehavior = '';
			return '';
		}
	};
	return { style } as unknown as HTMLElement & { style: { scrollBehavior: string } };
}

function fakeWindow(reducedMotion = false) {
	const listeners = new Set<() => void>();
	const timers = new Map<number, () => void>();
	let next = 1;
	const win: JumpWindow & {
		fireScrollEnd(): void;
		fireTimers(): void;
		listeners: Set<() => void>;
		timers: Map<number, () => void>;
		queries: string[];
	} = {
		listeners,
		timers,
		queries: [],
		matchMedia(query) {
			win.queries.push(query);
			return { matches: reducedMotion };
		},
		addEventListener(_type, listener) {
			listeners.add(listener);
		},
		removeEventListener(_type, listener) {
			listeners.delete(listener);
		},
		setTimeout(handler, _ms) {
			const id = next++;
			timers.set(id, handler);
			return id;
		},
		clearTimeout(id) {
			timers.delete(id);
		},
		fireScrollEnd() {
			for (const l of [...listeners]) l();
		},
		fireTimers() {
			for (const t of [...timers.values()]) t();
		}
	};
	return win;
}

describe('smoothNextFragmentJump', () => {
	it('makes the root smooth for the jump, and only until that scroll ends', () => {
		const root = fakeRoot();
		const win = fakeWindow();

		expect(smoothNextFragmentJump(root, win)).toBe(true);
		expect(root.style.scrollBehavior).toBe('smooth');

		win.fireScrollEnd();
		// Back to instant, so the next focus scroll cannot animate and race a
		// later jump — the defect in decisions §609.
		expect(root.style.scrollBehavior).toBe('');
		expect(win.listeners.size).toBe(0);
		expect(win.timers.size).toBe(0);
	});

	it('restores on the fallback timer when no scrollend arrives', () => {
		// A jump to where the page already is scrolls nothing, and a browser
		// without `scrollend` never fires it: the style must not stay behind.
		const root = fakeRoot();
		const win = fakeWindow();

		smoothNextFragmentJump(root, win);
		win.fireTimers();
		expect(root.style.scrollBehavior).toBe('');
		expect(win.listeners.size).toBe(0);
	});

	it('leaves the jump instant under prefers-reduced-motion', () => {
		const root = fakeRoot();
		const win = fakeWindow(true);

		expect(smoothNextFragmentJump(root, win)).toBe(false);
		expect(win.queries).toEqual([REDUCED_MOTION_QUERY]);
		expect(root.style.scrollBehavior).toBe('');
		expect(win.listeners.size).toBe(0);
		expect(win.timers.size).toBe(0);
	});

	it('falls back within a bounded time', () => {
		expect(SMOOTH_JUMP_FALLBACK_MS).toBeGreaterThan(0);
		expect(SMOOTH_JUMP_FALLBACK_MS).toBeLessThanOrEqual(2000);
	});
});

describe('LegalPage.svelte', () => {
	const source = readFileSync(new URL('./LegalPage.svelte', import.meta.url), 'utf8');
	const styles = source.slice(source.indexOf('<style>'));

	it('declares no page-wide smooth scrolling, so focus scrolling stays instant', () => {
		// Strip comments: the stylesheet explains why the declaration is gone.
		const rules = styles.replace(/\/\*[\s\S]*?\*\//g, '');
		expect(rules).not.toMatch(/scroll-behavior\s*:\s*smooth/);
	});

	it('wires the contents links to the per-jump helper without preventing the click', () => {
		expect(source).toMatch(/onclick=\{\(\) => smoothNextFragmentJump\(/);
		expect(source).not.toMatch(/preventDefault/);
	});
});
