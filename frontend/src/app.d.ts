/// <reference types="unplugin-icons/types/svelte" />

// See https://kit.svelte.dev/docs/types#app
// for information about these interfaces
declare global {
	namespace App {
		// interface Error {}
		// interface Locals {}
		// interface PageData {}
		interface PageState {
			/** The invoice whose dialog pushed this history entry on
			 *  `/invoices`, so Back off it closes the dialog
			 *  (`routes/invoices/+page.svelte`). */
			invoiceDialog?: string;
			/** The token of `/invitations/accept` and `/signup/continue`, moved
			 *  off the address bar into this tab's history entry so a reload
			 *  still has it (#614 Phase 3). */
			invitationToken?: string;
			signupToken?: string;
			/** The token of `/profile/confirm-email`, for the same reason. */
			emailChangeToken?: string;
		}
		// interface Platform {}
	}
}

export {};
