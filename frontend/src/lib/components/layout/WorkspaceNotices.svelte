<script lang="ts">
	/**
	 * The workspace-state notices every page can show (decisions §703): no
	 * admin of its own, suspended settings, an open ownership claim. Loaded
	 * by the root layout only when `/api/auth/me` says one applies, so the
	 * app shell every visitor downloads does not carry them.
	 */
	import NoAdminNotice from './NoAdminNotice.svelte';
	import SuspendedConfigNotice from './SuspendedConfigNotice.svelte';
	import OwnerClaimNotice from './OwnerClaimNotice.svelte';
</script>

<NoAdminNotice />
<SuspendedConfigNotice />
<OwnerClaimNotice />
