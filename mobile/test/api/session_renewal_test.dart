// The phone renews its session on its user's own activity (decisions §681,
// §779): a request answered while the app is in the foreground, once the
// token is five minutes old, sends one `POST /api/auth/session/renew` after
// the response — and a resume past `exp` goes straight to sign-in.
import 'dart:async';
import 'dart:convert';
import 'dart:ui' show AppLifecycleState;

import 'package:flutter_secure_storage/flutter_secure_storage.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';

import 'package:feohledger_mobile/api/api_client.dart';

String jwt(Map<String, Object?> payload) {
  String part(Object o) =>
      base64Url.encode(utf8.encode(jsonEncode(o))).replaceAll('=', '');
  return '${part({'alg': 'HS256', 'typ': 'JWT'})}.${part(payload)}.sig';
}

const t0 = 1_800_000_000; // server epoch seconds of the first mint
const idle = 30 * 60;

/// A token minted at [mintedAt] (server seconds) for one idle window.
String tokenAt(int mintedAt, {String jti = 's1'}) => jwt({
  'sub': 'u1',
  'jti': jti,
  'rat': mintedAt,
  'exp': mintedAt + idle,
  'sxp': t0 + 12 * 60 * 60,
});

http.Response ok([Object body = const {'ok': true, 'items': <Object>[]}]) =>
    http.Response(
      jsonEncode(body),
      200,
      headers: {'content-type': 'application/json'},
    );

void main() {
  const storage = FlutterSecureStorage();
  late int nowMs;
  late List<String> paths;
  late Future<http.Response> Function(http.Request) onRenew;

  /// Let the fire-and-forget renewal run to completion.
  Future<void> settle() async {
    for (var i = 0; i < 5; i++) {
      await pumpEventQueue();
    }
  }

  setUp(() async {
    FlutterSecureStorage.setMockInitialValues({});
    nowMs = t0 * 1000;
    paths = [];
    onRenew = (_) async =>
        ok({'access_token': tokenAt(t0 + 6 * 60, jti: 's1')});
    ApiClient().debugConfigure(
      client: MockClient((req) {
        paths.add(req.url.path);
        if (req.url.path.endsWith(ApiClient.sessionRenewPath)) {
          return onRenew(req);
        }
        return Future.value(ok());
      }),
      timeout: const Duration(seconds: 5),
      nowMs: () => nowMs,
    );
    await ApiClient().setTenant('acme');
    await ApiClient().setToken(tokenAt(t0));
  });

  int renewCalls() =>
      paths.where((p) => p.endsWith(ApiClient.sessionRenewPath)).length;

  group('token age', () {
    test('a request under five minutes in renews nothing', () async {
      nowMs = (t0 + 5 * 60 - 1) * 1000;
      await ApiClient().get('/invoices');
      await settle();
      expect(renewCalls(), 0);
    });

    test(
      'a foreground request at five minutes renews and stores the token',
      () async {
        nowMs = (t0 + 5 * 60) * 1000;
        await ApiClient().get('/invoices');
        await settle();
        expect(renewCalls(), 1);
        expect(await storage.read(key: 'auth_token'), tokenAt(t0 + 6 * 60));
        // The fresh token restarts the clock: the next request renews nothing.
        await ApiClient().get('/invoices');
        await settle();
        expect(renewCalls(), 1);
      },
    );

    test('a request answered in the background renews nothing', () async {
      ApiClient().noteLifecycleState(AppLifecycleState.paused);
      nowMs = (t0 + 10 * 60) * 1000;
      await ApiClient().get('/invoices');
      await settle();
      expect(renewCalls(), 0);

      ApiClient().noteLifecycleState(AppLifecycleState.resumed);
      await ApiClient().get('/invoices');
      await settle();
      expect(renewCalls(), 1);
    });

    test('a refused request still counts as the user working', () async {
      ApiClient().debugConfigure(
        client: MockClient((req) async {
          paths.add(req.url.path);
          if (req.url.path.endsWith(ApiClient.sessionRenewPath)) {
            return ok({'access_token': tokenAt(t0 + 6 * 60)});
          }
          return http.Response(jsonEncode({'detail': 'nope'}), 409);
        }),
        timeout: const Duration(seconds: 5),
        nowMs: () => nowMs,
      );
      await ApiClient().setToken(tokenAt(t0));
      nowMs = (t0 + 6 * 60) * 1000;
      await expectLater(
        ApiClient().patch('/invoices/1', const {}),
        throwsA(isA<ApiException>()),
      );
      await settle();
      expect(renewCalls(), 1);
    });
  });

  test('the triggering request does not wait for the renewal', () async {
    final held = Completer<http.Response>();
    onRenew = (_) => held.future;
    nowMs = (t0 + 6 * 60) * 1000;

    // Answered while the renewal is still unanswered.
    expect(await ApiClient().get('/invoices'), {
      'ok': true,
      'items': <Object>[],
    });
    await settle();
    expect(paths, hasLength(2));
    expect(paths.first, endsWith('/invoices'));
    expect(paths.last, endsWith(ApiClient.sessionRenewPath));
    expect(ApiClient().debugRenewing, isTrue);

    held.complete(ok({'access_token': tokenAt(t0 + 6 * 60)}));
    await settle();
    expect(ApiClient().debugRenewing, isFalse);
  });

  test('only one renewal is ever in flight', () async {
    final held = Completer<http.Response>();
    onRenew = (_) => held.future;
    nowMs = (t0 + 6 * 60) * 1000;

    await Future.wait([
      ApiClient().get('/a'),
      ApiClient().get('/b'),
      ApiClient().getList('/c'),
    ]);
    await ApiClient().post('/d', const {});
    await settle();
    expect(renewCalls(), 1);

    held.complete(ok({'access_token': tokenAt(t0 + 6 * 60)}));
    await settle();
    expect(renewCalls(), 1);
  });

  group('session_renewal_refused', () {
    setUp(() {
      onRenew = (_) async => http.Response(
        jsonEncode({
          'detail': {
            'code': ApiClient.sessionRenewalRefusedCode,
            'message': 'Sign in again to continue.',
          },
        }),
        403,
        headers: {'content-type': 'application/json'},
      );
    });

    test('keeps the session and never asks again for that token', () async {
      nowMs = (t0 + 6 * 60) * 1000;
      await ApiClient().get('/invoices');
      await settle();
      expect(renewCalls(), 1);
      // Not signed out: the token runs out its own exp.
      expect(ApiClient().hasToken, isTrue);
      expect(await storage.read(key: 'auth_token'), tokenAt(t0));

      // No retry loop, however many requests follow.
      nowMs = (t0 + 20 * 60) * 1000;
      await ApiClient().get('/invoices');
      await ApiClient().get('/invoices');
      await settle();
      expect(renewCalls(), 1);
      expect(ApiClient().hasToken, isTrue);
    });
  });

  test('a failed renewal is retried only after the back-off', () async {
    onRenew = (_) async => http.Response('boom', 503);
    nowMs = (t0 + 6 * 60) * 1000;
    await ApiClient().get('/invoices');
    await settle();
    expect(renewCalls(), 1);
    expect(ApiClient().hasToken, isTrue);

    nowMs += ApiClient.renewalRetryAfter.inMilliseconds - 1;
    await ApiClient().get('/invoices');
    await settle();
    expect(renewCalls(), 1);

    nowMs += 1;
    await ApiClient().get('/invoices');
    await settle();
    expect(renewCalls(), 2);
  });

  group('resume', () {
    test('past exp: the session ends with no request at all', () async {
      ApiClient().noteLifecycleState(AppLifecycleState.paused);
      nowMs = (t0 + idle) * 1000;
      ApiClient().noteLifecycleState(AppLifecycleState.resumed);

      expect(await ApiClient().endExpiredSession(), isTrue);
      expect(paths, isEmpty);
      expect(ApiClient().hasToken, isFalse);
      expect(await storage.read(key: 'auth_token'), isNull);
    });

    test('before exp: the session stays and nothing is sent', () async {
      nowMs = (t0 + idle - 1) * 1000;
      expect(await ApiClient().endExpiredSession(), isFalse);
      expect(paths, isEmpty);
      expect(ApiClient().hasToken, isTrue);
    });

    test('a refused session still ends at its own exp', () async {
      onRenew = (_) async => http.Response(
        jsonEncode({
          'detail': {'code': ApiClient.sessionRenewalRefusedCode},
        }),
        403,
      );
      nowMs = (t0 + 6 * 60) * 1000;
      await ApiClient().get('/invoices');
      await settle();
      nowMs = (t0 + idle) * 1000;
      expect(await ApiClient().endExpiredSession(), isTrue);
      expect(ApiClient().hasToken, isFalse);
    });
  });
}
