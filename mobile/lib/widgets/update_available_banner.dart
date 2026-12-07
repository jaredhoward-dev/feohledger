import 'package:material_ui/material_ui.dart';

import 'package:feohledger_mobile/config.dart';
import 'package:feohledger_mobile/l10n/gen/app_localizations.dart';
import 'package:feohledger_mobile/models/android_release.dart';
import 'package:feohledger_mobile/stores/app_update_store.dart';
import 'package:feohledger_mobile/widgets/external_link.dart';

/// Lays [UpdateAvailableBanner] above [child], the app's navigator.
///
/// Mounted once in `MaterialApp.builder` (`main.dart`), so the prompt shows
/// over every route — the signed-out login screen and the signed-in shell
/// alike — without touching the `AuthGate`. The tree shape never changes
/// whether or not the banner shows, so the navigator below is never
/// remounted; while the banner shows it owns the top safe-area inset, and the
/// routes below see none.
class UpdateBannerHost extends StatelessWidget {
  final Widget child;

  /// Injected by tests; defaults to [AppUpdateStore.instance].
  final AppUpdateStore? store;

  /// Injected by tests; defaults to [openExternally].
  final UrlOpener? opener;

  const UpdateBannerHost({
    super.key,
    required this.child,
    this.store,
    this.opener,
  });

  @override
  Widget build(BuildContext context) {
    final s = store ?? AppUpdateStore.instance;
    return ListenableBuilder(
      listenable: s,
      builder: (context, _) {
        final showing = s.available != null;
        final mediaQuery = MediaQuery.of(context);
        // Laid out bottom-up so the banner, still on top of the screen, is
        // PAINTED after the navigator. A route's BlockSemantics drops the
        // semantics of every sibling painted before it, so a banner painted
        // first was visible but never reached a screen reader. Reading order
        // follows the geometry, so the banner is still announced first.
        return Column(
          verticalDirection: VerticalDirection.up,
          children: [
            Expanded(
              child: MediaQuery(
                data: showing
                    ? mediaQuery.removePadding(removeTop: true)
                    : mediaQuery,
                child: child,
              ),
            ),
            UpdateAvailableBanner(store: s, opener: opener),
          ],
        );
      },
    );
  }
}

/// The website build's non-blocking "a new version is available" prompt
/// (decisions §707). Renders nothing unless [AppUpdateStore.available] holds
/// a newer release. "Download" opens the website's download page in the
/// browser (the page offers the signed APK); "Later" dismisses this version
/// for the rest of the process. Never a modal: the app stays usable under it.
class UpdateAvailableBanner extends StatelessWidget {
  /// Injected by tests; defaults to [AppUpdateStore.instance].
  final AppUpdateStore? store;

  /// Injected by tests; defaults to [openExternally].
  final UrlOpener? opener;

  const UpdateAvailableBanner({super.key, this.store, this.opener});

  @override
  Widget build(BuildContext context) {
    final s = store ?? AppUpdateStore.instance;
    return ListenableBuilder(
      listenable: s,
      builder: (context, _) {
        final release = s.available;
        if (release == null) return const SizedBox.shrink();
        return _Banner(
          release: release,
          onLater: s.dismiss,
          opener: opener ?? openExternally,
        );
      },
    );
  }
}

class _Banner extends StatelessWidget {
  final AndroidReleaseManifest release;
  final VoidCallback onLater;
  final UrlOpener opener;

  const _Banner({
    required this.release,
    required this.onLater,
    required this.opener,
  });

  Future<void> _download(BuildContext context, String failureMessage) async {
    final messenger = ScaffoldMessenger.maybeOf(context);
    final uri = ExternalLink.safeUri(AppConfig.downloadPageUrl);
    var opened = false;
    if (uri != null) {
      try {
        opened = await opener(uri);
      } catch (_) {
        opened = false;
      }
    }
    if (!opened) {
      messenger?.showSnackBar(SnackBar(content: Text(failureMessage)));
    }
  }

  @override
  Widget build(BuildContext context) {
    final l = AppLocalizations.of(context);
    final scheme = Theme.of(context).colorScheme;
    final textTheme = Theme.of(context).textTheme;
    final onBanner = scheme.onSecondaryContainer;
    return Semantics(
      container: true,
      liveRegion: true,
      child: Material(
        color: scheme.secondaryContainer,
        child: SafeArea(
          bottom: false,
          child: Padding(
            padding: const EdgeInsets.fromLTRB(16, 12, 8, 4),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.stretch,
              mainAxisSize: MainAxisSize.min,
              children: [
                Row(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    ExcludeSemantics(
                      child: Icon(Icons.system_update, color: onBanner),
                    ),
                    const SizedBox(width: 12),
                    Expanded(
                      child: Column(
                        crossAxisAlignment: CrossAxisAlignment.start,
                        children: [
                          Text(
                            l.updateAvailableTitle,
                            style: textTheme.titleSmall
                                ?.copyWith(color: onBanner),
                          ),
                          const SizedBox(height: 2),
                          Text(
                            l.updateAvailableMessage(release.version),
                            style: textTheme.bodyMedium
                                ?.copyWith(color: onBanner),
                          ),
                        ],
                      ),
                    ),
                  ],
                ),
                OverflowBar(
                  alignment: MainAxisAlignment.end,
                  spacing: 8,
                  children: [
                    TextButton(
                      onPressed: onLater,
                      style: TextButton.styleFrom(
                        foregroundColor: onBanner,
                        minimumSize: const Size(48, 48),
                      ),
                      child: Text(l.updateAvailableLater),
                    ),
                    // The accessible name carries the version ("Download
                    // version 1.2.0"); a label on the button's child merges
                    // into the button's own and is not announced alone, so
                    // the whole button is one labelled node here.
                    Semantics(
                      container: true,
                      label: l.updateAvailableDownloadLabel(release.version),
                      button: true,
                      excludeSemantics: true,
                      onTap: () =>
                          _download(context, l.externalLinkOpenFailed),
                      child: FilledButton(
                        onPressed: () =>
                            _download(context, l.externalLinkOpenFailed),
                        style: FilledButton.styleFrom(
                          minimumSize: const Size(48, 48),
                        ),
                        child: Text(l.updateAvailableDownload),
                      ),
                    ),
                  ],
                ),
              ],
            ),
          ),
        ),
      ),
    );
  }
}
