import 'dart:io';

import 'package:flutter_test/flutter_test.dart';

import 'package:feohledger_mobile/l10n/coded_refusal_messages.dart';
import 'package:feohledger_mobile/l10n/gen/app_localizations_de.dart';
import 'package:feohledger_mobile/l10n/gen/app_localizations_en.dart';
import 'package:feohledger_mobile/l10n/gen/app_localizations_es.dart';
import 'package:feohledger_mobile/l10n/gen/app_localizations_fr.dart';
import 'package:feohledger_mobile/l10n/gen/app_localizations_ja.dart';
import 'package:feohledger_mobile/l10n/gen/app_localizations_pt.dart';

// The coded approval / exception-queue refusals
// (`backend/app/api/refusals.py::coded_refusal`) are stated in the reader's
// language from their code and params; anything this build cannot state
// completely is null, so the caller keeps its own generic failure. Mirrors the
// web `frontend/src/lib/api/codedRefusals.test.ts`.
void main() {
  final en = AppLocalizationsEn();
  final de = AppLocalizationsDe();

  Map<String, dynamic> refusal(
    String code, [
    Map<String, dynamic> params = const {},
  ]) => {'code': code, 'message': 'server english', 'params': params};

  Map<String, dynamic> gate([Map<String, dynamic> overrides = const {}]) => {
    'amount': '12000.00',
    'currency': 'USD',
    'limit': '10000.00',
    'limit_currency': 'USD',
    'recent_spend': null,
    'aggregate_amount': null,
    'window_days': null,
    'expressible': true,
    'measured_amount': null,
    ...overrides,
  };

  test('every code it states is a literal the backend emits', () {
    // Read the backend source rather than re-typing the list, so a code
    // renamed on the server fails here naming it.
    final source = Directory('../backend/app')
        .listSync(recursive: true)
        .whereType<File>()
        .where((f) => f.path.endsWith('.py'))
        .map((f) => f.readAsStringSync())
        .join('\n');
    for (final code in codedRefusalCodes) {
      expect(source.contains('"$code"'), isTrue, reason: code);
    }
  });

  test('the recall refusals are stated in the reader\'s language', () {
    // `services/review.recall_refusal` (backend decisions §374).
    expect(
      localizeCodedRefusal(
        de,
        refusal('invoice_not_recallable', {'status': 'paid'}),
      ),
      de.codedRefusalInvoiceNotRecallable,
    );
    expect(
      localizeCodedRefusal(de, refusal('invoice_recall_in_erp')),
      de.codedRefusalInvoiceRecallInErp,
    );
    expect(
      localizeCodedRefusal(
        de,
        refusal('invoice_recall_claimed', {'claim': 'payment'}),
      ),
      de.codedRefusalPaymentBlocksRecall,
    );
    expect(
      localizeCodedRefusal(
        en,
        refusal('invoice_recall_claimed', {'claim': 'virtual_card'}),
      ),
      en.codedRefusalCardBlocksRecall,
    );
    // Sent over PEPPOL, or paired inter-company (backend decisions §573).
    expect(
      localizeCodedRefusal(de, refusal('invoice_recall_peppol_transmitted')),
      de.codedRefusalRecallPeppolTransmitted,
    );
    expect(
      localizeCodedRefusal(de, refusal('invoice_recall_mirror_unsigned')),
      de.codedRefusalRecallMirrorUnsigned,
    );
    expect(
      localizeCodedRefusal(
        de,
        refusal('invoice_recall_mirror_progressed', {'mirror_status': 'paid'}),
      ),
      de.codedRefusalRecallMirrorProgressed,
    );
    expect(
      localizeCodedRefusal(de, refusal('invoice_recall_is_mirror')),
      de.codedRefusalRecallIsMirror,
    );
    // An approver it names is gone (backend decisions §873).
    expect(
      localizeCodedRefusal(
        de,
        refusal('invoice_recall_no_approver', {'reason': 'recaller'}),
      ),
      de.codedRefusalRecallNoApproverRecaller,
    );
    expect(
      localizeCodedRefusal(
        de,
        refusal('invoice_recall_no_approver', {'reason': 'departed'}),
      ),
      de.codedRefusalRecallNoApproverDeparted,
    );
    expect(
      localizeCodedRefusal(en, refusal('invoice_recall_no_approver')),
      isNull,
    );
    // A claim this build does not know keeps the caller's generic failure.
    expect(localizeCodedRefusal(en, refusal('invoice_recall_claimed')), isNull);
    expect(
      localizeCodedRefusal(
        en,
        refusal('invoice_recall_claimed', {'claim': 'cheque'}),
      ),
      isNull,
    );
  });

  test('a recall held by an ERP bill says to void the bill first', () {
    // Backend `services/review.py` and the web now offer the void from the
    // invoice itself (decisions §595); the old sentence said the approval
    // could not be recalled from FeohLedger at all.
    for (final l in [en, de]) {
      final text = localizeCodedRefusal(l, refusal('invoice_recall_in_erp'));
      expect(text, l.codedRefusalInvoiceRecallInErp);
      expect(text, isNot(contains('FeohLedger')));
    }
    expect(en.codedRefusalInvoiceRecallInErp, contains('Void that bill first'));
  });

  test('clearing a flag whose ERP bill void is running is stated', () {
    // `services/erp_bill_void.clear_refusal`, reached by resolve / dismiss and
    // `/bulk/resolve` (backend decisions §545).
    expect(codedRefusalCodes, contains('erp_void_in_progress'));
    for (final l in [en, de]) {
      expect(
        localizeCodedRefusal(l, refusal('erp_void_in_progress')),
        l.codedRefusalErpVoidInProgress,
      );
    }
    expect(
      en.codedRefusalErpVoidInProgress,
      'This bill is being voided in the accounting system right now. '
      'Wait a few minutes, then check again.',
    );
  });

  test('a payment lock that moved under the request is stated', () {
    // `services/card_locks.PAYMENT_LOCK_CONTENDED`; the web's
    // `refusal.paymentLockContended`.
    expect(codedRefusalCodes, contains('payment_lock_contended'));
    for (final l in [en, de]) {
      expect(
        localizeCodedRefusal(l, refusal('payment_lock_contended')),
        l.codedRefusalPaymentLockContended,
      );
    }
    expect(
      en.codedRefusalPaymentLockContended,
      'Payments on this invoice changed while it was being updated. '
      'Nothing was saved. Try again.',
    );
  });

  test('Partner Admin and the link-code mint are stated (decisions §574)', () {
    expect(codedRefusalCodes, contains('partner_capability_required'));
    expect(codedRefusalCodes, contains('partner_linking_disabled'));
    for (final l in [en, de]) {
      expect(
        localizeCodedRefusal(l, refusal('partner_capability_required')),
        l.codedRefusalPartnerCapabilityRequired,
      );
      expect(
        localizeCodedRefusal(l, refusal('partner_linking_disabled')),
        l.codedRefusalPartnerLinkingDisabled,
      );
    }
    expect(
      de.codedRefusalPartnerLinkingDisabled,
      isNot(en.codedRefusalPartnerLinkingDisabled),
    );
  });

  test('the fixed sentences are stated in the reader\'s language', () {
    expect(
      localizeCodedRefusal(de, refusal('approval_segregation')),
      de.codedRefusalApprovalSegregation,
    );
    expect(
      localizeCodedRefusal(de, refusal('approval_segregation_receiver')),
      de.codedRefusalApprovalSegregationReceiver,
    );
    expect(
      localizeCodedRefusal(de, refusal('approval_segregation_inspector')),
      de.codedRefusalApprovalSegregationInspector,
    );
    expect(
      localizeCodedRefusal(de, refusal('approval_not_named_approver')),
      de.codedRefusalApprovalNotNamedApprover,
    );
    expect(
      localizeCodedRefusal(de, refusal('approval_level_reuse')),
      de.codedRefusalApprovalLevelReuse,
    );
    expect(
      localizeCodedRefusal(
        de,
        refusal('approval_seat_needed_later', {'level': 'CFO'}),
      ),
      de.codedRefusalApprovalSeatNeededLater('CFO'),
    );
    expect(de.codedRefusalApprovalSeatNeededLater('CFO'), contains('CFO'));
    expect(
      localizeCodedRefusal(de, refusal('approval_seat_needed_later')),
      isNull,
    );
    expect(
      localizeCodedRefusal(
        de,
        refusal('approval_wait_for_escalation', {'level': 'CFO'}),
      ),
      de.codedRefusalApprovalWaitForEscalation('CFO'),
    );
    expect(de.codedRefusalApprovalWaitForEscalation('CFO'), contains('CFO'));
    expect(
      localizeCodedRefusal(de, refusal('approval_wait_for_escalation')),
      isNull,
    );
    expect(
      localizeCodedRefusal(
        de,
        refusal('workflow_approval_invalid', {
          'step': 2,
          'level': 3,
          'field': 'approver_ids',
        }),
      ),
      de.codedRefusalWorkflowApprovalLevelInvalid(2, 3, 'approver_ids'),
    );
    expect(
      localizeCodedRefusal(
        de,
        refusal('workflow_approval_invalid', {
          'step': 2,
          'level': null,
          'field': 'approver_ids',
        }),
      ),
      de.codedRefusalWorkflowApprovalInvalid(2, 'approver_ids'),
    );
    expect(
      localizeCodedRefusal(
        de,
        refusal('workflow_approval_invalid', {
          'step': 2,
          'level': null,
          'field': 'approver_ids',
          'way_out': 'reenter',
        }),
      ),
      de.codedRefusalWorkflowApprovalEnterAgain(
        de.codedRefusalWorkflowApprovalInvalid(2, 'approver_ids'),
      ),
    );
    expect(
      localizeCodedRefusal(
        de,
        refusal('workflow_approval_invalid', {
          'step': 2,
          'level': null,
          'field': 'approver_ids',
          'way_out': 'replace_steps',
        }),
      ),
      de.codedRefusalWorkflowApprovalReplaceSteps(
        de.codedRefusalWorkflowApprovalInvalid(2, 'approver_ids'),
      ),
    );
    expect(
      localizeCodedRefusal(
        de,
        refusal('approval_max_amount_misconfigured', {
          'way_out': 'replace_steps',
        }),
      ),
      de.codedRefusalWorkflowApprovalReplaceSteps(
        de.codedRefusalApprovalMaxUnusable,
      ),
    );
    expect(
      localizeCodedRefusal(
        de,
        refusal('approval_max_amount_misconfigured', {'way_out': null}),
      ),
      de.codedRefusalApprovalMaxMisconfigured,
    );
    expect(
      localizeCodedRefusal(de, refusal('workflow_approval_invalid')),
      isNull,
    );
    expect(
      localizeCodedRefusal(de, refusal('segregation_raiser')),
      de.codedRefusalExceptionSegregationRaiser,
    );
    expect(
      localizeCodedRefusal(de, refusal('segregation_implicated')),
      de.codedRefusalExceptionSegregationImplicated,
    );
    expect(
      localizeCodedRefusal(de, refusal('segregation_approver')),
      de.codedRefusalExceptionSegregationApprover,
    );
    expect(
      localizeCodedRefusal(de, refusal('invoice_stale_approval')),
      de.codedRefusalInvoiceStaleApproval,
    );
    expect(
      localizeCodedRefusal(de, refusal('mfa_code_invalid')),
      de.codedRefusalMfaCodeInvalid,
    );
    expect(
      localizeCodedRefusal(de, refusal('mfa_email_code_invalid')),
      de.codedRefusalMfaEmailCodeInvalid,
    );
    expect(
      localizeCodedRefusal(de, refusal('payment_run_awaiting_cfo')),
      de.codedRefusalPaymentRunAwaitingCfo,
    );
  });

  test('the CFO gate names both figures and what was measured', () {
    final out = localizeCodedRefusal(
      en,
      refusal(
        'approval_cfo_required',
        gate({
          'amount': '9000.00',
          'currency': 'GBP',
          'measured_amount': '11403.00',
        }),
      ),
    )!;
    expect(out, contains('£9,000.00'));
    expect(out, contains(r'$10,000.00'));
    expect(out, contains(r'Measured as $11,403.00'));
    expect(out, isNot(contains('server english')));
  });

  test('the structuring note is pluralised and inexpressible says so', () {
    final out = localizeCodedRefusal(
      en,
      refusal(
        'approval_cfo_required',
        gate({
          'amount': '4000.00',
          'recent_spend': '7000.00',
          'aggregate_amount': '11000.00',
          'window_days': 30,
          'expressible': false,
        }),
      ),
    )!;
    expect(out, contains('(last 30 days)'));
    expect(out, contains('could not be expressed in USD'));
  });

  test('an unpriced sibling names the window, not the invoice', () {
    final out = localizeCodedRefusal(
      en,
      refusal(
        'approval_cfo_required',
        gate({
          'amount': '100.00',
          'limit': null,
          'window_days': 30,
          'structuring_inexpressible': true,
        }),
      ),
    )!;
    expect(out, contains('Another invoice from this vendor (last 30 days)'));
    expect(out, contains('could not be expressed in USD'));
    expect(out, isNot(contains('This invoice could not be expressed')));
    expect(out, isNot(contains('exceeds')));
  });

  test('a mixed-currency window is stated in structuring_currency', () {
    final out = localizeCodedRefusal(
      en,
      refusal(
        'approval_cfo_required',
        gate({
          'amount': '4000.00',
          'currency': 'GBP',
          'recent_spend': '7620.00',
          'aggregate_amount': '12700.00',
          'window_days': 30,
          'structuring_currency': 'USD',
        }),
      ),
    )!;
    expect(out, contains(r'$7,620.00'));
    expect(out, contains(r'$12,700.00'));
    expect(out, isNot(contains('£7')));
  });

  test('a code-less invoice is stated bare, never in a borrowed currency', () {
    final out = localizeCodedRefusal(
      en,
      refusal(
        'approval_cfo_required',
        gate({
          'amount': '4000.00',
          'currency': null,
          'recent_spend': '7000.00',
          'aggregate_amount': '11000.00',
          'window_days': 30,
        }),
      ),
    )!;
    expect(out, contains('4000.00'));
    expect(out, contains('7000.00'));
    expect(out, contains('11000.00'));
    expect(out, contains(r'$10,000.00'));
    expect(out, isNot(contains(r'$4')));
    expect(out, isNot(contains('server english')));
  });

  test('a malformed CFO threshold names the configured limit', () {
    expect(
      localizeCodedRefusal(
        en,
        refusal('approval_cfo_required', gate({'limit': null})),
      ),
      contains('the configured limit'),
    );
  });

  test('anything it cannot state completely is null', () {
    expect(localizeCodedRefusal(en, 'a string detail'), isNull);
    expect(localizeCodedRefusal(en, refusal('from_a_newer_backend')), isNull);
    expect(
      localizeCodedRefusal(
        en,
        refusal('approval_max_amount_exceeded', gate({'limit': null})),
      ),
      isNull,
    );
    expect(
      localizeCodedRefusal(
        en,
        refusal('approval_cfo_required', gate({'amount': 9000})),
      ),
      isNull,
    );
    expect(
      localizeCodedRefusal(
        en,
        refusal(
          'approval_cfo_required',
          gate({'recent_spend': '1.00', 'aggregate_amount': '2.00'}),
        ),
      ),
      isNull,
    );
  });

  // The review verdict's not-in-review code and the bulk-status skips
  // (`api/invoices.bulk_status_change`, backend decisions §387, §418).
  test('the review and bulk-status refusals are stated in the reader\'s '
      'language', () {
    expect(
      localizeCodedRefusal(de, refusal('invoice_not_in_review')),
      de.codedRefusalInvoiceNotInReview,
    );
    expect(
      localizeCodedRefusal(de, refusal('invoice_bulk_not_found')),
      de.codedRefusalInvoiceBulkNotFound,
    );
    expect(
      localizeCodedRefusal(de, refusal('invoice_recall_one_at_a_time')),
      de.codedRefusalInvoiceRecallOneAtATime,
    );
    expect(
      localizeCodedRefusal(de, refusal('invoice_still_extracting')),
      de.codedRefusalInvoiceStillExtracting,
    );
    expect(
      localizeCodedRefusal(de, refusal('invoice_checks_unsettled')),
      de.codedRefusalInvoiceChecksUnsettled,
    );
    expect(
      localizeCodedRefusal(de, refusal('invoice_once_approved_not_reread')),
      de.codedRefusalInvoiceOnceApprovedNotReread,
    );
  });

  test('a status is named by its label, and an unknown one falls back', () {
    expect(
      localizeCodedRefusal(
        en,
        refusal('invoice_status_immutable', {'status': 'paid'}),
      ),
      'This invoice is Paid, so it can no longer be changed.',
    );
    expect(
      localizeCodedRefusal(
        de,
        refusal('invoice_status_immutable', {'status': 'paid'}),
      ),
      de.codedRefusalInvoiceStatusImmutable(de.invoiceStatusPaid),
    );
    expect(
      localizeCodedRefusal(
        en,
        refusal('invoice_transition_invalid', {
          'status': 'ready_for_review',
          'target': 'pending',
        }),
      ),
      "This invoice can't move from Ready for Review to Extracting.",
    );
    expect(
      localizeCodedRefusal(
        de,
        refusal('invoice_transition_recall_only', {
          'status': 'approved',
          'target': 'ready_for_review',
        }),
      ),
      de.codedRefusalInvoiceTransitionRecallOnly(
        de.invoiceStatusApproved,
        de.invoiceStatusReadyForReview,
      ),
    );
    // Never `InvoiceStatus.fromString`'s `new` fallback for a value this
    // build does not know: the server's sentence instead.
    expect(
      localizeCodedRefusal(
        en,
        refusal('invoice_status_immutable', {'status': 'archived'}),
      ),
      isNull,
    );
    expect(
      localizeCodedRefusal(en, refusal('invoice_status_immutable')),
      isNull,
    );
    // A row refused without a code of its own names its target (§465).
    expect(
      localizeCodedRefusal(
        en,
        refusal('invoice_bulk_refused', {'status': 'new'}),
      ),
      'This invoice could not be changed to New.',
    );
    expect(localizeCodedRefusal(en, refusal('invoice_bulk_refused')), isNull);
    expect(
      localizeCodedRefusal(
        en,
        refusal('invoice_transition_invalid', {'status': 'new'}),
      ),
      isNull,
    );
  });

  test('the missing required fields are named by their labels', () {
    expect(
      localizeCodedRefusal(
        en,
        refusal('invoice_required_fields_missing', {
          'fields': ['vendor', 'amount'],
        }),
      ),
      'Required fields missing: Vendor, Amount',
    );
    expect(
      localizeCodedRefusal(
        de,
        refusal('invoice_required_fields_missing', {
          'fields': ['invoice_number'],
        }),
      ),
      de.codedRefusalInvoiceRequiredFieldsMissing(de.invoiceEditInvoiceNumber),
    );
    expect(
      localizeCodedRefusal(
        en,
        refusal('invoice_required_fields_missing', {'fields': []}),
      ),
      isNull,
    );
    expect(
      localizeCodedRefusal(
        en,
        refusal('invoice_required_fields_missing', {
          'fields': [1],
        }),
      ),
      isNull,
    );
  });

  // The no-rail pilot (backend decisions §251): the record doors' refusals
  // and the run verdicts the Pay tab's record dialogs read. Mirrors the web
  // `codedRefusals.ts` entries for the same codes.
  test('the record-outside refusals are stated in the reader\'s language', () {
    expect(
      localizeCodedRefusal(de, refusal('payments_record_only')),
      de.codedRefusalPaymentsRecordOnly,
    );
    expect(
      localizeCodedRefusal(de, refusal('external_payment_segregation')),
      de.codedRefusalExternalPaymentSegregation,
    );
    expect(
      localizeCodedRefusal(
        en,
        refusal('external_payment_not_payable', {'status': 'paid'}),
      ),
      en.codedRefusalExternalPaymentNotPayable('Paid'),
    );
    expect(
      localizeCodedRefusal(
        en,
        refusal('external_payment_payment_live', {
          'payment_status': 'processing',
        }),
      ),
      en.codedRefusalExternalPaymentPaymentLive(en.paymentStatusProcessing),
    );
    expect(
      localizeCodedRefusal(
        en,
        refusal('external_payment_amount_mismatch', {
          'amount': '95.00',
          'currency': 'USD',
        }),
      ),
      en.codedRefusalExternalPaymentAmountMismatch('\$95.00'),
    );
    expect(
      localizeCodedRefusal(
        en,
        refusal('external_payment_in_run', {
          'payment_run_id': '0123456789abcdef',
        }),
      ),
      en.codedRefusalExternalPaymentInRun('01234567'),
    );
    expect(
      localizeCodedRefusal(
        en,
        refusal('external_payment_in_run', {
          'payment_run_id': '0123456789abcdef',
          'exception_id': 'e1',
        }),
      ),
      en.codedRefusalExternalPaymentErpSplitInRun('01234567'),
    );
    expect(
      localizeCodedRefusal(en, refusal('external_payment_erp_split')),
      en.codedRefusalExternalPaymentErpSplit,
    );
  });

  test('a run-level record refusal names the invoice that stopped the run', () {
    expect(
      localizeCodedRefusal(
        en,
        refusal('external_payment_card_live', {'invoice_number': 'INV-7'}),
      ),
      en.codedRefusalExternalPaymentForInvoice(
        'INV-7',
        en.codedRefusalExternalPaymentCardLive,
      ),
    );
    // A malformed number states nothing rather than an unnamed invoice.
    expect(
      localizeCodedRefusal(
        en,
        refusal('external_payment_card_live', {'invoice_number': ''}),
      ),
      isNull,
    );
  });

  test('a record refusal missing what its sentence needs states nothing', () {
    expect(
      localizeCodedRefusal(en, refusal('external_payment_not_payable')),
      isNull,
    );
    expect(
      localizeCodedRefusal(
        en,
        refusal('external_payment_payment_live', {'payment_status': 'mystery'}),
      ),
      isNull,
    );
    expect(
      localizeCodedRefusal(
        en,
        refusal('external_payment_amount_mismatch', {'amount': 'lots'}),
      ),
      isNull,
    );
    expect(
      localizeCodedRefusal(en, refusal('external_payment_in_run')),
      isNull,
    );
    expect(
      localizeCodedRefusal(en, refusal('external_payment_unheard_of')),
      isNull,
    );
  });

  test('the run verdicts name the step maker-checker refuses', () {
    expect(
      localizeCodedRefusal(
        de,
        refusal('payment_run_segregation', {'step': 'record_outside'}),
      ),
      de.codedRefusalPaymentRunSegregationRecord,
    );
    expect(
      localizeCodedRefusal(
        de,
        refusal('payment_run_segregation', {'step': 'nacha_export'}),
      ),
      de.codedRefusalPaymentRunSegregationExport,
    );
    expect(
      localizeCodedRefusal(de, refusal('payment_run_segregation')),
      de.codedRefusalPaymentRunSegregation,
    );
    expect(
      localizeCodedRefusal(de, refusal('payment_run_awaiting_cfo')),
      de.codedRefusalPaymentRunAwaitingCfo,
    );
    expect(
      localizeCodedRefusal(de, refusal('payment_run_not_recordable')),
      de.codedRefusalPaymentRunNotRecordable,
    );
    expect(
      localizeCodedRefusal(de, refusal('payment_run_nothing_to_record')),
      de.codedRefusalPaymentRunNothingToRecord,
    );
  });

  // `services/goods_receipts.py` — the mobile receipt form.
  test(
    'the goods-receipt refusals are stated, and a missing param is null',
    () {
      expect(
        localizeCodedRefusal(
          de,
          refusal('goods_receipt_po_cancelled', {'poNumber': 'PO-9'}),
        ),
        de.codedRefusalGoodsReceiptPoCancelled('PO-9'),
      );
      expect(
        localizeCodedRefusal(
          en,
          refusal('goods_receipt_number_taken', {'grNumber': 'DN-7'}),
        ),
        en.codedRefusalGoodsReceiptNumberTaken('DN-7'),
      );
      expect(
        localizeCodedRefusal(en, refusal('goods_receipt_nothing_received')),
        en.codedRefusalGoodsReceiptNothingReceived,
      );
      expect(
        localizeCodedRefusal(en, refusal('goods_receipt_po_cancelled')),
        isNull,
      );
    },
  );

  test(
    'a segregation refusal naming a stranded chain level says so (§606)',
    () {
      for (final l in [en, de]) {
        expect(
          localizeCodedRefusal(
            l,
            refusal('approval_segregation', {
              'chain_conflict': 'approval_chain_segregation_conflict',
              'level': 'Finance',
            }),
          ),
          l.codedRefusalApprovalChainConflict('Finance'),
        );
        // Without the level it can't name, the plain segregation sentence.
        expect(
          localizeCodedRefusal(
            l,
            refusal('approval_segregation', {
              'chain_conflict': 'approval_chain_segregation_conflict',
            }),
          ),
          l.codedRefusalApprovalSegregation,
        );
      }
      final sentence = en.codedRefusalApprovalChainConflict('Finance');
      expect(sentence, contains('“Finance”'));
      expect(sentence, contains('Reject it and have it entered again'));
      // Worded for `any` levels too (§612), and the same remedy the web and
      // the backend exception state.
      expect(sentence, isNot(contains('every named approver')));
      expect(sentence, contains('too few approvers'));
      expect(sentence, contains('workflow definition'));
    },
  );

  test('a sole-user segregation refusal adds the way out (§672)', () {
    for (final l in [en, de]) {
      expect(
        localizeCodedRefusal(
          l,
          refusal('approval_segregation', {'sole_user': true}),
        ),
        '${l.codedRefusalApprovalSegregation} ${l.codedRefusalApprovalSoleUser}',
      );
      // Only exactly `true` adds it.
      expect(
        localizeCodedRefusal(
          l,
          refusal('approval_segregation', {'sole_user': 'true'}),
        ),
        l.codedRefusalApprovalSegregation,
      );
    }
    expect(
      localizeCodedRefusal(
        en,
        refusal('approval_segregation', {
          'sole_user': true,
          'chain_conflict': 'approval_chain_segregation_conflict',
          'level': 'Finance',
        }),
      ),
      '${en.codedRefusalApprovalChainConflict('Finance')} '
      '${en.codedRefusalApprovalSoleUser}',
    );
    expect(en.codedRefusalApprovalSoleUser, contains('Invite a second person'));
  });

  test('a segregation refusal is in the second person and counts the free named approvers (§673)', () {
    expect(en.codedRefusalApprovalSegregation, startsWith('You '));
    expect(en.codedRefusalApprovalSegregationReceiver, startsWith('You '));
    expect(en.codedRefusalApprovalSegregationInspector, startsWith('You '));
    for (final l in [en, de]) {
      expect(
        localizeCodedRefusal(
          l,
          refusal('approval_segregation', {'named_others': 2}),
        ),
        '${l.codedRefusalApprovalSegregation} '
        '${l.codedRefusalApprovalNamedOthers(2)}',
      );
      expect(
        localizeCodedRefusal(
          l,
          refusal('approval_segregation', {'named_others': 0}),
        ),
        '${l.codedRefusalApprovalSegregation} '
        '${l.codedRefusalApprovalNoNamedOthers}',
      );
      // Not a whole count: nothing is added.
      expect(
        localizeCodedRefusal(
          l,
          refusal('approval_segregation', {'named_others': '2'}),
        ),
        l.codedRefusalApprovalSegregation,
      );
    }
    expect(en.codedRefusalApprovalNamedOthers(1),
        '1 other named approver can approve it.');
    // The sole-user way out wins over a count.
    expect(
      localizeCodedRefusal(
        en,
        refusal('approval_segregation', {'sole_user': true, 'named_others': 0}),
      ),
      '${en.codedRefusalApprovalSegregation} ${en.codedRefusalApprovalSoleUser}',
    );
  });

  test('the invoice ERP bill void refusals are stated (§595)', () {
    final cases = <String, String Function(dynamic)>{
      'erp_void_no_bill': (l) => l.codedRefusalErpVoidNoBill,
      'erp_void_claimed': (l) => l.codedRefusalErpVoidClaimed,
      'erp_void_bill_paid': (l) => l.codedRefusalErpVoidBillPaid,
      'erp_void_unsupported': (l) => l.codedRefusalErpVoidUnsupported,
      'erp_void_rejected': (l) => l.codedRefusalErpVoidRejected,
      'erp_void_failed': (l) => l.codedRefusalErpVoidFailed,
      'erp_void_unconfirmed': (l) => l.codedRefusalErpVoidUnconfirmed,
      'erp_void_bill_settled': (l) => l.codedRefusalErpVoidBillSettled,
      'erp_void_draft_only': (l) => l.codedRefusalErpVoidDraftOnly,
      'erp_void_bill_changed': (l) => l.codedRefusalErpVoidBillChanged,
    };
    for (final entry in cases.entries) {
      expect(codedRefusalCodes, contains(entry.key));
      for (final l in [en, de]) {
        expect(
          localizeCodedRefusal(l, refusal(entry.key)),
          entry.value(l),
          reason: entry.key,
        );
      }
      expect(entry.value(de), isNot(entry.value(en)), reason: entry.key);
    }
  });

  test('the paid-invoice freezes are stated (§849, §857, §863)', () {
    final cases = <String, String Function(dynamic)>{
      'invoice_currency_has_payments': (l) =>
          l.codedRefusalInvoiceCurrencyHasPayments,
      'invoice_amounts_have_payments': (l) =>
          l.codedRefusalInvoiceAmountsHavePayments,
      'invoice_payee_has_payments': (l) =>
          l.codedRefusalInvoicePayeeHasPayments,
    };
    for (final entry in cases.entries) {
      expect(codedRefusalCodes, contains(entry.key));
      for (final l in [en, de]) {
        expect(
          localizeCodedRefusal(l, refusal(entry.key)),
          entry.value(l),
          reason: entry.key,
        );
      }
      expect(entry.value(de), isNot(entry.value(en)), reason: entry.key);
    }
  });

  test('the admin user editor refusals are stated (§677, §678)', () {
    final cases = <String, String Function(dynamic)>{
      'user_roles_required': (l) => l.adminUsersRolesRequired,
      'sensitive_step_up_required': (l) =>
          l.codedRefusalSensitiveStepUpRequired,
      'sensitive_step_up_failed': (l) => l.codedRefusalSensitiveStepUpFailed,
      'sensitive_step_up_no_factor': (l) =>
          l.codedRefusalSensitiveStepUpNoFactor,
      'sensitive_step_up_unavailable': (l) =>
          l.codedRefusalSensitiveStepUpUnavailable,
    };
    for (final entry in cases.entries) {
      expect(codedRefusalCodes, contains(entry.key));
      for (final l in [en, de]) {
        expect(
          localizeCodedRefusal(l, refusal(entry.key)),
          entry.value(l),
          reason: entry.key,
        );
      }
      expect(entry.value(de), isNot(entry.value(en)), reason: entry.key);
    }
  });

  test('an erasure that met a report being sent is stated (§888)', () {
    expect(codedRefusalCodes, contains('erasure_report_being_sent'));
    final said = {
      for (final l in [
        en,
        de,
        AppLocalizationsEs(),
        AppLocalizationsFr(),
        AppLocalizationsJa(),
        AppLocalizationsPt(),
        AppLocalizationsPtBr(),
      ])
        localizeCodedRefusal(l, refusal('erasure_report_being_sent')),
    };
    expect(said, isNot(contains(null)));
    expect(said, hasLength(7));
  });

  group('open records still name the person (§754)', () {
    final everyLanguage = [
      en,
      de,
      AppLocalizationsEs(),
      AppLocalizationsFr(),
      AppLocalizationsJa(),
      AppLocalizationsPt(),
      AppLocalizationsPtBr(),
    ];

    test('the erase and delete refusals count each kind, in server order', () {
      final holds = {
        // Sent out of order: the sentence follows the server's own.
        'open_payment_runs': 1,
        'open_invoices': 2,
      };
      expect(
        localizeCodedRefusal(
          en,
          refusal('erasure_open_records', {'holds': holds}),
        ),
        "This person can't be erased yet. Open records still name them: "
        '2 unpaid invoices they entered, changed or approved; '
        '1 unfinished payment run they created. Deactivate them now, which '
        'ends their access, and erase them once those records are settled.',
      );
      expect(
        localizeCodedRefusal(
          en,
          refusal('user_delete_open_records', {'holds': holds}),
        ),
        "This person can't be deleted yet. Open records still name them: "
        '2 unpaid invoices they entered, changed or approved; '
        '1 unfinished payment run they created. Deactivate them instead, '
        'which ends their access and keeps their history, and delete them '
        'once those records are settled.',
      );
      for (final l in everyLanguage) {
        final parts =
            '${l.codedRefusalOpenRecordsInvoices(2)}; '
            '${l.codedRefusalOpenRecordsPaymentRuns(1)}';
        expect(
          localizeCodedRefusal(
            l,
            refusal('erasure_open_records', {'holds': holds}),
          ),
          l.codedRefusalErasureOpenRecords(parts),
          reason: l.localeName,
        );
        expect(
          localizeCodedRefusal(
            l,
            refusal('user_delete_open_records', {'holds': holds}),
          ),
          l.codedRefusalUserDeleteOpenRecords(parts),
          reason: l.localeName,
        );
      }
    });

    test('every kind the backend counts is stated in every language', () {
      // Read from the backend, so a kind added there fails here naming it.
      final source = File(
        '../backend/app/services/segregation_holds.py',
      ).readAsStringSync();
      final values = {
        for (final m in RegExp(
          r'^(KIND_\w+) = "(\w+)"$',
          multiLine: true,
        ).allMatches(source))
          m.group(1)!: m.group(2)!,
      };
      final reported = RegExp(
        r'^KINDS: tuple\[str, \.\.\.\] = \(([^)]*)\)',
        multiLine: true,
      ).firstMatch(source)!.group(1)!;
      final kinds = [
        for (final m in RegExp(r'KIND_\w+').allMatches(reported))
          values[m.group(0)!]!,
      ];
      expect(kinds, contains('open_invoices'));
      for (final kind in kinds) {
        for (final l in everyLanguage) {
          final reason = '$kind in ${l.localeName}';
          for (final count in [1, 3]) {
            final said = localizeCodedRefusal(
              l,
              refusal('erasure_open_records', {
                'holds': {kind: count},
              }),
            );
            expect(
              said,
              isNot(l.codedRefusalErasureOpenRecordsNoList),
              reason: reason,
            );
            expect(said, contains('$count'), reason: reason);
          }
        }
      }
    });

    test('with no kind it knows, the way out is still stated', () {
      for (final l in everyLanguage) {
        for (final params in <Map<String, dynamic>>[
          {},
          {'holds': <String, dynamic>{}},
          {'holds': 'many'},
          {
            'holds': {'open_something_else': 4, 'open_invoices': 0},
          },
          {
            'holds': {'open_invoices': '2'},
          },
        ]) {
          expect(
            localizeCodedRefusal(l, refusal('erasure_open_records', params)),
            l.codedRefusalErasureOpenRecordsNoList,
            reason: '$params',
          );
          expect(
            localizeCodedRefusal(
              l,
              refusal('user_delete_open_records', params),
            ),
            l.codedRefusalUserDeleteOpenRecordsNoList,
            reason: '$params',
          );
        }
      }
    });

    test('the leave refusal sends the person to an admin', () {
      for (final l in everyLanguage) {
        expect(
          localizeCodedRefusal(
            l,
            refusal('membership_leave_open_records', {
              'holds': {'open_invoices': 1},
            }),
          ),
          l.codedRefusalMembershipLeaveOpenRecords,
          reason: l.localeName,
        );
      }
      expect(
        en.codedRefusalMembershipLeaveOpenRecords,
        contains('Ask an admin'),
      );
    });

    test('each sentence is translated', () {
      final sentences = <String Function(dynamic)>[
        (l) => l.codedRefusalErasureOpenRecordsNoList,
        (l) => l.codedRefusalUserDeleteOpenRecordsNoList,
        (l) => l.codedRefusalMembershipLeaveOpenRecords,
      ];
      for (final sentence in sentences) {
        expect(
          everyLanguage.map(sentence).toSet(),
          hasLength(everyLanguage.length),
        );
      }
    });
  });

  test('a payment held for compliance review is named in a refusal', () {
    // `external_payment_payment_live` names the live payment's status; a
    // hold used to have no label, so the sentence fell back to English.
    expect(
      localizeCodedRefusal(
        de,
        refusal('external_payment_payment_live', {
          'payment_status': 'pending_compliance',
        }),
      ),
      de.codedRefusalExternalPaymentPaymentLive(
        de.paymentStatusPendingCompliance,
      ),
    );
  });

  // Recording a payment's US-dollar figure for the 1099
  // (`services/payment_usd_figure`, backend decisions §901, §908): the form's
  // refusals and the History row's verdict.
  group('US-dollar figure refusals', () {
    test('every code is stated, in the reader\'s language', () {
      final cases = <String, Map<String, dynamic>>{
        'payment_usd_figure_not_completed': {},
        'payment_usd_figure_established': {'basis': 'source_amount'},
        'payment_usd_figure_as_of_future': {},
        'payment_usd_figure_as_of_out_of_range': {
          'earliest': '2026-01-01',
          'latest': '2027-12-31',
        },
        'payment_usd_figure_year_filed': {'tax_year': 2026},
        'payment_usd_figure_filing_in_progress': {'tax_year': 2026},
        'payment_usd_figure_implausible': {
          'expected_amount': '10843.00',
          'rate': '1.0843',
          'rate_as_of': '2026-07-01',
        },
      };
      for (final entry in cases.entries) {
        expect(codedRefusalCodes, contains(entry.key));
        final english = localizeCodedRefusal(
          en,
          refusal(entry.key, entry.value),
        );
        final german = localizeCodedRefusal(
          de,
          refusal(entry.key, entry.value),
        );
        expect(english, isNotNull, reason: entry.key);
        expect(english, isNot('server english'));
        expect(german, isNot(english), reason: entry.key);
      }
    });

    test('an established figure is named by its basis', () {
      String? of(Map<String, dynamic> params) => localizeCodedRefusal(
        en,
        refusal('payment_usd_figure_established', params),
      );
      expect(
        of({'basis': 'source_amount'}),
        en.codedRefusalUsdFigureEstablishedSourceAmount,
      );
      expect(
        of({'basis': 'invoice_currency'}),
        en.codedRefusalUsdFigureEstablishedInvoiceCurrency,
      );
      // A basis this build does not know names neither.
      expect(of({'basis': 'newer'}), en.codedRefusalUsdFigureEstablished);
    });

    test('the implausible question states the expected figure in dollars, the '
        'rate as sent and the day', () {
      final text = localizeCodedRefusal(
        en,
        refusal('payment_usd_figure_implausible', {
          'expected_amount': '10843.00',
          'rate': '1.0843',
          'rate_as_of': '2026-07-01',
        }),
      );
      expect(text, contains(r'$10,843.00'));
      expect(text, contains('1.0843'));
      expect(text, contains('2026'));
    });

    test('with a figure missing it still asks, without a blank', () {
      expect(
        localizeCodedRefusal(
          en,
          refusal('payment_usd_figure_implausible', {'rate': '1.0843'}),
        ),
        en.codedRefusalUsdFigureImplausibleNoFigures,
      );
    });

    test('a window or a year that is malformed states nothing', () {
      expect(
        localizeCodedRefusal(
          en,
          refusal('payment_usd_figure_as_of_out_of_range', {
            'earliest': 'soon',
            'latest': '2027-12-31',
          }),
        ),
        isNull,
      );
      expect(
        localizeCodedRefusal(
          en,
          refusal('payment_usd_figure_year_filed', {'tax_year': '2026'}),
        ),
        isNull,
      );
    });
  });
}
