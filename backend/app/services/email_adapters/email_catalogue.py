"""Per-locale catalogue for outbound transactional email copy.

This is the **server-side** i18n surface — the language we *email a person in*,
keyed to a DB-synced ``locale`` preference on ``User`` / ``VendorUser`` (see
``docs/notifications.md`` § Localized email). It is deliberately SEPARATE from
the frontend's per-device UI locale picker (``frontend/src/lib/i18n/``): the
DB ``locale`` is an account-level "what language to email this person" setting,
and is NEVER read back to drive in-app UI.

Design contract (enforced by ``tests/test_email_catalogue.py``):

- **English (``en``) is the always-present fallback.** Every key exists in the
  English dict; a non-English catalogue may translate a subset, and any missing
  key resolves to the English string — never a crash, never an empty string.
- **An unknown / unsupported locale falls back to English.** ``normalize_locale``
  maps anything not in ``SUPPORTED_EMAIL_LOCALES`` (and ``None``) to ``"en"``.
- **Only copy is localized.** Deep links, brand chrome (handled by the adapter's
  ``apply_brand`` path), money amounts, invoice numbers, and vendor names are
  locale-INDEPENDENT — they're interpolated as ``{placeholder}`` tokens, so a
  translation can reorder them but can't drop or distort them.
- **Placeholder-faithful.** Every locale's value for a key carries exactly the
  same ``{placeholder}`` token set as the English value (parity test asserts it).

The catalogue is intentionally PII-free in its *templates*: the strings only
carry neutral structural copy. Callers interpolate PII-free context (invoice
number, vendor name, amount + currency, deep links) — never bank details, tax
IDs, or full addresses (see ``notification_templates`` for the same rule).
"""

from __future__ import annotations

import logging

logger = logging.getLogger(__name__)

# The same six-locale starter set the web + mobile catalogues ship (see
# frontend/src/lib/i18n/). Adding a locale here = add it to this tuple + add its
# (partial-or-full) dict to ``_CATALOGUE``; missing keys fall back to English.
SUPPORTED_EMAIL_LOCALES: tuple[str, ...] = ("en", "de", "fr", "es", "pt-BR", "ja")
DEFAULT_LOCALE = "en"

# Exact-match map plus a base-language fallback (e.g. "pt" → "pt-BR", "de-AT" →
# "de") so a slightly-off locale string still lands on the nearest catalogue
# rather than English. Kept tiny + pure — no Babel/CLDR dependency.
_EXACT = {loc.lower(): loc for loc in SUPPORTED_EMAIL_LOCALES}
_BASE = {
    "en": "en",
    "de": "de",
    "fr": "fr",
    "es": "es",
    "pt": "pt-BR",
    "ja": "ja",
}


def normalize_locale(locale: str | None) -> str:
    """Resolve an arbitrary locale string to a supported catalogue locale.

    ``None`` / empty / unknown → ``"en"``. Case-insensitive; accepts ``pt-br``,
    ``PT_BR`` etc. and a base-language fallback (``de-AT`` → ``de``). Never
    raises — a bad value can't break email rendering.
    """
    if not locale:
        return DEFAULT_LOCALE
    raw = str(locale).strip().replace("_", "-")
    if not raw:
        return DEFAULT_LOCALE
    if raw.lower() in _EXACT:
        return _EXACT[raw.lower()]
    base = raw.split("-", 1)[0].lower()
    return _BASE.get(base, DEFAULT_LOCALE)


def is_supported_locale(locale: str | None) -> bool:
    """True only when ``locale`` exactly names a supported catalogue locale.

    Used by the set-locale endpoints to REJECT an unknown value (so the stored
    preference is always a known locale), distinct from ``normalize_locale``
    which silently coerces for rendering.
    """
    return bool(locale) and str(locale) in SUPPORTED_EMAIL_LOCALES


# Message keys. Grouped by the email surface that consumes them. Every key MUST
# exist in the English dict below; the parity test enforces the full set across
# every locale (with English fallback for untranslated keys).
#
# Convention: ``<surface>.<event>.<subject|body>``. Bodies are multi-line
# plaintext; HTML wrappers live at the call site (the brand chrome is applied by
# the adapter). ``{placeholder}`` tokens are filled by the caller and are
# locale-independent.

# --- English source of truth -------------------------------------------------
_EN: dict[str, str] = {
    # Invoice lifecycle notifications (employee + vendor). ``{ref}`` is the
    # PII-free ``notif.invoice.ref`` reference and ``{money}`` the
    # ``notif.invoice.money`` fragment (or ""), both rendered in the
    # recipient's locale by ``notification_templates.render``.
    "notif.invoice_assigned.title": "{ref} assigned to you for review",
    "notif.invoice_assigned.body": "{ref}{money} has been assigned to you for review.",
    "notif.invoice_approved.title": "{ref} was approved",
    "notif.invoice_approved.body": "{ref}{money} has been approved.",
    "notif.invoice_rejected.title": "{ref} was rejected",
    "notif.invoice_rejected.body": "{ref}{money} was rejected.",
    "notif.invoice_rejected.reason": " Reason: {reason}",
    "notif.invoice_paid.title": "{ref} was paid",
    "notif.invoice_paid.body": "{ref}{money} has been marked paid.",
    "notif.chat_message.title": "New message on {ref}",
    "notif.chat_message.body": "A new message was posted on {ref}.",
    "notif.chat_message.note": " ({note})",
    # ``{amount}`` is the figure with its code (or bare when the invoice records
    # none), formatted exactly off the Decimal and the same in every locale.
    "notif.invoice.ref": "Invoice {number} ({vendor})",
    "notif.invoice.money": " for {amount}",
    "notif.open_invoice.label": "Open invoice",
    "notif.open_invoice.text": "Open the invoice: {url}",
    # Payment-run CFO sign-off (`render_payment_run_*`). ``{run}`` is the run's
    # short id as the Runs tab shows it, ``{amount}`` the run total with its
    # currency code (or the bare figure), ``{count}`` its number of payments.
    "notif.payment_run_awaiting_cfo.title": "Payment run {run} is waiting for your approval",
    "notif.payment_run_awaiting_cfo.body": (
        "A payment run of {amount} is above your workspace's CFO approval threshold. It "
        "cannot be executed until a CFO approves it in Payments → Runs. Payments in the "
        "run: {count}."
    ),
    "notif.payment_run_cfo_approved.title": "Payment run {run} was approved by a CFO",
    "notif.payment_run_cfo_approved.body": (
        "The payment run of {amount} you created was approved by a CFO. It can now be "
        "executed from Payments → Runs. Payments in the run: {count}."
    ),
    # A partner linked this workspace (`render_partner_linked`, decisions §679).
    # ``{partner}`` is the partner workspace's name, ``{workspace}`` this one's.
    "notif.partner_linked.title": "{partner} now manages this workspace",
    "notif.partner_linked.body": (
        "An administrator of {partner} linked this workspace, {workspace}, to "
        "their partner account. They can now change its branding and unlink it. "
        "They cannot see its invoices, vendors or other data unless one of your "
        "administrators adds them as a user. If nobody here expected this, unlink "
        "it by contacting support at {support}, and check who generated a link code in "
        "Settings → Join a partner."
    ),
    # A person's own erasure is deferred by open records (decisions §866):
    # to the workspace's admins, with the date an answer is due.
    # Plural fragments (``.one`` / ``.other``, chosen by
    # ``notification_templates.plural_key``) and a long date, for the
    # erasure-deferred notice (decisions §866).
    "notif.erasure_deferred.records.one": "{count} open record",
    "notif.erasure_deferred.records.other": "{count} open records",
    "notif.erasure_deferred.kinds.one": "{count} kind",
    "notif.erasure_deferred.kinds.other": "{count} kinds",
    "notif.date": "{month} {day}, {year}",
    "notif.month.1": "January",
    "notif.month.2": "February",
    "notif.month.3": "March",
    "notif.month.4": "April",
    "notif.month.5": "May",
    "notif.month.6": "June",
    "notif.month.7": "July",
    "notif.month.8": "August",
    "notif.month.9": "September",
    "notif.month.10": "October",
    "notif.month.11": "November",
    "notif.month.12": "December",
    "notif.erasure_deferred.title": "An erasure request is waiting on open records",
    "notif.erasure_deferred.body": (
        "A person asked on {received} for their account to be erased, and "
        "{records} in this workspace ({kinds}) still name "
        "them, so the erasure is deferred. An answer is due by {due}. Privacy "
        "lists what holds it, with a link to each kind, and lets an "
        "administrator override the deferral."
    ),
    "notif.erasure_extension_undelivered.title": (
        "Tell a person yourself: an extension email did not get through"
    ),
    "notif.erasure_extension_undelivered.body": (
        "The email telling a person that the answer to their erasure request of "
        "{received} is now due by {due} bounced or was reported as spam. Tell them "
        "yourself, with the reason, by {tell_by}. Privacy shows the request and the "
        "reason."
    ),
    "notif.erasure_extension_undelivered.body_late": (
        "The email telling a person that the answer to their erasure request of "
        "{received} is now due by {due} bounced or was reported as spam. They had to "
        "be told, with the reason, by {tell_by}, so tell them yourself now. Privacy "
        "shows the request and the reason."
    ),
    # To the admins: a member's place in workflows went to the owner (decisions
    # §868), and the levels that now name the owner alone (§957).
    "notif.approvals_handed_over.title": "Workflow approvals were handed to the workspace owner",
    "notif.approvals_handed_over.body": (
        "A member named as an approver left or was erased, so the workspace owner now "
        "takes their place in: {workflows}. Workflows shows who each level names now."
    ),
    "notif.approvals_handed_over.body_alone": (
        "A member named as an approver left or was erased, so the workspace owner now "
        "takes their place in: {workflows}. The owner is now the only approver in: "
        "{levels}. An invoice the owner enters there cannot be approved by them, so it "
        "waits until you add another approver on Workflows."
    ),
    "notif.approvals_handed_over.level": "{workflow}, level {number}",
    "notif.approvals_handed_over.step": "{workflow}, approval step",
    "notif.approvals_handed_over.experiment": "{workflow} (A/B test)",
    "notif.approvals_handed_over.separator": "; ",
    # To the person whose own erasure request's answer was extended (decisions
    # §874). ``rights`` is the profile card's text, word for word
    # (``tests/test_erasure_extension_email.py``).
    "erasure_extended.subject": "{workspace} needs more time to answer your deletion request",
    "erasure_extended.body": (
        "On {received} you asked for your account to be deleted. {workspace} has "
        "extended the time to answer your request. An answer is now due by {due}."
    ),
    "erasure_extended.reason": "The reason it gave: “{reason}”",
    "erasure_extended.rights": (
        "Each workspace is the controller of its own records of you, so ask that "
        "workspace for the formal notice. You also have the right to complain to a data "
        "protection supervisory authority."
    ),
    "notif.open_run.label": "Open payment run",
    "notif.open_run.text": "Open the payment run: {url}",
    # Supplier-chat direct portal-link email (AP posted; supplier replies).
    "chat.portal_link.subject": "{org}: new message on invoice {ref}",
    "chat.portal_link.greeting": "Hi {name},",
    "chat.portal_link.body": "{org} posted a new message on invoice {ref}.",
    "chat.portal_link.cta": "View the conversation and reply:",
    # Signup verification email (pre-account; locale optional from the request).
    "signup.verify.subject": "Verify your FeohLedger workspace",
    "signup.verify.greeting": "Hi {name},",
    "signup.verify.body": (
        "Someone (hopefully you) requested to create the '{slug}' workspace on "
        "FeohLedger. Click the link below to confirm and finish setting "
        "up your tenant:"
    ),
    "signup.verify.expiry": (
        "This link expires in 24 hours. If you didn't request this, you can "
        "safely ignore this email."
    ),
    # Welcome email (sent right after tenant provisioning).
    "signup.welcome.subject": "Your FeohLedger workspace '{slug}' is ready",
    "signup.welcome.greeting": "Hi {name},",
    "signup.welcome.body": "Your workspace is live.",
    "signup.welcome.url_label": "URL",
    "signup.welcome.email_label": "Email",
    "signup.welcome.signoff": "Welcome aboard!",
    "signup.welcome.set_password_lead": "Choose a password to finish setting up your account.",
    "signup.welcome.set_password_cta": "Set your password",
    "signup.welcome.set_password_expiry": (
        "This link expires in {hours} hours and works once. If it has expired, use Forgot"
        " password on the sign-in page to get a new one."
    ),
    "signup.welcome.no_link": (
        "To choose your password, use Forgot password on your workspace's sign-in page."
    ),
    "signup.welcome.sign_in_intro": "Once your password is set, sign in here:",
    # Buttons + notes in the HTML layout (`email_adapters.layout`).
    "signup.verify.cta": "Confirm and create workspace",
    "email.layout.open_cta": "Open {product}",
    "email.layout.fallback_link": "Button not working? Paste this link into your browser:",
    # Self-service workspace lookup (`api/workspace_lookup.py`, decisions §518).
    "workspace_lookup.subject": "Your FeohLedger workspace address",
    "workspace_lookup.greeting": "Hi {name},",
    "workspace_lookup.body": (
        "Your account is in the {workspace} workspace. Sign in on its own page:"
    ),
    "workspace_lookup.cta": "Go to your sign-in page",
    "workspace_lookup.body_many": (
        "Your account is in more than one workspace. Each has its own sign-in page:"
    ),
    "workspace_lookup.ignore": (
        "Someone asked us to email the workspace address for this email address. If it "
        "wasn't you, you can ignore this email: nothing about your account has changed."
    ),
    # Supplier contact-email change notice, sent to the OLD address
    # (`api/portal.update_my_company`). Never names the new address.
    "vendor_email_change.subject": "{org}: a change to your supplier contact email was requested",
    "vendor_email_change.body": (
        "Someone signed in to your supplier account with {org} asked to change the "
        "contact email address on it. Nothing changes until {org} approves the request."
    ),
    "vendor_email_change.not_you": (
        "If this wasn't you, contact {org} straight away so they can reject it."
    ),
    "vendor_email_change.body_staff": (
        "{org} received a request to change the contact email address on your supplier "
        "account. Nothing changes until a second person at {org} approves it."
    ),
    "vendor_email_change.not_you_staff": (
        "If you did not ask for this change, contact {org} straight away so they can reject it."
    ),
}

# --- German ------------------------------------------------------------------
_DE: dict[str, str] = {
    "notif.invoice_assigned.title": "{ref} Ihnen zur Prüfung zugewiesen",
    "notif.invoice_assigned.body": "{ref}{money} wurde Ihnen zur Prüfung zugewiesen.",
    "notif.invoice_approved.title": "{ref} wurde genehmigt",
    "notif.invoice_approved.body": "{ref}{money} wurde genehmigt.",
    "notif.invoice_rejected.title": "{ref} wurde abgelehnt",
    "notif.invoice_rejected.body": "{ref}{money} wurde abgelehnt.",
    "notif.invoice_rejected.reason": " Grund: {reason}",
    "notif.invoice_paid.title": "{ref} wurde bezahlt",
    "notif.invoice_paid.body": "{ref}{money} wurde als bezahlt markiert.",
    "notif.chat_message.title": "Neue Nachricht zu {ref}",
    "notif.chat_message.body": "Es wurde eine neue Nachricht zu {ref} gepostet.",
    "notif.chat_message.note": " ({note})",
    "notif.invoice.ref": "Rechnung {number} ({vendor})",
    "notif.invoice.money": " über {amount}",
    "notif.open_invoice.label": "Rechnung öffnen",
    "notif.open_invoice.text": "Rechnung öffnen: {url}",
    "notif.payment_run_awaiting_cfo.title": "Zahlungslauf {run} wartet auf Ihre Freigabe",
    "notif.payment_run_awaiting_cfo.body": (
        "Ein Zahlungslauf über {amount} liegt über dem CFO-Freigabelimit Ihres "
        "Arbeitsbereichs. Er kann erst ausgeführt werden, wenn ein CFO ihn unter "
        "Zahlungen → Läufe freigibt. Zahlungen im Lauf: {count}."
    ),
    "notif.payment_run_cfo_approved.title": "Zahlungslauf {run} wurde von einem CFO freigegeben",
    "notif.payment_run_cfo_approved.body": (
        "Der von Ihnen erstellte Zahlungslauf über {amount} wurde von einem CFO "
        "freigegeben. Er kann jetzt unter Zahlungen → Läufe ausgeführt werden. "
        "Zahlungen im Lauf: {count}."
    ),
    "notif.partner_linked.title": "{partner} verwaltet jetzt diesen Arbeitsbereich",
    "notif.partner_linked.body": (
        "Ein Administrator von {partner} hat diesen Arbeitsbereich, {workspace}, "
        "mit seinem Partnerkonto verknüpft. Er kann jetzt dessen Branding ändern "
        "und die Verknüpfung lösen. Rechnungen, Lieferanten und andere Daten "
        "sieht er nur, wenn einer Ihrer Administratoren ihn als Benutzer "
        "hinzufügt. Wenn das hier niemand erwartet hat, lassen Sie die "
        "Verknüpfung über den Support ({support}) lösen und prüfen Sie unter Einstellungen → "
        "Partner beitreten, wer einen Verknüpfungscode erstellt hat."
    ),
    "notif.erasure_deferred.records.one": "{count} offener Datensatz",
    "notif.erasure_deferred.records.other": "{count} offene Datensätze",
    "notif.erasure_deferred.kinds.one": "{count} Art",
    "notif.erasure_deferred.kinds.other": "{count} Arten",
    "notif.date": "{day}. {month} {year}",
    "notif.month.1": "Januar",
    "notif.month.2": "Februar",
    "notif.month.3": "März",
    "notif.month.4": "April",
    "notif.month.5": "Mai",
    "notif.month.6": "Juni",
    "notif.month.7": "Juli",
    "notif.month.8": "August",
    "notif.month.9": "September",
    "notif.month.10": "Oktober",
    "notif.month.11": "November",
    "notif.month.12": "Dezember",
    "notif.erasure_deferred.title": "Ein Löschantrag wartet auf offene Datensätze",
    "notif.erasure_deferred.body": (
        "Eine Person hat am {received} die Löschung ihres Kontos beantragt, und "
        "{records} in diesem Arbeitsbereich ({kinds}) "
        "nennen sie noch, daher ist die Löschung zurückgestellt. Eine Antwort "
        "ist bis {due} fällig. Datenschutz zeigt, was sie aufhält, mit einem "
        "Link zu jeder Art, und ein Administrator kann die Zurückstellung "
        "aufheben."
    ),
    "notif.erasure_extension_undelivered.title": (
        "Informieren Sie eine Person selbst: E-Mail zur Fristverlängerung kam nicht an"
    ),
    "notif.erasure_extension_undelivered.body": (
        "Die E-Mail, die einer Person mitteilt, dass die Antwort auf ihren "
        "Löschantrag vom {received} nun bis {due} fällig ist, war unzustellbar oder "
        "wurde als Spam gemeldet. Informieren Sie die Person selbst bis {tell_by} und"
        " nennen Sie den Grund. Datenschutz zeigt den Antrag und den Grund."
    ),
    "notif.erasure_extension_undelivered.body_late": (
        "Die E-Mail, die einer Person mitteilt, dass die Antwort auf ihren "
        "Löschantrag vom {received} nun bis {due} fällig ist, war unzustellbar oder "
        "wurde als Spam gemeldet. Die Person musste bis {tell_by} mit dem Grund "
        "informiert werden. Informieren Sie sie deshalb jetzt selbst. Datenschutz "
        "zeigt den Antrag und den Grund."
    ),
    # To the admins: a member's place in workflows went to the owner (decisions
    # §868), and the levels that now name the owner alone (§957).
    "notif.approvals_handed_over.title": (
        "Freigaben in Workflows wurden an den Inhaber des Arbeitsbereichs übergeben"
    ),
    "notif.approvals_handed_over.body": (
        "Ein als Freigebender benanntes Mitglied hat den Arbeitsbereich verlassen oder "
        "wurde gelöscht, daher übernimmt der Inhaber des Arbeitsbereichs seinen Platz in: "
        "{workflows}. Unter Workflows sehen Sie, wen jede Stufe jetzt nennt."
    ),
    "notif.approvals_handed_over.body_alone": (
        "Ein als Freigebender benanntes Mitglied hat den Arbeitsbereich verlassen oder "
        "wurde gelöscht, daher übernimmt der Inhaber des Arbeitsbereichs seinen Platz in: "
        "{workflows}. Der Inhaber ist jetzt der einzige Freigebende in: {levels}. Eine "
        "Rechnung, die der Inhaber dort erfasst, kann er nicht selbst freigeben; sie "
        "wartet, bis Sie unter Workflows einen weiteren Freigebenden hinzufügen."
    ),
    "notif.approvals_handed_over.level": "{workflow}, Stufe {number}",
    "notif.approvals_handed_over.step": "{workflow}, Freigabeschritt",
    "notif.approvals_handed_over.experiment": "{workflow} (A/B-Test)",
    "notif.approvals_handed_over.separator": "; ",
    "erasure_extended.subject": "{workspace} braucht mehr Zeit für Ihren Löschantrag",
    "erasure_extended.body": (
        "Sie haben am {received} die Löschung Ihres Kontos beantragt. {workspace} hat "
        "die Frist für die Antwort auf Ihren Antrag verlängert. Eine Antwort ist nun "
        "bis zum {due} fällig."
    ),
    "erasure_extended.reason": "Der angegebene Grund: „{reason}“",
    "erasure_extended.rights": (
        "Jeder Workspace ist für seine eigenen Daten über Sie verantwortlich. Bitten "
        "Sie daher diesen Workspace um die förmliche Mitteilung. Sie haben außerdem das "
        "Recht, sich bei einer Datenschutz-Aufsichtsbehörde zu beschweren."
    ),
    "notif.open_run.label": "Zahlungslauf öffnen",
    "notif.open_run.text": "Zahlungslauf öffnen: {url}",
    "chat.portal_link.subject": "{org}: neue Nachricht zu Rechnung {ref}",
    "chat.portal_link.greeting": "Hallo {name},",
    "chat.portal_link.body": "{org} hat eine neue Nachricht zu Rechnung {ref} gepostet.",
    "chat.portal_link.cta": "Konversation ansehen und antworten:",
    "signup.verify.subject": "Bestätigen Sie Ihren FeohLedger-Arbeitsbereich",
    "signup.verify.greeting": "Hallo {name},",
    "signup.verify.body": (
        "Jemand (hoffentlich Sie) hat die Erstellung des Arbeitsbereichs '{slug}' "
        "bei FeohLedger angefordert. Klicken Sie auf den Link unten, um zu "
        "bestätigen und die Einrichtung Ihres Mandanten abzuschließen:"
    ),
    "signup.verify.expiry": (
        "Dieser Link läuft in 24 Stunden ab. Falls Sie dies nicht angefordert "
        "haben, können Sie diese E-Mail ignorieren."
    ),
    "signup.welcome.subject": "Ihr FeohLedger-Arbeitsbereich '{slug}' ist bereit",
    "signup.welcome.greeting": "Hallo {name},",
    "signup.welcome.body": "Ihr Arbeitsbereich ist aktiv.",
    "signup.welcome.url_label": "URL",
    "signup.welcome.email_label": "E-Mail",
    "signup.welcome.signoff": "Willkommen an Bord!",
    "signup.welcome.set_password_lead": (
        "Wählen Sie ein Passwort, um die Einrichtung Ihres Kontos abzuschließen."
    ),
    "signup.welcome.set_password_cta": "Passwort festlegen",
    "signup.welcome.set_password_expiry": (
        "Dieser Link läuft in {hours} Stunden ab "
        "und funktioniert nur einmal. Falls er "
        "abgelaufen ist, verwenden Sie „Passwort "
        "vergessen?“ auf der Anmeldeseite, um "
        "einen neuen anzufordern."
    ),
    "signup.welcome.no_link": (
        "Um Ihr Passwort festzulegen, verwenden "
        "Sie „Passwort vergessen?“ auf der "
        "Anmeldeseite Ihres Arbeitsbereichs."
    ),
    "signup.welcome.sign_in_intro": "Sobald Ihr Passwort festgelegt ist, melden Sie sich hier an:",
    "signup.verify.cta": "Bestätigen und Arbeitsbereich erstellen",
    "email.layout.open_cta": "{product} öffnen",
    "email.layout.fallback_link": (
        "Schaltfläche funktioniert nicht? Fügen Sie diesen Link in Ihren Browser ein:"
    ),
    # Self-service workspace lookup (`api/workspace_lookup.py`, decisions §518).
    "workspace_lookup.subject": "Die Adresse Ihres FeohLedger-Arbeitsbereichs",
    "workspace_lookup.greeting": "Hallo {name},",
    "workspace_lookup.body": (
        "Ihr Konto gehört zum Arbeitsbereich {workspace}. Melden Sie sich auf dessen "
        "eigener Seite an:"
    ),
    "workspace_lookup.cta": "Zur Anmeldeseite",
    "workspace_lookup.body_many": (
        "Ihr Konto gehört zu mehreren Arbeitsbereichen. Jeder hat seine eigene Anmeldeseite:"
    ),
    "workspace_lookup.ignore": (
        "Jemand hat uns gebeten, die Adresse des Arbeitsbereichs an diese E-Mail-Adresse "
        "zu senden. Wenn Sie das nicht waren, können Sie diese E-Mail ignorieren: An "
        "Ihrem Konto hat sich nichts geändert."
    ),
    "vendor_email_change.subject": ("{org}: Änderung Ihrer Lieferanten-Kontakt-E-Mail angefordert"),
    "vendor_email_change.body": (
        "Jemand, der in Ihrem Lieferantenkonto bei {org} angemeldet ist, hat beantragt, "
        "die Kontakt-E-Mail-Adresse zu ändern. Es ändert sich nichts, bis {org} den "
        "Antrag genehmigt."
    ),
    "vendor_email_change.not_you": (
        "Wenn Sie das nicht waren, wenden Sie sich umgehend an {org}, damit der Antrag "
        "abgelehnt wird."
    ),
    "vendor_email_change.body_staff": (
        "Bei {org} wurde beantragt, die Kontakt-E-Mail-Adresse Ihres Lieferantenkontos zu "
        "ändern. Es ändert sich nichts, bis eine zweite Person bei {org} den Antrag "
        "genehmigt."
    ),
    "vendor_email_change.not_you_staff": (
        "Wenn Sie diese Änderung nicht veranlasst haben, wenden Sie sich umgehend an "
        "{org}, damit der Antrag abgelehnt wird."
    ),
}

# --- French ------------------------------------------------------------------
_FR: dict[str, str] = {
    "notif.invoice_assigned.title": "{ref} vous a été attribuée pour examen",
    "notif.invoice_assigned.body": "{ref}{money} vous a été attribuée pour examen.",
    "notif.invoice_approved.title": "{ref} a été approuvée",
    "notif.invoice_approved.body": "{ref}{money} a été approuvée.",
    "notif.invoice_rejected.title": "{ref} a été rejetée",
    "notif.invoice_rejected.body": "{ref}{money} a été rejetée.",
    "notif.invoice_rejected.reason": " Motif : {reason}",
    "notif.invoice_paid.title": "{ref} a été payée",
    "notif.invoice_paid.body": "{ref}{money} a été marquée comme payée.",
    "notif.chat_message.title": "Nouveau message sur {ref}",
    "notif.chat_message.body": "Un nouveau message a été publié sur {ref}.",
    "notif.chat_message.note": " ({note})",
    "notif.invoice.ref": "Facture {number} ({vendor})",
    "notif.invoice.money": " de {amount}",
    "notif.open_invoice.label": "Ouvrir la facture",
    "notif.open_invoice.text": "Ouvrir la facture : {url}",
    "notif.payment_run_awaiting_cfo.title": "Le lot de paiements {run} attend votre approbation",
    "notif.payment_run_awaiting_cfo.body": (
        "Un lot de paiements de {amount} dépasse le seuil d'approbation du directeur "
        "financier de votre espace. Il ne peut pas être exécuté tant qu'un directeur "
        "financier ne l'a pas approuvé dans Paiements → Lots. Paiements du lot : {count}."
    ),
    "notif.payment_run_cfo_approved.title": (
        "Le lot de paiements {run} a été approuvé par un directeur financier"
    ),
    "notif.payment_run_cfo_approved.body": (
        "Le lot de paiements de {amount} que vous avez créé a été approuvé par un "
        "directeur financier. Il peut maintenant être exécuté depuis Paiements → Lots. "
        "Paiements du lot : {count}."
    ),
    "notif.partner_linked.title": "{partner} gère désormais cet espace de travail",
    "notif.partner_linked.body": (
        "Un administrateur de {partner} a rattaché cet espace de travail, "
        "{workspace}, à son compte partenaire. Il peut désormais modifier son "
        "image de marque et le détacher. Il ne voit ses factures, ses "
        "fournisseurs ni ses autres données que si l'un de vos administrateurs "
        "l'ajoute comme utilisateur. Si personne ici ne s'y attendait, faites-le "
        "détacher en contactant le support ({support}), et vérifiez qui a généré un code de "
        "liaison dans Paramètres → Rejoindre un partenaire."
    ),
    "notif.erasure_deferred.records.one": "{count} dossier ouvert",
    "notif.erasure_deferred.records.other": "{count} dossiers ouverts",
    "notif.erasure_deferred.kinds.one": "{count} type",
    "notif.erasure_deferred.kinds.other": "{count} types",
    "notif.date": "{day} {month} {year}",
    "notif.month.1": "janvier",
    "notif.month.2": "février",
    "notif.month.3": "mars",
    "notif.month.4": "avril",
    "notif.month.5": "mai",
    "notif.month.6": "juin",
    "notif.month.7": "juillet",
    "notif.month.8": "août",
    "notif.month.9": "septembre",
    "notif.month.10": "octobre",
    "notif.month.11": "novembre",
    "notif.month.12": "décembre",
    "notif.erasure_deferred.title": "Une demande d'effacement attend des dossiers ouverts",
    "notif.erasure_deferred.body": (
        "Une personne a demandé le {received} l'effacement de son compte, et "
        "{records} de cet espace de travail ({kinds}) la "
        "nomment encore : l'effacement est donc différé. Une réponse est due au "
        "plus tard le {due}. Confidentialité indique ce qui le retient, avec un "
        "lien vers chaque type, et permet à un administrateur de lever le "
        "report."
    ),
    "notif.erasure_extension_undelivered.title": (
        "Informez vous-même une personne : l'e-mail de prolongation n'est pas parvenu"
    ),
    "notif.erasure_extension_undelivered.body": (
        "L'e-mail informant une personne que la réponse à sa demande d'effacement du "
        "{received} est désormais due au plus tard le {due} a été rejeté ou signalé "
        "comme indésirable. Informez-la vous-même, avec le motif, au plus tard le "
        "{tell_by}. Confidentialité affiche la demande et le motif."
    ),
    "notif.erasure_extension_undelivered.body_late": (
        "L'e-mail informant une personne que la réponse à sa demande d'effacement du "
        "{received} est désormais due au plus tard le {due} a été rejeté ou signalé "
        "comme indésirable. Elle devait être informée, avec le motif, au plus tard le"
        " {tell_by} : informez-la vous-même dès maintenant. Confidentialité affiche "
        "la demande et le motif."
    ),
    # To the admins: a member's place in workflows went to the owner (decisions
    # §868), and the levels that now name the owner alone (§957).
    "notif.approvals_handed_over.title": (
        "Des approbations de workflows ont été confiées au propriétaire de l’espace de travail"
    ),
    "notif.approvals_handed_over.body": (
        "Un membre désigné comme approbateur est parti ou a été effacé ; le propriétaire "
        "de l’espace de travail prend désormais sa place dans : {workflows}. La page "
        "Workflows indique qui chaque niveau désigne maintenant."
    ),
    "notif.approvals_handed_over.body_alone": (
        "Un membre désigné comme approbateur est parti ou a été effacé ; le propriétaire "
        "de l’espace de travail prend désormais sa place dans : {workflows}. Le "
        "propriétaire est maintenant le seul approbateur dans : {levels}. Une facture "
        "qu’il saisit là ne peut pas être approuvée par lui ; elle attend que vous "
        "ajoutiez un autre approbateur dans Workflows."
    ),
    "notif.approvals_handed_over.level": "{workflow}, niveau {number}",
    "notif.approvals_handed_over.step": "{workflow}, étape d’approbation",
    "notif.approvals_handed_over.experiment": "{workflow} (test A/B)",
    "notif.approvals_handed_over.separator": " ; ",
    "erasure_extended.subject": (
        "{workspace} a besoin de plus de temps pour répondre à votre demande de suppression"
    ),
    "erasure_extended.body": (
        "Le {received}, vous avez demandé la suppression de votre compte. {workspace} a "
        "prolongé le délai de réponse à votre demande. Une réponse est désormais due au "
        "plus tard le {due}."
    ),
    "erasure_extended.reason": "Le motif donné : « {reason} »",
    "erasure_extended.rights": (
        "Chaque espace de travail est responsable du traitement de ses propres données "
        "vous concernant : demandez-lui la notification formelle. Vous avez aussi le "
        "droit d’introduire une réclamation auprès d’une autorité de contrôle de la "
        "protection des données."
    ),
    "notif.open_run.label": "Ouvrir le lot de paiements",
    "notif.open_run.text": "Ouvrir le lot de paiements : {url}",
    "chat.portal_link.subject": "{org} : nouveau message sur la facture {ref}",
    "chat.portal_link.greeting": "Bonjour {name},",
    "chat.portal_link.body": "{org} a publié un nouveau message sur la facture {ref}.",
    "chat.portal_link.cta": "Voir la conversation et répondre :",
    "signup.verify.subject": "Confirmez votre espace de travail FeohLedger",
    "signup.verify.greeting": "Bonjour {name},",
    "signup.verify.body": (
        "Quelqu'un (vous, on l'espère) a demandé la création de l'espace de "
        "travail « {slug} » sur FeohLedger. Cliquez sur le lien ci-dessous "
        "pour confirmer et terminer la configuration de votre client :"
    ),
    "signup.verify.expiry": (
        "Ce lien expire dans 24 heures. Si vous n'êtes pas à l'origine de cette "
        "demande, vous pouvez ignorer cet e-mail en toute sécurité."
    ),
    "signup.welcome.subject": "Votre espace de travail FeohLedger « {slug} » est prêt",
    "signup.welcome.greeting": "Bonjour {name},",
    "signup.welcome.body": "Votre espace de travail est actif.",
    "signup.welcome.url_label": "URL",
    "signup.welcome.email_label": "E-mail",
    "signup.welcome.signoff": "Bienvenue à bord !",
    "signup.welcome.set_password_lead": (
        "Choisissez un mot de passe pour terminer la configuration de votre compte."
    ),
    "signup.welcome.set_password_cta": "Définir votre mot de passe",
    "signup.welcome.set_password_expiry": (
        "Ce lien expire dans {hours} heures et ne"
        " fonctionne qu'une fois. S'il a expiré, "
        "utilisez « Mot de passe oublié ? » sur "
        "la page de connexion pour en obtenir un "
        "nouveau."
    ),
    "signup.welcome.no_link": (
        "Pour choisir votre mot de passe, "
        "utilisez « Mot de passe oublié ? » sur "
        "la page de connexion de votre espace de "
        "travail."
    ),
    "signup.welcome.sign_in_intro": "Une fois votre mot de passe défini, connectez-vous ici :",
    "signup.verify.cta": "Confirmer et créer l'espace de travail",
    "email.layout.open_cta": "Ouvrir {product}",
    "email.layout.fallback_link": (
        "Le bouton ne fonctionne pas ? Collez ce lien dans votre navigateur :"
    ),
    # Self-service workspace lookup (`api/workspace_lookup.py`, decisions §518).
    "workspace_lookup.subject": "L'adresse de votre espace de travail FeohLedger",
    "workspace_lookup.greeting": "Bonjour {name},",
    "workspace_lookup.body": (
        "Votre compte se trouve dans l'espace de travail {workspace}. Connectez-vous sur "
        "sa propre page :"
    ),
    "workspace_lookup.cta": "Aller à votre page de connexion",
    "workspace_lookup.body_many": (
        "Votre compte se trouve dans plusieurs espaces de travail. Chacun a sa propre "
        "page de connexion :"
    ),
    "workspace_lookup.ignore": (
        "Quelqu'un nous a demandé d'envoyer l'adresse de l'espace de travail à cette "
        "adresse e-mail. Si ce n'était pas vous, vous pouvez ignorer cet e-mail : rien "
        "n'a changé sur votre compte."
    ),
    "vendor_email_change.subject": (
        "{org} : une modification de votre e-mail de contact fournisseur a été demandée"
    ),
    "vendor_email_change.body": (
        "Une personne connectée à votre compte fournisseur chez {org} a demandé à "
        "modifier l'adresse e-mail de contact. Rien ne change tant que {org} n'a pas "
        "approuvé la demande."
    ),
    "vendor_email_change.not_you": (
        "Si ce n'était pas vous, contactez {org} sans attendre pour qu'elle soit rejetée."
    ),
    "vendor_email_change.body_staff": (
        "{org} a reçu une demande de modification de l'adresse e-mail de contact de votre "
        "compte fournisseur. Rien ne change tant qu'une deuxième personne chez {org} n'a "
        "pas approuvé la demande."
    ),
    "vendor_email_change.not_you_staff": (
        "Si vous n'avez pas demandé cette modification, contactez {org} sans attendre "
        "pour qu'elle soit rejetée."
    ),
}

# --- Spanish -----------------------------------------------------------------
_ES: dict[str, str] = {
    "notif.invoice_assigned.title": "{ref} se le ha asignado para revisión",
    "notif.invoice_assigned.body": "{ref}{money} se le ha asignado para revisión.",
    "notif.invoice_approved.title": "{ref} fue aprobada",
    "notif.invoice_approved.body": "{ref}{money} ha sido aprobada.",
    "notif.invoice_rejected.title": "{ref} fue rechazada",
    "notif.invoice_rejected.body": "{ref}{money} fue rechazada.",
    "notif.invoice_rejected.reason": " Motivo: {reason}",
    "notif.invoice_paid.title": "{ref} fue pagada",
    "notif.invoice_paid.body": "{ref}{money} se ha marcado como pagada.",
    "notif.chat_message.title": "Nuevo mensaje en {ref}",
    "notif.chat_message.body": "Se publicó un nuevo mensaje en {ref}.",
    "notif.chat_message.note": " ({note})",
    "notif.invoice.ref": "Factura {number} ({vendor})",
    "notif.invoice.money": " por {amount}",
    "notif.open_invoice.label": "Abrir factura",
    "notif.open_invoice.text": "Abrir la factura: {url}",
    "notif.payment_run_awaiting_cfo.title": "El lote de pago {run} espera su aprobación",
    "notif.payment_run_awaiting_cfo.body": (
        "Un lote de pago de {amount} supera el umbral de aprobación del director "
        "financiero de su espacio. No se puede ejecutar hasta que un director financiero "
        "lo apruebe en Pagos → Lotes. Pagos del lote: {count}."
    ),
    "notif.payment_run_cfo_approved.title": ("Un director financiero aprobó el lote de pago {run}"),
    "notif.payment_run_cfo_approved.body": (
        "El lote de pago de {amount} que usted creó fue aprobado por un director "
        "financiero. Ya se puede ejecutar desde Pagos → Lotes. Pagos del lote: {count}."
    ),
    "notif.partner_linked.title": "{partner} gestiona ahora este espacio de trabajo",
    "notif.partner_linked.body": (
        "Un administrador de {partner} vinculó este espacio de trabajo, "
        "{workspace}, a su cuenta de socio. Ahora puede cambiar su marca y "
        "desvincularlo. No ve sus facturas, proveedores ni otros datos salvo que "
        "uno de sus administradores lo añada como usuario. Si nadie aquí lo "
        "esperaba, pida a soporte ({support}) que lo desvincule y revise quién generó un "
        "código de vinculación en Configuración → Unirse a un socio."
    ),
    "notif.erasure_deferred.records.one": "{count} registro abierto",
    "notif.erasure_deferred.records.other": "{count} registros abiertos",
    "notif.erasure_deferred.kinds.one": "{count} tipo",
    "notif.erasure_deferred.kinds.other": "{count} tipos",
    "notif.date": "{day} de {month} de {year}",
    "notif.month.1": "enero",
    "notif.month.2": "febrero",
    "notif.month.3": "marzo",
    "notif.month.4": "abril",
    "notif.month.5": "mayo",
    "notif.month.6": "junio",
    "notif.month.7": "julio",
    "notif.month.8": "agosto",
    "notif.month.9": "septiembre",
    "notif.month.10": "octubre",
    "notif.month.11": "noviembre",
    "notif.month.12": "diciembre",
    "notif.erasure_deferred.title": "Una solicitud de supresión espera registros abiertos",
    "notif.erasure_deferred.body": (
        "Una persona pidió el {received} que se suprimiera su cuenta, y {records} "
        "de este espacio de trabajo ({kinds}) aún la "
        "nombran, por lo que la supresión queda aplazada. La respuesta vence el "
        "{due}. Privacidad muestra qué la retiene, con un enlace a cada tipo, y "
        "permite a un administrador anular el aplazamiento."
    ),
    "notif.erasure_extension_undelivered.title": (
        "Informe usted a una persona: el correo sobre la ampliación no llegó"
    ),
    "notif.erasure_extension_undelivered.body": (
        "El correo que informa a una persona de que la respuesta a su solicitud de "
        "supresión del {received} vence ahora el {due} fue rechazado o marcado como "
        "spam. Infórmele usted, con el motivo, a más tardar el {tell_by}. Privacidad "
        "muestra la solicitud y el motivo."
    ),
    "notif.erasure_extension_undelivered.body_late": (
        "El correo que informa a una persona de que la respuesta a su solicitud de "
        "supresión del {received} vence ahora el {due} fue rechazado o marcado como "
        "spam. Había que informarle, con el motivo, a más tardar el {tell_by}, así "
        "que infórmele usted ahora. Privacidad muestra la solicitud y el motivo."
    ),
    # To the admins: a member's place in workflows went to the owner (decisions
    # §868), and the levels that now name the owner alone (§957).
    "notif.approvals_handed_over.title": (
        "Las aprobaciones de flujos de trabajo se entregaron al propietario del espacio de trabajo"
    ),
    "notif.approvals_handed_over.body": (
        "Un miembro designado como aprobador se fue o fue suprimido, así que el "
        "propietario del espacio de trabajo ocupa ahora su lugar en: {workflows}. Flujos "
        "de trabajo muestra a quién nombra ahora cada nivel."
    ),
    "notif.approvals_handed_over.body_alone": (
        "Un miembro designado como aprobador se fue o fue suprimido, así que el "
        "propietario del espacio de trabajo ocupa ahora su lugar en: {workflows}. El "
        "propietario es ahora el único aprobador en: {levels}. Una factura que el "
        "propietario registre allí no puede aprobarla él, así que espera hasta que añada "
        "otro aprobador en Flujos de trabajo."
    ),
    "notif.approvals_handed_over.level": "{workflow}, nivel {number}",
    "notif.approvals_handed_over.step": "{workflow}, paso de aprobación",
    "notif.approvals_handed_over.experiment": "{workflow} (prueba A/B)",
    "notif.approvals_handed_over.separator": "; ",
    "erasure_extended.subject": (
        "{workspace} necesita más tiempo para responder a su solicitud de eliminación"
    ),
    "erasure_extended.body": (
        "El {received} usted pidió la eliminación de su cuenta. {workspace} ha ampliado "
        "el plazo para responder a su solicitud. La respuesta vence ahora el {due}."
    ),
    "erasure_extended.reason": "El motivo que indicó: «{reason}»",
    "erasure_extended.rights": (
        "Cada espacio de trabajo es responsable del tratamiento de sus propios "
        "registros sobre usted, así que pídale a ese espacio de trabajo la notificación "
        "formal. También tiene derecho a reclamar ante una autoridad de control de "
        "protección de datos."
    ),
    "notif.open_run.label": "Abrir lote de pago",
    "notif.open_run.text": "Abrir el lote de pago: {url}",
    "chat.portal_link.subject": "{org}: nuevo mensaje en la factura {ref}",
    "chat.portal_link.greeting": "Hola {name}:",
    "chat.portal_link.body": "{org} publicó un nuevo mensaje en la factura {ref}.",
    "chat.portal_link.cta": "Ver la conversación y responder:",
    "signup.verify.subject": "Verifique su espacio de trabajo de FeohLedger",
    "signup.verify.greeting": "Hola {name}:",
    "signup.verify.body": (
        "Alguien (con suerte, usted) solicitó crear el espacio de trabajo "
        "'{slug}' en FeohLedger. Haga clic en el enlace de abajo para "
        "confirmar y terminar de configurar su inquilino:"
    ),
    "signup.verify.expiry": (
        "Este enlace caduca en 24 horas. Si no solicitó esto, puede ignorar este "
        "correo electrónico con total seguridad."
    ),
    "signup.welcome.subject": "Su espacio de trabajo de FeohLedger '{slug}' está listo",
    "signup.welcome.greeting": "Hola {name}:",
    "signup.welcome.body": "Su espacio de trabajo está activo.",
    "signup.welcome.url_label": "URL",
    "signup.welcome.email_label": "Correo electrónico",
    "signup.welcome.signoff": "¡Bienvenido a bordo!",
    "signup.welcome.set_password_lead": (
        "Elija una contraseña para terminar de configurar su cuenta."
    ),
    "signup.welcome.set_password_cta": "Establecer su contraseña",
    "signup.welcome.set_password_expiry": (
        "Este enlace caduca en {hours} horas y "
        "solo funciona una vez. Si ha caducado, "
        "use «¿Olvidaste tu contraseña?» en la "
        "página de inicio de sesión para obtener "
        "uno nuevo."
    ),
    "signup.welcome.no_link": (
        "Para elegir su contraseña, use "
        "«¿Olvidaste tu contraseña?» en la página"
        " de inicio de sesión de su espacio de "
        "trabajo."
    ),
    "signup.welcome.sign_in_intro": "Cuando haya establecido su contraseña, inicie sesión aquí:",
    "signup.verify.cta": "Confirmar y crear el espacio de trabajo",
    "email.layout.open_cta": "Abrir {product}",
    "email.layout.fallback_link": "¿El botón no funciona? Pegue este enlace en su navegador:",
    # Self-service workspace lookup (`api/workspace_lookup.py`, decisions §518).
    "workspace_lookup.subject": "La dirección de su espacio de trabajo de FeohLedger",
    "workspace_lookup.greeting": "Hola {name}:",
    "workspace_lookup.body": (
        "Su cuenta está en el espacio de trabajo {workspace}. Inicie sesión en su propia página:"
    ),
    "workspace_lookup.cta": "Ir a su página de inicio de sesión",
    "workspace_lookup.body_many": (
        "Su cuenta está en más de un espacio de trabajo. Cada uno tiene su propia página "
        "de inicio de sesión:"
    ),
    "workspace_lookup.ignore": (
        "Alguien nos pidió que enviáramos la dirección del espacio de trabajo a esta "
        "dirección de correo. Si no fue usted, puede ignorar este correo: no ha cambiado "
        "nada en su cuenta."
    ),
    "vendor_email_change.subject": (
        "{org}: se solicitó un cambio del correo de contacto de su cuenta de proveedor"
    ),
    "vendor_email_change.body": (
        "Alguien que inició sesión en su cuenta de proveedor con {org} pidió cambiar la "
        "dirección de correo de contacto. No cambiará nada hasta que {org} apruebe la "
        "solicitud."
    ),
    "vendor_email_change.not_you": (
        "Si no fue usted, comuníquese con {org} de inmediato para que la rechacen."
    ),
    "vendor_email_change.body_staff": (
        "{org} recibió una solicitud para cambiar la dirección de correo de contacto de "
        "su cuenta de proveedor. No cambiará nada hasta que una segunda persona de {org} "
        "apruebe la solicitud."
    ),
    "vendor_email_change.not_you_staff": (
        "Si usted no pidió este cambio, comuníquese con {org} de inmediato para que la rechacen."
    ),
}

# --- Portuguese (Brazil) -----------------------------------------------------
_PT_BR: dict[str, str] = {
    "notif.invoice_assigned.title": "{ref} foi atribuída a você para revisão",
    "notif.invoice_assigned.body": "{ref}{money} foi atribuída a você para revisão.",
    "notif.invoice_approved.title": "{ref} foi aprovada",
    "notif.invoice_approved.body": "{ref}{money} foi aprovada.",
    "notif.invoice_rejected.title": "{ref} foi rejeitada",
    "notif.invoice_rejected.body": "{ref}{money} foi rejeitada.",
    "notif.invoice_rejected.reason": " Motivo: {reason}",
    "notif.invoice_paid.title": "{ref} foi paga",
    "notif.invoice_paid.body": "{ref}{money} foi marcada como paga.",
    "notif.chat_message.title": "Nova mensagem em {ref}",
    "notif.chat_message.body": "Uma nova mensagem foi publicada em {ref}.",
    "notif.chat_message.note": " ({note})",
    "notif.invoice.ref": "Fatura {number} ({vendor})",
    "notif.invoice.money": " de {amount}",
    "notif.open_invoice.label": "Abrir fatura",
    "notif.open_invoice.text": "Abrir a fatura: {url}",
    "notif.payment_run_awaiting_cfo.title": "O lote de pagamentos {run} aguarda sua aprovação",
    "notif.payment_run_awaiting_cfo.body": (
        "Um lote de pagamentos de {amount} está acima do limite de aprovação do CFO do seu "
        "espaço. Ele só pode ser executado depois que um CFO o aprovar em Pagamentos → "
        "Lotes. Pagamentos no lote: {count}."
    ),
    "notif.payment_run_cfo_approved.title": "O lote de pagamentos {run} foi aprovado por um CFO",
    "notif.payment_run_cfo_approved.body": (
        "O lote de pagamentos de {amount} que você criou foi aprovado por um CFO. Agora ele "
        "pode ser executado em Pagamentos → Lotes. Pagamentos no lote: {count}."
    ),
    "notif.partner_linked.title": "{partner} agora gerencia este espaço de trabalho",
    "notif.partner_linked.body": (
        "Um administrador de {partner} vinculou este espaço de trabalho, "
        "{workspace}, à conta de parceiro dele. Agora ele pode alterar a marca e "
        "desvinculá-lo. Ele não vê faturas, fornecedores nem outros dados, a "
        "menos que um dos seus administradores o adicione como usuário. Se "
        "ninguém aqui esperava isso, peça ao suporte ({support}) para desvincular e verifique "
        "quem gerou um código de vínculo em Configurações → Entrar em um "
        "parceiro."
    ),
    "notif.erasure_deferred.records.one": "{count} registro em aberto",
    "notif.erasure_deferred.records.other": "{count} registros em aberto",
    "notif.erasure_deferred.kinds.one": "{count} tipo",
    "notif.erasure_deferred.kinds.other": "{count} tipos",
    "notif.date": "{day} de {month} de {year}",
    "notif.month.1": "janeiro",
    "notif.month.2": "fevereiro",
    "notif.month.3": "março",
    "notif.month.4": "abril",
    "notif.month.5": "maio",
    "notif.month.6": "junho",
    "notif.month.7": "julho",
    "notif.month.8": "agosto",
    "notif.month.9": "setembro",
    "notif.month.10": "outubro",
    "notif.month.11": "novembro",
    "notif.month.12": "dezembro",
    "notif.erasure_deferred.title": "Uma solicitação de exclusão aguarda registros em aberto",
    "notif.erasure_deferred.body": (
        "Uma pessoa pediu em {received} a exclusão da própria conta, e {records} "
        "deste espaço de trabalho ({kinds}) ainda a "
        "citam, então a exclusão foi adiada. A resposta vence em {due}. "
        "Privacidade mostra o que a retém, com um link para cada tipo, e "
        "permite que um administrador anule o adiamento."
    ),
    "notif.erasure_extension_undelivered.title": (
        "Informe você mesmo uma pessoa: o e-mail sobre a prorrogação não chegou"
    ),
    "notif.erasure_extension_undelivered.body": (
        "O e-mail que informa uma pessoa de que a resposta à solicitação de exclusão "
        "dela de {received} agora vence em {due} foi devolvido ou marcado como spam. "
        "Informe-a você mesmo, com o motivo, até {tell_by}. Privacidade mostra a "
        "solicitação e o motivo."
    ),
    "notif.erasure_extension_undelivered.body_late": (
        "O e-mail que informa uma pessoa de que a resposta à solicitação de exclusão "
        "dela de {received} agora vence em {due} foi devolvido ou marcado como spam. "
        "Ela precisava ser informada, com o motivo, até {tell_by}, então informe-a "
        "você mesmo agora. Privacidade mostra a solicitação e o motivo."
    ),
    # To the admins: a member's place in workflows went to the owner (decisions
    # §868), and the levels that now name the owner alone (§957).
    "notif.approvals_handed_over.title": (
        "Aprovações de fluxos de trabalho foram passadas ao proprietário do espaço de trabalho"
    ),
    "notif.approvals_handed_over.body": (
        "Um membro indicado como aprovador saiu ou foi excluído, então o proprietário do "
        "espaço de trabalho agora ocupa o lugar dele em: {workflows}. Fluxos de trabalho "
        "mostra quem cada nível indica agora."
    ),
    "notif.approvals_handed_over.body_alone": (
        "Um membro indicado como aprovador saiu ou foi excluído, então o proprietário do "
        "espaço de trabalho agora ocupa o lugar dele em: {workflows}. O proprietário "
        "agora é o único aprovador em: {levels}. Uma fatura que o proprietário lançar ali "
        "não pode ser aprovada por ele, então ela aguarda até que você adicione outro "
        "aprovador em Fluxos de trabalho."
    ),
    "notif.approvals_handed_over.level": "{workflow}, nível {number}",
    "notif.approvals_handed_over.step": "{workflow}, etapa de aprovação",
    "notif.approvals_handed_over.experiment": "{workflow} (teste A/B)",
    "notif.approvals_handed_over.separator": "; ",
    "erasure_extended.subject": (
        "{workspace} precisa de mais tempo para responder à sua solicitação de exclusão"
    ),
    "erasure_extended.body": (
        "Em {received}, você pediu a exclusão da sua conta. {workspace} prorrogou o "
        "prazo para responder à sua solicitação. A resposta agora vence em {due}."
    ),
    "erasure_extended.reason": "O motivo informado: “{reason}”",
    "erasure_extended.rights": (
        "Cada espaço de trabalho é o controlador dos próprios registros sobre você; "
        "peça a ele a notificação formal. Você também tem o direito de reclamar a uma "
        "autoridade de proteção de dados."
    ),
    "notif.open_run.label": "Abrir lote de pagamentos",
    "notif.open_run.text": "Abrir o lote de pagamentos: {url}",
    "chat.portal_link.subject": "{org}: nova mensagem na fatura {ref}",
    "chat.portal_link.greeting": "Olá {name},",
    "chat.portal_link.body": "{org} publicou uma nova mensagem na fatura {ref}.",
    "chat.portal_link.cta": "Veja a conversa e responda:",
    "signup.verify.subject": "Verifique seu espaço de trabalho do FeohLedger",
    "signup.verify.greeting": "Olá {name},",
    "signup.verify.body": (
        "Alguém (esperamos que você) solicitou a criação do espaço de trabalho "
        "'{slug}' no FeohLedger. Clique no link abaixo para confirmar e "
        "concluir a configuração do seu locatário:"
    ),
    "signup.verify.expiry": (
        "Este link expira em 24 horas. Se você não solicitou isso, pode ignorar "
        "este e-mail com segurança."
    ),
    "signup.welcome.subject": "Seu espaço de trabalho do FeohLedger '{slug}' está pronto",
    "signup.welcome.greeting": "Olá {name},",
    "signup.welcome.body": "Seu espaço de trabalho está ativo.",
    "signup.welcome.url_label": "URL",
    "signup.welcome.email_label": "E-mail",
    "signup.welcome.signoff": "Bem-vindo a bordo!",
    "signup.welcome.set_password_lead": (
        "Escolha uma senha para concluir a configuração da sua conta."
    ),
    "signup.welcome.set_password_cta": "Definir sua senha",
    "signup.welcome.set_password_expiry": (
        "Este link expira em {hours} horas e "
        "funciona uma única vez. Se tiver "
        "expirado, use “Esqueceu a senha?” na "
        "página de login para receber um novo."
    ),
    "signup.welcome.no_link": (
        "Para escolher sua senha, use “Esqueceu a"
        " senha?” na página de login do seu "
        "espaço de trabalho."
    ),
    "signup.welcome.sign_in_intro": "Depois de definir sua senha, entre aqui:",
    "signup.verify.cta": "Confirmar e criar o espaço de trabalho",
    "email.layout.open_cta": "Abrir {product}",
    "email.layout.fallback_link": "O botão não funciona? Cole este link no seu navegador:",
    # Self-service workspace lookup (`api/workspace_lookup.py`, decisions §518).
    "workspace_lookup.subject": "O endereço do seu espaço de trabalho do FeohLedger",
    "workspace_lookup.greeting": "Olá {name},",
    "workspace_lookup.body": (
        "Sua conta está no espaço de trabalho {workspace}. Entre pela página dele:"
    ),
    "workspace_lookup.cta": "Ir para sua página de login",
    "workspace_lookup.body_many": (
        "Sua conta está em mais de um espaço de trabalho. Cada um tem sua própria página de login:"
    ),
    "workspace_lookup.ignore": (
        "Alguém nos pediu para enviar o endereço do espaço de trabalho para este "
        "endereço de e-mail. Se não foi você, pode ignorar este e-mail: nada mudou na "
        "sua conta."
    ),
    "vendor_email_change.subject": (
        "{org}: foi solicitada uma alteração do e-mail de contato do fornecedor"
    ),
    "vendor_email_change.body": (
        "Alguém conectado à sua conta de fornecedor com {org} pediu para alterar o "
        "endereço de e-mail de contato. Nada muda até que {org} aprove a solicitação."
    ),
    "vendor_email_change.not_you": (
        "Se não foi você, entre em contato com {org} imediatamente para que ela seja rejeitada."
    ),
    "vendor_email_change.body_staff": (
        "{org} recebeu uma solicitação para alterar o endereço de e-mail de contato da "
        "sua conta de fornecedor. Nada muda até que uma segunda pessoa da {org} aprove a "
        "solicitação."
    ),
    "vendor_email_change.not_you_staff": (
        "Se você não pediu esta alteração, entre em contato com {org} imediatamente para "
        "que ela seja rejeitada."
    ),
}

# --- Japanese ----------------------------------------------------------------
_JA: dict[str, str] = {
    "notif.invoice_assigned.title": "{ref} がレビュー用にあなたに割り当てられました",
    "notif.invoice_assigned.body": "{ref}{money} がレビュー用にあなたに割り当てられました。",
    "notif.invoice_approved.title": "{ref} が承認されました",
    "notif.invoice_approved.body": "{ref}{money} が承認されました。",
    "notif.invoice_rejected.title": "{ref} が却下されました",
    "notif.invoice_rejected.body": "{ref}{money} が却下されました。",
    "notif.invoice_rejected.reason": " 理由: {reason}",
    "notif.invoice_paid.title": "{ref} が支払われました",
    "notif.invoice_paid.body": "{ref}{money} が支払い済みとしてマークされました。",
    "notif.chat_message.title": "{ref} に新しいメッセージがあります",
    "notif.chat_message.body": "{ref} に新しいメッセージが投稿されました。",
    "notif.chat_message.note": "（{note}）",
    "notif.invoice.ref": "請求書 {number}（{vendor}）",
    "notif.invoice.money": "（{amount}）",
    "notif.open_invoice.label": "請求書を開く",
    "notif.open_invoice.text": "請求書を開く: {url}",
    "notif.payment_run_awaiting_cfo.title": "支払いバッチ {run} があなたの承認を待っています",
    "notif.payment_run_awaiting_cfo.body": (
        "{amount} の支払いバッチが、ワークスペースの CFO 承認しきい値を超えています。"
        "CFO が「支払い → バッチ」で承認するまで実行できません。支払い件数: {count}。"
    ),
    "notif.payment_run_cfo_approved.title": "支払いバッチ {run} が CFO に承認されました",
    "notif.payment_run_cfo_approved.body": (
        "あなたが作成した {amount} の支払いバッチが CFO に承認されました。"
        "「支払い → バッチ」から実行できます。支払い件数: {count}。"
    ),
    "notif.partner_linked.title": "{partner} がこのワークスペースを管理するようになりました",
    "notif.partner_linked.body": (
        "{partner} の管理者が、このワークスペース（{workspace}）を自"
        "社のパートナーアカウントに連携しました。今後はブランド設定の変更と連携の解除がで"
        "きます。貴社の管理者がユーザーとして追加しない限り、請求書・仕入先などのデータは"
        "見られません。心当たりがない場合は、サポート（{support}）に連携の解除を依頼し、設定 → パー"
        "トナーに参加 でリンクコードを発行した人を確認してください。"
    ),
    "notif.erasure_deferred.records.one": "未完了のレコード {count} 件",
    "notif.erasure_deferred.records.other": "未完了のレコード {count} 件",
    "notif.erasure_deferred.kinds.one": "{count} 種類",
    "notif.erasure_deferred.kinds.other": "{count} 種類",
    "notif.date": "{year}年{month}{day}日",
    "notif.month.1": "1月",
    "notif.month.2": "2月",
    "notif.month.3": "3月",
    "notif.month.4": "4月",
    "notif.month.5": "5月",
    "notif.month.6": "6月",
    "notif.month.7": "7月",
    "notif.month.8": "8月",
    "notif.month.9": "9月",
    "notif.month.10": "10月",
    "notif.month.11": "11月",
    "notif.month.12": "12月",
    "notif.erasure_deferred.title": "消去リクエストが未完了のレコードを待っています",
    "notif.erasure_deferred.body": (
        "{received} にある人物がアカウントの消去を依頼しましたが、このワー"
        "クスペースの{records}（{kinds}）がま"
        "だその人物を参照しているため、消去は保留されています。回答期限は {due}"
        " です。プライバシー画面で保留の理由と各種類へのリンクを確認でき、管理者は保"
        "留を解除できます。"
    ),
    "notif.erasure_extension_undelivered.title": (
        "ご本人に直接お伝えください：期限延長のメールが届きませんでした"
    ),
    "notif.erasure_extension_undelivered.body": (
        "{received} の消去リクエストへの回答期限が {due} に延長"
        "されたことをご本人に知らせるメールが、不達になったか、迷惑メールとして報"
        "告されました。{tell_by} までに、理由を添えてご自身で伝えてくだ"
        "さい。プライバシー画面でリクエストと理由を確認できます。"
    ),
    "notif.erasure_extension_undelivered.body_late": (
        "{received} の消去リクエストへの回答期限が {due} に延長"
        "されたことをご本人に知らせるメールが、不達になったか、迷惑メールとして報"
        "告されました。{tell_by} までに理由を添えて伝える必要があったた"
        "め、今すぐご自身で伝えてください。プライバシー画面でリクエストと理由を確"
        "認できます。"
    ),
    # To the admins: a member's place in workflows went to the owner (decisions
    # §868), and the levels that now name the owner alone (§957).
    "notif.approvals_handed_over.title": (
        "ワークフローの承認がワークスペースのオーナーに引き継がれました"
    ),
    "notif.approvals_handed_over.body": (
        "承認者として指定されていたメンバーが退出または消去されたため、ワークスペース"
        "のオーナーが次のワークフローでその役割を引き継ぎました："
        "{workflows}。各レベルの現在の承認者はワークフロー画面で確認できます。"
    ),
    "notif.approvals_handed_over.body_alone": (
        "承認者として指定されていたメンバーが退出または消去されたため、ワークスペース"
        "のオーナーが次のワークフローでその役割を引き継ぎました："
        "{workflows}。次の箇所ではオーナーが唯一の承認者です：{levels}。オーナーがそこ"
        "で入力した請求書はオーナー自身が承認できないため、ワークフロー画面で別の承認"
        "者を追加するまで待機します。"
    ),
    "notif.approvals_handed_over.level": "{workflow}、レベル{number}",
    "notif.approvals_handed_over.step": "{workflow}、承認ステップ",
    "notif.approvals_handed_over.experiment": "{workflow}（A/Bテスト）",
    "notif.approvals_handed_over.separator": "、",
    "erasure_extended.subject": "{workspace}：アカウント削除リクエストの回答期限が延長されました",
    "erasure_extended.body": (
        "あなたは {received} にアカウントの削除をリクエストしました。"
        "{workspace} は、このリクエストへの回答期限を延長しました。"
        "新しい回答期限は {due} です。"
    ),
    "erasure_extended.reason": "示された理由：「{reason}」",
    "erasure_extended.rights": (
        "各ワークスペースは、あなたに関する自らの記録について、データ保護法上の管理者（責"
        "任者）です。正式な通知はそのワークスペースに求めてください。また、データ保護の監"
        "督機関に苦情を申し立てる権利があります。"
    ),
    "notif.open_run.label": "支払いバッチを開く",
    "notif.open_run.text": "支払いバッチを開く: {url}",
    "chat.portal_link.subject": "{org}: 請求書 {ref} に新しいメッセージ",
    "chat.portal_link.greeting": "{name} さん、",
    "chat.portal_link.body": "{org} が請求書 {ref} に新しいメッセージを投稿しました。",
    "chat.portal_link.cta": "会話を表示して返信する:",
    "signup.verify.subject": "FeohLedger ワークスペースを確認してください",
    "signup.verify.greeting": "{name} さん、",
    "signup.verify.body": (
        "どなたか（おそらくあなた）が FeohLedger で '{slug}' ワークスペースの"
        "作成をリクエストしました。以下のリンクをクリックして確認し、テナントの"
        "セットアップを完了してください:"
    ),
    "signup.verify.expiry": (
        "このリンクは 24 時間で期限切れになります。心当たりがない場合は、"
        "このメールを無視していただいて構いません。"
    ),
    "signup.welcome.subject": "FeohLedger ワークスペース '{slug}' の準備が整いました",
    "signup.welcome.greeting": "{name} さん、",
    "signup.welcome.body": "ワークスペースが有効になりました。",
    "signup.welcome.url_label": "URL",
    "signup.welcome.email_label": "メール",
    "signup.welcome.signoff": "ようこそ！",
    "signup.welcome.set_password_lead": (
        "パスワードを設定して、アカウントのセットアップを完了してください。"
    ),
    "signup.welcome.set_password_cta": "パスワードを設定",
    "signup.welcome.set_password_expiry": (
        "このリンクの有効期限は {hours} 時間で、1 回のみ使用できます。"
        "期限が切れた場合は、サインインページの「パスワードをお忘れですか？」"
        "から新しいリンクを取得してください。"
    ),
    "signup.welcome.no_link": (
        "パスワードを設定するには、ワークスペースのサインインページで"
        "「パスワードをお忘れですか？」をご利用ください。"
    ),
    "signup.welcome.sign_in_intro": ("パスワードを設定したら、こちらからサインインしてください："),
    "signup.verify.cta": "確認してワークスペースを作成",
    "email.layout.open_cta": "{product} を開く",
    "email.layout.fallback_link": (
        "ボタンが機能しない場合は、このリンクをブラウザに貼り付けてください："
    ),
    # Self-service workspace lookup (`api/workspace_lookup.py`, decisions §518).
    "workspace_lookup.subject": "FeohLedger ワークスペースのアドレス",
    "workspace_lookup.greeting": "{name} さん、",
    "workspace_lookup.body": (
        "お使いのアカウントは {workspace} ワークスペースにあります。"
        "そのワークスペース専用のページからサインインしてください："
    ),
    "workspace_lookup.cta": "サインインページへ移動",
    "workspace_lookup.body_many": (
        "お使いのアカウントは複数のワークスペースに属しています。"
        "ワークスペースごとに専用のサインインページがあります："
    ),
    "workspace_lookup.ignore": (
        "このメールアドレス宛てにワークスペースのアドレスを送信するよう依頼が"
        "ありました。お心当たりがない場合は、このメールを無視してください。ア"
        "カウントには何も変更されていません。"
    ),
    "vendor_email_change.subject": "{org}：仕入先の連絡先メールアドレスの変更が申請されました",
    "vendor_email_change.body": (
        "{org} の仕入先アカウントにサインインした人が、連絡先メールアドレスの変更を"
        "申請しました。{org} が承認するまで何も変更されません。"
    ),
    "vendor_email_change.not_you": (
        "お心当たりがない場合は、申請を却下してもらうため、すぐに {org} にご連絡ください。"
    ),
    "vendor_email_change.body_staff": (
        "{org} で、お客様の仕入先アカウントの連絡先メールアドレスを変更する申請がありました。"
        "{org} の別の担当者が承認するまで何も変更されません。"
    ),
    "vendor_email_change.not_you_staff": (
        "この変更に心当たりがない場合は、申請を却下してもらうため、すぐに {org} にご連絡ください。"
    ),
}

_CATALOGUE: dict[str, dict[str, str]] = {
    "en": _EN,
    "de": _DE,
    "fr": _FR,
    "es": _ES,
    "pt-BR": _PT_BR,
    "ja": _JA,
}


def translate(key: str, locale: str | None = None, /, **params: object) -> str:
    """Return the localized string for ``key`` in ``locale``, English-filled.

    Resolution order: the requested (normalized) locale → English → the raw key
    (so an entirely unknown key is at least visible, never an empty string).
    ``{placeholder}`` tokens are filled from ``params``; a missing param leaves
    the literal token in place (``str.format_map`` over a defaulting dict) rather
    than raising — copy quirks must never break an email send.
    """
    loc = normalize_locale(locale)
    catalogue = _CATALOGUE.get(loc, _EN)
    template = catalogue.get(key)
    if template is None:
        template = _EN.get(key, key)
    if "{support}" in template:
        # The platform's support contact, wherever a message names support.
        from app.config import settings

        params = {"support": settings.support_email, **params}
    if not params:
        return template
    return template.format_map(_DefaultDict(params))


class _DefaultDict(dict):
    """``str.format_map`` helper that leaves unknown ``{tokens}`` untouched."""

    def __missing__(self, k: str) -> str:  # noqa: D401
        return "{" + k + "}"


def all_keys() -> frozenset[str]:
    """Every message key (the English source of truth defines the full set)."""
    return frozenset(_EN.keys())


def catalogue_for(locale: str) -> dict[str, str]:
    """The raw (possibly partial) dict for a supported locale — test helper."""
    return _CATALOGUE.get(locale, {})
