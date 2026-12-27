import 'package:material_ui/material_ui.dart';

import 'package:feohledger_mobile/l10n/enum_labels.dart';
import 'package:feohledger_mobile/l10n/gen/app_localizations.dart';
import 'package:feohledger_mobile/models/notification.dart';
import 'package:feohledger_mobile/utils/dates.dart';
import 'package:feohledger_mobile/widgets/labelled_icon_button.dart';

/// One row in the notification center: event label, title, optional body and a
/// short relative time. Unread rows carry a leading dot + bolder title.
/// Composes a single screen-reader announcement (WCAG 1.3.1 / 4.1.2).
///
/// A row that opens nothing has no [onTap] and is not announced as a button;
/// [note] says why, and [onMarkRead] puts a button of its own beside the row,
/// since there is no tap to mark it read.
class NotificationListTile extends StatelessWidget {
  final AppNotification notification;
  final VoidCallback? onTap;

  /// Why the row opens nothing here, shown under it and announced with it.
  final String? note;

  /// Marks the row read without opening anything; null shows no button.
  final VoidCallback? onMarkRead;

  const NotificationListTile({
    super.key,
    required this.notification,
    this.onTap,
    this.note,
    this.onMarkRead,
  });

  /// "5 minutes ago" / "3 hours ago" / "2 days ago" (ICU plurals, so each
  /// locale inflects the count), then a localized date past a week.
  String _relativeTime(AppLocalizations l) {
    final delta = DateTime.now().difference(notification.createdAt);
    if (delta.inMinutes < 1) return l.relativeTimeJustNow;
    if (delta.inMinutes < 60) return l.relativeTimeMinutesAgo(delta.inMinutes);
    if (delta.inHours < 24) return l.relativeTimeHoursAgo(delta.inHours);
    if (delta.inDays < 7) return l.relativeTimeDaysAgo(delta.inDays);
    return formatDate(notification.createdAt.toLocal());
  }

  String _semanticLabel(AppLocalizations l) {
    final parts = <String>[
      if (!notification.isRead) l.notificationUnread,
      notificationEventLabel(l, notification.eventType),
      notification.title,
      if (notification.body != null && notification.body!.isNotEmpty)
        notification.body!,
      _relativeTime(l),
      ?note,
    ];
    return parts.join(', ');
  }

  @override
  Widget build(BuildContext context) {
    final l = AppLocalizations.of(context);
    final unread = !notification.isRead;
    final row = Semantics(
      // Its own node, so the mark-read button beside it stays separate.
      container: true,
      label: _semanticLabel(l),
      button: onTap != null,
      // The row's tap rides on the labelled node itself: excludeSemantics
      // drops the ListTile's own action, so without it the row would be a
      // named "button" that does nothing for TalkBack (#846).
      onTap: onTap,
      excludeSemantics: true,
      child: ListTile(
        contentPadding: const EdgeInsets.symmetric(horizontal: 16, vertical: 4),
        onTap: onTap,
        leading: Icon(
          unread ? Icons.circle : Icons.circle_outlined,
          size: 12,
          // Deep blue clears AA at this size; the outlined glyph marks read.
          color: unread ? Colors.blue.shade700 : Colors.grey.shade500,
        ),
        title: Text(
          notification.title,
          style: TextStyle(
            fontWeight: unread ? FontWeight.w700 : FontWeight.w500,
          ),
          overflow: TextOverflow.ellipsis,
        ),
        subtitle: Padding(
          padding: const EdgeInsets.only(top: 4),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              if (notification.body != null && notification.body!.isNotEmpty)
                Padding(
                  padding: const EdgeInsets.only(bottom: 4),
                  child: Text(
                    notification.body!,
                    style: TextStyle(
                      color: Colors.grey.shade700,
                      fontSize: 13,
                    ),
                    maxLines: 2,
                    overflow: TextOverflow.ellipsis,
                  ),
                ),
              Row(
                children: [
                  // Wraps: the longest event names do not fit a narrow phone
                  // beside the time.
                  Expanded(
                    child: Text(
                      notificationEventLabel(l, notification.eventType),
                      style: TextStyle(
                        color: Colors.grey.shade700,
                        fontSize: 12,
                        fontWeight: FontWeight.w600,
                      ),
                    ),
                  ),
                  const SizedBox(width: 8),
                  Text(
                    _relativeTime(l),
                    style: TextStyle(
                      color: Colors.grey.shade700,
                      fontSize: 12,
                    ),
                  ),
                ],
              ),
              if (note != null)
                Padding(
                  padding: const EdgeInsets.only(top: 4),
                  child: Text(
                    note!,
                    style: TextStyle(color: Colors.grey.shade700, fontSize: 12),
                  ),
                ),
            ],
          ),
        ),
      ),
    );
    if (onMarkRead == null) return row;
    return Row(
      children: [
        Expanded(child: row),
        LabelledIconButton(
          label: l.notificationMarkReadNamed(notification.title),
          tooltip: l.notificationMarkRead,
          icon: const Icon(Icons.done),
          onPressed: onMarkRead,
        ),
      ],
    );
  }
}
