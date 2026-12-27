// What an in-app notification row, or a push naming the same notice, opens
// (`NotificationLink`, decisions §1001). That these match the web's map is
// notification_routes_parity_test.dart's.
import 'package:flutter_test/flutter_test.dart';

import 'package:feohledger_mobile/models/notification.dart';

NotificationDestination _row(
  String entityType,
  String? entityId, {
  String eventType = 'some_event',
}) =>
    AppNotification.fromJson({
      'id': 'n1',
      'event_type': eventType,
      'entity_type': entityType,
      'entity_id': entityId,
      'title': 't',
      'created_at': '2026-11-25T00:00:00Z',
    }).link.destination;

void main() {
  test('a row about one record opens that record', () {
    expect(_row('invoice', 'i1'), NotificationDestination.invoice);
    expect(_row('exception', 'e1'), NotificationDestination.exception);
    expect(_row('contract', 'c1'), NotificationDestination.contract);
  });

  test('a row about one record opens nothing without its id', () {
    for (final type in ['invoice', 'exception', 'contract']) {
      expect(_row(type, null), NotificationDestination.nowhere, reason: type);
    }
  });

  test('a CFO run notice opens the Runs tab, with or without a run id', () {
    expect(_row('payment_run', 'r1'), NotificationDestination.paymentRuns);
    expect(_row('payment_run', null), NotificationDestination.paymentRuns);
  });

  test('workspace-wide notices open their screen without an id', () {
    expect(_row('workflow_definition', null), NotificationDestination.workflows);
    expect(_row('cash_position', null), NotificationDestination.cashFlow);
  });

  test('a notice whose page the phone does not have is web-only', () {
    expect(_row('billing', null), NotificationDestination.webOnly);
    expect(_row('privacy_request', 'p1'), NotificationDestination.webOnly);
    for (final event in NotificationLink.organizationEvents) {
      expect(
        _row('organization', null, eventType: event),
        NotificationDestination.webOnly,
        reason: event,
      );
    }
  });

  test('a type or organization event this build does not know opens nothing',
      () {
    expect(_row('something_new', 'x1'), NotificationDestination.nowhere);
    expect(_row('organization', null), NotificationDestination.nowhere);
  });

  group('a push', () {
    test('carries the same link as the row', () {
      final link = NotificationLink.fromPushData({
        'event_type': 'erp_bill_flagged',
        'entity_type': 'exception',
        'entity_id': 'e1',
      })!;
      expect(link.destination, NotificationDestination.exception);
      expect(link.eventType, 'erp_bill_flagged');
      expect(link.entityId, 'e1');
    });

    test('with only an invoice_id names the invoice', () {
      final link = NotificationLink.fromPushData({'invoice_id': 'i1'})!;
      expect(link.destination, NotificationDestination.invoice);
      expect(link.entityId, 'i1');
    });

    test('belongs only to the workspace it names', () {
      final link = NotificationLink.fromPushData({
        'entity_type': 'cash_position',
        'workspace_id': 'org1',
      })!;
      expect(link.isForWorkspace('org1'), isTrue);
      expect(link.isForWorkspace('org2'), isFalse);
      expect(link.isForWorkspace(null), isFalse);
    });

    test('naming no workspace belongs to none', () {
      final link = NotificationLink.fromPushData({'invoice_id': 'i1'})!;
      expect(link.isForWorkspace('org1'), isFalse);
      expect(link.isForWorkspace(null), isFalse);
    });

    test('naming nothing carries no link', () {
      expect(NotificationLink.fromPushData({'type': 'digest'}), isNull);
      expect(NotificationLink.fromPushData({'invoice_id': ''}), isNull);
      expect(NotificationLink.fromPushData({'entity_type': 7}), isNull);
    });
  });
}
