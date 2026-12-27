// The phone's device session (decisions §796): a sign-in that holds a device
// credential trades it at `POST /api/auth/session/device` for a fresh access
// token instead of signing the person out when the token expires — before a
// foreground request with an expired token, and once after a 401 on the
// token still held. Never from the background, never while `AuthGate` holds
// trades for the device check, and a refused credential ends the session.
import 'dart:async';
import 'dart:convert';
import 'dart:io';
import 'dart:ui' show AppLifecycleState;

import 'package:flutter_secure_storage/flutter_secure_storage.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';

import 'package:feohledger_mobile/api/api_client.dart';
import 'package:feohledger_mobile/services/camera_capture.dart';

String jwt(Map<String, Object?> payload) {
  String part(Object o) =>
      base64Url.encode(utf8.encode(jsonEncode(o))).replaceAll('=', '');
  return '${part({'alg': 'HS256', 'typ': 'JWT'})}.${part(payload)}.sig';
}

const t0 = 1_800_000_000; // server epoch seconds of the first mint
const idle = 30 * 60;
const day = 24 * 60 * 60;

/// A token minted at [mintedAt] (server seconds) for one idle window, in a
/// device session that runs for 90 days.
String tokenAt(int mintedAt) => jwt({
  'sub': 'u1',
  'jti': 's1',
  'rat': mintedAt,
  'exp': mintedAt + idle,
  'sxp': t0 + 90 * day,
});

http.Response json(Object body, [int status = 200]) => http.Response(
  jsonEncode(body),
  status,
  headers: {'content-type': 'application/json'},
);

void main() {
  const storage = FlutterSecureStorage();
  late int nowMs;
  late List<http.Request> requests;
  late Future<http.Response> Function(http.Request) onTrade;
  late Future<http.Response> Function(http.Request) onRequest;

  /// A day later, past the first token's idle window.
  int aDayLater() => (t0 + day) * 1000;

  setUp(() async {
    FlutterSecureStorage.setMockInitialValues({});
    nowMs = t0 * 1000;
    requests = [];
    onTrade = (_) async => json({
      'access_token': tokenAt(t0 + day),
      'device_token': 'fdv1.u.s1.rotated',
      'expires_at': '2027-01-01T00:00:00Z',
      'session_expires_at': '2027-03-01T00:00:00Z',
    });
    // The server accepts only the traded token.
    onRequest = (req) async =>
        req.headers['Authorization'] == 'Bearer ${tokenAt(t0 + day)}'
        ? json({'ok': true, 'items': const <Object>[]})
        : json({'detail': 'Token expired'}, 401);
    ApiClient().debugConfigure(
      client: MockClient((req) {
        requests.add(req);
        if (req.url.path.endsWith(ApiClient.deviceSessionPath)) {
          return onTrade(req);
        }
        return onRequest(req);
      }),
      timeout: const Duration(seconds: 5),
      nowMs: () => nowMs,
    );
    await ApiClient().setTenant('acme');
    await ApiClient().setDeviceToken('fdv1.u.s1.first');
    await ApiClient().setToken(tokenAt(t0));
  });

  List<http.Request> trades() => requests
      .where((r) => r.url.path.endsWith(ApiClient.deviceSessionPath))
      .toList();

  test('an expired token is traded before the request is sent', () async {
    nowMs = aDayLater();
    expect(ApiClient().tokenExpired, isTrue);

    final data = await ApiClient().get('/invoices');

    expect(data, {'ok': true, 'items': <Object>[]});
    expect(trades(), hasLength(1));
    final trade = trades().single;
    // The credential is the authentication: no bearer token is sent, and the
    // credential travels in the body only.
    expect(trade.headers.containsKey('Authorization'), isFalse);
    expect(trade.url.query, isEmpty);
    expect(jsonDecode(trade.body), {'device_token': 'fdv1.u.s1.first'});
    // The traded token went out on the request, and both were stored.
    expect(
      requests.last.headers['Authorization'],
      'Bearer ${tokenAt(t0 + day)}',
    );
    expect(await storage.read(key: 'auth_token'), tokenAt(t0 + day));
    expect(
      await storage.read(key: 'device_session_token'),
      'fdv1.u.s1.rotated',
    );
  });

  test('a 401 on the token held trades once and sends again', () async {
    // The phone's clock reads the token as live; the server does not.
    final data = await ApiClient().get('/invoices');
    expect(data, {'ok': true, 'items': <Object>[]});
    expect(trades(), hasLength(1));
    expect(
      requests.where((r) => r.url.path.endsWith('/invoices')),
      hasLength(2),
    );
    expect(ApiClient().hasDeviceSession, isTrue);
  });

  group('an invoice upload', () {
    late Directory dir;
    late File photo;

    setUp(() {
      dir = Directory.systemTemp.createTempSync('feoh_upload');
      photo = File('${dir.path}/bill.jpg')..writeAsStringSync('jpeg-bytes');
    });
    tearDown(() => dir.deleteSync(recursive: true));

    List<http.Request> uploads() =>
        requests.where((r) => r.url.path.endsWith('/invoices/upload')).toList();

    test('with an expired token trades first, then uploads once', () async {
      nowMs = aDayLater();
      expect(await CameraCapture.uploadInvoice(photo), {
        'ok': true,
        'items': <Object>[],
      });
      expect(trades(), hasLength(1));
      expect(uploads(), hasLength(1));
      expect(ApiClient().hasDeviceSession, isTrue);
    });

    test('answered 401 trades and sends the whole file again', () async {
      expect(await CameraCapture.uploadInvoice(photo), {
        'ok': true,
        'items': <Object>[],
      });
      expect(trades(), hasLength(1));
      expect(uploads(), hasLength(2));
      for (final upload in uploads()) {
        expect(upload.body, contains('jpeg-bytes'));
        expect(upload.body, contains('filename="bill.jpg"'));
        expect(upload.headers['X-Tenant-Slug'], 'acme');
      }
    });

    test('keeps the session when the trade gets no answer', () async {
      onTrade = (_) async => json({'detail': 'busy'}, 503);
      await expectLater(
        CameraCapture.uploadInvoice(photo),
        throwsA(isA<ApiException>()),
      );
      expect(ApiClient().hasDeviceSession, isTrue);
    });
  });

  test('a refused credential ends the session', () async {
    onTrade = (_) async => json({'detail': 'Session has ended'}, 401);
    nowMs = aDayLater();

    await expectLater(
      ApiClient().get('/invoices'),
      throwsA(isA<ApiException>()),
    );

    expect(ApiClient().hasToken, isFalse);
    expect(ApiClient().hasDeviceSession, isFalse);
    expect(await storage.read(key: 'auth_token'), isNull);
    expect(await storage.read(key: 'device_session_token'), isNull);
  });

  test('a renewal refusal ends it too', () async {
    onTrade = (_) async => json({
      'detail': {
        'code': 'session_renewal_refused',
        'params': {'reason': 'password_sign_in_closed'},
      },
    }, 403);
    nowMs = aDayLater();
    expect(await ApiClient().tradeDeviceSession(), DeviceTrade.ended);
  });

  test('no answer keeps the session for the next try', () async {
    onTrade = (_) async => throw const SocketLikeException();
    onRequest = (_) async => throw const SocketLikeException();
    nowMs = aDayLater();

    await expectLater(ApiClient().get('/invoices'), throwsA(anything));

    expect(ApiClient().hasDeviceSession, isTrue);
    expect(await storage.read(key: 'device_session_token'), 'fdv1.u.s1.first');
  });

  for (final status in [429, 503]) {
    test(
      'a trade answered $status leaves the session for the next try',
      () async {
        onTrade = (_) async => json({'detail': 'try again'}, status);
        nowMs = aDayLater();

        await expectLater(
          ApiClient().get('/invoices'),
          throwsA(isA<ApiException>()),
        );

        // The request went out on the expired token, was refused, and the
        // retry's trade got no answer either: the session is kept.
        expect(ApiClient().hasDeviceSession, isTrue);
        expect(
          await storage.read(key: 'device_session_token'),
          'fdv1.u.s1.first',
        );
        expect(await storage.read(key: 'auth_token'), tokenAt(t0));
      },
    );
  }

  test('a freshly traded token that is refused too ends the session', () async {
    onRequest = (_) async => json({'detail': 'User not found'}, 401);

    await expectLater(
      ApiClient().get('/invoices'),
      throwsA(isA<ApiException>()),
    );

    expect(trades(), hasLength(1));
    expect(ApiClient().hasDeviceSession, isFalse);
  });

  test(
    'a renewal landing during a trade keeps the rotated credential',
    () async {
      final gate = Completer<void>();
      final traded = onTrade;
      onTrade = (req) async {
        await gate.future;
        return traded(req);
      };
      nowMs = aDayLater();
      final trade = ApiClient().tradeDeviceSession();
      await pumpEventQueue();
      // The in-app renewal replaces the access token meanwhile.
      await ApiClient().setToken(tokenAt(t0 + day - 60));
      gate.complete();

      expect(await trade, DeviceTrade.renewed);
      // The server has retired the credential presented; the rotated one is
      // what the phone must hold.
      expect(
        await storage.read(key: 'device_session_token'),
        'fdv1.u.s1.rotated',
      );
    },
  );

  test(
    'nothing is traded from the background, and nothing ends there',
    () async {
      ApiClient().noteLifecycleState(AppLifecycleState.paused);
      nowMs = aDayLater();

      await expectLater(
        ApiClient().get('/invoices'),
        throwsA(isA<ApiException>()),
      );

      expect(trades(), isEmpty);
      // Left for the unlock in front of the person, not ended by a push
      // handler's request.
      expect(ApiClient().hasDeviceSession, isTrue);
    },
  );

  test('nothing is traded while the device check is up', () async {
    ApiClient().holdDeviceTrade(true);
    nowMs = aDayLater();

    await expectLater(
      ApiClient().get('/invoices'),
      throwsA(isA<ApiException>()),
    );

    expect(trades(), isEmpty);
    expect(ApiClient().hasDeviceSession, isTrue);

    ApiClient().holdDeviceTrade(false);
    expect(await ApiClient().get('/invoices'), {
      'ok': true,
      'items': <Object>[],
    });
    expect(trades(), hasLength(1));
  });

  test('requests at once share one trade', () async {
    final gate = Completer<void>();
    final traded = onTrade;
    onTrade = (req) async {
      await gate.future;
      return traded(req);
    };
    nowMs = aDayLater();

    final both = Future.wait([
      ApiClient().get('/invoices'),
      ApiClient().getList('/vendors'),
    ]);
    await pumpEventQueue();
    gate.complete();
    await both;

    expect(trades(), hasLength(1));
  });

  test('an expired device session is not ended on resume', () async {
    nowMs = aDayLater();
    expect(await ApiClient().endExpiredSession(), isFalse);
    expect(ApiClient().hasDeviceSession, isTrue);
  });

  test('the sign-out never trades', () async {
    nowMs = aDayLater();
    ApiClient().holdDeviceTrade(false);
    onRequest = (_) async => json({'detail': 'Token expired'}, 401);
    // The pre-send trade still runs for an expired token; what matters is
    // that a 401 answering the sign-out itself is not traded and retried.
    await expectLater(
      ApiClient().post(ApiClient.logoutPath),
      throwsA(isA<ApiException>()),
    );
    expect(
      requests.where((r) => r.url.path.endsWith(ApiClient.logoutPath)),
      hasLength(1),
    );
  });

  test('clearing the session forgets the credential', () async {
    await ApiClient().clearSession();
    expect(await storage.read(key: 'device_session_token'), isNull);
    expect(ApiClient().hasDeviceSession, isFalse);
  });
}

/// A transport failure, as `http` raises one for a dropped connection.
class SocketLikeException implements Exception {
  const SocketLikeException();
}
