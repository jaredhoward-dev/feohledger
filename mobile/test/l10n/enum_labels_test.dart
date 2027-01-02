// The localized enum names in `lib/l10n/enum_labels.dart` — the only place a
// model enum becomes reader-facing text, now that the models' English `label`
// getters are gone. The switches are exhaustive, so a missing value fails to
// compile; these pin the English wording the getters used to carry and prove
// each name is translated rather than echoed.
import 'dart:io';

import 'package:flutter/widgets.dart' show Locale;
import 'package:flutter_test/flutter_test.dart';

import 'package:feohledger_mobile/l10n/enum_labels.dart';
import 'package:feohledger_mobile/l10n/gen/app_localizations.dart';
import 'package:feohledger_mobile/models/contract.dart';
import 'package:feohledger_mobile/models/exception.dart';
import 'package:feohledger_mobile/models/invoice.dart';
import 'package:feohledger_mobile/models/payment.dart';
import 'package:feohledger_mobile/models/vendor.dart';

void main() {
  final en = lookupAppLocalizations(const Locale('en'));
  final ja = lookupAppLocalizations(const Locale('ja'));

  test('English names keep the wording the model getters carried', () {
    expect(invoiceStatusLabel(en, InvoiceStatus.readyForReview),
        'Ready for Review');
    expect(invoiceStatusLabel(en, InvoiceStatus.paymentScheduled),
        'Payment Scheduled');
    expect(paymentMethodLabel(en, PaymentMethod.ach), 'ACH');
    expect(paymentMethodLabel(en, PaymentMethod.virtualCard), 'Virtual Card');
    expect(vendorStatusLabel(en, VendorStatus.active), 'Active');
    expect(vendorStatusLabel(en, VendorStatus.unverified), 'Unverified');
    expect(vendorSourceLabel(en, 'erp_sync'), 'ERP');
    expect(vendorSourceLabel(en, 'manual'), 'Manual');
  });

  test('a vendor source or notification event this build does not know is '
      'named generically, never echoed raw', () {
    expect(vendorSourceLabel(en, 'csv_import'), 'Other source');
    expect(notificationEventLabel(en, 'brand_new_event'),
        isNot(contains('brand_new_event')));
  });

  test('the ERP bill flag notice has its own name, translated', () {
    expect(notificationEventLabel(en, 'erp_bill_flagged'),
        'Flag on a bill already in the accounting system');
    expect(notificationEventLabel(en, 'erp_bill_flagged'),
        isNot(notificationEventLabel(en, 'brand_new_event')));
    expect(notificationEventLabel(ja, 'erp_bill_flagged'),
        isNot(notificationEventLabel(en, 'erp_bill_flagged')));
  });

  test('the CFO run notices have their own names, translated', () {
    // Backend decisions §674. They used to read as the generic "Notification".
    const events = ['payment_run_awaiting_cfo', 'payment_run_cfo_approved'];
    final generic = notificationEventLabel(en, 'brand_new_event');
    for (final event in events) {
      expect(notificationEventLabel(en, event), isNot(generic));
      final english = notificationEventLabel(en, event);
      expect(notificationEventLabel(ja, event), isNot(english));
    }
    expect(
      notificationEventLabel(en, 'payment_run_awaiting_cfo'),
      'Payment run waiting for CFO approval',
    );
    expect(
      notificationEventLabel(en, 'payment_run_cfo_approved'),
      'CFO approved your payment run',
    );
  });

  test('the undelivered extension email notice has its own name, translated', () {
    // Backend decisions §887.
    const event = 'erasure_extension_undelivered';
    expect(notificationEventLabel(en, event),
        'An extension email did not reach a person');
    expect(notificationEventLabel(ja, event),
        isNot(notificationEventLabel(en, event)));
  });

  test('the partner, erasure-deferral and approval-handover notices have '
      'their own names, translated', () {
    // Backend decisions §679, §866, §868. They used to read as the generic
    // "Notification" on the phone while the web named them.
    expect(notificationEventLabel(en, 'partner_linked'),
        'A partner now manages this workspace');
    expect(notificationEventLabel(en, 'erasure_deferred'),
        "A person's erasure is waiting on open records");
    expect(notificationEventLabel(en, 'approvals_handed_over'),
        'Workflow approvals handed to the owner');
    for (final event in [
      'partner_linked',
      'erasure_deferred',
      'approvals_handed_over',
    ]) {
      expect(notificationEventLabel(ja, event),
          isNot(notificationEventLabel(en, event)),
          reason: event);
    }
  });

  test('every backend notification event has its own name, never the '
      'generic one', () {
    // Read `NOTIFICATION_EVENT_TYPES` off the backend source, as the failure
    // code guard below does, so an event added there without a phone label
    // fails here, naming it.
    final source =
        File('../backend/app/models/notification.py').readAsStringSync();
    final constants = <String, String>{
      for (final m in RegExp(r'^(EVENT_[A-Z_]+) = "([a-z_]+)"', multiLine: true)
          .allMatches(source))
        m.group(1)!: m.group(2)!,
    };
    final block = RegExp(r'NOTIFICATION_EVENT_TYPES = \(([^)]*)\)')
        .firstMatch(source)!
        .group(1)!;
    final events = RegExp(r'EVENT_[A-Z_]+')
        .allMatches(block)
        .map((m) => constants[m.group(0)!]!)
        .toList();
    expect(events, isNotEmpty);
    final generic = notificationEventLabel(en, 'brand_new_event');
    final names = <String>{};
    for (final event in events) {
      final label = notificationEventLabel(en, event);
      expect(label, isNot(generic), reason: '$event has no phone label');
      expect(names.add(label), isTrue, reason: '$event repeats a name');
      expect(notificationEventLabel(ja, event), isNot(label), reason: event);
    }
  });

  test('a payment failure code is stated, an unknown one as "other", none as '
      'nothing', () {
    expect(paymentFailureLabel(en, null), isNull);
    expect(paymentFailureLabel(en, ''), isNull);
    expect(paymentFailureLabel(en, 'voided'), 'Voided');
    expect(
      paymentFailureLabel(en, 'a_code_from_a_newer_server'),
      paymentFailureLabel(en, 'other'),
    );
    // Every known code has its own sentence, translated.
    final english = <String>{};
    for (final code in paymentFailureCodes) {
      final label = paymentFailureLabel(en, code)!;
      expect(english.add(label), isTrue, reason: '$code repeats a sentence');
      expect(paymentFailureLabel(ja, code), isNot(label), reason: code);
    }
  });

  test('the failure codes are exactly the backend vocabulary', () {
    // Read `PAYMENT_FAILURE_CODES` off the backend source so a code added or
    // renamed there fails here, naming it.
    final source = File(
      '../backend/app/services/payment_failure_codes.py',
    ).readAsStringSync();
    final block = RegExp(
      r'PAYMENT_FAILURE_CODES: tuple\[str, \.\.\.\] = \(([^)]*)\)',
    ).firstMatch(source)!.group(1)!;
    final backend = RegExp(r'"([a-z_]+)"')
        .allMatches(block)
        .map((m) => m.group(1)!)
        .toList();
    expect(backend, isNotEmpty);
    expect(paymentFailureCodes, backend);
  });

  test('every status, type and severity is translated, not echoed', () {
    final pairs = <(String, String)>[
      for (final s in InvoiceStatus.values)
        (invoiceStatusLabel(en, s), invoiceStatusLabel(ja, s)),
      for (final s in VendorStatus.values)
        (vendorStatusLabel(en, s), vendorStatusLabel(ja, s)),
      for (final s in ContractStatus.values)
        (contractStatusLabel(en, s), contractStatusLabel(ja, s)),
      // SLA is the one acronym the Japanese catalogue keeps as written.
      for (final t in ContractType.values)
        if (t != ContractType.sla)
          (contractTypeLabel(en, t), contractTypeLabel(ja, t)),
      for (final s in ApExceptionStatus.values)
        (exceptionStatusLabel(en, s), exceptionStatusLabel(ja, s)),
      for (final s in ApExceptionSeverity.values)
        (exceptionSeverityLabel(en, s), exceptionSeverityLabel(ja, s)),
      for (final s in PaymentStatus.values)
        (paymentStatusLabel(en, s), paymentStatusLabel(ja, s)),
    ];
    for (final (english, japanese) in pairs) {
      expect(english, isNotEmpty);
      expect(japanese, isNot(english), reason: '"$english" is untranslated');
    }
  });
}
