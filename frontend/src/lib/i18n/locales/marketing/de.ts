import type { MarketingMessages } from '../../messages';

// German marketing slice: the apex landing page and "find your workspace".
// Lazy-loaded by `ensureSlices('marketing')` in store.svelte.ts; `satisfies
// MarketingMessages` makes a missing or extra key a compile error. Provider
// names are proper nouns and stay as written. Every figure is substantiated in
// docs/marketing-substantiation.md.
export const messages = {
	'marketing.nav.label': 'Hauptnavigation',
	'marketing.nav.features': 'Funktionen',
	'marketing.nav.how': 'So funktioniert’s',
	'marketing.nav.pricing': 'Preise',
	'marketing.nav.signIn': 'Anmelden',
	'marketing.nav.menu': 'Menü',
	'marketing.cta.create': 'Arbeitsbereich erstellen',
	'marketing.cta.short': 'Gratis starten',

	'marketing.hero.eyebrow': 'Kreditorenbuchhaltung, automatisiert',
	'marketing.hero.title': 'AP-Automatisierung, die Ihr Finanzteam',
	'marketing.hero.titleAccent': 'wirklich gern nutzt.',
	'marketing.hero.lede':
		'Von der Rechnung zur Zahlung in Minuten statt Tagen. KI liest Ihre Rechnungen, Freigaben folgen Ihren Regeln, und freigegebene Rechnungen werden in Ihr ERP gebucht – mit typischerweise 1–2 % Rückvergütung auf Zahlungen an Lieferanten, die Karten akzeptieren.',
	'marketing.hero.secondary': 'So funktioniert’s',
	'marketing.hero.subNote': 'Kostenloser Einstieg · Keine Kreditkarte · Selbst registrieren',

	'marketing.demo.status': 'Zur Prüfung bereit',
	'marketing.demo.matched': '3-Wege-Abgleich',
	'marketing.demo.vendor': 'Lieferant',
	'marketing.demo.invoiceNo': 'Rechnungsnr.',
	'marketing.demo.amount': 'Betrag',
	'marketing.demo.due': 'Fällig',
	'marketing.demo.glCode': 'Sachkonto',
	'marketing.demo.glName': 'Wareneinsatz',
	'marketing.demo.stamp': 'Freigegeben · Per virtueller Karte bezahlt',
	'marketing.demo.stage.capture': 'Erfassen',
	'marketing.demo.stage.extract': 'Auslesen',
	'marketing.demo.stage.approve': 'Freigeben',
	'marketing.demo.stage.pay': 'Bezahlen',

	'marketing.adapters.heading': 'Integrierte Anbindungen',

	'marketing.stats.rails': 'Zahlungswege, von ACH bis CHAPS',
	'marketing.stats.stepTypes': 'Arten von Workflow-Schritten',
	'marketing.stats.languages': 'Sprachen der Oberfläche',
	'marketing.stats.rebateValue': '1–2 %',
	'marketing.stats.rebate': 'typische Rückvergütung auf Kartenzahlungen',

	'marketing.features.eyebrow': 'Alles, was Sie brauchen',
	'marketing.features.heading': 'Eine Plattform, von der Erfassung bis zur Zahlung.',
	'marketing.features.lede':
		'Die meisten Teams setzen Rechnungserfassung, Freigaben, Abgleich und ERP-Buchung aus vier verschiedenen Tools zusammen. FeohLedger erledigt alles an einem Ort und arbeitet mit den Systemen, die Sie bereits nutzen.',
	'marketing.features.extract.title': 'Rechnungen per KI auslesen',
	'marketing.features.extract.body':
		'PDF oder Foto hochladen – die KI liest jedes Feld und jede Position und zeigt, wie sicher sie sich jeweils ist. So prüft Ihr Team nur, was wirklich geprüft werden muss.',
	'marketing.features.approve.title': 'Freigabe-Workflows',
	'marketing.features.approve.body':
		'Leiten Sie Rechnungen nach Betrag, Lieferant oder Sachkonto weiter – ganz ohne Programmierung. Funktionstrennung und ein lückenloser Prüfpfad sind eingebaut, und Freigaben erteilen Sie in der App, per E-Mail oder mobil, mit Hinweisen in Slack und Microsoft Teams.',
	'marketing.features.match.title': '2- und 3-Wege-Bestellabgleich',
	'marketing.features.match.body':
		'Rechnungen werden innerhalb Ihrer Toleranzen mit Bestellungen und Wareneingängen abgeglichen. Abweichungen landen in der Ausnahmenliste, nicht in Ihrem Postfach.',
	'marketing.features.erp.title': 'ERP-Abgleich in beide Richtungen',
	'marketing.features.erp.body':
		'Freigegebene Rechnungen werden in NetSuite oder Dynamics 365 Business Central gebucht, oder über Merge.dev in weitere Buchhaltungssysteme. Der Zahlungsstatus kommt zurück, sodass Ihr ERP das führende System bleibt.',
	'marketing.features.card.title': 'Zahlung per virtueller Karte',
	'marketing.features.card.body':
		'Bezahlen Sie jede Rechnung mit einer eigenen virtuellen Einmalkarte, ausgegeben über Lithic oder Nium, und erhalten Sie typischerweise 1–2 % Rückvergütung auf Zahlungen an Lieferanten, die Karten akzeptieren.',
	'marketing.features.exceptions.title': 'Ausnahmenliste',
	'marketing.features.exceptions.body':
		'Dubletten, Betrugsverdacht, Betragsüberschreitungen und unbestätigte Lieferanten werden markiert, zugewiesen und in einer Liste geklärt – ohne Suche im E-Mail-Postfach. Eine Änderung der Bankverbindung eines Lieferanten wartet auf die Freigabe durch eine zweite Person, und jede Änderung wird protokolliert. Nach der Freigabe werden die genehmigten, noch offenen Rechnungen dieses Lieferanten vor der Zahlung zur Prüfung angehalten.',

	'marketing.how.eyebrow': 'So funktioniert’s',
	'marketing.how.heading': 'Von der Rechnung ins Hauptbuch, in drei Schritten.',
	'marketing.how.capture.title': 'Erfassen',
	'marketing.how.capture.body':
		'Rechnungen per E-Mail weiterleiten, hochladen, hineinziehen oder in der mobilen App fotografieren. PDFs, Bilder und eingescannte Papierbelege funktionieren alle.',
	'marketing.how.route.title': 'Auslesen und weiterleiten',
	'marketing.how.route.body':
		'Die KI erkennt Lieferant, Betrag, Sachkonto und Positionen. Ihr Workflow leitet die Rechnung automatisch an die richtige Person zur Freigabe.',
	'marketing.how.pay.title': 'Bezahlen und abgleichen',
	'marketing.how.pay.body':
		'Freigegebene Rechnungen werden in Ihr ERP gebucht und zur Zahlung per ACH, Überweisung, Scheck oder virtueller Karte eingeplant.',

	'marketing.tally.eyebrow': 'Warum Teams wechseln',
	'marketing.tally.heading': 'Für die Finanzabteilung gebaut, nicht nur an sie vermarktet.',
	'marketing.tally.lede':
		'Das englische Schatzamt hielt Schulden auf einem Kerbholz fest: einkerben, der Länge nach spalten, jeder Partei eine Hälfte geben – beglichen war die Schuld, wenn beide Hälften zusammenpassten. Genau das ist bis heute die Aufgabe: die Rechnung gegen die Bestellung, die Zahlung gegen den Kontoauszug. Alles hier dient dazu, dass die Hälften zusammenpassen.',
	'marketing.tally.alt':
		'Ein gekerbtes goldenes Kerbholz, der Länge nach in zwei Hälften gespalten; die Kerben beider Hälften liegen genau übereinander.',
	'marketing.diff.ai.title': 'KI unter Ihrer Kontrolle',
	'marketing.diff.ai.body':
		'Nutzen Sie unsere eingebaute KI oder verbinden Sie Ihr eigenes Konto bei Claude, OpenAI oder AWS Textract – zu Ihren eigenen Aufbewahrungsbedingungen. Dürfen Rechnungen Ihre Server nie verlassen, läuft die KI mit Ollama direkt dort.',
	'marketing.diff.connect.title': 'Passt zu Ihren bestehenden Systemen',
	'marketing.diff.connect.body':
		'ERP, Bank, Kartenanbieter und E-Mail bleiben, wo sie sind – FeohLedger verbindet sich mit jedem davon. Wechseln Sie später einen dieser Anbieter, bleiben Ihre Freigaberegeln und Ihre Historie erhalten.',
	'marketing.diff.cards.title': 'Karten, die sich auszahlen',
	'marketing.diff.cards.body':
		'Zahlungen per virtueller Karte über Lithic oder Nium bringen typischerweise 1–2 % Rückvergütung. Würden monatlich Rechnungen über {monthly} per Karte bezahlt, flössen so {low}–{high} im Jahr zurück in Ihr Budget.',
	'marketing.diff.cards.note':
		'Rechenbeispiel. Die Rückvergütung hängt von Ihrem ausgehandelten Satz ab, davon, wie viel Volumen auf Karte umgestellt wird, und davon, welche Lieferanten Karten akzeptieren.',
	'marketing.diff.mobile.title': 'Mobil ohne Abstriche',
	'marketing.diff.mobile.body':
		'Native Apps für iOS und Android mit Kameraerfassung, biometrischer Anmeldung, Freigabe per Wischgeste und Offline-Modus. Freigaben erteilen Sie so auch aus der Flughafen-Lounge.',

	'marketing.final.heading': 'Ihr Arbeitsbereich steht in wenigen Minuten.',
	'marketing.final.body':
		'Wählen Sie die Adresse Ihres Arbeitsbereichs, bestätigen Sie Ihre E-Mail-Adresse und legen Sie über den Link, den wir Ihnen senden, Ihr Passwort fest. Der Free-Tarif kommt ohne Kreditkarte, ohne Vertrag und ohne Verkaufsgespräch aus.',

	'marketing.footer.label': 'Fußzeile',
	'marketing.footer.copyright': '© {year} {product}.',

	'marketing.findWorkspace.pageTitle': 'Anmelden – {product}',
	'marketing.findWorkspace.heading': 'Bei Ihrem Arbeitsbereich anmelden',
	'marketing.findWorkspace.subtitle':
		'Jedes Unternehmen meldet sich unter der Adresse seines eigenen Arbeitsbereichs an. Geben Sie Ihre ein, und wir bringen Sie zur passenden Anmeldeseite.',
	'marketing.findWorkspace.subtitleErpConnect':
		"Um {erp} mit {product} zu verbinden, geben Sie die Adresse Ihres Arbeitsbereichs ein. Wir bringen Sie zu dessen Anmeldeseite und danach zu den Einstellungen des Buchhaltungssystems.",
	'marketing.findWorkspace.label': 'Adresse des Arbeitsbereichs',
	'marketing.findWorkspace.hint':
		'Sie steht in Ihrer Willkommens-E-Mail und im Link jeder E-Mail, die Ihr Arbeitsbereich Ihnen geschickt hat.',
	'marketing.findWorkspace.submit': 'Weiter',
	'marketing.findWorkspace.going': '{host} wird geöffnet …',
	'marketing.findWorkspace.problem.empty': 'Geben Sie die Adresse Ihres Arbeitsbereichs ein.',
	'marketing.findWorkspace.problem.startLetter': 'Die Adresse eines Arbeitsbereichs beginnt mit einem Buchstaben.',
	'marketing.findWorkspace.problem.characters':
		'Geben Sie nur den ersten Teil der Adresse ein – Kleinbuchstaben, Ziffern und Bindestriche.',
	'marketing.findWorkspace.problem.tooShort': 'Die Adresse eines Arbeitsbereichs hat mindestens 3 Zeichen.',
	'marketing.findWorkspace.problem.tooLong': 'Die Adresse eines Arbeitsbereichs hat höchstens 30 Zeichen.',
	'marketing.findWorkspace.problem.endHyphen': 'Die Adresse eines Arbeitsbereichs darf nicht mit einem Bindestrich enden.',
	'marketing.findWorkspace.problem.doubleHyphen':
		'Die Adresse eines Arbeitsbereichs darf keine zwei Bindestriche hintereinander enthalten.',
	'marketing.findWorkspace.ownDomain': 'Das sieht nach der eigenen Adresse Ihres Unternehmens aus. {link}',
	'marketing.findWorkspace.ownDomainLink': 'Bei {host} anmelden',
	'marketing.findWorkspace.configError':
		'Die Anmeldedaten konnten nicht geladen werden. Prüfen Sie Ihre Verbindung und versuchen Sie es erneut.',
	'marketing.findWorkspace.retry': 'Erneut versuchen',
	'marketing.findWorkspace.lost':
		'Nicht zur Hand? Fragen Sie im Team nach – wer sich schon anmeldet, sieht die Adresse in der Adresszeile des Browsers.',
	'marketing.findWorkspace.noWorkspace': 'Neu bei {product}? {create}',
	'marketing.findWorkspace.panelHeading': 'Warum wir nach der Adresse fragen',
	'marketing.findWorkspace.panelBody':
		"Jedes Unternehmen hat einen eigenen Arbeitsbereich mit eigener Anmeldung. Diese Seite zeigt nie, zu welchem Arbeitsbereich eine E-Mail-Adresse gehört: Haben Sie Ihren vergessen, senden wir ihn an diese Adresse – so kann niemand über diese Seite herausfinden, wo jemand arbeitet.",
	'marketing.findWorkspace.lookup.heading': "Adresse Ihres Arbeitsbereichs vergessen?",
	'marketing.findWorkspace.lookup.intro': "Geben Sie die E-Mail-Adresse ein, mit der Sie sich anmelden. Gehört sie zu einem Konto, senden wir ihr einen Link zur Anmeldeseite ihres Arbeitsbereichs.",
	'marketing.findWorkspace.lookup.label': "E-Mail-Adresse",
	'marketing.findWorkspace.lookup.submit': "Adresse meines Arbeitsbereichs senden",
	'marketing.findWorkspace.lookup.sending': "Wird gesendet …",
	'marketing.findWorkspace.lookup.invalid': "Geben Sie eine gültige E-Mail-Adresse ein.",
	'marketing.findWorkspace.lookup.failed': "Das konnten wir nicht senden. Prüfen Sie Ihre Verbindung und versuchen Sie es erneut.",
	'marketing.findWorkspace.lookup.sentHeading': "Prüfen Sie Ihr Postfach",
	'marketing.findWorkspace.lookup.sent': "Wenn {email} zu einem Konto gehört, haben wir einen Link zur Anmeldeseite des Arbeitsbereichs dorthin gesendet. Das kann einige Minuten dauern – sehen Sie auch im Spam-Ordner nach.",
	'marketing.findWorkspace.lookup.again': "Andere Adresse verwenden",
	'marketing.footer.findWorkspace': "Arbeitsbereich vergessen?",

	'marketing.erpDisconnected.pageTitle': "{erp} getrennt – {product}",
	'marketing.erpDisconnected.heading': "{erp} ist von {product} getrennt",
	'marketing.erpDisconnected.what': "Ihr {erp}-Unternehmen ist nicht mehr mit {product} verbunden. {product} kann daraus keine Konten, Lieferanten oder Zahlungen mehr lesen und keine Rechnungen mehr dorthin senden.",
	'marketing.erpDisconnected.kept': "Es wurde nichts gelöscht. Rechnungen, die {product} bereits gesendet hat, bleiben in {erp}, und Ihre Rechnungen, Lieferanten und Freigaben bleiben in {product}. An {erp} lässt sich erst wieder etwas senden, wenn die Verbindung wiederhergestellt ist.",
	'marketing.erpDisconnected.againHeading': "Wollten Sie die Verbindung trennen?",
	'marketing.erpDisconnected.again': "Falls nicht, kann ein Administrator des Arbeitsbereichs sie wiederherstellen: Melden Sie sich bei Ihrem Arbeitsbereich an und verbinden Sie {erp} unter {nav}.",
	'marketing.erpDisconnected.reconnect': "{erp} erneut verbinden",
	'marketing.erpDisconnected.home': "Zu {product}",
	'marketing.erpDisconnected.support': "Fragen? Schreiben Sie an {mail}.",
	'marketing.footer.androidApp': "Android-App",
	'marketing.download.pageTitle': "{product} für Android",
	'marketing.download.heading': "{product} für Android",
	'marketing.download.lede': "Rechnungen freigeben, Ausnahmen klären und Zahlungen prüfen – direkt auf dem Smartphone. Die App ist auf dem Weg zu Google Play; bis dahin installieren Sie sie über diese Seite.",
	'marketing.download.loading': "Neueste Version wird geprüft …",
	'marketing.download.loadFailed': "Die neueste Version konnte nicht geprüft werden.",
	'marketing.download.none': "Die Android-App kann noch nicht heruntergeladen werden. Schauen Sie bald wieder vorbei.",
	'marketing.download.version': "Version {version}",
	'marketing.download.button': "Für Android herunterladen (APK)",
	'marketing.download.shaLabel': "SHA-256-Prüfsumme",
	'marketing.download.shaHint': "Um zu prüfen, ob die Datei die von uns veröffentlichte ist, vergleichen Sie diesen Wert mit der SHA-256-Prüfsumme der heruntergeladenen Datei.",
	'marketing.download.installHeading': "Installation",
	'marketing.download.step.open': "Öffnen Sie diese Seite auf Ihrem Android-Smartphone im Browser und tippen Sie auf Herunterladen.",
	'marketing.download.step.allow': "Öffnen Sie die heruntergeladene Datei. Android fragt, ob Ihr Browser Apps installieren darf: Tippen Sie auf Einstellungen, aktivieren Sie „Dieser Quelle vertrauen“ und gehen Sie zurück.",
	'marketing.download.step.warning': "Android weist darauf hin, dass die App nicht aus Google Play stammt, und Play Protect bietet eventuell eine Prüfung an. {product} ist von uns signiert: Tippen Sie auf Installieren.",
	'marketing.download.step.signIn': "Öffnen Sie {product} und melden Sie sich mit der Adresse Ihres Arbeitsbereichs an.",
	'marketing.download.updatesHeading': "Updates",
	'marketing.download.updates': "{product} meldet sich, sobald eine neuere Version erscheint, und führt Sie zurück auf diese Seite. Die Version aus Google Play ist mit demselben Schlüssel signiert und lässt sich, sobald sie dort verfügbar ist, ohne Deinstallation über diese installieren.",
	'marketing.download.iphoneHeading': "iPhone",
	'marketing.download.iphone': "{product} für das iPhone kommt in den App Store.",
	'marketing.download.privacy': "Ein Klick auf die Download-Schaltfläche lädt die App von GitHub herunter, wo die Datei liegt; GitHub sieht dabei Ihre IP-Adresse. Bis Sie darauf klicken, nimmt diese Seite keinen Kontakt zu GitHub auf.",
	'marketing.download.home': "Zu {product}",

	// ── Public website pages (docs/decisions.md §711) ───────────────────
	"marketing.footer.bookkeepingFirms": "Für Buchhaltungsbüros",
	"marketing.footer.multiClient": "Kreditoren für mehrere Mandanten",
	"marketing.footer.emailApproval": "Rechnungen per E-Mail freigeben",
	"marketing.seo.homeTitle": "FeohLedger — Software zur Automatisierung der Kreditorenbuchhaltung",
	"marketing.seo.homeDescription": "KI liest Ihre Rechnungen, Freigaben folgen Ihren Regeln, und freigegebene Rechnungen werden in QuickBooks Online, Xero und Ihre anderen Buchhaltungssysteme gebucht. Feste Monatspläne mit unbegrenzt vielen Benutzern.",
	"marketing.seo.pricingTitle": "Preise — FeohLedger, Software für die Kreditorenbuchhaltung",
	"marketing.seo.pricingDescription": "Feste Monatspläne pro Arbeitsbereich mit unbegrenzt vielen Benutzern, beginnend mit einem kostenlosen Plan. Sehen Sie, was jeder Plan enthält und was nach seinem Kontingent an KI-gelesenen Rechnungen geschieht.",
	"marketing.pricingPage.heading": "Preise für die Kreditorenbuchhaltung",
	"marketing.pricingPage.lede": "Jeder Plan ist ein fester Monatspreis pro Arbeitsbereich, mit unbegrenzt vielen Benutzern. Starten Sie kostenlos und wechseln Sie, wenn Sie mehr brauchen.",
	"marketing.landingPage.englishOnly": "Diese Seite ist auf Englisch.",
	"marketing.landingPage.questions": "Fragen",
	"marketing.landingPage.related": "Weiterlesen"
} satisfies MarketingMessages;
