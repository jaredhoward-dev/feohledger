import 'package:material_ui/material_ui.dart';

import 'package:feohledger_mobile/l10n/gen/app_localizations.dart';

/// Bottom action bar shown while a list is in multi-select mode. Surfaces the
/// bulk actions (export / status-change / delete) and nothing else: the
/// selected count is the selection app bar's title on every surface that uses
/// this bar, so [selectedCount] only decides whether the actions are enabled.
/// A new surface must state the count in its own selection app bar.
///
/// Pure presentation — the parent owns the store, the selection and the
/// confirmations; this just renders enabled/disabled buttons and forwards
/// taps. Reused shape so any future bulk surface (e.g. vendors) can adopt it.
/// An action whose callback is null is omitted, so a surface can opt in to only
/// the actions it supports.
///
/// Every label is localized. A surface whose two slots mean something other
/// than "change status" / "delete" (the exception queue maps them to resolve /
/// dismiss) passes its own already-localized [statusLabel] / [deleteLabel]
/// rather than letting the generic word misname the action.
class BulkActionBar extends StatelessWidget {
  final int selectedCount;
  final bool busy;
  final VoidCallback? onExport;
  final VoidCallback? onStatusChange;
  final VoidCallback? onDelete;
  final String? statusLabel;
  final String? deleteLabel;

  const BulkActionBar({
    super.key,
    required this.selectedCount,
    this.busy = false,
    this.onExport,
    this.onStatusChange,
    this.onDelete,
    this.statusLabel,
    this.deleteLabel,
  });

  @override
  Widget build(BuildContext context) {
    final l = AppLocalizations.of(context);
    final hasSelection = selectedCount > 0 && !busy;
    return Material(
      elevation: 8,
      child: SafeArea(
        top: false,
        child: Padding(
          padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 8),
          // No count here: every surface's selection app bar already states
          // "N selected" in full, and a screen reader hears it there. Beside
          // three buttons a 360dp row cut the count to "2 sel…", and the
          // buttons alone still overflow it in German (and in Spanish and
          // French at a larger text size), so the actions wrap onto a second
          // run rather than overflowing or truncating a label.
          child: SizedBox(
            width: double.infinity,
            child: Wrap(
              alignment: WrapAlignment.end,
              crossAxisAlignment: WrapCrossAlignment.center,
              spacing: 4,
              children: [
                if (busy)
                  const Padding(
                    padding: EdgeInsetsDirectional.only(end: 8),
                    child: SizedBox(
                      width: 18,
                      height: 18,
                      child: CircularProgressIndicator(strokeWidth: 2),
                    ),
                  ),
                if (onExport != null)
                  TextButton.icon(
                    onPressed: hasSelection ? onExport : null,
                    icon: const Icon(Icons.ios_share),
                    label: Text(l.bulkActionExport),
                  ),
                if (onStatusChange != null)
                  TextButton.icon(
                    onPressed: hasSelection ? onStatusChange : null,
                    icon: const Icon(Icons.swap_horiz),
                    label: Text(statusLabel ?? l.bulkActionStatus),
                  ),
                if (onDelete != null)
                  TextButton.icon(
                    onPressed: hasSelection ? onDelete : null,
                    icon: Icon(
                      Icons.delete_outline,
                      color: Colors.red.shade700,
                    ),
                    label: Text(
                      deleteLabel ?? l.commonDelete,
                      // shade700 keeps the destructive label at AA contrast.
                      style: TextStyle(color: Colors.red.shade700),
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
