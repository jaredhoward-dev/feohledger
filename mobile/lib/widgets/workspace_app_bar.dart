import 'package:material_ui/material_ui.dart';

import 'package:feohledger_mobile/config.dart';
import 'package:feohledger_mobile/widgets/notification_bell.dart';

/// The app bar of every bottom-tab root: the workspace's round initial, the
/// workspace name as the title, then the screen's own [actions], then the
/// [NotificationBell]. A tab root carries no page title: the selected tab
/// already names the page, and the workspace is the context a user switching
/// between several needs to see.
///
/// The name is the session's tenant slug (`AppConfig.tenantSlug`). No store
/// holds the organization's display name for every role at sign-in, and this
/// bar does not fetch one.
///
/// The title is not tappable and shows no dropdown arrow: there is no
/// workspace switcher yet, and a control that does nothing is a dead end.
///
/// A screen PUSHED as a route keeps a plain [AppBar] with its own title and
/// back arrow; this bar is for the tab roots only, so it never implies a
/// leading back button.
class WorkspaceAppBar extends StatelessWidget implements PreferredSizeWidget {
  /// The screen's own actions, placed before the notification bell.
  final List<Widget> actions;

  /// Shown under the toolbar, as [AppBar.bottom]: a search box, a tab bar, a
  /// segmented control.
  final PreferredSizeWidget? bottom;

  const WorkspaceAppBar({super.key, this.actions = const [], this.bottom});

  /// The workspace name shown as the title: the session's tenant slug, or an
  /// empty string before one is known.
  static String get workspaceName => AppConfig.tenantSlug ?? '';

  /// The avatar's letter: the name's first character, uppercased, or `?` for
  /// no name (the placeholder the settings profile avatar uses too).
  static String initialOf(String name) {
    final trimmed = name.trim();
    if (trimmed.isEmpty) return '?';
    return String.fromCharCode(trimmed.runes.first).toUpperCase();
  }

  @override
  Size get preferredSize =>
      Size.fromHeight(kToolbarHeight + (bottom?.preferredSize.height ?? 0));

  @override
  Widget build(BuildContext context) {
    final name = workspaceName;
    return AppBar(
      key: const ValueKey('workspace-app-bar'),
      automaticallyImplyLeading: false,
      title: Row(
        children: [
          // The letter repeats the name beside it, so it is not announced.
          ExcludeSemantics(
            child: CircleAvatar(
              key: const ValueKey('workspace-avatar'),
              radius: 16,
              child: Text(initialOf(name)),
            ),
          ),
          const SizedBox(width: 12),
          Flexible(
            child: Text(
              name,
              key: const ValueKey('workspace-name'),
              maxLines: 1,
              overflow: TextOverflow.ellipsis,
            ),
          ),
        ],
      ),
      actions: [...actions, const NotificationBell()],
      bottom: bottom,
    );
  }
}
