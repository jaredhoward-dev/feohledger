/// Stating the backend's coded approval / exception-queue refusals in the
/// reader's language — the mobile half of
/// `backend/app/api/refusals.py::coded_refusal`, and the mirror of the web
/// `frontend/src/lib/api/codedRefusals.ts`.
///
/// A refusal a user is expected to act on arrives as
/// `detail = {code, message, params}`: a stable `code`, the typed `params` its
/// sentence needs (money as exact decimal strings beside their currency), and
/// the English `message` as the fallback. On mobile these reach the reader
/// where an approver acts: the approve / reject / recall verdicts and
/// refusals on an invoice (the detail screen and the approvals swipe), a
/// skipped row of a bulk status change (the invoices list), and resolving /
/// dismissing an exception (the detail screen and the queue swipe, including
/// a flag whose ERP bill void is still running), voiding an invoice's own
/// bill in the ERP (the detail screen, backend decisions §595), and
/// recording a payment made outside FeohLedger (the Pay tab's queue row and
/// run, backend decisions §251), approving or executing a run (the Pay tab's
/// run actions), a wrong code at the sign-in MFA step, recording a goods
/// receipt (the procurement receipt form), saving the invoice edit sheet
/// on an invoice with a payment row (backend decisions §863), and creating a user or granting a
/// role (the admin user editor: no role chosen, and the second-factor gate,
/// backend decisions §677, §678). Recording a payment's US-dollar figure for
/// the 1099 (the History row and its form, backend decisions §901, §908). The erase, delete and leave refusals open
/// records cause (backend decisions §754) are mapped ahead of any phone screen
/// that calls those routes. Only those
/// codes are mapped here; the web registry
/// covers the surfaces mobile does not ship (credit memos, expense reports,
/// the invoice stale-edit prompt).
///
/// **Anything this build cannot state completely → `null`**, and the caller
/// renders its own generic failure (or [ApiException.message]): an unknown
/// code, or a known code whose params are missing or malformed — a sentence
/// with a blank where a figure belongs is worse than none.
library;

import 'package:feohledger_mobile/l10n/gen/app_localizations.dart';
import 'package:feohledger_mobile/l10n/invoice_status_labels.dart';
import 'package:feohledger_mobile/models/invoice.dart';
import 'package:feohledger_mobile/utils/dates.dart';
import 'package:feohledger_mobile/utils/money.dart';
import 'package:feohledger_mobile/utils/numbers.dart';

final _exactDecimal = RegExp(r'^-?\d+(\.\d+)?$');
final _currencyCode = RegExp(r'^[A-Za-z]{3}$');

String? _str(Map params, String key) {
  final v = params[key];
  return v is String && v.trim().isNotEmpty ? v : null;
}

/// [problem], and what to do when the invoice's own copy of the steps holds it
/// (`params.way_out`, backend decisions §885, §945); null when correcting the
/// workflow is enough.
String? _withWayOut(AppLocalizations l, Map params, String problem) =>
    switch (params['way_out']) {
      'replace_steps' => l.codedRefusalWorkflowApprovalReplaceSteps(problem),
      'reenter' => l.codedRefusalWorkflowApprovalEnterAgain(problem),
      _ => null,
    };

String? _currency(Map params, String key) {
  final v = _str(params, key);
  return v != null && _currencyCode.hasMatch(v) ? v.toUpperCase() : null;
}

/// An exact decimal string formatted with its currency, or `null` when either
/// half is malformed.
String? _money(Map params, String amountKey, String currencyKey) {
  final amount = _str(params, amountKey);
  final code = _currency(params, currencyKey);
  if (amount == null || code == null || !_exactDecimal.hasMatch(amount)) {
    return null;
  }
  return formatMoneyString(amount, currency: code);
}

/// A figure in the INVOICE's own currency, which is `null` for an invoice
/// that names none. Then it renders bare (the `formatMoneyString` rule), never
/// with a borrowed symbol; only a present-but-malformed currency falls back.
String? _invoiceMoney(Map params, String amountKey, String currencyKey) {
  if (params[currencyKey] != null) {
    return _money(params, amountKey, currencyKey);
  }
  final amount = _str(params, amountKey);
  if (amount == null || !_exactDecimal.hasMatch(amount)) return null;
  return formatMoneyString(amount);
}

/// The structuring and measured-figure notes a money-gate refusal carries
/// after its sentence, or `null` when one of them is malformed.
List<String>? _gateNotes(AppLocalizations l, Map params) {
  final notes = <String>[];
  if (params['recent_spend'] != null) {
    // A window holding another currency is stated in the gate currency,
    // which `structuring_currency` names; absent, the invoice's own.
    final ccy = params['structuring_currency'] != null
        ? 'structuring_currency'
        : 'currency';
    final recent = _invoiceMoney(params, 'recent_spend', ccy);
    final aggregate = _invoiceMoney(params, 'aggregate_amount', ccy);
    final days = params['window_days'];
    if (recent == null || aggregate == null) return null;
    if (days is! int || days < 0) return null;
    notes.add(l.codedRefusalGateStructuring(recent, days, aggregate));
  }
  final limitCurrency = _currency(params, 'limit_currency');
  if (limitCurrency == null) return null;
  if (params['expressible'] == false) {
    notes.add(l.codedRefusalGateInexpressible(limitCurrency));
  } else if (params['measured_amount'] != null) {
    final measured = _money(params, 'measured_amount', 'limit_currency');
    if (measured == null) return null;
    notes.add(l.codedRefusalGateMeasured(measured, limitCurrency));
  }
  return notes;
}

String? _approvalGate(AppLocalizations l, Map params, {required bool cfo}) {
  // The CFO gate escalated because a sibling in the structuring window could
  // not be priced, not because of this invoice's figure: the sentence names
  // the window, never the invoice (backend `_enforce_approval_thresholds`).
  if (cfo && params['structuring_inexpressible'] == true) {
    final limitCurrency = _currency(params, 'limit_currency');
    final days = params['window_days'];
    if (limitCurrency == null || days is! int || days < 0) return null;
    return l.codedRefusalApprovalCfoStructuringInexpressible(
      days,
      limitCurrency,
    );
  }
  final amount = _invoiceMoney(params, 'amount', 'currency');
  if (amount == null) return null;
  final String head;
  if (params['limit'] == null) {
    // Only the CFO gate has an unknown-limit sentence; the max gate names
    // its malformed threshold under a code of its own.
    if (!cfo) return null;
    head = l.codedRefusalApprovalCfoRequiredUnknownLimit(amount);
  } else {
    final limit = _money(params, 'limit', 'limit_currency');
    if (limit == null) return null;
    head = cfo
        ? l.codedRefusalApprovalCfoRequired(amount, limit)
        : l.codedRefusalApprovalMaxExceeded(amount, limit);
  }
  final notes = _gateNotes(l, params);
  return notes == null ? null : [head, ...notes].join(' ');
}

/// An `InvoiceStatus` value named by its label, or `null` for a value this
/// build does not know (never [InvoiceStatus.fromString]'s `new` fallback).
String? _status(AppLocalizations l, Map params, String key) {
  final v = _str(params, key);
  for (final s in InvoiceStatus.values) {
    if (s.value == v) return invoiceStatusLabel(l, s);
  }
  return null;
}

/// The invoice fields `invoice_required_fields_missing` names, labelled as
/// the edit sheet labels them; an unknown field keeps its server name.
String? _requiredFields(AppLocalizations l, Map params) {
  final fields = params['fields'];
  if (fields is! List || fields.isEmpty) return null;
  if (!fields.every((f) => f is String && f.isNotEmpty)) return null;
  final labels = fields.cast<String>().map(
    (f) => switch (f) {
      'vendor' => l.invoiceEditVendor,
      'invoice_number' => l.invoiceEditInvoiceNumber,
      'amount' => l.invoiceEditAmount,
      _ => f,
    },
  );
  return l.codedRefusalInvoiceRequiredFieldsMissing(labels.join(', '));
}

/// A `Payment.status` named by its label, or `null` for one this build does
/// not know.
String? _paymentStatus(AppLocalizations l, Map params, String key) =>
    switch (_str(params, key)) {
      'pending' => l.paymentStatusPending,
      'pending_compliance' => l.paymentStatusPendingCompliance,
      'submitted' => l.paymentStatusSubmitted,
      'processing' => l.paymentStatusProcessing,
      'completed' => l.paymentStatusCompleted,
      'failed' => l.paymentStatusFailed,
      'cancelled' => l.paymentStatusCancelled,
      'voided' => l.paymentStatusVoided,
      _ => null,
    };

/// A run id as the web shows it in a sentence: its first eight characters.
String? _runRef(Map params) {
  final run = _str(params, 'payment_run_id');
  if (run == null) return null;
  return run.length > 8 ? run.substring(0, 8) : run;
}

/// The `external_payment_*` sentence. The run-level record names the invoice
/// that stopped the WHOLE run in `params.invoice_number`, so a sentence from
/// that door is prefixed with it — and a malformed number states nothing
/// rather than a sentence about an unnamed invoice. Mirrors the web
/// `forInvoice`.
String? _forInvoice(AppLocalizations l, Map params, String? sentence) {
  if (sentence == null || !params.containsKey('invoice_number')) {
    return sentence;
  }
  final invoice = _str(params, 'invoice_number');
  return invoice == null
      ? null
      : l.codedRefusalExternalPaymentForInvoice(invoice, sentence);
}

/// The kinds of open record in `params.holds` (`{kind: count}`) that still name
/// a person, each stated with its count, in the server's order
/// (backend `services/segregation_holds.KINDS`). A kind this build does not
/// know, or a count that is not a positive whole number, is left out. Mirrors
/// the web `openRecordParts`.
List<String> _openRecordParts(AppLocalizations l, Map params) {
  final holds = params['holds'];
  if (holds is! Map) return const [];
  final sentences = <String, String Function(int)>{
    'open_invoices': l.codedRefusalOpenRecordsInvoices,
    'open_receiving': l.codedRefusalOpenRecordsReceiving,
    'open_quality_inspections': l.codedRefusalOpenRecordsQualityInspections,
    'open_exceptions': l.codedRefusalOpenRecordsExceptions,
    'open_approvals': l.codedRefusalOpenRecordsApprovals,
    'open_approval_steps': l.codedRefusalOpenRecordsApprovalSteps,
    'workflow_approver': l.codedRefusalOpenRecordsWorkflowApprover,
    'open_payment_runs': l.codedRefusalOpenRecordsPaymentRuns,
    'open_expenses': l.codedRefusalOpenRecordsExpenses,
    'open_expense_preapprovals': l.codedRefusalOpenRecordsExpensePreapprovals,
    'open_requisitions': l.codedRefusalOpenRecordsRequisitions,
    'open_vendor_changes': l.codedRefusalOpenRecordsVendorChanges,
    'open_vendor_reviews': l.codedRefusalOpenRecordsVendorReviews,
    'open_portal_logins': l.codedRefusalOpenRecordsPortalLogins,
    'recurring_templates': l.codedRefusalOpenRecordsRecurringTemplates,
    'open_intake_requests': l.codedRefusalOpenRecordsIntakeRequests,
  };
  final parts = <String>[];
  for (final MapEntry(key: kind, value: sentence) in sentences.entries) {
    final count = holds[kind];
    if (count is int && count > 0) parts.add(sentence(count));
  }
  return parts;
}

String? _externalPayment(AppLocalizations l, String code, Map params) {
  switch (code) {
    case 'external_payment_not_payable':
      final status = _status(l, params, 'status');
      return status == null
          ? null
          : l.codedRefusalExternalPaymentNotPayable(status);
    case 'external_payment_segregation':
      return l.codedRefusalExternalPaymentSegregation;
    // The row's blocked chip already names the exception type; the sentence
    // says what to do about it.
    case 'external_payment_blocking_exception':
      return l.codedRefusalExternalPaymentBlockingException;
    case 'external_payment_card_live':
      return l.codedRefusalExternalPaymentCardLive;
    case 'external_payment_credit_conflict':
      return l.codedRefusalExternalPaymentCreditConflict;
    case 'external_payment_nothing_to_pay':
      return l.codedRefusalExternalPaymentNothingToPay;
    case 'external_payment_payment_live':
      final status = _paymentStatus(l, params, 'payment_status');
      return status == null
          ? null
          : l.codedRefusalExternalPaymentPaymentLive(status);
    // With `exception_id` the invoice also holds an ERP split only its
    // exception can book (backend decisions §426, round-13 amendment).
    case 'external_payment_in_run':
      final run = _runRef(params);
      if (run == null) return null;
      return _str(params, 'exception_id') == null
          ? l.codedRefusalExternalPaymentInRun(run)
          : l.codedRefusalExternalPaymentErpSplitInRun(run);
    case 'external_payment_amount_mismatch':
      final amount = _invoiceMoney(params, 'amount', 'currency');
      return amount == null
          ? null
          : l.codedRefusalExternalPaymentAmountMismatch(amount);
    case 'external_payment_amount_changed':
      final staged = _invoiceMoney(params, 'staged_amount', 'currency');
      final amount = _invoiceMoney(params, 'amount', 'currency');
      return staged == null || amount == null
          ? null
          : l.codedRefusalExternalPaymentAmountChanged(staged, amount);
    case 'external_payment_erp_split':
      final run = _runRef(params);
      return run == null
          ? l.codedRefusalExternalPaymentErpSplit
          : l.codedRefusalExternalPaymentErpSplitInRun(run);
    case 'external_payment_paid_on_future':
      return l.codedRefusalExternalPaymentPaidOnFuture;
  }
  return null;
}

final _isoDay = RegExp(r'^\d{4}-\d{2}-\d{2}$');
final _plainRate = RegExp(r'^\d+(\.\d+)?$');

/// A `YYYY-MM-DD` param as the reader writes dates, or `null`. A calendar
/// day: parsed as local midnight, it keeps its day in every timezone.
String? _day(Map params, String key) {
  final v = _str(params, key);
  if (v == null || !_isoDay.hasMatch(v)) return null;
  final day = DateTime.tryParse(v);
  return day == null ? null : formatDate(day);
}

/// The tax year a filing refusal names, or `null`.
String? _taxYear(Map params) {
  final year = params['tax_year'];
  return year is int && year > 0 ? '$year' : null;
}

/// Recording a completed payment's US-dollar figure for the 1099
/// (`services/payment_usd_figure`, backend decisions §901, §908): the phone's
/// form and its History row verdict (§942).
String? _usdFigure(AppLocalizations l, String code, Map params) {
  switch (code) {
    case 'payment_usd_figure_not_completed':
      return l.codedRefusalUsdFigureNotCompleted;
    // `basis` says which figure the payment already has; one this build does
    // not know still gets the sentence that names neither.
    case 'payment_usd_figure_established':
      return switch (_str(params, 'basis')) {
        'source_amount' => l.codedRefusalUsdFigureEstablishedSourceAmount,
        'invoice_currency' => l.codedRefusalUsdFigureEstablishedInvoiceCurrency,
        _ => l.codedRefusalUsdFigureEstablished,
      };
    case 'payment_usd_figure_as_of_future':
      return l.codedRefusalUsdFigureAsOfFuture;
    case 'payment_usd_figure_as_of_out_of_range':
      final earliest = _day(params, 'earliest');
      final latest = _day(params, 'latest');
      return earliest == null || latest == null
          ? null
          : l.codedRefusalUsdFigureAsOfOutOfRange(earliest, latest);
    case 'payment_usd_figure_year_filed':
      final year = _taxYear(params);
      return year == null ? null : l.codedRefusalUsdFigureYearFiled(year);
    case 'payment_usd_figure_filing_in_progress':
      final year = _taxYear(params);
      return year == null
          ? null
          : l.codedRefusalUsdFigureFilingInProgress(year);
    // A question the same person may answer, so it is always asked: with a
    // figure missing or malformed the sentence names none of them.
    case 'payment_usd_figure_implausible':
      final expected = _str(params, 'expected_amount');
      final rate = _str(params, 'rate');
      final date = _day(params, 'rate_as_of');
      if (expected == null ||
          !_exactDecimal.hasMatch(expected) ||
          rate == null ||
          !_plainRate.hasMatch(rate) ||
          date == null) {
        return l.codedRefusalUsdFigureImplausibleNoFigures;
      }
      return l.codedRefusalUsdFigureImplausible(
        // A rate, not money: its digits as sent, with the reader's decimal
        // separator, never through a double.
        localeWritesDecimalComma() ? rate.replaceFirst('.', ',') : rate,
        date,
        // Dollars by definition of the field.
        formatMoneyString(expected, currency: 'USD'),
      );
  }
  return null;
}

/// The codes this module states — pinned against the backend in the test.
const codedRefusalCodes = <String>{
  'approval_segregation',
  'approval_segregation_receiver',
  'approval_segregation_inspector',
  'approval_level_reuse',
  'approval_seat_needed_later',
  'approval_wait_for_escalation',
  'workflow_approval_invalid',
  'approval_not_named_approver',
  'approval_max_amount_exceeded',
  'approval_max_amount_misconfigured',
  'approval_cfo_required',
  'segregation_raiser',
  'segregation_implicated',
  'segregation_approver',
  'invoice_stale_approval',
  // An invoice with a payment row keeps its currency, money and payee
  // (`services/paid_invoice_freeze`, backend decisions §849, §857): the
  // edit sheet's save refusals.
  'invoice_currency_has_payments',
  'invoice_amounts_have_payments',
  'invoice_payee_has_payments',
  'invoice_not_recallable',
  'invoice_recall_in_erp',
  'invoice_recall_claimed',
  'invoice_recall_peppol_transmitted',
  'invoice_recall_mirror_unsigned',
  'invoice_recall_mirror_progressed',
  'invoice_recall_is_mirror',
  'invoice_recall_no_approver',
  'erp_void_in_progress',
  // A card / payment lock whose ids moved under the request
  // (`services/card_locks.PAYMENT_LOCK_CONTENDED`).
  'payment_lock_contended',
  // The invoice's own ERP bill void (`POST /api/invoices/{id}/void-erp`,
  // `erp_bill_void.invoice_void_refusal` — backend decisions §595).
  'erp_void_no_bill',
  'erp_void_claimed',
  'erp_void_bill_paid',
  'erp_void_unsupported',
  'erp_void_rejected',
  'erp_void_failed',
  'erp_void_unconfirmed',
  'erp_void_bill_settled',
  'erp_void_draft_only',
  'erp_void_bill_changed',
  'partner_capability_required',
  'partner_linking_disabled',
  'invoice_not_in_review',
  'invoice_bulk_not_found',
  'invoice_status_immutable',
  'invoice_recall_one_at_a_time',
  'invoice_still_extracting',
  'invoice_bulk_refused',
  'invoice_checks_unsettled',
  'invoice_required_fields_missing',
  'invoice_transition_invalid',
  'invoice_transition_recall_only',
  'invoice_once_approved_not_reread',
  // The no-rail pilot (backend decisions §251): the mode refusal every
  // dispatching endpoint answers on a record-only tenant, the record doors'
  // own refusals, and the run verdicts the run-level record reads.
  'payments_record_only',
  'external_payment_not_payable',
  'external_payment_segregation',
  'external_payment_blocking_exception',
  'external_payment_card_live',
  'external_payment_credit_conflict',
  'external_payment_nothing_to_pay',
  'external_payment_payment_live',
  'external_payment_in_run',
  'external_payment_amount_mismatch',
  'external_payment_amount_changed',
  'external_payment_erp_split',
  'external_payment_paid_on_future',
  'payment_run_segregation',
  'payment_run_awaiting_cfo',
  'payment_run_not_recordable',
  'payment_run_nothing_to_record',
  // The sign-in challenge's wrong code (`api/auth.py::verify_mfa`).
  'mfa_code_invalid',
  // ...and its emailed one-time code's miss (wrong, expired or spent).
  'mfa_email_code_invalid',
  // Recording a delivery (`services/goods_receipts.py`) — the mobile receipt
  // form. The receiver's segregation refusal arrives later, at approval, as
  // `approval_segregation_receiver` (backend decisions §267, §389).
  'goods_receipt_po_cancelled',
  'goods_receipt_number_taken',
  'goods_receipt_line_not_on_po',
  'goods_receipt_line_duplicated',
  'goods_receipt_line_required',
  'goods_receipt_nothing_received',
  'goods_receipt_idempotency_reused',
  // The admin user editor (`api/admin.py`): an invite naming no role
  // (decisions §677), and the second-factor gate on granting a name-gated
  // role (`api/auth.require_sensitive_step_up`, decisions §678).
  'user_roles_required',
  'sensitive_step_up_required',
  'sensitive_step_up_failed',
  'sensitive_step_up_no_factor',
  'sensitive_step_up_unavailable',
  // Open records still name the person, so they cannot be erased, deleted or
  // leave yet (`api/refusals.py`, backend decisions §754).
  'erasure_open_records',
  'user_delete_open_records',
  'membership_leave_open_records',
  // A report to the person is being sent, so an erasure waits (§888).
  'erasure_report_being_sent',
  // A completed payment's US-dollar figure for the 1099
  // (`services/payment_usd_figure`, backend decisions §901, §908).
  'payment_usd_figure_not_completed',
  'payment_usd_figure_established',
  'payment_usd_figure_as_of_future',
  'payment_usd_figure_as_of_out_of_range',
  'payment_usd_figure_year_filed',
  'payment_usd_figure_filing_in_progress',
  'payment_usd_figure_implausible',
};

/// The localized refusal for [detail] (a decoded error `detail`), or `null`
/// when [detail] is not a coded refusal this build can state.
String? localizeCodedRefusal(AppLocalizations l, Object? detail) {
  if (detail is! Map) return null;
  final code = detail['code'];
  if (code is! String) return null;
  final raw = detail['params'];
  final params = raw is Map ? raw : const {};
  switch (code) {
    case 'approval_segregation':
      // A refused approver holding a seat on a chain level segregation leaves
      // unable to clear (an `all` level, or an `any` level short of
      // `required`) with no escalation able to fill it strands the invoice
      // there; `params.chain_conflict` says so and `params.level` names the
      // level (backend decisions §606, §612).
      // `params.sole_user`: the refused user is the only active user in the
      // workspace, so the sentence adds the way out (backend decisions §672).
      final level = _str(params, 'level');
      final base = _str(params, 'chain_conflict') ==
                  'approval_chain_segregation_conflict' &&
              level != null
          ? l.codedRefusalApprovalChainConflict(level)
          : l.codedRefusalApprovalSegregation;
      if (params['sole_user'] == true) {
        return '$base ${l.codedRefusalApprovalSoleUser}';
      }
      // `params.named_others`: how many of the approvers the step names
      // segregation leaves free — a count from the step's config, never a
      // name (backend decisions §673).
      final others = params['named_others'];
      if (others is int && others >= 0) {
        return others > 0
            ? '$base ${l.codedRefusalApprovalNamedOthers(others)}'
            : '$base ${l.codedRefusalApprovalNoNamedOthers}';
      }
      return base;
    case 'approval_segregation_receiver':
      return l.codedRefusalApprovalSegregationReceiver;
    case 'approval_segregation_inspector':
      return l.codedRefusalApprovalSegregationInspector;
    case 'approval_level_reuse':
      return l.codedRefusalApprovalLevelReuse;
    // A later chain level cannot clear without this approver, who may sign
    // only one; `params.level` names it (backend decisions §885).
    case 'approval_seat_needed_later':
      final level = _str(params, 'level');
      return level == null
          ? null
          : l.codedRefusalApprovalSeatNeededLater(level);
    // The escalation of this very level, `params.level`, needs this approver
    // (backend decisions §922).
    case 'approval_wait_for_escalation':
      final level = _str(params, 'level');
      return level == null
          ? null
          : l.codedRefusalApprovalWaitForEscalation(level);
    // The invoice's stored approval step cannot be decided on; `level` is
    // absent for a setting of the step itself (backend decisions §885).
    case 'workflow_approval_invalid':
      final step = params['step'];
      final field = _str(params, 'field');
      final level = params['level'];
      if (step is! int || field == null) return null;
      final problem = level is int
          ? l.codedRefusalWorkflowApprovalLevelInvalid(step, level, field)
          : l.codedRefusalWorkflowApprovalInvalid(step, field);
      return _withWayOut(l, params, problem) ?? problem;
    case 'approval_not_named_approver':
      return l.codedRefusalApprovalNotNamedApprover;
    case 'approval_max_amount_misconfigured':
      return _withWayOut(l, params, l.codedRefusalApprovalMaxUnusable) ??
          l.codedRefusalApprovalMaxMisconfigured;
    case 'approval_max_amount_exceeded':
      return _approvalGate(l, params, cfo: false);
    case 'approval_cfo_required':
      return _approvalGate(l, params, cfo: true);
    // The same codes `/bulk/resolve` reports per skipped row.
    case 'segregation_raiser':
      return l.codedRefusalExceptionSegregationRaiser;
    case 'segregation_implicated':
      return l.codedRefusalExceptionSegregationImplicated;
    // Backend decisions §420: an approver may not clear a receipt or
    // inspection hold on the invoice they approved.
    case 'segregation_approver':
      return l.codedRefusalExceptionSegregationApprover;
    // The invoice changed after this screen loaded it; nothing was approved.
    case 'invoice_stale_approval':
      return l.codedRefusalInvoiceStaleApproval;
    // The paid-invoice freezes (backend decisions §849, §857): an edit to the
    // currency, the money or the payee of an invoice with a payment row.
    case 'invoice_currency_has_payments':
      return l.codedRefusalInvoiceCurrencyHasPayments;
    case 'invoice_amounts_have_payments':
      return l.codedRefusalInvoiceAmountsHavePayments;
    case 'invoice_payee_has_payments':
      return l.codedRefusalInvoicePayeeHasPayments;
    // `services/review.recall_refusal` — recalling an approval (backend
    // decisions §374). `params.claim` names the rail; an unknown one keeps the
    // caller's generic failure.
    case 'invoice_not_recallable':
      return l.codedRefusalInvoiceNotRecallable;
    case 'invoice_recall_in_erp':
      return l.codedRefusalInvoiceRecallInErp;
    // Sent over PEPPOL, or paired inter-company (backend decisions §573).
    case 'invoice_recall_peppol_transmitted':
      return l.codedRefusalRecallPeppolTransmitted;
    case 'invoice_recall_mirror_unsigned':
      return l.codedRefusalRecallMirrorUnsigned;
    case 'invoice_recall_mirror_progressed':
      return l.codedRefusalRecallMirrorProgressed;
    case 'invoice_recall_is_mirror':
      return l.codedRefusalRecallIsMirror;
    // An approver its frozen steps name is gone and nobody else could approve
    // it again (backend decisions §873).
    case 'invoice_recall_no_approver':
      return switch (_str(params, 'reason')) {
        'recaller' => l.codedRefusalRecallNoApproverRecaller,
        'departed' => l.codedRefusalRecallNoApproverDeparted,
        _ => null,
      };
    // `services/erp_bill_void.clear_refusal`: resolving or dismissing the
    // duplicate / fraud flag a void of the invoice's ERP bill was started
    // from, while that void is calling the ERP (backend decisions §545).
    case 'erp_void_in_progress':
      return l.codedRefusalErpVoidInProgress;
    // The invoice's payments changed while the request held them; nothing
    // was written, and trying again reads them afresh.
    case 'payment_lock_contended':
      return l.codedRefusalPaymentLockContended;
    // The invoice's own void (backend decisions §595): its verdict on the
    // detail screen and the refusals the void answers with.
    case 'erp_void_no_bill':
      return l.codedRefusalErpVoidNoBill;
    case 'erp_void_claimed':
      return l.codedRefusalErpVoidClaimed;
    case 'erp_void_bill_paid':
      return l.codedRefusalErpVoidBillPaid;
    case 'erp_void_unsupported':
      return l.codedRefusalErpVoidUnsupported;
    case 'erp_void_rejected':
      return l.codedRefusalErpVoidRejected;
    case 'erp_void_failed':
      return l.codedRefusalErpVoidFailed;
    case 'erp_void_unconfirmed':
      return l.codedRefusalErpVoidUnconfirmed;
    case 'erp_void_bill_settled':
      return l.codedRefusalErpVoidBillSettled;
    case 'erp_void_draft_only':
      return l.codedRefusalErpVoidDraftOnly;
    case 'erp_void_bill_changed':
      return l.codedRefusalErpVoidBillChanged;
    // Partner Admin, and the link-code mint while partner linking is off
    // (backend decisions §574).
    case 'partner_capability_required':
      return l.codedRefusalPartnerCapabilityRequired;
    case 'partner_linking_disabled':
      return l.codedRefusalPartnerLinkingDisabled;
    case 'invoice_recall_claimed':
      return switch (_str(params, 'claim')) {
        'payment' => l.codedRefusalPaymentBlocksRecall,
        'virtual_card' => l.codedRefusalCardBlocksRecall,
        _ => null,
      };
    // `services/review.refuse_unless_in_review` — the approve / reject
    // verdict on an invoice not in review, and a bulk approve / reject skip
    // (backend decisions §418).
    case 'invoice_not_in_review':
      return l.codedRefusalInvoiceNotInReview;
    // `api/invoices.bulk_status_change`'s own skips (backend decisions §387)
    // and the state machine's 409s it reports per row. A status or target
    // this build does not know keeps the server's sentence.
    case 'invoice_bulk_not_found':
      return l.codedRefusalInvoiceBulkNotFound;
    case 'invoice_status_immutable':
      final status = _status(l, params, 'status');
      return status == null
          ? null
          : l.codedRefusalInvoiceStatusImmutable(status);
    case 'invoice_recall_one_at_a_time':
      return l.codedRefusalInvoiceRecallOneAtATime;
    // The AI read of the document is still running: an edit it would replace
    // (backend decisions §996), or a bulk move to draft.
    case 'invoice_still_extracting':
      return l.codedRefusalInvoiceStillExtracting;
    // A row refused without a code of its own (backend decisions §465):
    // `params.status` is the target it could not reach.
    case 'invoice_bulk_refused':
      final target = _status(l, params, 'status');
      return target == null ? null : l.codedRefusalInvoiceBulkRefused(target);
    // An invoice's checks got no answer that still fits it: a save's 503 and a
    // bulk status skip (backend decisions §934, §980).
    case 'invoice_checks_unsettled':
      return l.codedRefusalInvoiceChecksUnsettled;
    case 'invoice_required_fields_missing':
      return _requiredFields(l, params);
    case 'invoice_transition_invalid':
    case 'invoice_transition_recall_only':
      final from = _status(l, params, 'status');
      final to = _status(l, params, 'target');
      if (from == null || to == null) return null;
      return code == 'invoice_transition_invalid'
          ? l.codedRefusalInvoiceTransitionInvalid(from, to)
          : l.codedRefusalInvoiceTransitionRecallOnly(from, to);
    case 'invoice_once_approved_not_reread':
      return l.codedRefusalInvoiceOnceApprovedNotReread;
    // `api/payments.py::_refuse_record_only`: the sentence is the same for
    // every `params.reason`.
    case 'payments_record_only':
      return l.codedRefusalPaymentsRecordOnly;
    // `services/payment_controls.py` — the run verdicts. Maker-checker names
    // the step in `params.step` for the steps that are not approve / execute.
    case 'payment_run_segregation':
      return switch (_str(params, 'step')) {
        'record_outside' => l.codedRefusalPaymentRunSegregationRecord,
        'nacha_export' => l.codedRefusalPaymentRunSegregationExport,
        _ => l.codedRefusalPaymentRunSegregation,
      };
    case 'payment_run_awaiting_cfo':
      return l.codedRefusalPaymentRunAwaitingCfo;
    case 'payment_run_not_recordable':
      return l.codedRefusalPaymentRunNotRecordable;
    case 'payment_run_nothing_to_record':
      return l.codedRefusalPaymentRunNothingToRecord;
    // `api/auth.py::verify_mfa` — a wrong authenticator code at sign-in (the
    // MFA screen; backend decisions §461).
    case 'mfa_code_invalid':
      return l.codedRefusalMfaCodeInvalid;
    case 'mfa_email_code_invalid':
      return l.codedRefusalMfaEmailCodeInvalid;
    // `services/goods_receipts.py` — the receipt form's refusals.
    case 'goods_receipt_po_cancelled':
      final po = _str(params, 'poNumber');
      return po == null ? null : l.codedRefusalGoodsReceiptPoCancelled(po);
    case 'goods_receipt_number_taken':
      final gr = _str(params, 'grNumber');
      return gr == null ? null : l.codedRefusalGoodsReceiptNumberTaken(gr);
    case 'goods_receipt_line_not_on_po':
      return l.codedRefusalGoodsReceiptLineNotOnPo;
    case 'goods_receipt_line_duplicated':
      return l.codedRefusalGoodsReceiptLineDuplicated;
    case 'goods_receipt_line_required':
      return l.codedRefusalGoodsReceiptLineRequired;
    case 'goods_receipt_nothing_received':
      return l.codedRefusalGoodsReceiptNothingReceived;
    case 'goods_receipt_idempotency_reused':
      return l.codedRefusalGoodsReceiptIdempotencyReused;
    // The admin user editor.
    case 'user_roles_required':
      return l.adminUsersRolesRequired;
    case 'sensitive_step_up_required':
      return l.codedRefusalSensitiveStepUpRequired;
    case 'sensitive_step_up_failed':
      return l.codedRefusalSensitiveStepUpFailed;
    case 'sensitive_step_up_no_factor':
      return l.codedRefusalSensitiveStepUpNoFactor;
    case 'sensitive_step_up_unavailable':
      return l.codedRefusalSensitiveStepUpUnavailable;
    // `params.holds` lists what still names the person. The way out holds
    // whatever they are, so with no kind this build knows the sentence is
    // stated without the list rather than left in English. Joined with
    // semicolons: several kinds carry commas of their own.
    case 'erasure_open_records':
      final parts = _openRecordParts(l, params);
      return parts.isEmpty
          ? l.codedRefusalErasureOpenRecordsNoList
          : l.codedRefusalErasureOpenRecords(parts.join('; '));
    case 'user_delete_open_records':
      final parts = _openRecordParts(l, params);
      return parts.isEmpty
          ? l.codedRefusalUserDeleteOpenRecordsNoList
          : l.codedRefusalUserDeleteOpenRecords(parts.join('; '));
    case 'membership_leave_open_records':
      return l.codedRefusalMembershipLeaveOpenRecords;
    case 'erasure_report_being_sent':
      return l.codedRefusalErasureReportBeingSent;
  }
  if (code.startsWith('payment_usd_figure_')) {
    return _usdFigure(l, code, params);
  }
  if (code.startsWith('external_payment_')) {
    return _forInvoice(l, params, _externalPayment(l, code, params));
  }
  return null;
}
