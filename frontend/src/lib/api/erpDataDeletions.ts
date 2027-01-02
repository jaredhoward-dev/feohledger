/**
 * What is still held from a disconnected QuickBooks company, and deleting it
 * now (admin only) — `backend/app/api/erp_data_deletion.py`, decisions §1040.
 * The run needs a second factor: wrap it in `withSensitiveStepUp`.
 */
import { api } from '#lib/api.ts';
import type { StepUpProof } from '#lib/stores/auth.svelte.ts';
import type { ErpDataDeletion, ErpDataDeletions } from '#lib/types/erpDataDeletion.ts';

const BASE = '/api/organization/erp/data-deletions';

export const getErpDataDeletions = () => api.get<ErpDataDeletions>(BASE);

/** An item with no `id` has no clock: it is named by its company instead. */
export const runErpDataDeletion = (item: ErpDataDeletion, stepUp?: StepUpProof) =>
	api.post<ErpDataDeletion>(`${BASE}/run`, {
		...(item.id ? { id: item.id } : { company_id: item.company_id }),
		// A finished one is run again only for the records it left undecided.
		include_unknown_origin: item.status === 'completed',
		...(stepUp ? { step_up: stepUp } : {})
	});
