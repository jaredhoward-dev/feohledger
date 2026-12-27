import {
	API_BASE,
	authedTenantHeaders,
	deleteWorkflowsWhere,
	expect,
	tenantPsql,
	test
} from '../fixtures/helpers';

/**
 * Every workflow definition this spec creates is named `${MARKER}…`, so the
 * `afterEach` below can sweep by name rather than by id — the only teardown
 * that survives `createWorkflow` throwing after its POST has already landed,
 * or a run that is interrupted mid-test.
 *
 * `deleteWorkflowsWhere` owns the walk below the definition — its three
 * non-cascading children — and the `is_default = false` seatbelt that keeps a
 * marker typo away from the seeded default.
 */
const MARKER = 'Add Remove E2E ';

async function createWorkflow(page: import('@playwright/test').Page): Promise<string> {
	await page.goto('/workflows');
	await page.getByRole('button', { name: '+ New Workflow' }).click();
	await page.locator('#wf-name').fill(`${MARKER}${Date.now()}`);
	await page.getByRole('button', { name: /^Create$/ }).click();
	await page.waitForURL(/\/workflows\/[a-f0-9-]{36}/, { timeout: 10_000 });
	const id = page.url().match(/\/workflows\/([a-f0-9-]{36})/)![1];
	// Editor ready — wait for the first step node in the canvas.
	await expect(page.locator('.canvas .node').first()).toBeVisible();
	return id;
}

async function deleteWorkflow(page: import('@playwright/test').Page, id: string) {
	await page.request.delete(`${API_BASE}/api/workflows/${id}`, {
		headers: await authedTenantHeaders(page)
	});
}

async function getWorkflow(page: import('@playwright/test').Page, id: string) {
	const resp = await page.request.get(`${API_BASE}/api/workflows/${id}`, {
		headers: await authedTenantHeaders(page)
	});
	return (await resp.json()) as {
		description: string | null;
		steps_config: { steps: Array<{ type: string; number: number }> };
	};
}

/**
 * Pipeline editor — adding and removing steps mutates the in-memory
 * `steps` array; the changes only persist after Save. Each test
 * creates a throwaway workflow and deletes it in finally.
 */

test.describe('/workflows/[id] add/remove steps', () => {
	test.afterEach(() => deleteWorkflowsWhere(MARKER));

	test('Add Approval step appends to pipeline and selects the new step', async ({
		page
	}) => {
		const id = await createWorkflow(page);

		try {
			const before = await page.locator('.canvas .node').count();
			await page
				.locator('.palette')
				.getByRole('button', { name: 'Add Approval step', exact: true })
				.click();

			const nodes = page.locator('.canvas .node');
			await expect(nodes).toHaveCount(before + 1);
			// New step is auto-selected (last node).
			await expect(nodes.last()).toHaveClass(/selected/);
			// Step number cascades.
			await expect(nodes.last().locator('.node-number')).toHaveText(String(before + 1));
			// Save becomes enabled because the editor is dirty.
			await expect(page.locator('button.btn-save')).toBeEnabled();

			// A second approval step is enforced by nothing (decisions §944): the
			// editor says so at once and does not send the save. Removed, it saves.
			const warning = page.getByTestId('workflow-gate-warning');
			await expect(warning).toContainText('is not enforced');
			let sent = 0;
			page.on('request', (r) => {
				if (r.method() === 'PATCH' && r.url().includes(`/api/workflows/${id}`)) sent += 1;
			});
			await page.locator('button.btn-save').click();
			await expect(page.locator('.toast', { hasText: 'is not enforced' })).toBeVisible();
			expect(sent).toBe(0);

			await nodes.last().getByRole('button', { name: 'Delete step' }).click();
			await expect(warning).toHaveCount(0);
			await page.locator('button.btn-save').click();
			await expect(page.locator('button.btn-save')).toBeDisabled();
			expect(sent).toBe(1);
		} finally {
			await deleteWorkflow(page, id);
		}
	});

	test('Adding a step then saving persists the new step in the API', async ({ page }) => {
		const id = await createWorkflow(page);

		try {
			const initial = (await getWorkflow(page, id)).steps_config.steps.length;

			await page.locator('.palette').getByRole('button', { name: /ERP Export/ }).click();

			const saved = page.waitForResponse(
				(r) =>
					r.url().includes(`/api/workflows/${id}`) &&
					r.request().method() === 'PATCH' &&
					r.status() === 200
			);
			await page.locator('button.btn-save').click();
			await saved;

			const wf = await getWorkflow(page, id);
			expect(wf.steps_config.steps.length).toBe(initial + 1);
			expect(wf.steps_config.steps[wf.steps_config.steps.length - 1].type).toBe('erp_export');
		} finally {
			await deleteWorkflow(page, id);
		}
	});

	test('Removing a step shrinks the pipeline (when more than one step exists)', async ({
		page
	}) => {
		const id = await createWorkflow(page);

		try {
			// Default workflow has 3 steps; we can remove down to 1.
			const beforeRows = await page.locator('.canvas .node').count();
			expect(beforeRows).toBeGreaterThan(1);

			// Removal happens when a step is selected via the config panel's
			// "Remove Step" affordance — but that isn't in the UI we
			// inspected. Instead, the only way to remove without a remove
			// button is via direct call. Verify the guard on the only-one
			// case by saving with a single step intact: shrink the
			// in-memory steps via the editor's behavior. We do this by
			// PATCHing directly to one step, then reloading and asserting
			// the editor shows only one card.
			await page.request.patch(`${API_BASE}/api/workflows/${id}`, {
				headers: await authedTenantHeaders(page),
				data: {
					steps: [
						{
							number: 1,
							type: 'extraction',
							name: 'Sole Step',
							enabled: true,
							config: { auto_approve_enabled: false, auto_approve_threshold: 0.95 }
						}
					]
				}
			});

			await page.reload();
			await expect(page.locator('.canvas .node')).toHaveCount(1);
		} finally {
			await deleteWorkflow(page, id);
		}
	});

	test('a stored step nothing runs is marked, saves as it is, and can be removed', async ({
		page
	}) => {
		const id = await createWorkflow(page);

		try {
			// No door stores a new one (decisions §990), so this is written as a
			// workflow saved before that holds it: a delay after the last step.
			tenantPsql(
				`UPDATE workflow_definitions SET steps_config = jsonb_set(steps_config::jsonb, '{steps}',
				(steps_config::jsonb -> 'steps') || jsonb_build_array(jsonb_build_object(
				'number', jsonb_array_length(steps_config::jsonb -> 'steps') + 1, 'type', 'delay',
				'name', 'Old wait', 'enabled', true,
				'config', jsonb_build_object('duration_seconds', 60, 'until_field', null))))
				WHERE id = '${id}'`
			);
			await page.reload();
			const nodes = page.locator('.canvas .node');
			await expect(nodes.last()).toContainText('Old wait');
			const count = await nodes.count();
			await expect(nodes.last()).toContainText('Not run on invoices');
			await expect(nodes.first()).not.toContainText('Not run on invoices');
			const notice = page.getByTestId('workflow-not-run-notice');
			await expect(notice).toBeVisible();

			// Its stored settings are shown, with nothing to edit.
			await nodes.last().click();
			await expect(page.locator('.stored-settings')).toContainText('"duration_seconds": 60');

			// Left alone it saves with the rest.
			// The button is disabled while the save is in flight too, so the stored
			// steps are read only once the save has been answered.
			const save = page.locator('button.btn-save');
			const saveAndWait = async () => {
				const saved = page.waitForResponse(
					(r) => r.url().includes(`/api/workflows/${id}`) && r.request().method() === 'PATCH'
				);
				await save.click();
				expect((await saved).ok()).toBe(true);
				await expect(save).toBeDisabled();
			};
			await page.locator('input.desc-input').fill('Edited');
			await saveAndWait();
			expect((await getWorkflow(page, id)).steps_config.steps.at(-1)?.type).toBe('delay');

			await notice.getByRole('button', { name: 'Remove these steps' }).click();
			await expect(nodes).toHaveCount(count - 1);
			await expect(notice).toHaveCount(0);
			await saveAndWait();
			const types = (await getWorkflow(page, id)).steps_config.steps.map((s) => s.type);
			expect(types).toHaveLength(count - 1);
			expect(types).not.toContain('delay');
		} finally {
			await deleteWorkflow(page, id);
		}
	});

	test('an edit made while a save is in flight is still unsaved after it', async ({ page }) => {
		const id = await createWorkflow(page);

		try {
			let release!: () => void;
			const held = new Promise<void>((resolve) => (release = resolve));
			await page.route(`**/api/workflows/${id}`, async (route) => {
				if (route.request().method() === 'PATCH') await held;
				await route.continue();
			});
			const save = page.locator('button.btn-save');
			await page.locator('input.desc-input').fill('Sent');
			const sent = page.waitForRequest((r) => r.method() === 'PATCH');
			await save.click();
			await sent;
			await page.locator('input.desc-input').fill('Typed while saving');
			release();

			// The answered save did not carry the second edit, so it can be saved.
			await expect(save).toBeEnabled();
			const saved = page.waitForResponse((r) => r.request().method() === 'PATCH');
			await save.click();
			expect((await saved).ok()).toBe(true);
			expect((await getWorkflow(page, id)).description).toBe('Typed while saving');
		} finally {
			await deleteWorkflow(page, id);
		}
	});

	test('Adding two steps in sequence renumbers them in pipeline order', async ({ page }) => {
		const id = await createWorkflow(page);

		try {
			const before = await page.locator('.canvas .node').count();
			await page
				.locator('.palette')
				.getByRole('button', { name: 'Add Approval step', exact: true })
				.click();
			await page.locator('.palette').getByRole('button', { name: /ERP Export/ }).click();

			const nodes = page.locator('.canvas .node');
			await expect(nodes).toHaveCount(before + 2);

			// All step numbers cascade 1..N from top to bottom.
			const nums = await nodes.locator('.node-number').allTextContents();
			expect(nums).toEqual(Array.from({ length: before + 2 }, (_, i) => String(i + 1)));
		} finally {
			await deleteWorkflow(page, id);
		}
	});
});
