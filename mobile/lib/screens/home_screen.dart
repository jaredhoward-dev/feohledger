import 'package:material_ui/material_ui.dart';
import 'package:flutter/scheduler.dart';

import 'package:feohledger_mobile/l10n/gen/app_localizations.dart';
import 'package:feohledger_mobile/screens/approvals_tab_screen.dart';
import 'package:feohledger_mobile/screens/dashboard_screen.dart';
import 'package:feohledger_mobile/screens/invoices_screen.dart';
import 'package:feohledger_mobile/screens/more_screen.dart';
import 'package:feohledger_mobile/screens/payment_queue_screen.dart';
import 'package:feohledger_mobile/stores/auth_store.dart';
import 'package:feohledger_mobile/stores/exception_store.dart';
import 'package:feohledger_mobile/stores/invoice_store.dart';
import 'package:feohledger_mobile/stores/org_currency_store.dart';
import 'package:feohledger_mobile/stores/workspace_store.dart';

/// A bottom-bar tab. The bar always runs in this order; a tab the reader's
/// role cannot use is left out, never greyed, and nothing takes its place.
enum HomeTab { home, invoices, approvals, pay, more }

/// The signed-in shell: Home · Invoices · Approvals · Pay · More.
///
/// Home, Invoices and More are everyone's. Approvals is built when the
/// reader may open either of its pages ([ApprovalsTabScreen.segmentsFor]),
/// Pay on [AuthStore.canViewPayments]. So a clerk gets three tabs, an
/// approve-only custom role four, and an admin, AP manager or CFO five. Every
/// other surface is a row of More.
class HomeScreen extends StatefulWidget {
  const HomeScreen({super.key});

  /// The tabs [auth]'s user gets, in bar order.
  static List<HomeTab> tabsFor(AuthStore auth) => [
    HomeTab.home,
    HomeTab.invoices,
    if (ApprovalsTabScreen.segmentsFor(auth).isNotEmpty) HomeTab.approvals,
    if (auth.canViewPayments) HomeTab.pay,
    HomeTab.more,
  ];

  @override
  State<HomeScreen> createState() => _HomeScreenState();
}

class _HomeScreenState extends State<HomeScreen> with WidgetsBindingObserver {
  /// The selected tab, by identity, never by position: a tab set that
  /// changes under a profile refresh must not turn "the third tab" into a
  /// different screen.
  HomeTab _selected = HomeTab.home;

  /// The Approvals tab's page. The shell owns it, not the tab, so a Home
  /// "Needs you" row can open the page it names ([_openApprovals]); `null`
  /// is the tab's first page.
  ApprovalsSegment? _approvalsSegment;

  /// One key per tab, held for the shell's lifetime. [IndexedStack] wraps
  /// each child in an unkeyed scope, so when a tab ahead of another appears
  /// or disappears the wrappers are re-matched by position and an ordinary
  /// key on the screen would drop every later tab's state (its scroll, its
  /// filters, its half-filled search). A [GlobalKey] moves the subtree, state
  /// and all, to its new position instead.
  final Map<HomeTab, GlobalKey> _tabKeys = {
    for (final tab in HomeTab.values) tab: GlobalKey(debugLabel: tab.name),
  };

  @override
  void initState() {
    super.initState();
    // The shell is built once per session (the auth gate swaps it out on
    // sign-out), so this is the session-start read of the organization: its
    // display name titles every tab root's workspace bar, which shows the
    // tenant slug until it lands or if it fails. `ensureLoaded` is a no-op
    // once the session has it.
    WidgetsBinding.instance.addObserver(this);
    SchedulerBinding.instance.addPostFrameCallback((_) {
      OrgCurrencyStore.instance.ensureLoaded();
      // The session's one read of the account's workspaces: it decides
      // whether the workspace title is a switcher at all. The switcher
      // itself reads again each time it opens.
      WorkspaceStore.instance.ensureLoaded();
      // The exception half of the Approvals badge (a no-op for a role that
      // cannot see the exception queue). The approvals half is the queue's
      // own read, which its page starts.
      ExceptionStore.instance.refreshUnresolvedTotal();
    });
  }

  @override
  void dispose() {
    WidgetsBinding.instance.removeObserver(this);
    super.dispose();
  }

  /// Back from the background: the exception tally is re-read, as the
  /// approvals queue re-reads itself (`ApprovalsScreen`), so the badge does
  /// not show a count from hours ago.
  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    if (state == AppLifecycleState.resumed) {
      ExceptionStore.instance.refreshUnresolvedTotal();
    }
  }

  /// The Home "invoices overdue" row's tap-through: the Invoices tab, on its
  /// Overdue quick view.
  void _showOverdueInvoices() {
    InvoiceStore.instance.showOverdue();
    setState(() => _selected = HomeTab.invoices);
  }

  /// A Home "Needs you" status row's tap-through: the Invoices tab, filtered
  /// to [status] alone.
  void _showInvoicesWithStatus(String status) {
    InvoiceStore.instance.showStatus(status);
    setState(() => _selected = HomeTab.invoices);
  }

  /// A Home "Needs you" row's tap-through: the Approvals tab, on [segment].
  /// Selected the way a tap on the bar selects it, so the queue and the
  /// exception tally are re-read on arrival.
  void _openApprovals(ApprovalsSegment segment) {
    _approvalsSegment = segment;
    _selectTab(HomeTab.approvals);
  }

  Widget _screenFor(HomeTab tab) {
    final screen = switch (tab) {
      HomeTab.home => DashboardScreen(
        onShowOverdue: _showOverdueInvoices,
        onShowStatus: _showInvoicesWithStatus,
        onOpenApprovals: _openApprovals,
      ),
      HomeTab.invoices => const InvoicesScreen(),
      HomeTab.approvals => ApprovalsTabScreen(
        segment: _approvalsSegment,
        onSegmentSelected: (s) => setState(() => _approvalsSegment = s),
      ),
      HomeTab.pay => const PaymentQueueScreen(tabRoot: true),
      HomeTab.more => const MoreScreen(),
    };
    return KeyedSubtree(key: _tabKeys[tab], child: screen);
  }

  void _selectTab(HomeTab tab) {
    // The queue lives in an IndexedStack and is built once: selecting its tab
    // refetches it, so an approver never acts on a list from hours ago.
    if (tab == HomeTab.approvals && tab != _selected) {
      if (AuthStore.instance.canApproveInvoice) {
        InvoiceStore.instance.fetchPending();
      }
      ExceptionStore.instance.refreshUnresolvedTotal();
    }
    setState(() => _selected = tab);
  }

  @override
  Widget build(BuildContext context) {
    // The gate builds this shell as a const widget, so it would not rebuild
    // on its own when a profile refresh changes the reader's permissions:
    // listen to the auth store here.
    return ListenableBuilder(
      listenable: AuthStore.instance,
      builder: (context, _) {
        final tabs = HomeScreen.tabsFor(AuthStore.instance);
        // The selected tab went away (a permission was withdrawn): Home, not
        // whichever tab slid into its position. Recorded, not just shown, so
        // the tab coming back later does not reopen it unasked.
        if (!tabs.contains(_selected)) _selected = HomeTab.home;
        final index = tabs.indexOf(_selected);
        return Scaffold(
          body: IndexedStack(
            index: index,
            children: [for (final tab in tabs) _screenFor(tab)],
          ),
          bottomNavigationBar: HomeNavBar(
            tabs: tabs,
            selectedIndex: index,
            onSelected: (i) => _selectTab(tabs[i]),
          ),
        );
      },
    );
  }
}

/// The bottom bar: a Material 3 [NavigationBar] over [tabs], labels always
/// shown. The Approvals tab carries the queue's pending count.
class HomeNavBar extends StatelessWidget {
  /// The tabs to show, in bar order ([HomeScreen.tabsFor]).
  final List<HomeTab> tabs;
  final int selectedIndex;
  final ValueChanged<int> onSelected;

  const HomeNavBar({
    super.key,
    required this.tabs,
    required this.selectedIndex,
    required this.onSelected,
  });

  @override
  Widget build(BuildContext context) {
    final l = AppLocalizations.of(context);
    return ListenableBuilder(
      // The Approvals badge sums the approvals queue and the exception tally.
      listenable: Listenable.merge([
        InvoiceStore.instance,
        ExceptionStore.instance,
      ]),
      builder: (context, _) => NavigationBar(
        key: const ValueKey('home-nav'),
        selectedIndex: selectedIndex,
        onDestinationSelected: onSelected,
        labelBehavior: NavigationDestinationLabelBehavior.alwaysShow,
        destinations: [for (final tab in tabs) _destinationFor(tab, l)],
      ),
    );
  }

  static NavigationDestination _destinationFor(
    HomeTab tab,
    AppLocalizations l,
  ) {
    switch (tab) {
      case HomeTab.home:
        return NavigationDestination(
          icon: const Icon(Icons.home_outlined),
          selectedIcon: const Icon(Icons.home),
          label: l.navHome,
        );
      case HomeTab.invoices:
        return NavigationDestination(
          icon: const Icon(Icons.receipt_long_outlined),
          selectedIcon: const Icon(Icons.receipt_long),
          label: l.navInvoices,
        );
      case HomeTab.approvals:
        // What waits on the reader, from any tab: pending approvals (for
        // invoice.approve) plus unresolved exceptions (for the exception
        // queue's roles), each only when known.
        final counts = ApprovalsCounts.current();
        final total = counts.total;
        final spoken = counts.describe(l);
        // The tooltip is not announced (the bar builds it outside the
        // semantics tree), so the words go on the icon itself, and the bare
        // numeral is kept out of it.
        Widget badged(IconData icon) => Semantics(
          label: spoken,
          child: ExcludeSemantics(
            child: Badge.count(
              key: const ValueKey('approvals-tab-badge'),
              count: total,
              maxCount: kApprovalsBadgeMaxCount,
              isLabelVisible: total > 0,
              child: Icon(icon),
            ),
          ),
        );
        return NavigationDestination(
          icon: badged(Icons.check_circle_outline),
          selectedIcon: badged(Icons.check_circle),
          label: l.navApprovals,
          tooltip: spoken,
        );
      case HomeTab.pay:
        return NavigationDestination(
          icon: const Icon(Icons.account_balance_wallet_outlined),
          selectedIcon: const Icon(Icons.account_balance_wallet),
          label: l.navPay,
        );
      case HomeTab.more:
        return NavigationDestination(
          icon: const Icon(Icons.menu),
          label: l.navMore,
        );
    }
  }
}
