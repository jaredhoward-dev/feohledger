// PushService.registerWithBackend — the sign-in retry for the device
// registration that push init attempts before any session exists. Without it
// a device only reached the backend if its FCM identifier changed while the
// user was signed in, because `onRegistered` fires on change, not per launch.

import 'dart:convert';

import 'package:firebase_messaging/firebase_messaging.dart';
import 'package:flutter_secure_storage/flutter_secure_storage.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';

import 'package:feohledger_mobile/api/api_client.dart';
import 'package:feohledger_mobile/services/push_service.dart';

void main() {
  late List<http.Request> requests;

  setUp(() {
    // These pin the registration as it runs once push is live; the dormant
    // build (the default) is pinned at the bottom.
    PushService.debugPushLiveOverride = true;
    FlutterSecureStorage.setMockInitialValues({});
    requests = [];
    ApiClient().debugConfigure(
      client: MockClient((req) async {
        requests.add(req);
        return http.Response(
          jsonEncode({'platform': 'android', 'updated_at': '2026-01-01T00:00:00Z'}),
          200,
          headers: {'content-type': 'application/json'},
        );
      }),
    );
  });

  tearDown(() {
    PushService.debugPushLiveOverride = null;
    PushService.debugPermissionAnswer = null;
    PushService.instance.debugResetPermission();
    PushService.instance.debugPermissionRequests = 0;
    PushService.instance.debugSetRegistration(null);
    ApiClient().debugConfigure();
  });

  test('sends the current FCM registration to the device-token endpoint', () async {
    PushService.instance.debugSetRegistration('fid-123');

    await PushService.instance.registerWithBackend();

    expect(requests, hasLength(1));
    expect(requests.single.method, 'POST');
    expect(requests.single.url.path, endsWith('/notifications/device-token'));
    final body = jsonDecode(requests.single.body) as Map<String, dynamic>;
    expect(body['token'], 'fid-123');
  });

  test('sends nothing before FCM has issued a registration', () async {
    await PushService.instance.registerWithBackend();

    expect(requests, isEmpty);
  });

  test('a backend refusal is logged, never thrown into the auth gate', () async {
    ApiClient().debugConfigure(
      client: MockClient((req) async => http.Response('{"detail":"no"}', 401)),
    );
    PushService.instance.debugSetRegistration('fid-123');

    await expectLater(PushService.instance.registerWithBackend(), completes);
  });

  group('the registration between launches', () {
    // `onRegistered` is the only source of the id and is not relied on to
    // fire on every launch; a relaunched app that held none could neither
    // register on sign-in nor name itself on sign-out.
    test('an issued registration is kept on the device', () async {
      PushService.instance.debugEmitRegistration('fid-123');
      await Future<void>.delayed(Duration.zero);

      expect(
        await const FlutterSecureStorage().read(key: 'push_registration_id'),
        'fid-123',
      );
    });

    test('init reads it back, for sign-in and for sign-out', () async {
      FlutterSecureStorage.setMockInitialValues({
        'push_registration_id': 'fid-earlier',
      });

      // No Firebase app in a unit test: init stops at the permission call,
      // after the stored registration is read.
      await PushService.instance.init();

      final device = PushService.instance.signOutDevice;
      expect(device?.token, 'fid-earlier');
      expect(device?.platform, 'android');
      expect(device?.toJson(), {'token': 'fid-earlier', 'platform': 'android'});
      expect(device.toString(), isNot(contains('fid-earlier')));
      await PushService.instance.registerWithBackend();
      expect(jsonDecode(requests.single.body)['token'], 'fid-earlier');
    });

    test('a registration issued this launch is not replaced by the stored one',
        () async {
      FlutterSecureStorage.setMockInitialValues({
        'push_registration_id': 'fid-earlier',
      });
      PushService.instance.debugSetRegistration('fid-now');

      await PushService.instance.init();

      expect(PushService.instance.signOutDevice?.token, 'fid-now');
    });

    test('nothing is named without a registration', () {
      expect(PushService.instance.signOutDevice, isNull);
    });
  });

  group('while push is not live', () {
    setUp(() => PushService.debugPushLiveOverride = null);

    test('the build default is not live', () {
      expect(PushService.live, isFalse);
    });

    test('init asks the OS for no notification permission', () async {
      await PushService.instance.init();

      expect(PushService.instance.debugPermissionRequests, 0);
    });

    test('a held registration is not named at sign-out', () {
      PushService.instance.debugSetRegistration('fid-123');

      expect(PushService.instance.signOutDevice, isNull);
    });

    test('init reads no stored registration', () async {
      FlutterSecureStorage.setMockInitialValues({
        'push_registration_id': 'fid-earlier',
      });

      await PushService.instance.init();

      expect(PushService.instance.fcmToken, isNull);
    });

    test('a held registration is not sent to the backend', () async {
      PushService.instance.debugSetRegistration('fid-123');

      await PushService.instance.registerWithBackend();

      expect(requests, isEmpty);
    });
  });

  test('once live, init asks for the permission', () async {
    PushService.debugPushLiveOverride = true;

    // No Firebase app in a unit test: the call after the count throws, and
    // init logs it rather than failing.
    await PushService.instance.init();

    expect(PushService.instance.debugPermissionRequests, 1);
  });

  group('when the OS refuses notification permission', () {
    setUp(() {
      PushService.debugPermissionAnswer = () async => AuthorizationStatus.denied;
    });

    test('the device is not registered with the backend', () async {
      PushService.instance.debugSetRegistration('fid-123');

      await PushService.instance.init();
      await PushService.instance.registerWithBackend();

      expect(PushService.instance.debugPermissionRequests, 1);
      expect(requests, isEmpty);
    });

    test('a registration kept from an earlier launch is still named at sign-out', () async {
      FlutterSecureStorage.setMockInitialValues({
        'push_registration_id': 'fid-earlier',
      });

      await PushService.instance.init();

      expect(PushService.instance.signOutDevice?.token, 'fid-earlier');
      await PushService.instance.registerWithBackend();
      expect(requests, isEmpty);
    });

    test('a later launch with permission granted registers again', () async {
      PushService.instance.debugSetRegistration('fid-123');
      await PushService.instance.init();
      await PushService.instance.registerWithBackend();
      expect(requests, isEmpty);

      // A fresh launch, permission granted in the system settings meanwhile.
      PushService.instance.debugResetPermission();
      PushService.debugPermissionAnswer = () async => AuthorizationStatus.authorized;
      await PushService.instance.init();
      await PushService.instance.registerWithBackend();

      expect(requests, hasLength(1));
      expect(jsonDecode(requests.single.body)['token'], 'fid-123');
    });
  });
}
