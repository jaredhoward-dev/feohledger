<script lang="ts">
	/**
	 * Profile → Account → Leave this workspace (`POST /api/auth/memberships/leave`,
	 * #614 Phase 3, decisions §703).
	 *
	 * Once an account can belong to several workspaces its owner must be able to
	 * leave one without anyone else's help. The endpoint existed with no screen.
	 * What leaving means is said first: only this workspace's access ends; the
	 * account, its sign-in and its other workspaces are untouched; the work done
	 * here stays in this workspace's records.
	 *
	 * The endpoint's rules, mirrored where the page can know them:
	 * - the workspace's owner cannot leave (transfer ownership first) — the
	 *   page knows (`auth.user.is_owner`), so the owner gets that sentence and
	 *   no button;
	 * - the account's only workspace, the last active admin, a refused or
	 *   missing step-up, a trail that could not record it, the rate limit — the
	 *   page cannot know these in advance, so each comes back as a coded refusal
	 *   and `ui/AccountStepUpDialog` states it in the reader's language and stays
	 *   open (`api/codedRefusals.ts`, `api/authRefusals.ts`).
	 *
	 * Leaving takes the ACCOUNT step-up (password, plus the second factor when
	 * the account has one), because the session may have come from this
	 * workspace's identity provider and leaving is the account's act. On
	 * success the server has already ended this workspace's sessions, so the
	 * token is cleared and the browser goes to this host's sign-in page, which
	 * says what happened.
	 */
	import { api, clearToken } from '#lib/api.ts';
	import { LEFT_WORKSPACE_LOGIN_PATH } from '#lib/api/sessionRejection.ts';
	import AccountStepUpDialog from '#lib/components/ui/AccountStepUpDialog.svelte';
	import ProfileCard from '#lib/components/profile/ProfileCard.svelte';
	import { m } from '#lib/i18n/store.svelte.ts';
	import { auth, type StepUpProof } from '#lib/stores/auth.svelte.ts';

	let open = $state(false);

	const isOwner = $derived(auth.user?.is_owner === true);

	async function leave(proof: StepUpProof) {
		await api.post('/api/auth/memberships/leave', { step_up: proof });
		open = false;
		clearToken();
		window.location.assign(LEFT_WORKSPACE_LOGIN_PATH);
	}
</script>

<ProfileCard
	heading={m('profile.leave.heading')}
	headingId="leave-workspace-heading"
	hint={m('profile.leave.body')}
	testId="leave-workspace"
>
	{#if isOwner}
		<p class="hint" data-testid="leave-workspace-owner">{m('profile.leave.owner')}</p>
	{:else}
		<div class="actions">
			<button
				type="button"
				class="btn-danger"
				data-testid="leave-workspace-open"
				onclick={() => (open = true)}
			>
				{m('profile.leave.button')}
			</button>
		</div>
	{/if}
</ProfileCard>

<AccountStepUpDialog
	{open}
	operation="membership_leave"
	title={m('profile.leave.dialogTitle')}
	confirmLabel={m('profile.leave.confirm')}
	busyLabel={m('profile.leave.busy')}
	danger
	testId="leave-workspace-dialog"
	submit={leave}
	oncancel={() => (open = false)}
>
	<p class="modal-hint">{m('profile.leave.dialogBody')}</p>
</AccountStepUpDialog>

