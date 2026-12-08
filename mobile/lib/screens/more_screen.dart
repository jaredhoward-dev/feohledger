import 'package:material_ui/material_ui.dart';

import 'package:feohledger_mobile/api/endpoints.dart';
import 'package:feohledger_mobile/config.dart';
import 'package:feohledger_mobile/l10n/gen/app_localizations.dart';
import 'package:feohledger_mobile/screens/adaptive_screen.dart';
import 'package:feohledger_mobile/screens/admin_users_screen.dart';
import 'package:feohledger_mobile/screens/contracts_screen.dart';
import 'package:feohledger_mobile/screens/goods_receipt_record_screen.dart';
import 'package:feohledger_mobile/screens/inspections_screen.dart';
import 'package:feohledger_mobile/screens/org_settings_screen.dart';
import 'package:feohledger_mobile/screens/settings_screen.dart';
import 'package:feohledger_mobile/screens/vendors_screen.dart';
import 'package:feohledger_mobile/screens/workflows_screen.dart';
import 'package:feohledger_mobile/stores/auth_store.dart';
import 'package:feohledger_mobile/utils/tenant_web_url.dart';
import 'package:feohledger_mobile/widgets/external_link.dart';
import 'package:feohledger_mobile/widgets/workspace_app_bar.dart';

/// The More tab: every surface that is not a bottom tab, one single-line row
/// each, grouped under small section headers.
///
/// Each row is gated **per entry, against the backend gate of the surface it
/// opens** — never once per section: a row shown to a role the API refuses is
/// a guaranteed 403 on first paint, and a row hidden from a role the API
/// admits is a dead end. A section with no visible row is not rendered.
/// Every row but Help pushes its screen as a route, which keeps its own title
/// and back arrow.
class MoreScreen extends StatefulWidget {
  /// Opens the Help row's URL; injected by tests, defaults to
  /// [openExternally] (the platform browser), as [ExternalLink] does.
  final UrlOpener? opener;

  const MoreScreen({super.key, this.opener});

  @override
  State<MoreScreen> createState() => _MoreScreenState();
}

class _MoreScreenState extends State<MoreScreen> {
  /// A Help tap is resolving its URL (`GET /public-config`) or handing it to
  /// the browser. Further taps are ignored until it settles, so a second tap
  /// never starts a second fetch or opens the browser twice.
  bool _openingHelp = false;

  /// Opens the web help centre of the signed-in workspace in the browser
  /// (decisions §503). The address is resolved on tap, from the platform's
  /// published tenant URL template and the session's tenant slug — the app
  /// holds no copy of the help content. Anything that leaves no safe https
  /// URL, or a browser that refuses it, ends in one snackbar saying where
  /// else to find Help.
  ///
  /// While it resolves, the row's trailing icon is a progress ring and the
  /// row ignores taps ([_openingHelp]).
  Future<void> _openHelp() async {
    if (_openingHelp) return;
    final messenger = ScaffoldMessenger.maybeOf(context);
    final failure = AppLocalizations.of(context).settingsHelpUnavailable;
    setState(() => _openingHelp = true);
    bool opened = false;
    try {
      final template = await PublicConfigApi.tenantUrlTemplate();
      final url = tenantHelpUrl(template, AppConfig.tenantSlug);
      final uri = ExternalLink.safeUri(url);
      if (uri != null) {
        opened = await (widget.opener ?? openExternally)(uri);
      }
    } catch (_) {
      opened = false;
    } finally {
      if (mounted) setState(() => _openingHelp = false);
    }
    if (!opened) {
      messenger?.showSnackBar(SnackBar(content: Text(failure)));
    }
  }

  /// Records a goods receipt and, when one was recorded, says which.
  Future<void> _recordGoodsReceipt(AppLocalizations l) async {
    final messenger = ScaffoldMessenger.of(context);
    final number = await Navigator.of(context).push<String>(
      MaterialPageRoute(builder: (_) => const GoodsReceiptRecordScreen()),
    );
    if (number != null) {
      messenger.showSnackBar(
        SnackBar(content: Text(l.grRecordRecorded(number))),
      );
    }
  }

  void _push(Widget screen) =>
      Navigator.of(context).push(MaterialPageRoute(builder: (_) => screen));

  @override
  Widget build(BuildContext context) {
    final l = AppLocalizations.of(context);
    final auth = AuthStore.instance;

    final sections = <(String, List<Widget>)>[
      (
        l.moreSectionLookUp,
        [
          // Vendor reads are admin / ap_manager / cfo on the backend, the same
          // gate as the Pay tab.
          if (auth.canViewPayments)
            _row(
              key: 'more-vendors',
              icon: Icons.store,
              label: l.navVendors,
              onTap: () => _push(const VendorsScreen()),
            ),
          // `GET /api/contracts` is open to every role.
          _row(
            key: 'more-contracts',
            icon: Icons.description,
            label: l.navContracts,
            onTap: () => _push(const ContractsScreen()),
          ),
        ],
      ),
      (
        l.moreSectionReceiving,
        [
          // NOT role-gated: `GET /api/inspections` and its detail are
          // `get_current_user`, and a clerk chasing a quality hold is exactly
          // who needs to read a failed inspection. The *record* affordance
          // inside the screen is gated instead (admin / ap_manager, mirroring
          // `POST /api/inspections`) — the same split the web
          // `/goods-receipts` Inspections tab makes.
          _row(
            key: 'more-inspections',
            icon: Icons.fact_check_outlined,
            label: l.moreInspections,
            onTap: () => _push(const InspectionsScreen()),
          ),
          // Recording a delivery — the backend's RECEIPT_ENTRY_ROLES (admin /
          // ap_manager / ap_clerk); a CFO gets no entry, since a guaranteed
          // 403 is not an affordance.
          if (auth.canRecordGoodsReceipt)
            _row(
              key: 'more-record-goods-receipt',
              icon: Icons.local_shipping_outlined,
              label: l.moreRecordGoodsReceipt,
              onTap: () => _recordGoodsReceipt(l),
            ),
        ],
      ),
      (
        l.moreSectionSetUp,
        [
          // `/api/admin/*` and `PATCH /api/organization` are admin-only; the
          // workflow viewer mirrors the web nav's `roles: ['admin']` (its
          // reads are open, so that one is a UI gate, not a boundary).
          if (auth.isOrgAdmin) ...[
            _row(
              key: 'more-users',
              icon: Icons.group,
              label: l.moreUsers,
              onTap: () => _push(const AdminUsersScreen()),
            ),
            _row(
              key: 'more-workspace-settings',
              icon: Icons.business_center,
              label: l.moreWorkspaceSettings,
              onTap: () => _push(const OrgSettingsScreen()),
            ),
          ],
          if (auth.canViewWorkflows)
            _row(
              key: 'more-workflows',
              icon: Icons.account_tree_outlined,
              label: l.moreApprovalWorkflows,
              onTap: () => _push(const WorkflowsScreen()),
            ),
          // Every /api/adaptive read is admin / ap_manager / cfo
          // (`_READ_ROLES`) — a wider gate than the admin rows above, which is
          // why the section is gated per row. Read-only on mobile plus the one
          // advisory write (dismiss a suggestion).
          if (auth.canViewAdaptive)
            _row(
              key: 'more-adaptive',
              icon: Icons.insights_outlined,
              label: l.moreAdaptiveRules,
              onTap: () => _push(const AdaptiveScreen()),
            ),
        ],
      ),
      (
        l.moreSectionYou,
        [
          _row(
            key: 'more-settings',
            icon: Icons.settings,
            label: l.navSettings,
            onTap: () => _push(const SettingsScreen()),
          ),
          _helpRow(l),
        ],
      ),
    ];

    return Scaffold(
      appBar: const WorkspaceAppBar(),
      body: ListView(
        children: [
          for (final (header, rows) in sections)
            if (rows.isNotEmpty) ...[_sectionHeader(context, header), ...rows],
          const SizedBox(height: 8),
        ],
      ),
    );
  }

  /// A small label above a run of rows. Announced as a heading, so a screen
  /// reader can jump between the sections.
  Widget _sectionHeader(BuildContext context, String label) {
    final theme = Theme.of(context);
    return Semantics(
      header: true,
      child: Padding(
        padding: const EdgeInsets.fromLTRB(16, 20, 16, 4),
        child: Text(
          label,
          style: theme.textTheme.labelLarge?.copyWith(
            color: theme.colorScheme.primary,
          ),
        ),
      ),
    );
  }

  /// One navigation row: leading icon, label, chevron. A [ListTile] is at
  /// least 48dp tall at every text size.
  Widget _row({
    required String key,
    required IconData icon,
    required String label,
    required VoidCallback onTap,
  }) {
    return ListTile(
      key: Key(key),
      leading: Icon(icon),
      title: Text(label),
      trailing: const Icon(Icons.chevron_right),
      onTap: onTap,
    );
  }

  /// Help — the web help centre for this workspace, in the browser. One
  /// semantics node with the link role, announced as "Help, Guides for your
  /// workspace, opened in your browser" (the [ExternalLink] shape), so a
  /// screen-reader user knows the row leaves the app. Its trailing icon says
  /// the same to a sighted one, in place of the chevron.
  Widget _helpRow(AppLocalizations l) {
    return Semantics(
      link: true,
      // While the URL resolves the row says so, in place of the hint.
      label: _openingHelp
          ? '${l.settingsHelp}, ${l.commonLoading}'
          : '${l.settingsHelp}, ${l.settingsHelpHint}',
      excludeSemantics: true,
      onTap: _openHelp,
      child: ListTile(
        key: const Key('more-help'),
        leading: const Icon(Icons.help_outline),
        title: Text(l.settingsHelp),
        trailing: _openingHelp
            ? const SizedBox(
                key: Key('more-help-busy'),
                width: 24,
                height: 24,
                child: Padding(
                  padding: EdgeInsets.all(2),
                  child: CircularProgressIndicator(strokeWidth: 2),
                ),
              )
            : const Icon(Icons.open_in_new),
        onTap: _openHelp,
      ),
    );
  }
}
