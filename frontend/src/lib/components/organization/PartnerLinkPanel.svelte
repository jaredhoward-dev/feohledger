<script lang="ts">
	/**
	 * Organization → Join a partner (`docs/decisions.md` §14, §574).
	 *
	 * Mints a single-use, short-lived link code FOR this workspace through
	 * `POST /api/organization/partner-link-code`. Handing the code to a partner
	 * (reseller) is how this workspace consents to being attached as one of
	 * its child tenants; the partner redeems it on their Partner Admin page.
	 *
	 * Consenting to BE adopted is not a partner act, so this lives here and is
	 * open to any admin — the Partner Admin page itself now needs the
	 * partner capability (Partner access, §679). The mint is audited server-side
	 * (`partner.link_code_issued`). The code is shown once, in the shared
	 * `ui/SecretReveal` dialog (focus moves into it, the copy is acknowledged,
	 * focus returns to Generate on close), and kept only while that dialog is
	 * open; it is never stored or put in a URL. Losing it costs a new mint.
	 *
	 * A refused mint (the platform has no signing key: 503
	 * `partner_linking_disabled`) is stated in the reader's language from its
	 * code, in place beside the button; anything uncoded reads the generic
	 * failure, never the server's raw English.
	 *
	 * The code consents to ONE partner (decisions §679): the admin enters that
	 * partner's workspace address, the code names it, and no other partner can
	 * redeem it. An address that is not a partner workspace is refused, coded
	 * `partner_link_unknown_partner`, and stated under the field.
	 *
	 * "Managed by <partner>" (`GET /api/organization/partner`, any signed-in
	 * user) says which partner, if any, manages this workspace now, so a link
	 * nobody expected is visible where consent is given. It is supplementary:
	 * if it cannot be read the line is simply absent.
	 *
	 * Minting is admin-only end to end: `readOnly` renders the notice and makes
	 * no mint call.
	 */
	import { onMount } from 'svelte';
	import SecretReveal from '#lib/components/ui/SecretReveal.svelte';
	import { getManagingPartner, mintLinkCode } from '#lib/api/partner.ts';
	import { ApiError } from '#lib/api.ts';
	import { localizeApiDetail } from '#lib/api/refusalRegistry.svelte.ts';
	import { m } from '#lib/i18n/store.svelte.ts';

	let {
		readOnly
	}: {
		/** The caller is not an admin: render the notice, call nothing. */
		readOnly: boolean;
	} = $props();

	let minted = $state<{ code: string; expiresInMinutes: number } | null>(null);
	let partnerSlug = $state('');
	let managedBy = $state<string | null>(null);
	let slugInput = $state<HTMLInputElement | null>(null);
	let minting = $state(false);
	let failure = $state<string | null>(null);
	// Whether `failure` is about the address field (empty, or not a partner)
	// rather than the platform (linking off) or the network: only then is the
	// field marked invalid.
	let failureIsField = $state(false);

	onMount(async () => {
		try {
			managedBy = (await getManagingPartner()).managed_by;
		} catch {
			managedBy = null;
		}
	});

	async function mintCode() {
		// `aria-disabled`, not `disabled`, while minting: a disabled button
		// throws focus to <body>, and the dialog would then hand it back there
		// on close instead of to this button (WCAG 2.4.3).
		if (minting) return;
		failure = null;
		failureIsField = false;
		const slug = partnerSlug.trim().toLowerCase();
		if (!slug) {
			failure = m('org.partnerLink.partnerRequired');
			failureIsField = true;
			slugInput?.focus();
			return;
		}
		minting = true;
		try {
			const res = await mintLinkCode(slug);
			minted = { code: res.link_code, expiresInMinutes: res.expires_in_minutes };
		} catch (e) {
			failure =
				(e instanceof ApiError ? localizeApiDetail(e.detail, m) : null) ??
				m('org.partnerLink.mintFailed');
			failureIsField = e instanceof ApiError && e.code === 'partner_link_unknown_partner';
			if (failureIsField) slugInput?.focus();
		} finally {
			minting = false;
		}
	}
</script>

<section class="card" aria-labelledby="partner-link-title" data-testid="link-code-panel">
	<h2 id="partner-link-title">{m('org.partnerLink.heading')}</h2>
	<p class="card-hint">{m('org.partnerLink.hint')}</p>
	{#if managedBy}
		<p class="managed-by" data-testid="partner-link-managed-by">
			{m('org.partnerLink.managedBy', { partner: managedBy })}
		</p>
	{/if}

	{#if readOnly}
		<p class="card-hint" data-testid="partner-link-admin-only">
			{m('org.readOnly.sectionAdminOnly')}
		</p>
	{:else}
		<form
			class="link-code-form"
			onsubmit={(e) => {
				e.preventDefault();
				void mintCode();
			}}
		>
			<label for="partner-link-slug">{m('org.partnerLink.partnerLabel')}</label>
			<input
				id="partner-link-slug"
				type="text"
				autocomplete="off"
				autocapitalize="off"
				spellcheck="false"
				maxlength="100"
				data-testid="partner-link-slug"
				bind:this={slugInput}
				bind:value={partnerSlug}
				oninput={() => (failure = null)}
				aria-invalid={failure && failureIsField ? 'true' : undefined}
				aria-describedby={failure && failureIsField
					? 'partner-link-slug-hint partner-link-failure'
					: 'partner-link-slug-hint'}
			/>
			<p id="partner-link-slug-hint" class="field-hint">{m('org.partnerLink.partnerHint')}</p>
			{#if failure}
				<p class="mint-failure" id="partner-link-failure" role="alert" data-testid="partner-link-failure">
					{failure}
				</p>
			{/if}
			<div class="link-code-actions">
				<button
					type="submit"
					class="btn-cancel"
					aria-disabled={minting}
					aria-describedby={failure && !failureIsField ? 'partner-link-failure' : undefined}
				>
					{minting ? m('org.partnerLink.generating') : m('org.partnerLink.generate')}
				</button>
			</div>
		</form>
	{/if}
</section>

{#snippet expiryNote()}
	{#if minted}
		<p class="expiry">{m('org.partnerLink.expiresIn', { minutes: minted.expiresInMinutes })}</p>
	{/if}
{/snippet}

<SecretReveal
	open={minted !== null}
	ariaLabel={m('org.partnerLink.reveal.aria')}
	heading={m('org.partnerLink.reveal.heading')}
	warningStrong={m('org.partnerLink.reveal.warningStrong')}
	warning={m('org.partnerLink.reveal.warning')}
	secret={minted?.code ?? ''}
	testId="minted-link-code"
	copyLabel={m('org.partnerLink.copy')}
	copiedLabel={m('org.partnerLink.reveal.copied')}
	copiedToast={m('org.partnerLink.codeCopied')}
	copyFailedToast={m('org.partnerLink.copyFailed')}
	doneLabel={m('org.partnerLink.reveal.done')}
	note={expiryNote}
	onclose={() => (minted = null)}
/>

<style>
	.link-code-form {
		display: flex;
		flex-direction: column;
		gap: 6px;
		max-width: 28rem;
	}

	.link-code-form label {
		font-size: 0.85rem;
		font-weight: 500;
	}

	.link-code-form input {
		background: var(--bg);
		border: 1px solid var(--border);
		border-radius: 4px;
		padding: 8px 10px;
		font-size: 0.88rem;
		font-family: var(--font-mono);
		color: var(--text);
	}

	.field-hint {
		margin: 0;
		font-size: 0.78rem;
		color: var(--text-muted);
	}

	.managed-by {
		margin: 0 0 0.75rem;
		font-size: 0.9rem;
		color: var(--text);
	}

	.link-code-actions {
		display: flex;
		gap: 0.5rem;
		margin-top: 4px;
	}

	.mint-failure {
		color: var(--danger);
		font-size: 0.85rem;
		margin: 0 0 0.5rem;
	}

	.expiry {
		color: var(--text-muted);
		font-size: 0.78rem;
	}
</style>
