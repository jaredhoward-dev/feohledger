import type { WorkspacesMessages } from '../../messages';

// Brazilian Portuguese workspaces slice: the workspace switcher, the profile's
// "Your workspaces" card and its per-workspace notes. Lazy-loaded by
// `ensureSlices('workspaces')`; `satisfies WorkspacesMessages` makes a missing
// or extra key a compile error.
export const messages = {
	'workspaces.heading': "Seus espaços de trabalho",
	'workspaces.hint': "Espaço de trabalho",
	'workspaces.trigger': "Espaço de trabalho: {name}",
	'workspaces.current': "Atual",
	'workspaces.owner': "Proprietário",
	'workspaces.note': "Outro espaço de trabalho abre na própria página de login.",
	'workspaces.noLink': "Sem link de login",
	'workspaces.lookup': "Enviar meus espaços de trabalho por e-mail",
	'workspaces.picker.lookup': "Falta algum? Enviar meus espaços de trabalho por e-mail",
	'workspaces.card.hint': "Os espaços de trabalho aos quais esta conta pertence. Cada um tem sua própria página de login, e suas funções e registros em um nunca valem em outro.",
	'workspaces.card.roles': "Suas funções aqui: {roles}",
	'workspaces.card.open': "Abrir",
	'workspaces.card.openNamed': "Abrir {name}",
	'workspaces.card.loadFailed': "Não foi possível carregar seus espaços de trabalho.",
	'workspaces.card.lookupHint': "Falta algum? Esta lista pode omitir um espaço de trabalho. Podemos enviar por e-mail todos aqueles aos quais seu endereço pertence.",
	'workspaces.sessions.hint': "Todos os navegadores e aplicativos conectados a este espaço de trabalho com a sua conta. Se você não reconhecer algum, ou entrou em um dispositivo que não tem mais, desconecte-o aqui. Ele para de funcionar imediatamente. Os logins nos seus outros espaços de trabalho aparecem na página de perfil de cada um.",
	'workspaces.sessions.none': "Nenhuma outra sessão está conectada a este espaço de trabalho.",
	'workspaces.sessions.everywhere': "Desconectar de todos os lugares",
	'workspaces.sessions.everywhereTitle': "Desconectar de todos os lugares?",
	'workspaces.sessions.everywhereBody': "Isso desconecta todos os outros logins da sua conta, em cada espaço de trabalho ao qual ela pertence. Este dispositivo continua conectado a este espaço de trabalho.",
	'workspaces.sessions.everywhereBusy': "Desconectando…",
	'workspaces.sessions.everywhereDone': "{n, plural, one {# outra sessão desconectada} other {# outras sessões desconectadas}} nos seus espaços de trabalho",
	'workspaces.delegation.scope': "A ausência vale apenas para este espaço de trabalho. Se você aprova faturas em outros espaços de trabalho, configure-a em cada um.",
} satisfies WorkspacesMessages;
