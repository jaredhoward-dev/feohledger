import type { WorkspacesMessages } from '../../messages';

// French workspaces slice: the workspace switcher, the profile's "Your
// workspaces" card and its per-workspace notes. Lazy-loaded by
// `ensureSlices('workspaces')`; `satisfies WorkspacesMessages` makes a missing
// or extra key a compile error.
export const messages = {
	'workspaces.heading': "Vos espaces de travail",
	'workspaces.hint': "Espace de travail",
	'workspaces.trigger': "Espace de travail : {name}",
	'workspaces.current': "Actuel",
	'workspaces.owner': "Propriétaire",
	'workspaces.note': "Un autre espace de travail s’ouvre sur sa propre page de connexion.",
	'workspaces.noLink': "Pas de lien de connexion",
	'workspaces.lookup': "M’envoyer mes espaces de travail par e-mail",
	'workspaces.picker.lookup': "Il en manque un ? M’envoyer mes espaces de travail par e-mail",
	'workspaces.card.hint': "Les espaces de travail auxquels ce compte appartient. Chacun a sa propre page de connexion, et vos rôles et vos données dans l’un ne valent jamais dans un autre.",
	'workspaces.card.roles': "Vos rôles ici : {roles}",
	'workspaces.card.open': "Ouvrir",
	'workspaces.card.openNamed': "Ouvrir {name}",
	'workspaces.card.loadFailed': "Impossible de charger vos espaces de travail.",
	'workspaces.card.lookupHint': "Il en manque un ? Cette liste peut omettre un espace de travail. Nous pouvons vous envoyer par e-mail tous ceux auxquels votre adresse appartient.",
	'workspaces.sessions.hint': "Tous les navigateurs et applications connectés à cet espace de travail avec votre compte. Si vous n’en reconnaissez pas un, ou si vous vous êtes connecté sur un appareil que vous n’avez plus, déconnectez-le ici. Il cesse de fonctionner immédiatement. Les connexions à vos autres espaces de travail figurent sur la page de profil de chacun.",
	'workspaces.sessions.none': "Aucune autre session n’est connectée à cet espace de travail.",
	'workspaces.sessions.everywhere': "Se déconnecter partout",
	'workspaces.sessions.everywhereTitle': "Se déconnecter partout ?",
	'workspaces.sessions.everywhereBody': "Toutes les autres connexions à votre compte prennent fin, dans chaque espace de travail auquel il appartient. Cet appareil reste connecté à cet espace de travail.",
	'workspaces.sessions.everywhereBusy': "Déconnexion…",
	'workspaces.sessions.everywhereDone': "{n, plural, one {# autre session déconnectée} other {# autres sessions déconnectées}} dans vos espaces de travail",
	'workspaces.delegation.scope': "L’absence ne s’applique qu’à cet espace de travail. Si vous approuvez des factures dans d’autres espaces de travail, configurez-la dans chacun.",
} satisfies WorkspacesMessages;
