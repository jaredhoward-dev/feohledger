import 'package:material_ui/material_ui.dart';

import 'package:feohledger_mobile/config.dart';
import 'package:feohledger_mobile/l10n/gen/app_localizations.dart';
import 'package:feohledger_mobile/services/biometric_service.dart';
import 'package:feohledger_mobile/services/push_service.dart';
import 'package:feohledger_mobile/stores/auth_store.dart';
import 'package:feohledger_mobile/stores/locale_store.dart';
import 'package:feohledger_mobile/widgets/email_address_card.dart';

/// The signed-in user's own settings: who they are, changing the account's
/// address (`widgets/email_address_card.dart`), the workspace and API
/// server this device talks to, push status, display language, biometric
/// unlock, and sign out. Opened from More → You → Settings, so it is a pushed
/// route with its own title and back arrow. The workspace surfaces that used
/// to be listed here (procurement, administration, Help) are rows of More.
class SettingsScreen extends StatefulWidget {
  const SettingsScreen({super.key});

  @override
  State<SettingsScreen> createState() => _SettingsScreenState();
}

class _SettingsScreenState extends State<SettingsScreen> {
  bool _bioAvailable = false;
  bool _bioEnabled = false;

  @override
  void initState() {
    super.initState();
    _loadBiometricState();
  }

  Future<void> _loadBiometricState() async {
    final available = await BiometricService.instance.isAvailable;
    final enabled = await BiometricService.instance.isEnabled;
    if (mounted) {
      setState(() {
        _bioAvailable = available;
        _bioEnabled = enabled;
      });
    }
  }

  @override
  Widget build(BuildContext context) {
    final user = AuthStore.instance.user;
    final l = AppLocalizations.of(context);

    return Scaffold(
      appBar: AppBar(title: Text(l.settingsTitle)),
      body: ListView(
        children: [
          // User info
          Container(
            padding: const EdgeInsets.all(24),
            color: Colors.blue.withValues(alpha: 0.05),
            child: Column(
              children: [
                CircleAvatar(
                  radius: 32,
                  backgroundColor: Colors.blue,
                  child: Text(
                    user?.fullName.isNotEmpty == true
                        ? user!.fullName[0].toUpperCase()
                        : '?',
                    style: const TextStyle(
                      fontSize: 24,
                      color: Colors.white,
                    ),
                  ),
                ),
                const SizedBox(height: 12),
                Text(
                  user?.fullName ?? 'Unknown',
                  style: const TextStyle(
                    fontSize: 18,
                    fontWeight: FontWeight.w600,
                  ),
                ),
                const SizedBox(height: 4),
                Text(
                  user?.email ?? '',
                  style: TextStyle(color: Colors.grey.shade600),
                ),
                const SizedBox(height: 8),
                Wrap(
                  spacing: 6,
                  children: (user?.roles ?? [])
                      .map(
                        (r) => Chip(
                          label:
                              Text(r, style: const TextStyle(fontSize: 12)),
                          visualDensity: VisualDensity.compact,
                        ),
                      )
                      .toList(),
                ),
              ],
            ),
          ),

          // The account's address: change it, see the request that is
          // waiting, cancel it (decisions §974).
          if (user != null) ...[
            const SizedBox(height: 8),
            const EmailAddressCard(),
            const Divider(height: 32),
          ],

          // Connection
          ListTile(
            leading: const Icon(Icons.business),
            title: Text(l.settingsWorkspace),
            subtitle: Text(AppConfig.tenantSlug ?? l.settingsWorkspaceNotSet),
          ),
          ListTile(
            leading: const Icon(Icons.link),
            title: Text(l.settingsApiServer),
            subtitle: Text(AppConfig.apiBaseUrl),
          ),

          // Push notifications are not live: the backend has no sender yet
          // (backend/docs/notifications.md), so the app neither asks for the
          // OS permission nor registers this device (`PushService.live`, the
          // same gate), and the row says so instead of implying alerts will
          // arrive here.
          if (!PushService.live)
            ListTile(
              key: const Key('settings-push-not-live'),
              leading: const Icon(Icons.notifications_off_outlined),
              title: Text(l.settingsPushNotifications),
              subtitle: Text(l.settingsPushNotLive),
            ),

          // Display language — a per-device choice (like the biometric toggle),
          // persisted locally via LocaleStore and never sent to the backend.
          const Divider(height: 32),
          _languagePicker(context, l),

          // Security
          if (_bioAvailable) ...[
            const Divider(height: 32),
            SwitchListTile(
              secondary: const Icon(Icons.fingerprint),
              title: Text(l.settingsBiometricUnlock),
              subtitle: Text(l.settingsBiometricHint),
              value: _bioEnabled,
              onChanged: (enabled) async {
                if (enabled) {
                  final ok = await BiometricService.instance.authenticate();
                  if (!ok) return;
                }
                await BiometricService.instance.setEnabled(enabled);
                if (!mounted) return;
                setState(() => _bioEnabled = enabled);
              },
            ),
          ],

          const Divider(height: 32),

          // Logout
          ListTile(
            leading: Icon(Icons.logout, color: Colors.red.shade700),
            title: Text(
              l.settingsSignOut,
              // shade700 keeps the destructive label at AA contrast.
              style: TextStyle(color: Colors.red.shade700),
            ),
            // No navigation here: `logout()` ends the session, which notifies
            // AuthStore, and the root AuthGate swaps the tree for the login
            // screen (and pops any route above it). Rebuilding the stack from
            // here would remove the gate itself — the same defect that stranded
            // a 401-forced logout on the home screen.
            onTap: () => AuthStore.instance.logout(),
          ),
        ],
      ),
    );
  }

  /// Device display-language picker. Endonyms (each language's own name) plus a
  /// "System default" option that clears the override (follow the OS locale).
  /// Mirrors the web profile language `<select>`.
  Widget _languagePicker(BuildContext context, AppLocalizations l) {
    // The current persisted choice; `null` => follow the system default.
    final current = LocaleStore.instance.locale;
    final currentTag =
        current == null ? null : LocaleStore.tagOf(current);

    return ListTile(
      leading: const Icon(Icons.language),
      title: Text(l.settingsLanguage),
      subtitle: Text(l.settingsLanguageHint),
      trailing: DropdownButton<String?>(
        value: currentTag,
        // System default is the null entry.
        hint: Text(l.settingsLanguageSystem),
        onChanged: (tag) {
          final locale = tag == null
              ? null
              : LocaleStore.supportedLocales.firstWhere(
                  (loc) => LocaleStore.tagOf(loc) == tag,
                );
          LocaleStore.instance.setLocale(locale);
        },
        items: [
          DropdownMenuItem<String?>(
            value: null,
            child: Text(l.settingsLanguageSystem),
          ),
          ...LocaleStore.supportedLocales.map((loc) {
            final tag = LocaleStore.tagOf(loc);
            return DropdownMenuItem<String?>(
              value: tag,
              child: Text(LocaleStore.endonyms[tag] ?? tag),
            );
          }),
        ],
      ),
    );
  }
}
