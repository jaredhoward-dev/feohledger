import 'package:material_ui/material_ui.dart';

import 'package:feohledger_mobile/config.dart';
import 'package:feohledger_mobile/l10n/gen/app_localizations.dart';
import 'package:feohledger_mobile/widgets/external_link.dart';

/// "Email me my workspaces": a sentence saying when to use it, then a link to
/// the website's find-my-workspace page, which mails a person the sign-in
/// page of every workspace their address belongs to.
///
/// Shown in the workspace switcher and on the sign-in screen, always: what
/// either lists can be partial or empty by design (a session that came
/// through a workspace's single sign-on is told its current workspace only;
/// a refused sign-in names only the workspaces the password opens), and the
/// mailbox is the one channel that is told all of them.
///
/// It opens the website instead of sending the request from the app: the
/// public lookup endpoint requires a captcha on every deployed environment,
/// and the page is where the captcha is. The app sends nothing, so it has
/// no answer to show, and nothing on this screen depends on whether an
/// address has an account (decisions §NEW-E-2).
class WorkspaceLookupLink extends StatelessWidget {
  /// Injected by tests; defaults to the platform browser.
  final UrlOpener? opener;

  const WorkspaceLookupLink({super.key, this.opener});

  /// The website's lookup form (`frontend/src/routes/find-workspace`).
  static String get url => '${AppConfig.publicWebUrl}/find-workspace#email';

  @override
  Widget build(BuildContext context) {
    final l = AppLocalizations.of(context);
    final scheme = Theme.of(context).colorScheme;
    return Column(
      key: const ValueKey('workspace-lookup'),
      crossAxisAlignment: CrossAxisAlignment.start,
      mainAxisSize: MainAxisSize.min,
      children: [
        Text(
          l.workspaceLookupNote,
          style: TextStyle(color: scheme.onSurfaceVariant),
        ),
        // A node of its own: without the boundary the sentence above is
        // merged into the link, and a screen reader hears one long button.
        Semantics(
          container: true,
          child: ExternalLink(
            text: l.workspaceLookupLink,
            url: url,
            hint: l.workspaceLookupHint,
            failureMessage: l.workspaceLookupFailed,
            opener: opener,
          ),
        ),
      ],
    );
  }
}
