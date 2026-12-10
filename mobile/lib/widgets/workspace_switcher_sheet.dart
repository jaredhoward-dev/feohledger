import 'package:material_ui/material_ui.dart';

import 'package:feohledger_mobile/l10n/gen/app_localizations.dart';
import 'package:feohledger_mobile/models/workspace.dart';
import 'package:feohledger_mobile/stores/auth_store.dart';
import 'package:feohledger_mobile/stores/workspace_store.dart';
import 'package:feohledger_mobile/widgets/external_link.dart';
import 'package:feohledger_mobile/widgets/status_pill.dart';
import 'package:feohledger_mobile/widgets/workspace_lookup_link.dart';

/// Open the workspace switcher: the account's workspaces, the current one
/// marked, each other one a row that starts the switch.
///
/// The list is read again each time the sheet opens
/// ([WorkspaceStore.refresh]); the rows the session already holds stay on
/// screen meanwhile.
Future<void> showWorkspaceSwitcherSheet(BuildContext context) {
  return showModalBottomSheet<void>(
    context: context,
    isScrollControlled: true,
    showDragHandle: true,
    useSafeArea: true,
    builder: (_) => const WorkspaceSwitcherSheet(),
  );
}

/// The switcher's content. See [showWorkspaceSwitcherSheet].
///
/// Choosing another workspace does not move the session there, because no
/// session ever moves: after a confirmation it ends this workspace's session
/// on the phone, exactly as sign-out does, and the sign-in screen opens with
/// that workspace and the person's e-mail address filled in
/// ([AuthStore.switchWorkspace], decisions §NEW-E-1). The auth gate then
/// drops this sheet with every other route.
class WorkspaceSwitcherSheet extends StatefulWidget {
  /// Injected by tests, for the lookup link.
  final UrlOpener? opener;

  const WorkspaceSwitcherSheet({super.key, this.opener});

  @override
  State<WorkspaceSwitcherSheet> createState() => _WorkspaceSwitcherSheetState();
}

class _WorkspaceSwitcherSheetState extends State<WorkspaceSwitcherSheet> {
  @override
  void initState() {
    super.initState();
    // After the first frame: the store notifies as the read starts.
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (mounted) WorkspaceStore.instance.refresh();
    });
  }

  Future<void> _choose(Workspace workspace) async {
    final l = AppLocalizations.of(context);
    final current = WorkspaceStore.instance.workspaces
        .where((w) => w.current)
        .map((w) => w.name)
        .firstOrNull;
    final confirmed = await showDialog<bool>(
      context: context,
      builder: (dialogContext) => AlertDialog(
        title: Text(l.workspaceSwitchConfirmTitle(workspace.name)),
        content: SingleChildScrollView(
          child: Text(
            l.workspaceSwitchConfirmBody(current ?? l.workspaceCurrentLabel),
          ),
        ),
        actions: [
          TextButton(
            onPressed: () => Navigator.of(dialogContext).pop(false),
            child: Text(l.commonCancel),
          ),
          FilledButton(
            onPressed: () => Navigator.of(dialogContext).pop(true),
            child: Text(l.workspaceSwitchConfirmAction),
          ),
        ],
      ),
    );
    if (confirmed != true) return;
    await AuthStore.instance.switchWorkspace(workspace);
  }

  @override
  Widget build(BuildContext context) {
    final l = AppLocalizations.of(context);
    return ListenableBuilder(
      listenable: Listenable.merge([
        WorkspaceStore.instance,
        AuthStore.instance,
      ]),
      builder: (context, _) {
        final store = WorkspaceStore.instance;
        final rows = store.workspaces;
        final busy = AuthStore.instance.switching;
        return ListView(
          key: const ValueKey('workspace-switcher-sheet'),
          shrinkWrap: true,
          padding: const EdgeInsets.fromLTRB(0, 0, 0, 16),
          children: [
            Padding(
              padding: const EdgeInsets.fromLTRB(24, 0, 24, 8),
              child: Semantics(
                header: true,
                child: Text(
                  l.workspaceSheetTitle,
                  style: Theme.of(context).textTheme.titleLarge,
                ),
              ),
            ),
            if (rows.isEmpty && store.loading)
              Padding(
                padding: const EdgeInsets.all(24),
                child: Center(
                  child: CircularProgressIndicator(
                    semanticsLabel: l.commonLoading,
                  ),
                ),
              )
            else if (rows.isEmpty && store.loadError == null)
              Padding(
                padding: const EdgeInsets.fromLTRB(24, 8, 24, 8),
                child: Text(
                  l.workspaceEmpty,
                  key: const ValueKey('workspace-switcher-empty'),
                ),
              ),
            for (final workspace in rows)
              _WorkspaceRow(
                workspace: workspace,
                onChoose: busy ? null : () => _choose(workspace),
              ),
            if (store.loadError != null) _loadFailed(l, store),
            const Divider(height: 24),
            Padding(
              padding: const EdgeInsets.symmetric(horizontal: 24),
              child: WorkspaceLookupLink(opener: widget.opener),
            ),
          ],
        );
      },
    );
  }

  /// The read failed. Stated under any rows already held (they stay, since
  /// blanking them would read as a crash), with the way to try again.
  Widget _loadFailed(AppLocalizations l, WorkspaceStore store) {
    return Padding(
      padding: const EdgeInsets.fromLTRB(24, 8, 24, 0),
      child: Column(
        key: const ValueKey('workspace-switcher-error'),
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Semantics(
            container: true,
            liveRegion: true,
            child: Text(
              '${l.workspaceLoadFailed} ${store.loadError}',
              style: TextStyle(color: Colors.red.shade800),
            ),
          ),
          const SizedBox(height: 4),
          OutlinedButton(
            onPressed: store.loading ? null : store.refresh,
            child: Text(l.commonRetry),
          ),
        ],
      ),
    );
  }
}

/// One workspace: a single screen-reader node carrying its name, its state
/// and, when it can be chosen, the tap.
class _WorkspaceRow extends StatelessWidget {
  final Workspace workspace;

  /// `null` while a switch is already under way.
  final VoidCallback? onChoose;

  const _WorkspaceRow({required this.workspace, required this.onChoose});

  @override
  Widget build(BuildContext context) {
    final l = AppLocalizations.of(context);
    final scheme = Theme.of(context).colorScheme;
    final current = workspace.current;
    final choosable = !current && workspace.canSignIn;
    final roles = workspace.roleNames.join(', ');

    // What the second line says, which is also what the row announces.
    final String? detail;
    if (current) {
      detail = roles.isEmpty
          ? l.workspaceCurrentLabel
          : '${l.workspaceCurrentLabel} · $roles';
    } else if (!workspace.canSignIn) {
      detail = l.workspaceNoSignIn;
    } else {
      detail = null;
    }
    final label = [
      choosable ? l.workspaceSwitchRowLabel(workspace.name) : workspace.name,
      if (current) l.workspaceCurrentLabel,
      if (current && roles.isNotEmpty) roles,
      if (!current && !workspace.canSignIn) l.workspaceNoSignIn,
      if (workspace.isOwner) l.workspaceOwnerBadge,
    ].join(', ');

    final onTap = choosable ? onChoose : null;
    return Semantics(
      key: ValueKey('workspace-row-${workspace.slug}'),
      container: true,
      label: label,
      button: choosable,
      enabled: choosable ? onTap != null : null,
      selected: current ? true : null,
      excludeSemantics: true,
      onTap: onTap,
      child: ListTile(
        contentPadding: const EdgeInsets.symmetric(horizontal: 24),
        minTileHeight: 56,
        leading: Icon(
          current ? Icons.check_circle : Icons.business_outlined,
          color: current ? scheme.primary : scheme.onSurfaceVariant,
        ),
        title: Text(workspace.name),
        subtitle: detail == null ? null : Text(detail),
        trailing: !workspace.isOwner && !choosable
            ? null
            : Row(
                mainAxisSize: MainAxisSize.min,
                children: [
                  if (workspace.isOwner)
                    StatusPill(
                      label: l.workspaceOwnerBadge,
                      tone: StatusTone.info,
                      semanticsLabel: l.workspaceOwnerBadge,
                    ),
                  // The arrow is what marks a row that goes somewhere. A row
                  // that cannot be chosen keeps full-strength text, because
                  // its second line is the reason and has to be readable.
                  if (choosable)
                    Icon(Icons.chevron_right, color: scheme.onSurfaceVariant),
                ],
              ),
        onTap: onTap,
      ),
    );
  }
}
