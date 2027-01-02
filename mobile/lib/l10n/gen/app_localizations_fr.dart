// ignore_for_file: deprecated_member_use

// ignore: unused_import
import 'package:intl/intl.dart' as intl;

import 'app_localizations.dart';

// ignore_for_file: type=lint

/// The translations for French (`fr`).
class AppLocalizationsFr extends AppLocalizations {
  AppLocalizationsFr([String locale = 'fr']) : super(locale);

  @override
  String get navInvoices => 'Factures';

  @override
  String get navContracts => 'Contrats';

  @override
  String get navApprovals => 'Valider';

  @override
  String get navVendors => 'Fournisseurs';

  @override
  String get navPay => 'Payer';

  @override
  String get navSettings => 'Paramètres';

  @override
  String get shellAppName => 'FeohLedger';

  @override
  String get commonSave => 'Enregistrer';

  @override
  String get commonSaving => 'Enregistrement…';

  @override
  String get commonCancel => 'Annuler';

  @override
  String get commonLoading => 'Chargement…';

  @override
  String get commonRetry => 'Réessayer';

  @override
  String get commonLoadErrorConnection =>
      'Impossible de joindre FeohLedger. Vérifiez votre connexion et appuyez sur Réessayer.';

  @override
  String get commonAll => 'Toutes';

  @override
  String get commonSearch => 'Rechercher';

  @override
  String get commonClear => 'Effacer';

  @override
  String get commonApply => 'Appliquer';

  @override
  String get commonClose => 'Fermer';

  @override
  String get settingsTitle => 'Paramètres';

  @override
  String get settingsWorkspace => 'Espace de travail';

  @override
  String get settingsWorkspaceNotSet => 'Non défini';

  @override
  String get settingsApiServer => 'Serveur API';

  @override
  String get settingsBiometricUnlock => 'Déverrouillage biométrique';

  @override
  String get settingsBiometricHint =>
      'Utiliser l’empreinte ou le visage pour déverrouiller';

  @override
  String get settingsSignOut => 'Se déconnecter';

  @override
  String get settingsLanguage => 'Langue';

  @override
  String get settingsLanguageHint =>
      'Choisissez la langue utilisée dans toute l’application. Votre choix est enregistré sur cet appareil.';

  @override
  String get settingsLanguageSystem => 'Paramètre du système';

  @override
  String get dashboardUpcoming => 'À venir';

  @override
  String get dashboardOverdue => 'En retard';

  @override
  String get dashboardTopVendors => 'Principaux fournisseurs';

  @override
  String get dashboardCachedBanner => 'Données en cache — serveur injoignable';

  @override
  String get dashboardLoadError =>
      'Impossible de charger le tableau de bord. Vérifiez votre connexion et appuyez sur Réessayer.';

  @override
  String get dashboardRefreshFailed =>
      'Actualisation impossible : voici les derniers chiffres chargés. Appuyez sur Réessayer.';

  @override
  String get dashboardOverview => 'Vue d’ensemble';

  @override
  String get dashboardEmpty =>
      'Aucune facture pour l’instant. Les factures capturées et importées apparaîtront ici.';

  @override
  String get dashboardTopVendorsEmpty =>
      'Aucune dépense fournisseur pour l’instant.';

  @override
  String dashboardInvoiceCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count factures',
      one: '$count facture',
    );
    return '$_temp0';
  }

  @override
  String get partialConversionCurrencyFallback => 'la devise de reporting';

  @override
  String dashboardKpiUnconverted(String label, int count, String currency) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count factures',
      one: '$count facture',
    );
    return '$label : partiel — $_temp0 sans taux de change vers $currency, comptabilisées à leur valeur faciale ; le total mélange donc les devises d’autant.';
  }

  @override
  String dashboardAgingUnconverted(int count, String currency) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count factures',
      one: '$count facture',
    );
    return 'Partiel : $_temp0 sans taux de change vers $currency, comptabilisées à leur valeur faciale — les tranches ci-dessous mélangent les devises d’autant.';
  }

  @override
  String dashboardTopVendorsUnconverted(int count, String currency) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count factures',
      one: '$count facture',
    );
    return 'Partiel : $_temp0 sans taux de change vers $currency, comptabilisées à leur valeur faciale — ces fournisseurs ne sont donc pas tous classés dans la même devise. Enregistrez le taux manquant avant de vous fier au classement.';
  }

  @override
  String dashboardVendorFaceValueCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count à valeur faciale',
      one: '$count à valeur faciale',
    );
    return '$_temp0';
  }

  @override
  String get invoicesSearchHint => 'Rechercher des factures…';

  @override
  String get invoicesSearchAria => 'Rechercher des factures';

  @override
  String get invoicesAdvancedSearch => 'Recherche avancée';

  @override
  String get invoicesAdvancedSearchActive =>
      'Recherche avancée, filtres actifs';

  @override
  String get invoicesCaptureInvoice => 'Capturer une facture';

  @override
  String get invoicesCaptureInvoiceLabel => 'Capturer une facture';

  @override
  String get invoicesEmpty => 'Aucune facture trouvée';

  @override
  String get invoicesFilterAll => 'Toutes';

  @override
  String get invoicesFilterNew => 'Nouvelles';

  @override
  String get invoicesFilterPending => 'En attente';

  @override
  String get invoicesFilterReview => 'Examen';

  @override
  String get invoicesFilterApproved => 'Approuvées';

  @override
  String get invoicesFilterRejected => 'Rejetées';

  @override
  String get invoicesFilterPaid => 'Payées';

  @override
  String get invoicesFilterOverdue => 'En retard';

  @override
  String get invoicesFilterFailed => 'Échouées';

  @override
  String get invoicesColInvoiceNumber => 'N° de facture';

  @override
  String get invoicesColVendor => 'Fournisseur';

  @override
  String get invoicesColAmount => 'Montant';

  @override
  String get invoicesColDueDate => 'Échéance';

  @override
  String get invoicesColStatus => 'Statut';

  @override
  String get notificationsTitle => 'Notifications';

  @override
  String get notificationsMarkAllRead => 'Tout marquer comme lu';

  @override
  String get notificationsMarkAllReadLabel =>
      'Marquer toutes les notifications comme lues';

  @override
  String get notificationsFilterUnread => 'Non lues';

  @override
  String get notificationsAllMarkedRead =>
      'Toutes les notifications marquées comme lues';

  @override
  String get notificationsCouldNotMarkAll =>
      'Impossible de tout marquer comme lu';

  @override
  String get notificationsEmptyUnread => 'Aucune notification non lue';

  @override
  String get notificationsEmpty => 'Aucune notification';

  @override
  String get notificationsNothingYet => 'Rien pour le moment';

  @override
  String notificationsLoadErrorPrefix(String error) {
    return 'Impossible de charger les notifications: $error';
  }

  @override
  String get vendorsTitle => 'Fournisseurs';

  @override
  String get vendorsSyncErp => 'Synchroniser depuis l\'ERP';

  @override
  String get vendorsSyncErpLabel =>
      'Synchroniser les fournisseurs depuis l\'ERP';

  @override
  String get vendorsSearchHint => 'Rechercher des fournisseurs…';

  @override
  String get vendorsFilterUnverified => 'Non vérifiés';

  @override
  String get vendorsFilterActive => 'Actifs';

  @override
  String get vendorsFilterInactive => 'Inactifs';

  @override
  String get vendorsFilterRejected => 'Rejetés';

  @override
  String get vendorsEmpty => 'Aucun fournisseur trouvé';

  @override
  String vendorsLoadErrorPrefix(String error) {
    return 'Impossible de charger les fournisseurs: $error';
  }

  @override
  String get vendorActionVerify => 'Vérifier';

  @override
  String get vendorActionReject => 'Rejeter';

  @override
  String get vendorUnverifiedLabel => 'Fournisseur non vérifié';

  @override
  String get vendorVerifyHint => 'Rendre éligible au paiement';

  @override
  String get vendorRejectHint => 'Marquer comme non valide / en double';

  @override
  String get vendorVerified => 'Fournisseur vérifié';

  @override
  String get vendorRejected => 'Fournisseur rejeté';

  @override
  String vendorRejectConfirmTitle(String name) {
    return 'Rejeter $name ?';
  }

  @override
  String vendorRejectConfirmBody(String name) {
    return '$name sera marqué comme rejeté. Toutes les cartes virtuelles actives émises à son nom seront annulées.';
  }

  @override
  String vendorCardsNotClosed(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other:
          '$count cartes virtuelles n’ont pas pu être annulées auprès du fournisseur de cartes et restent actives. Réessayez depuis l’application web.',
      one:
          '$count carte virtuelle n’a pas pu être annulée auprès du fournisseur de cartes et reste active. Réessayez depuis l’application web.',
    );
    return '$_temp0';
  }

  @override
  String vendorCardsRequireVoid(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other:
          '$count cartes virtuelles couvrent des paiements programmés et restent actives — annulez ces paiements pour les clôturer.',
      one:
          '$count carte virtuelle couvre un paiement programmé et reste active — annulez ce paiement pour la clôturer.',
    );
    return '$_temp0';
  }

  @override
  String get vendorActionFailed => 'Échec de l\'action';

  @override
  String vendorSyncFailed(String error) {
    return 'Échec de la synchronisation ERP : $error';
  }

  @override
  String get exceptionsFilterOpen => 'Ouvertes';

  @override
  String get exceptionsFilterEscalated => 'Escaladées';

  @override
  String get exceptionsFilterResolved => 'Résolues';

  @override
  String get exceptionsFilterDismissed => 'Ignorées';

  @override
  String get exceptionsEmpty => 'Aucune exception';

  @override
  String get exceptionsQueueClear =>
      'La file d\'attente des exceptions est vide';

  @override
  String get exceptionActionResolve => 'Résoudre';

  @override
  String get exceptionActionEscalate => 'Escalader';

  @override
  String get exceptionActionDismiss => 'Ignorer';

  @override
  String get exceptionResolved => 'Exception résolue';

  @override
  String get exceptionEscalated => 'Exception escaladée';

  @override
  String get exceptionDismissed => 'Exception ignorée';

  @override
  String get exceptionActionFailed => 'Échec de l\'action';

  @override
  String get paymentsEmpty => 'Aucun paiement';

  @override
  String paymentsLoadErrorPrefix(String error) {
    return 'Impossible de charger les paiements : $error';
  }

  @override
  String paymentsUsdReported(String amount) {
    return 'Montant en dollars US pour le 1099 : $amount';
  }

  @override
  String paymentsUsdRateSource(String source) {
    return 'Source du taux : $source';
  }

  @override
  String paymentsUsdRateDate(String date) {
    return 'Date du taux : $date';
  }

  @override
  String get paymentStatusPending => 'En attente';

  @override
  String get paymentStatusProcessing => 'En traitement';

  @override
  String get paymentStatusCompleted => 'Terminé';

  @override
  String get paymentStatusFailed => 'Échec';

  @override
  String get paymentStatusCancelled => 'Annulé';

  @override
  String get paymentStatusSubmitted => 'Soumis';

  @override
  String get paymentStatusVoided => 'Invalidé';

  @override
  String get approvalsAllCaughtUp => 'Tout est à jour !';

  @override
  String get approvalsNoneWaiting => 'Aucune facture en attente d\'approbation';

  @override
  String approvalsPendingCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count factures en attente',
      one: '$count facture en attente',
    );
    return '$_temp0';
  }

  @override
  String get approvalActionApprove => 'Approuver';

  @override
  String get approvalActionReject => 'Rejeter';

  @override
  String get approvalApproved => 'Facture approuvée';

  @override
  String get captureTitle => 'Capturer une facture';

  @override
  String get captureChange => 'Modifier';

  @override
  String get captureUpload => 'Téléverser';

  @override
  String get captureUploading => 'Téléversement…';

  @override
  String get captureEmptyPrompt =>
      'Prenez une photo, choisissez dans la galerie ou sélectionnez un fichier';

  @override
  String get captureCamera => 'Appareil photo';

  @override
  String get captureGallery => 'Galerie';

  @override
  String get captureChooseFile => 'Choisir un fichier';

  @override
  String get captureSupportedFormats => 'Prend en charge PDF, PNG, JPG et TIFF';

  @override
  String get captureUploadSuccess => 'Facture téléversée avec succès';

  @override
  String captureUploadFailedStatus(int status, String message) {
    return 'Échec du téléversement ($status) : $message';
  }

  @override
  String captureUploadFailed(String error) {
    return 'Échec du téléversement : $error';
  }

  @override
  String captureSelectedDocument(String name) {
    return 'Document sélectionné : $name';
  }

  @override
  String get capturePdfReady => 'Document PDF prêt à être téléversé';

  @override
  String get advSearchTitle => 'Recherche avancée';

  @override
  String get advSearchClose => 'Fermer la recherche avancée';

  @override
  String get advSearchVendor => 'Fournisseur';

  @override
  String get advSearchPoNumber => 'N° de commande';

  @override
  String get advSearchMinAmount => 'Montant min.';

  @override
  String get advSearchMaxAmount => 'Montant max.';

  @override
  String get advSearchDueFrom => 'Échéance à partir du';

  @override
  String get advSearchDueTo => 'Échéance jusqu\'au';

  @override
  String get advSearchAny => 'Toute';

  @override
  String get advSearchInvalidAmount =>
      'Saisissez un montant valide (par ex. 1000)';

  @override
  String get advSearchCurrency => 'Devise';

  @override
  String get advSearchInvalidCurrency =>
      'Saisissez un code de devise à trois lettres, par ex. USD ou KWD';

  @override
  String get advSearchMinMaxError =>
      'Le minimum ne doit pas dépasser le maximum';

  @override
  String advSearchClearField(String label) {
    return 'Effacer $label';
  }

  @override
  String advSearchDateFieldHint(String label, String value) {
    return '$label, actuellement $value. Appuyez deux fois pour modifier.';
  }

  @override
  String get invoiceDetailTitle => 'Détail de la facture';

  @override
  String get invoiceDetailEdit => 'Modifier';

  @override
  String get invoiceDetailEditLabel => 'Modifier la facture';

  @override
  String get invoiceDetailRetry => 'Réessayer';

  @override
  String invoiceDetailErrorPrefix(String error) {
    return 'Erreur : $error';
  }

  @override
  String get invoiceDetailNoChanges => 'Aucune modification à enregistrer';

  @override
  String get invoiceDetailUpdated => 'Facture mise à jour';

  @override
  String invoiceDetailUpdateFailed(String error) {
    return 'Impossible d\'enregistrer les modifications : $error';
  }

  @override
  String glChartRefusalForeign(int count, String codes) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Les comptes généraux',
      one: 'Le compte général',
    );
    String _temp1 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'appartiennent au',
      one: 'appartient au',
    );
    return '$_temp0 $codes $_temp1 plan comptable d\'une autre entité, pas à celui de cette facture.';
  }

  @override
  String glChartRefusalRetired(int count, String codes) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Les comptes généraux',
      one: 'Le compte général',
    );
    String _temp1 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'sont désactivés',
      one: 'est désactivé',
    );
    return '$_temp0 $codes $_temp1 dans le plan comptable de cette facture.';
  }

  @override
  String glChartRefusalUnknown(int count, String codes) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Les comptes généraux',
      one: 'Le compte général',
    );
    String _temp1 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'ne figurent pas',
      one: 'ne figure pas',
    );
    return '$_temp0 $codes $_temp1 dans le plan comptable de cette facture.';
  }

  @override
  String get glChartRefusalPick =>
      'Choisissez un compte dans le plan comptable propre à la facture : les comptes partagés plus ceux de son entité.';

  @override
  String get glChartRefusalPickActive =>
      'Choisissez un compte actif dans le plan comptable propre à la facture : les comptes partagés plus ceux de son entité.';

  @override
  String glChartRefusalOnLines(String reasons) {
    return 'Lignes de facture : $reasons';
  }

  @override
  String get codedRefusalApprovalSegregation =>
      'Vous avez créé ou modifié cette facture : une autre personne doit donc l\'approuver.';

  @override
  String get codedRefusalApprovalSoleUser =>
      'Vous êtes la seule personne de cet espace de travail : personne d\'autre ne peut encore l\'approuver. Invitez une deuxième personne à approuver, ou désactivez la séparation des tâches dans l\'étape d\'approbation (sur le web).';

  @override
  String codedRefusalApprovalNamedOthers(int n) {
    String _temp0 = intl.Intl.pluralLogic(
      n,
      locale: localeName,
      other: '$n autres approbateurs désignés peuvent l\'approuver.',
      one: '$n autre approbateur désigné peut l\'approuver.',
    );
    return '$_temp0';
  }

  @override
  String get codedRefusalApprovalNoNamedOthers =>
      'Aucun des autres approbateurs désignés ne peut l\'approuver non plus. Demandez à un administrateur de modifier l\'étape d\'approbation.';

  @override
  String get approvalRecordedPartial =>
      'Votre approbation est enregistrée. Cette facture a encore besoin d\'autres approbations avant d\'être approuvée.';

  @override
  String get approvalSwipeConfirmTitle => 'Approuver cette facture ?';

  @override
  String get approvalSwipeConfirmBody =>
      'Un glissement ne peut pas être annulé. Reprendre une approbation plus tard demande de la rappeler avec un motif.';

  @override
  String get settingsPushNotifications => 'Notifications push';

  @override
  String get settingsPushNotLive =>
      'Pas encore actif : FeohLedger n\'envoie pas encore de notifications push. Les nouvelles approbations et alertes apparaissent dans la cloche et arrivent par e-mail.';

  @override
  String get codedRefusalApprovalSegregationReceiver =>
      'Vous avez enregistré une réception de marchandises liée à cette facture : une autre personne doit donc l\'approuver.';

  @override
  String get codedRefusalApprovalSegregationInspector =>
      'Vous avez enregistré un contrôle qualité des marchandises liées à cette facture : une autre personne doit donc l\'approuver.';

  @override
  String get codedRefusalInvoiceStaleApproval =>
      'Cette facture a été modifiée après son chargement. Rechargez-la et vérifiez la version actuelle avant de l’approuver.';

  @override
  String get codedRefusalInvoiceCurrencyHasPayments =>
      'Un paiement est enregistré pour cette facture, sa devise ne peut donc pas être modifiée : le paiement indique ce qui a été payé dans la devise actuelle de la facture.';

  @override
  String get codedRefusalInvoiceAmountsHavePayments =>
      'Un paiement est enregistré pour cette facture, ses montants et ses lignes ne peuvent donc pas être modifiés : le paiement indique ce qui a été payé pour elle. Corrigez-la par un avoir ou une nouvelle facture.';

  @override
  String get codedRefusalInvoicePayeeHasPayments =>
      'Un paiement est enregistré pour cette facture, son fournisseur, son adresse de règlement et son mode de paiement ne peuvent donc pas être modifiés : le paiement indique qui a été payé. Un autre bénéficiaire nécessite une nouvelle facture.';

  @override
  String get codedRefusalApprovalLevelReuse =>
      'Vous avez déjà approuvé un niveau de cette chaîne ; un autre approbateur est requis.';

  @override
  String codedRefusalApprovalSeatNeededLater(String level) {
    return 'Si vous approuvez ici, il ne restera pas assez d\'approbateurs pour le niveau ultérieur « $level », car une même personne ne peut approuver qu\'un seul niveau de cette chaîne. Une autre personne doit approuver ce niveau. Si personne d\'autre ne le peut, rejetez la facture et faites-la saisir à nouveau une fois les niveaux modifiés dans la définition du workflow.';
  }

  @override
  String codedRefusalApprovalWaitForEscalation(String level) {
    return 'N\'approuvez pas encore « $level ». La place d\'un autre approbateur à ce niveau ne pourra être prise qu\'une fois le niveau escaladé, et l\'escalade aura besoin de votre approbation. Une même personne ne peut approuver un niveau qu\'une seule fois : si vous approuvez maintenant, il restera trop peu d\'approbateurs. Attendez que le niveau ait été escaladé, puis approuvez.';
  }

  @override
  String codedRefusalWorkflowApprovalInvalid(int step, String field) {
    return 'Étape $step : la valeur de « $field » n’est pas valide.';
  }

  @override
  String codedRefusalWorkflowApprovalLevelInvalid(
    int step,
    int level,
    String field,
  ) {
    return 'Étape $step, niveau d’approbation $level : la valeur de « $field » n’est pas valide.';
  }

  @override
  String codedRefusalWorkflowApprovalReplaceSteps(String problem) {
    return '$problem Cette facture garde les étapes avec lesquelles elle a été saisie ; corriger le flux de travail ne les modifie pas. Une fois le flux de travail corrigé, un administrateur peut ouvrir cette facture sur le site web et choisir « Remplacer les étapes d\'approbation ».';
  }

  @override
  String get codedRefusalApprovalMaxUnusable =>
      'L\'étape d\'approbation a un montant maximal de facture inutilisable.';

  @override
  String codedRefusalWorkflowApprovalEnterAgain(String problem) {
    return '$problem Cette facture garde les étapes avec lesquelles elle a été saisie ; corriger le flux de travail ne les modifie pas. Une fois le flux de travail corrigé, supprimez la facture et saisissez-la à nouveau.';
  }

  @override
  String get codedRefusalApprovalNotNamedApprover =>
      'Vous n\'êtes pas un approbateur autorisé pour cette étape.';

  @override
  String codedRefusalApprovalMaxExceeded(String amount, String limit) {
    return 'Le montant de la facture $amount dépasse le maximum autorisé de $limit.';
  }

  @override
  String get codedRefusalApprovalMaxMisconfigured =>
      'L\'étape d\'approbation de ce workflow a un montant maximal de facture inutilisable. L\'approbation est bloquée jusqu\'à ce qu\'un administrateur corrige la définition du workflow.';

  @override
  String codedRefusalApprovalCfoRequired(String amount, String limit) {
    return 'Le montant de la facture $amount dépasse $limit. Approbation du CFO requise.';
  }

  @override
  String codedRefusalApprovalCfoRequiredUnknownLimit(String amount) {
    return 'Le montant de la facture $amount dépasse la limite configurée. Approbation du CFO requise.';
  }

  @override
  String codedRefusalApprovalCfoStructuringInexpressible(
    int days,
    String currency,
  ) {
    String _temp0 = intl.Intl.pluralLogic(
      days,
      locale: localeName,
      other: 'derniers $days jours',
      one: 'dernier $days jour',
    );
    return 'Une autre facture de ce fournisseur ($_temp0) n\'a pas pu être exprimée en $currency, la devise de la limite ; le total cumulé de ce fournisseur ne peut donc pas être validé par rapport à celle-ci. Approbation du CFO requise.';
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
      other: 'derniers $days jours',
      one: 'dernier $days jour',
    );
    return 'Cette facture seule est sous le seuil, mais cumulée avec $recent d\'autres factures récentes de ce fournisseur ($_temp0), elle totalise $aggregate.';
  }

  @override
  String codedRefusalGateInexpressible(String currency) {
    return 'Cette facture n\'a pas pu être exprimée en $currency, la devise de la limite ; elle ne peut donc pas être validée par rapport à celle-ci.';
  }

  @override
  String codedRefusalGateMeasured(String measured, String currency) {
    return 'Mesuré à $measured — la limite est fixée en $currency.';
  }

  @override
  String get codedRefusalExceptionSegregationRaiser =>
      'Séparation des tâches : l\'utilisateur dont l\'action a déclenché cette exception ne peut pas aussi la résoudre. Escaladez-la ou demandez à un autre utilisateur de décider.';

  @override
  String get codedRefusalExceptionSegregationImplicated =>
      'Séparation des tâches : un utilisateur ayant participé à la création de cette facture ne peut pas résoudre une exception qui bloque son paiement. Escaladez-la ou demandez à un autre utilisateur de décider.';

  @override
  String get codedRefusalExceptionSegregationApprover =>
      'Séparation des tâches : un utilisateur ayant approuvé cette facture ne peut pas aussi lever son blocage de réception ou d\'inspection. Escaladez-la ou demandez à un autre utilisateur de décider.';

  @override
  String get invoiceDetailApproved => 'Facture approuvée';

  @override
  String get invoiceDetailApproveFailed =>
      'Impossible d\'approuver la facture — veuillez réessayer';

  @override
  String get invoiceDetailRejected => 'Facture rejetée';

  @override
  String get invoiceDetailRejectFailed =>
      'Impossible de rejeter la facture — veuillez réessayer';

  @override
  String get invoiceDetailRejectTitle => 'Rejeter la facture';

  @override
  String get invoiceDetailRejectReason => 'Motif';

  @override
  String get invoiceDetailReject => 'Rejeter';

  @override
  String get invoiceDetailRecall => 'Retirer l\'approbation';

  @override
  String get invoiceDetailRecallTitle => 'Retirer cette approbation ?';

  @override
  String get invoiceDetailRecallBody =>
      'La facture repasse en examen afin que ses montants puissent être corrigés, puis doit être approuvée de nouveau par toute la chaîne d\'approbation. La séparation des tâches vous comptera parmi les personnes impliquées dans cette facture, comme celle qui l\'a déposée. L\'approbation d\'origine reste dans la piste d\'audit.';

  @override
  String get invoiceDetailRecallNeedsNewSteps =>
      'Les étapes d\'approbation propres à cette facture sont illisibles. Une fois l\'approbation retirée, personne ne pourra l\'approuver tant qu\'un administrateur ne l\'aura pas ouverte sur le site web et choisi « Remplacer les étapes d\'approbation ».';

  @override
  String get invoiceDetailRecallReason => 'Pourquoi la retirez-vous ?';

  @override
  String get invoiceDetailRecalled =>
      'Approbation retirée. La facture est de nouveau en examen.';

  @override
  String get invoiceDetailRecallFailed =>
      'Impossible de retirer l\'approbation — veuillez réessayer';

  @override
  String get codedRefusalInvoiceNotRecallable =>
      'Seule une facture approuvée, ou dont l\'envoi au système comptable a échoué après l\'approbation, peut voir son approbation retirée.';

  @override
  String get codedRefusalInvoiceRecallInErp =>
      'Le système comptable détient peut-être déjà une facture fournisseur pour cette facture, et elle peut y être payée. Annulez-la d\'abord, depuis cette facture ou dans le système comptable ; son approbation pourra ensuite être retirée.';

  @override
  String get codedRefusalPaymentBlocksRecall =>
      'FeohLedger paie déjà cette facture : elle a un paiement actif. Annulez son lot de paiement ou le paiement avant de retirer l\'approbation.';

  @override
  String get codedRefusalCardBlocksRecall =>
      'Une carte virtuelle a été émise pour payer cette facture. Annulez la carte avant de retirer l\'approbation.';

  @override
  String get codedRefusalRecallPeppolTransmitted =>
      'Cette facture a déjà été envoyée via PEPPOL, et le destinataire détient le document approuvé. Émettez un avoir et envoyez une facture corrigée ; son approbation ne peut pas être retirée.';

  @override
  String get codedRefusalRecallMirrorUnsigned =>
      'Cette facture a été acheminée en intragroupe, et sa facture miroir dans l\'autre entité a repris les montants approuvés. Supprimez la facture miroir (elle n\'est pas encore approuvée), retirez ensuite cette approbation, puis acheminez à nouveau la facture une fois réapprouvée.';

  @override
  String get codedRefusalRecallMirrorProgressed =>
      'Cette facture a été acheminée en intragroupe, et sa facture miroir dans l\'autre entité y est déjà approuvée ou en cours de paiement. Corrigez les deux côtés par un avoir chacun ; cette approbation ne peut pas être retirée.';

  @override
  String get codedRefusalRecallIsMirror =>
      'Cette facture est une facture miroir intragroupe : ses montants sont copiés de la facture d\'origine de l\'autre entité. Supprimez cette facture miroir et corrigez la facture d\'origine, puis acheminez-la à nouveau.';

  @override
  String get codedRefusalRecallNoApproverRecaller =>
      'Cette facture ne peut pas être approuvée de nouveau sans votre approbation, et quiconque retire une approbation ne peut plus approuver la facture. Demandez à une autre personne pouvant approuver des factures de la retirer.';

  @override
  String get codedRefusalRecallNoApproverDeparted =>
      'Cette facture nécessite l’approbation de personnes qui ne peuvent plus approuver dans cet espace de travail ; personne ne pourrait donc l’approuver de nouveau. Rendez à l’une d’elles le droit d’approuver, ou supprimez la facture et saisissez-la à nouveau.';

  @override
  String get codedRefusalErpVoidInProgress =>
      'Cette facture est en cours d\'annulation dans le système comptable. Patientez quelques minutes, puis vérifiez de nouveau.';

  @override
  String get codedRefusalPaymentLockContended =>
      'Les paiements de cette facture ont changé pendant sa mise à jour. Rien n’a été enregistré. Réessayez.';

  @override
  String get codedRefusalPartnerCapabilityRequired =>
      'Cet espace de travail n\'a pas l\'accès partenaire. Un administrateur peut l\'activer sur le web, dans Paramètres de l\'organisation → Accès partenaire.';

  @override
  String get codedRefusalPartnerLinkingDisabled =>
      'La liaison avec un partenaire n\'est pas encore activée sur cette plateforme ; aucun code de liaison ne peut donc être généré. Contactez le support.';

  @override
  String invoicesBulkRejectTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count factures',
      one: '$count facture',
    );
    return 'Rejeter $_temp0';
  }

  @override
  String get commonDelete => 'Supprimer';

  @override
  String bulkSelectedCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count éléments sélectionnés',
      one: '$count élément sélectionné',
    );
    return '$_temp0';
  }

  @override
  String get bulkCancelSelection => 'Annuler la sélection';

  @override
  String get bulkSelectAll => 'Tout sélectionner';

  @override
  String get bulkActionExport => 'Exporter';

  @override
  String get bulkActionStatus => 'Statut';

  @override
  String bulkResultWithSkipped(String result, int skipped) {
    String _temp0 = intl.Intl.pluralLogic(
      skipped,
      locale: localeName,
      other: '$skipped éléments ignorés',
      one: '$skipped élément ignoré',
    );
    return '$result ($_temp0)';
  }

  @override
  String get bulkUnknownError => 'erreur inconnue';

  @override
  String get invoicesSelectMultiple => 'Sélection multiple';

  @override
  String get invoicesBulkDeleteTitle => 'Supprimer les factures ?';

  @override
  String invoicesBulkDeleteBody(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Supprimer définitivement $count factures sélectionnées ?',
      one: 'Supprimer définitivement $count facture sélectionnée ?',
    );
    return '$_temp0 Les factures déjà payées ou envoyées au système comptable sont ignorées.';
  }

  @override
  String invoicesBulkDeleted(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count factures supprimées',
      one: '$count facture supprimée',
    );
    return '$_temp0';
  }

  @override
  String invoicesBulkDeleteFailed(String error) {
    return 'Échec de la suppression groupée : $error';
  }

  @override
  String get invoicesBulkStatusSheetTitle => 'Changer le statut en…';

  @override
  String invoicesBulkMoved(int count, String status) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count factures passées au statut « $status »',
      one: '$count facture passée au statut « $status »',
    );
    return '$_temp0';
  }

  @override
  String invoicesBulkStatusFailed(String error) {
    return 'Échec du changement de statut groupé : $error';
  }

  @override
  String get invoicesBulkExportSheetTitle => 'Exporter au format…';

  @override
  String get invoicesExportFormatCsv => 'CSV';

  @override
  String get invoicesExportFormatXml => 'XML';

  @override
  String invoicesBulkExportFailed(String error) {
    return 'Échec de l\'export : $error';
  }

  @override
  String invoicesBulkShareFailed(String error) {
    return 'Impossible d\'ouvrir la feuille de partage : $error';
  }

  @override
  String invoicesBulkExported(int count, String format) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count factures exportées au format $format',
      one: '$count facture exportée au format $format',
    );
    return '$_temp0';
  }

  @override
  String get exceptionsSelectMultiple => 'Sélectionner des exceptions';

  @override
  String exceptionsBulkResolved(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count exceptions résolues',
      one: '$count exception résolue',
    );
    return '$_temp0';
  }

  @override
  String exceptionsBulkDismissed(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count exceptions ignorées',
      one: '$count exception ignorée',
    );
    return '$_temp0';
  }

  @override
  String get invoiceStatusNew => 'Nouvelle';

  @override
  String get invoiceStatusPending => 'Extraction en cours';

  @override
  String get invoiceStatusReadyForReview => 'Prête à examiner';

  @override
  String get invoiceStatusApproved => 'Approuvée';

  @override
  String get invoiceStatusRejected => 'Rejetée';

  @override
  String get invoiceStatusSendingToErp => 'Envoi vers le système comptable';

  @override
  String get invoiceStatusSentToErp => 'Envoyée au système comptable';

  @override
  String get invoiceStatusPostedInErp => 'Comptabilisée';

  @override
  String get invoiceStatusPaymentScheduled => 'Paiement planifié';

  @override
  String get invoiceStatusPaid => 'Payée';

  @override
  String get invoiceStatusDone => 'Terminée';

  @override
  String get invoiceStatusFailed => 'Échouée';

  @override
  String get invoiceDetailApprove => 'Approuver';

  @override
  String get invoiceDetailUnknownVendor => 'Fournisseur inconnu';

  @override
  String get invoiceDetailFieldInvoiceNumber => 'N° de facture';

  @override
  String get invoiceDetailFieldPoNumber => 'N° de commande';

  @override
  String get invoiceDetailFieldCurrency => 'Devise';

  @override
  String get invoiceDetailFieldInvoiceDate => 'Date de facture';

  @override
  String get invoiceDetailFieldDueDate => 'Date d\'échéance';

  @override
  String get invoiceDetailFieldDescription => 'Description';

  @override
  String get invoiceDetailFieldGlAccount => 'Compte comptable';

  @override
  String get invoiceDetailFieldCreated => 'Créée';

  @override
  String get invoiceDetailActivity => 'Activité';

  @override
  String get invoiceDetailActivityError => 'Impossible de charger l\'activité';

  @override
  String get invoiceDetailFilePdfLabel =>
      'PDF de la facture. Appuyez deux fois pour afficher en plein écran.';

  @override
  String get invoiceDetailFileLabel =>
      'Fichier de la facture. Appuyez deux fois pour afficher en plein écran.';

  @override
  String get invoiceDetailTapToViewPdf => 'Appuyez pour afficher le PDF';

  @override
  String get invoiceDetailTapToViewFile => 'Appuyez pour afficher le fichier';

  @override
  String get invoiceEditTitle => 'Modifier la facture';

  @override
  String get invoiceEditClose => 'Fermer le formulaire de modification';

  @override
  String get invoiceEditVendor => 'Fournisseur';

  @override
  String get invoiceEditInvoiceNumber => 'N° de facture';

  @override
  String get invoiceEditAmount => 'Montant';

  @override
  String get invoiceEditPoNumber => 'N° de commande';

  @override
  String get invoiceEditGlAccount => 'Compte comptable';

  @override
  String get invoiceEditDescription => 'Description';

  @override
  String get invoiceEditDueDate => 'Date d\'échéance';

  @override
  String get invoiceEditNotSet => 'Non défini';

  @override
  String get invoiceEditInvalidAmount =>
      'Saisissez un montant valide (par ex. 1234,56)';

  @override
  String get invoiceEditClearDueDate => 'Effacer la date d\'échéance';

  @override
  String get invoiceEditLockedNotice =>
      'Approuvée — le bénéficiaire, le montant, le numéro de facture et le numéro de commande sont figés.';

  @override
  String get invoiceEditLockedNoticeRecall =>
      'Approuvée — le bénéficiaire, le montant, le numéro de facture et le numéro de commande sont figés. Pour les modifier, retirez l\'approbation, corrigez la facture puis faites-la approuver de nouveau.';

  @override
  String get invoiceEditLockedHelper => 'Figé après approbation';

  @override
  String get invoiceEditPaidNotice =>
      'Un paiement est enregistré pour cette facture : le fournisseur et le montant sont figés. Le compte général et la description restent modifiables.';

  @override
  String get invoiceEditPaidHelper => 'Figé : un paiement est enregistré';

  @override
  String invoiceEditDueDateHint(String value) {
    return 'Date d\'échéance, actuellement $value. Appuyez deux fois pour modifier.';
  }

  @override
  String get warningsSectionTitle => 'Avertissements et alertes de fraude';

  @override
  String get warningsPoMatchTitle => 'Rapprochement de commande';

  @override
  String get warningsSeverityError => 'Erreur';

  @override
  String get warningsSeverityWarning => 'Avertissement';

  @override
  String get warningsSeverityInfo => 'Info';

  @override
  String get warningsPoLabel => 'Commande';

  @override
  String warningsMatchLabel(String type) {
    return 'Rapprochement $type';
  }

  @override
  String warningsVarianceLabel(String value) {
    return '$value % d\'écart';
  }

  @override
  String get erpStatusTitle => 'Statut du système comptable';

  @override
  String get erpStatusReference => 'Référence du système comptable';

  @override
  String get erpStatusDocumentId => 'ID du document';

  @override
  String get erpStatusError => 'Erreur';

  @override
  String get erpStatusLastUpdate => 'Dernière mise à jour';

  @override
  String erpStatusActionBy(String action, String actor) {
    return '$action par $actor';
  }

  @override
  String get erpStatusStatus => 'Statut';

  @override
  String get erpStatusOpensInErp =>
      'ouvre la facture dans le système comptable';

  @override
  String get externalLinkOpenFailed => 'Impossible d\'ouvrir le lien';

  @override
  String get fileViewerPdfTitle => 'PDF de la facture';

  @override
  String get fileViewerImageTitle => 'Image de la facture';

  @override
  String get fileViewerPdfError => 'Impossible de charger le PDF';

  @override
  String get fileViewerImageError => 'Impossible de charger l\'image';

  @override
  String get fileViewerRetry => 'Réessayer';

  @override
  String get timelineNoActivity => 'Aucune activité pour l\'instant';

  @override
  String get payTitle => 'Payer';

  @override
  String get payTabQueue => 'À payer';

  @override
  String get payTabRuns => 'Lots';

  @override
  String get paySummaryTotalPaid => 'Total payé';

  @override
  String get paySummaryPending => 'En attente';

  @override
  String get paySummaryInQueue => 'Prêt à payer';

  @override
  String get paySummaryCardRebates => 'Remises sur carte';

  @override
  String paySummaryPaymentsSubtitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count paiements',
      one: '$count paiement',
    );
    return '$_temp0';
  }

  @override
  String get payQueueEmpty => 'Aucune facture en attente de paiement';

  @override
  String payQueueLoadErrorPrefix(String error) {
    return 'Impossible de charger la file de paiement : $error';
  }

  @override
  String payRunsLoadErrorPrefix(String error) {
    return 'Impossible de charger les lots de paiement : $error';
  }

  @override
  String payQueueDue(String date) {
    return 'Échéance $date';
  }

  @override
  String get payQueueNoDueDate => 'Aucune date d\'échéance';

  @override
  String payQueueDiscount(String amount) {
    return 'remise $amount';
  }

  @override
  String get payQueueOverdue => 'en retard';

  @override
  String get payQueueSelected => 'sélectionnée';

  @override
  String get payQueueBlockedDuplicate => 'Doublon possible — non résolu';

  @override
  String get payQueueBlockedFraudFlag => 'Signalement de fraude — non résolu';

  @override
  String get payQueueBlockedLineTotalMismatch =>
      'Les totaux des lignes ne concordent pas — non résolu';

  @override
  String get payQueueBlockedPaymentReconciliation =>
      'Paiement antérieur non rapproché — peut-être encore en cours';

  @override
  String get payQueueBlockedQualityHold =>
      'Blocage qualité — marchandises refusées ou inspection en attente';

  @override
  String get payQueueBlockedPoMismatch =>
      'Ne correspond pas au bon de commande — non résolu';

  @override
  String get payQueueBlockedVendorNotActive =>
      'Fournisseur non vérifié ou inactif — vérifiez d’abord le fournisseur';

  @override
  String get payQueueBlockedCurrencyUnknown =>
      'Aucune devise n\'est enregistrée sur cette facture — renseignez d\'abord sa devise';

  @override
  String get payQueueBlockedAppliedCreditMismatch =>
      'Un avoir imputé ne correspond plus au fournisseur ou à la devise de cette facture — corrigez d\'abord la facture';

  @override
  String get payQueueBlockedFullyCredited =>
      'Entièrement couverte par des avoirs — rien à payer';

  @override
  String get payQueueBlockedLiveVirtualCard =>
      'Une carte virtuelle active couvre cette facture — payez-la par carte';

  @override
  String get payQueueBlockedCardLeftByClosedPayment =>
      'Une carte active issue d\'un paiement antérieur annulé, échoué ou abandonné reste ouverte sur cette facture — clôturez-la sur le web (ou rapprochez-la, si elle a été utilisée) d\'abord';

  @override
  String get payQueueBlockedErpVoidInProgress =>
      'Sa facture est en cours d\'annulation dans le système comptable — attendez la fin de l\'annulation';

  @override
  String get payQueueBlockedGeneric =>
      'Une exception non résolue bloque le paiement';

  @override
  String payQueueBlockedAnnounce(String reason) {
    return 'ne peut pas être payée : $reason';
  }

  @override
  String payQueuePinnedMethod(String method) {
    return 'Payer par $method';
  }

  @override
  String payMethodLabel(String invoiceNumber) {
    return 'Mode de paiement pour $invoiceNumber';
  }

  @override
  String get payMethodAch => 'ACH';

  @override
  String get payMethodWire => 'Virement';

  @override
  String get payMethodCheck => 'Chèque';

  @override
  String get payMethodVirtualCard => 'Carte virtuelle';

  @override
  String paySelectedCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count factures sélectionnées',
      one: '$count facture sélectionnée',
    );
    return '$_temp0';
  }

  @override
  String get payClear => 'Effacer';

  @override
  String get payCreateRun => 'Créer un lot';

  @override
  String payCreateRunFailed(String error) {
    return 'Échec de la création du lot : $error';
  }

  @override
  String get payRunsEmpty => 'Aucun lot de paiement';

  @override
  String payRunSubtitle(int count, String date) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count paiements',
      one: '$count paiement',
    );
    return '$_temp0 • $date';
  }

  @override
  String get payRunCfoRequiredSuffix =>
      ' • Approbation du directeur financier requise';

  @override
  String payRunAnnounce(String amount, String status, String subtitle) {
    return 'Lot $amount, $status, $subtitle';
  }

  @override
  String get payRunActions => 'Actions du lot';

  @override
  String get payRunActionExecute => 'Exécuter';

  @override
  String get payRunActionCancel => 'Annuler';

  @override
  String get payRunActionApprove => 'Approuver en tant que directeur financier';

  @override
  String get payRunApproveTitle => 'Approuver le lot de paiement ?';

  @override
  String payRunApproveBody(String date, int count, String amount) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count paiements',
      one: '$count paiement',
    );
    return 'Validation du lot créé le $date — $_temp0 pour un total de $amount. Cela autorise l’exécution ; aucun fonds n’est déplacé.';
  }

  @override
  String get payRunApproveConfirm => 'Approuver';

  @override
  String payRunApproveFailed(String error) {
    return 'Échec de l’approbation : $error';
  }

  @override
  String get payRunCfoBlocked =>
      'Ce lot nécessite l\'approbation du directeur financier avant de pouvoir être exécuté.';

  @override
  String get payRunExecuteTitle => 'Exécuter le lot de paiement ?';

  @override
  String payRunExecuteBody(String amount) {
    return 'Cette action envoie $amount via le processeur de paiement configuré.';
  }

  @override
  String payRunExecuteFailed(String error) {
    return 'Échec de l\'exécution : $error';
  }

  @override
  String payRunCancelFailed(String error) {
    return 'Échec de l\'annulation : $error';
  }

  @override
  String get payRunStatusDraft => 'Brouillon';

  @override
  String get payRunStatusCompleted => 'Terminé';

  @override
  String get payRunStatusSubmitted => 'Soumis';

  @override
  String get payRunStatusPartial => 'Partiel';

  @override
  String get payRunStatusFailed => 'Échoué';

  @override
  String get payRunStatusCancelled => 'Annulé';

  @override
  String get payConfirmCancel => 'Annuler';

  @override
  String get payConfirmExecute => 'Exécuter';

  @override
  String get loginAppName => 'FeohLedger';

  @override
  String get loginTagline => 'La comptabilité fournisseurs, simplifiée';

  @override
  String get loginWorkspace => 'Espace de travail';

  @override
  String get loginWorkspaceHint => 'votreentreprise';

  @override
  String loginWorkspaceHelper(String address) {
    return 'La première partie de votre adresse web : $address';
  }

  @override
  String get loginWorkspaceHelperNoAddress =>
      'La première partie de l’adresse web de votre espace de travail';

  @override
  String get loginEmail => 'E-mail';

  @override
  String get loginPassword => 'Mot de passe';

  @override
  String get loginShowPassword => 'Afficher le mot de passe';

  @override
  String get loginHidePassword => 'Masquer le mot de passe';

  @override
  String get loginRequired => 'Obligatoire';

  @override
  String get loginSignIn => 'Se connecter';

  @override
  String get mfaTitle => 'Authentification à deux facteurs';

  @override
  String get mfaHeading => 'Vérifiez votre identité';

  @override
  String get mfaPromptEmail =>
      'Saisissez le code à 6 chiffres que nous vous avons envoyé par e-mail.';

  @override
  String get mfaPromptTotp =>
      'Saisissez le code à 6 chiffres de votre application d\'authentification.';

  @override
  String get mfaEnforcedNotice =>
      'Un espace de travail dont vous êtes membre exige une authentification à deux facteurs. Vérifiez maintenant avec un code par e-mail, puis terminez la configuration d\'une application d\'authentification dans l\'application web.';

  @override
  String get mfaCode => 'Code';

  @override
  String get mfaCodeRequired => 'Obligatoire';

  @override
  String get mfaCodeTooShort => 'Saisissez au moins 6 chiffres';

  @override
  String get mfaVerify => 'Vérifier';

  @override
  String get mfaSending => 'Envoi…';

  @override
  String get mfaResendEmailCode => 'Renvoyer le code par e-mail';

  @override
  String get mfaSendEmailCode => 'Envoyer le code par e-mail';

  @override
  String get mfaUseEmailInstead => 'Utiliser plutôt un code par e-mail';

  @override
  String get mfaUseAuthenticatorInstead =>
      'Utiliser plutôt l\'application d\'authentification';

  @override
  String get mfaEmailedAnnounce =>
      'Un code de connexion vous a été envoyé par e-mail.';

  @override
  String get adminUsersTitle => 'Gestion des utilisateurs';

  @override
  String get adminUsersSearchHint => 'Rechercher par nom ou e-mail';

  @override
  String get adminUsersEmpty => 'Aucun utilisateur trouvé';

  @override
  String get adminUsersLoadError => 'Impossible de charger les utilisateurs';

  @override
  String get adminUsersEditRoles => 'Modifier les rôles';

  @override
  String get adminUsersNoRoles => 'Aucun rôle';

  @override
  String get adminUsersDeactivate => 'Désactiver l\'utilisateur';

  @override
  String get adminUsersActivate => 'Activer l\'utilisateur';

  @override
  String get adminUsersCannotDeactivateSelf =>
      'Vous ne pouvez pas désactiver votre propre compte';

  @override
  String get adminUsersDeactivateHint =>
      'Les déconnecte et bloque la connexion';

  @override
  String get adminUsersActivateHint => 'Restaure l\'accès à la connexion';

  @override
  String get adminUsersRoleActive => 'actif';

  @override
  String get adminUsersRoleInactive => 'inactif';

  @override
  String get adminUsersInactiveBadge => 'Inactif';

  @override
  String adminUsersRolesUpdated(String name) {
    return 'Rôles mis à jour pour $name';
  }

  @override
  String adminUsersRolesUpdateFailed(String error) {
    return 'Échec de la mise à jour des rôles : $error';
  }

  @override
  String adminUsersActivated(String name) {
    return '$name activé';
  }

  @override
  String adminUsersDeactivated(String name) {
    return '$name désactivé';
  }

  @override
  String adminUsersUpdateFailed(String name, String error) {
    return 'Échec de la mise à jour de $name : $error';
  }

  @override
  String get adminUsersCreateUser => 'Créer un utilisateur';

  @override
  String get adminUsersCreateTitle => 'Nouvel utilisateur';

  @override
  String get adminUsersFieldFullName => 'Nom complet';

  @override
  String get adminUsersFieldEmail => 'E-mail';

  @override
  String get adminUsersFieldRoles => 'Rôles';

  @override
  String get adminUsersValidationNameRequired => 'Le nom complet est requis';

  @override
  String get adminUsersValidationEmailRequired => 'L\'e-mail est requis';

  @override
  String get adminUsersValidationEmailInvalid =>
      'Saisissez une adresse e-mail valide';

  @override
  String get adminUsersCreateSubmit => 'Créer';

  @override
  String get adminUsersCreating => 'Création…';

  @override
  String adminUsersInvited(String name, String email) {
    return '$name invité. Nous avons envoyé à $email un lien pour définir son mot de passe.';
  }

  @override
  String adminUsersCreateFailed(String error) {
    return 'Échec de la création de l\'utilisateur : $error';
  }

  @override
  String get adminUsersDelete => 'Supprimer l\'utilisateur';

  @override
  String get adminUsersDeleteHint => 'Supprime définitivement ce compte';

  @override
  String get adminUsersCannotDeleteSelf =>
      'Vous ne pouvez pas supprimer votre propre compte';

  @override
  String adminUsersDeleteConfirmTitle(String name) {
    return 'Supprimer $name ?';
  }

  @override
  String adminUsersDeleteConfirmBody(String name, String email) {
    return 'Cette action supprime définitivement $name ($email). Elle est irréversible.';
  }

  @override
  String adminUsersDeleted(String name) {
    return '$name supprimé';
  }

  @override
  String adminUsersDeleteFailed(String name, String error) {
    return 'Échec de la suppression de $name : $error';
  }

  @override
  String get orgSettingsTitle => 'Paramètres de l\'organisation';

  @override
  String get orgSettingsNoSettings => 'Aucun paramètre';

  @override
  String get orgSettingsLoadError => 'Impossible de charger les paramètres';

  @override
  String get orgSettingsSectionCompany => 'Entreprise';

  @override
  String get orgSettingsSectionInvoiceDefaults =>
      'Valeurs par défaut des factures';

  @override
  String get orgSettingsName => 'Nom de l\'organisation';

  @override
  String get orgSettingsAddress => 'Adresse';

  @override
  String get orgSettingsPhone => 'Téléphone';

  @override
  String get orgSettingsWebsite => 'Site web';

  @override
  String get orgSettingsTaxId => 'Numéro fiscal';

  @override
  String get orgSettingsCity => 'Ville';

  @override
  String get orgSettingsPostalCode => 'Code postal';

  @override
  String get orgSettingsCountryCode => 'Code pays';

  @override
  String get orgSettingsCountryCodeHelp =>
      'Deux lettres, par ex. FR ou BE. Figure comme acheteur sur les factures électroniques exportées.';

  @override
  String get orgSettingsCountryCodeInvalid =>
      'Saisissez un code pays à deux lettres, par ex. FR ou BE';

  @override
  String get orgSettingsContactEmail => 'E-mail de contact';

  @override
  String get orgSettingsEmailInvalid => 'Saisissez une adresse e-mail valide';

  @override
  String get orgSettingsCurrency => 'Devise par défaut';

  @override
  String get orgSettingsPaymentTerms => 'Conditions de paiement';

  @override
  String get orgSettingsNumberPrefix => 'Préfixe de numéro de facture';

  @override
  String get orgSettingsGlAccount => 'Compte général par défaut';

  @override
  String get orgSettingsCostCenter => 'Centre de coûts par défaut';

  @override
  String get orgSettingsSave => 'Enregistrer les modifications';

  @override
  String get orgSettingsSaving => 'Enregistrement…';

  @override
  String orgSettingsFieldRequired(String label) {
    return '$label est obligatoire';
  }

  @override
  String get orgSettingsSaved => 'Paramètres de l\'organisation enregistrés';

  @override
  String orgSettingsSaveFailed(String error) {
    return 'Échec de l\'enregistrement : $error';
  }

  @override
  String get workflowsTitle => 'Flux de travail';

  @override
  String get workflowsEmpty => 'Aucun flux de travail trouvé';

  @override
  String get workflowsLoadError => 'Impossible de charger les flux de travail';

  @override
  String get workflowsStatusActive => 'Actif';

  @override
  String get workflowsStatusInactive => 'Inactif';

  @override
  String get workflowsDefault => 'Par défaut';

  @override
  String workflowsStepCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count étapes',
      one: '$count étape',
    );
    return '$_temp0';
  }

  @override
  String get workflowDetailFallbackTitle => 'Flux de travail';

  @override
  String workflowDetailErrorPrefix(String error) {
    return 'Impossible de charger le flux de travail : $error';
  }

  @override
  String get workflowDetailNoSteps => 'Ce flux de travail n\'a aucune étape.';

  @override
  String get workflowDetailDefaultWorkflow => 'Flux de travail par défaut';

  @override
  String workflowDetailStepNumber(int number) {
    return 'Étape $number';
  }

  @override
  String get workflowDetailStepEnabled => 'Activé';

  @override
  String get workflowDetailStepDisabled => 'Désactivé';

  @override
  String workflowDetailApproverCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count approbateurs',
      one: '$count approbateur',
    );
    return '$_temp0';
  }

  @override
  String get workflowDetailStepNotRun => 'Non exécutée sur les factures';

  @override
  String get cashFlowTitle => 'Prévision de trésorerie';

  @override
  String cashFlowErrorPrefix(String error) {
    return 'Erreur : $error';
  }

  @override
  String cashFlowHorizonDays(int days) {
    return '$days jours';
  }

  @override
  String get cashFlowLowBalanceAlert => 'Alerte de solde faible';

  @override
  String cashFlowBreachSingle(
    String threshold,
    String period,
    String shortfall,
  ) {
    return 'Risque de passer sous le solde $threshold en $period (déficit $shortfall).';
  }

  @override
  String cashFlowBreachMultiple(int count, String period, String shortfall) {
    return '$count périodes risquent de passer sous le solde minimum. Pire : $period, déficit $shortfall.';
  }

  @override
  String get cashFlowMinimum => 'minimum';

  @override
  String get cashFlowOpeningBalance => 'Solde d’ouverture';

  @override
  String get cashFlowProjectedEnd => 'Fin prévue';

  @override
  String cashFlowProjectedEndSubtitle(int days) {
    return 'dans $days jours';
  }

  @override
  String get cashFlowCommittedOut => 'Sorties engagées';

  @override
  String get cashFlowCommittedSubtitle => 'engagements fermes';

  @override
  String get cashFlowPendingOut => 'Sorties en attente';

  @override
  String get cashFlowPendingSubtitle => 'pipeline en cours';

  @override
  String get cashFlowOpeningSourceProvider => 'synchronisé depuis la banque';

  @override
  String get cashFlowOpeningSourceSettings => 'solde enregistré';

  @override
  String get cashFlowOpeningSourceQuery => 'manuel';

  @override
  String get cashFlowOpeningSourceUnset => 'définir un solde';

  @override
  String get cashFlowProjectedOutflows => 'Sorties prévues';

  @override
  String get cashFlowNoOutflows => 'Aucune sortie prévue sur cet horizon.';

  @override
  String cashFlowInvoiceCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count factures',
      one: '$count facture',
    );
    return '$_temp0';
  }

  @override
  String cashFlowCommittedAmount(String amount) {
    return 'engagé $amount';
  }

  @override
  String cashFlowPendingAmount(String amount) {
    return 'en attente $amount';
  }

  @override
  String cashFlowOverdueAmount(String amount) {
    return 'en retard $amount';
  }

  @override
  String cashFlowOverdueSuffix(String amount) {
    return ', dont $amount déjà en retard';
  }

  @override
  String cashFlowForecastOverdue(int count, String amount) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count factures',
      one: '$count facture',
    );
    String _temp1 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'sont déjà échues',
      one: 'est déjà échue',
    );
    return '$_temp0 pour un total de $amount $_temp1. Ce montant est dû dès maintenant, il est donc compté dans la première période.';
  }

  @override
  String get cashFlowPosition => 'Position de trésorerie';

  @override
  String get cashFlowNoPosition =>
      'Aucune prévision de trésorerie pour cet horizon.';

  @override
  String cashFlowOutAmount(String amount) {
    return 'sortie $amount';
  }

  @override
  String cashFlowForecastRowLabel(
    String period,
    String scheduled,
    String committed,
    String pending,
    int count,
  ) {
    return '$period : prévu $scheduled, engagé $committed, en attente $pending, $count factures';
  }

  @override
  String cashFlowPositionRowLabel(
    String period,
    String opening,
    String outflow,
    String closing,
  ) {
    return '$period : ouverture $opening, sortie $outflow, clôture $closing';
  }

  @override
  String get cashFlowBelowThresholdSuffix => ', sous le seuil';

  @override
  String cashFlowLowBalanceAlertLabel(String message) {
    return 'Alerte de solde faible. $message';
  }

  @override
  String cashFlowForecastUnconverted(int count, String currency) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count factures',
      one: '$count facture',
    );
    return 'Partiel : $_temp0 sans taux de change vers $currency, comptabilisées à leur valeur faciale — ces sorties, ainsi que les totaux engagés et en attente ci-dessus, mélangent les devises d’autant.';
  }

  @override
  String cashFlowPositionUnconverted(int count, String currency) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count factures',
      one: '$count facture',
    );
    return 'Non converti : $_temp0 sans taux de change vers $currency, comptabilisées à leur valeur faciale — le solde courant ci-dessous et la fin prévue ci-dessus mélangent donc des devises. Enregistrez le taux manquant avant d’agir sur ces chiffres.';
  }

  @override
  String get contractsTitle => 'Contrats';

  @override
  String get contractsSearchHint => 'Rechercher des contrats…';

  @override
  String get contractsEmpty => 'Aucun contrat trouvé';

  @override
  String get contractsFilterDraft => 'Brouillon';

  @override
  String get contractsFilterActive => 'Actif';

  @override
  String get contractsFilterExpired => 'Expiré';

  @override
  String get contractsFilterTerminated => 'Résilié';

  @override
  String get contractsFilterCancelled => 'Annulé';

  @override
  String get contractDetailTitle => 'Détail du contrat';

  @override
  String contractDetailErrorPrefix(String error) {
    return 'Erreur : $error';
  }

  @override
  String get contractDetailUntitled => 'Contrat sans titre';

  @override
  String get contractDetailFieldContractNumber => 'N° de contrat';

  @override
  String get contractDetailFieldVendor => 'Fournisseur';

  @override
  String get contractDetailFieldType => 'Type';

  @override
  String get contractDetailFieldCurrency => 'Devise';

  @override
  String get contractDetailFieldSpendLimit => 'Plafond de dépenses';

  @override
  String get contractDetailNotToExceed => ' (à ne pas dépasser)';

  @override
  String get contractDetailFieldStartDate => 'Date de début';

  @override
  String get contractDetailFieldEndDate => 'Date de fin';

  @override
  String get contractDetailFieldSigned => 'Signé';

  @override
  String get contractDetailFieldAutoRenew => 'Renouvellement auto.';

  @override
  String get contractDetailYes => 'Oui';

  @override
  String get contractDetailNo => 'Non';

  @override
  String get contractDetailFieldRenewalTerm => 'Durée de renouvellement';

  @override
  String contractDetailRenewalTermMonths(int months) {
    return '$months mois';
  }

  @override
  String get contractDetailFieldRenewalNotice => 'Préavis de renouvellement';

  @override
  String contractDetailRenewalNoticeDays(int days) {
    return '$days jours';
  }

  @override
  String get contractDetailFieldPaymentTerms => 'Conditions de paiement';

  @override
  String get contractDetailFieldDescription => 'Description';

  @override
  String get contractDetailFieldCreated => 'Créé';

  @override
  String get contractDetailSectionSpend => 'Dépenses';

  @override
  String get contractDetailSectionLineItems => 'Lignes';

  @override
  String get contractDetailSpendInvoiced => 'Facturé';

  @override
  String contractDetailSpendInvoiceCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count factures',
      one: '$count facture',
    );
    return '$_temp0';
  }

  @override
  String get contractDetailSpendOverLimit => 'Dépassé';

  @override
  String get contractDetailSpendRemaining => 'Restant';

  @override
  String contractDetailSpendOfLimit(String limit) {
    return 'sur $limit';
  }

  @override
  String get contractDetailSpendNoLimit => 'aucun plafond défini';

  @override
  String get contractDetailLineItemFallback => 'Ligne';

  @override
  String contractDetailLineQty(String quantity) {
    return 'Qté $quantity';
  }

  @override
  String contractDetailLineUnitPrice(String price) {
    return '@ $price';
  }

  @override
  String contractDetailLineGl(String account) {
    return 'Compte $account';
  }

  @override
  String get contractActivate => 'Activer';

  @override
  String get contractActivated => 'Contrat activé';

  @override
  String get contractActivateFailed =>
      'Impossible d’activer le contrat — veuillez réessayer';

  @override
  String get contractTerminate => 'Résilier';

  @override
  String get contractTerminateTitle => 'Résilier le contrat';

  @override
  String get contractTerminateBody =>
      'Cela met fin au contrat de façon anticipée. Cette action est irréversible. Continuer ?';

  @override
  String get contractTerminated => 'Contrat résilié';

  @override
  String get contractTerminateFailed =>
      'Impossible de résilier le contrat — veuillez réessayer';

  @override
  String get contractCancel => 'Annuler le contrat';

  @override
  String get contractCancelTitle => 'Annuler le contrat';

  @override
  String get contractCancelBody =>
      'Cela retire le contrat — aucune autre facture ne pourra y être rapprochée. Cette action est irréversible. Continuer ?';

  @override
  String get contractCancelled => 'Contrat annulé';

  @override
  String get contractCancelFailed =>
      'Impossible d’annuler le contrat — veuillez réessayer';

  @override
  String get exceptionDetailTitle => 'Exception';

  @override
  String exceptionDetailErrorPrefix(String error) {
    return 'Impossible de charger l’exception : $error';
  }

  @override
  String get exceptionDetailOverdue => 'En retard';

  @override
  String get exceptionDetailSectionDescription => 'Description';

  @override
  String exceptionDetailPoRematch(String po, String erp, String date) {
    return 'Le bon de commande $po a changé dans $erp le $date et une nouvelle vérification concorde désormais. Examinez-le pour lever le blocage.';
  }

  @override
  String exceptionDetailPoRematchNoDate(String po, String erp) {
    return 'Le bon de commande $po a changé dans $erp et une nouvelle vérification concorde désormais. Examinez-le pour lever le blocage.';
  }

  @override
  String exceptionDetailPoRematchNoPo(String erp) {
    return 'Le bon de commande a changé dans $erp et une nouvelle vérification concorde désormais. Examinez-le pour lever le blocage.';
  }

  @override
  String erpRefusalVendorNotLinked(String provider) {
    return 'Ce fournisseur n\'existe pas encore dans $provider. Synchronisez les fournisseurs depuis $provider ou créez-le là-bas, puis réessayez.';
  }

  @override
  String erpRefusalAccountNotLinked(String provider, String accounts) {
    return 'Non associé à un compte dans $provider : $accounts. Synchronisez le plan comptable depuis $provider ou imputez la facture sur un compte associé, puis réessayez.';
  }

  @override
  String erpRefusalAccountNotLinkedUncoded(String provider) {
    return 'Une ligne n\'a pas de compte général, et la facture n\'en a aucun à appliquer à la place. Imputez-la sur un compte associé à $provider, puis réessayez.';
  }

  @override
  String get erpRefusalNotConnected =>
      'Le système comptable n\'est pas connecté, ou sa connexion a expiré. Un administrateur peut le reconnecter dans Organisation ; réessayez ensuite.';

  @override
  String get erpRefusalInvoiceDueBeforeDate =>
      'Cette facture est échue avant sa date de facturation, ce que le système comptable refuse. Corrigez les dates, puis réessayez.';

  @override
  String erpRefusalAmountMismatch(String provider) {
    return 'Les montants des lignes ne correspondent pas au montant approuvé : la facture n\'a pas été envoyée à $provider. Corrigez les lignes ou la taxe, puis réessayez.';
  }

  @override
  String get erpRefusalLineAmountMissing =>
      'Une ligne n\'a pas de montant : ni total, ni quantité et prix unitaire pour le calculer. Complétez-la, puis réessayez.';

  @override
  String erpRefusalPostedTotalMismatch(String provider) {
    return '$provider a calculé un total différent du montant approuvé (souvent à cause d\'un code de taxe par défaut) : la facture n\'a pas été conservée. Vérifiez les paramètres de taxe du fournisseur et des comptes dans $provider, puis réessayez.';
  }

  @override
  String erpRefusalPostedTotalUnconfirmed(String provider) {
    return 'La facture a été créée dans $provider, mais $provider n\'a pas indiqué son total : elle ne peut pas être confirmée. Vérifiez-la dans $provider avant de réessayer.';
  }

  @override
  String erpRefusalPreviousBillRemoved(String provider) {
    return 'Chaque facture envoyée pour cette facture a été supprimée ou annulée dans $provider : elle ne sera pas renvoyée automatiquement. Vérifiez $provider, puis demandez à un administrateur comment procéder.';
  }

  @override
  String erpRefusalTaxNotItemised(String provider) {
    return '$provider a besoin de la taxe de chaque ligne, mais cette facture ne l\'indique qu\'au total. Saisissez la taxe par ligne, puis réessayez.';
  }

  @override
  String erpRefusalTaxRateUnresolved(String provider) {
    return '$provider n\'a aucun taux de taxe correspondant à la taxe de cette facture. Créez le taux dans $provider ou corrigez la taxe, puis réessayez.';
  }

  @override
  String erpRefusalMissingDates(String provider) {
    return '$provider a besoin d\'une date de facture et d\'une date d\'échéance. Ajoutez-les, puis réessayez.';
  }

  @override
  String erpRefusalBillRefused(String provider) {
    return '$provider a refusé cette facture et ne l\'a pas créée. Vérifiez le fournisseur, les comptes, les dates et les montants de la facture dans $provider, corrigez-les, puis réessayez.';
  }

  @override
  String erpRefusalDuplicateNumber(String provider) {
    return '$provider contient déjà une facture portant ce numéro. Recherchez un doublon dans $provider avant de réessayer.';
  }

  @override
  String erpRefusalDocNumberTooLong(String provider) {
    return 'Le numéro de facture est plus long que ce que $provider accepte. Raccourcissez-le, puis réessayez.';
  }

  @override
  String erpRefusalCurrencyUnknown(String provider) {
    return '$provider n\'indique aucune devise principale : la devise de la facture ne peut pas être vérifiée. Définissez la devise principale dans $provider, puis réessayez.';
  }

  @override
  String erpRefusalCurrencyNotEnabled(String provider) {
    return 'Cette facture n\'est pas dans la devise principale de $provider, et le multidevise y est désactivé. Activez le multidevise dans $provider ou corrigez la devise, puis réessayez.';
  }

  @override
  String erpRefusalIdempotencyLookupIncomplete(String provider) {
    return '$provider n\'a pas pu confirmer si cette facture avait déjà été envoyée : elle n\'a pas été renvoyée. Réessayez dans quelques minutes.';
  }

  @override
  String erpRefusalPurchasesNotPermitted(String provider) {
    return '$provider n\'a pas autorisé la création de cette facture. L\'offre Accounting Start ne permet pas de créer des factures d\'achat, ou l\'utilisateur Sage connecté n\'a pas accès aux Achats. Changez d\'offre ou donnez à cet utilisateur l\'accès aux Achats dans $provider, puis réessayez.';
  }

  @override
  String erpRefusalExistingInvoiceNotOpen(String provider) {
    return '$provider contient déjà cette facture et ce n\'est plus un brouillon : elle ne peut pas être modifiée d\'ici. Vérifiez-la dans $provider.';
  }

  @override
  String erpRefusalLineAmountPrecision(String provider) {
    return 'Le montant d\'une ligne a plus de décimales que cette devise n\'en autorise dans $provider. Arrondissez-le, puis réessayez.';
  }

  @override
  String erpRefusalPayToVendorDiffers(String provider) {
    return 'Dans $provider, cette facture est réglée à un autre fournisseur que celui approuvé (fournisseur payé), elle n\'a donc pas été comptabilisée comme cette facture. Vérifiez le fournisseur payé sur la facture et sur la fiche fournisseur dans $provider, puis réessayez.';
  }

  @override
  String erpRefusalBillNotPosted(String provider) {
    return '$provider contient cette facture mais ne l\'indique pas encore comme comptabilisée, en général parce qu\'elle y attend une approbation. Approuvez-la dans $provider, puis réessayez. Elle ne sera pas créée deux fois.';
  }

  @override
  String erpRefusalBillRejected(String provider) {
    return '$provider contient cette facture, mais elle y a été rejetée ou annulée et ne sera donc jamais comptabilisée. Supprimez-la ou saisissez-la de nouveau dans $provider avant de réessayer, et ne marquez pas cette facture comme terminée : personne ne la paierait.';
  }

  @override
  String erpRefusalCurrencyNotSetUp(String provider) {
    return '$provider n\'a aucune devise active pour le code devise de cette facture. Ajoutez ou réactivez cette devise dans $provider (une devise étrangère nécessite d\'activer les devises multiples), ou corrigez la devise de la facture, puis réessayez.';
  }

  @override
  String erpRefusalCurrencyNotSupported(String provider) {
    return '$provider n\'accepte les factures que dans la devise de l\'entreprise. Corrigez la devise ou saisissez la facture directement dans $provider.';
  }

  @override
  String erpRefusalForeignCurrencySupplier(String provider) {
    return 'Ce fournisseur est configuré en devise étrangère dans $provider, ce qui ne permet pas de comptabiliser d\'ici. Saisissez la facture directement dans $provider.';
  }

  @override
  String erpRefusalCorrelationTotalMismatch(String provider) {
    return '$provider contient déjà une facture d\'une tentative précédente avec un total différent. Vérifiez-la dans $provider avant de réessayer.';
  }

  @override
  String erpRefusalTaxTypeNotResolved(String provider) {
    return 'Le type de taxe d\'un compte dans $provider n\'est pas un taux fixe : la taxe ne peut pas être ventilée. Attribuez un type de taxe au compte dans $provider, puis réessayez.';
  }

  @override
  String erpRefusalTaxMismatch(String provider) {
    return 'La taxe que $provider comptabiliserait diffère de celle de la facture. Vérifiez les types de taxe des comptes dans $provider ou corrigez la taxe, puis réessayez.';
  }

  @override
  String erpRefusalTaxNotStated(String provider) {
    return 'La facture n\'indique aucune taxe, mais ses comptes sont soumis à la taxe dans $provider. Saisissez la taxe de la facture, puis réessayez.';
  }

  @override
  String erpRefusalSubscriptionKeyMissing(String provider) {
    return 'La clé d\'abonnement $provider est manquante. Un administrateur peut l\'ajouter dans Organisation ; réessayez ensuite.';
  }

  @override
  String erpRefusalApAccountNotConfigured(String provider) {
    return 'Aucun compte fournisseurs n\'est défini pour $provider. Un administrateur peut le définir dans Organisation ; réessayez ensuite.';
  }

  @override
  String erpRefusalCurrencyNotConfigured(String provider) {
    return 'Aucune devise comptable n\'est définie pour $provider. Un administrateur peut la définir dans Organisation ; réessayez ensuite.';
  }

  @override
  String erpRefusalCurrencyMismatch(String provider) {
    return 'La devise de la facture n\'est pas la devise comptable de $provider. Corrigez la devise, puis réessayez.';
  }

  @override
  String erpRefusalInvoiceDateMissing(String provider) {
    return '$provider a besoin d\'une date de facture. Ajoutez-la, puis réessayez.';
  }

  @override
  String erpRefusalDueDateMissing(String provider) {
    return '$provider a besoin d\'une date d\'échéance. Ajoutez-la, puis réessayez.';
  }

  @override
  String erpRefusalAmountNotPositive(String provider) {
    return '$provider n\'accepte que les factures d\'un montant supérieur à zéro. Corrigez le montant ou enregistrez plutôt un avoir.';
  }

  @override
  String erpRefusalJobUnconfirmed(String provider) {
    return '$provider a accepté la facture mais n\'a pas confirmé sa création. Réessayez pour vérifier ; elle ne sera pas envoyée deux fois.';
  }

  @override
  String erpRefusalJobFailed(String provider) {
    return '$provider a accepté la facture, mais sa tâche en arrière-plan a échoué sans rien créer. Vérifiez le fournisseur, les comptes, les codes de transaction et la période comptable dans $provider, puis réessayez.';
  }

  @override
  String erpRefusalCallBudgetTenant(String provider) {
    return 'Cet espace de travail a utilisé sa part des appels à l\'API $provider pour aujourd\'hui ; FeohLedger n\'a donc effectué aucun appel. Le quota est réinitialisé à minuit UTC : réessayez ensuite.';
  }

  @override
  String erpRefusalCallBudgetQuota(String provider) {
    return '$provider a suspendu les appels à l\'API pour l\'abonnement utilisé par FeohLedger (son quota quotidien est épuisé) ; FeohLedger n\'a donc effectué aucun appel. Il est réinitialisé à minuit UTC : réessayez ensuite.';
  }

  @override
  String erpRefusalCallBudgetRateLimited(String provider) {
    return '$provider a demandé à FeohLedger de ralentir ; aucun appel n\'a donc été effectué. Réessayez dans une minute.';
  }

  @override
  String erpRefusalBillLeftUnposted(String provider) {
    return '$provider conserve cette facture en brouillon ou en attente d\'approbation, non comptabilisée, donc rien n\'est encore en comptes fournisseurs. Comptabilisez-la ou approuvez-la dans $provider, puis réessayez.';
  }

  @override
  String erpRefusalMergeSyncPending(String provider) {
    return '$provider n\'a pas encore synchronisé les factures depuis une tentative d\'envoi précédente dont l\'issue est inconnue ; il détient donc peut-être déjà cette facture. Rien n\'a été envoyé. Réessayez après la prochaine synchronisation des factures de $provider : si la facture y figure alors, elle sera liée au lieu d\'être créée une seconde fois.';
  }

  @override
  String get erpRefusalCredentialsUnavailable =>
      'Les identifiants avec le système comptable n\'ont pas pu être ouverts pour le moment. Réessayez dans quelques minutes ; si l\'échec persiste, prévenez un administrateur.';

  @override
  String get erpRefusalCredentialSuspended =>
      'Les identifiants du système comptable sont en pause, car la personne qui les a définis en dernier ne peut plus en répondre : rien n\'a été envoyé. Le propriétaire ou un administrateur propre les confirme dans Paramètres suspendus, puis réessayez.';

  @override
  String erpRefusalPeriodClosed(String provider) {
    return '$provider a refusé cette facture car sa date se situe dans une période clôturée (les livres sont fermés). Modifiez la date de la facture ou rouvrez la période dans $provider, puis réessayez.';
  }

  @override
  String erpRefusalVendorInactive(String provider) {
    return '$provider a refusé cette facture car son fournisseur y est inactif ou supprimé. Réactivez le fournisseur dans $provider, puis réessayez.';
  }

  @override
  String erpRefusalAccountInactive(String provider, String accounts) {
    return '$provider a refusé cette facture car $accounts y est inactif ou supprimé. Réactivez le compte dans $provider, ou imputez la facture sur un compte actif, puis réessayez.';
  }

  @override
  String erpRefusalReferenceInvalid(String provider, String code) {
    return '$provider a refusé cette facture car elle fait référence à un fournisseur ou à un compte qu\'il n\'accepte pas (erreur Intuit $code). Vérifiez que le fournisseur et chaque compte de la facture existent et sont actifs dans $provider, synchronisez-les à nouveau, puis réessayez.';
  }

  @override
  String erpRefusalCompanySubscriptionInactive(String provider) {
    return '$provider a refusé cette facture car l\'abonnement de l\'entreprise a pris fin, a été résilié ou présente un problème de facturation. Réglez-le dans $provider, puis réessayez.';
  }

  @override
  String erpRefusalIntuitFault(String provider, String code) {
    return '$provider a refusé cette facture (erreur Intuit $code). Comparez les informations de la facture avec $provider et corrigez-les, puis réessayez. Si l\'échec persiste, communiquez le code d\'erreur à un administrateur.';
  }

  @override
  String erpRefusalPaymentAccountNotMapped(String provider) {
    return '$provider n\'a pas été informé de ce paiement : aucun compte d\'enregistrement n\'est défini. Choisissez le compte des paiements de factures sous Organisation → Intégration avec le système comptable, puis relancez la synchronisation des paiements.';
  }

  @override
  String erpRefusalBillNotInErp(String provider) {
    return 'La facture à laquelle ce paiement se rapportait n\'existe plus dans $provider (elle y a été supprimée) ; le paiement n\'y a donc pas été enregistré. Vérifiez la facture dans $provider.';
  }

  @override
  String erpRefusalPaymentExceedsBalance(String provider) {
    return '$provider indique un solde dû inférieur à ce paiement ; l\'enregistrer paierait la facture en trop. Vérifiez ce qui a déjà été payé dans $provider.';
  }

  @override
  String erpRefusalBillPaymentVoided(String provider) {
    return 'Ce paiement a été enregistré dans $provider puis annulé là-bas ; il n\'est donc pas enregistré à nouveau. Décidez dans $provider si la facture est payée.';
  }

  @override
  String erpRefusalPaymentsScopeMissing(String provider) {
    return '$provider a été connecté avant que FeohLedger ne demande l\'autorisation d\'enregistrer les paiements ; ce paiement n\'y est donc pas enregistré. Reconnectez $provider dans les paramètres de l\'organisation pour l\'accorder, puis enregistrez le paiement dans $provider ou réessayez.';
  }

  @override
  String erpRefusalBillKeyShared(String provider) {
    return '$provider contient déjà une facture de ce fournisseur avec ce numéro, et une autre facture dans FeohLedger a le même fournisseur et le même numéro ; cette facture n\'a donc pas été rattachée à celle-ci et aucune seconde facture n\'a été créée. Vérifiez dans $provider à quelle facture elle correspond. Si le numéro de cette facture est erroné, corrigez-le et réessayez ; sinon, demandez à un administrateur comment procéder.';
  }

  @override
  String erpRefusalExceptionBlocksExport(String type) {
    return 'Cette facture a une exception ouverte ($type). Résolvez-la ou rejetez-la dans Exceptions, puis envoyez la facture au système comptable.';
  }

  @override
  String erpRefusalExceptionBlocksExportPossiblyPosted(String type) {
    return 'Cette facture a une exception ouverte ($type), et une tentative précédente a peut-être déjà créé la facture dans le système comptable. Vérifiez le système comptable avant que quiconque la paie, puis résolvez ou rejetez l\'exception dans Exceptions.';
  }

  @override
  String get erpRefusalPaymentBlocksExport =>
      'FeohLedger paie déjà cette facture : elle a un paiement actif. Annulez son lot de paiement ou annulez le paiement avant d\'envoyer la facture au système comptable.';

  @override
  String get erpRefusalPaymentBlocksExportPossiblyPosted =>
      'FeohLedger paie déjà cette facture, et une tentative précédente a peut-être déjà créé la facture dans le système comptable. Vérifiez le système comptable et assurez-vous que personne ne la paie aussi là-bas.';

  @override
  String get erpRefusalVendorBlocked =>
      'Les paiements au fournisseur de cette facture sont bloqués. Débloquez le fournisseur avant d\'envoyer la facture au système comptable.';

  @override
  String get erpRefusalVendorSanctionsMatch =>
      'Le fournisseur de cette facture figure sur une liste de sanctions. Examinez le filtrage du fournisseur avant d\'envoyer la facture au système comptable.';

  @override
  String get erpRefusalVendorSanctionsReview =>
      'Le fournisseur de cette facture est en attente d\'examen de son filtrage des sanctions. Relancez le filtrage une fois l\'examen terminé, puis envoyez la facture au système comptable.';

  @override
  String get erpRefusalVendorRejected =>
      'Le fournisseur de cette facture a été rejeté. Rattachez la facture au bon fournisseur avant de l\'envoyer au système comptable.';

  @override
  String get erpRefusalVendorStatusUnknown =>
      'Le fournisseur de cette facture a un statut qui ne permet pas de l\'envoyer au système comptable. Passez le fournisseur à actif avant d\'envoyer la facture au système comptable.';

  @override
  String get erpRefusalVendorHoldPossiblyPosted =>
      'Une tentative précédente a peut-être déjà créé la facture dans le système comptable ; vérifiez-y avant que quiconque la paie.';

  @override
  String get erpRefusalCurrencyBlocksExport =>
      'Cette facture n\'a pas de devise valide. Définissez sa devise avant de l\'envoyer au système comptable.';

  @override
  String get erpRefusalRetriesExhausted =>
      'Cet envoi n\'avait plus de tentatives, donc aucune tentative n\'a été faite cette fois. Réessayez pour l\'envoyer avec de nouvelles tentatives.';

  @override
  String get erpRefusalPushInterrupted =>
      'Cet envoi a été interrompu et ne s\'est jamais terminé. Il est trop ancien (ou antérieur à la connexion du système comptable actuelle) pour être renvoyé sans vérification. Assurez-vous que la facture n\'est pas déjà dans le système comptable, puis réessayez.';

  @override
  String get erpRefusalCardBlocksExport =>
      'Une carte virtuelle a été émise pour payer cette facture. Annulez la carte avant d\'envoyer la facture au système comptable.';

  @override
  String get erpRefusalCardBlocksExportPossiblyPosted =>
      'Une carte virtuelle a été émise pour payer cette facture, et une tentative précédente a peut-être déjà créé la facture dans le système comptable. Vérifiez le système comptable et assurez-vous que personne ne la paie aussi là-bas.';

  @override
  String get erpRefusalTypeDuplicate => 'Facture en doublon';

  @override
  String get erpRefusalTypeFraudFlag => 'Signalement de fraude';

  @override
  String exceptionDetailErpPaymentTitle(String erp) {
    return 'Paiement signalé par $erp';
  }

  @override
  String exceptionDetailErpPaymentAmount(String erp) {
    return 'Montant payé selon $erp';
  }

  @override
  String get exceptionDetailErpPaymentPaidOn => 'Payé le';

  @override
  String get exceptionDetailErpPaymentReference => 'Référence';

  @override
  String erpRefusalUnknown(String erp) {
    return 'Ceci a été refusé dans $erp pour une raison que cette version de l\'application ne sait pas décrire. Mettez l\'application à jour ou vérifiez l\'enregistrement dans $erp.';
  }

  @override
  String get exceptionDetailErpPaymentNotStated => 'Non indiqué';

  @override
  String get exceptionDetailErpPaymentRecordOnWeb =>
      'Enregistrez ce paiement depuis Exceptions dans l\'application web : cela résout l\'exception et marque la facture comme payée.';

  @override
  String get exceptionDetailYourErp => 'votre système comptable';

  @override
  String get exceptionDetailSectionInvoice => 'Facture';

  @override
  String get exceptionDetailNoLinkedInvoice => 'Aucune facture liée';

  @override
  String get exceptionDetailFieldNumber => 'Numéro';

  @override
  String get exceptionDetailFieldVendor => 'Fournisseur';

  @override
  String get exceptionDetailFieldAmount => 'Montant';

  @override
  String get exceptionDetailFieldSeverity => 'Gravité';

  @override
  String get exceptionDetailSectionSla => 'SLA';

  @override
  String get exceptionDetailFieldCreated => 'Créée';

  @override
  String get exceptionDetailFieldDue => 'Échéance';

  @override
  String get exceptionDetailNoSla => 'Aucun SLA défini';

  @override
  String get exceptionDetailFieldStatus => 'Statut';

  @override
  String get exceptionDetailOnTrack => 'Dans les délais';

  @override
  String get exceptionDetailResolvedIn => 'Résolue en';

  @override
  String exceptionDetailResolvedInHours(String hours) {
    return '$hours h';
  }

  @override
  String get exceptionDetailSectionAssignee => 'Affectée à';

  @override
  String get exceptionDetailUnassigned => 'Non affectée';

  @override
  String get exceptionDetailAssign => 'Affecter';

  @override
  String get exceptionDetailReassign => 'Réaffecter';

  @override
  String get exceptionDetailSectionResolution => 'Résolution';

  @override
  String get exceptionDetailResolutionNote => 'Note';

  @override
  String get exceptionDetailResolutionBy => 'Par';

  @override
  String get exceptionDetailResolutionAt => 'Le';

  @override
  String get exceptionDetailActionResolved => 'Exception résolue';

  @override
  String get exceptionDetailActionEscalated => 'Exception escaladée';

  @override
  String get exceptionDetailActionDismissed => 'Exception rejetée';

  @override
  String get exceptionDetailActionResolveFailed =>
      'Impossible de résoudre l’exception';

  @override
  String get exceptionDetailActionEscalateFailed =>
      'Impossible d’escalader l’exception';

  @override
  String get exceptionDetailActionDismissFailed =>
      'Impossible de rejeter l’exception';

  @override
  String get exceptionDetailAssignTo => 'Affecter à';

  @override
  String get exceptionDetailUnassign => 'Retirer l’affectation';

  @override
  String exceptionDetailLoadUsersFailed(String error) {
    return 'Impossible de charger les utilisateurs : $error';
  }

  @override
  String get exceptionDetailAssigneeUpdateFailed =>
      'Impossible de mettre à jour l’affectation';

  @override
  String get exceptionDetailUnassigned2 => 'Affectation de l’exception retirée';

  @override
  String exceptionDetailAssignedTo(String name) {
    return 'Affectée à $name';
  }

  @override
  String get settingsHelp => 'Aide';

  @override
  String get settingsHelpHint =>
      'Guides pour votre espace de travail, ouverts dans votre navigateur';

  @override
  String get settingsHelpUnavailable =>
      'Impossible d’ouvrir le centre d’aide. Connectez-vous à votre espace de travail sur le web et ouvrez-y l’Aide.';

  @override
  String get inspectionsTitle => 'Inspections qualité';

  @override
  String get inspectionsRecord => 'Enregistrer une inspection';

  @override
  String get inspectionsEmpty => 'Aucune inspection qualité enregistrée.';

  @override
  String get inspectionsEmptyFiltered => 'Aucune inspection avec ce résultat.';

  @override
  String inspectionsLoadErrorPrefix(String error) {
    return 'Échec du chargement des inspections: $error';
  }

  @override
  String get inspectionsResultPass => 'Conforme';

  @override
  String get inspectionsResultFail => 'Non conforme';

  @override
  String get inspectionsResultPartial => 'Acceptation partielle';

  @override
  String get inspectionsResultUnknown => 'Résultat inconnu';

  @override
  String inspectionsResultAnnounce(String result) {
    return 'Résultat : $result';
  }

  @override
  String get inspectionsNotLinked => 'Non rattachée';

  @override
  String get inspectionsNotLinkedHint =>
      'Cette inspection n’est rattachée à aucune réception ni commande : le rapprochement ne la lira jamais.';

  @override
  String get inspectionsReceiptUnnamed => 'Réception non nommée';

  @override
  String get inspectionsHintPass =>
      'Marchandise acceptée — le rapprochement est inchangé.';

  @override
  String get inspectionsHintFail =>
      'Marchandise refusée — la facture passe en écart et une retenue qualité bloque le paiement.';

  @override
  String get inspectionsHintPartial =>
      'Marchandise partiellement acceptée — le rapprochement passe en partiel et la quantité acceptée est signalée.';

  @override
  String get inspectionsHintUnknown =>
      'Ce résultat sort du vocabulaire conforme / non conforme / partiel : son effet sur le rapprochement ne peut pas être indiqué.';

  @override
  String inspectionsRecorded(String number) {
    return 'Inspection $number enregistrée';
  }

  @override
  String inspectionsRecordFailed(String error) {
    return 'Échec de l’enregistrement de l’inspection : $error';
  }

  @override
  String inspectionsReceiptsLoadFailed(String error) {
    return 'Échec du chargement des réceptions : $error';
  }

  @override
  String get inspectionRecordTitle => 'Enregistrer une inspection qualité';

  @override
  String get inspectionRecordClose => 'Fermer le formulaire d’inspection';

  @override
  String get inspectionRecordReceipt => 'Réception';

  @override
  String get inspectionRecordReceiptHint =>
      'Le rapprochement ne lit une inspection qu’au travers de sa réception : une inspection doit donc désigner la livraison qu’elle couvre.';

  @override
  String inspectionRecordReceiptsBounded(int shown, int total) {
    return 'Affichage des $shown réceptions les plus récentes sur $total. Enregistrez depuis l’application web si la livraison recherchée n’est pas listée.';
  }

  @override
  String get inspectionRecordNoReceipts =>
      'Aucune réception pour l’instant — une inspection porte sur une livraison, il n’y a donc rien à enregistrer.';

  @override
  String get inspectionRecordNumber => 'N° d’inspection';

  @override
  String get inspectionRecordNumberRequired =>
      'Saisissez un numéro d’inspection';

  @override
  String get inspectionRecordResult => 'Résultat';

  @override
  String get inspectionRecordAcceptedQuantity => 'Quantité acceptée';

  @override
  String get inspectionRecordRejectedQuantity => 'Quantité refusée';

  @override
  String get inspectionRecordAcceptedRequired =>
      'Obligatoire pour une acceptation partielle';

  @override
  String get inspectionRecordInvalidQuantity =>
      'Jusqu’à 8 chiffres et 4 décimales';

  @override
  String get inspectionRecordInspectedDate => 'Date d’inspection';

  @override
  String get inspectionRecordDateNotSet => 'Non défini';

  @override
  String get inspectionRecordClearDate => 'Effacer la date d’inspection';

  @override
  String get inspectionRecordInspector => 'Inspecteur';

  @override
  String get inspectionRecordNotes => 'Notes d’écart';

  @override
  String get inspectionRecordNotesHint =>
      'Reprises telles quelles dans l’anomalie de rapprochement de la facture en cas d’inspection non conforme, pour la personne qui traite la retenue qualité.';

  @override
  String get inspectionRecordSubmit => 'Enregistrer l’inspection';

  @override
  String get inspectionDetailTitle => 'Inspection';

  @override
  String get inspectionDetailNotFound => 'Inspection introuvable';

  @override
  String inspectionDetailErrorPrefix(String error) {
    return 'Impossible de charger l’inspection : $error';
  }

  @override
  String get inspectionDetailFieldReceipt => 'Réception';

  @override
  String get inspectionDetailFieldInspectedDate => 'Inspectée le';

  @override
  String get inspectionDetailFieldInspector => 'Inspecteur';

  @override
  String get inspectionDetailFieldAccepted => 'Quantité acceptée';

  @override
  String get inspectionDetailFieldRejected => 'Quantité refusée';

  @override
  String get inspectionDetailFieldStatus => 'Statut';

  @override
  String get inspectionDetailFieldCreated => 'Créée le';

  @override
  String get inspectionDetailSectionNotes => 'Notes d’écart';

  @override
  String get adaptiveTitle => 'Workflows adaptatifs';

  @override
  String get adaptiveTabSuggestions => 'Suggestions';

  @override
  String get adaptiveTabPatterns => 'Schémas d’approbation';

  @override
  String get adaptiveTabAnomalies => 'Anomalies';

  @override
  String get adaptiveAdvisoryNote =>
      'Tout ici est consultatif. Rien sur cet écran n’a modifié un workflow — une recommandation ne prend effet que lorsqu’une personne au rôle adéquat l’applique dans l’application web, par le même chemin audité qu’une modification manuelle.';

  @override
  String get adaptiveSuggestionsEmpty =>
      'Aucune suggestion — historique d’approbation encore trop irrégulier.';

  @override
  String get adaptiveSuggestionsError =>
      'Impossible de charger les suggestions.';

  @override
  String get adaptiveSuggestionsShowOpen => 'Ouvertes';

  @override
  String get adaptiveSuggestionsShowAll => 'Toutes';

  @override
  String adaptiveSuggestionsConfidence(String pct) {
    return 'Confiance $pct %';
  }

  @override
  String get adaptiveSuggestionsDismiss => 'Écarter';

  @override
  String get adaptiveSuggestionsDismissTitle => 'Écarter cette suggestion ?';

  @override
  String get adaptiveSuggestionsDismissBody =>
      'Elle restera écartée après recalcul, et aucun workflow n’est modifié dans un cas comme dans l’autre.';

  @override
  String get adaptiveSuggestionsDismissed => 'Suggestion écartée.';

  @override
  String adaptiveSuggestionsDismissFailed(String error) {
    return 'Impossible d’écarter cette suggestion : $error';
  }

  @override
  String get adaptiveSuggestionStatusOpen => 'Ouverte';

  @override
  String get adaptiveSuggestionStatusDismissed => 'Écartée';

  @override
  String get adaptiveSuggestionStatusApplied => 'Appliquée';

  @override
  String get adaptiveSuggestionStatusStale => 'Obsolète';

  @override
  String get adaptiveSuggestionStatusUnknown => 'Statut inconnu';

  @override
  String adaptiveSuggestionStatusAnnounce(String status) {
    return 'Statut : $status';
  }

  @override
  String get adaptivePatternsError =>
      'Impossible de charger les schémas d’approbation.';

  @override
  String get adaptivePatternsEmptyApprovers =>
      'Aucune décision d’approbation sur cette période.';

  @override
  String get adaptivePatternsEmptyVendors =>
      'Aucun historique fournisseur sur cette période.';

  @override
  String get adaptivePatternsSectionApprovers => 'Par approbateur';

  @override
  String get adaptivePatternsSectionVendors => 'Par fournisseur';

  @override
  String adaptivePatternsLookback(int days) {
    return 'Statistiques déterministes sur les $days derniers jours de l’historique d’approbation de cet espace de travail — aucun modèle, recalculées à chaque consultation.';
  }

  @override
  String get adaptivePatternsCurrencyNote =>
      'Les montants sont exprimés dans la devise de reporting de votre organisation.';

  @override
  String get adaptivePatternsUnknownApprover => 'Approbateur inconnu';

  @override
  String adaptivePatternsApproverSummary(int approved, int rejected) {
    return '$approved approuvées · $rejected rejetées';
  }

  @override
  String adaptivePatternsApproverTiming(String rate, String days) {
    return 'Taux d’approbation $rate % · médiane $days jours';
  }

  @override
  String adaptivePatternsVendorConsistency(String pct) {
    return '$pct % approuvées sans retouche';
  }

  @override
  String adaptivePatternsVendorMoney(String median, String avg) {
    return 'Médiane $median · moyenne $avg';
  }

  @override
  String adaptivePatternsUnconverted(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other:
          '$count approbations n’ont pas pu être exprimées dans la devise de reporting et sont exclues des montants ci-dessus — l’échantillon les compte toujours',
      one:
          '$count approbation n’a pas pu être exprimée dans la devise de reporting et est exclue des montants ci-dessus — l’échantillon la compte toujours',
    );
    return '$_temp0';
  }

  @override
  String get adaptiveAnomaliesIntro =>
      'Factures en revue qui sortent du schéma établi de leur fournisseur — montant, approbateur ou temps d’attente. Lecture seule : un signalement ici ne déclenche rien et ne bloque rien.';

  @override
  String get adaptiveAnomaliesEmpty =>
      'Rien en revue ne sort du schéma habituel de son fournisseur.';

  @override
  String get adaptiveAnomaliesError =>
      'Impossible de charger l’analyse d’anomalies.';

  @override
  String adaptiveAnomaliesScanned(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count factures en revue analysées.',
      one: '$count facture en revue analysée.',
    );
    return '$_temp0';
  }

  @override
  String get adaptiveAnomaliesInsufficient =>
      'Historique encore insuffisant pour ce fournisseur.';

  @override
  String get invoiceWarningMissingVendorName => 'Nom du fournisseur manquant';

  @override
  String get invoiceWarningMissingInvoiceNumber => 'Numéro de facture manquant';

  @override
  String get invoiceWarningMissingAmount => 'Montant absent ou nul';

  @override
  String get invoiceWarningDuplicateInvoiceNumber =>
      'Numéro de facture en doublon pour ce fournisseur';

  @override
  String invoiceWarningDuplicateDocument(String invoiceNumber) {
    return 'Ce fichier a déjà été importé comme facture $invoiceNumber';
  }

  @override
  String get invoiceWarningDuplicateDocumentUnnumbered =>
      'Ce fichier a déjà été importé comme une autre facture';

  @override
  String get invoiceWarningPossibleDuplicateInvoiceNumber =>
      'Doublon possible : une autre facture de ce fournisseur porte un numéro presque identique';

  @override
  String get invoiceWarningPossibleDuplicateSameAmountAndDate =>
      'Doublon possible : une autre facture de ce fournisseur a le même montant et la même date';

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
          ' (plus $crossEntityCount factures quasi identiques dans une autre entité)',
      one:
          ' (plus $crossEntityCount facture quasi identique dans une autre entité)',
      zero: '',
    );
    return 'Doublon possible : $similarity de correspondance avec $invoiceNumber de $vendorName$_temp0';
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
          ' (plus $crossEntityCount factures quasi identiques dans une autre entité)',
      one:
          ' (plus $crossEntityCount facture quasi identique dans une autre entité)',
      zero: '',
    );
    return 'Doublon possible : $similarity de correspondance avec $invoiceNumber$_temp0';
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
          ' (plus $crossEntityCount factures quasi identiques dans une autre entité)',
      one:
          ' (plus $crossEntityCount facture quasi identique dans une autre entité)',
      zero: '',
    );
    return 'Doublon possible : $similarity de correspondance avec une autre facture de $vendorName$_temp0';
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
          ' (plus $crossEntityCount factures quasi identiques dans une autre entité)',
      one:
          ' (plus $crossEntityCount facture quasi identique dans une autre entité)',
      zero: '',
    );
    return 'Doublon possible : $similarity de correspondance avec une autre facture$_temp0';
  }

  @override
  String invoiceWarningDuplicateSimilarCrossEntity(String similarity) {
    return 'Doublon possible : $similarity de correspondance avec une facture quasi identique dans une autre entité';
  }

  @override
  String invoiceWarningRoundAmount(String amount) {
    return 'Montant rond : $amount';
  }

  @override
  String get invoiceWarningFutureInvoiceDate =>
      'La date de facture est dans le futur';

  @override
  String invoiceWarningRushPayment(int days) {
    String _temp0 = intl.Intl.pluralLogic(
      days,
      locale: localeName,
      other: '$days jours',
      one: '$days jour',
    );
    return 'Paiement urgent : échéance sous $_temp0 après la date de facture';
  }

  @override
  String get invoiceWarningPastDue => 'La facture est en retard de paiement';

  @override
  String invoiceWarningAiAllowanceReached(int included) {
    String _temp0 = intl.Intl.pluralLogic(
      included,
      locale: localeName,
      other: '$included factures lues par IA',
      one: '$included facture lue par IA',
    );
    return 'Lecture IA en pause : le quota mensuel de $_temp0 est épuisé. Saisissez les informations manuellement ou passez à une offre supérieure dans Paramètres → Abonnement.';
  }

  @override
  String get invoiceWarningAiSpendCapReached =>
      'Lecture IA en pause : le plafond de dépenses IA de ce mois est atteint. Saisissez les informations manuellement ou relevez le plafond dans Paramètres → Abonnement.';

  @override
  String get invoiceWarningUnverifiedVendor =>
      'Le fournisseur n’est pas vérifié';

  @override
  String invoiceWarningPersonalEmailDomain(String domain) {
    return 'L’e-mail du fournisseur utilise un domaine personnel : $domain';
  }

  @override
  String invoiceWarningNewVendorLargeAmount(int days, String amount) {
    String _temp0 = intl.Intl.pluralLogic(
      days,
      locale: localeName,
      other: '$days jours',
      one: '$days jour',
    );
    return 'Nouveau fournisseur (créé il y a $_temp0) présentant une facture élevée de $amount';
  }

  @override
  String get invoiceWarningRemitToChanged =>
      'L’adresse de paiement a changé depuis la dernière facture approuvée de ce fournisseur';

  @override
  String invoiceWarningAmountAboveVendorMean(
    String amount,
    String sigma,
    String mean,
  ) {
    return 'Le montant $amount est $sigmaσ au-dessus de la moyenne historique de ce fournisseur ($mean)';
  }

  @override
  String get invoiceWarningAnomalyCheckUnfinished =>
      'La vérification automatique des anomalies n’a pas pu être terminée. Comparez cette facture avec les précédentes du fournisseur';

  @override
  String invoiceWarningLlmAnomaly(String reason) {
    return 'Anomalie signalée par l’IA : $reason';
  }

  @override
  String invoiceWarningLineTotalMismatch(
    String lineItemsTotal,
    String headerAmount,
  ) {
    return 'Le total des lignes est $lineItemsTotal alors que le montant de la facture est $headerAmount';
  }

  @override
  String invoiceWarningPriceVarianceOver(
    String deltaPct,
    String item,
    String unitPrice,
    String baselineUnitPrice,
  ) {
    return 'Prix unitaire $deltaPct au-dessus de la référence de ce fournisseur pour $item ($unitPrice contre $baselineUnitPrice)';
  }

  @override
  String invoiceWarningPriceVarianceUnder(
    String deltaPct,
    String item,
    String unitPrice,
    String baselineUnitPrice,
  ) {
    return 'Prix unitaire $deltaPct au-dessous de la référence de ce fournisseur pour $item ($unitPrice contre $baselineUnitPrice)';
  }

  @override
  String invoiceWarningNewChargeLine(String item) {
    return 'Nouvelle ligne de facturation de ce fournisseur : $item ne correspond à aucune ligne de ses factures approuvées précédentes';
  }

  @override
  String invoiceWarningFeeIncrease(
    String item,
    String deltaPct,
    String amount,
    String previousAmount,
  ) {
    return 'Les frais $item ont augmenté de $deltaPct pour atteindre $amount, contre $previousAmount sur la précédente facture approuvée de ce fournisseur';
  }

  @override
  String invoiceWarningPoNotFound(String poNumber) {
    return 'Commande $poNumber introuvable';
  }

  @override
  String invoiceWarningPoAmountVariance(
    String variancePct,
    String poNumber,
    String invoiceAmount,
    String poTotal,
  ) {
    return 'Écart de montant $variancePct par rapport à la commande $poNumber (facture $invoiceAmount contre commande $poTotal)';
  }

  @override
  String invoiceWarningPoBilledBeyondTotal(
    String billedAmount,
    String poNumber,
    String poTotal,
  ) {
    return 'D’autres factures facturent déjà $billedAmount sur la commande $poNumber, dont le total est de $poTotal — cette facture dépasse ce total';
  }

  @override
  String invoiceWarningPoBilledBeyondReceipt(
    String totalBilled,
    String poNumber,
    String receivedValue,
  ) {
    return 'Les factures sur la commande $poNumber totalisent $totalBilled, celle-ci comprise ; les marchandises reçues valent $receivedValue';
  }

  @override
  String invoiceWarningPoAmountVariancePoCurrencyUnknown(
    String variancePct,
    String poNumber,
    String invoiceAmount,
    String poTotal,
  ) {
    return 'Écart de montant $variancePct par rapport à la commande $poNumber, qui n’indique aucune devise (facture $invoiceAmount contre commande $poTotal)';
  }

  @override
  String invoiceWarningPoCurrencyMismatch(
    String invoiceCurrency,
    String poNumber,
    String poCurrency,
  ) {
    return 'La facture est en $invoiceCurrency mais la commande $poNumber est en $poCurrency — les montants n’ont pas été comparés';
  }

  @override
  String invoiceWarningPoCurrencyMismatchInvoiceCurrencyUnknown(
    String poNumber,
    String poCurrencies,
  ) {
    return 'La facture n’indique aucune devise valide et les commandes derrière $poNumber sont dans des devises différentes ($poCurrencies) — les montants n’ont pas été comparés';
  }

  @override
  String invoiceWarningPoCancelled(String poNumber) {
    return 'La commande $poNumber est annulée — la facture n’a pas été rapprochée avec elle';
  }

  @override
  String invoiceWarningPoNotIssued(String poNumber) {
    return 'La commande $poNumber n’est pas encore approuvée dans le système comptable — la facture n’a pas été rapprochée avec elle';
  }

  @override
  String invoiceWarningPoTotalUnverifiable(String poNumber) {
    return 'Le total de la commande $poNumber n’a pas pu être confirmé par le système comptable lors de la dernière synchronisation — les montants n’ont pas été comparés';
  }

  @override
  String invoiceWarningPoPartialReceipt(String matchType, String poNumber) {
    return 'Correspondance 3 voies partielle — correspondance $matchType avec la commande $poNumber, mais seule une partie de la quantité commandée a été reçue';
  }

  @override
  String invoiceWarningPoOverReceipt(
    String receivedQuantity,
    String orderedQuantity,
    String excessQuantity,
    String poNumber,
  ) {
    return 'Sur-réception : $receivedQuantity reçues contre $orderedQuantity commandées (+$excessQuantity) sur la commande $poNumber';
  }

  @override
  String invoiceWarningPoOverReceiptUnquantified(String poNumber) {
    return 'Plus de marchandises reçues que commandées sur la commande $poNumber';
  }

  @override
  String invoiceWarningQualityInspectionFailed(String poNumber) {
    return 'Contrôle qualité non conforme pour la commande $poNumber';
  }

  @override
  String invoiceWarningQualityInspectionFailedNotes(
    String poNumber,
    String notes,
  ) {
    return 'Contrôle qualité non conforme pour la commande $poNumber : $notes';
  }

  @override
  String invoiceWarningQualityInspectionMissing(String poNumber) {
    return 'Contrôle qualité requis mais absent pour la commande $poNumber';
  }

  @override
  String invoiceWarningQualityPartialAcceptance(
    String acceptedQuantity,
    String poNumber,
  ) {
    return 'Acceptation partielle : $acceptedQuantity de la quantité commandée acceptée sur la commande $poNumber';
  }

  @override
  String invoiceWarningQualityPartialAcceptanceUnquantified(String poNumber) {
    return 'Acceptation qualité partielle lors du contrôle de la commande $poNumber';
  }

  @override
  String invoiceWarningRecurringVarianceOver(
    String amount,
    String deltaPct,
    String templateName,
    String expectedAmount,
  ) {
    return 'Le montant $amount est $deltaPct au-dessus du montant attendu $expectedAmount du modèle récurrent « $templateName »';
  }

  @override
  String invoiceWarningRecurringVarianceUnder(
    String amount,
    String deltaPct,
    String templateName,
    String expectedAmount,
  ) {
    return 'Le montant $amount est $deltaPct au-dessous du montant attendu $expectedAmount du modèle récurrent « $templateName »';
  }

  @override
  String invoiceWarningContractExpired(
    String invoiceDate,
    String contractNumber,
    String endDate,
  ) {
    return 'La facture datée du $invoiceDate est postérieure à l’expiration du contrat $contractNumber ($endDate)';
  }

  @override
  String invoiceWarningContractNotStarted(
    String invoiceDate,
    String contractNumber,
    String startDate,
  ) {
    return 'La facture datée du $invoiceDate est antérieure au début du contrat $contractNumber ($startDate)';
  }

  @override
  String invoiceWarningContractTerminated(String contractNumber) {
    return 'Dépense enregistrée sur le contrat résilié $contractNumber';
  }

  @override
  String invoiceWarningContractCancelled(String contractNumber) {
    return 'Dépense enregistrée sur le contrat annulé $contractNumber';
  }

  @override
  String invoiceWarningContractVendorMismatch(String contractNumber) {
    return 'Le fournisseur de la facture ne correspond pas à celui du contrat $contractNumber';
  }

  @override
  String invoiceWarningContractSpendLimitExceeded(
    String cumulativeSpend,
    String contractNumber,
    String spendLimit,
  ) {
    return 'La dépense cumulée $cumulativeSpend dépasse la limite $spendLimit du contrat $contractNumber';
  }

  @override
  String invoiceWarningContractSpendLimitExceededNotToExceed(
    String cumulativeSpend,
    String contractNumber,
    String spendLimit,
  ) {
    return 'La dépense cumulée $cumulativeSpend dépasse la limite $spendLimit du contrat $contractNumber (non dépassable)';
  }

  @override
  String invoiceWarningContractCurrencyMismatch(
    String invoiceCurrency,
    String contractNumber,
    String contractCurrency,
  ) {
    return 'La facture est en $invoiceCurrency mais le contrat $contractNumber est en $contractCurrency — sa limite de dépense n’a pas été vérifiée';
  }

  @override
  String invoiceWarningContractCurrencyMismatchInvoiceCurrencyUnknown(
    String contractNumber,
    String contractCurrency,
  ) {
    return 'La facture n’indique aucune devise valide : la limite de dépense en $contractCurrency du contrat $contractNumber n’a pas été vérifiée';
  }

  @override
  String invoiceWarningContractGlNotAllowed(
    String glAccount,
    String contractNumber,
  ) {
    return 'Le compte général $glAccount est en dehors des comptes autorisés du contrat $contractNumber';
  }

  @override
  String invoiceWarningLateFeeOnTimePayment(
    String item,
    String amount,
    String previousInvoiceNumber,
    String paidOn,
    String dueDate,
  ) {
    return '$item ($amount) ressemble à une pénalité de retard ou à des frais financiers, mais la facture précédente $previousInvoiceNumber de ce fournisseur a été payée le $paidOn (échéance le $dueDate)';
  }

  @override
  String invoiceWarningChargeNotInContract(
    String item,
    String amount,
    String contractNumber,
  ) {
    return '$item ($amount) ne correspond à aucune ligne ni à aucun frais autorisé du contrat $contractNumber';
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
    return 'Les montants ne concordent pas : sous-total ($subtotal) + taxe ($tax) + livraison ($shipping) − remise ($discount) = $expected, mais le total est $amount.';
  }

  @override
  String invoiceWarningSelfCorrectionDateOrdering(
    String dueDate,
    String invoiceDate,
  ) {
    return 'La date d’échéance ($dueDate) est antérieure à la date de facture ($invoiceDate).';
  }

  @override
  String invoiceWarningItemisedShippingDropped(
    String shipping,
    String lineNumber,
  ) {
    return 'Les frais de port de $shipping figurent déjà à la ligne $lineNumber de cette facture : ils n\'ont donc pas été comptés une seconde fois dans l\'en-tête. Vérifiez le total sur le document.';
  }

  @override
  String invoiceWarningSelfCorrectionLineItemsSum(
    String lineItemsTotal,
    String amount,
  ) {
    return 'Le total des lignes ($lineItemsTotal) ne correspond pas au montant de la facture ($amount).';
  }

  @override
  String invoiceWarningSelfCorrectionCurrencyConflict(
    String printedCurrency,
    String fieldCurrency,
  ) {
    return 'Les montants sont libellés en $printedCurrency, mais la devise de la facture indique $fieldCurrency. Les montants ont été laissés vides — saisissez-les depuis le document.';
  }

  @override
  String invoiceWarningSelfCorrectionCurrencyMixed(String printedCurrencies) {
    return 'Les montants sont libellés dans plusieurs devises ($printedCurrencies). Les montants ont été laissés vides — saisissez-les depuis le document.';
  }

  @override
  String invoiceWarningSelfCorrectionLineItemMath(
    String lineNumber,
    String quantity,
    String unitPrice,
    String expected,
    String total,
  ) {
    return 'Ligne $lineNumber : $quantity × $unitPrice = $expected, mais le total est $total.';
  }

  @override
  String invoiceWarningGlCodesNotInChart(String codes) {
    return 'Comptes généraux absents du plan comptable actif, non imputés : $codes';
  }

  @override
  String invoiceWarningGlCodeStalePrior(String code) {
    return 'Le compte général « $code » mis en cache pour ce fournisseur n’est plus dans le plan comptable actif.';
  }

  @override
  String invoicePoMatchIssuePoNotFound(String poNumber) {
    return 'Commande $poNumber introuvable';
  }

  @override
  String invoicePoMatchIssueCurrencyMismatch(
    String invoiceCurrency,
    String poCurrency,
  ) {
    return 'Devises différentes : facture en $invoiceCurrency, commande en $poCurrency — montants non comparés';
  }

  @override
  String invoicePoMatchIssueCurrencyMismatchInvoiceCurrencyUnknown(
    String poCurrencies,
  ) {
    return 'Devises différentes : facture sans devise valide, commandes en $poCurrencies — montants non comparés';
  }

  @override
  String get invoicePoMatchIssuePoCancelled =>
      'Commande annulée — montants non comparés';

  @override
  String get invoicePoMatchIssuePoNotIssued =>
      'Commande pas encore approuvée dans le système comptable — montants non comparés';

  @override
  String get invoicePoMatchIssuePoTotalUnverifiable =>
      'Total de la commande non confirmé par le système comptable lors de la dernière synchronisation — montants non comparés';

  @override
  String invoicePoMatchIssueAmountMismatch(
    String invoiceAmount,
    String poTotal,
    String variancePct,
  ) {
    return 'Écart de montant : facture $invoiceAmount contre commande $poTotal ($variancePct)';
  }

  @override
  String invoicePoMatchIssueAmountMismatchPoCurrencyUnknown(
    String invoiceAmount,
    String poTotal,
    String variancePct,
  ) {
    return 'Écart de montant : facture $invoiceAmount contre commande $poTotal ($variancePct)';
  }

  @override
  String invoicePoMatchIssueAmountMismatchCurrencyUnknown(
    String invoiceAmount,
    String poTotal,
    String variancePct,
  ) {
    return 'Écart de montant : facture $invoiceAmount contre commande $poTotal ($variancePct)';
  }

  @override
  String invoicePoMatchIssuePartialReceipt(String receivedPct) {
    return 'Réception partielle : $receivedPct de la quantité commandée reçue';
  }

  @override
  String invoicePoMatchIssueOverReceipt(
    String receivedQuantity,
    String orderedQuantity,
    String excessQuantity,
  ) {
    return 'Sur-réception : $receivedQuantity reçues contre $orderedQuantity commandées (+$excessQuantity)';
  }

  @override
  String get invoicePoMatchIssueInspectionFailed => 'Contrôle qualité échoué';

  @override
  String invoicePoMatchIssueInspectionFailedNotes(String notes) {
    return 'Contrôle qualité échoué : $notes';
  }

  @override
  String invoicePoMatchIssuePartialAcceptance(String acceptedQuantity) {
    return 'Acceptation partielle : $acceptedQuantity de la quantité commandée acceptées';
  }

  @override
  String get invoicePoMatchIssuePartialAcceptanceUnquantified =>
      'Acceptation partielle : une partie de la quantité commandée acceptée';

  @override
  String get invoicePoMatchIssueInspectionRequiredMissing =>
      'Contrôle qualité requis mais absent';

  @override
  String get exceptionDescriptionMissingDataAfterExtraction =>
      'Champs obligatoires manquants après l’extraction';

  @override
  String exceptionDescriptionPriceVarianceFindings(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count lignes',
      one: '$count ligne',
    );
    return 'Écart de prix par rapport à l’historique du fournisseur sur $_temp0';
  }

  @override
  String exceptionDescriptionContractNoncompliantFindings(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count constats de conformité au contrat',
      one: '$count constat de conformité au contrat',
    );
    return '$_temp0';
  }

  @override
  String exceptionDescriptionBillingDriftFindings(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count constats de dérive de facturation',
      one: '$count constat de dérive de facturation',
    );
    return '$_temp0';
  }

  @override
  String exceptionDescriptionErpPaidUnrecordedBlockingException(String erp) {
    return '$erp indique que cette facture est payée, mais FeohLedger n\'a pas pu enregistrer ce paiement : une autre exception sur cette facture bloque le paiement. Résolvez cette exception et FeohLedger enregistrera le paiement automatiquement.';
  }

  @override
  String get exceptionDescriptionErpPaidUnrecordedBlockingExceptionUnnamed =>
      'Votre système comptable indique que cette facture est payée, mais FeohLedger n\'a pas pu enregistrer ce paiement : une autre exception sur cette facture bloque le paiement. Résolvez cette exception et FeohLedger enregistrera le paiement automatiquement.';

  @override
  String exceptionDescriptionErpPaidUnrecordedInRun(String erp) {
    return '$erp indique que cette facture est payée, mais FeohLedger n\'a pas pu enregistrer ce paiement : la facture figure aussi dans un cycle de paiement FeohLedger, le fournisseur pourrait donc être payé deux fois. Retirez-la du cycle ou annulez le cycle, puis enregistrez le paiement du système comptable depuis cette exception.';
  }

  @override
  String get exceptionDescriptionErpPaidUnrecordedInRunUnnamed =>
      'Votre système comptable indique que cette facture est payée, mais FeohLedger n\'a pas pu enregistrer ce paiement : la facture figure aussi dans un cycle de paiement FeohLedger, le fournisseur pourrait donc être payé deux fois. Retirez-la du cycle ou annulez le cycle, puis enregistrez le paiement du système comptable depuis cette exception.';

  @override
  String exceptionDescriptionErpPaidUnrecordedPaymentLive(String erp) {
    return '$erp indique que cette facture est payée, mais FeohLedger n\'a pas pu enregistrer ce paiement : FeohLedger a son propre paiement en cours pour cette facture, le fournisseur pourrait donc être payé deux fois. Annulez ce paiement si celui du système comptable est le vrai, puis enregistrez le paiement du système comptable depuis cette exception.';
  }

  @override
  String get exceptionDescriptionErpPaidUnrecordedPaymentLiveUnnamed =>
      'Votre système comptable indique que cette facture est payée, mais FeohLedger n\'a pas pu enregistrer ce paiement : FeohLedger a son propre paiement en cours pour cette facture, le fournisseur pourrait donc être payé deux fois. Annulez ce paiement si celui du système comptable est le vrai, puis enregistrez le paiement du système comptable depuis cette exception.';

  @override
  String exceptionDescriptionErpPaidUnrecordedCardLive(String erp) {
    return '$erp indique que cette facture est payée, mais FeohLedger n\'a pas pu enregistrer ce paiement : une carte virtuelle est encore active pour cette facture, le fournisseur pourrait donc être payé deux fois. Annulez la carte, puis enregistrez le paiement du système comptable depuis cette exception.';
  }

  @override
  String get exceptionDescriptionErpPaidUnrecordedCardLiveUnnamed =>
      'Votre système comptable indique que cette facture est payée, mais FeohLedger n\'a pas pu enregistrer ce paiement : une carte virtuelle est encore active pour cette facture, le fournisseur pourrait donc être payé deux fois. Annulez la carte, puis enregistrez le paiement du système comptable depuis cette exception.';

  @override
  String exceptionDescriptionErpPaidUnrecordedCreditConflict(String erp) {
    return '$erp indique que cette facture est payée, mais FeohLedger n\'a pas pu enregistrer ce paiement : un avoir appliqué ne correspond plus au fournisseur ou à la devise de cette facture, le montant dû ne peut donc pas être établi. Corrigez l\'avoir, puis enregistrez le paiement du système comptable depuis cette exception.';
  }

  @override
  String get exceptionDescriptionErpPaidUnrecordedCreditConflictUnnamed =>
      'Votre système comptable indique que cette facture est payée, mais FeohLedger n\'a pas pu enregistrer ce paiement : un avoir appliqué ne correspond plus au fournisseur ou à la devise de cette facture, le montant dû ne peut donc pas être établi. Corrigez l\'avoir, puis enregistrez le paiement du système comptable depuis cette exception.';

  @override
  String exceptionDescriptionErpPaidUnrecordedNothingToPay(String erp) {
    return '$erp indique que cette facture est payée, mais FeohLedger n\'a pas pu enregistrer ce paiement : des avoirs couvrent déjà la totalité de la facture, il n\'y a donc aucun paiement à enregistrer. Vérifiez la facture dans le système comptable, puis résolvez cette exception.';
  }

  @override
  String get exceptionDescriptionErpPaidUnrecordedNothingToPayUnnamed =>
      'Votre système comptable indique que cette facture est payée, mais FeohLedger n\'a pas pu enregistrer ce paiement : des avoirs couvrent déjà la totalité de la facture, il n\'y a donc aucun paiement à enregistrer. Vérifiez la facture dans le système comptable, puis résolvez cette exception.';

  @override
  String exceptionDescriptionErpPaidUnrecordedNotPayable(String erp) {
    return '$erp indique que cette facture est payée, mais FeohLedger n\'a pas pu enregistrer ce paiement : la facture n\'est pas à un statut qui permet de la marquer comme payée. Vérifiez la facture, puis enregistrez le paiement du système comptable depuis cette exception ou résolvez-la.';
  }

  @override
  String get exceptionDescriptionErpPaidUnrecordedNotPayableUnnamed =>
      'Votre système comptable indique que cette facture est payée, mais FeohLedger n\'a pas pu enregistrer ce paiement : la facture n\'est pas à un statut qui permet de la marquer comme payée. Vérifiez la facture, puis enregistrez le paiement du système comptable depuis cette exception ou résolvez-la.';

  @override
  String exceptionDescriptionErpPaidUnrecordedAmountMismatch(String erp) {
    return '$erp indique que cette facture est payée, mais FeohLedger n\'a pas pu enregistrer ce paiement : le montant indiqué comme payé ne correspond pas à ce que cette facture doit dans FeohLedger, après avoirs et éventuel escompte pour paiement anticipé. Vérifiez la facture dans le système comptable et dans FeohLedger, corrigez celle qui est erronée, puis enregistrez le paiement du système comptable depuis cette exception ou résolvez-la.';
  }

  @override
  String get exceptionDescriptionErpPaidUnrecordedAmountMismatchUnnamed =>
      'Votre système comptable indique que cette facture est payée, mais FeohLedger n\'a pas pu enregistrer ce paiement : le montant indiqué comme payé ne correspond pas à ce que cette facture doit dans FeohLedger, après avoirs et éventuel escompte pour paiement anticipé. Vérifiez la facture dans le système comptable et dans FeohLedger, corrigez celle qui est erronée, puis enregistrez le paiement du système comptable depuis cette exception ou résolvez-la.';

  @override
  String exceptionDescriptionErpPaidUnrecordedOther(String erp) {
    return '$erp indique que cette facture est payée, mais FeohLedger n\'a pas pu enregistrer ce paiement : FeohLedger a refusé de l\'enregistrer. Vérifiez la facture, puis enregistrez le paiement du système comptable depuis cette exception ou résolvez-la.';
  }

  @override
  String get exceptionDescriptionErpPaidUnrecordedOtherUnnamed =>
      'Votre système comptable indique que cette facture est payée, mais FeohLedger n\'a pas pu enregistrer ce paiement : FeohLedger a refusé de l\'enregistrer. Vérifiez la facture, puis enregistrez le paiement du système comptable depuis cette exception ou résolvez-la.';

  @override
  String exceptionDescriptionErpPaidWithdrawn(String erp) {
    return '$erp a indiqué que cette facture était payée, mais ne l\'affiche plus comme payée. FeohLedger n\'a pas enregistré ce paiement. Vérifiez la facture dans le système comptable : si elle est toujours due, résolvez cette exception et payez-la comme d\'habitude.';
  }

  @override
  String get exceptionDescriptionErpPaidWithdrawnUnnamed =>
      'Votre système comptable a indiqué que cette facture était payée, mais ne l\'affiche plus comme payée. FeohLedger n\'a pas enregistré ce paiement. Vérifiez la facture dans le système comptable : si elle est toujours due, résolvez cette exception et payez-la comme d\'habitude.';

  @override
  String exceptionDescriptionErpPaidRetryFailed(String erp) {
    return '$erp indique que cette facture est payée, mais FeohLedger n\'a pas pu enregistrer ce paiement automatiquement. Vérifiez les informations, puis enregistrez le paiement du système comptable depuis cette exception.';
  }

  @override
  String get exceptionDescriptionErpPaidRetryFailedUnnamed =>
      'Votre système comptable indique que cette facture est payée, mais FeohLedger n\'a pas pu enregistrer ce paiement automatiquement. Vérifiez les informations, puis enregistrez le paiement du système comptable depuis cette exception.';

  @override
  String exceptionDescriptionErpSettledShort(String erp) {
    return '$erp indique que cette facture est payée, mais le propre paiement de FeohLedger a été réglé pour un montant inférieur à celui autorisé par la comptabilité fournisseurs ; la facture reste donc au statut « Paiement planifié ». Ouvrez le paiement et acceptez le montant réglé ou annulez le paiement.';
  }

  @override
  String get exceptionDescriptionErpSettledShortUnnamed =>
      'Votre système comptable indique que cette facture est payée, mais le propre paiement de FeohLedger a été réglé pour un montant inférieur à celui autorisé par la comptabilité fournisseurs ; la facture reste donc au statut « Paiement planifié ». Ouvrez le paiement et acceptez le montant réglé ou annulez le paiement.';

  @override
  String exceptionDescriptionErpVoidedAfterPost(String erp) {
    return '$erp indique que cette facture est annulée, mais FeohLedger l\'avait déjà transmise pour paiement ; elle n\'a donc pas été annulée ici. Vérifiez si un paiement est en route vers le fournisseur, et arrêtez-le ou récupérez-le si la facture est réellement annulée.';
  }

  @override
  String get exceptionDescriptionErpVoidedAfterPostUnnamed =>
      'Votre système comptable indique que cette facture est annulée, mais FeohLedger l\'avait déjà transmise pour paiement ; elle n\'a donc pas été annulée ici. Vérifiez si un paiement est en route vers le fournisseur, et arrêtez-le ou récupérez-le si la facture est réellement annulée.';

  @override
  String exceptionDescriptionErpVoidOutcomeUnknown(String erp) {
    return '$erp a peut-être annulé cette facture : FeohLedger y a lancé une annulation, mais n\'en connaît pas l\'issue. Vérifiez la facture dans le système comptable avant qu\'elle soit payée. Si elle est annulée, annulez-la de nouveau depuis cette facture pour terminer ici ; résolvez ensuite cette exception.';
  }

  @override
  String get exceptionDescriptionErpVoidOutcomeUnknownUnnamed =>
      'Votre système comptable a peut-être annulé cette facture : FeohLedger y a lancé une annulation, mais n\'en connaît pas l\'issue. Vérifiez la facture dans le système comptable avant qu\'elle soit payée. Si elle est annulée, annulez-la de nouveau depuis cette facture pour terminer ici ; résolvez ensuite cette exception.';

  @override
  String exceptionDescriptionErpVoidOrphanedOutcomeUnknown(String erp) {
    return '$erp a peut-être annulé cette facture : FeohLedger y a envoyé une annulation, mais n\'en connaît pas l\'issue, et la facture a évolué ici avant que l\'annulation puisse être enregistrée. Vérifiez la facture dans le système comptable avant qu\'elle soit payée, puis résolvez cette exception une fois que vous savez si elle est toujours valable ou annulée.';
  }

  @override
  String get exceptionDescriptionErpVoidOrphanedOutcomeUnknownUnnamed =>
      'Votre système comptable a peut-être annulé cette facture : FeohLedger y a envoyé une annulation, mais n\'en connaît pas l\'issue, et la facture a évolué ici avant que l\'annulation puisse être enregistrée. Vérifiez la facture dans le système comptable avant qu\'elle soit payée, puis résolvez cette exception une fois que vous savez si elle est toujours valable ou annulée.';

  @override
  String get exceptionDescriptionErpCreditSettlement =>
      'Selon le système comptable, cette facture est réglée, au moins en partie, par un avoir fournisseur appliqué dans le système comptable. FeohLedger ne la paiera pas tant que quelqu\'un n\'aura pas confirmé ce qui reste dû.';

  @override
  String get exceptionDescriptionErpSettledNoPayment =>
      'Selon le système comptable, plus rien n\'est dû sur cette facture, mais aucun paiement n\'y est rattaché : un avoir y a été appliqué ou le solde passé en perte. FeohLedger ne la paiera pas tant que quelqu\'un n\'aura pas confirmé ce qui reste dû.';

  @override
  String get exceptionDescriptionErpPaidWhileScheduled =>
      'Selon le système comptable, cette facture a été payée par un paiement que FeohLedger n\'a pas effectué, alors qu\'un paiement FeohLedger est planifié pour elle. Arrêtez ou annulez l\'un des deux avant qu\'ils n\'atteignent tous deux le fournisseur.';

  @override
  String get exceptionDescriptionErpPaidWhilePaymentInFlight =>
      'Selon le système comptable, cette facture est payée alors que le paiement FeohLedger correspondant n\'est pas encore terminé. Vérifiez si cette écriture est le paiement FeohLedger ou un second paiement avant d\'annuler quoi que ce soit.';

  @override
  String get exceptionDescriptionErpPaidTwice =>
      'FeohLedger a payé cette facture, et selon le système comptable elle a aussi été payée par un paiement que FeohLedger n\'a pas effectué : le fournisseur a peut-être été payé deux fois. Récupérez l\'un des paiements.';

  @override
  String get exceptionDescriptionErpPartlyPaidOutside =>
      'Selon le système comptable, une partie de cette facture a été payée ou créditée en dehors de FeohLedger ; un paiement FeohLedger du montant total la surpaierait. Rapprochez ce qui reste dû avant de payer.';

  @override
  String get exceptionDescriptionErpRecordedPaymentWithdrawn =>
      'Le système comptable a indiqué que cette facture était payée et FeohLedger a enregistré ce paiement, mais le système comptable ne l\'affiche plus comme payée (le paiement y a été supprimé ou annulé). Confirmez si elle est toujours due.';

  @override
  String get exceptionDescriptionErpBillDeletedBlocking =>
      'La pièce sous laquelle cette facture a été comptabilisée a été supprimée ou annulée dans le système comptable ; FeohLedger ne la paiera pas tant que quelqu\'un n\'aura pas confirmé qu\'elle est toujours due.';

  @override
  String get exceptionDescriptionErpBillDeleted =>
      'La pièce sous laquelle cette facture a été comptabilisée a été supprimée ou annulée dans le système comptable. Vérifiez que les comptes concordent toujours.';

  @override
  String get exceptionDescriptionErpBillUnlinkedNoDocument =>
      'FeohLedger ne peut pas vérifier la pièce de cette facture dans le système comptable, car le système comptable n\'a pas indiqué quelle pièce il a créée lors de la comptabilisation ; elle ne sera donc pas payée. Vérifiez dans le système comptable si elle est toujours due, puis enregistrez-la comme payée en dehors de FeohLedger ou comptabilisez-la à nouveau.';

  @override
  String get exceptionDescriptionErpBillUnlinkedNoCompany =>
      'FeohLedger ne peut pas vérifier la pièce de cette facture dans le système comptable, car la comptabilisation n\'a pas enregistré la société du système comptable concernée ; elle ne sera donc pas payée. Vérifiez dans le système comptable si elle est toujours due, puis enregistrez-la comme payée en dehors de FeohLedger ou comptabilisez-la à nouveau.';

  @override
  String get exceptionDescriptionErpBillUnlinkedOtherCompany =>
      'FeohLedger ne peut pas vérifier la pièce de cette facture dans le système comptable, car elle a été comptabilisée dans une autre société du système comptable que celle connectée actuellement ; elle ne sera donc pas payée. Vérifiez dans le système comptable si elle est toujours due, puis enregistrez-la comme payée en dehors de FeohLedger ou comptabilisez-la à nouveau.';

  @override
  String get exceptionDescriptionErpBillRecordDeleted =>
      'FeohLedger ne peut pas vérifier la pièce de cette facture, car le lien a été supprimé avec les données d\'une société du système comptable déconnectée. Vérifiez dans cette société si la pièce a déjà été payée, puis résolvez cette exception pour permettre à FeohLedger de la payer.';

  @override
  String get exceptionDescriptionErpDispatchStoppedPaid =>
      'FeohLedger s\'apprêtait à payer cette facture, mais selon le système comptable sa pièce est déjà payée. Le paiement a été arrêté avant tout mouvement d\'argent. Confirmez ce qui reste dû avant de la payer ; si une carte virtuelle a déjà été émise pour cette facture, annulez-la.';

  @override
  String get exceptionDescriptionErpDispatchStoppedPartiallyPaid =>
      'FeohLedger s\'apprêtait à payer cette facture, mais selon le système comptable sa pièce est partiellement payée. Le paiement a été arrêté avant tout mouvement d\'argent. Confirmez ce qui reste dû avant de la payer ; si une carte virtuelle a déjà été émise pour cette facture, annulez-la.';

  @override
  String get exceptionDescriptionErpDispatchStoppedDeleted =>
      'FeohLedger s\'apprêtait à payer cette facture, mais selon le système comptable sa pièce est supprimée ou annulée. Le paiement a été arrêté avant tout mouvement d\'argent. Confirmez ce qui reste dû avant de la payer ; si une carte virtuelle a déjà été émise pour cette facture, annulez-la.';

  @override
  String get exceptionDescriptionErpDispatchStoppedUnconfirmed =>
      'FeohLedger s\'apprêtait à payer cette facture, mais le système comptable n\'a pas pu confirmer que sa pièce est toujours ouverte et impayée. Le paiement a été arrêté avant tout mouvement d\'argent. Confirmez ce qui reste dû avant de la payer ; si une carte virtuelle a déjà été émise pour cette facture, annulez-la.';

  @override
  String get exceptionDescriptionErpReportedPaymentVoided =>
      'Un paiement signalé par le système comptable a été annulé dans FeohLedger, mais le système comptable affiche peut-être encore la facture comme payée. FeohLedger ne la paiera plus tant que quelqu\'un n\'aura pas confirmé que le paiement du système comptable est annulé.';

  @override
  String exceptionDescriptionErpPaymentWritebackFailed(String erp) {
    return '$erp n\'a pas enregistré le paiement de cette facture : elle y apparaît donc toujours comme impayée alors que l\'argent a été versé. Corrigez ce qui l\'a empêché, puis utilisez « Relancer l’enregistrement dans le système comptable » sur le lot de paiement concerné, dans Paiements.';
  }

  @override
  String get exceptionDescriptionErpPaymentWritebackFailedUnnamed =>
      'Votre système comptable n\'a pas enregistré le paiement de cette facture : elle y apparaît donc toujours comme impayée alors que l\'argent a été versé. Corrigez ce qui l\'a empêché, puis utilisez « Relancer l’enregistrement dans le système comptable » sur le lot de paiement concerné, dans Paiements.';

  @override
  String exceptionDescriptionErpPaymentWritebackUnconfirmed(
    String erp,
    String marker,
  ) {
    return '$erp affiche peut-être déjà le paiement de cette facture : FeohLedger l\'a envoyé mais n\'a pas pu confirmer son enregistrement. Cherchez sur la facture un paiement portant la référence « $marker » avant d\'en enregistrer un.';
  }

  @override
  String exceptionDescriptionErpPaymentWritebackUnconfirmedUnnamed(
    String marker,
  ) {
    return 'Votre système comptable affiche peut-être déjà le paiement de cette facture : FeohLedger l\'a envoyé mais n\'a pas pu confirmer son enregistrement. Cherchez sur la facture un paiement portant la référence « $marker » avant d\'en enregistrer un.';
  }

  @override
  String exceptionDescriptionErpPaymentWritebackBalanceOpen(
    String erp,
    String amount,
  ) {
    return '$erp a enregistré le paiement de cette facture, mais elle y affiche encore $amount restant dû (un escompte ou un avoir pris dans FeohLedger). Soldez l\'écart dans le système comptable.';
  }

  @override
  String exceptionDescriptionErpPaymentWritebackBalanceOpenUnnamed(
    String amount,
  ) {
    return 'Votre système comptable a enregistré le paiement de cette facture, mais elle y affiche encore $amount restant dû (un escompte ou un avoir pris dans FeohLedger). Soldez l\'écart dans le système comptable.';
  }

  @override
  String exceptionDescriptionErpDiscountCreditPending(
    String erp,
    String amount,
    String credit,
  ) {
    return '$erp a enregistré le paiement de cette facture, mais elle y affiche encore $amount restant dû. FeohLedger a comptabilisé l\'avoir $credit pour l\'escompte pour paiement anticipé et l\'imputera : n\'en comptabilisez pas un autre.';
  }

  @override
  String exceptionDescriptionErpDiscountCreditPendingUnnamed(
    String amount,
    String credit,
  ) {
    return 'Votre système comptable a enregistré le paiement de cette facture, mais elle y affiche encore $amount restant dû. FeohLedger a comptabilisé l\'avoir $credit pour l\'escompte pour paiement anticipé et l\'imputera : n\'en comptabilisez pas un autre.';
  }

  @override
  String exceptionDescriptionErpDiscountCreditPendingUnidentified(
    String erp,
    String amount,
    String marker,
  ) {
    return '$erp a enregistré le paiement de cette facture, mais elle y affiche encore $amount restant dû. FeohLedger a peut-être comptabilisé un avoir pour cet escompte : recherchez « $marker » avant d\'en comptabiliser un.';
  }

  @override
  String exceptionDescriptionErpDiscountCreditPendingUnidentifiedUnnamed(
    String amount,
    String marker,
  ) {
    return 'Votre système comptable a enregistré le paiement de cette facture, mais elle y affiche encore $amount restant dû. FeohLedger a peut-être comptabilisé un avoir pour cet escompte : recherchez « $marker » avant d\'en comptabiliser un.';
  }

  @override
  String exceptionDescriptionErpPaymentWritebackDeferred(String erp) {
    return '$erp n\'a pas été informé des paiements effectués ici : ses identifiants sont suspendus jusqu\'à leur confirmation dans Paramètres suspendus. Ces factures y restent ouvertes, ne les payez donc pas là-bas ; FeohLedger enregistre les paiements dès que les identifiants sont confirmés.';
  }

  @override
  String get exceptionDescriptionErpPaymentWritebackDeferredUnnamed =>
      'Votre système comptable n\'a pas été informé des paiements effectués ici : ses identifiants sont suspendus jusqu\'à leur confirmation dans Paramètres suspendus. Ces factures y restent ouvertes, ne les payez donc pas là-bas ; FeohLedger enregistre les paiements dès que les identifiants sont confirmés.';

  @override
  String exceptionDescriptionErpPaymentVoidWritebackFailed(String erp) {
    return '$erp affiche toujours cette facture comme payée par un paiement annulé dans FeohLedger, car son annulation dans le système comptable a échoué. Annulez ce paiement dans le système comptable pour que les comptes concordent.';
  }

  @override
  String get exceptionDescriptionErpPaymentVoidWritebackFailedUnnamed =>
      'Votre système comptable affiche toujours cette facture comme payée par un paiement annulé dans FeohLedger, car son annulation dans le système comptable a échoué. Annulez ce paiement dans le système comptable pour que les comptes concordent.';

  @override
  String exceptionDescriptionErpDiscountCreditStalled(String erp) {
    return '$erp contient peut-être un avoir d\'escompte pour paiement anticipé que FeohLedger a créé pour le paiement de cette facture sans pouvoir l\'imputer ni l\'annuler automatiquement. Recherchez-y l\'avoir marqué « FeohLedger discount » avec l\'identifiant de ce paiement, puis imputez-le ou supprimez-le pour que l\'escompte ne soit compté qu\'une fois.';
  }

  @override
  String get exceptionDescriptionErpDiscountCreditStalledUnnamed =>
      'Votre système comptable contient peut-être un avoir d\'escompte pour paiement anticipé que FeohLedger a créé pour le paiement de cette facture sans pouvoir l\'imputer ni l\'annuler automatiquement. Recherchez-y l\'avoir marqué « FeohLedger discount » avec l\'identifiant de ce paiement, puis imputez-le ou supprimez-le pour que l\'escompte ne soit compté qu\'une fois.';

  @override
  String get exceptionDescriptionErpSyncBackFailed =>
      'Le paiement de cette facture a été réglé, mais FeohLedger n\'a pas pu finir de l\'enregistrer : la facture n\'est donc pas passée à « Payée » alors que l\'argent est parti. Rien ne le relance automatiquement : utilisez « Relancer l’enregistrement dans le système comptable » sur le lot de paiement concerné, dans Paiements.';

  @override
  String exceptionDescriptionExtractionFailed(String errorClass) {
    return 'Échec de l’extraction : $errorClass';
  }

  @override
  String exceptionDescriptionPositivePayAlteredAmount(String checkNumber) {
    return 'Retour Positive Pay : chèque $checkNumber au montant modifié';
  }

  @override
  String exceptionDescriptionPositivePayNotOnFile(String checkNumber) {
    return 'Retour Positive Pay : chèque $checkNumber absent du fichier d’émission';
  }

  @override
  String get exceptionDescriptionVendorBankChanged =>
      'Les coordonnées bancaires du fournisseur ont changé ; vérifiez-les avant le paiement.';

  @override
  String get exceptionDescriptionPayeeChangedSincePaid =>
      'Le bénéficiaire a changé depuis le dernier paiement de cette facture ; vérifiez-le avant de payer à nouveau.';

  @override
  String get exceptionDescriptionPayeeUnrecordedAfterMerge =>
      'Le fournisseur a été fusionné depuis le dernier paiement de cette facture, et ce paiement n\'a enregistré aucun bénéficiaire ; vérifiez avant de payer à nouveau.';

  @override
  String exceptionDescriptionApprovalChainConflict(String levels) {
    return 'La chaîne d\'approbation ne peut pas aboutir à $levels : au moins un approbateur désigné à ce niveau a participé à la création de cette facture ; la séparation des tâches refuse donc son approbation, il reste trop peu d\'approbateurs pour signer et aucune escalade ne peut le remplacer. Rejetez-la, faites-la saisir à nouveau par une personne qui n\'est pas approbatrice à ce niveau, et modifiez le niveau dans la définition du workflow pour les factures futures.';
  }

  @override
  String exceptionDescriptionApprovalChainCfoShortfall(String levels) {
    return 'La chaîne d\'approbation ne peut pas aboutir à $levels : cette facture exige l\'approbation d\'un CFO, et trop peu des approbateurs qui peuvent encore y signer sont CFO ou ont un CFO comme délégué en cas d\'absence. Aucune escalade ne peut en ajouter assez. Un approbateur désigné à ce niveau peut choisir comme délégué en cas d\'absence un CFO libre d\'approuver cette facture. Sinon, rejetez-la, désignez un CFO à ce niveau dans la définition du workflow et faites-la saisir à nouveau.';
  }

  @override
  String exceptionDescriptionApprovalChainOpenLevelNoCfo(String levels) {
    return 'La chaîne d\'approbation ne peut pas aboutir à $levels : cette facture exige l\'approbation d\'un CFO, et aucune personne active de cet espace de travail n\'a le rôle de CFO. Donnez le rôle de CFO à quelqu\'un ; cette personne pourra alors l\'approuver et la facture poursuivra son parcours.';
  }

  @override
  String exceptionDescriptionApprovalChainOpenLevelTooFewCfos(String levels) {
    return 'La chaîne d\'approbation ne peut pas aboutir à $levels : chaque approbation que cette facture exige à ce niveau doit venir d\'un CFO différent, et trop peu de personnes de cet espace de travail ont le rôle de CFO. Donnez le rôle de CFO à d\'autres personnes qui ne sont pas impliquées dans cette facture ; dès qu\'elles seront assez nombreuses à l\'avoir approuvée, la facture poursuivra son parcours.';
  }

  @override
  String exceptionDescriptionApprovalChainOpenLevelCfosRefused(String levels) {
    return 'La chaîne d\'approbation ne peut pas aboutir à $levels : cette facture exige l\'approbation d\'un CFO, et trop peu de CFO de cet espace de travail peuvent la donner. Un CFO impliqué dans cette facture, ou qui signe un autre niveau de sa chaîne, ne peut pas y signer. Donnez le rôle de CFO à une autre personne qui le peut ; elle pourra alors l\'approuver et la facture poursuivra son parcours.';
  }

  @override
  String exceptionDescriptionComplianceHoldFindings(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count motifs',
      one: '$count motif',
    );
    return 'Paiement suspendu pour contrôle de conformité ($_temp0)';
  }

  @override
  String get exceptionDescriptionComplianceNoScreenableVendor =>
      'Aucun fournisseur vérifiable sur la facture';

  @override
  String exceptionDescriptionComplianceProviderUnavailable(String provider) {
    return 'Le contrôle des sanctions n’a pas pu s’exécuter : aucun adaptateur pour le fournisseur configuré « $provider »';
  }

  @override
  String exceptionDescriptionComplianceReviewRequired(
    String provider,
    String matchedList,
  ) {
    return 'Le contrôle du fournisseur via $provider nécessite un examen ($matchedList)';
  }

  @override
  String exceptionDescriptionComplianceReviewRequiredUnlisted(String provider) {
    return 'Le contrôle du fournisseur via $provider nécessite un examen (voir l’enregistrement du contrôle)';
  }

  @override
  String exceptionDescriptionComplianceScreeningFailed(String provider) {
    return 'Le contrôle des sanctions n’a reçu aucune réponse exploitable de $provider';
  }

  @override
  String exceptionDescriptionComplianceUnrecognisedResult(
    String provider,
    String result,
  ) {
    return 'Le contrôle du fournisseur via $provider a renvoyé un résultat inconnu « $result » ; traité comme nécessitant un examen';
  }

  @override
  String exceptionDescriptionComplianceAdverseMedia(String provider) {
    return 'Le contrôle du fournisseur via $provider a relevé des informations défavorables dans les médias ; examen par la comptabilité fournisseurs requis';
  }

  @override
  String get exceptionDescriptionComplianceAdverseMediaUnnamedProvider =>
      'Le contrôle du fournisseur a relevé des informations défavorables dans les médias ; examen par la comptabilité fournisseurs requis';

  @override
  String exceptionDescriptionComplianceAmlSpend(
    String projected,
    String threshold,
  ) {
    return 'Les dépenses des 12 derniers mois auprès de ce fournisseur atteindraient $projected (seuil $threshold) ; examen par la comptabilité fournisseurs requis';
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
      other: '$excluded paiements ont été exclus',
      one: '$excluded paiement a été exclu',
    );
    return 'Les dépenses des 12 derniers mois auprès de ce fournisseur atteindraient au moins $projected (seuil $threshold) ; examen par la comptabilité fournisseurs requis. $_temp0 faute de montant dans la devise de référence : le total réel est donc plus élevé';
  }

  @override
  String exceptionDescriptionPaymentAgedOut(
    String paymentId,
    String hours,
    String invoiceStatus,
  ) {
    return 'Le paiement $paymentId était toujours en cours après $hours h et le rapprochement l’a marqué en échec ; le circuit de paiement n’a jamais confirmé, l’argent a donc pu partir ou non. La facture est « $invoiceStatus ». Vérifiez auprès du prestataire puis annulez ou payez à nouveau : cette facture est exclue des nouveaux lots de paiement jusqu’à résolution.';
  }

  @override
  String exceptionDescriptionPaymentDispatchInDoubt(
    String paymentId,
    String failureCode,
  ) {
    return 'Le paiement $paymentId a échoué lors de l’envoi ($failureCode) alors que le prestataire l’avait peut-être déjà accepté ; l’argent a donc pu partir ou non. Vérifiez auprès du prestataire puis annulez ou payez à nouveau : cette facture est exclue des nouveaux lots de paiement jusqu’à résolution.';
  }

  @override
  String exceptionDescriptionPaymentDispatchInterruptedFailed(
    String paymentId,
  ) {
    return 'Le paiement $paymentId a échoué, mais une tentative d’envoi antérieure a été interrompue alors qu’il avait peut-être déjà atteint le prestataire ; l’argent a donc pu partir ou non. Vérifiez auprès du prestataire puis annulez ou payez à nouveau : cette facture est exclue des nouveaux lots de paiement jusqu’à résolution.';
  }

  @override
  String exceptionDescriptionPaymentDispatchInterruptedCancelled(
    String paymentId,
  ) {
    return 'Le paiement $paymentId a été annulé, mais une tentative d’envoi antérieure a été interrompue alors qu’il avait peut-être déjà atteint le prestataire ; l’argent a donc pu partir ou non. Vérifiez auprès du prestataire puis annulez ou payez à nouveau : cette facture est exclue des nouveaux lots de paiement jusqu’à résolution.';
  }

  @override
  String exceptionDescriptionPaymentVoidedInFlight(String paymentId) {
    return 'Le paiement $paymentId a été annulé alors qu’il était encore en cours, et le prestataire n’a pas confirmé l’avoir arrêté ; l’argent peut donc encore partir. Faites confirmer par le prestataire qu’il ne sera pas réglé avant de payer à nouveau cette facture : cette facture est exclue des nouveaux lots de paiement jusqu’à résolution.';
  }

  @override
  String exceptionDescriptionPaymentVoidedAfterSettlement(String paymentId) {
    return 'Le paiement $paymentId a été annulé après avoir été réglé, et rien n’indique que l’argent soit revenu. Faites confirmer par le prestataire ou le fournisseur qu’il a été restitué ou remboursé avant de payer à nouveau cette facture — cette facture est exclue de tout nouveau cycle de paiement jusqu’à résolution.';
  }

  @override
  String exceptionDescriptionPaymentCompletedAfterVoid(String paymentId) {
    return 'Le paiement $paymentId a été réglé chez le prestataire après avoir été annulé ici ; cette facture a donc pu être payée deux fois. Vérifiez le règlement auprès du prestataire et les autres paiements de cette facture, puis récupérez le doublon : cette facture est exclue des nouveaux lots de paiement jusqu’à résolution.';
  }

  @override
  String exceptionDescriptionPaymentCompletedAfterFailure(String paymentId) {
    return 'Le paiement $paymentId a été réglé chez le prestataire après avoir été enregistré ici comme échoué ; cette facture a donc pu être payée deux fois. Vérifiez le règlement auprès du prestataire et les autres paiements de cette facture, puis récupérez le doublon : cette facture est exclue des nouveaux lots de paiement jusqu’à résolution.';
  }

  @override
  String exceptionDescriptionCardSettledAfterCancel(String lastFour) {
    return 'La carte se terminant par $lastFour a été débitée après son annulation ; cette facture a donc pu être payée deux fois. Vérifiez le débit auprès du fournisseur de la carte et les autres paiements de cette facture, puis récupérez le doublon : cette facture est exclue des nouveaux lots de paiement jusqu’à résolution.';
  }

  @override
  String exceptionDescriptionErpPostedAfterLostClaim(String erpRef) {
    return 'L\'ERP contient la facture $erpRef pour cette facture, envoyée par une transmission qui n\'en était plus responsable : une seconde facture peut donc y exister. Vérifiez l\'ERP pour détecter un doublon avant de payer ou de réessayer — cette facture est exclue de toute nouvelle campagne de paiement jusqu\'à résolution.';
  }

  @override
  String exceptionDescriptionCardSettlementRefused(String lastFour) {
    return 'Un règlement sur la carte se terminant par $lastFour a été refusé car il n’indiquait aucun montant exploitable ; de l’argent a donc pu être débité sur la carte sans être enregistré. Vérifiez le débit auprès du fournisseur de la carte : la carte ne peut pas être annulée et cette facture est exclue des nouveaux lots de paiement jusqu’à résolution.';
  }

  @override
  String exceptionDescriptionCardClearingRefused(String lastFour) {
    return 'Un débit supplémentaire sur la carte se terminant par $lastFour n’a pas été enregistré ; le montant payé pour cette facture peut donc dépasser celui affiché. Vérifiez le débit auprès du fournisseur de la carte et enregistrez l’écart : cette facture est exclue des nouveaux lots de paiement jusqu’à résolution.';
  }

  @override
  String exceptionDescriptionSettlementCurrencyMismatch(
    String settledAmount,
    String settledCurrency,
    String authorizedAmount,
    String authorizedCurrency,
  ) {
    return 'Devise de règlement différente : le prestataire a déclaré $settledAmount $settledCurrency, mais ce paiement autorise $authorizedAmount $authorizedCurrency. De l’argent a circulé dans une devise non autorisée : rapprochez avec le prestataire avant de libérer cette facture.';
  }

  @override
  String exceptionDescriptionSettlementAmountOver(
    String settledAmount,
    String settledCurrency,
    String authorizedAmount,
    String authorizedCurrency,
    String variance,
  ) {
    return 'Montant de règlement différent : le prestataire a déclaré $settledAmount $settledCurrency, PLUS que les $authorizedAmount $authorizedCurrency autorisés (écart $variance). De l’argent a circulé pour un montant non autorisé : rapprochez avec le prestataire avant de libérer cette facture.';
  }

  @override
  String exceptionDescriptionSettlementAmountUnder(
    String settledAmount,
    String settledCurrency,
    String authorizedAmount,
    String authorizedCurrency,
    String variance,
  ) {
    return 'Montant de règlement différent : le prestataire a déclaré $settledAmount $settledCurrency, MOINS que les $authorizedAmount $authorizedCurrency autorisés (écart $variance). De l’argent a circulé pour un montant non autorisé : rapprochez avec le prestataire avant de libérer cette facture.';
  }

  @override
  String get warningsPoMatchStatusMatched => 'Rapproché';

  @override
  String get warningsPoMatchStatusMismatch => 'Écart';

  @override
  String get warningsPoMatchStatusPartial => 'Partiel';

  @override
  String get warningsPoMatchStatusNoPo => 'Aucune commande';

  @override
  String warningsPoMatchAnnouncement(String summary) {
    return 'Rapprochement commande : $summary';
  }

  @override
  String get codedRefusalInvoiceNotInReview =>
      'Cette facture n\'est pas en attente de revue ; elle ne peut donc être ni approuvée ni rejetée.';

  @override
  String get codedRefusalInvoiceBulkNotFound =>
      'Cette facture est introuvable dans l’entité sélectionnée.';

  @override
  String codedRefusalInvoiceStatusImmutable(String status) {
    return 'Cette facture est au statut $status : elle ne peut plus être modifiée.';
  }

  @override
  String get codedRefusalInvoiceStillExtracting =>
      'Cette facture est encore en cours de lecture. Attendez la fin de l’extraction.';

  @override
  String get codedRefusalInvoiceRecallOneAtATime =>
      'Une approbation se retire une facture à la fois, avec un motif : utilisez « Retirer l\'approbation » sur la facture.';

  @override
  String codedRefusalInvoiceBulkRefused(String status) {
    return 'Cette facture n\'a pas pu passer au statut $status.';
  }

  @override
  String get codedRefusalInvoiceChecksUnsettled =>
      'Les contrôles de cette facture n\'ont pas pu être terminés : les données dont ils dépendent changeaient sans cesse ou un service externe a mis trop de temps à répondre. Aucune modification de la facture n\'a été enregistrée. Veuillez réessayer.';

  @override
  String codedRefusalInvoiceRequiredFieldsMissing(String fields) {
    return 'Champs obligatoires manquants : $fields';
  }

  @override
  String codedRefusalInvoiceTransitionInvalid(String from, String to) {
    return 'Cette facture ne peut pas passer de $from à $to.';
  }

  @override
  String codedRefusalInvoiceTransitionRecallOnly(String from, String to) {
    return 'Cette facture ne peut passer de $from à $to qu\'en retirant son approbation, une facture à la fois : utilisez « Retirer l\'approbation » sur la facture.';
  }

  @override
  String get codedRefusalInvoiceOnceApprovedNotReread =>
      'Cette facture a déjà été approuvée : son document ne peut donc pas être relu. Retirez plutôt son approbation et corrigez-la.';

  @override
  String get invoicesBulkSkipNoReason => 'Aucun motif indiqué';

  @override
  String get invoicesBulkSkipNoNumber => 'Facture (sans numéro)';

  @override
  String get reviewVerdictsUnavailable =>
      'Impossible de vérifier ce que vous pouvez faire ici — tirez pour réessayer';

  @override
  String get reviewVerdictsChecking =>
      'Vérification de ce que vous pouvez faire ici…';

  @override
  String get payRecordOnlyBanner =>
      'FeohLedger enregistre les paiements mais ne les envoie jamais : payez depuis votre banque ou votre système comptable, puis enregistrez chaque paiement ici (le fichier bancaire d\'un lot est dans l\'application web).';

  @override
  String payRecordPrefilledFromErp(String erp) {
    return 'Renseigné à partir du paiement signalé par $erp. Vérifiez les informations avant de l\'enregistrer.';
  }

  @override
  String payRecordErpAmount(String erp) {
    return 'Montant payé selon $erp';
  }

  @override
  String payRecordSplitTitle(String erp) {
    return 'Mode de paiement selon $erp';
  }

  @override
  String get payRecordRailNotStated => 'Mode non indiqué';

  @override
  String get payRecordSplitMethod => 'Réparti entre les modes ci-dessus';

  @override
  String get payRecordSplitStands =>
      'Ce paiement a été effectué avec plusieurs modes de paiement : il est donc enregistré avec cette répartition. Un seul mode ne peut pas le décrire.';

  @override
  String get payRecordSplitDropped =>
      'La somme de ces parts ne correspond pas au montant payé : la répartition n\'est donc pas conservée. Le mode que vous choisissez est enregistré pour l\'ensemble du paiement.';

  @override
  String get payRecordSplitUnjudged =>
      'La conservation de cette répartition est décidée lors de l\'enregistrement du paiement. Si elle n\'est pas conservée, le mode que vous choisissez est enregistré pour l\'ensemble du paiement.';

  @override
  String get payRecordAction => 'Enregistrer comme payée';

  @override
  String payRecordActionLabel(String invoice) {
    return 'Enregistrer comme payée — facture $invoice';
  }

  @override
  String get payRecordTitle =>
      'Enregistrer un paiement effectué en dehors de FeohLedger';

  @override
  String get payRecordIntro =>
      'Utilisez cette option lorsque vous avez déjà payé le fournisseur depuis votre propre banque ou votre système comptable. FeohLedger enregistre le paiement et marque la facture comme payée. Aucun argent n\'est envoyé.';

  @override
  String get payRecordAmountOwed => 'Montant dû';

  @override
  String get payRecordAmountHint =>
      'Le montant dû complet est enregistré, net des avoirs appliqués et de tout escompte accepté encore valable à la date de paiement. Les paiements partiels ne peuvent pas être enregistrés.';

  @override
  String get payRecordMethod => 'Mode de paiement';

  @override
  String get payRecordReference => 'Référence';

  @override
  String get payRecordReferenceHint =>
      'Le numéro de chèque ou le numéro de confirmation de votre banque. Le rapprochement bancaire s\'appuie dessus.';

  @override
  String get payRecordPaidOn => 'Payé le';

  @override
  String get payRecordSubmit => 'Enregistrer comme payée';

  @override
  String get payRecordSubmitting => 'Enregistrement…';

  @override
  String payRecordRecorded(String invoice) {
    return 'Facture $invoice enregistrée comme payée';
  }

  @override
  String get payRecordFailed => 'Impossible d\'enregistrer le paiement';

  @override
  String get payRecordUnavailable =>
      'Cette facture ne peut pas encore être enregistrée comme payée.';

  @override
  String get payMethodBacs => 'BACS';

  @override
  String get payMethodFasterPayments => 'Faster Payments';

  @override
  String get payMethodChaps => 'CHAPS';

  @override
  String get payMethodCardOutside => 'Carte (hors FeohLedger)';

  @override
  String get payRunActionRecord => 'Enregistrer le lot comme payé…';

  @override
  String get payRunRecordTitle => 'Enregistrer le lot comme payé';

  @override
  String get payRunRecordIntro =>
      'Une fois les paiements acceptés par votre banque, enregistrez-les ici. Chaque paiement du lot est marqué comme terminé et sa facture comme payée. Rien n\'est envoyé.';

  @override
  String get payRunRecordReference => 'Référence de la remise bancaire';

  @override
  String get payRunRecordReferenceHint =>
      'Le numéro de confirmation attribué par votre banque à la remise. Le rapprochement bancaire s\'appuie dessus.';

  @override
  String payRunRecordSubmit(String amount) {
    return 'Enregistrer comme payé · $amount';
  }

  @override
  String payRunRecordRecorded(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count paiements enregistrés comme payés',
      one: '$count paiement enregistré comme payé',
    );
    return '$_temp0';
  }

  @override
  String get payRunRecordFailed => 'Impossible d\'enregistrer le lot';

  @override
  String get payRunRecordLoadFailed => 'Échec du chargement du lot de paiement';

  @override
  String get payRunStatusExported => 'Exporté';

  @override
  String get codedRefusalPaymentsRecordOnly =>
      'FeohLedger n\'envoie pas de paiements pour cette organisation. Payez le fournisseur depuis votre banque ou votre système comptable, puis enregistrez le paiement comme payé en dehors de FeohLedger.';

  @override
  String codedRefusalExternalPaymentForInvoice(String invoice, String reason) {
    return 'Facture $invoice : $reason';
  }

  @override
  String codedRefusalExternalPaymentNotPayable(String status) {
    return 'Seule une facture approuvée et non payée peut être enregistrée comme payée (celle-ci est au statut $status).';
  }

  @override
  String get codedRefusalExternalPaymentSegregation =>
      'Séparation des tâches : vous avez créé ou modifié cette facture, un autre utilisateur doit donc enregistrer son paiement.';

  @override
  String get codedRefusalExternalPaymentCardLive =>
      'Une carte virtuelle active est émise pour cette facture. Annulez la carte avant d\'enregistrer un paiement effectué autrement.';

  @override
  String get codedRefusalExternalPaymentCreditConflict =>
      'Un avoir appliqué ne correspond plus au fournisseur ou à la devise de cette facture : le montant dû ne peut donc pas être établi. Corrigez d\'abord la facture.';

  @override
  String get codedRefusalExternalPaymentNothingToPay =>
      'Cette facture est entièrement couverte par des avoirs appliqués : il n\'y a rien à enregistrer comme payé.';

  @override
  String codedRefusalExternalPaymentPaymentLive(String status) {
    return 'Un paiement de cette facture est déjà en cours ou réglé ($status). Annulez-le avant d\'enregistrer un paiement effectué autrement.';
  }

  @override
  String codedRefusalExternalPaymentInRun(String run) {
    return 'Cette facture fait partie du lot de paiement $run. Enregistrez tout le lot comme payé en dehors de FeohLedger, ou annulez d\'abord le lot.';
  }

  @override
  String codedRefusalExternalPaymentAmountMismatch(String amount) {
    return 'Le montant doit être égal à ce que doit la facture ($amount), net des avoirs appliqués et de tout escompte pour paiement anticipé accepté. Les paiements partiels ne peuvent pas être enregistrés.';
  }

  @override
  String codedRefusalExternalPaymentAmountChanged(
    String staged,
    String amount,
  ) {
    return 'Le montant dû sur cette facture a changé depuis la préparation du lot ($staged dans le lot, $amount dû maintenant) à cause d\'un avoir ou d\'un escompte pour paiement anticipé. Réglez l\'écart avec le fournisseur, puis enregistrez la facture seule.';
  }

  @override
  String get codedRefusalExternalPaymentErpSplit =>
      'D\'après le système comptable, cette facture a été payée avec plusieurs moyens de paiement. Enregistrez-la depuis son exception, qui conserve la répartition du paiement.';

  @override
  String codedRefusalExternalPaymentErpSplitInRun(String run) {
    return 'Cette facture fait partie du lot de paiement $run, et d\'après le système comptable elle a été payée avec plusieurs moyens de paiement, ce que seule son exception peut enregistrer. Annulez d\'abord le lot, puis enregistrez la facture depuis son exception.';
  }

  @override
  String get codedRefusalExternalPaymentPaidOnFuture =>
      'La date de paiement ne peut pas être dans le futur.';

  @override
  String get codedRefusalPaymentRunSegregation =>
      'Séparation des tâches : l\'utilisateur qui a créé ce lot de paiements ne peut pas aussi l\'approuver ou l\'exécuter. Un autre utilisateur doit le faire.';

  @override
  String get codedRefusalPaymentRunSegregationRecord =>
      'Séparation des tâches : l\'utilisateur qui a créé ce lot de paiements ne peut pas aussi l\'enregistrer comme payé. Un autre utilisateur doit le faire.';

  @override
  String get codedRefusalPaymentRunSegregationExport =>
      'Séparation des tâches : l\'utilisateur qui a créé ce lot de paiements ne peut pas aussi exporter son fichier bancaire. Un autre utilisateur doit le faire.';

  @override
  String get codedRefusalPaymentRunAwaitingCfo =>
      'Ce lot dépasse le seuil d\'approbation CFO de l\'organisation et attend la validation d\'un utilisateur ayant le rôle CFO.';

  @override
  String get codedRefusalMfaCodeInvalid =>
      'Ce code n\'est pas valide. Vérifiez votre application d\'authentification et réessayez.';

  @override
  String get codedRefusalMfaEmailCodeInvalid =>
      'Ce code n\'est pas valide ou a expiré. Demandez un nouveau code et réessayez.';

  @override
  String get codedRefusalPaymentRunNotRecordable =>
      'Seul un lot en brouillon, ou dont le fichier bancaire a été exporté, peut être enregistré comme payé.';

  @override
  String get codedRefusalPaymentRunNothingToRecord =>
      'Ce lot n\'a plus de paiements à enregistrer.';

  @override
  String get codedRefusalExternalPaymentBlockingException =>
      'Cette facture comporte une exception non résolue qui bloque le paiement. Résolvez-la avant d\'enregistrer la facture comme payée.';

  @override
  String get grRecordTitle => 'Enregistrer une réception de marchandises';

  @override
  String get grRecordIntro =>
      'Enregistrez ce qui a été livré au titre d\'un bon de commande. Les factures qui citent ce bon sont rapprochées à nouveau dès l\'enregistrement.';

  @override
  String get grRecordSearchPo => 'Rechercher un bon';

  @override
  String get grRecordSearchPlaceholder => 'Numéro de bon de commande';

  @override
  String get grRecordPo => 'Bon de commande';

  @override
  String get grRecordNoPos => 'Aucun bon de commande correspondant';

  @override
  String get grRecordLoadPosFailed =>
      'Échec du chargement des bons de commande';

  @override
  String get grRecordLoadPoFailed => 'Échec du chargement du bon de commande';

  @override
  String grRecordPoCancelled(String number) {
    return 'Le bon de commande $number est annulé ; rien ne peut être réceptionné à son titre.';
  }

  @override
  String get grRecordOrdered => 'Commandé';

  @override
  String get grRecordAlreadyReceived => 'Déjà reçu';

  @override
  String get grRecordOutstanding => 'Restant';

  @override
  String get grRecordThisDelivery => 'Cette livraison';

  @override
  String grRecordQuantityFor(String line) {
    return 'Quantité reçue pour $line';
  }

  @override
  String get grRecordOverReceipt =>
      'Plus que le restant. Le rapprochement signalera une surlivraison.';

  @override
  String get grRecordLinesHint =>
      'Laissez une ligne vide si elle ne faisait pas partie de cette livraison. Saisissez 0 si elle était attendue mais n\'est pas arrivée.';

  @override
  String get grRecordNoPoLines =>
      'Ce bon de commande n\'a pas de lignes : décrivez ce qui a été livré.';

  @override
  String get grRecordAddLine => 'Ajouter une ligne';

  @override
  String grRecordRemoveLine(int n) {
    return 'Supprimer la ligne $n';
  }

  @override
  String grRecordLineDescription(int n) {
    return 'Description, ligne $n';
  }

  @override
  String grRecordLineQuantity(int n) {
    return 'Quantité reçue, ligne $n';
  }

  @override
  String get grRecordReceivedDate => 'Reçu le';

  @override
  String get grRecordNumber => 'Numéro du bon de livraison';

  @override
  String get grRecordNumberHint =>
      'Facultatif. Le numéro du bon de livraison ou du bordereau du fournisseur.';

  @override
  String grRecordNumberPlaceholder(String po) {
    return 'Vide : GR-$po-n';
  }

  @override
  String get grRecordSaving => 'Enregistrement…';

  @override
  String get grRecordSubmit => 'Enregistrer la réception';

  @override
  String grRecordRecorded(String number) {
    return 'Réception $number enregistrée';
  }

  @override
  String get grRecordFailed => 'Échec de l\'enregistrement de la réception';

  @override
  String codedRefusalGoodsReceiptPoCancelled(String poNumber) {
    return 'Le bon de commande $poNumber est annulé ; rien ne peut être réceptionné à son titre.';
  }

  @override
  String codedRefusalGoodsReceiptNumberTaken(String grNumber) {
    return 'Une réception portant le numéro $grNumber existe déjà.';
  }

  @override
  String get codedRefusalGoodsReceiptLineNotOnPo =>
      'Chaque ligne reçue doit être une ligne de ce bon de commande.';

  @override
  String get codedRefusalGoodsReceiptLineDuplicated =>
      'Une ligne de bon de commande ne peut figurer qu\'une fois sur une réception.';

  @override
  String get codedRefusalGoodsReceiptLineRequired =>
      'Décrivez ce qui a été reçu sur chaque ligne.';

  @override
  String get codedRefusalGoodsReceiptNothingReceived =>
      'Une réception doit enregistrer au moins une unité reçue.';

  @override
  String get codedRefusalGoodsReceiptIdempotencyReused =>
      'Cette demande a déjà servi pour un autre bon de commande. Rouvrez le formulaire et réessayez.';

  @override
  String get grRecordSegregationNote =>
      'Séparation des tâches : une fois cette réception enregistrée, vous ne pouvez pas approuver une facture émise au titre de ce bon de commande, et une réception enregistrée après avoir approuvé une facture ne la libère pas.';

  @override
  String get grRecordReceiveLines =>
      'Saisissez une quantité sur au moins une ligne';

  @override
  String get listShowingSavedCopy =>
      'Copie enregistrée affichée — serveur injoignable. Appuyez sur Réessayer.';

  @override
  String get listRefreshFailed =>
      'Actualisation impossible — la dernière liste chargée est affichée. Appuyez sur Réessayer.';

  @override
  String exceptionsLoadErrorPrefix(String error) {
    return 'Impossible de charger les exceptions : $error';
  }

  @override
  String contractsLoadErrorPrefix(String error) {
    return 'Impossible de charger les contrats : $error';
  }

  @override
  String get errorNetworkUnreachable =>
      'Impossible de joindre le serveur. Vérifiez votre connexion et réessayez.';

  @override
  String errorRequestFailed(int status) {
    return 'Le serveur n\'a pas pu traiter la demande (HTTP $status).';
  }

  @override
  String get errorUnexpected =>
      'Une erreur s\'est produite. Veuillez réessayer.';

  @override
  String payRunCreated(int count, String amount, String cfo) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other:
          'Lot de paiement créé avec $count paiements pour un total de $amount. L\'approbation du directeur financier est requise avant l\'exécution.',
      one:
          'Lot de paiement créé avec $count paiement pour un total de $amount. L\'approbation du directeur financier est requise avant l\'exécution.',
    );
    String _temp1 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other:
          'Lot de paiement créé avec $count paiements pour un total de $amount.',
      one:
          'Lot de paiement créé avec $count paiement pour un total de $amount.',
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
      'required': 'Lot de paiement créé. L\'approbation du directeur financier est requise avant l\'exécution.',
      'other': 'Lot de paiement créé.',
    });
    return '$_temp0';
  }

  @override
  String get payRunApproved => 'Lot approuvé par le directeur financier';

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
      other: '$completed terminés',
      one: '$completed terminé',
    );
    String _temp1 = intl.Intl.pluralLogic(
      inFlight,
      locale: localeName,
      other: '$inFlight en cours',
      one: '$inFlight en cours',
    );
    String _temp2 = intl.Intl.pluralLogic(
      failed,
      locale: localeName,
      other: '$failed en échec',
      one: '$failed en échec',
    );
    return 'Lot de paiement exécuté via $provider : $_temp0, $_temp1, $_temp2.';
  }

  @override
  String get payRunExecutedPlain => 'Lot de paiement exécuté.';

  @override
  String payRunExecutedCards(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count cartes virtuelles émises.',
      one: '$count carte virtuelle émise.',
    );
    return '$_temp0';
  }

  @override
  String payRunCancelled(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Lot brouillon annulé ; $count factures remises dans la file.',
      one: 'Lot brouillon annulé ; $count facture remise dans la file.',
    );
    return '$_temp0';
  }

  @override
  String get payRunCancelledPlain => 'Lot de paiement annulé.';

  @override
  String vendorSyncSummary(int created, int updated, int unchanged) {
    String _temp0 = intl.Intl.pluralLogic(
      created,
      locale: localeName,
      other: '$created nouveaux',
      one: '$created nouveau',
    );
    String _temp1 = intl.Intl.pluralLogic(
      updated,
      locale: localeName,
      other: '$updated mis à jour',
      one: '$updated mis à jour',
    );
    String _temp2 = intl.Intl.pluralLogic(
      unchanged,
      locale: localeName,
      other: '$unchanged inchangés',
      one: '$unchanged inchangé',
    );
    return 'Synchronisés : $_temp0, $_temp1, $_temp2.';
  }

  @override
  String get vendorSyncComplete => 'Synchronisation ERP terminée.';

  @override
  String vendorSyncNotLinked(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count non liés (le nom correspond à plusieurs fournisseurs).',
      one: '$count non lié (le nom correspond à plusieurs fournisseurs).',
    );
    return '$_temp0';
  }

  @override
  String vendorSyncUnlinked(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count déliés (liés sous une autre société ERP).',
      one: '$count délié (lié sous une autre société ERP).',
    );
    return '$_temp0';
  }

  @override
  String vendorSyncRelinked(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other:
          '$count reliés (liés lorsque cette société ERP était connectée auparavant).',
      one:
          '$count relié (lié lorsque cette société ERP était connectée auparavant).',
    );
    return '$_temp0';
  }

  @override
  String vendorSyncEmailStaged(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count modifications d\'e-mail attendent un second approbateur.',
      one: '$count modification d\'e-mail attend un second approbateur.',
    );
    return '$_temp0';
  }

  @override
  String vendorSyncEmailHeld(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other:
          '$count e-mails non modifiés (une autre modification attend déjà, ou la valeur de l\'ERP n\'est pas une adresse e-mail).',
      one:
          '$count e-mail non modifié (une autre modification attend déjà, ou la valeur de l\'ERP n\'est pas une adresse e-mail).',
    );
    return '$_temp0';
  }

  @override
  String get authInvalidCredentials => 'Identifiants non valides';

  @override
  String get authInvalidCode =>
      'Code non valide ou expiré. Veuillez réessayer.';

  @override
  String get authVerifyCodeFailed =>
      'Impossible de vérifier le code. Veuillez réessayer.';

  @override
  String get authEmailCodeFailed =>
      'Impossible d\'envoyer le code par e-mail. Veuillez réessayer.';

  @override
  String exceptionsFilteredEmpty(String status) {
    String _temp0 = intl.Intl.selectLogic(status, {
      'open': 'Aucune exception ouverte',
      'escalated': 'Aucune exception escaladée',
      'resolved': 'Aucune exception résolue',
      'dismissed': 'Aucune exception ignorée',
      'other': 'Aucune exception correspondante',
    });
    return '$_temp0';
  }

  @override
  String get contractsFilteredEmpty =>
      'Aucun contrat ne correspond à votre recherche ou à votre filtre.';

  @override
  String get vendorsFilteredEmpty =>
      'Aucun fournisseur ne correspond à votre recherche ou à votre filtre.';

  @override
  String get commonShowAll => 'Tout afficher';

  @override
  String get listLoadMore => 'Charger plus';

  @override
  String listShowingCount(int shown, int total) {
    return '$shown sur $total affichés';
  }

  @override
  String listShowingAll(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Les $count sont affichés',
      one: 'Le seul élément est affiché',
    );
    return '$_temp0';
  }

  @override
  String get listLoadMoreFailed => 'Impossible de charger la suite.';

  @override
  String invoicesLoadErrorPrefix(String error) {
    return 'Impossible de charger les factures : $error';
  }

  @override
  String approvalsLoadErrorPrefix(String error) {
    return 'Impossible de charger les approbations en attente : $error';
  }

  @override
  String get invoicesFilteredEmpty =>
      'Aucune facture ne correspond à ces filtres';

  @override
  String statusPillAnnounce(String label) {
    return 'Statut : $label';
  }

  @override
  String get vendorStatusActive => 'Actif';

  @override
  String get vendorStatusUnverified => 'Non vérifié';

  @override
  String get vendorStatusInactive => 'Inactif';

  @override
  String get vendorStatusRejected => 'Rejeté';

  @override
  String get contractStatusDraft => 'Brouillon';

  @override
  String get contractStatusActive => 'Actif';

  @override
  String get contractStatusExpired => 'Expiré';

  @override
  String get contractStatusTerminated => 'Résilié';

  @override
  String get contractStatusCancelled => 'Annulé';

  @override
  String get contractTypePurchase => 'Achat';

  @override
  String get contractTypeService => 'Service';

  @override
  String get contractTypeSubscription => 'Abonnement';

  @override
  String get contractTypeLease => 'Location';

  @override
  String get contractTypeSla => 'SLA';

  @override
  String get contractTypeMsa => 'Contrat-cadre';

  @override
  String get contractTypeSow => 'Énoncé des travaux';

  @override
  String get contractTypeOther => 'Autre';

  @override
  String get exceptionStatusOpen => 'Ouverte';

  @override
  String get exceptionStatusEscalated => 'Escaladée';

  @override
  String get exceptionStatusResolved => 'Résolue';

  @override
  String get exceptionStatusDismissed => 'Écartée';

  @override
  String get exceptionSeverityError => 'Erreur';

  @override
  String get exceptionSeverityWarning => 'Avertissement';

  @override
  String get exceptionSeverityInfo => 'Info';

  @override
  String get vendorSourceErp => 'ERP';

  @override
  String get vendorSourceAi => 'IA';

  @override
  String get vendorSourceManual => 'Manuel';

  @override
  String get vendorSourceOther => 'Autre source';

  @override
  String get notificationEventInvoiceAssigned => 'Facture attribuée';

  @override
  String get notificationEventInvoiceApproved => 'Facture approuvée';

  @override
  String get notificationEventInvoiceRejected => 'Facture rejetée';

  @override
  String get notificationEventInvoicePaid => 'Facture payée';

  @override
  String get notificationEventContractRenewalDue =>
      'Renouvellement de contrat à prévoir';

  @override
  String get notificationEventChatMessage => 'Nouveau message';

  @override
  String get notificationEventErpBillFlagged =>
      'Signalement d\'une facture déjà dans le système comptable';

  @override
  String get notificationEventOther => 'Notification';

  @override
  String get notificationUnread => 'Non lue';

  @override
  String get relativeTimeJustNow => 'à l\'instant';

  @override
  String relativeTimeMinutesAgo(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'il y a $count minutes',
      one: 'il y a $count minute',
    );
    return '$_temp0';
  }

  @override
  String relativeTimeHoursAgo(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'il y a $count heures',
      one: 'il y a $count heure',
    );
    return '$_temp0';
  }

  @override
  String relativeTimeDaysAgo(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'il y a $count jours',
      one: 'il y a $count jour',
    );
    return '$_temp0';
  }

  @override
  String notificationBellUnread(int count) {
    return 'Notifications, $count non lues';
  }

  @override
  String get cashFlowButtonLabel => 'Prévision de trésorerie';

  @override
  String get listRowSelected => 'Sélectionné';

  @override
  String get listRowNotSelected => 'Non sélectionné';

  @override
  String listRowInvoiceNumber(String number) {
    return 'facture $number';
  }

  @override
  String listRowDue(String date) {
    return 'échéance le $date';
  }

  @override
  String listRowPastDue(String date) {
    return 'en retard depuis le $date';
  }

  @override
  String listRowSeverity(String severity) {
    return 'gravité $severity';
  }

  @override
  String get listRowOverdue => 'En retard';

  @override
  String listRowContractNumber(String number) {
    return 'contrat $number';
  }

  @override
  String listRowEnds(String date) {
    return 'prend fin le $date';
  }

  @override
  String listRowVendorCode(String code) {
    return 'code $code';
  }

  @override
  String listRowVendorSource(String source) {
    return 'source $source';
  }

  @override
  String listRowInvoiceCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count factures',
      one: '$count facture',
    );
    return '$_temp0';
  }

  @override
  String listRowInvoiceCountShort(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count fact.',
      one: '$count fact.',
    );
    return '$_temp0';
  }

  @override
  String get legalAcceptTitle => 'Conditions et confidentialité';

  @override
  String get legalAcceptHeading =>
      'Veuillez consulter nos conditions mises à jour';

  @override
  String get legalAcceptIntro =>
      'Pour continuer à utiliser FeohLedger, acceptez les Conditions d’utilisation et la Politique de confidentialité en vigueur. Chacune s’ouvre dans votre navigateur.';

  @override
  String get legalTermsLink => 'Conditions d’utilisation';

  @override
  String get legalPrivacyLink => 'Politique de confidentialité';

  @override
  String get legalLinkHint => 's’ouvre dans votre navigateur';

  @override
  String get legalLinkFailed =>
      'Impossible d’ouvrir la page. Consultez-la plutôt dans un navigateur.';

  @override
  String get legalAcceptCheckbox =>
      'J’ai lu et j’accepte les Conditions d’utilisation et la Politique de confidentialité.';

  @override
  String get legalAcceptButton => 'Accepter';

  @override
  String get legalAcceptSignOut => 'Se déconnecter';

  @override
  String get legalAcceptTickRequired =>
      'Cochez la case pour accepter les Conditions d’utilisation et la Politique de confidentialité.';

  @override
  String get legalAcceptAppOutdated =>
      'Cette version de l’app affiche des Conditions ou une Politique de confidentialité antérieures à celles en vigueur ; elle ne peut donc pas enregistrer votre acceptation. Mettez l’app à jour depuis votre magasin d’applications, ou acceptez dans l’application web, puis reconnectez-vous.';

  @override
  String invoiceDetailAssignedElsewhere(String name) {
    return 'Assignée à $name — vous pouvez tout de même agir en tant qu’approbateur.';
  }

  @override
  String get invoiceDetailAssignedElsewhereUnnamed =>
      'Assignée à un collègue — vous pouvez tout de même agir en tant qu’approbateur.';

  @override
  String payQueueRescheduledFrom(String date) {
    return 'reportée du $date';
  }

  @override
  String get invoiceDetailVoidErp =>
      'Annuler la facture dans le système comptable';

  @override
  String get invoiceDetailVoidErpTitle =>
      'Annuler cette facture dans le système comptable ?';

  @override
  String get invoiceDetailVoidErpBody =>
      'FeohLedger annule la facture dans le système comptable et remet la facture à l\'état Approuvée, pour que l\'approbation puisse être retirée et la facture corrigée, renvoyée ou payée ici. Une facture que le système comptable indique comme payée ou partiellement payée n\'est pas annulée. L\'annulation est consignée dans la piste d\'audit.';

  @override
  String get invoiceDetailVoidErpReason => 'Pourquoi l\'annulez-vous ?';

  @override
  String get invoiceDetailVoidErpConfirm => 'Annuler la facture';

  @override
  String get invoiceDetailErpBillVoided =>
      'Facture annulée dans le système comptable. La facture est de nouveau Approuvée.';

  @override
  String get invoiceDetailErpBillVoidFailed =>
      'Échec de l\'annulation de la facture dans le système comptable — veuillez réessayer';

  @override
  String get codedRefusalErpVoidNoBill =>
      'FeohLedger ne connaît aucune facture fournisseur dans le système comptable à annuler pour cette facture.';

  @override
  String get codedRefusalErpVoidClaimed =>
      'FeohLedger paie déjà cette facture. Annulez d\'abord ce paiement ou cette carte.';

  @override
  String get codedRefusalErpVoidBillPaid =>
      'Le système comptable indique cette facture comme payée ou partiellement payée ; l\'annuler ne l\'effacerait pas. Annulez d\'abord le paiement dans le système comptable.';

  @override
  String get codedRefusalErpVoidUnsupported =>
      'Le système comptable connecté ne peut pas annuler une facture depuis FeohLedger. Annulez-la dans le système comptable.';

  @override
  String get codedRefusalErpVoidRejected =>
      'Le système comptable n\'a pas annulé la facture. Vérifiez-la dans le système comptable.';

  @override
  String get codedRefusalErpVoidFailed =>
      'Le système comptable est injoignable ou n\'a pas indiqué l\'état de la facture. Rien n\'a été modifié ; réessayez.';

  @override
  String get codedRefusalErpVoidUnconfirmed =>
      'Le système comptable n\'a pas confirmé l\'annulation. Vérifiez la facture dans le système comptable avant de réessayer.';

  @override
  String get codedRefusalErpVoidBillSettled =>
      'Le système comptable n\'indique plus rien de dû sur cette facture, mais aucun paiement (un avoir ou une passation en perte). Vérifiez-la dans le système comptable.';

  @override
  String get codedRefusalErpVoidDraftOnly =>
      'Le système comptable connecté ne peut annuler une facture depuis FeohLedger que tant qu\'elle est un brouillon ou en attente d\'approbation. Contrepassez celle-ci dans le système comptable.';

  @override
  String get codedRefusalErpVoidBillChanged =>
      'La facture du système comptable de cette facture a changé depuis son ouverture. Rouvrez la facture et vérifiez de nouveau sa facture du système comptable.';

  @override
  String codedRefusalApprovalChainConflict(String level) {
    return 'Séparation des tâches : vous avez participé à la création de cette facture et vous êtes approbateur au niveau « $level » ; votre approbation y est donc refusée et il ne reste pas assez d\'approbateurs pour franchir ce niveau. Rejetez-la, faites-la saisir à nouveau par une personne qui n\'est pas approbatrice à ce niveau, et modifiez le niveau dans la définition du workflow pour les factures futures.';
  }

  @override
  String get paymentStatusPendingCompliance => 'Blocage conformité';

  @override
  String get paymentFailureVoided => 'Annulé';

  @override
  String get paymentFailureComplianceDismissed =>
      'Blocage de conformité rejeté';

  @override
  String get paymentFailureComplianceHold =>
      'Retenu pour contrôle de conformité';

  @override
  String get paymentFailureComplianceRefusal =>
      'Refusé par le contrôle de conformité';

  @override
  String get paymentFailureAmountChanged =>
      'Le montant dû a changé avant l’envoi';

  @override
  String get paymentFailureInvoiceChanged =>
      'La facture a changé avant l’envoi';

  @override
  String get paymentFailureInvoiceBlocked =>
      'Une exception ouverte bloque cette facture';

  @override
  String get paymentFailureVendorNotActive => 'Le fournisseur n’est pas actif';

  @override
  String get paymentFailureErpBill =>
      'La facture dans le système comptable n’est pas ouverte';

  @override
  String get paymentFailurePayInErp =>
      'Cette facture est payée dans le système comptable, pas depuis FeohLedger';

  @override
  String get paymentFailureInternational =>
      'Le paiement international n’a pas pu être préparé';

  @override
  String get paymentFailureNotConfigured =>
      'Le prestataire de paiement n’est pas configuré';

  @override
  String get paymentFailurePayeeDetailsMissing =>
      'Les coordonnées de paiement du fournisseur manquent pour ce mode';

  @override
  String get paymentFailureCard => 'La carte virtuelle n’a pas pu être émise';

  @override
  String get paymentFailureDuplicateSuppressed =>
      'Arrêté comme doublon possible';

  @override
  String get paymentFailureProcessorNoAnswer =>
      'Le prestataire ne l’a jamais confirmé';

  @override
  String get paymentFailureProcessorError =>
      'Le prestataire de paiement a renvoyé une erreur';

  @override
  String get paymentFailureInternalError => 'Une erreur interne l’a arrêté';

  @override
  String get paymentFailureOther => 'Échec (pas d’autre détail)';

  @override
  String get payRunStatusHeld => 'Retenu pour contrôle';

  @override
  String payRunHeldSuffix(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count retenus pour contrôle de conformité',
      one: '$count retenu pour contrôle de conformité',
    );
    return ' • $_temp0';
  }

  @override
  String get notificationEventPaymentRunAwaitingCfo =>
      'Lot de paiements en attente d\'approbation du directeur financier';

  @override
  String get notificationEventPaymentRunCfoApproved =>
      'Le directeur financier a approuvé votre lot de paiements';

  @override
  String get notificationEventErasureExtensionUndelivered =>
      'Un e-mail de prolongation n’est pas parvenu à une personne';

  @override
  String get notificationEventCashShortfallProjected =>
      'Déficit de trésorerie prévu';

  @override
  String get notificationEventAiInvoiceUsage =>
      'Utilisation des factures lues par IA';

  @override
  String get notificationEventErpConnectionExpiring =>
      'La connexion au système comptable doit être renouvelée';

  @override
  String get notificationEventErpCallQuota =>
      'Quota d\'API du système comptable épuisé';

  @override
  String get notificationEventPartnerLinked =>
      'Un partenaire gère désormais cet espace de travail';

  @override
  String get notificationEventErasureDeferred =>
      'L\'effacement d\'une personne attend des dossiers ouverts';

  @override
  String get notificationEventApprovalsHandedOver =>
      'Approbations de workflows confiées au propriétaire';

  @override
  String get adminUsersRolesRequired => 'Choisissez au moins un rôle.';

  @override
  String get stepUpTitle => 'Confirmez votre identité';

  @override
  String get stepUpCodeLabel => 'Code d’authentification';

  @override
  String get stepUpConfirm => 'Confirmer';

  @override
  String get stepUpCancelled =>
      'Non enregistré : la confirmation par second facteur a été annulée.';

  @override
  String get stepUpHintAdminRoleGrant =>
      'Les rôles administrateur, responsable fournisseurs et CFO confèrent une autorité. Saisissez un code actuel de votre application d’authentification. Si votre seul second facteur est une clé d’accès, effectuez cette modification dans l’application web.';

  @override
  String get codedRefusalSensitiveStepUpRequired =>
      'Confirmez un code actuel de votre application d’authentification ou une clé d’accès enregistrée pour continuer.';

  @override
  String get codedRefusalSensitiveStepUpFailed =>
      'Ce code ou cette clé d’accès n’a pas pu être vérifié. Confirmez un code actuel de votre application d’authentification ou une clé d’accès enregistrée pour continuer.';

  @override
  String get codedRefusalSensitiveStepUpNoFactor =>
      'Cette action exige un second facteur. Configurez d’abord une application d’authentification ou une clé d’accès dans votre profil — un mot de passe seul ne peut pas l’autoriser.';

  @override
  String get codedRefusalSensitiveStepUpUnavailable =>
      'Cette action exige la double authentification, qui n’est pas activée sur ce déploiement.';

  @override
  String get codedRefusalErasureReportBeingSent =>
      'Un rapport planifié destiné à cette personne est en cours d’envoi ; rien n’a donc été effacé. Réessayez dans quelques minutes.';

  @override
  String codedRefusalOpenRecordsInvoices(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other:
          '$count factures impayées qu’elle a saisies, modifiées ou approuvées',
      one: '$count facture impayée qu’elle a saisie, modifiée ou approuvée',
    );
    return '$_temp0';
  }

  @override
  String codedRefusalOpenRecordsReceiving(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other:
          '$count réceptions de marchandises qu’elle a enregistrées, sur des commandes encore à facturer ou à payer',
      one:
          '$count réception de marchandises qu’elle a enregistrée, sur une commande encore à facturer ou à payer',
    );
    return '$_temp0';
  }

  @override
  String codedRefusalOpenRecordsQualityInspections(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other:
          '$count inspections qualité qu’elle a enregistrées, sur des marchandises encore à facturer ou à payer',
      one:
          '$count inspection qualité qu’elle a enregistrée, sur des marchandises encore à facturer ou à payer',
    );
    return '$_temp0';
  }

  @override
  String codedRefusalOpenRecordsExceptions(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count blocages de paiement ouverts déclenchés par ses actions',
      one: '$count blocage de paiement ouvert déclenché par son action',
    );
    return '$_temp0';
  }

  @override
  String codedRefusalOpenRecordsApprovals(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count factures en attente de sa décision',
      one: '$count facture en attente de sa décision',
    );
    return '$_temp0';
  }

  @override
  String codedRefusalOpenRecordsApprovalSteps(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count factures avec une de ses étapes d’approbation',
      one: '$count facture avec une de ses étapes d’approbation',
    );
    return '$_temp0';
  }

  @override
  String codedRefusalOpenRecordsWorkflowApprover(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other:
          '$count workflows d’approbation qui la nomment, dans leurs étapes ou dans une expérience',
      one:
          '$count workflow d’approbation qui la nomme, dans ses étapes ou dans une expérience',
    );
    return '$_temp0';
  }

  @override
  String codedRefusalOpenRecordsPaymentRuns(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count lots de paiement non terminés qu’elle a créés',
      one: '$count lot de paiement non terminé qu’elle a créé',
    );
    return '$_temp0';
  }

  @override
  String codedRefusalOpenRecordsExpenses(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other:
          '$count notes de frais à son nom ou dont elle a saisi une ligne, en attente de décision',
      one:
          '$count note de frais à son nom ou dont elle a saisi une ligne, en attente de décision',
    );
    return '$_temp0';
  }

  @override
  String codedRefusalOpenRecordsExpensePreapprovals(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other:
          '$count demandes d’accord préalable à son nom en attente de décision',
      one: '$count demande d’accord préalable à son nom en attente de décision',
    );
    return '$_temp0';
  }

  @override
  String codedRefusalOpenRecordsRequisitions(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other:
          '$count demandes d’achat non encore approuvées qu’elle a émises ou modifiées',
      one:
          '$count demande d’achat non encore approuvée qu’elle a émise ou modifiée',
    );
    return '$_temp0';
  }

  @override
  String codedRefusalOpenRecordsVendorChanges(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other:
          '$count modifications bancaires ou fiscales de fournisseur qu’elle a soumises, en attente d’une seconde personne',
      one:
          '$count modification bancaire ou fiscale de fournisseur qu’elle a soumise, en attente d’une seconde personne',
    );
    return '$_temp0';
  }

  @override
  String codedRefusalOpenRecordsVendorReviews(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count examens de sanctions en attente d’une seconde personne',
      one: '$count examen de sanctions en attente d’une seconde personne',
    );
    return '$_temp0';
  }

  @override
  String codedRefusalOpenRecordsPortalLogins(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count accès actifs au portail fournisseur qu’elle a créés',
      one: '$count accès actif au portail fournisseur qu’elle a créé',
    );
    return '$_temp0';
  }

  @override
  String codedRefusalOpenRecordsRecurringTemplates(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other:
          '$count modèles de facture récurrente non terminés qu’elle a créés ou modifiés',
      one:
          '$count modèle de facture récurrente non terminé qu’elle a créé ou modifié',
    );
    return '$_temp0';
  }

  @override
  String codedRefusalOpenRecordsIntakeRequests(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other:
          '$count requêtes de réception qu’elle a émises ou modifiées et qui peuvent encore devenir une demande d’achat',
      one:
          '$count requête de réception qu’elle a émise ou modifiée et qui peut encore devenir une demande d’achat',
    );
    return '$_temp0';
  }

  @override
  String codedRefusalErasureOpenRecords(String parts) {
    return 'Cette personne ne peut pas encore être effacée. Des dossiers ouverts la nomment encore : $parts. Désactivez-la dès maintenant, ce qui met fin à son accès, et effacez-la une fois ces dossiers réglés.';
  }

  @override
  String get codedRefusalErasureOpenRecordsNoList =>
      'Cette personne ne peut pas encore être effacée : des dossiers ouverts la nomment encore. Désactivez-la dès maintenant, ce qui met fin à son accès, et effacez-la une fois ces dossiers réglés.';

  @override
  String codedRefusalUserDeleteOpenRecords(String parts) {
    return 'Cette personne ne peut pas encore être supprimée. Des dossiers ouverts la nomment encore : $parts. Désactivez-la plutôt, ce qui met fin à son accès et conserve son historique, et supprimez-la une fois ces dossiers réglés.';
  }

  @override
  String get codedRefusalUserDeleteOpenRecordsNoList =>
      'Cette personne ne peut pas encore être supprimée : des dossiers ouverts la nomment encore. Désactivez-la plutôt, ce qui met fin à son accès et conserve son historique, et supprimez-la une fois ces dossiers réglés.';

  @override
  String get codedRefusalMembershipLeaveOpenRecords =>
      'Vous ne pouvez pas encore quitter cet espace de travail : des dossiers ouverts vous y nomment encore (factures impayées, approbations, lots de paiement ou examens en attente d’une seconde personne), et vous ne pouvez pas lever vous-même un blocage sur vos propres dossiers. Demandez à un administrateur : il peut vous désactiver dès maintenant, ce qui met fin à votre accès, ou vous retirer de l’espace avec un motif consigné. Sinon, quittez l’espace une fois ces dossiers réglés.';

  @override
  String get updateAvailableTitle => 'Une nouvelle version est disponible';

  @override
  String updateAvailableMessage(String version) {
    return 'La version $version de FeohLedger est prête à être téléchargée.';
  }

  @override
  String get updateAvailableLater => 'Plus tard';

  @override
  String get updateAvailableDownload => 'Télécharger';

  @override
  String updateAvailableDownloadLabel(String version) {
    return 'Télécharger la version $version';
  }

  @override
  String get navHome => 'Accueil';

  @override
  String get navMore => 'Plus';

  @override
  String get approvalsSegmentToApprove => 'À approuver';

  @override
  String get approvalsSegmentExceptions => 'Exceptions';

  @override
  String get payTabHistory => 'Historique';

  @override
  String get moreSectionLookUp => 'Consulter';

  @override
  String get moreSectionReceiving => 'Réception';

  @override
  String get moreSectionSetUp => 'Configurer cet espace de travail';

  @override
  String get moreSectionYou => 'Vous';

  @override
  String get moreInspections => 'Inspections';

  @override
  String get moreRecordGoodsReceipt => 'Enregistrer une réception';

  @override
  String get moreUsers => 'Utilisateurs';

  @override
  String get moreWorkspaceSettings => 'Paramètres de l\'espace de travail';

  @override
  String get moreApprovalWorkflows => 'Circuits d\'approbation';

  @override
  String get moreAdaptiveRules => 'Règles adaptatives';

  @override
  String approvalsBadgeToApprove(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count factures à approuver',
      one: '1 facture à approuver',
      zero: 'aucune facture à approuver',
    );
    return '$_temp0';
  }

  @override
  String approvalsBadgeExceptions(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count exceptions ouvertes',
      one: '1 exception ouverte',
      zero: 'aucune exception ouverte',
    );
    return '$_temp0';
  }

  @override
  String approvalsBadgePair(String first, String second) {
    return '$first, $second';
  }

  @override
  String get homeSectionNeedsYou => 'À traiter';

  @override
  String homeOverdueInvoices(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count factures en retard',
      one: '1 facture en retard',
    );
    return '$_temp0';
  }

  @override
  String get homeToApproveDetail => 'En attente de votre décision';

  @override
  String get homeExceptionsDetail => 'En attente de résolution';

  @override
  String get homeOverdueDetail => 'Échéance dépassée, paiement en attente';

  @override
  String homeToApproveTotal(String amount) {
    return '$amount au total';
  }

  @override
  String homeToApproveTotalTwo(String first, String second) {
    return '$first + $second au total';
  }

  @override
  String homeToApproveTotalMore(int count, String first, String second) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$first + $second + $count autres devises au total',
      one: '$first + $second + 1 autre devise au total',
    );
    return '$_temp0';
  }

  @override
  String homeExceptionsAllBlocking(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Chacune bloque un paiement',
      one: 'Elle bloque un paiement',
    );
    return '$_temp0';
  }

  @override
  String homeExceptionsSomeBlocking(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count bloquent un paiement',
      one: '1 bloque un paiement',
    );
    return '$_temp0';
  }

  @override
  String homeOverdueOldestDays(int days) {
    String _temp0 = intl.Intl.pluralLogic(
      days,
      locale: localeName,
      other: 'La plus ancienne a $days jours de retard',
      one: 'La plus ancienne a 1 jour de retard',
    );
    return '$_temp0';
  }

  @override
  String homeOverdueOnlyDays(int days) {
    String _temp0 = intl.Intl.pluralLogic(
      days,
      locale: localeName,
      other: 'Elle a $days jours de retard',
      one: 'Elle a 1 jour de retard',
    );
    return '$_temp0';
  }

  @override
  String get homeNothingNeedsYou => 'Rien ne vous attend pour le moment.';

  @override
  String get homeNeedsYouUnchecked =>
      'Tout n’a pas pu être vérifié. Tirez vers le bas pour actualiser.';

  @override
  String get homeSectionComingDue => 'Échéances à venir';

  @override
  String get homeDueSoon => 'À payer dans les 7 prochains jours';

  @override
  String get homeSectionAging => 'Ce que vous devez, par ancienneté';

  @override
  String get homeAgingNotDue => 'Pas encore échu';

  @override
  String get homeAgingDays1to30 => '1 à 30 jours de retard';

  @override
  String get homeAgingDays31to60 => '31 à 60 jours de retard';

  @override
  String get homeAgingDays61to90 => '61 à 90 jours de retard';

  @override
  String get homeAgingOver90 => 'Plus de 90 jours de retard';

  @override
  String homeAgingBarLabel(String bands) {
    return 'Ce que vous devez, par ancienneté : $bands';
  }

  @override
  String get homeAgingNothingOwed => 'Rien à payer pour le moment.';

  @override
  String get homeAllInvoices => 'Toutes les factures';

  @override
  String get homeTotalBilled => 'Total facturé';

  @override
  String get homeTotalBilledDetail =>
      'Hors factures rejetées, illisibles et doublons présumés';

  @override
  String get homeAllInvoicesDetail => 'Tous les statuts, rejetées comprises';

  @override
  String homeAwaitingOthers(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count factures attendent un autre approbateur',
      one: '1 facture attend un autre approbateur',
    );
    return '$_temp0';
  }

  @override
  String get homeAwaitingOthersDetail =>
      'En révision, mais pas à vous de décider';

  @override
  String homeAwaitingReview(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count factures attendent une révision',
      one: '1 facture attend une révision',
    );
    return '$_temp0';
  }

  @override
  String get homeAwaitingReviewDetail => 'Prête pour un approbateur';

  @override
  String homeFailedInvoices(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count factures doivent être corrigées',
      one: '1 facture doit être corrigée',
    );
    return '$_temp0';
  }

  @override
  String get homeFailedDetail => 'N’a pas pu être lue ou envoyée';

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
    return '$name, changer d’espace de travail';
  }

  @override
  String get workspaceSheetTitle => 'Vos espaces de travail';

  @override
  String get workspaceCurrentLabel => 'Espace de travail actuel';

  @override
  String get workspaceOwnerBadge => 'Propriétaire';

  @override
  String get workspaceLoadFailed =>
      'Impossible de charger vos espaces de travail.';

  @override
  String get workspaceEmpty => 'Aucun espace de travail à afficher.';

  @override
  String get workspaceNoSignIn =>
      'Impossible de l’ouvrir d’ici : cet espace de travail n’a pas d’adresse de connexion.';

  @override
  String workspaceSwitchRowLabel(String name) {
    return 'Passer à $name';
  }

  @override
  String workspaceSwitchConfirmTitle(String name) {
    return 'Passer à $name ?';
  }

  @override
  String workspaceSwitchConfirmBody(String current) {
    return 'Vous serez déconnecté de $current sur ce téléphone, puis invité à vous connecter à l’autre espace de travail.';
  }

  @override
  String get workspaceSwitchConfirmAction => 'Se déconnecter et changer';

  @override
  String get workspaceLookupNote =>
      'Il manque un espace de travail, ou vous avez oublié son nom ? Nous pouvons envoyer la liste complète à votre adresse e-mail.';

  @override
  String get workspaceLookupLink =>
      'M’envoyer mes espaces de travail par e-mail';

  @override
  String get workspaceLookupHint => 'ouvre le site web';

  @override
  String get workspaceLookupFailed => 'Impossible d’ouvrir le site web.';

  @override
  String loginWrongWorkspace(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Cette connexion appartient à ces espaces de travail :',
      one: 'Cette connexion appartient à cet espace de travail :',
    );
    return '$_temp0';
  }

  @override
  String get loginWrongWorkspaceHow =>
      'Saisissez la première partie de l’adresse de connexion dans le champ « Espace de travail » ci-dessus, puis reconnectez-vous.';

  @override
  String loginUseWorkspace(String name) {
    return 'Utiliser $name';
  }

  @override
  String get sessionMembershipEnded =>
      'Vous n’êtes plus membre de cet espace de travail.';

  @override
  String get sessionAccountProofRequired =>
      'Cette action nécessite une connexion avec votre propre mot de passe. Une session ouverte par l’authentification unique de votre entreprise ne le permet pas.';

  @override
  String loginWorkspaceFilled(String slug) {
    return 'Espace de travail défini sur $slug';
  }

  @override
  String get paymentsFilterNeedsUsdFigure => 'Sans montant en USD';

  @override
  String get paymentsNeedsUsdFigureEmpty =>
      'Aucun paiement n’a besoin d’un montant en dollars américains';

  @override
  String get paymentsUsdFigureRecord => 'Enregistrer le montant en USD';

  @override
  String get paymentsUsdFigureCorrect => 'Corriger le montant en USD';

  @override
  String get paymentsUsdFigureUnavailable =>
      'Ce montant ne peut pas être modifié pour le moment.';

  @override
  String get usdFigureTitle => 'Montant en dollars US pour le 1099';

  @override
  String get usdFigureIntro =>
      'Ce paiement n’a pas été effectué en dollars US. Indiquez ce qu’il représente en dollars et le taux utilisé. Rien n’est converti pour vous.';

  @override
  String usdFigurePaid(String amount) {
    return 'Payé : $amount';
  }

  @override
  String get usdFigureAmount => 'Montant en dollars US';

  @override
  String get usdFigureSource => 'Source du taux';

  @override
  String get usdFigureSourceHint =>
      'D’où vient le taux, par exemple votre banque ou une moyenne annuelle publiée.';

  @override
  String get usdFigureAsOf => 'Date du taux';

  @override
  String get usdFigureAsOfNotChosen => 'Choisissez une date';

  @override
  String get usdFigureAmountInvalid =>
      'Saisissez des dollars et des cents, plus que zéro.';

  @override
  String get usdFigureSourceRequired => 'Indiquez d’où vient le taux.';

  @override
  String get usdFigureDateInvalid =>
      'Saisissez la date du taux, aujourd’hui ou avant.';

  @override
  String get usdFigureSubmit => 'Enregistrer le montant';

  @override
  String get usdFigureSaveCorrection => 'Enregistrer la correction';

  @override
  String usdFigureConfirm(String amount) {
    return 'Enregistrer $amount quand même';
  }

  @override
  String get usdFigureFailed =>
      'Impossible d’enregistrer le montant en dollars US';

  @override
  String get usdFigureDone => 'Montant en dollars US enregistré';

  @override
  String get codedRefusalUsdFigureNotCompleted =>
      'Un montant en dollars US ne peut être enregistré qu’une fois le paiement effectué.';

  @override
  String get codedRefusalUsdFigureEstablished =>
      'Ce paiement a déjà un montant en dollars US. Rien à enregistrer.';

  @override
  String get codedRefusalUsdFigureEstablishedSourceAmount =>
      'Ce paiement a déjà son montant en dollars US : le montant débité à l’envoi. Rien à enregistrer.';

  @override
  String get codedRefusalUsdFigureEstablishedInvoiceCurrency =>
      'Ce paiement a été fait en dollars US : son propre montant fait foi. Rien à enregistrer.';

  @override
  String get codedRefusalUsdFigureAsOfFuture =>
      'La date du taux ne peut pas être dans le futur. Saisissez la date à laquelle le taux s’applique.';

  @override
  String codedRefusalUsdFigureAsOfOutOfRange(String earliest, String latest) {
    return 'Saisissez pour ce paiement une date de taux comprise entre le $earliest et le $latest.';
  }

  @override
  String codedRefusalUsdFigureYearFiled(String year) {
    return 'Les 1099 de $year ont été déclarés : le montant en dollars US de ce paiement ne peut plus être modifié. Une correction exige désormais un 1099 rectificatif, qui ne peut pas être déposé ici.';
  }

  @override
  String codedRefusalUsdFigureFilingInProgress(String year) {
    return 'Les 1099 de $year sont en cours de déclaration. Réessayez une fois la déclaration terminée.';
  }

  @override
  String codedRefusalUsdFigureImplausible(
    String rate,
    String date,
    String expected,
  ) {
    return 'Au taux de $rate du $date, ce paiement représente environ $expected, loin du montant saisi. Vérifiez le montant, ou enregistrez-le quand même s’il est exact.';
  }

  @override
  String get codedRefusalUsdFigureImplausibleNoFigures =>
      'Ce montant est loin de ce que donne le taux de change à cette date. Vérifiez le montant ou enregistrez-le quand même s’il est correct.';

  @override
  String get accountEmailHeading => 'Adresse e-mail';

  @override
  String get accountEmailHint =>
      'Vous vous connectez avec cette adresse dans tous vos espaces de travail. Pour la changer, confirmez d’abord depuis la nouvelle adresse.';

  @override
  String get accountEmailChange => 'Changer d’adresse';

  @override
  String get accountEmailAgain => 'Utiliser une autre adresse';

  @override
  String get accountEmailCancel => 'Annuler le changement';

  @override
  String get accountEmailCancelled => 'Le changement a été annulé';

  @override
  String get accountEmailCancelFailed =>
      'Le changement n’a pas pu être annulé. Réessayez.';

  @override
  String accountEmailPending(String email, String expires) {
    return 'Nous avons envoyé un e-mail à $email. Votre adresse changera lorsque vous confirmerez depuis cette boîte, avant le $expires.';
  }

  @override
  String get accountEmailLoadFailed =>
      'Les réglages de votre adresse n’ont pas pu être chargés.';

  @override
  String get accountEmailNeedsProof =>
      'Pour changer votre adresse, connectez-vous avec votre propre mot de passe, et votre second facteur si vous en avez un.';

  @override
  String get accountEmailManaged =>
      'Votre adresse ne peut pas être changée ici. Un espace de travail dont vous faites ou avez fait partie vous reconnaît par elle, via l’authentification unique ou son annuaire. Adressez-vous à son administrateur.';

  @override
  String get accountEmailOwnershipOpen =>
      'Votre adresse ne peut pas être changée tant qu’une revendication, un litige ou une invitation de propriété vous concernant est en cours.';

  @override
  String get accountEmailDialogTitle => 'Changer votre adresse e-mail';

  @override
  String get accountEmailDialogBody =>
      'Nous enverrons un lien à la nouvelle adresse et préviendrons l’adresse actuelle. Rien ne change tant que vous n’avez pas ouvert le lien et confirmé.';

  @override
  String get accountEmailNewLabel => 'Nouvelle adresse e-mail';

  @override
  String get accountEmailSend => 'Envoyer le lien';

  @override
  String get accountEmailSending => 'Envoi…';

  @override
  String get accountEmailAddressInvalid =>
      'Saisissez une adresse e-mail valide.';

  @override
  String get accountEmailSameAddress => 'C’est déjà l’adresse de votre compte.';

  @override
  String get accountEmailUnavailable =>
      'Votre adresse n’a pas pu être changée pour le moment ; rien n’a été modifié. Réessayez.';

  @override
  String get accountStepUpPassword =>
      'Pour confirmer qu’il s’agit bien de vous, saisissez votre mot de passe.';

  @override
  String get accountStepUpBoth =>
      'Pour confirmer qu’il s’agit bien de vous, saisissez votre mot de passe et un code actuel de votre application d’authentification. Si votre seul second facteur est une clé d’accès, faites-le dans l’application web.';

  @override
  String get accountStepUpCode =>
      'Pour confirmer qu’il s’agit bien de vous, saisissez un code actuel de votre application d’authentification. Si votre seul second facteur est une clé d’accès, faites-le dans l’application web.';

  @override
  String get accountStepUpFailed =>
      'Ce mot de passe ou ce code n’a pas été accepté. Vérifiez-le et réessayez.';

  @override
  String get accountStepUpRateLimited =>
      'Trop de tentatives. Patientez un moment avant de réessayer.';

  @override
  String accountStepUpRateLimitedMinutes(int minutes) {
    String _temp0 = intl.Intl.pluralLogic(
      minutes,
      locale: localeName,
      other: '$minutes minutes',
      one: '$minutes minute',
    );
    return 'Trop de tentatives. Patientez $_temp0 avant de réessayer.';
  }

  @override
  String get notificationOnWeb => 'À ouvrir dans l’application web';

  @override
  String get notificationNoAccess => 'Votre rôle ne permet pas d’ouvrir ceci';

  @override
  String get notificationMarkRead => 'Marquer comme lu';

  @override
  String notificationMarkReadNamed(String title) {
    return 'Marquer comme lu : $title';
  }

  @override
  String get notificationMarkReadFailed => 'Impossible de marquer comme lu';

  @override
  String get notificationMarkedRead => 'Marqué comme lu';
}
