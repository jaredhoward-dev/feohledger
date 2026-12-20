/** The audited override of open records (decisions §859, §864): an admin
 *  proceeds with an erasure or a delete the records refused, with a reason
 *  and a second factor. These rules mirror the server's, so the confirm
 *  button is ready exactly when the server would take the reason. */

/** `ErasureOverrideRequest` / `UserDeleteOverrideRequest`: at least 10
 *  characters, judged trimmed. */
export const OVERRIDE_REASON_MIN = 10;

export function overrideReasonReady(reason: string): boolean {
	return reason.trim().length >= OVERRIDE_REASON_MIN;
}

/** Whether "Remove anyway" is offered for someone a delete left behind: only
 *  an admin may override (the route's gate), only open records can be
 *  overridden (`holds` is the refusal's `{kind: count}`), and never the
 *  workspace's owner, whom no delete removes. */
export function canOverrideDelete(opts: {
	isAdmin: boolean;
	isOwner: boolean;
	holds: unknown;
}): boolean {
	if (!opts.isAdmin || opts.isOwner) return false;
	const holds = opts.holds;
	if (!holds || typeof holds !== 'object') return false;
	return Object.values(holds as Record<string, unknown>).some(
		(n) => typeof n === 'number' && n > 0
	);
}
