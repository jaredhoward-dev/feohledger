import 'package:material_ui/material_ui.dart';

import 'package:feohledger_mobile/l10n/gen/app_localizations.dart';
import 'package:feohledger_mobile/screens/approvals_screen.dart';
import 'package:feohledger_mobile/screens/contracts_screen.dart';
import 'package:feohledger_mobile/screens/dashboard_screen.dart';
import 'package:feohledger_mobile/screens/exceptions_screen.dart';
import 'package:feohledger_mobile/screens/invoices_screen.dart';
import 'package:feohledger_mobile/screens/payment_queue_screen.dart';
import 'package:feohledger_mobile/screens/payments_screen.dart';
import 'package:feohledger_mobile/screens/settings_screen.dart';
import 'package:feohledger_mobile/screens/vendors_screen.dart';
import 'package:feohledger_mobile/stores/auth_store.dart';
import 'package:feohledger_mobile/stores/invoice_store.dart';

class HomeScreen extends StatefulWidget {
  const HomeScreen({super.key});

  @override
  State<HomeScreen> createState() => _HomeScreenState();
}

class _HomeScreenState extends State<HomeScreen> {
  int _currentIndex = 0;

  /// The dashboard Overdue card's tap-through: the Invoices tab, on its
  /// Overdue quick view.
  void _showOverdueInvoices() {
    InvoiceStore.instance.showOverdue();
    setState(() => _currentIndex = 1);
  }

  List<Widget> get _screens {
    final screens = <Widget>[
      // Invoices is always tab 1: the role-gated tabs come after it.
      DashboardScreen(onShowOverdue: _showOverdueInvoices),
      const InvoicesScreen(),
      const ContractsScreen(),
    ];
    // Approvals follows the invoice-approve permission (the CFO holds it); the
    // exception queue is require_roles(ROLE_ADMIN, ROLE_AP_MANAGER). Two gates,
    // not one — keep [_buildNavItems] in step.
    if (AuthStore.instance.canApproveInvoice) {
      screens.add(const ApprovalsScreen());
    }
    if (AuthStore.instance.canApprove) {
      screens.add(const ExceptionsScreen());
    }
    if (AuthStore.instance.canViewPayments) {
      // Vendor reads + payment queue/runs are admin/ap_manager/cfo on the
      // backend — same gate as the payments tab.
      screens.add(const VendorsScreen());
      screens.add(const PaymentQueueScreen());
      screens.add(const PaymentsScreen());
    }
    screens.add(const SettingsScreen());
    return screens;
  }

  List<BottomNavigationBarItem> _buildNavItems(AppLocalizations l) {
    final items = <BottomNavigationBarItem>[
      BottomNavigationBarItem(
        icon: const Icon(Icons.dashboard),
        label: l.navDashboard,
      ),
      BottomNavigationBarItem(
        icon: const Icon(Icons.receipt_long),
        label: l.navInvoices,
      ),
      BottomNavigationBarItem(
        icon: const Icon(Icons.description),
        label: l.navContracts,
      ),
    ];
    if (AuthStore.instance.canApproveInvoice) {
      // The queue's count — the server's total awaiting review — on the tab,
      // so new work is visible from any tab, not only once Approvals is open.
      final pending = InvoiceStore.instance.pendingTotal;
      items.add(BottomNavigationBarItem(
        icon: Badge.count(
          key: const ValueKey('approvals-tab-badge'),
          count: pending,
          isLabelVisible: pending > 0,
          child: const Icon(Icons.check_circle),
        ),
        label: l.navApprovals,
        tooltip: pending > 0 ? l.approvalsPendingCount(pending) : null,
      ));
    }
    if (AuthStore.instance.canApprove) {
      items.add(BottomNavigationBarItem(
        icon: const Icon(Icons.error_outline),
        label: l.navExceptions,
      ));
    }
    if (AuthStore.instance.canViewPayments) {
      items.add(BottomNavigationBarItem(
        icon: const Icon(Icons.store),
        label: l.navVendors,
      ));
      items.add(BottomNavigationBarItem(
        icon: const Icon(Icons.account_balance_wallet),
        label: l.navPay,
      ));
      items.add(BottomNavigationBarItem(
        icon: const Icon(Icons.payments),
        label: l.navPayments,
      ));
    }
    items.add(BottomNavigationBarItem(
      icon: const Icon(Icons.settings),
      label: l.navSettings,
    ));
    return items;
  }

  /// The Approvals tab's index, or -1 when the reader holds no approve
  /// permission (the tab is not built). Keep in step with [_screens].
  int get _approvalsIndex => AuthStore.instance.canApproveInvoice ? 3 : -1;

  void _selectTab(int i) {
    // The queue lives in an IndexedStack and is built once: selecting its tab
    // refetches it, so an approver never acts on a list from hours ago.
    if (i == _approvalsIndex && i != _currentIndex) {
      InvoiceStore.instance.fetchPending();
    }
    setState(() => _currentIndex = i);
  }

  @override
  Widget build(BuildContext context) {
    final l = AppLocalizations.of(context);
    final screens = _screens;
    final safeIndex = _currentIndex.clamp(0, screens.length - 1);

    return Scaffold(
      body: IndexedStack(
        index: safeIndex,
        children: screens,
      ),
      bottomNavigationBar: ListenableBuilder(
        listenable: InvoiceStore.instance,
        builder: (context, _) => BottomNavigationBar(
          currentIndex: safeIndex,
          onTap: _selectTab,
          type: BottomNavigationBarType.fixed,
          selectedItemColor: Colors.blue,
          unselectedItemColor: Colors.grey,
          items: _buildNavItems(l),
        ),
      ),
    );
  }
}
