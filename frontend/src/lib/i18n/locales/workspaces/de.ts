import type { WorkspacesMessages } from '../../messages';

// German workspaces slice: the workspace switcher, the profile's "Your
// workspaces" card and its per-workspace notes. Lazy-loaded by
// `ensureSlices('workspaces')`; `satisfies WorkspacesMessages` makes a missing
// or extra key a compile error.
export const messages = {
	'workspaces.heading': "Ihre Workspaces",
	'workspaces.hint': "Workspace",
	'workspaces.trigger': "Workspace: {name}",
	'workspaces.current': "Aktuell",
	'workspaces.owner': "Inhaber",
	'workspaces.note': "Ein anderer Workspace öffnet sich auf seiner eigenen Anmeldeseite.",
	'workspaces.noLink': "Kein Anmeldelink",
	'workspaces.lookup': "Meine Workspaces per E-Mail senden",
	'workspaces.picker.lookup': "Fehlt einer? Meine Workspaces per E-Mail senden",
	'workspaces.card.hint': "Die Workspaces, zu denen dieses Konto gehört. Jeder hat seine eigene Anmeldeseite, und Ihre Rollen und Unterlagen in einem gelten nie in einem anderen.",
	'workspaces.card.roles': "Ihre Rollen hier: {roles}",
	'workspaces.card.open': "Öffnen",
	'workspaces.card.openNamed': "{name} öffnen",
	'workspaces.card.loadFailed': "Ihre Workspaces konnten nicht geladen werden.",
	'workspaces.card.lookupHint': "Fehlt einer? In dieser Liste kann ein Workspace fehlen. Wir können Ihnen jeden Workspace Ihrer Adresse per E-Mail senden.",
	'workspaces.sessions.hint': "Alle Browser und Apps, die mit Ihrem Konto in diesem Workspace angemeldet sind. Wenn Sie eines nicht erkennen oder sich auf einem Gerät angemeldet haben, das Sie nicht mehr besitzen, melden Sie es hier ab. Es verliert sofort seine Gültigkeit. Anmeldungen in Ihren anderen Workspaces stehen auf der Profilseite des jeweiligen Workspaces.",
	'workspaces.sessions.none': "In diesem Workspace sind keine weiteren Sitzungen angemeldet.",
	'workspaces.sessions.everywhere': "Überall abmelden",
	'workspaces.sessions.everywhereTitle': "Überall abmelden?",
	'workspaces.sessions.everywhereBody': "Damit endet jede andere Anmeldung Ihres Kontos, in jedem Workspace, zu dem es gehört. Dieses Gerät bleibt in diesem Workspace angemeldet.",
	'workspaces.sessions.everywhereBusy': "Abmeldung läuft…",
	'workspaces.sessions.everywhereDone': "{n, plural, one {# andere Sitzung} other {# andere Sitzungen}} in Ihren Workspaces abgemeldet",
	'workspaces.delegation.scope': "Die Abwesenheit gilt nur für diesen Workspace. Wenn Sie in anderen Workspaces Rechnungen freigeben, richten Sie sie dort jeweils ein.",
} satisfies WorkspacesMessages;
