import { describe, expect, it, vi } from 'vitest';

vi.mock('$app/navigation', () => ({ beforeNavigate: vi.fn(), goto: vi.fn() }));

import { askBeforeDiscarding, unsavedChanges } from './unsavedChanges.svelte.ts';

describe('askBeforeDiscarding', () => {
	it('opens the dialog, and Leave runs the close it held', () => {
		const discard = vi.fn();
		askBeforeDiscarding(discard);
		expect(unsavedChanges.pending).toBe(true);
		expect(discard).not.toHaveBeenCalled();

		unsavedChanges.leave();
		expect(discard).toHaveBeenCalledOnce();
		expect(unsavedChanges.pending).toBe(false);
	});

	it('Stay drops the close: nothing is discarded', () => {
		const discard = vi.fn();
		askBeforeDiscarding(discard);
		unsavedChanges.stay();
		expect(unsavedChanges.pending).toBe(false);
		unsavedChanges.leave();
		expect(discard).not.toHaveBeenCalled();
	});
});
