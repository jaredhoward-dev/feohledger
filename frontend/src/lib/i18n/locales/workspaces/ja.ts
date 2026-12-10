import type { WorkspacesMessages } from '../../messages';

// Japanese workspaces slice: the workspace switcher, the profile's "Your
// workspaces" card and its per-workspace notes. Lazy-loaded by
// `ensureSlices('workspaces')`; `satisfies WorkspacesMessages` makes a missing
// or extra key a compile error.
export const messages = {
	'workspaces.heading': "あなたのワークスペース",
	'workspaces.hint': "ワークスペース",
	'workspaces.trigger': "ワークスペース：{name}",
	'workspaces.current': "現在",
	'workspaces.owner': "オーナー",
	'workspaces.note': "別のワークスペースは、そのワークスペース専用のサインインページで開きます。",
	'workspaces.noLink': "サインインリンクなし",
	'workspaces.lookup': "ワークスペースの一覧をメールで受け取る",
	'workspaces.picker.lookup': "見当たらない場合は、ワークスペースの一覧をメールで受け取る",
	'workspaces.card.hint': "このアカウントが所属するワークスペースです。それぞれに専用のサインインページがあり、あるワークスペースでのロールや記録が別のワークスペースに引き継がれることはありません。",
	'workspaces.card.roles': "ここでのロール：{roles}",
	'workspaces.card.open': "開く",
	'workspaces.card.openNamed': "{name}を開く",
	'workspaces.card.loadFailed': "ワークスペースを読み込めませんでした。",
	'workspaces.card.lookupHint': "見当たらないものがありますか？この一覧には表示されないワークスペースがある場合があります。あなたのアドレスが所属するすべてのワークスペースをメールでお送りできます。",
	'workspaces.sessions.hint': "あなたのアカウントでこのワークスペースにサインインしているブラウザーとアプリの一覧です。見覚えのないものがある場合、または手元にない端末でサインインした場合は、ここからサインアウトしてください。ただちに無効になります。他のワークスペースへのサインインは、それぞれのワークスペースのプロフィールページに表示されます。",
	'workspaces.sessions.none': "このワークスペースに他にサインイン中のセッションはありません。",
	'workspaces.sessions.everywhere': "すべてのワークスペースからサインアウト",
	'workspaces.sessions.everywhereTitle': "すべてのワークスペースからサインアウトしますか？",
	'workspaces.sessions.everywhereBody': "アカウントが所属するすべてのワークスペースで、他のサインインがすべて終了します。この端末はこのワークスペースにサインインしたままです。",
	'workspaces.sessions.everywhereBusy': "サインアウト中…",
	'workspaces.sessions.everywhereDone': "すべてのワークスペースで{n, plural, other {他の # 件のセッション}}をサインアウトしました",
	'workspaces.delegation.scope': "不在設定はこのワークスペースにのみ適用されます。他のワークスペースでも請求書を承認する場合は、それぞれで設定してください。",
} satisfies WorkspacesMessages;
