// ignore_for_file: deprecated_member_use

// ignore: unused_import
import 'package:intl/intl.dart' as intl;

import 'app_localizations.dart';

// ignore_for_file: type=lint

/// The translations for German (`de`).
class AppLocalizationsDe extends AppLocalizations {
  AppLocalizationsDe([String locale = 'de']) : super(locale);

  @override
  String get navInvoices => 'Belege';

  @override
  String get navContracts => 'Verträge';

  @override
  String get navApprovals => 'Freigabe';

  @override
  String get navVendors => 'Lieferanten';

  @override
  String get navPay => 'Zahlen';

  @override
  String get navSettings => 'Einstellungen';

  @override
  String get shellAppName => 'FeohLedger';

  @override
  String get commonSave => 'Speichern';

  @override
  String get commonSaving => 'Wird gespeichert …';

  @override
  String get commonCancel => 'Abbrechen';

  @override
  String get commonLoading => 'Wird geladen …';

  @override
  String get commonRetry => 'Erneut versuchen';

  @override
  String get commonLoadErrorConnection =>
      'FeohLedger ist nicht erreichbar. Prüfen Sie Ihre Verbindung und tippen Sie auf „Erneut versuchen“.';

  @override
  String get commonAll => 'Alle';

  @override
  String get commonSearch => 'Suchen';

  @override
  String get commonClear => 'Löschen';

  @override
  String get commonApply => 'Anwenden';

  @override
  String get commonClose => 'Schließen';

  @override
  String get settingsTitle => 'Einstellungen';

  @override
  String get settingsWorkspace => 'Arbeitsbereich';

  @override
  String get settingsWorkspaceNotSet => 'Nicht festgelegt';

  @override
  String get settingsApiServer => 'API-Server';

  @override
  String get settingsBiometricUnlock => 'Biometrisches Entsperren';

  @override
  String get settingsBiometricHint =>
      'Fingerabdruck oder Gesicht zum Entsperren verwenden';

  @override
  String get settingsSignOut => 'Abmelden';

  @override
  String get settingsLanguage => 'Sprache';

  @override
  String get settingsLanguageHint =>
      'Wählen Sie die in der App verwendete Sprache. Ihre Auswahl wird auf diesem Gerät gespeichert.';

  @override
  String get settingsLanguageSystem => 'Systemstandard';

  @override
  String get dashboardUpcoming => 'Anstehend';

  @override
  String get dashboardOverdue => 'Überfällig';

  @override
  String get dashboardTopVendors => 'Top-Lieferanten';

  @override
  String get dashboardCachedBanner =>
      'Zwischengespeicherte Daten — Server nicht erreichbar';

  @override
  String get dashboardLoadError =>
      'Das Dashboard konnte nicht geladen werden. Prüfen Sie Ihre Verbindung und tippen Sie auf „Erneut versuchen“.';

  @override
  String get dashboardRefreshFailed =>
      'Aktualisierung fehlgeschlagen – dies sind die zuletzt geladenen Zahlen. Tippen Sie auf „Erneut versuchen“.';

  @override
  String get dashboardOverview => 'Übersicht';

  @override
  String get dashboardEmpty =>
      'Noch keine Rechnungen. Erfasste und hochgeladene Rechnungen erscheinen hier.';

  @override
  String get dashboardTopVendorsEmpty => 'Noch keine Lieferantenausgaben.';

  @override
  String dashboardInvoiceCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count Rechnungen',
      one: '$count Rechnung',
    );
    return '$_temp0';
  }

  @override
  String get partialConversionCurrencyFallback => 'die Berichtswährung';

  @override
  String dashboardKpiUnconverted(String label, int count, String currency) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count Rechnungen',
      one: '$count Rechnung',
    );
    return '$label: teilweise – $_temp0 ohne Wechselkurs in $currency, zum Nennwert erfasst; in diesem Umfang mischt die Summe Währungen.';
  }

  @override
  String dashboardAgingUnconverted(int count, String currency) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count Rechnungen',
      one: '$count Rechnung',
    );
    return 'Teilweise: $_temp0 ohne Wechselkurs in $currency, zum Nennwert erfasst – in diesem Umfang mischen die Bänder unten Währungen.';
  }

  @override
  String dashboardTopVendorsUnconverted(int count, String currency) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count Rechnungen',
      one: '$count Rechnung',
    );
    return 'Teilweise: $_temp0 ohne Wechselkurs in $currency, zum Nennwert erfasst – diese Lieferanten sind daher nicht alle in derselben Währung gereiht. Erfassen Sie den fehlenden Kurs, bevor Sie sich auf die Reihenfolge stützen.';
  }

  @override
  String dashboardVendorFaceValueCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count zum Nennwert',
      one: '$count zum Nennwert',
    );
    return '$_temp0';
  }

  @override
  String get invoicesSearchHint => 'Suchen …';

  @override
  String get invoicesSearchAria => 'Rechnungen suchen';

  @override
  String get invoicesAdvancedSearch => 'Erweiterte Suche';

  @override
  String get invoicesAdvancedSearchActive => 'Erweiterte Suche, Filter aktiv';

  @override
  String get invoicesCaptureInvoice => 'Rechnung erfassen';

  @override
  String get invoicesCaptureInvoiceLabel => 'Rechnung erfassen';

  @override
  String get invoicesEmpty => 'Keine Rechnungen gefunden';

  @override
  String get invoicesFilterAll => 'Alle';

  @override
  String get invoicesFilterNew => 'Neu';

  @override
  String get invoicesFilterPending => 'Ausstehend';

  @override
  String get invoicesFilterReview => 'Prüfung';

  @override
  String get invoicesFilterApproved => 'Freigegeben';

  @override
  String get invoicesFilterRejected => 'Abgelehnt';

  @override
  String get invoicesFilterPaid => 'Bezahlt';

  @override
  String get invoicesFilterOverdue => 'Überfällig';

  @override
  String get invoicesFilterFailed => 'Fehlgeschlagen';

  @override
  String get invoicesColInvoiceNumber => 'Rechnungs-Nr.';

  @override
  String get invoicesColVendor => 'Lieferant';

  @override
  String get invoicesColAmount => 'Betrag';

  @override
  String get invoicesColDueDate => 'Fälligkeitsdatum';

  @override
  String get invoicesColStatus => 'Status';

  @override
  String get notificationsTitle => 'Benachrichtigungen';

  @override
  String get notificationsMarkAllRead => 'Alle als gelesen markieren';

  @override
  String get notificationsMarkAllReadLabel =>
      'Alle Benachrichtigungen als gelesen markieren';

  @override
  String get notificationsFilterUnread => 'Ungelesen';

  @override
  String get notificationsAllMarkedRead =>
      'Alle Benachrichtigungen als gelesen markiert';

  @override
  String get notificationsCouldNotMarkAll =>
      'Konnte nicht alle als gelesen markieren';

  @override
  String get notificationsEmptyUnread => 'Keine ungelesenen Benachrichtigungen';

  @override
  String get notificationsEmpty => 'Keine Benachrichtigungen';

  @override
  String get notificationsNothingYet => 'Hier ist noch nichts';

  @override
  String notificationsLoadErrorPrefix(String error) {
    return 'Benachrichtigungen konnten nicht geladen werden: $error';
  }

  @override
  String get vendorsTitle => 'Lieferanten';

  @override
  String get vendorsSyncErp => 'Aus ERP synchronisieren';

  @override
  String get vendorsSyncErpLabel => 'Lieferanten aus ERP synchronisieren';

  @override
  String get vendorsSearchHint => 'Lieferanten suchen …';

  @override
  String get vendorsFilterUnverified => 'Ungeprüft';

  @override
  String get vendorsFilterActive => 'Aktiv';

  @override
  String get vendorsFilterInactive => 'Inaktiv';

  @override
  String get vendorsFilterRejected => 'Abgelehnt';

  @override
  String get vendorsEmpty => 'Keine Lieferanten gefunden';

  @override
  String vendorsLoadErrorPrefix(String error) {
    return 'Lieferanten konnten nicht geladen werden: $error';
  }

  @override
  String get vendorActionVerify => 'Bestätigen';

  @override
  String get vendorActionReject => 'Ablehnen';

  @override
  String get vendorUnverifiedLabel => 'Ungeprüfter Lieferant';

  @override
  String get vendorVerifyHint => 'Für Zahlung freigeben';

  @override
  String get vendorRejectHint => 'Als ungültig / Dublette markieren';

  @override
  String get vendorVerified => 'Lieferant bestätigt';

  @override
  String get vendorRejected => 'Lieferant abgelehnt';

  @override
  String vendorRejectConfirmTitle(String name) {
    return '$name ablehnen?';
  }

  @override
  String vendorRejectConfirmBody(String name) {
    return '$name wird als abgelehnt markiert. Alle aktiven virtuellen Karten dieses Lieferanten werden storniert.';
  }

  @override
  String vendorCardsNotClosed(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other:
          '$count virtuelle Karten konnten beim Kartenanbieter nicht storniert werden und sind weiterhin aktiv. Erneut versuchen in der Web-App.',
      one:
          '$count virtuelle Karte konnte beim Kartenanbieter nicht storniert werden und ist weiterhin aktiv. Erneut versuchen in der Web-App.',
    );
    return '$_temp0';
  }

  @override
  String vendorCardsRequireVoid(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other:
          '$count virtuelle Karten decken geplante Zahlungen und sind weiterhin aktiv – stornieren Sie diese Zahlungen, um die Karten zu sperren.',
      one:
          '$count virtuelle Karte deckt eine geplante Zahlung und ist weiterhin aktiv – stornieren Sie diese Zahlung, um die Karte zu sperren.',
    );
    return '$_temp0';
  }

  @override
  String get vendorActionFailed => 'Aktion fehlgeschlagen';

  @override
  String vendorSyncFailed(String error) {
    return 'ERP-Synchronisierung fehlgeschlagen: $error';
  }

  @override
  String get exceptionsFilterOpen => 'Offen';

  @override
  String get exceptionsFilterEscalated => 'Eskaliert';

  @override
  String get exceptionsFilterResolved => 'Gelöst';

  @override
  String get exceptionsFilterDismissed => 'Verworfen';

  @override
  String get exceptionsEmpty => 'Keine Ausnahmen';

  @override
  String get exceptionsQueueClear => 'Die Ausnahmewarteschlange ist leer';

  @override
  String get exceptionActionResolve => 'Lösen';

  @override
  String get exceptionActionEscalate => 'Eskalieren';

  @override
  String get exceptionActionDismiss => 'Verwerfen';

  @override
  String get exceptionResolved => 'Ausnahme gelöst';

  @override
  String get exceptionEscalated => 'Ausnahme eskaliert';

  @override
  String get exceptionDismissed => 'Ausnahme verworfen';

  @override
  String get exceptionActionFailed => 'Aktion fehlgeschlagen';

  @override
  String get paymentsEmpty => 'Keine Zahlungen';

  @override
  String paymentsLoadErrorPrefix(String error) {
    return 'Zahlungen konnten nicht geladen werden: $error';
  }

  @override
  String paymentsUsdReported(String amount) {
    return 'US-Dollar-Betrag für das 1099: $amount';
  }

  @override
  String paymentsUsdRateSource(String source) {
    return 'Kursquelle: $source';
  }

  @override
  String paymentsUsdRateDate(String date) {
    return 'Kursdatum: $date';
  }

  @override
  String get paymentStatusPending => 'Ausstehend';

  @override
  String get paymentStatusProcessing => 'In Bearbeitung';

  @override
  String get paymentStatusCompleted => 'Abgeschlossen';

  @override
  String get paymentStatusFailed => 'Fehlgeschlagen';

  @override
  String get paymentStatusCancelled => 'Storniert';

  @override
  String get paymentStatusSubmitted => 'Eingereicht';

  @override
  String get paymentStatusVoided => 'Annulliert';

  @override
  String get approvalsAllCaughtUp => 'Alles erledigt!';

  @override
  String get approvalsNoneWaiting => 'Keine Rechnungen warten auf Freigabe';

  @override
  String approvalsPendingCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count Rechnungen ausstehend',
      one: '$count Rechnung ausstehend',
    );
    return '$_temp0';
  }

  @override
  String get approvalActionApprove => 'Freigeben';

  @override
  String get approvalActionReject => 'Ablehnen';

  @override
  String get approvalApproved => 'Rechnung freigegeben';

  @override
  String get captureTitle => 'Rechnung erfassen';

  @override
  String get captureChange => 'Ändern';

  @override
  String get captureUpload => 'Hochladen';

  @override
  String get captureUploading => 'Wird hochgeladen …';

  @override
  String get captureEmptyPrompt =>
      'Foto aufnehmen, aus der Galerie wählen oder eine Datei auswählen';

  @override
  String get captureCamera => 'Kamera';

  @override
  String get captureGallery => 'Galerie';

  @override
  String get captureChooseFile => 'Datei auswählen';

  @override
  String get captureSupportedFormats => 'Unterstützt PDF, PNG, JPG und TIFF';

  @override
  String get captureUploadSuccess => 'Rechnung erfolgreich hochgeladen';

  @override
  String captureUploadFailedStatus(int status, String message) {
    return 'Hochladen fehlgeschlagen ($status): $message';
  }

  @override
  String captureUploadFailed(String error) {
    return 'Hochladen fehlgeschlagen: $error';
  }

  @override
  String captureSelectedDocument(String name) {
    return 'Ausgewähltes Dokument: $name';
  }

  @override
  String get capturePdfReady => 'PDF-Dokument bereit zum Hochladen';

  @override
  String get advSearchTitle => 'Erweiterte Suche';

  @override
  String get advSearchClose => 'Erweiterte Suche schließen';

  @override
  String get advSearchVendor => 'Lieferant';

  @override
  String get advSearchPoNumber => 'Bestellnummer';

  @override
  String get advSearchMinAmount => 'Mindestbetrag';

  @override
  String get advSearchMaxAmount => 'Höchstbetrag';

  @override
  String get advSearchDueFrom => 'Fällig ab';

  @override
  String get advSearchDueTo => 'Fällig bis';

  @override
  String get advSearchAny => 'Beliebig';

  @override
  String get advSearchInvalidAmount => 'Gültigen Betrag eingeben (z. B. 1000)';

  @override
  String get advSearchCurrency => 'Währung';

  @override
  String get advSearchInvalidCurrency =>
      'Dreibuchstabigen Währungscode eingeben, z. B. USD oder KWD';

  @override
  String get advSearchMinMaxError =>
      'Minimum darf das Maximum nicht überschreiten';

  @override
  String advSearchClearField(String label) {
    return '$label löschen';
  }

  @override
  String advSearchDateFieldHint(String label, String value) {
    return '$label, aktuell $value. Zum Ändern doppeltippen.';
  }

  @override
  String get invoiceDetailTitle => 'Rechnungsdetails';

  @override
  String get invoiceDetailEdit => 'Bearbeiten';

  @override
  String get invoiceDetailEditLabel => 'Rechnung bearbeiten';

  @override
  String get invoiceDetailRetry => 'Erneut versuchen';

  @override
  String invoiceDetailErrorPrefix(String error) {
    return 'Fehler: $error';
  }

  @override
  String get invoiceDetailNoChanges => 'Keine Änderungen zu speichern';

  @override
  String get invoiceDetailUpdated => 'Rechnung aktualisiert';

  @override
  String invoiceDetailUpdateFailed(String error) {
    return 'Änderungen konnten nicht gespeichert werden: $error';
  }

  @override
  String glChartRefusalForeign(int count, String codes) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Die Sachkonten',
      one: 'Das Sachkonto',
    );
    String _temp1 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'gehören zum',
      one: 'gehört zum',
    );
    return '$_temp0 $codes $_temp1 Kontenplan einer anderen Einheit, nicht zu dem dieser Rechnung.';
  }

  @override
  String glChartRefusalRetired(int count, String codes) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Die Sachkonten',
      one: 'Das Sachkonto',
    );
    String _temp1 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'sind im',
      one: 'ist im',
    );
    return '$_temp0 $codes $_temp1 Kontenplan dieser Rechnung stillgelegt.';
  }

  @override
  String glChartRefusalUnknown(int count, String codes) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Die Sachkonten',
      one: 'Das Sachkonto',
    );
    String _temp1 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'sind nicht',
      one: 'ist nicht',
    );
    return '$_temp0 $codes $_temp1 im Kontenplan dieser Rechnung enthalten.';
  }

  @override
  String get glChartRefusalPick =>
      'Wählen Sie ein Konto aus dem eigenen Kontenplan der Rechnung – den gemeinsamen Konten plus denen ihrer Einheit.';

  @override
  String get glChartRefusalPickActive =>
      'Wählen Sie ein aktives Konto aus dem eigenen Kontenplan der Rechnung – den gemeinsamen Konten plus denen ihrer Einheit.';

  @override
  String glChartRefusalOnLines(String reasons) {
    return 'Positionen: $reasons';
  }

  @override
  String get codedRefusalApprovalSegregation =>
      'Sie haben diese Rechnung erstellt oder geändert, daher muss jemand anderes sie freigeben.';

  @override
  String get codedRefusalApprovalSoleUser =>
      'Sie sind die einzige Person in diesem Arbeitsbereich, daher kann sie noch niemand sonst freigeben. Laden Sie eine zweite Person zur Freigabe ein oder schalten Sie die Funktionstrennung im Freigabeschritt aus (im Web).';

  @override
  String codedRefusalApprovalNamedOthers(int n) {
    String _temp0 = intl.Intl.pluralLogic(
      n,
      locale: localeName,
      other: '$n weitere benannte Freigabepersonen können sie freigeben.',
      one: '$n weitere benannte Freigabeperson kann sie freigeben.',
    );
    return '$_temp0';
  }

  @override
  String get codedRefusalApprovalNoNamedOthers =>
      'Auch keine der anderen benannten Freigabepersonen kann sie freigeben. Bitten Sie eine Administratorin oder einen Administrator, den Freigabeschritt zu ändern.';

  @override
  String get approvalRecordedPartial =>
      'Ihre Freigabe ist erfasst. Diese Rechnung braucht noch weitere Freigaben, bevor sie freigegeben ist.';

  @override
  String get approvalSwipeConfirmTitle => 'Diese Rechnung freigeben?';

  @override
  String get approvalSwipeConfirmBody =>
      'Ein Wischen lässt sich nicht rückgängig machen. Eine Freigabe später zurückzunehmen erfordert einen Widerruf mit Begründung.';

  @override
  String get settingsPushNotifications => 'Push-Benachrichtigungen';

  @override
  String get settingsPushNotLive =>
      'Noch nicht aktiv: FeohLedger sendet noch keine Push-Benachrichtigungen. Neue Freigaben und Hinweise erscheinen in der Glocke und kommen per E-Mail.';

  @override
  String get codedRefusalApprovalSegregationReceiver =>
      'Sie haben einen Wareneingang zu dieser Rechnung erfasst, daher muss jemand anderes sie freigeben.';

  @override
  String get codedRefusalApprovalSegregationInspector =>
      'Sie haben eine Qualitätsprüfung der Ware zu dieser Rechnung erfasst, daher muss jemand anderes sie freigeben.';

  @override
  String get codedRefusalInvoiceStaleApproval =>
      'Diese Rechnung wurde geändert, nachdem Sie sie geladen haben. Laden Sie sie neu und prüfen Sie die aktuelle Fassung, bevor Sie sie genehmigen.';

  @override
  String get codedRefusalInvoiceCurrencyHasPayments =>
      'Für diese Rechnung ist eine Zahlung erfasst, daher kann ihre Währung nicht geändert werden: Die Zahlung hält fest, was in der aktuellen Währung der Rechnung gezahlt wurde.';

  @override
  String get codedRefusalInvoiceAmountsHavePayments =>
      'Für diese Rechnung ist eine Zahlung erfasst, daher können ihre Beträge und Positionen nicht geändert werden: Die Zahlung hält fest, was für sie gezahlt wurde. Korrigieren Sie sie mit einer Gutschrift oder einer neuen Rechnung.';

  @override
  String get codedRefusalInvoicePayeeHasPayments =>
      'Für diese Rechnung ist eine Zahlung erfasst, daher können Lieferant, Zahlungsanschrift und Zahlungsart nicht geändert werden: Die Zahlung hält fest, wer bezahlt wurde. Ein anderer Zahlungsempfänger erfordert eine neue Rechnung.';

  @override
  String get codedRefusalApprovalLevelReuse =>
      'Sie haben bereits eine Stufe dieser Freigabekette freigegeben; eine andere Person muss freigeben.';

  @override
  String codedRefusalApprovalSeatNeededLater(String level) {
    return 'Mit Ihrer Freigabe hier blieben für die spätere Stufe „$level“ zu wenige Freigeber, denn jede Person kann nur eine Stufe dieser Kette freigeben. Diese Stufe muss jemand anderes freigeben. Wenn das niemand sonst kann, lehnen Sie die Rechnung ab und lassen Sie sie neu erfassen, nachdem die Stufen in der Workflow-Definition geändert wurden.';
  }

  @override
  String codedRefusalApprovalWaitForEscalation(String level) {
    return 'Geben Sie „$level“ noch nicht frei. Der Platz eines anderen Freigebers auf dieser Stufe kann erst besetzt werden, wenn die Stufe eskaliert, und die Eskalation wird Ihre Freigabe brauchen. Jede Person kann eine Stufe nur einmal freigeben; mit Ihrer Freigabe jetzt blieben also zu wenige Freigeber übrig. Warten Sie, bis die Stufe eskaliert ist, und geben Sie sie dann frei.';
  }

  @override
  String codedRefusalWorkflowApprovalInvalid(int step, String field) {
    return 'Schritt $step: Der Wert von „$field“ ist ungültig.';
  }

  @override
  String codedRefusalWorkflowApprovalLevelInvalid(
    int step,
    int level,
    String field,
  ) {
    return 'Schritt $step, Genehmigungsstufe $level: Der Wert von „$field“ ist ungültig.';
  }

  @override
  String codedRefusalWorkflowApprovalReplaceSteps(String problem) {
    return '$problem Diese Rechnung behält die Schritte, mit denen sie erfasst wurde. Eine Korrektur des Workflows ändert sie nicht. Sobald der Workflow stimmt, kann ein Admin diese Rechnung auf der Website öffnen und „Genehmigungsschritte ersetzen“ wählen.';
  }

  @override
  String get codedRefusalApprovalMaxUnusable =>
      'Der Freigabeschritt hat einen unbrauchbaren maximalen Rechnungsbetrag.';

  @override
  String codedRefusalWorkflowApprovalEnterAgain(String problem) {
    return '$problem Diese Rechnung behält die Schritte, mit denen sie erfasst wurde. Eine Korrektur des Workflows ändert sie nicht. Sobald der Workflow stimmt, löschen Sie die Rechnung und erfassen Sie sie neu.';
  }

  @override
  String get codedRefusalApprovalNotNamedApprover =>
      'Sie sind für diesen Schritt nicht als Freigebende(r) berechtigt.';

  @override
  String codedRefusalApprovalMaxExceeded(String amount, String limit) {
    return 'Der Rechnungsbetrag $amount übersteigt den zulässigen Höchstbetrag $limit.';
  }

  @override
  String get codedRefusalApprovalMaxMisconfigured =>
      'Der Freigabeschritt dieses Workflows hat einen unbrauchbaren maximalen Rechnungsbetrag. Die Freigabe ist gesperrt, bis ein Admin die Workflow-Definition korrigiert.';

  @override
  String codedRefusalApprovalCfoRequired(String amount, String limit) {
    return 'Der Rechnungsbetrag $amount übersteigt $limit. CFO-Freigabe erforderlich.';
  }

  @override
  String codedRefusalApprovalCfoRequiredUnknownLimit(String amount) {
    return 'Der Rechnungsbetrag $amount übersteigt das konfigurierte Limit. CFO-Freigabe erforderlich.';
  }

  @override
  String codedRefusalApprovalCfoStructuringInexpressible(
    int days,
    String currency,
  ) {
    String _temp0 = intl.Intl.pluralLogic(
      days,
      locale: localeName,
      other: 'letzte $days Tage',
      one: 'letzter $days Tag',
    );
    return 'Eine andere Rechnung dieses Lieferanten ($_temp0) konnte nicht in $currency ausgedrückt werden, der Währung des Limits, daher kann der Gesamtbetrag dieses Lieferanten nicht dagegen geprüft werden. CFO-Freigabe erforderlich.';
  }

  @override
  String codedRefusalGateStructuring(
    String recent,
    int days,
    String aggregate,
  ) {
    String _temp0 = intl.Intl.pluralLogic(
      days,
      locale: localeName,
      other: 'letzte $days Tage',
      one: 'letzter $days Tag',
    );
    return 'Diese Rechnung allein liegt unter dem Schwellenwert, zusammen mit $recent aus anderen aktuellen Rechnungen dieses Lieferanten ($_temp0) ergibt sie jedoch $aggregate.';
  }

  @override
  String codedRefusalGateInexpressible(String currency) {
    return 'Diese Rechnung konnte nicht in $currency ausgedrückt werden, der Währung des Limits, und kann daher nicht dagegen geprüft werden.';
  }

  @override
  String codedRefusalGateMeasured(String measured, String currency) {
    return 'Gemessen als $measured – das Limit ist in $currency festgelegt.';
  }

  @override
  String get codedRefusalExceptionSegregationRaiser =>
      'Funktionstrennung: Wer diese Ausnahme durch die eigene Aktion ausgelöst hat, darf sie nicht auch auflösen. Eskalieren Sie sie oder bitten Sie eine andere Person um die Entscheidung.';

  @override
  String get codedRefusalExceptionSegregationImplicated =>
      'Funktionstrennung: Wer an der Erstellung dieser Rechnung beteiligt war, darf keine Ausnahme auflösen, die ihre Zahlung blockiert. Eskalieren Sie sie oder bitten Sie eine andere Person um die Entscheidung.';

  @override
  String get codedRefusalExceptionSegregationApprover =>
      'Funktionstrennung: Wer diese Rechnung genehmigt hat, darf ihre Wareneingangs- oder Prüfsperre nicht auch auflösen. Eskalieren Sie sie oder bitten Sie eine andere Person um die Entscheidung.';

  @override
  String get invoiceDetailApproved => 'Rechnung freigegeben';

  @override
  String get invoiceDetailApproveFailed =>
      'Rechnung konnte nicht freigegeben werden — bitte erneut versuchen';

  @override
  String get invoiceDetailRejected => 'Rechnung abgelehnt';

  @override
  String get invoiceDetailRejectFailed =>
      'Rechnung konnte nicht abgelehnt werden — bitte erneut versuchen';

  @override
  String get invoiceDetailRejectTitle => 'Rechnung ablehnen';

  @override
  String get invoiceDetailRejectReason => 'Grund';

  @override
  String get invoiceDetailReject => 'Ablehnen';

  @override
  String get invoiceDetailRecall => 'Genehmigung zurücknehmen';

  @override
  String get invoiceDetailRecallTitle => 'Diese Genehmigung zurücknehmen?';

  @override
  String get invoiceDetailRecallBody =>
      'Die Rechnung geht zurück in die Prüfung, damit ihre Beträge korrigiert werden können, und braucht danach eine neue Genehmigung über die gesamte Genehmigungskette. Die Funktionstrennung zählt Sie dann, wie den Einreicher, zu den an dieser Rechnung Beteiligten. Die ursprüngliche Genehmigung bleibt im Prüfprotokoll erhalten.';

  @override
  String get invoiceDetailRecallNeedsNewSteps =>
      'Die eigenen Genehmigungsschritte dieser Rechnung sind nicht lesbar. Nach der Rücknahme kann sie niemand genehmigen, bis ein Admin sie auf der Website öffnet und „Genehmigungsschritte ersetzen“ wählt.';

  @override
  String get invoiceDetailRecallReason => 'Warum nehmen Sie sie zurück?';

  @override
  String get invoiceDetailRecalled =>
      'Genehmigung zurückgenommen. Die Rechnung ist wieder in der Prüfung.';

  @override
  String get invoiceDetailRecallFailed =>
      'Die Genehmigung konnte nicht zurückgenommen werden – bitte erneut versuchen';

  @override
  String get codedRefusalInvoiceNotRecallable =>
      'Nur bei einer genehmigten Rechnung oder einer, deren Buchhaltungssystem-Übertragung nach der Genehmigung fehlgeschlagen ist, kann die Genehmigung zurückgenommen werden.';

  @override
  String get codedRefusalInvoiceRecallInErp =>
      'Im Buchhaltungssystem liegt möglicherweise bereits eine Rechnung zu diesem Beleg vor, und sie kann dort bezahlt werden. Stornieren Sie sie zuerst, über diese Rechnung oder im Buchhaltungssystem; danach kann die Genehmigung zurückgenommen werden.';

  @override
  String get codedRefusalPaymentBlocksRecall =>
      'FeohLedger bezahlt diese Rechnung bereits: Es gibt eine aktive Zahlung. Brechen Sie den Zahlungslauf ab oder stornieren Sie die Zahlung, bevor Sie die Genehmigung zurücknehmen.';

  @override
  String get codedRefusalCardBlocksRecall =>
      'Für die Zahlung dieser Rechnung wurde eine virtuelle Karte ausgestellt. Stornieren Sie die Karte, bevor Sie die Genehmigung zurücknehmen.';

  @override
  String get codedRefusalRecallPeppolTransmitted =>
      'Diese Rechnung wurde bereits über PEPPOL versendet, und der Empfänger hat das genehmigte Dokument. Stellen Sie eine Gutschrift aus und senden Sie eine korrigierte Rechnung; die Genehmigung kann nicht zurückgenommen werden.';

  @override
  String get codedRefusalRecallMirrorUnsigned =>
      'Diese Rechnung wurde konzernintern weitergeleitet, und ihre Spiegelrechnung bei der anderen Einheit hat die genehmigten Beträge übernommen. Löschen Sie die Spiegelrechnung (sie ist noch nicht genehmigt), nehmen Sie dann diese Genehmigung zurück und leiten Sie die Rechnung nach der erneuten Genehmigung wieder weiter.';

  @override
  String get codedRefusalRecallMirrorProgressed =>
      'Diese Rechnung wurde konzernintern weitergeleitet, und ihre Spiegelrechnung bei der anderen Einheit ist dort bereits genehmigt oder wird bezahlt. Korrigieren Sie beide Seiten mit je einer Gutschrift; diese Genehmigung kann nicht zurückgenommen werden.';

  @override
  String get codedRefusalRecallIsMirror =>
      'Diese Rechnung ist eine konzerninterne Spiegelrechnung: Ihre Beträge stammen aus der Ursprungsrechnung der anderen Einheit. Löschen Sie diese Spiegelrechnung, korrigieren Sie die Ursprungsrechnung und leiten Sie sie erneut weiter.';

  @override
  String get codedRefusalRecallNoApproverRecaller =>
      'Ohne Ihre Genehmigung kann diese Rechnung nicht erneut genehmigt werden, und wer eine Genehmigung zurücknimmt, kann die Rechnung nicht erneut genehmigen. Bitten Sie eine andere Person mit Genehmigungsrecht, sie zurückzunehmen.';

  @override
  String get codedRefusalRecallNoApproverDeparted =>
      'Diese Rechnung braucht die Genehmigung von Personen, die in diesem Workspace nicht mehr genehmigen können. Niemand könnte sie also erneut genehmigen. Geben Sie einer dieser Personen das Genehmigungsrecht zurück, oder löschen Sie die Rechnung und erfassen Sie sie neu.';

  @override
  String get codedRefusalErpVoidInProgress =>
      'Dieser Beleg wird gerade im Buchhaltungssystem storniert. Warten Sie einige Minuten und prüfen Sie dann erneut.';

  @override
  String get codedRefusalPaymentLockContended =>
      'Die Zahlungen zu dieser Rechnung haben sich während der Aktualisierung geändert. Es wurde nichts gespeichert. Versuchen Sie es erneut.';

  @override
  String get codedRefusalPartnerCapabilityRequired =>
      'Dieser Arbeitsbereich hat keinen Partnerzugang. Ein Administrator kann ihn im Web unter Organisationseinstellungen → Partnerzugang aktivieren.';

  @override
  String get codedRefusalPartnerLinkingDisabled =>
      'Die Partner-Verknüpfung ist auf dieser Plattform noch nicht aktiviert, daher kann kein Verknüpfungscode erstellt werden. Wenden Sie sich an den Support.';

  @override
  String invoicesBulkRejectTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count Rechnungen',
      one: '$count Rechnung',
    );
    return '$_temp0 ablehnen';
  }

  @override
  String get commonDelete => 'Löschen';

  @override
  String bulkSelectedCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count ausgewählt',
      one: '$count ausgewählt',
    );
    return '$_temp0';
  }

  @override
  String get bulkCancelSelection => 'Auswahl abbrechen';

  @override
  String get bulkSelectAll => 'Alle auswählen';

  @override
  String get bulkActionExport => 'Exportieren';

  @override
  String get bulkActionStatus => 'Status';

  @override
  String bulkResultWithSkipped(String result, int skipped) {
    return '$result ($skipped übersprungen)';
  }

  @override
  String get bulkUnknownError => 'unbekannter Fehler';

  @override
  String get invoicesSelectMultiple => 'Mehrere auswählen';

  @override
  String get invoicesBulkDeleteTitle => 'Rechnungen löschen?';

  @override
  String invoicesBulkDeleteBody(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count ausgewählte Rechnungen endgültig löschen?',
      one: '$count ausgewählte Rechnung endgültig löschen?',
    );
    return '$_temp0 Bereits bezahlte oder an das Buchhaltungssystem gesendete Rechnungen werden übersprungen.';
  }

  @override
  String invoicesBulkDeleted(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count Rechnungen gelöscht',
      one: '$count Rechnung gelöscht',
    );
    return '$_temp0';
  }

  @override
  String invoicesBulkDeleteFailed(String error) {
    return 'Massenlöschung fehlgeschlagen: $error';
  }

  @override
  String get invoicesBulkStatusSheetTitle => 'Status ändern in…';

  @override
  String invoicesBulkMoved(int count, String status) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count Rechnungen auf „$status“ gesetzt',
      one: '$count Rechnung auf „$status“ gesetzt',
    );
    return '$_temp0';
  }

  @override
  String invoicesBulkStatusFailed(String error) {
    return 'Statusänderung fehlgeschlagen: $error';
  }

  @override
  String get invoicesBulkExportSheetTitle => 'Exportieren als…';

  @override
  String get invoicesExportFormatCsv => 'CSV';

  @override
  String get invoicesExportFormatXml => 'XML';

  @override
  String invoicesBulkExportFailed(String error) {
    return 'Export fehlgeschlagen: $error';
  }

  @override
  String invoicesBulkShareFailed(String error) {
    return 'Teilen-Dialog konnte nicht geöffnet werden: $error';
  }

  @override
  String invoicesBulkExported(int count, String format) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count Rechnungen als $format exportiert',
      one: '$count Rechnung als $format exportiert',
    );
    return '$_temp0';
  }

  @override
  String get exceptionsSelectMultiple => 'Ausnahmen auswählen';

  @override
  String exceptionsBulkResolved(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count Ausnahmen gelöst',
      one: '$count Ausnahme gelöst',
    );
    return '$_temp0';
  }

  @override
  String exceptionsBulkDismissed(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count Ausnahmen verworfen',
      one: '$count Ausnahme verworfen',
    );
    return '$_temp0';
  }

  @override
  String get invoiceStatusNew => 'Neu';

  @override
  String get invoiceStatusPending => 'Wird extrahiert';

  @override
  String get invoiceStatusReadyForReview => 'Prüfbereit';

  @override
  String get invoiceStatusApproved => 'Genehmigt';

  @override
  String get invoiceStatusRejected => 'Abgelehnt';

  @override
  String get invoiceStatusSendingToErp => 'Übertragung an Buchhaltung';

  @override
  String get invoiceStatusSentToErp => 'An Buchhaltung gesendet';

  @override
  String get invoiceStatusPostedInErp => 'In Buchhaltung gebucht';

  @override
  String get invoiceStatusPaymentScheduled => 'Zahlung geplant';

  @override
  String get invoiceStatusPaid => 'Bezahlt';

  @override
  String get invoiceStatusDone => 'Abgeschlossen';

  @override
  String get invoiceStatusFailed => 'Fehlgeschlagen';

  @override
  String get invoiceDetailApprove => 'Freigeben';

  @override
  String get invoiceDetailUnknownVendor => 'Unbekannter Lieferant';

  @override
  String get invoiceDetailFieldInvoiceNumber => 'Rechnungs-Nr.';

  @override
  String get invoiceDetailFieldPoNumber => 'Bestellnummer';

  @override
  String get invoiceDetailFieldCurrency => 'Währung';

  @override
  String get invoiceDetailFieldInvoiceDate => 'Rechnungsdatum';

  @override
  String get invoiceDetailFieldDueDate => 'Fälligkeitsdatum';

  @override
  String get invoiceDetailFieldDescription => 'Beschreibung';

  @override
  String get invoiceDetailFieldGlAccount => 'Sachkonto';

  @override
  String get invoiceDetailFieldCreated => 'Erstellt';

  @override
  String get invoiceDetailActivity => 'Aktivität';

  @override
  String get invoiceDetailActivityError =>
      'Aktivität konnte nicht geladen werden';

  @override
  String get invoiceDetailFilePdfLabel =>
      'Rechnungs-PDF. Zum Anzeigen im Vollbild doppeltippen.';

  @override
  String get invoiceDetailFileLabel =>
      'Rechnungsdatei. Zum Anzeigen im Vollbild doppeltippen.';

  @override
  String get invoiceDetailTapToViewPdf => 'Zum Anzeigen des PDFs tippen';

  @override
  String get invoiceDetailTapToViewFile => 'Zum Anzeigen der Datei tippen';

  @override
  String get invoiceEditTitle => 'Rechnung bearbeiten';

  @override
  String get invoiceEditClose => 'Bearbeitungsformular schließen';

  @override
  String get invoiceEditVendor => 'Lieferant';

  @override
  String get invoiceEditInvoiceNumber => 'Rechnungs-Nr.';

  @override
  String get invoiceEditAmount => 'Betrag';

  @override
  String get invoiceEditPoNumber => 'Bestellnummer';

  @override
  String get invoiceEditGlAccount => 'Sachkonto';

  @override
  String get invoiceEditDescription => 'Beschreibung';

  @override
  String get invoiceEditDueDate => 'Fälligkeitsdatum';

  @override
  String get invoiceEditNotSet => 'Nicht festgelegt';

  @override
  String get invoiceEditInvalidAmount =>
      'Gültigen Betrag eingeben (z. B. 1234,56)';

  @override
  String get invoiceEditClearDueDate => 'Fälligkeitsdatum löschen';

  @override
  String get invoiceEditLockedNotice =>
      'Genehmigt — Zahlungsempfänger, Betrag, Rechnungsnummer und Bestellnummer sind gesperrt.';

  @override
  String get invoiceEditLockedNoticeRecall =>
      'Genehmigt — Zahlungsempfänger, Betrag, Rechnungsnummer und Bestellnummer sind gesperrt. Zum Ändern die Genehmigung zurücknehmen, die Rechnung korrigieren und erneut genehmigen lassen.';

  @override
  String get invoiceEditLockedHelper => 'Nach der Genehmigung gesperrt';

  @override
  String get invoiceEditPaidNotice =>
      'Für diese Rechnung ist eine Zahlung erfasst, daher sind Lieferant und Betrag gesperrt. Sachkonto und Beschreibung können weiterhin geändert werden.';

  @override
  String get invoiceEditPaidHelper => 'Gesperrt: Eine Zahlung ist erfasst';

  @override
  String invoiceEditDueDateHint(String value) {
    return 'Fälligkeitsdatum, aktuell $value. Zum Ändern doppeltippen.';
  }

  @override
  String get warningsSectionTitle => 'Warnungen & Betrugshinweise';

  @override
  String get warningsPoMatchTitle => 'Bestellabgleich';

  @override
  String get warningsSeverityError => 'Fehler';

  @override
  String get warningsSeverityWarning => 'Warnung';

  @override
  String get warningsSeverityInfo => 'Info';

  @override
  String get warningsPoLabel => 'Bestellung';

  @override
  String warningsMatchLabel(String type) {
    return '$type-Abgleich';
  }

  @override
  String warningsVarianceLabel(String value) {
    return '$value % Abweichung';
  }

  @override
  String get erpStatusTitle => 'Buchhaltungssystem-Status';

  @override
  String get erpStatusReference => 'Buchhaltungssystem-Referenz';

  @override
  String get erpStatusDocumentId => 'Dokument-ID';

  @override
  String get erpStatusError => 'Fehler';

  @override
  String get erpStatusLastUpdate => 'Letzte Aktualisierung';

  @override
  String erpStatusActionBy(String action, String actor) {
    return '$action von $actor';
  }

  @override
  String get erpStatusStatus => 'Status';

  @override
  String get erpStatusOpensInErp => 'öffnet die Rechnung im Buchhaltungssystem';

  @override
  String get externalLinkOpenFailed => 'Der Link konnte nicht geöffnet werden';

  @override
  String get fileViewerPdfTitle => 'Rechnungs-PDF';

  @override
  String get fileViewerImageTitle => 'Rechnungsbild';

  @override
  String get fileViewerPdfError => 'PDF konnte nicht geladen werden';

  @override
  String get fileViewerImageError => 'Bild konnte nicht geladen werden';

  @override
  String get fileViewerRetry => 'Erneut versuchen';

  @override
  String get timelineNoActivity => 'Noch keine Aktivität';

  @override
  String get payTitle => 'Bezahlen';

  @override
  String get payTabQueue => 'Offen';

  @override
  String get payTabRuns => 'Läufe';

  @override
  String get paySummaryTotalPaid => 'Gesamt bezahlt';

  @override
  String get paySummaryPending => 'Ausstehend';

  @override
  String get paySummaryInQueue => 'Zahlbereit';

  @override
  String get paySummaryCardRebates => 'Karten-Rückvergütungen';

  @override
  String paySummaryPaymentsSubtitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count Zahlungen',
      one: '$count Zahlung',
    );
    return '$_temp0';
  }

  @override
  String get payQueueEmpty => 'Keine Rechnungen zur Zahlung';

  @override
  String payQueueLoadErrorPrefix(String error) {
    return 'Zahlungswarteschlange konnte nicht geladen werden: $error';
  }

  @override
  String payRunsLoadErrorPrefix(String error) {
    return 'Zahlungsläufe konnten nicht geladen werden: $error';
  }

  @override
  String payQueueDue(String date) {
    return 'Fällig $date';
  }

  @override
  String get payQueueNoDueDate => 'Kein Fälligkeitsdatum';

  @override
  String payQueueDiscount(String amount) {
    return 'Rabatt $amount';
  }

  @override
  String get payQueueOverdue => 'überfällig';

  @override
  String get payQueueSelected => 'ausgewählt';

  @override
  String get payQueueBlockedDuplicate => 'Mögliches Duplikat — ungeklärt';

  @override
  String get payQueueBlockedFraudFlag => 'Betrugsverdacht — ungeklärt';

  @override
  String get payQueueBlockedLineTotalMismatch =>
      'Positionssummen stimmen nicht überein — ungeklärt';

  @override
  String get payQueueBlockedPaymentReconciliation =>
      'Frühere Zahlung nicht abgestimmt — möglicherweise noch unterwegs';

  @override
  String get payQueueBlockedQualityHold =>
      'Qualitätssperre — Ware abgelehnt oder Prüfung ausstehend';

  @override
  String get payQueueBlockedPoMismatch =>
      'Weicht von der Bestellung ab — ungeklärt';

  @override
  String get payQueueBlockedVendorNotActive =>
      'Lieferant nicht verifiziert oder nicht aktiv — zuerst den Lieferanten verifizieren';

  @override
  String get payQueueBlockedCurrencyUnknown =>
      'Für diese Rechnung ist keine Währung erfasst — zuerst die Währung festlegen';

  @override
  String get payQueueBlockedAppliedCreditMismatch =>
      'Eine verrechnete Gutschrift passt nicht mehr zu Lieferant oder Währung dieser Rechnung — Rechnung zuerst korrigieren';

  @override
  String get payQueueBlockedFullyCredited =>
      'Vollständig durch Gutschriften gedeckt — nichts zu zahlen';

  @override
  String get payQueueBlockedLiveVirtualCard =>
      'Eine aktive virtuelle Karte beansprucht diese Rechnung — per Karte bezahlen';

  @override
  String get payQueueBlockedCardLeftByClosedPayment =>
      'Eine aktive Karte aus einer früheren Zahlung, die storniert, fehlgeschlagen oder abgebrochen wurde, ist für diese Rechnung noch offen — zuerst im Web schließen (oder abgleichen, falls belastet)';

  @override
  String get payQueueBlockedErpVoidInProgress =>
      'Der Beleg wird gerade im Buchhaltungssystem storniert — warten Sie, bis die Stornierung abgeschlossen ist';

  @override
  String get payQueueBlockedGeneric =>
      'Ungeklärte Ausnahme blockiert die Zahlung';

  @override
  String payQueueBlockedAnnounce(String reason) {
    return 'kann nicht bezahlt werden: $reason';
  }

  @override
  String payQueuePinnedMethod(String method) {
    return 'Zahlung per $method';
  }

  @override
  String payMethodLabel(String invoiceNumber) {
    return 'Zahlungsmethode für $invoiceNumber';
  }

  @override
  String get payMethodAch => 'ACH';

  @override
  String get payMethodWire => 'Überweisung';

  @override
  String get payMethodCheck => 'Scheck';

  @override
  String get payMethodVirtualCard => 'Virtuelle Karte';

  @override
  String paySelectedCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count Rechnungen ausgewählt',
      one: '$count Rechnung ausgewählt',
    );
    return '$_temp0';
  }

  @override
  String get payClear => 'Löschen';

  @override
  String get payCreateRun => 'Lauf erstellen';

  @override
  String payCreateRunFailed(String error) {
    return 'Lauf konnte nicht erstellt werden: $error';
  }

  @override
  String get payRunsEmpty => 'Keine Zahlungsläufe';

  @override
  String payRunSubtitle(int count, String date) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count Zahlungen',
      one: '$count Zahlung',
    );
    return '$_temp0 • $date';
  }

  @override
  String get payRunCfoRequiredSuffix => ' • CFO-Freigabe erforderlich';

  @override
  String payRunAnnounce(String amount, String status, String subtitle) {
    return 'Lauf $amount, $status, $subtitle';
  }

  @override
  String get payRunActions => 'Lauf-Aktionen';

  @override
  String get payRunActionExecute => 'Ausführen';

  @override
  String get payRunActionCancel => 'Stornieren';

  @override
  String get payRunActionApprove => 'Als CFO freigeben';

  @override
  String get payRunApproveTitle => 'Zahlungslauf freigeben?';

  @override
  String payRunApproveBody(String date, int count, String amount) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count Zahlungen',
      one: '$count Zahlung',
    );
    return 'Freigabe des am $date erstellten Laufs — $_temp0 über insgesamt $amount. Dies genehmigt die Ausführung; es wird kein Geld bewegt.';
  }

  @override
  String get payRunApproveConfirm => 'Freigeben';

  @override
  String payRunApproveFailed(String error) {
    return 'Freigabe fehlgeschlagen: $error';
  }

  @override
  String get payRunCfoBlocked =>
      'Dieser Lauf benötigt eine CFO-Freigabe, bevor er ausgeführt werden kann.';

  @override
  String get payRunExecuteTitle => 'Zahlungslauf ausführen?';

  @override
  String payRunExecuteBody(String amount) {
    return 'Dies sendet $amount über den konfigurierten Zahlungsdienstleister.';
  }

  @override
  String payRunExecuteFailed(String error) {
    return 'Ausführen fehlgeschlagen: $error';
  }

  @override
  String payRunCancelFailed(String error) {
    return 'Stornieren fehlgeschlagen: $error';
  }

  @override
  String get payRunStatusDraft => 'Entwurf';

  @override
  String get payRunStatusCompleted => 'Abgeschlossen';

  @override
  String get payRunStatusSubmitted => 'Eingereicht';

  @override
  String get payRunStatusPartial => 'Teilweise';

  @override
  String get payRunStatusFailed => 'Fehlgeschlagen';

  @override
  String get payRunStatusCancelled => 'Storniert';

  @override
  String get payConfirmCancel => 'Abbrechen';

  @override
  String get payConfirmExecute => 'Ausführen';

  @override
  String get loginAppName => 'FeohLedger';

  @override
  String get loginTagline => 'Kreditorenbuchhaltung, ganz einfach';

  @override
  String get loginWorkspace => 'Arbeitsbereich';

  @override
  String get loginWorkspaceHint => 'ihrefirma';

  @override
  String loginWorkspaceHelper(String address) {
    return 'Der erste Teil Ihrer Webadresse: $address';
  }

  @override
  String get loginWorkspaceHelperNoAddress =>
      'Der erste Teil der Webadresse Ihres Arbeitsbereichs';

  @override
  String get loginEmail => 'E-Mail';

  @override
  String get loginPassword => 'Passwort';

  @override
  String get loginShowPassword => 'Passwort anzeigen';

  @override
  String get loginHidePassword => 'Passwort verbergen';

  @override
  String get loginRequired => 'Erforderlich';

  @override
  String get loginSignIn => 'Anmelden';

  @override
  String get mfaTitle => 'Zwei-Faktor-Authentifizierung';

  @override
  String get mfaHeading => 'Bestätigen Sie Ihre Identität';

  @override
  String get mfaPromptEmail =>
      'Geben Sie den 6-stelligen Code ein, den wir Ihnen per E-Mail gesendet haben.';

  @override
  String get mfaPromptTotp =>
      'Geben Sie den 6-stelligen Code aus Ihrer Authenticator-App ein.';

  @override
  String get mfaEnforcedNotice =>
      'Ein Arbeitsbereich, dem Sie angehören, erfordert eine Zwei-Faktor-Authentifizierung. Bestätigen Sie jetzt mit einem E-Mail-Code und richten Sie anschließend in der Web-App eine Authenticator-App ein.';

  @override
  String get mfaCode => 'Code';

  @override
  String get mfaCodeRequired => 'Erforderlich';

  @override
  String get mfaCodeTooShort => 'Mindestens 6 Ziffern eingeben';

  @override
  String get mfaVerify => 'Bestätigen';

  @override
  String get mfaSending => 'Wird gesendet…';

  @override
  String get mfaResendEmailCode => 'E-Mail-Code erneut senden';

  @override
  String get mfaSendEmailCode => 'E-Mail-Code senden';

  @override
  String get mfaUseEmailInstead => 'Stattdessen einen E-Mail-Code verwenden';

  @override
  String get mfaUseAuthenticatorInstead =>
      'Stattdessen die Authenticator-App verwenden';

  @override
  String get mfaEmailedAnnounce =>
      'Ein Anmeldecode wurde Ihnen per E-Mail gesendet.';

  @override
  String get adminUsersTitle => 'Benutzerverwaltung';

  @override
  String get adminUsersSearchHint => 'Nach Name oder E-Mail suchen';

  @override
  String get adminUsersEmpty => 'Keine Benutzer gefunden';

  @override
  String get adminUsersLoadError => 'Benutzer konnten nicht geladen werden';

  @override
  String get adminUsersEditRoles => 'Rollen bearbeiten';

  @override
  String get adminUsersNoRoles => 'Keine Rollen';

  @override
  String get adminUsersDeactivate => 'Benutzer deaktivieren';

  @override
  String get adminUsersActivate => 'Benutzer aktivieren';

  @override
  String get adminUsersCannotDeactivateSelf =>
      'Sie können Ihr eigenes Konto nicht deaktivieren';

  @override
  String get adminUsersDeactivateHint =>
      'Meldet sie ab und blockiert die Anmeldung';

  @override
  String get adminUsersActivateHint => 'Stellt den Anmeldezugang wieder her';

  @override
  String get adminUsersRoleActive => 'aktiv';

  @override
  String get adminUsersRoleInactive => 'inaktiv';

  @override
  String get adminUsersInactiveBadge => 'Inaktiv';

  @override
  String adminUsersRolesUpdated(String name) {
    return 'Rollen für $name aktualisiert';
  }

  @override
  String adminUsersRolesUpdateFailed(String error) {
    return 'Rollen konnten nicht aktualisiert werden: $error';
  }

  @override
  String adminUsersActivated(String name) {
    return '$name aktiviert';
  }

  @override
  String adminUsersDeactivated(String name) {
    return '$name deaktiviert';
  }

  @override
  String adminUsersUpdateFailed(String name, String error) {
    return '$name konnte nicht aktualisiert werden: $error';
  }

  @override
  String get adminUsersCreateUser => 'Benutzer erstellen';

  @override
  String get adminUsersCreateTitle => 'Neuer Benutzer';

  @override
  String get adminUsersFieldFullName => 'Vollständiger Name';

  @override
  String get adminUsersFieldEmail => 'E-Mail';

  @override
  String get adminUsersFieldRoles => 'Rollen';

  @override
  String get adminUsersValidationNameRequired =>
      'Vollständiger Name ist erforderlich';

  @override
  String get adminUsersValidationEmailRequired => 'E-Mail ist erforderlich';

  @override
  String get adminUsersValidationEmailInvalid =>
      'Geben Sie eine gültige E-Mail-Adresse ein';

  @override
  String get adminUsersCreateSubmit => 'Erstellen';

  @override
  String get adminUsersCreating => 'Wird erstellt…';

  @override
  String adminUsersInvited(String name, String email) {
    return '$name eingeladen. Wir haben $email einen Link zum Festlegen des Passworts gesendet.';
  }

  @override
  String adminUsersCreateFailed(String error) {
    return 'Benutzer konnte nicht erstellt werden: $error';
  }

  @override
  String get adminUsersDelete => 'Benutzer löschen';

  @override
  String get adminUsersDeleteHint => 'Entfernt dieses Konto dauerhaft';

  @override
  String get adminUsersCannotDeleteSelf =>
      'Sie können Ihr eigenes Konto nicht löschen';

  @override
  String adminUsersDeleteConfirmTitle(String name) {
    return '$name löschen?';
  }

  @override
  String adminUsersDeleteConfirmBody(String name, String email) {
    return 'Dadurch wird $name ($email) dauerhaft entfernt. Dies kann nicht rückgängig gemacht werden.';
  }

  @override
  String adminUsersDeleted(String name) {
    return '$name gelöscht';
  }

  @override
  String adminUsersDeleteFailed(String name, String error) {
    return '$name konnte nicht gelöscht werden: $error';
  }

  @override
  String get orgSettingsTitle => 'Organisationseinstellungen';

  @override
  String get orgSettingsNoSettings => 'Keine Einstellungen';

  @override
  String get orgSettingsLoadError =>
      'Einstellungen konnten nicht geladen werden';

  @override
  String get orgSettingsSectionCompany => 'Unternehmen';

  @override
  String get orgSettingsSectionInvoiceDefaults => 'Rechnungsstandards';

  @override
  String get orgSettingsName => 'Name der Organisation';

  @override
  String get orgSettingsAddress => 'Adresse';

  @override
  String get orgSettingsPhone => 'Telefon';

  @override
  String get orgSettingsWebsite => 'Website';

  @override
  String get orgSettingsTaxId => 'Steuernummer';

  @override
  String get orgSettingsCity => 'Stadt';

  @override
  String get orgSettingsPostalCode => 'Postleitzahl';

  @override
  String get orgSettingsCountryCode => 'Ländercode';

  @override
  String get orgSettingsCountryCodeHelp =>
      'Zwei Buchstaben, z. B. DE oder GB. Erscheint als Käufer auf exportierten E-Rechnungen.';

  @override
  String get orgSettingsCountryCodeInvalid =>
      'Geben Sie einen zweistelligen Ländercode ein, z. B. DE oder GB';

  @override
  String get orgSettingsContactEmail => 'Kontakt-E-Mail';

  @override
  String get orgSettingsEmailInvalid =>
      'Geben Sie eine gültige E-Mail-Adresse ein';

  @override
  String get orgSettingsCurrency => 'Standardwährung';

  @override
  String get orgSettingsPaymentTerms => 'Zahlungsbedingungen';

  @override
  String get orgSettingsNumberPrefix => 'Rechnungsnummer-Präfix';

  @override
  String get orgSettingsGlAccount => 'Standard-Sachkonto';

  @override
  String get orgSettingsCostCenter => 'Standard-Kostenstelle';

  @override
  String get orgSettingsSave => 'Änderungen speichern';

  @override
  String get orgSettingsSaving => 'Wird gespeichert…';

  @override
  String orgSettingsFieldRequired(String label) {
    return '$label ist erforderlich';
  }

  @override
  String get orgSettingsSaved => 'Organisationseinstellungen gespeichert';

  @override
  String orgSettingsSaveFailed(String error) {
    return 'Speichern fehlgeschlagen: $error';
  }

  @override
  String get workflowsTitle => 'Workflows';

  @override
  String get workflowsEmpty => 'Keine Workflows gefunden';

  @override
  String get workflowsLoadError => 'Workflows konnten nicht geladen werden';

  @override
  String get workflowsStatusActive => 'Aktiv';

  @override
  String get workflowsStatusInactive => 'Inaktiv';

  @override
  String get workflowsDefault => 'Standard';

  @override
  String workflowsStepCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count Schritte',
      one: '$count Schritt',
    );
    return '$_temp0';
  }

  @override
  String get workflowDetailFallbackTitle => 'Workflow';

  @override
  String workflowDetailErrorPrefix(String error) {
    return 'Workflow konnte nicht geladen werden: $error';
  }

  @override
  String get workflowDetailNoSteps => 'Dieser Workflow hat keine Schritte.';

  @override
  String get workflowDetailDefaultWorkflow => 'Standard-Workflow';

  @override
  String workflowDetailStepNumber(int number) {
    return 'Schritt $number';
  }

  @override
  String get workflowDetailStepEnabled => 'Aktiviert';

  @override
  String get workflowDetailStepDisabled => 'Deaktiviert';

  @override
  String workflowDetailApproverCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count Genehmiger',
      one: '$count Genehmiger',
    );
    return '$_temp0';
  }

  @override
  String get workflowDetailStepNotRun => 'Wird bei Rechnungen nicht ausgeführt';

  @override
  String get cashFlowTitle => 'Cashflow-Prognose';

  @override
  String cashFlowErrorPrefix(String error) {
    return 'Fehler: $error';
  }

  @override
  String cashFlowHorizonDays(int days) {
    return '$days Tage';
  }

  @override
  String get cashFlowLowBalanceAlert => 'Warnung: niedriger Kontostand';

  @override
  String cashFlowBreachSingle(
    String threshold,
    String period,
    String shortfall,
  ) {
    return 'Voraussichtlich unter dem Mindestsaldo von $threshold in $period (Unterdeckung $shortfall).';
  }

  @override
  String cashFlowBreachMultiple(int count, String period, String shortfall) {
    return '$count Zeiträume fallen voraussichtlich unter den Mindestsaldo. Schlimmster: $period, Unterdeckung $shortfall.';
  }

  @override
  String get cashFlowMinimum => 'Mindest';

  @override
  String get cashFlowOpeningBalance => 'Anfangssaldo';

  @override
  String get cashFlowProjectedEnd => 'Prognostiziertes Ende';

  @override
  String cashFlowProjectedEndSubtitle(int days) {
    return 'in $days Tagen';
  }

  @override
  String get cashFlowCommittedOut => 'Fest zugesagt';

  @override
  String get cashFlowCommittedSubtitle => 'feste Zusagen';

  @override
  String get cashFlowPendingOut => 'Ausstehend';

  @override
  String get cashFlowPendingSubtitle => 'laufende Pipeline';

  @override
  String get cashFlowOpeningSourceProvider => 'von Bank synchronisiert';

  @override
  String get cashFlowOpeningSourceSettings => 'gespeicherter Saldo';

  @override
  String get cashFlowOpeningSourceQuery => 'manuell';

  @override
  String get cashFlowOpeningSourceUnset => 'Saldo festlegen';

  @override
  String get cashFlowProjectedOutflows => 'Prognostizierte Abflüsse';

  @override
  String get cashFlowNoOutflows =>
      'Keine prognostizierten Abflüsse in diesem Zeitraum.';

  @override
  String cashFlowInvoiceCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count Rechnungen',
      one: '$count Rechnung',
    );
    return '$_temp0';
  }

  @override
  String cashFlowCommittedAmount(String amount) {
    return 'zugesagt $amount';
  }

  @override
  String cashFlowPendingAmount(String amount) {
    return 'ausstehend $amount';
  }

  @override
  String cashFlowOverdueAmount(String amount) {
    return 'überfällig $amount';
  }

  @override
  String cashFlowOverdueSuffix(String amount) {
    return ', davon $amount bereits überfällig';
  }

  @override
  String cashFlowForecastOverdue(int count, String amount) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count Rechnungen',
      one: '$count Rechnung',
    );
    return '$amount aus $_temp0 ist bereits überfällig. Jetzt geschuldet, daher in der ersten Periode berücksichtigt.';
  }

  @override
  String get cashFlowPosition => 'Liquiditätsstatus';

  @override
  String get cashFlowNoPosition =>
      'Keine Liquiditätsprognose für diesen Zeitraum.';

  @override
  String cashFlowOutAmount(String amount) {
    return 'Abfluss $amount';
  }

  @override
  String cashFlowForecastRowLabel(
    String period,
    String scheduled,
    String committed,
    String pending,
    int count,
  ) {
    return '$period: geplant $scheduled, zugesagt $committed, ausstehend $pending, $count Rechnungen';
  }

  @override
  String cashFlowPositionRowLabel(
    String period,
    String opening,
    String outflow,
    String closing,
  ) {
    return '$period: Anfang $opening, Abfluss $outflow, Ende $closing';
  }

  @override
  String get cashFlowBelowThresholdSuffix => ', unter dem Schwellenwert';

  @override
  String cashFlowLowBalanceAlertLabel(String message) {
    return 'Warnung: niedriger Kontostand. $message';
  }

  @override
  String cashFlowForecastUnconverted(int count, String currency) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count Rechnungen',
      one: '$count Rechnung',
    );
    return 'Teilweise: $_temp0 ohne Wechselkurs in $currency, zum Nennwert erfasst – in diesem Umfang mischen diese Abflüsse und die fest zugesagten und ausstehenden Summen oben Währungen.';
  }

  @override
  String cashFlowPositionUnconverted(int count, String currency) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count Rechnungen',
      one: '$count Rechnung',
    );
    return 'Nicht umgerechnet: $_temp0 ohne Wechselkurs in $currency, zum Nennwert gezählt — der laufende Saldo unten und das prognostizierte Ende oben vermischen dadurch Währungen. Erfassen Sie den fehlenden Kurs, bevor Sie auf Basis dieser Zahlen handeln.';
  }

  @override
  String get contractsTitle => 'Verträge';

  @override
  String get contractsSearchHint => 'Verträge suchen …';

  @override
  String get contractsEmpty => 'Keine Verträge gefunden';

  @override
  String get contractsFilterDraft => 'Entwurf';

  @override
  String get contractsFilterActive => 'Aktiv';

  @override
  String get contractsFilterExpired => 'Abgelaufen';

  @override
  String get contractsFilterTerminated => 'Gekündigt';

  @override
  String get contractsFilterCancelled => 'Storniert';

  @override
  String get contractDetailTitle => 'Vertragsdetails';

  @override
  String contractDetailErrorPrefix(String error) {
    return 'Fehler: $error';
  }

  @override
  String get contractDetailUntitled => 'Unbenannter Vertrag';

  @override
  String get contractDetailFieldContractNumber => 'Vertragsnr.';

  @override
  String get contractDetailFieldVendor => 'Lieferant';

  @override
  String get contractDetailFieldType => 'Typ';

  @override
  String get contractDetailFieldCurrency => 'Währung';

  @override
  String get contractDetailFieldSpendLimit => 'Ausgabenlimit';

  @override
  String get contractDetailNotToExceed => ' (nicht zu überschreiten)';

  @override
  String get contractDetailFieldStartDate => 'Startdatum';

  @override
  String get contractDetailFieldEndDate => 'Enddatum';

  @override
  String get contractDetailFieldSigned => 'Unterzeichnet';

  @override
  String get contractDetailFieldAutoRenew => 'Automatische Verlängerung';

  @override
  String get contractDetailYes => 'Ja';

  @override
  String get contractDetailNo => 'Nein';

  @override
  String get contractDetailFieldRenewalTerm => 'Verlängerungslaufzeit';

  @override
  String contractDetailRenewalTermMonths(int months) {
    return '$months Monate';
  }

  @override
  String get contractDetailFieldRenewalNotice => 'Kündigungsfrist';

  @override
  String contractDetailRenewalNoticeDays(int days) {
    return '$days Tage';
  }

  @override
  String get contractDetailFieldPaymentTerms => 'Zahlungsbedingungen';

  @override
  String get contractDetailFieldDescription => 'Beschreibung';

  @override
  String get contractDetailFieldCreated => 'Erstellt';

  @override
  String get contractDetailSectionSpend => 'Ausgaben';

  @override
  String get contractDetailSectionLineItems => 'Positionen';

  @override
  String get contractDetailSpendInvoiced => 'In Rechnung gestellt';

  @override
  String contractDetailSpendInvoiceCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count Rechnungen',
      one: '$count Rechnung',
    );
    return '$_temp0';
  }

  @override
  String get contractDetailSpendOverLimit => 'Über Limit';

  @override
  String get contractDetailSpendRemaining => 'Verbleibend';

  @override
  String contractDetailSpendOfLimit(String limit) {
    return 'von $limit';
  }

  @override
  String get contractDetailSpendNoLimit => 'kein Limit festgelegt';

  @override
  String get contractDetailLineItemFallback => 'Position';

  @override
  String contractDetailLineQty(String quantity) {
    return 'Menge $quantity';
  }

  @override
  String contractDetailLineUnitPrice(String price) {
    return '@ $price';
  }

  @override
  String contractDetailLineGl(String account) {
    return 'Sachkonto $account';
  }

  @override
  String get contractActivate => 'Aktivieren';

  @override
  String get contractActivated => 'Vertrag aktiviert';

  @override
  String get contractActivateFailed =>
      'Vertrag konnte nicht aktiviert werden – bitte erneut versuchen';

  @override
  String get contractTerminate => 'Kündigen';

  @override
  String get contractTerminateTitle => 'Vertrag kündigen';

  @override
  String get contractTerminateBody =>
      'Damit wird der Vertrag vorzeitig beendet. Dies kann nicht rückgängig gemacht werden. Fortfahren?';

  @override
  String get contractTerminated => 'Vertrag gekündigt';

  @override
  String get contractTerminateFailed =>
      'Vertrag konnte nicht gekündigt werden – bitte erneut versuchen';

  @override
  String get contractCancel => 'Vertrag stornieren';

  @override
  String get contractCancelTitle => 'Vertrag stornieren';

  @override
  String get contractCancelBody =>
      'Damit wird der Vertrag zurückgezogen – es können keine weiteren Rechnungen mehr zugeordnet werden. Dies kann nicht rückgängig gemacht werden. Fortfahren?';

  @override
  String get contractCancelled => 'Vertrag storniert';

  @override
  String get contractCancelFailed =>
      'Vertrag konnte nicht storniert werden – bitte erneut versuchen';

  @override
  String get exceptionDetailTitle => 'Ausnahme';

  @override
  String exceptionDetailErrorPrefix(String error) {
    return 'Ausnahme konnte nicht geladen werden: $error';
  }

  @override
  String get exceptionDetailOverdue => 'Überfällig';

  @override
  String get exceptionDetailSectionDescription => 'Beschreibung';

  @override
  String exceptionDetailPoRematch(String po, String erp, String date) {
    return 'Bestellung $po wurde am $date in $erp geändert; eine erneute Prüfung stimmt jetzt überein. Prüfen Sie sie, um die Sperre aufzuheben.';
  }

  @override
  String exceptionDetailPoRematchNoDate(String po, String erp) {
    return 'Bestellung $po wurde in $erp geändert; eine erneute Prüfung stimmt jetzt überein. Prüfen Sie sie, um die Sperre aufzuheben.';
  }

  @override
  String exceptionDetailPoRematchNoPo(String erp) {
    return 'Die Bestellung wurde in $erp geändert; eine erneute Prüfung stimmt jetzt überein. Prüfen Sie sie, um die Sperre aufzuheben.';
  }

  @override
  String erpRefusalVendorNotLinked(String provider) {
    return 'Dieser Lieferant ist noch nicht in $provider. Synchronisieren Sie die Lieferanten aus $provider oder legen Sie den Lieferanten dort an und versuchen Sie es dann erneut.';
  }

  @override
  String erpRefusalAccountNotLinked(String provider, String accounts) {
    return 'Nicht mit einem Konto in $provider verknüpft: $accounts. Synchronisieren Sie den Kontenplan aus $provider oder kontieren Sie die Rechnung auf ein verknüpftes Konto um und versuchen Sie es dann erneut.';
  }

  @override
  String erpRefusalAccountNotLinkedUncoded(String provider) {
    return 'Eine Position hat kein Sachkonto, und die Rechnung hat keines, auf das zurückgegriffen werden kann. Kontieren Sie sie auf ein mit $provider verknüpftes Konto und versuchen Sie es dann erneut.';
  }

  @override
  String get erpRefusalNotConnected =>
      'Das Buchhaltungssystem ist nicht verbunden oder die Verbindung ist abgelaufen. Ein Administrator kann es unter Organisation neu verbinden; versuchen Sie es dann erneut.';

  @override
  String get erpRefusalInvoiceDueBeforeDate =>
      'Diese Rechnung ist vor ihrem Rechnungsdatum fällig, was das Buchhaltungssystem ablehnt. Korrigieren Sie die Daten und versuchen Sie es erneut.';

  @override
  String erpRefusalAmountMismatch(String provider) {
    return 'Die Positionsbeträge ergeben nicht den genehmigten Betrag, daher wurde die Rechnung nicht an $provider gesendet. Korrigieren Sie die Positionen oder die Steuer und versuchen Sie es dann erneut.';
  }

  @override
  String get erpRefusalLineAmountMissing =>
      'Eine Position hat keinen Betrag – weder eine Summe noch Menge und Einzelpreis, aus denen er sich berechnen ließe. Ergänzen Sie ihn und versuchen Sie es dann erneut.';

  @override
  String erpRefusalPostedTotalMismatch(String provider) {
    return '$provider hat einen anderen Gesamtbetrag als den genehmigten berechnet (oft wegen eines Standardsteuercodes), daher wurde die Rechnung nicht übernommen. Prüfen Sie die Steuereinstellungen des Lieferanten und der Konten in $provider und versuchen Sie es dann erneut.';
  }

  @override
  String erpRefusalPostedTotalUnconfirmed(String provider) {
    return 'Die Rechnung wurde in $provider angelegt, aber $provider hat ihren Gesamtbetrag nicht gemeldet, daher kann sie nicht bestätigt werden. Prüfen Sie die Rechnung in $provider, bevor Sie es erneut versuchen.';
  }

  @override
  String erpRefusalPreviousBillRemoved(String provider) {
    return 'Jede für diese Rechnung gesendete Buchung wurde in $provider gelöscht oder storniert, daher wird sie nicht automatisch erneut gesendet. Prüfen Sie $provider und fragen Sie dann einen Administrator, wie es weitergeht.';
  }

  @override
  String erpRefusalTaxNotItemised(String provider) {
    return '$provider benötigt die Steuer je Position, diese Rechnung weist sie aber nur insgesamt aus. Erfassen Sie die Steuer je Position und versuchen Sie es dann erneut.';
  }

  @override
  String erpRefusalTaxRateUnresolved(String provider) {
    return '$provider hat keinen Steuersatz, der zur Steuer dieser Rechnung passt. Legen Sie den Satz in $provider an oder korrigieren Sie die Steuer und versuchen Sie es dann erneut.';
  }

  @override
  String erpRefusalMissingDates(String provider) {
    return '$provider benötigt ein Rechnungsdatum und ein Fälligkeitsdatum. Ergänzen Sie beide und versuchen Sie es dann erneut.';
  }

  @override
  String erpRefusalBillRefused(String provider) {
    return '$provider hat diese Rechnung abgelehnt und nicht angelegt. Gleichen Sie Lieferant, Konten, Daten und Beträge der Rechnung mit $provider ab, korrigieren Sie sie, und versuchen Sie es dann erneut.';
  }

  @override
  String erpRefusalDuplicateNumber(String provider) {
    return '$provider enthält bereits eine Rechnung mit dieser Rechnungsnummer. Prüfen Sie $provider auf ein Duplikat, bevor Sie es erneut versuchen.';
  }

  @override
  String erpRefusalDocNumberTooLong(String provider) {
    return 'Die Rechnungsnummer ist länger, als $provider zulässt. Kürzen Sie sie und versuchen Sie es dann erneut.';
  }

  @override
  String erpRefusalCurrencyUnknown(String provider) {
    return '$provider meldet keine Hauswährung, daher kann die Währung der Rechnung nicht geprüft werden. Legen Sie die Hauswährung in $provider fest und versuchen Sie es dann erneut.';
  }

  @override
  String erpRefusalCurrencyNotEnabled(String provider) {
    return 'Diese Rechnung ist nicht in der Hauswährung von $provider, und Fremdwährungen sind dort deaktiviert. Aktivieren Sie Fremdwährungen in $provider oder korrigieren Sie die Währung und versuchen Sie es dann erneut.';
  }

  @override
  String erpRefusalIdempotencyLookupIncomplete(String provider) {
    return '$provider konnte nicht bestätigen, ob diese Rechnung bereits gesendet wurde, daher wurde sie nicht erneut gesendet. Versuchen Sie es in einigen Minuten erneut.';
  }

  @override
  String erpRefusalPurchasesNotPermitted(String provider) {
    return '$provider hat das Anlegen dieser Rechnung nicht erlaubt. Mit dem Tarif Accounting Start können keine Eingangsrechnungen angelegt werden, oder dem verbundenen Sage-Benutzer fehlt der Zugriff auf Einkäufe. Wechseln Sie den Tarif oder geben Sie diesem Benutzer in $provider Zugriff auf Einkäufe, und versuchen Sie es dann erneut.';
  }

  @override
  String erpRefusalExistingInvoiceNotOpen(String provider) {
    return '$provider enthält diese Rechnung bereits, und sie ist kein Entwurf mehr, daher kann sie von hier aus nicht geändert werden. Prüfen Sie sie in $provider.';
  }

  @override
  String erpRefusalLineAmountPrecision(String provider) {
    return 'Ein Positionsbetrag hat mehr Nachkommastellen, als diese Währung in $provider zulässt. Runden Sie ihn und versuchen Sie es dann erneut.';
  }

  @override
  String erpRefusalPayToVendorDiffers(String provider) {
    return 'In $provider ist für diese Rechnung ein anderer Zahlungsempfänger als der genehmigte Lieferant eingetragen (Zahlung an Kreditor), daher wurde sie nicht als diese Rechnung gebucht. Prüfen Sie den Zahlungsempfänger auf der Rechnung und auf der Kreditorenkarte in $provider und versuchen Sie es dann erneut.';
  }

  @override
  String erpRefusalBillNotPosted(String provider) {
    return '$provider enthält diese Rechnung, zeigt sie aber noch nicht als gebucht an, meist weil sie dort auf Genehmigung wartet. Genehmigen Sie sie in $provider und versuchen Sie es dann erneut. Sie wird nicht doppelt angelegt.';
  }

  @override
  String erpRefusalBillRejected(String provider) {
    return '$provider enthält diese Rechnung, sie wurde dort aber abgelehnt oder storniert und wird daher nie gebucht. Löschen Sie sie in $provider oder erfassen Sie sie neu, bevor Sie es erneut versuchen, und schließen Sie diese Rechnung nicht ab: Niemand würde sie bezahlen.';
  }

  @override
  String erpRefusalCurrencyNotSetUp(String provider) {
    return '$provider hat keine aktive Währung mit dem Währungscode dieser Rechnung. Legen Sie die Währung in $provider an oder aktivieren Sie sie wieder (für eine Fremdwährung müssen mehrere Währungen aktiviert sein), oder korrigieren Sie die Währung der Rechnung, und versuchen Sie es dann erneut.';
  }

  @override
  String erpRefusalCurrencyNotSupported(String provider) {
    return '$provider nimmt Rechnungen nur in der eigenen Währung des Unternehmens an. Korrigieren Sie die Währung oder erfassen Sie die Rechnung direkt in $provider.';
  }

  @override
  String erpRefusalForeignCurrencySupplier(String provider) {
    return 'Dieser Lieferant ist in $provider für eine Fremdwährung eingerichtet, auf die von hier aus nicht gebucht werden kann. Erfassen Sie die Rechnung direkt in $provider.';
  }

  @override
  String erpRefusalCorrelationTotalMismatch(String provider) {
    return '$provider enthält bereits eine Rechnung aus einem früheren Versuch mit einem anderen Gesamtbetrag. Prüfen Sie diese Rechnung in $provider, bevor Sie es erneut versuchen.';
  }

  @override
  String erpRefusalTaxTypeNotResolved(String provider) {
    return 'Der Steuertyp eines Kontos in $provider ist kein fester Satz, daher kann die Steuer nicht herausgerechnet werden. Weisen Sie dem Konto in $provider einen Steuertyp zu und versuchen Sie es dann erneut.';
  }

  @override
  String erpRefusalTaxMismatch(String provider) {
    return 'Die Steuer, die $provider buchen würde, weicht von der Steuer auf der Rechnung ab. Prüfen Sie die Steuertypen der Konten in $provider oder korrigieren Sie die Steuer und versuchen Sie es dann erneut.';
  }

  @override
  String erpRefusalTaxNotStated(String provider) {
    return 'Die Rechnung weist keine Steuer aus, ihre Konten sind in $provider aber steuerpflichtig. Erfassen Sie die Steuer der Rechnung und versuchen Sie es dann erneut.';
  }

  @override
  String erpRefusalSubscriptionKeyMissing(String provider) {
    return 'Der Abonnementschlüssel für $provider fehlt. Ein Administrator kann ihn unter Organisation hinzufügen; versuchen Sie es dann erneut.';
  }

  @override
  String erpRefusalApAccountNotConfigured(String provider) {
    return 'Für $provider ist kein Kreditorenkonto festgelegt. Ein Administrator kann es unter Organisation festlegen; versuchen Sie es dann erneut.';
  }

  @override
  String erpRefusalCurrencyNotConfigured(String provider) {
    return 'Für $provider ist keine Buchungswährung festgelegt. Ein Administrator kann sie unter Organisation festlegen; versuchen Sie es dann erneut.';
  }

  @override
  String erpRefusalCurrencyMismatch(String provider) {
    return 'Die Währung der Rechnung ist nicht die Buchungswährung von $provider. Korrigieren Sie die Währung und versuchen Sie es dann erneut.';
  }

  @override
  String erpRefusalInvoiceDateMissing(String provider) {
    return '$provider benötigt ein Rechnungsdatum. Ergänzen Sie es und versuchen Sie es dann erneut.';
  }

  @override
  String erpRefusalDueDateMissing(String provider) {
    return '$provider benötigt ein Fälligkeitsdatum. Ergänzen Sie es und versuchen Sie es dann erneut.';
  }

  @override
  String erpRefusalAmountNotPositive(String provider) {
    return '$provider nimmt nur Rechnungen über einen Betrag größer als null an. Korrigieren Sie den Betrag oder erfassen Sie stattdessen eine Gutschrift.';
  }

  @override
  String erpRefusalJobUnconfirmed(String provider) {
    return '$provider hat die Rechnung angenommen, aber noch nicht bestätigt, dass sie angelegt wurde. Versuchen Sie es erneut, um nachzusehen – sie wird nicht doppelt gesendet.';
  }

  @override
  String erpRefusalJobFailed(String provider) {
    return '$provider hat die Rechnung angenommen, aber der Hintergrundauftrag ist fehlgeschlagen und hat nichts angelegt. Prüfen Sie Lieferant, Konten, Transaktionscodes und Buchungszeitraum in $provider, und versuchen Sie es dann erneut.';
  }

  @override
  String erpRefusalCallBudgetTenant(String provider) {
    return 'Dieser Arbeitsbereich hat seinen Anteil an den heutigen $provider-API-Aufrufen verbraucht, daher hat FeohLedger keinen Aufruf gesendet. Das Kontingent wird um Mitternacht UTC zurückgesetzt – versuchen Sie es dann erneut.';
  }

  @override
  String erpRefusalCallBudgetQuota(String provider) {
    return '$provider hat die API-Aufrufe für das von FeohLedger genutzte Abonnement pausiert (das Tageskontingent ist verbraucht), daher hat FeohLedger keinen Aufruf gesendet. Es wird um Mitternacht UTC zurückgesetzt – versuchen Sie es dann erneut.';
  }

  @override
  String erpRefusalCallBudgetRateLimited(String provider) {
    return '$provider hat FeohLedger gebeten, langsamer zu werden, daher wurde kein Aufruf gesendet. Versuchen Sie es in einer Minute erneut.';
  }

  @override
  String erpRefusalBillLeftUnposted(String provider) {
    return '$provider führt diese Rechnung als Entwurf oder zur Genehmigung, nicht gebucht, daher steht dort noch nichts in der Kreditorenbuchhaltung. Buchen oder genehmigen Sie sie in $provider, und versuchen Sie es dann erneut.';
  }

  @override
  String erpRefusalMergeSyncPending(String provider) {
    return '$provider hat die Rechnungen seit einem früheren Sendeversuch mit unbekanntem Ausgang noch nicht synchronisiert, daher könnte die Rechnung dort bereits vorhanden sein. Es wurde nichts gesendet. Versuchen Sie es nach der nächsten Rechnungssynchronisierung in $provider erneut: Ist die Rechnung dann vorhanden, wird sie verknüpft statt ein zweites Mal angelegt.';
  }

  @override
  String get erpRefusalCredentialsUnavailable =>
      'Die Buchhaltungssystem-Zugangsdaten konnten gerade nicht geöffnet werden. Versuchen Sie es in einigen Minuten erneut; wenn es weiterhin fehlschlägt, wenden Sie sich an einen Administrator.';

  @override
  String get erpRefusalCredentialSuspended =>
      'Die Buchhaltungssystem-Zugangsdaten sind pausiert, weil die Person, die sie zuletzt gesetzt hat, nicht mehr für sie bürgen kann; es wurde nichts gesendet. Der Inhaber oder ein eigener Admin bestätigt sie unter Ausgesetzte Einstellungen, dann erneut versuchen.';

  @override
  String erpRefusalPeriodClosed(String provider) {
    return '$provider hat diese Rechnung abgelehnt, weil ihr Datum in einem abgeschlossenen Zeitraum liegt (die Bücher sind geschlossen). Ändern Sie das Rechnungsdatum oder öffnen Sie den Zeitraum in $provider wieder, und versuchen Sie es dann erneut.';
  }

  @override
  String erpRefusalVendorInactive(String provider) {
    return '$provider hat diese Rechnung abgelehnt, weil der Lieferant dort inaktiv oder gelöscht ist. Aktivieren Sie den Lieferanten in $provider, und versuchen Sie es dann erneut.';
  }

  @override
  String erpRefusalAccountInactive(String provider, String accounts) {
    return '$provider hat diese Rechnung abgelehnt, weil $accounts dort inaktiv oder gelöscht ist. Aktivieren Sie das Konto in $provider oder kontieren Sie die Rechnung auf ein aktives Konto um, und versuchen Sie es dann erneut.';
  }

  @override
  String erpRefusalReferenceInvalid(String provider, String code) {
    return '$provider hat diese Rechnung abgelehnt, weil sie auf einen Lieferanten oder ein Konto verweist, das dort nicht akzeptiert wird (Intuit-Fehler $code). Prüfen Sie, ob der Lieferant und jedes Konto der Rechnung in $provider existieren und aktiv sind, synchronisieren Sie sie erneut, und versuchen Sie es dann erneut.';
  }

  @override
  String erpRefusalCompanySubscriptionInactive(String provider) {
    return '$provider hat diese Rechnung abgelehnt, weil das Abonnement des Unternehmens abgelaufen, gekündigt oder von einem Zahlungsproblem betroffen ist. Klären Sie das in $provider, und versuchen Sie es dann erneut.';
  }

  @override
  String erpRefusalIntuitFault(String provider, String code) {
    return '$provider hat diese Rechnung abgelehnt (Intuit-Fehler $code). Gleichen Sie die Angaben der Rechnung mit $provider ab und korrigieren Sie sie, und versuchen Sie es dann erneut. Wenn es weiterhin fehlschlägt, nennen Sie einem Administrator den Fehlercode.';
  }

  @override
  String erpRefusalPaymentAccountNotMapped(String provider) {
    return '$provider wurde über diese Zahlung nicht informiert: Es ist kein Konto festgelegt, von dem sie verbucht wird. Wählen Sie das Konto für Rechnungszahlungen unter Organisation → Buchhaltungssystem-Integration und wiederholen Sie dann den Zahlungsabgleich.';
  }

  @override
  String erpRefusalBillNotInErp(String provider) {
    return 'Die Rechnung, für die diese Zahlung bestimmt war, ist in $provider nicht mehr vorhanden (sie wurde dort gelöscht), daher wurde die Zahlung dort nicht verbucht. Prüfen Sie die Rechnung in $provider.';
  }

  @override
  String erpRefusalPaymentExceedsBalance(String provider) {
    return '$provider zeigt für diese Rechnung einen geringeren offenen Betrag als diese Zahlung; eine Verbuchung würde die Rechnung überzahlen. Prüfen Sie, was in $provider bereits bezahlt wurde.';
  }

  @override
  String erpRefusalBillPaymentVoided(String provider) {
    return 'Diese Zahlung wurde in $provider verbucht und dort anschließend storniert, daher wird sie nicht erneut verbucht. Entscheiden Sie in $provider, ob die Rechnung bezahlt ist.';
  }

  @override
  String erpRefusalPaymentsScopeMissing(String provider) {
    return '$provider wurde verbunden, bevor FeohLedger die Berechtigung zum Verbuchen von Zahlungen angefordert hat, daher wird diese Zahlung dort nicht verbucht. Verbinden Sie $provider in den Organisationseinstellungen neu, um sie zu erteilen, und verbuchen Sie die Zahlung dann in $provider oder versuchen Sie es erneut.';
  }

  @override
  String erpRefusalBillKeyShared(String provider) {
    return '$provider hat bereits eine Rechnung mit diesem Lieferanten und dieser Rechnungsnummer, und eine andere Rechnung in FeohLedger hat denselben Lieferanten und dieselbe Nummer. Daher wurde diese Rechnung in $provider nicht mit dieser Rechnung verknüpft und keine zweite angelegt. Prüfen Sie in $provider, zu welcher Rechnung sie gehört. Ist die Nummer dieser Rechnung falsch, korrigieren Sie sie und versuchen Sie es erneut; andernfalls fragen Sie einen Administrator, wie weiter vorzugehen ist.';
  }

  @override
  String erpRefusalExceptionBlocksExport(String type) {
    return 'Diese Rechnung hat eine offene Ausnahme ($type). Lösen oder verwerfen Sie sie unter Ausnahmen und senden Sie die Rechnung dann an das Buchhaltungssystem.';
  }

  @override
  String erpRefusalExceptionBlocksExportPossiblyPosted(String type) {
    return 'Diese Rechnung hat eine offene Ausnahme ($type), und ein früherer Versuch hat die Rechnung möglicherweise bereits im Buchhaltungssystem angelegt. Prüfen Sie das Buchhaltungssystem, bevor jemand sie bezahlt, und lösen oder verwerfen Sie die Ausnahme dann unter Ausnahmen.';
  }

  @override
  String get erpRefusalPaymentBlocksExport =>
      'FeohLedger bezahlt diese Rechnung bereits: Es gibt eine aktive Zahlung dafür. Brechen Sie ihren Zahlungslauf ab oder stornieren Sie die Zahlung, bevor Sie die Rechnung an das Buchhaltungssystem senden.';

  @override
  String get erpRefusalPaymentBlocksExportPossiblyPosted =>
      'FeohLedger bezahlt diese Rechnung bereits, und ein früherer Versuch hat die Rechnung möglicherweise bereits im Buchhaltungssystem angelegt. Prüfen Sie das Buchhaltungssystem und stellen Sie sicher, dass niemand die Rechnung dort zusätzlich bezahlt.';

  @override
  String get erpRefusalVendorBlocked =>
      'Der Lieferant dieser Rechnung ist für Zahlungen gesperrt. Heben Sie die Sperre auf, bevor Sie die Rechnung an das Buchhaltungssystem senden.';

  @override
  String get erpRefusalVendorSanctionsMatch =>
      'Der Lieferant dieser Rechnung wurde auf einer Sanktionsliste gefunden. Prüfen Sie das Screening des Lieferanten, bevor Sie die Rechnung an das Buchhaltungssystem senden.';

  @override
  String get erpRefusalVendorSanctionsReview =>
      'Der Lieferant dieser Rechnung wartet auf die Prüfung seines Sanktions-Screenings. Prüfen Sie den Lieferanten nach Abschluss der Prüfung erneut und senden Sie die Rechnung dann an das Buchhaltungssystem.';

  @override
  String get erpRefusalVendorRejected =>
      'Der Lieferant dieser Rechnung wurde abgelehnt. Ordnen Sie die Rechnung dem richtigen Lieferanten zu, bevor Sie sie an das Buchhaltungssystem senden.';

  @override
  String get erpRefusalVendorStatusUnknown =>
      'Der Lieferant dieser Rechnung hat einen Status, mit dem sie nicht an das Buchhaltungssystem gesendet werden kann. Setzen Sie den Lieferanten auf aktiv, bevor Sie die Rechnung an das Buchhaltungssystem senden.';

  @override
  String get erpRefusalVendorHoldPossiblyPosted =>
      'Ein früherer Versuch hat die Rechnung möglicherweise bereits im Buchhaltungssystem angelegt; prüfen Sie dort, bevor jemand sie bezahlt.';

  @override
  String get erpRefusalCurrencyBlocksExport =>
      'Diese Rechnung hat keine gültige Währung. Legen Sie ihre Währung fest, bevor Sie sie an das Buchhaltungssystem senden.';

  @override
  String get erpRefusalRetriesExhausted =>
      'Für diese Übertragung waren keine Versuche mehr übrig, daher wurde diesmal kein Versuch unternommen. Versuchen Sie es erneut, um sie mit neuen Versuchen zu senden.';

  @override
  String get erpRefusalPushInterrupted =>
      'Diese Übertragung wurde unterbrochen und nie abgeschlossen. Sie ist zu alt (oder älter als die aktuelle Buchhaltungssystem-Verbindung), um sie ungeprüft erneut zu senden. Stellen Sie sicher, dass die Rechnung nicht schon im Buchhaltungssystem ist, und versuchen Sie es dann erneut.';

  @override
  String get erpRefusalCardBlocksExport =>
      'Für die Zahlung dieser Rechnung wurde eine virtuelle Karte ausgestellt. Stornieren Sie die Karte, bevor Sie die Rechnung an das Buchhaltungssystem senden.';

  @override
  String get erpRefusalCardBlocksExportPossiblyPosted =>
      'Für die Zahlung dieser Rechnung wurde eine virtuelle Karte ausgestellt, und ein früherer Versuch hat die Rechnung möglicherweise bereits im Buchhaltungssystem angelegt. Prüfen Sie das Buchhaltungssystem und stellen Sie sicher, dass niemand die Rechnung dort zusätzlich bezahlt.';

  @override
  String get erpRefusalTypeDuplicate => 'Doppelte Rechnung';

  @override
  String get erpRefusalTypeFraudFlag => 'Betrugshinweis';

  @override
  String exceptionDetailErpPaymentTitle(String erp) {
    return 'Von $erp gemeldete Zahlung';
  }

  @override
  String exceptionDetailErpPaymentAmount(String erp) {
    return 'Laut $erp gezahlter Betrag';
  }

  @override
  String get exceptionDetailErpPaymentPaidOn => 'Bezahlt am';

  @override
  String get exceptionDetailErpPaymentReference => 'Referenz';

  @override
  String erpRefusalUnknown(String erp) {
    return 'Dies wurde in $erp aus einem Grund abgelehnt, den diese App-Version nicht beschreiben kann. Aktualisieren Sie die App oder prüfen Sie den Vorgang in $erp.';
  }

  @override
  String get exceptionDetailErpPaymentNotStated => 'Nicht angegeben';

  @override
  String get exceptionDetailErpPaymentRecordOnWeb =>
      'Erfassen Sie diese Zahlung unter „Ausnahmen“ in der Web-App: Damit wird die Ausnahme gelöst und die Rechnung als bezahlt markiert.';

  @override
  String get exceptionDetailYourErp => 'Ihrem Buchhaltungssystem';

  @override
  String get exceptionDetailSectionInvoice => 'Rechnung';

  @override
  String get exceptionDetailNoLinkedInvoice => 'Keine verknüpfte Rechnung';

  @override
  String get exceptionDetailFieldNumber => 'Nummer';

  @override
  String get exceptionDetailFieldVendor => 'Lieferant';

  @override
  String get exceptionDetailFieldAmount => 'Betrag';

  @override
  String get exceptionDetailFieldSeverity => 'Schweregrad';

  @override
  String get exceptionDetailSectionSla => 'SLA';

  @override
  String get exceptionDetailFieldCreated => 'Erstellt';

  @override
  String get exceptionDetailFieldDue => 'Fällig';

  @override
  String get exceptionDetailNoSla => 'Kein SLA festgelegt';

  @override
  String get exceptionDetailFieldStatus => 'Status';

  @override
  String get exceptionDetailOnTrack => 'Im Plan';

  @override
  String get exceptionDetailResolvedIn => 'Gelöst in';

  @override
  String exceptionDetailResolvedInHours(String hours) {
    return '$hours Std.';
  }

  @override
  String get exceptionDetailSectionAssignee => 'Zuständig';

  @override
  String get exceptionDetailUnassigned => 'Nicht zugewiesen';

  @override
  String get exceptionDetailAssign => 'Zuweisen';

  @override
  String get exceptionDetailReassign => 'Neu zuweisen';

  @override
  String get exceptionDetailSectionResolution => 'Lösung';

  @override
  String get exceptionDetailResolutionNote => 'Notiz';

  @override
  String get exceptionDetailResolutionBy => 'Von';

  @override
  String get exceptionDetailResolutionAt => 'Am';

  @override
  String get exceptionDetailActionResolved => 'Ausnahme gelöst';

  @override
  String get exceptionDetailActionEscalated => 'Ausnahme eskaliert';

  @override
  String get exceptionDetailActionDismissed => 'Ausnahme verworfen';

  @override
  String get exceptionDetailActionResolveFailed =>
      'Ausnahme konnte nicht gelöst werden';

  @override
  String get exceptionDetailActionEscalateFailed =>
      'Ausnahme konnte nicht eskaliert werden';

  @override
  String get exceptionDetailActionDismissFailed =>
      'Ausnahme konnte nicht verworfen werden';

  @override
  String get exceptionDetailAssignTo => 'Zuweisen an';

  @override
  String get exceptionDetailUnassign => 'Zuweisung aufheben';

  @override
  String exceptionDetailLoadUsersFailed(String error) {
    return 'Benutzer konnten nicht geladen werden: $error';
  }

  @override
  String get exceptionDetailAssigneeUpdateFailed =>
      'Zuständigkeit konnte nicht aktualisiert werden';

  @override
  String get exceptionDetailUnassigned2 => 'Zuweisung der Ausnahme aufgehoben';

  @override
  String exceptionDetailAssignedTo(String name) {
    return 'Zugewiesen an $name';
  }

  @override
  String get settingsHelp => 'Hilfe';

  @override
  String get settingsHelpHint =>
      'Anleitungen für Ihren Arbeitsbereich, im Browser geöffnet';

  @override
  String get settingsHelpUnavailable =>
      'Das Hilfecenter konnte nicht geöffnet werden. Melden Sie sich im Web bei Ihrem Arbeitsbereich an und öffnen Sie dort die Hilfe.';

  @override
  String get inspectionsTitle => 'Qualitätsprüfungen';

  @override
  String get inspectionsRecord => 'Prüfung erfassen';

  @override
  String get inspectionsEmpty => 'Keine Qualitätsprüfungen erfasst.';

  @override
  String get inspectionsEmptyFiltered => 'Keine Prüfungen mit diesem Ergebnis.';

  @override
  String inspectionsLoadErrorPrefix(String error) {
    return 'Prüfungen konnten nicht geladen werden: $error';
  }

  @override
  String get inspectionsResultPass => 'Bestanden';

  @override
  String get inspectionsResultFail => 'Nicht bestanden';

  @override
  String get inspectionsResultPartial => 'Teilannahme';

  @override
  String get inspectionsResultUnknown => 'Unbekanntes Ergebnis';

  @override
  String inspectionsResultAnnounce(String result) {
    return 'Ergebnis: $result';
  }

  @override
  String get inspectionsNotLinked => 'Nicht verknüpft';

  @override
  String get inspectionsNotLinkedHint =>
      'Diese Prüfung ist weder einem Wareneingang noch einer Bestellung zugeordnet, der Bestellabgleich liest sie daher nie.';

  @override
  String get inspectionsReceiptUnnamed => 'Wareneingang ohne Nummer';

  @override
  String get inspectionsHintPass =>
      'Ware angenommen — der Abgleich bleibt unverändert.';

  @override
  String get inspectionsHintFail =>
      'Ware abgelehnt — die Rechnung fällt auf „Abweichung“ und eine Qualitätssperre blockiert die Zahlung.';

  @override
  String get inspectionsHintPartial =>
      'Ware teilweise angenommen — der Abgleich fällt auf „teilweise“ und die angenommene Menge wird markiert.';

  @override
  String get inspectionsHintUnknown =>
      'Dieses Ergebnis liegt außerhalb von Bestanden / Nicht bestanden / Teilannahme; seine Auswirkung auf den Abgleich lässt sich nicht angeben.';

  @override
  String inspectionsRecorded(String number) {
    return 'Prüfung $number erfasst';
  }

  @override
  String inspectionsRecordFailed(String error) {
    return 'Prüfung konnte nicht erfasst werden: $error';
  }

  @override
  String inspectionsReceiptsLoadFailed(String error) {
    return 'Wareneingänge konnten nicht geladen werden: $error';
  }

  @override
  String get inspectionRecordTitle => 'Qualitätsprüfung erfassen';

  @override
  String get inspectionRecordClose => 'Prüfformular schließen';

  @override
  String get inspectionRecordReceipt => 'Wareneingang';

  @override
  String get inspectionRecordReceiptHint =>
      'Der Bestellabgleich liest eine Prüfung nur über ihren Wareneingang, daher muss eine Prüfung die Lieferung benennen, die sie abdeckt.';

  @override
  String inspectionRecordReceiptsBounded(int shown, int total) {
    return 'Es werden die $shown neuesten von $total Wareneingängen angezeigt. Erfassen Sie die Prüfung in der Web-App, wenn die gesuchte Lieferung nicht aufgeführt ist.';
  }

  @override
  String get inspectionRecordNoReceipts =>
      'Noch keine Wareneingänge — eine Prüfung bezieht sich auf eine Lieferung, es gibt also nichts zu erfassen.';

  @override
  String get inspectionRecordNumber => 'Prüfnr.';

  @override
  String get inspectionRecordNumberRequired => 'Prüfnummer eingeben';

  @override
  String get inspectionRecordResult => 'Ergebnis';

  @override
  String get inspectionRecordAcceptedQuantity => 'Angenommene Menge';

  @override
  String get inspectionRecordRejectedQuantity => 'Abgelehnte Menge';

  @override
  String get inspectionRecordAcceptedRequired =>
      'Bei einer Teilannahme erforderlich';

  @override
  String get inspectionRecordInvalidQuantity =>
      'Maximal 8 Ziffern und 4 Dezimalstellen';

  @override
  String get inspectionRecordInspectedDate => 'Prüfdatum';

  @override
  String get inspectionRecordDateNotSet => 'Nicht festgelegt';

  @override
  String get inspectionRecordClearDate => 'Prüfdatum löschen';

  @override
  String get inspectionRecordInspector => 'Prüfer';

  @override
  String get inspectionRecordNotes => 'Abweichungsnotizen';

  @override
  String get inspectionRecordNotesHint =>
      'Werden bei einer nicht bestandenen Prüfung wörtlich in den Abgleichshinweis der Rechnung übernommen und von der Person gelesen, die die Qualitätssperre bearbeitet.';

  @override
  String get inspectionRecordSubmit => 'Prüfung erfassen';

  @override
  String get inspectionDetailTitle => 'Prüfung';

  @override
  String get inspectionDetailNotFound => 'Prüfung nicht gefunden';

  @override
  String inspectionDetailErrorPrefix(String error) {
    return 'Prüfung konnte nicht geladen werden: $error';
  }

  @override
  String get inspectionDetailFieldReceipt => 'Wareneingang';

  @override
  String get inspectionDetailFieldInspectedDate => 'Geprüft';

  @override
  String get inspectionDetailFieldInspector => 'Prüfer';

  @override
  String get inspectionDetailFieldAccepted => 'Angenommene Menge';

  @override
  String get inspectionDetailFieldRejected => 'Abgelehnte Menge';

  @override
  String get inspectionDetailFieldStatus => 'Status';

  @override
  String get inspectionDetailFieldCreated => 'Erstellt';

  @override
  String get inspectionDetailSectionNotes => 'Abweichungsnotizen';

  @override
  String get adaptiveTitle => 'Adaptive Workflows';

  @override
  String get adaptiveTabSuggestions => 'Vorschläge';

  @override
  String get adaptiveTabPatterns => 'Freigabemuster';

  @override
  String get adaptiveTabAnomalies => 'Auffälligkeiten';

  @override
  String get adaptiveAdvisoryNote =>
      'Alles hier ist eine Empfehlung. Auf diesem Bildschirm wurde kein Workflow geändert — eine Empfehlung wird erst wirksam, wenn jemand mit der passenden Rolle sie in der Web-App anwendet, über denselben protokollierten Weg wie eine manuelle Änderung.';

  @override
  String get adaptiveSuggestionsEmpty =>
      'Keine Vorschläge — noch zu wenig konsistente Freigabehistorie.';

  @override
  String get adaptiveSuggestionsError =>
      'Die Vorschläge konnten nicht geladen werden.';

  @override
  String get adaptiveSuggestionsShowOpen => 'Offen';

  @override
  String get adaptiveSuggestionsShowAll => 'Alle';

  @override
  String adaptiveSuggestionsConfidence(String pct) {
    return 'Konfidenz $pct %';
  }

  @override
  String get adaptiveSuggestionsDismiss => 'Verwerfen';

  @override
  String get adaptiveSuggestionsDismissTitle => 'Diesen Vorschlag verwerfen?';

  @override
  String get adaptiveSuggestionsDismissBody =>
      'Er bleibt auch nach einer Neuberechnung verworfen, und es ändert sich ohnehin kein Workflow.';

  @override
  String get adaptiveSuggestionsDismissed => 'Vorschlag verworfen.';

  @override
  String adaptiveSuggestionsDismissFailed(String error) {
    return 'Der Vorschlag konnte nicht verworfen werden: $error';
  }

  @override
  String get adaptiveSuggestionStatusOpen => 'Offen';

  @override
  String get adaptiveSuggestionStatusDismissed => 'Verworfen';

  @override
  String get adaptiveSuggestionStatusApplied => 'Angewendet';

  @override
  String get adaptiveSuggestionStatusStale => 'Veraltet';

  @override
  String get adaptiveSuggestionStatusUnknown => 'Unbekannter Status';

  @override
  String adaptiveSuggestionStatusAnnounce(String status) {
    return 'Status: $status';
  }

  @override
  String get adaptivePatternsError =>
      'Die Freigabemuster konnten nicht geladen werden.';

  @override
  String get adaptivePatternsEmptyApprovers =>
      'In diesem Zeitraum noch keine Freigabeentscheidungen.';

  @override
  String get adaptivePatternsEmptyVendors =>
      'In diesem Zeitraum noch keine Lieferantenhistorie.';

  @override
  String get adaptivePatternsSectionApprovers => 'Nach Freigebendem';

  @override
  String get adaptivePatternsSectionVendors => 'Nach Lieferant';

  @override
  String adaptivePatternsLookback(int days) {
    return 'Deterministische Statistiken über die Freigabehistorie dieses Arbeitsbereichs der letzten $days Tage — kein Modell, bei jedem Aufruf neu berechnet.';
  }

  @override
  String get adaptivePatternsCurrencyNote =>
      'Beträge sind in der Berichtswährung Ihrer Organisation angegeben.';

  @override
  String get adaptivePatternsUnknownApprover => 'Unbekannte freigebende Person';

  @override
  String adaptivePatternsApproverSummary(int approved, int rejected) {
    return '$approved freigegeben · $rejected abgelehnt';
  }

  @override
  String adaptivePatternsApproverTiming(String rate, String days) {
    return '$rate % Freigabequote · Median $days Tage';
  }

  @override
  String adaptivePatternsVendorConsistency(String pct) {
    return '$pct % ohne Korrektur freigegeben';
  }

  @override
  String adaptivePatternsVendorMoney(String median, String avg) {
    return 'Median $median · Durchschnitt $avg';
  }

  @override
  String adaptivePatternsUnconverted(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other:
          '$count Genehmigungen konnten nicht in der Berichtswährung ausgedrückt werden und sind von den Beträgen oben ausgeschlossen — die Stichprobe zählt sie weiterhin',
      one:
          '$count Genehmigung konnte nicht in der Berichtswährung ausgedrückt werden und ist von den Beträgen oben ausgeschlossen — die Stichprobe zählt sie weiterhin',
    );
    return '$_temp0';
  }

  @override
  String get adaptiveAnomaliesIntro =>
      'Rechnungen in Prüfung, die außerhalb des etablierten Musters ihres Lieferanten liegen — beim Betrag, bei der freigebenden Person oder bei der Wartezeit. Nur lesend: eine Markierung hier löst nichts aus und blockiert nichts.';

  @override
  String get adaptiveAnomaliesEmpty =>
      'Nichts in Prüfung liegt außerhalb des üblichen Musters seines Lieferanten.';

  @override
  String get adaptiveAnomaliesError =>
      'Der Auffälligkeitsscan konnte nicht geladen werden.';

  @override
  String adaptiveAnomaliesScanned(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count Rechnungen in Prüfung untersucht.',
      one: '$count Rechnung in Prüfung untersucht.',
    );
    return '$_temp0';
  }

  @override
  String get adaptiveAnomaliesInsufficient =>
      'Für diesen Lieferanten liegt noch zu wenig Historie vor.';

  @override
  String get invoiceWarningMissingVendorName => 'Lieferantenname fehlt';

  @override
  String get invoiceWarningMissingInvoiceNumber => 'Rechnungsnummer fehlt';

  @override
  String get invoiceWarningMissingAmount => 'Betrag fehlt oder ist null';

  @override
  String get invoiceWarningDuplicateInvoiceNumber =>
      'Doppelte Rechnungsnummer für diesen Lieferanten';

  @override
  String invoiceWarningDuplicateDocument(String invoiceNumber) {
    return 'Diese Datei wurde bereits als Rechnung $invoiceNumber hochgeladen';
  }

  @override
  String get invoiceWarningDuplicateDocumentUnnumbered =>
      'Diese Datei wurde bereits als eine andere Rechnung hochgeladen';

  @override
  String get invoiceWarningPossibleDuplicateInvoiceNumber =>
      'Mögliches Duplikat: Eine andere Rechnung dieses Lieferanten hat eine fast identische Nummer';

  @override
  String get invoiceWarningPossibleDuplicateSameAmountAndDate =>
      'Mögliches Duplikat: Eine andere Rechnung dieses Lieferanten hat denselben Betrag und dasselbe Datum';

  @override
  String invoiceWarningDuplicateSimilar(
    String similarity,
    String invoiceNumber,
    String vendorName,
    int crossEntityCount,
  ) {
    String _temp0 = intl.Intl.pluralLogic(
      crossEntityCount,
      locale: localeName,
      other:
          ' (zusätzlich $crossEntityCount nahezu identische Rechnungen in einer anderen Einheit)',
      one:
          ' (zusätzlich $crossEntityCount nahezu identische Rechnung in einer anderen Einheit)',
      zero: '',
    );
    return 'Möglicher Doppeleintrag: $similarity Übereinstimmung mit $invoiceNumber von $vendorName$_temp0';
  }

  @override
  String invoiceWarningDuplicateSimilarUnnamedVendor(
    String similarity,
    String invoiceNumber,
    int crossEntityCount,
  ) {
    String _temp0 = intl.Intl.pluralLogic(
      crossEntityCount,
      locale: localeName,
      other:
          ' (zusätzlich $crossEntityCount nahezu identische Rechnungen in einer anderen Einheit)',
      one:
          ' (zusätzlich $crossEntityCount nahezu identische Rechnung in einer anderen Einheit)',
      zero: '',
    );
    return 'Möglicher Doppeleintrag: $similarity Übereinstimmung mit $invoiceNumber$_temp0';
  }

  @override
  String invoiceWarningDuplicateSimilarUnnumbered(
    String similarity,
    String vendorName,
    int crossEntityCount,
  ) {
    String _temp0 = intl.Intl.pluralLogic(
      crossEntityCount,
      locale: localeName,
      other:
          ' (zusätzlich $crossEntityCount nahezu identische Rechnungen in einer anderen Einheit)',
      one:
          ' (zusätzlich $crossEntityCount nahezu identische Rechnung in einer anderen Einheit)',
      zero: '',
    );
    return 'Möglicher Doppeleintrag: $similarity Übereinstimmung mit einer anderen Rechnung von $vendorName$_temp0';
  }

  @override
  String invoiceWarningDuplicateSimilarUnnumberedUnnamedVendor(
    String similarity,
    int crossEntityCount,
  ) {
    String _temp0 = intl.Intl.pluralLogic(
      crossEntityCount,
      locale: localeName,
      other:
          ' (zusätzlich $crossEntityCount nahezu identische Rechnungen in einer anderen Einheit)',
      one:
          ' (zusätzlich $crossEntityCount nahezu identische Rechnung in einer anderen Einheit)',
      zero: '',
    );
    return 'Möglicher Doppeleintrag: $similarity Übereinstimmung mit einer anderen Rechnung$_temp0';
  }

  @override
  String invoiceWarningDuplicateSimilarCrossEntity(String similarity) {
    return 'Möglicher Doppeleintrag: $similarity Übereinstimmung mit einer nahezu identischen Rechnung in einer anderen Einheit';
  }

  @override
  String invoiceWarningRoundAmount(String amount) {
    return 'Runder Betrag: $amount';
  }

  @override
  String get invoiceWarningFutureInvoiceDate =>
      'Das Rechnungsdatum liegt in der Zukunft';

  @override
  String invoiceWarningRushPayment(int days) {
    String _temp0 = intl.Intl.pluralLogic(
      days,
      locale: localeName,
      other: '$days Tagen',
      one: '$days Tag',
    );
    return 'Eilzahlung: fällig innerhalb von $_temp0 nach dem Rechnungsdatum';
  }

  @override
  String get invoiceWarningPastDue => 'Die Rechnung ist überfällig';

  @override
  String invoiceWarningAiAllowanceReached(int included) {
    String _temp0 = intl.Intl.pluralLogic(
      included,
      locale: localeName,
      other: '$included KI-gelesenen Rechnungen',
      one: '$included KI-gelesenen Rechnung',
    );
    return 'KI-Erfassung pausiert: Das Monatskontingent von $_temp0 ist aufgebraucht. Erfassen Sie die Angaben manuell oder wechseln Sie unter Einstellungen → Abonnement in einen höheren Tarif.';
  }

  @override
  String get invoiceWarningAiSpendCapReached =>
      'KI-Erfassung pausiert: Das KI-Ausgabenlimit für diesen Monat ist erreicht. Erfassen Sie die Angaben manuell oder erhöhen Sie das Limit unter Einstellungen → Abonnement.';

  @override
  String get invoiceWarningUnverifiedVendor =>
      'Der Lieferant ist nicht verifiziert';

  @override
  String invoiceWarningPersonalEmailDomain(String domain) {
    return 'Die E-Mail-Adresse des Lieferanten nutzt eine private Domain: $domain';
  }

  @override
  String invoiceWarningNewVendorLargeAmount(int days, String amount) {
    String _temp0 = intl.Intl.pluralLogic(
      days,
      locale: localeName,
      other: '$days Tagen',
      one: '$days Tag',
    );
    return 'Neuer Lieferant (vor $_temp0 angelegt) stellt eine hohe Rechnung über $amount';
  }

  @override
  String get invoiceWarningRemitToChanged =>
      'Die Zahlungsadresse hat sich seit der letzten genehmigten Rechnung dieses Lieferanten geändert';

  @override
  String invoiceWarningAmountAboveVendorMean(
    String amount,
    String sigma,
    String mean,
  ) {
    return 'Der Betrag $amount liegt $sigmaσ über dem historischen Mittelwert dieses Lieferanten ($mean)';
  }

  @override
  String get invoiceWarningAnomalyCheckUnfinished =>
      'Die automatische Anomalieprüfung konnte nicht abgeschlossen werden. Vergleichen Sie diese Rechnung mit früheren Rechnungen des Lieferanten';

  @override
  String invoiceWarningLlmAnomaly(String reason) {
    return 'Von der KI gemeldete Anomalie: $reason';
  }

  @override
  String invoiceWarningLineTotalMismatch(
    String lineItemsTotal,
    String headerAmount,
  ) {
    return 'Die Positionssumme beträgt $lineItemsTotal, der Rechnungsbetrag jedoch $headerAmount';
  }

  @override
  String invoiceWarningPriceVarianceOver(
    String deltaPct,
    String item,
    String unitPrice,
    String baselineUnitPrice,
  ) {
    return 'Einzelpreis $deltaPct über der Referenz dieses Lieferanten für $item ($unitPrice statt $baselineUnitPrice)';
  }

  @override
  String invoiceWarningPriceVarianceUnder(
    String deltaPct,
    String item,
    String unitPrice,
    String baselineUnitPrice,
  ) {
    return 'Einzelpreis $deltaPct unter der Referenz dieses Lieferanten für $item ($unitPrice statt $baselineUnitPrice)';
  }

  @override
  String invoiceWarningNewChargeLine(String item) {
    return 'Neue Position dieses Lieferanten: $item entspricht keiner Position auf seinen früheren genehmigten Rechnungen';
  }

  @override
  String invoiceWarningFeeIncrease(
    String item,
    String deltaPct,
    String amount,
    String previousAmount,
  ) {
    return 'Gebühr $item um $deltaPct auf $amount gestiegen (zuvor $previousAmount auf der letzten genehmigten Rechnung dieses Lieferanten)';
  }

  @override
  String invoiceWarningPoNotFound(String poNumber) {
    return 'Bestellung $poNumber nicht gefunden';
  }

  @override
  String invoiceWarningPoAmountVariance(
    String variancePct,
    String poNumber,
    String invoiceAmount,
    String poTotal,
  ) {
    return 'Betragsabweichung $variancePct gegenüber Bestellung $poNumber (Rechnung $invoiceAmount, Bestellung $poTotal)';
  }

  @override
  String invoiceWarningPoBilledBeyondTotal(
    String billedAmount,
    String poNumber,
    String poTotal,
  ) {
    return 'Andere Rechnungen stellen bereits $billedAmount gegen Bestellung $poNumber mit einer Gesamtsumme von $poTotal in Rechnung — diese Rechnung überschreitet diese Summe';
  }

  @override
  String invoiceWarningPoBilledBeyondReceipt(
    String totalBilled,
    String poNumber,
    String receivedValue,
  ) {
    return 'Rechnungen zu Bestellung $poNumber belaufen sich einschließlich dieser auf $totalBilled; eingegangen sind Waren im Wert von $receivedValue';
  }

  @override
  String invoiceWarningPoAmountVariancePoCurrencyUnknown(
    String variancePct,
    String poNumber,
    String invoiceAmount,
    String poTotal,
  ) {
    return 'Betragsabweichung $variancePct gegenüber Bestellung $poNumber, für die keine Währung erfasst ist (Rechnung $invoiceAmount, Bestellung $poTotal)';
  }

  @override
  String invoiceWarningPoCurrencyMismatch(
    String invoiceCurrency,
    String poNumber,
    String poCurrency,
  ) {
    return 'Die Rechnung lautet auf $invoiceCurrency, Bestellung $poNumber jedoch auf $poCurrency — die Beträge wurden nicht verglichen';
  }

  @override
  String invoiceWarningPoCurrencyMismatchInvoiceCurrencyUnknown(
    String poNumber,
    String poCurrencies,
  ) {
    return 'Die Rechnung enthält keine gültige Währung, und die Bestellungen hinter $poNumber lauten auf unterschiedliche Währungen ($poCurrencies) — die Beträge wurden nicht verglichen';
  }

  @override
  String invoiceWarningPoCancelled(String poNumber) {
    return 'Bestellung $poNumber ist storniert — die Rechnung wurde nicht mit ihr abgeglichen';
  }

  @override
  String invoiceWarningPoNotIssued(String poNumber) {
    return 'Bestellung $poNumber ist im Buchhaltungssystem noch nicht freigegeben — die Rechnung wurde nicht mit ihr abgeglichen';
  }

  @override
  String invoiceWarningPoTotalUnverifiable(String poNumber) {
    return 'Die Summe der Bestellung $poNumber konnte bei der letzten Synchronisierung nicht vom Buchhaltungssystem bestätigt werden — die Beträge wurden nicht verglichen';
  }

  @override
  String invoiceWarningPoPartialReceipt(String matchType, String poNumber) {
    return 'Teilweiser 3-Wege-Abgleich — $matchType-Abgleich gegen Bestellung $poNumber, es wurde jedoch nur ein Teil der bestellten Menge geliefert';
  }

  @override
  String invoiceWarningPoOverReceipt(
    String receivedQuantity,
    String orderedQuantity,
    String excessQuantity,
    String poNumber,
  ) {
    return 'Überlieferung: $receivedQuantity geliefert gegenüber $orderedQuantity bestellt (+$excessQuantity) bei Bestellung $poNumber';
  }

  @override
  String invoiceWarningPoOverReceiptUnquantified(String poNumber) {
    return 'Es wurden mehr Waren geliefert als bei Bestellung $poNumber bestellt';
  }

  @override
  String invoiceWarningQualityInspectionFailed(String poNumber) {
    return 'Qualitätsprüfung für Bestellung $poNumber nicht bestanden';
  }

  @override
  String invoiceWarningQualityInspectionFailedNotes(
    String poNumber,
    String notes,
  ) {
    return 'Qualitätsprüfung für Bestellung $poNumber nicht bestanden: $notes';
  }

  @override
  String invoiceWarningQualityInspectionMissing(String poNumber) {
    return 'Qualitätsprüfung für Bestellung $poNumber erforderlich, aber nicht vorhanden';
  }

  @override
  String invoiceWarningQualityPartialAcceptance(
    String acceptedQuantity,
    String poNumber,
  ) {
    return 'Teilannahme: $acceptedQuantity der bestellten Menge bei Bestellung $poNumber angenommen';
  }

  @override
  String invoiceWarningQualityPartialAcceptanceUnquantified(String poNumber) {
    return 'Teilweise Qualitätsannahme bei der Prüfung für Bestellung $poNumber';
  }

  @override
  String invoiceWarningRecurringVarianceOver(
    String amount,
    String deltaPct,
    String templateName,
    String expectedAmount,
  ) {
    return 'Der Betrag $amount liegt $deltaPct über dem erwarteten Betrag $expectedAmount der Serienvorlage „$templateName“';
  }

  @override
  String invoiceWarningRecurringVarianceUnder(
    String amount,
    String deltaPct,
    String templateName,
    String expectedAmount,
  ) {
    return 'Der Betrag $amount liegt $deltaPct unter dem erwarteten Betrag $expectedAmount der Serienvorlage „$templateName“';
  }

  @override
  String invoiceWarningContractExpired(
    String invoiceDate,
    String contractNumber,
    String endDate,
  ) {
    return 'Die Rechnung vom $invoiceDate liegt nach dem Ablauf des Vertrags $contractNumber ($endDate)';
  }

  @override
  String invoiceWarningContractNotStarted(
    String invoiceDate,
    String contractNumber,
    String startDate,
  ) {
    return 'Die Rechnung vom $invoiceDate liegt vor dem Beginn des Vertrags $contractNumber ($startDate)';
  }

  @override
  String invoiceWarningContractTerminated(String contractNumber) {
    return 'Ausgabe für den beendeten Vertrag $contractNumber erfasst';
  }

  @override
  String invoiceWarningContractCancelled(String contractNumber) {
    return 'Ausgabe für den stornierten Vertrag $contractNumber erfasst';
  }

  @override
  String invoiceWarningContractVendorMismatch(String contractNumber) {
    return 'Der Lieferant der Rechnung stimmt nicht mit dem Lieferanten des Vertrags $contractNumber überein';
  }

  @override
  String invoiceWarningContractSpendLimitExceeded(
    String cumulativeSpend,
    String contractNumber,
    String spendLimit,
  ) {
    return 'Die kumulierte Ausgabe $cumulativeSpend übersteigt das Limit $spendLimit des Vertrags $contractNumber';
  }

  @override
  String invoiceWarningContractSpendLimitExceededNotToExceed(
    String cumulativeSpend,
    String contractNumber,
    String spendLimit,
  ) {
    return 'Die kumulierte Ausgabe $cumulativeSpend übersteigt das Limit $spendLimit des Vertrags $contractNumber (nicht überschreitbar)';
  }

  @override
  String invoiceWarningContractCurrencyMismatch(
    String invoiceCurrency,
    String contractNumber,
    String contractCurrency,
  ) {
    return 'Die Rechnung lautet auf $invoiceCurrency, Vertrag $contractNumber jedoch auf $contractCurrency — sein Ausgabenlimit wurde nicht geprüft';
  }

  @override
  String invoiceWarningContractCurrencyMismatchInvoiceCurrencyUnknown(
    String contractNumber,
    String contractCurrency,
  ) {
    return 'Die Rechnung enthält keine gültige Währung, daher wurde das Ausgabenlimit von Vertrag $contractNumber in $contractCurrency nicht geprüft';
  }

  @override
  String invoiceWarningContractGlNotAllowed(
    String glAccount,
    String contractNumber,
  ) {
    return 'Das Sachkonto $glAccount liegt außerhalb der im Vertrag $contractNumber zugelassenen Konten';
  }

  @override
  String invoiceWarningLateFeeOnTimePayment(
    String item,
    String amount,
    String previousInvoiceNumber,
    String paidOn,
    String dueDate,
  ) {
    return '$item ($amount) sieht nach einer Mahn- oder Verzugsgebühr aus, aber die vorherige Rechnung $previousInvoiceNumber dieses Lieferanten wurde am $paidOn bezahlt (fällig am $dueDate)';
  }

  @override
  String invoiceWarningChargeNotInContract(
    String item,
    String amount,
    String contractNumber,
  ) {
    return '$item ($amount) entspricht keiner Position und keiner zulässigen Gebühr des Vertrags $contractNumber';
  }

  @override
  String invoiceWarningSelfCorrectionTotalReconciliation(
    String subtotal,
    String tax,
    String shipping,
    String discount,
    String expected,
    String amount,
  ) {
    return 'Die Beträge stimmen nicht: Zwischensumme ($subtotal) + Steuer ($tax) + Versand ($shipping) − Rabatt ($discount) = $expected, die Gesamtsumme lautet jedoch $amount.';
  }

  @override
  String invoiceWarningSelfCorrectionDateOrdering(
    String dueDate,
    String invoiceDate,
  ) {
    return 'Das Fälligkeitsdatum ($dueDate) liegt vor dem Rechnungsdatum ($invoiceDate).';
  }

  @override
  String invoiceWarningItemisedShippingDropped(
    String shipping,
    String lineNumber,
  ) {
    return 'Versand von $shipping ist bereits Position $lineNumber dieser Rechnung und wurde daher nicht noch einmal als Versand im Rechnungskopf gezählt. Prüfen Sie die Summe anhand des Dokuments.';
  }

  @override
  String invoiceWarningSelfCorrectionLineItemsSum(
    String lineItemsTotal,
    String amount,
  ) {
    return 'Die Positionssumme ($lineItemsTotal) stimmt nicht mit dem Rechnungsbetrag ($amount) überein.';
  }

  @override
  String invoiceWarningSelfCorrectionCurrencyConflict(
    String printedCurrency,
    String fieldCurrency,
  ) {
    return 'Die Beträge sind in $printedCurrency angegeben, die Rechnungswährung lautet jedoch $fieldCurrency. Die Beträge wurden leer gelassen – bitte aus dem Dokument übernehmen.';
  }

  @override
  String invoiceWarningSelfCorrectionCurrencyMixed(String printedCurrencies) {
    return 'Die Beträge sind in mehr als einer Währung angegeben ($printedCurrencies). Die Beträge wurden leer gelassen – bitte aus dem Dokument übernehmen.';
  }

  @override
  String invoiceWarningSelfCorrectionLineItemMath(
    String lineNumber,
    String quantity,
    String unitPrice,
    String expected,
    String total,
  ) {
    return 'Position $lineNumber: $quantity × $unitPrice = $expected, die Summe lautet jedoch $total.';
  }

  @override
  String invoiceWarningGlCodesNotInChart(String codes) {
    return 'Sachkonten nicht im aktiven Kontenplan, nicht kontiert: $codes';
  }

  @override
  String invoiceWarningGlCodeStalePrior(String code) {
    return 'Das zwischengespeicherte Sachkonto „$code“ des Lieferanten ist nicht mehr im aktiven Kontenplan.';
  }

  @override
  String invoicePoMatchIssuePoNotFound(String poNumber) {
    return 'Bestellung $poNumber nicht gefunden';
  }

  @override
  String invoicePoMatchIssueCurrencyMismatch(
    String invoiceCurrency,
    String poCurrency,
  ) {
    return 'Währungsabweichung: Rechnung in $invoiceCurrency, Bestellung in $poCurrency — Beträge nicht verglichen';
  }

  @override
  String invoicePoMatchIssueCurrencyMismatchInvoiceCurrencyUnknown(
    String poCurrencies,
  ) {
    return 'Währungsabweichung: Rechnung ohne gültige Währung, Bestellungen in $poCurrencies — Beträge nicht verglichen';
  }

  @override
  String get invoicePoMatchIssuePoCancelled =>
      'Bestellung storniert — Beträge nicht verglichen';

  @override
  String get invoicePoMatchIssuePoNotIssued =>
      'Bestellung im Buchhaltungssystem noch nicht freigegeben — Beträge nicht verglichen';

  @override
  String get invoicePoMatchIssuePoTotalUnverifiable =>
      'Bestellsumme bei der letzten Synchronisierung nicht vom Buchhaltungssystem bestätigt — Beträge nicht verglichen';

  @override
  String invoicePoMatchIssueAmountMismatch(
    String invoiceAmount,
    String poTotal,
    String variancePct,
  ) {
    return 'Betragsabweichung: Rechnung $invoiceAmount, Bestellung $poTotal ($variancePct)';
  }

  @override
  String invoicePoMatchIssueAmountMismatchPoCurrencyUnknown(
    String invoiceAmount,
    String poTotal,
    String variancePct,
  ) {
    return 'Betragsabweichung: Rechnung $invoiceAmount, Bestellung $poTotal ($variancePct)';
  }

  @override
  String invoicePoMatchIssueAmountMismatchCurrencyUnknown(
    String invoiceAmount,
    String poTotal,
    String variancePct,
  ) {
    return 'Betragsabweichung: Rechnung $invoiceAmount, Bestellung $poTotal ($variancePct)';
  }

  @override
  String invoicePoMatchIssuePartialReceipt(String receivedPct) {
    return 'Teillieferung: $receivedPct der bestellten Menge erhalten';
  }

  @override
  String invoicePoMatchIssueOverReceipt(
    String receivedQuantity,
    String orderedQuantity,
    String excessQuantity,
  ) {
    return 'Überlieferung: $receivedQuantity geliefert gegenüber $orderedQuantity bestellt (+$excessQuantity)';
  }

  @override
  String get invoicePoMatchIssueInspectionFailed =>
      'Qualitätsprüfung nicht bestanden';

  @override
  String invoicePoMatchIssueInspectionFailedNotes(String notes) {
    return 'Qualitätsprüfung nicht bestanden: $notes';
  }

  @override
  String invoicePoMatchIssuePartialAcceptance(String acceptedQuantity) {
    return 'Teilannahme: $acceptedQuantity der bestellten Menge angenommen';
  }

  @override
  String get invoicePoMatchIssuePartialAcceptanceUnquantified =>
      'Teilannahme: ein Teil der bestellten Menge angenommen';

  @override
  String get invoicePoMatchIssueInspectionRequiredMissing =>
      'Qualitätsprüfung erforderlich, aber nicht vorhanden';

  @override
  String get exceptionDescriptionMissingDataAfterExtraction =>
      'Pflichtfelder fehlen nach der Extraktion';

  @override
  String exceptionDescriptionPriceVarianceFindings(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count Positionen',
      one: '$count Position',
    );
    return 'Preisabweichung gegenüber der Lieferantenhistorie bei $_temp0';
  }

  @override
  String exceptionDescriptionContractNoncompliantFindings(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count Befunde zur Vertragskonformität',
      one: '$count Befund zur Vertragskonformität',
    );
    return '$_temp0';
  }

  @override
  String exceptionDescriptionBillingDriftFindings(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count Befunde zur Abrechnungsabweichung',
      one: '$count Befund zur Abrechnungsabweichung',
    );
    return '$_temp0';
  }

  @override
  String exceptionDescriptionErpPaidUnrecordedBlockingException(String erp) {
    return '$erp meldet diese Rechnung als bezahlt, aber FeohLedger konnte diese Zahlung nicht erfassen: Eine andere Ausnahme zu dieser Rechnung blockiert die Zahlung. Lösen Sie diese Ausnahme, dann erfasst FeohLedger die Zahlung automatisch.';
  }

  @override
  String get exceptionDescriptionErpPaidUnrecordedBlockingExceptionUnnamed =>
      'Ihr Buchhaltungssystem meldet diese Rechnung als bezahlt, aber FeohLedger konnte diese Zahlung nicht erfassen: Eine andere Ausnahme zu dieser Rechnung blockiert die Zahlung. Lösen Sie diese Ausnahme, dann erfasst FeohLedger die Zahlung automatisch.';

  @override
  String exceptionDescriptionErpPaidUnrecordedInRun(String erp) {
    return '$erp meldet diese Rechnung als bezahlt, aber FeohLedger konnte diese Zahlung nicht erfassen: Die Rechnung ist auch in einem FeohLedger-Zahlungslauf, sodass der Lieferant doppelt bezahlt werden könnte. Nehmen Sie sie aus dem Lauf oder brechen Sie den Lauf ab, und erfassen Sie dann die Zahlung aus dem Buchhaltungssystem über diese Ausnahme.';
  }

  @override
  String get exceptionDescriptionErpPaidUnrecordedInRunUnnamed =>
      'Ihr Buchhaltungssystem meldet diese Rechnung als bezahlt, aber FeohLedger konnte diese Zahlung nicht erfassen: Die Rechnung ist auch in einem FeohLedger-Zahlungslauf, sodass der Lieferant doppelt bezahlt werden könnte. Nehmen Sie sie aus dem Lauf oder brechen Sie den Lauf ab, und erfassen Sie dann die Zahlung aus dem Buchhaltungssystem über diese Ausnahme.';

  @override
  String exceptionDescriptionErpPaidUnrecordedPaymentLive(String erp) {
    return '$erp meldet diese Rechnung als bezahlt, aber FeohLedger konnte diese Zahlung nicht erfassen: FeohLedger hat für diese Rechnung eine eigene Zahlung in Bearbeitung, sodass der Lieferant doppelt bezahlt werden könnte. Stornieren Sie diese Zahlung, wenn die Zahlung aus dem Buchhaltungssystem die tatsächliche ist, und erfassen Sie dann die Zahlung aus dem Buchhaltungssystem über diese Ausnahme.';
  }

  @override
  String get exceptionDescriptionErpPaidUnrecordedPaymentLiveUnnamed =>
      'Ihr Buchhaltungssystem meldet diese Rechnung als bezahlt, aber FeohLedger konnte diese Zahlung nicht erfassen: FeohLedger hat für diese Rechnung eine eigene Zahlung in Bearbeitung, sodass der Lieferant doppelt bezahlt werden könnte. Stornieren Sie diese Zahlung, wenn die Zahlung aus dem Buchhaltungssystem die tatsächliche ist, und erfassen Sie dann die Zahlung aus dem Buchhaltungssystem über diese Ausnahme.';

  @override
  String exceptionDescriptionErpPaidUnrecordedCardLive(String erp) {
    return '$erp meldet diese Rechnung als bezahlt, aber FeohLedger konnte diese Zahlung nicht erfassen: Für diese Rechnung ist noch eine virtuelle Karte aktiv, sodass der Lieferant doppelt bezahlt werden könnte. Sperren Sie die Karte und erfassen Sie dann die Zahlung aus dem Buchhaltungssystem über diese Ausnahme.';
  }

  @override
  String get exceptionDescriptionErpPaidUnrecordedCardLiveUnnamed =>
      'Ihr Buchhaltungssystem meldet diese Rechnung als bezahlt, aber FeohLedger konnte diese Zahlung nicht erfassen: Für diese Rechnung ist noch eine virtuelle Karte aktiv, sodass der Lieferant doppelt bezahlt werden könnte. Sperren Sie die Karte und erfassen Sie dann die Zahlung aus dem Buchhaltungssystem über diese Ausnahme.';

  @override
  String exceptionDescriptionErpPaidUnrecordedCreditConflict(String erp) {
    return '$erp meldet diese Rechnung als bezahlt, aber FeohLedger konnte diese Zahlung nicht erfassen: Eine angewendete Gutschrift passt nicht mehr zu Lieferant oder Währung dieser Rechnung, daher lässt sich der offene Betrag nicht bestimmen. Korrigieren Sie die Gutschrift und erfassen Sie dann die Zahlung aus dem Buchhaltungssystem über diese Ausnahme.';
  }

  @override
  String get exceptionDescriptionErpPaidUnrecordedCreditConflictUnnamed =>
      'Ihr Buchhaltungssystem meldet diese Rechnung als bezahlt, aber FeohLedger konnte diese Zahlung nicht erfassen: Eine angewendete Gutschrift passt nicht mehr zu Lieferant oder Währung dieser Rechnung, daher lässt sich der offene Betrag nicht bestimmen. Korrigieren Sie die Gutschrift und erfassen Sie dann die Zahlung aus dem Buchhaltungssystem über diese Ausnahme.';

  @override
  String exceptionDescriptionErpPaidUnrecordedNothingToPay(String erp) {
    return '$erp meldet diese Rechnung als bezahlt, aber FeohLedger konnte diese Zahlung nicht erfassen: Gutschriften decken bereits die gesamte Rechnung ab, es gibt also keine Zahlung zu erfassen. Prüfen Sie die Rechnung im Buchhaltungssystem und lösen Sie dann diese Ausnahme.';
  }

  @override
  String get exceptionDescriptionErpPaidUnrecordedNothingToPayUnnamed =>
      'Ihr Buchhaltungssystem meldet diese Rechnung als bezahlt, aber FeohLedger konnte diese Zahlung nicht erfassen: Gutschriften decken bereits die gesamte Rechnung ab, es gibt also keine Zahlung zu erfassen. Prüfen Sie die Rechnung im Buchhaltungssystem und lösen Sie dann diese Ausnahme.';

  @override
  String exceptionDescriptionErpPaidUnrecordedNotPayable(String erp) {
    return '$erp meldet diese Rechnung als bezahlt, aber FeohLedger konnte diese Zahlung nicht erfassen: Die Rechnung hat keinen Status, in dem sie als bezahlt markiert werden kann. Prüfen Sie die Rechnung und erfassen Sie dann die Zahlung aus dem Buchhaltungssystem über diese Ausnahme oder lösen Sie sie.';
  }

  @override
  String get exceptionDescriptionErpPaidUnrecordedNotPayableUnnamed =>
      'Ihr Buchhaltungssystem meldet diese Rechnung als bezahlt, aber FeohLedger konnte diese Zahlung nicht erfassen: Die Rechnung hat keinen Status, in dem sie als bezahlt markiert werden kann. Prüfen Sie die Rechnung und erfassen Sie dann die Zahlung aus dem Buchhaltungssystem über diese Ausnahme oder lösen Sie sie.';

  @override
  String exceptionDescriptionErpPaidUnrecordedAmountMismatch(String erp) {
    return '$erp meldet diese Rechnung als bezahlt, aber FeohLedger konnte diese Zahlung nicht erfassen: Der dort als bezahlt ausgewiesene Betrag entspricht nicht dem, was diese Rechnung in FeohLedger nach Gutschriften und einem etwaigen Skonto schuldet. Prüfen Sie die Rechnung im Buchhaltungssystem und in FeohLedger, korrigieren Sie die fehlerhafte und erfassen Sie dann die Zahlung aus dem Buchhaltungssystem über diese Ausnahme oder lösen Sie sie.';
  }

  @override
  String get exceptionDescriptionErpPaidUnrecordedAmountMismatchUnnamed =>
      'Ihr Buchhaltungssystem meldet diese Rechnung als bezahlt, aber FeohLedger konnte diese Zahlung nicht erfassen: Der dort als bezahlt ausgewiesene Betrag entspricht nicht dem, was diese Rechnung in FeohLedger nach Gutschriften und einem etwaigen Skonto schuldet. Prüfen Sie die Rechnung im Buchhaltungssystem und in FeohLedger, korrigieren Sie die fehlerhafte und erfassen Sie dann die Zahlung aus dem Buchhaltungssystem über diese Ausnahme oder lösen Sie sie.';

  @override
  String exceptionDescriptionErpPaidUnrecordedOther(String erp) {
    return '$erp meldet diese Rechnung als bezahlt, aber FeohLedger konnte diese Zahlung nicht erfassen: FeohLedger hat die Erfassung abgelehnt. Prüfen Sie die Rechnung und erfassen Sie dann die Zahlung aus dem Buchhaltungssystem über diese Ausnahme oder lösen Sie sie.';
  }

  @override
  String get exceptionDescriptionErpPaidUnrecordedOtherUnnamed =>
      'Ihr Buchhaltungssystem meldet diese Rechnung als bezahlt, aber FeohLedger konnte diese Zahlung nicht erfassen: FeohLedger hat die Erfassung abgelehnt. Prüfen Sie die Rechnung und erfassen Sie dann die Zahlung aus dem Buchhaltungssystem über diese Ausnahme oder lösen Sie sie.';

  @override
  String exceptionDescriptionErpPaidWithdrawn(String erp) {
    return '$erp hat diese Rechnung als bezahlt gemeldet, zeigt sie aber nicht mehr als bezahlt an. FeohLedger hat diese Zahlung nicht erfasst. Prüfen Sie die Rechnung im Buchhaltungssystem: Ist sie noch offen, lösen Sie diese Ausnahme und bezahlen Sie sie wie gewohnt.';
  }

  @override
  String get exceptionDescriptionErpPaidWithdrawnUnnamed =>
      'Ihr Buchhaltungssystem hat diese Rechnung als bezahlt gemeldet, zeigt sie aber nicht mehr als bezahlt an. FeohLedger hat diese Zahlung nicht erfasst. Prüfen Sie die Rechnung im Buchhaltungssystem: Ist sie noch offen, lösen Sie diese Ausnahme und bezahlen Sie sie wie gewohnt.';

  @override
  String exceptionDescriptionErpPaidRetryFailed(String erp) {
    return '$erp meldet diese Rechnung als bezahlt, aber FeohLedger konnte diese Zahlung nicht automatisch erfassen. Prüfen Sie die Angaben und erfassen Sie dann die Zahlung aus dem Buchhaltungssystem über diese Ausnahme.';
  }

  @override
  String get exceptionDescriptionErpPaidRetryFailedUnnamed =>
      'Ihr Buchhaltungssystem meldet diese Rechnung als bezahlt, aber FeohLedger konnte diese Zahlung nicht automatisch erfassen. Prüfen Sie die Angaben und erfassen Sie dann die Zahlung aus dem Buchhaltungssystem über diese Ausnahme.';

  @override
  String exceptionDescriptionErpSettledShort(String erp) {
    return '$erp meldet diese Rechnung als bezahlt, aber die eigene Zahlung von FeohLedger wurde über weniger als den von der Kreditorenbuchhaltung freigegebenen Betrag abgewickelt, daher bleibt die Rechnung im Status „Zahlung geplant“. Öffnen Sie die Zahlung und akzeptieren Sie entweder den abgewickelten Betrag oder stornieren Sie die Zahlung.';
  }

  @override
  String get exceptionDescriptionErpSettledShortUnnamed =>
      'Ihr Buchhaltungssystem meldet diese Rechnung als bezahlt, aber die eigene Zahlung von FeohLedger wurde über weniger als den von der Kreditorenbuchhaltung freigegebenen Betrag abgewickelt, daher bleibt die Rechnung im Status „Zahlung geplant“. Öffnen Sie die Zahlung und akzeptieren Sie entweder den abgewickelten Betrag oder stornieren Sie die Zahlung.';

  @override
  String exceptionDescriptionErpVoidedAfterPost(String erp) {
    return '$erp meldet diese Rechnung als storniert oder annulliert, aber FeohLedger hatte sie bereits zur Zahlung weitergegeben, daher wurde sie hier nicht storniert. Prüfen Sie, ob eine Zahlung an den Lieferanten unterwegs ist, und stoppen oder holen Sie sie zurück, wenn die Rechnung wirklich ungültig ist.';
  }

  @override
  String get exceptionDescriptionErpVoidedAfterPostUnnamed =>
      'Ihr Buchhaltungssystem meldet diese Rechnung als storniert oder annulliert, aber FeohLedger hatte sie bereits zur Zahlung weitergegeben, daher wurde sie hier nicht storniert. Prüfen Sie, ob eine Zahlung an den Lieferanten unterwegs ist, und stoppen oder holen Sie sie zurück, wenn die Rechnung wirklich ungültig ist.';

  @override
  String exceptionDescriptionErpVoidOutcomeUnknown(String erp) {
    return '$erp hat diesen Beleg möglicherweise storniert: FeohLedger hat dort eine Stornierung gestartet, kennt aber ihr Ergebnis nicht. Prüfen Sie den Beleg dort, bevor diese Rechnung bezahlt wird. Ist er storniert, stornieren Sie den Beleg erneut über diese Rechnung, um den Vorgang hier abzuschließen; lösen Sie danach diese Ausnahme.';
  }

  @override
  String get exceptionDescriptionErpVoidOutcomeUnknownUnnamed =>
      'Ihr Buchhaltungssystem hat diesen Beleg möglicherweise storniert: FeohLedger hat dort eine Stornierung gestartet, kennt aber ihr Ergebnis nicht. Prüfen Sie den Beleg dort, bevor diese Rechnung bezahlt wird. Ist er storniert, stornieren Sie den Beleg erneut über diese Rechnung, um den Vorgang hier abzuschließen; lösen Sie danach diese Ausnahme.';

  @override
  String exceptionDescriptionErpVoidOrphanedOutcomeUnknown(String erp) {
    return '$erp hat diesen Beleg möglicherweise storniert: FeohLedger hat dort eine Stornierung gesendet, kennt aber ihr Ergebnis nicht, und diese Rechnung wurde hier weiterbearbeitet, bevor die Stornierung erfasst werden konnte. Prüfen Sie den Beleg dort, bevor diese Rechnung bezahlt wird, und lösen Sie diese Ausnahme, sobald Sie wissen, ob der Beleg noch gilt oder storniert ist.';
  }

  @override
  String get exceptionDescriptionErpVoidOrphanedOutcomeUnknownUnnamed =>
      'Ihr Buchhaltungssystem hat diesen Beleg möglicherweise storniert: FeohLedger hat dort eine Stornierung gesendet, kennt aber ihr Ergebnis nicht, und diese Rechnung wurde hier weiterbearbeitet, bevor die Stornierung erfasst werden konnte. Prüfen Sie den Beleg dort, bevor diese Rechnung bezahlt wird, und lösen Sie diese Ausnahme, sobald Sie wissen, ob der Beleg noch gilt oder storniert ist.';

  @override
  String get exceptionDescriptionErpCreditSettlement =>
      'Laut dem Buchhaltungssystem ist diese Rechnung zumindest teilweise durch eine dort angewendete Lieferantengutschrift beglichen. FeohLedger bezahlt sie erst, wenn jemand bestätigt, was noch offen ist.';

  @override
  String get exceptionDescriptionErpSettledNoPayment =>
      'Laut dem Buchhaltungssystem ist auf dieser Rechnung nichts mehr offen, aber auch keine Zahlung dazu verbucht: Dort wurde eine Gutschrift angewendet oder der Saldo ausgebucht. FeohLedger bezahlt sie erst, wenn jemand bestätigt, was noch offen ist.';

  @override
  String get exceptionDescriptionErpPaidWhileScheduled =>
      'Laut dem Buchhaltungssystem wurde diese Rechnung durch eine Zahlung beglichen, die nicht von FeohLedger stammt, während in FeohLedger eine Zahlung dafür geplant ist. Stoppen oder stornieren Sie eine der beiden, bevor beide beim Lieferanten ankommen.';

  @override
  String get exceptionDescriptionErpPaidWhilePaymentInFlight =>
      'Laut dem Buchhaltungssystem ist diese Rechnung bezahlt, während die Zahlung von FeohLedger dafür noch nicht abgeschlossen ist. Prüfen Sie, ob dieser Eintrag die Zahlung von FeohLedger oder eine zweite Zahlung ist, bevor Sie etwas stornieren.';

  @override
  String get exceptionDescriptionErpPaidTwice =>
      'FeohLedger hat diese Rechnung bezahlt, und laut dem Buchhaltungssystem wurde sie zusätzlich durch eine Zahlung beglichen, die nicht von FeohLedger stammt – der Lieferant wurde möglicherweise doppelt bezahlt. Holen Sie eine der Zahlungen zurück.';

  @override
  String get exceptionDescriptionErpPartlyPaidOutside =>
      'Laut dem Buchhaltungssystem wurde ein Teil dieser Rechnung außerhalb von FeohLedger bezahlt oder gutgeschrieben; eine FeohLedger-Zahlung über den vollen Betrag würde sie überzahlen. Klären Sie vor der Zahlung, was noch offen ist.';

  @override
  String get exceptionDescriptionErpRecordedPaymentWithdrawn =>
      'Das Buchhaltungssystem hat diese Rechnung als bezahlt gemeldet und FeohLedger hat diese Zahlung erfasst, aber das Buchhaltungssystem zeigt sie nicht mehr als bezahlt an (die Zahlung wurde dort gelöscht oder storniert). Bestätigen Sie, ob sie noch offen ist.';

  @override
  String get exceptionDescriptionErpBillDeletedBlocking =>
      'Der Beleg, als der diese Rechnung im Buchhaltungssystem gebucht wurde, wurde dort gelöscht oder storniert; FeohLedger bezahlt sie erst, wenn jemand bestätigt, dass sie noch offen ist.';

  @override
  String get exceptionDescriptionErpBillDeleted =>
      'Der Beleg, als der diese Rechnung im Buchhaltungssystem gebucht wurde, wurde dort gelöscht oder storniert. Bestätigen Sie, dass die Bücher noch übereinstimmen.';

  @override
  String get exceptionDescriptionErpBillUnlinkedNoDocument =>
      'FeohLedger kann den Beleg dieser Rechnung im Buchhaltungssystem nicht prüfen, weil das Buchhaltungssystem beim Buchen nicht angegeben hat, welchen Beleg es angelegt hat, daher bezahlt FeohLedger sie nicht. Prüfen Sie im Buchhaltungssystem, ob sie noch offen ist, und erfassen Sie sie dann als außerhalb von FeohLedger bezahlt oder buchen Sie sie erneut.';

  @override
  String get exceptionDescriptionErpBillUnlinkedNoCompany =>
      'FeohLedger kann den Beleg dieser Rechnung im Buchhaltungssystem nicht prüfen, weil bei der Buchung nicht festgehalten wurde, an welches Buchhaltungssystem-Unternehmen sie ging, daher bezahlt FeohLedger sie nicht. Prüfen Sie im Buchhaltungssystem, ob sie noch offen ist, und erfassen Sie sie dann als außerhalb von FeohLedger bezahlt oder buchen Sie sie erneut.';

  @override
  String get exceptionDescriptionErpBillUnlinkedOtherCompany =>
      'FeohLedger kann den Beleg dieser Rechnung im Buchhaltungssystem nicht prüfen, weil sie an ein anderes Buchhaltungssystem-Unternehmen gebucht wurde als das jetzt verbundene, daher bezahlt FeohLedger sie nicht. Prüfen Sie im Buchhaltungssystem, ob sie noch offen ist, und erfassen Sie sie dann als außerhalb von FeohLedger bezahlt oder buchen Sie sie erneut.';

  @override
  String get exceptionDescriptionErpBillRecordDeleted =>
      'FeohLedger kann den Beleg dieser Rechnung nicht prüfen, weil die Verknüpfung mit den Daten eines getrennten Buchhaltungssystem-Unternehmens gelöscht wurde. Prüfen Sie in diesem Unternehmen, ob der Beleg bereits bezahlt wurde, und lösen Sie dies dann, damit FeohLedger die Rechnung bezahlen kann.';

  @override
  String get exceptionDescriptionErpDispatchStoppedPaid =>
      'FeohLedger war im Begriff, diese Rechnung zu bezahlen, aber laut dem Buchhaltungssystem ist ihr Beleg bereits bezahlt. Die Zahlung wurde gestoppt, bevor Geld bewegt wurde. Bestätigen Sie vor der Zahlung, was noch offen ist; wurde für diese Rechnung bereits eine virtuelle Karte ausgegeben, sperren Sie sie.';

  @override
  String get exceptionDescriptionErpDispatchStoppedPartiallyPaid =>
      'FeohLedger war im Begriff, diese Rechnung zu bezahlen, aber laut dem Buchhaltungssystem ist ihr Beleg teilweise bezahlt. Die Zahlung wurde gestoppt, bevor Geld bewegt wurde. Bestätigen Sie vor der Zahlung, was noch offen ist; wurde für diese Rechnung bereits eine virtuelle Karte ausgegeben, sperren Sie sie.';

  @override
  String get exceptionDescriptionErpDispatchStoppedDeleted =>
      'FeohLedger war im Begriff, diese Rechnung zu bezahlen, aber laut dem Buchhaltungssystem ist ihr Beleg gelöscht oder storniert. Die Zahlung wurde gestoppt, bevor Geld bewegt wurde. Bestätigen Sie vor der Zahlung, was noch offen ist; wurde für diese Rechnung bereits eine virtuelle Karte ausgegeben, sperren Sie sie.';

  @override
  String get exceptionDescriptionErpDispatchStoppedUnconfirmed =>
      'FeohLedger war im Begriff, diese Rechnung zu bezahlen, aber das Buchhaltungssystem konnte nicht bestätigen, dass ihr Beleg noch offen und unbezahlt ist. Die Zahlung wurde gestoppt, bevor Geld bewegt wurde. Bestätigen Sie vor der Zahlung, was noch offen ist; wurde für diese Rechnung bereits eine virtuelle Karte ausgegeben, sperren Sie sie.';

  @override
  String get exceptionDescriptionErpReportedPaymentVoided =>
      'Eine vom Buchhaltungssystem gemeldete Zahlung wurde in FeohLedger storniert, aber das Buchhaltungssystem zeigt die Rechnung möglicherweise noch als bezahlt an. FeohLedger bezahlt sie erst wieder, wenn jemand bestätigt, dass die Zahlung im Buchhaltungssystem rückgängig gemacht ist.';

  @override
  String exceptionDescriptionErpPaymentWritebackFailed(String erp) {
    return '$erp hat die Zahlung dieser Rechnung nicht erfasst, daher wird die Rechnung dort weiterhin als unbezahlt angezeigt, obwohl das Geld gezahlt wurde. Beheben Sie die Ursache und verwenden Sie dann „Verbuchung im Buchhaltungssystem wiederholen“ beim Zahlungslauf dieser Zahlung unter Zahlungen.';
  }

  @override
  String get exceptionDescriptionErpPaymentWritebackFailedUnnamed =>
      'Ihr Buchhaltungssystem hat die Zahlung dieser Rechnung nicht erfasst, daher wird die Rechnung dort weiterhin als unbezahlt angezeigt, obwohl das Geld gezahlt wurde. Beheben Sie die Ursache und verwenden Sie dann „Verbuchung im Buchhaltungssystem wiederholen“ beim Zahlungslauf dieser Zahlung unter Zahlungen.';

  @override
  String exceptionDescriptionErpPaymentWritebackUnconfirmed(
    String erp,
    String marker,
  ) {
    return '$erp zeigt die Zahlung dieser Rechnung möglicherweise bereits an: FeohLedger hat sie gesendet, konnte aber nicht bestätigen, dass sie erfasst wurde. Suchen Sie bei der Rechnung nach einer Zahlung mit der Referenz „$marker“, bevor Sie eine erfassen.';
  }

  @override
  String exceptionDescriptionErpPaymentWritebackUnconfirmedUnnamed(
    String marker,
  ) {
    return 'Ihr Buchhaltungssystem zeigt die Zahlung dieser Rechnung möglicherweise bereits an: FeohLedger hat sie gesendet, konnte aber nicht bestätigen, dass sie erfasst wurde. Suchen Sie bei der Rechnung nach einer Zahlung mit der Referenz „$marker“, bevor Sie eine erfassen.';
  }

  @override
  String exceptionDescriptionErpPaymentWritebackBalanceOpen(
    String erp,
    String amount,
  ) {
    return '$erp hat die Zahlung dieser Rechnung erfasst, aber dort sind noch $amount offen (ein in FeohLedger abgezogenes Skonto oder eine Gutschrift). Gleichen Sie die Differenz im Buchhaltungssystem aus.';
  }

  @override
  String exceptionDescriptionErpPaymentWritebackBalanceOpenUnnamed(
    String amount,
  ) {
    return 'Ihr Buchhaltungssystem hat die Zahlung dieser Rechnung erfasst, aber dort sind noch $amount offen (ein in FeohLedger abgezogenes Skonto oder eine Gutschrift). Gleichen Sie die Differenz im Buchhaltungssystem aus.';
  }

  @override
  String exceptionDescriptionErpDiscountCreditPending(
    String erp,
    String amount,
    String credit,
  ) {
    return '$erp hat die Zahlung dieser Rechnung erfasst, aber dort sind noch $amount offen. FeohLedger hat die Gutschrift $credit für das Skonto gebucht und wird sie verrechnen – buchen Sie keine weitere.';
  }

  @override
  String exceptionDescriptionErpDiscountCreditPendingUnnamed(
    String amount,
    String credit,
  ) {
    return 'Ihr Buchhaltungssystem hat die Zahlung dieser Rechnung erfasst, aber dort sind noch $amount offen. FeohLedger hat die Gutschrift $credit für das Skonto gebucht und wird sie verrechnen – buchen Sie keine weitere.';
  }

  @override
  String exceptionDescriptionErpDiscountCreditPendingUnidentified(
    String erp,
    String amount,
    String marker,
  ) {
    return '$erp hat die Zahlung dieser Rechnung erfasst, aber dort sind noch $amount offen. FeohLedger hat für dieses Skonto möglicherweise eine Gutschrift gebucht – suchen Sie nach „$marker“, bevor Sie eine buchen.';
  }

  @override
  String exceptionDescriptionErpDiscountCreditPendingUnidentifiedUnnamed(
    String amount,
    String marker,
  ) {
    return 'Ihr Buchhaltungssystem hat die Zahlung dieser Rechnung erfasst, aber dort sind noch $amount offen. FeohLedger hat für dieses Skonto möglicherweise eine Gutschrift gebucht – suchen Sie nach „$marker“, bevor Sie eine buchen.';
  }

  @override
  String exceptionDescriptionErpPaymentWritebackDeferred(String erp) {
    return '$erp weiß noch nichts von den hier geleisteten Zahlungen: Die Zugangsdaten sind ausgesetzt, bis sie unter „Ausgesetzte Einstellungen“ bestätigt werden. Die Rechnungen bleiben dort offen, bezahlen Sie sie dort also nicht; FeohLedger erfasst die Zahlungen, sobald die Zugangsdaten bestätigt sind.';
  }

  @override
  String get exceptionDescriptionErpPaymentWritebackDeferredUnnamed =>
      'Ihr Buchhaltungssystem weiß noch nichts von den hier geleisteten Zahlungen: Die Zugangsdaten sind ausgesetzt, bis sie unter „Ausgesetzte Einstellungen“ bestätigt werden. Die Rechnungen bleiben dort offen, bezahlen Sie sie dort also nicht; FeohLedger erfasst die Zahlungen, sobald die Zugangsdaten bestätigt sind.';

  @override
  String exceptionDescriptionErpPaymentVoidWritebackFailed(String erp) {
    return '$erp zeigt diese Rechnung weiterhin als bezahlt an – durch eine Zahlung, die in FeohLedger storniert wurde, deren Stornierung im Buchhaltungssystem aber fehlgeschlagen ist. Stornieren Sie diese Zahlung im Buchhaltungssystem, damit die Bücher übereinstimmen.';
  }

  @override
  String get exceptionDescriptionErpPaymentVoidWritebackFailedUnnamed =>
      'Ihr Buchhaltungssystem zeigt diese Rechnung weiterhin als bezahlt an – durch eine Zahlung, die in FeohLedger storniert wurde, deren Stornierung im Buchhaltungssystem aber fehlgeschlagen ist. Stornieren Sie diese Zahlung im Buchhaltungssystem, damit die Bücher übereinstimmen.';

  @override
  String exceptionDescriptionErpDiscountCreditStalled(String erp) {
    return '$erp enthält möglicherweise eine Skontogutschrift, die FeohLedger für die Zahlung dieser Rechnung erstellt hat, aber nicht automatisch verrechnen oder stornieren konnte. Suchen Sie dort die Gutschrift mit der Kennzeichnung „FeohLedger discount“ und der ID dieser Zahlung, und verrechnen oder löschen Sie sie, damit das Skonto nur einmal gezählt wird.';
  }

  @override
  String get exceptionDescriptionErpDiscountCreditStalledUnnamed =>
      'Ihr Buchhaltungssystem enthält möglicherweise eine Skontogutschrift, die FeohLedger für die Zahlung dieser Rechnung erstellt hat, aber nicht automatisch verrechnen oder stornieren konnte. Suchen Sie dort die Gutschrift mit der Kennzeichnung „FeohLedger discount“ und der ID dieser Zahlung, und verrechnen oder löschen Sie sie, damit das Skonto nur einmal gezählt wird.';

  @override
  String get exceptionDescriptionErpSyncBackFailed =>
      'Die Zahlung dieser Rechnung wurde abgewickelt, aber FeohLedger konnte die Erfassung nicht abschließen, daher steht die Rechnung noch nicht auf „Bezahlt“, obwohl das Geld geflossen ist. Nichts wiederholt dies automatisch: Verwenden Sie „Verbuchung im Buchhaltungssystem wiederholen“ beim Zahlungslauf dieser Zahlung unter Zahlungen.';

  @override
  String exceptionDescriptionExtractionFailed(String errorClass) {
    return 'Extraktion fehlgeschlagen: $errorClass';
  }

  @override
  String exceptionDescriptionPositivePayAlteredAmount(String checkNumber) {
    return 'Positive-Pay-Rückmeldung: Scheck $checkNumber mit verändertem Betrag';
  }

  @override
  String exceptionDescriptionPositivePayNotOnFile(String checkNumber) {
    return 'Positive-Pay-Rückmeldung: Scheck $checkNumber nicht in der Ausstellungsdatei';
  }

  @override
  String get exceptionDescriptionVendorBankChanged =>
      'Bankverbindung des Lieferanten geändert; vor der Zahlung prüfen.';

  @override
  String get exceptionDescriptionPayeeChangedSincePaid =>
      'Zahlungsempfänger seit der letzten Zahlung dieser Rechnung geändert; vor erneuter Zahlung prüfen.';

  @override
  String get exceptionDescriptionPayeeUnrecordedAfterMerge =>
      'Lieferant seit der letzten Zahlung dieser Rechnung zusammengeführt, und diese Zahlung hat keinen Zahlungsempfänger erfasst; vor erneuter Zahlung prüfen.';

  @override
  String exceptionDescriptionApprovalChainConflict(String levels) {
    return 'Die Freigabekette kann bei $levels nicht abgeschlossen werden: Mindestens ein dort benannter Freigeber war an der Erstellung dieser Rechnung beteiligt, daher verweigert die Funktionstrennung seine Freigabe, es bleiben zu wenige Freigeber zum Zeichnen, und keine Eskalation kann ihn ersetzen. Lehnen Sie die Rechnung ab, lassen Sie sie von jemandem neu erfassen, der dort kein Freigeber ist, und ändern Sie die Stufe in der Workflow-Definition für künftige Rechnungen.';
  }

  @override
  String exceptionDescriptionApprovalChainCfoShortfall(String levels) {
    return 'Die Freigabekette kann bei $levels nicht abgeschlossen werden: Diese Rechnung braucht die Freigabe eines CFO, und zu wenige der dort verbliebenen Freigeber sind CFO oder haben einen CFO als Abwesenheitsvertretung. Keine Eskalation kann genügend hinzuziehen. Ein dort benannter Freigeber kann einen CFO, der diese Rechnung freigeben darf, als Abwesenheitsvertretung einsetzen. Andernfalls lehnen Sie die Rechnung ab, benennen Sie auf dieser Stufe in der Workflow-Definition einen CFO und lassen Sie sie neu erfassen.';
  }

  @override
  String exceptionDescriptionApprovalChainOpenLevelNoCfo(String levels) {
    return 'Die Freigabekette kann bei $levels nicht abgeschlossen werden: Diese Rechnung braucht die Freigabe eines CFO, und niemand Aktives in diesem Arbeitsbereich hat die CFO-Rolle. Geben Sie jemandem die CFO-Rolle; diese Person kann die Rechnung dann freigeben, und sie läuft weiter.';
  }

  @override
  String exceptionDescriptionApprovalChainOpenLevelTooFewCfos(String levels) {
    return 'Die Freigabekette kann bei $levels nicht abgeschlossen werden: Jede Freigabe, die diese Rechnung dort braucht, muss von einem anderen CFO kommen, und zu wenige Personen in diesem Arbeitsbereich haben die CFO-Rolle. Geben Sie die CFO-Rolle weiteren Personen, die nicht an dieser Rechnung beteiligt waren; sobald genügend von ihnen freigegeben haben, läuft die Rechnung weiter.';
  }

  @override
  String exceptionDescriptionApprovalChainOpenLevelCfosRefused(String levels) {
    return 'Die Freigabekette kann bei $levels nicht abgeschlossen werden: Diese Rechnung braucht die Freigabe eines CFO, und zu wenige CFOs in diesem Arbeitsbereich können sie erteilen. Ein CFO, der an dieser Rechnung beteiligt ist oder eine andere Stufe ihrer Kette freigibt, kann dort nicht unterschreiben. Geben Sie die CFO-Rolle einer weiteren Person, die es kann; sie kann die Rechnung dann freigeben, und sie läuft weiter.';
  }

  @override
  String exceptionDescriptionComplianceHoldFindings(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count Gründe',
      one: '$count Grund',
    );
    return 'Zahlung zur Compliance-Prüfung angehalten ($_temp0)';
  }

  @override
  String get exceptionDescriptionComplianceNoScreenableVendor =>
      'Kein prüfbarer Lieferant auf der Rechnung';

  @override
  String exceptionDescriptionComplianceProviderUnavailable(String provider) {
    return 'Sanktionsprüfung konnte nicht ausgeführt werden: kein Adapter für den konfigurierten Anbieter „$provider“';
  }

  @override
  String exceptionDescriptionComplianceReviewRequired(
    String provider,
    String matchedList,
  ) {
    return 'Lieferantenprüfung über $provider erfordert eine Überprüfung ($matchedList)';
  }

  @override
  String exceptionDescriptionComplianceReviewRequiredUnlisted(String provider) {
    return 'Lieferantenprüfung über $provider erfordert eine Überprüfung (siehe Prüfprotokoll)';
  }

  @override
  String exceptionDescriptionComplianceScreeningFailed(String provider) {
    return 'Die Sanktionsprüfung hat von $provider keine verwertbare Antwort erhalten';
  }

  @override
  String exceptionDescriptionComplianceUnrecognisedResult(
    String provider,
    String result,
  ) {
    return 'Lieferantenprüfung über $provider lieferte ein unbekanntes Ergebnis „$result“; wird als prüfungsbedürftig behandelt';
  }

  @override
  String exceptionDescriptionComplianceAdverseMedia(String provider) {
    return 'Lieferantenprüfung über $provider ergab negative Medienberichte; Prüfung durch die Kreditorenbuchhaltung erforderlich';
  }

  @override
  String get exceptionDescriptionComplianceAdverseMediaUnnamedProvider =>
      'Lieferantenprüfung ergab negative Medienberichte; Prüfung durch die Kreditorenbuchhaltung erforderlich';

  @override
  String exceptionDescriptionComplianceAmlSpend(
    String projected,
    String threshold,
  ) {
    return 'Die Ausgaben bei diesem Lieferanten in den letzten 12 Monaten würden $projected erreichen (Schwellenwert $threshold); Prüfung durch die Kreditorenbuchhaltung erforderlich';
  }

  @override
  String exceptionDescriptionComplianceAmlSpendPartial(
    String projected,
    String threshold,
    int excluded,
  ) {
    String _temp0 = intl.Intl.pluralLogic(
      excluded,
      locale: localeName,
      other: '$excluded Zahlungen wurden',
      one: '$excluded Zahlung wurde',
    );
    return 'Die Ausgaben bei diesem Lieferanten in den letzten 12 Monaten würden mindestens $projected erreichen (Schwellenwert $threshold); Prüfung durch die Kreditorenbuchhaltung erforderlich. $_temp0 ohne Betrag in der Heimatwährung nicht berücksichtigt, die tatsächliche Summe ist also höher';
  }

  @override
  String exceptionDescriptionPaymentAgedOut(
    String paymentId,
    String hours,
    String invoiceStatus,
  ) {
    return 'Die Zahlung $paymentId war nach $hours h noch unterwegs und wurde vom Abgleich als fehlgeschlagen markiert; der Zahlungsweg hat nie bestätigt, das Geld kann also geflossen sein oder nicht. Die Rechnung steht auf „$invoiceStatus“. Klären Sie es mit dem Zahlungsdienstleister und stornieren Sie oder zahlen Sie erneut – bis dahin ist diese Rechnung für neue Zahlungsläufe gesperrt.';
  }

  @override
  String exceptionDescriptionPaymentDispatchInDoubt(
    String paymentId,
    String failureCode,
  ) {
    return 'Die Zahlung $paymentId ist beim Versand fehlgeschlagen ($failureCode), nachdem der Zahlungsdienstleister sie möglicherweise schon angenommen hatte; das Geld kann also geflossen sein oder nicht. Klären Sie es mit dem Zahlungsdienstleister und stornieren Sie oder zahlen Sie erneut – bis dahin ist diese Rechnung für neue Zahlungsläufe gesperrt.';
  }

  @override
  String exceptionDescriptionPaymentDispatchInterruptedFailed(
    String paymentId,
  ) {
    return 'Die Zahlung $paymentId ist fehlgeschlagen, aber ein früherer Sendeversuch wurde unterbrochen, nachdem sie den Zahlungsdienstleister möglicherweise schon erreicht hatte; das Geld kann also geflossen sein oder nicht. Klären Sie es mit dem Zahlungsdienstleister und stornieren Sie oder zahlen Sie erneut – bis dahin ist diese Rechnung für neue Zahlungsläufe gesperrt.';
  }

  @override
  String exceptionDescriptionPaymentDispatchInterruptedCancelled(
    String paymentId,
  ) {
    return 'Die Zahlung $paymentId wurde abgebrochen, aber ein früherer Sendeversuch wurde unterbrochen, nachdem sie den Zahlungsdienstleister möglicherweise schon erreicht hatte; das Geld kann also geflossen sein oder nicht. Klären Sie es mit dem Zahlungsdienstleister und stornieren Sie oder zahlen Sie erneut – bis dahin ist diese Rechnung für neue Zahlungsläufe gesperrt.';
  }

  @override
  String exceptionDescriptionPaymentVoidedInFlight(String paymentId) {
    return 'Die Zahlung $paymentId wurde storniert, während sie noch unterwegs war, und der Zahlungsdienstleister hat nicht bestätigt, dass sie gestoppt wurde; das Geld kann also noch fließen. Lassen Sie sich vom Zahlungsdienstleister bestätigen, dass sie nicht ausgeführt wird, bevor Sie diese Rechnung erneut bezahlen – bis dahin ist diese Rechnung für neue Zahlungsläufe gesperrt.';
  }

  @override
  String exceptionDescriptionPaymentVoidedAfterSettlement(String paymentId) {
    return 'Die Zahlung $paymentId wurde storniert, nachdem sie bereits ausgeführt war, und nichts belegt, dass das Geld zurückgeflossen ist. Lassen Sie sich vom Zahlungsdienstleister oder vom Lieferanten bestätigen, dass es zurückgezahlt oder erstattet wurde, bevor Sie diese Rechnung erneut bezahlen – bis dahin ist diese Rechnung für neue Zahlungsläufe gesperrt.';
  }

  @override
  String exceptionDescriptionPaymentCompletedAfterVoid(String paymentId) {
    return 'Die Zahlung $paymentId wurde beim Zahlungsdienstleister ausgeführt, nachdem sie hier storniert oder abgebrochen wurde; diese Rechnung wurde also möglicherweise doppelt bezahlt. Prüfen Sie die Ausführung beim Zahlungsdienstleister und die übrigen Zahlungen dieser Rechnung und holen Sie die doppelte Zahlung zurück – bis dahin ist diese Rechnung für neue Zahlungsläufe gesperrt.';
  }

  @override
  String exceptionDescriptionPaymentCompletedAfterFailure(String paymentId) {
    return 'Die Zahlung $paymentId wurde beim Zahlungsdienstleister ausgeführt, nachdem sie hier als fehlgeschlagen erfasst wurde; diese Rechnung wurde also möglicherweise doppelt bezahlt. Prüfen Sie die Ausführung beim Zahlungsdienstleister und die übrigen Zahlungen dieser Rechnung und holen Sie die doppelte Zahlung zurück – bis dahin ist diese Rechnung für neue Zahlungsläufe gesperrt.';
  }

  @override
  String exceptionDescriptionCardSettledAfterCancel(String lastFour) {
    return 'Die Karte mit der Endung $lastFour wurde nach ihrer Stornierung belastet; diese Rechnung wurde also möglicherweise doppelt bezahlt. Prüfen Sie die Belastung beim Kartenanbieter und die übrigen Zahlungen dieser Rechnung und holen Sie die doppelte Zahlung zurück – bis dahin ist diese Rechnung für neue Zahlungsläufe gesperrt.';
  }

  @override
  String exceptionDescriptionErpPostedAfterLostClaim(String erpRef) {
    return 'Das ERP enthält die Rechnung $erpRef zu dieser Rechnung, gebucht von einer Übertragung, die ihr nicht mehr gehörte, daher kann dort eine zweite Rechnung existieren. Prüfen Sie das ERP vor dem Bezahlen oder einem erneuten Versuch auf ein Duplikat – diese Rechnung ist für einen neuen Zahlungslauf gesperrt, bis dies geklärt ist.';
  }

  @override
  String exceptionDescriptionCardSettlementRefused(String lastFour) {
    return 'Eine Abrechnung der Karte mit der Endung $lastFour wurde abgelehnt, weil sie keinen verwertbaren Betrag enthielt; auf der Karte kann also Geld geflossen sein, ohne erfasst zu werden. Prüfen Sie die Belastung beim Kartenanbieter – die Karte kann nicht storniert werden, und diese Rechnung ist bis zur Klärung für neue Zahlungsläufe gesperrt.';
  }

  @override
  String exceptionDescriptionCardClearingRefused(String lastFour) {
    return 'Eine weitere Belastung der Karte mit der Endung $lastFour wurde nicht erfasst; für diese Rechnung wurde also möglicherweise mehr bezahlt als angezeigt. Prüfen Sie die Belastung beim Kartenanbieter und erfassen Sie die Differenz – bis dahin ist diese Rechnung für neue Zahlungsläufe gesperrt.';
  }

  @override
  String exceptionDescriptionSettlementCurrencyMismatch(
    String settledAmount,
    String settledCurrency,
    String authorizedAmount,
    String authorizedCurrency,
  ) {
    return 'Abweichende Abrechnungswährung: Der Zahlungsdienstleister meldete $settledAmount $settledCurrency, diese Zahlung genehmigt aber $authorizedAmount $authorizedCurrency. Geld wurde in einer nicht genehmigten Währung bewegt – gleichen Sie es mit dem Zahlungsdienstleister ab, bevor Sie diese Rechnung freigeben.';
  }

  @override
  String exceptionDescriptionSettlementAmountOver(
    String settledAmount,
    String settledCurrency,
    String authorizedAmount,
    String authorizedCurrency,
    String variance,
  ) {
    return 'Abweichender Abrechnungsbetrag: Der Zahlungsdienstleister meldete $settledAmount $settledCurrency, MEHR als die genehmigten $authorizedAmount $authorizedCurrency (Abweichung $variance). Geld wurde in nicht genehmigter Höhe bewegt – gleichen Sie es mit dem Zahlungsdienstleister ab, bevor Sie diese Rechnung freigeben.';
  }

  @override
  String exceptionDescriptionSettlementAmountUnder(
    String settledAmount,
    String settledCurrency,
    String authorizedAmount,
    String authorizedCurrency,
    String variance,
  ) {
    return 'Abweichender Abrechnungsbetrag: Der Zahlungsdienstleister meldete $settledAmount $settledCurrency, WENIGER als die genehmigten $authorizedAmount $authorizedCurrency (Abweichung $variance). Geld wurde in nicht genehmigter Höhe bewegt – gleichen Sie es mit dem Zahlungsdienstleister ab, bevor Sie diese Rechnung freigeben.';
  }

  @override
  String get warningsPoMatchStatusMatched => 'Abgeglichen';

  @override
  String get warningsPoMatchStatusMismatch => 'Abweichung';

  @override
  String get warningsPoMatchStatusPartial => 'Teilweise';

  @override
  String get warningsPoMatchStatusNoPo => 'Keine Bestellung';

  @override
  String warningsPoMatchAnnouncement(String summary) {
    return 'Bestellabgleich: $summary';
  }

  @override
  String get codedRefusalInvoiceNotInReview =>
      'Diese Rechnung wartet nicht auf Prüfung und kann daher weder genehmigt noch abgelehnt werden.';

  @override
  String get codedRefusalInvoiceBulkNotFound =>
      'Diese Rechnung wurde in der ausgewählten Einheit nicht gefunden.';

  @override
  String codedRefusalInvoiceStatusImmutable(String status) {
    return 'Diese Rechnung hat den Status $status und kann nicht mehr geändert werden.';
  }

  @override
  String get codedRefusalInvoiceStillExtracting =>
      'Diese Rechnung wird noch ausgelesen. Warten Sie, bis die Extraktion abgeschlossen ist.';

  @override
  String get codedRefusalInvoiceRecallOneAtATime =>
      'Eine Genehmigung wird je Rechnung einzeln und mit Begründung zurückgenommen: Verwenden Sie „Genehmigung zurücknehmen“ an der Rechnung.';

  @override
  String codedRefusalInvoiceBulkRefused(String status) {
    return 'Diese Rechnung konnte nicht auf $status gesetzt werden.';
  }

  @override
  String get codedRefusalInvoiceChecksUnsettled =>
      'Die Prüfungen dieser Rechnung konnten nicht abgeschlossen werden: Die zugrunde liegenden Daten haben sich immer wieder geändert oder ein externer Dienst hat zu lange gebraucht. An der Rechnung wurde nichts gespeichert. Bitte versuchen Sie es erneut.';

  @override
  String codedRefusalInvoiceRequiredFieldsMissing(String fields) {
    return 'Pflichtfelder fehlen: $fields';
  }

  @override
  String codedRefusalInvoiceTransitionInvalid(String from, String to) {
    return 'Diese Rechnung kann nicht von $from zu $to wechseln.';
  }

  @override
  String codedRefusalInvoiceTransitionRecallOnly(String from, String to) {
    return 'Diese Rechnung kann nur durch Zurücknehmen ihrer Genehmigung von $from zu $to wechseln, eine Rechnung nach der anderen: Verwenden Sie „Genehmigung zurücknehmen“ an der Rechnung.';
  }

  @override
  String get codedRefusalInvoiceOnceApprovedNotReread =>
      'Diese Rechnung wurde bereits genehmigt, daher kann ihr Beleg nicht erneut ausgelesen werden. Nehmen Sie stattdessen ihre Genehmigung zurück und korrigieren Sie sie.';

  @override
  String get invoicesBulkSkipNoReason => 'Kein Grund angegeben';

  @override
  String get invoicesBulkSkipNoNumber => 'Rechnung (ohne Nummer)';

  @override
  String get reviewVerdictsUnavailable =>
      'Es konnte nicht geprüft werden, was Sie hier tun dürfen – zum Wiederholen nach unten ziehen';

  @override
  String get reviewVerdictsChecking =>
      'Es wird geprüft, was Sie hier tun dürfen …';

  @override
  String get payRecordOnlyBanner =>
      'FeohLedger erfasst Zahlungen, versendet sie aber nie: Zahlen Sie über Ihre Bank oder Ihr Buchhaltungssystem und erfassen Sie jede Zahlung hier (die Bankdatei eines Laufs finden Sie in der Web-App).';

  @override
  String payRecordPrefilledFromErp(String erp) {
    return 'Aus der von $erp gemeldeten Zahlung übernommen. Prüfen Sie die Angaben, bevor Sie sie erfassen.';
  }

  @override
  String payRecordErpAmount(String erp) {
    return 'Laut $erp gezahlter Betrag';
  }

  @override
  String payRecordSplitTitle(String erp) {
    return 'So wurde laut $erp gezahlt';
  }

  @override
  String get payRecordRailNotStated => 'Zahlungsart nicht angegeben';

  @override
  String get payRecordSplitMethod =>
      'Aufgeteilt auf die oben genannten Zahlungsarten';

  @override
  String get payRecordSplitStands =>
      'Diese Zahlung erfolgte mit mehr als einer Zahlungsart und wird deshalb mit dieser Aufteilung erfasst. Eine einzelne Zahlungsart kann sie nicht beschreiben.';

  @override
  String get payRecordSplitDropped =>
      'Diese Teilbeträge ergeben nicht den gezahlten Betrag, daher wird die Aufteilung nicht übernommen. Die gewählte Zahlungsart wird für die gesamte Zahlung erfasst.';

  @override
  String get payRecordSplitUnjudged =>
      'Ob diese Aufteilung übernommen wird, wird beim Erfassen der Zahlung entschieden. Wird sie nicht übernommen, wird die gewählte Zahlungsart für die gesamte Zahlung erfasst.';

  @override
  String get payRecordAction => 'Als bezahlt erfassen';

  @override
  String payRecordActionLabel(String invoice) {
    return 'Als bezahlt erfassen — Rechnung $invoice';
  }

  @override
  String get payRecordTitle =>
      'Außerhalb von FeohLedger geleistete Zahlung erfassen';

  @override
  String get payRecordIntro =>
      'Verwenden Sie dies, wenn Sie den Lieferanten bereits über Ihre eigene Bank oder Ihr Buchhaltungssystem bezahlt haben. FeohLedger erfasst die Zahlung und markiert die Rechnung als bezahlt. Es wird kein Geld versendet.';

  @override
  String get payRecordAmountOwed => 'Offener Betrag';

  @override
  String get payRecordAmountHint =>
      'Erfasst wird der volle offene Betrag, abzüglich angewendeter Gutschriften und eines angenommenen Skontos, das am Zahlungsdatum noch gilt. Teilzahlungen können nicht erfasst werden.';

  @override
  String get payRecordMethod => 'Zahlungsart';

  @override
  String get payRecordReference => 'Referenz';

  @override
  String get payRecordReferenceHint =>
      'Die Schecknummer oder die Bestätigungsnummer Ihrer Bank. Der Bankabgleich ordnet darüber zu.';

  @override
  String get payRecordPaidOn => 'Bezahlt am';

  @override
  String get payRecordSubmit => 'Als bezahlt erfassen';

  @override
  String get payRecordSubmitting => 'Wird erfasst…';

  @override
  String payRecordRecorded(String invoice) {
    return 'Rechnung $invoice als bezahlt erfasst';
  }

  @override
  String get payRecordFailed => 'Die Zahlung konnte nicht erfasst werden';

  @override
  String get payRecordUnavailable =>
      'Diese Rechnung kann noch nicht als bezahlt erfasst werden.';

  @override
  String get payMethodBacs => 'BACS';

  @override
  String get payMethodFasterPayments => 'Faster Payments';

  @override
  String get payMethodChaps => 'CHAPS';

  @override
  String get payMethodCardOutside => 'Karte (außerhalb von FeohLedger)';

  @override
  String get payRunActionRecord => 'Lauf als bezahlt erfassen…';

  @override
  String get payRunRecordTitle => 'Lauf als bezahlt erfassen';

  @override
  String get payRunRecordIntro =>
      'Sobald Ihre Bank die Zahlungen angenommen hat, erfassen Sie sie hier. Jede Zahlung des Laufs wird als abgeschlossen und ihre Rechnung als bezahlt markiert. Es wird nichts versendet.';

  @override
  String get payRunRecordReference => 'Referenz des Bankauftrags';

  @override
  String get payRunRecordReferenceHint =>
      'Die Bestätigungsnummer, die Ihre Bank für den Auftrag vergeben hat. Der Bankabgleich ordnet darüber zu.';

  @override
  String payRunRecordSubmit(String amount) {
    return 'Als bezahlt erfassen · $amount';
  }

  @override
  String payRunRecordRecorded(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count Zahlungen als bezahlt erfasst',
      one: '$count Zahlung als bezahlt erfasst',
    );
    return '$_temp0';
  }

  @override
  String get payRunRecordFailed => 'Der Lauf konnte nicht erfasst werden';

  @override
  String get payRunRecordLoadFailed =>
      'Zahlungslauf konnte nicht geladen werden';

  @override
  String get payRunStatusExported => 'Exportiert';

  @override
  String get codedRefusalPaymentsRecordOnly =>
      'FeohLedger versendet für diese Organisation keine Zahlungen. Bezahlen Sie den Lieferanten über Ihre Bank oder Ihr Buchhaltungssystem und erfassen Sie die Zahlung dann als außerhalb von FeohLedger bezahlt.';

  @override
  String codedRefusalExternalPaymentForInvoice(String invoice, String reason) {
    return 'Rechnung $invoice: $reason';
  }

  @override
  String codedRefusalExternalPaymentNotPayable(String status) {
    return 'Nur eine freigegebene, noch nicht bezahlte Rechnung kann als bezahlt erfasst werden (diese hat den Status $status).';
  }

  @override
  String get codedRefusalExternalPaymentSegregation =>
      'Funktionstrennung: Sie haben diese Rechnung erstellt oder mitgestaltet, daher muss ein anderer Benutzer ihre Zahlung erfassen.';

  @override
  String get codedRefusalExternalPaymentCardLive =>
      'Für diese Rechnung ist eine aktive virtuelle Karte ausgestellt. Stornieren Sie die Karte, bevor Sie eine anders geleistete Zahlung erfassen.';

  @override
  String get codedRefusalExternalPaymentCreditConflict =>
      'Eine angewendete Gutschrift passt nicht mehr zum Lieferanten oder zur Währung dieser Rechnung, daher lässt sich der offene Betrag nicht bestimmen. Korrigieren Sie zuerst die Rechnung.';

  @override
  String get codedRefusalExternalPaymentNothingToPay =>
      'Diese Rechnung ist vollständig durch angewendete Gutschriften gedeckt, es gibt also nichts als bezahlt zu erfassen.';

  @override
  String codedRefusalExternalPaymentPaymentLive(String status) {
    return 'Für diese Rechnung läuft bereits eine Zahlung oder sie ist abgeschlossen ($status). Stornieren Sie sie, bevor Sie eine anders geleistete Zahlung erfassen.';
  }

  @override
  String codedRefusalExternalPaymentInRun(String run) {
    return 'Diese Rechnung ist Teil des Zahlungslaufs $run. Erfassen Sie den ganzen Lauf als außerhalb von FeohLedger bezahlt oder stornieren Sie den Lauf zuerst.';
  }

  @override
  String codedRefusalExternalPaymentAmountMismatch(String amount) {
    return 'Der Betrag muss dem offenen Betrag der Rechnung entsprechen ($amount), abzüglich angewendeter Gutschriften und eines angenommenen Skontos. Teilzahlungen können nicht erfasst werden.';
  }

  @override
  String codedRefusalExternalPaymentAmountChanged(
    String staged,
    String amount,
  ) {
    return 'Der offene Betrag dieser Rechnung hat sich seit dem Anlegen des Laufs geändert ($staged im Lauf, jetzt $amount offen), wegen einer Gutschrift oder eines Skontos. Klären Sie die Differenz mit dem Lieferanten und erfassen Sie die Rechnung dann einzeln.';
  }

  @override
  String get codedRefusalExternalPaymentErpSplit =>
      'Laut dem Buchhaltungssystem wurde diese Rechnung mit mehr als einer Zahlungsart bezahlt. Erfassen Sie sie über ihre Ausnahme, die die Aufteilung der Zahlung beibehält.';

  @override
  String codedRefusalExternalPaymentErpSplitInRun(String run) {
    return 'Diese Rechnung ist Teil des Zahlungslaufs $run, und laut dem Buchhaltungssystem wurde sie mit mehr als einer Zahlungsart bezahlt, was nur ihre Ausnahme erfassen kann. Stornieren Sie zuerst den Lauf und erfassen Sie die Rechnung dann über ihre Ausnahme.';
  }

  @override
  String get codedRefusalExternalPaymentPaidOnFuture =>
      'Das Zahlungsdatum darf nicht in der Zukunft liegen.';

  @override
  String get codedRefusalPaymentRunSegregation =>
      'Funktionstrennung: Wer diesen Zahlungslauf erstellt hat, darf ihn nicht auch genehmigen oder ausführen. Das muss eine andere Person tun.';

  @override
  String get codedRefusalPaymentRunSegregationRecord =>
      'Funktionstrennung: Wer diesen Zahlungslauf erstellt hat, darf ihn nicht auch als bezahlt erfassen. Das muss eine andere Person tun.';

  @override
  String get codedRefusalPaymentRunSegregationExport =>
      'Funktionstrennung: Wer diesen Zahlungslauf erstellt hat, darf nicht auch seine Bankdatei exportieren. Das muss eine andere Person tun.';

  @override
  String get codedRefusalPaymentRunAwaitingCfo =>
      'Dieser Lauf überschreitet die CFO-Freigabeschwelle der Organisation und wartet auf die Freigabe durch einen Benutzer mit der CFO-Rolle.';

  @override
  String get codedRefusalMfaCodeInvalid =>
      'Dieser Code ist ungültig. Prüfen Sie Ihre Authenticator-App und versuchen Sie es erneut.';

  @override
  String get codedRefusalMfaEmailCodeInvalid =>
      'Dieser Code ist ungültig oder abgelaufen. Fordern Sie einen neuen Code an und versuchen Sie es erneut.';

  @override
  String get codedRefusalPaymentRunNotRecordable =>
      'Nur ein Lauf im Entwurf oder einer, dessen Bankdatei exportiert wurde, kann als bezahlt erfasst werden.';

  @override
  String get codedRefusalPaymentRunNothingToRecord =>
      'Dieser Lauf hat keine Zahlungen mehr, die erfasst werden könnten.';

  @override
  String get codedRefusalExternalPaymentBlockingException =>
      'Für diese Rechnung besteht eine ungelöste Ausnahme, die die Zahlung sperrt. Lösen Sie sie, bevor Sie die Rechnung als bezahlt erfassen.';

  @override
  String get grRecordTitle => 'Wareneingang erfassen';

  @override
  String get grRecordIntro =>
      'Erfassen Sie, was zu einer Bestellung geliefert wurde. Rechnungen, die diese Bestellung angeben, werden beim Speichern sofort neu abgeglichen.';

  @override
  String get grRecordSearchPo => 'Bestellung suchen';

  @override
  String get grRecordSearchPlaceholder => 'Bestellnummer';

  @override
  String get grRecordPo => 'Bestellung';

  @override
  String get grRecordNoPos => 'Keine passenden Bestellungen';

  @override
  String get grRecordLoadPosFailed =>
      'Bestellungen konnten nicht geladen werden';

  @override
  String get grRecordLoadPoFailed =>
      'Die Bestellung konnte nicht geladen werden';

  @override
  String grRecordPoCancelled(String number) {
    return 'Bestellung $number ist storniert, daher kann dazu nichts erfasst werden.';
  }

  @override
  String get grRecordOrdered => 'Bestellt';

  @override
  String get grRecordAlreadyReceived => 'Bisher erhalten';

  @override
  String get grRecordOutstanding => 'Offen';

  @override
  String get grRecordThisDelivery => 'Diese Lieferung';

  @override
  String grRecordQuantityFor(String line) {
    return 'Erhaltene Menge für $line';
  }

  @override
  String get grRecordOverReceipt =>
      'Mehr als offen ist. Der Abgleich markiert dies als Mehrlieferung.';

  @override
  String get grRecordLinesHint =>
      'Lassen Sie eine Position leer, wenn sie nicht Teil dieser Lieferung war. Geben Sie 0 ein, wenn sie erwartet, aber nicht geliefert wurde.';

  @override
  String get grRecordNoPoLines =>
      'Diese Bestellung hat keine Positionen. Beschreiben Sie daher, was geliefert wurde.';

  @override
  String get grRecordAddLine => 'Position hinzufügen';

  @override
  String grRecordRemoveLine(int n) {
    return 'Position $n entfernen';
  }

  @override
  String grRecordLineDescription(int n) {
    return 'Beschreibung, Position $n';
  }

  @override
  String grRecordLineQuantity(int n) {
    return 'Erhaltene Menge, Position $n';
  }

  @override
  String get grRecordReceivedDate => 'Erhalten am';

  @override
  String get grRecordNumber => 'Lieferscheinnummer';

  @override
  String get grRecordNumberHint =>
      'Optional. Die Lieferschein- oder Packzettelnummer des Lieferanten.';

  @override
  String grRecordNumberPlaceholder(String po) {
    return 'Leer: GR-$po-n';
  }

  @override
  String get grRecordSaving => 'Wird erfasst…';

  @override
  String get grRecordSubmit => 'Wareneingang erfassen';

  @override
  String grRecordRecorded(String number) {
    return 'Wareneingang $number erfasst';
  }

  @override
  String get grRecordFailed => 'Wareneingang konnte nicht erfasst werden';

  @override
  String codedRefusalGoodsReceiptPoCancelled(String poNumber) {
    return 'Bestellung $poNumber ist storniert; dazu kann nichts erfasst werden.';
  }

  @override
  String codedRefusalGoodsReceiptNumberTaken(String grNumber) {
    return 'Ein Wareneingang mit der Nummer $grNumber existiert bereits.';
  }

  @override
  String get codedRefusalGoodsReceiptLineNotOnPo =>
      'Jede erhaltene Position muss eine Position dieser Bestellung sein.';

  @override
  String get codedRefusalGoodsReceiptLineDuplicated =>
      'Eine Bestellposition darf auf einem Wareneingang nur einmal vorkommen.';

  @override
  String get codedRefusalGoodsReceiptLineRequired =>
      'Beschreiben Sie für jede Position, was geliefert wurde.';

  @override
  String get codedRefusalGoodsReceiptNothingReceived =>
      'Ein Wareneingang muss mindestens eine erhaltene Einheit erfassen.';

  @override
  String get codedRefusalGoodsReceiptIdempotencyReused =>
      'Diese Anfrage wurde bereits für eine andere Bestellung verwendet. Öffnen Sie das Formular erneut und versuchen Sie es noch einmal.';

  @override
  String get grRecordSegregationNote =>
      'Funktionstrennung: Sobald Sie diesen Wareneingang erfassen, können Sie keine Rechnung zu dieser Bestellung freigeben, und ein Wareneingang, den Sie nach einer Freigabe erfassen, gibt diese Rechnung nicht frei.';

  @override
  String get grRecordReceiveLines =>
      'Geben Sie für mindestens eine Position eine Menge ein';

  @override
  String get listShowingSavedCopy =>
      'Gespeicherte Kopie wird angezeigt — Server nicht erreichbar. Tippen Sie auf „Erneut versuchen“.';

  @override
  String get listRefreshFailed =>
      'Aktualisierung fehlgeschlagen — die zuletzt geladene Liste wird angezeigt. Tippen Sie auf „Erneut versuchen“.';

  @override
  String exceptionsLoadErrorPrefix(String error) {
    return 'Ausnahmen konnten nicht geladen werden: $error';
  }

  @override
  String contractsLoadErrorPrefix(String error) {
    return 'Verträge konnten nicht geladen werden: $error';
  }

  @override
  String get errorNetworkUnreachable =>
      'Der Server ist nicht erreichbar. Prüfen Sie Ihre Verbindung und versuchen Sie es erneut.';

  @override
  String errorRequestFailed(int status) {
    return 'Der Server konnte die Anfrage nicht abschließen (HTTP $status).';
  }

  @override
  String get errorUnexpected =>
      'Etwas ist schiefgelaufen. Bitte versuchen Sie es erneut.';

  @override
  String payRunCreated(int count, String amount, String cfo) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other:
          'Zahlungslauf mit $count Zahlungen über $amount erstellt. Vor der Ausführung ist eine CFO-Freigabe erforderlich.',
      one:
          'Zahlungslauf mit $count Zahlung über $amount erstellt. Vor der Ausführung ist eine CFO-Freigabe erforderlich.',
    );
    String _temp1 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Zahlungslauf mit $count Zahlungen über $amount erstellt.',
      one: 'Zahlungslauf mit $count Zahlung über $amount erstellt.',
    );
    String _temp2 = intl.Intl.selectLogic(cfo, {
      'required': '$_temp0',
      'other': '$_temp1',
    });
    return '$_temp2';
  }

  @override
  String payRunCreatedPlain(String cfo) {
    String _temp0 = intl.Intl.selectLogic(cfo, {
      'required': 'Zahlungslauf erstellt. Vor der Ausführung ist eine CFO-Freigabe erforderlich.',
      'other': 'Zahlungslauf erstellt.',
    });
    return '$_temp0';
  }

  @override
  String get payRunApproved => 'Lauf vom CFO freigegeben';

  @override
  String payRunExecuted(
    String provider,
    int completed,
    int inFlight,
    int failed,
  ) {
    String _temp0 = intl.Intl.pluralLogic(
      completed,
      locale: localeName,
      other: '$completed abgeschlossen',
      one: '$completed abgeschlossen',
    );
    String _temp1 = intl.Intl.pluralLogic(
      inFlight,
      locale: localeName,
      other: '$inFlight in Bearbeitung',
      one: '$inFlight in Bearbeitung',
    );
    String _temp2 = intl.Intl.pluralLogic(
      failed,
      locale: localeName,
      other: '$failed fehlgeschlagen',
      one: '$failed fehlgeschlagen',
    );
    return 'Zahlungslauf über $provider ausgeführt: $_temp0, $_temp1, $_temp2.';
  }

  @override
  String get payRunExecutedPlain => 'Zahlungslauf ausgeführt.';

  @override
  String payRunExecutedCards(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count virtuelle Karten ausgestellt.',
      one: '$count virtuelle Karte ausgestellt.',
    );
    return '$_temp0';
  }

  @override
  String payRunCancelled(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other:
          'Entwurfslauf storniert; $count Rechnungen zurück in der Warteschlange.',
      one:
          'Entwurfslauf storniert; $count Rechnung zurück in der Warteschlange.',
    );
    return '$_temp0';
  }

  @override
  String get payRunCancelledPlain => 'Zahlungslauf storniert.';

  @override
  String vendorSyncSummary(int created, int updated, int unchanged) {
    String _temp0 = intl.Intl.pluralLogic(
      created,
      locale: localeName,
      other: '$created neu',
      one: '$created neu',
    );
    String _temp1 = intl.Intl.pluralLogic(
      updated,
      locale: localeName,
      other: '$updated aktualisiert',
      one: '$updated aktualisiert',
    );
    String _temp2 = intl.Intl.pluralLogic(
      unchanged,
      locale: localeName,
      other: '$unchanged unverändert',
      one: '$unchanged unverändert',
    );
    return 'Synchronisiert: $_temp0, $_temp1, $_temp2.';
  }

  @override
  String get vendorSyncComplete => 'ERP-Synchronisierung abgeschlossen.';

  @override
  String vendorSyncNotLinked(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other:
          '$count nicht verknüpft (der Name passt zu mehr als einem Lieferanten).',
      one:
          '$count nicht verknüpft (der Name passt zu mehr als einem Lieferanten).',
    );
    return '$_temp0';
  }

  @override
  String vendorSyncUnlinked(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other:
          '$count Verknüpfungen aufgehoben (unter einem anderen ERP-Unternehmen verknüpft).',
      one:
          '$count Verknüpfung aufgehoben (unter einem anderen ERP-Unternehmen verknüpft).',
    );
    return '$_temp0';
  }

  @override
  String vendorSyncRelinked(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other:
          '$count neu verknüpft (verknüpft, als dieses ERP-Unternehmen zuvor verbunden war).',
      one:
          '$count neu verknüpft (verknüpft, als dieses ERP-Unternehmen zuvor verbunden war).',
    );
    return '$_temp0';
  }

  @override
  String vendorSyncEmailStaged(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count E-Mail-Änderungen warten auf eine zweite Freigabe.',
      one: '$count E-Mail-Änderung wartet auf eine zweite Freigabe.',
    );
    return '$_temp0';
  }

  @override
  String vendorSyncEmailHeld(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other:
          '$count E-Mail-Adressen nicht geändert (eine andere Änderung wartet bereits, oder der ERP-Wert ist keine E-Mail-Adresse).',
      one:
          '$count E-Mail-Adresse nicht geändert (eine andere Änderung wartet bereits, oder der ERP-Wert ist keine E-Mail-Adresse).',
    );
    return '$_temp0';
  }

  @override
  String get authInvalidCredentials => 'Ungültige Anmeldedaten';

  @override
  String get authInvalidCode =>
      'Ungültiger oder abgelaufener Code. Bitte versuchen Sie es erneut.';

  @override
  String get authVerifyCodeFailed =>
      'Der Code konnte nicht überprüft werden. Bitte versuchen Sie es erneut.';

  @override
  String get authEmailCodeFailed =>
      'Der E-Mail-Code konnte nicht gesendet werden. Bitte versuchen Sie es erneut.';

  @override
  String exceptionsFilteredEmpty(String status) {
    String _temp0 = intl.Intl.selectLogic(status, {
      'open': 'Keine offenen Ausnahmen',
      'escalated': 'Keine eskalierten Ausnahmen',
      'resolved': 'Keine gelösten Ausnahmen',
      'dismissed': 'Keine verworfenen Ausnahmen',
      'other': 'Keine passenden Ausnahmen',
    });
    return '$_temp0';
  }

  @override
  String get contractsFilteredEmpty =>
      'Keine Verträge passen zu Ihrer Suche oder Ihrem Filter.';

  @override
  String get vendorsFilteredEmpty =>
      'Keine Lieferanten passen zu Ihrer Suche oder Ihrem Filter.';

  @override
  String get commonShowAll => 'Alle anzeigen';

  @override
  String get listLoadMore => 'Mehr laden';

  @override
  String listShowingCount(int shown, int total) {
    return '$shown von $total angezeigt';
  }

  @override
  String listShowingAll(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Alle $count angezeigt',
      one: 'Der einzige Eintrag wird angezeigt',
    );
    return '$_temp0';
  }

  @override
  String get listLoadMoreFailed =>
      'Weitere Einträge konnten nicht geladen werden.';

  @override
  String invoicesLoadErrorPrefix(String error) {
    return 'Rechnungen konnten nicht geladen werden: $error';
  }

  @override
  String approvalsLoadErrorPrefix(String error) {
    return 'Ausstehende Freigaben konnten nicht geladen werden: $error';
  }

  @override
  String get invoicesFilteredEmpty =>
      'Keine Rechnungen entsprechen diesen Filtern';

  @override
  String statusPillAnnounce(String label) {
    return 'Status: $label';
  }

  @override
  String get vendorStatusActive => 'Aktiv';

  @override
  String get vendorStatusUnverified => 'Nicht verifiziert';

  @override
  String get vendorStatusInactive => 'Inaktiv';

  @override
  String get vendorStatusRejected => 'Abgelehnt';

  @override
  String get contractStatusDraft => 'Entwurf';

  @override
  String get contractStatusActive => 'Aktiv';

  @override
  String get contractStatusExpired => 'Abgelaufen';

  @override
  String get contractStatusTerminated => 'Gekündigt';

  @override
  String get contractStatusCancelled => 'Storniert';

  @override
  String get contractTypePurchase => 'Einkauf';

  @override
  String get contractTypeService => 'Dienstleistung';

  @override
  String get contractTypeSubscription => 'Abonnement';

  @override
  String get contractTypeLease => 'Leasing';

  @override
  String get contractTypeSla => 'SLA';

  @override
  String get contractTypeMsa => 'Rahmenvertrag';

  @override
  String get contractTypeSow => 'Leistungsbeschreibung';

  @override
  String get contractTypeOther => 'Sonstige';

  @override
  String get exceptionStatusOpen => 'Offen';

  @override
  String get exceptionStatusEscalated => 'Eskaliert';

  @override
  String get exceptionStatusResolved => 'Gelöst';

  @override
  String get exceptionStatusDismissed => 'Verworfen';

  @override
  String get exceptionSeverityError => 'Fehler';

  @override
  String get exceptionSeverityWarning => 'Warnung';

  @override
  String get exceptionSeverityInfo => 'Info';

  @override
  String get vendorSourceErp => 'ERP';

  @override
  String get vendorSourceAi => 'KI';

  @override
  String get vendorSourceManual => 'Manuell';

  @override
  String get vendorSourceOther => 'Andere Quelle';

  @override
  String get notificationEventInvoiceAssigned => 'Rechnung zugewiesen';

  @override
  String get notificationEventInvoiceApproved => 'Rechnung genehmigt';

  @override
  String get notificationEventInvoiceRejected => 'Rechnung abgelehnt';

  @override
  String get notificationEventInvoicePaid => 'Rechnung bezahlt';

  @override
  String get notificationEventContractRenewalDue =>
      'Vertragsverlängerung fällig';

  @override
  String get notificationEventChatMessage => 'Neue Nachricht';

  @override
  String get notificationEventErpBillFlagged =>
      'Markierung einer bereits im Buchhaltungssystem gebuchten Rechnung';

  @override
  String get notificationEventOther => 'Benachrichtigung';

  @override
  String get notificationUnread => 'Ungelesen';

  @override
  String get relativeTimeJustNow => 'gerade eben';

  @override
  String relativeTimeMinutesAgo(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'vor $count Minuten',
      one: 'vor $count Minute',
    );
    return '$_temp0';
  }

  @override
  String relativeTimeHoursAgo(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'vor $count Stunden',
      one: 'vor $count Stunde',
    );
    return '$_temp0';
  }

  @override
  String relativeTimeDaysAgo(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'vor $count Tagen',
      one: 'vor $count Tag',
    );
    return '$_temp0';
  }

  @override
  String notificationBellUnread(int count) {
    return 'Benachrichtigungen, $count ungelesen';
  }

  @override
  String get cashFlowButtonLabel => 'Liquiditätsprognose';

  @override
  String get listRowSelected => 'Ausgewählt';

  @override
  String get listRowNotSelected => 'Nicht ausgewählt';

  @override
  String listRowInvoiceNumber(String number) {
    return 'Rechnung $number';
  }

  @override
  String listRowDue(String date) {
    return 'fällig am $date';
  }

  @override
  String listRowPastDue(String date) {
    return 'überfällig seit $date';
  }

  @override
  String listRowSeverity(String severity) {
    return 'Schweregrad $severity';
  }

  @override
  String get listRowOverdue => 'Überfällig';

  @override
  String listRowContractNumber(String number) {
    return 'Vertrag $number';
  }

  @override
  String listRowEnds(String date) {
    return 'endet am $date';
  }

  @override
  String listRowVendorCode(String code) {
    return 'Code $code';
  }

  @override
  String listRowVendorSource(String source) {
    return 'Quelle $source';
  }

  @override
  String listRowInvoiceCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count Rechnungen',
      one: '$count Rechnung',
    );
    return '$_temp0';
  }

  @override
  String listRowInvoiceCountShort(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count Rg.',
      one: '$count Rg.',
    );
    return '$_temp0';
  }

  @override
  String get legalAcceptTitle => 'Bedingungen und Datenschutz';

  @override
  String get legalAcceptHeading =>
      'Bitte prüfen Sie unsere aktualisierten Bedingungen';

  @override
  String get legalAcceptIntro =>
      'Um FeohLedger weiter zu nutzen, akzeptieren Sie die aktuellen Nutzungsbedingungen und die Datenschutzerklärung. Beide öffnen sich in Ihrem Browser.';

  @override
  String get legalTermsLink => 'Nutzungsbedingungen';

  @override
  String get legalPrivacyLink => 'Datenschutzerklärung';

  @override
  String get legalLinkHint => 'öffnet sich in Ihrem Browser';

  @override
  String get legalLinkFailed =>
      'Die Seite konnte nicht geöffnet werden. Rufen Sie sie stattdessen in einem Browser auf.';

  @override
  String get legalAcceptCheckbox =>
      'Ich habe die Nutzungsbedingungen und die Datenschutzerklärung gelesen und akzeptiere sie.';

  @override
  String get legalAcceptButton => 'Akzeptieren';

  @override
  String get legalAcceptSignOut => 'Abmelden';

  @override
  String get legalAcceptTickRequired =>
      'Setzen Sie das Häkchen, um die Nutzungsbedingungen und die Datenschutzerklärung zu akzeptieren.';

  @override
  String get legalAcceptAppOutdated =>
      'Diese App-Version zeigt ältere Nutzungsbedingungen oder eine ältere Datenschutzerklärung als die derzeit geltenden und kann Ihre Zustimmung daher nicht erfassen. Aktualisieren Sie die App über Ihren App Store oder stimmen Sie in der Web-App zu und melden Sie sich dann erneut an.';

  @override
  String invoiceDetailAssignedElsewhere(String name) {
    return 'Zugewiesen an $name – Sie können trotzdem als Genehmiger entscheiden.';
  }

  @override
  String get invoiceDetailAssignedElsewhereUnnamed =>
      'Einer Kollegin oder einem Kollegen zugewiesen – Sie können trotzdem als Genehmiger entscheiden.';

  @override
  String payQueueRescheduledFrom(String date) {
    return 'verschoben vom $date';
  }

  @override
  String get invoiceDetailVoidErp => 'Beleg im Buchhaltungssystem stornieren';

  @override
  String get invoiceDetailVoidErpTitle =>
      'Diesen Beleg im Buchhaltungssystem stornieren?';

  @override
  String get invoiceDetailVoidErpBody =>
      'FeohLedger storniert den Beleg im Buchhaltungssystem und setzt die Rechnung auf Genehmigt zurück, damit die Genehmigung zurückgezogen und korrigiert, die Rechnung erneut gesendet oder hier bezahlt werden kann. Ein Beleg, den das Buchhaltungssystem als bezahlt oder teilweise bezahlt zeigt, wird nicht storniert. Die Stornierung wird im Prüfprotokoll festgehalten.';

  @override
  String get invoiceDetailVoidErpReason => 'Warum stornieren Sie ihn?';

  @override
  String get invoiceDetailVoidErpConfirm => 'Beleg stornieren';

  @override
  String get invoiceDetailErpBillVoided =>
      'Beleg im Buchhaltungssystem storniert. Die Rechnung ist wieder genehmigt.';

  @override
  String get invoiceDetailErpBillVoidFailed =>
      'Der Beleg konnte im Buchhaltungssystem nicht storniert werden – bitte versuchen Sie es erneut';

  @override
  String get codedRefusalErpVoidNoBill =>
      'FeohLedger kennt für diese Rechnung keinen Beleg im Buchhaltungssystem, der storniert werden könnte.';

  @override
  String get codedRefusalErpVoidClaimed =>
      'FeohLedger bezahlt diese Rechnung bereits. Stornieren Sie zuerst diese Zahlung oder Karte.';

  @override
  String get codedRefusalErpVoidBillPaid =>
      'Das Buchhaltungssystem zeigt diesen Beleg als bezahlt oder teilweise bezahlt; eine Stornierung macht das nicht rückgängig. Kehren Sie die Zahlung zuerst im Buchhaltungssystem um.';

  @override
  String get codedRefusalErpVoidUnsupported =>
      'Das verbundene Buchhaltungssystem kann keinen Beleg aus FeohLedger stornieren. Stornieren Sie ihn dort.';

  @override
  String get codedRefusalErpVoidRejected =>
      'Das Buchhaltungssystem hat den Beleg nicht storniert. Prüfen Sie ihn im Buchhaltungssystem.';

  @override
  String get codedRefusalErpVoidFailed =>
      'Das Buchhaltungssystem war nicht erreichbar oder hat den Stand des Belegs nicht gemeldet. Nichts wurde geändert; versuchen Sie es erneut.';

  @override
  String get codedRefusalErpVoidUnconfirmed =>
      'Das Buchhaltungssystem hat die Stornierung nicht bestätigt. Prüfen Sie den Beleg im Buchhaltungssystem, bevor Sie es erneut versuchen.';

  @override
  String get codedRefusalErpVoidBillSettled =>
      'Das Buchhaltungssystem zeigt für diesen Beleg nichts mehr offen, aber keine Zahlung (eine Gutschrift oder Ausbuchung). Prüfen Sie ihn im Buchhaltungssystem.';

  @override
  String get codedRefusalErpVoidDraftOnly =>
      'Das verbundene Buchhaltungssystem kann einen Beleg aus FeohLedger nur stornieren, solange er dort ein Entwurf ist oder auf Genehmigung wartet. Kehren Sie diesen im Buchhaltungssystem um.';

  @override
  String get codedRefusalErpVoidBillChanged =>
      'Der Buchhaltungssystem-Beleg dieser Rechnung hat sich geändert, seit Sie sie geöffnet haben. Öffnen Sie die Rechnung erneut und prüfen Sie den Beleg noch einmal.';

  @override
  String codedRefusalApprovalChainConflict(String level) {
    return 'Funktionstrennung: Sie waren an der Erstellung dieser Rechnung beteiligt und sind Freigeber der Stufe „$level“, daher wird Ihre Freigabe dort abgelehnt, und es bleiben zu wenige Freigeber, um diese Stufe abzuschließen. Lehnen Sie die Rechnung ab, lassen Sie sie von jemandem neu erfassen, der dort kein Freigeber ist, und ändern Sie die Stufe in der Workflow-Definition für künftige Rechnungen.';
  }

  @override
  String get paymentStatusPendingCompliance => 'Compliance-Sperre';

  @override
  String get paymentFailureVoided => 'Storniert';

  @override
  String get paymentFailureComplianceDismissed => 'Compliance-Sperre verworfen';

  @override
  String get paymentFailureComplianceHold =>
      'Zur Compliance-Prüfung zurückgehalten';

  @override
  String get paymentFailureComplianceRefusal =>
      'Von der Compliance-Prüfung abgelehnt';

  @override
  String get paymentFailureAmountChanged =>
      'Der geschuldete Betrag hat sich vor dem Versand geändert';

  @override
  String get paymentFailureInvoiceChanged =>
      'Die Rechnung hat sich vor dem Versand geändert';

  @override
  String get paymentFailureInvoiceBlocked =>
      'Eine offene Ausnahme sperrt diese Rechnung';

  @override
  String get paymentFailureVendorNotActive => 'Der Lieferant ist nicht aktiv';

  @override
  String get paymentFailureErpBill =>
      'Die Rechnung im Buchhaltungssystem ist nicht offen';

  @override
  String get paymentFailurePayInErp =>
      'Diese Rechnung wird im Buchhaltungssystem bezahlt, nicht über FeohLedger';

  @override
  String get paymentFailureInternational =>
      'Die Auslandszahlung konnte nicht vorbereitet werden';

  @override
  String get paymentFailureNotConfigured =>
      'Der Zahlungsanbieter ist nicht eingerichtet';

  @override
  String get paymentFailurePayeeDetailsMissing =>
      'Für diese Zahlungsart fehlen die Zahlungsdaten des Lieferanten';

  @override
  String get paymentFailureCard =>
      'Die virtuelle Karte konnte nicht ausgestellt werden';

  @override
  String get paymentFailureDuplicateSuppressed =>
      'Als mögliches Duplikat gestoppt';

  @override
  String get paymentFailureProcessorNoAnswer =>
      'Der Zahlungsdienstleister hat sie nie bestätigt';

  @override
  String get paymentFailureProcessorError =>
      'Der Zahlungsdienstleister hat einen Fehler gemeldet';

  @override
  String get paymentFailureInternalError =>
      'Ein interner Fehler hat sie gestoppt';

  @override
  String get paymentFailureOther => 'Fehlgeschlagen (keine weiteren Angaben)';

  @override
  String get payRunStatusHeld => 'Zur Prüfung zurückgehalten';

  @override
  String payRunHeldSuffix(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count zur Compliance-Prüfung zurückgehalten',
      one: '$count zur Compliance-Prüfung zurückgehalten',
    );
    return ' • $_temp0';
  }

  @override
  String get notificationEventPaymentRunAwaitingCfo =>
      'Zahlungslauf wartet auf CFO-Freigabe';

  @override
  String get notificationEventPaymentRunCfoApproved =>
      'CFO hat Ihren Zahlungslauf freigegeben';

  @override
  String get notificationEventErasureExtensionUndelivered =>
      'Eine E-Mail zur Fristverlängerung hat eine Person nicht erreicht';

  @override
  String get notificationEventCashShortfallProjected =>
      'Prognostizierte Liquiditätslücke';

  @override
  String get notificationEventAiInvoiceUsage =>
      'Nutzung KI-gelesener Rechnungen';

  @override
  String get notificationEventErpConnectionExpiring =>
      'Verbindung zum Buchhaltungssystem muss erneuert werden';

  @override
  String get notificationEventErpCallQuota =>
      'API-Kontingent des Buchhaltungssystems verbraucht';

  @override
  String get notificationEventPartnerLinked =>
      'Ein Partner verwaltet jetzt diesen Arbeitsbereich';

  @override
  String get notificationEventErasureDeferred =>
      'Die Löschung einer Person wartet auf offene Datensätze';

  @override
  String get notificationEventApprovalsHandedOver =>
      'Freigaben in Workflows an den Inhaber übergeben';

  @override
  String get adminUsersRolesRequired => 'Wählen Sie mindestens eine Rolle.';

  @override
  String get stepUpTitle => 'Bestätigen Sie Ihre Identität';

  @override
  String get stepUpCodeLabel => 'Authenticator-Code';

  @override
  String get stepUpConfirm => 'Bestätigen';

  @override
  String get stepUpCancelled =>
      'Nicht gespeichert: Die Bestätigung mit dem zweiten Faktor wurde abgebrochen.';

  @override
  String get stepUpHintAdminRoleGrant =>
      'Die Rollen Admin, AP-Manager und CFO verleihen Befugnisse. Geben Sie einen aktuellen Code aus Ihrer Authenticator-App ein. Ist ein Passkey Ihr einziger zweiter Faktor, nehmen Sie diese Änderung in der Web-App vor.';

  @override
  String get codedRefusalSensitiveStepUpRequired =>
      'Bestätigen Sie einen aktuellen Code aus Ihrer Authenticator-App oder einen registrierten Passkey, um fortzufahren.';

  @override
  String get codedRefusalSensitiveStepUpFailed =>
      'Dieser Code oder Passkey konnte nicht bestätigt werden. Bestätigen Sie einen aktuellen Code aus Ihrer Authenticator-App oder einen registrierten Passkey, um fortzufahren.';

  @override
  String get codedRefusalSensitiveStepUpNoFactor =>
      'Diese Aktion erfordert einen zweiten Faktor. Richten Sie zuerst in Ihrem Profil eine Authenticator-App oder einen Passkey ein – ein Passwort allein kann sie nicht autorisieren.';

  @override
  String get codedRefusalSensitiveStepUpUnavailable =>
      'Diese Aktion erfordert die Zwei-Faktor-Authentifizierung, die in dieser Installation nicht aktiviert ist.';

  @override
  String get codedRefusalErasureReportBeingSent =>
      'Ein geplanter Bericht, der an diese Person geht, wird gerade versendet, deshalb wurde nichts gelöscht. Versuchen Sie es in ein paar Minuten erneut.';

  @override
  String codedRefusalOpenRecordsInvoices(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other:
          '$count unbezahlte Rechnungen, die sie erfasst, geändert oder genehmigt hat',
      one:
          '$count unbezahlte Rechnung, die sie erfasst, geändert oder genehmigt hat',
    );
    return '$_temp0';
  }

  @override
  String codedRefusalOpenRecordsReceiving(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other:
          '$count von ihr erfasste Wareneingänge zu noch nicht abgerechneten oder bezahlten Bestellungen',
      one:
          '$count von ihr erfasster Wareneingang zu einer noch nicht abgerechneten oder bezahlten Bestellung',
    );
    return '$_temp0';
  }

  @override
  String codedRefusalOpenRecordsQualityInspections(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other:
          '$count von ihr erfasste Qualitätsprüfungen zu noch nicht abgerechneter oder bezahlter Ware',
      one:
          '$count von ihr erfasste Qualitätsprüfung zu noch nicht abgerechneter oder bezahlter Ware',
    );
    return '$_temp0';
  }

  @override
  String codedRefusalOpenRecordsExceptions(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count offene Zahlungssperren, die ihre Aktionen ausgelöst haben',
      one: '$count offene Zahlungssperre, die ihre Aktion ausgelöst hat',
    );
    return '$_temp0';
  }

  @override
  String codedRefusalOpenRecordsApprovals(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count Rechnungen, die auf sie warten',
      one: '$count Rechnung, die auf sie wartet',
    );
    return '$_temp0';
  }

  @override
  String codedRefusalOpenRecordsApprovalSteps(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count Rechnungen mit einem Genehmigungsschritt dieser Person',
      one: '$count Rechnung mit einem Genehmigungsschritt dieser Person',
    );
    return '$_temp0';
  }

  @override
  String codedRefusalOpenRecordsWorkflowApprover(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other:
          '$count Genehmigungsworkflows, die sie selbst oder in einem Experiment nennen',
      one:
          '$count Genehmigungsworkflow, der sie selbst oder in einem Experiment nennt',
    );
    return '$_temp0';
  }

  @override
  String codedRefusalOpenRecordsPaymentRuns(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count nicht abgeschlossene Zahlungsläufe, die sie angelegt hat',
      one: '$count nicht abgeschlossener Zahlungslauf, den sie angelegt hat',
    );
    return '$_temp0';
  }

  @override
  String codedRefusalOpenRecordsExpenses(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other:
          '$count Spesenabrechnungen, die ihr gehören oder in denen sie eine Position erfasst hat und über die noch nicht entschieden ist',
      one:
          '$count Spesenabrechnung, die ihr gehört oder in der sie eine Position erfasst hat und über die noch nicht entschieden ist',
    );
    return '$_temp0';
  }

  @override
  String codedRefusalOpenRecordsExpensePreapprovals(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other:
          '$count eigene Anträge auf Vorabgenehmigung, über die noch nicht entschieden ist',
      one:
          '$count eigener Antrag auf Vorabgenehmigung, über den noch nicht entschieden ist',
    );
    return '$_temp0';
  }

  @override
  String codedRefusalOpenRecordsRequisitions(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other:
          '$count noch nicht genehmigte Bestellanforderungen, die sie gestellt oder bearbeitet hat',
      one:
          '$count noch nicht genehmigte Bestellanforderung, die sie gestellt oder bearbeitet hat',
    );
    return '$_temp0';
  }

  @override
  String codedRefusalOpenRecordsVendorChanges(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other:
          '$count von ihr veranlasste Bank- oder Steueränderungen von Lieferanten, die auf eine zweite Person warten',
      one:
          '$count von ihr veranlasste Bank- oder Steueränderung eines Lieferanten, die auf eine zweite Person wartet',
    );
    return '$_temp0';
  }

  @override
  String codedRefusalOpenRecordsVendorReviews(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count Sanktionsprüfungen, die auf eine zweite Person warten',
      one: '$count Sanktionsprüfung, die auf eine zweite Person wartet',
    );
    return '$_temp0';
  }

  @override
  String codedRefusalOpenRecordsPortalLogins(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count von ihr eingerichtete aktive Lieferantenportal-Zugänge',
      one: '$count von ihr eingerichteter aktiver Lieferantenportal-Zugang',
    );
    return '$_temp0';
  }

  @override
  String codedRefusalOpenRecordsRecurringTemplates(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other:
          '$count nicht beendete Vorlagen für wiederkehrende Rechnungen, die sie angelegt oder bearbeitet hat',
      one:
          '$count nicht beendete Vorlage für wiederkehrende Rechnungen, die sie angelegt oder bearbeitet hat',
    );
    return '$_temp0';
  }

  @override
  String codedRefusalOpenRecordsIntakeRequests(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other:
          '$count Bedarfsanfragen, die sie gestellt oder bearbeitet hat und die noch zu einer Bestellanforderung werden können',
      one:
          '$count Bedarfsanfrage, die sie gestellt oder bearbeitet hat und die noch zu einer Bestellanforderung werden kann',
    );
    return '$_temp0';
  }

  @override
  String codedRefusalErasureOpenRecords(String parts) {
    return 'Diese Person kann noch nicht gelöscht werden. Offene Vorgänge betreffen sie noch: $parts. Deaktivieren Sie sie jetzt, das beendet ihren Zugriff, und löschen Sie ihre Daten, sobald diese Vorgänge abgeschlossen sind.';
  }

  @override
  String get codedRefusalErasureOpenRecordsNoList =>
      'Diese Person kann noch nicht gelöscht werden: Offene Vorgänge betreffen sie noch. Deaktivieren Sie sie jetzt, das beendet ihren Zugriff, und löschen Sie ihre Daten, sobald diese Vorgänge abgeschlossen sind.';

  @override
  String codedRefusalUserDeleteOpenRecords(String parts) {
    return 'Diese Person kann noch nicht entfernt werden. Offene Vorgänge betreffen sie noch: $parts. Deaktivieren Sie sie stattdessen, das beendet ihren Zugriff und erhält ihren Verlauf, und entfernen Sie sie, sobald diese Vorgänge abgeschlossen sind.';
  }

  @override
  String get codedRefusalUserDeleteOpenRecordsNoList =>
      'Diese Person kann noch nicht entfernt werden: Offene Vorgänge betreffen sie noch. Deaktivieren Sie sie stattdessen, das beendet ihren Zugriff und erhält ihren Verlauf, und entfernen Sie sie, sobald diese Vorgänge abgeschlossen sind.';

  @override
  String get codedRefusalMembershipLeaveOpenRecords =>
      'Sie können diesen Workspace noch nicht verlassen: Offene Vorgänge betreffen Sie hier noch (unbezahlte Rechnungen, Genehmigungen, Zahlungsläufe oder Prüfungen, die auf eine zweite Person warten), und eine Sperre auf Ihren eigenen Vorgängen können Sie nicht selbst aufheben. Wenden Sie sich an einen Admin: Er kann Sie jetzt deaktivieren, das beendet Ihren Zugriff, oder Sie mit einer dokumentierten Begründung aus dem Workspace entfernen. Andernfalls verlassen Sie ihn, sobald diese Vorgänge abgeschlossen sind.';

  @override
  String get updateAvailableTitle => 'Eine neue Version ist verfügbar';

  @override
  String updateAvailableMessage(String version) {
    return 'Version $version von FeohLedger steht zum Herunterladen bereit.';
  }

  @override
  String get updateAvailableLater => 'Später';

  @override
  String get updateAvailableDownload => 'Herunterladen';

  @override
  String updateAvailableDownloadLabel(String version) {
    return 'Version $version herunterladen';
  }

  @override
  String get navHome => 'Start';

  @override
  String get navMore => 'Mehr';

  @override
  String get approvalsSegmentToApprove => 'Zur Freigabe';

  @override
  String get approvalsSegmentExceptions => 'Ausnahmen';

  @override
  String get payTabHistory => 'Verlauf';

  @override
  String get moreSectionLookUp => 'Nachschlagen';

  @override
  String get moreSectionReceiving => 'Wareneingang';

  @override
  String get moreSectionSetUp => 'Diesen Arbeitsbereich einrichten';

  @override
  String get moreSectionYou => 'Persönlich';

  @override
  String get moreInspections => 'Qualitätsprüfungen';

  @override
  String get moreRecordGoodsReceipt => 'Wareneingang erfassen';

  @override
  String get moreUsers => 'Benutzer';

  @override
  String get moreWorkspaceSettings => 'Arbeitsbereich-Einstellungen';

  @override
  String get moreApprovalWorkflows => 'Freigabe-Workflows';

  @override
  String get moreAdaptiveRules => 'Adaptive Regeln';

  @override
  String approvalsBadgeToApprove(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count Rechnungen zur Freigabe',
      one: '1 Rechnung zur Freigabe',
      zero: 'keine Rechnungen zur Freigabe',
    );
    return '$_temp0';
  }

  @override
  String approvalsBadgeExceptions(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count offene Ausnahmen',
      one: '1 offene Ausnahme',
      zero: 'keine offenen Ausnahmen',
    );
    return '$_temp0';
  }

  @override
  String approvalsBadgePair(String first, String second) {
    return '$first, $second';
  }

  @override
  String get homeSectionNeedsYou => 'Wartet auf Sie';

  @override
  String homeOverdueInvoices(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count Rechnungen überfällig',
      one: '1 Rechnung überfällig',
    );
    return '$_temp0';
  }

  @override
  String get homeToApproveDetail => 'Warten auf Ihre Entscheidung';

  @override
  String get homeExceptionsDetail => 'Warten auf Klärung';

  @override
  String get homeOverdueDetail => 'Fällig und noch nicht bezahlt';

  @override
  String homeToApproveTotal(String amount) {
    return 'Insgesamt $amount';
  }

  @override
  String homeToApproveTotalTwo(String first, String second) {
    return 'Insgesamt $first + $second';
  }

  @override
  String homeToApproveTotalMore(int count, String first, String second) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Insgesamt $first + $second + $count weitere Währungen',
      one: 'Insgesamt $first + $second + 1 weitere Währung',
    );
    return '$_temp0';
  }

  @override
  String homeExceptionsAllBlocking(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Jede hält eine Zahlung auf',
      one: 'Sie hält eine Zahlung auf',
    );
    return '$_temp0';
  }

  @override
  String homeExceptionsSomeBlocking(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count davon halten eine Zahlung auf',
      one: '1 davon hält eine Zahlung auf',
    );
    return '$_temp0';
  }

  @override
  String homeOverdueOldestDays(int days) {
    String _temp0 = intl.Intl.pluralLogic(
      days,
      locale: localeName,
      other: 'Die älteste ist $days Tage überfällig',
      one: 'Die älteste ist 1 Tag überfällig',
    );
    return '$_temp0';
  }

  @override
  String homeOverdueOnlyDays(int days) {
    String _temp0 = intl.Intl.pluralLogic(
      days,
      locale: localeName,
      other: 'Sie ist $days Tage überfällig',
      one: 'Sie ist 1 Tag überfällig',
    );
    return '$_temp0';
  }

  @override
  String get homeNothingNeedsYou => 'Gerade wartet nichts auf Sie.';

  @override
  String get homeNeedsYouUnchecked =>
      'Nicht alles konnte geprüft werden. Zum Aktualisieren nach unten ziehen.';

  @override
  String get homeSectionComingDue => 'Demnächst fällig';

  @override
  String get homeDueSoon => 'Fällig in den nächsten 7 Tagen';

  @override
  String get homeSectionAging => 'Offene Beträge nach Alter';

  @override
  String get homeAgingNotDue => 'Noch nicht fällig';

  @override
  String get homeAgingDays1to30 => '1 bis 30 Tage überfällig';

  @override
  String get homeAgingDays31to60 => '31 bis 60 Tage überfällig';

  @override
  String get homeAgingDays61to90 => '61 bis 90 Tage überfällig';

  @override
  String get homeAgingOver90 => 'Über 90 Tage überfällig';

  @override
  String homeAgingBarLabel(String bands) {
    return 'Offene Beträge nach Alter: $bands';
  }

  @override
  String get homeAgingNothingOwed => 'Derzeit ist nichts offen.';

  @override
  String get homeAllInvoices => 'Alle Rechnungen';

  @override
  String get homeTotalBilled => 'Rechnungssumme';

  @override
  String get homeTotalBilledDetail =>
      'Ohne abgelehnte, nicht lesbare und vermutlich doppelte Rechnungen';

  @override
  String get homeAllInvoicesDetail => 'Jeder Status, abgelehnte eingeschlossen';

  @override
  String homeAwaitingOthers(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count Rechnungen warten auf eine andere genehmigende Person',
      one: '1 Rechnung wartet auf eine andere genehmigende Person',
    );
    return '$_temp0';
  }

  @override
  String get homeAwaitingOthersDetail =>
      'In Prüfung, aber nicht Ihre Entscheidung';

  @override
  String homeAwaitingReview(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count Rechnungen warten auf Prüfung',
      one: '1 Rechnung wartet auf Prüfung',
    );
    return '$_temp0';
  }

  @override
  String get homeAwaitingReviewDetail => 'Bereit für die Genehmigung';

  @override
  String homeFailedInvoices(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count Rechnungen müssen korrigiert werden',
      one: '1 Rechnung muss korrigiert werden',
    );
    return '$_temp0';
  }

  @override
  String get homeFailedDetail => 'Konnte nicht gelesen oder übermittelt werden';

  @override
  String actionRowLabel(String title, String detail) {
    return '$title, $detail';
  }

  @override
  String totalRowLabel(String label, String count, String amount) {
    return '$label, $count, $amount';
  }

  @override
  String workspaceSwitchLabel(String name) {
    return '$name, Arbeitsbereich wechseln';
  }

  @override
  String get workspaceSheetTitle => 'Ihre Arbeitsbereiche';

  @override
  String get workspaceCurrentLabel => 'Aktueller Arbeitsbereich';

  @override
  String get workspaceOwnerBadge => 'Inhaber';

  @override
  String get workspaceLoadFailed =>
      'Ihre Arbeitsbereiche konnten nicht geladen werden.';

  @override
  String get workspaceEmpty => 'Keine Arbeitsbereiche vorhanden.';

  @override
  String get workspaceNoSignIn =>
      'Hier nicht zu öffnen: Dieser Arbeitsbereich hat keine Anmeldeadresse.';

  @override
  String workspaceSwitchRowLabel(String name) {
    return 'Zu $name wechseln';
  }

  @override
  String workspaceSwitchConfirmTitle(String name) {
    return 'Zu $name wechseln?';
  }

  @override
  String workspaceSwitchConfirmBody(String current) {
    return 'Sie werden auf diesem Telefon von $current abgemeldet und melden sich dann beim anderen Arbeitsbereich an.';
  }

  @override
  String get workspaceSwitchConfirmAction => 'Abmelden und wechseln';

  @override
  String get workspaceLookupNote =>
      'Ein Arbeitsbereich fehlt oder Sie kennen seinen Namen nicht? Wir senden die vollständige Liste an Ihre E-Mail-Adresse.';

  @override
  String get workspaceLookupLink => 'Meine Arbeitsbereiche per E-Mail senden';

  @override
  String get workspaceLookupHint => 'öffnet die Website';

  @override
  String get workspaceLookupFailed =>
      'Die Website konnte nicht geöffnet werden.';

  @override
  String loginWrongWorkspace(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Diese Anmeldung gehört zu diesen Arbeitsbereichen:',
      one: 'Diese Anmeldung gehört zu diesem Arbeitsbereich:',
    );
    return '$_temp0';
  }

  @override
  String get loginWrongWorkspaceHow =>
      'Geben Sie den ersten Teil der Anmeldeadresse oben in das Feld „Arbeitsbereich“ ein und melden Sie sich erneut an.';

  @override
  String loginUseWorkspace(String name) {
    return '$name verwenden';
  }

  @override
  String get sessionMembershipEnded =>
      'Sie sind kein Mitglied dieses Arbeitsbereichs mehr.';

  @override
  String get sessionAccountProofRequired =>
      'Dafür ist eine Anmeldung mit Ihrem eigenen Passwort nötig. Mit einer Sitzung über das Single Sign-on Ihres Unternehmens geht das nicht.';

  @override
  String loginWorkspaceFilled(String slug) {
    return 'Arbeitsbereich auf $slug gesetzt';
  }

  @override
  String get paymentsFilterNeedsUsdFigure => 'Ohne USD-Betrag';

  @override
  String get paymentsNeedsUsdFigureEmpty =>
      'Keine Zahlung benötigt einen US-Dollar-Betrag';

  @override
  String get paymentsUsdFigureRecord => 'USD-Betrag erfassen';

  @override
  String get paymentsUsdFigureCorrect => 'USD-Betrag korrigieren';

  @override
  String get paymentsUsdFigureUnavailable =>
      'Dieser Betrag kann derzeit nicht geändert werden.';

  @override
  String get usdFigureTitle => 'US-Dollar-Betrag für das 1099';

  @override
  String get usdFigureIntro =>
      'Diese Zahlung erfolgte nicht in US-Dollar. Geben Sie an, wie viel sie in Dollar ausmachte und welchen Kurs Sie verwendet haben. Es wird nichts für Sie umgerechnet.';

  @override
  String usdFigurePaid(String amount) {
    return 'Bezahlt: $amount';
  }

  @override
  String get usdFigureAmount => 'Betrag in US-Dollar';

  @override
  String get usdFigureSource => 'Kursquelle';

  @override
  String get usdFigureSourceHint =>
      'Woher der Kurs stammt, etwa von Ihrer Bank oder aus einem veröffentlichten Jahresdurchschnitt.';

  @override
  String get usdFigureAsOf => 'Kursdatum';

  @override
  String get usdFigureAsOfNotChosen => 'Datum wählen';

  @override
  String get usdFigureAmountInvalid =>
      'Geben Sie Dollar und Cent ein, mehr als null.';

  @override
  String get usdFigureSourceRequired => 'Geben Sie an, woher der Kurs stammt.';

  @override
  String get usdFigureDateInvalid =>
      'Geben Sie das Datum des Kurses ein, heute oder früher.';

  @override
  String get usdFigureSubmit => 'Betrag erfassen';

  @override
  String get usdFigureSaveCorrection => 'Korrektur speichern';

  @override
  String usdFigureConfirm(String amount) {
    return '$amount trotzdem speichern';
  }

  @override
  String get usdFigureFailed =>
      'Der US-Dollar-Betrag konnte nicht erfasst werden';

  @override
  String get usdFigureDone => 'US-Dollar-Betrag erfasst';

  @override
  String get codedRefusalUsdFigureNotCompleted =>
      'Ein US-Dollar-Betrag kann erst erfasst werden, wenn die Zahlung abgeschlossen ist.';

  @override
  String get codedRefusalUsdFigureEstablished =>
      'Diese Zahlung hat bereits einen US-Dollar-Betrag. Es ist nichts zu erfassen.';

  @override
  String get codedRefusalUsdFigureEstablishedSourceAmount =>
      'Diese Zahlung hat bereits ihren US-Dollar-Betrag: den beim Senden abgebuchten Betrag. Es ist nichts zu erfassen.';

  @override
  String get codedRefusalUsdFigureEstablishedInvoiceCurrency =>
      'Diese Zahlung erfolgte in US-Dollar, ihr eigener Betrag gilt also. Es ist nichts zu erfassen.';

  @override
  String get codedRefusalUsdFigureAsOfFuture =>
      'Das Datum des Kurses darf nicht in der Zukunft liegen. Geben Sie das Datum ein, für das der Kurs gilt.';

  @override
  String codedRefusalUsdFigureAsOfOutOfRange(String earliest, String latest) {
    return 'Geben Sie für diese Zahlung ein Kursdatum vom $earliest bis zum $latest ein.';
  }

  @override
  String codedRefusalUsdFigureYearFiled(String year) {
    return 'Die 1099 für $year wurden eingereicht, daher kann der US-Dollar-Betrag dieser Zahlung nicht mehr geändert werden. Eine Korrektur erfordert jetzt ein berichtigtes 1099, das hier nicht eingereicht werden kann.';
  }

  @override
  String codedRefusalUsdFigureFilingInProgress(String year) {
    return 'Die 1099 für $year werden gerade eingereicht. Versuchen Sie es erneut, sobald die Einreichung abgeschlossen ist.';
  }

  @override
  String codedRefusalUsdFigureImplausible(
    String rate,
    String date,
    String expected,
  ) {
    return 'Bei einem Kurs von $rate am $date ergibt diese Zahlung etwa $expected, weit entfernt vom eingegebenen Betrag. Prüfen Sie den Betrag oder speichern Sie ihn trotzdem, wenn er stimmt.';
  }

  @override
  String get codedRefusalUsdFigureImplausibleNoFigures =>
      'Dieser Betrag weicht stark von dem ab, was der Wechselkurs für dieses Datum ergibt. Prüfen Sie den Betrag oder speichern Sie ihn trotzdem, wenn er stimmt.';

  @override
  String get accountEmailHeading => 'E-Mail-Adresse';

  @override
  String get accountEmailHint =>
      'Mit dieser Adresse melden Sie sich in jedem Workspace an. Um sie zu ändern, bestätigen Sie zuerst von der neuen Adresse aus.';

  @override
  String get accountEmailChange => 'Adresse ändern';

  @override
  String get accountEmailAgain => 'Andere Adresse verwenden';

  @override
  String get accountEmailCancel => 'Änderung abbrechen';

  @override
  String get accountEmailCancelled => 'Die Änderung wurde abgebrochen';

  @override
  String get accountEmailCancelFailed =>
      'Die Änderung konnte nicht abgebrochen werden. Versuchen Sie es erneut.';

  @override
  String accountEmailPending(String email, String expires) {
    return 'Wir haben eine E-Mail an $email gesendet. Ihre Adresse ändert sich, wenn Sie dort vor $expires bestätigen.';
  }

  @override
  String get accountEmailLoadFailed =>
      'Ihre Adresseinstellungen konnten nicht geladen werden.';

  @override
  String get accountEmailNeedsProof =>
      'Um Ihre Adresse zu ändern, melden Sie sich mit Ihrem eigenen Passwort an, und mit Ihrem zweiten Faktor, falls Sie einen haben.';

  @override
  String get accountEmailManaged =>
      'Ihre Adresse kann hier nicht geändert werden. Ein Workspace, dem Sie angehören oder angehörten, erkennt Sie daran über Single Sign-On oder sein Verzeichnis. Wenden Sie sich an dessen Administrator.';

  @override
  String get accountEmailOwnershipOpen =>
      'Ihre Adresse kann nicht geändert werden, solange ein Eigentumsanspruch, ein Streitfall oder eine Einladung als Eigentümer offen ist, die Sie betrifft.';

  @override
  String get accountEmailDialogTitle => 'E-Mail-Adresse ändern';

  @override
  String get accountEmailDialogBody =>
      'Wir senden einen Link an die neue Adresse und informieren Ihre jetzige. Es ändert sich nichts, bis Sie den Link öffnen und bestätigen.';

  @override
  String get accountEmailNewLabel => 'Neue E-Mail-Adresse';

  @override
  String get accountEmailSend => 'Link senden';

  @override
  String get accountEmailSending => 'Wird gesendet…';

  @override
  String get accountEmailAddressInvalid =>
      'Geben Sie eine gültige E-Mail-Adresse ein.';

  @override
  String get accountEmailSameAddress =>
      'Das ist bereits die Adresse Ihres Kontos.';

  @override
  String get accountEmailUnavailable =>
      'Ihre Adresse konnte gerade nicht geändert werden. Es wurde nichts geändert. Versuchen Sie es erneut.';

  @override
  String get accountStepUpPassword =>
      'Bestätigen Sie, dass Sie es sind: Geben Sie Ihr Passwort ein.';

  @override
  String get accountStepUpBoth =>
      'Bestätigen Sie, dass Sie es sind: Geben Sie Ihr Passwort und einen aktuellen Code aus Ihrer Authenticator-App ein. Ist ein Passkey Ihr einziger zweiter Faktor, führen Sie dies in der Web-App durch.';

  @override
  String get accountStepUpCode =>
      'Bestätigen Sie, dass Sie es sind: Geben Sie einen aktuellen Code aus Ihrer Authenticator-App ein. Ist ein Passkey Ihr einziger zweiter Faktor, führen Sie dies in der Web-App durch.';

  @override
  String get accountStepUpFailed =>
      'Dieses Passwort oder dieser Code wurde nicht akzeptiert. Prüfen Sie die Eingabe und versuchen Sie es erneut.';

  @override
  String get accountStepUpRateLimited =>
      'Zu viele Versuche. Warten Sie eine Weile und versuchen Sie es dann erneut.';

  @override
  String accountStepUpRateLimitedMinutes(int minutes) {
    String _temp0 = intl.Intl.pluralLogic(
      minutes,
      locale: localeName,
      other: '$minutes Minuten',
      one: '$minutes Minute',
    );
    return 'Zu viele Versuche. Warten Sie $_temp0 und versuchen Sie es dann erneut.';
  }

  @override
  String get notificationOnWeb => 'In der Web-App öffnen';

  @override
  String get notificationNoAccess => 'Ihre Rolle kann dies nicht öffnen';

  @override
  String get notificationMarkRead => 'Als gelesen markieren';

  @override
  String notificationMarkReadNamed(String title) {
    return 'Als gelesen markieren: $title';
  }

  @override
  String get notificationMarkReadFailed =>
      'Markieren als gelesen fehlgeschlagen';

  @override
  String get notificationMarkedRead => 'Als gelesen markiert';
}
