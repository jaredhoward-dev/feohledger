import 'package:material_ui/material_ui.dart';
import 'package:flutter/scheduler.dart';

import 'package:feohledger_mobile/l10n/gen/app_localizations.dart';
import 'package:feohledger_mobile/screens/approvals_tab_screen.dart';
import 'package:feohledger_mobile/screens/dashboard_screen.dart';
import 'package:feohledger_mobile/screens/invoices_screen.dart';
import 'package:feohledger_mobile/screens/more_screen.dart';
import 'package:feohledger_mobile/screens/payment_queue_screen.dart';
import 'package:feohledger_mobile/stores/auth_store.dart';
import 'package:feohledger_mobile/stores/invoice_store.dart';
import 'package:feohledger_mobile/stores/org_currency_store.dart';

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

class _HomeScreenState extends State<HomeScreen> {
  int _currentIndex = 0;

  @override
  void initState() {
    super.initState();
    // The shell is built once per session (the auth gate swaps it out on
    // sign-out), so this is the session-start read of the organization: its
    // display name titles every tab root's workspace bar, which shows the
    // tenant slug until it lands or if it fails. `ensureLoaded` is a no-op
    // once the session has it.
    SchedulerBinding.instance.addPostFrameCallback((_) {
      OrgCurrencyStore.instance.ensureLoaded();
    });
  }

  /// The dashboard Overdue card's tap-through: the Invoices tab, on its
  /// Overdue quick view.
  void _showOverdueInvoices() {
    InvoiceStore.instance.showOverdue();
    final index = HomeScreen.tabsFor(AuthStore.instance)
        .indexOf(HomeTab.invoices);
    setState(() => _currentIndex = index);
  }

  Widget _screenFor(HomeTab tab) {
    // Keyed by tab, so a tab set that changes under a role change never
    // hands one tab's state to another's screen.
    final key = ValueKey(tab);
    return switch (tab) {
      HomeTab.home => DashboardScreen(
        key: key,
        onShowOverdue: _showOverdueInvoices,
      ),
      HomeTab.invoices => InvoicesScreen(key: key),
      HomeTab.approvals => ApprovalsTabScreen(key: key),
      HomeTab.pay => PaymentQueueScreen(key: key, tabRoot: true),
      HomeTab.more => MoreScreen(key: key),
    };
  }

  void _selectTab(List<HomeTab> tabs, int i) {
    // The queue lives in an IndexedStack and is built once: selecting its tab
    // refetches it, so an approver never acts on a list from hours ago.
    if (tabs[i] == HomeTab.approvals &&
        i != _currentIndex &&
        AuthStore.instance.canApproveInvoice) {
      InvoiceStore.instance.fetchPending();
    }
    setState(() => _currentIndex = i);
  }

  @override
  Widget build(BuildContext context) {
    final tabs = HomeScreen.tabsFor(AuthStore.instance);
    // A role change can shrink the tab set under the selected index.
    final safeIndex = _currentIndex.clamp(0, tabs.length - 1);

    return Scaffold(
      body: IndexedStack(
        index: safeIndex,
        children: [for (final tab in tabs) _screenFor(tab)],
      ),
      bottomNavigationBar: HomeNavBar(
        tabs: tabs,
        selectedIndex: safeIndex,
        onSelected: (i) => _selectTab(tabs, i),
      ),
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
      listenable: InvoiceStore.instance,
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
        // The approvals queue's count — the server's total awaiting the
        // reader's decision — on the tab, so new work is visible from any
        // tab. Exceptions are not added: the exception store holds a page of
        // rows, not a whole-set open count, and a page is not a total.
        final pending = AuthStore.instance.canApproveInvoice
            ? InvoiceStore.instance.pendingTotal
            : 0;
        Widget badged(IconData icon) => Badge.count(
          key: const ValueKey('approvals-tab-badge'),
          count: pending,
          isLabelVisible: pending > 0,
          child: Icon(icon),
        );
        return NavigationDestination(
          icon: badged(Icons.check_circle_outline),
          selectedIcon: badged(Icons.check_circle),
          label: l.navApprovals,
          tooltip: pending > 0 ? l.approvalsPendingCount(pending) : null,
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
