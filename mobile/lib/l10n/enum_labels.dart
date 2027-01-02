/// The localized name of every model enum a shared widget renders — one
/// exhaustive switch per enum, so a new enum value fails to compile here
/// instead of rendering English.
///
/// The models carry no English names of their own: every screen and widget
/// reads these (`test/l10n/enum_labels_test.dart`,
/// `test/widgets/shared_widget_l10n_test.dart`).
library;

import 'package:feohledger_mobile/l10n/gen/app_localizations.dart';
import 'package:feohledger_mobile/models/contract.dart';
import 'package:feohledger_mobile/models/exception.dart';
import 'package:feohledger_mobile/models/payment.dart';
import 'package:feohledger_mobile/models/vendor.dart';

export 'package:feohledger_mobile/l10n/invoice_status_labels.dart'
    show invoiceStatusLabel;

String vendorStatusLabel(AppLocalizations l, VendorStatus status) =>
    switch (status) {
      VendorStatus.active => l.vendorStatusActive,
      VendorStatus.unverified => l.vendorStatusUnverified,
      VendorStatus.inactive => l.vendorStatusInactive,
      VendorStatus.rejected => l.vendorStatusRejected,
    };

/// Where a vendor record came from. The wire value is free-form, so a source
/// this build does not know is named as such rather than echoed raw.
String vendorSourceLabel(AppLocalizations l, String source) =>
    switch (source) {
      'erp_sync' => l.vendorSourceErp,
      'ai_extracted' => l.vendorSourceAi,
      'manual' => l.vendorSourceManual,
      _ => l.vendorSourceOther,
    };

String contractStatusLabel(AppLocalizations l, ContractStatus status) =>
    switch (status) {
      ContractStatus.draft => l.contractStatusDraft,
      ContractStatus.active => l.contractStatusActive,
      ContractStatus.expired => l.contractStatusExpired,
      ContractStatus.terminated => l.contractStatusTerminated,
      ContractStatus.cancelled => l.contractStatusCancelled,
    };

String contractTypeLabel(AppLocalizations l, ContractType type) =>
    switch (type) {
      ContractType.purchase => l.contractTypePurchase,
      ContractType.service => l.contractTypeService,
      ContractType.subscription => l.contractTypeSubscription,
      ContractType.lease => l.contractTypeLease,
      ContractType.sla => l.contractTypeSla,
      ContractType.msa => l.contractTypeMsa,
      ContractType.sow => l.contractTypeSow,
      ContractType.other => l.contractTypeOther,
    };

String exceptionStatusLabel(AppLocalizations l, ApExceptionStatus status) =>
    switch (status) {
      ApExceptionStatus.open => l.exceptionStatusOpen,
      ApExceptionStatus.escalated => l.exceptionStatusEscalated,
      ApExceptionStatus.resolved => l.exceptionStatusResolved,
      ApExceptionStatus.dismissed => l.exceptionStatusDismissed,
    };

String exceptionSeverityLabel(
  AppLocalizations l,
  ApExceptionSeverity severity,
) =>
    switch (severity) {
      ApExceptionSeverity.error => l.exceptionSeverityError,
      ApExceptionSeverity.warning => l.exceptionSeverityWarning,
      ApExceptionSeverity.info => l.exceptionSeverityInfo,
    };

String paymentMethodLabel(AppLocalizations l, PaymentMethod method) =>
    switch (method) {
      PaymentMethod.ach => l.payMethodAch,
      PaymentMethod.wire => l.payMethodWire,
      PaymentMethod.check => l.payMethodCheck,
      PaymentMethod.virtualCard => l.payMethodVirtualCard,
    };

String paymentStatusLabel(AppLocalizations l, PaymentStatus status) =>
    switch (status) {
      PaymentStatus.pending => l.paymentStatusPending,
      PaymentStatus.pendingCompliance => l.paymentStatusPendingCompliance,
      PaymentStatus.submitted => l.paymentStatusSubmitted,
      PaymentStatus.processing => l.paymentStatusProcessing,
      PaymentStatus.completed => l.paymentStatusCompleted,
      PaymentStatus.failed => l.paymentStatusFailed,
      PaymentStatus.cancelled => l.paymentStatusCancelled,
      PaymentStatus.voided => l.paymentStatusVoided,
    };

/// Every `failure_code` the backend classifies a payment's free-text reason
/// into (`services/payment_failure_codes.PAYMENT_FAILURE_CODES`), pinned
/// against that tuple in `test/l10n/enum_labels_test.dart`.
const paymentFailureCodes = <String>[
  'voided',
  'compliance_dismissed',
  'compliance_hold',
  'compliance_refusal',
  'amount_changed',
  'invoice_changed',
  'invoice_blocked',
  'vendor_not_active',
  'erp_bill',
  'pay_in_erp',
  'international',
  'not_configured',
  'payee_details_missing',
  'card',
  'duplicate_suppressed',
  'processor_no_answer',
  'processor_error',
  'internal_error',
  'other',
];

/// Why a payment failed or is held, from its coded `failure_code`, or `null`
/// when it has none. A code this build does not know reads as `other` — still
/// a stated failure, never a raw identifier (the web `paymentFailureLabelKey`).
String? paymentFailureLabel(AppLocalizations l, String? code) {
  if (code == null || code.isEmpty) return null;
  return switch (code) {
    'voided' => l.paymentFailureVoided,
    'compliance_dismissed' => l.paymentFailureComplianceDismissed,
    'compliance_hold' => l.paymentFailureComplianceHold,
    'compliance_refusal' => l.paymentFailureComplianceRefusal,
    'amount_changed' => l.paymentFailureAmountChanged,
    'invoice_changed' => l.paymentFailureInvoiceChanged,
    'invoice_blocked' => l.paymentFailureInvoiceBlocked,
    'vendor_not_active' => l.paymentFailureVendorNotActive,
    'erp_bill' => l.paymentFailureErpBill,
    'pay_in_erp' => l.paymentFailurePayInErp,
    'international' => l.paymentFailureInternational,
    'not_configured' => l.paymentFailureNotConfigured,
    'payee_details_missing' => l.paymentFailurePayeeDetailsMissing,
    'card' => l.paymentFailureCard,
    'duplicate_suppressed' => l.paymentFailureDuplicateSuppressed,
    'processor_no_answer' => l.paymentFailureProcessorNoAnswer,
    'processor_error' => l.paymentFailureProcessorError,
    'internal_error' => l.paymentFailureInternalError,
    _ => l.paymentFailureOther,
  };
}

/// The originating event of a notification. An event type this build does
/// not know gets a generic name: the wire value is a code, not copy.
String notificationEventLabel(AppLocalizations l, String eventType) =>
    switch (eventType) {
      'invoice_assigned' => l.notificationEventInvoiceAssigned,
      'invoice_approved' => l.notificationEventInvoiceApproved,
      'invoice_rejected' => l.notificationEventInvoiceRejected,
      'invoice_paid' => l.notificationEventInvoicePaid,
      'contract_renewal_due' => l.notificationEventContractRenewalDue,
      'chat_message' => l.notificationEventChatMessage,
      'erp_bill_flagged' => l.notificationEventErpBillFlagged,
      // The CFO run notices (backend decisions §674).
      'payment_run_awaiting_cfo' => l.notificationEventPaymentRunAwaitingCfo,
      'payment_run_cfo_approved' => l.notificationEventPaymentRunCfoApproved,
      // The admins' notice of a bounced extension email (backend decisions §887).
      'erasure_extension_undelivered' =>
        l.notificationEventErasureExtensionUndelivered,
      // Admin notices about the workspace's plan, cash and ERP connection.
      'cash_shortfall_projected' => l.notificationEventCashShortfallProjected,
      'ai_invoice_usage' => l.notificationEventAiInvoiceUsage,
      'erp_connection_expiring' => l.notificationEventErpConnectionExpiring,
      'erp_call_quota' => l.notificationEventErpCallQuota,
      // A partner linked the workspace (backend decisions §679), an erasure
      // deferred by open records (§866), approvals handed to the owner (§868).
      'partner_linked' => l.notificationEventPartnerLinked,
      'erasure_deferred' => l.notificationEventErasureDeferred,
      'approvals_handed_over' => l.notificationEventApprovalsHandedOver,
      _ => l.notificationEventOther,
    };
