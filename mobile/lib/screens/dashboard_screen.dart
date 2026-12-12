import 'package:material_ui/material_ui.dart';
import 'package:flutter/scheduler.dart';

import 'package:feohledger_mobile/l10n/gen/app_localizations.dart';
import 'package:feohledger_mobile/models/payment.dart';
import 'package:feohledger_mobile/screens/approvals_tab_screen.dart';
import 'package:feohledger_mobile/screens/cash_flow_screen.dart';
import 'package:feohledger_mobile/stores/auth_store.dart';
import 'package:feohledger_mobile/stores/dashboard_store.dart';
import 'package:feohledger_mobile/stores/exception_store.dart';
import 'package:feohledger_mobile/stores/invoice_store.dart';
import 'package:feohledger_mobile/utils/money.dart';
import 'package:feohledger_mobile/widgets/action_row.dart';
import 'package:feohledger_mobile/widgets/async_list_body.dart';
import 'package:feohledger_mobile/widgets/load_error_state.dart';
import 'package:feohledger_mobile/widgets/outlined_list_card.dart';
import 'package:feohledger_mobile/widgets/partial_conversion_note.dart';
import 'package:feohledger_mobile/widgets/total_row.dart';
import 'package:feohledger_mobile/widgets/workspace_app_bar.dart';

/// The Home tab: what needs the reader, what is coming due, what is owed by
/// age, and the way to the cash-flow forecast — then the book's overview and
/// top vendors.
///
/// "Needs you" is a list of jumps to the work, one row per kind, each left
/// out when the reader may not act on it or when it holds nothing:
///
/// * **invoices to approve** — the approvals queue's own count
///   ([InvoiceStore.awaitingDecisionCount]) and, on the second line, what
///   those invoices are worth per currency
///   (`GET /api/invoices/counts?awaiting_my_decision=true`, count and money
///   from that one response), for a reader holding `invoice.approve`. Opens
///   the Approvals tab on To approve.
/// * **invoices waiting for another approver** — the dashboard's
///   `pipeline.ready_for_review` less the reader's own queue: in review, but
///   not the reader's to decide (they entered it, it is over their limit, a
///   named approver holds it), so "to approve" is never claimed for a bill
///   the reader cannot approve. For a reader holding `invoice.approve` whose
///   queue has been read. Opens the Invoices tab on Ready for review.
/// * **invoices waiting for review** — the plain `ready_for_review` count,
///   never split, for a reader who cannot approve or whose queue is not
///   known yet. Opens the Invoices tab on Ready for review.
/// * **invoices to fix** — `pipeline.failed` (a read or an ERP send that
///   failed), for everyone. Opens the Invoices tab on Failed.
/// * **open exceptions** — the exception tally ([ExceptionStore
///   .unresolvedTotal], open + escalated, `GET /api/exceptions/summary`) and
///   how many of them hold a payment (`payment_blocking`, same response), for
///   admin and AP manager. Opens the Approvals tab on Exceptions.
/// * **invoices overdue** — the dashboard's whole-book `overdue_count` and
///   how late the oldest is (`overdue_oldest_days`), for everyone. Opens the
///   Invoices tab on its Overdue view.
///
/// The review and failed rows follow the web dashboard's "To do today"
/// (`frontend/src/lib/utils/dashboardTodos.ts`) line for line: same counts,
/// same gates, same split; the phone adds the overdue row.
///
/// A second-line figure the server does not send (an older backend, a
/// failed read) leaves that row on its generic wording, never a `0` or a
/// blank.
///
/// The gates are the Approvals tab's own ([ApprovalsCounts.current]), so a
/// row is offered exactly when the page it opens is. The counts are the ones
/// the tab badge shows; nothing is read twice. A count not known yet (or
/// whose read failed) adds no row and, with nothing else listed, the section
/// says so instead of claiming nothing needs the reader.
class DashboardScreen extends StatefulWidget {
  /// Opens the Invoices tab on its Overdue quick view, the rows the overdue
  /// count counts (`GET /api/invoices?overdue=true`). The home shell owns the
  /// tabs, so it supplies this; without it the row is not tappable.
  final VoidCallback? onShowOverdue;

  /// Opens the Invoices tab filtered to one status (`ready_for_review`,
  /// `failed`), the rows a "Needs you" status row counts. Supplied by the
  /// home shell; without it those rows are not tappable.
  final ValueChanged<String>? onShowStatus;

  /// Opens the Approvals tab on the given page. Supplied by the home shell;
  /// without it the approvals and exceptions rows are not tappable.
  final ValueChanged<ApprovalsSegment>? onOpenApprovals;

  const DashboardScreen({
    super.key,
    this.onShowOverdue,
    this.onShowStatus,
    this.onOpenApprovals,
  });

  @override
  State<DashboardScreen> createState() => _DashboardScreenState();
}

class _DashboardScreenState extends State<DashboardScreen> {
  @override
  void initState() {
    super.initState();
    SchedulerBinding.instance.addPostFrameCallback((_) {
      DashboardStore.instance.fetch();
    });
  }

  /// Pull-to-refresh and Retry: the figures and the "Needs you" counts
  /// together, so a pull never leaves a row disagreeing with the tab badge.
  /// Each count is read only by a reader its endpoint admits.
  Future<void> _refresh() async {
    await Future.wait([
      DashboardStore.instance.fetch(),
      if (AuthStore.instance.canApproveInvoice)
        InvoiceStore.instance.fetchPending(),
      ExceptionStore.instance.refreshUnresolvedTotal(),
    ]);
  }

  @override
  Widget build(BuildContext context) {
    final l = AppLocalizations.of(context);
    return Scaffold(
      // The Home tab's root: the workspace bar and its notification bell. The
      // cash-flow forecast is the full-width row below, not a top-bar icon
      // crowding the workspace name.
      appBar: const WorkspaceAppBar(),
      body: ListenableBuilder(
        listenable: Listenable.merge([
          DashboardStore.instance,
          // The "Needs you" counts, and the gates on them.
          InvoiceStore.instance,
          ExceptionStore.instance,
          AuthStore.instance,
        ]),
        builder: (context, _) {
          final store = DashboardStore.instance;

          // First load only: a refresh keeps the figures on screen.
          if (store.loading && store.data == null) {
            return Center(
              child: CircularProgressIndicator(semanticsLabel: l.commonLoading),
            );
          }

          // First load failed and there is no cached copy to fall back on.
          // The sentence is localized and says what to do next — never the
          // exception's `toString()`.
          if (store.error != null && store.data == null) {
            return LoadErrorState(
              message: l.dashboardLoadError,
              onRetry: _refresh,
            );
          }

          final data = store.data;
          if (data == null) return const SizedBox.shrink();

          return RefreshIndicator(
            onRefresh: _refresh,
            child: ListView(
              // Pull-to-refresh must work even when the content is shorter
              // than the viewport (an empty book, a large screen).
              physics: const AlwaysScrollableScrollPhysics(),
              padding: const EdgeInsets.all(16),
              children: _sections(l, store, data),
            ),
          );
        },
      ),
    );
  }

  List<Widget> _sections(
    AppLocalizations l,
    DashboardStore store,
    DashboardData data,
  ) {
    // What the part-conversion disclosures name as the currency the
    // unconverted rows could not reach. The payload's own code whenever it
    // names one; the counts ride the same `reporting` era of the payload, so
    // the fallback is a guard, not a path anyone expects.
    final disclosedCurrency =
        data.reportingCurrency ?? l.partialConversionCurrencyFallback;
    // The rows ACTUALLY rendered below — the disclosure has to describe the
    // ranking the reader sees, not vendors the list never shows.
    final vendors = data.topVendors.take(5).toList();
    // A sum of row COUNTS, not money.
    final vendorsUnconverted = vendors.fold<int>(
      0,
      (n, v) => n + v.unconvertedCount,
    );

    return [
      // Status first: is the user looking at live figures?
      if (store.fromCache) ...[
        StaleDataBanner(
          icon: Icons.cloud_off,
          message: l.dashboardCachedBanner,
          onRetry: _refresh,
        ),
        const SizedBox(height: 12),
      ] else if (store.error != null) ...[
        // A refresh failed with no cached copy behind it: the figures below
        // are the last ones loaded, and the user should know.
        StaleDataBanner(
          icon: Icons.sync_problem,
          message: l.dashboardRefreshFailed,
          onRetry: _refresh,
        ),
        const SizedBox(height: 12),
      ],

      // An empty book is not an error and not a screen of zeros to decode.
      if (data.totalInvoices == 0) ...[
        _EmptyNotice(message: l.dashboardEmpty),
        const SizedBox(height: 16),
      ],

      // 1. What is waiting on the reader, each row a jump to it.
      _SectionHeader(l.homeSectionNeedsYou),
      _needsYou(l, data),

      // 2. What falls due this week, and what is owed now.
      const SizedBox(height: 24),
      _SectionHeader(l.homeSectionComingDue),
      ..._comingDue(l, data, disclosedCurrency),

      // 3. What is owed, by how late it is.
      const SizedBox(height: 24),
      _SectionHeader(l.homeSectionAging),
      // ONE note for the band set, matching the single
      // `aging_reporting.unconverted_count` the API serves: which band an
      // unconverted invoice fell into does not change what the reader should
      // do about it.
      if (data.aging.unconvertedCount > 0) ...[
        PartialConversionNote(
          l.dashboardAgingUnconverted(
            data.aging.unconvertedCount,
            disclosedCurrency,
          ),
        ),
        const SizedBox(height: 4),
      ],
      _AgingCard(
        currency: data.reportingCurrency,
        bands: [
          _Band(l.homeAgingNotDue, data.aging.current, _agingColors[0]),
          _Band(l.homeAgingDays1to30, data.aging.thirtyDays, _agingColors[1]),
          _Band(l.homeAgingDays31to60, data.aging.sixtyDays, _agingColors[2]),
          _Band(l.homeAgingDays61to90, data.aging.ninetyDays, _agingColors[3]),
          _Band(l.homeAgingOver90, data.aging.ninetyPlus, _agingColors[4]),
        ],
      ),

      // 4. The cash-flow forecast, for the roles its endpoints admit.
      if (AuthStore.instance.canViewCashFlow) ...[
        const SizedBox(height: 16),
        OutlinedListCard(
          children: [
            ActionRow(
              key: const ValueKey('home-cash-flow'),
              icon: Icons.trending_up,
              iconColor: Colors.green.shade800,
              tint: Colors.green.shade50,
              title: l.cashFlowButtonLabel,
              minHeight: 52,
              onTap: () => Navigator.of(
                context,
              ).push(MaterialPageRoute(builder: (_) => const CashFlowScreen())),
            ),
          ],
        ),
      ],

      // 5. The book as a whole — context, not a to-do.
      const SizedBox(height: 24),
      _SectionHeader(l.dashboardOverview),
      OutlinedListCard(
        children: [
          // The money is the billed book (decisions §702): no rejected bill,
          // no failed read nobody approved, no suspected duplicate. The count
          // is every invoice, so the two are separate rows, each named for
          // its own population, never one row reading as "N invoices worth X".
          TotalRow(
            key: const ValueKey('home-total-billed'),
            label: l.homeTotalBilled,
            detail: l.homeTotalBilledDetail,
            amounts: [
              formatMoney(data.totalAmount, currency: data.reportingCurrency),
            ],
          ),
          TotalRow(
            key: const ValueKey('home-all-invoices'),
            label: l.homeAllInvoices,
            detail: l.homeAllInvoicesDetail,
            amounts: [l.dashboardInvoiceCount(data.totalInvoices)],
          ),
        ],
      ),
      if (data.unconvertedCount > 0)
        PartialConversionNote(
          l.dashboardKpiUnconverted(
            l.homeTotalBilled,
            data.unconvertedCount,
            disclosedCurrency,
          ),
        ),

      // 6. Top vendors.
      const SizedBox(height: 24),
      _SectionHeader(l.dashboardTopVendors),
      // A vendor with an unconverted invoice is ranked on a total that is not
      // in the same currency as the rows around it. The section note says what
      // that means; the row's own subtitle says WHICH vendors.
      if (vendorsUnconverted > 0)
        PartialConversionNote(
          l.dashboardTopVendorsUnconverted(
            vendorsUnconverted,
            disclosedCurrency,
          ),
        ),
      OutlinedListCard(
        children: [
          if (vendors.isEmpty)
            _QuietLine(l.dashboardTopVendorsEmpty)
          else
            for (final v in vendors) _vendorRow(l, v, data.reportingCurrency),
        ],
      ),
    ];
  }

  /// The "Needs you" card, or the one line that stands in for it.
  Widget _needsYou(AppLocalizations l, DashboardData data) {
    final auth = AuthStore.instance;
    // The tab badge's numbers, behind the tab's own gates: `null` for a page
    // the reader may not open, or a count not known.
    final counts = ApprovalsCounts.current();
    final openApprovals = widget.onOpenApprovals;
    var unknown = false;
    final rows = <Widget>[];

    final inReview = data.pipeline['ready_for_review'] ?? 0;
    final failed = data.pipeline['failed'] ?? 0;
    final showStatus = widget.onShowStatus;
    // Whether the review count may be split into "yours" and "another
    // approver's": only when the reader's own queue is known.
    var reviewSplit = false;

    if (auth.canApproveInvoice) {
      final n = counts.toApprove ?? 0;
      // The queue's total is `0` until its first read lands.
      if (!InvoiceStore.instance.pendingLoaded) {
        unknown = true;
      } else if (n > 0) {
        rows.add(
          ActionRow(
            key: const ValueKey('home-needs-to-approve'),
            icon: Icons.check_circle_outline,
            iconColor: Colors.blue.shade800,
            tint: Colors.blue.shade50,
            title: l.approvalsBadgeToApprove(n),
            subtitle: _toApproveDetail(l, n),
            onTap: openApprovals == null
                ? null
                : () => openApprovals(ApprovalsSegment.toApprove),
          ),
        );
      }
      if (InvoiceStore.instance.pendingLoaded) {
        reviewSplit = true;
        final others = inReview - n;
        if (others > 0) {
          rows.add(
            ActionRow(
              key: const ValueKey('home-needs-awaiting-others'),
              icon: Icons.hourglass_empty,
              iconColor: Colors.blue.shade800,
              tint: Colors.blue.shade50,
              title: l.homeAwaitingOthers(others),
              subtitle: l.homeAwaitingOthersDetail,
              onTap: showStatus == null
                  ? null
                  : () => showStatus('ready_for_review'),
            ),
          );
        }
      }
    }

    // A reader who cannot approve, or whose own queue is not known: the
    // plain fact, never a split the screen cannot vouch for.
    if (!reviewSplit && inReview > 0) {
      rows.add(
        ActionRow(
          key: const ValueKey('home-needs-awaiting-review'),
          icon: Icons.rate_review_outlined,
          iconColor: Colors.blue.shade800,
          tint: Colors.blue.shade50,
          title: l.homeAwaitingReview(inReview),
          subtitle: l.homeAwaitingReviewDetail,
          onTap: showStatus == null
              ? null
              : () => showStatus('ready_for_review'),
        ),
      );
    }

    if (failed > 0) {
      rows.add(
        ActionRow(
          key: const ValueKey('home-needs-failed'),
          icon: Icons.report_problem_outlined,
          iconColor: Colors.red.shade800,
          tint: Colors.red.shade50,
          title: l.homeFailedInvoices(failed),
          subtitle: l.homeFailedDetail,
          onTap: showStatus == null ? null : () => showStatus('failed'),
        ),
      );
    }

    if (auth.canApprove) {
      final n = counts.exceptions;
      if (n == null) {
        unknown = true;
      } else if (n > 0) {
        rows.add(
          ActionRow(
            key: const ValueKey('home-needs-exceptions'),
            icon: Icons.error_outline,
            iconColor: Colors.red.shade800,
            tint: Colors.red.shade50,
            title: l.approvalsBadgeExceptions(n),
            subtitle: _exceptionsDetail(l, n),
            onTap: openApprovals == null
                ? null
                : () => openApprovals(ApprovalsSegment.exceptions),
          ),
        );
      }
    }

    // Absent, not `0`, against a payload predating the count.
    final overdue = data.overdue;
    if (overdue == null) {
      unknown = true;
    } else if (overdue.count > 0) {
      rows.add(
        ActionRow(
          key: const ValueKey('home-needs-overdue'),
          icon: Icons.schedule,
          iconColor: Colors.red.shade800,
          tint: Colors.red.shade50,
          title: l.homeOverdueInvoices(overdue.count),
          subtitle: _overdueDetail(l, overdue.count, data.overdueOldestDays),
          onTap: widget.onShowOverdue,
        ),
      );
    }

    if (rows.isNotEmpty) return OutlinedListCard(children: rows);
    // Nothing listed: calm only when every count was read, never on a guess.
    return OutlinedListCard(
      children: [
        _QuietLine(
          unknown ? l.homeNeedsYouUnchecked : l.homeNothingNeedsYou,
          key: const ValueKey('home-needs-none'),
          icon: unknown ? Icons.sync_problem : Icons.check,
        ),
      ],
    );
  }

  /// The to-approve row's second line: what the [n] invoices are worth, each
  /// currency its own figure ("$4,310.00 + €410.25 in total"), never summed
  /// across them. Past two currencies the first two are named and the rest
  /// counted ("+ 2 more currencies"), so the line stays two lines at most on
  /// a phone. The money is read only when it came in the same response as
  /// [n]; otherwise the generic line.
  String _toApproveDetail(AppLocalizations l, int n) {
    final counts = InvoiceStore.instance.pendingCounts;
    final totals = counts?.totals;
    if (counts == null || counts.total != n || totals == null) {
      return l.homeToApproveDetail;
    }
    final figures = [
      for (final t in totals) formatMoneyString(t.amount, currency: t.currency),
    ];
    return switch (figures.length) {
      0 => l.homeToApproveDetail,
      1 => l.homeToApproveTotal(figures[0]),
      2 => l.homeToApproveTotalTwo(figures[0], figures[1]),
      _ => l.homeToApproveTotalMore(figures.length - 2, figures[0], figures[1]),
    };
  }

  /// The exceptions row's second line: whether the [n] open exceptions are
  /// holding payments (`payment_blocking`, from the tally's own response).
  String _exceptionsDetail(AppLocalizations l, int n) {
    final blocking = ExceptionStore.instance.unresolvedPaymentBlocking;
    if (blocking == null || blocking <= 0) return l.homeExceptionsDetail;
    if (blocking >= n) return l.homeExceptionsAllBlocking(n);
    return l.homeExceptionsSomeBlocking(blocking);
  }

  /// The overdue row's second line: how late the oldest of the [count]
  /// overdue invoices is, or the generic line when the payload does not say.
  String _overdueDetail(AppLocalizations l, int count, int? oldestDays) {
    if (oldestDays == null) return l.homeOverdueDetail;
    return count == 1
        ? l.homeOverdueOnlyDays(oldestDays)
        : l.homeOverdueOldestDays(oldestDays);
  }

  /// Due this week and overdue, one total row each, every currency its own
  /// figure. A payload predating the whole-book counts falls back to the
  /// capped upcoming list's reporting-currency total, as the Upcoming card
  /// did, and shows no overdue row rather than a `0` nobody reported.
  List<Widget> _comingDue(
    AppLocalizations l,
    DashboardData data,
    String disclosedCurrency,
  ) {
    final dueSoon = data.dueSoon;
    final overdue = data.overdue;
    return [
      OutlinedListCard(
        children: [
          if (dueSoon != null)
            TotalRow(
              label: l.homeDueSoon,
              detail: l.dashboardInvoiceCount(dueSoon.count),
              amounts: _perCurrency(dueSoon, data.reportingCurrency),
            )
          else
            TotalRow(
              label: l.dashboardUpcoming,
              detail: l.dashboardInvoiceCount(data.upcoming.count),
              amounts: [
                formatMoney(
                  data.upcoming.totalAmount,
                  currency: data.reportingCurrency,
                ),
              ],
            ),
          if (overdue != null)
            TotalRow(
              label: l.dashboardOverdue,
              detail: l.dashboardInvoiceCount(overdue.count),
              amounts: _perCurrency(overdue, data.reportingCurrency),
            ),
        ],
      ),
      // The legacy Upcoming figure is a reporting-currency rollup that keeps
      // an unconvertible row in at FACE value rather than drop it (dropping
      // would understate what is due), so it says so beside itself when it
      // happened. The due-soon figure is per currency and converts nothing.
      if (dueSoon == null && data.upcoming.unconvertedCount > 0)
        PartialConversionNote(
          l.dashboardKpiUnconverted(
            l.dashboardUpcoming,
            data.upcoming.unconvertedCount,
            disclosedCurrency,
          ),
        ),
    ];
  }

  /// A due rollup's money, one figure per currency in the invoices' own code,
  /// summed on the server and never across currencies here. With nothing due
  /// there is no currency to name, so the zero wears the payload's reporting
  /// code (or none).
  List<String> _perCurrency(DueRollup rollup, String? reportingCurrency) {
    if (rollup.byCurrency.isEmpty) {
      return [formatMoney(0, currency: reportingCurrency)];
    }
    return [
      for (final c in rollup.byCurrency)
        formatMoney(c.amount, currency: c.currency),
    ];
  }

  Widget _vendorRow(AppLocalizations l, VendorSpend v, String? currency) {
    final scheme = Theme.of(context).colorScheme;
    final figure = formatMoneyCompact(v.totalAmount, currency: currency);
    final detail = v.unconvertedCount > 0
        ? '${l.dashboardInvoiceCount(v.invoiceCount)} · '
              '${l.dashboardVendorFaceValueCount(v.unconvertedCount)}'
        : l.dashboardInvoiceCount(v.invoiceCount);
    // One announcement per row ("Acme Corp, $20K, 4 invoices") instead of
    // three fragments in tile order.
    return Semantics(
      container: true,
      label: '${v.vendorName}, $figure, $detail',
      excludeSemantics: true,
      child: ListTile(
        title: Text(v.vendorName),
        subtitle: Text(
          detail,
          style: TextStyle(color: scheme.onSurfaceVariant),
        ),
        trailing: Text(
          figure,
          style: const TextStyle(fontWeight: FontWeight.w600),
        ),
      ),
    );
  }
}

/// The aging bands' colours, current to oldest. Each differs from every
/// other in lightness as well as hue (CIE L* about 74, 87, 65, 50 and 40), so
/// the bar still reads as five parts without colour vision. Decorative: the
/// legend's words carry the meaning, and the bar has its own label.
final List<Color> _agingColors = [
  Colors.green.shade300,
  Colors.amber.shade300,
  Colors.orange.shade700,
  Colors.deepOrange.shade800,
  Colors.red.shade900,
];

/// A section title in small capitals, and a heading a screen-reader user can
/// jump between (headings rotor / TalkBack heading navigation). The words are
/// announced as written, not spelled out as capitals.
class _SectionHeader extends StatelessWidget {
  final String text;

  const _SectionHeader(this.text);

  @override
  Widget build(BuildContext context) {
    return Padding(
      padding: const EdgeInsets.only(left: 4, bottom: 8),
      child: Semantics(
        header: true,
        label: text,
        excludeSemantics: true,
        child: Text(
          text.toUpperCase(),
          style: TextStyle(
            fontSize: 13,
            fontWeight: FontWeight.w500,
            letterSpacing: 0.6,
            color: Theme.of(context).colorScheme.onSurfaceVariant,
          ),
        ),
      ),
    );
  }
}

/// One muted line inside a card: the stand-in for a list with no rows.
class _QuietLine extends StatelessWidget {
  final String message;
  final IconData? icon;

  const _QuietLine(this.message, {super.key, this.icon});

  @override
  Widget build(BuildContext context) {
    final muted = Theme.of(context).colorScheme.onSurfaceVariant;
    return ConstrainedBox(
      constraints: const BoxConstraints(minHeight: 56),
      child: Padding(
        padding: const EdgeInsets.symmetric(horizontal: 16, vertical: 12),
        child: Row(
          children: [
            if (icon != null) ...[
              ExcludeSemantics(child: Icon(icon, size: 20, color: muted)),
              const SizedBox(width: 12),
            ],
            Expanded(
              child: Text(message, style: TextStyle(color: muted)),
            ),
          ],
        ),
      ),
    );
  }
}

class _EmptyNotice extends StatelessWidget {
  final String message;

  const _EmptyNotice({required this.message});

  @override
  Widget build(BuildContext context) {
    return OutlinedListCard(
      children: [_QuietLine(message, icon: Icons.inbox_outlined)],
    );
  }
}

class _Band {
  final String label;
  final double amount;
  final Color color;

  const _Band(this.label, this.amount, this.color);
}

/// What is owed, by how late: a bar split by each band's share, then a
/// legend of dot, band and amount, two to a row (one to a row once a large
/// text size would wrap a figure inside half the card).
class _AgingCard extends StatelessWidget {
  final List<_Band> bands;
  final String? currency;

  const _AgingCard({required this.bands, required this.currency});

  @override
  Widget build(BuildContext context) {
    final l = AppLocalizations.of(context);
    final scaled = MediaQuery.textScalerOf(context).scale(14) / 14 > 1.15;
    final perRow = scaled ? 1 : 2;
    final figures = [
      for (final b in bands) formatMoney(b.amount, currency: currency),
    ];
    // Only to split the bar: a share of the whole, never a figure shown.
    final owed = bands.where((b) => b.amount > 0);
    final whole = owed.fold<double>(0, (sum, b) => sum + b.amount);
    final nothingOwed = bands.every((b) => b.amount == 0);

    return OutlinedListCard(
      children: [
        Padding(
          padding: const EdgeInsets.all(16),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              if (nothingOwed)
                Text(
                  l.homeAgingNothingOwed,
                  style: TextStyle(
                    color: Theme.of(context).colorScheme.onSurfaceVariant,
                  ),
                )
              else if (whole > 0)
                Semantics(
                  key: const ValueKey('home-aging-bar'),
                  container: true,
                  label: l.homeAgingBarLabel(
                    [
                      for (var i = 0; i < bands.length; i++)
                        '${bands[i].label} ${figures[i]}',
                    ].join(', '),
                  ),
                  excludeSemantics: true,
                  child: ClipRRect(
                    borderRadius: BorderRadius.circular(6),
                    child: SizedBox(
                      height: 12,
                      child: Row(
                        // Each part fills the bar's height: a bare coloured
                        // box has no height of its own.
                        crossAxisAlignment: CrossAxisAlignment.stretch,
                        children: [
                          for (final (i, b) in owed.indexed) ...[
                            // A hairline between parts, so two neighbours
                            // never run together.
                            if (i > 0) const SizedBox(width: 2),
                            Expanded(
                              flex: (b.amount / whole * 1000).round().clamp(
                                1,
                                1000,
                              ),
                              child: ColoredBox(color: b.color),
                            ),
                          ],
                        ],
                      ),
                    ),
                  ),
                ),
              const SizedBox(height: 16),
              for (var i = 0; i < bands.length; i += perRow) ...[
                if (i > 0) const SizedBox(height: 12),
                Row(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    for (var j = i; j < i + perRow; j++) ...[
                      if (j > i) const SizedBox(width: 12),
                      Expanded(
                        child: j < bands.length
                            ? _legend(context, bands[j], figures[j])
                            : const SizedBox.shrink(),
                      ),
                    ],
                  ],
                ),
              ],
            ],
          ),
        ),
      ],
    );
  }

  Widget _legend(BuildContext context, _Band band, String figure) {
    final scheme = Theme.of(context).colorScheme;
    // One announcement per band ("Not yet due: $1,234.00") rather than the
    // dot, label and amount as three fragments (WCAG 1.3.1). The dot is a
    // decorative cue; the label carries the meaning.
    return Semantics(
      container: true,
      label: '${band.label}: $figure',
      excludeSemantics: true,
      child: Row(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Padding(
            padding: const EdgeInsets.only(top: 4),
            child: Container(
              width: 10,
              height: 10,
              decoration: BoxDecoration(
                color: band.color,
                shape: BoxShape.circle,
              ),
            ),
          ),
          const SizedBox(width: 8),
          Expanded(
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Text(
                  band.label,
                  style: TextStyle(
                    fontSize: 13,
                    color: scheme.onSurfaceVariant,
                  ),
                ),
                Text(
                  figure,
                  style: TextStyle(
                    fontSize: 15,
                    fontWeight: FontWeight.w600,
                    color: scheme.onSurface,
                  ),
                ),
              ],
            ),
          ),
        ],
      ),
    );
  }
}
