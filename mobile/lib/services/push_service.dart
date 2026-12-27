import 'dart:async';
import 'dart:io' show Platform;

import 'package:firebase_messaging/firebase_messaging.dart';
import 'package:material_ui/material_ui.dart';
import 'package:flutter_local_notifications/flutter_local_notifications.dart';
import 'package:flutter_secure_storage/flutter_secure_storage.dart';

import 'package:feohledger_mobile/api/endpoints.dart';
import 'package:feohledger_mobile/config.dart';
import 'package:feohledger_mobile/models/notification.dart';
import 'package:feohledger_mobile/models/push_device.dart';

/// Push notification service — Firebase Cloud Messaging.
///
/// Requires Firebase project setup:
/// - iOS: GoogleService-Info.plist in ios/Runner/
/// - Android: google-services.json in android/app/
///
/// Until Firebase is configured, all methods are no-ops that log warnings.
///
/// Dormant until push is live ([live], `AppConfig.pushLive`): [init] asks the
/// OS for no permission and registers nothing, and [registerWithBackend]
/// sends nothing. The settings screen reads the same gate for its "not live
/// yet" row, so the app never prompts for alerts that cannot arrive.
class PushService {
  static final PushService instance = PushService._();
  PushService._();

  /// Test seam over `AppConfig.pushLive`, a compile-time constant.
  @visibleForTesting
  static bool? debugPushLiveOverride;

  /// Whether push is live in this build: the one gate for asking permission,
  /// registering the device and the settings row.
  static bool get live => debugPushLiveOverride ?? AppConfig.pushLive;

  /// How many times [init] asked the OS for notification permission. A unit
  /// test cannot observe the platform prompt itself.
  @visibleForTesting
  int debugPermissionRequests = 0;

  /// Test seam over the OS permission prompt, which a unit test cannot drive
  /// (`FirebaseMessaging.instance` needs a Firebase app): answers in place of
  /// `requestPermission` when set.
  @visibleForTesting
  static Future<AuthorizationStatus> Function()? debugPermissionAnswer;

  /// Test seam: forget a refusal recorded by an earlier [init] on this
  /// singleton, as a fresh launch would.
  @visibleForTesting
  void debugResetPermission() => _permissionDenied = false;

  /// Root navigator key, wired into `MaterialApp.navigatorKey` in main.dart.
  static final GlobalKey<NavigatorState> navigatorKey = GlobalKey<NavigatorState>();

  /// What a tapped notification asked to open, held until the root
  /// `AuthGate` can show it.
  ///
  /// This service never pushes a route itself. A tap can arrive while the app
  /// is booting, signed out, biometric-locked or on the blocking Terms /
  /// Privacy accept step (decisions §498) — pushing an invoice detail from
  /// here put an approvable invoice on top of that step, and the server does
  /// not gate on the flag. The gate is the one place that knows whether the
  /// app shell is reachable, so it opens the link then, and only then, by the
  /// notification center's own route map and role gates. It is also what
  /// compares the workspace the push was sent for with the one signed in
  /// (decisions §1029).
  final ValueNotifier<NotificationLink?> pendingLink =
      ValueNotifier<NotificationLink?>(null);

  /// Record the deep link a notification's [data] carries
  /// ([NotificationLink.fromPushData]).
  /// The FCM tap handlers call this; tests call it directly, since a unit test
  /// cannot build a `RemoteMessage` delivery.
  void openFromNotification(Map<String, dynamic> data) {
    final link = NotificationLink.fromPushData(data);
    if (link == null) {
      debugPrint('[push] Tap named nothing to navigate to');
      return;
    }
    pendingLink.value = link;
  }

  /// The gate takes the link as it opens it, so it opens once.
  NotificationLink? takePendingLink() {
    final link = pendingLink.value;
    pendingLink.value = null;
    return link;
  }

  bool _initialized = false;

  /// The OS refused notifications this launch: a registration kept from an
  /// earlier launch is still named at sign-out, and is not registered again.
  bool _permissionDenied = false;
  String? _fcmToken;

  String? get fcmToken => _fcmToken;

  /// Test seam: stands in for an `onRegistered` emission without a Firebase
  /// app, which a unit test cannot initialize.
  @visibleForTesting
  void debugSetRegistration(String? id) => _fcmToken = id;

  /// Test seam: an `onRegistered` emission, with everything it sets off.
  @visibleForTesting
  void debugEmitRegistration(String id) => _onRegistered(id);

  final _storage = const FlutterSecureStorage();

  /// Where the registration is kept between launches. A device fact, like
  /// the display language: `ApiClient.clearSession` leaves it alone.
  static const _registrationKey = 'push_registration_id';

  /// What a sign-out tells the server about this phone
  /// (`POST /api/auth/logout`'s `device`), or null when there is nothing to
  /// name: push is not [live], or the phone holds no registration.
  ///
  /// The server removes the registration only if this id is still the one
  /// stored for the membership being left, so a stale id removes nothing.
  /// It covers the unregistration sent first ([unregisterFromBackend]) when
  /// that one is lost.
  PushDevice? get signOutDevice {
    if (!live) return null;
    final id = _fcmToken;
    if (id == null || id.isEmpty) return null;
    return PushDevice(token: id, platform: _platform);
  }

  /// Reads back the registration an earlier launch was issued.
  ///
  /// `onRegistered` is the only source of the id and is not relied on to
  /// fire on every launch, so without this a relaunched app could hold no id
  /// at all: nothing to send on sign-in ([registerWithBackend]) and nothing
  /// to name on sign-out ([signOutDevice]). A newer id from `onRegistered`
  /// replaces it.
  Future<void> _restoreRegistration() async {
    if (_fcmToken != null) return;
    try {
      final stored = await _storage.read(key: _registrationKey);
      if (stored != null && stored.isNotEmpty) _fcmToken ??= stored;
    } catch (e) {
      debugPrint('[push] Stored registration unreadable: ${e.runtimeType}');
    }
  }

  Future<void> _rememberRegistration(String id) async {
    try {
      await _storage.write(key: _registrationKey, value: id);
    } catch (e) {
      debugPrint('[push] Registration not stored: ${e.runtimeType}');
    }
  }

  /// Sends this device's current FCM registration to the backend, if FCM has
  /// issued one. The auth gate calls this on every sign-in (fresh login or a
  /// restored session): the registration attempted during [init] runs before
  /// any session exists, so without this a device would only ever reach the
  /// backend if its identifier happened to change while signed in.
  Future<void> registerWithBackend() async {
    if (!live || _permissionDenied) return;
    final id = _fcmToken;
    if (id == null) return;
    await _registerToken(id);
  }

  /// Stops the workspace this session is signed in to from pushing to this
  /// device (`DELETE /api/notifications/device-token`). A registration
  /// belongs to one membership, so the app removes it before the session
  /// ends, on sign-out and on leaving for another workspace alike, while
  /// the token that may remove it is still valid.
  ///
  /// Sent whenever push is [live], with or without a registration held in
  /// memory: an earlier launch may have registered this device, and removing
  /// one that is not there is harmless. Best effort, like registration: a
  /// failure (offline, an expired session) must never block the sign-out, so
  /// it is given [unregisterTimeout] and no longer. An answer that arrives
  /// after that is ignored; a late 401 cannot touch whatever session exists
  /// by then (`ApiClient._handleUnauthorized`).
  Future<void> unregisterFromBackend() async {
    if (!live) return;
    try {
      await NotificationApi.unregisterDeviceToken(_platform)
          .timeout(unregisterTimeout);
      debugPrint('[push] Device unregistered ($_platform)');
    } catch (e) {
      debugPrint('[push] Device unregistration failed: ${e.runtimeType}');
    }
  }

  /// How long a sign-out waits for the unregistration before going on.
  static const unregisterTimeout = Duration(seconds: 3);

  static String get _platform => Platform.isIOS ? 'ios' : 'android';

  final _localNotifications = FlutterLocalNotificationsPlugin();

  /// Initialize FCM and request permissions — only once push is [live].
  /// Call once from main.dart after Firebase.initializeApp().
  Future<void> init() async {
    if (_initialized) return;
    if (!live) {
      debugPrint('[push] Not live yet: no permission prompt, no registration');
      return;
    }

    // Before anything that can fail or return early: the id an earlier
    // launch was issued is still this phone's, whatever happens below.
    await _restoreRegistration();

    try {
      // Request permission (iOS prompts user, Android 13+ prompts too)
      debugPermissionRequests++;
      final answer = debugPermissionAnswer;
      final status = answer != null
          ? await answer()
          : (await FirebaseMessaging.instance.requestPermission(
              alert: true,
              badge: true,
              sound: true,
            )).authorizationStatus;

      if (status == AuthorizationStatus.denied) {
        debugPrint('[push] Notification permission denied');
        _permissionDenied = true;
        return;
      }

      // Register this app instance with FCM. Since firebase_messaging 17 the
      // device's push identity is its Firebase Installation ID (FID), delivered
      // on `onRegistered` — on the first registration and again whenever it
      // changes — replacing the deprecated `getToken()` + `onTokenRefresh`
      // pair. Subscribe BEFORE calling `register()` so the first FID cannot be
      // emitted into a stream nobody is listening to yet.
      FirebaseMessaging.instance.onRegistered.listen(_onRegistered);
      await FirebaseMessaging.instance.register();

      // Initialize local notifications for foreground display. The small icon
      // is a white silhouette: Android draws it from alpha alone, so the
      // launcher tile would show as a solid white square.
      await _localNotifications.initialize(
        settings: const InitializationSettings(
          android: AndroidInitializationSettings('@drawable/ic_notification'),
          iOS: DarwinInitializationSettings(),
        ),
      );

      // Handle foreground messages
      FirebaseMessaging.onMessage.listen(_handleForegroundMessage);

      // Handle background message taps (app was in background)
      FirebaseMessaging.onMessageOpenedApp.listen(_handleMessageTap);

      // A tap that launched the app from terminated never reaches
      // onMessageOpenedApp; it is delivered once here. Held like any other
      // until the gate can open it.
      final initial = await FirebaseMessaging.instance.getInitialMessage();
      if (initial != null) _handleMessageTap(initial);

      _initialized = true;
      debugPrint('[push] Push notifications initialized');
    } catch (e) {
      debugPrint('[push] Init failed (Firebase not configured?): $e');
    }
  }

  void _onRegistered(String fid) {
    _fcmToken = fid;
    debugPrint('[push] FCM registration updated');
    unawaited(_rememberRegistration(fid));
    unawaited(_registerToken(fid));
  }

  void _handleForegroundMessage(RemoteMessage message) {
    debugPrint('[push] Foreground message: ${message.notification?.title}');

    final notification = message.notification;
    if (notification == null) return;

    // Show local notification since FCM doesn't auto-show in foreground
    _localNotifications.show(
      id: notification.hashCode,
      title: notification.title,
      body: notification.body,
      notificationDetails: const NotificationDetails(
        android: AndroidNotificationDetails(
          'feoh_approvals',
          'Approval Notifications',
          channelDescription: 'Invoice approval requests and status updates',
          importance: Importance.high,
          priority: Priority.high,
        ),
        iOS: DarwinNotificationDetails(),
      ),
    );
  }

  void _handleMessageTap(RemoteMessage message) {
    debugPrint('[push] Message tapped');
    openFromNotification(message.data);
  }

  /// Best-effort registration of [token] for this device's [platform] with
  /// the backend (`POST /api/notifications/device-token`). Mirrors the
  /// try/catch-and-log discipline of the rest of this service — a failure
  /// here (no network, not yet authenticated) must never crash or block push
  /// setup. Before login it fails (the caller has no JWT yet) — and push init
  /// runs before session restore, so on a cold start it always does. The
  /// `onRegistered` stream does not help there: it fires only when the
  /// identifier changes, not on every launch. [registerWithBackend] is the
  /// retry, called by the auth gate on every sign-in.
  Future<void> _registerToken(String token) async {
    final platform = _platform;
    try {
      await NotificationApi.registerDeviceToken(token, platform);
      debugPrint('[push] Device token registered ($platform)');
    } catch (e) {
      debugPrint(
        '[push] Device token registration failed (not logged in yet?): '
        '${e.runtimeType}',
      );
    }
  }
}
