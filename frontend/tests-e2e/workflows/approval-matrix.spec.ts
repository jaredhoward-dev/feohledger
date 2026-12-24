import {
	API_BASE,
	authedTenantHeaders,
	deleteWorkflowsWhere,
	expect,
	test
} from '../fixtures/helpers';

/**
 * Every workflow definition this spec creates is named `${MARKER}…`.
 *
 * The id-based delete below is the polite path (it goes through the API and
 * leaves an audit row), but it only fires when `workflowId` holds the id of
 * the row the LAST `beforeEach` made: a `beforeEach` that throws after its
 * POST landed leaves the new row unreferenced, and the stale `workflowId`
 * then deletes nothing that still exists. Sweeping by name needs no id.
 *
 * `deleteWorkflowsWhere` owns the walk below the definition — its three
 * non-cascading children — and the `is_default = false` seatbelt that keeps a
 * marker typo away from the seeded default.
 */
const MARKER = 'e2e-matrix-';

async function apiHeaders(page: import('@playwright/test').Page) {
	return {
		...(await authedTenantHeaders(page)),
		'Content-Type': 'application/json'
	};
}

interface ApprovalLevelConfig {
	min_amount: number | null;
	max_amount: number | null;
	approver_ids: string[];
	required_approvals: number;
	name: string;
	routing_rules: Array<{ field: string; operator: string; value: string | string[] }>;
	parallel_mode: 'any' | 'all';
	escalation_hours: number | null;
	escalation_to_user_ids: string[];
}

interface WorkflowResponse {
	id: string;
	steps_config: {
		steps: Array<{
			number: number;
			type: string;
			name: string;
			enabled: boolean;
			config: Record<string, unknown> & { approval_chain?: ApprovalLevelConfig[] };
		}>;
	};
}

async function createWorkflow(page: import('@playwright/test').Page, name: string): Promise<string> {
	const headers = await apiHeaders(page);
	const resp = await page.request.post(`${API_BASE}/api/workflows`, {
		headers,
		data: {
			name,
			steps: [
				{
					number: 1,
					type: 'approval',
					name: 'Approval',
					enabled: true,
					config: {
						required: true,
						approver_strategy: 'manual',
						approver_ids: [],
						approval_chain: [],
						require_segregation: true
					}
				}
			]
		}
	});
	expect(resp.status()).toBe(201);
	return ((await resp.json()) as { id: string }).id;
}

async function deleteWorkflow(page: import('@playwright/test').Page, id: string) {
	const headers = await apiHeaders(page);
	return page.request.delete(`${API_BASE}/api/workflows/${id}`, { headers });
}

async function getWorkflow(page: import('@playwright/test').Page, id: string): Promise<WorkflowResponse> {
	const headers = await apiHeaders(page);
	const resp = await page.request.get(`${API_BASE}/api/workflows/${id}`, { headers });
	return (await resp.json()) as WorkflowResponse;
}

async function patchWorkflow(
	page: import('@playwright/test').Page,
	id: string,
	body: unknown
) {
	const headers = await apiHeaders(page);
	return page.request.patch(`${API_BASE}/api/workflows/${id}`, { headers, data: body });
}

/**
 * Approval matrix UI — round-trips the new ApprovalLevelConfig fields
 * (routing_rules, parallel_mode, escalation_hours, escalation_to_user_ids)
 * through the same PATCH /api/workflows/{id} the editor uses, then
 * asserts the page renders the chain editor when strategy=chain.
 *
 * The pure-Python edges of the routing/escalation engine are covered in
 * backend/tests/test_approval_routing.py. This spec only proves the
 * persistence + UI surface.
 */

test.describe('/workflows/[id] — approval matrix editor', () => {
	let workflowId: string;

	test.beforeEach(async ({ page }) => {
		workflowId = await createWorkflow(page, `${MARKER}${Date.now()}`);
	});

	test.afterEach(async ({ page }) => {
		if (workflowId) await deleteWorkflow(page, workflowId);
		// Backstop for anything the id-based delete could not reach.
		deleteWorkflowsWhere(MARKER);
	});

	test('routing_rules + parallel_mode + escalation round-trip through PATCH', async ({
		page
	}) => {
		const wf = await getWorkflow(page, workflowId);
		const steps = structuredClone(wf.steps_config.steps);
		const approvalIdx = steps.findIndex((s) => s.type === 'approval');
		expect(approvalIdx).toBeGreaterThanOrEqual(0);

		const chain: ApprovalLevelConfig[] = [
			{
				name: 'IT < $5k',
				min_amount: null,
				max_amount: 5000,
				approver_ids: [],
				required_approvals: 1,
				parallel_mode: 'any',
				routing_rules: [
					{ field: 'department', operator: 'eq', value: 'IT' }
				],
				escalation_hours: 4,
				escalation_to_user_ids: []
			},
			{
				name: 'CFO + Finance Director',
				min_amount: 5000,
				max_amount: null,
				approver_ids: [],
				required_approvals: 2,
				parallel_mode: 'all',
				routing_rules: [
					{ field: 'gl_account', operator: 'in', value: ['6000', '6100'] }
				],
				escalation_hours: null,
				escalation_to_user_ids: []
			}
		];

		steps[approvalIdx].config = {
			...steps[approvalIdx].config,
			approver_strategy: 'chain',
			approval_chain: chain
		};

		const resp = await patchWorkflow(page, workflowId, { steps });
		expect(resp.status()).toBe(200);

		const after = await getWorkflow(page, workflowId);
		const savedChain = after.steps_config.steps[approvalIdx].config.approval_chain;
		expect(savedChain).toBeDefined();
		expect(savedChain).toHaveLength(2);
		expect(savedChain![0].routing_rules[0]).toEqual({
			field: 'department',
			operator: 'eq',
			value: 'IT'
		});
		expect(savedChain![0].parallel_mode).toBe('any');
		expect(savedChain![0].escalation_hours).toBe(4);
		expect(savedChain![1].parallel_mode).toBe('all');
		expect(savedChain![1].routing_rules[0].value).toEqual(['6000', '6100']);
	});

	test('matrix editor renders when strategy is set to chain', async ({ page }) => {
		await page.goto(`/workflows/${workflowId}`);

		// Wait for the workflow detail panel to settle.
		await expect(page.locator('select#approver-strategy')).toBeVisible();
		await page.locator('select#approver-strategy').selectOption('chain');

		// "Approval matrix" label and the empty-state add-level button render.
		await expect(page.getByText('Approval matrix', { exact: false })).toBeVisible();
		await expect(page.getByRole('button', { name: /add approval level/i })).toBeVisible();

		// Add a level — a level card with a name input must appear.
		await page.getByRole('button', { name: /add approval level/i }).click();
		const levelInput = page.locator('.level-name').first();
		await expect(levelInput).toBeVisible();
		await expect(levelInput).toHaveValue(/Level\s*1/);
	});

	test('a level that needs more approvals than it has approvers is stopped before saving', async ({
		page
	}) => {
		await page.goto(`/workflows/${workflowId}`);
		await expect(page.locator('select#approver-strategy')).toBeVisible();
		await page.locator('select#approver-strategy').selectOption('chain');
		await page.getByRole('button', { name: /add approval level/i }).click();

		const card = page.locator('[data-level-index="0"]');
		await card.locator('.chip').first().click();
		await card.getByLabel('Required approvals').fill('2');
		await expect(card.getByTestId('approvers-short')).toContainText('2 approvals');

		// Nothing is sent: the level is still as it was stored.
		await page.getByRole('button', { name: 'Save', exact: true }).click();
		await expect(page.getByText(/approval level 1 asks for 2 approvals/i)).toBeVisible();
		const chainOf = async () =>
			(await getWorkflow(page, workflowId)).steps_config.steps[0].config.approval_chain;
		expect(await chainOf()).toEqual([]);

		await card.getByLabel('Required approvals').fill('1');
		await expect(card.getByTestId('approvers-short')).toHaveCount(0);
		await page.getByRole('button', { name: 'Save', exact: true }).click();
		await expect.poll(chainOf).toHaveLength(1);
	});

	test('levels that only some invoices would get stuck on are saved with a warning', async ({
		page
	}) => {
		await page.goto(`/workflows/${workflowId}`);
		await expect(page.locator('select#approver-strategy')).toBeVisible();
		await page.locator('select#approver-strategy').selectOption('chain');
		for (const index of [0, 1]) {
			await page.getByRole('button', { name: /add approval level/i }).click();
			await page.locator(`[data-level-index="${index}"] .chip`).first().click();
		}
		await page.locator('#matrix-min-1').fill('1000');
		await expect(page.getByTestId('workflow-approval-warning')).toHaveCount(0);

		await page.getByRole('button', { name: 'Save', exact: true }).click();
		const warning = page.getByTestId('workflow-approval-warning');
		await expect(warning).toContainText('approval levels 1 and 2');
		await page.reload();
		await expect(warning).toBeVisible();
	});

	test('a save answered after another workflow was opened does not replace it', async ({
		page
	}) => {
		const firstName = `${MARKER}first-${Date.now()}`;
		const firstId = await createWorkflow(page, firstName);
		const rowOf = (id: string) => page.locator(`a[href="/workflows/${id}"]`);

		// History: first → list → second, so that going back two opens the first
		// in the same page component.
		await page.goto(`/workflows/${firstId}`);
		await expect(page.locator('select#approver-strategy')).toBeVisible();
		await page.locator('a[href="/workflows"]').first().click();
		await rowOf(workflowId).first().click();
		await expect(page).toHaveURL(new RegExp(workflowId));
		const description = page.getByLabel('Workflow description');
		await description.fill('for the second');

		let answer = () => {};
		const held = new Promise<void>((resolve) => (answer = resolve));
		await page.route(`**/api/workflows/${workflowId}`, async (route) => {
			if (route.request().method() !== 'PATCH') return route.fallback();
			const response = await route.fetch();
			await held;
			await route.fulfill({ response });
		});
		const sent = page.waitForRequest((r) => r.method() === 'PATCH');
		await page.getByRole('button', { name: 'Save', exact: true }).click();
		await sent;
		await page.evaluate(() => history.go(-2));
		await expect(page.getByText(firstName).first()).toBeVisible();

		const answered = page.waitForResponse((r) => r.request().method() === 'PATCH');
		answer();
		await answered;
		await expect(page.getByText('Workflow saved')).toBeVisible();

		// The next save goes to the workflow on the screen, and the other keeps
		// what was saved to it.
		await description.fill('for the first');
		const next = page.waitForRequest((r) => r.method() === 'PATCH');
		await page.getByRole('button', { name: 'Save', exact: true }).click();
		expect((await next).url()).toContain(firstId);
		const descriptionOf = async (id: string) =>
			((await getWorkflow(page, id)) as unknown as { description: string }).description;
		await expect.poll(() => descriptionOf(firstId)).toBe('for the first');
		expect(await descriptionOf(workflowId)).toBe('for the second');
	});
});
