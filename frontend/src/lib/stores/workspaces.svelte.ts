import { api, getToken } from '#lib/api.ts';
import { isPlatformWorkspaceHost } from '#lib/tenant.ts';
import { sessionHandleOf } from '#lib/utils/sessionClock.ts';
import { parseMemberships, type WorkspaceMembership } from '#lib/utils/workspaces.ts';

/**
 * The signed-in account's workspaces (`GET /api/auth/memberships`, #614
 * Phase 4, decisions §NEW-A-1), for the sidebar's workspace switcher and the
 * profile page's "Your workspaces" card.
 *
 * Read ONCE per sign-in and kept in memory — never per page, never per
 * navigation (decisions §714 turned down a membership query on every page
 * load; §NEW-D-1). "Per sign-in" is exact: the list is remembered against the
 * session it was read with (`sessionHandleOf`: the account and the session
 * handle, which a renewed token keeps), so the session keeper's renewals do
 * not read it again, while a different session in this tab (signing out and
 * in again, as someone else or by another method) does, and a list one
 * session was told is never shown to another. That matters here more than for
 * most caches: a session the account established with its own password or
 * passkey is told every workspace, and one a workspace's identity provider
 * established is told only its own.
 *
 * Nothing is written to browser storage: the names of a person's other
 * workspaces (an accounting firm's client list) stay out of `localStorage`
 * and `sessionStorage`, so a reload reads the list again.
 *
 * A failed read is not an empty list. `status` says which, so the switcher
 * stays out of the way and the profile card offers Retry instead of claiming
 * the account has one workspace.
 */
export type WorkspacesStatus = 'idle' | 'loading' | 'ready' | 'error';

class WorkspacesStore {
	#list = $state.raw<WorkspaceMembership[]>([]);
	#status = $state<WorkspacesStatus>('idle');
	/** The session the list (or the request in flight) belongs to. */
	#session: string | null = null;
	#inflight: Promise<void> | null = null;

	get status(): WorkspacesStatus {
		return this.#status;
	}

	/** Every workspace the session was told about, the current one first. */
	get all(): WorkspaceMembership[] {
		return this.#list;
	}

	get current(): WorkspaceMembership | null {
		return this.#list.find((w) => w.current) ?? null;
	}

	/** The workspaces other than the one this session is signed in to. */
	get others(): WorkspaceMembership[] {
		return this.#list.filter((w) => !w.current);
	}

	/** Whether there is anywhere to switch to. False while unknown. */
	get several(): boolean {
		return this.#status === 'ready' && this.#list.length > 1;
	}

	/**
	 * Read the list unless this session's has already been asked for. Never
	 * throws: the outcome is `status`. Safe to call from any number of
	 * components; they share one request. A read that failed is NOT repeated
	 * here (a caller inside an effect would loop on it): `reload()` is the
	 * Retry.
	 */
	ensureLoaded(): Promise<void> {
		const token = getToken();
		if (!token) {
			this.reset();
			return Promise.resolve();
		}
		const session = sessionHandleOf(token);
		if (session === this.#session) return this.#inflight ?? Promise.resolve();
		return this.#load(session);
	}

	/** Read again, whatever is held (the profile card's Retry). */
	reload(): Promise<void> {
		const token = getToken();
		if (!token) {
			this.reset();
			return Promise.resolve();
		}
		return this.#load(sessionHandleOf(token));
	}

	/** Forget everything (a signed-out page). */
	reset(): void {
		this.#session = null;
		this.#inflight = null;
		this.#list = [];
		this.#status = 'idle';
	}

	#load(session: string): Promise<void> {
		if (session !== this.#session) this.#list = [];
		this.#session = session;
		this.#status = 'loading';
		const request: Promise<void> = api
			.get<unknown>('/api/auth/memberships')
			.then(
				(raw) => {
					// A newer session's request has replaced this one: its
					// answer, not this, is the one to keep.
					if (this.#inflight !== request) return;
					this.#list = parseMemberships(raw, isPlatformWorkspaceHost);
					this.#status = 'ready';
				},
				() => {
					if (this.#inflight !== request) return;
					this.#list = [];
					this.#status = 'error';
				}
			)
			.finally(() => {
				if (this.#inflight === request) this.#inflight = null;
			});
		this.#inflight = request;
		return request;
	}
}

export const workspaces = new WorkspacesStore();
