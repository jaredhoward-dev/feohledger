import 'package:material_ui/material_ui.dart';
import 'package:flutter/scheduler.dart';

import 'package:feohledger_mobile/l10n/coded_refusal_messages.dart';
import 'package:feohledger_mobile/l10n/gen/app_localizations.dart';
import 'package:feohledger_mobile/models/admin_user.dart';
import 'package:feohledger_mobile/stores/admin_user_store.dart';
import 'package:feohledger_mobile/stores/auth_store.dart';
import 'package:feohledger_mobile/utils/a11y.dart';
import 'package:feohledger_mobile/utils/debouncer.dart';
import 'package:feohledger_mobile/widgets/load_error_state.dart';
import 'package:feohledger_mobile/widgets/step_up_dialog.dart';

/// Admin — user management. Lists the org's users (search by name/email) and
/// lets an admin change a user's roles or activate / deactivate them over
/// `PATCH /api/admin/users/{id}`. Admin-only (the route is
/// `require_roles(ROLE_ADMIN)`); the Settings entry point is hidden for
/// everyone else, and this screen guards again on build.
///
/// Granting `admin`, `ap_manager` or `cfo` — creating a user with one, or
/// adding one to a user — needs a second factor (decisions §678): the server
/// answers `sensitive_step_up_required`, the screen asks for a current
/// authenticator code ([showStepUpCodeDialog]) and the store resends the
/// request with it. A refusal is stated in the reader's language from its
/// code ([_actionFailure]).
class AdminUsersScreen extends StatefulWidget {
  const AdminUsersScreen({super.key});

  @override
  State<AdminUsersScreen> createState() => _AdminUsersScreenState();
}

class _AdminUsersScreenState extends State<AdminUsersScreen> {
  final _searchController = TextEditingController();
  final _searchDebouncer = Debouncer();

  @override
  void initState() {
    super.initState();
    SchedulerBinding.instance.addPostFrameCallback((_) {
      AdminUserStore.instance.fetch();
    });
  }

  @override
  void dispose() {
    _searchDebouncer.cancel();
    _searchController.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final l = AppLocalizations.of(context);
    return Scaffold(
      floatingActionButton: FloatingActionButton.extended(
        onPressed: _createUser,
        icon: const Icon(Icons.person_add_alt_1),
        label: Text(l.adminUsersCreateUser),
      ),
      appBar: AppBar(
        title: Text(l.adminUsersTitle),
        bottom: PreferredSize(
          preferredSize: const Size.fromHeight(56),
          child: Padding(
            padding: const EdgeInsets.fromLTRB(16, 0, 16, 8),
            child: SearchBar(
              controller: _searchController,
              hintText: l.adminUsersSearchHint,
              leading: const Icon(Icons.search, size: 20),
              onChanged: (q) => _searchDebouncer.run(
                () => AdminUserStore.instance.setSearch(q),
              ),
              elevation: WidgetStateProperty.all(0),
            ),
          ),
        ),
      ),
      body: ListenableBuilder(
        listenable: AdminUserStore.instance,
        builder: (context, _) {
          final store = AdminUserStore.instance;

          if (store.loading && store.users.isEmpty) {
            return const Center(child: CircularProgressIndicator());
          }
          if (store.error != null && store.users.isEmpty) {
            return LoadErrorState(
              message: AppLocalizations.of(context).adminUsersLoadError,
              onRetry: store.fetch,
            );
          }
          if (store.users.isEmpty) {
            return Center(child: Text(l.adminUsersEmpty));
          }

          return RefreshIndicator(
            onRefresh: store.fetch,
            child: ListView.separated(
              itemCount: store.users.length,
              separatorBuilder: (_, _) => const Divider(height: 1),
              itemBuilder: (context, index) {
                final user = store.users[index];
                return _UserTile(user: user, onTap: () => _showActions(user));
              },
            ),
          );
        },
      ),
    );
  }

  void _showActions(AdminUser user) {
    final isSelf = AuthStore.instance.user?.id == user.id;
    final l = AppLocalizations.of(context);
    showModalBottomSheet<void>(
      context: context,
      builder: (sheetContext) {
        return SafeArea(
          child: Column(
            mainAxisSize: MainAxisSize.min,
            children: [
              ListTile(
                title: Text(
                  user.fullName,
                  style: const TextStyle(fontWeight: FontWeight.w600),
                ),
                subtitle: Text(user.email),
              ),
              const Divider(height: 1),
              ListTile(
                leading: const Icon(Icons.badge_outlined),
                title: Text(l.adminUsersEditRoles),
                subtitle: Text(
                  user.roles.isEmpty
                      ? l.adminUsersNoRoles
                      : user.roles.join(', '),
                ),
                onTap: () {
                  Navigator.of(sheetContext).pop();
                  _editRoles(user);
                },
              ),
              ListTile(
                leading: Icon(
                  user.isActive ? Icons.block : Icons.check_circle_outline,
                  color: user.isActive ? Colors.red.shade700 : Colors.green,
                ),
                title: Text(
                  user.isActive ? l.adminUsersDeactivate : l.adminUsersActivate,
                ),
                subtitle: isSelf
                    ? Text(l.adminUsersCannotDeactivateSelf)
                    : Text(
                        user.isActive
                            ? l.adminUsersDeactivateHint
                            : l.adminUsersActivateHint,
                      ),
                // The backend lets an admin deactivate anyone, but locking
                // yourself out would be a footgun — disable it for self.
                enabled: !(isSelf && user.isActive),
                onTap: () {
                  Navigator.of(sheetContext).pop();
                  _toggleActive(user);
                },
              ),
              ListTile(
                leading: Icon(
                  Icons.delete_outline,
                  color: isSelf ? null : Colors.red.shade700,
                ),
                title: Text(l.adminUsersDelete),
                subtitle: isSelf
                    ? Text(l.adminUsersCannotDeleteSelf)
                    : Text(l.adminUsersDeleteHint),
                // The backend 409s on self-delete; disable it here so the
                // admin can't lock themselves out of their own account.
                enabled: !isSelf,
                onTap: () {
                  Navigator.of(sheetContext).pop();
                  _deleteUser(user);
                },
              ),
            ],
          ),
        );
      },
    );
  }

  Future<void> _editRoles(AdminUser user) async {
    final l = AppLocalizations.of(context);
    final available = AdminUserStore.instance.systemRoleNames;
    final selected = await showModalBottomSheet<List<String>>(
      context: context,
      isScrollControlled: true,
      builder: (sheetContext) => _RoleEditor(
        available: available,
        initial: user.roles.where(available.contains).toList(),
      ),
    );
    if (selected == null || !mounted) return;

    final ok = await AdminUserStore.instance.setRoles(
      user.id,
      selected,
      askStepUp: _askStepUp,
    );
    if (!mounted) return;
    final store = AdminUserStore.instance;
    final message = ok
        ? l.adminUsersRolesUpdated(user.fullName)
        : store.stepUpCancelled
        ? l.stepUpCancelled
        : l.adminUsersRolesUpdateFailed(_actionFailure(l));
    ScaffoldMessenger.of(context)
        .showSnackBar(SnackBar(content: Text(message)));
    A11y.announce(context, message);
  }

  Future<void> _toggleActive(AdminUser user) async {
    final l = AppLocalizations.of(context);
    final target = !user.isActive;
    final ok = await AdminUserStore.instance.setActive(user.id, target);
    if (!mounted) return;
    final message = ok
        ? (target
              ? l.adminUsersActivated(user.fullName)
              : l.adminUsersDeactivated(user.fullName))
        : l.adminUsersUpdateFailed(user.fullName, _actionFailure(l));
    ScaffoldMessenger.of(context)
        .showSnackBar(SnackBar(content: Text(message)));
    A11y.announce(context, message);
  }

  /// The last refused mutation in the reader's language when the server coded
  /// it (no role chosen, the second-factor gate), else its own sentence.
  String _actionFailure(AppLocalizations l) {
    final store = AdminUserStore.instance;
    return localizeCodedRefusal(l, store.errorDetail) ?? store.error ?? '';
  }

  /// Collect an authenticator code for a role grant the server gates on a
  /// second factor; [refusal] is its refusal of the last code, if any.
  Future<String?> _askStepUp(Object? refusal) async {
    if (!mounted) return null;
    final l = AppLocalizations.of(context);
    String? error;
    if (refusal != null) {
      final message = refusal is Map ? refusal['message'] : null;
      error =
          localizeCodedRefusal(l, refusal) ??
          (message is String ? message : l.codedRefusalSensitiveStepUpFailed);
    }
    return showStepUpCodeDialog(
      context,
      hint: l.stepUpHintAdminRoleGrant,
      error: error,
    );
  }

  Future<void> _createUser() async {
    final l = AppLocalizations.of(context);
    final available = AdminUserStore.instance.systemRoleNames;
    final draft = await showModalBottomSheet<_NewUserDraft>(
      context: context,
      isScrollControlled: true,
      builder: (sheetContext) => _CreateUserSheet(availableRoles: available),
    );
    if (draft == null || !mounted) return;

    final result = await AdminUserStore.instance.createUser(
      email: draft.email,
      fullName: draft.fullName,
      roleNames: draft.roleNames,
      askStepUp: _askStepUp,
    );
    if (!mounted) return;

    if (result == null) {
      final message = AdminUserStore.instance.stepUpCancelled
          ? l.stepUpCancelled
          : l.adminUsersCreateFailed(_actionFailure(l));
      ScaffoldMessenger.of(context)
          .showSnackBar(SnackBar(content: Text(message)));
      A11y.announce(context, message);
      return;
    }

    // No credential to show: the new user was emailed a set-password link.
    final message = l.adminUsersInvited(
      result.user.fullName,
      result.user.email,
    );
    ScaffoldMessenger.of(context)
        .showSnackBar(SnackBar(content: Text(message)));
    A11y.announce(context, message);
  }

  Future<void> _deleteUser(AdminUser user) async {
    final l = AppLocalizations.of(context);
    final confirmed = await showDialog<bool>(
      context: context,
      builder: (dialogContext) => AlertDialog(
        title: Text(l.adminUsersDeleteConfirmTitle(user.fullName)),
        content: Text(l.adminUsersDeleteConfirmBody(user.fullName, user.email)),
        actions: [
          TextButton(
            onPressed: () => Navigator.of(dialogContext).pop(false),
            child: Text(l.commonCancel),
          ),
          FilledButton(
            style: FilledButton.styleFrom(backgroundColor: Colors.red.shade700),
            onPressed: () => Navigator.of(dialogContext).pop(true),
            child: Text(l.adminUsersDelete),
          ),
        ],
      ),
    );
    if (confirmed != true || !mounted) return;

    final ok = await AdminUserStore.instance.deleteUser(user.id);
    if (!mounted) return;
    final message = ok
        ? l.adminUsersDeleted(user.fullName)
        : l.adminUsersDeleteFailed(user.fullName, _actionFailure(l));
    ScaffoldMessenger.of(context)
        .showSnackBar(SnackBar(content: Text(message)));
    A11y.announce(context, message);
  }
}

/// The validated output of [_CreateUserSheet] — a new user's details ready to
/// POST. Returned via `Navigator.pop` (Create) or null (Cancel / dismiss).
class _NewUserDraft {
  final String email;
  final String fullName;
  final List<String> roleNames;

  const _NewUserDraft({
    required this.email,
    required this.fullName,
    required this.roleNames,
  });
}

/// Create-user form sheet — full name + email (validated) + a checkbox per
/// available system role. Returns a [_NewUserDraft] on Create, or null on
/// Cancel / dismiss. Mirrors the `_RoleEditor` shape + the backend
/// `CreateUserRequest` (email + full_name + role_names; the user is emailed a
/// set-password link — no password is ever generated or shown).
class _CreateUserSheet extends StatefulWidget {
  final List<String> availableRoles;

  const _CreateUserSheet({required this.availableRoles});

  @override
  State<_CreateUserSheet> createState() => _CreateUserSheetState();
}

class _CreateUserSheetState extends State<_CreateUserSheet> {
  final _formKey = GlobalKey<FormState>();
  final _nameController = TextEditingController();
  final _emailController = TextEditingController();
  late final Set<String> _selectedRoles = {};

  // Pragmatic email shape check (a backend re-validates). Mirrors the spirit of
  // the web client's check — not a full RFC 5322 parser.
  static final _emailRegExp = RegExp(r'^[^@\s]+@[^@\s]+\.[^@\s]+$');

  @override
  void dispose() {
    _nameController.dispose();
    _emailController.dispose();
    super.dispose();
  }

  void _submit() {
    // The server refuses an invite naming no role (`user_roles_required`,
    // decisions §677): an account with none signs in to a workspace where
    // every page refuses it. Create stays disabled until one is chosen.
    if (_selectedRoles.isEmpty) return;
    if (!(_formKey.currentState?.validate() ?? false)) return;
    Navigator.of(context).pop(
      _NewUserDraft(
        email: _emailController.text.trim(),
        fullName: _nameController.text.trim(),
        roleNames: _selectedRoles.toList(),
      ),
    );
  }

  @override
  Widget build(BuildContext context) {
    final l = AppLocalizations.of(context);
    // Lift the sheet above the keyboard.
    final bottomInset = MediaQuery.of(context).viewInsets.bottom;
    return Padding(
      padding: EdgeInsets.only(bottom: bottomInset),
      child: SafeArea(
        child: SingleChildScrollView(
          child: Form(
            key: _formKey,
            child: Column(
              mainAxisSize: MainAxisSize.min,
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Padding(
                  padding: const EdgeInsets.all(16),
                  child: Text(
                    l.adminUsersCreateTitle,
                    style: const TextStyle(
                      fontWeight: FontWeight.w600,
                      fontSize: 16,
                    ),
                  ),
                ),
                const Divider(height: 1),
                Padding(
                  padding: const EdgeInsets.fromLTRB(16, 16, 16, 0),
                  child: TextFormField(
                    controller: _nameController,
                    textInputAction: TextInputAction.next,
                    decoration: InputDecoration(
                      labelText: l.adminUsersFieldFullName,
                    ),
                    validator: (v) => (v == null || v.trim().isEmpty)
                        ? l.adminUsersValidationNameRequired
                        : null,
                  ),
                ),
                Padding(
                  padding: const EdgeInsets.fromLTRB(16, 12, 16, 0),
                  child: TextFormField(
                    controller: _emailController,
                    keyboardType: TextInputType.emailAddress,
                    autocorrect: false,
                    decoration: InputDecoration(
                      labelText: l.adminUsersFieldEmail,
                    ),
                    validator: (v) {
                      final value = v?.trim() ?? '';
                      if (value.isEmpty) {
                        return l.adminUsersValidationEmailRequired;
                      }
                      if (!_emailRegExp.hasMatch(value)) {
                        return l.adminUsersValidationEmailInvalid;
                      }
                      return null;
                    },
                  ),
                ),
                Padding(
                  padding: const EdgeInsets.fromLTRB(16, 16, 16, 4),
                  child: Text(
                    l.adminUsersFieldRoles,
                    style: TextStyle(
                      color: Colors.grey.shade700,
                      fontSize: 13,
                      fontWeight: FontWeight.w600,
                    ),
                  ),
                ),
                for (final role in widget.availableRoles)
                  CheckboxListTile(
                    value: _selectedRoles.contains(role),
                    title: Text(role),
                    onChanged: (checked) => setState(() {
                      if (checked == true) {
                        _selectedRoles.add(role);
                      } else {
                        _selectedRoles.remove(role);
                      }
                    }),
                  ),
                if (_selectedRoles.isEmpty)
                  Padding(
                    padding: const EdgeInsets.fromLTRB(16, 4, 16, 8),
                    child: Text(
                      l.adminUsersRolesRequired,
                      key: const ValueKey('create-user-roles-required'),
                      style: TextStyle(
                        color: Theme.of(context).colorScheme.onSurfaceVariant,
                        fontSize: 13,
                      ),
                    ),
                  ),
                const Divider(height: 1),
                Padding(
                  padding: const EdgeInsets.all(12),
                  child: Row(
                    mainAxisAlignment: MainAxisAlignment.end,
                    children: [
                      TextButton(
                        onPressed: () => Navigator.of(context).pop(),
                        child: Text(l.commonCancel),
                      ),
                      const SizedBox(width: 8),
                      FilledButton(
                        onPressed: _selectedRoles.isEmpty ? null : _submit,
                        child: Text(l.adminUsersCreateSubmit),
                      ),
                    ],
                  ),
                ),
              ],
            ),
          ),
        ),
      ),
    );
  }
}

/// Multi-select role editor — a checkbox per available system role with an
/// Apply / Cancel footer. Returns the chosen role-name list (Apply) or null
/// (Cancel / dismiss). Apply is disabled, with the reason under the
/// checkboxes, while no role is ticked: the server refuses a role edit that
/// leaves the user with none (`user_roles_required`), as it does an invite.
/// The role set is the sheet's only field, so an account the old API left
/// with no role opens with nothing ticked and Apply waiting for one: there is
/// nothing else here to save, and its other actions (deactivate, delete) are
/// on the action sheet and never depend on its roles.
class _RoleEditor extends StatefulWidget {
  final List<String> available;
  final List<String> initial;

  const _RoleEditor({required this.available, required this.initial});

  @override
  State<_RoleEditor> createState() => _RoleEditorState();
}

class _RoleEditorState extends State<_RoleEditor> {
  late final Set<String> _selected = {...widget.initial};

  @override
  Widget build(BuildContext context) {
    final l = AppLocalizations.of(context);
    return SafeArea(
      child: Column(
        mainAxisSize: MainAxisSize.min,
        children: [
          Padding(
            padding: const EdgeInsets.all(16),
            child: Text(
              l.adminUsersEditRoles,
              style: const TextStyle(fontWeight: FontWeight.w600, fontSize: 16),
            ),
          ),
          const Divider(height: 1),
          for (final role in widget.available)
            CheckboxListTile(
              value: _selected.contains(role),
              title: Text(role),
              onChanged: (checked) => setState(() {
                if (checked == true) {
                  _selected.add(role);
                } else {
                  _selected.remove(role);
                }
              }),
            ),
          if (_selected.isEmpty)
            Padding(
              padding: const EdgeInsets.fromLTRB(16, 4, 16, 8),
              child: Text(
                l.adminUsersRolesRequired,
                key: const ValueKey('edit-roles-required'),
                style: TextStyle(
                  color: Theme.of(context).colorScheme.onSurfaceVariant,
                  fontSize: 13,
                ),
              ),
            ),
          const Divider(height: 1),
          Padding(
            padding: const EdgeInsets.all(12),
            child: Row(
              mainAxisAlignment: MainAxisAlignment.end,
              children: [
                TextButton(
                  onPressed: () => Navigator.of(context).pop(),
                  child: Text(l.commonCancel),
                ),
                const SizedBox(width: 8),
                FilledButton(
                  onPressed: _selected.isEmpty
                      ? null
                      : () => Navigator.of(context).pop(_selected.toList()),
                  child: Text(l.commonApply),
                ),
              ],
            ),
          ),
        ],
      ),
    );
  }
}

class _UserTile extends StatelessWidget {
  final AdminUser user;
  final VoidCallback onTap;

  const _UserTile({required this.user, required this.onTap});

  String _semanticLabel(AppLocalizations l) {
    final parts = <String>[
      user.fullName,
      user.email,
      if (user.roles.isNotEmpty) 'roles ${user.roles.join(', ')}',
      user.isActive ? l.adminUsersRoleActive : l.adminUsersRoleInactive,
    ];
    return parts.join(', ');
  }

  @override
  Widget build(BuildContext context) {
    final l = AppLocalizations.of(context);
    return Semantics(
      label: _semanticLabel(l),
      button: true,
      // The row's tap rides on the labelled node itself: excludeSemantics
      // drops the ListTile's own action, so without it the row would be a
      // named "button" that does nothing for TalkBack (#846).
      onTap: onTap,
      excludeSemantics: true,
      child: ListTile(
        onTap: onTap,
        leading: CircleAvatar(
          backgroundColor: user.isActive ? Colors.blue : Colors.grey.shade500,
          child: Text(
            user.initial,
            style: const TextStyle(color: Colors.white),
          ),
        ),
        title: Text(
          user.fullName,
          style: const TextStyle(fontWeight: FontWeight.w600),
          overflow: TextOverflow.ellipsis,
        ),
        subtitle: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Text(
              user.email,
              style: TextStyle(color: Colors.grey.shade700, fontSize: 13),
              overflow: TextOverflow.ellipsis,
            ),
            const SizedBox(height: 4),
            Wrap(
              spacing: 6,
              runSpacing: 4,
              crossAxisAlignment: WrapCrossAlignment.center,
              children: [
                if (!user.isActive) _InactiveBadge(),
                ...user.roles.map(
                  (r) => Chip(
                    label: Text(r, style: const TextStyle(fontSize: 11)),
                    visualDensity: VisualDensity.compact,
                    materialTapTargetSize: MaterialTapTargetSize.shrinkWrap,
                    padding: EdgeInsets.zero,
                  ),
                ),
              ],
            ),
          ],
        ),
        trailing: const Icon(Icons.chevron_right),
        isThreeLine: true,
      ),
    );
  }
}

class _InactiveBadge extends StatelessWidget {
  @override
  Widget build(BuildContext context) {
    // shade100 tint + shade900 text clears AA contrast at small sizes.
    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 2),
      decoration: BoxDecoration(
        color: Colors.red.shade100,
        borderRadius: BorderRadius.circular(6),
      ),
      child: Text(
        AppLocalizations.of(context).adminUsersInactiveBadge,
        style: TextStyle(
          color: Colors.red.shade900,
          fontSize: 11,
          fontWeight: FontWeight.w600,
        ),
      ),
    );
  }
}
