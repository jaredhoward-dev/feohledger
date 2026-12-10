// English workspaces slice: the sidebar's workspace switcher, the profile
// page's "Your workspaces" card, and what the profile says about sessions and
// out of office being per workspace (#614 Phase 4). Lazy in English too: the
// switcher awaits it as it opens for the first time and /profile's
// `+layout.ts` awaits it before the page renders (decisions §300), so none of
// it is in the chunk every page downloads.
export const enWorkspaces = {
	'workspaces.heading': "Your workspaces",
	'workspaces.hint': "Workspace",
	'workspaces.trigger': "Workspace: {name}",
	'workspaces.current': "Current",
	'workspaces.owner': "Owner",
	'workspaces.note': "Opening another workspace takes you to its own sign-in page.",
	'workspaces.noLink': "No sign-in link",
	'workspaces.lookup': "Email me my workspaces",
	'workspaces.picker.lookup': "Missing one? Email me my workspaces",
	'workspaces.card.hint': "The workspaces this account belongs to. Each has its own sign-in page, and your roles and records in one never carry over to another.",
	'workspaces.card.roles': "Your roles here: {roles}",
	'workspaces.card.open': "Open",
	'workspaces.card.openNamed': "Open {name}",
	'workspaces.card.loadFailed': "Your workspaces couldn't be loaded.",
	'workspaces.card.lookupHint': "Missing one? This list can leave a workspace out. We can email you every workspace your address belongs to.",
	'workspaces.sessions.hint': "Every browser or app signed in to this workspace with your account. If you don't recognise one, or you signed in on a device you no longer have, sign it out here. It stops working immediately. Sign-ins to your other workspaces are listed on each one's own profile page.",
	'workspaces.sessions.none': "No other sessions are signed in to this workspace.",
	'workspaces.sessions.everywhere': "Sign out everywhere",
	'workspaces.sessions.everywhereTitle': "Sign out everywhere?",
	'workspaces.sessions.everywhereBody': "This ends every other sign-in to your account, in every workspace it belongs to. This device stays signed in to this workspace.",
	'workspaces.sessions.everywhereBusy': "Signing out…",
	'workspaces.sessions.everywhereDone': "Signed out {n, plural, one {# other session} other {# other sessions}} across your workspaces",
	'workspaces.delegation.scope': "Out of office applies to this workspace only. If you approve invoices in other workspaces, set it in each one.",
};
