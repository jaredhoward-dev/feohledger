/** Mirrors `backend/app/api/erp_data_deletion.py`. */
export interface ErpDataDeletion {
	/** Null for a company with data here and no deletion scheduled. */
	id: string | null;
	provider: string;
	/** The ERP's own company id; null once its data is gone. */
	company_id: string | null;
	status: 'scheduled' | 'completed' | 'unscheduled';
	disconnected_at: string | null;
	/** Null while this server deletes nothing automatically. */
	due_at: string | null;
	last_run_failed: boolean;
	/** Records something unfinished still needs. */
	held_count: number;
	/** Records from before their origin was recorded. */
	unknown_count: number;
	completed_at: string | null;
}

export interface ErpDataDeletions {
	automatic: boolean;
	items: ErpDataDeletion[];
}
