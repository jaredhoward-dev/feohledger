import 'package:material_ui/material_ui.dart';

import 'package:feohledger_mobile/l10n/gen/app_localizations.dart';
import 'package:feohledger_mobile/screens/approvals_screen.dart';
import 'package:feohledger_mobile/screens/exceptions_screen.dart';
import 'package:feohledger_mobile/stores/auth_store.dart';
import 'package:feohledger_mobile/stores/exception_store.dart';
import 'package:feohledger_mobile/stores/invoice_store.dart';
import 'package:feohledger_mobile/widgets/workspace_app_bar.dart';

/// A page of the Approvals tab.
enum ApprovalsSegment {
  /// The invoices awaiting the caller's decision ([ApprovalsScreen]).
  toApprove,

  /// The exception queue ([ExceptionsScreen]).
  exceptions,
}

/// The badge on a count: the bar's tab badge and each segment's pill read
/// the same cap, so the two can never disagree about what "99+" means.
const int kApprovalsBadgeMaxCount = 99;

/// What the Approvals tab is waiting on, per page: the numbers behind the tab
/// badge, its spoken label and each segment's count.
///
/// A part is `null` when the reader may not open that page, or when its
/// count is not known (the exception tally has not landed, or failed): an
/// unknown part adds nothing and says nothing — never a stale or invented
/// number.
class ApprovalsCounts {
  /// Invoices awaiting the reader's decision
  /// ([InvoiceStore.awaitingDecisionCount], the server's total — the one the
  /// Home row's money comes with), for a reader holding `invoice.approve`.
  final int? toApprove;

  /// Unresolved exceptions in the whole queue
  /// ([ExceptionStore.unresolvedTotal]), for a reader who may see it.
  final int? exceptions;

  const ApprovalsCounts({this.toApprove, this.exceptions});

  /// The counts as the stores hold them now, for the signed-in reader.
  factory ApprovalsCounts.current() => ApprovalsCounts(
    toApprove: AuthStore.instance.canApproveInvoice
        ? InvoiceStore.instance.awaitingDecisionCount
        : null,
    exceptions: AuthStore.instance.canApprove
        ? ExceptionStore.instance.unresolvedTotal
        : null,
  );

  /// The tab badge's number: every known part, summed.
  int get total => (toApprove ?? 0) + (exceptions ?? 0);

  /// The count of [segment], or `null` when not known.
  int? of(ApprovalsSegment segment) => switch (segment) {
    ApprovalsSegment.toApprove => toApprove,
    ApprovalsSegment.exceptions => exceptions,
  };

  /// [segment]'s count in words ("3 open exceptions").
  static String phraseFor(
    AppLocalizations l,
    ApprovalsSegment segment,
    int count,
  ) => switch (segment) {
    ApprovalsSegment.toApprove => l.approvalsBadgeToApprove(count),
    ApprovalsSegment.exceptions => l.approvalsBadgeExceptions(count),
  };

  /// The badge in words, every known part named — "3 invoices to approve,
  /// no open exceptions" — so a screen reader hears what the number is made
  /// of. `null` when there is nothing to report (no badge either).
  String? describe(AppLocalizations l) {
    if (total == 0) return null;
    final parts = [
      for (final s in ApprovalsSegment.values)
        if (of(s) case final n?) phraseFor(l, s, n),
    ];
    return parts.length == 1
        ? parts.single
        : l.approvalsBadgePair(parts[0], parts[1]);
  }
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
///
/// The tab owns the ONE app bar over both pages, and the control lives in it,
/// outside the [IndexedStack]. Drawn inside each page instead, the control a
/// user activated would sit on the page being hidden — and an [IndexedStack]
/// drops a hidden child's focus and semantics, so keyboard and screen-reader
/// focus fell back to the top of the screen on every switch. Kept here, the
/// same segment widget stays mounted across the switch and keeps its focus.
///
/// The shell can choose the page: given [onSegmentSelected], the tab shows
/// [segment] and reports a tap on the control instead of keeping its own
/// choice, so the Home tab's "Needs you" rows open the page they name.
class ApprovalsTabScreen extends StatefulWidget {
  /// The page to show when the shell owns the choice; `null` is the first
  /// page the reader may open. Read only with [onSegmentSelected].
  final ApprovalsSegment? segment;

  /// Called with the page the reader picked on the control. When set, the
  /// tab is controlled: it shows [segment] and keeps no choice of its own.
  final ValueChanged<ApprovalsSegment>? onSegmentSelected;

  const ApprovalsTabScreen({super.key, this.segment, this.onSegmentSelected});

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

  ApprovalsSegment? get _wanted =>
      widget.onSegmentSelected == null ? _selected : widget.segment;

  void _select(ApprovalsSegment segment) {
    final report = widget.onSegmentSelected;
    if (report != null) {
      report(segment);
    } else {
      setState(() => _selected = segment);
    }
  }

  @override
  Widget build(BuildContext context) {
    final l = AppLocalizations.of(context);
    // The bar follows the exception queue's selection mode, and the page set
    // follows the reader's permissions.
    return ListenableBuilder(
      listenable: Listenable.merge([
        AuthStore.instance,
        ExceptionStore.instance,
        // Each segment carries its page's count.
        InvoiceStore.instance,
      ]),
      builder: (context, _) {
        final segments = ApprovalsTabScreen.segmentsFor(AuthStore.instance);
        if (segments.isEmpty) return const SizedBox.shrink();
        // A role change can take the chosen page away: fall back to the
        // first.
        final wanted = _wanted;
        final selected = segments.contains(wanted) ? wanted! : segments.first;
        final control = segments.length < 2
            ? null
            : _SegmentBar(
                segments: segments,
                counts: ApprovalsCounts.current(),
                selected: selected,
                onSelected: _select,
                labelOf: (s) => switch (s) {
                  ApprovalsSegment.toApprove => l.approvalsSegmentToApprove,
                  ApprovalsSegment.exceptions => l.approvalsSegmentExceptions,
                },
              );
        return Scaffold(
          appBar: switch (selected) {
            ApprovalsSegment.toApprove => WorkspaceAppBar(bottom: control),
            // The queue's own bar: its select-multiple action, and while a
            // selection is open its count bar, without the control.
            ApprovalsSegment.exceptions => ExceptionsScreen.appBarFor(
              l,
              bottom: control,
            ),
          },
          body: IndexedStack(
            index: segments.indexOf(selected),
            children: [
              for (final s in segments)
                switch (s) {
                  ApprovalsSegment.toApprove => const ApprovalsScreen(
                    key: ValueKey('approvals-segment-to-approve'),
                    embedded: true,
                  ),
                  ApprovalsSegment.exceptions => const ExceptionsScreen(
                    key: ValueKey('approvals-segment-exceptions'),
                    embedded: true,
                  ),
                },
            ],
          ),
        );
      },
    );
  }
}

/// The segmented control, sized to sit in an [AppBar.bottom]. Each segment
/// shows its page's count when there is one ([counts]), capped as the tab's
/// badge is, and announces it in words.
class _SegmentBar extends StatelessWidget implements PreferredSizeWidget {
  final List<ApprovalsSegment> segments;
  final ApprovalsCounts counts;
  final ApprovalsSegment selected;
  final ValueChanged<ApprovalsSegment> onSelected;
  final String Function(ApprovalsSegment) labelOf;

  const _SegmentBar({
    required this.segments,
    required this.counts,
    required this.selected,
    required this.onSelected,
    required this.labelOf,
  });

  @override
  Size get preferredSize => const Size.fromHeight(56);

  Widget _label(AppLocalizations l, ApprovalsSegment s) {
    final name = labelOf(s);
    final count = counts.of(s);
    if (count == null || count == 0) return Text(name);
    return Semantics(
      label: l.approvalsBadgePair(name, ApprovalsCounts.phraseFor(l, s, count)),
      excludeSemantics: true,
      child: Row(
        mainAxisSize: MainAxisSize.min,
        children: [
          Flexible(child: Text(name)),
          const SizedBox(width: 6),
          Badge.count(
            key: ValueKey('approvals-segment-count-${s.name}'),
            count: count,
            maxCount: kApprovalsBadgeMaxCount,
          ),
        ],
      ),
    );
  }

  @override
  Widget build(BuildContext context) {
    final l = AppLocalizations.of(context);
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
        // 8dp a side instead of 12: room for a "99+" count beside the
        // longest segment name at 1.3x text on a 360dp phone (German, Spanish
        // and Brazilian Portuguese were short by under 2dp). The height, and
        // so the touch target, is unchanged.
        style: const ButtonStyle(
          padding: WidgetStatePropertyAll(EdgeInsets.symmetric(horizontal: 8)),
        ),
        segments: [
          for (final s in segments)
            ButtonSegment(value: s, label: _label(l, s)),
        ],
        selected: {selected},
        onSelectionChanged: (s) => onSelected(s.single),
      ),
    );
  }
}
