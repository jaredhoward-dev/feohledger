import 'package:material_ui/material_ui.dart';

import 'package:feohledger_mobile/l10n/gen/app_localizations.dart';
import 'package:feohledger_mobile/screens/approvals_screen.dart';
import 'package:feohledger_mobile/screens/exceptions_screen.dart';
import 'package:feohledger_mobile/stores/auth_store.dart';

/// A page of the Approvals tab.
enum ApprovalsSegment {
  /// The invoices awaiting the caller's decision ([ApprovalsScreen]).
  toApprove,

  /// The exception queue ([ExceptionsScreen]).
  exceptions,
}

/// The Approvals tab: "To approve" and "Exceptions", switched by a segmented
/// control under the workspace bar.
///
/// Each page has its own gate, the one the tab it replaced had: To approve
/// follows the `invoice.approve` permission ([AuthStore.canApproveInvoice]),
/// Exceptions the exception routes' admin / AP manager roles
/// ([AuthStore.canApprove]). A reader who may open only one gets that list
/// with no control. Both pages stay mounted, so a filter or a scroll position
/// survives switching between them.
class ApprovalsTabScreen extends StatefulWidget {
  const ApprovalsTabScreen({super.key});

  /// The pages [auth]'s user may open, in order. Empty means the tab is not
  /// built at all (`HomeScreen` reads this as its gate).
  static List<ApprovalsSegment> segmentsFor(AuthStore auth) => [
    if (auth.canApproveInvoice) ApprovalsSegment.toApprove,
    if (auth.canApprove) ApprovalsSegment.exceptions,
  ];

  @override
  State<ApprovalsTabScreen> createState() => _ApprovalsTabScreenState();
}

class _ApprovalsTabScreenState extends State<ApprovalsTabScreen> {
  ApprovalsSegment? _selected;

  @override
  Widget build(BuildContext context) {
    final l = AppLocalizations.of(context);
    final segments = ApprovalsTabScreen.segmentsFor(AuthStore.instance);
    if (segments.isEmpty) return const SizedBox.shrink();
    // A role change can take the chosen page away: fall back to the first.
    final selected = segments.contains(_selected) ? _selected! : segments.first;
    final control = segments.length < 2
        ? null
        : _SegmentBar(
            segments: segments,
            selected: selected,
            onSelected: (s) => setState(() => _selected = s),
            labelOf: (s) => switch (s) {
              ApprovalsSegment.toApprove => l.approvalsSegmentToApprove,
              ApprovalsSegment.exceptions => l.approvalsSegmentExceptions,
            },
          );
    return IndexedStack(
      index: segments.indexOf(selected),
      children: [
        for (final s in segments)
          switch (s) {
            ApprovalsSegment.toApprove => ApprovalsScreen(
              key: const ValueKey('approvals-segment-to-approve'),
              segments: control,
            ),
            ApprovalsSegment.exceptions => ExceptionsScreen(
              key: const ValueKey('approvals-segment-exceptions'),
              segments: control,
            ),
          },
      ],
    );
  }
}

/// The segmented control, sized to sit in an [AppBar.bottom].
class _SegmentBar extends StatelessWidget implements PreferredSizeWidget {
  final List<ApprovalsSegment> segments;
  final ApprovalsSegment selected;
  final ValueChanged<ApprovalsSegment> onSelected;
  final String Function(ApprovalsSegment) labelOf;

  const _SegmentBar({
    required this.segments,
    required this.selected,
    required this.onSelected,
    required this.labelOf,
  });

  @override
  Size get preferredSize => const Size.fromHeight(56);

  @override
  Widget build(BuildContext context) {
    return Padding(
      padding: const EdgeInsets.fromLTRB(16, 0, 16, 8),
      child: SegmentedButton<ApprovalsSegment>(
        key: const ValueKey('approvals-segments'),
        // Full width, the two halves equal: neither label is squeezed by the
        // other's length.
        expandedInsets: EdgeInsets.zero,
        // The filled segment already says which is selected; a check mark
        // would only take width from the label.
        showSelectedIcon: false,
        segments: [
          for (final s in segments)
            ButtonSegment(value: s, label: Text(labelOf(s))),
        ],
        selected: {selected},
        onSelectionChanged: (s) => onSelected(s.single),
      ),
    );
  }
}
