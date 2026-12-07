import 'package:material_ui/material_ui.dart';

import 'package:feohledger_mobile/config.dart';
import 'package:feohledger_mobile/l10n/gen/app_localizations.dart';
import 'package:feohledger_mobile/stores/org_currency_store.dart';
import 'package:feohledger_mobile/widgets/notification_bell.dart';

/// The app bar of every bottom-tab root: the workspace's round initial, the
/// workspace name as the title, then the screen's own [actions], then the
/// [NotificationBell]. A tab root carries no page title: the selected tab
/// already names the page, and the workspace is the context a user switching
/// between several needs to see.
///
/// The name is the organization's display name ([OrgCurrencyStore.name],
/// loaded once per session start by the home shell). Until it lands, and if
/// the read fails or the app is offline, the bar shows the session's tenant
/// slug instead — never an empty title and never a spinner — and swaps to the
/// display name when it arrives. With neither (no session tenant, which a
/// signed-in shell should never meet), it names the app rather than leave a
/// blank title beside a "?". The avatar's letter follows whichever is shown.
/// The bar itself starts no read.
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

  /// The workspace name: the organization's display name once loaded, else
  /// the session's tenant slug, else `null` (no session tenant).
  static String? get workspaceName {
    final slug = AppConfig.tenantSlug?.trim();
    return OrgCurrencyStore.instance.name ??
        (slug == null || slug.isEmpty ? null : slug);
  }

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
    return AppBar(
      key: const ValueKey('workspace-app-bar'),
      automaticallyImplyLeading: false,
      // Rebuilds the title alone when the display name lands or the session
      // ends.
      title: ListenableBuilder(
        listenable: OrgCurrencyStore.instance,
        builder: (context, _) {
          final name =
              workspaceName ?? AppLocalizations.of(context).shellAppName;
          return Row(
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
          );
        },
      ),
      actions: [...actions, const NotificationBell()],
      bottom: bottom,
    );
  }
}
