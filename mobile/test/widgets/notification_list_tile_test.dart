// The notification row on a small phone: the longest event names beside the
// time, the note and the mark-read button, at every text scale the layout
// guards run at (decisions §1001).
import 'package:material_ui/material_ui.dart';
import 'package:flutter_test/flutter_test.dart';

import 'package:feohledger_mobile/l10n/app_localizations_delegates.dart';
import 'package:feohledger_mobile/l10n/gen/app_localizations.dart';
import 'package:feohledger_mobile/models/notification.dart';
import 'package:feohledger_mobile/widgets/notification_list_tile.dart';

import '../support/layout_guard.dart';

void main() {
  setUpAll(loadRoboto);

  for (final scale in phoneTextScales) {
    for (final locale in AppLocalizations.supportedLocales) {
      testWidgets('nothing is cut off at ${scale}x in $locale', (tester) async {
        usePhone(tester, textScale: scale);
        await tester.pumpWidget(
          MaterialApp(
            locale: locale,
            localizationsDelegates: appLocalizationsDelegates,
            supportedLocales: AppLocalizations.supportedLocales,
            home: Scaffold(
              body: ListView(
                children: [
                  for (final event in [
                    'erasure_extension_undelivered',
                    'erp_connection_expiring',
                    'partner_linked',
                  ])
                    Builder(
                      builder: (context) => NotificationListTile(
                        notification: AppNotification(
                          id: event,
                          eventType: event,
                          entityType: 'organization',
                          title: 'A notice',
                          createdAt: DateTime.now().subtract(
                            const Duration(minutes: 55),
                          ),
                        ),
                        note: AppLocalizations.of(context).notificationNoAccess,
                        onMarkRead: () {},
                      ),
                    ),
                ],
              ),
            ),
          ),
        );
        await expectNoClippedTextWhileScrolling(tester);
      });
    }
  }
}
