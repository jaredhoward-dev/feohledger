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
		}
		// interface Platform {}
	}
}

export {};
