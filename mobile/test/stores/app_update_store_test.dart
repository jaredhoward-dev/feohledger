import 'dart:async';
import 'dart:convert';

import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';

import 'package:feohledger_mobile/stores/app_update_store.dart';

const _url = 'https://releases.example.test/android/latest.json';

String _body({int versionCode = 5, String version = '1.2.0'}) => jsonEncode({
      'schema': 1,
      'version': version,
      'version_code': versionCode,
      'tag': 'mobile-v$version',
      'published_at': '2026-12-07T12:00:00Z',
      'apk_url': 'https://example.test/feohledger-$version.apk',
      'sha256':
          '0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef',
      'size_bytes': 1000,
    });

void main() {
  final store = AppUpdateStore.instance;
  late List<http.Request> requests;
  late DateTime now;
  late String body;
  late int status;

  MockClient client() => MockClient((req) async {
        requests.add(req);
        return http.Response(body, status);
      });

  void configure({
    String distribution = 'web',
    int buildNumber = 4,
    bool isAndroid = true,
    http.Client? withClient,
  }) =>
      store.configureForTesting(
        distribution: distribution,
        buildNumber: buildNumber,
        isAndroid: isAndroid,
        manifestUrl: _url,
        client: withClient ?? client(),
        now: () => now,
      );

  setUp(() {
    requests = [];
    now = DateTime(2026, 12, 7, 9);
    body = _body();
    status = 200;
  });

  tearDown(store.resetForTesting);

  group('disabled unless web + Android + a known build number', () {
    for (final (name, distribution, buildNumber, isAndroid) in [
      ('a Play build', 'play', 4, true),
      ('a build without the flag', '', 4, true),
      ('an unknown build number', 'web', 0, true),
      ('iOS', 'web', 4, false),
    ]) {
      test(name, () async {
        configure(
          distribution: distribution,
          buildNumber: buildNumber,
          isAndroid: isAndroid,
        );
        await store.checkIfDue();
        expect(store.enabled, isFalse);
        expect(requests, isEmpty);
        expect(store.available, isNull);
      });
    }
  });

  test('prompts when the published version_code is newer', () async {
    configure();
    await store.checkIfDue();
    expect(requests, hasLength(1));
    expect(store.available?.version, '1.2.0');
    expect(store.available?.versionCode, 5);
  });

  test('no prompt when the published version_code is not newer', () async {
    for (final code in [3, 4]) {
      configure();
      body = _body(versionCode: code);
      await store.checkIfDue();
      expect(store.available, isNull, reason: 'version_code $code');
    }
  });

  test('the request carries no credentials, tenant or query string', () async {
    configure();
    await store.checkIfDue();
    final req = requests.single;
    expect(req.method, 'GET');
    expect(req.url.toString(), _url);
    expect(req.url.hasQuery, isFalse);
    final headers = req.headers.keys.map((k) => k.toLowerCase()).toSet();
    expect(headers, isNot(contains('authorization')));
    expect(headers, isNot(contains('x-tenant-slug')));
    expect(headers, isNot(contains('cookie')));
  });

  test('checks at most once per 6 hours', () async {
    configure();
    await store.checkIfDue();
    now = now.add(const Duration(hours: 5, minutes: 59));
    await store.checkIfDue();
    expect(requests, hasLength(1));
    now = now.add(const Duration(minutes: 1));
    await store.checkIfDue();
    expect(requests, hasLength(2));
  });

  test('concurrent calls share one request', () async {
    configure();
    await Future.wait([store.checkIfDue(), store.checkIfDue()]);
    expect(requests, hasLength(1));
  });

  test('dismiss hides that version; a newer one shows again', () async {
    configure();
    await store.checkIfDue();
    var notified = 0;
    void listener() => notified++;
    store.addListener(listener);
    store.dismiss();
    store.removeListener(listener);
    expect(store.available, isNull);
    expect(notified, 1);

    body = _body(versionCode: 5);
    now = now.add(AppUpdateStore.checkInterval);
    await store.checkIfDue();
    expect(store.available, isNull, reason: 'same version stays dismissed');

    body = _body(versionCode: 6, version: '1.3.0');
    now = now.add(AppUpdateStore.checkInterval);
    await store.checkIfDue();
    expect(store.available?.version, '1.3.0');
  });

  test('a network failure is silent', () async {
    configure(
      withClient: MockClient((req) async {
        requests.add(req);
        throw http.ClientException('offline');
      }),
    );
    await expectLater(store.checkIfDue(), completes);
    expect(requests, hasLength(1));
    expect(store.available, isNull);
  });

  test('a non-200, bad JSON or an unknown schema is silent', () async {
    for (final (code, text) in [
      (404, _body()),
      (500, 'oops'),
      (200, 'not json'),
      (200, jsonEncode({'schema': 2, 'version_code': 99})),
    ]) {
      configure();
      status = code;
      body = text;
      await expectLater(store.checkIfDue(), completes);
      expect(store.available, isNull, reason: '$code $text');
    }
  });

  test('a non-https manifest URL is never fetched', () async {
    store.configureForTesting(
      buildNumber: 4,
      manifestUrl: 'http://releases.example.test/latest.json',
      client: client(),
      now: () => now,
    );
    await store.checkIfDue();
    expect(requests, isEmpty);
  });

  test('a fetch that outlasts the timeout is abandoned silently', () async {
    final never = Completer<http.Response>();
    store.configureForTesting(
      buildNumber: 4,
      manifestUrl: _url,
      client: MockClient((req) => never.future),
      now: () => now,
      timeout: const Duration(milliseconds: 10),
    );
    await expectLater(store.checkIfDue(), completes);
    expect(store.available, isNull);
  });
}
