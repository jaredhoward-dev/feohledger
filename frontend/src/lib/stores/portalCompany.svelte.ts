import { portalApi } from '#lib/portalApi.ts';
import { m } from '#lib/i18n/store.svelte.ts';

export interface PortalPendingChange {
	id: string;
	change_type: string;
	status: string;
	created_at: string;
}

export interface PortalCompanyInfo {
	name: string;
	email: string | null;
	phone: string | null;
	address: string | null;
	tax_id_last4: string | null;
	has_bank_details: boolean;
	/** The newest pending bank-details or tax-ID change (the page banner). */
	pending_change: PortalPendingChange | null;
	/** A contact-email change is waiting for the customer's approval; `email`
	 *  stays the address in force until then. */
	pending_email_change: boolean;
	/** True only on the save that staged an email change. */
	email_change_submitted?: boolean;
}

export interface PortalChangeRequest {
	id: string;
	change_type: string;
	status: string; // 'pending' | 'approved' | 'rejected'
	created_at: string;
	/** Once reviewed: when, and the message the reviewer wrote for the supplier
	 *  (never the internal review note, which the portal API does not return). */
	reviewed_at?: string | null;
	supplier_message?: string | null;
}

export interface PortalTaxForm {
	on_file: boolean;
	form_type: string | null; // 'w9' | 'w8' | null
	received_date: string | null;
	suggested_form_type: string;
}

function createPortalCompany() {
	let info = $state<PortalCompanyInfo | null>(null);
	let changeRequests = $state<PortalChangeRequest[]>([]);
	let taxForm = $state<PortalTaxForm | null>(null);
	let loading = $state(false);
	let error = $state('');

	async function fetchCompany() {
		loading = true;
		error = '';
		try {
			info = await portalApi.get<PortalCompanyInfo>('/api/portal/company');
		} catch (err) {
			error = err instanceof Error ? err.message : m('portal.company.loadFailed');
		} finally {
			loading = false;
		}
	}

	async function updateContact(patch: {
		email?: string;
		phone?: string;
		address?: string;
	}): Promise<PortalCompanyInfo> {
		const saved = await portalApi.patch<PortalCompanyInfo>('/api/portal/company', patch);
		info = saved;
		return saved;
	}

	async function requestBankChange(bank_details: Record<string, unknown>) {
		await portalApi.post('/api/portal/company/bank-change', { bank_details });
		// Re-read so the "pending AP approval" banner shows immediately.
		await Promise.all([fetchCompany(), fetchChangeRequests().catch(() => {})]);
	}

	/** True when a change was staged; false for the 204 the backend answers
	 *  when the ID typed is the masked one already on file (nothing to change). */
	async function requestTaxIdChange(tax_id: string): Promise<boolean> {
		const staged = await portalApi.post<PortalChangeRequest | undefined>(
			'/api/portal/company/tax-id-change',
			{ tax_id }
		);
		await Promise.all([fetchCompany(), fetchChangeRequests().catch(() => {})]);
		return !!staged;
	}

	async function fetchChangeRequests() {
		changeRequests = await portalApi.get<PortalChangeRequest[]>(
			'/api/portal/company/change-requests'
		);
	}

	/** The newest bank-details or tax-ID request, whatever its status: the
	 *  Company page states its outcome and the reviewer's note. The list is
	 *  newest first. */
	function latestChange(changeType: string): PortalChangeRequest | null {
		return changeRequests.find((r) => r.change_type === changeType) ?? null;
	}

	async function fetchTaxForm() {
		taxForm = await portalApi.get<PortalTaxForm>('/api/portal/company/tax-form');
	}

	async function uploadTaxForm(file: File, formType: string) {
		// `upload` sends multipart with the file under `file`; the form type
		// rides as an extra multipart field, matching the backend's Form(...).
		taxForm = await portalApi.upload<PortalTaxForm>('/api/portal/company/tax-form', file, {
			form_type: formType,
		});
	}

	function downloadTaxForm(): Promise<Blob> {
		return portalApi.download('/api/portal/company/tax-form/file');
	}

	return {
		get info() {
			return info;
		},
		get changeRequests() {
			return changeRequests;
		},
		get taxForm() {
			return taxForm;
		},
		get loading() {
			return loading;
		},
		get error() {
			return error;
		},
		fetchCompany,
		updateContact,
		requestBankChange,
		requestTaxIdChange,
		fetchChangeRequests,
		latestChange,
		fetchTaxForm,
		uploadTaxForm,
		downloadTaxForm,
	};
}

export const portalCompany = createPortalCompany();
