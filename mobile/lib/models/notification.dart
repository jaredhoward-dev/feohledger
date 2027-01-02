/// In-app notification-center entity. Mirrors the backend
/// `NotificationResponse` shape (see `backend/app/schemas/notification.py` +
/// `backend/app/api/notifications.py`).
///
/// Named `AppNotification` to avoid clashing with the `flutter_local_notifications`
/// / FCM `Notification` types pulled in by `push_service`.
class AppNotification {
  final String id;
  final String eventType;

  /// `invoice` | `contract` | `exception` | `payment_run` | … (backend
  /// default `invoice`). With [eventType] and [entityId] it decides what the
  /// row opens: [link].
  final String entityType;
  final String? entityId;
  final String title;
  final String? body;

  /// `null` == unread. Set to a timestamp once the recipient marks it read.
  final DateTime? readAt;
  final DateTime createdAt;

  AppNotification({
    required this.id,
    required this.eventType,
    required this.entityType,
    this.entityId,
    required this.title,
    this.body,
    this.readAt,
    required this.createdAt,
  });

  bool get isRead => readAt != null;

  /// What this row opens, shared with a push notification's tap.
  NotificationLink get link => NotificationLink(
        entityType: entityType,
        eventType: eventType,
        entityId: entityId,
      );

  factory AppNotification.fromJson(Map<String, dynamic> json) {
    return AppNotification(
      id: json['id'] as String,
      eventType: json['event_type'] as String? ?? 'unknown',
      entityType: json['entity_type'] as String? ?? 'invoice',
      entityId: json['entity_id'] as String?,
      title: json['title'] as String? ?? '',
      body: json['body'] as String?,
      readAt: _parseDate(json['read_at']),
      createdAt: _parseDate(json['created_at']) ??
          DateTime.fromMillisecondsSinceEpoch(0),
    );
  }

  /// A read copy of this row — used for optimistic in-memory updates so the UI
  /// reflects a mark-read without a refetch.
  AppNotification copyMarkedRead(DateTime when) => AppNotification(
        id: id,
        eventType: eventType,
        entityType: entityType,
        entityId: entityId,
        title: title,
        body: body,
        readAt: readAt ?? when,
        createdAt: createdAt,
      );

  Map<String, dynamic> toJson() => {
        'id': id,
        'event_type': eventType,
        'entity_type': entityType,
        'entity_id': entityId,
        'title': title,
        'body': body,
        'read_at': readAt?.toIso8601String(),
        'created_at': createdAt.toIso8601String(),
      };

  static DateTime? _parseDate(Object? v) {
    if (v is! String || v.isEmpty) return null;
    return DateTime.tryParse(v);
  }
}

/// What a notification is about, as an in-app row or a push's `data` map
/// names it, and so what a tap on either opens (decisions §1001).
///
/// This is the phone's half of the web's `notificationHref.ts`. The two are
/// compared by `test/models/notification_routes_parity_test.dart`, which
/// reads the web's map: a type or event added there has to be decided here.
/// Whether the reader's role may open the screen is not decided here; see
/// `screens/notification_routes.dart`.
class NotificationLink {
  final String entityType;
  final String eventType;
  final String? entityId;

  /// The workspace a push was sent for (its organization's id), or null when
  /// the push named none. Always null on an in-app row's link: the row was
  /// read from the workspace that is signed in.
  final String? workspaceId;

  const NotificationLink({
    required this.entityType,
    this.eventType = '',
    this.entityId,
    this.workspaceId,
  });

  /// Whether a push with this link was sent for the workspace whose
  /// organization is [organizationId]. A push outlives its session in the
  /// phone's tray, so its record may be opened only when this holds
  /// (backend decisions §1029). One that names no workspace is nobody's.
  bool isForWorkspace(String? organizationId) =>
      workspaceId != null && workspaceId == organizationId;

  /// The link a push carries (`notification_dispatch.push_data`), or null when
  /// it names nothing. An `invoice_id` alone still names an invoice.
  static NotificationLink? fromPushData(Map<String, dynamic> data) {
    String? text(String key) {
      final value = data[key];
      return value is String && value.isNotEmpty ? value : null;
    }

    final invoiceId = text('invoice_id');
    final entityType =
        text('entity_type') ?? (invoiceId == null ? null : 'invoice');
    if (entityType == null) return null;
    return NotificationLink(
      entityType: entityType,
      eventType: text('event_type') ?? '',
      entityId: text('entity_id') ??
          (entityType == 'invoice' ? invoiceId : null),
      workspaceId: text('workspace_id'),
    );
  }

  /// The `organization` events the web opens a settings section for. Any other
  /// event filed under that generic type opens nothing there either.
  static const organizationEvents = {
    'erp_connection_expiring',
    'erp_call_quota',
    'partner_linked',
  };

  NotificationDestination get destination {
    NotificationDestination withId(NotificationDestination d) =>
        entityId == null ? NotificationDestination.nowhere : d;
    return switch (entityType) {
      'invoice' => withId(NotificationDestination.invoice),
      'contract' => withId(NotificationDestination.contract),
      'exception' => withId(NotificationDestination.exception),
      // The app has no run detail: the Runs tab opens with the run marked,
      // so an id is not needed.
      'payment_run' => NotificationDestination.paymentRuns,
      'workflow_definition' => NotificationDestination.workflows,
      'cash_position' => NotificationDestination.cashFlow,
      // The phone's workspace settings hold the company profile and invoice
      // defaults only: no accounting-system connection, no partner.
      'organization' => organizationEvents.contains(eventType)
          ? NotificationDestination.webOnly
          : NotificationDestination.nowhere,
      'billing' || 'privacy_request' => NotificationDestination.webOnly,
      _ => NotificationDestination.nowhere,
    };
  }
}

/// Where a [NotificationLink] leads.
enum NotificationDestination {
  invoice,
  contract,
  exception,
  paymentRuns,
  workflows,
  cashFlow,

  /// The web opens a page for it; the phone has no such screen.
  webOnly,

  /// Nothing to open: the record's id is missing, or the type is newer than
  /// this build.
  nowhere,
}
