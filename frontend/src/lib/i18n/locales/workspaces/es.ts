import type { WorkspacesMessages } from '../../messages';

// Spanish workspaces slice: the workspace switcher, the profile's "Your
// workspaces" card and its per-workspace notes. Lazy-loaded by
// `ensureSlices('workspaces')`; `satisfies WorkspacesMessages` makes a missing
// or extra key a compile error.
export const messages = {
	'workspaces.heading': "Sus espacios de trabajo",
	'workspaces.hint': "Espacio de trabajo",
	'workspaces.trigger': "Espacio de trabajo: {name}",
	'workspaces.current': "Actual",
	'workspaces.owner': "Propietario",
	'workspaces.note': "Otro espacio de trabajo se abre en su propia página de inicio de sesión.",
	'workspaces.noLink': "Sin enlace de inicio de sesión",
	'workspaces.lookup': "Enviarme mis espacios de trabajo por correo",
	'workspaces.picker.lookup': "¿Falta alguno? Enviarme mis espacios de trabajo por correo",
	'workspaces.card.hint': "Los espacios de trabajo a los que pertenece esta cuenta. Cada uno tiene su propia página de inicio de sesión, y sus roles y registros en uno nunca valen en otro.",
	'workspaces.card.roles': "Sus roles aquí: {roles}",
	'workspaces.card.open': "Abrir",
	'workspaces.card.openNamed': "Abrir {name}",
	'workspaces.card.loadFailed': "No se pudieron cargar sus espacios de trabajo.",
	'workspaces.card.lookupHint': "¿Falta alguno? Esta lista puede omitir un espacio de trabajo. Podemos enviarle por correo todos aquellos a los que pertenece su dirección.",
	'workspaces.sessions.hint': "Todos los navegadores y apps con sesión abierta en este espacio de trabajo con su cuenta. Si no reconoce alguno, o inició sesión en un dispositivo que ya no tiene, ciérrelo aquí. Deja de funcionar de inmediato. Las sesiones en sus otros espacios de trabajo aparecen en la página de perfil de cada uno.",
	'workspaces.sessions.none': "No hay ninguna otra sesión abierta en este espacio de trabajo.",
	'workspaces.sessions.everywhere': "Cerrar sesión en todas partes",
	'workspaces.sessions.everywhereTitle': "¿Cerrar sesión en todas partes?",
	'workspaces.sessions.everywhereBody': "Esto cierra todas las demás sesiones de su cuenta, en cada espacio de trabajo al que pertenece. Este dispositivo sigue con la sesión iniciada en este espacio de trabajo.",
	'workspaces.sessions.everywhereBusy': "Cerrando sesión…",
	'workspaces.sessions.everywhereDone': "{n, plural, one {# otra sesión cerrada} other {# otras sesiones cerradas}} en sus espacios de trabajo",
	'workspaces.delegation.scope': "«Fuera de la oficina» solo se aplica a este espacio de trabajo. Si apruebas facturas en otros espacios de trabajo, configúralo en cada uno.",
} satisfies WorkspacesMessages;
