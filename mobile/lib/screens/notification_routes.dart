import 'package:flutter/widgets.dart';

import 'package:feohledger_mobile/models/notification.dart';
import 'package:feohledger_mobile/screens/cash_flow_screen.dart';
import 'package:feohledger_mobile/screens/contract_detail_screen.dart';
import 'package:feohledger_mobile/screens/exception_detail_screen.dart';
import 'package:feohledger_mobile/screens/invoice_detail_screen.dart';
import 'package:feohledger_mobile/screens/payment_queue_screen.dart';
import 'package:feohledger_mobile/screens/workflows_screen.dart';
import 'package:feohledger_mobile/stores/auth_store.dart';

/// Whether [auth]'s user may open [destination]: the gate of that screen's
/// own entry in the app (a More row, a tab, the dashboard's cash-flow
/// action), so a notice is never a way past it nor a guaranteed 403.
bool canOpenNotificationDestination(
  NotificationDestination destination,
  AuthStore auth,
) =>
    switch (destination) {
      // Every role reads invoices and contracts.
      NotificationDestination.invoice ||
      NotificationDestination.contract =>
        true,
      // The Approvals tab's Exceptions page.
      NotificationDestination.exception => auth.canApprove,
      NotificationDestination.paymentRuns => auth.canViewPayments,
      NotificationDestination.workflows => auth.canViewWorkflows,
      NotificationDestination.cashFlow => auth.canViewCashFlow,
      NotificationDestination.webOnly ||
      NotificationDestination.nowhere =>
        false,
    };

/// The screen [link] opens for [auth]'s user, or null when it opens none.
/// The one route map of the notification center and of a push tap
/// (`AuthGate`), so the two cannot disagree.
Widget? notificationScreenFor(NotificationLink link, AuthStore auth) {
  final destination = link.destination;
  if (!canOpenNotificationDestination(destination, auth)) return null;
  return switch (destination) {
    NotificationDestination.invoice =>
      InvoiceDetailScreen(invoiceId: link.entityId!),
    NotificationDestination.contract =>
      ContractDetailScreen(contractId: link.entityId!),
    NotificationDestination.exception =>
      ExceptionDetailScreen(exceptionId: link.entityId!),
    NotificationDestination.paymentRuns => PaymentQueueScreen(
        initialTab: PaymentQueueScreen.runsTab,
        focusRunId: link.entityId,
      ),
    NotificationDestination.workflows => const WorkflowsScreen(),
    NotificationDestination.cashFlow => const CashFlowScreen(),
    NotificationDestination.webOnly || NotificationDestination.nowhere => null,
  };
}
