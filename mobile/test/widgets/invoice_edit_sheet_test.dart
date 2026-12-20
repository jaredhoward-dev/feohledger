import 'package:material_ui/material_ui.dart';
import 'package:flutter_test/flutter_test.dart';

import 'package:feohledger_mobile/l10n/app_localizations_delegates.dart';
import 'package:feohledger_mobile/l10n/gen/app_localizations.dart';
import 'package:feohledger_mobile/models/action_verdict.dart';
import 'package:feohledger_mobile/models/invoice.dart';
import 'package:feohledger_mobile/widgets/invoice_edit_sheet.dart';

// Regression guard for the financial freeze on the invoice edit sheet.
//
// The backend refuses a PATCH that carries ANY of `_FINANCIAL_FIELDS` once the
// invoice is financially locked (`models/invoice_status.financially_locked`:
// `approved` or later, or a failed ERP push after approval — decisions §370) —
// and it refuses the WHOLE request, so a combined description + amount edit
// used to 409 and silently lose the description as well. The sheet renders the
// frozen fields read-only and omits them from the diff, from the server's own
// `financially_locked` verdict rather than a status list.

Invoice _invoice(
  InvoiceStatus status, {
  required bool locked,
  bool paid = false,
  String currency = 'USD',
  double amount = 1500,
}) =>
    Invoice(
      id: 'inv-1',
      invoiceNumber: 'INV-001',
      vendorName: 'Acme Supplies',
      amount: amount,
      currency: currency,
      status: status,
      description: 'Original description',
      poNumber: 'PO-1',
      glAccount: '6000',
      createdAt: DateTime(2026, 1, 1),
      financiallyLocked: locked,
      hasPayment: paid,
    );

final _recallAllowed = ActionVerdict.fromVerdicts(
  const {'recall_approval': null},
  'recall_approval',
);

const _lockedNotice =
    'Approved — the payee, amount, invoice number and PO number are frozen.';

ActionVerdict _recallRefused(String code, [Map<String, dynamic>? params]) =>
    ActionVerdict.fromVerdicts({
      'recall_approval': {
        'code': code,
        'message': 'server sentence',
        'params': ?params,
      },
    }, 'recall_approval');

/// Opens the sheet the way the detail screen does. Returns a reader for
/// whatever `showInvoiceEditSheet` pops, so the assertions run against the real
/// result rather than a re-implementation of the diff.
Future<InvoiceEditResult? Function()> _openSheet(
  WidgetTester tester,
  Invoice inv, {
  ActionVerdict recall = ActionVerdict.unanswered,
}) async {
  InvoiceEditResult? popped;
  await tester.pumpWidget(MaterialApp(
    localizationsDelegates: appLocalizationsDelegates,
    supportedLocales: AppLocalizations.supportedLocales,
    home: Builder(
      builder: (context) => Scaffold(
        body: Center(
          child: ElevatedButton(
            onPressed: () async {
              popped = await showInvoiceEditSheet(context, inv, recall: recall);
            },
            child: const Text('open'),
          ),
        ),
      ),
    ),
  ));
  await tester.tap(find.text('open'));
  await tester.pumpAndSettle();
  return () => popped;
}

/// The `TextField` behind the `TextFormField` carrying [label].
TextField _fieldFor(WidgetTester tester, String label) =>
    tester.widget<TextField>(
      find.ancestor(of: find.text(label), matching: find.byType(TextField)),
    );

Future<void> _enterInto(
  WidgetTester tester,
  String label,
  String value,
) async {
  final field = find.ancestor(
    of: find.text(label),
    matching: find.byType(TextFormField),
  );
  await tester.ensureVisible(field);
  await tester.enterText(field, value);
  await tester.pump();
}

Future<void> _tapButton(WidgetTester tester, String label) async {
  final button = find.text(label);
  await tester.ensureVisible(button);
  await tester.tap(button);
  await tester.pumpAndSettle();
}

void main() {
  // decisions §838: the amount field takes the decimal places of the
  // invoice's own currency, through `utils/money_input.dart`.
  group('amount places follow the invoice currency', () {
    testWidgets('a dinar invoice takes fils and sends them exactly',
        (tester) async {
      final result = await _openSheet(
        tester,
        _invoice(InvoiceStatus.readyForReview, locked: false, currency: 'KWD'),
      );

      await _enterInto(tester, 'Amount', '1600.125');
      await _tapButton(tester, 'Save');

      expect(result(), {'amount': '1600.125'});
    });

    testWidgets('a dollar invoice refuses a third decimal as it is typed',
        (tester) async {
      final result = await _openSheet(
        tester,
        _invoice(InvoiceStatus.readyForReview, locked: false),
      );

      await _enterInto(tester, 'Amount', '1600.12');
      // The third place is refused: the field keeps what it held.
      await _enterInto(tester, 'Amount', '1600.125');
      expect(_fieldFor(tester, 'Amount').controller!.text, '1600.12');
      await _tapButton(tester, 'Save');

      expect(result(), {'amount': '1600.12'});
    });

    testWidgets('a fourth decimal is refused in a dinar field too',
        (tester) async {
      await _openSheet(
        tester,
        _invoice(InvoiceStatus.readyForReview, locked: false, currency: 'BHD'),
      );

      await _enterInto(tester, 'Amount', '7.125');
      await _enterInto(tester, 'Amount', '7.1255');
      expect(_fieldFor(tester, 'Amount').controller!.text, '7.125');
    });

    testWidgets(
        'an amount held with more places than its currency does not block '
        'another edit', (tester) async {
      final result = await _openSheet(
        tester,
        _invoice(
          InvoiceStatus.readyForReview,
          locked: false,
          amount: 10.125,
        ),
      );

      await _enterInto(tester, 'Description', 'Updated description');
      await _tapButton(tester, 'Save');

      expect(result(), {'description': 'Updated description'});
    });
  });

  group('unlocked invoice', () {
    testWidgets('amount and vendor stay editable and ride the diff',
        (tester) async {
      final result = await _openSheet(
        tester,
        _invoice(InvoiceStatus.readyForReview, locked: false),
      );

      expect(_fieldFor(tester, 'Amount').readOnly, isFalse);
      expect(_fieldFor(tester, 'Vendor').readOnly, isFalse);
      expect(find.text('Frozen after approval'), findsNothing);

      await _enterInto(tester, 'Amount', '1600.50');
      await _enterInto(tester, 'Description', 'Updated description');
      await _tapButton(tester, 'Save');

      expect(result(), {
        // Money crosses the wire as a string-Decimal, never a float.
        'amount': '1600.50',
        'description': 'Updated description',
      });
    });
  });

  // Backend decisions §857, §863: an invoice with a payment row keeps its
  // vendor and amount even back in review after a recalled approval; GL
  // coding and the description stay editable.
  group('invoice with a payment on record', () {
    testWidgets('freezes the vendor and amount with a reason, the rest open',
        (tester) async {
      await _openSheet(
        tester,
        _invoice(InvoiceStatus.readyForReview, locked: false, paid: true),
      );

      expect(_fieldFor(tester, 'Amount').readOnly, isTrue);
      expect(_fieldFor(tester, 'Vendor').readOnly, isTrue);
      expect(_fieldFor(tester, 'Invoice #').readOnly, isFalse);
      expect(_fieldFor(tester, 'GL Account').readOnly, isFalse);
      expect(_fieldFor(tester, 'Description').readOnly, isFalse);
      expect(find.text('Frozen: a payment is on record'), findsNWidgets(2));
      expect(find.text('Frozen after approval'), findsNothing);
      expect(
        find.byKey(const ValueKey('invoice-edit-paid-notice')),
        findsOneWidget,
      );
      expect(
        find.byKey(const ValueKey('invoice-edit-locked-notice')),
        findsNothing,
      );
    });

    testWidgets('a GL and description edit saves without the frozen fields',
        (tester) async {
      final result = await _openSheet(
        tester,
        _invoice(InvoiceStatus.readyForReview, locked: false, paid: true),
      );

      await _enterInto(tester, 'GL Account', '6100');
      await _enterInto(tester, 'Description', 'Re-coded');
      await _tapButton(tester, 'Save');

      expect(result(), {'gl_account': '6100', 'description': 'Re-coded'});
    });

    testWidgets('the approval lock speaks for itself when both hold',
        (tester) async {
      await _openSheet(
        tester,
        _invoice(InvoiceStatus.approved, locked: true, paid: true),
      );

      expect(
        find.byKey(const ValueKey('invoice-edit-locked-notice')),
        findsOneWidget,
      );
      expect(
        find.byKey(const ValueKey('invoice-edit-paid-notice')),
        findsNothing,
      );
    });

    test('stripPaidFields keeps the invoice number, PO, GL and description',
        () {
      expect(
        stripPaidFields({
          'vendor': 'Other',
          'amount': '1.00',
          'currency': 'EUR',
          'payment_method': 'wire',
          'remit_to_address': 'x',
          'invoice_number': 'INV-2',
          'po_number': 'PO-2',
          'gl_account': '6100',
          'description': 'd',
        }),
        {
          'invoice_number': 'INV-2',
          'po_number': 'PO-2',
          'gl_account': '6100',
          'description': 'd',
        },
      );
    });
  });

  group('financially locked invoice', () {
    testWidgets('renders the money + payee fields read-only with a reason',
        (tester) async {
      await _openSheet(
        tester,
        _invoice(InvoiceStatus.approved, locked: true),
        recall: _recallAllowed,
      );

      expect(_fieldFor(tester, 'Amount').readOnly, isTrue);
      expect(_fieldFor(tester, 'Vendor').readOnly, isTrue);
      // The invoice number is frozen too: it is the duplicate-check key, the
      // ERP bill reference and the remittance number, so renaming it after
      // approval could dodge a later duplicate flag (backend decisions §621).
      expect(_fieldFor(tester, 'Invoice #').readOnly, isTrue);
      // So is the PO number: it is what PO matching resolves the purchase
      // order by, so re-pointing it moves the invoice onto receipts the
      // approver never saw (backend `_FINANCIAL_FIELDS`).
      expect(_fieldFor(tester, 'PO Number').readOnly, isTrue);
      // Non-financial fields are untouched — an approved invoice may still have
      // its GL coding / notes corrected.
      expect(_fieldFor(tester, 'Description').readOnly, isFalse);
      expect(_fieldFor(tester, 'GL Account').readOnly, isFalse);

      // The reviewer is told why, and how to change it: the exit the server
      // says is open (recall the approval, backend decisions §374), not a
      // rejection the server refuses on an approved invoice.
      expect(
        find.textContaining('recall the approval, correct the invoice'),
        findsOneWidget,
      );
      expect(find.textContaining('reject'), findsNothing);
      // One helper per frozen field: vendor, invoice number, amount, PO number.
      expect(find.text('Frozen after approval'), findsNWidgets(4));
      // The frozen value stays legible — read-only, not hidden.
      expect(find.text('1500'), findsOneWidget);
      expect(find.text('Acme Supplies'), findsOneWidget);
    });

    testWidgets('a non-financial edit still goes through', (tester) async {
      final result = await _openSheet(tester, _invoice(InvoiceStatus.approved, locked: true));

      await _enterInto(tester, 'Description', 'Corrected coding note');
      await _enterInto(tester, 'GL Account', '6100');
      await _tapButton(tester, 'Save');

      final changes = result();
      expect(changes, {
        'description': 'Corrected coding note',
        'gl_account': '6100',
      });
      for (final field in kFinancialInvoiceFields) {
        expect(changes!.containsKey(field), isFalse, reason: field);
      }
    });

    testWidgets('every post-approval status locks the same way',
        (tester) async {
      for (final status in [
        InvoiceStatus.approved,
        InvoiceStatus.sendingToErp,
        InvoiceStatus.paid,
        InvoiceStatus.done,
        // An approved invoice whose ERP push failed (decisions §370).
        InvoiceStatus.failed,
      ]) {
        await _openSheet(tester, _invoice(status, locked: true));
        expect(
          _fieldFor(tester, 'Amount').readOnly,
          isTrue,
          reason: status.value,
        );
        expect(
          _fieldFor(tester, 'Vendor').readOnly,
          isTrue,
          reason: status.value,
        );
        // Close it before the next iteration re-opens over the same navigator.
        await _tapButton(tester, 'Cancel');
      }
    });
  });

  group('the verdict, not the status, decides', () {
    testWidgets('a failed extraction (never approved) stays editable',
        (tester) async {
      final result = await _openSheet(
        tester,
        _invoice(InvoiceStatus.failed, locked: false),
      );

      expect(_fieldFor(tester, 'Amount').readOnly, isFalse);
      expect(find.text('Frozen after approval'), findsNothing);
      await _enterInto(tester, 'Amount', '1499.99');
      await _tapButton(tester, 'Save');
      expect(result(), {'amount': '1499.99'});
    });

    testWidgets('a failed ERP push after approval strips the money fields',
        (tester) async {
      final result = await _openSheet(
        tester,
        _invoice(InvoiceStatus.failed, locked: true),
      );

      expect(_fieldFor(tester, 'Amount').readOnly, isTrue);
      await _enterInto(tester, 'Description', 'Retry note');
      await _tapButton(tester, 'Save');
      expect(result(), {'description': 'Retry note'});
    });
  });

  // The lock notice names the way out only when the server's
  // `recall_approval` verdict says it is open: from `sent_to_erp` on the
  // recall is always refused, and telling the reader to recall there sent
  // them to a button that does not exist (backend decisions §374).
  group('the lock notice follows the recall verdict', () {
    String notice(WidgetTester tester) => tester
        .widget<Text>(find.byKey(const ValueKey('invoice-edit-locked-notice')))
        .data!;

    testWidgets('past the recall: the plain freeze sentence', (tester) async {
      await _openSheet(
        tester,
        _invoice(InvoiceStatus.sentToErp, locked: true),
        recall: _recallRefused('invoice_not_recallable'),
      );
      expect(notice(tester), _lockedNotice);
    });

    testWidgets('no verdict: the plain freeze sentence', (tester) async {
      await _openSheet(tester, _invoice(InvoiceStatus.done, locked: true));
      expect(notice(tester), _lockedNotice);
    });

    testWidgets('a role that cannot recall: the plain freeze sentence',
        (tester) async {
      await _openSheet(
        tester,
        _invoice(InvoiceStatus.approved, locked: true),
        recall: _recallRefused('role_not_permitted'),
      );
      expect(notice(tester), _lockedNotice);
    });

    testWidgets('recall allowed: names the recall', (tester) async {
      await _openSheet(
        tester,
        _invoice(InvoiceStatus.approved, locked: true),
        recall: _recallAllowed,
      );
      expect(
        notice(tester),
        'Approved — the payee, amount, invoice number and PO number are frozen. To change '
        'them, recall the approval, correct the invoice, then have it approved '
        'again.',
      );
    });

    testWidgets('recall refused by the ERP: says to correct it in the ERP',
        (tester) async {
      await _openSheet(
        tester,
        _invoice(InvoiceStatus.failed, locked: true),
        recall: _recallRefused('invoice_recall_in_erp'),
      );
      expect(
        notice(tester),
        'Approved — the payee, amount, invoice number and PO number are frozen. The accounting system may '
        'already hold a bill for this invoice, and a bill there can be paid '
        'there. Void that bill first, from this invoice or in the accounting system; then its '
        'approval can be recalled.',
      );
      expect(notice(tester), isNot(contains('To change them')));
    });

    testWidgets('recall refused by a live payment: names the rail',
        (tester) async {
      await _openSheet(
        tester,
        _invoice(InvoiceStatus.approved, locked: true),
        recall: _recallRefused('invoice_recall_claimed', {'claim': 'payment'}),
      );
      expect(notice(tester), contains('it has a live payment'));
      expect(notice(tester), isNot(contains('To change them')));
    });
  });
}
