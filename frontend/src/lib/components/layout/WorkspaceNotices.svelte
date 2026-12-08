<script lang="ts">
	/**
	 * The workspace-state notices every page can show (decisions §703): no
	 * admin of its own (or an owner still to confirm), suspended settings, an
	 * open ownership claim, money roles on hold. Loaded by the root layout only
	 * when `/api/auth/me` says one applies, so the app shell every visitor
	 * downloads does not carry them.
	 */
	import NoAdminNotice from './NoAdminNotice.svelte';
	import SuspendedConfigNotice from './SuspendedConfigNotice.svelte';
	import OwnerClaimNotice from './OwnerClaimNotice.svelte';
	import HeldRolesNotice from './HeldRolesNotice.svelte';
</script>

<NoAdminNotice />
<SuspendedConfigNotice />
<OwnerClaimNotice />
<HeldRolesNotice />
