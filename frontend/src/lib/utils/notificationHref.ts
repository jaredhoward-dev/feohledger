import type { Notification } from '#lib/types/notification.ts';

/**
 * Where a notification opens — the one mapping the sidebar bell and
 * `/notifications` share, so the two surfaces cannot disagree about which rows
 * are links.
 *
 * Keyed by the row's `entity_type`, the vocabulary the backend writes through
 * `services/notification_dispatch.notify_event(entity_type=…)`.
 * `notificationHref.test.ts` scans every `notify_event` call under
 * `backend/app/services/` and fails if one names an entity type missing here,
 * so a new kind of notification is a deliberate decision about its
 * destination rather than a row that quietly marks itself read and goes
 * nowhere (which is how every non-invoice notification behaved before).
 *
 * The phone's half is `NotificationLink.destination`
 * (`mobile/lib/models/notification.dart`); its
 * `notification_routes_parity_test.dart` parses this map and fails until a
 * new type, event or page here is decided there too (decisions §1001).
 *
 * A resolver returns `null` when the row has nowhere to go (a record-scoped
 * type whose `entity_id` is missing). The surfaces render such a row as plain
 * text, never as a control that looks clickable.
 */
type Resolver = (n: Pick<Notification, 'event_type' | 'entity_id'>) => string | null;

const withId = (path: string): Resolver => (n) =>
	n.entity_id ? `${path}?id=${encodeURIComponent(n.entity_id)}` : null;

export const NOTIFICATION_ROUTES: Record<string, Resolver> = {
	// The four invoice_* events and chat_message — `/invoices?id=` opens the
	// invoice's detail drawer.
	invoice: withId('/invoices'),
	// contract_renewal_due — `/contracts?id=` opens the contract's detail modal.
	contract: withId('/contracts'),
	// cash_shortfall_projected — about the org's whole projected position
	// (entity_id is always NULL), so it opens the forecast itself.
	cash_position: () => '/cash-flow',
	// ai_invoice_usage — the plan's AI allowance / spending cap, shown on the
	// billing page's usage meters.
	billing: () => '/billing',
	// erp_bill_flagged — a duplicate / fraud flag on an invoice already in the
	// ERP; `/exceptions?id=` opens the flag, which offers the ERP void (§539).
	exception: withId('/exceptions'),
	// payment_run_awaiting_cfo / payment_run_cfo_approved — the run itself:
	// `?run=` opens its dialog (approve / execute) over the Runs tab. The
	// backend's email link is the same address (`tenant_urls.payment_run_url`).
	payment_run: (n) =>
		n.entity_id
			? `/payments?tab=runs&run=${encodeURIComponent(n.entity_id)}`
			: '/payments?tab=runs',
	// erasure_deferred — a person's own erasure waits on open records here
	// (decisions §866); the Privacy page lists the deferral with what holds
	// it and the override (§859).
	// erasure_extension_undelivered — the email about an extension did not get
	// through (§887); the same row says to tell the person, with the reason.
	privacy_request: () => '/admin/privacy',
	// approvals_handed_over — a member's place in workflows went to the owner
	// (decisions §868), maybe as a level's only approver (§957); Workflows is
	// where an admin adds another.
	workflow_definition: () => '/workflows',
	// erp_connection_expiring / erp_call_quota — both about the org's ERP
	// connection, which lives in the ERP section of the settings screen.
	// partner_linked — a partner now manages this workspace (decisions §679);
	// Join a partner shows which one. Any other event filed under this generic
	// type has no known home yet.
	organization: (n) =>
		n.event_type === 'erp_connection_expiring' || n.event_type === 'erp_call_quota'
			? '/organization?section=erp'
			: n.event_type === 'partner_linked'
				? '/organization?section=partner-link'
				: null
};

/** The in-app route a notification opens, or `null` when it navigates nowhere. */
export function notificationHref(
	n: Pick<Notification, 'entity_type' | 'event_type' | 'entity_id'>
): string | null {
	const resolve = Object.hasOwn(NOTIFICATION_ROUTES, n.entity_type)
		? NOTIFICATION_ROUTES[n.entity_type]
		: undefined;
	return resolve ? resolve(n) : null;
}
