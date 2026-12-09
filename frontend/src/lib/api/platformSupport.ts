// Platform support's own screen (decisions §709): ownership disputes the
// workspaces' admins put to support, decided in the app, never by a script.
// Every route is for an admin of the platform-support workspace
// (`/api/auth/me` `is_platform_support`); `403 platform_support_only`
// otherwise. Backend: `backend/app/api/platform_support.py`.
import { api } from '#lib/api.ts';
import type { StepUpProof } from '#lib/stores/auth.svelte.ts';
import type {
	OwnershipDisputeDocument,
	OwnershipDisputeStatus
} from '#lib/api/workspaceOwner.ts';

export interface SupportDispute {
	id: string;
	organization_name: string;
	organization_slug: string;
	requester_name: string;
	requester_email: string;
	owner_name: string | null;
	owner_email: string | null;
	statement: string;
	status: OwnershipDisputeStatus;
	filed_at: string;
	respond_by: string;
	decided_at: string | null;
	decision_note: string | null;
	documents: OwnershipDisputeDocument[];
}

const URL = '/api/platform-support/ownership-disputes';

export function listSupportDisputes(
	status: OwnershipDisputeStatus | null
): Promise<{ items: SupportDispute[] }> {
	return api.get<{ items: SupportDispute[] }>(status ? `${URL}?status=${status}` : URL);
}

/** Grant (the requester becomes the owner) or deny, with the reason both
 *  sides are told; support's account step-up. */
export function decideSupportDispute(
	id: string,
	decision: 'grant' | 'deny',
	note: string,
	stepUp: StepUpProof
): Promise<SupportDispute> {
	return api.post<SupportDispute>(`${URL}/${id}/decide`, { decision, note, step_up: stepUp });
}

/** One attached document, fetched with the session's token. */
export function downloadSupportDocument(disputeId: string, documentId: string): Promise<Blob> {
	return api.downloadBlob(`${URL}/${disputeId}/documents/${documentId}`);
}
