import type { MarketingMessages } from '../../messages';

// French marketing slice: the apex landing page and "find your workspace".
// Lazy-loaded by `ensureSlices('marketing')` in store.svelte.ts; `satisfies
// MarketingMessages` makes a missing or extra key a compile error. Provider
// names are proper nouns and stay as written. Every figure is substantiated in
// docs/marketing-substantiation.md.
export const messages = {
	'marketing.nav.label': 'Principale',
	'marketing.nav.features': 'Fonctionnalités',
	'marketing.nav.how': 'Fonctionnement',
	'marketing.nav.pricing': 'Tarifs',
	'marketing.nav.signIn': 'Se connecter',
	'marketing.nav.menu': 'Menu',
	'marketing.cta.create': 'Créer un espace de travail',
	'marketing.cta.short': 'C’est gratuit',

	'marketing.hero.eyebrow': 'La comptabilité fournisseurs, automatisée',
	'marketing.hero.title': 'L’automatisation des factures fournisseurs',
	'marketing.hero.titleAccent': 'que votre équipe finance adoptera.',
	'marketing.hero.lede':
		'De la facture au paiement en quelques minutes, pas en quelques jours. L’IA lit vos factures, les validations suivent vos règles et les factures approuvées sont comptabilisées dans votre ERP — avec une remise typique de 1–2 % sur les paiements aux fournisseurs qui acceptent la carte.',
	'marketing.hero.secondary': 'Voir le fonctionnement',
	'marketing.hero.subNote': 'Gratuit pour commencer · Sans carte bancaire · Inscription en libre-service',

	'marketing.demo.status': 'Prête pour revue',
	'marketing.demo.matched': 'Rapprochement à 3 voies',
	'marketing.demo.vendor': 'Fournisseur',
	'marketing.demo.invoiceNo': 'N° de facture',
	'marketing.demo.amount': 'Montant',
	'marketing.demo.due': 'Échéance',
	'marketing.demo.glCode': 'Compte',
	'marketing.demo.glName': 'Coût des ventes',
	'marketing.demo.stamp': 'Approuvée · Payée par carte virtuelle',
	'marketing.demo.stage.capture': 'Saisie',
	'marketing.demo.stage.extract': 'Lecture',
	'marketing.demo.stage.approve': 'Validation',
	'marketing.demo.stage.pay': 'Paiement',

	'marketing.adapters.heading': 'Intégrations incluses',

	'marketing.stats.rails': 'moyens de paiement, de l’ACH au CHAPS',
	'marketing.stats.stepTypes': 'types d’étapes de workflow',
	'marketing.stats.languages': 'langues d’interface',
	'marketing.stats.rebateValue': '1–2 %',
	'marketing.stats.rebate': 'de remise typique quand le fournisseur accepte la carte',

	'marketing.features.eyebrow': 'Tout ce qu’il vous faut',
	'marketing.features.heading': 'Une seule plateforme, de la saisie au paiement.',
	'marketing.features.lede':
		'La plupart des équipes jonglent entre quatre outils pour la saisie des factures, les validations, le rapprochement et la comptabilisation dans l’ERP. FeohLedger fait tout au même endroit, avec les systèmes que vous utilisez déjà.',
	'marketing.features.extract.title': 'Lecture des factures par IA',
	'marketing.features.extract.body':
		'Déposez un PDF ou une photo. L’IA lit chaque champ et chaque ligne, et indique son degré de certitude pour chacun : votre équipe ne vérifie que ce qui doit l’être.',
	'marketing.features.approve.title': 'Circuits de validation',
	'marketing.features.approve.body':
		'Orientez les factures selon le montant, le fournisseur ou le compte comptable, sans écrire une ligne de code. Séparation des tâches et piste d’audit complète sont intégrées, et les valideurs approuvent dans l’application, par e-mail ou sur mobile, avec des alertes Slack et Microsoft Teams.',
	'marketing.features.match.title': 'Rapprochement à 2 et 3 voies',
	'marketing.features.match.body':
		'Les factures sont rapprochées des bons de commande et des réceptions, selon les tolérances que vous fixez. Les écarts arrivent dans la file des exceptions, pas dans votre boîte mail.',
	'marketing.features.erp.title': 'Synchronisation ERP dans les deux sens',
	'marketing.features.erp.body':
		'Les factures approuvées sont comptabilisées dans NetSuite ou Dynamics 365 Business Central, ou dans d’autres logiciels comptables via Merge.dev. Le statut de paiement remonte, et votre ERP reste la référence.',
	'marketing.features.card.title': 'Paiement par carte virtuelle',
	'marketing.features.card.body':
		'Réglez chaque facture avec sa propre carte virtuelle à usage unique, émise via Lithic ou Nium, et obtenez une remise typique de 1–2 % sur les paiements aux fournisseurs qui acceptent la carte.',
	'marketing.features.exceptions.title': 'File des exceptions',
	'marketing.features.exceptions.body':
		'Doublons, soupçons de fraude, dépassements de montant et fournisseurs non vérifiés sont signalés, attribués et traités dans une seule file — sans fouiller vos e-mails. Toute modification des coordonnées bancaires d’un fournisseur attend la validation d’une seconde personne, et chaque modification est journalisée. Une fois validée, les factures approuvées et non payées de ce fournisseur sont bloquées pour vérification avant paiement.',

	'marketing.how.eyebrow': 'Fonctionnement',
	'marketing.how.heading': 'De la facture au grand livre, en trois étapes.',
	'marketing.how.capture.title': 'Saisir',
	'marketing.how.capture.body':
		'Transférez vos factures par e-mail, importez-les, glissez-les ou prenez-les en photo dans l’application mobile. PDF, images et documents papier numérisés sont acceptés.',
	'marketing.how.route.title': 'Lire et orienter',
	'marketing.how.route.body':
		'L’IA repère le fournisseur, le montant, le compte et les lignes. Votre circuit envoie la facture au bon valideur, automatiquement.',
	'marketing.how.pay.title': 'Payer et synchroniser',
	'marketing.how.pay.body':
		'Les factures approuvées sont comptabilisées dans votre ERP et programmées au paiement par ACH, virement, chèque ou carte virtuelle.',

	'marketing.tally.eyebrow': 'Pourquoi les équipes changent',
	'marketing.tally.heading': 'Conçu pour la finance, pas seulement vendu à la finance.',
	'marketing.tally.lede':
		'L’Échiquier anglais réglait une dette avec une taille : un bâton entaillé, fendu en deux, une moitié pour chaque partie — la dette était soldée quand les deux moitiés concordaient. C’est toujours le même travail : la facture face au bon de commande, le paiement face au relevé. Tout ici existe pour que les deux moitiés concordent.',
	'marketing.tally.alt':
		'Un bâton de taille doré et entaillé, fendu dans sa longueur en deux moitiés dont les entailles se correspondent.',
	'marketing.diff.ai.title': 'Une IA que vous maîtrisez',
	'marketing.diff.ai.body':
		'Utilisez notre IA intégrée, ou connectez votre propre compte Claude, OpenAI ou AWS Textract, selon vos propres règles de conservation des données. Si vos factures ne doivent jamais quitter vos serveurs, faites-y tourner l’IA avec Ollama.',
	'marketing.diff.connect.title': 'S’intègre à vos systèmes actuels',
	'marketing.diff.connect.body':
		'Votre ERP, votre banque, votre émetteur de cartes et votre messagerie restent en place : FeohLedger se connecte à chacun d’eux. Si vous changez de prestataire plus tard, vos règles de validation et votre historique restent intacts.',
	'marketing.diff.cards.title': 'Des cartes qui vous rapportent',
	'marketing.diff.cards.body':
		'Les paiements par carte virtuelle via Lithic ou Nium rapportent une remise typique de 1–2 %. Si {monthly} de factures par mois passaient par carte, cela ferait revenir {low} à {high} par an dans votre budget.',
	'marketing.diff.cards.note':
		'Exemple indicatif. La remise dépend du taux négocié, de la part des dépenses réglée par carte et des fournisseurs qui l’acceptent.',
	'marketing.diff.mobile.title': 'Le mobile sans compromis',
	'marketing.diff.mobile.body':
		'Applications natives iOS et Android avec capture par l’appareil photo, connexion biométrique, validation d’un geste et mode hors ligne. Vos valideurs débloquent la comptabilité fournisseurs depuis un salon d’aéroport.',

	'marketing.final.heading': 'Votre espace de travail, prêt en quelques minutes.',
	'marketing.final.body':
		'Choisissez l’adresse de votre espace de travail, confirmez votre e-mail, puis définissez votre mot de passe grâce au lien que nous vous envoyons. L’offre Free se passe de carte bancaire, de contrat et de rendez-vous commercial.',

	'marketing.footer.label': 'Pied de page',
	'marketing.footer.copyright': '© {year} {product}.',

	'marketing.findWorkspace.pageTitle': 'Connexion — {product}',
	'marketing.findWorkspace.heading': 'Connectez-vous à votre espace de travail',
	'marketing.findWorkspace.subtitle':
		'Chaque entreprise se connecte à l’adresse de son propre espace de travail. Saisissez la vôtre et nous vous conduirons à sa page de connexion.',
	'marketing.findWorkspace.subtitleErpConnect':
		"Pour connecter {erp} à {product}, saisissez l’adresse de votre espace de travail. Nous vous conduirons à sa page de connexion, puis aux paramètres du système comptable.",
	'marketing.findWorkspace.label': 'Adresse de l’espace de travail',
	'marketing.findWorkspace.hint':
		'Elle figure dans votre e-mail de bienvenue, et dans le lien de chaque e-mail envoyé par votre espace de travail.',
	'marketing.findWorkspace.submit': 'Continuer',
	'marketing.findWorkspace.going': 'Ouverture de {host}…',
	'marketing.findWorkspace.problem.empty': 'Saisissez l’adresse de votre espace de travail.',
	'marketing.findWorkspace.problem.startLetter': 'L’adresse d’un espace de travail commence par une lettre.',
	'marketing.findWorkspace.problem.characters':
		'Saisissez seulement la première partie de l’adresse : lettres minuscules, chiffres et traits d’union.',
	'marketing.findWorkspace.problem.tooShort': 'L’adresse d’un espace de travail compte au moins 3 caractères.',
	'marketing.findWorkspace.problem.tooLong': 'L’adresse d’un espace de travail compte au plus 30 caractères.',
	'marketing.findWorkspace.problem.endHyphen':
		'L’adresse d’un espace de travail ne peut pas se terminer par un trait d’union.',
	'marketing.findWorkspace.problem.doubleHyphen':
		'L’adresse d’un espace de travail ne peut pas contenir deux traits d’union à la suite.',
	'marketing.findWorkspace.ownDomain': 'Cela ressemble à l’adresse propre de votre entreprise. {link}',
	'marketing.findWorkspace.ownDomainLink': 'Se connecter sur {host}',
	'marketing.findWorkspace.configError':
		'Impossible de charger les informations de connexion. Vérifiez votre connexion et réessayez.',
	'marketing.findWorkspace.retry': 'Réessayer',
	'marketing.findWorkspace.lost':
		'Vous ne la trouvez pas ? Demandez à un collègue qui se connecte déjà : l’adresse figure dans la barre d’adresse de son navigateur.',
	'marketing.findWorkspace.noWorkspace': 'Nouveau sur {product} ? {create}',
	'marketing.findWorkspace.panelHeading': 'Pourquoi nous demandons l’adresse',
	'marketing.findWorkspace.panelBody':
		"Chaque entreprise dispose de son propre espace de travail, avec sa propre connexion. Cette page n’indique jamais à quel espace de travail appartient une adresse e-mail : si vous avez oublié le vôtre, nous l’envoyons à cette adresse, et personne ne peut donc se servir de cette page pour savoir où travaille quelqu’un.",
	'marketing.findWorkspace.lookup.heading': "Vous avez oublié l’adresse de votre espace de travail ?",
	'marketing.findWorkspace.lookup.intro': "Saisissez l’adresse e-mail avec laquelle vous vous connectez. Si elle correspond à un compte, nous lui envoyons un lien vers la page de connexion de son espace de travail.",
	'marketing.findWorkspace.lookup.label': "Adresse e-mail",
	'marketing.findWorkspace.lookup.submit': "M’envoyer l’adresse de mon espace de travail",
	'marketing.findWorkspace.lookup.sending': "Envoi…",
	'marketing.findWorkspace.lookup.invalid': "Saisissez une adresse e-mail valide.",
	'marketing.findWorkspace.lookup.failed': "Nous n’avons pas pu l’envoyer. Vérifiez votre connexion et réessayez.",
	'marketing.findWorkspace.lookup.sentHeading': "Consultez votre messagerie",
	'marketing.findWorkspace.lookup.sent': "Si {email} correspond à un compte, nous lui avons envoyé un lien vers la page de connexion de son espace de travail. Cela peut prendre quelques minutes — pensez à vérifier vos courriers indésirables.",
	'marketing.findWorkspace.lookup.again': "Utiliser une autre adresse",
	'marketing.footer.findWorkspace': "Espace de travail oublié ?",

	'marketing.erpDisconnected.pageTitle': "{erp} déconnecté — {product}",
	'marketing.erpDisconnected.heading': "{erp} est déconnecté de {product}",
	'marketing.erpDisconnected.what': "Votre entreprise {erp} n’est plus connectée à {product}. {product} ne peut plus y lire les comptes, les fournisseurs ni les paiements, ni y envoyer de factures.",
	'marketing.erpDisconnected.kept': "Rien n’a été supprimé. Les factures que {product} a déjà envoyées restent dans {erp}, et vos factures, fournisseurs et approbations restent dans {product}. L’envoi d’une facture vers {erp} ne fonctionnera qu’une fois la connexion rétablie.",
	'marketing.erpDisconnected.againHeading': "Vouliez-vous vous déconnecter ?",
	'marketing.erpDisconnected.again': "Sinon, un administrateur de l’espace de travail peut rétablir la connexion : connectez-vous à votre espace de travail et connectez {erp} sous {nav}.",
	'marketing.erpDisconnected.reconnect': "Reconnecter {erp}",
	'marketing.erpDisconnected.home': "Aller sur {product}",
	'marketing.erpDisconnected.support': "Des questions ? Écrivez à {mail}.",
	'marketing.footer.androidApp': "Application Android",
	'marketing.download.pageTitle': "{product} pour Android",
	'marketing.download.heading': "{product} pour Android",
	'marketing.download.lede': "Approuvez les factures, traitez les exceptions et suivez les paiements depuis votre téléphone. L’application arrive bientôt sur Google Play ; en attendant, installez-la depuis cette page.",
	'marketing.download.loading': "Recherche de la dernière version…",
	'marketing.download.loadFailed': "Impossible de vérifier la dernière version.",
	'marketing.download.none': "L’application Android n’est pas encore disponible au téléchargement. Revenez bientôt.",
	'marketing.download.version': "Version {version}",
	'marketing.download.button': "Télécharger pour Android (APK)",
	'marketing.download.shaLabel': "Somme de contrôle SHA-256",
	'marketing.download.shaHint': "Pour vérifier que le fichier est bien celui que nous avons publié, comparez cette valeur au SHA-256 du fichier téléchargé.",
	'marketing.download.installHeading': "Installation",
	'marketing.download.step.open': "Sur votre téléphone Android, ouvrez cette page dans votre navigateur et appuyez sur Télécharger.",
	'marketing.download.step.allow': "Ouvrez le fichier téléchargé. Android demande si votre navigateur peut installer des applications : appuyez sur Paramètres, activez « Autoriser cette source », puis revenez en arrière.",
	'marketing.download.step.warning': "Android signale que l’application ne vient pas de Google Play, et Play Protect peut proposer de l’analyser. {product} est signée par nous : appuyez sur Installer.",
	'marketing.download.step.signIn': "Ouvrez {product} et connectez-vous avec l’adresse de votre espace de travail.",
	'marketing.download.updatesHeading': "Mises à jour",
	'marketing.download.updates': "{product} vous prévient quand une nouvelle version est disponible et vous ramène sur cette page. La version Google Play est signée avec la même clé : une fois publiée, elle s’installe par-dessus celle-ci sans désinstallation.",
	'marketing.download.iphoneHeading': "iPhone",
	'marketing.download.iphone': "{product} pour iPhone arrive sur l’App Store.",
	'marketing.download.privacy': "Cliquer sur le bouton de téléchargement télécharge l’application depuis GitHub, qui héberge le fichier ; GitHub voit alors votre adresse IP. Tant que vous ne cliquez pas, cette page ne contacte pas GitHub.",
	'marketing.download.home': "Aller sur {product}",

	// ── Public website pages (docs/decisions.md §711) ───────────────────
	"marketing.footer.bookkeepingFirms": "Pour les cabinets comptables",
	"marketing.footer.multiClient": "Fournisseurs multi-clients",
	"marketing.footer.emailApproval": "Approuver les factures par e-mail",
	"marketing.seo.homeTitle": "FeohLedger — Logiciel d’automatisation de la comptabilité fournisseurs",
	"marketing.seo.homeDescription": "L’IA lit vos factures, les approbations suivent vos règles et les factures approuvées sont comptabilisées dans QuickBooks Online, Xero et vos autres logiciels comptables. Des forfaits mensuels fixes, utilisateurs illimités.",
	"marketing.seo.pricingTitle": "Tarifs — FeohLedger, logiciel de comptabilité fournisseurs",
	"marketing.seo.pricingDescription": "Des forfaits mensuels fixes par espace de travail, utilisateurs illimités, à commencer par un forfait gratuit. Voyez ce que comprend chaque forfait et ce qui se passe au-delà de son quota de factures lues par l’IA.",
	"marketing.pricingPage.heading": "Tarifs du logiciel de comptabilité fournisseurs",
	"marketing.pricingPage.lede": "Chaque forfait est un prix mensuel fixe par espace de travail, utilisateurs illimités. Commencez gratuitement et changez de forfait quand il vous en faut plus.",
	"marketing.landingPage.englishOnly": "Cette page est en anglais.",
	"marketing.landingPage.questions": "Questions",
	"marketing.landingPage.related": "À lire ensuite"
} satisfies MarketingMessages;
