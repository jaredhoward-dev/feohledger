/// This phone's push registration as a sign-out names it to the server:
/// the id sent to `POST /api/notifications/device-token` and the platform it
/// was registered under.
///
/// The id is secret-like (whoever holds it can be sent this phone's
/// notifications), so it travels only in a request body: never in a URL, a
/// log line or an error message. [toString] leaves it out for that reason.
class PushDevice {
  const PushDevice({required this.token, required this.platform});

  final String token;

  /// `ios` or `android`.
  final String platform;

  /// The `device` object of `POST /api/auth/logout`'s body.
  Map<String, dynamic> toJson() => {'token': token, 'platform': platform};

  @override
  String toString() => 'PushDevice($platform)';
}
