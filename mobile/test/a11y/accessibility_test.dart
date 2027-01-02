import 'dart:convert';
import 'dart:ui' show CheckedState, Tristate;

import 'package:flutter/semantics.dart' show SemanticsAction;
import 'package:material_ui/material_ui.dart';
import 'package:flutter_secure_storage/flutter_secure_storage.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';

import 'package:feohledger_mobile/api/api_client.dart';
import 'package:feohledger_mobile/config.dart';
import 'package:feohledger_mobile/l10n/app_localizations_delegates.dart';
import 'package:feohledger_mobile/l10n/enum_labels.dart';
import 'package:feohledger_mobile/l10n/gen/app_localizations.dart';
import 'package:feohledger_mobile/models/audit_entry.dart';
import 'package:feohledger_mobile/models/exception.dart';
import 'package:feohledger_mobile/models/inspection.dart';
import 'package:feohledger_mobile/models/invoice.dart';
import 'package:feohledger_mobile/models/notification.dart';
import 'package:feohledger_mobile/models/payment_queue.dart';
import 'package:feohledger_mobile/models/vendor.dart';
import 'package:feohledger_mobile/screens/adaptive_screen.dart';
import 'package:feohledger_mobile/screens/admin_users_screen.dart';
import 'package:feohledger_mobile/screens/approvals_screen.dart';
import 'package:feohledger_mobile/screens/approvals_tab_screen.dart';
import 'package:feohledger_mobile/screens/cash_flow_screen.dart';
import 'package:feohledger_mobile/screens/org_settings_screen.dart';
import 'package:feohledger_mobile/screens/payment_queue_screen.dart';
import 'package:feohledger_mobile/screens/exception_detail_screen.dart';
import 'package:feohledger_mobile/screens/exceptions_screen.dart';
import 'package:feohledger_mobile/screens/home_screen.dart';
import 'package:feohledger_mobile/screens/inspection_detail_screen.dart';
import 'package:feohledger_mobile/screens/inspections_screen.dart';
import 'package:feohledger_mobile/screens/invoice_detail_screen.dart';
import 'package:feohledger_mobile/screens/invoices_screen.dart';
import 'package:feohledger_mobile/screens/login_screen.dart';
import 'package:feohledger_mobile/screens/more_screen.dart';
import 'package:feohledger_mobile/screens/notifications_screen.dart';
import 'package:feohledger_mobile/screens/workflows_screen.dart';
import 'package:feohledger_mobile/services/offline_store.dart';
import 'package:feohledger_mobile/stores/adaptive_store.dart';
import 'package:feohledger_mobile/stores/app_update_store.dart';
import 'package:feohledger_mobile/stores/admin_user_store.dart';
import 'package:feohledger_mobile/stores/auth_store.dart';
import 'package:feohledger_mobile/stores/cash_flow_store.dart';
import 'package:feohledger_mobile/stores/exception_store.dart';
import 'package:feohledger_mobile/stores/org_settings_store.dart';
import 'package:feohledger_mobile/stores/payment_queue_store.dart';
import 'package:feohledger_mobile/stores/inspection_store.dart';
import 'package:feohledger_mobile/stores/invoice_store.dart';
import 'package:feohledger_mobile/stores/notification_store.dart';
import 'package:feohledger_mobile/stores/workflow_store.dart';
import 'package:feohledger_mobile/stores/workspace_store.dart';
import 'package:feohledger_mobile/widgets/action_row.dart';
import 'package:feohledger_mobile/widgets/activity_timeline.dart';
import 'package:feohledger_mobile/widgets/advanced_search_sheet.dart';
import 'package:feohledger_mobile/widgets/bulk_action_bar.dart';
import 'package:feohledger_mobile/widgets/erp_status_panel.dart';
import 'package:feohledger_mobile/widgets/exception_list_tile.dart';
import 'package:feohledger_mobile/widgets/exception_status_badge.dart';
import 'package:feohledger_mobile/widgets/inspection_list_tile.dart';
import 'package:feohledger_mobile/widgets/inspection_result_badge.dart';
import 'package:feohledger_mobile/widgets/invoice_edit_sheet.dart';
import 'package:feohledger_mobile/widgets/invoice_list_tile.dart';
import 'package:feohledger_mobile/widgets/invoice_warnings_panel.dart';
import 'package:feohledger_mobile/widgets/kpi_card.dart';
import 'package:feohledger_mobile/widgets/notification_bell.dart';
import 'package:feohledger_mobile/widgets/notification_list_tile.dart';
import 'package:feohledger_mobile/widgets/outlined_list_card.dart';
import 'package:feohledger_mobile/widgets/partial_conversion_note.dart';
import 'package:feohledger_mobile/widgets/record_payment_dialog.dart';
import 'package:feohledger_mobile/widgets/status_badge.dart';
import 'package:feohledger_mobile/widgets/total_row.dart';
import 'package:feohledger_mobile/widgets/update_available_banner.dart';
import 'package:feohledger_mobile/widgets/vendor_list_tile.dart';
import 'package:feohledger_mobile/widgets/vendor_status_badge.dart';
import 'package:feohledger_mobile/widgets/workspace_switcher_sheet.dart';
import 'package:feohledger_mobile/widgets/workspace_app_bar.dart';

import '../support/named_tap_targets.dart';

final _en = lookupAppLocalizations(const Locale('en'));

// Regression guard mirroring the web axe pass: every key surface must clear
// Flutter's built-in accessibility guidelines — minimum tap-target size
// (WCAG 2.5.8), labelled tappables (WCAG 4.1.2 / 1.1.1) and text contrast
// (WCAG 1.4.3). Run with `flutter test test/a11y/`.

Widget _host(Widget child) => MaterialApp(
      localizationsDelegates: appLocalizationsDelegates,
      supportedLocales: AppLocalizations.supportedLocales,
      home: Scaffold(body: child),
    );

/// Like [_host] but mounts [screen] as the MaterialApp `home` directly (no extra
/// Scaffold), for full screens that bring their own. Carries the localization
/// delegates so a localized screen's `AppLocalizations.of(context)` resolves.
Widget _screenHost(Widget screen) => MaterialApp(
      localizationsDelegates: appLocalizationsDelegates,
      supportedLocales: AppLocalizations.supportedLocales,
      home: screen,
    );

Invoice _invoice() => Invoice(
      id: 'inv1',
      invoiceNumber: 'INV-001',
      vendorName: 'Acme Supplies',
      amount: 1500,
      currency: 'USD',
      status: InvoiceStatus.readyForReview,
      dueDate: DateTime(2026, 2, 1),
      createdAt: DateTime(2026, 1, 1),
    );

ApException _exception() => ApException(
      id: 'exc1',
      invoiceId: 'inv1',
      invoiceNumber: 'INV-001',
      vendorName: 'Acme Supplies',
      amount: '1500.00',
      exceptionType: 'duplicate',
      typeLabel: 'Duplicate Invoice',
      severity: ApExceptionSeverity.error,
      status: ApExceptionStatus.open,
      createdAt: DateTime(2026, 1, 1),
    );

http.Response _list(List<Map<String, dynamic>> items) => http.Response(
      jsonEncode({'items': items, 'total': items.length}),
      200,
      headers: {'content-type': 'application/json'},
    );

http.Response _wrappedList(List<Map<String, dynamic>> items) => http.Response(
      jsonEncode({'items': items, 'total': items.length, 'page': 1}),
      200,
      headers: {'content-type': 'application/json'},
    );

Map<String, dynamic> _exceptionJson(String id) => {
      'id': id,
      'invoice_id': 'inv-$id',
      'invoice_number': 'INV-$id',
      'vendor_name': 'Acme Corp',
      'amount': 250,
      'exception_type': 'duplicate',
      'type_label': 'Duplicate Invoice',
      'severity': 'error',
      'status': 'open',
      'is_overdue': false,
      'created_at': '2026-01-01T12:00:00',
    };

AppNotification _notification({bool read = false}) => AppNotification(
      id: 'n1',
      eventType: 'invoice_approved',
      entityType: 'invoice',
      entityId: 'inv1',
      title: 'Invoice approved',
      body: 'INV-001 was approved by Demo User',
      readAt: read ? DateTime(2026, 1, 2) : null,
      createdAt: DateTime(2026, 1, 1),
    );

http.Response _notificationPage(List<Map<String, dynamic>> items) =>
    http.Response(
      jsonEncode({
        'items': items,
        'total': items.length,
        'unread': items.where((i) => i['read_at'] == null).length,
        'page': 1,
        'page_size': 20,
      }),
      200,
      headers: {'content-type': 'application/json'},
    );

Map<String, dynamic> _notificationJson(String id) => {
      'id': id,
      'event_type': 'invoice_approved',
      'entity_type': 'invoice',
      'entity_id': 'inv-$id',
      'title': 'Invoice approved',
      'body': 'INV-$id was approved',
      'read_at': null,
      'created_at': '2026-01-01T12:00:00Z',
    };

Map<String, dynamic> _invoiceJson(String id) => {
      'id': id,
      'invoice_number': 'INV-$id',
      'vendor_name': 'Acme Corp',
      'amount': 100,
      'currency': 'USD',
      'status': 'ready_for_review',
      'created_at': '2026-01-01T12:00:00',
    };

Future<void> _pumpUntil(WidgetTester tester, Finder finder) async {
  for (var i = 0; i < 30 && finder.evaluate().isEmpty; i++) {
    await tester.pump(const Duration(milliseconds: 50));
  }
}

void main() {
  group('InvoiceListTile', () {
    testWidgets('meets tap-target, label and contrast guidelines',
        (tester) async {
      final handle = tester.ensureSemantics();
      await tester.pumpWidget(_host(
        InvoiceListTile(invoice: _invoice(), onTap: () {}),
      ));

      await expectLater(tester, meetsGuideline(androidTapTargetGuideline));
      await expectLater(tester, meetsGuideline(iOSTapTargetGuideline));
      await expectLater(tester, meetsGuideline(labeledTapTargetGuideline));
      await expectLater(tester, meetsGuideline(namedTapTargetGuideline));
      await expectLater(tester, meetsGuideline(textContrastGuideline));
      handle.dispose();
    });

    testWidgets('announces a single composed label (vendor, amount, status)',
        (tester) async {
      final handle = tester.ensureSemantics();
      await tester.pumpWidget(_host(
        InvoiceListTile(invoice: _invoice(), onTap: () {}),
      ));
      // The merged announcement leads with vendor + amount, not 5 fragments.
      expect(
        find.bySemanticsLabel(RegExp(r'Acme Supplies.*1,500.*Ready for Review')),
        findsOneWidget,
      );
      handle.dispose();
    });

    testWidgets('selection mode exposes a checked state + keeps tap target',
        (tester) async {
      final handle = tester.ensureSemantics();
      await tester.pumpWidget(_host(
        InvoiceListTile(
          invoice: _invoice(),
          selectionMode: true,
          selected: true,
          onTap: () {},
        ),
      ));

      await expectLater(tester, meetsGuideline(androidTapTargetGuideline));
      await expectLater(tester, meetsGuideline(textContrastGuideline));
      // The merged row label leads with the selection state for the reader.
      expect(
        find.bySemanticsLabel(RegExp(r'Selected.*Acme Supplies')),
        findsOneWidget,
      );
      handle.dispose();
    });
  });

  group('BulkActionBar', () {
    testWidgets('labels the actions and clears contrast',
        (tester) async {
      final handle = tester.ensureSemantics();
      await tester.pumpWidget(_host(
        BulkActionBar(
          selectedCount: 3,
          onExport: () {},
          onStatusChange: () {},
          onDelete: () {},
        ),
      ));

      await expectLater(tester, meetsGuideline(androidTapTargetGuideline));
      await expectLater(tester, meetsGuideline(labeledTapTargetGuideline));
      await expectLater(tester, meetsGuideline(namedTapTargetGuideline));
      await expectLater(tester, meetsGuideline(textContrastGuideline));
      // The count is the selection app bar's title, announced there; the
      // bar itself carries only the actions (issue: "2 sel…" at 360dp).
      expect(find.bySemanticsLabel('3 selected'), findsNothing);
      expect(find.bySemanticsLabel(RegExp('Export')), findsOneWidget);
      handle.dispose();
    });
  });

  group('KpiCard', () {
    testWidgets('meets contrast guideline and merges into one label',
        (tester) async {
      final handle = tester.ensureSemantics();
      await tester.pumpWidget(_host(
        const KpiCard(
          title: 'For Review',
          value: '7',
          subtitle: '3 overdue',
          icon: Icons.rate_review,
        ),
      ));

      await expectLater(tester, meetsGuideline(textContrastGuideline));
      expect(find.bySemanticsLabel('For Review: 7, 3 overdue'), findsOneWidget);
      handle.dispose();
    });

    testWidgets('two cards side by side are two announcements, not one',
        (tester) async {
      // The dashboard lays KPI cards out in Rows inside a ListView. A
      // label-only `Semantics` is not a node boundary, so the two siblings
      // merged into the list item's node, labelled with both cards joined by
      // a newline: a screen reader read "For Review: 7 / Upcoming: 2, $2K" as
      // one item. Outside a list item the bug does not show, hence the
      // ListView.
      final handle = tester.ensureSemantics();
      await tester.pumpWidget(_host(
        ListView(
          children: const [
            Row(
          children: [
            Expanded(
              child: KpiCard(
                title: 'For Review',
                value: '7',
                icon: Icons.rate_review,
              ),
            ),
            Expanded(
              child: KpiCard(
                title: 'Upcoming',
                value: '2',
                subtitle: r'$2K',
                icon: Icons.schedule,
              ),
            ),
          ],
            ),
          ],
        ),
      ));

      expect(find.bySemanticsLabel('For Review: 7'), findsOneWidget);
      expect(find.bySemanticsLabel(r'Upcoming: 2, $2K'), findsOneWidget);
      handle.dispose();
    });
  });

  group('PartialConversionNote', () {
    testWidgets('clears contrast and is announced as its sentence alone',
        (tester) async {
      // The dashboard and cash-flow part-conversion disclosures. Amber-reading
      // brown.shade800 on the scaffold, like the adaptive tab's note — a true
      // orange fails here — and the info glyph is decorative, so the
      // sentence is the whole announcement.
      final handle = tester.ensureSemantics();
      const message = 'Partial: 2 invoices with no exchange rate into EUR, '
          'counted at face value — the bands below mix currencies by that '
          'much.';
      await tester.pumpWidget(_host(const PartialConversionNote(message)));

      await expectLater(tester, meetsGuideline(textContrastGuideline));
      expect(find.bySemanticsLabel(message), findsOneWidget);
      handle.dispose();
    });
  });

  group('Home rows (ActionRow, TotalRow)', () {
    testWidgets('a jump row is one labelled button with a full-size target; '
        'a total row is one announcement; both clear contrast', (tester) async {
      final handle = tester.ensureSemantics();
      var taps = 0;
      await tester.pumpWidget(
        _host(
          ListView(
            padding: const EdgeInsets.all(16),
            children: [
              OutlinedListCard(
                children: [
                  ActionRow(
                    icon: Icons.check_circle_outline,
                    iconColor: Colors.blue.shade800,
                    tint: Colors.blue.shade50,
                    title: '3 invoices to approve',
                    subtitle: 'Waiting for your decision',
                    onTap: () => taps++,
                  ),
                  ActionRow(
                    icon: Icons.schedule,
                    iconColor: Colors.red.shade800,
                    tint: Colors.red.shade50,
                    title: '4 invoices overdue',
                    subtitle: 'Past due and not yet paid',
                    onTap: () => taps++,
                  ),
                ],
              ),
              const SizedBox(height: 16),
              const OutlinedListCard(
                children: [
                  TotalRow(
                    label: 'Overdue',
                    detail: '4 invoices',
                    amounts: [r'$1,480.00', '€200.00'],
                  ),
                ],
              ),
            ],
          ),
        ),
      );

      await expectLater(tester, meetsGuideline(androidTapTargetGuideline));
      await expectLater(tester, meetsGuideline(iOSTapTargetGuideline));
      await expectLater(tester, meetsGuideline(labeledTapTargetGuideline));
      await expectLater(tester, meetsGuideline(namedTapTargetGuideline));
      await expectLater(tester, meetsGuideline(textContrastGuideline));

      final row = find.bySemanticsLabel(
        '3 invoices to approve, Waiting for your decision',
      );
      expect(row, findsOneWidget);
      expect(
        tester.getSemantics(row),
        isSemantics(isButton: true, hasTapAction: true),
      );
      expect(find.bySemanticsLabel('Waiting for your decision'), findsNothing);
      expect(
        find.bySemanticsLabel(r'Overdue, 4 invoices, $1,480.00, €200.00'),
        findsOneWidget,
      );
      expect(
        tester.getSemantics(
          find.bySemanticsLabel(r'Overdue, 4 invoices, $1,480.00, €200.00'),
        ),
        isSemantics(isButton: false, hasTapAction: false),
      );
      handle.dispose();
    });
  });

  group('StatusBadge', () {
    testWidgets('exposes its status as a label and clears contrast',
        (tester) async {
      final handle = tester.ensureSemantics();
      await tester.pumpWidget(_host(
        const StatusBadge(status: InvoiceStatus.pending),
      ));

      await expectLater(tester, meetsGuideline(textContrastGuideline));
      expect(find.bySemanticsLabel('Status: Extracting'), findsOneWidget);
      handle.dispose();
    });

    // The amber/orange/red hues are the worst-case for AA on the pale tint —
    // guard each so a future "make it amber again" regression is caught.
    for (final status in [
      InvoiceStatus.readyForReview, // amber tint
      InvoiceStatus.pending, // orange tint
      InvoiceStatus.rejected, // red tint
      InvoiceStatus.approved, // green tint
    ]) {
      testWidgets('clears contrast for ${status.value}', (tester) async {
        final handle = tester.ensureSemantics();
        await tester.pumpWidget(_host(StatusBadge(status: status)));
        await expectLater(tester, meetsGuideline(textContrastGuideline));
        handle.dispose();
      });
    }
  });

  group('VendorListTile', () {
    Vendor vendor() => Vendor(
          id: 'v1',
          name: 'Acme Supplies',
          code: 'ACME',
          email: 'ap@acme.com',
          status: VendorStatus.unverified,
          source: 'manual',
          invoiceCount: 3,
        );

    testWidgets('meets tap-target, label and contrast guidelines',
        (tester) async {
      final handle = tester.ensureSemantics();
      await tester.pumpWidget(_host(
        VendorListTile(vendor: vendor(), onTap: () {}),
      ));

      await expectLater(tester, meetsGuideline(androidTapTargetGuideline));
      await expectLater(tester, meetsGuideline(iOSTapTargetGuideline));
      await expectLater(tester, meetsGuideline(labeledTapTargetGuideline));
      await expectLater(tester, meetsGuideline(namedTapTargetGuideline));
      await expectLater(tester, meetsGuideline(textContrastGuideline));
      // One merged announcement leads with the vendor name + status.
      expect(
        find.bySemanticsLabel(RegExp(r'Acme Supplies.*Unverified.*invoices')),
        findsOneWidget,
      );
      handle.dispose();
    });
  });

  group('VendorStatusBadge', () {
    // Amber/red are the worst case for AA on the pale tint — guard each.
    for (final status in VendorStatus.values) {
      testWidgets('exposes label and clears contrast for ${status.value}',
          (tester) async {
        final handle = tester.ensureSemantics();
        await tester.pumpWidget(_host(VendorStatusBadge(status: status)));
        await expectLater(tester, meetsGuideline(textContrastGuideline));
        expect(
          find.bySemanticsLabel(
            'Status: ${vendorStatusLabel(_en, status)}',
          ),
          findsOneWidget,
        );
        handle.dispose();
      });
    }
  });

  group('ActivityTimeline', () {
    AuditEntry auditEntry({
      String action = 'invoice.edited',
      Map<String, dynamic>? details = const {
        'changes': {
          'amount': {'old': '100.00', 'new': '250.00'},
        },
      },
    }) =>
        AuditEntry(
          id: 'a1',
          actorId: 'u1',
          actorName: 'Demo User',
          action: action,
          entityType: 'invoice',
          entityId: '1',
          details: details,
          createdAt: DateTime(2026, 1, 2, 10),
        );

    testWidgets('clears contrast and announces one phrase per entry',
        (tester) async {
      final handle = tester.ensureSemantics();
      await tester.pumpWidget(_host(
        ActivityTimeline(entries: [auditEntry()]),
      ));

      await expectLater(tester, meetsGuideline(textContrastGuideline));
      // Each entry merges into a single sensible announcement.
      expect(
        find.bySemanticsLabel(
          RegExp(r'Edited fields by Demo User.*changed from 100.00 to 250.00'),
        ),
        findsOneWidget,
      );
      handle.dispose();
    });
  });

  group('InvoiceEditSheet', () {
    Invoice inv() => Invoice(
          id: '1',
          invoiceNumber: 'INV-001',
          vendorName: 'Acme Supplies',
          amount: 1500,
          currency: 'USD',
          status: InvoiceStatus.readyForReview,
          createdAt: DateTime(2026, 1, 1),
          financiallyLocked: false,
          hasPayment: false,
        );

    testWidgets('meets tap-target, label and contrast guidelines',
        (tester) async {
      final handle = tester.ensureSemantics();
      await tester.pumpWidget(_host(InvoiceEditSheet(invoice: inv())));
      await tester.pump();

      await expectLater(tester, meetsGuideline(androidTapTargetGuideline));
      await expectLater(tester, meetsGuideline(iOSTapTargetGuideline));
      await expectLater(tester, meetsGuideline(labeledTapTargetGuideline));
      await expectLater(tester, meetsGuideline(namedTapTargetGuideline));
      await expectLater(tester, meetsGuideline(textContrastGuideline));
      // The icon-only close + date-clear controls announce their purpose.
      expect(find.bySemanticsLabel('Close edit form'), findsOneWidget);
      handle.dispose();
    });

    testWidgets('the financially-locked variant stays labelled and legible',
        (tester) async {
      final handle = tester.ensureSemantics();
      await tester.pumpWidget(_host(InvoiceEditSheet(
        invoice: Invoice(
          id: '1',
          invoiceNumber: 'INV-001',
          vendorName: 'Acme Supplies',
          amount: 1500,
          currency: 'USD',
          status: InvoiceStatus.approved,
          createdAt: DateTime(2026, 1, 1),
          financiallyLocked: true,
        ),
      )));
      await tester.pump();

      await expectLater(tester, meetsGuideline(androidTapTargetGuideline));
      await expectLater(tester, meetsGuideline(iOSTapTargetGuideline));
      await expectLater(tester, meetsGuideline(labeledTapTargetGuideline));
      await expectLater(tester, meetsGuideline(namedTapTargetGuideline));
      // The lock notice + the per-field helper text must clear AA over the
      // secondary-container tint they sit on.
      await expectLater(tester, meetsGuideline(textContrastGuideline));
      // A read-only field keeps its label (and Flutter marks it read-only for
      // assistive tech), so the reason is announced, not just colour-coded.
      // Vendor, invoice number (frozen since decisions §621), amount and PO
      // number (frozen since decisions §645).
      expect(find.text('Frozen after approval'), findsNWidgets(4));
      handle.dispose();
    });
  });

  group('InvoiceWarningsPanel', () {
    testWidgets('clears contrast and merges each warning into one label',
        (tester) async {
      final handle = tester.ensureSemantics();
      await tester.pumpWidget(_host(
        const InvoiceWarningsPanel(
          warnings: [
            InvoiceWarning(
              type: 'missing_field',
              severity: WarningSeverity.error,
              message: 'Missing vendor name',
            ),
            InvoiceWarning(
              type: 'duplicate',
              severity: WarningSeverity.warning,
              message: 'Duplicate invoice number',
            ),
          ],
          poMatch: PoMatch(
            matchType: '3-way',
            status: 'mismatch',
            variancePct: 12.5,
            withinTolerance: false,
            issues: [CatalogueFinding(message: 'Amount variance')],
          ),
        ),
      ));

      await expectLater(tester, meetsGuideline(textContrastGuideline));
      expect(find.bySemanticsLabel('Error: Missing vendor name'),
          findsOneWidget);
      handle.dispose();
    });
  });

  group('ErpStatusPanel', () {
    Invoice erpInvoice() => Invoice(
          id: 'inv1',
          invoiceNumber: 'INV-001',
          vendorName: 'Acme',
          amount: 100,
          currency: 'USD',
          status: InvoiceStatus.failed,
          createdAt: DateTime(2026, 1, 1),
        );

    testWidgets('clears contrast with an error row', (tester) async {
      final handle = tester.ensureSemantics();
      final info = ErpInfo.fromAuditLog([
        AuditEntry(
          id: 'a1',
          actorName: 'Demo User',
          action: 'invoice.erp_failed',
          details: const {'error': 'Connection refused'},
          createdAt: DateTime(2026, 1, 2),
        ),
      ]);
      await tester.pumpWidget(_host(
        ErpStatusPanel(invoice: erpInvoice(), erpInfo: info),
      ));
      await expectLater(tester, meetsGuideline(textContrastGuideline));
      handle.dispose();
    });
  });

  // "Recall approval" on the detail screen (backend decisions §374): the
  // bottom-bar action an approved invoice offers from the server's
  // `recall_approval` verdict, enabled, and disabled beside its refusal.
  group('InvoiceDetailScreen recall action', () {
    setUpAll(() async {
      OfflineStore.instance.debugUseMemory();
    });

    setUp(() async {
      InvoiceStore.instance.reset();
      FlutterSecureStorage.setMockInitialValues({});
      await OfflineStore.instance.clear();
      ApiClient().debugConfigure();
    });

    http.Response json(Object body) => http.Response(jsonEncode(body), 200,
        headers: {'content-type': 'application/json'});

    for (final (name, verdict) in [
      ('allowed', null),
      (
        'refused with its reason',
        {
          'code': 'invoice_recall_claimed',
          'message': 'server english',
          'params': {'claim': 'payment'},
        },
      ),
    ]) {
      testWidgets('meets tap-target, label and contrast guidelines ($name)',
          (tester) async {
        tester.view.physicalSize = const Size(1200, 2400);
        tester.view.devicePixelRatio = 1.0;
        addTearDown(tester.view.resetPhysicalSize);
        addTearDown(tester.view.resetDevicePixelRatio);

        final handle = tester.ensureSemantics();
        ApiClient().debugConfigure(
          client: MockClient((req) async {
            final path = req.url.path;
            if (path == '/api/auth/login') {
              return json({'access_token': 'tok'});
            }
            if (path.endsWith('/auth/me')) {
              return json({
                'id': 'u1',
                'email': 'demo@acme.com',
                'full_name': 'Demo User',
                'organization_id': 'org1',
                'roles': ['ap_manager'],
              });
            }
            if (path.endsWith('/review-actions')) {
              return json({'recall_approval': verdict});
            }
            if (path.endsWith('/audit-log')) return json(<Object>[]);
            if (path == '/api/invoices/1') {
              return json({
                ..._invoiceJson('1'),
                'status': 'approved',
                'approved_by': 'Some Approver',
              });
            }
            return http.Response('not found', 404);
          }),
        );
        await AuthStore.instance.login('demo@acme.com', 'demo', 'acme');

        await tester.pumpWidget(
          _screenHost(const InvoiceDetailScreen(invoiceId: '1')),
        );
        await _pumpUntil(tester, find.text('Recall approval'));
        expect(find.text('Recall approval'), findsOneWidget);

        await expectLater(tester, meetsGuideline(androidTapTargetGuideline));
        await expectLater(tester, meetsGuideline(iOSTapTargetGuideline));
        await expectLater(tester, meetsGuideline(labeledTapTargetGuideline));
        await expectLater(tester, meetsGuideline(namedTapTargetGuideline));
        await expectLater(tester, meetsGuideline(textContrastGuideline));
        handle.dispose();
      });
    }
  });

  group('InvoiceDetailScreen review actions', () {
    setUpAll(() async {
      OfflineStore.instance.debugUseMemory();
    });

    setUp(() async {
      InvoiceStore.instance.reset();
      FlutterSecureStorage.setMockInitialValues({});
      await OfflineStore.instance.clear();
      ApiClient().debugConfigure();
    });

    http.Response json(Object body) => http.Response(jsonEncode(body), 200,
        headers: {'content-type': 'application/json'});

    // An invoice in review, Approve allowed (the filled green button with its
    // white label) and Approve refused (disabled, its reason beside it, and
    // Reject still offered). Both clear contrast: the full-saturation green
    // was 2.78:1 under the white label.
    for (final (name, approve) in [
      ('allowed', null),
      (
        'refused with its reason',
        {
          'code': 'approval_segregation',
          'message': 'server english',
          'params': <String, dynamic>{},
        },
      ),
    ]) {
      testWidgets('meets tap-target, label and contrast guidelines ($name)',
          (tester) async {
        tester.view.physicalSize = const Size(1200, 2400);
        tester.view.devicePixelRatio = 1.0;
        addTearDown(tester.view.resetPhysicalSize);
        addTearDown(tester.view.resetDevicePixelRatio);

        final handle = tester.ensureSemantics();
        ApiClient().debugConfigure(
          client: MockClient((req) async {
            final path = req.url.path;
            if (path == '/api/auth/login') {
              return json({'access_token': 'tok'});
            }
            if (path.endsWith('/auth/me')) {
              return json({
                'id': 'u1',
                'email': 'demo@acme.com',
                'full_name': 'Demo User',
                'organization_id': 'org1',
                'roles': ['ap_manager'],
              });
            }
            if (path.endsWith('/review-actions')) {
              return json({'approve': approve, 'reject': null});
            }
            if (path.endsWith('/audit-log')) return json(<Object>[]);
            if (path == '/api/invoices/1') return json(_invoiceJson('1'));
            return http.Response('not found', 404);
          }),
        );
        await AuthStore.instance.login('demo@acme.com', 'demo', 'acme');

        await tester.pumpWidget(
          _screenHost(const InvoiceDetailScreen(invoiceId: '1')),
        );
        await _pumpUntil(tester, find.text('Approve'));
        expect(find.text('Approve'), findsOneWidget);
        expect(find.text('Reject'), findsOneWidget);
        if (approve != null) {
          expect(find.byKey(const ValueKey('review-refusal')), findsOneWidget);
        }

        await expectLater(tester, meetsGuideline(androidTapTargetGuideline));
        await expectLater(tester, meetsGuideline(iOSTapTargetGuideline));
        await expectLater(tester, meetsGuideline(labeledTapTargetGuideline));
        await expectLater(tester, meetsGuideline(namedTapTargetGuideline));
        await expectLater(tester, meetsGuideline(textContrastGuideline));
        // The boundary a screen reader lands on states the button's own
        // state, so a refused Approve is announced (and contrast-exempt) as
        // the inactive control it is, and an offered one is checked in full
        // (decisions §571).
        final approveNode = tester.getSemantics(
          find.byKey(const ValueKey('review-approve-semantics')),
        );
        expect(
          approveNode.flagsCollection.isEnabled,
          approve == null ? Tristate.isTrue : Tristate.isFalse,
        );
        handle.dispose();
      });
    }
  });

  group('AdvancedSearchSheet', () {
    testWidgets('meets tap-target, label and contrast guidelines',
        (tester) async {
      final handle = tester.ensureSemantics();
      await tester.pumpWidget(_host(
        const AdvancedSearchSheet(initial: InvoiceSearchFilters.empty),
      ));
      await tester.pump();

      await expectLater(tester, meetsGuideline(androidTapTargetGuideline));
      await expectLater(tester, meetsGuideline(iOSTapTargetGuideline));
      await expectLater(tester, meetsGuideline(labeledTapTargetGuideline));
      await expectLater(tester, meetsGuideline(namedTapTargetGuideline));
      await expectLater(tester, meetsGuideline(textContrastGuideline));
      // The icon-only close control announces its purpose.
      expect(find.bySemanticsLabel('Close advanced search'), findsOneWidget);
      handle.dispose();
    });
  });

  group('LoginScreen', () {
    setUp(() {
      FlutterSecureStorage.setMockInitialValues({});
      ApiClient().debugConfigure();
    });

    testWidgets('meets tap-target, label and contrast guidelines',
        (tester) async {
      final handle = tester.ensureSemantics();
      await tester.pumpWidget(_host(const LoginScreen()));
      await tester.pump();

      await expectLater(tester, meetsGuideline(androidTapTargetGuideline));
      await expectLater(tester, meetsGuideline(iOSTapTargetGuideline));
      await expectLater(tester, meetsGuideline(labeledTapTargetGuideline));
      await expectLater(tester, meetsGuideline(namedTapTargetGuideline));
      await expectLater(tester, meetsGuideline(textContrastGuideline));
      handle.dispose();
    });

    testWidgets('a sign-in refused for the workspace: the listed workspaces '
        'and the lookup link are labelled, full-size and legible',
        (tester) async {
      AuthStore.instance.reset();
      addTearDown(AuthStore.instance.reset);
      ApiClient().debugConfigure(
        client: MockClient(
          (req) async => http.Response(
            jsonEncode({
              'detail': {
                'code': 'wrong_workspace',
                'message': 'x',
                'params': {
                  'sign_in_url': null,
                  'slug': null,
                  'workspaces': [
                    {
                      'name': 'Acme Corp',
                      'slug': null,
                      'sign_in_url': 'https://acme.example.test/login',
                    },
                    {
                      'name': 'Globex',
                      'slug': 'globex',
                      'sign_in_url': 'https://globex.example.test/login',
                    },
                  ],
                },
              },
            }),
            403,
            headers: {'content-type': 'application/json'},
          ),
        ),
      );
      final handle = tester.ensureSemantics();
      await tester.pumpWidget(_host(const LoginScreen()));
      await tester.enterText(
        find.widgetWithText(TextFormField, 'Workspace'),
        'wrong',
      );
      await tester.enterText(
        find.widgetWithText(TextFormField, 'Email'),
        'pat@example.test',
      );
      await tester.enterText(
        find.widgetWithText(TextFormField, 'Password'),
        'pw',
      );
      await tester.ensureVisible(find.widgetWithText(FilledButton, 'Sign In'));
      await tester.tap(find.widgetWithText(FilledButton, 'Sign In'));
      await tester.pumpAndSettle();

      // One node per workspace: a statement, or a named button with its tap.
      expect(
        find.bySemanticsLabel('Acme Corp, acme.example.test'),
        findsOneWidget,
      );
      expect(
        tester.getSemantics(
          find.bySemanticsLabel('Use Globex, globex.example.test'),
        ),
        isSemantics(isButton: true, hasTapAction: true),
      );
      expect(
        find.bySemanticsLabel('Email me my workspaces, opens the website'),
        findsOneWidget,
      );
      await expectLater(tester, meetsGuideline(androidTapTargetGuideline));
      await expectLater(tester, meetsGuideline(iOSTapTargetGuideline));
      await expectLater(tester, meetsGuideline(labeledTapTargetGuideline));
      await expectLater(tester, meetsGuideline(namedTapTargetGuideline));
      await expectLater(tester, meetsGuideline(textContrastGuideline));
      handle.dispose();
    });

    testWidgets('the password show/hide toggle exposes an accessible label',
        (tester) async {
      final handle = tester.ensureSemantics();
      await tester.pumpWidget(_host(const LoginScreen()));
      await tester.pump();

      // The icon-only visibility toggle must announce its purpose (WCAG 4.1.2).
      expect(find.bySemanticsLabel('Show password'), findsOneWidget);
      // Toggling flips the label so its state is conveyed too.
      // The label is on the tappable node itself, so tapping it toggles.
      await tester.tap(find.bySemanticsLabel('Show password'));
      await tester.pump();
      expect(find.bySemanticsLabel('Hide password'), findsOneWidget);
      handle.dispose();
    });
  });

  group('WorkspaceSwitcherSheet', () {
    setUp(() {
      FlutterSecureStorage.setMockInitialValues({});
      WorkspaceStore.instance.reset();
      ApiClient().debugConfigure(
        client: MockClient(
          (req) async => http.Response(
            jsonEncode([
              {
                'name': 'Acme Corp',
                'slug': 'acme',
                'sign_in_url': 'https://acme.example.test/login',
                'current': true,
                'is_owner': true,
                'role_names': ['admin'],
              },
              {
                'name': 'Globex',
                'slug': 'globex',
                'sign_in_url': 'https://globex.example.test/login',
                'current': false,
                'is_owner': false,
                'role_names': <String>[],
              },
              {
                'name': 'Initech',
                'slug': 'initech',
                'sign_in_url': null,
                'current': false,
                'is_owner': false,
                'role_names': <String>[],
              },
            ]),
            200,
            headers: {'content-type': 'application/json'},
          ),
        ),
      );
    });

    tearDown(WorkspaceStore.instance.reset);

    testWidgets('each workspace is one node with its name, state and tap; '
        'the sheet meets tap-target, label and contrast guidelines',
        (tester) async {
      final handle = tester.ensureSemantics();
      await tester.pumpWidget(_host(const WorkspaceSwitcherSheet()));
      await tester.pumpAndSettle();

      expect(
        tester.getSemantics(
          find.bySemanticsLabel('Acme Corp, Current workspace, admin, Owner'),
        ),
        isSemantics(isSelected: true, hasSelectedState: true),
      );
      expect(
        tester.getSemantics(find.bySemanticsLabel('Switch to Globex')),
        isSemantics(
          isButton: true,
          hasTapAction: true,
          hasEnabledState: true,
          isEnabled: true,
        ),
      );
      // Shown, with the reason, and not offered.
      expect(
        tester
            .getSemantics(find.bySemanticsLabel(RegExp('^Initech, Can’t be')))
            .getSemanticsData()
            .hasAction(SemanticsAction.tap),
        isFalse,
      );
      expect(
        tester.getSemantics(find.bySemanticsLabel('Your workspaces')),
        isSemantics(isHeader: true),
      );

      await expectLater(tester, meetsGuideline(androidTapTargetGuideline));
      await expectLater(tester, meetsGuideline(iOSTapTargetGuideline));
      await expectLater(tester, meetsGuideline(labeledTapTargetGuideline));
      await expectLater(tester, meetsGuideline(namedTapTargetGuideline));
      await expectLater(tester, meetsGuideline(textContrastGuideline));
      handle.dispose();
    });
  });

  group('InvoicesScreen', () {
    setUpAll(() async {
      OfflineStore.instance.debugUseMemory();
    });

    setUp(() async {
      InvoiceStore.instance.reset();
      FlutterSecureStorage.setMockInitialValues({});
      await OfflineStore.instance.clear();
      ApiClient().debugConfigure();
    });

    testWidgets('the capture button and the in-field advanced search are '
        'labelled, full-size and legible',
        (tester) async {
      final handle = tester.ensureSemantics();
      // The action shows to an entry role (capture uploads to
      // POST /api/invoices/upload), so sign in as a clerk.
      ApiClient().debugConfigure(
        client: MockClient((req) async {
          if (req.url.path == '/api/auth/login') {
            return http.Response(jsonEncode({'access_token': 'tok'}), 200,
                headers: {'content-type': 'application/json'});
          }
          if (req.url.path.endsWith('/auth/me')) {
            return http.Response(
                jsonEncode({
                  'id': 'u1',
                  'email': 'demo@acme.com',
                  'full_name': 'Demo User',
                  'organization_id': 'org1',
                  'roles': ['ap_clerk'],
                }),
                200,
                headers: {'content-type': 'application/json'});
          }
          return _list([]);
        }),
      );
      await AuthStore.instance.login('demo@acme.com', 'demo', 'acme');

      await tester.pumpWidget(MaterialApp(
        localizationsDelegates: appLocalizationsDelegates,
        supportedLocales: AppLocalizations.supportedLocales,
        home: const InvoicesScreen(),
      ));
      await tester.pump();

      // Capture: an extended floating button whose visible words are its
      // accessible name.
      final fab = find.byKey(const ValueKey('invoices-capture-fab'));
      expect(find.bySemanticsLabel('Capture invoice'), findsOneWidget);
      expect(tester.getSize(fab).height, greaterThanOrEqualTo(48));
      // Advanced search: an icon-only button inside the search box, labelled
      // for a screen reader and still a 48dp target there.
      final advanced = find.byKey(const ValueKey('invoices-advanced-search'));
      // One node: the name, the tap action and the button role together,
      // and the label is that node's own (the finder lands on it).
      expect(
        tester.getSemantics(find.bySemanticsLabel('Advanced Search')),
        isSemantics(
          label: 'Advanced Search',
          isButton: true,
          hasTapAction: true,
          hasEnabledState: true,
          isEnabled: true,
          isFocusable: true,
        ),
      );
      expect(tester.getSize(advanced).width, greaterThanOrEqualTo(48));
      expect(tester.getSize(advanced).height, greaterThanOrEqualTo(48));
      // The whole-screen sweeps that hold here (the search box's own text
      // field is a framework control exempt from the tap-target sweep, as
      // noted for the other in-bar SearchBars).
      await expectLater(tester, meetsGuideline(labeledTapTargetGuideline));
      await expectLater(tester, meetsGuideline(namedTapTargetGuideline));
      await expectLater(tester, meetsGuideline(textContrastGuideline));
      handle.dispose();
    });
  });

  group('ApprovalsScreen', () {
    setUpAll(() async {
      OfflineStore.instance.debugUseMemory();
    });

    setUp(() async {
      InvoiceStore.instance.reset();
      FlutterSecureStorage.setMockInitialValues({});
      await OfflineStore.instance.clear();
      ApiClient().debugConfigure();
    });

    testWidgets('approve/reject affordances meet tap-target + label guidelines',
        (tester) async {
      final handle = tester.ensureSemantics();
      // One row the caller may approve, one refused with its reason beside
      // it — the verdicts the queue's list read carries.
      ApiClient().debugConfigure(
        client: MockClient((req) async => _list([
              {
                ..._invoiceJson('1'),
                'review_actions': {'approve': null, 'reject': null},
              },
              {
                ..._invoiceJson('2'),
                'review_actions': {
                  'approve': {
                    'code': 'approval_segregation',
                    'message': 'server english',
                    'params': <String, dynamic>{},
                  },
                  'reject': null,
                },
              },
            ])),
      );

      await tester.pumpWidget(_screenHost(const ApprovalsScreen()));
      await _pumpUntil(tester, find.byKey(const ValueKey('approve-refusal-2')));
      expect(find.byKey(const ValueKey('approve-refusal-1')), findsNothing);

      await expectLater(tester, meetsGuideline(androidTapTargetGuideline));
      await expectLater(tester, meetsGuideline(iOSTapTargetGuideline));
      await expectLater(tester, meetsGuideline(labeledTapTargetGuideline));
      await expectLater(tester, meetsGuideline(namedTapTargetGuideline));
      await expectLater(tester, meetsGuideline(textContrastGuideline));
      handle.dispose();
    });

    testWidgets('the could-not-check notice clears contrast', (tester) async {
      final handle = tester.ensureSemantics();
      // No `review_actions`: what a cached queue looks like.
      ApiClient().debugConfigure(
        client: MockClient((req) async => _list([_invoiceJson('1')])),
      );

      await tester.pumpWidget(_screenHost(const ApprovalsScreen()));
      await _pumpUntil(
          tester, find.byKey(const ValueKey('review-verdicts-unavailable')));
      expect(find.byKey(const ValueKey('review-verdicts-unavailable')),
          findsOneWidget);

      await expectLater(tester, meetsGuideline(labeledTapTargetGuideline));
      await expectLater(tester, meetsGuideline(namedTapTargetGuideline));
      await expectLater(tester, meetsGuideline(textContrastGuideline));
      handle.dispose();
    });
  });

  group('ExceptionListTile', () {
    testWidgets('meets tap-target, label and contrast guidelines',
        (tester) async {
      final handle = tester.ensureSemantics();
      await tester.pumpWidget(_host(
        ExceptionListTile(exception: _exception(), onTap: () {}),
      ));

      await expectLater(tester, meetsGuideline(androidTapTargetGuideline));
      await expectLater(tester, meetsGuideline(iOSTapTargetGuideline));
      await expectLater(tester, meetsGuideline(labeledTapTargetGuideline));
      await expectLater(tester, meetsGuideline(namedTapTargetGuideline));
      await expectLater(tester, meetsGuideline(textContrastGuideline));
      handle.dispose();
    });

    testWidgets('announces a single composed label (type, invoice, status)',
        (tester) async {
      final handle = tester.ensureSemantics();
      await tester.pumpWidget(_host(
        ExceptionListTile(exception: _exception(), onTap: () {}),
      ));
      expect(
        find.bySemanticsLabel(
          RegExp(r'Duplicate Invoice.*INV-001.*Open'),
        ),
        findsOneWidget,
      );
      handle.dispose();
    });
  });

  group('ExceptionStatusBadge', () {
    // Open (deep-amber) / escalated (red) are the worst-case hues for AA on the
    // pale tint — guard each.
    for (final status in ApExceptionStatus.values) {
      testWidgets('exposes label and clears contrast for ${status.value}',
          (tester) async {
        final handle = tester.ensureSemantics();
        await tester.pumpWidget(_host(ExceptionStatusBadge(status: status)));
        await expectLater(tester, meetsGuideline(textContrastGuideline));
        expect(
          find.bySemanticsLabel('Status: ${exceptionStatusLabel(_en, status)}'),
          findsOneWidget,
        );
        handle.dispose();
      });
    }
  });

  group('ExceptionsScreen', () {
    setUpAll(() async {
      OfflineStore.instance.debugUseMemory();
    });

    setUp(() async {
      ExceptionStore.instance.reset();
      FlutterSecureStorage.setMockInitialValues({});
      await OfflineStore.instance.clear();
      ApiClient().debugConfigure();
      ExceptionStore.instance.setStatusFilter(null);
    });

    testWidgets('the loaded queue meets tap-target + label + contrast',
        (tester) async {
      final handle = tester.ensureSemantics();
      ApiClient().debugConfigure(
        client: MockClient((req) async => _wrappedList([_exceptionJson('1')])),
      );

      await tester.pumpWidget(_host(const ExceptionsScreen()));
      await _pumpUntil(tester, find.byType(ExceptionListTile));

      await expectLater(tester, meetsGuideline(androidTapTargetGuideline));
      await expectLater(tester, meetsGuideline(iOSTapTargetGuideline));
      await expectLater(tester, meetsGuideline(labeledTapTargetGuideline));
      await expectLater(tester, meetsGuideline(namedTapTargetGuideline));
      await expectLater(tester, meetsGuideline(textContrastGuideline));
      handle.dispose();
    });
  });

  group('ExceptionListTile (selection mode)', () {
    testWidgets('a selected row exposes a checked state + keeps its tap target',
        (tester) async {
      final handle = tester.ensureSemantics();
      await tester.pumpWidget(_host(
        ExceptionListTile(
          exception: _exception(),
          selected: true,
          onTap: () {},
          onLongPress: () {},
        ),
      ));

      await expectLater(tester, meetsGuideline(androidTapTargetGuideline));
      await expectLater(tester, meetsGuideline(textContrastGuideline));
      // The merged row label still announces the exception.
      expect(
        find.bySemanticsLabel(RegExp(r'Duplicate Invoice.*Open')),
        findsOneWidget,
      );
      handle.dispose();
    });
  });

  group('ExceptionDetailScreen', () {
    setUp(() async {
      ExceptionStore.instance.reset();
      FlutterSecureStorage.setMockInitialValues({});
      ApiClient().debugConfigure();
    });

    testWidgets('the loaded detail meets tap-target + label + contrast',
        (tester) async {
      // Tall surface so the whole detail list (incl. action buttons) builds.
      tester.view.physicalSize = const Size(1200, 2400);
      tester.view.devicePixelRatio = 1.0;
      addTearDown(tester.view.resetPhysicalSize);
      addTearDown(tester.view.resetDevicePixelRatio);

      final handle = tester.ensureSemantics();
      ApiClient().debugConfigure(
        client: MockClient(
          (req) async => http.Response(
            jsonEncode(_exceptionJson('1')),
            200,
            headers: {'content-type': 'application/json'},
          ),
        ),
      );

      await tester.pumpWidget(
        _host(const ExceptionDetailScreen(exceptionId: '1')),
      );
      await _pumpUntil(tester, find.text('Duplicate Invoice'));

      await expectLater(tester, meetsGuideline(androidTapTargetGuideline));
      await expectLater(tester, meetsGuideline(labeledTapTargetGuideline));
      await expectLater(tester, meetsGuideline(namedTapTargetGuideline));
      await expectLater(tester, meetsGuideline(textContrastGuideline));
      handle.dispose();
    });

    // The ERP report panels: the payment the ERP reported and FeohLedger
    // could not record (`paid_not_recorded`), and a write-back the ERP refused
    // with a coded reason, each rendered under its own key.
    for (final (name, report, key) in [
      (
        'an ERP-reported payment',
        <String, dynamic>{
          'kind': 'paid_not_recorded',
          'erp_type': 'xero',
          'amount': '240.50',
          'amount_currency': 'EUR',
          'reference': 'xero:bill-9',
          'paid_on': '2026-10-30',
          'paid_on_reported': true,
        },
        'exception-erp-payment',
      ),
      (
        'a coded write-back refusal',
        <String, dynamic>{
          'kind': 'payment_writeback_failed',
          'erp_type': 'xero',
          'refusal': {
            'code': 'payments_scope_missing',
            'params': {'provider': 'Xero'},
          },
        },
        'exception-erp-refusal',
      ),
    ]) {
      testWidgets('$name meets tap-target + label + contrast',
          (tester) async {
        tester.view.physicalSize = const Size(1200, 2400);
        tester.view.devicePixelRatio = 1.0;
        addTearDown(tester.view.resetPhysicalSize);
        addTearDown(tester.view.resetDevicePixelRatio);

        final handle = tester.ensureSemantics();
        ApiClient().debugConfigure(
          client: MockClient(
            (req) async => http.Response(
              jsonEncode({
                ..._exceptionJson('1'),
                'exception_type': 'payment_reconciliation',
                'type_label': 'Payment Reconciliation',
                'erp_name': 'Xero',
                'erp_report': report,
              }),
              200,
              headers: {'content-type': 'application/json'},
            ),
          ),
        );

        await tester.pumpWidget(
          _host(const ExceptionDetailScreen(exceptionId: '1')),
        );
        await _pumpUntil(tester, find.byKey(Key(key)));
        expect(find.byKey(Key(key)), findsOneWidget);

        await expectLater(tester, meetsGuideline(androidTapTargetGuideline));
        await expectLater(tester, meetsGuideline(labeledTapTargetGuideline));
        await expectLater(tester, meetsGuideline(namedTapTargetGuideline));
        await expectLater(tester, meetsGuideline(textContrastGuideline));
        handle.dispose();
      });
    }
  });

  group('NotificationListTile', () {
    testWidgets('meets tap-target, label and contrast guidelines',
        (tester) async {
      final handle = tester.ensureSemantics();
      await tester.pumpWidget(_host(
        NotificationListTile(notification: _notification(), onTap: () {}),
      ));

      await expectLater(tester, meetsGuideline(androidTapTargetGuideline));
      await expectLater(tester, meetsGuideline(iOSTapTargetGuideline));
      await expectLater(tester, meetsGuideline(labeledTapTargetGuideline));
      await expectLater(tester, meetsGuideline(namedTapTargetGuideline));
      await expectLater(tester, meetsGuideline(textContrastGuideline));
      handle.dispose();
    });

    testWidgets('announces one merged label leading with unread + event',
        (tester) async {
      final handle = tester.ensureSemantics();
      await tester.pumpWidget(_host(
        NotificationListTile(notification: _notification(), onTap: () {}),
      ));
      expect(
        find.bySemanticsLabel(
          RegExp(r'Unread.*Invoice approved.*was approved'),
        ),
        findsOneWidget,
      );
      handle.dispose();
    });

    testWidgets('a row that opens nothing keeps its mark-read button apart',
        (tester) async {
      final handle = tester.ensureSemantics();
      await tester.pumpWidget(_host(
        NotificationListTile(
          notification: _notification(),
          note: 'Open this in the web app',
          onMarkRead: () {},
        ),
      ));

      final row = find.bySemanticsLabel(
        RegExp(r'^Unread.*Open this in the web app$'),
      );
      expect(row, findsOneWidget);
      expect(tester.getSemantics(row).flagsCollection.isButton, isFalse);
      expect(find.bySemanticsLabel(RegExp(r'^Mark read: ')), findsOneWidget);
      await expectLater(tester, meetsGuideline(androidTapTargetGuideline));
      await expectLater(tester, meetsGuideline(iOSTapTargetGuideline));
      await expectLater(tester, meetsGuideline(labeledTapTargetGuideline));
      await expectLater(tester, meetsGuideline(namedTapTargetGuideline));
      await expectLater(tester, meetsGuideline(textContrastGuideline));
      handle.dispose();
    });

    // A read row must still clear contrast (greyed glyph + muted title).
    testWidgets('a read row clears contrast', (tester) async {
      final handle = tester.ensureSemantics();
      await tester.pumpWidget(_host(
        NotificationListTile(notification: _notification(read: true)),
      ));
      await expectLater(tester, meetsGuideline(textContrastGuideline));
      handle.dispose();
    });
  });

  group('NotificationBell', () {
    setUp(() {
      NotificationStore.instance.reset();
      FlutterSecureStorage.setMockInitialValues({});
      ApiClient().debugConfigure();
    });

    testWidgets('exposes an accessible label including the unread count',
        (tester) async {
      final handle = tester.ensureSemantics();
      // Seed the store with 3 unread so the badge renders.
      ApiClient().debugConfigure(
        client: MockClient((req) async => http.Response(
              jsonEncode({'unread': 3}),
              200,
              headers: {'content-type': 'application/json'},
            )),
      );
      await tester.pumpWidget(_host(const NotificationBell()));
      // Wait on the real rendered signal — the badge label appearing — not the
      // store field, so the ListenableBuilder rebuild that carries the count
      // into the Semantics label is guaranteed flushed before we assert.
      await _pumpUntil(tester, find.bySemanticsLabel('Notifications, 3 unread'));

      await expectLater(tester, meetsGuideline(androidTapTargetGuideline));
      await expectLater(tester, meetsGuideline(iOSTapTargetGuideline));
      await expectLater(tester, meetsGuideline(labeledTapTargetGuideline));
      await expectLater(tester, meetsGuideline(namedTapTargetGuideline));
      expect(find.bySemanticsLabel('Notifications, 3 unread'), findsOneWidget);
      handle.dispose();
    });
  });

  group('NotificationsScreen', () {
    setUpAll(() async {
      OfflineStore.instance.debugUseMemory();
    });

    setUp(() async {
      NotificationStore.instance.reset();
      FlutterSecureStorage.setMockInitialValues({});
      await OfflineStore.instance.clear();
      ApiClient().debugConfigure();
    });

    testWidgets('the loaded center meets tap-target + label + contrast',
        (tester) async {
      final handle = tester.ensureSemantics();
      ApiClient().debugConfigure(
        client: MockClient(
          (req) async => _notificationPage([_notificationJson('1')]),
        ),
      );

      await tester.pumpWidget(_host(const NotificationsScreen()));
      await _pumpUntil(tester, find.byType(NotificationListTile));

      await expectLater(tester, meetsGuideline(androidTapTargetGuideline));
      await expectLater(tester, meetsGuideline(iOSTapTargetGuideline));
      await expectLater(tester, meetsGuideline(labeledTapTargetGuideline));
      await expectLater(tester, meetsGuideline(namedTapTargetGuideline));
      await expectLater(tester, meetsGuideline(textContrastGuideline));
      // The mark-all-read action announces its purpose (WCAG 4.1.2).
      expect(find.bySemanticsLabel('Mark all notifications read'),
          findsOneWidget);
      handle.dispose();
    });
  });

  group('CashFlowScreen', () {
    setUp(() {
      CashFlowStore.instance.reset();
      ApiClient().debugConfigure();
    });

    testWidgets('the loaded forecast (with a breach) meets tap-target + '
        'label + contrast', (tester) async {
      final handle = tester.ensureSemantics();
      ApiClient().debugConfigure(
        client: MockClient((req) async {
          if (req.url.path.endsWith('/analytics/cashflow_forecast')) {
            return http.Response(
              jsonEncode({
                'granularity': 'week',
                'horizon_days': 90,
                'periods': [
                  {
                    'period': '2026-W26',
                    'scheduled_amount': 3000.0,
                    'committed_amount': 2000.0,
                    'pending_amount': 1000.0,
                    'discount_eligible_amount': 0.0,
                    'count': 4,
                  },
                ],
                'totals': {
                  'scheduled_amount': 3000.0,
                  'committed_amount': 2000.0,
                  'pending_amount': 1000.0,
                  'discount_eligible_amount': 0.0,
                  'count': 4,
                  // Non-zero, so the part-conversion note renders in the
                  // sweep below too.
                  'unconverted_count': 1,
                },
              }),
              200,
              headers: {'content-type': 'application/json'},
            );
          }
          // cash_position with a breached period (exercises the red contrast).
          return http.Response(
            jsonEncode({
              'granularity': 'week',
              'horizon_days': 90,
              'opening_balance': 6000.0,
              'opening_balance_source': 'settings',
              'unconverted_count': 1,
              'threshold': 5000.0,
              'periods': [
                {
                  'period': '2026-W26',
                  'opening': 6000.0,
                  'outflow': 4000.0,
                  'inflow': 0.0,
                  'closing': 2000.0,
                  'below_threshold': true,
                },
              ],
              'breaches': [
                {'period': '2026-W26', 'closing': 2000.0, 'shortfall': 3000.0},
              ],
            }),
            200,
            headers: {'content-type': 'application/json'},
          );
        }),
      );

      await tester.pumpWidget(_host(const CashFlowScreen()));
      await _pumpUntil(tester, find.byType(KpiCard));

      await expectLater(tester, meetsGuideline(androidTapTargetGuideline));
      await expectLater(tester, meetsGuideline(iOSTapTargetGuideline));
      await expectLater(tester, meetsGuideline(labeledTapTargetGuideline));
      await expectLater(tester, meetsGuideline(namedTapTargetGuideline));
      // Catches sub-AA red/grey money + alert text (textContrastGuideline is
      // strict — it caught earlier muted-grey defects in this suite).
      await expectLater(tester, meetsGuideline(textContrastGuideline));
      // The low-balance alert exposes one merged announcement (WCAG 1.3.1).
      expect(find.bySemanticsLabel(RegExp('^Low balance alert')),
          findsOneWidget);
      expect(find.byType(PartialConversionNote), findsWidgets);
      handle.dispose();
    });
  });

  group('namedTapTargetGuideline: a dropped selection control', () {
    Widget row({bool? checked, VoidCallback? onTap, bool enabled = true}) =>
        _host(ListView(children: [
          Semantics(
            container: true,
            label: 'Acme Supplies, \$1,500.00, INV-1',
            checked: checked,
            onTap: onTap,
            excludeSemantics: true,
            child: ListTile(
              leading: Checkbox(
                value: false,
                onChanged: enabled ? (_) {} : null,
              ),
              title: const Text('Acme Supplies'),
            ),
          ),
        ]));

    testWidgets('fails a row that hides its checkbox and stands in for none',
        (tester) async {
      final handle = tester.ensureSemantics();
      await tester.pumpWidget(row());
      final result = await namedTapTargetGuideline.evaluate(tester);
      expect(result.passed, isFalse);
      expect(result.reason, contains('Checkbox'));
      handle.dispose();
    });

    testWidgets('fails a row that states the selection but cannot toggle it',
        (tester) async {
      final handle = tester.ensureSemantics();
      await tester.pumpWidget(row(checked: false));
      final result = await namedTapTargetGuideline.evaluate(tester);
      expect(result.passed, isFalse);
      expect(result.reason, contains('no tap action'));
      handle.dispose();
    });

    testWidgets('passes a row carrying checked and the toggle', (tester) async {
      final handle = tester.ensureSemantics();
      await tester.pumpWidget(row(checked: false, onTap: () {}));
      await expectLater(tester, meetsGuideline(namedTapTargetGuideline));
      handle.dispose();
    });

    testWidgets('passes a disabled checkbox whose row states it',
        (tester) async {
      final handle = tester.ensureSemantics();
      await tester.pumpWidget(row(checked: false, enabled: false));
      await expectLater(tester, meetsGuideline(namedTapTargetGuideline));
      handle.dispose();
    });

    testWidgets('fails a picker inside a merged row', (tester) async {
      final handle = tester.ensureSemantics();
      await tester.pumpWidget(_host(Semantics(
        label: 'row',
        excludeSemantics: true,
        child: DropdownButton<int>(
          value: 1,
          items: const [DropdownMenuItem(value: 1, child: Text('One'))],
          onChanged: (_) {},
        ),
      )));
      final result = await namedTapTargetGuideline.evaluate(tester);
      expect(result.passed, isFalse);
      expect(result.reason, contains('DropdownButton'));
      handle.dispose();
    });
  });

  group('PaymentQueueScreen', () {
    setUp(() {
      PaymentQueueStore.instance.reset();
      FlutterSecureStorage.setMockInitialValues({});
      ApiClient().debugConfigure();
    });

    testWidgets(
        'a queue carrying a blocked row + a rail-pinned row meets tap-target + '
        'label + contrast', (tester) async {
      final handle = tester.ensureSemantics();
      ApiClient().debugConfigure(
        client: MockClient((req) async {
          if (req.url.path == '/api/auth/login') {
            return http.Response(jsonEncode({'access_token': 'tok'}), 200,
                headers: {'content-type': 'application/json'});
          }
          if (req.url.path.endsWith('/auth/me')) {
            return http.Response(
                jsonEncode({
                  'id': 'u1',
                  'email': 'demo@acme.com',
                  'full_name': 'Demo User',
                  'organization_id': 'org1',
                  'roles': ['ap_manager'],
                }),
                200,
                headers: {'content-type': 'application/json'});
          }
          if (req.url.path.endsWith('/payments/queue')) {
            return http.Response(
                jsonEncode({
                  'items': [
                    {
                      'id': '1',
                      'invoice_number': 'INV-1',
                      'vendor_name': 'Acme Supplies',
                      'amount': 1500.0,
                      'currency': 'USD',
                      'due_date': '2026-02-01',
                      'status': 'approved',
                      'is_overdue': false,
                      'discount_eligible': false,
                      // Refused on every rail — exercises the red reason chip.
                      'blocked': true,
                      'blocked_reason': 'duplicate',
                      'required_method': null,
                    },
                    {
                      'id': '2',
                      'invoice_number': 'INV-2',
                      'vendor_name': 'Beta Ltd',
                      'amount': 900.0,
                      'currency': 'USD',
                      'due_date': '2026-02-05',
                      'status': 'approved',
                      'is_overdue': false,
                      'discount_eligible': false,
                      // Payable, pinned to one rail — exercises the blue
                      // pinned-rail chip + the muted reason chip.
                      'blocked': false,
                      'blocked_reason': 'live_virtual_card',
                      'required_method': 'virtual_card',
                    },
                  ],
                  'total': 2,
                  'total_amount': 2400.0,
                  'total_savings': 0.0,
                }),
                200,
                headers: {'content-type': 'application/json'});
          }
          if (req.url.path.endsWith('/payments/summary')) {
            return http.Response(
                jsonEncode({
                  'total_paid': 1000.0,
                  'total_pending': 200.0,
                  'payment_count': 5,
                  'total_rebates': 12.0,
                  'queue_count': 2,
                }),
                200,
                headers: {'content-type': 'application/json'});
          }
          return http.Response(jsonEncode({'items': [], 'total': 0}), 200,
              headers: {'content-type': 'application/json'});
        }),
      );
      await AuthStore.instance.login('demo@acme.com', 'demo', 'acme');

      await tester.pumpWidget(_screenHost(const PaymentQueueScreen()));
      await _pumpUntil(tester, find.text('Acme Supplies'));

      await expectLater(tester, meetsGuideline(androidTapTargetGuideline));
      await expectLater(tester, meetsGuideline(iOSTapTargetGuideline));
      await expectLater(tester, meetsGuideline(labeledTapTargetGuideline));
      await expectLater(tester, meetsGuideline(namedTapTargetGuideline));
      // The two new chips render darkened text over a pale tint; this is what
      // proves they clear AA rather than shipping a colour-only cue.
      await expectLater(tester, meetsGuideline(textContrastGuideline));

      // A disabled checkbox is a colour cue on its own, so the row's single
      // merged announcement has to carry the reason (WCAG 1.3.1 / 1.4.1).
      expect(
        find.bySemanticsLabel(
            RegExp('can’t be paid: Possible duplicate — unresolved')),
        findsOneWidget,
      );
      // …and the pinned row announces which rail it is fixed to.
      expect(
        find.bySemanticsLabel(RegExp('Pay by Virtual Card')),
        findsOneWidget,
      );
      handle.dispose();
    });

    testWidgets(
        'record-only: the banner, a recordable row and a refused one meet '
        'tap-target + label + contrast', (tester) async {
      final handle = tester.ensureSemantics();
      // Tall enough that both rows and their record actions are on screen —
      // an off-screen node is not in the semantics tree the guidelines walk.
      await tester.binding.setSurfaceSize(const Size(800, 1400));
      addTearDown(() => tester.binding.setSurfaceSize(null));
      http.Response j(Object body) => http.Response(jsonEncode(body), 200,
          headers: {'content-type': 'application/json'});
      Map<String, dynamic> row(String id, String vendor, String? refusal) => {
            'id': id,
            'invoice_number': 'INV-$id',
            'vendor_name': vendor,
            'amount': 900.0,
            'currency': 'USD',
            'due_date': '2026-02-05',
            'status': 'approved',
            'is_overdue': false,
            'discount_eligible': false,
            'blocked': false,
            'blocked_reason': null,
            'required_method': null,
            'record_outside_refusal': refusal,
          };
      ApiClient().debugConfigure(
        client: MockClient((req) async {
          final path = req.url.path;
          if (path == '/api/auth/login') return j({'access_token': 'tok'});
          if (path.endsWith('/auth/me')) {
            return j({
              'id': 'u1',
              'email': 'demo@acme.com',
              'full_name': 'Demo User',
              'organization_id': 'org1',
              'roles': ['ap_manager'],
              'permissions': ['payment.record_external'],
            });
          }
          if (path.endsWith('/payments/execution-mode')) {
            return j({'mode': 'record_only', 'reason': 'configured'});
          }
          if (path.endsWith('/payments/queue')) {
            return j({
              'items': [
                row('1', 'Acme Supplies', null),
                row('2', 'Beta Ltd', 'external_payment_card_live'),
              ],
              'total': 2,
            });
          }
          if (path.endsWith('/payments/summary')) {
            return j({
              'total_paid': 1000.0,
              'total_pending': 200.0,
              'payment_count': 5,
              'total_rebates': 12.0,
              'queue_count': 2,
            });
          }
          return j({'items': [], 'total': 0});
        }),
      );
      await AuthStore.instance.login('demo@acme.com', 'demo', 'acme');

      await tester.pumpWidget(_screenHost(const PaymentQueueScreen()));
      await _pumpUntil(tester, find.text('Acme Supplies'));

      await expectLater(tester, meetsGuideline(androidTapTargetGuideline));
      await expectLater(tester, meetsGuideline(iOSTapTargetGuideline));
      await expectLater(tester, meetsGuideline(labeledTapTargetGuideline));
      await expectLater(tester, meetsGuideline(namedTapTargetGuideline));
      await expectLater(tester, meetsGuideline(textContrastGuideline));

      // The action names its invoice, so two "Record as paid" buttons are
      // told apart by a screen reader.
      expect(find.bySemanticsLabel('Record as paid — invoice INV-1'),
          findsOneWidget);
      expect(find.bySemanticsLabel('Record as paid — invoice INV-2'),
          findsOneWidget);
      handle.dispose();
    });
    testWidgets(
        'a selectable row is ONE node that states and toggles its selection, '
        'and the rail picker it reveals is reachable', (tester) async {
      final handle = tester.ensureSemantics();
      await tester.binding.setSurfaceSize(const Size(800, 1400));
      addTearDown(() => tester.binding.setSurfaceSize(null));
      http.Response j(Object body) => http.Response(jsonEncode(body), 200,
          headers: {'content-type': 'application/json'});
      ApiClient().debugConfigure(
        client: MockClient((req) async {
          final path = req.url.path;
          if (path == '/api/auth/login') return j({'access_token': 'tok'});
          if (path.endsWith('/auth/me')) {
            return j({
              'id': 'u1',
              'email': 'demo@acme.com',
              'full_name': 'Demo User',
              'organization_id': 'org1',
              'roles': ['ap_manager'],
            });
          }
          if (path.endsWith('/payments/queue')) {
            return j({
              'items': [
                {
                  'id': '1',
                  'invoice_number': 'INV-1',
                  'vendor_name': 'Acme Supplies',
                  'amount': 1500.0,
                  'currency': 'USD',
                  'due_date': '2026-02-01',
                  'status': 'approved',
                  'is_overdue': false,
                  'discount_eligible': false,
                  'blocked': false,
                  'blocked_reason': null,
                  'required_method': null,
                },
              ],
              'total': 1,
            });
          }
          if (path.endsWith('/payments/summary')) {
            return j({
              'total_paid': 0.0,
              'total_pending': 0.0,
              'payment_count': 0,
              'total_rebates': 0.0,
              'queue_count': 1,
            });
          }
          return j({'items': [], 'total': 0});
        }),
      );
      await AuthStore.instance.login('demo@acme.com', 'demo', 'acme');

      await tester.pumpWidget(_screenHost(const PaymentQueueScreen()));
      await _pumpUntil(tester, find.text('Acme Supplies'));

      // What is being selected, in the row's one announcement.
      final row = find.bySemanticsLabel(RegExp(r'^Acme Supplies, .*INV-1'));
      expect(row, findsOneWidget);
      var data = tester.getSemantics(row).getSemanticsData();
      expect(data.flagsCollection.isChecked, CheckedState.isFalse);
      expect(data.hasAction(SemanticsAction.tap), isTrue);
      expect(tester.getSize(row).height, greaterThanOrEqualTo(48));
      await expectLater(tester, meetsGuideline(namedTapTargetGuideline));

      // The screen reader's tap is the row's own: it selects the payment.
      tester.semantics
          .tap(find.semantics.byLabel(RegExp(r'^Acme Supplies, .*INV-1')));
      await tester.pump();
      expect(PaymentQueueStore.instance.isSelected('1'), isTrue);
      data = tester.getSemantics(row).getSemanticsData();
      expect(data.flagsCollection.isChecked, CheckedState.isTrue);

      // The rail picker it reveals is its own node, outside the row's.
      expect(find.bySemanticsLabel(RegExp('INV-1')), findsNWidgets(2));
      await expectLater(tester, meetsGuideline(androidTapTargetGuideline));
      await expectLater(tester, meetsGuideline(labeledTapTargetGuideline));
      await expectLater(tester, meetsGuideline(namedTapTargetGuideline));
      await expectLater(tester, meetsGuideline(textContrastGuideline));
      handle.dispose();
    });

    testWidgets(
        'a run row keeps its "Run actions" menu reachable beside its merged '
        'announcement', (tester) async {
      final handle = tester.ensureSemantics();
      http.Response j(Object body) => http.Response(jsonEncode(body), 200,
          headers: {'content-type': 'application/json'});
      final run = {
        'id': 'run1',
        'status': 'draft',
        'total_amount': '5000.00',
        'currency': 'USD',
        'initiated_by': 'u1',
        'executed_at': null,
        'created_at': '2026-01-10T12:00:00',
        'payment_count': 2,
        'payments_completed': 0,
        'payments_failed': 0,
        'payments_in_flight': 0,
        'payments_pending': 2,
        'requires_cfo_approval': false,
        'cfo_approved_at': null,
      };
      ApiClient().debugConfigure(
        client: MockClient((req) async {
          final path = req.url.path;
          if (path == '/api/auth/login') return j({'access_token': 'tok'});
          if (path.endsWith('/auth/me')) {
            return j({
              'id': 'u1',
              'email': 'demo@acme.com',
              'full_name': 'Demo User',
              'organization_id': 'org1',
              'roles': ['ap_manager'],
            });
          }
          if (path.endsWith('/payments/execution-mode')) {
            return j({'mode': 'processor', 'reason': 'configured'});
          }
          // The run detail: Execute and Cancel accepted, so the menu holds
          // items and renders.
          if (path.endsWith('/payments/runs/run1')) {
            return j({
              ...run,
              'actions': {'execute': null, 'cancel': null},
            });
          }
          if (path.endsWith('/payments/queue')) {
            return j({'items': [], 'total': 0});
          }
          if (path.endsWith('/payments/summary')) {
            return j({
              'total_paid': 0.0,
              'total_pending': 0.0,
              'payment_count': 0,
              'total_rebates': 0.0,
              'queue_count': 0,
            });
          }
          if (path.contains('/payments/runs')) {
            return j({
              'items': [run],
              'total': 1,
            });
          }
          return j({'items': [], 'total': 0});
        }),
      );
      await AuthStore.instance.login('demo@acme.com', 'demo', 'acme');

      await tester.pumpWidget(_screenHost(const PaymentQueueScreen()));
      await _pumpUntil(tester, find.text('Runs'));
      await tester.tap(find.text('Runs'));
      await tester.pump();
      await _pumpUntil(tester, find.byType(PopupMenuButton<String>));
      // Let the tab slide in: mid-transition the Runs pane is still off
      // screen, its nodes are hidden and carry no actions.
      await tester.pumpAndSettle();

      // The row still reads as one phrase, and only its own phrase: a
      // non-boundary `Semantics(label:)` on the menu leaked "Run actions"
      // into the row's node instead of labelling the button.
      expect(find.bySemanticsLabel(RegExp(r'^Run .*Draft')), findsOneWidget);
      expect(find.bySemanticsLabel(RegExp(r'Draft.*Run actions', dotAll: true)),
          findsNothing);
      // …and the trailing menu is its own node a screen reader can reach,
      // carrying the tap that opens it. Wrapping the whole ListTile in
      // `excludeSemantics` dropped it.
      final menu = find.bySemanticsLabel(RegExp(r'^Run actions$'));
      expect(menu, findsOneWidget);
      final menuData = tester.getSemantics(menu).getSemanticsData();
      expect(menuData.hasAction(SemanticsAction.tap), isTrue);
      expect(menuData.flagsCollection.isButton, isTrue);
      await expectLater(tester, meetsGuideline(labeledTapTargetGuideline));
      await expectLater(tester, meetsGuideline(namedTapTargetGuideline));
      handle.dispose();
    });
  });

  group('Record-as-paid dialog', () {
    setUp(() {
      PaymentQueueStore.instance.reset();
      FlutterSecureStorage.setMockInitialValues({});
    });

    testWidgets(
        'a refusal is announced exactly once, and the line is not also a '
        'live region (WCAG 4.1.3 without the echo)', (tester) async {
      final handle = tester.ensureSemantics();
      await tester.binding.setSurfaceSize(const Size(800, 1400));
      addTearDown(() => tester.binding.setSurfaceSize(null));
      ApiClient().debugConfigure(
        client: MockClient((req) async => http.Response(
              jsonEncode({
                'detail': {
                  'code': 'external_payment_segregation',
                  'message': 'server english',
                  'params': null,
                },
              }),
              403,
              headers: {'content-type': 'application/json'},
            )),
      );
      final item = PaymentQueueItem.fromJson({
        'id': 'inv1',
        'invoice_number': 'INV-1',
        'vendor_name': 'Acme Supplies',
        'amount': '100.00',
        'currency': 'USD',
        'status': 'approved',
      });
      await tester.pumpWidget(_host(Builder(
        builder: (context) => TextButton(
          onPressed: () => showRecordInvoicePaymentDialog(context, item),
          child: const Text('open'),
        ),
      )));
      await tester.tap(find.text('open'));
      await tester.pumpAndSettle();
      await tester.enterText(
          find.byKey(const Key('record-reference')), 'CHK-1');
      await tester.pump();
      tester.takeAnnouncements(); // anything before the submit is not ours
      await tester.tap(find.byKey(const Key('record-submit')));
      await tester.pumpAndSettle();

      const refusal = 'Segregation of duties: you created or shaped this '
          'invoice, so a different user must record its payment.';
      expect(find.text(refusal), findsOneWidget);
      final spoken = tester
          .takeAnnouncements()
          .where((a) => a.message == refusal)
          .toList();
      expect(spoken, hasLength(1));
      // The second voice was a `Semantics(liveRegion: true)` around the line:
      // nothing wrapping or inside the refusal line is a live region. Scoped
      // to the line, not the whole dialog: the framework's own TextField
      // counter (`maxLength`) is a live region while the field has focus.
      bool isLive(Widget w) => w is Semantics && w.properties.liveRegion == true;
      final line = find.byKey(const Key('record-error'));
      expect(line, findsOneWidget);
      expect(
        find.ancestor(of: line, matching: find.byWidgetPredicate(isLive)),
        findsNothing,
      );
      expect(
        find.descendant(of: line, matching: find.byWidgetPredicate(isLive)),
        findsNothing,
      );
      await expectLater(tester, meetsGuideline(textContrastGuideline));
      handle.dispose();
    });
  });

  group('AdminUsersScreen', () {
    setUp(() {
      AdminUserStore.instance.reset();
      FlutterSecureStorage.setMockInitialValues({});
      ApiClient().debugConfigure();
    });

    testWidgets('the loaded user list meets tap-target + label + contrast',
        (tester) async {
      final handle = tester.ensureSemantics();
      ApiClient().debugConfigure(
        client: MockClient((req) async {
          if (req.url.path.endsWith('/admin/roles')) {
            return http.Response(
              jsonEncode([
                {'id': 'r1', 'name': 'admin', 'is_system': true},
              ]),
              200,
              headers: {'content-type': 'application/json'},
            );
          }
          return http.Response(
            jsonEncode({
              'items': [
                {
                  'id': 'u1',
                  'email': 'alice@acme.com',
                  'full_name': 'Alice Admin',
                  'is_active': true,
                  'roles': [
                    {'id': 'r1', 'name': 'admin'},
                  ],
                  'created_at': '2026-01-01T00:00:00',
                },
                {
                  'id': 'u2',
                  'email': 'bob@acme.com',
                  'full_name': 'Bob Clerk',
                  'is_active': false,
                  'roles': [
                    {'id': 'r3', 'name': 'ap_clerk'},
                  ],
                  'created_at': '2026-01-01T00:00:00',
                },
              ],
              'total': 2,
              'page': 1,
            }),
            200,
            headers: {'content-type': 'application/json'},
          );
        }),
      );

      await tester.pumpWidget(_host(const AdminUsersScreen()));
      await _pumpUntil(tester, find.text('Alice Admin'));

      // Contrast covers the small Inactive badge + role chips + muted email.
      // (Tap-target isn't asserted at the screen level here: the Material
      // `SearchBar` in the app bar is a framework 24px field — the same one the
      // vendors/invoices screens use — so it's exercised via the tile, not the
      // whole-screen sweep, matching the existing InvoicesScreen a11y test.)
      await expectLater(tester, meetsGuideline(textContrastGuideline));
      // The deactivated user's row merges into one announcement carrying
      // "inactive" (so the Inactive badge isn't an unlabelled colour cue).
      expect(
        find.bySemanticsLabel(RegExp(r'Bob Clerk.*inactive')),
        findsOneWidget,
      );
      handle.dispose();
    });

    testWidgets('the create-user sheet meets tap-target + label + contrast',
        (tester) async {
      final handle = tester.ensureSemantics();
      ApiClient().debugConfigure(
        client: MockClient((req) async {
          if (req.url.path.endsWith('/admin/roles')) {
            return http.Response(
              jsonEncode([
                {'id': 'r1', 'name': 'admin', 'is_system': true},
                {'id': 'r3', 'name': 'ap_clerk', 'is_system': true},
              ]),
              200,
              headers: {'content-type': 'application/json'},
            );
          }
          return http.Response(
            jsonEncode({'items': [], 'total': 0, 'page': 1}),
            200,
            headers: {'content-type': 'application/json'},
          );
        }),
      );

      await tester.pumpWidget(_host(const AdminUsersScreen()));
      await _pumpUntil(tester, find.text('No users found'));

      await tester
          .tap(find.widgetWithText(FloatingActionButton, 'Create user'));
      await tester.pumpAndSettle();

      // The form fields + role checkboxes + Create/Cancel actions clear the
      // tap-target, label and contrast guidelines.
      await expectLater(tester, meetsGuideline(androidTapTargetGuideline));
      await expectLater(tester, meetsGuideline(labeledTapTargetGuideline));
      await expectLater(tester, meetsGuideline(namedTapTargetGuideline));
      await expectLater(tester, meetsGuideline(textContrastGuideline));
      expect(find.text('New user'), findsOneWidget);
      handle.dispose();
    });
  });

  group('OrgSettingsScreen', () {
    setUp(() {
      OrgSettingsStore.instance.reset();
      FlutterSecureStorage.setMockInitialValues({});
      ApiClient().debugConfigure();
    });

    testWidgets('the settings form meets tap-target + label + contrast',
        (tester) async {
      final handle = tester.ensureSemantics();
      ApiClient().debugConfigure(
        client: MockClient((req) async => http.Response(
              jsonEncode({
                'id': 'org1',
                'name': 'Acme Corp',
                'slug': 'acme',
                'plan': 'pro',
                'created_at': '2026-01-01T00:00:00',
                'settings': {
                  'company': {'address': '1 Main St'},
                  'invoice_defaults': {'currency': 'USD'},
                },
              }),
              200,
              headers: {'content-type': 'application/json'},
            )),
      );

      await tester.pumpWidget(_host(const OrgSettingsScreen()));
      await _pumpUntil(tester, find.text('Acme Corp'));

      await expectLater(tester, meetsGuideline(androidTapTargetGuideline));
      await expectLater(tester, meetsGuideline(labeledTapTargetGuideline));
      await expectLater(tester, meetsGuideline(namedTapTargetGuideline));
      await expectLater(tester, meetsGuideline(textContrastGuideline));
      handle.dispose();
    });
  });

  group('WorkflowsScreen', () {
    setUp(() {
      WorkflowStore.instance.reset();
      FlutterSecureStorage.setMockInitialValues({});
      ApiClient().debugConfigure();
    });

    testWidgets('the loaded list meets tap-target + label + contrast',
        (tester) async {
      final handle = tester.ensureSemantics();
      ApiClient().debugConfigure(
        client: MockClient((req) async => http.Response(
              jsonEncode({
                'items': [
                  {
                    'id': 'wf1',
                    'name': 'Default Workflow',
                    'is_active': true,
                    'is_default': true,
                    'steps_config': {
                      'steps': [
                        {
                          'number': 1,
                          'type': 'extraction',
                          'name': 'Extract',
                          'config': {},
                        },
                      ],
                    },
                    'created_at': '2026-01-01T00:00:00',
                  },
                  {
                    'id': 'wf2',
                    'name': 'Rush Approval',
                    'is_active': false,
                    'is_default': false,
                    'steps_config': {'steps': []},
                    'created_at': '2026-01-01T00:00:00',
                  },
                ],
                'total': 2,
                'page': 1,
              }),
              200,
              headers: {'content-type': 'application/json'},
            )),
      );

      await tester.pumpWidget(_host(const WorkflowsScreen()));
      await _pumpUntil(tester, find.text('Default Workflow'));

      await expectLater(tester, meetsGuideline(androidTapTargetGuideline));
      await expectLater(tester, meetsGuideline(labeledTapTargetGuideline));
      await expectLater(tester, meetsGuideline(namedTapTargetGuideline));
      // Covers the Active/Inactive + Default badges (darkened-accent text).
      await expectLater(tester, meetsGuideline(textContrastGuideline));
      // The inactive row merges into one announcement carrying "Inactive" so
      // the badge isn't an unlabelled colour cue.
      expect(
        find.bySemanticsLabel(RegExp(r'Rush Approval.*Inactive')),
        findsOneWidget,
      );
      handle.dispose();
    });
  });

  group('InspectionResultBadge', () {
    // Every outcome tint has to clear AA on its own: the badge is the only
    // place the result is stated, so a colour that fails is a colour-only cue.
    for (final result in InspectionResult.values) {
      testWidgets('the ${result.name} badge clears contrast', (tester) async {
        final handle = tester.ensureSemantics();
        await tester.pumpWidget(_host(InspectionResultBadge(result: result)));
        await tester.pump();

        await expectLater(tester, meetsGuideline(textContrastGuideline));
        handle.dispose();
      });
    }

    testWidgets('the badge announces the outcome as a labelled value',
        (tester) async {
      final handle = tester.ensureSemantics();
      await tester.pumpWidget(
        _host(const InspectionResultBadge(result: InspectionResult.fail)),
      );
      await tester.pump();

      expect(find.bySemanticsLabel('Result: Fail'), findsOneWidget);
      handle.dispose();
    });
  });

  group('InspectionsScreen', () {
    setUp(() {
      InspectionStore.instance.reset();
      FlutterSecureStorage.setMockInitialValues({});
      ApiClient().debugConfigure();
    });

    testWidgets('the loaded list meets tap-target + label + contrast',
        (tester) async {
      final handle = tester.ensureSemantics();
      ApiClient().debugConfigure(
        client: MockClient((req) async {
          if (req.url.path == '/api/auth/login') {
            return http.Response(jsonEncode({'access_token': 'tok'}), 200,
                headers: {'content-type': 'application/json'});
          }
          if (req.url.path.endsWith('/auth/me')) {
            return http.Response(
                jsonEncode({
                  'id': 'u1',
                  'email': 'demo@acme.com',
                  'full_name': 'Demo User',
                  'organization_id': 'org1',
                  'roles': ['ap_manager'],
                }),
                200,
                headers: {'content-type': 'application/json'});
          }
          return http.Response(
              jsonEncode({
                'items': [
                  {
                    'id': '1',
                    'inspection_number': 'QI-FAIL',
                    'po_id': 'po1',
                    'gr_id': 'gr1',
                    'gr_number': 'GR-1',
                    'result': 'fail',
                    'inspected_date': '2026-03-04',
                    'inspector': 'Dana',
                    'accepted_quantity': 0.0,
                    'rejected_quantity': 10.0,
                    'deviation_notes': null,
                    'status': 'completed',
                    'created_at': '2026-03-04T09:00:00',
                  },
                  {
                    'id': '2',
                    'inspection_number': 'QI-ORPHAN',
                    'po_id': null,
                    'gr_id': null,
                    'gr_number': null,
                    'result': 'partial',
                    'inspected_date': null,
                    'inspector': null,
                    'accepted_quantity': 4.0,
                    'rejected_quantity': null,
                    'deviation_notes': null,
                    'status': 'completed',
                    'created_at': '2026-03-04T09:00:00',
                  },
                ],
                'total': 2,
                'page': 1,
              }),
              200,
              headers: {'content-type': 'application/json'});
        }),
      );
      await AuthStore.instance.login('demo@acme.com', 'demo', 'acme');

      await tester.pumpWidget(_screenHost(const InspectionsScreen()));
      await _pumpUntil(tester, find.byType(InspectionListTile));

      await expectLater(tester, meetsGuideline(androidTapTargetGuideline));
      await expectLater(tester, meetsGuideline(labeledTapTargetGuideline));
      await expectLater(tester, meetsGuideline(namedTapTargetGuideline));
      // Covers the outcome badges (darkened accent over a pale tint) and the
      // muted row subtitles.
      await expectLater(tester, meetsGuideline(textContrastGuideline));

      // One merged announcement per row, carrying the outcome — the badge is
      // otherwise a colour-only cue.
      expect(
        find.bySemanticsLabel(RegExp(r'QI-FAIL, Fail, GR-1')),
        findsOneWidget,
      );
      // An unlinked row says so in the same announcement.
      expect(
        find.bySemanticsLabel(RegExp(r'QI-ORPHAN, Partial acceptance, Not linked')),
        findsOneWidget,
      );
      handle.dispose();
    });
  });

  group('InspectionDetailScreen', () {
    setUp(() {
      InspectionStore.instance.reset();
      FlutterSecureStorage.setMockInitialValues({});
      ApiClient().debugConfigure();
    });

    testWidgets('a failed, unlinked inspection meets label + contrast',
        (tester) async {
      final handle = tester.ensureSemantics();
      ApiClient().debugConfigure(
        client: MockClient((req) async => http.Response(
              jsonEncode({
                'id': 'qi1',
                'inspection_number': 'QI-ORPHAN',
                'po_id': null,
                'gr_id': null,
                'gr_number': null,
                'result': 'fail',
                'inspected_date': '2026-03-04',
                'inspector': 'Dana',
                'accepted_quantity': 0.0,
                'rejected_quantity': 12.0,
                'deviation_notes': 'Two cartons crushed',
                'status': 'completed',
                'created_at': '2026-03-04T09:00:00',
              }),
              200,
              headers: {'content-type': 'application/json'},
            )),
      );

      await tester.pumpWidget(
        _screenHost(const InspectionDetailScreen(inspectionId: 'qi1')),
      );
      await _pumpUntil(tester, find.text('QI-ORPHAN'));

      await expectLater(tester, meetsGuideline(androidTapTargetGuideline));
      await expectLater(tester, meetsGuideline(labeledTapTargetGuideline));
      await expectLater(tester, meetsGuideline(namedTapTargetGuideline));
      // The consequence note and the amber "no match will read this" callout
      // both render tinted text — brown.shade800 over a pale orange, which is
      // what clears AA where a true orange does not.
      await expectLater(tester, meetsGuideline(textContrastGuideline));
      handle.dispose();
    });
  });

  group('AdaptiveScreen', () {
    setUp(() {
      AdaptiveStore.instance.reset();
      FlutterSecureStorage.setMockInitialValues({});
      ApiClient().debugConfigure();
    });

    /// Serves the three adaptive reads plus the login pair.
    MockClient adaptiveClient() => MockClient((req) async {
          final path = req.url.path;
          http.Response ok(Object body) => http.Response(
                jsonEncode(body),
                200,
                headers: {'content-type': 'application/json'},
              );
          if (path == '/api/auth/login') return ok({'access_token': 'tok'});
          if (path.endsWith('/auth/me')) {
            return ok({
              'id': 'u1',
              'email': 'demo@acme.com',
              'full_name': 'Demo User',
              'organization_id': 'org1',
              'roles': ['ap_manager'],
            });
          }
          if (path.endsWith('/approval-patterns')) {
            return ok({
              'generated_at': '2026-03-04T10:00:00',
              'lookback_days': 180,
              'entity_id': null,
              'approvers': [
                {
                  'approver_id': 'u1',
                  'approver_name': 'Ada Lovelace',
                  'approved_count': 12,
                  'rejected_count': 1,
                  'approval_rate_pct': '92.31',
                  'median_time_to_approve_days': '1.50',
                  'avg_time_to_approve_days': '2.10',
                  'sample_size': 13,
                },
              ],
              'vendors': [
                {
                  'vendor_id': 'v1',
                  'vendor_name': 'Acme Supplies',
                  'approved_count': 14,
                  'rejected_count': 0,
                  'approval_rate_pct': '100.00',
                  'unmodified_count': 14,
                  'consistency_pct': '100.00',
                  'avg_approved_amount': '1200.00',
                  'median_approved_amount': '1150.00',
                  'min_approved_amount': '400.00',
                  'max_approved_amount': '1900.00',
                  'sample_size': 14,
                  // Non-zero, so the amber disclosure line renders too.
                  'unconverted_count': 2,
                },
              ],
            });
          }
          if (path.endsWith('/anomalies')) {
            return ok({
              'total_scanned': 7,
              'flagged': [
                {
                  'invoice_id': 'inv1',
                  'vendor_id': 'v1',
                  'vendor_name': 'Acme Supplies',
                  'amount': '9000.00',
                  'amount_currency': 'EUR',
                  'insufficient_history': false,
                  'flags': [
                    {
                      'code': 'amount_outlier',
                      'severity': 'warning',
                      'message': 'Amount is far above the usual range.',
                      'observed': '9000.00',
                      'expected': '1200.00',
                    },
                    {
                      'code': 'approver_unusual',
                      'severity': 'error',
                      'message': 'Proposed approver never approved this vendor.',
                      'observed': 'u9',
                      'expected': 'u1',
                    },
                  ],
                },
              ],
            });
          }
          return ok({
            'suggestions': [
              {
                'id': 's1',
                'kind': 'auto_approve_threshold',
                'vendor_id': 'v1',
                'vendor_name': 'Acme',
                'title': 'Vendor Acme: 14/14 invoices approved unmodified',
                'rationale': '14 invoices approved with no corrections.',
                'payload': {'suggested_threshold': '2000.00'},
                'confidence_pct': '95.00',
                'status': 'open',
                'created_at': '2026-03-01T10:00:00',
                'dismissed_at': null,
                'actions': {'dismiss': null},
              },
            ],
          });
        });

    testWidgets('the suggestions tab meets tap-target + label + contrast',
        (tester) async {
      final handle = tester.ensureSemantics();
      ApiClient().debugConfigure(client: adaptiveClient());
      await AuthStore.instance.login('demo@acme.com', 'demo', 'acme');

      await tester.pumpWidget(_screenHost(const AdaptiveScreen()));
      await _pumpUntil(tester, find.text('Dismiss'));

      await expectLater(tester, meetsGuideline(androidTapTargetGuideline));
      await expectLater(tester, meetsGuideline(labeledTapTargetGuideline));
      await expectLater(tester, meetsGuideline(namedTapTargetGuideline));
      // Covers the status badge (darkened accent over a pale tint) and the
      // muted rationale / confidence text.
      await expectLater(tester, meetsGuideline(textContrastGuideline));

      // One merged announcement per card, carrying the status so the badge is
      // not a colour-only cue.
      expect(
        find.bySemanticsLabel(RegExp(r'Vendor Acme.*Confidence 95.00%, Open')),
        findsOneWidget,
      );
      handle.dispose();
    });

    testWidgets('the patterns and anomalies tabs meet label + contrast',
        (tester) async {
      final handle = tester.ensureSemantics();
      ApiClient().debugConfigure(client: adaptiveClient());
      await AuthStore.instance.login('demo@acme.com', 'demo', 'acme');

      await tester.pumpWidget(_screenHost(const AdaptiveScreen()));
      await _pumpUntil(tester, find.text('Dismiss'));

      await tester.tap(find.widgetWithText(Tab, 'Approval patterns'));
      await tester.pumpAndSettle();
      await expectLater(tester, meetsGuideline(labeledTapTargetGuideline));
      await expectLater(tester, meetsGuideline(namedTapTargetGuideline));
      // The unconverted-approvals disclosure renders in the amber-reading
      // brown.shade800; a true orange would fail here.
      await expectLater(tester, meetsGuideline(textContrastGuideline));

      await tester.tap(find.widgetWithText(Tab, 'Anomalies'));
      await tester.pumpAndSettle();
      await expectLater(tester, meetsGuideline(labeledTapTargetGuideline));
      await expectLater(tester, meetsGuideline(namedTapTargetGuideline));
      // Covers both severity tints (error red.shade900, warning brown.shade800).
      await expectLater(tester, meetsGuideline(textContrastGuideline));
      handle.dispose();
    });
  });

  // The five-tab shell: the bottom bar, the workspace bar every tab root
  // carries, the Approvals segments and the More list.
  group('Navigation shell', () {
    setUpAll(() async {
      OfflineStore.instance.debugUseMemory();
    });

    setUp(() async {
      InvoiceStore.instance.reset();
      ExceptionStore.instance.reset();
      FlutterSecureStorage.setMockInitialValues({});
      await OfflineStore.instance.clear();
      ApiClient().debugConfigure();
    });

    tearDown(() {
      AuthStore.instance.reset();
      AppConfig.tenantSlug = null;
    });

    /// Signs in as an admin (every tab, both Approvals segments, every More
    /// row); every other read answers an empty list.
    Future<void> signInAsAdmin() async {
      ApiClient().debugConfigure(
        client: MockClient((req) async {
          if (req.url.path == '/api/auth/login') {
            return http.Response(jsonEncode({'access_token': 'tok'}), 200,
                headers: {'content-type': 'application/json'});
          }
          if (req.url.path.endsWith('/auth/me')) {
            return http.Response(
                jsonEncode({
                  'id': 'u1',
                  'email': 'demo@acme.com',
                  'full_name': 'Demo User',
                  'organization_id': 'org1',
                  'roles': ['admin'],
                  'permissions': ['invoice.approve'],
                }),
                200,
                headers: {'content-type': 'application/json'});
          }
          return http.Response(
              jsonEncode({'items': <Object>[], 'total': 0}), 200,
              headers: {'content-type': 'application/json'});
        }),
      );
      await AuthStore.instance.login('demo@acme.com', 'demo', 'acme');
    }

    testWidgets('the five-tab bar meets tap-target + label + contrast',
        (tester) async {
      final handle = tester.ensureSemantics();
      await tester.pumpWidget(MaterialApp(
        localizationsDelegates: appLocalizationsDelegates,
        supportedLocales: AppLocalizations.supportedLocales,
        home: Scaffold(
          bottomNavigationBar: HomeNavBar(
            tabs: HomeTab.values,
            selectedIndex: 0,
            onSelected: (_) {},
          ),
        ),
      ));
      await tester.pump();

      await expectLater(tester, meetsGuideline(androidTapTargetGuideline));
      await expectLater(tester, meetsGuideline(iOSTapTargetGuideline));
      await expectLater(tester, meetsGuideline(labeledTapTargetGuideline));
      await expectLater(tester, meetsGuideline(namedTapTargetGuideline));
      await expectLater(tester, meetsGuideline(textContrastGuideline));
      // Each tab announces its label (and its place in the bar).
      for (final label in [
        _en.navHome,
        _en.navInvoices,
        _en.navApprovals,
        _en.navPay,
        _en.navMore,
      ]) {
        expect(
          find.bySemanticsLabel(RegExp('^${RegExp.escape(label)}\\b')),
          findsOneWidget,
          reason: label,
        );
      }
      handle.dispose();
    });

    testWidgets('the workspace bar names the workspace once; the initial is '
        'not announced', (tester) async {
      final handle = tester.ensureSemantics();
      AppConfig.tenantSlug = 'acme';
      await tester.pumpWidget(MaterialApp(
        localizationsDelegates: appLocalizationsDelegates,
        supportedLocales: AppLocalizations.supportedLocales,
        home: const Scaffold(appBar: WorkspaceAppBar()),
      ));
      await tester.pump();

      expect(find.bySemanticsLabel('acme'), findsOneWidget);
      expect(find.bySemanticsLabel('A'), findsNothing);
      await expectLater(tester, meetsGuideline(androidTapTargetGuideline));
      await expectLater(tester, meetsGuideline(labeledTapTargetGuideline));
      await expectLater(tester, meetsGuideline(namedTapTargetGuideline));
      await expectLater(tester, meetsGuideline(textContrastGuideline));
      handle.dispose();
    });

    testWidgets('the Approvals segments meet tap-target + label + contrast',
        (tester) async {
      final handle = tester.ensureSemantics();
      await signInAsAdmin();
      await tester.pumpWidget(_screenHost(const ApprovalsTabScreen()));
      await _pumpUntil(tester, find.text('All caught up!'));

      expect(
        find.bySemanticsLabel(_en.approvalsSegmentToApprove),
        findsOneWidget,
      );
      expect(
        find.bySemanticsLabel(_en.approvalsSegmentExceptions),
        findsOneWidget,
      );
      await expectLater(tester, meetsGuideline(androidTapTargetGuideline));
      await expectLater(tester, meetsGuideline(iOSTapTargetGuideline));
      await expectLater(tester, meetsGuideline(labeledTapTargetGuideline));
      await expectLater(tester, meetsGuideline(namedTapTargetGuideline));
      await expectLater(tester, meetsGuideline(textContrastGuideline));
      handle.dispose();
    });

    testWidgets('the More list meets tap-target + label + contrast',
        (tester) async {
      final handle = tester.ensureSemantics();
      tester.view.physicalSize = const Size(1080, 3000);
      tester.view.devicePixelRatio = 1.0;
      addTearDown(tester.view.reset);
      await signInAsAdmin();
      await tester.pumpWidget(_screenHost(const MoreScreen()));
      await tester.pump();

      await expectLater(tester, meetsGuideline(androidTapTargetGuideline));
      await expectLater(tester, meetsGuideline(iOSTapTargetGuideline));
      await expectLater(tester, meetsGuideline(labeledTapTargetGuideline));
      await expectLater(tester, meetsGuideline(namedTapTargetGuideline));
      await expectLater(tester, meetsGuideline(textContrastGuideline));
      // Section headers are headings a screen reader can jump between.
      expect(
        tester.getSemantics(find.text(_en.moreSectionSetUp)),
        isSemantics(label: _en.moreSectionSetUp, isHeader: true),
      );
      handle.dispose();
    });
  });

  group('UpdateAvailableBanner', () {
    tearDown(AppUpdateStore.instance.resetForTesting);

    testWidgets('meets tap-target, label + contrast guidelines',
        (tester) async {
      final handle = tester.ensureSemantics();
      await tester.runAsync(() async {
        AppUpdateStore.instance.configureForTesting(
          buildNumber: 4,
          manifestUrl: 'https://releases.example.test/android/latest.json',
          client: MockClient(
            (req) async => http.Response(
              jsonEncode({
                'schema': 1,
                'version': '1.2.0',
                'version_code': 5,
                'apk_url': 'https://example.test/feohledger-1.2.0.apk',
              }),
              200,
            ),
          ),
        );
        await AppUpdateStore.instance.checkIfDue();
      });

      await tester.pumpWidget(_host(const UpdateAvailableBanner()));
      await tester.pumpAndSettle();
      expect(find.text(_en.updateAvailableTitle), findsOneWidget);

      await expectLater(tester, meetsGuideline(androidTapTargetGuideline));
      await expectLater(tester, meetsGuideline(iOSTapTargetGuideline));
      await expectLater(tester, meetsGuideline(labeledTapTargetGuideline));
      await expectLater(tester, meetsGuideline(namedTapTargetGuideline));
      await expectLater(tester, meetsGuideline(textContrastGuideline));
      expect(
        find.bySemanticsLabel(_en.updateAvailableDownloadLabel('1.2.0')),
        findsOneWidget,
      );
      expect(find.bySemanticsLabel(_en.updateAvailableLater), findsOneWidget);
      handle.dispose();
    });
  });
}
