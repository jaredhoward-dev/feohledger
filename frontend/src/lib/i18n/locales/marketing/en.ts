// English marketing slice: the apex landing page (`Landing`, `HeroPipeline`,
// `AdapterRail`), the apex "find your workspace" page, the QuickBooks
// disconnect page (decisions §692) and the Android download page (§707).
// Only those public pages
// render these, so they ship as their own chunk per locale rather than
// in the catalogue every signed-in page downloads (decisions §261, §300). The
// pricing grid's `marketing.pricing.*` keys stay in the main catalogue.
// Lazy in English too: `Landing` awaits the slice before it draws, and
// /find-workspace's `+layout.ts` loads it before the page renders.
//
// Every figure in this copy is substantiated in docs/marketing-substantiation.md
// — change a number here and its row there in the same commit. Provider names
// are proper nouns and stay as written in every locale, one name per provider.
export const enMarketing = {
	// ── Header (Landing.svelte) ─────────────────────────────────────────
	'marketing.nav.label': 'Main',
	'marketing.nav.features': 'Features',
	'marketing.nav.how': 'How it works',
	'marketing.nav.pricing': 'Pricing',
	'marketing.nav.signIn': 'Sign in',
	'marketing.nav.menu': 'Menu',
	// The one signup label, everywhere on the page; `ctaShort` is its narrow-
	// header form (issue #635 finding 29).
	'marketing.cta.create': 'Create workspace',
	'marketing.cta.short': 'Start free',

	// ── Hero ────────────────────────────────────────────────────────────
	'marketing.hero.eyebrow': 'Accounts payable, automated',
	'marketing.hero.title': 'AP automation your finance team',
	'marketing.hero.titleAccent': 'will actually use.',
	'marketing.hero.lede':
		'From invoice to payment in minutes, not days. AI reads your invoices, approvals follow your rules, and approved bills post to your ERP — with a typical 1–2% rebate on payments to vendors that accept card.',
	'marketing.hero.secondary': 'See how it works',
	'marketing.hero.subNote': 'Free to start · No credit card · Self-service signup',

	// ── Hero illustration (HeroPipeline.svelte; aria-hidden, so read by no
	//    screen reader — but seen in the visitor's language) ─────────────
	'marketing.demo.status': 'Ready for review',
	'marketing.demo.matched': '3-way matched',
	'marketing.demo.vendor': 'Vendor',
	'marketing.demo.invoiceNo': 'Invoice no.',
	'marketing.demo.amount': 'Amount',
	'marketing.demo.due': 'Due',
	'marketing.demo.glCode': 'GL code',
	'marketing.demo.glName': 'Cost of goods',
	'marketing.demo.stamp': 'Approved · Paid by virtual card',
	'marketing.demo.stage.capture': 'Capture',
	'marketing.demo.stage.extract': 'Read',
	'marketing.demo.stage.approve': 'Approve',
	'marketing.demo.stage.pay': 'Pay',

	// ── Integrations row (AdapterRail.svelte) ───────────────────────────
	'marketing.adapters.heading': 'Built-in integrations',

	// ── Stats ───────────────────────────────────────────────────────────
	'marketing.stats.rails': 'payment rails, ACH to CHAPS',
	'marketing.stats.stepTypes': 'workflow step types',
	'marketing.stats.languages': 'interface languages',
	'marketing.stats.rebateValue': '1–2%',
	'marketing.stats.rebate': 'typical rebate where vendors accept card',

	// ── Features ────────────────────────────────────────────────────────
	'marketing.features.eyebrow': 'Everything you need',
	'marketing.features.heading': 'One platform, from capture to payment.',
	'marketing.features.lede':
		'Most teams piece together invoice capture, approvals, matching and ERP posting from four different tools. FeohLedger does all of it in one place, and works with the systems you already run.',
	'marketing.features.extract.title': 'AI invoice reading',
	'marketing.features.extract.body':
		'Drop in a PDF or a photo. AI reads every field and line item and shows how sure it is of each one, so your team checks only what needs checking.',
	'marketing.features.approve.title': 'Approval workflows',
	'marketing.features.approve.body':
		'Route invoices by amount, vendor or GL code — no code to write. Segregation of duties and a full audit trail are built in, and approvers sign off in the app, from email or on mobile, with Slack and Microsoft Teams alerts.',
	'marketing.features.match.title': '2-way and 3-way PO matching',
	'marketing.features.match.body':
		'Invoices are matched against purchase orders and goods receipts, within the tolerances you set. Mismatches go to the exception queue, not your inbox.',
	'marketing.features.erp.title': 'Two-way ERP sync',
	'marketing.features.erp.body':
		'Approved invoices post to NetSuite or Dynamics 365 Business Central, or to other accounting systems through Merge.dev. Payment status comes back, so your ERP stays the system of record.',
	'marketing.features.card.title': 'Virtual card payments',
	'marketing.features.card.body':
		'Pay each invoice with its own single-use virtual card, issued through Lithic or Nium, and earn a typical 1–2% rebate on payments to vendors that accept card.',
	'marketing.features.exceptions.title': 'Exception queue',
	'marketing.features.exceptions.body':
		"Duplicates, fraud flags, amounts over limit and unverified vendors are flagged, assigned and resolved in one queue — no digging through email. A change to a vendor's bank details waits for a second person to approve it, and every change is logged. Once it's approved, that vendor's unpaid approved invoices are held for a check before payment.",

	// ── How it works ────────────────────────────────────────────────────
	'marketing.how.eyebrow': 'How it works',
	'marketing.how.heading': 'Invoice to ledger, in three steps.',
	'marketing.how.capture.title': 'Capture',
	'marketing.how.capture.body':
		'Forward invoices by email, upload or drag them in, or take a photo in the mobile app. PDFs, images and scanned paper all work.',
	'marketing.how.route.title': 'Read and route',
	'marketing.how.route.body':
		'AI picks out the vendor, amount, GL code and line items. Your workflow sends the invoice to the right approver automatically.',
	'marketing.how.pay.title': 'Pay and sync',
	'marketing.how.pay.body':
		'Approved invoices post to your ERP and are scheduled for payment by ACH, wire, check or virtual card.',

	// ── Why teams switch (the tally section) ────────────────────────────
	'marketing.tally.eyebrow': 'Why teams switch',
	'marketing.tally.heading': 'Built for finance, not marketed at them.',
	'marketing.tally.lede':
		'The Exchequer settled a debt by notching a stick, splitting it, and giving each party half — the debt was paid when the halves matched. That is still the job: an invoice against a purchase order, a payment against a statement. Everything here exists to make the halves meet.',
	'marketing.tally.alt':
		'A notched gold tally stick split lengthwise into two halves, the notches on each half lining up with the other.',
	'marketing.diff.ai.title': 'AI you control',
	'marketing.diff.ai.body':
		'Use our built-in AI, or connect your own Claude, OpenAI or AWS Textract account under your own data-retention terms. If invoices must never leave your servers, run the AI there with Ollama.',
	'marketing.diff.connect.title': 'Works with what you already run',
	'marketing.diff.connect.body':
		'Your ERP, bank, card issuer and email stay where they are — FeohLedger connects to each of them. Change one of those providers later and your approval rules and history stay put.',
	'marketing.diff.cards.title': 'Cards that pay you back',
	'marketing.diff.cards.body':
		'Virtual card payments through Lithic or Nium earn a typical 1–2% rebate. If {monthly} a month of invoices moved to card, that would return {low}–{high} a year to your budget.',
	'marketing.diff.cards.note':
		'Illustrative. Rebates depend on your negotiated rate, how much spend moves to card, and which vendors accept it.',
	'marketing.diff.mobile.title': 'Mobile without compromise',
	'marketing.diff.mobile.body':
		'Native iOS and Android apps with camera capture, biometric sign-in, swipe-to-approve and offline mode. Approvers can clear the queue from an airport lounge.',

	// ── Closing call to action ──────────────────────────────────────────
	'marketing.final.heading': 'Set up your workspace in minutes.',
	'marketing.final.body':
		'Choose your workspace address, confirm your email, then set your password from the link we send you. The Free plan needs no card, no contract and no sales call.',

	// ── Footer ──────────────────────────────────────────────────────────
	'marketing.footer.label': 'Footer',
	'marketing.footer.copyright': '© {year} {product}.',

	// ── Find your workspace (routes/find-workspace) ─────────────────────
	'marketing.findWorkspace.pageTitle': 'Sign in — {product}',
	'marketing.findWorkspace.heading': 'Sign in to your workspace',
	'marketing.findWorkspace.subtitle':
		'Each company signs in at its own workspace address. Enter yours and we will take you to its sign-in page.',
	'marketing.findWorkspace.subtitleErpConnect':
		"To connect {erp} to {product}, enter your workspace address. We will take you to its sign-in page, then to its accounting-system settings.",
	'marketing.findWorkspace.label': 'Workspace address',
	'marketing.findWorkspace.hint':
		'It is in your welcome email, and in the link of any email your workspace has sent you.',
	'marketing.findWorkspace.submit': 'Continue',
	'marketing.findWorkspace.going': 'Opening {host}…',
	'marketing.findWorkspace.problem.empty': 'Enter your workspace address.',
	'marketing.findWorkspace.problem.startLetter': 'A workspace address starts with a letter.',
	'marketing.findWorkspace.problem.characters':
		'Use only the first part of the address — lowercase letters, digits and hyphens.',
	'marketing.findWorkspace.problem.tooShort': 'A workspace address is at least 3 characters.',
	'marketing.findWorkspace.problem.tooLong': 'A workspace address is at most 30 characters.',
	'marketing.findWorkspace.problem.endHyphen': "A workspace address can't end with a hyphen.",
	'marketing.findWorkspace.problem.doubleHyphen': "A workspace address can't contain two hyphens in a row.",
	'marketing.findWorkspace.ownDomain': 'That looks like your company\'s own address. {link}',
	'marketing.findWorkspace.ownDomainLink': 'Sign in at {host}',
	'marketing.findWorkspace.configError':
		"We couldn't load the sign-in details. Check your connection and try again.",
	'marketing.findWorkspace.retry': 'Try again',
	'marketing.findWorkspace.lost':
		"Can't find it? Ask a colleague who already signs in — the address is in their browser's address bar.",
	'marketing.findWorkspace.noWorkspace': 'New to {product}? {create}',
	'marketing.findWorkspace.panelHeading': 'Why we ask for the address',
	'marketing.findWorkspace.panelBody':
		"Every company has its own workspace, with its own sign-in. This page never shows which workspace an email address belongs to: if you've forgotten yours, we email it to that address, so nobody can use this page to find out where someone works.",
	'marketing.findWorkspace.lookup.heading': "Forgot your workspace address?",
	'marketing.findWorkspace.lookup.intro': "Enter the email address you sign in with. If it has an account, we'll email it a link to its workspace's sign-in page.",
	'marketing.findWorkspace.lookup.label': "Email address",
	'marketing.findWorkspace.lookup.submit': "Email me my workspace address",
	'marketing.findWorkspace.lookup.sending': "Sending…",
	'marketing.findWorkspace.lookup.invalid': "Enter a valid email address.",
	'marketing.findWorkspace.lookup.failed': "We couldn't send that. Check your connection and try again.",
	'marketing.findWorkspace.lookup.sentHeading': "Check your email",
	'marketing.findWorkspace.lookup.sent': "If {email} has an account, we've emailed it a link to its workspace's sign-in page. It can take a few minutes — check your spam folder too.",
	'marketing.findWorkspace.lookup.again': "Use a different address",
	'marketing.footer.findWorkspace': "Forgot your workspace?",

	// ── ERP disconnected (routes/erp/quickbooks/disconnected, decisions §692) ──
	'marketing.erpDisconnected.pageTitle': "{erp} disconnected — {product}",
	'marketing.erpDisconnected.heading': "{erp} is disconnected from {product}",
	'marketing.erpDisconnected.what': "Your {erp} company is no longer connected to {product}. {product} can no longer read accounts, vendors or payments from it, or send bills to it.",
	'marketing.erpDisconnected.kept': "Nothing was deleted. Bills {product} already sent stay in {erp}, and your invoices, vendors and approvals stay in {product}. Sending an invoice to {erp} will not work until it is connected again.",
	'marketing.erpDisconnected.againHeading': "Did you mean to disconnect?",
	'marketing.erpDisconnected.again': "If not, a workspace admin can connect it again: sign in to your workspace and connect {erp} under {nav}.",
	'marketing.erpDisconnected.reconnect': "Connect {erp} again",
	'marketing.erpDisconnected.home': "Go to {product}",
	'marketing.erpDisconnected.support': "Questions? Email {mail}.",

	// ── Android download (routes/download, decisions §707) ──────────────
	'marketing.footer.androidApp': "Android app",
	'marketing.download.pageTitle': "{product} for Android",
	'marketing.download.heading': "{product} for Android",
	'marketing.download.lede': "Approve invoices, clear exceptions and check payments from your phone. The app is on its way to Google Play; until it is there, install it from this page.",
	'marketing.download.loading': "Checking for the latest version…",
	'marketing.download.loadFailed': "The latest version could not be checked.",
	'marketing.download.none': "The Android app is not available to download yet. Check back soon.",
	'marketing.download.version': "Version {version}",
	'marketing.download.button': "Download for Android (APK)",
	'marketing.download.shaLabel': "SHA-256 checksum",
	'marketing.download.shaHint': "To check the file is the one we published, compare this with the SHA-256 of the file you downloaded.",
	'marketing.download.installHeading': "Installing it",
	'marketing.download.step.open': "On your Android phone, open this page in your browser and tap Download.",
	'marketing.download.step.allow': "Open the downloaded file. Android asks whether your browser may install apps: tap Settings, turn on Allow from this source, then go back.",
	'marketing.download.step.warning': "Android warns that the app does not come from Google Play, and Play Protect may offer to scan it. {product} is signed by us: tap Install.",
	'marketing.download.step.signIn': "Open {product} and sign in with your workspace address.",
	'marketing.download.updatesHeading': "Updates",
	'marketing.download.updates': "{product} tells you when a newer version is out and brings you back to this page. The Google Play version is signed with the same key, so once it is listed it installs over this one without uninstalling.",
	'marketing.download.iphoneHeading': "iPhone",
	'marketing.download.iphone': "{product} for iPhone is coming to the App Store.",
	'marketing.download.privacy': "Clicking the download button downloads the app from GitHub, which hosts the file, so GitHub sees your IP address. Until you click it, this page does not contact GitHub.",
	'marketing.download.home': "Go to {product}",

	// ── Public website pages (docs/decisions.md §711) ───────────────────
	// The footer links to the landing pages, the home and pricing pages' own
	// <title> and meta description, and the landing pages' chrome. The landing
	// copy itself is English-only, in lib/marketing/landingPages.ts.
	"marketing.footer.bookkeepingFirms": "For bookkeeping firms",
	"marketing.footer.multiClient": "Multi-client AP",
	"marketing.footer.emailApproval": "Approve bills by email",
	"marketing.seo.homeTitle": "FeohLedger — Accounts payable automation software",
	"marketing.seo.homeDescription": "AI reads your invoices, approvals follow your rules, and approved bills post to QuickBooks Online, Xero and the other accounting systems you use. Flat monthly plans with unlimited users.",
	"marketing.seo.pricingTitle": "Pricing — FeohLedger accounts payable software",
	"marketing.seo.pricingDescription": "Flat monthly plans per workspace with unlimited users, starting with a Free plan. See what each plan includes and what happens past its allowance of AI-read invoices.",
	"marketing.pricingPage.heading": "Accounts payable software pricing",
	"marketing.pricingPage.lede": "Every plan is a flat monthly price per workspace, with unlimited users. Start free, and upgrade when you need more.",
	"marketing.landingPage.englishOnly": "This page is in English.",
	"marketing.landingPage.questions": "Questions",
	"marketing.landingPage.related": "Read next"
};
