// ignore_for_file: deprecated_member_use

// ignore: unused_import
import 'package:intl/intl.dart' as intl;

import 'app_localizations.dart';

// ignore_for_file: type=lint

/// The translations for English (`en`).
class AppLocalizationsEn extends AppLocalizations {
  AppLocalizationsEn([String locale = 'en']) : super(locale);

  @override
  String get navInvoices => 'Invoices';

  @override
  String get navContracts => 'Contracts';

  @override
  String get navApprovals => 'Approve';

  @override
  String get navVendors => 'Vendors';

  @override
  String get navPay => 'Pay';

  @override
  String get navSettings => 'Settings';

  @override
  String get shellAppName => 'FeohLedger';

  @override
  String get commonSave => 'Save';

  @override
  String get commonSaving => 'Saving…';

  @override
  String get commonCancel => 'Cancel';

  @override
  String get commonLoading => 'Loading…';

  @override
  String get commonRetry => 'Retry';

  @override
  String get commonLoadErrorConnection =>
      'Couldn\'t reach FeohLedger. Check your connection and tap Retry.';

  @override
  String get commonAll => 'All';

  @override
  String get commonSearch => 'Search';

  @override
  String get commonClear => 'Clear';

  @override
  String get commonApply => 'Apply';

  @override
  String get commonClose => 'Close';

  @override
  String get settingsTitle => 'Settings';

  @override
  String get settingsWorkspace => 'Workspace';

  @override
  String get settingsWorkspaceNotSet => 'Not set';

  @override
  String get settingsApiServer => 'API Server';

  @override
  String get settingsBiometricUnlock => 'Biometric Unlock';

  @override
  String get settingsBiometricHint => 'Use fingerprint or face to unlock';

  @override
  String get settingsSignOut => 'Sign Out';

  @override
  String get settingsLanguage => 'Language';

  @override
  String get settingsLanguageHint =>
      'Choose the language used across the app. Your choice is saved on this device.';

  @override
  String get settingsLanguageSystem => 'System default';

  @override
  String get dashboardUpcoming => 'Upcoming';

  @override
  String get dashboardOverdue => 'Overdue';

  @override
  String get dashboardTopVendors => 'Top Vendors';

  @override
  String get dashboardCachedBanner =>
      'Showing cached data — couldn\'t reach the server';

  @override
  String get dashboardLoadError =>
      'Couldn\'t load the dashboard. Check your connection and tap Retry.';

  @override
  String get dashboardRefreshFailed =>
      'Couldn\'t refresh — these are the last figures loaded. Tap Retry to try again.';

  @override
  String get dashboardOverview => 'Overview';

  @override
  String get dashboardEmpty =>
      'No invoices yet. Captured and uploaded invoices will appear here.';

  @override
  String get dashboardTopVendorsEmpty => 'No vendor spend yet.';

  @override
  String dashboardInvoiceCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count invoices',
      one: '$count invoice',
    );
    return '$_temp0';
  }

  @override
  String get partialConversionCurrencyFallback => 'the reporting currency';

  @override
  String dashboardKpiUnconverted(String label, int count, String currency) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count invoices',
      one: '$count invoice',
    );
    return '$label: partial — $_temp0 with no exchange rate into $currency, counted at face value, so the total mixes currencies by that much.';
  }

  @override
  String dashboardAgingUnconverted(int count, String currency) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count invoices',
      one: '$count invoice',
    );
    return 'Partial: $_temp0 with no exchange rate into $currency, counted at face value — the bands below mix currencies by that much.';
  }

  @override
  String dashboardTopVendorsUnconverted(int count, String currency) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count invoices',
      one: '$count invoice',
    );
    return 'Partial: $_temp0 with no exchange rate into $currency, counted at face value — so these vendors are not all ranked in the same currency. Book the missing rate before acting on the order.';
  }

  @override
  String dashboardVendorFaceValueCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count at face value',
      one: '$count at face value',
    );
    return '$_temp0';
  }

  @override
  String get invoicesSearchHint => 'Search invoices...';

  @override
  String get invoicesSearchAria => 'Search invoices';

  @override
  String get invoicesAdvancedSearch => 'Advanced Search';

  @override
  String get invoicesAdvancedSearchActive => 'Advanced search, filters active';

  @override
  String get invoicesCaptureInvoice => 'Capture Invoice';

  @override
  String get invoicesCaptureInvoiceLabel => 'Capture invoice';

  @override
  String get invoicesEmpty => 'No invoices found';

  @override
  String get invoicesFilterAll => 'All';

  @override
  String get invoicesFilterNew => 'New';

  @override
  String get invoicesFilterPending => 'Pending';

  @override
  String get invoicesFilterReview => 'Review';

  @override
  String get invoicesFilterApproved => 'Approved';

  @override
  String get invoicesFilterRejected => 'Rejected';

  @override
  String get invoicesFilterPaid => 'Paid';

  @override
  String get invoicesFilterOverdue => 'Overdue';

  @override
  String get invoicesFilterFailed => 'Failed';

  @override
  String get invoicesColInvoiceNumber => 'Invoice #';

  @override
  String get invoicesColVendor => 'Vendor';

  @override
  String get invoicesColAmount => 'Amount';

  @override
  String get invoicesColDueDate => 'Due Date';

  @override
  String get invoicesColStatus => 'Status';

  @override
  String get notificationsTitle => 'Notifications';

  @override
  String get notificationsMarkAllRead => 'Mark all read';

  @override
  String get notificationsMarkAllReadLabel => 'Mark all notifications read';

  @override
  String get notificationsFilterUnread => 'Unread';

  @override
  String get notificationsAllMarkedRead => 'All notifications marked read';

  @override
  String get notificationsCouldNotMarkAll => 'Could not mark all read';

  @override
  String get notificationsEmptyUnread => 'No unread notifications';

  @override
  String get notificationsEmpty => 'No notifications';

  @override
  String get notificationsNothingYet => 'Nothing here yet';

  @override
  String notificationsLoadErrorPrefix(String error) {
    return 'Couldn\'t load notifications: $error';
  }

  @override
  String get vendorsTitle => 'Vendors';

  @override
  String get vendorsSyncErp => 'Sync from ERP';

  @override
  String get vendorsSyncErpLabel => 'Sync vendors from ERP';

  @override
  String get vendorsSearchHint => 'Search vendors...';

  @override
  String get vendorsFilterUnverified => 'Unverified';

  @override
  String get vendorsFilterActive => 'Active';

  @override
  String get vendorsFilterInactive => 'Inactive';

  @override
  String get vendorsFilterRejected => 'Rejected';

  @override
  String get vendorsEmpty => 'No vendors found';

  @override
  String vendorsLoadErrorPrefix(String error) {
    return 'Couldn\'t load vendors: $error';
  }

  @override
  String get vendorActionVerify => 'Verify';

  @override
  String get vendorActionReject => 'Reject';

  @override
  String get vendorUnverifiedLabel => 'Unverified vendor';

  @override
  String get vendorVerifyHint => 'Make eligible for payment';

  @override
  String get vendorRejectHint => 'Mark as invalid / duplicate';

  @override
  String get vendorVerified => 'Vendor verified';

  @override
  String get vendorRejected => 'Vendor rejected';

  @override
  String vendorRejectConfirmTitle(String name) {
    return 'Reject $name?';
  }

  @override
  String vendorRejectConfirmBody(String name) {
    return '$name will be marked rejected. Any live virtual cards issued to it will be cancelled.';
  }

  @override
  String vendorCardsNotClosed(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other:
          '$count virtual cards could not be cancelled at the card provider and are still live. Retry from the web app.',
      one:
          '$count virtual card could not be cancelled at the card provider and is still live. Retry from the web app.',
    );
    return '$_temp0';
  }

  @override
  String vendorCardsRequireVoid(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other:
          '$count virtual cards back scheduled payments and are still live — void those payments to cancel them.',
      one:
          '$count virtual card backs a scheduled payment and is still live — void that payment to cancel it.',
    );
    return '$_temp0';
  }

  @override
  String get vendorActionFailed => 'Action failed';

  @override
  String vendorSyncFailed(String error) {
    return 'ERP sync failed: $error';
  }

  @override
  String get exceptionsFilterOpen => 'Open';

  @override
  String get exceptionsFilterEscalated => 'Escalated';

  @override
  String get exceptionsFilterResolved => 'Resolved';

  @override
  String get exceptionsFilterDismissed => 'Dismissed';

  @override
  String get exceptionsEmpty => 'No exceptions';

  @override
  String get exceptionsQueueClear => 'The exception queue is clear';

  @override
  String get exceptionActionResolve => 'Resolve';

  @override
  String get exceptionActionEscalate => 'Escalate';

  @override
  String get exceptionActionDismiss => 'Dismiss';

  @override
  String get exceptionResolved => 'Exception resolved';

  @override
  String get exceptionEscalated => 'Exception escalated';

  @override
  String get exceptionDismissed => 'Exception dismissed';

  @override
  String get exceptionActionFailed => 'Action failed';

  @override
  String get paymentsEmpty => 'No payments';

  @override
  String paymentsLoadErrorPrefix(String error) {
    return 'Couldn\'t load payments: $error';
  }

  @override
  String paymentsUsdReported(String amount) {
    return 'US-dollar figure for the 1099: $amount';
  }

  @override
  String paymentsUsdRateSource(String source) {
    return 'Rate source: $source';
  }

  @override
  String paymentsUsdRateDate(String date) {
    return 'Rate date: $date';
  }

  @override
  String get paymentStatusPending => 'Pending';

  @override
  String get paymentStatusProcessing => 'Processing';

  @override
  String get paymentStatusCompleted => 'Completed';

  @override
  String get paymentStatusFailed => 'Failed';

  @override
  String get paymentStatusCancelled => 'Cancelled';

  @override
  String get paymentStatusSubmitted => 'Submitted';

  @override
  String get paymentStatusVoided => 'Voided';

  @override
  String get approvalsAllCaughtUp => 'All caught up!';

  @override
  String get approvalsNoneWaiting => 'No invoices waiting for approval';

  @override
  String approvalsPendingCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count invoices pending',
      one: '$count invoice pending',
    );
    return '$_temp0';
  }

  @override
  String get approvalActionApprove => 'Approve';

  @override
  String get approvalActionReject => 'Reject';

  @override
  String get approvalApproved => 'Invoice approved';

  @override
  String get captureTitle => 'Capture Invoice';

  @override
  String get captureChange => 'Change';

  @override
  String get captureUpload => 'Upload';

  @override
  String get captureUploading => 'Uploading…';

  @override
  String get captureEmptyPrompt =>
      'Take a photo, choose from gallery, or pick a file';

  @override
  String get captureCamera => 'Camera';

  @override
  String get captureGallery => 'Gallery';

  @override
  String get captureChooseFile => 'Choose file';

  @override
  String get captureSupportedFormats => 'Supports PDF, PNG, JPG and TIFF';

  @override
  String get captureUploadSuccess => 'Invoice uploaded successfully';

  @override
  String captureUploadFailedStatus(int status, String message) {
    return 'Upload failed ($status): $message';
  }

  @override
  String captureUploadFailed(String error) {
    return 'Upload failed: $error';
  }

  @override
  String captureSelectedDocument(String name) {
    return 'Selected document: $name';
  }

  @override
  String get capturePdfReady => 'PDF document ready to upload';

  @override
  String get advSearchTitle => 'Advanced Search';

  @override
  String get advSearchClose => 'Close advanced search';

  @override
  String get advSearchVendor => 'Vendor';

  @override
  String get advSearchPoNumber => 'PO Number';

  @override
  String get advSearchMinAmount => 'Min amount';

  @override
  String get advSearchMaxAmount => 'Max amount';

  @override
  String get advSearchDueFrom => 'Due from';

  @override
  String get advSearchDueTo => 'Due to';

  @override
  String get advSearchAny => 'Any';

  @override
  String get advSearchInvalidAmount => 'Enter a valid amount (e.g. 1000)';

  @override
  String get advSearchCurrency => 'Currency';

  @override
  String get advSearchInvalidCurrency =>
      'Enter a three-letter currency code, such as USD or KWD';

  @override
  String get advSearchMinMaxError => 'Min must not exceed max';

  @override
  String advSearchClearField(String label) {
    return 'Clear $label';
  }

  @override
  String advSearchDateFieldHint(String label, String value) {
    return '$label, currently $value. Double tap to change.';
  }

  @override
  String get invoiceDetailTitle => 'Invoice Detail';

  @override
  String get invoiceDetailEdit => 'Edit';

  @override
  String get invoiceDetailEditLabel => 'Edit invoice';

  @override
  String get invoiceDetailRetry => 'Retry';

  @override
  String invoiceDetailErrorPrefix(String error) {
    return 'Error: $error';
  }

  @override
  String get invoiceDetailNoChanges => 'No changes to save';

  @override
  String get invoiceDetailUpdated => 'Invoice updated';

  @override
  String invoiceDetailUpdateFailed(String error) {
    return 'Could not save changes: $error';
  }

  @override
  String glChartRefusalForeign(int count, String codes) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'GL accounts',
      one: 'GL account',
    );
    String _temp1 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'belong to',
      one: 'belongs to',
    );
    return '$_temp0 $codes $_temp1 another entity\'s chart of accounts, not this invoice\'s.';
  }

  @override
  String glChartRefusalRetired(int count, String codes) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'GL accounts',
      one: 'GL account',
    );
    String _temp1 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'are retired',
      one: 'is retired',
    );
    return '$_temp0 $codes $_temp1 in this invoice\'s chart.';
  }

  @override
  String glChartRefusalUnknown(int count, String codes) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'GL accounts',
      one: 'GL account',
    );
    String _temp1 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'are not',
      one: 'is not',
    );
    return '$_temp0 $codes $_temp1 in this invoice\'s chart of accounts.';
  }

  @override
  String get glChartRefusalPick =>
      'Choose a code from the invoice\'s own chart — the shared accounts plus its entity\'s own.';

  @override
  String get glChartRefusalPickActive =>
      'Choose an active code from the invoice\'s own chart — the shared accounts plus its entity\'s own.';

  @override
  String glChartRefusalOnLines(String reasons) {
    return 'Line items: $reasons';
  }

  @override
  String get codedRefusalApprovalSegregation =>
      'You created or changed this invoice, so someone else must approve it.';

  @override
  String get codedRefusalApprovalSoleUser =>
      'You\'re the only person in this workspace, so no one else can approve it yet. Invite a second person to approve, or turn off segregation in the approval step (on the web).';

  @override
  String codedRefusalApprovalNamedOthers(int n) {
    String _temp0 = intl.Intl.pluralLogic(
      n,
      locale: localeName,
      other: '$n other named approvers can approve it.',
      one: '$n other named approver can approve it.',
    );
    return '$_temp0';
  }

  @override
  String get codedRefusalApprovalNoNamedOthers =>
      'None of the other named approvers can approve it either. Ask an admin to change the approval step (on the web).';

  @override
  String get approvalRecordedPartial =>
      'Your approval is recorded. This invoice still needs more sign-offs before it is approved.';

  @override
  String get approvalSwipeConfirmTitle => 'Approve this invoice?';

  @override
  String get approvalSwipeConfirmBody =>
      'A swipe can\'t be undone. Taking an approval back later means recalling it with a reason.';

  @override
  String get settingsPushNotifications => 'Push notifications';

  @override
  String get settingsPushNotLive =>
      'Not live yet: FeohLedger doesn\'t send push notifications yet. New approvals and alerts show in the bell, and arrive by email.';

  @override
  String get codedRefusalApprovalSegregationReceiver =>
      'You recorded a goods receipt this invoice is billed against, so someone else must approve it.';

  @override
  String get codedRefusalApprovalSegregationInspector =>
      'You recorded a quality inspection of the goods this invoice is billed against, so someone else must approve it.';

  @override
  String get codedRefusalInvoiceStaleApproval =>
      'This invoice was changed after you loaded it. Reload it and review the current version before approving.';

  @override
  String get codedRefusalInvoiceCurrencyHasPayments =>
      'This invoice has a payment on record, so its currency cannot be changed: the payment states what was paid in the invoice\'s current currency.';

  @override
  String get codedRefusalInvoiceAmountsHavePayments =>
      'This invoice has a payment on record, so its amounts and line items cannot be changed: the payment states what was paid for it. Correct it with a credit memo or a new invoice.';

  @override
  String get codedRefusalInvoicePayeeHasPayments =>
      'This invoice has a payment on record, so its vendor, remittance address and payment method cannot be changed: the payment states who was paid. A different payee needs a new invoice.';

  @override
  String get codedRefusalApprovalLevelReuse =>
      'You already approved a level of this chain; a different approver is required.';

  @override
  String codedRefusalApprovalSeatNeededLater(String level) {
    return 'Approving here would leave the later level “$level” without enough approvers, because one person can approve only one level of this chain. Someone else has to approve this level. If nobody else can, reject the invoice and have it entered again after the levels are changed in the workflow definition.';
  }

  @override
  String codedRefusalApprovalWaitForEscalation(String level) {
    return 'Do not approve “$level” yet. Another approver\'s place on this level can only be filled once the level escalates, and the escalation will need your approval. One person can approve a level only once, so approving now would leave it with too few approvers. Wait until the level has escalated, then approve.';
  }

  @override
  String codedRefusalWorkflowApprovalInvalid(int step, String field) {
    return 'Step $step: the value of “$field” is not valid.';
  }

  @override
  String codedRefusalWorkflowApprovalLevelInvalid(
    int step,
    int level,
    String field,
  ) {
    return 'Step $step, approval level $level: the value of “$field” is not valid.';
  }

  @override
  String codedRefusalWorkflowApprovalReplaceSteps(String problem) {
    return '$problem This invoice keeps the steps it was entered with, so correcting the workflow doesn\'t change them. Once the workflow is right, an admin can open this invoice on the website and choose Replace Approval Steps.';
  }

  @override
  String get codedRefusalApprovalMaxUnusable =>
      'The approval step has an unusable maximum invoice amount.';

  @override
  String codedRefusalWorkflowApprovalEnterAgain(String problem) {
    return '$problem This invoice keeps the steps it was entered with, so correcting the workflow doesn\'t change them. Once the workflow is right, delete the invoice and enter it again.';
  }

  @override
  String get codedRefusalApprovalNotNamedApprover =>
      'You are not an authorized approver for this step.';

  @override
  String codedRefusalApprovalMaxExceeded(String amount, String limit) {
    return 'Invoice amount $amount exceeds the maximum allowed $limit.';
  }

  @override
  String get codedRefusalApprovalMaxMisconfigured =>
      'This workflow\'s approval step has an unusable maximum invoice amount. Approval is blocked until an admin corrects the workflow definition.';

  @override
  String codedRefusalApprovalCfoRequired(String amount, String limit) {
    return 'Invoice amount $amount exceeds $limit. CFO approval required.';
  }

  @override
  String codedRefusalApprovalCfoRequiredUnknownLimit(String amount) {
    return 'Invoice amount $amount exceeds the configured limit. CFO approval required.';
  }

  @override
  String codedRefusalApprovalCfoStructuringInexpressible(
    int days,
    String currency,
  ) {
    String _temp0 = intl.Intl.pluralLogic(
      days,
      locale: localeName,
      other: 'last $days days',
      one: 'last $days day',
    );
    return 'Another invoice from this vendor ($_temp0) could not be expressed in $currency, the currency the limit is set in, so this vendor\'s combined spend cannot be cleared against it. CFO approval required.';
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
      other: 'last $days days',
      one: 'last $days day',
    );
    return 'This invoice alone is under the threshold, but combined with $recent in other recent invoices from this vendor ($_temp0) it totals $aggregate.';
  }

  @override
  String codedRefusalGateInexpressible(String currency) {
    return 'This invoice could not be expressed in $currency, the currency the limit is set in, so it cannot be cleared against it.';
  }

  @override
  String codedRefusalGateMeasured(String measured, String currency) {
    return 'Measured as $measured — the limit is set in $currency.';
  }

  @override
  String get codedRefusalExceptionSegregationRaiser =>
      'Segregation of duties: the user whose action raised this exception cannot also clear it. Escalate it, or ask a different user to decide.';

  @override
  String get codedRefusalExceptionSegregationImplicated =>
      'Segregation of duties: a user involved in creating this invoice cannot also clear an exception that blocks its payment. Escalate it, or ask a different user to decide.';

  @override
  String get codedRefusalExceptionSegregationApprover =>
      'Segregation of duties: a user who approved this invoice cannot also clear its receipt or inspection hold. Escalate it, or ask a different user to decide.';

  @override
  String get invoiceDetailApproved => 'Invoice approved';

  @override
  String get invoiceDetailApproveFailed =>
      'Could not approve invoice — please try again';

  @override
  String get invoiceDetailRejected => 'Invoice rejected';

  @override
  String get invoiceDetailRejectFailed =>
      'Could not reject invoice — please try again';

  @override
  String get invoiceDetailRejectTitle => 'Reject Invoice';

  @override
  String get invoiceDetailRejectReason => 'Reason';

  @override
  String get invoiceDetailReject => 'Reject';

  @override
  String get invoiceDetailRecall => 'Recall approval';

  @override
  String get invoiceDetailRecallTitle => 'Recall this approval?';

  @override
  String get invoiceDetailRecallBody =>
      'The invoice goes back to review so its figures can be corrected, then needs a fresh approval through the full approval chain. Segregation of duties will count you as involved in this invoice, as it does its uploader. The original approval stays in the audit trail.';

  @override
  String get invoiceDetailRecallNeedsNewSteps =>
      'This invoice\'s own approval steps can\'t be read. After the recall, nobody can approve it until an admin opens it on the website and chooses Replace Approval Steps.';

  @override
  String get invoiceDetailRecallReason => 'Why are you recalling it?';

  @override
  String get invoiceDetailRecalled =>
      'Approval recalled. The invoice is back in review.';

  @override
  String get invoiceDetailRecallFailed =>
      'Could not recall the approval — please try again';

  @override
  String get codedRefusalInvoiceNotRecallable =>
      'Only an approved invoice, or one whose accounting system push failed after approval, can have its approval recalled.';

  @override
  String get codedRefusalInvoiceRecallInErp =>
      'The accounting system may already hold a bill for this invoice, and a bill there can be paid there. Void that bill first, from this invoice or in the accounting system; then its approval can be recalled.';

  @override
  String get codedRefusalPaymentBlocksRecall =>
      'FeohLedger is already paying this invoice: it has a live payment. Cancel its payment run or void the payment before recalling the approval.';

  @override
  String get codedRefusalCardBlocksRecall =>
      'A virtual card has been issued to pay this invoice. Cancel the card before recalling the approval.';

  @override
  String get codedRefusalRecallPeppolTransmitted =>
      'This invoice has already been sent over PEPPOL, and the receiver holds the approved document. Issue a credit note and send a corrected invoice; its approval can\'t be recalled.';

  @override
  String get codedRefusalRecallMirrorUnsigned =>
      'This invoice has been routed inter-company, and its mirror under the other entity copied the approved figures. Delete the mirror (it hasn\'t been approved yet), then recall this approval, and route the invoice again once it is re-approved.';

  @override
  String get codedRefusalRecallMirrorProgressed =>
      'This invoice has been routed inter-company, and its mirror under the other entity has already been approved or is being paid there. Correct the pair with a credit memo on each side; this approval can\'t be recalled.';

  @override
  String get codedRefusalRecallIsMirror =>
      'This invoice is an inter-company mirror: its figures are copied from the originating invoice under the other entity. Delete this mirror and correct the original invoice, then route it again.';

  @override
  String get codedRefusalRecallNoApproverRecaller =>
      'This invoice can\'t be approved again without your approval, and whoever recalls an approval can\'t approve the invoice again. Ask someone else who can approve invoices to recall it.';

  @override
  String get codedRefusalRecallNoApproverDeparted =>
      'This invoice needs the approval of people who can no longer approve in this workspace, so nobody could approve it again. Give one of them approval access again, or delete the invoice and enter it again.';

  @override
  String get codedRefusalErpVoidInProgress =>
      'This bill is being voided in the accounting system right now. Wait a few minutes, then check again.';

  @override
  String get codedRefusalPaymentLockContended =>
      'Payments on this invoice changed while it was being updated. Nothing was saved. Try again.';

  @override
  String get codedRefusalPartnerCapabilityRequired =>
      'This workspace does not have partner access. An admin can turn it on on the web, in Organization settings → Partner access.';

  @override
  String get codedRefusalPartnerLinkingDisabled =>
      'Partner linking is not enabled on this platform yet, so no link code can be generated. Contact support.';

  @override
  String invoicesBulkRejectTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count invoices',
      one: '$count invoice',
    );
    return 'Reject $_temp0';
  }

  @override
  String get commonDelete => 'Delete';

  @override
  String bulkSelectedCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count selected',
      one: '$count selected',
    );
    return '$_temp0';
  }

  @override
  String get bulkCancelSelection => 'Cancel selection';

  @override
  String get bulkSelectAll => 'Select all';

  @override
  String get bulkActionExport => 'Export';

  @override
  String get bulkActionStatus => 'Status';

  @override
  String bulkResultWithSkipped(String result, int skipped) {
    String _temp0 = intl.Intl.pluralLogic(
      skipped,
      locale: localeName,
      other: '$skipped skipped',
      one: '$skipped skipped',
    );
    return '$result ($_temp0)';
  }

  @override
  String get bulkUnknownError => 'unknown error';

  @override
  String get invoicesSelectMultiple => 'Select multiple';

  @override
  String get invoicesBulkDeleteTitle => 'Delete invoices?';

  @override
  String invoicesBulkDeleteBody(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Permanently delete $count selected invoices?',
      one: 'Permanently delete $count selected invoice?',
    );
    return '$_temp0 Invoices already paid or sent to the accounting system are skipped.';
  }

  @override
  String invoicesBulkDeleted(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Deleted $count invoices',
      one: 'Deleted $count invoice',
    );
    return '$_temp0';
  }

  @override
  String invoicesBulkDeleteFailed(String error) {
    return 'Bulk delete failed: $error';
  }

  @override
  String get invoicesBulkStatusSheetTitle => 'Change status to…';

  @override
  String invoicesBulkMoved(int count, String status) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Moved $count invoices to $status',
      one: 'Moved $count invoice to $status',
    );
    return '$_temp0';
  }

  @override
  String invoicesBulkStatusFailed(String error) {
    return 'Bulk status change failed: $error';
  }

  @override
  String get invoicesBulkExportSheetTitle => 'Export as…';

  @override
  String get invoicesExportFormatCsv => 'CSV';

  @override
  String get invoicesExportFormatXml => 'XML';

  @override
  String invoicesBulkExportFailed(String error) {
    return 'Export failed: $error';
  }

  @override
  String invoicesBulkShareFailed(String error) {
    return 'Could not open the share sheet: $error';
  }

  @override
  String invoicesBulkExported(int count, String format) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Exported $count invoices as $format',
      one: 'Exported $count invoice as $format',
    );
    return '$_temp0';
  }

  @override
  String get exceptionsSelectMultiple => 'Select exceptions';

  @override
  String exceptionsBulkResolved(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Resolved $count exceptions',
      one: 'Resolved $count exception',
    );
    return '$_temp0';
  }

  @override
  String exceptionsBulkDismissed(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Dismissed $count exceptions',
      one: 'Dismissed $count exception',
    );
    return '$_temp0';
  }

  @override
  String get invoiceStatusNew => 'New';

  @override
  String get invoiceStatusPending => 'Extracting';

  @override
  String get invoiceStatusReadyForReview => 'Ready for Review';

  @override
  String get invoiceStatusApproved => 'Approved';

  @override
  String get invoiceStatusRejected => 'Rejected';

  @override
  String get invoiceStatusSendingToErp => 'Sending to accounting system';

  @override
  String get invoiceStatusSentToErp => 'Sent to accounting system';

  @override
  String get invoiceStatusPostedInErp => 'Posted in accounting system';

  @override
  String get invoiceStatusPaymentScheduled => 'Payment Scheduled';

  @override
  String get invoiceStatusPaid => 'Paid';

  @override
  String get invoiceStatusDone => 'Done';

  @override
  String get invoiceStatusFailed => 'Failed';

  @override
  String get invoiceDetailApprove => 'Approve';

  @override
  String get invoiceDetailUnknownVendor => 'Unknown Vendor';

  @override
  String get invoiceDetailFieldInvoiceNumber => 'Invoice #';

  @override
  String get invoiceDetailFieldPoNumber => 'PO Number';

  @override
  String get invoiceDetailFieldCurrency => 'Currency';

  @override
  String get invoiceDetailFieldInvoiceDate => 'Invoice Date';

  @override
  String get invoiceDetailFieldDueDate => 'Due Date';

  @override
  String get invoiceDetailFieldDescription => 'Description';

  @override
  String get invoiceDetailFieldGlAccount => 'GL Account';

  @override
  String get invoiceDetailFieldCreated => 'Created';

  @override
  String get invoiceDetailActivity => 'Activity';

  @override
  String get invoiceDetailActivityError => 'Could not load activity';

  @override
  String get invoiceDetailFilePdfLabel =>
      'Invoice PDF. Double tap to view full screen.';

  @override
  String get invoiceDetailFileLabel =>
      'Invoice file. Double tap to view full screen.';

  @override
  String get invoiceDetailTapToViewPdf => 'Tap to view PDF';

  @override
  String get invoiceDetailTapToViewFile => 'Tap to view file';

  @override
  String get invoiceEditTitle => 'Edit Invoice';

  @override
  String get invoiceEditClose => 'Close edit form';

  @override
  String get invoiceEditVendor => 'Vendor';

  @override
  String get invoiceEditInvoiceNumber => 'Invoice #';

  @override
  String get invoiceEditAmount => 'Amount';

  @override
  String get invoiceEditPoNumber => 'PO Number';

  @override
  String get invoiceEditGlAccount => 'GL Account';

  @override
  String get invoiceEditDescription => 'Description';

  @override
  String get invoiceEditDueDate => 'Due Date';

  @override
  String get invoiceEditNotSet => 'Not set';

  @override
  String get invoiceEditInvalidAmount => 'Enter a valid amount (e.g. 1234.56)';

  @override
  String get invoiceEditClearDueDate => 'Clear due date';

  @override
  String get invoiceEditLockedNotice =>
      'Approved — the payee, amount, invoice number and PO number are frozen.';

  @override
  String get invoiceEditLockedNoticeRecall =>
      'Approved — the payee, amount, invoice number and PO number are frozen. To change them, recall the approval, correct the invoice, then have it approved again.';

  @override
  String get invoiceEditLockedHelper => 'Frozen after approval';

  @override
  String get invoiceEditPaidNotice =>
      'A payment is on record for this invoice, so the vendor and amount are frozen. GL account and description can still be changed.';

  @override
  String get invoiceEditPaidHelper => 'Frozen: a payment is on record';

  @override
  String invoiceEditDueDateHint(String value) {
    return 'Due date, currently $value. Double tap to change.';
  }

  @override
  String get warningsSectionTitle => 'Warnings & fraud flags';

  @override
  String get warningsPoMatchTitle => 'PO Match';

  @override
  String get warningsSeverityError => 'Error';

  @override
  String get warningsSeverityWarning => 'Warning';

  @override
  String get warningsSeverityInfo => 'Info';

  @override
  String get warningsPoLabel => 'PO';

  @override
  String warningsMatchLabel(String type) {
    return '$type match';
  }

  @override
  String warningsVarianceLabel(String value) {
    return '$value% variance';
  }

  @override
  String get erpStatusTitle => 'Accounting system status';

  @override
  String get erpStatusReference => 'Accounting system reference';

  @override
  String get erpStatusDocumentId => 'Document ID';

  @override
  String get erpStatusError => 'Error';

  @override
  String get erpStatusLastUpdate => 'Last update';

  @override
  String erpStatusActionBy(String action, String actor) {
    return '$action by $actor';
  }

  @override
  String get erpStatusStatus => 'Status';

  @override
  String get erpStatusOpensInErp => 'opens the bill in the accounting system';

  @override
  String get externalLinkOpenFailed => 'Couldn\'t open the link';

  @override
  String get fileViewerPdfTitle => 'Invoice PDF';

  @override
  String get fileViewerImageTitle => 'Invoice Image';

  @override
  String get fileViewerPdfError => 'Unable to load PDF';

  @override
  String get fileViewerImageError => 'Unable to load image';

  @override
  String get fileViewerRetry => 'Retry';

  @override
  String get timelineNoActivity => 'No activity yet';

  @override
  String get payTitle => 'Pay';

  @override
  String get payTabQueue => 'Queue';

  @override
  String get payTabRuns => 'Runs';

  @override
  String get paySummaryTotalPaid => 'Total Paid';

  @override
  String get paySummaryPending => 'Pending';

  @override
  String get paySummaryInQueue => 'Ready to Pay';

  @override
  String get paySummaryCardRebates => 'Card Rebates';

  @override
  String paySummaryPaymentsSubtitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count payments',
      one: '$count payment',
    );
    return '$_temp0';
  }

  @override
  String get payQueueEmpty => 'No invoices awaiting payment';

  @override
  String payQueueLoadErrorPrefix(String error) {
    return 'Couldn\'t load the payment queue: $error';
  }

  @override
  String payRunsLoadErrorPrefix(String error) {
    return 'Couldn\'t load payment runs: $error';
  }

  @override
  String payQueueDue(String date) {
    return 'Due $date';
  }

  @override
  String get payQueueNoDueDate => 'No due date';

  @override
  String payQueueDiscount(String amount) {
    return 'discount $amount';
  }

  @override
  String get payQueueOverdue => 'overdue';

  @override
  String get payQueueSelected => 'selected';

  @override
  String get payQueueBlockedDuplicate => 'Possible duplicate — unresolved';

  @override
  String get payQueueBlockedFraudFlag => 'Fraud flag — unresolved';

  @override
  String get payQueueBlockedLineTotalMismatch =>
      'Line totals don’t match — unresolved';

  @override
  String get payQueueBlockedPaymentReconciliation =>
      'Earlier payment unreconciled — may still be in flight';

  @override
  String get payQueueBlockedQualityHold =>
      'Quality hold — goods failed or await inspection';

  @override
  String get payQueueBlockedPoMismatch =>
      'Doesn’t match its purchase order — unresolved';

  @override
  String get payQueueBlockedVendorNotActive =>
      'Vendor not verified or not active — verify the vendor first';

  @override
  String get payQueueBlockedCurrencyUnknown =>
      'No currency recorded on this invoice — set its currency first';

  @override
  String get payQueueBlockedAppliedCreditMismatch =>
      'An applied credit memo no longer matches this invoice\'s vendor or currency — correct the invoice first';

  @override
  String get payQueueBlockedFullyCredited =>
      'Fully covered by credit memos — nothing to pay';

  @override
  String get payQueueBlockedLiveVirtualCard =>
      'A live virtual card claims this invoice — pay it by card';

  @override
  String get payQueueBlockedCardLeftByClosedPayment =>
      'A live card from an earlier payment that was voided, failed or cancelled is still open on this invoice — close it on the web (or reconcile it, if spent) first';

  @override
  String get payQueueBlockedErpVoidInProgress =>
      'Its bill is being voided in the accounting system right now — wait for the void to finish';

  @override
  String get payQueueBlockedGeneric => 'Unresolved exception blocks payment';

  @override
  String payQueueBlockedAnnounce(String reason) {
    return 'can’t be paid: $reason';
  }

  @override
  String payQueuePinnedMethod(String method) {
    return 'Pay by $method';
  }

  @override
  String payMethodLabel(String invoiceNumber) {
    return 'Payment method for $invoiceNumber';
  }

  @override
  String get payMethodAch => 'ACH';

  @override
  String get payMethodWire => 'Wire';

  @override
  String get payMethodCheck => 'Check';

  @override
  String get payMethodVirtualCard => 'Virtual Card';

  @override
  String paySelectedCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count invoices selected',
      one: '$count invoice selected',
    );
    return '$_temp0';
  }

  @override
  String get payClear => 'Clear';

  @override
  String get payCreateRun => 'Create Run';

  @override
  String payCreateRunFailed(String error) {
    return 'Failed to create run: $error';
  }

  @override
  String get payRunsEmpty => 'No payment runs';

  @override
  String payRunSubtitle(int count, String date) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count payments',
      one: '$count payment',
    );
    return '$_temp0 • $date';
  }

  @override
  String get payRunCfoRequiredSuffix => ' • CFO approval required';

  @override
  String payRunAnnounce(String amount, String status, String subtitle) {
    return 'Run $amount, $status, $subtitle';
  }

  @override
  String get payRunActions => 'Run actions';

  @override
  String get payRunActionExecute => 'Execute';

  @override
  String get payRunActionCancel => 'Cancel';

  @override
  String get payRunActionApprove => 'Approve as CFO';

  @override
  String get payRunApproveTitle => 'Approve payment run?';

  @override
  String payRunApproveBody(String date, int count, String amount) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count payments',
      one: '$count payment',
    );
    return 'Sign off the run created $date — $_temp0 totalling $amount. This authorizes execution; it moves no money.';
  }

  @override
  String get payRunApproveConfirm => 'Approve';

  @override
  String payRunApproveFailed(String error) {
    return 'Failed to approve: $error';
  }

  @override
  String get payRunCfoBlocked =>
      'This run needs CFO approval before it can be executed.';

  @override
  String get payRunExecuteTitle => 'Execute payment run?';

  @override
  String payRunExecuteBody(String amount) {
    return 'This sends $amount via the configured payment processor.';
  }

  @override
  String payRunExecuteFailed(String error) {
    return 'Failed to execute: $error';
  }

  @override
  String payRunCancelFailed(String error) {
    return 'Failed to cancel: $error';
  }

  @override
  String get payRunStatusDraft => 'Draft';

  @override
  String get payRunStatusCompleted => 'Completed';

  @override
  String get payRunStatusSubmitted => 'Submitted';

  @override
  String get payRunStatusPartial => 'Partial';

  @override
  String get payRunStatusFailed => 'Failed';

  @override
  String get payRunStatusCancelled => 'Cancelled';

  @override
  String get payConfirmCancel => 'Cancel';

  @override
  String get payConfirmExecute => 'Execute';

  @override
  String get loginAppName => 'FeohLedger';

  @override
  String get loginTagline => 'Accounts Payable, Made Simple';

  @override
  String get loginWorkspace => 'Workspace';

  @override
  String get loginWorkspaceHint => 'yourcompany';

  @override
  String loginWorkspaceHelper(String address) {
    return 'The first part of your web address: $address';
  }

  @override
  String get loginWorkspaceHelperNoAddress =>
      'The first part of your workspace’s web address';

  @override
  String get loginEmail => 'Email';

  @override
  String get loginPassword => 'Password';

  @override
  String get loginShowPassword => 'Show password';

  @override
  String get loginHidePassword => 'Hide password';

  @override
  String get loginRequired => 'Required';

  @override
  String get loginSignIn => 'Sign In';

  @override
  String get mfaTitle => 'Two-factor authentication';

  @override
  String get mfaHeading => 'Verify it\'s you';

  @override
  String get mfaPromptEmail => 'Enter the 6-digit code we emailed you.';

  @override
  String get mfaPromptTotp =>
      'Enter the 6-digit code from your authenticator app.';

  @override
  String get mfaEnforcedNotice =>
      'A workspace you belong to requires two-factor authentication. Verify with an email code now, then finish setting up an authenticator app in the web app.';

  @override
  String get mfaCode => 'Code';

  @override
  String get mfaCodeRequired => 'Required';

  @override
  String get mfaCodeTooShort => 'Enter at least 6 digits';

  @override
  String get mfaVerify => 'Verify';

  @override
  String get mfaSending => 'Sending…';

  @override
  String get mfaResendEmailCode => 'Resend email code';

  @override
  String get mfaSendEmailCode => 'Send email code';

  @override
  String get mfaUseEmailInstead => 'Use an email code instead';

  @override
  String get mfaUseAuthenticatorInstead => 'Use authenticator app instead';

  @override
  String get mfaEmailedAnnounce => 'A sign-in code was emailed to you.';

  @override
  String get adminUsersTitle => 'User Management';

  @override
  String get adminUsersSearchHint => 'Search by name or email';

  @override
  String get adminUsersEmpty => 'No users found';

  @override
  String get adminUsersLoadError => 'Could not load users';

  @override
  String get adminUsersEditRoles => 'Edit roles';

  @override
  String get adminUsersNoRoles => 'No roles';

  @override
  String get adminUsersDeactivate => 'Deactivate user';

  @override
  String get adminUsersActivate => 'Activate user';

  @override
  String get adminUsersCannotDeactivateSelf =>
      'You can\'t deactivate your own account';

  @override
  String get adminUsersDeactivateHint => 'Signs them out and blocks sign-in';

  @override
  String get adminUsersActivateHint => 'Restores sign-in access';

  @override
  String get adminUsersRoleActive => 'active';

  @override
  String get adminUsersRoleInactive => 'inactive';

  @override
  String get adminUsersInactiveBadge => 'Inactive';

  @override
  String adminUsersRolesUpdated(String name) {
    return 'Updated roles for $name';
  }

  @override
  String adminUsersRolesUpdateFailed(String error) {
    return 'Failed to update roles: $error';
  }

  @override
  String adminUsersActivated(String name) {
    return 'Activated $name';
  }

  @override
  String adminUsersDeactivated(String name) {
    return 'Deactivated $name';
  }

  @override
  String adminUsersUpdateFailed(String name, String error) {
    return 'Failed to update $name: $error';
  }

  @override
  String get adminUsersCreateUser => 'Create user';

  @override
  String get adminUsersCreateTitle => 'New user';

  @override
  String get adminUsersFieldFullName => 'Full name';

  @override
  String get adminUsersFieldEmail => 'Email';

  @override
  String get adminUsersFieldRoles => 'Roles';

  @override
  String get adminUsersValidationNameRequired => 'Full name is required';

  @override
  String get adminUsersValidationEmailRequired => 'Email is required';

  @override
  String get adminUsersValidationEmailInvalid => 'Enter a valid email address';

  @override
  String get adminUsersCreateSubmit => 'Create';

  @override
  String get adminUsersCreating => 'Creating…';

  @override
  String adminUsersInvited(String name, String email) {
    return 'Invited $name. We emailed $email a link to set their password.';
  }

  @override
  String adminUsersCreateFailed(String error) {
    return 'Failed to create user: $error';
  }

  @override
  String get adminUsersDelete => 'Delete user';

  @override
  String get adminUsersDeleteHint => 'Permanently removes this account';

  @override
  String get adminUsersCannotDeleteSelf => 'You can\'t delete your own account';

  @override
  String adminUsersDeleteConfirmTitle(String name) {
    return 'Delete $name?';
  }

  @override
  String adminUsersDeleteConfirmBody(String name, String email) {
    return 'This permanently removes $name ($email). This can\'t be undone.';
  }

  @override
  String adminUsersDeleted(String name) {
    return 'Deleted $name';
  }

  @override
  String adminUsersDeleteFailed(String name, String error) {
    return 'Failed to delete $name: $error';
  }

  @override
  String get orgSettingsTitle => 'Organization Settings';

  @override
  String get orgSettingsNoSettings => 'No settings';

  @override
  String get orgSettingsLoadError => 'Could not load settings';

  @override
  String get orgSettingsSectionCompany => 'Company';

  @override
  String get orgSettingsSectionInvoiceDefaults => 'Invoice defaults';

  @override
  String get orgSettingsName => 'Organization name';

  @override
  String get orgSettingsAddress => 'Address';

  @override
  String get orgSettingsPhone => 'Phone';

  @override
  String get orgSettingsWebsite => 'Website';

  @override
  String get orgSettingsTaxId => 'Tax ID';

  @override
  String get orgSettingsCity => 'City';

  @override
  String get orgSettingsPostalCode => 'Postal code';

  @override
  String get orgSettingsCountryCode => 'Country code';

  @override
  String get orgSettingsCountryCodeHelp =>
      'Two letters, e.g. US or GB. Shown as the buyer on exported e-invoices.';

  @override
  String get orgSettingsCountryCodeInvalid =>
      'Enter a two-letter country code, e.g. US or GB';

  @override
  String get orgSettingsContactEmail => 'Contact email';

  @override
  String get orgSettingsEmailInvalid => 'Enter a valid email address';

  @override
  String get orgSettingsCurrency => 'Default currency';

  @override
  String get orgSettingsPaymentTerms => 'Payment terms';

  @override
  String get orgSettingsNumberPrefix => 'Invoice number prefix';

  @override
  String get orgSettingsGlAccount => 'Default GL account';

  @override
  String get orgSettingsCostCenter => 'Default cost center';

  @override
  String get orgSettingsSave => 'Save changes';

  @override
  String get orgSettingsSaving => 'Saving…';

  @override
  String orgSettingsFieldRequired(String label) {
    return '$label is required';
  }

  @override
  String get orgSettingsSaved => 'Organization settings saved';

  @override
  String orgSettingsSaveFailed(String error) {
    return 'Failed to save: $error';
  }

  @override
  String get workflowsTitle => 'Workflows';

  @override
  String get workflowsEmpty => 'No workflows found';

  @override
  String get workflowsLoadError => 'Could not load workflows';

  @override
  String get workflowsStatusActive => 'Active';

  @override
  String get workflowsStatusInactive => 'Inactive';

  @override
  String get workflowsDefault => 'Default';

  @override
  String workflowsStepCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count steps',
      one: '$count step',
    );
    return '$_temp0';
  }

  @override
  String get workflowDetailFallbackTitle => 'Workflow';

  @override
  String workflowDetailErrorPrefix(String error) {
    return 'Could not load the workflow: $error';
  }

  @override
  String get workflowDetailNoSteps => 'This workflow has no steps.';

  @override
  String get workflowDetailDefaultWorkflow => 'Default workflow';

  @override
  String workflowDetailStepNumber(int number) {
    return 'Step $number';
  }

  @override
  String get workflowDetailStepEnabled => 'Enabled';

  @override
  String get workflowDetailStepDisabled => 'Disabled';

  @override
  String workflowDetailApproverCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count approvers',
      one: '$count approver',
    );
    return '$_temp0';
  }

  @override
  String get workflowDetailStepNotRun => 'Not run on invoices';

  @override
  String get cashFlowTitle => 'Cash Flow Forecast';

  @override
  String cashFlowErrorPrefix(String error) {
    return 'Error: $error';
  }

  @override
  String cashFlowHorizonDays(int days) {
    return '$days days';
  }

  @override
  String get cashFlowLowBalanceAlert => 'Low balance alert';

  @override
  String cashFlowBreachSingle(
    String threshold,
    String period,
    String shortfall,
  ) {
    return 'Projected to fall below the $threshold balance in $period (shortfall $shortfall).';
  }

  @override
  String cashFlowBreachMultiple(int count, String period, String shortfall) {
    return '$count periods are projected to fall below the minimum balance. Worst: $period, shortfall $shortfall.';
  }

  @override
  String get cashFlowMinimum => 'minimum';

  @override
  String get cashFlowOpeningBalance => 'Opening Balance';

  @override
  String get cashFlowProjectedEnd => 'Projected End';

  @override
  String cashFlowProjectedEndSubtitle(int days) {
    return 'in $days days';
  }

  @override
  String get cashFlowCommittedOut => 'Committed Out';

  @override
  String get cashFlowCommittedSubtitle => 'firm commitments';

  @override
  String get cashFlowPendingOut => 'Pending Out';

  @override
  String get cashFlowPendingSubtitle => 'in-flight pipeline';

  @override
  String get cashFlowOpeningSourceProvider => 'synced from bank';

  @override
  String get cashFlowOpeningSourceSettings => 'saved balance';

  @override
  String get cashFlowOpeningSourceQuery => 'manual';

  @override
  String get cashFlowOpeningSourceUnset => 'set a balance';

  @override
  String get cashFlowProjectedOutflows => 'Projected Outflows';

  @override
  String get cashFlowNoOutflows => 'No projected outflows in this horizon.';

  @override
  String cashFlowInvoiceCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count invoices',
      one: '$count invoice',
    );
    return '$_temp0';
  }

  @override
  String cashFlowCommittedAmount(String amount) {
    return 'committed $amount';
  }

  @override
  String cashFlowPendingAmount(String amount) {
    return 'pending $amount';
  }

  @override
  String cashFlowOverdueAmount(String amount) {
    return 'overdue $amount';
  }

  @override
  String cashFlowOverdueSuffix(String amount) {
    return ', $amount already past due';
  }

  @override
  String cashFlowForecastOverdue(int count, String amount) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count invoices',
      one: '$count invoice',
    );
    return '$amount across $_temp0 is already past due. Owed now, so counted in the first period.';
  }

  @override
  String get cashFlowPosition => 'Cash Position';

  @override
  String get cashFlowNoPosition =>
      'No cash-position projection for this horizon.';

  @override
  String cashFlowOutAmount(String amount) {
    return 'out $amount';
  }

  @override
  String cashFlowForecastRowLabel(
    String period,
    String scheduled,
    String committed,
    String pending,
    int count,
  ) {
    return '$period: scheduled $scheduled, committed $committed, pending $pending, $count invoices';
  }

  @override
  String cashFlowPositionRowLabel(
    String period,
    String opening,
    String outflow,
    String closing,
  ) {
    return '$period: opening $opening, outflow $outflow, closing $closing';
  }

  @override
  String get cashFlowBelowThresholdSuffix => ', below threshold';

  @override
  String cashFlowLowBalanceAlertLabel(String message) {
    return 'Low balance alert. $message';
  }

  @override
  String cashFlowForecastUnconverted(int count, String currency) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count invoices',
      one: '$count invoice',
    );
    return 'Partial: $_temp0 with no exchange rate into $currency, counted at face value — these outflows, and the committed and pending totals above, mix currencies by that much.';
  }

  @override
  String cashFlowPositionUnconverted(int count, String currency) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count invoices',
      one: '$count invoice',
    );
    return 'Unconverted: $_temp0 with no exchange rate into $currency, counted at face value — so the running balance below, and the projected end balance above, mix currencies. Book the missing rate before acting on these figures.';
  }

  @override
  String get contractsTitle => 'Contracts';

  @override
  String get contractsSearchHint => 'Search contracts...';

  @override
  String get contractsEmpty => 'No contracts found';

  @override
  String get contractsFilterDraft => 'Draft';

  @override
  String get contractsFilterActive => 'Active';

  @override
  String get contractsFilterExpired => 'Expired';

  @override
  String get contractsFilterTerminated => 'Terminated';

  @override
  String get contractsFilterCancelled => 'Cancelled';

  @override
  String get contractDetailTitle => 'Contract Detail';

  @override
  String contractDetailErrorPrefix(String error) {
    return 'Error: $error';
  }

  @override
  String get contractDetailUntitled => 'Untitled Contract';

  @override
  String get contractDetailFieldContractNumber => 'Contract #';

  @override
  String get contractDetailFieldVendor => 'Vendor';

  @override
  String get contractDetailFieldType => 'Type';

  @override
  String get contractDetailFieldCurrency => 'Currency';

  @override
  String get contractDetailFieldSpendLimit => 'Spend Limit';

  @override
  String get contractDetailNotToExceed => ' (not to exceed)';

  @override
  String get contractDetailFieldStartDate => 'Start Date';

  @override
  String get contractDetailFieldEndDate => 'End Date';

  @override
  String get contractDetailFieldSigned => 'Signed';

  @override
  String get contractDetailFieldAutoRenew => 'Auto-Renew';

  @override
  String get contractDetailYes => 'Yes';

  @override
  String get contractDetailNo => 'No';

  @override
  String get contractDetailFieldRenewalTerm => 'Renewal Term';

  @override
  String contractDetailRenewalTermMonths(int months) {
    return '$months months';
  }

  @override
  String get contractDetailFieldRenewalNotice => 'Renewal Notice';

  @override
  String contractDetailRenewalNoticeDays(int days) {
    return '$days days';
  }

  @override
  String get contractDetailFieldPaymentTerms => 'Payment Terms';

  @override
  String get contractDetailFieldDescription => 'Description';

  @override
  String get contractDetailFieldCreated => 'Created';

  @override
  String get contractDetailSectionSpend => 'Spend';

  @override
  String get contractDetailSectionLineItems => 'Line Items';

  @override
  String get contractDetailSpendInvoiced => 'Invoiced';

  @override
  String contractDetailSpendInvoiceCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count invoices',
      one: '$count invoice',
    );
    return '$_temp0';
  }

  @override
  String get contractDetailSpendOverLimit => 'Over Limit';

  @override
  String get contractDetailSpendRemaining => 'Remaining';

  @override
  String contractDetailSpendOfLimit(String limit) {
    return 'of $limit';
  }

  @override
  String get contractDetailSpendNoLimit => 'no limit set';

  @override
  String get contractDetailLineItemFallback => 'Line item';

  @override
  String contractDetailLineQty(String quantity) {
    return 'Qty $quantity';
  }

  @override
  String contractDetailLineUnitPrice(String price) {
    return '@ $price';
  }

  @override
  String contractDetailLineGl(String account) {
    return 'GL $account';
  }

  @override
  String get contractActivate => 'Activate';

  @override
  String get contractActivated => 'Contract activated';

  @override
  String get contractActivateFailed =>
      'Could not activate contract — please try again';

  @override
  String get contractTerminate => 'Terminate';

  @override
  String get contractTerminateTitle => 'Terminate Contract';

  @override
  String get contractTerminateBody =>
      'This ends the contract early. This cannot be undone. Continue?';

  @override
  String get contractTerminated => 'Contract terminated';

  @override
  String get contractTerminateFailed =>
      'Could not terminate contract — please try again';

  @override
  String get contractCancel => 'Cancel contract';

  @override
  String get contractCancelTitle => 'Cancel Contract';

  @override
  String get contractCancelBody =>
      'This withdraws the contract — no further invoices can be matched against it. This cannot be undone. Continue?';

  @override
  String get contractCancelled => 'Contract cancelled';

  @override
  String get contractCancelFailed =>
      'Could not cancel contract — please try again';

  @override
  String get exceptionDetailTitle => 'Exception';

  @override
  String exceptionDetailErrorPrefix(String error) {
    return 'Could not load the exception: $error';
  }

  @override
  String get exceptionDetailOverdue => 'Overdue';

  @override
  String get exceptionDetailSectionDescription => 'Description';

  @override
  String exceptionDetailPoRematch(String po, String erp, String date) {
    return 'PO $po changed in $erp on $date, and a re-check now matches. Review it to clear the hold.';
  }

  @override
  String exceptionDetailPoRematchNoDate(String po, String erp) {
    return 'PO $po changed in $erp, and a re-check now matches. Review it to clear the hold.';
  }

  @override
  String exceptionDetailPoRematchNoPo(String erp) {
    return 'The purchase order changed in $erp, and a re-check now matches. Review it to clear the hold.';
  }

  @override
  String erpRefusalVendorNotLinked(String provider) {
    return 'This vendor isn\'t in $provider yet. Sync vendors from $provider, or add the vendor there, then retry.';
  }

  @override
  String erpRefusalAccountNotLinked(String provider, String accounts) {
    return 'Not linked to an account in $provider: $accounts. Sync the chart of accounts from $provider, or recode the invoice to a linked account, then retry.';
  }

  @override
  String erpRefusalAccountNotLinkedUncoded(String provider) {
    return 'A line has no GL account, and the invoice has none to fall back on. Code it to an account linked to $provider, then retry.';
  }

  @override
  String get erpRefusalNotConnected =>
      'The accounting system isn\'t connected, or its connection has expired. An administrator can reconnect it under Organization, then retry.';

  @override
  String get erpRefusalInvoiceDueBeforeDate =>
      'This invoice is due before its invoice date, which the accounting system rejects. Correct the dates, then retry.';

  @override
  String erpRefusalAmountMismatch(String provider) {
    return 'The line amounts don\'t add up to the approved amount, so the bill wasn\'t sent to $provider. Correct the lines or the tax, then retry.';
  }

  @override
  String get erpRefusalLineAmountMissing =>
      'A line has no amount — no total, and no quantity and unit price to work one out from. Fill it in, then retry.';

  @override
  String erpRefusalPostedTotalMismatch(String provider) {
    return '$provider worked out a different total from the approved amount (often a default tax code), so the bill wasn\'t kept. Check the vendor\'s and accounts\' tax settings in $provider, then retry.';
  }

  @override
  String erpRefusalPostedTotalUnconfirmed(String provider) {
    return 'The bill was created in $provider, but $provider didn\'t report its total, so it can\'t be confirmed. Check the bill in $provider before you retry.';
  }

  @override
  String erpRefusalPreviousBillRemoved(String provider) {
    return 'Every bill sent for this invoice was deleted or voided in $provider, so it won\'t be sent again automatically. Check $provider, then ask an administrator how to proceed.';
  }

  @override
  String erpRefusalTaxNotItemised(String provider) {
    return '$provider needs the tax on each line, but this invoice states it only in total. Enter the tax per line, then retry.';
  }

  @override
  String erpRefusalTaxRateUnresolved(String provider) {
    return '$provider has no tax rate that matches this invoice\'s tax. Set the rate up in $provider, or correct the tax, then retry.';
  }

  @override
  String erpRefusalMissingDates(String provider) {
    return '$provider needs both an invoice date and a due date. Add them, then retry.';
  }

  @override
  String erpRefusalBillRefused(String provider) {
    return '$provider refused this bill and did not create it. Check the bill\'s vendor, accounts, dates and amounts against $provider, correct them, then retry.';
  }

  @override
  String erpRefusalDuplicateNumber(String provider) {
    return '$provider already has a bill with this invoice number. Check $provider for a duplicate before you retry.';
  }

  @override
  String erpRefusalDocNumberTooLong(String provider) {
    return 'The invoice number is longer than $provider allows. Shorten it, then retry.';
  }

  @override
  String erpRefusalCurrencyUnknown(String provider) {
    return '$provider reports no home currency, so the bill\'s currency can\'t be checked. Set the home currency in $provider, then retry.';
  }

  @override
  String erpRefusalCurrencyNotEnabled(String provider) {
    return 'This invoice isn\'t in $provider\'s home currency, and multicurrency is off there. Turn multicurrency on in $provider, or correct the currency, then retry.';
  }

  @override
  String erpRefusalIdempotencyLookupIncomplete(String provider) {
    return '$provider couldn\'t confirm whether this invoice was already sent, so it wasn\'t sent again. Retry in a few minutes.';
  }

  @override
  String erpRefusalPurchasesNotPermitted(String provider) {
    return '$provider did not allow this bill to be created. Either the business is on Accounting Start, which cannot create purchase invoices, or the connected Sage user lacks Purchases access. Upgrade the plan or give that user Purchases access in $provider, then retry.';
  }

  @override
  String erpRefusalExistingInvoiceNotOpen(String provider) {
    return '$provider already holds this invoice and it\'s no longer a draft, so it can\'t be changed from here. Review it in $provider.';
  }

  @override
  String erpRefusalLineAmountPrecision(String provider) {
    return 'A line amount has more decimal places than this currency allows in $provider. Round it, then retry.';
  }

  @override
  String erpRefusalPayToVendorDiffers(String provider) {
    return '$provider has this bill set to pay a different vendor from the one approved (its pay-to vendor), so it wasn\'t posted as this bill. Check the pay-to vendor on the bill and on the vendor\'s card in $provider, then retry.';
  }

  @override
  String erpRefusalBillNotPosted(String provider) {
    return '$provider holds this bill but doesn\'t show it as posted yet, usually because it\'s waiting for approval there. Approve it in $provider, then retry. It won\'t be created twice.';
  }

  @override
  String erpRefusalBillRejected(String provider) {
    return '$provider holds this bill, but it was rejected or cancelled there, so it will never post. Delete it or enter it again in $provider before you retry, and don\'t mark this invoice done: nothing will pay it.';
  }

  @override
  String erpRefusalCurrencyNotSetUp(String provider) {
    return '$provider has no active currency for this invoice\'s currency code. Add or reactivate that currency in $provider (a foreign one needs Multiple Currencies turned on), or correct the invoice\'s currency, then retry.';
  }

  @override
  String erpRefusalCurrencyNotSupported(String provider) {
    return '$provider takes bills only in the company\'s own currency. Correct the currency, or enter the bill in $provider directly.';
  }

  @override
  String erpRefusalForeignCurrencySupplier(String provider) {
    return 'This supplier is set up for a foreign currency in $provider, which can\'t be posted to from here. Enter the bill in $provider directly.';
  }

  @override
  String erpRefusalCorrelationTotalMismatch(String provider) {
    return '$provider already holds a bill from an earlier attempt with a different total. Check that bill in $provider before you retry.';
  }

  @override
  String erpRefusalTaxTypeNotResolved(String provider) {
    return 'An account\'s tax type in $provider isn\'t a fixed rate, so the tax can\'t be split out. Give the account a tax type in $provider, then retry.';
  }

  @override
  String erpRefusalTaxMismatch(String provider) {
    return 'The tax $provider would book differs from the tax on the invoice. Check the accounts\' tax types in $provider, or correct the tax, then retry.';
  }

  @override
  String erpRefusalTaxNotStated(String provider) {
    return 'The invoice states no tax, but its accounts carry tax in $provider. Enter the invoice\'s tax, then retry.';
  }

  @override
  String erpRefusalSubscriptionKeyMissing(String provider) {
    return 'The $provider subscription key is missing. An administrator can add it under Organization, then retry.';
  }

  @override
  String erpRefusalApAccountNotConfigured(String provider) {
    return 'No accounts-payable account is set for $provider. An administrator can set it under Organization, then retry.';
  }

  @override
  String erpRefusalCurrencyNotConfigured(String provider) {
    return 'No ledger currency is set for $provider. An administrator can set it under Organization, then retry.';
  }

  @override
  String erpRefusalCurrencyMismatch(String provider) {
    return 'The invoice\'s currency isn\'t the $provider ledger currency. Correct the currency, then retry.';
  }

  @override
  String erpRefusalInvoiceDateMissing(String provider) {
    return '$provider needs an invoice date. Add it, then retry.';
  }

  @override
  String erpRefusalDueDateMissing(String provider) {
    return '$provider needs a due date. Add it, then retry.';
  }

  @override
  String erpRefusalAmountNotPositive(String provider) {
    return '$provider takes only invoices for more than zero. Correct the amount, or record a credit memo instead.';
  }

  @override
  String erpRefusalJobUnconfirmed(String provider) {
    return '$provider accepted the invoice but hasn\'t confirmed it was created. Retry to check again — it won\'t be sent twice.';
  }

  @override
  String erpRefusalJobFailed(String provider) {
    return '$provider accepted the invoice, but its background job failed and created nothing. Check the vendor, accounts, transaction codes and posting period in $provider, then retry.';
  }

  @override
  String erpRefusalCallBudgetTenant(String provider) {
    return 'This workspace has used its share of today\'s $provider API calls, so FeohLedger made no call. The allowance resets at midnight UTC — retry then.';
  }

  @override
  String erpRefusalCallBudgetQuota(String provider) {
    return '$provider has paused API calls for the subscription FeohLedger uses (its daily quota is used), so FeohLedger made no call. It resets at midnight UTC — retry then.';
  }

  @override
  String erpRefusalCallBudgetRateLimited(String provider) {
    return '$provider asked FeohLedger to slow down, so no call was made. Retry in a minute.';
  }

  @override
  String erpRefusalBillLeftUnposted(String provider) {
    return '$provider holds this bill as a draft or awaiting approval, not posted, so nothing is in accounts payable there yet. Post or approve it in $provider, then retry.';
  }

  @override
  String erpRefusalMergeSyncPending(String provider) {
    return '$provider has not finished syncing invoices since an earlier attempt to send this bill, whose outcome is unknown, so it may already hold the bill. Nothing was sent. Retry after $provider\'s next invoice sync: if the bill is there by then, the retry links to it instead of creating a second one.';
  }

  @override
  String get erpRefusalCredentialsUnavailable =>
      'The accounting system credentials couldn\'t be opened just now. Retry in a few minutes; if it keeps failing, tell an administrator.';

  @override
  String get erpRefusalCredentialSuspended =>
      'The accounting system credentials are paused because the person who last set them can no longer vouch for them, so nothing was sent. The workspace\'s owner or one of its own admins confirms them on Suspended settings, then retry.';

  @override
  String erpRefusalPeriodClosed(String provider) {
    return '$provider refused this bill because its date is in a closed period (the books are closed). Change the invoice date or reopen the period in $provider, then retry.';
  }

  @override
  String erpRefusalVendorInactive(String provider) {
    return '$provider refused this bill because its vendor is inactive or deleted there. Make the vendor active in $provider, then retry.';
  }

  @override
  String erpRefusalAccountInactive(String provider, String accounts) {
    return '$provider refused this bill because $accounts is inactive or deleted there. Make the account active in $provider, or recode the invoice to an active account, then retry.';
  }

  @override
  String erpRefusalReferenceInvalid(String provider, String code) {
    return '$provider refused this bill because it refers to a vendor or account it doesn\'t accept (Intuit error $code). Check that the vendor and every account on the bill exist and are active in $provider, sync them again, then retry.';
  }

  @override
  String erpRefusalCompanySubscriptionInactive(String provider) {
    return '$provider refused this bill because the company\'s subscription has ended, was cancelled or has a billing problem. Resolve it in $provider, then retry.';
  }

  @override
  String erpRefusalIntuitFault(String provider, String code) {
    return '$provider refused this bill (Intuit error $code). Check the bill\'s details against $provider and correct them, then retry. If it keeps failing, give an administrator the error code.';
  }

  @override
  String erpRefusalPaymentAccountNotMapped(String provider) {
    return '$provider was not told about this payment: no account to record it from is set. Choose the bill-payment account under Organization → accounting system integration, then retry the payment sync.';
  }

  @override
  String erpRefusalBillNotInErp(String provider) {
    return '$provider no longer has the bill this payment was for (it was deleted there), so the payment was not recorded there. Check the bill in $provider.';
  }

  @override
  String erpRefusalPaymentExceedsBalance(String provider) {
    return '$provider shows less still owed on this bill than this payment, so recording it would overpay the bill. Check what was already paid in $provider.';
  }

  @override
  String erpRefusalBillPaymentVoided(String provider) {
    return 'This payment was recorded in $provider and then voided there, so it is not recorded again. Decide in $provider whether the bill is paid.';
  }

  @override
  String erpRefusalPaymentsScopeMissing(String provider) {
    return '$provider was connected before FeohLedger asked for permission to record payments, so this payment isn\'t recorded there. Reconnect $provider in Organization settings to grant it, then record the payment in $provider or retry.';
  }

  @override
  String erpRefusalBillKeyShared(String provider) {
    return '$provider already has a bill with this supplier and invoice number, and another invoice in FeohLedger has the same supplier and number, so that bill wasn\'t linked to this invoice and no second bill was created. Check in $provider which invoice the bill is for. If this invoice\'s number is wrong, correct it and retry; otherwise ask an administrator how to proceed.';
  }

  @override
  String erpRefusalExceptionBlocksExport(String type) {
    return 'This invoice has an open $type exception. Resolve or dismiss it in Exceptions, then send it to the accounting system.';
  }

  @override
  String erpRefusalExceptionBlocksExportPossiblyPosted(String type) {
    return 'This invoice has an open $type exception, and an earlier attempt may already have created the bill in the accounting system. Check the accounting system before anyone pays it, then resolve or dismiss the exception in Exceptions.';
  }

  @override
  String get erpRefusalPaymentBlocksExport =>
      'FeohLedger is already paying this invoice: it has a live payment. Cancel its payment run or void the payment before sending the invoice to the accounting system.';

  @override
  String get erpRefusalPaymentBlocksExportPossiblyPosted =>
      'FeohLedger is already paying this invoice, and an earlier attempt may already have created the bill in the accounting system. Check the accounting system and make sure nobody pays the bill there as well.';

  @override
  String get erpRefusalVendorBlocked =>
      'This invoice\'s vendor is blocked from payment. Unblock the vendor before sending the invoice to the accounting system.';

  @override
  String get erpRefusalVendorSanctionsMatch =>
      'This invoice\'s vendor matched a sanctions list. Review the vendor\'s screening before sending the invoice to the accounting system.';

  @override
  String get erpRefusalVendorSanctionsReview =>
      'This invoice\'s vendor is held for sanctions screening review. Re-screen the vendor once the review is done, then send the invoice to the accounting system.';

  @override
  String get erpRefusalVendorRejected =>
      'This invoice\'s vendor has been rejected. Link the invoice to the correct vendor before sending it to the accounting system.';

  @override
  String get erpRefusalVendorStatusUnknown =>
      'This invoice\'s vendor has a status that cannot be sent to the accounting system. Set the vendor to active before sending the invoice to the accounting system.';

  @override
  String get erpRefusalVendorHoldPossiblyPosted =>
      'An earlier attempt may already have created the bill in the accounting system; check there before anyone pays it.';

  @override
  String get erpRefusalCurrencyBlocksExport =>
      'This invoice has no valid currency. Set its currency before sending it to the accounting system.';

  @override
  String get erpRefusalRetriesExhausted =>
      'This push had no attempts left, so no attempt was made this time. Retry to send it with a fresh set of attempts.';

  @override
  String get erpRefusalPushInterrupted =>
      'This push was interrupted and never finished. It is too old (or older than the current accounting system connection) to send again without someone checking. Make sure the bill isn\'t already in the accounting system, then retry.';

  @override
  String get erpRefusalCardBlocksExport =>
      'A virtual card has been issued to pay this invoice. Cancel the card before sending the invoice to the accounting system.';

  @override
  String get erpRefusalCardBlocksExportPossiblyPosted =>
      'A virtual card has been issued to pay this invoice, and an earlier attempt may already have created the bill in the accounting system. Check the accounting system and make sure nobody pays the bill there as well.';

  @override
  String get erpRefusalTypeDuplicate => 'Duplicate Invoice';

  @override
  String get erpRefusalTypeFraudFlag => 'Fraud Flag';

  @override
  String exceptionDetailErpPaymentTitle(String erp) {
    return 'Payment reported by $erp';
  }

  @override
  String exceptionDetailErpPaymentAmount(String erp) {
    return 'Amount $erp reports paid';
  }

  @override
  String get exceptionDetailErpPaymentPaidOn => 'Paid on';

  @override
  String get exceptionDetailErpPaymentReference => 'Reference';

  @override
  String erpRefusalUnknown(String erp) {
    return 'This was refused in $erp for a reason this version of the app can\'t describe. Update the app, or check the record in $erp.';
  }

  @override
  String get exceptionDetailErpPaymentNotStated => 'Not stated';

  @override
  String get exceptionDetailErpPaymentRecordOnWeb =>
      'Record this payment from Exceptions in the web app: that resolves the exception and marks the invoice paid.';

  @override
  String get exceptionDetailYourErp => 'your accounting system';

  @override
  String get exceptionDetailSectionInvoice => 'Invoice';

  @override
  String get exceptionDetailNoLinkedInvoice => 'No linked invoice';

  @override
  String get exceptionDetailFieldNumber => 'Number';

  @override
  String get exceptionDetailFieldVendor => 'Vendor';

  @override
  String get exceptionDetailFieldAmount => 'Amount';

  @override
  String get exceptionDetailFieldSeverity => 'Severity';

  @override
  String get exceptionDetailSectionSla => 'SLA';

  @override
  String get exceptionDetailFieldCreated => 'Created';

  @override
  String get exceptionDetailFieldDue => 'Due';

  @override
  String get exceptionDetailNoSla => 'No SLA set';

  @override
  String get exceptionDetailFieldStatus => 'Status';

  @override
  String get exceptionDetailOnTrack => 'On track';

  @override
  String get exceptionDetailResolvedIn => 'Resolved in';

  @override
  String exceptionDetailResolvedInHours(String hours) {
    return '$hours h';
  }

  @override
  String get exceptionDetailSectionAssignee => 'Assignee';

  @override
  String get exceptionDetailUnassigned => 'Unassigned';

  @override
  String get exceptionDetailAssign => 'Assign';

  @override
  String get exceptionDetailReassign => 'Reassign';

  @override
  String get exceptionDetailSectionResolution => 'Resolution';

  @override
  String get exceptionDetailResolutionNote => 'Note';

  @override
  String get exceptionDetailResolutionBy => 'By';

  @override
  String get exceptionDetailResolutionAt => 'At';

  @override
  String get exceptionDetailActionResolved => 'Exception resolved';

  @override
  String get exceptionDetailActionEscalated => 'Exception escalated';

  @override
  String get exceptionDetailActionDismissed => 'Exception dismissed';

  @override
  String get exceptionDetailActionResolveFailed =>
      'Could not resolve the exception';

  @override
  String get exceptionDetailActionEscalateFailed =>
      'Could not escalate the exception';

  @override
  String get exceptionDetailActionDismissFailed =>
      'Could not dismiss the exception';

  @override
  String get exceptionDetailAssignTo => 'Assign to';

  @override
  String get exceptionDetailUnassign => 'Unassign';

  @override
  String exceptionDetailLoadUsersFailed(String error) {
    return 'Could not load users: $error';
  }

  @override
  String get exceptionDetailAssigneeUpdateFailed =>
      'Could not update the assignee';

  @override
  String get exceptionDetailUnassigned2 => 'Exception unassigned';

  @override
  String exceptionDetailAssignedTo(String name) {
    return 'Assigned to $name';
  }

  @override
  String get settingsHelp => 'Help';

  @override
  String get settingsHelpHint =>
      'Guides for your workspace, opened in your browser';

  @override
  String get settingsHelpUnavailable =>
      'Couldn\'t open the help centre. Sign in to your workspace on the web and open Help there.';

  @override
  String get inspectionsTitle => 'Quality Inspections';

  @override
  String get inspectionsRecord => 'Record inspection';

  @override
  String get inspectionsEmpty => 'No quality inspections recorded.';

  @override
  String get inspectionsEmptyFiltered => 'No inspections with this outcome.';

  @override
  String inspectionsLoadErrorPrefix(String error) {
    return 'Couldn\'t load inspections: $error';
  }

  @override
  String get inspectionsResultPass => 'Pass';

  @override
  String get inspectionsResultFail => 'Fail';

  @override
  String get inspectionsResultPartial => 'Partial acceptance';

  @override
  String get inspectionsResultUnknown => 'Unknown result';

  @override
  String inspectionsResultAnnounce(String result) {
    return 'Result: $result';
  }

  @override
  String get inspectionsNotLinked => 'Not linked';

  @override
  String get inspectionsNotLinkedHint =>
      'This inspection is tied to no goods receipt and no purchase order, so PO matching will never read it.';

  @override
  String get inspectionsReceiptUnnamed => 'Receipt not named';

  @override
  String get inspectionsHintPass => 'Goods accepted — the match is unchanged.';

  @override
  String get inspectionsHintFail =>
      'Goods refused — the invoice drops to mismatch and a quality hold blocks payment.';

  @override
  String get inspectionsHintPartial =>
      'Some goods accepted — the match drops to partial and the accepted quantity is flagged.';

  @override
  String get inspectionsHintUnknown =>
      'This outcome is outside the pass / fail / partial vocabulary, so its effect on the match cannot be stated.';

  @override
  String inspectionsRecorded(String number) {
    return 'Inspection $number recorded';
  }

  @override
  String inspectionsRecordFailed(String error) {
    return 'Could not record the inspection: $error';
  }

  @override
  String inspectionsReceiptsLoadFailed(String error) {
    return 'Could not load goods receipts: $error';
  }

  @override
  String get inspectionRecordTitle => 'Record Quality Inspection';

  @override
  String get inspectionRecordClose => 'Close the inspection form';

  @override
  String get inspectionRecordReceipt => 'Goods receipt';

  @override
  String get inspectionRecordReceiptHint =>
      'PO matching only reads an inspection through its goods receipt, so an inspection has to name the delivery it covers.';

  @override
  String inspectionRecordReceiptsBounded(int shown, int total) {
    return 'Showing the $shown most recent of $total receipts. Record from the web app if the delivery you need is not listed.';
  }

  @override
  String get inspectionRecordNoReceipts =>
      'No goods receipts yet — an inspection covers a delivery, so there is nothing to record against.';

  @override
  String get inspectionRecordNumber => 'Inspection #';

  @override
  String get inspectionRecordNumberRequired => 'Enter an inspection number';

  @override
  String get inspectionRecordResult => 'Result';

  @override
  String get inspectionRecordAcceptedQuantity => 'Accepted quantity';

  @override
  String get inspectionRecordRejectedQuantity => 'Rejected quantity';

  @override
  String get inspectionRecordAcceptedRequired =>
      'Required for a partial acceptance';

  @override
  String get inspectionRecordInvalidQuantity =>
      'Use up to 8 digits and 4 decimals';

  @override
  String get inspectionRecordInspectedDate => 'Inspected date';

  @override
  String get inspectionRecordDateNotSet => 'Not set';

  @override
  String get inspectionRecordClearDate => 'Clear the inspected date';

  @override
  String get inspectionRecordInspector => 'Inspector';

  @override
  String get inspectionRecordNotes => 'Deviation notes';

  @override
  String get inspectionRecordNotesHint =>
      'Quoted into the invoice’s match issue on a failed inspection, so whoever works the quality hold reads them.';

  @override
  String get inspectionRecordSubmit => 'Record inspection';

  @override
  String get inspectionDetailTitle => 'Inspection';

  @override
  String get inspectionDetailNotFound => 'Inspection not found';

  @override
  String inspectionDetailErrorPrefix(String error) {
    return 'Could not load the inspection: $error';
  }

  @override
  String get inspectionDetailFieldReceipt => 'Goods receipt';

  @override
  String get inspectionDetailFieldInspectedDate => 'Inspected';

  @override
  String get inspectionDetailFieldInspector => 'Inspector';

  @override
  String get inspectionDetailFieldAccepted => 'Accepted quantity';

  @override
  String get inspectionDetailFieldRejected => 'Rejected quantity';

  @override
  String get inspectionDetailFieldStatus => 'Status';

  @override
  String get inspectionDetailFieldCreated => 'Created';

  @override
  String get inspectionDetailSectionNotes => 'Deviation notes';

  @override
  String get adaptiveTitle => 'Adaptive Workflows';

  @override
  String get adaptiveTabSuggestions => 'Suggestions';

  @override
  String get adaptiveTabPatterns => 'Approval patterns';

  @override
  String get adaptiveTabAnomalies => 'Anomalies';

  @override
  String get adaptiveAdvisoryNote =>
      'Everything here is advisory. Nothing on this screen has changed a workflow — a recommendation only takes effect when someone with the right role applies it in the web app, through the same audited path a manual edit uses.';

  @override
  String get adaptiveSuggestionsEmpty =>
      'No suggestions — not enough consistent approval history yet.';

  @override
  String get adaptiveSuggestionsError => 'Could not load the suggestions.';

  @override
  String get adaptiveSuggestionsShowOpen => 'Open';

  @override
  String get adaptiveSuggestionsShowAll => 'All';

  @override
  String adaptiveSuggestionsConfidence(String pct) {
    return 'Confidence $pct%';
  }

  @override
  String get adaptiveSuggestionsDismiss => 'Dismiss';

  @override
  String get adaptiveSuggestionsDismissTitle => 'Dismiss this suggestion?';

  @override
  String get adaptiveSuggestionsDismissBody =>
      'It stays dismissed across recomputation, and no workflow changes either way.';

  @override
  String get adaptiveSuggestionsDismissed => 'Suggestion dismissed.';

  @override
  String adaptiveSuggestionsDismissFailed(String error) {
    return 'Could not dismiss that suggestion: $error';
  }

  @override
  String get adaptiveSuggestionStatusOpen => 'Open';

  @override
  String get adaptiveSuggestionStatusDismissed => 'Dismissed';

  @override
  String get adaptiveSuggestionStatusApplied => 'Applied';

  @override
  String get adaptiveSuggestionStatusStale => 'Stale';

  @override
  String get adaptiveSuggestionStatusUnknown => 'Unknown status';

  @override
  String adaptiveSuggestionStatusAnnounce(String status) {
    return 'Status: $status';
  }

  @override
  String get adaptivePatternsError => 'Could not load the approval patterns.';

  @override
  String get adaptivePatternsEmptyApprovers =>
      'No approval decisions in this window yet.';

  @override
  String get adaptivePatternsEmptyVendors =>
      'No supplier approval history in this window yet.';

  @override
  String get adaptivePatternsSectionApprovers => 'By approver';

  @override
  String get adaptivePatternsSectionVendors => 'By vendor';

  @override
  String adaptivePatternsLookback(int days) {
    return 'Deterministic statistics over the last $days days of this workspace’s own approval history — no model, recomputed every time you look.';
  }

  @override
  String get adaptivePatternsCurrencyNote =>
      'Amounts are in your organization’s reporting currency.';

  @override
  String get adaptivePatternsUnknownApprover => 'Unknown approver';

  @override
  String adaptivePatternsApproverSummary(int approved, int rejected) {
    return '$approved approved · $rejected rejected';
  }

  @override
  String adaptivePatternsApproverTiming(String rate, String days) {
    return '$rate% approval rate · median $days days';
  }

  @override
  String adaptivePatternsVendorConsistency(String pct) {
    return '$pct% approved unedited';
  }

  @override
  String adaptivePatternsVendorMoney(String median, String avg) {
    return 'Median $median · average $avg';
  }

  @override
  String adaptivePatternsUnconverted(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other:
          '$count approvals could not be expressed in the reporting currency and are excluded from the amounts above — the sample still counts them',
      one:
          '$count approval could not be expressed in the reporting currency and is excluded from the amounts above — the sample still counts it',
    );
    return '$_temp0';
  }

  @override
  String get adaptiveAnomaliesIntro =>
      'Invoices in review that sit outside their own supplier’s established pattern — on amount, on approver, or on how long they have been waiting. Read-only: flagging here raises nothing and blocks nothing.';

  @override
  String get adaptiveAnomaliesEmpty =>
      'Nothing in review is outside its supplier’s normal pattern.';

  @override
  String get adaptiveAnomaliesError => 'Could not load the anomaly scan.';

  @override
  String adaptiveAnomaliesScanned(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count invoices in review scanned.',
      one: '$count invoice in review scanned.',
    );
    return '$_temp0';
  }

  @override
  String get adaptiveAnomaliesInsufficient =>
      'Not enough history for this supplier yet.';

  @override
  String get invoiceWarningMissingVendorName => 'Missing vendor name';

  @override
  String get invoiceWarningMissingInvoiceNumber => 'Missing invoice number';

  @override
  String get invoiceWarningMissingAmount => 'Missing or zero amount';

  @override
  String get invoiceWarningDuplicateInvoiceNumber =>
      'Duplicate invoice number for this vendor';

  @override
  String invoiceWarningDuplicateDocument(String invoiceNumber) {
    return 'This file was already uploaded as bill $invoiceNumber';
  }

  @override
  String get invoiceWarningDuplicateDocumentUnnumbered =>
      'This file was already uploaded as another bill';

  @override
  String get invoiceWarningPossibleDuplicateInvoiceNumber =>
      'Possible duplicate: another invoice from this vendor has a near-identical number';

  @override
  String get invoiceWarningPossibleDuplicateSameAmountAndDate =>
      'Possible duplicate: another invoice from this vendor has the same amount and date';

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
          ' (plus $crossEntityCount near-identical invoices under another entity)',
      one:
          ' (plus $crossEntityCount near-identical invoice under another entity)',
      zero: '',
    );
    return 'Potential duplicate: $similarity match to $invoiceNumber from $vendorName$_temp0';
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
          ' (plus $crossEntityCount near-identical invoices under another entity)',
      one:
          ' (plus $crossEntityCount near-identical invoice under another entity)',
      zero: '',
    );
    return 'Potential duplicate: $similarity match to $invoiceNumber$_temp0';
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
          ' (plus $crossEntityCount near-identical invoices under another entity)',
      one:
          ' (plus $crossEntityCount near-identical invoice under another entity)',
      zero: '',
    );
    return 'Potential duplicate: $similarity match to another invoice from $vendorName$_temp0';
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
          ' (plus $crossEntityCount near-identical invoices under another entity)',
      one:
          ' (plus $crossEntityCount near-identical invoice under another entity)',
      zero: '',
    );
    return 'Potential duplicate: $similarity match to another invoice$_temp0';
  }

  @override
  String invoiceWarningDuplicateSimilarCrossEntity(String similarity) {
    return 'Potential duplicate: $similarity match to a near-identical invoice under another entity';
  }

  @override
  String invoiceWarningRoundAmount(String amount) {
    return 'Round amount: $amount';
  }

  @override
  String get invoiceWarningFutureInvoiceDate => 'Invoice date is in the future';

  @override
  String invoiceWarningRushPayment(int days) {
    String _temp0 = intl.Intl.pluralLogic(
      days,
      locale: localeName,
      other: '$days days',
      one: '$days day',
    );
    return 'Rush payment: due within $_temp0 of the invoice date';
  }

  @override
  String get invoiceWarningPastDue => 'Invoice is past due';

  @override
  String invoiceWarningAiAllowanceReached(int included) {
    String _temp0 = intl.Intl.pluralLogic(
      included,
      locale: localeName,
      other: '$included AI-read invoices are',
      one: '$included AI-read invoice is',
    );
    return 'AI reading is paused: this month\'s $_temp0 used. Enter the details manually, or upgrade your plan under Settings → Subscription.';
  }

  @override
  String get invoiceWarningAiSpendCapReached =>
      'AI reading is paused: this month\'s AI spending cap is reached. Enter the details manually, or raise the cap under Settings → Subscription.';

  @override
  String get invoiceWarningUnverifiedVendor => 'Vendor is unverified';

  @override
  String invoiceWarningPersonalEmailDomain(String domain) {
    return 'Vendor email uses personal domain: $domain';
  }

  @override
  String invoiceWarningNewVendorLargeAmount(int days, String amount) {
    String _temp0 = intl.Intl.pluralLogic(
      days,
      locale: localeName,
      other: '$days days',
      one: '$days day',
    );
    return 'New vendor (created $_temp0 ago) submitting large invoice $amount';
  }

  @override
  String get invoiceWarningRemitToChanged =>
      'Remit-to address changed since the last approved invoice for this vendor';

  @override
  String invoiceWarningAmountAboveVendorMean(
    String amount,
    String sigma,
    String mean,
  ) {
    return 'Amount $amount is $sigmaσ above this vendor\'s historical mean ($mean)';
  }

  @override
  String get invoiceWarningAnomalyCheckUnfinished =>
      'The automatic anomaly check could not be completed. Compare this invoice with the vendor\'s earlier ones';

  @override
  String invoiceWarningLlmAnomaly(String reason) {
    return 'AI-flagged anomaly: $reason';
  }

  @override
  String invoiceWarningLineTotalMismatch(
    String lineItemsTotal,
    String headerAmount,
  ) {
    return 'Line items total $lineItemsTotal but the invoice amount is $headerAmount';
  }

  @override
  String invoiceWarningPriceVarianceOver(
    String deltaPct,
    String item,
    String unitPrice,
    String baselineUnitPrice,
  ) {
    return 'Unit price $deltaPct over this vendor\'s baseline for $item ($unitPrice vs $baselineUnitPrice)';
  }

  @override
  String invoiceWarningPriceVarianceUnder(
    String deltaPct,
    String item,
    String unitPrice,
    String baselineUnitPrice,
  ) {
    return 'Unit price $deltaPct under this vendor\'s baseline for $item ($unitPrice vs $baselineUnitPrice)';
  }

  @override
  String invoiceWarningNewChargeLine(String item) {
    return 'New charge from this vendor: $item matches no line on its earlier approved invoices';
  }

  @override
  String invoiceWarningFeeIncrease(
    String item,
    String deltaPct,
    String amount,
    String previousAmount,
  ) {
    return 'Fee $item rose $deltaPct to $amount from $previousAmount on this vendor\'s previous approved invoice';
  }

  @override
  String invoiceWarningPoNotFound(String poNumber) {
    return 'PO $poNumber not found';
  }

  @override
  String invoiceWarningPoAmountVariance(
    String variancePct,
    String poNumber,
    String invoiceAmount,
    String poTotal,
  ) {
    return 'Amount variance $variancePct vs PO $poNumber (invoice $invoiceAmount vs PO $poTotal)';
  }

  @override
  String invoiceWarningPoBilledBeyondTotal(
    String billedAmount,
    String poNumber,
    String poTotal,
  ) {
    return 'Other invoices already bill $billedAmount against PO $poNumber, whose total is $poTotal — this invoice takes it past that total';
  }

  @override
  String invoiceWarningPoBilledBeyondReceipt(
    String totalBilled,
    String poNumber,
    String receivedValue,
  ) {
    return 'Invoices on PO $poNumber bill $totalBilled, this one included; goods worth $receivedValue have been received';
  }

  @override
  String invoiceWarningPoAmountVariancePoCurrencyUnknown(
    String variancePct,
    String poNumber,
    String invoiceAmount,
    String poTotal,
  ) {
    return 'Amount variance $variancePct vs PO $poNumber, which records no currency (invoice $invoiceAmount vs PO $poTotal)';
  }

  @override
  String invoiceWarningPoCurrencyMismatch(
    String invoiceCurrency,
    String poNumber,
    String poCurrency,
  ) {
    return 'Invoice is in $invoiceCurrency but PO $poNumber is in $poCurrency — the amounts were not compared';
  }

  @override
  String invoiceWarningPoCurrencyMismatchInvoiceCurrencyUnknown(
    String poNumber,
    String poCurrencies,
  ) {
    return 'The invoice records no valid currency and the POs behind $poNumber are in different currencies ($poCurrencies) — the amounts were not compared';
  }

  @override
  String invoiceWarningPoCancelled(String poNumber) {
    return 'PO $poNumber is cancelled — the invoice was not matched against it';
  }

  @override
  String invoiceWarningPoNotIssued(String poNumber) {
    return 'PO $poNumber is not approved in the accounting system yet — the invoice was not matched against it';
  }

  @override
  String invoiceWarningPoTotalUnverifiable(String poNumber) {
    return 'The total of PO $poNumber could not be confirmed from the accounting system on its last sync — the amounts were not compared';
  }

  @override
  String invoiceWarningPoPartialReceipt(String matchType, String poNumber) {
    return 'Partial 3-way match — $matchType match against PO $poNumber, but only part of the ordered quantity has been received';
  }

  @override
  String invoiceWarningPoOverReceipt(
    String receivedQuantity,
    String orderedQuantity,
    String excessQuantity,
    String poNumber,
  ) {
    return 'Over-receipt: $receivedQuantity received against $orderedQuantity ordered (+$excessQuantity) on PO $poNumber';
  }

  @override
  String invoiceWarningPoOverReceiptUnquantified(String poNumber) {
    return 'More goods received than ordered on PO $poNumber';
  }

  @override
  String invoiceWarningQualityInspectionFailed(String poNumber) {
    return 'Failed quality inspection for PO $poNumber';
  }

  @override
  String invoiceWarningQualityInspectionFailedNotes(
    String poNumber,
    String notes,
  ) {
    return 'Failed quality inspection for PO $poNumber: $notes';
  }

  @override
  String invoiceWarningQualityInspectionMissing(String poNumber) {
    return 'Quality inspection required but missing for PO $poNumber';
  }

  @override
  String invoiceWarningQualityPartialAcceptance(
    String acceptedQuantity,
    String poNumber,
  ) {
    return 'Partial acceptance: $acceptedQuantity of the ordered quantity accepted on PO $poNumber';
  }

  @override
  String invoiceWarningQualityPartialAcceptanceUnquantified(String poNumber) {
    return 'Partial quality acceptance on inspection for PO $poNumber';
  }

  @override
  String invoiceWarningRecurringVarianceOver(
    String amount,
    String deltaPct,
    String templateName,
    String expectedAmount,
  ) {
    return 'Amount $amount is $deltaPct over the recurring template “$templateName” expected amount $expectedAmount';
  }

  @override
  String invoiceWarningRecurringVarianceUnder(
    String amount,
    String deltaPct,
    String templateName,
    String expectedAmount,
  ) {
    return 'Amount $amount is $deltaPct under the recurring template “$templateName” expected amount $expectedAmount';
  }

  @override
  String invoiceWarningContractExpired(
    String invoiceDate,
    String contractNumber,
    String endDate,
  ) {
    return 'Invoice dated $invoiceDate is after contract $contractNumber expired ($endDate)';
  }

  @override
  String invoiceWarningContractNotStarted(
    String invoiceDate,
    String contractNumber,
    String startDate,
  ) {
    return 'Invoice dated $invoiceDate predates contract $contractNumber start ($startDate)';
  }

  @override
  String invoiceWarningContractTerminated(String contractNumber) {
    return 'Spend recorded against terminated contract $contractNumber';
  }

  @override
  String invoiceWarningContractCancelled(String contractNumber) {
    return 'Spend recorded against cancelled contract $contractNumber';
  }

  @override
  String invoiceWarningContractVendorMismatch(String contractNumber) {
    return 'Invoice vendor does not match contract $contractNumber vendor';
  }

  @override
  String invoiceWarningContractSpendLimitExceeded(
    String cumulativeSpend,
    String contractNumber,
    String spendLimit,
  ) {
    return 'Cumulative spend $cumulativeSpend exceeds contract $contractNumber limit $spendLimit';
  }

  @override
  String invoiceWarningContractSpendLimitExceededNotToExceed(
    String cumulativeSpend,
    String contractNumber,
    String spendLimit,
  ) {
    return 'Cumulative spend $cumulativeSpend exceeds contract $contractNumber limit $spendLimit (not-to-exceed)';
  }

  @override
  String invoiceWarningContractCurrencyMismatch(
    String invoiceCurrency,
    String contractNumber,
    String contractCurrency,
  ) {
    return 'Invoice is in $invoiceCurrency but contract $contractNumber is in $contractCurrency — its spend limit was not checked';
  }

  @override
  String invoiceWarningContractCurrencyMismatchInvoiceCurrencyUnknown(
    String contractNumber,
    String contractCurrency,
  ) {
    return 'The invoice records no valid currency, so the spend limit in $contractCurrency of contract $contractNumber was not checked';
  }

  @override
  String invoiceWarningContractGlNotAllowed(
    String glAccount,
    String contractNumber,
  ) {
    return 'GL account $glAccount is outside contract $contractNumber allowed accounts';
  }

  @override
  String invoiceWarningLateFeeOnTimePayment(
    String item,
    String amount,
    String previousInvoiceNumber,
    String paidOn,
    String dueDate,
  ) {
    return '$item ($amount) looks like a late or finance charge, but this vendor\'s previous invoice $previousInvoiceNumber was paid on $paidOn (due $dueDate)';
  }

  @override
  String invoiceWarningChargeNotInContract(
    String item,
    String amount,
    String contractNumber,
  ) {
    return '$item ($amount) matches no line item or allowed charge in contract $contractNumber';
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
    return 'Amounts don\'t add up: subtotal ($subtotal) + tax ($tax) + shipping ($shipping) − discount ($discount) = $expected, but total is $amount.';
  }

  @override
  String invoiceWarningSelfCorrectionDateOrdering(
    String dueDate,
    String invoiceDate,
  ) {
    return 'Due date ($dueDate) is before invoice date ($invoiceDate).';
  }

  @override
  String invoiceWarningItemisedShippingDropped(
    String shipping,
    String lineNumber,
  ) {
    return 'Shipping of $shipping is already line $lineNumber of this invoice, so it was not counted again as header shipping. Check the total against the document.';
  }

  @override
  String invoiceWarningSelfCorrectionLineItemsSum(
    String lineItemsTotal,
    String amount,
  ) {
    return 'Line items total ($lineItemsTotal) doesn\'t match invoice amount ($amount).';
  }

  @override
  String invoiceWarningSelfCorrectionCurrencyConflict(
    String printedCurrency,
    String fieldCurrency,
  ) {
    return 'Amounts are printed in $printedCurrency, but the invoice currency reads $fieldCurrency. The amounts were left blank — enter them from the document.';
  }

  @override
  String invoiceWarningSelfCorrectionCurrencyMixed(String printedCurrencies) {
    return 'Amounts are printed in more than one currency ($printedCurrencies). The amounts were left blank — enter them from the document.';
  }

  @override
  String invoiceWarningSelfCorrectionLineItemMath(
    String lineNumber,
    String quantity,
    String unitPrice,
    String expected,
    String total,
  ) {
    return 'Line $lineNumber: $quantity × $unitPrice = $expected, but total is $total.';
  }

  @override
  String invoiceWarningGlCodesNotInChart(String codes) {
    return 'GL code(s) not in the active chart of accounts, left uncoded: $codes';
  }

  @override
  String invoiceWarningGlCodeStalePrior(String code) {
    return 'Cached vendor GL code “$code” is no longer in the active chart of accounts.';
  }

  @override
  String invoicePoMatchIssuePoNotFound(String poNumber) {
    return 'PO $poNumber not found';
  }

  @override
  String invoicePoMatchIssueCurrencyMismatch(
    String invoiceCurrency,
    String poCurrency,
  ) {
    return 'Currency mismatch: invoice in $invoiceCurrency, PO in $poCurrency — amounts not compared';
  }

  @override
  String invoicePoMatchIssueCurrencyMismatchInvoiceCurrencyUnknown(
    String poCurrencies,
  ) {
    return 'Currency mismatch: invoice records no valid currency, POs in $poCurrencies — amounts not compared';
  }

  @override
  String get invoicePoMatchIssuePoCancelled =>
      'PO is cancelled — amounts not compared';

  @override
  String get invoicePoMatchIssuePoNotIssued =>
      'PO not approved in the accounting system yet — amounts not compared';

  @override
  String get invoicePoMatchIssuePoTotalUnverifiable =>
      'PO total not confirmed by the accounting system on its last sync — amounts not compared';

  @override
  String invoicePoMatchIssueAmountMismatch(
    String invoiceAmount,
    String poTotal,
    String variancePct,
  ) {
    return 'Amount mismatch: invoice $invoiceAmount vs PO $poTotal ($variancePct)';
  }

  @override
  String invoicePoMatchIssueAmountMismatchPoCurrencyUnknown(
    String invoiceAmount,
    String poTotal,
    String variancePct,
  ) {
    return 'Amount mismatch: invoice $invoiceAmount vs PO $poTotal ($variancePct)';
  }

  @override
  String invoicePoMatchIssueAmountMismatchCurrencyUnknown(
    String invoiceAmount,
    String poTotal,
    String variancePct,
  ) {
    return 'Amount mismatch: invoice $invoiceAmount vs PO $poTotal ($variancePct)';
  }

  @override
  String invoicePoMatchIssuePartialReceipt(String receivedPct) {
    return 'Partial receipt: $receivedPct of ordered quantity received';
  }

  @override
  String invoicePoMatchIssueOverReceipt(
    String receivedQuantity,
    String orderedQuantity,
    String excessQuantity,
  ) {
    return 'Over-receipt: $receivedQuantity received against $orderedQuantity ordered (+$excessQuantity)';
  }

  @override
  String get invoicePoMatchIssueInspectionFailed => 'Failed quality inspection';

  @override
  String invoicePoMatchIssueInspectionFailedNotes(String notes) {
    return 'Failed quality inspection: $notes';
  }

  @override
  String invoicePoMatchIssuePartialAcceptance(String acceptedQuantity) {
    return 'Partial acceptance: $acceptedQuantity of ordered quantity accepted';
  }

  @override
  String get invoicePoMatchIssuePartialAcceptanceUnquantified =>
      'Partial acceptance: part of ordered quantity accepted';

  @override
  String get invoicePoMatchIssueInspectionRequiredMissing =>
      'Quality inspection required but missing';

  @override
  String get exceptionDescriptionMissingDataAfterExtraction =>
      'Required fields missing after extraction';

  @override
  String exceptionDescriptionPriceVarianceFindings(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count lines',
      one: '$count line',
    );
    return 'Line-item price variance vs vendor history on $_temp0';
  }

  @override
  String exceptionDescriptionContractNoncompliantFindings(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count contract-compliance findings',
      one: '$count contract-compliance finding',
    );
    return '$_temp0';
  }

  @override
  String exceptionDescriptionBillingDriftFindings(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count billing-drift findings',
      one: '$count billing-drift finding',
    );
    return '$_temp0';
  }

  @override
  String exceptionDescriptionErpPaidUnrecordedBlockingException(String erp) {
    return '$erp reports this bill paid, but FeohLedger couldn\'t record that payment because another exception on this invoice is blocking payment. Clear that exception and FeohLedger records the payment automatically.';
  }

  @override
  String get exceptionDescriptionErpPaidUnrecordedBlockingExceptionUnnamed =>
      'Your accounting system reports this bill paid, but FeohLedger couldn\'t record that payment because another exception on this invoice is blocking payment. Clear that exception and FeohLedger records the payment automatically.';

  @override
  String exceptionDescriptionErpPaidUnrecordedInRun(String erp) {
    return '$erp reports this bill paid, but FeohLedger couldn\'t record that payment because the invoice is also in a FeohLedger payment run, so the supplier could be paid twice. Take it out of the run or cancel the run, then record the accounting system\'s payment from this exception.';
  }

  @override
  String get exceptionDescriptionErpPaidUnrecordedInRunUnnamed =>
      'Your accounting system reports this bill paid, but FeohLedger couldn\'t record that payment because the invoice is also in a FeohLedger payment run, so the supplier could be paid twice. Take it out of the run or cancel the run, then record the accounting system\'s payment from this exception.';

  @override
  String exceptionDescriptionErpPaidUnrecordedPaymentLive(String erp) {
    return '$erp reports this bill paid, but FeohLedger couldn\'t record that payment because FeohLedger has its own payment in progress for this invoice, so the supplier could be paid twice. Void that payment if the accounting system\'s payment is the real one, then record the accounting system\'s payment from this exception.';
  }

  @override
  String get exceptionDescriptionErpPaidUnrecordedPaymentLiveUnnamed =>
      'Your accounting system reports this bill paid, but FeohLedger couldn\'t record that payment because FeohLedger has its own payment in progress for this invoice, so the supplier could be paid twice. Void that payment if the accounting system\'s payment is the real one, then record the accounting system\'s payment from this exception.';

  @override
  String exceptionDescriptionErpPaidUnrecordedCardLive(String erp) {
    return '$erp reports this bill paid, but FeohLedger couldn\'t record that payment because a virtual card is still live for this invoice, so the supplier could be paid twice. Cancel the card, then record the accounting system\'s payment from this exception.';
  }

  @override
  String get exceptionDescriptionErpPaidUnrecordedCardLiveUnnamed =>
      'Your accounting system reports this bill paid, but FeohLedger couldn\'t record that payment because a virtual card is still live for this invoice, so the supplier could be paid twice. Cancel the card, then record the accounting system\'s payment from this exception.';

  @override
  String exceptionDescriptionErpPaidUnrecordedCreditConflict(String erp) {
    return '$erp reports this bill paid, but FeohLedger couldn\'t record that payment because an applied credit memo no longer matches this invoice\'s supplier or currency, so the amount owed can\'t be stated. Correct the credit memo, then record the accounting system\'s payment from this exception.';
  }

  @override
  String get exceptionDescriptionErpPaidUnrecordedCreditConflictUnnamed =>
      'Your accounting system reports this bill paid, but FeohLedger couldn\'t record that payment because an applied credit memo no longer matches this invoice\'s supplier or currency, so the amount owed can\'t be stated. Correct the credit memo, then record the accounting system\'s payment from this exception.';

  @override
  String exceptionDescriptionErpPaidUnrecordedNothingToPay(String erp) {
    return '$erp reports this bill paid, but FeohLedger couldn\'t record that payment because credit memos already cover the whole invoice, so there is no payment to record. Check the bill in the accounting system, then resolve this exception.';
  }

  @override
  String get exceptionDescriptionErpPaidUnrecordedNothingToPayUnnamed =>
      'Your accounting system reports this bill paid, but FeohLedger couldn\'t record that payment because credit memos already cover the whole invoice, so there is no payment to record. Check the bill in the accounting system, then resolve this exception.';

  @override
  String exceptionDescriptionErpPaidUnrecordedNotPayable(String erp) {
    return '$erp reports this bill paid, but FeohLedger couldn\'t record that payment because the invoice is not at a status that can be marked paid. Check the invoice, then record the accounting system\'s payment from this exception or resolve it.';
  }

  @override
  String get exceptionDescriptionErpPaidUnrecordedNotPayableUnnamed =>
      'Your accounting system reports this bill paid, but FeohLedger couldn\'t record that payment because the invoice is not at a status that can be marked paid. Check the invoice, then record the accounting system\'s payment from this exception or resolve it.';

  @override
  String exceptionDescriptionErpPaidUnrecordedAmountMismatch(String erp) {
    return '$erp reports this bill paid, but FeohLedger couldn\'t record that payment because the amount it shows paid is not what this invoice owes in FeohLedger, after credit memos and any early-payment discount. Check the bill and the invoice, correct the one that is wrong, then record the accounting system\'s payment from this exception or resolve it.';
  }

  @override
  String get exceptionDescriptionErpPaidUnrecordedAmountMismatchUnnamed =>
      'Your accounting system reports this bill paid, but FeohLedger couldn\'t record that payment because the amount it shows paid is not what this invoice owes in FeohLedger, after credit memos and any early-payment discount. Check the bill and the invoice, correct the one that is wrong, then record the accounting system\'s payment from this exception or resolve it.';

  @override
  String exceptionDescriptionErpPaidUnrecordedOther(String erp) {
    return '$erp reports this bill paid, but FeohLedger couldn\'t record that payment because FeohLedger refused to record it. Check the invoice, then record the accounting system\'s payment from this exception or resolve it.';
  }

  @override
  String get exceptionDescriptionErpPaidUnrecordedOtherUnnamed =>
      'Your accounting system reports this bill paid, but FeohLedger couldn\'t record that payment because FeohLedger refused to record it. Check the invoice, then record the accounting system\'s payment from this exception or resolve it.';

  @override
  String exceptionDescriptionErpPaidWithdrawn(String erp) {
    return '$erp reported this bill paid, but no longer shows it paid. FeohLedger did not record that payment. Check the bill in the accounting system: if it is still owed, resolve this exception and pay it as usual.';
  }

  @override
  String get exceptionDescriptionErpPaidWithdrawnUnnamed =>
      'Your accounting system reported this bill paid, but no longer shows it paid. FeohLedger did not record that payment. Check the bill in the accounting system: if it is still owed, resolve this exception and pay it as usual.';

  @override
  String exceptionDescriptionErpPaidRetryFailed(String erp) {
    return '$erp reports this bill paid, but FeohLedger couldn\'t record that payment automatically. Check the details, then record the accounting system\'s payment from this exception.';
  }

  @override
  String get exceptionDescriptionErpPaidRetryFailedUnnamed =>
      'Your accounting system reports this bill paid, but FeohLedger couldn\'t record that payment automatically. Check the details, then record the accounting system\'s payment from this exception.';

  @override
  String exceptionDescriptionErpSettledShort(String erp) {
    return '$erp reports this bill paid, but FeohLedger\'s own payment for it settled for less than AP authorized, so the invoice is held at Payment scheduled. Open the payment and either accept the settled amount or void the payment.';
  }

  @override
  String get exceptionDescriptionErpSettledShortUnnamed =>
      'Your accounting system reports this bill paid, but FeohLedger\'s own payment for it settled for less than AP authorized, so the invoice is held at Payment scheduled. Open the payment and either accept the settled amount or void the payment.';

  @override
  String exceptionDescriptionErpVoidedAfterPost(String erp) {
    return '$erp reports this bill voided or cancelled, but FeohLedger had already sent it on for payment, so it was not cancelled here. Check whether a payment is on its way to the supplier, and stop or recover it if the bill is really void.';
  }

  @override
  String get exceptionDescriptionErpVoidedAfterPostUnnamed =>
      'Your accounting system reports this bill voided or cancelled, but FeohLedger had already sent it on for payment, so it was not cancelled here. Check whether a payment is on its way to the supplier, and stop or recover it if the bill is really void.';

  @override
  String exceptionDescriptionErpVoidOutcomeUnknown(String erp) {
    return '$erp may have voided this bill: FeohLedger started a void there but does not know how it ended. Check the bill there before this invoice is paid. If it is void, void the bill again from this invoice to finish here; then resolve this exception.';
  }

  @override
  String get exceptionDescriptionErpVoidOutcomeUnknownUnnamed =>
      'Your accounting system may have voided this bill: FeohLedger started a void there but does not know how it ended. Check the bill there before this invoice is paid. If it is void, void the bill again from this invoice to finish here; then resolve this exception.';

  @override
  String exceptionDescriptionErpVoidOrphanedOutcomeUnknown(String erp) {
    return '$erp may have voided this bill: FeohLedger sent a void there but does not know how it ended, and this invoice moved on here before the void could be recorded. Check the bill there before this invoice is paid, then resolve this exception once you know whether the bill stands or is void.';
  }

  @override
  String get exceptionDescriptionErpVoidOrphanedOutcomeUnknownUnnamed =>
      'Your accounting system may have voided this bill: FeohLedger sent a void there but does not know how it ended, and this invoice moved on here before the void could be recorded. Check the bill there before this invoice is paid, then resolve this exception once you know whether the bill stands or is void.';

  @override
  String get exceptionDescriptionErpCreditSettlement =>
      'The accounting system shows this bill settled, at least in part by a vendor credit applied there. FeohLedger will not pay it until someone confirms what is still owed.';

  @override
  String get exceptionDescriptionErpSettledNoPayment =>
      'The accounting system shows nothing owing on this bill, but no payment against it: a credit was applied or the balance written off there. FeohLedger will not pay it until someone confirms what is still owed.';

  @override
  String get exceptionDescriptionErpPaidWhileScheduled =>
      'The accounting system shows this bill paid by a payment FeohLedger did not make, while a FeohLedger payment is scheduled for it. Stop or void one of them before both reach the supplier.';

  @override
  String get exceptionDescriptionErpPaidWhilePaymentInFlight =>
      'The accounting system shows this bill paid while FeohLedger\'s payment for it has not completed. Confirm whether that entry is FeohLedger\'s payment or a second one before voiding anything.';

  @override
  String get exceptionDescriptionErpPaidTwice =>
      'FeohLedger paid this invoice, and the accounting system shows the bill also paid by a payment FeohLedger did not make — the supplier may have been paid twice. Recover one of the payments.';

  @override
  String get exceptionDescriptionErpPartlyPaidOutside =>
      'The accounting system shows part of this bill paid or credited outside FeohLedger; a FeohLedger payment for the full amount would overpay it. Reconcile what is still owed before paying.';

  @override
  String get exceptionDescriptionErpRecordedPaymentWithdrawn =>
      'The accounting system reported this bill paid, and FeohLedger recorded that payment, but the accounting system no longer shows it paid (the payment was deleted or voided there). Confirm whether it is still owed.';

  @override
  String get exceptionDescriptionErpBillDeletedBlocking =>
      'The bill this invoice was posted as has been deleted or voided in the accounting system; FeohLedger will not pay it until someone confirms it is still owed.';

  @override
  String get exceptionDescriptionErpBillDeleted =>
      'The bill this invoice was posted as has been deleted or voided in the accounting system. Confirm the books still agree.';

  @override
  String get exceptionDescriptionErpBillUnlinkedNoDocument =>
      'FeohLedger cannot check this invoice\'s bill in the accounting system, because the accounting system did not say which bill it created when the invoice was posted, so it will not pay it. Confirm in the accounting system whether it is still owed, then record it as paid outside FeohLedger or re-post it.';

  @override
  String get exceptionDescriptionErpBillUnlinkedNoCompany =>
      'FeohLedger cannot check this invoice\'s bill in the accounting system, because the posting did not record which accounting system company it went to, so it will not pay it. Confirm in the accounting system whether it is still owed, then record it as paid outside FeohLedger or re-post it.';

  @override
  String get exceptionDescriptionErpBillUnlinkedOtherCompany =>
      'FeohLedger cannot check this invoice\'s bill in the accounting system, because it was posted to a different accounting system company than the one now connected, so it will not pay it. Confirm in the accounting system whether it is still owed, then record it as paid outside FeohLedger or re-post it.';

  @override
  String get exceptionDescriptionErpBillRecordDeleted =>
      'FeohLedger cannot check this invoice\'s bill, because the link to it was deleted with a disconnected accounting system company\'s data. Confirm in that company whether the bill was already paid, then resolve this to let FeohLedger pay it.';

  @override
  String get exceptionDescriptionErpDispatchStoppedPaid =>
      'FeohLedger was about to pay this invoice, but the accounting system shows its bill already paid. It was stopped before any money moved. Confirm what is still owed before paying it; if a virtual card was already issued for this invoice, cancel it.';

  @override
  String get exceptionDescriptionErpDispatchStoppedPartiallyPaid =>
      'FeohLedger was about to pay this invoice, but the accounting system shows its bill partly paid. It was stopped before any money moved. Confirm what is still owed before paying it; if a virtual card was already issued for this invoice, cancel it.';

  @override
  String get exceptionDescriptionErpDispatchStoppedDeleted =>
      'FeohLedger was about to pay this invoice, but the accounting system shows its bill deleted or voided. It was stopped before any money moved. Confirm what is still owed before paying it; if a virtual card was already issued for this invoice, cancel it.';

  @override
  String get exceptionDescriptionErpDispatchStoppedUnconfirmed =>
      'FeohLedger was about to pay this invoice, but the accounting system could not confirm its bill is still open and unpaid. It was stopped before any money moved. Confirm what is still owed before paying it; if a virtual card was already issued for this invoice, cancel it.';

  @override
  String get exceptionDescriptionErpReportedPaymentVoided =>
      'A payment the accounting system reported was voided in FeohLedger, but the accounting system may still show the bill paid. FeohLedger will not pay it again until someone confirms the accounting system\'s payment is undone.';

  @override
  String exceptionDescriptionErpPaymentWritebackFailed(String erp) {
    return '$erp did not record this invoice\'s payment, so the bill still shows as unpaid there although the money was paid. Resolve what stopped it, then use “Retry recording in accounting system” on the payment\'s run in Payments.';
  }

  @override
  String get exceptionDescriptionErpPaymentWritebackFailedUnnamed =>
      'Your accounting system did not record this invoice\'s payment, so the bill still shows as unpaid there although the money was paid. Resolve what stopped it, then use “Retry recording in accounting system” on the payment\'s run in Payments.';

  @override
  String exceptionDescriptionErpPaymentWritebackUnconfirmed(
    String erp,
    String marker,
  ) {
    return '$erp may already show this invoice\'s payment: FeohLedger sent it but could not confirm it was recorded. Check the bill for a payment referenced “$marker” before recording one.';
  }

  @override
  String exceptionDescriptionErpPaymentWritebackUnconfirmedUnnamed(
    String marker,
  ) {
    return 'Your accounting system may already show this invoice\'s payment: FeohLedger sent it but could not confirm it was recorded. Check the bill for a payment referenced “$marker” before recording one.';
  }

  @override
  String exceptionDescriptionErpPaymentWritebackBalanceOpen(
    String erp,
    String amount,
  ) {
    return '$erp recorded this invoice\'s payment, but the bill still shows $amount open there (a discount or credit taken in FeohLedger). Close the difference in the accounting system.';
  }

  @override
  String exceptionDescriptionErpPaymentWritebackBalanceOpenUnnamed(
    String amount,
  ) {
    return 'Your accounting system recorded this invoice\'s payment, but the bill still shows $amount open there (a discount or credit taken in FeohLedger). Close the difference in the accounting system.';
  }

  @override
  String exceptionDescriptionErpDiscountCreditPending(
    String erp,
    String amount,
    String credit,
  ) {
    return '$erp recorded this invoice\'s payment, but the bill still shows $amount open there. FeohLedger booked credit $credit for the early-payment discount and will apply it, so don\'t book another.';
  }

  @override
  String exceptionDescriptionErpDiscountCreditPendingUnnamed(
    String amount,
    String credit,
  ) {
    return 'Your accounting system recorded this invoice\'s payment, but the bill still shows $amount open there. FeohLedger booked credit $credit for the early-payment discount and will apply it, so don\'t book another.';
  }

  @override
  String exceptionDescriptionErpDiscountCreditPendingUnidentified(
    String erp,
    String amount,
    String marker,
  ) {
    return '$erp recorded this invoice\'s payment, but the bill still shows $amount open there. FeohLedger may have booked a credit for this discount, so check for “$marker” before booking one.';
  }

  @override
  String exceptionDescriptionErpDiscountCreditPendingUnidentifiedUnnamed(
    String amount,
    String marker,
  ) {
    return 'Your accounting system recorded this invoice\'s payment, but the bill still shows $amount open there. FeohLedger may have booked a credit for this discount, so check for “$marker” before booking one.';
  }

  @override
  String exceptionDescriptionErpPaymentWritebackDeferred(String erp) {
    return '$erp has not been told about payments made here: its credentials are paused until confirmed on Suspended settings. Those bills stay open there, so do not pay them there; FeohLedger records the payments once the credentials are confirmed.';
  }

  @override
  String get exceptionDescriptionErpPaymentWritebackDeferredUnnamed =>
      'Your accounting system has not been told about payments made here: its credentials are paused until confirmed on Suspended settings. Those bills stay open there, so do not pay them there; FeohLedger records the payments once the credentials are confirmed.';

  @override
  String exceptionDescriptionErpPaymentVoidWritebackFailed(String erp) {
    return '$erp still shows this bill paid by a payment that was voided in FeohLedger, because voiding it in the accounting system failed. Void that payment in the accounting system so the books agree.';
  }

  @override
  String get exceptionDescriptionErpPaymentVoidWritebackFailedUnnamed =>
      'Your accounting system still shows this bill paid by a payment that was voided in FeohLedger, because voiding it in the accounting system failed. Void that payment in the accounting system so the books agree.';

  @override
  String exceptionDescriptionErpDiscountCreditStalled(String erp) {
    return '$erp may hold an early-payment discount credit FeohLedger created for this invoice\'s payment that it could not apply or reverse automatically. Find the credit marked “FeohLedger discount” with this payment\'s id there, and apply or delete it so the discount is counted once.';
  }

  @override
  String get exceptionDescriptionErpDiscountCreditStalledUnnamed =>
      'Your accounting system may hold an early-payment discount credit FeohLedger created for this invoice\'s payment that it could not apply or reverse automatically. Find the credit marked “FeohLedger discount” with this payment\'s id there, and apply or delete it so the discount is counted once.';

  @override
  String get exceptionDescriptionErpSyncBackFailed =>
      'This invoice\'s payment settled, but FeohLedger could not finish recording it, so the invoice has not moved to Paid although the money has gone. Nothing retries this automatically: use “Retry recording in accounting system” on the payment\'s run in Payments.';

  @override
  String exceptionDescriptionExtractionFailed(String errorClass) {
    return 'Extraction failed: $errorClass';
  }

  @override
  String exceptionDescriptionPositivePayAlteredAmount(String checkNumber) {
    return 'Positive Pay return: check $checkNumber altered amount';
  }

  @override
  String exceptionDescriptionPositivePayNotOnFile(String checkNumber) {
    return 'Positive Pay return: check $checkNumber not on issued file';
  }

  @override
  String get exceptionDescriptionVendorBankChanged =>
      'Vendor bank details changed; verify before payment.';

  @override
  String get exceptionDescriptionPayeeChangedSincePaid =>
      'Payee changed since this invoice was last paid; verify before paying again.';

  @override
  String get exceptionDescriptionPayeeUnrecordedAfterMerge =>
      'Vendor merged since this invoice was last paid, and that payment recorded no payee; verify before paying again.';

  @override
  String exceptionDescriptionApprovalChainConflict(String levels) {
    return 'Approval chain cannot clear at $levels: at least one named approver there is involved in creating this invoice, so segregation of duties refuses their approval, too few approvers are left to sign, and no escalation can substitute them. Reject it and have it entered again by someone who is not an approver there, and change the level in the workflow definition for future invoices.';
  }

  @override
  String exceptionDescriptionApprovalChainCfoShortfall(String levels) {
    return 'Approval chain cannot clear at $levels: this invoice needs a CFO\'s approval, and too few of the approvers left to sign there are CFOs or have a CFO as their out-of-office delegate. No escalation can bring in enough. An approver named there can make a CFO who is free to approve this invoice their out-of-office delegate. Otherwise reject it, name a CFO at that level in the workflow definition, and have it entered again.';
  }

  @override
  String exceptionDescriptionApprovalChainOpenLevelNoCfo(String levels) {
    return 'Approval chain cannot clear at $levels: this invoice needs a CFO\'s approval, and nobody active in this workspace has the CFO role. Give someone the CFO role; they can then approve it and the invoice moves on.';
  }

  @override
  String exceptionDescriptionApprovalChainOpenLevelTooFewCfos(String levels) {
    return 'Approval chain cannot clear at $levels: each approval this invoice needs there has to come from a different CFO, and too few people in this workspace have the CFO role. Give the CFO role to more people who were not involved in this invoice; once enough of them have approved, the invoice moves on.';
  }

  @override
  String exceptionDescriptionApprovalChainOpenLevelCfosRefused(String levels) {
    return 'Approval chain cannot clear at $levels: this invoice needs a CFO\'s approval, and too few CFOs in this workspace can give it. A CFO involved in this invoice, or who signs another level of its chain, cannot sign there. Give the CFO role to someone else who can; they can then approve it and the invoice moves on.';
  }

  @override
  String exceptionDescriptionComplianceHoldFindings(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count reasons',
      one: '$count reason',
    );
    return 'Payment held for compliance review ($_temp0)';
  }

  @override
  String get exceptionDescriptionComplianceNoScreenableVendor =>
      'No screenable vendor on the invoice';

  @override
  String exceptionDescriptionComplianceProviderUnavailable(String provider) {
    return 'Sanctions screening could not run: no adapter for the configured provider “$provider”';
  }

  @override
  String exceptionDescriptionComplianceReviewRequired(
    String provider,
    String matchedList,
  ) {
    return 'Vendor screening via $provider requires review ($matchedList)';
  }

  @override
  String exceptionDescriptionComplianceReviewRequiredUnlisted(String provider) {
    return 'Vendor screening via $provider requires review (see the screening record)';
  }

  @override
  String exceptionDescriptionComplianceScreeningFailed(String provider) {
    return 'Sanctions screening got no usable answer from $provider';
  }

  @override
  String exceptionDescriptionComplianceUnrecognisedResult(
    String provider,
    String result,
  ) {
    return 'Vendor screening via $provider returned an unrecognised result “$result”; treated as requiring review';
  }

  @override
  String exceptionDescriptionComplianceAdverseMedia(String provider) {
    return 'Vendor screening via $provider found adverse media (negative news); AP review required';
  }

  @override
  String get exceptionDescriptionComplianceAdverseMediaUnnamedProvider =>
      'Vendor screening found adverse media (negative news); AP review required';

  @override
  String exceptionDescriptionComplianceAmlSpend(
    String projected,
    String threshold,
  ) {
    return 'Trailing 12-month spend with this vendor would reach $projected (threshold $threshold); AP review required';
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
      other: '$excluded payments were',
      one: '$excluded payment was',
    );
    return 'Trailing 12-month spend with this vendor would reach at least $projected (threshold $threshold); AP review required. $_temp0 left out for having no figure in the home currency, so the real total is higher';
  }

  @override
  String exceptionDescriptionPaymentAgedOut(
    String paymentId,
    String hours,
    String invoiceStatus,
  ) {
    return 'Payment $paymentId was still in flight after ${hours}h and the reconciler marked it failed; the rail never confirmed, so the money may or may not have moved. The invoice is “$invoiceStatus”. Confirm with the processor and void or re-pay — this invoice is blocked from a new payment run until this is resolved.';
  }

  @override
  String exceptionDescriptionPaymentDispatchInDoubt(
    String paymentId,
    String failureCode,
  ) {
    return 'Payment $paymentId failed during dispatch ($failureCode) after the processor may already have accepted it, so the money may or may not have moved. Confirm with the processor and void or re-pay — this invoice is blocked from a new payment run until this is resolved.';
  }

  @override
  String exceptionDescriptionPaymentDispatchInterruptedFailed(
    String paymentId,
  ) {
    return 'Payment $paymentId failed, but an earlier attempt to send it was interrupted after it may already have reached the processor, so the money may or may not have moved. Confirm with the processor and void or re-pay — this invoice is blocked from a new payment run until this is resolved.';
  }

  @override
  String exceptionDescriptionPaymentDispatchInterruptedCancelled(
    String paymentId,
  ) {
    return 'Payment $paymentId was cancelled, but an earlier attempt to send it was interrupted after it may already have reached the processor, so the money may or may not have moved. Confirm with the processor and void or re-pay — this invoice is blocked from a new payment run until this is resolved.';
  }

  @override
  String exceptionDescriptionPaymentVoidedInFlight(String paymentId) {
    return 'Payment $paymentId was voided while it was still in flight, and the payment processor did not confirm it was stopped, so the money may still move. Confirm with the processor that it will not settle before paying this invoice again — this invoice is blocked from a new payment run until this is resolved.';
  }

  @override
  String exceptionDescriptionPaymentVoidedAfterSettlement(String paymentId) {
    return 'Payment $paymentId was voided after it had settled, and nothing records the money coming back. Confirm with the processor or the vendor that it was returned or refunded before paying this invoice again — this invoice is blocked from a new payment run until this is resolved.';
  }

  @override
  String exceptionDescriptionPaymentCompletedAfterVoid(String paymentId) {
    return 'Payment $paymentId settled at the payment processor after it was voided or cancelled here, so this invoice may have been paid twice. Check the settlement with the processor and the other payments on this invoice, and recover the duplicate — this invoice is blocked from a new payment run until this is resolved.';
  }

  @override
  String exceptionDescriptionPaymentCompletedAfterFailure(String paymentId) {
    return 'Payment $paymentId settled at the payment processor after it was recorded as failed here, so this invoice may have been paid twice. Check the settlement with the processor and the other payments on this invoice, and recover the duplicate — this invoice is blocked from a new payment run until this is resolved.';
  }

  @override
  String exceptionDescriptionCardSettledAfterCancel(String lastFour) {
    return 'The card ending $lastFour was charged after it was cancelled, so this invoice may have been paid twice. Check the charge with the card provider and the other payments on this invoice, and recover the duplicate — this invoice is blocked from a new payment run until this is resolved.';
  }

  @override
  String exceptionDescriptionErpPostedAfterLostClaim(String erpRef) {
    return 'The ERP holds bill $erpRef for this invoice, posted by a push that no longer owned it, so a second bill may exist there. Check the ERP for a duplicate before paying or retrying — this invoice is blocked from a new payment run until this is resolved.';
  }

  @override
  String exceptionDescriptionCardSettlementRefused(String lastFour) {
    return 'A settlement on the card ending $lastFour was refused because it stated no usable amount, so money may have moved on the card without being recorded. Check the charge with the card provider — the card cannot be cancelled and this invoice is blocked from a new payment run until this is resolved.';
  }

  @override
  String exceptionDescriptionCardClearingRefused(String lastFour) {
    return 'A further charge on the card ending $lastFour was not recorded, so the amount paid on this invoice may be more than shown. Check the charge with the card provider and record any difference — this invoice is blocked from a new payment run until this is resolved.';
  }

  @override
  String exceptionDescriptionSettlementCurrencyMismatch(
    String settledAmount,
    String settledCurrency,
    String authorizedAmount,
    String authorizedCurrency,
  ) {
    return 'Settlement currency mismatch: the processor reported $settledAmount $settledCurrency but this payment authorizes $authorizedAmount $authorizedCurrency. Money moved in a currency AP did not authorize — reconcile with the processor before releasing this invoice.';
  }

  @override
  String exceptionDescriptionSettlementAmountOver(
    String settledAmount,
    String settledCurrency,
    String authorizedAmount,
    String authorizedCurrency,
    String variance,
  ) {
    return 'Settlement amount mismatch: the processor reported $settledAmount $settledCurrency, MORE than the authorized $authorizedAmount $authorizedCurrency (variance $variance). Money moved at an amount AP did not authorize — reconcile with the processor before releasing this invoice.';
  }

  @override
  String exceptionDescriptionSettlementAmountUnder(
    String settledAmount,
    String settledCurrency,
    String authorizedAmount,
    String authorizedCurrency,
    String variance,
  ) {
    return 'Settlement amount mismatch: the processor reported $settledAmount $settledCurrency, LESS than the authorized $authorizedAmount $authorizedCurrency (variance $variance). Money moved at an amount AP did not authorize — reconcile with the processor before releasing this invoice.';
  }

  @override
  String get warningsPoMatchStatusMatched => 'Matched';

  @override
  String get warningsPoMatchStatusMismatch => 'Mismatch';

  @override
  String get warningsPoMatchStatusPartial => 'Partial';

  @override
  String get warningsPoMatchStatusNoPo => 'No PO';

  @override
  String warningsPoMatchAnnouncement(String summary) {
    return 'PO match: $summary';
  }

  @override
  String get codedRefusalInvoiceNotInReview =>
      'This invoice is not awaiting review, so it cannot be approved or rejected.';

  @override
  String get codedRefusalInvoiceBulkNotFound =>
      'This invoice wasn\'t found in the selected entity.';

  @override
  String codedRefusalInvoiceStatusImmutable(String status) {
    return 'This invoice is $status, so it can no longer be changed.';
  }

  @override
  String get codedRefusalInvoiceStillExtracting =>
      'This invoice is still being read. Wait for extraction to finish.';

  @override
  String get codedRefusalInvoiceRecallOneAtATime =>
      'An approval is recalled one invoice at a time, with a reason: use Recall approval on the invoice.';

  @override
  String codedRefusalInvoiceBulkRefused(String status) {
    return 'This invoice could not be changed to $status.';
  }

  @override
  String get codedRefusalInvoiceChecksUnsettled =>
      'This invoice\'s checks could not be completed: the data they depend on kept changing, or an outside service took too long. No change to it was saved. Please try again.';

  @override
  String codedRefusalInvoiceRequiredFieldsMissing(String fields) {
    return 'Required fields missing: $fields';
  }

  @override
  String codedRefusalInvoiceTransitionInvalid(String from, String to) {
    return 'This invoice can\'t move from $from to $to.';
  }

  @override
  String codedRefusalInvoiceTransitionRecallOnly(String from, String to) {
    return 'This invoice can move from $from to $to only by recalling its approval, one invoice at a time: use Recall approval on the invoice.';
  }

  @override
  String get codedRefusalInvoiceOnceApprovedNotReread =>
      'This invoice has already been approved, so its document can\'t be read again. Recall its approval and correct it instead.';

  @override
  String get invoicesBulkSkipNoReason => 'No reason given';

  @override
  String get invoicesBulkSkipNoNumber => 'Invoice (no number)';

  @override
  String get reviewVerdictsUnavailable =>
      'Couldn\'t check what you can do here — pull to retry';

  @override
  String get reviewVerdictsChecking => 'Checking what you can do here…';

  @override
  String get payRecordOnlyBanner =>
      'FeohLedger records payments but never sends them: pay from your bank or accounting system, then record each one here (a run\'s bank file is on the web app).';

  @override
  String payRecordPrefilledFromErp(String erp) {
    return 'Filled in from the payment $erp reported. Check the details before you record it.';
  }

  @override
  String payRecordErpAmount(String erp) {
    return 'Amount $erp reports paid';
  }

  @override
  String payRecordSplitTitle(String erp) {
    return 'How $erp says it was paid';
  }

  @override
  String get payRecordRailNotStated => 'Method not stated';

  @override
  String get payRecordSplitMethod => 'Split across the methods above';

  @override
  String get payRecordSplitStands =>
      'This payment was made with more than one method, so it is recorded with this split. One method cannot describe it.';

  @override
  String get payRecordSplitDropped =>
      'These parts do not add up to the amount paid, so the split is not kept. The method you choose is recorded for the whole payment.';

  @override
  String get payRecordSplitUnjudged =>
      'Whether this split is kept is decided when the payment is recorded. If it is not kept, the method you choose is recorded for the whole payment.';

  @override
  String get payRecordAction => 'Record as paid';

  @override
  String payRecordActionLabel(String invoice) {
    return 'Record as paid — invoice $invoice';
  }

  @override
  String get payRecordTitle => 'Record a payment made outside FeohLedger';

  @override
  String get payRecordIntro =>
      'Use this when you have already paid the supplier from your own bank or accounting system. FeohLedger records the payment and marks the invoice paid. It doesn\'t send any money.';

  @override
  String get payRecordAmountOwed => 'Amount owed';

  @override
  String get payRecordAmountHint =>
      'The full amount owed is recorded, net of applied credit memos and any accepted early-payment discount still open on the paid-on date. Partial payments can\'t be recorded.';

  @override
  String get payRecordMethod => 'How you paid';

  @override
  String get payRecordReference => 'Reference';

  @override
  String get payRecordReferenceHint =>
      'The cheque number or your bank\'s confirmation number. Bank reconciliation matches on it.';

  @override
  String get payRecordPaidOn => 'Paid on';

  @override
  String get payRecordSubmit => 'Record as paid';

  @override
  String get payRecordSubmitting => 'Recording…';

  @override
  String payRecordRecorded(String invoice) {
    return 'Invoice $invoice recorded as paid';
  }

  @override
  String get payRecordFailed => 'Could not record the payment';

  @override
  String get payRecordUnavailable =>
      'This invoice can\'t be recorded as paid yet.';

  @override
  String get payMethodBacs => 'BACS';

  @override
  String get payMethodFasterPayments => 'Faster Payments';

  @override
  String get payMethodChaps => 'CHAPS';

  @override
  String get payMethodCardOutside => 'Card (outside FeohLedger)';

  @override
  String get payRunActionRecord => 'Record run as paid…';

  @override
  String get payRunRecordTitle => 'Record run as paid';

  @override
  String get payRunRecordIntro =>
      'Once your bank has taken the payments, record them here. Every payment in the run is marked completed and its invoice paid. Nothing is sent.';

  @override
  String get payRunRecordReference => 'Bank batch reference';

  @override
  String get payRunRecordReferenceHint =>
      'The confirmation number your bank gave the batch. Bank reconciliation matches on it.';

  @override
  String payRunRecordSubmit(String amount) {
    return 'Record as paid · $amount';
  }

  @override
  String payRunRecordRecorded(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count payments recorded as paid',
      one: '$count payment recorded as paid',
    );
    return '$_temp0';
  }

  @override
  String get payRunRecordFailed => 'Could not record the run';

  @override
  String get payRunRecordLoadFailed => 'Failed to load payment run';

  @override
  String get payRunStatusExported => 'Exported';

  @override
  String get codedRefusalPaymentsRecordOnly =>
      'FeohLedger does not send payments for this organization. Pay the supplier from your bank or accounting system, then record the payment as paid outside FeohLedger.';

  @override
  String codedRefusalExternalPaymentForInvoice(String invoice, String reason) {
    return 'Invoice $invoice: $reason';
  }

  @override
  String codedRefusalExternalPaymentNotPayable(String status) {
    return 'Only an approved invoice that has not been paid can be recorded as paid (this one is $status).';
  }

  @override
  String get codedRefusalExternalPaymentSegregation =>
      'Segregation of duties: you created or shaped this invoice, so a different user must record its payment.';

  @override
  String get codedRefusalExternalPaymentCardLive =>
      'A live virtual card is issued against this invoice. Cancel the card before recording a payment made another way.';

  @override
  String get codedRefusalExternalPaymentCreditConflict =>
      'An applied credit memo no longer matches this invoice\'s vendor or currency, so the amount owed can\'t be stated. Correct the invoice first.';

  @override
  String get codedRefusalExternalPaymentNothingToPay =>
      'This invoice is fully covered by applied credit memos, so there is nothing to record as paid.';

  @override
  String codedRefusalExternalPaymentPaymentLive(String status) {
    return 'A payment for this invoice is already in progress or settled ($status). Void it before recording a payment made another way.';
  }

  @override
  String codedRefusalExternalPaymentInRun(String run) {
    return 'This invoice is in payment run $run. Record the whole run as paid outside FeohLedger, or cancel the run first.';
  }

  @override
  String codedRefusalExternalPaymentAmountMismatch(String amount) {
    return 'The amount must equal what the invoice owes ($amount), net of applied credit memos and any accepted early-payment discount. Partial payments can\'t be recorded.';
  }

  @override
  String codedRefusalExternalPaymentAmountChanged(
    String staged,
    String amount,
  ) {
    return 'What this invoice owes has changed since the run was staged ($staged staged, $amount owed now) because of a credit memo or an early-payment discount. Resolve the difference with the supplier, then record the invoice on its own.';
  }

  @override
  String get codedRefusalExternalPaymentErpSplit =>
      'The accounting system reports this invoice paid with more than one payment method. Record it from its exception, which keeps how the payment was split.';

  @override
  String codedRefusalExternalPaymentErpSplitInRun(String run) {
    return 'This invoice is in payment run $run, and the accounting system reports it paid with more than one payment method, which only its exception can record. Cancel the run first, then record the invoice from its exception.';
  }

  @override
  String get codedRefusalExternalPaymentPaidOnFuture =>
      'The paid-on date can\'t be in the future.';

  @override
  String get codedRefusalPaymentRunSegregation =>
      'Segregation of duties: the user who created this payment run cannot also approve or execute it. A different user must.';

  @override
  String get codedRefusalPaymentRunSegregationRecord =>
      'Segregation of duties: the user who created this payment run cannot also record it as paid. A different user must.';

  @override
  String get codedRefusalPaymentRunSegregationExport =>
      'Segregation of duties: the user who created this payment run cannot also export its bank file. A different user must.';

  @override
  String get codedRefusalPaymentRunAwaitingCfo =>
      'This run exceeds the organization\'s CFO-approval threshold and is awaiting sign-off from a user with the CFO role.';

  @override
  String get codedRefusalMfaCodeInvalid =>
      'That code is not valid. Check your authenticator app and try again.';

  @override
  String get codedRefusalMfaEmailCodeInvalid =>
      'That code is not valid or has expired. Request a new code and try again.';

  @override
  String get codedRefusalPaymentRunNotRecordable =>
      'Only a draft run, or one whose bank file was exported, can be recorded as paid.';

  @override
  String get codedRefusalPaymentRunNothingToRecord =>
      'This run has no payments left to record.';

  @override
  String get codedRefusalExternalPaymentBlockingException =>
      'This invoice has an unresolved payment-blocking exception. Resolve it before recording the invoice as paid.';

  @override
  String get grRecordTitle => 'Record goods receipt';

  @override
  String get grRecordIntro =>
      'Record what arrived against a purchase order. Invoices that quote the PO are matched again as soon as you save.';

  @override
  String get grRecordSearchPo => 'Find PO';

  @override
  String get grRecordSearchPlaceholder => 'PO number';

  @override
  String get grRecordPo => 'Purchase order';

  @override
  String get grRecordNoPos => 'No matching purchase orders';

  @override
  String get grRecordLoadPosFailed => 'Failed to load purchase orders';

  @override
  String get grRecordLoadPoFailed => 'Failed to load the purchase order';

  @override
  String grRecordPoCancelled(String number) {
    return 'Purchase order $number is cancelled, so nothing can be received against it.';
  }

  @override
  String get grRecordOrdered => 'Ordered';

  @override
  String get grRecordAlreadyReceived => 'Received so far';

  @override
  String get grRecordOutstanding => 'Outstanding';

  @override
  String get grRecordThisDelivery => 'This delivery';

  @override
  String grRecordQuantityFor(String line) {
    return 'Quantity received for $line';
  }

  @override
  String get grRecordOverReceipt =>
      'More than is outstanding. Matching will flag this as an over-receipt.';

  @override
  String get grRecordLinesHint =>
      'Leave a line blank if it wasn\'t part of this delivery. Enter 0 to record that it was expected but didn\'t arrive.';

  @override
  String get grRecordNoPoLines =>
      'This purchase order has no lines, so describe what arrived.';

  @override
  String get grRecordAddLine => 'Add line';

  @override
  String grRecordRemoveLine(int n) {
    return 'Remove line $n';
  }

  @override
  String grRecordLineDescription(int n) {
    return 'Description, line $n';
  }

  @override
  String grRecordLineQuantity(int n) {
    return 'Quantity received, line $n';
  }

  @override
  String get grRecordReceivedDate => 'Received on';

  @override
  String get grRecordNumber => 'Delivery note number';

  @override
  String get grRecordNumberHint =>
      'Optional. The supplier\'s packing slip or delivery note number.';

  @override
  String grRecordNumberPlaceholder(String po) {
    return 'Blank: GR-$po-n';
  }

  @override
  String get grRecordSaving => 'Recording…';

  @override
  String get grRecordSubmit => 'Record receipt';

  @override
  String grRecordRecorded(String number) {
    return 'Recorded goods receipt $number';
  }

  @override
  String get grRecordFailed => 'Failed to record the goods receipt';

  @override
  String codedRefusalGoodsReceiptPoCancelled(String poNumber) {
    return 'Purchase order $poNumber is cancelled; nothing can be received against it.';
  }

  @override
  String codedRefusalGoodsReceiptNumberTaken(String grNumber) {
    return 'A goods receipt numbered $grNumber already exists.';
  }

  @override
  String get codedRefusalGoodsReceiptLineNotOnPo =>
      'Every received line must be one of this purchase order\'s lines.';

  @override
  String get codedRefusalGoodsReceiptLineDuplicated =>
      'A purchase-order line can appear only once on a receipt.';

  @override
  String get codedRefusalGoodsReceiptLineRequired =>
      'Describe what was received on each line.';

  @override
  String get codedRefusalGoodsReceiptNothingReceived =>
      'A receipt must record at least one unit received.';

  @override
  String get codedRefusalGoodsReceiptIdempotencyReused =>
      'This request was already used for a different purchase order. Reopen the form and try again.';

  @override
  String get grRecordSegregationNote =>
      'Segregation of duties: once you record this receipt, you can\'t approve an invoice billed against this purchase order, and a receipt you record after approving one doesn\'t release it.';

  @override
  String get grRecordReceiveLines => 'Enter a quantity on at least one line';

  @override
  String get listShowingSavedCopy =>
      'Showing a saved copy — couldn\'t reach the server. Tap Retry to try again.';

  @override
  String get listRefreshFailed =>
      'Couldn\'t refresh — showing the last list loaded. Tap Retry to try again.';

  @override
  String exceptionsLoadErrorPrefix(String error) {
    return 'Couldn\'t load exceptions: $error';
  }

  @override
  String contractsLoadErrorPrefix(String error) {
    return 'Couldn\'t load contracts: $error';
  }

  @override
  String get errorNetworkUnreachable =>
      'Couldn\'t reach the server. Check your connection and try again.';

  @override
  String errorRequestFailed(int status) {
    return 'The server couldn\'t complete the request (HTTP $status).';
  }

  @override
  String get errorUnexpected => 'Something went wrong. Please try again.';

  @override
  String payRunCreated(int count, String amount, String cfo) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other:
          'Payment run created with $count payments totalling $amount. CFO approval is required before it can be executed.',
      one:
          'Payment run created with $count payment totalling $amount. CFO approval is required before it can be executed.',
    );
    String _temp1 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Payment run created with $count payments totalling $amount.',
      one: 'Payment run created with $count payment totalling $amount.',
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
      'required': 'Payment run created. CFO approval is required before it can be executed.',
      'other': 'Payment run created.',
    });
    return '$_temp0';
  }

  @override
  String get payRunApproved => 'Run approved by CFO';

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
      other: '$completed completed',
      one: '$completed completed',
    );
    String _temp1 = intl.Intl.pluralLogic(
      inFlight,
      locale: localeName,
      other: '$inFlight in flight',
      one: '$inFlight in flight',
    );
    String _temp2 = intl.Intl.pluralLogic(
      failed,
      locale: localeName,
      other: '$failed failed',
      one: '$failed failed',
    );
    return 'Payment run executed via $provider: $_temp0, $_temp1, $_temp2.';
  }

  @override
  String get payRunExecutedPlain => 'Payment run executed.';

  @override
  String payRunExecutedCards(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count virtual cards issued.',
      one: '$count virtual card issued.',
    );
    return '$_temp0';
  }

  @override
  String payRunCancelled(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Draft run cancelled; $count invoices returned to the queue.',
      one: 'Draft run cancelled; $count invoice returned to the queue.',
    );
    return '$_temp0';
  }

  @override
  String get payRunCancelledPlain => 'Payment run cancelled.';

  @override
  String vendorSyncSummary(int created, int updated, int unchanged) {
    String _temp0 = intl.Intl.pluralLogic(
      created,
      locale: localeName,
      other: '$created new',
      one: '$created new',
    );
    String _temp1 = intl.Intl.pluralLogic(
      updated,
      locale: localeName,
      other: '$updated updated',
      one: '$updated updated',
    );
    String _temp2 = intl.Intl.pluralLogic(
      unchanged,
      locale: localeName,
      other: '$unchanged unchanged',
      one: '$unchanged unchanged',
    );
    return 'Synced $_temp0, $_temp1, $_temp2.';
  }

  @override
  String get vendorSyncComplete => 'ERP sync complete.';

  @override
  String vendorSyncNotLinked(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count not linked (the name matches more than one vendor).',
      one: '$count not linked (the name matches more than one vendor).',
    );
    return '$_temp0';
  }

  @override
  String vendorSyncUnlinked(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count unlinked (linked under another ERP company).',
      one: '$count unlinked (linked under another ERP company).',
    );
    return '$_temp0';
  }

  @override
  String vendorSyncRelinked(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other:
          '$count relinked (linked when this ERP company was connected before).',
      one:
          '$count relinked (linked when this ERP company was connected before).',
    );
    return '$_temp0';
  }

  @override
  String vendorSyncEmailStaged(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count email changes are waiting for a second approver.',
      one: '$count email change is waiting for a second approver.',
    );
    return '$_temp0';
  }

  @override
  String vendorSyncEmailHeld(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other:
          '$count emails not changed (another change is already waiting, or the ERP value is not an email address).',
      one:
          '$count email not changed (another change is already waiting, or the ERP value is not an email address).',
    );
    return '$_temp0';
  }

  @override
  String get authInvalidCredentials => 'Invalid credentials';

  @override
  String get authInvalidCode => 'Invalid or expired code. Please try again.';

  @override
  String get authVerifyCodeFailed =>
      'Could not verify the code. Please try again.';

  @override
  String get authEmailCodeFailed =>
      'Could not send the email code. Please try again.';

  @override
  String exceptionsFilteredEmpty(String status) {
    String _temp0 = intl.Intl.selectLogic(status, {
      'open': 'No open exceptions',
      'escalated': 'No escalated exceptions',
      'resolved': 'No resolved exceptions',
      'dismissed': 'No dismissed exceptions',
      'other': 'No matching exceptions',
    });
    return '$_temp0';
  }

  @override
  String get contractsFilteredEmpty =>
      'No contracts match your search or filter.';

  @override
  String get vendorsFilteredEmpty => 'No vendors match your search or filter.';

  @override
  String get commonShowAll => 'Show all';

  @override
  String get listLoadMore => 'Load more';

  @override
  String listShowingCount(int shown, int total) {
    return 'Showing $shown of $total';
  }

  @override
  String listShowingAll(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Showing all $count',
      one: 'Showing the only item',
    );
    return '$_temp0';
  }

  @override
  String get listLoadMoreFailed => 'Couldn\'t load more.';

  @override
  String invoicesLoadErrorPrefix(String error) {
    return 'Couldn\'t load invoices: $error';
  }

  @override
  String approvalsLoadErrorPrefix(String error) {
    return 'Could not load pending approvals: $error';
  }

  @override
  String get invoicesFilteredEmpty => 'No invoices match these filters';

  @override
  String statusPillAnnounce(String label) {
    return 'Status: $label';
  }

  @override
  String get vendorStatusActive => 'Active';

  @override
  String get vendorStatusUnverified => 'Unverified';

  @override
  String get vendorStatusInactive => 'Inactive';

  @override
  String get vendorStatusRejected => 'Rejected';

  @override
  String get contractStatusDraft => 'Draft';

  @override
  String get contractStatusActive => 'Active';

  @override
  String get contractStatusExpired => 'Expired';

  @override
  String get contractStatusTerminated => 'Terminated';

  @override
  String get contractStatusCancelled => 'Cancelled';

  @override
  String get contractTypePurchase => 'Purchase';

  @override
  String get contractTypeService => 'Service';

  @override
  String get contractTypeSubscription => 'Subscription';

  @override
  String get contractTypeLease => 'Lease';

  @override
  String get contractTypeSla => 'SLA';

  @override
  String get contractTypeMsa => 'MSA';

  @override
  String get contractTypeSow => 'SOW';

  @override
  String get contractTypeOther => 'Other';

  @override
  String get exceptionStatusOpen => 'Open';

  @override
  String get exceptionStatusEscalated => 'Escalated';

  @override
  String get exceptionStatusResolved => 'Resolved';

  @override
  String get exceptionStatusDismissed => 'Dismissed';

  @override
  String get exceptionSeverityError => 'Error';

  @override
  String get exceptionSeverityWarning => 'Warning';

  @override
  String get exceptionSeverityInfo => 'Info';

  @override
  String get vendorSourceErp => 'ERP';

  @override
  String get vendorSourceAi => 'AI';

  @override
  String get vendorSourceManual => 'Manual';

  @override
  String get vendorSourceOther => 'Other source';

  @override
  String get notificationEventInvoiceAssigned => 'Invoice assigned';

  @override
  String get notificationEventInvoiceApproved => 'Invoice approved';

  @override
  String get notificationEventInvoiceRejected => 'Invoice rejected';

  @override
  String get notificationEventInvoicePaid => 'Invoice paid';

  @override
  String get notificationEventContractRenewalDue => 'Contract renewal due';

  @override
  String get notificationEventChatMessage => 'New message';

  @override
  String get notificationEventErpBillFlagged =>
      'Flag on a bill already in the accounting system';

  @override
  String get notificationEventOther => 'Notification';

  @override
  String get notificationUnread => 'Unread';

  @override
  String get relativeTimeJustNow => 'just now';

  @override
  String relativeTimeMinutesAgo(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count minutes ago',
      one: '$count minute ago',
    );
    return '$_temp0';
  }

  @override
  String relativeTimeHoursAgo(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count hours ago',
      one: '$count hour ago',
    );
    return '$_temp0';
  }

  @override
  String relativeTimeDaysAgo(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count days ago',
      one: '$count day ago',
    );
    return '$_temp0';
  }

  @override
  String notificationBellUnread(int count) {
    return 'Notifications, $count unread';
  }

  @override
  String get cashFlowButtonLabel => 'Cash flow forecast';

  @override
  String get listRowSelected => 'Selected';

  @override
  String get listRowNotSelected => 'Not selected';

  @override
  String listRowInvoiceNumber(String number) {
    return 'invoice $number';
  }

  @override
  String listRowDue(String date) {
    return 'due $date';
  }

  @override
  String listRowPastDue(String date) {
    return 'past due $date';
  }

  @override
  String listRowSeverity(String severity) {
    return '$severity severity';
  }

  @override
  String get listRowOverdue => 'Overdue';

  @override
  String listRowContractNumber(String number) {
    return 'contract $number';
  }

  @override
  String listRowEnds(String date) {
    return 'ends $date';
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
      other: '$count invoices',
      one: '$count invoice',
    );
    return '$_temp0';
  }

  @override
  String listRowInvoiceCountShort(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count inv',
      one: '$count inv',
    );
    return '$_temp0';
  }

  @override
  String get legalAcceptTitle => 'Terms and Privacy';

  @override
  String get legalAcceptHeading => 'Please review our updated terms';

  @override
  String get legalAcceptIntro =>
      'To keep using FeohLedger, accept the current Terms of Service and Privacy Policy. Each opens in your browser.';

  @override
  String get legalTermsLink => 'Terms of Service';

  @override
  String get legalPrivacyLink => 'Privacy Policy';

  @override
  String get legalLinkHint => 'opens in your browser';

  @override
  String get legalLinkFailed =>
      'Could not open the page. Visit it in a browser instead.';

  @override
  String get legalAcceptCheckbox =>
      'I have read and accept the Terms of Service and the Privacy Policy.';

  @override
  String get legalAcceptButton => 'Accept';

  @override
  String get legalAcceptSignOut => 'Sign out';

  @override
  String get legalAcceptTickRequired =>
      'Tick the box to accept the Terms of Service and Privacy Policy.';

  @override
  String get legalAcceptAppOutdated =>
      'This version of the app shows older Terms or an older Privacy Policy than the ones now in force, so it cannot record your acceptance. Update the app from your app store, or accept in the web app, then sign in again.';

  @override
  String invoiceDetailAssignedElsewhere(String name) {
    return 'Assigned to $name — you can still act as an approver.';
  }

  @override
  String get invoiceDetailAssignedElsewhereUnnamed =>
      'Assigned to a colleague — you can still act as an approver.';

  @override
  String payQueueRescheduledFrom(String date) {
    return 'rescheduled from $date';
  }

  @override
  String get invoiceDetailVoidErp => 'Void Bill in the accounting system';

  @override
  String get invoiceDetailVoidErpTitle =>
      'Void this bill in the accounting system?';

  @override
  String get invoiceDetailVoidErpBody =>
      'FeohLedger voids the bill in the accounting system and returns the invoice to Approved, so it can be recalled and corrected, sent again, or paid here. A bill the accounting system shows as paid or partly paid is not voided. The void is recorded in the audit trail.';

  @override
  String get invoiceDetailVoidErpReason => 'Why are you voiding it?';

  @override
  String get invoiceDetailVoidErpConfirm => 'Void Bill';

  @override
  String get invoiceDetailErpBillVoided =>
      'Bill voided in the accounting system. The invoice is back to Approved.';

  @override
  String get invoiceDetailErpBillVoidFailed =>
      'Could not void the bill in the accounting system — please try again';

  @override
  String get codedRefusalErpVoidNoBill =>
      'FeohLedger has no bill in the accounting system for this invoice to void.';

  @override
  String get codedRefusalErpVoidClaimed =>
      'FeohLedger is already paying this invoice. Void that payment or card first.';

  @override
  String get codedRefusalErpVoidBillPaid =>
      'The accounting system shows this bill as paid or partly paid, so voiding it would not undo that. Reverse the payment in the accounting system first.';

  @override
  String get codedRefusalErpVoidUnsupported =>
      'The connected accounting system can\'t void a bill from FeohLedger. Void it there.';

  @override
  String get codedRefusalErpVoidRejected =>
      'The accounting system did not void the bill. Check it in the accounting system.';

  @override
  String get codedRefusalErpVoidFailed =>
      'The accounting system could not be reached, or did not say where the bill stands. Nothing was changed; try again.';

  @override
  String get codedRefusalErpVoidUnconfirmed =>
      'The accounting system did not confirm the void. Check the bill in the accounting system before retrying.';

  @override
  String get codedRefusalErpVoidBillSettled =>
      'The accounting system shows nothing owing on this bill but no payment against it (a credit or a write-off). Check it in the accounting system.';

  @override
  String get codedRefusalErpVoidDraftOnly =>
      'The connected accounting system can void a bill from FeohLedger only while it is a draft or awaiting approval there. Reverse this one in the accounting system.';

  @override
  String get codedRefusalErpVoidBillChanged =>
      'This invoice\'s bill in the accounting system has changed since you opened it. Reopen the invoice and check its bill again.';

  @override
  String codedRefusalApprovalChainConflict(String level) {
    return 'Segregation of duties: you were involved in creating this invoice, and you hold a seat on the “$level” approval level, so your approval there is refused and too few approvers are left to clear that level. Reject it and have it entered again by someone who is not an approver there, and change the level in the workflow definition for future invoices.';
  }

  @override
  String get paymentStatusPendingCompliance => 'Compliance Hold';

  @override
  String get paymentFailureVoided => 'Voided';

  @override
  String get paymentFailureComplianceDismissed => 'Compliance hold dismissed';

  @override
  String get paymentFailureComplianceHold => 'Held for compliance review';

  @override
  String get paymentFailureComplianceRefusal =>
      'Refused by compliance screening';

  @override
  String get paymentFailureAmountChanged =>
      'The amount owed changed before it was sent';

  @override
  String get paymentFailureInvoiceChanged =>
      'The invoice changed before it was sent';

  @override
  String get paymentFailureInvoiceBlocked =>
      'An open exception blocks this invoice';

  @override
  String get paymentFailureVendorNotActive => 'The vendor is not active';

  @override
  String get paymentFailureErpBill =>
      'The bill in the accounting system is not open';

  @override
  String get paymentFailurePayInErp =>
      'This bill is paid in the accounting system, not from FeohLedger';

  @override
  String get paymentFailureInternational =>
      'The international payment could not be prepared';

  @override
  String get paymentFailureNotConfigured =>
      'The payment provider is not set up';

  @override
  String get paymentFailurePayeeDetailsMissing =>
      'The vendor’s payment details are missing for this method';

  @override
  String get paymentFailureCard => 'The virtual card could not be issued';

  @override
  String get paymentFailureDuplicateSuppressed =>
      'Stopped as a possible duplicate';

  @override
  String get paymentFailureProcessorNoAnswer =>
      'The processor never confirmed it';

  @override
  String get paymentFailureProcessorError =>
      'The payment processor returned an error';

  @override
  String get paymentFailureInternalError => 'An internal error stopped it';

  @override
  String get paymentFailureOther => 'Failed (no further detail)';

  @override
  String get payRunStatusHeld => 'Held for review';

  @override
  String payRunHeldSuffix(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count held for compliance review',
      one: '$count held for compliance review',
    );
    return ' • $_temp0';
  }

  @override
  String get notificationEventPaymentRunAwaitingCfo =>
      'Payment run waiting for CFO approval';

  @override
  String get notificationEventPaymentRunCfoApproved =>
      'CFO approved your payment run';

  @override
  String get notificationEventErasureExtensionUndelivered =>
      'An extension email did not reach a person';

  @override
  String get notificationEventCashShortfallProjected =>
      'Projected cash shortfall';

  @override
  String get notificationEventAiInvoiceUsage => 'AI-read invoice usage';

  @override
  String get notificationEventErpConnectionExpiring =>
      'Accounting system connection needs reconnecting';

  @override
  String get notificationEventErpCallQuota =>
      'Accounting system API allowance used';

  @override
  String get notificationEventPartnerLinked =>
      'A partner now manages this workspace';

  @override
  String get notificationEventErasureDeferred =>
      'A person\'s erasure is waiting on open records';

  @override
  String get notificationEventApprovalsHandedOver =>
      'Workflow approvals handed to the owner';

  @override
  String get adminUsersRolesRequired => 'Choose at least one role.';

  @override
  String get stepUpTitle => 'Confirm it’s you';

  @override
  String get stepUpCodeLabel => 'Authenticator code';

  @override
  String get stepUpConfirm => 'Confirm';

  @override
  String get stepUpCancelled =>
      'Not saved: the second-factor confirmation was cancelled.';

  @override
  String get stepUpHintAdminRoleGrant =>
      'Granting the admin, AP manager or CFO role hands out authority. Enter a current code from your authenticator app. If your only second factor is a passkey, make this change in the web app.';

  @override
  String get codedRefusalSensitiveStepUpRequired =>
      'Confirm a current authenticator code or a registered passkey to continue.';

  @override
  String get codedRefusalSensitiveStepUpFailed =>
      'That authenticator code or passkey could not be verified. Confirm a current authenticator code or a registered passkey to continue.';

  @override
  String get codedRefusalSensitiveStepUpNoFactor =>
      'This action needs a second factor. Set up an authenticator app or a passkey on your profile first — a password alone cannot authorize it.';

  @override
  String get codedRefusalSensitiveStepUpUnavailable =>
      'This action needs two-factor authentication, which is not enabled on this deployment.';

  @override
  String get codedRefusalErasureReportBeingSent =>
      'A scheduled report that goes to this person is being sent right now, so nothing was erased. Try again in a few minutes.';

  @override
  String codedRefusalOpenRecordsInvoices(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count unpaid invoices they entered, changed or approved',
      one: '$count unpaid invoice they entered, changed or approved',
    );
    return '$_temp0';
  }

  @override
  String codedRefusalOpenRecordsReceiving(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other:
          '$count goods receipts they recorded, on orders still to be billed or paid',
      one:
          '$count goods receipt they recorded, on an order still to be billed or paid',
    );
    return '$_temp0';
  }

  @override
  String codedRefusalOpenRecordsQualityInspections(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other:
          '$count quality inspections they recorded, on goods still to be billed or paid',
      one:
          '$count quality inspection they recorded, on goods still to be billed or paid',
    );
    return '$_temp0';
  }

  @override
  String codedRefusalOpenRecordsExceptions(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count open payment holds their actions raised',
      one: '$count open payment hold their action raised',
    );
    return '$_temp0';
  }

  @override
  String codedRefusalOpenRecordsApprovals(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count invoices waiting on them',
      one: '$count invoice waiting on them',
    );
    return '$_temp0';
  }

  @override
  String codedRefusalOpenRecordsApprovalSteps(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count invoices with an approval step of theirs',
      one: '$count invoice with an approval step of theirs',
    );
    return '$_temp0';
  }

  @override
  String codedRefusalOpenRecordsWorkflowApprover(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other:
          '$count approval workflows that name them, themselves or in an experiment',
      one:
          '$count approval workflow that names them, itself or in an experiment',
    );
    return '$_temp0';
  }

  @override
  String codedRefusalOpenRecordsPaymentRuns(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count unfinished payment runs they created',
      one: '$count unfinished payment run they created',
    );
    return '$_temp0';
  }

  @override
  String codedRefusalOpenRecordsExpenses(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other:
          '$count expense reports they own or keyed a line of, awaiting a decision',
      one:
          '$count expense report they own or keyed a line of, awaiting a decision',
    );
    return '$_temp0';
  }

  @override
  String codedRefusalOpenRecordsExpensePreapprovals(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other:
          '$count expense pre-approval requests of theirs awaiting a decision',
      one: '$count expense pre-approval request of theirs awaiting a decision',
    );
    return '$_temp0';
  }

  @override
  String codedRefusalOpenRecordsRequisitions(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other:
          '$count purchase requisitions they requested or edited, not yet approved',
      one:
          '$count purchase requisition they requested or edited, not yet approved',
    );
    return '$_temp0';
  }

  @override
  String codedRefusalOpenRecordsVendorChanges(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other:
          '$count vendor bank or tax changes they staged, waiting for a second person',
      one:
          '$count vendor bank or tax change they staged, waiting for a second person',
    );
    return '$_temp0';
  }

  @override
  String codedRefusalOpenRecordsVendorReviews(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count sanctions reviews waiting for a second person',
      one: '$count sanctions review waiting for a second person',
    );
    return '$_temp0';
  }

  @override
  String codedRefusalOpenRecordsPortalLogins(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count working supplier-portal logins they set up',
      one: '$count working supplier-portal login they set up',
    );
    return '$_temp0';
  }

  @override
  String codedRefusalOpenRecordsRecurringTemplates(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other:
          '$count recurring invoice templates they set up or edited that have not been ended',
      one:
          '$count recurring invoice template they set up or edited that has not been ended',
    );
    return '$_temp0';
  }

  @override
  String codedRefusalOpenRecordsIntakeRequests(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other:
          '$count intake requests they raised or edited that can still become a requisition',
      one:
          '$count intake request they raised or edited that can still become a requisition',
    );
    return '$_temp0';
  }

  @override
  String codedRefusalErasureOpenRecords(String parts) {
    return 'This person can\'t be erased yet. Open records still name them: $parts. Deactivate them now, which ends their access, and erase them once those records are settled.';
  }

  @override
  String get codedRefusalErasureOpenRecordsNoList =>
      'This person can\'t be erased yet: open records still name them. Deactivate them now, which ends their access, and erase them once those records are settled.';

  @override
  String codedRefusalUserDeleteOpenRecords(String parts) {
    return 'This person can\'t be deleted yet. Open records still name them: $parts. Deactivate them instead, which ends their access and keeps their history, and delete them once those records are settled.';
  }

  @override
  String get codedRefusalUserDeleteOpenRecordsNoList =>
      'This person can\'t be deleted yet: open records still name them. Deactivate them instead, which ends their access and keeps their history, and delete them once those records are settled.';

  @override
  String get codedRefusalMembershipLeaveOpenRecords =>
      'You can\'t leave this workspace yet: open records here still name you (unpaid invoices, approvals, payment runs or reviews waiting for a second person), and you can\'t set aside a hold on your own records. Ask an admin: they can deactivate you now, which ends your access, or remove you from the workspace with a recorded reason. Otherwise leave once those records are settled.';

  @override
  String get updateAvailableTitle => 'A new version is available';

  @override
  String updateAvailableMessage(String version) {
    return 'Version $version of FeohLedger is ready to download.';
  }

  @override
  String get updateAvailableLater => 'Later';

  @override
  String get updateAvailableDownload => 'Download';

  @override
  String updateAvailableDownloadLabel(String version) {
    return 'Download version $version';
  }

  @override
  String get navHome => 'Home';

  @override
  String get navMore => 'More';

  @override
  String get approvalsSegmentToApprove => 'To approve';

  @override
  String get approvalsSegmentExceptions => 'Exceptions';

  @override
  String get payTabHistory => 'History';

  @override
  String get moreSectionLookUp => 'Look up';

  @override
  String get moreSectionReceiving => 'Receiving';

  @override
  String get moreSectionSetUp => 'Set up this workspace';

  @override
  String get moreSectionYou => 'You';

  @override
  String get moreInspections => 'Inspections';

  @override
  String get moreRecordGoodsReceipt => 'Record a goods receipt';

  @override
  String get moreUsers => 'Users';

  @override
  String get moreWorkspaceSettings => 'Workspace settings';

  @override
  String get moreApprovalWorkflows => 'Approval workflows';

  @override
  String get moreAdaptiveRules => 'Adaptive rules';

  @override
  String approvalsBadgeToApprove(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count invoices to approve',
      one: '1 invoice to approve',
      zero: 'no invoices to approve',
    );
    return '$_temp0';
  }

  @override
  String approvalsBadgeExceptions(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count open exceptions',
      one: '1 open exception',
      zero: 'no open exceptions',
    );
    return '$_temp0';
  }

  @override
  String approvalsBadgePair(String first, String second) {
    return '$first, $second';
  }

  @override
  String get homeSectionNeedsYou => 'Needs you';

  @override
  String homeOverdueInvoices(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count invoices overdue',
      one: '1 invoice overdue',
    );
    return '$_temp0';
  }

  @override
  String get homeToApproveDetail => 'Waiting for your decision';

  @override
  String get homeExceptionsDetail => 'Waiting to be resolved';

  @override
  String get homeOverdueDetail => 'Past due and not yet paid';

  @override
  String homeToApproveTotal(String amount) {
    return '$amount in total';
  }

  @override
  String homeToApproveTotalTwo(String first, String second) {
    return '$first + $second in total';
  }

  @override
  String homeToApproveTotalMore(int count, String first, String second) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$first + $second + $count more currencies in total',
      one: '$first + $second + 1 more currency in total',
    );
    return '$_temp0';
  }

  @override
  String homeExceptionsAllBlocking(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Each one is holding a payment',
      one: 'It is holding a payment',
    );
    return '$_temp0';
  }

  @override
  String homeExceptionsSomeBlocking(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count are holding a payment',
      one: '1 is holding a payment',
    );
    return '$_temp0';
  }

  @override
  String homeOverdueOldestDays(int days) {
    String _temp0 = intl.Intl.pluralLogic(
      days,
      locale: localeName,
      other: 'The oldest is $days days late',
      one: 'The oldest is 1 day late',
    );
    return '$_temp0';
  }

  @override
  String homeOverdueOnlyDays(int days) {
    String _temp0 = intl.Intl.pluralLogic(
      days,
      locale: localeName,
      other: 'It is $days days late',
      one: 'It is 1 day late',
    );
    return '$_temp0';
  }

  @override
  String get homeNothingNeedsYou => 'Nothing needs you right now.';

  @override
  String get homeNeedsYouUnchecked =>
      'Some of your work couldn\'t be checked. Pull down to refresh.';

  @override
  String get homeSectionComingDue => 'Coming due';

  @override
  String get homeDueSoon => 'Due in the next 7 days';

  @override
  String get homeSectionAging => 'What you owe, by age';

  @override
  String get homeAgingNotDue => 'Not yet due';

  @override
  String get homeAgingDays1to30 => '1 to 30 days late';

  @override
  String get homeAgingDays31to60 => '31 to 60 days late';

  @override
  String get homeAgingDays61to90 => '61 to 90 days late';

  @override
  String get homeAgingOver90 => 'Over 90 days late';

  @override
  String homeAgingBarLabel(String bands) {
    return 'What you owe, by age: $bands';
  }

  @override
  String get homeAgingNothingOwed => 'Nothing owed right now.';

  @override
  String get homeAllInvoices => 'All invoices';

  @override
  String get homeTotalBilled => 'Total billed';

  @override
  String get homeTotalBilledDetail =>
      'Leaves out rejected invoices, ones that couldn\'t be read and suspected duplicates';

  @override
  String get homeAllInvoicesDetail => 'Every status, rejected included';

  @override
  String homeAwaitingOthers(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count invoices waiting for another approver',
      one: '1 invoice waiting for another approver',
    );
    return '$_temp0';
  }

  @override
  String get homeAwaitingOthersDetail => 'In review, but not yours to decide';

  @override
  String homeAwaitingReview(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count invoices waiting for review',
      one: '1 invoice waiting for review',
    );
    return '$_temp0';
  }

  @override
  String get homeAwaitingReviewDetail => 'Ready for an approver';

  @override
  String homeFailedInvoices(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count invoices need fixing',
      one: '1 invoice needs fixing',
    );
    return '$_temp0';
  }

  @override
  String get homeFailedDetail => 'Couldn\'t be read or sent';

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
    return '$name, switch workspace';
  }

  @override
  String get workspaceSheetTitle => 'Your workspaces';

  @override
  String get workspaceCurrentLabel => 'Current workspace';

  @override
  String get workspaceOwnerBadge => 'Owner';

  @override
  String get workspaceLoadFailed => 'Couldn’t load your workspaces.';

  @override
  String get workspaceEmpty => 'No workspaces to show.';

  @override
  String get workspaceNoSignIn =>
      'Can’t be opened from here: this workspace has no sign-in address.';

  @override
  String workspaceSwitchRowLabel(String name) {
    return 'Switch to $name';
  }

  @override
  String workspaceSwitchConfirmTitle(String name) {
    return 'Switch to $name?';
  }

  @override
  String workspaceSwitchConfirmBody(String current) {
    return 'You’ll be signed out of $current on this phone, then asked to sign in to the other workspace.';
  }

  @override
  String get workspaceSwitchConfirmAction => 'Sign out and switch';

  @override
  String get workspaceLookupNote =>
      'Missing a workspace, or not sure of its name? We can send the full list to your email address.';

  @override
  String get workspaceLookupLink => 'Email me my workspaces';

  @override
  String get workspaceLookupHint => 'opens the website';

  @override
  String get workspaceLookupFailed => 'Couldn’t open the website.';

  @override
  String loginWrongWorkspace(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'This sign-in belongs to these workspaces:',
      one: 'This sign-in belongs to this workspace:',
    );
    return '$_temp0';
  }

  @override
  String get loginWrongWorkspaceHow =>
      'Type the first part of its sign-in address in the Workspace field above, then sign in again.';

  @override
  String loginUseWorkspace(String name) {
    return 'Use $name';
  }

  @override
  String get sessionMembershipEnded =>
      'You’re no longer a member of this workspace.';

  @override
  String get sessionAccountProofRequired =>
      'This needs a sign-in with your own password. A session from your company’s single sign-on can’t do it.';

  @override
  String loginWorkspaceFilled(String slug) {
    return 'Workspace set to $slug';
  }

  @override
  String get paymentsFilterNeedsUsdFigure => 'No USD figure';

  @override
  String get paymentsNeedsUsdFigureEmpty =>
      'No payments need a US-dollar figure';

  @override
  String get paymentsUsdFigureRecord => 'Record USD figure';

  @override
  String get paymentsUsdFigureCorrect => 'Correct USD figure';

  @override
  String get paymentsUsdFigureUnavailable =>
      'This figure can’t be changed right now.';

  @override
  String get usdFigureTitle => 'US-dollar figure for the 1099';

  @override
  String get usdFigureIntro =>
      'This payment was not made in US dollars. Enter what it came to in dollars and the rate you used. Nothing is converted for you.';

  @override
  String usdFigurePaid(String amount) {
    return 'Paid: $amount';
  }

  @override
  String get usdFigureAmount => 'Amount in US dollars';

  @override
  String get usdFigureSource => 'Rate source';

  @override
  String get usdFigureSourceHint =>
      'Where the rate came from, such as your bank or a published yearly average.';

  @override
  String get usdFigureAsOf => 'Rate date';

  @override
  String get usdFigureAsOfNotChosen => 'Choose a date';

  @override
  String get usdFigureAmountInvalid =>
      'Enter dollars and cents, more than zero.';

  @override
  String get usdFigureSourceRequired => 'Say where the rate came from.';

  @override
  String get usdFigureDateInvalid => 'Enter the rate’s date, today or earlier.';

  @override
  String get usdFigureSubmit => 'Record figure';

  @override
  String get usdFigureSaveCorrection => 'Save correction';

  @override
  String usdFigureConfirm(String amount) {
    return 'Save $amount anyway';
  }

  @override
  String get usdFigureFailed => 'Could not record the US-dollar figure';

  @override
  String get usdFigureDone => 'US-dollar figure recorded';

  @override
  String get codedRefusalUsdFigureNotCompleted =>
      'A US-dollar figure can be recorded only once the payment has completed.';

  @override
  String get codedRefusalUsdFigureEstablished =>
      'This payment already has a US-dollar figure. Nothing needs recording.';

  @override
  String get codedRefusalUsdFigureEstablishedSourceAmount =>
      'This payment already has its US-dollar figure: the amount debited when it was sent. Nothing needs recording.';

  @override
  String get codedRefusalUsdFigureEstablishedInvoiceCurrency =>
      'This payment was made in US dollars, so its own amount is the figure. Nothing needs recording.';

  @override
  String get codedRefusalUsdFigureAsOfFuture =>
      'The rate\'s date can\'t be in the future. Enter the date the rate is for.';

  @override
  String codedRefusalUsdFigureAsOfOutOfRange(String earliest, String latest) {
    return 'Enter a rate date from $earliest to $latest for this payment.';
  }

  @override
  String codedRefusalUsdFigureYearFiled(String year) {
    return '1099s for $year have been filed, so this payment\'s US-dollar figure can no longer be changed. A correction now needs a corrected 1099, which can\'t be filed here.';
  }

  @override
  String codedRefusalUsdFigureFilingInProgress(String year) {
    return '1099s for $year are being filed right now. Try again once the filing has finished.';
  }

  @override
  String codedRefusalUsdFigureImplausible(
    String rate,
    String date,
    String expected,
  ) {
    return 'At a rate of $rate on $date, this payment comes to about $expected, which is far from the figure you entered. Check the amount, or save it anyway if it is right.';
  }

  @override
  String get codedRefusalUsdFigureImplausibleNoFigures =>
      'This figure is far from what the exchange rate for that date gives. Check the amount, or save it anyway if it is right.';

  @override
  String get accountEmailHeading => 'Email address';

  @override
  String get accountEmailHint =>
      'You sign in with this address in every workspace. To change it, confirm from the new address first.';

  @override
  String get accountEmailChange => 'Change address';

  @override
  String get accountEmailAgain => 'Use a different address';

  @override
  String get accountEmailCancel => 'Cancel the change';

  @override
  String get accountEmailCancelled => 'The change was cancelled';

  @override
  String get accountEmailCancelFailed =>
      'The change couldn’t be cancelled. Try again.';

  @override
  String accountEmailPending(String email, String expires) {
    return 'We sent an email to $email. Your address changes when you confirm from there, before $expires.';
  }

  @override
  String get accountEmailLoadFailed =>
      'Your address settings couldn’t be loaded.';

  @override
  String get accountEmailNeedsProof =>
      'To change your address, sign in with your own password, and your second factor if you have one.';

  @override
  String get accountEmailManaged =>
      'Your address can’t be changed here. A workspace you belong to, or belonged to, finds you by it through single sign-on or its directory. Ask its administrator.';

  @override
  String get accountEmailOwnershipOpen =>
      'Your address can’t be changed while an ownership claim, dispute or invitation that involves you is open.';

  @override
  String get accountEmailDialogTitle => 'Change your email address';

  @override
  String get accountEmailDialogBody =>
      'We’ll email a link to the new address and tell your present one. Nothing changes until you open the link and confirm.';

  @override
  String get accountEmailNewLabel => 'New email address';

  @override
  String get accountEmailSend => 'Send link';

  @override
  String get accountEmailSending => 'Sending…';

  @override
  String get accountEmailAddressInvalid => 'Enter a valid email address.';

  @override
  String get accountEmailSameAddress =>
      'That is already your account’s address.';

  @override
  String get accountEmailUnavailable =>
      'Your address couldn’t be changed just now, so nothing changed. Try again.';

  @override
  String get accountStepUpPassword =>
      'To confirm it’s you, enter your password.';

  @override
  String get accountStepUpBoth =>
      'To confirm it’s you, enter your password and a current code from your authenticator app. If your only second factor is a passkey, do this in the web app.';

  @override
  String get accountStepUpCode =>
      'To confirm it’s you, enter a current code from your authenticator app. If your only second factor is a passkey, do this in the web app.';

  @override
  String get accountStepUpFailed =>
      'That password or code wasn’t accepted. Check it and try again.';

  @override
  String get accountStepUpRateLimited =>
      'Too many attempts. Wait a while and try again.';

  @override
  String accountStepUpRateLimitedMinutes(int minutes) {
    String _temp0 = intl.Intl.pluralLogic(
      minutes,
      locale: localeName,
      other: '$minutes minutes',
      one: '$minutes minute',
    );
    return 'Too many attempts. Wait $_temp0 and try again.';
  }

  @override
  String get notificationOnWeb => 'Open this in the web app';

  @override
  String get notificationNoAccess => 'Your role can’t open this';

  @override
  String get notificationMarkRead => 'Mark read';

  @override
  String notificationMarkReadNamed(String title) {
    return 'Mark read: $title';
  }

  @override
  String get notificationMarkReadFailed => 'Could not mark as read';

  @override
  String get notificationMarkedRead => 'Marked as read';
}
