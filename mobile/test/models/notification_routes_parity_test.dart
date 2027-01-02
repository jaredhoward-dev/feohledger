// The phone's notification destinations against the web's
// (`frontend/src/lib/utils/notificationHref.ts`), read from its source
// (decisions §1001). The web's own test holds that map to every entity type
// the backend writes, so a new kind of notice reaches this test through it.
// CI's `mobile` path filter lists the web file, so a web-only change runs
// this too.
import 'dart:io';

import 'package:flutter_test/flutter_test.dart';

import 'package:feohledger_mobile/models/notification.dart';

/// The phone's answer to each page the web opens from a notification.
const _phoneFor = {
  '/invoices': NotificationDestination.invoice,
  '/contracts': NotificationDestination.contract,
  '/exceptions': NotificationDestination.exception,
  '/payments': NotificationDestination.paymentRuns,
  '/workflows': NotificationDestination.workflows,
  '/cash-flow': NotificationDestination.cashFlow,
  // No such screen on the phone.
  '/billing': NotificationDestination.webOnly,
  '/organization': NotificationDestination.webOnly,
  '/admin/privacy': NotificationDestination.webOnly,
};

/// Each entity type in the web's map with its resolver's source.
Map<String, String> _webRoutes() {
  final source = File('../frontend/src/lib/utils/notificationHref.ts')
      .readAsStringSync()
      .replaceAll('\r\n', '\n');
  final map = RegExp(
    r'export const NOTIFICATION_ROUTES[^=]*= \{\n(.*?)\n\};',
    dotAll: true,
  ).firstMatch(source)!.group(1)!.replaceAll(RegExp(r'^\s*//.*$', multiLine: true), '');
  final keys = RegExp(r'^\t(\w+):', multiLine: true).allMatches(map).toList();
  return {
    for (var i = 0; i < keys.length; i++)
      keys[i].group(1)!: map
          .substring(
            keys[i].end,
            i + 1 < keys.length ? keys[i + 1].start : map.length,
          )
          .trim(),
  };
}

void main() {
  final routes = _webRoutes();

  test('the web map was read', () {
    expect(routes.keys, containsAll(['invoice', 'billing', 'organization']));
  });

  test('every web destination has the phone screen decided for it', () {
    final seen = <String>{};
    for (final MapEntry(key: type, value: resolver) in routes.entries) {
      final pages = RegExp(r"['`](/[^'`?]*)")
          .allMatches(resolver)
          .map((m) => m.group(1)!)
          .toSet();
      expect(pages, hasLength(1), reason: '$type: $resolver');
      final page = pages.single;
      seen.add(page);
      expect(_phoneFor, contains(page), reason: '$type opens $page on the web');

      final events = RegExp(r"event_type === '(\w+)'")
          .allMatches(resolver)
          .map((m) => m.group(1)!)
          .toSet();
      for (final event in events.isEmpty ? {'any_event'} : events) {
        NotificationDestination opens(String? id) => NotificationLink(
              entityType: type,
              eventType: event,
              entityId: id,
            ).destination;
        expect(opens('id-1'), _phoneFor[page], reason: '$type / $event');
        // `withId` is the web's "no id, no link".
        expect(
          opens(null),
          resolver.startsWith('withId(')
              ? NotificationDestination.nowhere
              : _phoneFor[page],
          reason: '$type / $event without an id',
        );
      }
    }
    expect(seen, _phoneFor.keys.toSet(), reason: 'a page the web dropped');
  });

  test('the organization events are the web\'s', () {
    expect(
      RegExp(r"event_type === '(\w+)'")
          .allMatches(routes['organization']!)
          .map((m) => m.group(1)!)
          .toSet(),
      NotificationLink.organizationEvents,
    );
  });
}
