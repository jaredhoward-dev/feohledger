import 'dart:convert';

import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:material_ui/material_ui.dart';

import 'package:feohledger_mobile/config.dart';
import 'package:feohledger_mobile/l10n/app_localizations_delegates.dart';
import 'package:feohledger_mobile/l10n/gen/app_localizations.dart';
import 'package:feohledger_mobile/stores/app_update_store.dart';
import 'package:feohledger_mobile/widgets/external_link.dart';
import 'package:feohledger_mobile/widgets/update_available_banner.dart';

final _en = lookupAppLocalizations(const Locale('en'));

/// Puts a newer release (1.2.0, versionCode 5) in front of a build-4 store.
Future<void> _offerNewerRelease() async {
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
}

Widget _app({UrlOpener? opener, Widget? home}) => MaterialApp(
      localizationsDelegates: appLocalizationsDelegates,
      supportedLocales: AppLocalizations.supportedLocales,
      builder: (context, child) => UpdateBannerHost(
        opener: opener,
        child: child ?? const SizedBox.shrink(),
      ),
      home: home ?? const Scaffold(body: Text('home')),
    );

void main() {
  tearDown(AppUpdateStore.instance.resetForTesting);

  testWidgets('renders nothing when no newer version is out', (tester) async {
    AppUpdateStore.instance.configureForTesting(buildNumber: 4);
    await tester.pumpWidget(_app());
    expect(find.text(_en.updateAvailableTitle), findsNothing);
    expect(find.text('home'), findsOneWidget);
  });

  testWidgets('shows the published version above the app', (tester) async {
    await tester.runAsync(_offerNewerRelease);
    await tester.pumpWidget(_app());
    expect(find.text(_en.updateAvailableTitle), findsOneWidget);
    expect(find.text(_en.updateAvailableMessage('1.2.0')), findsOneWidget);
    // Non-blocking: the app underneath is still there and reachable.
    expect(find.text('home'), findsOneWidget);
  });

  testWidgets('Download opens the website download page', (tester) async {
    await tester.runAsync(_offerNewerRelease);
    final opened = <Uri>[];
    await tester.pumpWidget(
      _app(
        opener: (uri) async {
          opened.add(uri);
          return true;
        },
      ),
    );
    await tester.tap(find.text(_en.updateAvailableDownload));
    await tester.pumpAndSettle();
    expect(opened, [Uri.parse(AppConfig.downloadPageUrl)]);
    expect(opened.single.scheme, 'https');
    expect(find.byType(SnackBar), findsNothing);
  });

  testWidgets('a Download nothing can open says so', (tester) async {
    await tester.runAsync(_offerNewerRelease);
    await tester.pumpWidget(_app(opener: (uri) async => false));
    await tester.tap(find.text(_en.updateAvailableDownload));
    await tester.pumpAndSettle();
    expect(find.text(_en.externalLinkOpenFailed), findsOneWidget);
  });

  testWidgets('Later hides it', (tester) async {
    await tester.runAsync(_offerNewerRelease);
    await tester.pumpWidget(_app());
    await tester.tap(find.text(_en.updateAvailableLater));
    await tester.pumpAndSettle();
    expect(find.text(_en.updateAvailableTitle), findsNothing);
    expect(AppUpdateStore.instance.available, isNull);
    expect(find.text('home'), findsOneWidget);
  });

  testWidgets('the Download button is announced with the version',
      (tester) async {
    final handle = tester.ensureSemantics();
    await tester.runAsync(_offerNewerRelease);
    await tester.pumpWidget(_app());
    expect(
      find.bySemanticsLabel(_en.updateAvailableDownloadLabel('1.2.0')),
      findsOneWidget,
    );
    handle.dispose();
  });
}
