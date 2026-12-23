/**
 * The coded-refusal `code`s a page BRANCHES on, apart from the registry that
 * states them (`api/codedRefusals.ts`, which re-exports them).
 *
 * Their own module so a page can key on `ApiError.code` without statically
 * importing the registry: the registry is a lazy chunk the app shell loads
 * at startup (`api/refusalRegistry.svelte.ts`), and a route that imported it
 * for a string constant would carry all of it again.
 */

/** `PATCH /api/invoices/{id}`'s optimistic-concurrency 409
 *  (`backend/app/api/invoice_version.py::INVOICE_STALE_EDIT`). */
export const INVOICE_STALE_EDIT = 'invoice_stale_edit';

/** A save of a credential block whose stored sealed value can no longer be
 *  opened — a 503 whose `params.block` names the block
 *  (`backend/app/api/refusals.py::CREDENTIAL_BLOCK_UNOPENABLE`). The
 *  organization page branches on it to offer clearing the block
 *  (`components/organization/CredentialResetPrompt.svelte`, decisions §464). */
export const CREDENTIAL_BLOCK_UNOPENABLE = 'credential_block_unopenable';

/** Approval's version check: the invoice changed after the approver loaded it
 *  (`backend/app/api/invoice_version.py::INVOICE_STALE_APPROVAL`). The invoice
 *  modal branches on it to drop the stale copy and reopen the current one. */
export const INVOICE_STALE_APPROVAL = 'invoice_stale_approval';

/** An entry-only caller (an `ap_clerk` with no manage role) past the entry
 *  window (`backend/app/api/invoice_entry.py::INVOICE_ENTRY_WINDOW_CLOSED`).
 *  The invoice modal branches on it to say why its form is read-only. */
export const INVOICE_ENTRY_WINDOW_CLOSED = 'invoice_entry_window_closed';

/** `POST /api/signup/complete` for an address that already has an account
 *  (`backend/app/api/signup.py::SIGNUP_EMAIL_HAS_WORKSPACE`). `/verify`
 *  branches on it to link the existing workspace's sign-in page. */
export const SIGNUP_EMAIL_HAS_WORKSPACE = 'signup_email_has_workspace';

/** `POST /api/invoices/{id}/complete` refused for blank required fields
 *  (`backend/app/api/workflow.py::INVOICE_REQUIRED_FIELDS_MISSING`). */
export const INVOICE_REQUIRED_FIELDS_MISSING = 'invoice_required_fields_missing';

/**
 * A workspace name the backend's rule refused (`services/workspace_names.py`,
 * decisions §809): signup, the organization settings page and partner
 * provisioning each put it on their name field.
 */
export const WORKSPACE_NAME_INVALID = 'workspace_name_invalid';

/**
 * A company-profile field the backend's rule refused (`api/organization.py::
 * COMPANY_FIELD_INVALID`, decisions §817): `params.field` is the
 * `settings.company` key, so the company panel puts it under that field.
 */
export const COMPANY_FIELD_INVALID = 'organization_company_field_invalid';

/** A recorded US-dollar figure far from what the payment comes to at a known
 *  rate (`services/payment_usd_figure.py::USD_FIGURE_IMPLAUSIBLE`, decisions
 *  §908). `UsdFigureModal` branches on it to let the person confirm the figure. */
export const USD_FIGURE_IMPLAUSIBLE = 'payment_usd_figure_implausible';
