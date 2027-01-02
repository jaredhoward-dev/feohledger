// ignore_for_file: deprecated_member_use
import 'dart:async';

import 'package:flutter/foundation.dart';
import 'package:flutter/widgets.dart';
import 'package:flutter_localizations/flutter_localizations.dart';
import 'package:intl/intl.dart' as intl;

import 'app_localizations_de.dart';
import 'app_localizations_en.dart';
import 'app_localizations_es.dart';
import 'app_localizations_fr.dart';
import 'app_localizations_ja.dart';
import 'app_localizations_pt.dart';

// ignore_for_file: type=lint

/// Callers can lookup localized strings with an instance of AppLocalizations
/// returned by `AppLocalizations.of(context)`.
///
/// Applications need to include `AppLocalizations.delegate()` in their app's
/// `localizationDelegates` list, and the locales they support in the app's
/// `supportedLocales` list. For example:
///
/// ```dart
/// import 'gen/app_localizations.dart';
///
/// return MaterialApp(
///   localizationsDelegates: AppLocalizations.localizationsDelegates,
///   supportedLocales: AppLocalizations.supportedLocales,
///   home: MyApplicationHome(),
/// );
/// ```
///
/// ## Update pubspec.yaml
///
/// Please make sure to update your pubspec.yaml to include the following
/// packages:
///
/// ```yaml
/// dependencies:
///   # Internationalization support.
///   flutter_localizations:
///     sdk: flutter
///   intl: any # Use the pinned version from flutter_localizations
///
///   # Rest of dependencies
/// ```
///
/// ## iOS Applications
///
/// iOS applications define key application metadata, including supported
/// locales, in an Info.plist file that is built into the application bundle.
/// To configure the locales supported by your app, you’ll need to edit this
/// file.
///
/// First, open your project’s ios/Runner.xcworkspace Xcode workspace file.
/// Then, in the Project Navigator, open the Info.plist file under the Runner
/// project’s Runner folder.
///
/// Next, select the Information Property List item, select Add Item from the
/// Editor menu, then select Localizations from the pop-up menu.
///
/// Select and expand the newly-created Localizations item then, for each
/// locale your application supports, add a new item and select the locale
/// you wish to add from the pop-up menu in the Value field. This list should
/// be consistent with the languages listed in the AppLocalizations.supportedLocales
/// property.
abstract class AppLocalizations {
  AppLocalizations(String locale)
    : localeName = intl.Intl.canonicalizedLocale(locale.toString());

  final String localeName;

  static AppLocalizations of(BuildContext context) {
    return Localizations.of<AppLocalizations>(context, AppLocalizations)!;
  }

  static const LocalizationsDelegate<AppLocalizations> delegate =
      _AppLocalizationsDelegate();

  /// A list of this localizations delegate along with the default localizations
  /// delegates.
  ///
  /// Returns a list of localizations delegates containing this delegate along with
  /// GlobalMaterialLocalizations.delegate, GlobalCupertinoLocalizations.delegate,
  /// and GlobalWidgetsLocalizations.delegate.
  ///
  /// Additional delegates can be added by appending to this list in
  /// MaterialApp. This list does not have to be used at all if a custom list
  /// of delegates is preferred or required.
  static const List<LocalizationsDelegate<dynamic>> localizationsDelegates =
      <LocalizationsDelegate<dynamic>>[
        delegate,
        GlobalMaterialLocalizations.delegate,
        GlobalCupertinoLocalizations.delegate,
        GlobalWidgetsLocalizations.delegate,
      ];

  /// A list of this localizations delegate's supported locales.
  static const List<Locale> supportedLocales = <Locale>[
    Locale('de'),
    Locale('en'),
    Locale('es'),
    Locale('fr'),
    Locale('ja'),
    Locale('pt'),
    Locale('pt', 'BR'),
  ];

  /// The Invoices tab's label in the bottom bar. Five tabs share a 360dp-wide bar (about 72dp each) and the label must fit on one line at 1.3x text: test/screens/home_nav_fit_test.dart measures it. A shorter correct word beats a longer exact one.
  ///
  /// In en, this message translates to:
  /// **'Invoices'**
  String get navInvoices;

  /// No description provided for @navContracts.
  ///
  /// In en, this message translates to:
  /// **'Contracts'**
  String get navContracts;

  /// The Approvals tab's label in the bottom bar (invoices to approve, and exceptions). A verb, like Pay: 'Approvals' is 2dp too wide at 1.3x text on a 360dp phone. Same width limit as navInvoices.
  ///
  /// In en, this message translates to:
  /// **'Approve'**
  String get navApprovals;

  /// No description provided for @navVendors.
  ///
  /// In en, this message translates to:
  /// **'Vendors'**
  String get navVendors;

  /// The Pay tab's label in the bottom bar. Same width limit as navInvoices.
  ///
  /// In en, this message translates to:
  /// **'Pay'**
  String get navPay;

  /// No description provided for @navSettings.
  ///
  /// In en, this message translates to:
  /// **'Settings'**
  String get navSettings;

  /// No description provided for @shellAppName.
  ///
  /// In en, this message translates to:
  /// **'FeohLedger'**
  String get shellAppName;

  /// No description provided for @commonSave.
  ///
  /// In en, this message translates to:
  /// **'Save'**
  String get commonSave;

  /// No description provided for @commonSaving.
  ///
  /// In en, this message translates to:
  /// **'Saving…'**
  String get commonSaving;

  /// No description provided for @commonCancel.
  ///
  /// In en, this message translates to:
  /// **'Cancel'**
  String get commonCancel;

  /// No description provided for @commonLoading.
  ///
  /// In en, this message translates to:
  /// **'Loading…'**
  String get commonLoading;

  /// No description provided for @commonRetry.
  ///
  /// In en, this message translates to:
  /// **'Retry'**
  String get commonRetry;

  /// No description provided for @commonLoadErrorConnection.
  ///
  /// In en, this message translates to:
  /// **'Couldn\'t reach FeohLedger. Check your connection and tap Retry.'**
  String get commonLoadErrorConnection;

  /// No description provided for @commonAll.
  ///
  /// In en, this message translates to:
  /// **'All'**
  String get commonAll;

  /// No description provided for @commonSearch.
  ///
  /// In en, this message translates to:
  /// **'Search'**
  String get commonSearch;

  /// No description provided for @commonClear.
  ///
  /// In en, this message translates to:
  /// **'Clear'**
  String get commonClear;

  /// No description provided for @commonApply.
  ///
  /// In en, this message translates to:
  /// **'Apply'**
  String get commonApply;

  /// No description provided for @commonClose.
  ///
  /// In en, this message translates to:
  /// **'Close'**
  String get commonClose;

  /// No description provided for @settingsTitle.
  ///
  /// In en, this message translates to:
  /// **'Settings'**
  String get settingsTitle;

  /// No description provided for @settingsWorkspace.
  ///
  /// In en, this message translates to:
  /// **'Workspace'**
  String get settingsWorkspace;

  /// No description provided for @settingsWorkspaceNotSet.
  ///
  /// In en, this message translates to:
  /// **'Not set'**
  String get settingsWorkspaceNotSet;

  /// No description provided for @settingsApiServer.
  ///
  /// In en, this message translates to:
  /// **'API Server'**
  String get settingsApiServer;

  /// No description provided for @settingsBiometricUnlock.
  ///
  /// In en, this message translates to:
  /// **'Biometric Unlock'**
  String get settingsBiometricUnlock;

  /// No description provided for @settingsBiometricHint.
  ///
  /// In en, this message translates to:
  /// **'Use fingerprint or face to unlock'**
  String get settingsBiometricHint;

  /// No description provided for @settingsSignOut.
  ///
  /// In en, this message translates to:
  /// **'Sign Out'**
  String get settingsSignOut;

  /// No description provided for @settingsLanguage.
  ///
  /// In en, this message translates to:
  /// **'Language'**
  String get settingsLanguage;

  /// No description provided for @settingsLanguageHint.
  ///
  /// In en, this message translates to:
  /// **'Choose the language used across the app. Your choice is saved on this device.'**
  String get settingsLanguageHint;

  /// No description provided for @settingsLanguageSystem.
  ///
  /// In en, this message translates to:
  /// **'System default'**
  String get settingsLanguageSystem;

  /// No description provided for @dashboardUpcoming.
  ///
  /// In en, this message translates to:
  /// **'Upcoming'**
  String get dashboardUpcoming;

  /// Dashboard KPI title: open invoices past their due date, counted over the whole book.
  ///
  /// In en, this message translates to:
  /// **'Overdue'**
  String get dashboardOverdue;

  /// No description provided for @dashboardTopVendors.
  ///
  /// In en, this message translates to:
  /// **'Top Vendors'**
  String get dashboardTopVendors;

  /// No description provided for @dashboardCachedBanner.
  ///
  /// In en, this message translates to:
  /// **'Showing cached data — couldn\'t reach the server'**
  String get dashboardCachedBanner;

  /// No description provided for @dashboardLoadError.
  ///
  /// In en, this message translates to:
  /// **'Couldn\'t load the dashboard. Check your connection and tap Retry.'**
  String get dashboardLoadError;

  /// No description provided for @dashboardRefreshFailed.
  ///
  /// In en, this message translates to:
  /// **'Couldn\'t refresh — these are the last figures loaded. Tap Retry to try again.'**
  String get dashboardRefreshFailed;

  /// No description provided for @dashboardOverview.
  ///
  /// In en, this message translates to:
  /// **'Overview'**
  String get dashboardOverview;

  /// No description provided for @dashboardEmpty.
  ///
  /// In en, this message translates to:
  /// **'No invoices yet. Captured and uploaded invoices will appear here.'**
  String get dashboardEmpty;

  /// No description provided for @dashboardTopVendorsEmpty.
  ///
  /// In en, this message translates to:
  /// **'No vendor spend yet.'**
  String get dashboardTopVendorsEmpty;

  /// No description provided for @dashboardInvoiceCount.
  ///
  /// In en, this message translates to:
  /// **'{count, plural, one {{count} invoice} other {{count} invoices}}'**
  String dashboardInvoiceCount(int count);

  /// No description provided for @partialConversionCurrencyFallback.
  ///
  /// In en, this message translates to:
  /// **'the reporting currency'**
  String get partialConversionCurrencyFallback;

  /// No description provided for @dashboardKpiUnconverted.
  ///
  /// In en, this message translates to:
  /// **'{label}: partial — {count, plural, one {{count} invoice} other {{count} invoices}} with no exchange rate into {currency}, counted at face value, so the total mixes currencies by that much.'**
  String dashboardKpiUnconverted(String label, int count, String currency);

  /// No description provided for @dashboardAgingUnconverted.
  ///
  /// In en, this message translates to:
  /// **'Partial: {count, plural, one {{count} invoice} other {{count} invoices}} with no exchange rate into {currency}, counted at face value — the bands below mix currencies by that much.'**
  String dashboardAgingUnconverted(int count, String currency);

  /// No description provided for @dashboardTopVendorsUnconverted.
  ///
  /// In en, this message translates to:
  /// **'Partial: {count, plural, one {{count} invoice} other {{count} invoices}} with no exchange rate into {currency}, counted at face value — so these vendors are not all ranked in the same currency. Book the missing rate before acting on the order.'**
  String dashboardTopVendorsUnconverted(int count, String currency);

  /// No description provided for @dashboardVendorFaceValueCount.
  ///
  /// In en, this message translates to:
  /// **'{count, plural, one {{count} at face value} other {{count} at face value}}'**
  String dashboardVendorFaceValueCount(int count);

  /// No description provided for @invoicesSearchHint.
  ///
  /// In en, this message translates to:
  /// **'Search invoices...'**
  String get invoicesSearchHint;

  /// No description provided for @invoicesSearchAria.
  ///
  /// In en, this message translates to:
  /// **'Search invoices'**
  String get invoicesSearchAria;

  /// No description provided for @invoicesAdvancedSearch.
  ///
  /// In en, this message translates to:
  /// **'Advanced Search'**
  String get invoicesAdvancedSearch;

  /// No description provided for @invoicesAdvancedSearchActive.
  ///
  /// In en, this message translates to:
  /// **'Advanced search, filters active'**
  String get invoicesAdvancedSearchActive;

  /// No description provided for @invoicesCaptureInvoice.
  ///
  /// In en, this message translates to:
  /// **'Capture Invoice'**
  String get invoicesCaptureInvoice;

  /// No description provided for @invoicesCaptureInvoiceLabel.
  ///
  /// In en, this message translates to:
  /// **'Capture invoice'**
  String get invoicesCaptureInvoiceLabel;

  /// No description provided for @invoicesEmpty.
  ///
  /// In en, this message translates to:
  /// **'No invoices found'**
  String get invoicesEmpty;

  /// No description provided for @invoicesFilterAll.
  ///
  /// In en, this message translates to:
  /// **'All'**
  String get invoicesFilterAll;

  /// No description provided for @invoicesFilterNew.
  ///
  /// In en, this message translates to:
  /// **'New'**
  String get invoicesFilterNew;

  /// No description provided for @invoicesFilterPending.
  ///
  /// In en, this message translates to:
  /// **'Pending'**
  String get invoicesFilterPending;

  /// No description provided for @invoicesFilterReview.
  ///
  /// In en, this message translates to:
  /// **'Review'**
  String get invoicesFilterReview;

  /// No description provided for @invoicesFilterApproved.
  ///
  /// In en, this message translates to:
  /// **'Approved'**
  String get invoicesFilterApproved;

  /// No description provided for @invoicesFilterRejected.
  ///
  /// In en, this message translates to:
  /// **'Rejected'**
  String get invoicesFilterRejected;

  /// No description provided for @invoicesFilterPaid.
  ///
  /// In en, this message translates to:
  /// **'Paid'**
  String get invoicesFilterPaid;

  /// Invoices list quick-view chip: owed and past due, across statuses (the set the dashboard Overdue figure counts).
  ///
  /// In en, this message translates to:
  /// **'Overdue'**
  String get invoicesFilterOverdue;

  /// Invoices list status chip: invoices whose read or accounting-system send failed (status `failed`). Home's 'need fixing' row opens the list on it.
  ///
  /// In en, this message translates to:
  /// **'Failed'**
  String get invoicesFilterFailed;

  /// No description provided for @invoicesColInvoiceNumber.
  ///
  /// In en, this message translates to:
  /// **'Invoice #'**
  String get invoicesColInvoiceNumber;

  /// No description provided for @invoicesColVendor.
  ///
  /// In en, this message translates to:
  /// **'Vendor'**
  String get invoicesColVendor;

  /// No description provided for @invoicesColAmount.
  ///
  /// In en, this message translates to:
  /// **'Amount'**
  String get invoicesColAmount;

  /// No description provided for @invoicesColDueDate.
  ///
  /// In en, this message translates to:
  /// **'Due Date'**
  String get invoicesColDueDate;

  /// No description provided for @invoicesColStatus.
  ///
  /// In en, this message translates to:
  /// **'Status'**
  String get invoicesColStatus;

  /// No description provided for @notificationsTitle.
  ///
  /// In en, this message translates to:
  /// **'Notifications'**
  String get notificationsTitle;

  /// No description provided for @notificationsMarkAllRead.
  ///
  /// In en, this message translates to:
  /// **'Mark all read'**
  String get notificationsMarkAllRead;

  /// No description provided for @notificationsMarkAllReadLabel.
  ///
  /// In en, this message translates to:
  /// **'Mark all notifications read'**
  String get notificationsMarkAllReadLabel;

  /// No description provided for @notificationsFilterUnread.
  ///
  /// In en, this message translates to:
  /// **'Unread'**
  String get notificationsFilterUnread;

  /// No description provided for @notificationsAllMarkedRead.
  ///
  /// In en, this message translates to:
  /// **'All notifications marked read'**
  String get notificationsAllMarkedRead;

  /// No description provided for @notificationsCouldNotMarkAll.
  ///
  /// In en, this message translates to:
  /// **'Could not mark all read'**
  String get notificationsCouldNotMarkAll;

  /// No description provided for @notificationsEmptyUnread.
  ///
  /// In en, this message translates to:
  /// **'No unread notifications'**
  String get notificationsEmptyUnread;

  /// No description provided for @notificationsEmpty.
  ///
  /// In en, this message translates to:
  /// **'No notifications'**
  String get notificationsEmpty;

  /// No description provided for @notificationsNothingYet.
  ///
  /// In en, this message translates to:
  /// **'Nothing here yet'**
  String get notificationsNothingYet;

  /// Notifications list first-load failure carrying the server's own reason. A connection failure uses commonLoadErrorConnection instead.
  ///
  /// In en, this message translates to:
  /// **'Couldn\'t load notifications: {error}'**
  String notificationsLoadErrorPrefix(String error);

  /// No description provided for @vendorsTitle.
  ///
  /// In en, this message translates to:
  /// **'Vendors'**
  String get vendorsTitle;

  /// No description provided for @vendorsSyncErp.
  ///
  /// In en, this message translates to:
  /// **'Sync from ERP'**
  String get vendorsSyncErp;

  /// No description provided for @vendorsSyncErpLabel.
  ///
  /// In en, this message translates to:
  /// **'Sync vendors from ERP'**
  String get vendorsSyncErpLabel;

  /// No description provided for @vendorsSearchHint.
  ///
  /// In en, this message translates to:
  /// **'Search vendors...'**
  String get vendorsSearchHint;

  /// No description provided for @vendorsFilterUnverified.
  ///
  /// In en, this message translates to:
  /// **'Unverified'**
  String get vendorsFilterUnverified;

  /// No description provided for @vendorsFilterActive.
  ///
  /// In en, this message translates to:
  /// **'Active'**
  String get vendorsFilterActive;

  /// No description provided for @vendorsFilterInactive.
  ///
  /// In en, this message translates to:
  /// **'Inactive'**
  String get vendorsFilterInactive;

  /// No description provided for @vendorsFilterRejected.
  ///
  /// In en, this message translates to:
  /// **'Rejected'**
  String get vendorsFilterRejected;

  /// No description provided for @vendorsEmpty.
  ///
  /// In en, this message translates to:
  /// **'No vendors found'**
  String get vendorsEmpty;

  /// Vendors list first-load failure carrying the server's own reason (a 403 / 500 detail). A connection failure uses commonLoadErrorConnection instead.
  ///
  /// In en, this message translates to:
  /// **'Couldn\'t load vendors: {error}'**
  String vendorsLoadErrorPrefix(String error);

  /// No description provided for @vendorActionVerify.
  ///
  /// In en, this message translates to:
  /// **'Verify'**
  String get vendorActionVerify;

  /// No description provided for @vendorActionReject.
  ///
  /// In en, this message translates to:
  /// **'Reject'**
  String get vendorActionReject;

  /// No description provided for @vendorUnverifiedLabel.
  ///
  /// In en, this message translates to:
  /// **'Unverified vendor'**
  String get vendorUnverifiedLabel;

  /// No description provided for @vendorVerifyHint.
  ///
  /// In en, this message translates to:
  /// **'Make eligible for payment'**
  String get vendorVerifyHint;

  /// No description provided for @vendorRejectHint.
  ///
  /// In en, this message translates to:
  /// **'Mark as invalid / duplicate'**
  String get vendorRejectHint;

  /// No description provided for @vendorVerified.
  ///
  /// In en, this message translates to:
  /// **'Vendor verified'**
  String get vendorVerified;

  /// No description provided for @vendorRejected.
  ///
  /// In en, this message translates to:
  /// **'Vendor rejected'**
  String get vendorRejected;

  /// No description provided for @vendorRejectConfirmTitle.
  ///
  /// In en, this message translates to:
  /// **'Reject {name}?'**
  String vendorRejectConfirmTitle(String name);

  /// Confirm dialog before rejecting a vendor. The server cancels the vendor's live virtual cards on reject.
  ///
  /// In en, this message translates to:
  /// **'{name} will be marked rejected. Any live virtual cards issued to it will be cancelled.'**
  String vendorRejectConfirmBody(String name);

  /// No description provided for @vendorCardsNotClosed.
  ///
  /// In en, this message translates to:
  /// **'{count, plural, one {{count} virtual card could not be cancelled at the card provider and is still live. Retry from the web app.} other {{count} virtual cards could not be cancelled at the card provider and are still live. Retry from the web app.}}'**
  String vendorCardsNotClosed(int count);

  /// No description provided for @vendorCardsRequireVoid.
  ///
  /// In en, this message translates to:
  /// **'{count, plural, one {{count} virtual card backs a scheduled payment and is still live — void that payment to cancel it.} other {{count} virtual cards back scheduled payments and are still live — void those payments to cancel them.}}'**
  String vendorCardsRequireVoid(int count);

  /// No description provided for @vendorActionFailed.
  ///
  /// In en, this message translates to:
  /// **'Action failed'**
  String get vendorActionFailed;

  /// No description provided for @vendorSyncFailed.
  ///
  /// In en, this message translates to:
  /// **'ERP sync failed: {error}'**
  String vendorSyncFailed(String error);

  /// No description provided for @exceptionsFilterOpen.
  ///
  /// In en, this message translates to:
  /// **'Open'**
  String get exceptionsFilterOpen;

  /// No description provided for @exceptionsFilterEscalated.
  ///
  /// In en, this message translates to:
  /// **'Escalated'**
  String get exceptionsFilterEscalated;

  /// No description provided for @exceptionsFilterResolved.
  ///
  /// In en, this message translates to:
  /// **'Resolved'**
  String get exceptionsFilterResolved;

  /// No description provided for @exceptionsFilterDismissed.
  ///
  /// In en, this message translates to:
  /// **'Dismissed'**
  String get exceptionsFilterDismissed;

  /// No description provided for @exceptionsEmpty.
  ///
  /// In en, this message translates to:
  /// **'No exceptions'**
  String get exceptionsEmpty;

  /// No description provided for @exceptionsQueueClear.
  ///
  /// In en, this message translates to:
  /// **'The exception queue is clear'**
  String get exceptionsQueueClear;

  /// No description provided for @exceptionActionResolve.
  ///
  /// In en, this message translates to:
  /// **'Resolve'**
  String get exceptionActionResolve;

  /// No description provided for @exceptionActionEscalate.
  ///
  /// In en, this message translates to:
  /// **'Escalate'**
  String get exceptionActionEscalate;

  /// No description provided for @exceptionActionDismiss.
  ///
  /// In en, this message translates to:
  /// **'Dismiss'**
  String get exceptionActionDismiss;

  /// No description provided for @exceptionResolved.
  ///
  /// In en, this message translates to:
  /// **'Exception resolved'**
  String get exceptionResolved;

  /// No description provided for @exceptionEscalated.
  ///
  /// In en, this message translates to:
  /// **'Exception escalated'**
  String get exceptionEscalated;

  /// No description provided for @exceptionDismissed.
  ///
  /// In en, this message translates to:
  /// **'Exception dismissed'**
  String get exceptionDismissed;

  /// No description provided for @exceptionActionFailed.
  ///
  /// In en, this message translates to:
  /// **'Action failed'**
  String get exceptionActionFailed;

  /// No description provided for @paymentsEmpty.
  ///
  /// In en, this message translates to:
  /// **'No payments'**
  String get paymentsEmpty;

  /// Payments history first-load failure carrying the server's own reason. A connection failure uses commonLoadErrorConnection instead.
  ///
  /// In en, this message translates to:
  /// **'Couldn\'t load payments: {error}'**
  String paymentsLoadErrorPrefix(String error);

  /// Payments history row: the US-dollar figure a person recorded for the US 1099 tax form on a payment made in another currency. The amount arrives already formatted in dollars. Keep the words US dollars: the row's own amount can carry a bare $ in another dollar currency.
  ///
  /// In en, this message translates to:
  /// **'US-dollar figure for the 1099: {amount}'**
  String paymentsUsdReported(String amount);

  /// Under paymentsUsdReported: where the exchange rate came from, as the person who recorded it typed it.
  ///
  /// In en, this message translates to:
  /// **'Rate source: {source}'**
  String paymentsUsdRateSource(String source);

  /// Under paymentsUsdReported: the calendar date the exchange rate is of, already localized.
  ///
  /// In en, this message translates to:
  /// **'Rate date: {date}'**
  String paymentsUsdRateDate(String date);

  /// No description provided for @paymentStatusPending.
  ///
  /// In en, this message translates to:
  /// **'Pending'**
  String get paymentStatusPending;

  /// No description provided for @paymentStatusProcessing.
  ///
  /// In en, this message translates to:
  /// **'Processing'**
  String get paymentStatusProcessing;

  /// No description provided for @paymentStatusCompleted.
  ///
  /// In en, this message translates to:
  /// **'Completed'**
  String get paymentStatusCompleted;

  /// No description provided for @paymentStatusFailed.
  ///
  /// In en, this message translates to:
  /// **'Failed'**
  String get paymentStatusFailed;

  /// No description provided for @paymentStatusCancelled.
  ///
  /// In en, this message translates to:
  /// **'Cancelled'**
  String get paymentStatusCancelled;

  /// No description provided for @paymentStatusSubmitted.
  ///
  /// In en, this message translates to:
  /// **'Submitted'**
  String get paymentStatusSubmitted;

  /// No description provided for @paymentStatusVoided.
  ///
  /// In en, this message translates to:
  /// **'Voided'**
  String get paymentStatusVoided;

  /// No description provided for @approvalsAllCaughtUp.
  ///
  /// In en, this message translates to:
  /// **'All caught up!'**
  String get approvalsAllCaughtUp;

  /// No description provided for @approvalsNoneWaiting.
  ///
  /// In en, this message translates to:
  /// **'No invoices waiting for approval'**
  String get approvalsNoneWaiting;

  /// No description provided for @approvalsPendingCount.
  ///
  /// In en, this message translates to:
  /// **'{count, plural, one {{count} invoice pending} other {{count} invoices pending}}'**
  String approvalsPendingCount(int count);

  /// No description provided for @approvalActionApprove.
  ///
  /// In en, this message translates to:
  /// **'Approve'**
  String get approvalActionApprove;

  /// No description provided for @approvalActionReject.
  ///
  /// In en, this message translates to:
  /// **'Reject'**
  String get approvalActionReject;

  /// No description provided for @approvalApproved.
  ///
  /// In en, this message translates to:
  /// **'Invoice approved'**
  String get approvalApproved;

  /// No description provided for @captureTitle.
  ///
  /// In en, this message translates to:
  /// **'Capture Invoice'**
  String get captureTitle;

  /// No description provided for @captureChange.
  ///
  /// In en, this message translates to:
  /// **'Change'**
  String get captureChange;

  /// No description provided for @captureUpload.
  ///
  /// In en, this message translates to:
  /// **'Upload'**
  String get captureUpload;

  /// No description provided for @captureUploading.
  ///
  /// In en, this message translates to:
  /// **'Uploading…'**
  String get captureUploading;

  /// No description provided for @captureEmptyPrompt.
  ///
  /// In en, this message translates to:
  /// **'Take a photo, choose from gallery, or pick a file'**
  String get captureEmptyPrompt;

  /// No description provided for @captureCamera.
  ///
  /// In en, this message translates to:
  /// **'Camera'**
  String get captureCamera;

  /// No description provided for @captureGallery.
  ///
  /// In en, this message translates to:
  /// **'Gallery'**
  String get captureGallery;

  /// No description provided for @captureChooseFile.
  ///
  /// In en, this message translates to:
  /// **'Choose file'**
  String get captureChooseFile;

  /// No description provided for @captureSupportedFormats.
  ///
  /// In en, this message translates to:
  /// **'Supports PDF, PNG, JPG and TIFF'**
  String get captureSupportedFormats;

  /// No description provided for @captureUploadSuccess.
  ///
  /// In en, this message translates to:
  /// **'Invoice uploaded successfully'**
  String get captureUploadSuccess;

  /// No description provided for @captureUploadFailedStatus.
  ///
  /// In en, this message translates to:
  /// **'Upload failed ({status}): {message}'**
  String captureUploadFailedStatus(int status, String message);

  /// No description provided for @captureUploadFailed.
  ///
  /// In en, this message translates to:
  /// **'Upload failed: {error}'**
  String captureUploadFailed(String error);

  /// No description provided for @captureSelectedDocument.
  ///
  /// In en, this message translates to:
  /// **'Selected document: {name}'**
  String captureSelectedDocument(String name);

  /// No description provided for @capturePdfReady.
  ///
  /// In en, this message translates to:
  /// **'PDF document ready to upload'**
  String get capturePdfReady;

  /// No description provided for @advSearchTitle.
  ///
  /// In en, this message translates to:
  /// **'Advanced Search'**
  String get advSearchTitle;

  /// No description provided for @advSearchClose.
  ///
  /// In en, this message translates to:
  /// **'Close advanced search'**
  String get advSearchClose;

  /// No description provided for @advSearchVendor.
  ///
  /// In en, this message translates to:
  /// **'Vendor'**
  String get advSearchVendor;

  /// No description provided for @advSearchPoNumber.
  ///
  /// In en, this message translates to:
  /// **'PO Number'**
  String get advSearchPoNumber;

  /// No description provided for @advSearchMinAmount.
  ///
  /// In en, this message translates to:
  /// **'Min amount'**
  String get advSearchMinAmount;

  /// No description provided for @advSearchMaxAmount.
  ///
  /// In en, this message translates to:
  /// **'Max amount'**
  String get advSearchMaxAmount;

  /// No description provided for @advSearchDueFrom.
  ///
  /// In en, this message translates to:
  /// **'Due from'**
  String get advSearchDueFrom;

  /// No description provided for @advSearchDueTo.
  ///
  /// In en, this message translates to:
  /// **'Due to'**
  String get advSearchDueTo;

  /// No description provided for @advSearchAny.
  ///
  /// In en, this message translates to:
  /// **'Any'**
  String get advSearchAny;

  /// No description provided for @advSearchInvalidAmount.
  ///
  /// In en, this message translates to:
  /// **'Enter a valid amount (e.g. 1000)'**
  String get advSearchInvalidAmount;

  /// No description provided for @advSearchCurrency.
  ///
  /// In en, this message translates to:
  /// **'Currency'**
  String get advSearchCurrency;

  /// No description provided for @advSearchInvalidCurrency.
  ///
  /// In en, this message translates to:
  /// **'Enter a three-letter currency code, such as USD or KWD'**
  String get advSearchInvalidCurrency;

  /// No description provided for @advSearchMinMaxError.
  ///
  /// In en, this message translates to:
  /// **'Min must not exceed max'**
  String get advSearchMinMaxError;

  /// No description provided for @advSearchClearField.
  ///
  /// In en, this message translates to:
  /// **'Clear {label}'**
  String advSearchClearField(String label);

  /// No description provided for @advSearchDateFieldHint.
  ///
  /// In en, this message translates to:
  /// **'{label}, currently {value}. Double tap to change.'**
  String advSearchDateFieldHint(String label, String value);

  /// No description provided for @invoiceDetailTitle.
  ///
  /// In en, this message translates to:
  /// **'Invoice Detail'**
  String get invoiceDetailTitle;

  /// No description provided for @invoiceDetailEdit.
  ///
  /// In en, this message translates to:
  /// **'Edit'**
  String get invoiceDetailEdit;

  /// No description provided for @invoiceDetailEditLabel.
  ///
  /// In en, this message translates to:
  /// **'Edit invoice'**
  String get invoiceDetailEditLabel;

  /// No description provided for @invoiceDetailRetry.
  ///
  /// In en, this message translates to:
  /// **'Retry'**
  String get invoiceDetailRetry;

  /// No description provided for @invoiceDetailErrorPrefix.
  ///
  /// In en, this message translates to:
  /// **'Error: {error}'**
  String invoiceDetailErrorPrefix(String error);

  /// No description provided for @invoiceDetailNoChanges.
  ///
  /// In en, this message translates to:
  /// **'No changes to save'**
  String get invoiceDetailNoChanges;

  /// No description provided for @invoiceDetailUpdated.
  ///
  /// In en, this message translates to:
  /// **'Invoice updated'**
  String get invoiceDetailUpdated;

  /// No description provided for @invoiceDetailUpdateFailed.
  ///
  /// In en, this message translates to:
  /// **'Could not save changes: {error}'**
  String invoiceDetailUpdateFailed(String error);

  /// GL-chart refusal (lib/l10n/gl_chart_refusal_messages.dart): codes that belong to another entity's chart. {codes} is the quoted, comma-joined code list; {count} its length.
  ///
  /// In en, this message translates to:
  /// **'{count, plural, one {GL account} other {GL accounts}} {codes} {count, plural, one {belongs to} other {belong to}} another entity\'s chart of accounts, not this invoice\'s.'**
  String glChartRefusalForeign(int count, String codes);

  /// No description provided for @glChartRefusalRetired.
  ///
  /// In en, this message translates to:
  /// **'{count, plural, one {GL account} other {GL accounts}} {codes} {count, plural, one {is retired} other {are retired}} in this invoice\'s chart.'**
  String glChartRefusalRetired(int count, String codes);

  /// No description provided for @glChartRefusalUnknown.
  ///
  /// In en, this message translates to:
  /// **'{count, plural, one {GL account} other {GL accounts}} {codes} {count, plural, one {is not} other {are not}} in this invoice\'s chart of accounts.'**
  String glChartRefusalUnknown(int count, String codes);

  /// No description provided for @glChartRefusalPick.
  ///
  /// In en, this message translates to:
  /// **'Choose a code from the invoice\'s own chart — the shared accounts plus its entity\'s own.'**
  String get glChartRefusalPick;

  /// No description provided for @glChartRefusalPickActive.
  ///
  /// In en, this message translates to:
  /// **'Choose an active code from the invoice\'s own chart — the shared accounts plus its entity\'s own.'**
  String get glChartRefusalPickActive;

  /// No description provided for @glChartRefusalOnLines.
  ///
  /// In en, this message translates to:
  /// **'Line items: {reasons}'**
  String glChartRefusalOnLines(String reasons);

  /// Coded refusal (lib/l10n/coded_refusal_messages.dart) `approval_segregation`: the approver is implicated in the invoice.
  ///
  /// In en, this message translates to:
  /// **'You created or changed this invoice, so someone else must approve it.'**
  String get codedRefusalApprovalSegregation;

  /// Appended to the approval_segregation refusal when the refused user is the only active user in the workspace (params.sole_user, backend decisions §672).
  ///
  /// In en, this message translates to:
  /// **'You\'re the only person in this workspace, so no one else can approve it yet. Invite a second person to approve, or turn off segregation in the approval step (on the web).'**
  String get codedRefusalApprovalSoleUser;

  /// Appended to the approval_segregation refusal: how many of the approvers the step names segregation leaves free to approve (params.named_others, backend decisions §673).
  ///
  /// In en, this message translates to:
  /// **'{n, plural, one{{n} other named approver can approve it.} other{{n} other named approvers can approve it.}}'**
  String codedRefusalApprovalNamedOthers(int n);

  /// Appended to the approval_segregation refusal when none of the approvers the step names is free to approve (params.named_others is 0, backend decisions §673).
  ///
  /// In en, this message translates to:
  /// **'None of the other named approvers can approve it either. Ask an admin to change the approval step (on the web).'**
  String get codedRefusalApprovalNoNamedOthers;

  /// Shown after an approval that cleared only the current level of a multi-level approval chain: the invoice still needs more sign-offs.
  ///
  /// In en, this message translates to:
  /// **'Your approval is recorded. This invoice still needs more sign-offs before it is approved.'**
  String get approvalRecordedPartial;

  /// Title of the confirmation dialog a swipe-to-approve opens on the Approvals queue.
  ///
  /// In en, this message translates to:
  /// **'Approve this invoice?'**
  String get approvalSwipeConfirmTitle;

  /// Body of the swipe-to-approve confirmation: a swipe cannot be undone; taking an approval back is a recall with a reason.
  ///
  /// In en, this message translates to:
  /// **'A swipe can\'t be undone. Taking an approval back later means recalling it with a reason.'**
  String get approvalSwipeConfirmBody;

  /// Settings row title for push notifications.
  ///
  /// In en, this message translates to:
  /// **'Push notifications'**
  String get settingsPushNotifications;

  /// Settings row subtitle: push notifications are not live yet (no server-side sender). Says where alerts arrive instead.
  ///
  /// In en, this message translates to:
  /// **'Not live yet: FeohLedger doesn\'t send push notifications yet. New approvals and alerts show in the bell, and arrive by email.'**
  String get settingsPushNotLive;

  /// Coded refusal (lib/l10n/coded_refusal_messages.dart) `approval_segregation_receiver`: the approver recorded a goods receipt the invoice is billed against.
  ///
  /// In en, this message translates to:
  /// **'You recorded a goods receipt this invoice is billed against, so someone else must approve it.'**
  String get codedRefusalApprovalSegregationReceiver;

  /// Coded refusal (lib/l10n/coded_refusal_messages.dart) `approval_segregation_inspector`: the approver recorded a quality inspection of the goods the invoice is billed against.
  ///
  /// In en, this message translates to:
  /// **'You recorded a quality inspection of the goods this invoice is billed against, so someone else must approve it.'**
  String get codedRefusalApprovalSegregationInspector;

  /// Coded refusal (lib/l10n/coded_refusal_messages.dart) `invoice_stale_approval`: the invoice changed after the approver loaded it, so nothing was approved.
  ///
  /// In en, this message translates to:
  /// **'This invoice was changed after you loaded it. Reload it and review the current version before approving.'**
  String get codedRefusalInvoiceStaleApproval;

  /// Coded refusal (lib/l10n/coded_refusal_messages.dart) `invoice_currency_has_payments`: re-coding the currency of an invoice that has a payment row (backend decisions §849).
  ///
  /// In en, this message translates to:
  /// **'This invoice has a payment on record, so its currency cannot be changed: the payment states what was paid in the invoice\'s current currency.'**
  String get codedRefusalInvoiceCurrencyHasPayments;

  /// Coded refusal `invoice_amounts_have_payments`: changing the amounts or line items of an invoice that has a payment row (backend decisions §857).
  ///
  /// In en, this message translates to:
  /// **'This invoice has a payment on record, so its amounts and line items cannot be changed: the payment states what was paid for it. Correct it with a credit memo or a new invoice.'**
  String get codedRefusalInvoiceAmountsHavePayments;

  /// Coded refusal `invoice_payee_has_payments`: changing the vendor, remittance address or payment method of an invoice that has a payment row (backend decisions §857).
  ///
  /// In en, this message translates to:
  /// **'This invoice has a payment on record, so its vendor, remittance address and payment method cannot be changed: the payment states who was paid. A different payee needs a new invoice.'**
  String get codedRefusalInvoicePayeeHasPayments;

  /// Coded refusal `approval_level_reuse`: the approver already signed a level of the chain, this one included.
  ///
  /// In en, this message translates to:
  /// **'You already approved a level of this chain; a different approver is required.'**
  String get codedRefusalApprovalLevelReuse;

  /// Coded refusal `approval_seat_needed_later` (backend decisions §885): a later chain level cannot clear without this approver, who may sign only one level. The placeholder is the later level's name.
  ///
  /// In en, this message translates to:
  /// **'Approving here would leave the later level “{level}” without enough approvers, because one person can approve only one level of this chain. Someone else has to approve this level. If nobody else can, reject the invoice and have it entered again after the levels are changed in the workflow definition.'**
  String codedRefusalApprovalSeatNeededLater(String level);

  /// Coded refusal `approval_wait_for_escalation` (backend decisions §922): signing the level now would leave its escalation nobody to bring in. The placeholder is the level's name.
  ///
  /// In en, this message translates to:
  /// **'Do not approve “{level}” yet. Another approver\'s place on this level can only be filled once the level escalates, and the escalation will need your approval. One person can approve a level only once, so approving now would leave it with too few approvers. Wait until the level has escalated, then approve.'**
  String codedRefusalApprovalWaitForEscalation(String level);

  /// Coded refusal `workflow_approval_invalid` (backend decisions §883, §885): the invoice's stored approval step holds a value no approval can be decided on. `step` counts from 1; `field` is the setting's stored name.
  ///
  /// In en, this message translates to:
  /// **'Step {step}: the value of “{field}” is not valid.'**
  String codedRefusalWorkflowApprovalInvalid(int step, String field);

  /// As codedRefusalWorkflowApprovalInvalid, for one level of the step's approval chain. `level` counts from 1.
  ///
  /// In en, this message translates to:
  /// **'Step {step}, approval level {level}: the value of “{field}” is not valid.'**
  String codedRefusalWorkflowApprovalLevelInvalid(
    int step,
    int level,
    String field,
  );

  /// Coded refusals `workflow_approval_invalid` and `approval_max_amount_misconfigured` with way_out `replace_steps` (backend decisions §945): an admin can replace the invoice's own copy of the steps, on the website only. {problem} is a full sentence. The action's name is the web's `invoices.modal.replaceSteps.open`.
  ///
  /// In en, this message translates to:
  /// **'{problem} This invoice keeps the steps it was entered with, so correcting the workflow doesn\'t change them. Once the workflow is right, an admin can open this invoice on the website and choose Replace Approval Steps.'**
  String codedRefusalWorkflowApprovalReplaceSteps(String problem);

  /// Coded refusal `approval_max_amount_misconfigured` when the invoice's own copy of the steps holds the amount; the {problem} of codedRefusalWorkflowApprovalReplaceSteps or codedRefusalWorkflowApprovalEnterAgain.
  ///
  /// In en, this message translates to:
  /// **'The approval step has an unusable maximum invoice amount.'**
  String get codedRefusalApprovalMaxUnusable;

  /// Coded refusal `workflow_approval_invalid` with way_out `reenter` (backend decisions §885): the value is in the invoice's own copy of the steps. {problem} is codedRefusalWorkflowApprovalInvalid or its Level variant, a full sentence.
  ///
  /// In en, this message translates to:
  /// **'{problem} This invoice keeps the steps it was entered with, so correcting the workflow doesn\'t change them. Once the workflow is right, delete the invoice and enter it again.'**
  String codedRefusalWorkflowApprovalEnterAgain(String problem);

  /// Coded refusal `approval_not_named_approver`.
  ///
  /// In en, this message translates to:
  /// **'You are not an authorized approver for this step.'**
  String get codedRefusalApprovalNotNamedApprover;

  /// Coded refusal `approval_max_amount_exceeded`. {amount} / {limit} are formatted money with their currency.
  ///
  /// In en, this message translates to:
  /// **'Invoice amount {amount} exceeds the maximum allowed {limit}.'**
  String codedRefusalApprovalMaxExceeded(String amount, String limit);

  /// Coded refusal `approval_max_amount_misconfigured`.
  ///
  /// In en, this message translates to:
  /// **'This workflow\'s approval step has an unusable maximum invoice amount. Approval is blocked until an admin corrects the workflow definition.'**
  String get codedRefusalApprovalMaxMisconfigured;

  /// Coded refusal `approval_cfo_required`. {amount} / {limit} are formatted money with their currency.
  ///
  /// In en, this message translates to:
  /// **'Invoice amount {amount} exceeds {limit}. CFO approval required.'**
  String codedRefusalApprovalCfoRequired(String amount, String limit);

  /// Coded refusal `approval_cfo_required` when the threshold itself is malformed.
  ///
  /// In en, this message translates to:
  /// **'Invoice amount {amount} exceeds the configured limit. CFO approval required.'**
  String codedRefusalApprovalCfoRequiredUnknownLimit(String amount);

  /// Coded refusal `approval_cfo_required` with `structuring_inexpressible`: another invoice in the vendor's structuring window could not be priced in the limit's currency, so a CFO must approve. {days} is the window length; {currency} the limit's currency.
  ///
  /// In en, this message translates to:
  /// **'Another invoice from this vendor ({days, plural, one {last {days} day} other {last {days} days}}) could not be expressed in {currency}, the currency the limit is set in, so this vendor\'s combined spend cannot be cleared against it. CFO approval required.'**
  String codedRefusalApprovalCfoStructuringInexpressible(
    int days,
    String currency,
  );

  /// Money-gate note: the structuring aggregate. {recent} / {aggregate} are formatted money; {days} the window length.
  ///
  /// In en, this message translates to:
  /// **'This invoice alone is under the threshold, but combined with {recent} in other recent invoices from this vendor ({days, plural, one {last {days} day} other {last {days} days}}) it totals {aggregate}.'**
  String codedRefusalGateStructuring(String recent, int days, String aggregate);

  /// Money-gate note: the invoice could not be converted into the limit's currency {currency}.
  ///
  /// In en, this message translates to:
  /// **'This invoice could not be expressed in {currency}, the currency the limit is set in, so it cannot be cleared against it.'**
  String codedRefusalGateInexpressible(String currency);

  /// Money-gate note: the converted figure {measured} that was compared.
  ///
  /// In en, this message translates to:
  /// **'Measured as {measured} — the limit is set in {currency}.'**
  String codedRefusalGateMeasured(String measured, String currency);

  /// Coded refusal `segregation_raiser` on resolving an exception.
  ///
  /// In en, this message translates to:
  /// **'Segregation of duties: the user whose action raised this exception cannot also clear it. Escalate it, or ask a different user to decide.'**
  String get codedRefusalExceptionSegregationRaiser;

  /// Coded refusal `segregation_implicated` on resolving an exception.
  ///
  /// In en, this message translates to:
  /// **'Segregation of duties: a user involved in creating this invoice cannot also clear an exception that blocks its payment. Escalate it, or ask a different user to decide.'**
  String get codedRefusalExceptionSegregationImplicated;

  /// Coded refusal `segregation_approver` on resolving an exception (backend decisions §420).
  ///
  /// In en, this message translates to:
  /// **'Segregation of duties: a user who approved this invoice cannot also clear its receipt or inspection hold. Escalate it, or ask a different user to decide.'**
  String get codedRefusalExceptionSegregationApprover;

  /// No description provided for @invoiceDetailApproved.
  ///
  /// In en, this message translates to:
  /// **'Invoice approved'**
  String get invoiceDetailApproved;

  /// No description provided for @invoiceDetailApproveFailed.
  ///
  /// In en, this message translates to:
  /// **'Could not approve invoice — please try again'**
  String get invoiceDetailApproveFailed;

  /// No description provided for @invoiceDetailRejected.
  ///
  /// In en, this message translates to:
  /// **'Invoice rejected'**
  String get invoiceDetailRejected;

  /// No description provided for @invoiceDetailRejectFailed.
  ///
  /// In en, this message translates to:
  /// **'Could not reject invoice — please try again'**
  String get invoiceDetailRejectFailed;

  /// No description provided for @invoiceDetailRejectTitle.
  ///
  /// In en, this message translates to:
  /// **'Reject Invoice'**
  String get invoiceDetailRejectTitle;

  /// No description provided for @invoiceDetailRejectReason.
  ///
  /// In en, this message translates to:
  /// **'Reason'**
  String get invoiceDetailRejectReason;

  /// No description provided for @invoiceDetailReject.
  ///
  /// In en, this message translates to:
  /// **'Reject'**
  String get invoiceDetailReject;

  /// Button on an approved invoice that recalls its approval back to review (POST /recall-approval).
  ///
  /// In en, this message translates to:
  /// **'Recall approval'**
  String get invoiceDetailRecall;

  /// Title of the reason prompt shown before recalling an approval.
  ///
  /// In en, this message translates to:
  /// **'Recall this approval?'**
  String get invoiceDetailRecallTitle;

  /// Explanation in the recall prompt: what a recall does and its segregation-of-duties consequence.
  ///
  /// In en, this message translates to:
  /// **'The invoice goes back to review so its figures can be corrected, then needs a fresh approval through the full approval chain. Segregation of duties will count you as involved in this invoice, as it does its uploader. The original approval stays in the audit trail.'**
  String get invoiceDetailRecallBody;

  /// Added to the recall prompt when `recall_needs_new_steps` is true (backend decisions §1006): the approval steps this invoice keeps can't be read, so an admin must replace them after the recall, on the website only. The action's name is the web's `invoices.modal.replaceSteps.open`.
  ///
  /// In en, this message translates to:
  /// **'This invoice's own approval steps can't be read. After the recall, nobody can approve it until an admin opens it on the website and chooses Replace Approval Steps.'**
  String get invoiceDetailRecallNeedsNewSteps;

  /// Label of the reason field in the recall prompt.
  ///
  /// In en, this message translates to:
  /// **'Why are you recalling it?'**
  String get invoiceDetailRecallReason;

  /// Snackbar after an approval was recalled.
  ///
  /// In en, this message translates to:
  /// **'Approval recalled. The invoice is back in review.'**
  String get invoiceDetailRecalled;

  /// Snackbar when a recall failed for a reason the app cannot state from its code.
  ///
  /// In en, this message translates to:
  /// **'Could not recall the approval — please try again'**
  String get invoiceDetailRecallFailed;

  /// Coded refusal `invoice_not_recallable` on recalling an approval.
  ///
  /// In en, this message translates to:
  /// **'Only an approved invoice, or one whose accounting system push failed after approval, can have its approval recalled.'**
  String get codedRefusalInvoiceNotRecallable;

  /// Coded refusal `invoice_recall_in_erp`: the accounting system may hold the bill.
  ///
  /// In en, this message translates to:
  /// **'The accounting system may already hold a bill for this invoice, and a bill there can be paid there. Void that bill first, from this invoice or in the accounting system; then its approval can be recalled.'**
  String get codedRefusalInvoiceRecallInErp;

  /// Coded refusal `invoice_recall_claimed` with claim `payment`.
  ///
  /// In en, this message translates to:
  /// **'FeohLedger is already paying this invoice: it has a live payment. Cancel its payment run or void the payment before recalling the approval.'**
  String get codedRefusalPaymentBlocksRecall;

  /// Coded refusal `invoice_recall_claimed` with claim `virtual_card`.
  ///
  /// In en, this message translates to:
  /// **'A virtual card has been issued to pay this invoice. Cancel the card before recalling the approval.'**
  String get codedRefusalCardBlocksRecall;

  /// Coded refusal `invoice_recall_peppol_transmitted`: the approved document was already sent over PEPPOL.
  ///
  /// In en, this message translates to:
  /// **'This invoice has already been sent over PEPPOL, and the receiver holds the approved document. Issue a credit note and send a corrected invoice; its approval can\'t be recalled.'**
  String get codedRefusalRecallPeppolTransmitted;

  /// Coded refusal `invoice_recall_mirror_unsigned`: the inter-company mirror is unsigned; delete it first.
  ///
  /// In en, this message translates to:
  /// **'This invoice has been routed inter-company, and its mirror under the other entity copied the approved figures. Delete the mirror (it hasn\'t been approved yet), then recall this approval, and route the invoice again once it is re-approved.'**
  String get codedRefusalRecallMirrorUnsigned;

  /// Coded refusal `invoice_recall_mirror_progressed`: the inter-company mirror was approved or is being paid.
  ///
  /// In en, this message translates to:
  /// **'This invoice has been routed inter-company, and its mirror under the other entity has already been approved or is being paid there. Correct the pair with a credit memo on each side; this approval can\'t be recalled.'**
  String get codedRefusalRecallMirrorProgressed;

  /// Coded refusal `invoice_recall_is_mirror`: the invoice is itself an inter-company mirror.
  ///
  /// In en, this message translates to:
  /// **'This invoice is an inter-company mirror: its figures are copied from the originating invoice under the other entity. Delete this mirror and correct the original invoice, then route it again.'**
  String get codedRefusalRecallIsMirror;

  /// Coded refusal `invoice_recall_no_approver` with reason `recaller`: it could not be approved again without the reader, so someone else must recall it.
  ///
  /// In en, this message translates to:
  /// **'This invoice can\'t be approved again without your approval, and whoever recalls an approval can\'t approve the invoice again. Ask someone else who can approve invoices to recall it.'**
  String get codedRefusalRecallNoApproverRecaller;

  /// Coded refusal `invoice_recall_no_approver` with reason `departed`: the approvers the invoice needs can no longer approve in this workspace.
  ///
  /// In en, this message translates to:
  /// **'This invoice needs the approval of people who can no longer approve in this workspace, so nobody could approve it again. Give one of them approval access again, or delete the invoice and enter it again.'**
  String get codedRefusalRecallNoApproverDeparted;

  /// Coded refusal `erp_void_in_progress`: resolving or dismissing the duplicate / fraud flag a void of the invoice's accounting system bill was started from, while that void is calling the accounting system.
  ///
  /// In en, this message translates to:
  /// **'This bill is being voided in the accounting system right now. Wait a few minutes, then check again.'**
  String get codedRefusalErpVoidInProgress;

  /// Coded refusal `payment_lock_contended`: the invoice's payments or cards changed while the request was updating them; nothing was written.
  ///
  /// In en, this message translates to:
  /// **'Payments on this invoice changed while it was being updated. Nothing was saved. Try again.'**
  String get codedRefusalPaymentLockContended;

  /// Coded refusal `partner_capability_required`: an admin of a workspace without partner access opened a Partner Admin action.
  ///
  /// In en, this message translates to:
  /// **'This workspace does not have partner access. An admin can turn it on on the web, in Organization settings → Partner access.'**
  String get codedRefusalPartnerCapabilityRequired;

  /// Coded refusal `partner_linking_disabled`: the link-code mint is off because the platform has no signing key configured.
  ///
  /// In en, this message translates to:
  /// **'Partner linking is not enabled on this platform yet, so no link code can be generated. Contact support.'**
  String get codedRefusalPartnerLinkingDisabled;

  /// Title of the reason prompt shown before bulk-rejecting the selected invoices.
  ///
  /// In en, this message translates to:
  /// **'Reject {count, plural, one {{count} invoice} other {{count} invoices}}'**
  String invoicesBulkRejectTitle(int count);

  /// Destructive delete action (bulk bar button, confirm-dialog button).
  ///
  /// In en, this message translates to:
  /// **'Delete'**
  String get commonDelete;

  /// Selected-row count, the title of the multi-select app bar (the BulkActionBar below it does not repeat it). Generic across lists (invoices, exceptions), so it names no noun.
  ///
  /// In en, this message translates to:
  /// **'{count, plural, one {{count} selected} other {{count} selected}}'**
  String bulkSelectedCount(int count);

  /// Tooltip + screen-reader label of the button that leaves multi-select mode.
  ///
  /// In en, this message translates to:
  /// **'Cancel selection'**
  String get bulkCancelSelection;

  /// Tooltip + screen-reader label of the select-all button in multi-select mode.
  ///
  /// In en, this message translates to:
  /// **'Select all'**
  String get bulkSelectAll;

  /// BulkActionBar button: export the selected rows.
  ///
  /// In en, this message translates to:
  /// **'Export'**
  String get bulkActionExport;

  /// BulkActionBar button: change the status of the selected rows.
  ///
  /// In en, this message translates to:
  /// **'Status'**
  String get bulkActionStatus;

  /// A bulk result line ({result}) followed by how many rows the backend skipped. Generic across lists, so it names no noun.
  ///
  /// In en, this message translates to:
  /// **'{result} ({skipped, plural, one {{skipped} skipped} other {{skipped} skipped}})'**
  String bulkResultWithSkipped(String result, int skipped);

  /// Fallback error detail when a failed bulk action carries no message.
  ///
  /// In en, this message translates to:
  /// **'unknown error'**
  String get bulkUnknownError;

  /// Invoices app-bar button that enters multi-select mode.
  ///
  /// In en, this message translates to:
  /// **'Select multiple'**
  String get invoicesSelectMultiple;

  /// Title of the bulk-delete confirmation dialog.
  ///
  /// In en, this message translates to:
  /// **'Delete invoices?'**
  String get invoicesBulkDeleteTitle;

  /// Body of the bulk-delete confirmation dialog.
  ///
  /// In en, this message translates to:
  /// **'{count, plural, one {Permanently delete {count} selected invoice?} other {Permanently delete {count} selected invoices?}} Invoices already paid or sent to the accounting system are skipped.'**
  String invoicesBulkDeleteBody(int count);

  /// Snackbar after a bulk delete.
  ///
  /// In en, this message translates to:
  /// **'{count, plural, one {Deleted {count} invoice} other {Deleted {count} invoices}}'**
  String invoicesBulkDeleted(int count);

  /// Snackbar when a bulk delete fails; {error} is the server detail.
  ///
  /// In en, this message translates to:
  /// **'Bulk delete failed: {error}'**
  String invoicesBulkDeleteFailed(String error);

  /// Heading of the bulk status-change sheet.
  ///
  /// In en, this message translates to:
  /// **'Change status to…'**
  String get invoicesBulkStatusSheetTitle;

  /// Snackbar after a bulk status change; {status} is the localized target status (invoiceStatus*).
  ///
  /// In en, this message translates to:
  /// **'{count, plural, one {Moved {count} invoice to {status}} other {Moved {count} invoices to {status}}}'**
  String invoicesBulkMoved(int count, String status);

  /// Snackbar when a bulk status change fails.
  ///
  /// In en, this message translates to:
  /// **'Bulk status change failed: {error}'**
  String invoicesBulkStatusFailed(String error);

  /// Heading of the bulk export format sheet.
  ///
  /// In en, this message translates to:
  /// **'Export as…'**
  String get invoicesBulkExportSheetTitle;

  /// Export format option (a file-format name).
  ///
  /// In en, this message translates to:
  /// **'CSV'**
  String get invoicesExportFormatCsv;

  /// Export format option (a file-format name).
  ///
  /// In en, this message translates to:
  /// **'XML'**
  String get invoicesExportFormatXml;

  /// Snackbar when a bulk export fails.
  ///
  /// In en, this message translates to:
  /// **'Export failed: {error}'**
  String invoicesBulkExportFailed(String error);

  /// Snackbar when the platform share sheet cannot be opened for an export.
  ///
  /// In en, this message translates to:
  /// **'Could not open the share sheet: {error}'**
  String invoicesBulkShareFailed(String error);

  /// Screen-reader announcement after a bulk export; {format} is the format name.
  ///
  /// In en, this message translates to:
  /// **'{count, plural, one {Exported {count} invoice as {format}} other {Exported {count} invoices as {format}}}'**
  String invoicesBulkExported(int count, String format);

  /// Exceptions app-bar button that enters multi-select mode.
  ///
  /// In en, this message translates to:
  /// **'Select exceptions'**
  String get exceptionsSelectMultiple;

  /// Snackbar after a bulk resolve.
  ///
  /// In en, this message translates to:
  /// **'{count, plural, one {Resolved {count} exception} other {Resolved {count} exceptions}}'**
  String exceptionsBulkResolved(int count);

  /// Snackbar after a bulk dismiss.
  ///
  /// In en, this message translates to:
  /// **'{count, plural, one {Dismissed {count} exception} other {Dismissed {count} exceptions}}'**
  String exceptionsBulkDismissed(int count);

  /// Invoice status label (lib/l10n/invoice_status_labels.dart is the one mapping).
  ///
  /// In en, this message translates to:
  /// **'New'**
  String get invoiceStatusNew;

  /// No description provided for @invoiceStatusPending.
  ///
  /// In en, this message translates to:
  /// **'Extracting'**
  String get invoiceStatusPending;

  /// No description provided for @invoiceStatusReadyForReview.
  ///
  /// In en, this message translates to:
  /// **'Ready for Review'**
  String get invoiceStatusReadyForReview;

  /// No description provided for @invoiceStatusApproved.
  ///
  /// In en, this message translates to:
  /// **'Approved'**
  String get invoiceStatusApproved;

  /// No description provided for @invoiceStatusRejected.
  ///
  /// In en, this message translates to:
  /// **'Rejected'**
  String get invoiceStatusRejected;

  /// No description provided for @invoiceStatusSendingToErp.
  ///
  /// In en, this message translates to:
  /// **'Sending to accounting system'**
  String get invoiceStatusSendingToErp;

  /// No description provided for @invoiceStatusSentToErp.
  ///
  /// In en, this message translates to:
  /// **'Sent to accounting system'**
  String get invoiceStatusSentToErp;

  /// No description provided for @invoiceStatusPostedInErp.
  ///
  /// In en, this message translates to:
  /// **'Posted in accounting system'**
  String get invoiceStatusPostedInErp;

  /// No description provided for @invoiceStatusPaymentScheduled.
  ///
  /// In en, this message translates to:
  /// **'Payment Scheduled'**
  String get invoiceStatusPaymentScheduled;

  /// No description provided for @invoiceStatusPaid.
  ///
  /// In en, this message translates to:
  /// **'Paid'**
  String get invoiceStatusPaid;

  /// No description provided for @invoiceStatusDone.
  ///
  /// In en, this message translates to:
  /// **'Done'**
  String get invoiceStatusDone;

  /// No description provided for @invoiceStatusFailed.
  ///
  /// In en, this message translates to:
  /// **'Failed'**
  String get invoiceStatusFailed;

  /// No description provided for @invoiceDetailApprove.
  ///
  /// In en, this message translates to:
  /// **'Approve'**
  String get invoiceDetailApprove;

  /// No description provided for @invoiceDetailUnknownVendor.
  ///
  /// In en, this message translates to:
  /// **'Unknown Vendor'**
  String get invoiceDetailUnknownVendor;

  /// No description provided for @invoiceDetailFieldInvoiceNumber.
  ///
  /// In en, this message translates to:
  /// **'Invoice #'**
  String get invoiceDetailFieldInvoiceNumber;

  /// No description provided for @invoiceDetailFieldPoNumber.
  ///
  /// In en, this message translates to:
  /// **'PO Number'**
  String get invoiceDetailFieldPoNumber;

  /// No description provided for @invoiceDetailFieldCurrency.
  ///
  /// In en, this message translates to:
  /// **'Currency'**
  String get invoiceDetailFieldCurrency;

  /// No description provided for @invoiceDetailFieldInvoiceDate.
  ///
  /// In en, this message translates to:
  /// **'Invoice Date'**
  String get invoiceDetailFieldInvoiceDate;

  /// No description provided for @invoiceDetailFieldDueDate.
  ///
  /// In en, this message translates to:
  /// **'Due Date'**
  String get invoiceDetailFieldDueDate;

  /// No description provided for @invoiceDetailFieldDescription.
  ///
  /// In en, this message translates to:
  /// **'Description'**
  String get invoiceDetailFieldDescription;

  /// No description provided for @invoiceDetailFieldGlAccount.
  ///
  /// In en, this message translates to:
  /// **'GL Account'**
  String get invoiceDetailFieldGlAccount;

  /// No description provided for @invoiceDetailFieldCreated.
  ///
  /// In en, this message translates to:
  /// **'Created'**
  String get invoiceDetailFieldCreated;

  /// No description provided for @invoiceDetailActivity.
  ///
  /// In en, this message translates to:
  /// **'Activity'**
  String get invoiceDetailActivity;

  /// No description provided for @invoiceDetailActivityError.
  ///
  /// In en, this message translates to:
  /// **'Could not load activity'**
  String get invoiceDetailActivityError;

  /// No description provided for @invoiceDetailFilePdfLabel.
  ///
  /// In en, this message translates to:
  /// **'Invoice PDF. Double tap to view full screen.'**
  String get invoiceDetailFilePdfLabel;

  /// No description provided for @invoiceDetailFileLabel.
  ///
  /// In en, this message translates to:
  /// **'Invoice file. Double tap to view full screen.'**
  String get invoiceDetailFileLabel;

  /// No description provided for @invoiceDetailTapToViewPdf.
  ///
  /// In en, this message translates to:
  /// **'Tap to view PDF'**
  String get invoiceDetailTapToViewPdf;

  /// No description provided for @invoiceDetailTapToViewFile.
  ///
  /// In en, this message translates to:
  /// **'Tap to view file'**
  String get invoiceDetailTapToViewFile;

  /// No description provided for @invoiceEditTitle.
  ///
  /// In en, this message translates to:
  /// **'Edit Invoice'**
  String get invoiceEditTitle;

  /// No description provided for @invoiceEditClose.
  ///
  /// In en, this message translates to:
  /// **'Close edit form'**
  String get invoiceEditClose;

  /// No description provided for @invoiceEditVendor.
  ///
  /// In en, this message translates to:
  /// **'Vendor'**
  String get invoiceEditVendor;

  /// No description provided for @invoiceEditInvoiceNumber.
  ///
  /// In en, this message translates to:
  /// **'Invoice #'**
  String get invoiceEditInvoiceNumber;

  /// No description provided for @invoiceEditAmount.
  ///
  /// In en, this message translates to:
  /// **'Amount'**
  String get invoiceEditAmount;

  /// No description provided for @invoiceEditPoNumber.
  ///
  /// In en, this message translates to:
  /// **'PO Number'**
  String get invoiceEditPoNumber;

  /// No description provided for @invoiceEditGlAccount.
  ///
  /// In en, this message translates to:
  /// **'GL Account'**
  String get invoiceEditGlAccount;

  /// No description provided for @invoiceEditDescription.
  ///
  /// In en, this message translates to:
  /// **'Description'**
  String get invoiceEditDescription;

  /// No description provided for @invoiceEditDueDate.
  ///
  /// In en, this message translates to:
  /// **'Due Date'**
  String get invoiceEditDueDate;

  /// No description provided for @invoiceEditNotSet.
  ///
  /// In en, this message translates to:
  /// **'Not set'**
  String get invoiceEditNotSet;

  /// No description provided for @invoiceEditInvalidAmount.
  ///
  /// In en, this message translates to:
  /// **'Enter a valid amount (e.g. 1234.56)'**
  String get invoiceEditInvalidAmount;

  /// No description provided for @invoiceEditClearDueDate.
  ///
  /// In en, this message translates to:
  /// **'Clear due date'**
  String get invoiceEditClearDueDate;

  /// Edit sheet notice on a financially locked invoice whose approval cannot be recalled from here (past the recall, or no recall verdict).
  ///
  /// In en, this message translates to:
  /// **'Approved — the payee, amount, invoice number and PO number are frozen.'**
  String get invoiceEditLockedNotice;

  /// Edit sheet notice on a financially locked invoice when the server says this user may recall its approval (review-actions recall_approval allowed).
  ///
  /// In en, this message translates to:
  /// **'Approved — the payee, amount, invoice number and PO number are frozen. To change them, recall the approval, correct the invoice, then have it approved again.'**
  String get invoiceEditLockedNoticeRecall;

  /// No description provided for @invoiceEditLockedHelper.
  ///
  /// In en, this message translates to:
  /// **'Frozen after approval'**
  String get invoiceEditLockedHelper;

  /// Edit sheet notice on an invoice with a payment row that is not approval-locked (backend decisions §863): the vendor and amount fields are read-only; GL account and description stay editable.
  ///
  /// In en, this message translates to:
  /// **'A payment is on record for this invoice, so the vendor and amount are frozen. GL account and description can still be changed.'**
  String get invoiceEditPaidNotice;

  /// Helper text under a field frozen because the invoice has a payment on record (backend decisions §863).
  ///
  /// In en, this message translates to:
  /// **'Frozen: a payment is on record'**
  String get invoiceEditPaidHelper;

  /// No description provided for @invoiceEditDueDateHint.
  ///
  /// In en, this message translates to:
  /// **'Due date, currently {value}. Double tap to change.'**
  String invoiceEditDueDateHint(String value);

  /// No description provided for @warningsSectionTitle.
  ///
  /// In en, this message translates to:
  /// **'Warnings & fraud flags'**
  String get warningsSectionTitle;

  /// No description provided for @warningsPoMatchTitle.
  ///
  /// In en, this message translates to:
  /// **'PO Match'**
  String get warningsPoMatchTitle;

  /// No description provided for @warningsSeverityError.
  ///
  /// In en, this message translates to:
  /// **'Error'**
  String get warningsSeverityError;

  /// No description provided for @warningsSeverityWarning.
  ///
  /// In en, this message translates to:
  /// **'Warning'**
  String get warningsSeverityWarning;

  /// No description provided for @warningsSeverityInfo.
  ///
  /// In en, this message translates to:
  /// **'Info'**
  String get warningsSeverityInfo;

  /// No description provided for @warningsPoLabel.
  ///
  /// In en, this message translates to:
  /// **'PO'**
  String get warningsPoLabel;

  /// No description provided for @warningsMatchLabel.
  ///
  /// In en, this message translates to:
  /// **'{type} match'**
  String warningsMatchLabel(String type);

  /// No description provided for @warningsVarianceLabel.
  ///
  /// In en, this message translates to:
  /// **'{value}% variance'**
  String warningsVarianceLabel(String value);

  /// No description provided for @erpStatusTitle.
  ///
  /// In en, this message translates to:
  /// **'Accounting system status'**
  String get erpStatusTitle;

  /// No description provided for @erpStatusReference.
  ///
  /// In en, this message translates to:
  /// **'Accounting system reference'**
  String get erpStatusReference;

  /// No description provided for @erpStatusDocumentId.
  ///
  /// In en, this message translates to:
  /// **'Document ID'**
  String get erpStatusDocumentId;

  /// No description provided for @erpStatusError.
  ///
  /// In en, this message translates to:
  /// **'Error'**
  String get erpStatusError;

  /// No description provided for @erpStatusLastUpdate.
  ///
  /// In en, this message translates to:
  /// **'Last update'**
  String get erpStatusLastUpdate;

  /// Accounting system panel last-update value: the audit action and who performed it.
  ///
  /// In en, this message translates to:
  /// **'{action} by {actor}'**
  String erpStatusActionBy(String action, String actor);

  /// No description provided for @erpStatusStatus.
  ///
  /// In en, this message translates to:
  /// **'Status'**
  String get erpStatusStatus;

  /// No description provided for @erpStatusOpensInErp.
  ///
  /// In en, this message translates to:
  /// **'opens the bill in the accounting system'**
  String get erpStatusOpensInErp;

  /// No description provided for @externalLinkOpenFailed.
  ///
  /// In en, this message translates to:
  /// **'Couldn\'t open the link'**
  String get externalLinkOpenFailed;

  /// No description provided for @fileViewerPdfTitle.
  ///
  /// In en, this message translates to:
  /// **'Invoice PDF'**
  String get fileViewerPdfTitle;

  /// No description provided for @fileViewerImageTitle.
  ///
  /// In en, this message translates to:
  /// **'Invoice Image'**
  String get fileViewerImageTitle;

  /// No description provided for @fileViewerPdfError.
  ///
  /// In en, this message translates to:
  /// **'Unable to load PDF'**
  String get fileViewerPdfError;

  /// No description provided for @fileViewerImageError.
  ///
  /// In en, this message translates to:
  /// **'Unable to load image'**
  String get fileViewerImageError;

  /// No description provided for @fileViewerRetry.
  ///
  /// In en, this message translates to:
  /// **'Retry'**
  String get fileViewerRetry;

  /// No description provided for @timelineNoActivity.
  ///
  /// In en, this message translates to:
  /// **'No activity yet'**
  String get timelineNoActivity;

  /// No description provided for @payTitle.
  ///
  /// In en, this message translates to:
  /// **'Pay'**
  String get payTitle;

  /// Pay tab, first of three tabs: the approved invoices waiting to be paid. About 88dp of label width at 360dp.
  ///
  /// In en, this message translates to:
  /// **'Queue'**
  String get payTabQueue;

  /// No description provided for @payTabRuns.
  ///
  /// In en, this message translates to:
  /// **'Runs'**
  String get payTabRuns;

  /// No description provided for @paySummaryTotalPaid.
  ///
  /// In en, this message translates to:
  /// **'Total Paid'**
  String get paySummaryTotalPaid;

  /// No description provided for @paySummaryPending.
  ///
  /// In en, this message translates to:
  /// **'Pending'**
  String get paySummaryPending;

  /// No description provided for @paySummaryInQueue.
  ///
  /// In en, this message translates to:
  /// **'Ready to Pay'**
  String get paySummaryInQueue;

  /// No description provided for @paySummaryCardRebates.
  ///
  /// In en, this message translates to:
  /// **'Card Rebates'**
  String get paySummaryCardRebates;

  /// No description provided for @paySummaryPaymentsSubtitle.
  ///
  /// In en, this message translates to:
  /// **'{count, plural, one {{count} payment} other {{count} payments}}'**
  String paySummaryPaymentsSubtitle(int count);

  /// No description provided for @payQueueEmpty.
  ///
  /// In en, this message translates to:
  /// **'No invoices awaiting payment'**
  String get payQueueEmpty;

  /// Pay screen, Queue tab: first-load failure carrying the server's own reason. A connection failure uses commonLoadErrorConnection instead.
  ///
  /// In en, this message translates to:
  /// **'Couldn\'t load the payment queue: {error}'**
  String payQueueLoadErrorPrefix(String error);

  /// Pay screen, Runs tab: first-load failure carrying the server's own reason. A connection failure uses commonLoadErrorConnection instead.
  ///
  /// In en, this message translates to:
  /// **'Couldn\'t load payment runs: {error}'**
  String payRunsLoadErrorPrefix(String error);

  /// No description provided for @payQueueDue.
  ///
  /// In en, this message translates to:
  /// **'Due {date}'**
  String payQueueDue(String date);

  /// No description provided for @payQueueNoDueDate.
  ///
  /// In en, this message translates to:
  /// **'No due date'**
  String get payQueueNoDueDate;

  /// No description provided for @payQueueDiscount.
  ///
  /// In en, this message translates to:
  /// **'discount {amount}'**
  String payQueueDiscount(String amount);

  /// No description provided for @payQueueOverdue.
  ///
  /// In en, this message translates to:
  /// **'overdue'**
  String get payQueueOverdue;

  /// No description provided for @payQueueSelected.
  ///
  /// In en, this message translates to:
  /// **'selected'**
  String get payQueueSelected;

  /// No description provided for @payQueueBlockedDuplicate.
  ///
  /// In en, this message translates to:
  /// **'Possible duplicate — unresolved'**
  String get payQueueBlockedDuplicate;

  /// No description provided for @payQueueBlockedFraudFlag.
  ///
  /// In en, this message translates to:
  /// **'Fraud flag — unresolved'**
  String get payQueueBlockedFraudFlag;

  /// No description provided for @payQueueBlockedLineTotalMismatch.
  ///
  /// In en, this message translates to:
  /// **'Line totals don’t match — unresolved'**
  String get payQueueBlockedLineTotalMismatch;

  /// No description provided for @payQueueBlockedPaymentReconciliation.
  ///
  /// In en, this message translates to:
  /// **'Earlier payment unreconciled — may still be in flight'**
  String get payQueueBlockedPaymentReconciliation;

  /// No description provided for @payQueueBlockedQualityHold.
  ///
  /// In en, this message translates to:
  /// **'Quality hold — goods failed or await inspection'**
  String get payQueueBlockedQualityHold;

  /// No description provided for @payQueueBlockedPoMismatch.
  ///
  /// In en, this message translates to:
  /// **'Doesn’t match its purchase order — unresolved'**
  String get payQueueBlockedPoMismatch;

  /// No description provided for @payQueueBlockedVendorNotActive.
  ///
  /// In en, this message translates to:
  /// **'Vendor not verified or not active — verify the vendor first'**
  String get payQueueBlockedVendorNotActive;

  /// No description provided for @payQueueBlockedCurrencyUnknown.
  ///
  /// In en, this message translates to:
  /// **'No currency recorded on this invoice — set its currency first'**
  String get payQueueBlockedCurrencyUnknown;

  /// No description provided for @payQueueBlockedAppliedCreditMismatch.
  ///
  /// In en, this message translates to:
  /// **'An applied credit memo no longer matches this invoice\'s vendor or currency — correct the invoice first'**
  String get payQueueBlockedAppliedCreditMismatch;

  /// No description provided for @payQueueBlockedFullyCredited.
  ///
  /// In en, this message translates to:
  /// **'Fully covered by credit memos — nothing to pay'**
  String get payQueueBlockedFullyCredited;

  /// No description provided for @payQueueBlockedLiveVirtualCard.
  ///
  /// In en, this message translates to:
  /// **'A live virtual card claims this invoice — pay it by card'**
  String get payQueueBlockedLiveVirtualCard;

  /// Payment queue block reason `card_left_by_closed_payment`: a live virtual card from an earlier payment that was voided, failed or cancelled is still open on the invoice. The phone cannot close a card, so it points to the web.
  ///
  /// In en, this message translates to:
  /// **'A live card from an earlier payment that was voided, failed or cancelled is still open on this invoice — close it on the web (or reconcile it, if spent) first'**
  String get payQueueBlockedCardLeftByClosedPayment;

  /// No description provided for @payQueueBlockedErpVoidInProgress.
  ///
  /// In en, this message translates to:
  /// **'Its bill is being voided in the accounting system right now — wait for the void to finish'**
  String get payQueueBlockedErpVoidInProgress;

  /// No description provided for @payQueueBlockedGeneric.
  ///
  /// In en, this message translates to:
  /// **'Unresolved exception blocks payment'**
  String get payQueueBlockedGeneric;

  /// No description provided for @payQueueBlockedAnnounce.
  ///
  /// In en, this message translates to:
  /// **'can’t be paid: {reason}'**
  String payQueueBlockedAnnounce(String reason);

  /// No description provided for @payQueuePinnedMethod.
  ///
  /// In en, this message translates to:
  /// **'Pay by {method}'**
  String payQueuePinnedMethod(String method);

  /// No description provided for @payMethodLabel.
  ///
  /// In en, this message translates to:
  /// **'Payment method for {invoiceNumber}'**
  String payMethodLabel(String invoiceNumber);

  /// No description provided for @payMethodAch.
  ///
  /// In en, this message translates to:
  /// **'ACH'**
  String get payMethodAch;

  /// No description provided for @payMethodWire.
  ///
  /// In en, this message translates to:
  /// **'Wire'**
  String get payMethodWire;

  /// No description provided for @payMethodCheck.
  ///
  /// In en, this message translates to:
  /// **'Check'**
  String get payMethodCheck;

  /// No description provided for @payMethodVirtualCard.
  ///
  /// In en, this message translates to:
  /// **'Virtual Card'**
  String get payMethodVirtualCard;

  /// No description provided for @paySelectedCount.
  ///
  /// In en, this message translates to:
  /// **'{count, plural, one {{count} invoice selected} other {{count} invoices selected}}'**
  String paySelectedCount(int count);

  /// No description provided for @payClear.
  ///
  /// In en, this message translates to:
  /// **'Clear'**
  String get payClear;

  /// No description provided for @payCreateRun.
  ///
  /// In en, this message translates to:
  /// **'Create Run'**
  String get payCreateRun;

  /// No description provided for @payCreateRunFailed.
  ///
  /// In en, this message translates to:
  /// **'Failed to create run: {error}'**
  String payCreateRunFailed(String error);

  /// No description provided for @payRunsEmpty.
  ///
  /// In en, this message translates to:
  /// **'No payment runs'**
  String get payRunsEmpty;

  /// No description provided for @payRunSubtitle.
  ///
  /// In en, this message translates to:
  /// **'{count, plural, one {{count} payment} other {{count} payments}} • {date}'**
  String payRunSubtitle(int count, String date);

  /// No description provided for @payRunCfoRequiredSuffix.
  ///
  /// In en, this message translates to:
  /// **' • CFO approval required'**
  String get payRunCfoRequiredSuffix;

  /// No description provided for @payRunAnnounce.
  ///
  /// In en, this message translates to:
  /// **'Run {amount}, {status}, {subtitle}'**
  String payRunAnnounce(String amount, String status, String subtitle);

  /// No description provided for @payRunActions.
  ///
  /// In en, this message translates to:
  /// **'Run actions'**
  String get payRunActions;

  /// No description provided for @payRunActionExecute.
  ///
  /// In en, this message translates to:
  /// **'Execute'**
  String get payRunActionExecute;

  /// No description provided for @payRunActionCancel.
  ///
  /// In en, this message translates to:
  /// **'Cancel'**
  String get payRunActionCancel;

  /// No description provided for @payRunActionApprove.
  ///
  /// In en, this message translates to:
  /// **'Approve as CFO'**
  String get payRunActionApprove;

  /// No description provided for @payRunApproveTitle.
  ///
  /// In en, this message translates to:
  /// **'Approve payment run?'**
  String get payRunApproveTitle;

  /// No description provided for @payRunApproveBody.
  ///
  /// In en, this message translates to:
  /// **'Sign off the run created {date} — {count, plural, one {{count} payment} other {{count} payments}} totalling {amount}. This authorizes execution; it moves no money.'**
  String payRunApproveBody(String date, int count, String amount);

  /// No description provided for @payRunApproveConfirm.
  ///
  /// In en, this message translates to:
  /// **'Approve'**
  String get payRunApproveConfirm;

  /// No description provided for @payRunApproveFailed.
  ///
  /// In en, this message translates to:
  /// **'Failed to approve: {error}'**
  String payRunApproveFailed(String error);

  /// No description provided for @payRunCfoBlocked.
  ///
  /// In en, this message translates to:
  /// **'This run needs CFO approval before it can be executed.'**
  String get payRunCfoBlocked;

  /// No description provided for @payRunExecuteTitle.
  ///
  /// In en, this message translates to:
  /// **'Execute payment run?'**
  String get payRunExecuteTitle;

  /// No description provided for @payRunExecuteBody.
  ///
  /// In en, this message translates to:
  /// **'This sends {amount} via the configured payment processor.'**
  String payRunExecuteBody(String amount);

  /// No description provided for @payRunExecuteFailed.
  ///
  /// In en, this message translates to:
  /// **'Failed to execute: {error}'**
  String payRunExecuteFailed(String error);

  /// No description provided for @payRunCancelFailed.
  ///
  /// In en, this message translates to:
  /// **'Failed to cancel: {error}'**
  String payRunCancelFailed(String error);

  /// No description provided for @payRunStatusDraft.
  ///
  /// In en, this message translates to:
  /// **'Draft'**
  String get payRunStatusDraft;

  /// No description provided for @payRunStatusCompleted.
  ///
  /// In en, this message translates to:
  /// **'Completed'**
  String get payRunStatusCompleted;

  /// No description provided for @payRunStatusSubmitted.
  ///
  /// In en, this message translates to:
  /// **'Submitted'**
  String get payRunStatusSubmitted;

  /// No description provided for @payRunStatusPartial.
  ///
  /// In en, this message translates to:
  /// **'Partial'**
  String get payRunStatusPartial;

  /// No description provided for @payRunStatusFailed.
  ///
  /// In en, this message translates to:
  /// **'Failed'**
  String get payRunStatusFailed;

  /// No description provided for @payRunStatusCancelled.
  ///
  /// In en, this message translates to:
  /// **'Cancelled'**
  String get payRunStatusCancelled;

  /// No description provided for @payConfirmCancel.
  ///
  /// In en, this message translates to:
  /// **'Cancel'**
  String get payConfirmCancel;

  /// No description provided for @payConfirmExecute.
  ///
  /// In en, this message translates to:
  /// **'Execute'**
  String get payConfirmExecute;

  /// No description provided for @loginAppName.
  ///
  /// In en, this message translates to:
  /// **'FeohLedger'**
  String get loginAppName;

  /// No description provided for @loginTagline.
  ///
  /// In en, this message translates to:
  /// **'Accounts Payable, Made Simple'**
  String get loginTagline;

  /// No description provided for @loginWorkspace.
  ///
  /// In en, this message translates to:
  /// **'Workspace'**
  String get loginWorkspace;

  /// No description provided for @loginWorkspaceHint.
  ///
  /// In en, this message translates to:
  /// **'yourcompany'**
  String get loginWorkspaceHint;

  /// Helper under the sign-in workspace field. {address} is the hint joined to the deployment's web domain, e.g. yourcompany.feohledger.com.
  ///
  /// In en, this message translates to:
  /// **'The first part of your web address: {address}'**
  String loginWorkspaceHelper(String address);

  /// No description provided for @loginWorkspaceHelperNoAddress.
  ///
  /// In en, this message translates to:
  /// **'The first part of your workspace’s web address'**
  String get loginWorkspaceHelperNoAddress;

  /// No description provided for @loginEmail.
  ///
  /// In en, this message translates to:
  /// **'Email'**
  String get loginEmail;

  /// No description provided for @loginPassword.
  ///
  /// In en, this message translates to:
  /// **'Password'**
  String get loginPassword;

  /// No description provided for @loginShowPassword.
  ///
  /// In en, this message translates to:
  /// **'Show password'**
  String get loginShowPassword;

  /// No description provided for @loginHidePassword.
  ///
  /// In en, this message translates to:
  /// **'Hide password'**
  String get loginHidePassword;

  /// No description provided for @loginRequired.
  ///
  /// In en, this message translates to:
  /// **'Required'**
  String get loginRequired;

  /// No description provided for @loginSignIn.
  ///
  /// In en, this message translates to:
  /// **'Sign In'**
  String get loginSignIn;

  /// No description provided for @mfaTitle.
  ///
  /// In en, this message translates to:
  /// **'Two-factor authentication'**
  String get mfaTitle;

  /// No description provided for @mfaHeading.
  ///
  /// In en, this message translates to:
  /// **'Verify it\'s you'**
  String get mfaHeading;

  /// No description provided for @mfaPromptEmail.
  ///
  /// In en, this message translates to:
  /// **'Enter the 6-digit code we emailed you.'**
  String get mfaPromptEmail;

  /// No description provided for @mfaPromptTotp.
  ///
  /// In en, this message translates to:
  /// **'Enter the 6-digit code from your authenticator app.'**
  String get mfaPromptTotp;

  /// No description provided for @mfaEnforcedNotice.
  ///
  /// In en, this message translates to:
  /// **'A workspace you belong to requires two-factor authentication. Verify with an email code now, then finish setting up an authenticator app in the web app.'**
  String get mfaEnforcedNotice;

  /// No description provided for @mfaCode.
  ///
  /// In en, this message translates to:
  /// **'Code'**
  String get mfaCode;

  /// No description provided for @mfaCodeRequired.
  ///
  /// In en, this message translates to:
  /// **'Required'**
  String get mfaCodeRequired;

  /// No description provided for @mfaCodeTooShort.
  ///
  /// In en, this message translates to:
  /// **'Enter at least 6 digits'**
  String get mfaCodeTooShort;

  /// No description provided for @mfaVerify.
  ///
  /// In en, this message translates to:
  /// **'Verify'**
  String get mfaVerify;

  /// No description provided for @mfaSending.
  ///
  /// In en, this message translates to:
  /// **'Sending…'**
  String get mfaSending;

  /// No description provided for @mfaResendEmailCode.
  ///
  /// In en, this message translates to:
  /// **'Resend email code'**
  String get mfaResendEmailCode;

  /// No description provided for @mfaSendEmailCode.
  ///
  /// In en, this message translates to:
  /// **'Send email code'**
  String get mfaSendEmailCode;

  /// No description provided for @mfaUseEmailInstead.
  ///
  /// In en, this message translates to:
  /// **'Use an email code instead'**
  String get mfaUseEmailInstead;

  /// No description provided for @mfaUseAuthenticatorInstead.
  ///
  /// In en, this message translates to:
  /// **'Use authenticator app instead'**
  String get mfaUseAuthenticatorInstead;

  /// No description provided for @mfaEmailedAnnounce.
  ///
  /// In en, this message translates to:
  /// **'A sign-in code was emailed to you.'**
  String get mfaEmailedAnnounce;

  /// No description provided for @adminUsersTitle.
  ///
  /// In en, this message translates to:
  /// **'User Management'**
  String get adminUsersTitle;

  /// No description provided for @adminUsersSearchHint.
  ///
  /// In en, this message translates to:
  /// **'Search by name or email'**
  String get adminUsersSearchHint;

  /// No description provided for @adminUsersEmpty.
  ///
  /// In en, this message translates to:
  /// **'No users found'**
  String get adminUsersEmpty;

  /// No description provided for @adminUsersLoadError.
  ///
  /// In en, this message translates to:
  /// **'Could not load users'**
  String get adminUsersLoadError;

  /// No description provided for @adminUsersEditRoles.
  ///
  /// In en, this message translates to:
  /// **'Edit roles'**
  String get adminUsersEditRoles;

  /// No description provided for @adminUsersNoRoles.
  ///
  /// In en, this message translates to:
  /// **'No roles'**
  String get adminUsersNoRoles;

  /// No description provided for @adminUsersDeactivate.
  ///
  /// In en, this message translates to:
  /// **'Deactivate user'**
  String get adminUsersDeactivate;

  /// No description provided for @adminUsersActivate.
  ///
  /// In en, this message translates to:
  /// **'Activate user'**
  String get adminUsersActivate;

  /// No description provided for @adminUsersCannotDeactivateSelf.
  ///
  /// In en, this message translates to:
  /// **'You can\'t deactivate your own account'**
  String get adminUsersCannotDeactivateSelf;

  /// No description provided for @adminUsersDeactivateHint.
  ///
  /// In en, this message translates to:
  /// **'Signs them out and blocks sign-in'**
  String get adminUsersDeactivateHint;

  /// No description provided for @adminUsersActivateHint.
  ///
  /// In en, this message translates to:
  /// **'Restores sign-in access'**
  String get adminUsersActivateHint;

  /// No description provided for @adminUsersRoleActive.
  ///
  /// In en, this message translates to:
  /// **'active'**
  String get adminUsersRoleActive;

  /// No description provided for @adminUsersRoleInactive.
  ///
  /// In en, this message translates to:
  /// **'inactive'**
  String get adminUsersRoleInactive;

  /// No description provided for @adminUsersInactiveBadge.
  ///
  /// In en, this message translates to:
  /// **'Inactive'**
  String get adminUsersInactiveBadge;

  /// No description provided for @adminUsersRolesUpdated.
  ///
  /// In en, this message translates to:
  /// **'Updated roles for {name}'**
  String adminUsersRolesUpdated(String name);

  /// No description provided for @adminUsersRolesUpdateFailed.
  ///
  /// In en, this message translates to:
  /// **'Failed to update roles: {error}'**
  String adminUsersRolesUpdateFailed(String error);

  /// No description provided for @adminUsersActivated.
  ///
  /// In en, this message translates to:
  /// **'Activated {name}'**
  String adminUsersActivated(String name);

  /// No description provided for @adminUsersDeactivated.
  ///
  /// In en, this message translates to:
  /// **'Deactivated {name}'**
  String adminUsersDeactivated(String name);

  /// No description provided for @adminUsersUpdateFailed.
  ///
  /// In en, this message translates to:
  /// **'Failed to update {name}: {error}'**
  String adminUsersUpdateFailed(String name, String error);

  /// No description provided for @adminUsersCreateUser.
  ///
  /// In en, this message translates to:
  /// **'Create user'**
  String get adminUsersCreateUser;

  /// No description provided for @adminUsersCreateTitle.
  ///
  /// In en, this message translates to:
  /// **'New user'**
  String get adminUsersCreateTitle;

  /// No description provided for @adminUsersFieldFullName.
  ///
  /// In en, this message translates to:
  /// **'Full name'**
  String get adminUsersFieldFullName;

  /// No description provided for @adminUsersFieldEmail.
  ///
  /// In en, this message translates to:
  /// **'Email'**
  String get adminUsersFieldEmail;

  /// No description provided for @adminUsersFieldRoles.
  ///
  /// In en, this message translates to:
  /// **'Roles'**
  String get adminUsersFieldRoles;

  /// No description provided for @adminUsersValidationNameRequired.
  ///
  /// In en, this message translates to:
  /// **'Full name is required'**
  String get adminUsersValidationNameRequired;

  /// No description provided for @adminUsersValidationEmailRequired.
  ///
  /// In en, this message translates to:
  /// **'Email is required'**
  String get adminUsersValidationEmailRequired;

  /// No description provided for @adminUsersValidationEmailInvalid.
  ///
  /// In en, this message translates to:
  /// **'Enter a valid email address'**
  String get adminUsersValidationEmailInvalid;

  /// No description provided for @adminUsersCreateSubmit.
  ///
  /// In en, this message translates to:
  /// **'Create'**
  String get adminUsersCreateSubmit;

  /// No description provided for @adminUsersCreating.
  ///
  /// In en, this message translates to:
  /// **'Creating…'**
  String get adminUsersCreating;

  /// No description provided for @adminUsersInvited.
  ///
  /// In en, this message translates to:
  /// **'Invited {name}. We emailed {email} a link to set their password.'**
  String adminUsersInvited(String name, String email);

  /// No description provided for @adminUsersCreateFailed.
  ///
  /// In en, this message translates to:
  /// **'Failed to create user: {error}'**
  String adminUsersCreateFailed(String error);

  /// No description provided for @adminUsersDelete.
  ///
  /// In en, this message translates to:
  /// **'Delete user'**
  String get adminUsersDelete;

  /// No description provided for @adminUsersDeleteHint.
  ///
  /// In en, this message translates to:
  /// **'Permanently removes this account'**
  String get adminUsersDeleteHint;

  /// No description provided for @adminUsersCannotDeleteSelf.
  ///
  /// In en, this message translates to:
  /// **'You can\'t delete your own account'**
  String get adminUsersCannotDeleteSelf;

  /// No description provided for @adminUsersDeleteConfirmTitle.
  ///
  /// In en, this message translates to:
  /// **'Delete {name}?'**
  String adminUsersDeleteConfirmTitle(String name);

  /// No description provided for @adminUsersDeleteConfirmBody.
  ///
  /// In en, this message translates to:
  /// **'This permanently removes {name} ({email}). This can\'t be undone.'**
  String adminUsersDeleteConfirmBody(String name, String email);

  /// No description provided for @adminUsersDeleted.
  ///
  /// In en, this message translates to:
  /// **'Deleted {name}'**
  String adminUsersDeleted(String name);

  /// No description provided for @adminUsersDeleteFailed.
  ///
  /// In en, this message translates to:
  /// **'Failed to delete {name}: {error}'**
  String adminUsersDeleteFailed(String name, String error);

  /// No description provided for @orgSettingsTitle.
  ///
  /// In en, this message translates to:
  /// **'Organization Settings'**
  String get orgSettingsTitle;

  /// No description provided for @orgSettingsNoSettings.
  ///
  /// In en, this message translates to:
  /// **'No settings'**
  String get orgSettingsNoSettings;

  /// No description provided for @orgSettingsLoadError.
  ///
  /// In en, this message translates to:
  /// **'Could not load settings'**
  String get orgSettingsLoadError;

  /// No description provided for @orgSettingsSectionCompany.
  ///
  /// In en, this message translates to:
  /// **'Company'**
  String get orgSettingsSectionCompany;

  /// No description provided for @orgSettingsSectionInvoiceDefaults.
  ///
  /// In en, this message translates to:
  /// **'Invoice defaults'**
  String get orgSettingsSectionInvoiceDefaults;

  /// No description provided for @orgSettingsName.
  ///
  /// In en, this message translates to:
  /// **'Organization name'**
  String get orgSettingsName;

  /// No description provided for @orgSettingsAddress.
  ///
  /// In en, this message translates to:
  /// **'Address'**
  String get orgSettingsAddress;

  /// No description provided for @orgSettingsPhone.
  ///
  /// In en, this message translates to:
  /// **'Phone'**
  String get orgSettingsPhone;

  /// No description provided for @orgSettingsWebsite.
  ///
  /// In en, this message translates to:
  /// **'Website'**
  String get orgSettingsWebsite;

  /// No description provided for @orgSettingsTaxId.
  ///
  /// In en, this message translates to:
  /// **'Tax ID'**
  String get orgSettingsTaxId;

  /// No description provided for @orgSettingsCity.
  ///
  /// In en, this message translates to:
  /// **'City'**
  String get orgSettingsCity;

  /// No description provided for @orgSettingsPostalCode.
  ///
  /// In en, this message translates to:
  /// **'Postal code'**
  String get orgSettingsPostalCode;

  /// No description provided for @orgSettingsCountryCode.
  ///
  /// In en, this message translates to:
  /// **'Country code'**
  String get orgSettingsCountryCode;

  /// No description provided for @orgSettingsCountryCodeHelp.
  ///
  /// In en, this message translates to:
  /// **'Two letters, e.g. US or GB. Shown as the buyer on exported e-invoices.'**
  String get orgSettingsCountryCodeHelp;

  /// No description provided for @orgSettingsCountryCodeInvalid.
  ///
  /// In en, this message translates to:
  /// **'Enter a two-letter country code, e.g. US or GB'**
  String get orgSettingsCountryCodeInvalid;

  /// No description provided for @orgSettingsContactEmail.
  ///
  /// In en, this message translates to:
  /// **'Contact email'**
  String get orgSettingsContactEmail;

  /// No description provided for @orgSettingsEmailInvalid.
  ///
  /// In en, this message translates to:
  /// **'Enter a valid email address'**
  String get orgSettingsEmailInvalid;

  /// No description provided for @orgSettingsCurrency.
  ///
  /// In en, this message translates to:
  /// **'Default currency'**
  String get orgSettingsCurrency;

  /// No description provided for @orgSettingsPaymentTerms.
  ///
  /// In en, this message translates to:
  /// **'Payment terms'**
  String get orgSettingsPaymentTerms;

  /// No description provided for @orgSettingsNumberPrefix.
  ///
  /// In en, this message translates to:
  /// **'Invoice number prefix'**
  String get orgSettingsNumberPrefix;

  /// No description provided for @orgSettingsGlAccount.
  ///
  /// In en, this message translates to:
  /// **'Default GL account'**
  String get orgSettingsGlAccount;

  /// No description provided for @orgSettingsCostCenter.
  ///
  /// In en, this message translates to:
  /// **'Default cost center'**
  String get orgSettingsCostCenter;

  /// No description provided for @orgSettingsSave.
  ///
  /// In en, this message translates to:
  /// **'Save changes'**
  String get orgSettingsSave;

  /// No description provided for @orgSettingsSaving.
  ///
  /// In en, this message translates to:
  /// **'Saving…'**
  String get orgSettingsSaving;

  /// No description provided for @orgSettingsFieldRequired.
  ///
  /// In en, this message translates to:
  /// **'{label} is required'**
  String orgSettingsFieldRequired(String label);

  /// No description provided for @orgSettingsSaved.
  ///
  /// In en, this message translates to:
  /// **'Organization settings saved'**
  String get orgSettingsSaved;

  /// No description provided for @orgSettingsSaveFailed.
  ///
  /// In en, this message translates to:
  /// **'Failed to save: {error}'**
  String orgSettingsSaveFailed(String error);

  /// No description provided for @workflowsTitle.
  ///
  /// In en, this message translates to:
  /// **'Workflows'**
  String get workflowsTitle;

  /// No description provided for @workflowsEmpty.
  ///
  /// In en, this message translates to:
  /// **'No workflows found'**
  String get workflowsEmpty;

  /// No description provided for @workflowsLoadError.
  ///
  /// In en, this message translates to:
  /// **'Could not load workflows'**
  String get workflowsLoadError;

  /// No description provided for @workflowsStatusActive.
  ///
  /// In en, this message translates to:
  /// **'Active'**
  String get workflowsStatusActive;

  /// No description provided for @workflowsStatusInactive.
  ///
  /// In en, this message translates to:
  /// **'Inactive'**
  String get workflowsStatusInactive;

  /// No description provided for @workflowsDefault.
  ///
  /// In en, this message translates to:
  /// **'Default'**
  String get workflowsDefault;

  /// No description provided for @workflowsStepCount.
  ///
  /// In en, this message translates to:
  /// **'{count, plural, one {{count} step} other {{count} steps}}'**
  String workflowsStepCount(int count);

  /// No description provided for @workflowDetailFallbackTitle.
  ///
  /// In en, this message translates to:
  /// **'Workflow'**
  String get workflowDetailFallbackTitle;

  /// No description provided for @workflowDetailErrorPrefix.
  ///
  /// In en, this message translates to:
  /// **'Could not load the workflow: {error}'**
  String workflowDetailErrorPrefix(String error);

  /// No description provided for @workflowDetailNoSteps.
  ///
  /// In en, this message translates to:
  /// **'This workflow has no steps.'**
  String get workflowDetailNoSteps;

  /// No description provided for @workflowDetailDefaultWorkflow.
  ///
  /// In en, this message translates to:
  /// **'Default workflow'**
  String get workflowDetailDefaultWorkflow;

  /// No description provided for @workflowDetailStepNumber.
  ///
  /// In en, this message translates to:
  /// **'Step {number}'**
  String workflowDetailStepNumber(int number);

  /// No description provided for @workflowDetailStepEnabled.
  ///
  /// In en, this message translates to:
  /// **'Enabled'**
  String get workflowDetailStepEnabled;

  /// No description provided for @workflowDetailStepDisabled.
  ///
  /// In en, this message translates to:
  /// **'Disabled'**
  String get workflowDetailStepDisabled;

  /// No description provided for @workflowDetailApproverCount.
  ///
  /// In en, this message translates to:
  /// **'{count, plural, one {{count} approver} other {{count} approvers}}'**
  String workflowDetailApproverCount(int count);

  /// Marks a stored step of a kind nothing runs (a condition, webhook, email or delay). The web's words: workflows.builder.notRun.badge.
  ///
  /// In en, this message translates to:
  /// **'Not run on invoices'**
  String get workflowDetailStepNotRun;

  /// No description provided for @cashFlowTitle.
  ///
  /// In en, this message translates to:
  /// **'Cash Flow Forecast'**
  String get cashFlowTitle;

  /// No description provided for @cashFlowErrorPrefix.
  ///
  /// In en, this message translates to:
  /// **'Error: {error}'**
  String cashFlowErrorPrefix(String error);

  /// No description provided for @cashFlowHorizonDays.
  ///
  /// In en, this message translates to:
  /// **'{days} days'**
  String cashFlowHorizonDays(int days);

  /// No description provided for @cashFlowLowBalanceAlert.
  ///
  /// In en, this message translates to:
  /// **'Low balance alert'**
  String get cashFlowLowBalanceAlert;

  /// No description provided for @cashFlowBreachSingle.
  ///
  /// In en, this message translates to:
  /// **'Projected to fall below the {threshold} balance in {period} (shortfall {shortfall}).'**
  String cashFlowBreachSingle(
    String threshold,
    String period,
    String shortfall,
  );

  /// No description provided for @cashFlowBreachMultiple.
  ///
  /// In en, this message translates to:
  /// **'{count} periods are projected to fall below the minimum balance. Worst: {period}, shortfall {shortfall}.'**
  String cashFlowBreachMultiple(int count, String period, String shortfall);

  /// No description provided for @cashFlowMinimum.
  ///
  /// In en, this message translates to:
  /// **'minimum'**
  String get cashFlowMinimum;

  /// No description provided for @cashFlowOpeningBalance.
  ///
  /// In en, this message translates to:
  /// **'Opening Balance'**
  String get cashFlowOpeningBalance;

  /// No description provided for @cashFlowProjectedEnd.
  ///
  /// In en, this message translates to:
  /// **'Projected End'**
  String get cashFlowProjectedEnd;

  /// No description provided for @cashFlowProjectedEndSubtitle.
  ///
  /// In en, this message translates to:
  /// **'in {days} days'**
  String cashFlowProjectedEndSubtitle(int days);

  /// No description provided for @cashFlowCommittedOut.
  ///
  /// In en, this message translates to:
  /// **'Committed Out'**
  String get cashFlowCommittedOut;

  /// No description provided for @cashFlowCommittedSubtitle.
  ///
  /// In en, this message translates to:
  /// **'firm commitments'**
  String get cashFlowCommittedSubtitle;

  /// No description provided for @cashFlowPendingOut.
  ///
  /// In en, this message translates to:
  /// **'Pending Out'**
  String get cashFlowPendingOut;

  /// No description provided for @cashFlowPendingSubtitle.
  ///
  /// In en, this message translates to:
  /// **'in-flight pipeline'**
  String get cashFlowPendingSubtitle;

  /// No description provided for @cashFlowOpeningSourceProvider.
  ///
  /// In en, this message translates to:
  /// **'synced from bank'**
  String get cashFlowOpeningSourceProvider;

  /// No description provided for @cashFlowOpeningSourceSettings.
  ///
  /// In en, this message translates to:
  /// **'saved balance'**
  String get cashFlowOpeningSourceSettings;

  /// No description provided for @cashFlowOpeningSourceQuery.
  ///
  /// In en, this message translates to:
  /// **'manual'**
  String get cashFlowOpeningSourceQuery;

  /// No description provided for @cashFlowOpeningSourceUnset.
  ///
  /// In en, this message translates to:
  /// **'set a balance'**
  String get cashFlowOpeningSourceUnset;

  /// No description provided for @cashFlowProjectedOutflows.
  ///
  /// In en, this message translates to:
  /// **'Projected Outflows'**
  String get cashFlowProjectedOutflows;

  /// No description provided for @cashFlowNoOutflows.
  ///
  /// In en, this message translates to:
  /// **'No projected outflows in this horizon.'**
  String get cashFlowNoOutflows;

  /// No description provided for @cashFlowInvoiceCount.
  ///
  /// In en, this message translates to:
  /// **'{count, plural, one {{count} invoice} other {{count} invoices}}'**
  String cashFlowInvoiceCount(int count);

  /// No description provided for @cashFlowCommittedAmount.
  ///
  /// In en, this message translates to:
  /// **'committed {amount}'**
  String cashFlowCommittedAmount(String amount);

  /// No description provided for @cashFlowPendingAmount.
  ///
  /// In en, this message translates to:
  /// **'pending {amount}'**
  String cashFlowPendingAmount(String amount);

  /// No description provided for @cashFlowOverdueAmount.
  ///
  /// In en, this message translates to:
  /// **'overdue {amount}'**
  String cashFlowOverdueAmount(String amount);

  /// Appended to a forecast row's screen-reader label when part of the period is already past due.
  ///
  /// In en, this message translates to:
  /// **', {amount} already past due'**
  String cashFlowOverdueSuffix(String amount);

  /// No description provided for @cashFlowForecastOverdue.
  ///
  /// In en, this message translates to:
  /// **'{amount} across {count, plural, one {{count} invoice} other {{count} invoices}} is already past due. Owed now, so counted in the first period.'**
  String cashFlowForecastOverdue(int count, String amount);

  /// No description provided for @cashFlowPosition.
  ///
  /// In en, this message translates to:
  /// **'Cash Position'**
  String get cashFlowPosition;

  /// No description provided for @cashFlowNoPosition.
  ///
  /// In en, this message translates to:
  /// **'No cash-position projection for this horizon.'**
  String get cashFlowNoPosition;

  /// No description provided for @cashFlowOutAmount.
  ///
  /// In en, this message translates to:
  /// **'out {amount}'**
  String cashFlowOutAmount(String amount);

  /// No description provided for @cashFlowForecastRowLabel.
  ///
  /// In en, this message translates to:
  /// **'{period}: scheduled {scheduled}, committed {committed}, pending {pending}, {count} invoices'**
  String cashFlowForecastRowLabel(
    String period,
    String scheduled,
    String committed,
    String pending,
    int count,
  );

  /// No description provided for @cashFlowPositionRowLabel.
  ///
  /// In en, this message translates to:
  /// **'{period}: opening {opening}, outflow {outflow}, closing {closing}'**
  String cashFlowPositionRowLabel(
    String period,
    String opening,
    String outflow,
    String closing,
  );

  /// No description provided for @cashFlowBelowThresholdSuffix.
  ///
  /// In en, this message translates to:
  /// **', below threshold'**
  String get cashFlowBelowThresholdSuffix;

  /// No description provided for @cashFlowLowBalanceAlertLabel.
  ///
  /// In en, this message translates to:
  /// **'Low balance alert. {message}'**
  String cashFlowLowBalanceAlertLabel(String message);

  /// No description provided for @cashFlowForecastUnconverted.
  ///
  /// In en, this message translates to:
  /// **'Partial: {count, plural, one {{count} invoice} other {{count} invoices}} with no exchange rate into {currency}, counted at face value — these outflows, and the committed and pending totals above, mix currencies by that much.'**
  String cashFlowForecastUnconverted(int count, String currency);

  /// No description provided for @cashFlowPositionUnconverted.
  ///
  /// In en, this message translates to:
  /// **'Unconverted: {count, plural, one {{count} invoice} other {{count} invoices}} with no exchange rate into {currency}, counted at face value — so the running balance below, and the projected end balance above, mix currencies. Book the missing rate before acting on these figures.'**
  String cashFlowPositionUnconverted(int count, String currency);

  /// No description provided for @contractsTitle.
  ///
  /// In en, this message translates to:
  /// **'Contracts'**
  String get contractsTitle;

  /// No description provided for @contractsSearchHint.
  ///
  /// In en, this message translates to:
  /// **'Search contracts...'**
  String get contractsSearchHint;

  /// No description provided for @contractsEmpty.
  ///
  /// In en, this message translates to:
  /// **'No contracts found'**
  String get contractsEmpty;

  /// No description provided for @contractsFilterDraft.
  ///
  /// In en, this message translates to:
  /// **'Draft'**
  String get contractsFilterDraft;

  /// No description provided for @contractsFilterActive.
  ///
  /// In en, this message translates to:
  /// **'Active'**
  String get contractsFilterActive;

  /// No description provided for @contractsFilterExpired.
  ///
  /// In en, this message translates to:
  /// **'Expired'**
  String get contractsFilterExpired;

  /// No description provided for @contractsFilterTerminated.
  ///
  /// In en, this message translates to:
  /// **'Terminated'**
  String get contractsFilterTerminated;

  /// No description provided for @contractsFilterCancelled.
  ///
  /// In en, this message translates to:
  /// **'Cancelled'**
  String get contractsFilterCancelled;

  /// No description provided for @contractDetailTitle.
  ///
  /// In en, this message translates to:
  /// **'Contract Detail'**
  String get contractDetailTitle;

  /// No description provided for @contractDetailErrorPrefix.
  ///
  /// In en, this message translates to:
  /// **'Error: {error}'**
  String contractDetailErrorPrefix(String error);

  /// No description provided for @contractDetailUntitled.
  ///
  /// In en, this message translates to:
  /// **'Untitled Contract'**
  String get contractDetailUntitled;

  /// No description provided for @contractDetailFieldContractNumber.
  ///
  /// In en, this message translates to:
  /// **'Contract #'**
  String get contractDetailFieldContractNumber;

  /// No description provided for @contractDetailFieldVendor.
  ///
  /// In en, this message translates to:
  /// **'Vendor'**
  String get contractDetailFieldVendor;

  /// No description provided for @contractDetailFieldType.
  ///
  /// In en, this message translates to:
  /// **'Type'**
  String get contractDetailFieldType;

  /// No description provided for @contractDetailFieldCurrency.
  ///
  /// In en, this message translates to:
  /// **'Currency'**
  String get contractDetailFieldCurrency;

  /// No description provided for @contractDetailFieldSpendLimit.
  ///
  /// In en, this message translates to:
  /// **'Spend Limit'**
  String get contractDetailFieldSpendLimit;

  /// No description provided for @contractDetailNotToExceed.
  ///
  /// In en, this message translates to:
  /// **' (not to exceed)'**
  String get contractDetailNotToExceed;

  /// No description provided for @contractDetailFieldStartDate.
  ///
  /// In en, this message translates to:
  /// **'Start Date'**
  String get contractDetailFieldStartDate;

  /// No description provided for @contractDetailFieldEndDate.
  ///
  /// In en, this message translates to:
  /// **'End Date'**
  String get contractDetailFieldEndDate;

  /// No description provided for @contractDetailFieldSigned.
  ///
  /// In en, this message translates to:
  /// **'Signed'**
  String get contractDetailFieldSigned;

  /// No description provided for @contractDetailFieldAutoRenew.
  ///
  /// In en, this message translates to:
  /// **'Auto-Renew'**
  String get contractDetailFieldAutoRenew;

  /// No description provided for @contractDetailYes.
  ///
  /// In en, this message translates to:
  /// **'Yes'**
  String get contractDetailYes;

  /// No description provided for @contractDetailNo.
  ///
  /// In en, this message translates to:
  /// **'No'**
  String get contractDetailNo;

  /// No description provided for @contractDetailFieldRenewalTerm.
  ///
  /// In en, this message translates to:
  /// **'Renewal Term'**
  String get contractDetailFieldRenewalTerm;

  /// No description provided for @contractDetailRenewalTermMonths.
  ///
  /// In en, this message translates to:
  /// **'{months} months'**
  String contractDetailRenewalTermMonths(int months);

  /// No description provided for @contractDetailFieldRenewalNotice.
  ///
  /// In en, this message translates to:
  /// **'Renewal Notice'**
  String get contractDetailFieldRenewalNotice;

  /// No description provided for @contractDetailRenewalNoticeDays.
  ///
  /// In en, this message translates to:
  /// **'{days} days'**
  String contractDetailRenewalNoticeDays(int days);

  /// No description provided for @contractDetailFieldPaymentTerms.
  ///
  /// In en, this message translates to:
  /// **'Payment Terms'**
  String get contractDetailFieldPaymentTerms;

  /// No description provided for @contractDetailFieldDescription.
  ///
  /// In en, this message translates to:
  /// **'Description'**
  String get contractDetailFieldDescription;

  /// No description provided for @contractDetailFieldCreated.
  ///
  /// In en, this message translates to:
  /// **'Created'**
  String get contractDetailFieldCreated;

  /// No description provided for @contractDetailSectionSpend.
  ///
  /// In en, this message translates to:
  /// **'Spend'**
  String get contractDetailSectionSpend;

  /// No description provided for @contractDetailSectionLineItems.
  ///
  /// In en, this message translates to:
  /// **'Line Items'**
  String get contractDetailSectionLineItems;

  /// No description provided for @contractDetailSpendInvoiced.
  ///
  /// In en, this message translates to:
  /// **'Invoiced'**
  String get contractDetailSpendInvoiced;

  /// No description provided for @contractDetailSpendInvoiceCount.
  ///
  /// In en, this message translates to:
  /// **'{count, plural, one {{count} invoice} other {{count} invoices}}'**
  String contractDetailSpendInvoiceCount(int count);

  /// No description provided for @contractDetailSpendOverLimit.
  ///
  /// In en, this message translates to:
  /// **'Over Limit'**
  String get contractDetailSpendOverLimit;

  /// No description provided for @contractDetailSpendRemaining.
  ///
  /// In en, this message translates to:
  /// **'Remaining'**
  String get contractDetailSpendRemaining;

  /// No description provided for @contractDetailSpendOfLimit.
  ///
  /// In en, this message translates to:
  /// **'of {limit}'**
  String contractDetailSpendOfLimit(String limit);

  /// No description provided for @contractDetailSpendNoLimit.
  ///
  /// In en, this message translates to:
  /// **'no limit set'**
  String get contractDetailSpendNoLimit;

  /// No description provided for @contractDetailLineItemFallback.
  ///
  /// In en, this message translates to:
  /// **'Line item'**
  String get contractDetailLineItemFallback;

  /// No description provided for @contractDetailLineQty.
  ///
  /// In en, this message translates to:
  /// **'Qty {quantity}'**
  String contractDetailLineQty(String quantity);

  /// No description provided for @contractDetailLineUnitPrice.
  ///
  /// In en, this message translates to:
  /// **'@ {price}'**
  String contractDetailLineUnitPrice(String price);

  /// No description provided for @contractDetailLineGl.
  ///
  /// In en, this message translates to:
  /// **'GL {account}'**
  String contractDetailLineGl(String account);

  /// No description provided for @contractActivate.
  ///
  /// In en, this message translates to:
  /// **'Activate'**
  String get contractActivate;

  /// No description provided for @contractActivated.
  ///
  /// In en, this message translates to:
  /// **'Contract activated'**
  String get contractActivated;

  /// No description provided for @contractActivateFailed.
  ///
  /// In en, this message translates to:
  /// **'Could not activate contract — please try again'**
  String get contractActivateFailed;

  /// No description provided for @contractTerminate.
  ///
  /// In en, this message translates to:
  /// **'Terminate'**
  String get contractTerminate;

  /// No description provided for @contractTerminateTitle.
  ///
  /// In en, this message translates to:
  /// **'Terminate Contract'**
  String get contractTerminateTitle;

  /// No description provided for @contractTerminateBody.
  ///
  /// In en, this message translates to:
  /// **'This ends the contract early. This cannot be undone. Continue?'**
  String get contractTerminateBody;

  /// No description provided for @contractTerminated.
  ///
  /// In en, this message translates to:
  /// **'Contract terminated'**
  String get contractTerminated;

  /// No description provided for @contractTerminateFailed.
  ///
  /// In en, this message translates to:
  /// **'Could not terminate contract — please try again'**
  String get contractTerminateFailed;

  /// No description provided for @contractCancel.
  ///
  /// In en, this message translates to:
  /// **'Cancel contract'**
  String get contractCancel;

  /// No description provided for @contractCancelTitle.
  ///
  /// In en, this message translates to:
  /// **'Cancel Contract'**
  String get contractCancelTitle;

  /// No description provided for @contractCancelBody.
  ///
  /// In en, this message translates to:
  /// **'This withdraws the contract — no further invoices can be matched against it. This cannot be undone. Continue?'**
  String get contractCancelBody;

  /// No description provided for @contractCancelled.
  ///
  /// In en, this message translates to:
  /// **'Contract cancelled'**
  String get contractCancelled;

  /// No description provided for @contractCancelFailed.
  ///
  /// In en, this message translates to:
  /// **'Could not cancel contract — please try again'**
  String get contractCancelFailed;

  /// No description provided for @exceptionDetailTitle.
  ///
  /// In en, this message translates to:
  /// **'Exception'**
  String get exceptionDetailTitle;

  /// No description provided for @exceptionDetailErrorPrefix.
  ///
  /// In en, this message translates to:
  /// **'Could not load the exception: {error}'**
  String exceptionDetailErrorPrefix(String error);

  /// No description provided for @exceptionDetailOverdue.
  ///
  /// In en, this message translates to:
  /// **'Overdue'**
  String get exceptionDetailOverdue;

  /// No description provided for @exceptionDetailSectionDescription.
  ///
  /// In en, this message translates to:
  /// **'Description'**
  String get exceptionDetailSectionDescription;

  /// An accounting system PO sync re-check no longer finds this hold (decisions §323); the sync never clears it, so a person may now.
  ///
  /// In en, this message translates to:
  /// **'PO {po} changed in {erp} on {date}, and a re-check now matches. Review it to clear the hold.'**
  String exceptionDetailPoRematch(String po, String erp, String date);

  /// No description provided for @exceptionDetailPoRematchNoDate.
  ///
  /// In en, this message translates to:
  /// **'PO {po} changed in {erp}, and a re-check now matches. Review it to clear the hold.'**
  String exceptionDetailPoRematchNoDate(String po, String erp);

  /// No description provided for @exceptionDetailPoRematchNoPo.
  ///
  /// In en, this message translates to:
  /// **'The purchase order changed in {erp}, and a re-check now matches. Review it to clear the hold.'**
  String exceptionDetailPoRematchNoPo(String erp);

  /// No description provided for @erpRefusalVendorNotLinked.
  ///
  /// In en, this message translates to:
  /// **'This vendor isn\'t in {provider} yet. Sync vendors from {provider}, or add the vendor there, then retry.'**
  String erpRefusalVendorNotLinked(String provider);

  /// No description provided for @erpRefusalAccountNotLinked.
  ///
  /// In en, this message translates to:
  /// **'Not linked to an account in {provider}: {accounts}. Sync the chart of accounts from {provider}, or recode the invoice to a linked account, then retry.'**
  String erpRefusalAccountNotLinked(String provider, String accounts);

  /// No description provided for @erpRefusalAccountNotLinkedUncoded.
  ///
  /// In en, this message translates to:
  /// **'A line has no GL account, and the invoice has none to fall back on. Code it to an account linked to {provider}, then retry.'**
  String erpRefusalAccountNotLinkedUncoded(String provider);

  /// No description provided for @erpRefusalNotConnected.
  ///
  /// In en, this message translates to:
  /// **'The accounting system isn\'t connected, or its connection has expired. An administrator can reconnect it under Organization, then retry.'**
  String get erpRefusalNotConnected;

  /// No description provided for @erpRefusalInvoiceDueBeforeDate.
  ///
  /// In en, this message translates to:
  /// **'This invoice is due before its invoice date, which the accounting system rejects. Correct the dates, then retry.'**
  String get erpRefusalInvoiceDueBeforeDate;

  /// No description provided for @erpRefusalAmountMismatch.
  ///
  /// In en, this message translates to:
  /// **'The line amounts don\'t add up to the approved amount, so the bill wasn\'t sent to {provider}. Correct the lines or the tax, then retry.'**
  String erpRefusalAmountMismatch(String provider);

  /// No description provided for @erpRefusalLineAmountMissing.
  ///
  /// In en, this message translates to:
  /// **'A line has no amount — no total, and no quantity and unit price to work one out from. Fill it in, then retry.'**
  String get erpRefusalLineAmountMissing;

  /// No description provided for @erpRefusalPostedTotalMismatch.
  ///
  /// In en, this message translates to:
  /// **'{provider} worked out a different total from the approved amount (often a default tax code), so the bill wasn\'t kept. Check the vendor\'s and accounts\' tax settings in {provider}, then retry.'**
  String erpRefusalPostedTotalMismatch(String provider);

  /// No description provided for @erpRefusalPostedTotalUnconfirmed.
  ///
  /// In en, this message translates to:
  /// **'The bill was created in {provider}, but {provider} didn\'t report its total, so it can\'t be confirmed. Check the bill in {provider} before you retry.'**
  String erpRefusalPostedTotalUnconfirmed(String provider);

  /// No description provided for @erpRefusalPreviousBillRemoved.
  ///
  /// In en, this message translates to:
  /// **'Every bill sent for this invoice was deleted or voided in {provider}, so it won\'t be sent again automatically. Check {provider}, then ask an administrator how to proceed.'**
  String erpRefusalPreviousBillRemoved(String provider);

  /// No description provided for @erpRefusalTaxNotItemised.
  ///
  /// In en, this message translates to:
  /// **'{provider} needs the tax on each line, but this invoice states it only in total. Enter the tax per line, then retry.'**
  String erpRefusalTaxNotItemised(String provider);

  /// No description provided for @erpRefusalTaxRateUnresolved.
  ///
  /// In en, this message translates to:
  /// **'{provider} has no tax rate that matches this invoice\'s tax. Set the rate up in {provider}, or correct the tax, then retry.'**
  String erpRefusalTaxRateUnresolved(String provider);

  /// No description provided for @erpRefusalMissingDates.
  ///
  /// In en, this message translates to:
  /// **'{provider} needs both an invoice date and a due date. Add them, then retry.'**
  String erpRefusalMissingDates(String provider);

  /// No description provided for @erpRefusalBillRefused.
  ///
  /// In en, this message translates to:
  /// **'{provider} refused this bill and did not create it. Check the bill\'s vendor, accounts, dates and amounts against {provider}, correct them, then retry.'**
  String erpRefusalBillRefused(String provider);

  /// No description provided for @erpRefusalDuplicateNumber.
  ///
  /// In en, this message translates to:
  /// **'{provider} already has a bill with this invoice number. Check {provider} for a duplicate before you retry.'**
  String erpRefusalDuplicateNumber(String provider);

  /// No description provided for @erpRefusalDocNumberTooLong.
  ///
  /// In en, this message translates to:
  /// **'The invoice number is longer than {provider} allows. Shorten it, then retry.'**
  String erpRefusalDocNumberTooLong(String provider);

  /// No description provided for @erpRefusalCurrencyUnknown.
  ///
  /// In en, this message translates to:
  /// **'{provider} reports no home currency, so the bill\'s currency can\'t be checked. Set the home currency in {provider}, then retry.'**
  String erpRefusalCurrencyUnknown(String provider);

  /// No description provided for @erpRefusalCurrencyNotEnabled.
  ///
  /// In en, this message translates to:
  /// **'This invoice isn\'t in {provider}\'s home currency, and multicurrency is off there. Turn multicurrency on in {provider}, or correct the currency, then retry.'**
  String erpRefusalCurrencyNotEnabled(String provider);

  /// No description provided for @erpRefusalIdempotencyLookupIncomplete.
  ///
  /// In en, this message translates to:
  /// **'{provider} couldn\'t confirm whether this invoice was already sent, so it wasn\'t sent again. Retry in a few minutes.'**
  String erpRefusalIdempotencyLookupIncomplete(String provider);

  /// No description provided for @erpRefusalPurchasesNotPermitted.
  ///
  /// In en, this message translates to:
  /// **'{provider} did not allow this bill to be created. Either the business is on Accounting Start, which cannot create purchase invoices, or the connected Sage user lacks Purchases access. Upgrade the plan or give that user Purchases access in {provider}, then retry.'**
  String erpRefusalPurchasesNotPermitted(String provider);

  /// No description provided for @erpRefusalExistingInvoiceNotOpen.
  ///
  /// In en, this message translates to:
  /// **'{provider} already holds this invoice and it\'s no longer a draft, so it can\'t be changed from here. Review it in {provider}.'**
  String erpRefusalExistingInvoiceNotOpen(String provider);

  /// No description provided for @erpRefusalLineAmountPrecision.
  ///
  /// In en, this message translates to:
  /// **'A line amount has more decimal places than this currency allows in {provider}. Round it, then retry.'**
  String erpRefusalLineAmountPrecision(String provider);

  /// No description provided for @erpRefusalPayToVendorDiffers.
  ///
  /// In en, this message translates to:
  /// **'{provider} has this bill set to pay a different vendor from the one approved (its pay-to vendor), so it wasn\'t posted as this bill. Check the pay-to vendor on the bill and on the vendor\'s card in {provider}, then retry.'**
  String erpRefusalPayToVendorDiffers(String provider);

  /// No description provided for @erpRefusalBillNotPosted.
  ///
  /// In en, this message translates to:
  /// **'{provider} holds this bill but doesn\'t show it as posted yet, usually because it\'s waiting for approval there. Approve it in {provider}, then retry. It won\'t be created twice.'**
  String erpRefusalBillNotPosted(String provider);

  /// No description provided for @erpRefusalBillRejected.
  ///
  /// In en, this message translates to:
  /// **'{provider} holds this bill, but it was rejected or cancelled there, so it will never post. Delete it or enter it again in {provider} before you retry, and don\'t mark this invoice done: nothing will pay it.'**
  String erpRefusalBillRejected(String provider);

  /// No description provided for @erpRefusalCurrencyNotSetUp.
  ///
  /// In en, this message translates to:
  /// **'{provider} has no active currency for this invoice\'s currency code. Add or reactivate that currency in {provider} (a foreign one needs Multiple Currencies turned on), or correct the invoice\'s currency, then retry.'**
  String erpRefusalCurrencyNotSetUp(String provider);

  /// No description provided for @erpRefusalCurrencyNotSupported.
  ///
  /// In en, this message translates to:
  /// **'{provider} takes bills only in the company\'s own currency. Correct the currency, or enter the bill in {provider} directly.'**
  String erpRefusalCurrencyNotSupported(String provider);

  /// No description provided for @erpRefusalForeignCurrencySupplier.
  ///
  /// In en, this message translates to:
  /// **'This supplier is set up for a foreign currency in {provider}, which can\'t be posted to from here. Enter the bill in {provider} directly.'**
  String erpRefusalForeignCurrencySupplier(String provider);

  /// No description provided for @erpRefusalCorrelationTotalMismatch.
  ///
  /// In en, this message translates to:
  /// **'{provider} already holds a bill from an earlier attempt with a different total. Check that bill in {provider} before you retry.'**
  String erpRefusalCorrelationTotalMismatch(String provider);

  /// No description provided for @erpRefusalTaxTypeNotResolved.
  ///
  /// In en, this message translates to:
  /// **'An account\'s tax type in {provider} isn\'t a fixed rate, so the tax can\'t be split out. Give the account a tax type in {provider}, then retry.'**
  String erpRefusalTaxTypeNotResolved(String provider);

  /// No description provided for @erpRefusalTaxMismatch.
  ///
  /// In en, this message translates to:
  /// **'The tax {provider} would book differs from the tax on the invoice. Check the accounts\' tax types in {provider}, or correct the tax, then retry.'**
  String erpRefusalTaxMismatch(String provider);

  /// No description provided for @erpRefusalTaxNotStated.
  ///
  /// In en, this message translates to:
  /// **'The invoice states no tax, but its accounts carry tax in {provider}. Enter the invoice\'s tax, then retry.'**
  String erpRefusalTaxNotStated(String provider);

  /// No description provided for @erpRefusalSubscriptionKeyMissing.
  ///
  /// In en, this message translates to:
  /// **'The {provider} subscription key is missing. An administrator can add it under Organization, then retry.'**
  String erpRefusalSubscriptionKeyMissing(String provider);

  /// No description provided for @erpRefusalApAccountNotConfigured.
  ///
  /// In en, this message translates to:
  /// **'No accounts-payable account is set for {provider}. An administrator can set it under Organization, then retry.'**
  String erpRefusalApAccountNotConfigured(String provider);

  /// No description provided for @erpRefusalCurrencyNotConfigured.
  ///
  /// In en, this message translates to:
  /// **'No ledger currency is set for {provider}. An administrator can set it under Organization, then retry.'**
  String erpRefusalCurrencyNotConfigured(String provider);

  /// No description provided for @erpRefusalCurrencyMismatch.
  ///
  /// In en, this message translates to:
  /// **'The invoice\'s currency isn\'t the {provider} ledger currency. Correct the currency, then retry.'**
  String erpRefusalCurrencyMismatch(String provider);

  /// No description provided for @erpRefusalInvoiceDateMissing.
  ///
  /// In en, this message translates to:
  /// **'{provider} needs an invoice date. Add it, then retry.'**
  String erpRefusalInvoiceDateMissing(String provider);

  /// No description provided for @erpRefusalDueDateMissing.
  ///
  /// In en, this message translates to:
  /// **'{provider} needs a due date. Add it, then retry.'**
  String erpRefusalDueDateMissing(String provider);

  /// No description provided for @erpRefusalAmountNotPositive.
  ///
  /// In en, this message translates to:
  /// **'{provider} takes only invoices for more than zero. Correct the amount, or record a credit memo instead.'**
  String erpRefusalAmountNotPositive(String provider);

  /// No description provided for @erpRefusalJobUnconfirmed.
  ///
  /// In en, this message translates to:
  /// **'{provider} accepted the invoice but hasn\'t confirmed it was created. Retry to check again — it won\'t be sent twice.'**
  String erpRefusalJobUnconfirmed(String provider);

  /// No description provided for @erpRefusalJobFailed.
  ///
  /// In en, this message translates to:
  /// **'{provider} accepted the invoice, but its background job failed and created nothing. Check the vendor, accounts, transaction codes and posting period in {provider}, then retry.'**
  String erpRefusalJobFailed(String provider);

  /// No description provided for @erpRefusalCallBudgetTenant.
  ///
  /// In en, this message translates to:
  /// **'This workspace has used its share of today\'s {provider} API calls, so FeohLedger made no call. The allowance resets at midnight UTC — retry then.'**
  String erpRefusalCallBudgetTenant(String provider);

  /// No description provided for @erpRefusalCallBudgetQuota.
  ///
  /// In en, this message translates to:
  /// **'{provider} has paused API calls for the subscription FeohLedger uses (its daily quota is used), so FeohLedger made no call. It resets at midnight UTC — retry then.'**
  String erpRefusalCallBudgetQuota(String provider);

  /// No description provided for @erpRefusalCallBudgetRateLimited.
  ///
  /// In en, this message translates to:
  /// **'{provider} asked FeohLedger to slow down, so no call was made. Retry in a minute.'**
  String erpRefusalCallBudgetRateLimited(String provider);

  /// No description provided for @erpRefusalBillLeftUnposted.
  ///
  /// In en, this message translates to:
  /// **'{provider} holds this bill as a draft or awaiting approval, not posted, so nothing is in accounts payable there yet. Post or approve it in {provider}, then retry.'**
  String erpRefusalBillLeftUnposted(String provider);

  /// No description provided for @erpRefusalMergeSyncPending.
  ///
  /// In en, this message translates to:
  /// **'{provider} has not finished syncing invoices since an earlier attempt to send this bill, whose outcome is unknown, so it may already hold the bill. Nothing was sent. Retry after {provider}\'s next invoice sync: if the bill is there by then, the retry links to it instead of creating a second one.'**
  String erpRefusalMergeSyncPending(String provider);

  /// No description provided for @erpRefusalCredentialsUnavailable.
  ///
  /// In en, this message translates to:
  /// **'The accounting system credentials couldn\'t be opened just now. Retry in a few minutes; if it keeps failing, tell an administrator.'**
  String get erpRefusalCredentialsUnavailable;

  /// No description provided for @erpRefusalCredentialSuspended.
  ///
  /// In en, this message translates to:
  /// **'The accounting system credentials are paused because the person who last set them can no longer vouch for them, so nothing was sent. The workspace\'s owner or one of its own admins confirms them on Suspended settings, then retry.'**
  String get erpRefusalCredentialSuspended;

  /// No description provided for @erpRefusalPeriodClosed.
  ///
  /// In en, this message translates to:
  /// **'{provider} refused this bill because its date is in a closed period (the books are closed). Change the invoice date or reopen the period in {provider}, then retry.'**
  String erpRefusalPeriodClosed(String provider);

  /// No description provided for @erpRefusalVendorInactive.
  ///
  /// In en, this message translates to:
  /// **'{provider} refused this bill because its vendor is inactive or deleted there. Make the vendor active in {provider}, then retry.'**
  String erpRefusalVendorInactive(String provider);

  /// No description provided for @erpRefusalAccountInactive.
  ///
  /// In en, this message translates to:
  /// **'{provider} refused this bill because {accounts} is inactive or deleted there. Make the account active in {provider}, or recode the invoice to an active account, then retry.'**
  String erpRefusalAccountInactive(String provider, String accounts);

  /// No description provided for @erpRefusalReferenceInvalid.
  ///
  /// In en, this message translates to:
  /// **'{provider} refused this bill because it refers to a vendor or account it doesn\'t accept (Intuit error {code}). Check that the vendor and every account on the bill exist and are active in {provider}, sync them again, then retry.'**
  String erpRefusalReferenceInvalid(String provider, String code);

  /// No description provided for @erpRefusalCompanySubscriptionInactive.
  ///
  /// In en, this message translates to:
  /// **'{provider} refused this bill because the company\'s subscription has ended, was cancelled or has a billing problem. Resolve it in {provider}, then retry.'**
  String erpRefusalCompanySubscriptionInactive(String provider);

  /// No description provided for @erpRefusalIntuitFault.
  ///
  /// In en, this message translates to:
  /// **'{provider} refused this bill (Intuit error {code}). Check the bill\'s details against {provider} and correct them, then retry. If it keeps failing, give an administrator the error code.'**
  String erpRefusalIntuitFault(String provider, String code);

  /// No description provided for @erpRefusalPaymentAccountNotMapped.
  ///
  /// In en, this message translates to:
  /// **'{provider} was not told about this payment: no account to record it from is set. Choose the bill-payment account under Organization → accounting system integration, then retry the payment sync.'**
  String erpRefusalPaymentAccountNotMapped(String provider);

  /// No description provided for @erpRefusalBillNotInErp.
  ///
  /// In en, this message translates to:
  /// **'{provider} no longer has the bill this payment was for (it was deleted there), so the payment was not recorded there. Check the bill in {provider}.'**
  String erpRefusalBillNotInErp(String provider);

  /// No description provided for @erpRefusalPaymentExceedsBalance.
  ///
  /// In en, this message translates to:
  /// **'{provider} shows less still owed on this bill than this payment, so recording it would overpay the bill. Check what was already paid in {provider}.'**
  String erpRefusalPaymentExceedsBalance(String provider);

  /// No description provided for @erpRefusalBillPaymentVoided.
  ///
  /// In en, this message translates to:
  /// **'This payment was recorded in {provider} and then voided there, so it is not recorded again. Decide in {provider} whether the bill is paid.'**
  String erpRefusalBillPaymentVoided(String provider);

  /// No description provided for @erpRefusalPaymentsScopeMissing.
  ///
  /// In en, this message translates to:
  /// **'{provider} was connected before FeohLedger asked for permission to record payments, so this payment isn\'t recorded there. Reconnect {provider} in Organization settings to grant it, then record the payment in {provider} or retry.'**
  String erpRefusalPaymentsScopeMissing(String provider);

  /// No description provided for @erpRefusalBillKeyShared.
  ///
  /// In en, this message translates to:
  /// **'{provider} already has a bill with this supplier and invoice number, and another invoice in FeohLedger has the same supplier and number, so that bill wasn\'t linked to this invoice and no second bill was created. Check in {provider} which invoice the bill is for. If this invoice\'s number is wrong, correct it and retry; otherwise ask an administrator how to proceed.'**
  String erpRefusalBillKeyShared(String provider);

  /// No description provided for @erpRefusalExceptionBlocksExport.
  ///
  /// In en, this message translates to:
  /// **'This invoice has an open {type} exception. Resolve or dismiss it in Exceptions, then send it to the accounting system.'**
  String erpRefusalExceptionBlocksExport(String type);

  /// No description provided for @erpRefusalExceptionBlocksExportPossiblyPosted.
  ///
  /// In en, this message translates to:
  /// **'This invoice has an open {type} exception, and an earlier attempt may already have created the bill in the accounting system. Check the accounting system before anyone pays it, then resolve or dismiss the exception in Exceptions.'**
  String erpRefusalExceptionBlocksExportPossiblyPosted(String type);

  /// No description provided for @erpRefusalPaymentBlocksExport.
  ///
  /// In en, this message translates to:
  /// **'FeohLedger is already paying this invoice: it has a live payment. Cancel its payment run or void the payment before sending the invoice to the accounting system.'**
  String get erpRefusalPaymentBlocksExport;

  /// No description provided for @erpRefusalPaymentBlocksExportPossiblyPosted.
  ///
  /// In en, this message translates to:
  /// **'FeohLedger is already paying this invoice, and an earlier attempt may already have created the bill in the accounting system. Check the accounting system and make sure nobody pays the bill there as well.'**
  String get erpRefusalPaymentBlocksExportPossiblyPosted;

  /// No description provided for @erpRefusalVendorBlocked.
  ///
  /// In en, this message translates to:
  /// **'This invoice\'s vendor is blocked from payment. Unblock the vendor before sending the invoice to the accounting system.'**
  String get erpRefusalVendorBlocked;

  /// No description provided for @erpRefusalVendorSanctionsMatch.
  ///
  /// In en, this message translates to:
  /// **'This invoice\'s vendor matched a sanctions list. Review the vendor\'s screening before sending the invoice to the accounting system.'**
  String get erpRefusalVendorSanctionsMatch;

  /// No description provided for @erpRefusalVendorSanctionsReview.
  ///
  /// In en, this message translates to:
  /// **'This invoice\'s vendor is held for sanctions screening review. Re-screen the vendor once the review is done, then send the invoice to the accounting system.'**
  String get erpRefusalVendorSanctionsReview;

  /// No description provided for @erpRefusalVendorRejected.
  ///
  /// In en, this message translates to:
  /// **'This invoice\'s vendor has been rejected. Link the invoice to the correct vendor before sending it to the accounting system.'**
  String get erpRefusalVendorRejected;

  /// No description provided for @erpRefusalVendorStatusUnknown.
  ///
  /// In en, this message translates to:
  /// **'This invoice\'s vendor has a status that cannot be sent to the accounting system. Set the vendor to active before sending the invoice to the accounting system.'**
  String get erpRefusalVendorStatusUnknown;

  /// No description provided for @erpRefusalVendorHoldPossiblyPosted.
  ///
  /// In en, this message translates to:
  /// **'An earlier attempt may already have created the bill in the accounting system; check there before anyone pays it.'**
  String get erpRefusalVendorHoldPossiblyPosted;

  /// No description provided for @erpRefusalCurrencyBlocksExport.
  ///
  /// In en, this message translates to:
  /// **'This invoice has no valid currency. Set its currency before sending it to the accounting system.'**
  String get erpRefusalCurrencyBlocksExport;

  /// No description provided for @erpRefusalRetriesExhausted.
  ///
  /// In en, this message translates to:
  /// **'This push had no attempts left, so no attempt was made this time. Retry to send it with a fresh set of attempts.'**
  String get erpRefusalRetriesExhausted;

  /// No description provided for @erpRefusalPushInterrupted.
  ///
  /// In en, this message translates to:
  /// **'This push was interrupted and never finished. It is too old (or older than the current accounting system connection) to send again without someone checking. Make sure the bill isn\'t already in the accounting system, then retry.'**
  String get erpRefusalPushInterrupted;

  /// No description provided for @erpRefusalCardBlocksExport.
  ///
  /// In en, this message translates to:
  /// **'A virtual card has been issued to pay this invoice. Cancel the card before sending the invoice to the accounting system.'**
  String get erpRefusalCardBlocksExport;

  /// No description provided for @erpRefusalCardBlocksExportPossiblyPosted.
  ///
  /// In en, this message translates to:
  /// **'A virtual card has been issued to pay this invoice, and an earlier attempt may already have created the bill in the accounting system. Check the accounting system and make sure nobody pays the bill there as well.'**
  String get erpRefusalCardBlocksExportPossiblyPosted;

  /// The exception type named by the erpRefusalExceptionBlocksExport sentences.
  ///
  /// In en, this message translates to:
  /// **'Duplicate Invoice'**
  String get erpRefusalTypeDuplicate;

  /// No description provided for @erpRefusalTypeFraudFlag.
  ///
  /// In en, this message translates to:
  /// **'Fraud Flag'**
  String get erpRefusalTypeFraudFlag;

  /// The card for a payment the accounting system reported that FeohLedger could not record (erp_report kind paid_not_recorded, decisions §319).
  ///
  /// In en, this message translates to:
  /// **'Payment reported by {erp}'**
  String exceptionDetailErpPaymentTitle(String erp);

  /// The cash the accounting system states was paid, in the currency it stated (decisions §386, §413).
  ///
  /// In en, this message translates to:
  /// **'Amount {erp} reports paid'**
  String exceptionDetailErpPaymentAmount(String erp);

  /// No description provided for @exceptionDetailErpPaymentPaidOn.
  ///
  /// In en, this message translates to:
  /// **'Paid on'**
  String get exceptionDetailErpPaymentPaidOn;

  /// No description provided for @exceptionDetailErpPaymentReference.
  ///
  /// In en, this message translates to:
  /// **'Reference'**
  String get exceptionDetailErpPaymentReference;

  /// A coded accounting system refusal this build has no sentence for (a newer backend). Never shows the raw code.
  ///
  /// In en, this message translates to:
  /// **'This was refused in {erp} for a reason this version of the app can\'t describe. Update the app, or check the record in {erp}.'**
  String erpRefusalUnknown(String erp);

  /// No description provided for @exceptionDetailErpPaymentNotStated.
  ///
  /// In en, this message translates to:
  /// **'Not stated'**
  String get exceptionDetailErpPaymentNotStated;

  /// Recording the reported payment is web-only.
  ///
  /// In en, this message translates to:
  /// **'Record this payment from Exceptions in the web app: that resolves the exception and marks the invoice paid.'**
  String get exceptionDetailErpPaymentRecordOnWeb;

  /// No description provided for @exceptionDetailYourErp.
  ///
  /// In en, this message translates to:
  /// **'your accounting system'**
  String get exceptionDetailYourErp;

  /// No description provided for @exceptionDetailSectionInvoice.
  ///
  /// In en, this message translates to:
  /// **'Invoice'**
  String get exceptionDetailSectionInvoice;

  /// No description provided for @exceptionDetailNoLinkedInvoice.
  ///
  /// In en, this message translates to:
  /// **'No linked invoice'**
  String get exceptionDetailNoLinkedInvoice;

  /// No description provided for @exceptionDetailFieldNumber.
  ///
  /// In en, this message translates to:
  /// **'Number'**
  String get exceptionDetailFieldNumber;

  /// No description provided for @exceptionDetailFieldVendor.
  ///
  /// In en, this message translates to:
  /// **'Vendor'**
  String get exceptionDetailFieldVendor;

  /// No description provided for @exceptionDetailFieldAmount.
  ///
  /// In en, this message translates to:
  /// **'Amount'**
  String get exceptionDetailFieldAmount;

  /// No description provided for @exceptionDetailFieldSeverity.
  ///
  /// In en, this message translates to:
  /// **'Severity'**
  String get exceptionDetailFieldSeverity;

  /// No description provided for @exceptionDetailSectionSla.
  ///
  /// In en, this message translates to:
  /// **'SLA'**
  String get exceptionDetailSectionSla;

  /// No description provided for @exceptionDetailFieldCreated.
  ///
  /// In en, this message translates to:
  /// **'Created'**
  String get exceptionDetailFieldCreated;

  /// No description provided for @exceptionDetailFieldDue.
  ///
  /// In en, this message translates to:
  /// **'Due'**
  String get exceptionDetailFieldDue;

  /// No description provided for @exceptionDetailNoSla.
  ///
  /// In en, this message translates to:
  /// **'No SLA set'**
  String get exceptionDetailNoSla;

  /// No description provided for @exceptionDetailFieldStatus.
  ///
  /// In en, this message translates to:
  /// **'Status'**
  String get exceptionDetailFieldStatus;

  /// No description provided for @exceptionDetailOnTrack.
  ///
  /// In en, this message translates to:
  /// **'On track'**
  String get exceptionDetailOnTrack;

  /// No description provided for @exceptionDetailResolvedIn.
  ///
  /// In en, this message translates to:
  /// **'Resolved in'**
  String get exceptionDetailResolvedIn;

  /// No description provided for @exceptionDetailResolvedInHours.
  ///
  /// In en, this message translates to:
  /// **'{hours} h'**
  String exceptionDetailResolvedInHours(String hours);

  /// No description provided for @exceptionDetailSectionAssignee.
  ///
  /// In en, this message translates to:
  /// **'Assignee'**
  String get exceptionDetailSectionAssignee;

  /// No description provided for @exceptionDetailUnassigned.
  ///
  /// In en, this message translates to:
  /// **'Unassigned'**
  String get exceptionDetailUnassigned;

  /// No description provided for @exceptionDetailAssign.
  ///
  /// In en, this message translates to:
  /// **'Assign'**
  String get exceptionDetailAssign;

  /// No description provided for @exceptionDetailReassign.
  ///
  /// In en, this message translates to:
  /// **'Reassign'**
  String get exceptionDetailReassign;

  /// No description provided for @exceptionDetailSectionResolution.
  ///
  /// In en, this message translates to:
  /// **'Resolution'**
  String get exceptionDetailSectionResolution;

  /// No description provided for @exceptionDetailResolutionNote.
  ///
  /// In en, this message translates to:
  /// **'Note'**
  String get exceptionDetailResolutionNote;

  /// No description provided for @exceptionDetailResolutionBy.
  ///
  /// In en, this message translates to:
  /// **'By'**
  String get exceptionDetailResolutionBy;

  /// No description provided for @exceptionDetailResolutionAt.
  ///
  /// In en, this message translates to:
  /// **'At'**
  String get exceptionDetailResolutionAt;

  /// No description provided for @exceptionDetailActionResolved.
  ///
  /// In en, this message translates to:
  /// **'Exception resolved'**
  String get exceptionDetailActionResolved;

  /// No description provided for @exceptionDetailActionEscalated.
  ///
  /// In en, this message translates to:
  /// **'Exception escalated'**
  String get exceptionDetailActionEscalated;

  /// No description provided for @exceptionDetailActionDismissed.
  ///
  /// In en, this message translates to:
  /// **'Exception dismissed'**
  String get exceptionDetailActionDismissed;

  /// No description provided for @exceptionDetailActionResolveFailed.
  ///
  /// In en, this message translates to:
  /// **'Could not resolve the exception'**
  String get exceptionDetailActionResolveFailed;

  /// No description provided for @exceptionDetailActionEscalateFailed.
  ///
  /// In en, this message translates to:
  /// **'Could not escalate the exception'**
  String get exceptionDetailActionEscalateFailed;

  /// No description provided for @exceptionDetailActionDismissFailed.
  ///
  /// In en, this message translates to:
  /// **'Could not dismiss the exception'**
  String get exceptionDetailActionDismissFailed;

  /// No description provided for @exceptionDetailAssignTo.
  ///
  /// In en, this message translates to:
  /// **'Assign to'**
  String get exceptionDetailAssignTo;

  /// No description provided for @exceptionDetailUnassign.
  ///
  /// In en, this message translates to:
  /// **'Unassign'**
  String get exceptionDetailUnassign;

  /// No description provided for @exceptionDetailLoadUsersFailed.
  ///
  /// In en, this message translates to:
  /// **'Could not load users: {error}'**
  String exceptionDetailLoadUsersFailed(String error);

  /// No description provided for @exceptionDetailAssigneeUpdateFailed.
  ///
  /// In en, this message translates to:
  /// **'Could not update the assignee'**
  String get exceptionDetailAssigneeUpdateFailed;

  /// No description provided for @exceptionDetailUnassigned2.
  ///
  /// In en, this message translates to:
  /// **'Exception unassigned'**
  String get exceptionDetailUnassigned2;

  /// No description provided for @exceptionDetailAssignedTo.
  ///
  /// In en, this message translates to:
  /// **'Assigned to {name}'**
  String exceptionDetailAssignedTo(String name);

  /// No description provided for @settingsHelp.
  ///
  /// In en, this message translates to:
  /// **'Help'**
  String get settingsHelp;

  /// No description provided for @settingsHelpHint.
  ///
  /// In en, this message translates to:
  /// **'Guides for your workspace, opened in your browser'**
  String get settingsHelpHint;

  /// No description provided for @settingsHelpUnavailable.
  ///
  /// In en, this message translates to:
  /// **'Couldn\'t open the help centre. Sign in to your workspace on the web and open Help there.'**
  String get settingsHelpUnavailable;

  /// No description provided for @inspectionsTitle.
  ///
  /// In en, this message translates to:
  /// **'Quality Inspections'**
  String get inspectionsTitle;

  /// No description provided for @inspectionsRecord.
  ///
  /// In en, this message translates to:
  /// **'Record inspection'**
  String get inspectionsRecord;

  /// No description provided for @inspectionsEmpty.
  ///
  /// In en, this message translates to:
  /// **'No quality inspections recorded.'**
  String get inspectionsEmpty;

  /// No description provided for @inspectionsEmptyFiltered.
  ///
  /// In en, this message translates to:
  /// **'No inspections with this outcome.'**
  String get inspectionsEmptyFiltered;

  /// Inspections list first-load failure carrying the server's own reason. A connection failure uses commonLoadErrorConnection instead.
  ///
  /// In en, this message translates to:
  /// **'Couldn\'t load inspections: {error}'**
  String inspectionsLoadErrorPrefix(String error);

  /// No description provided for @inspectionsResultPass.
  ///
  /// In en, this message translates to:
  /// **'Pass'**
  String get inspectionsResultPass;

  /// No description provided for @inspectionsResultFail.
  ///
  /// In en, this message translates to:
  /// **'Fail'**
  String get inspectionsResultFail;

  /// No description provided for @inspectionsResultPartial.
  ///
  /// In en, this message translates to:
  /// **'Partial acceptance'**
  String get inspectionsResultPartial;

  /// No description provided for @inspectionsResultUnknown.
  ///
  /// In en, this message translates to:
  /// **'Unknown result'**
  String get inspectionsResultUnknown;

  /// No description provided for @inspectionsResultAnnounce.
  ///
  /// In en, this message translates to:
  /// **'Result: {result}'**
  String inspectionsResultAnnounce(String result);

  /// No description provided for @inspectionsNotLinked.
  ///
  /// In en, this message translates to:
  /// **'Not linked'**
  String get inspectionsNotLinked;

  /// No description provided for @inspectionsNotLinkedHint.
  ///
  /// In en, this message translates to:
  /// **'This inspection is tied to no goods receipt and no purchase order, so PO matching will never read it.'**
  String get inspectionsNotLinkedHint;

  /// No description provided for @inspectionsReceiptUnnamed.
  ///
  /// In en, this message translates to:
  /// **'Receipt not named'**
  String get inspectionsReceiptUnnamed;

  /// No description provided for @inspectionsHintPass.
  ///
  /// In en, this message translates to:
  /// **'Goods accepted — the match is unchanged.'**
  String get inspectionsHintPass;

  /// No description provided for @inspectionsHintFail.
  ///
  /// In en, this message translates to:
  /// **'Goods refused — the invoice drops to mismatch and a quality hold blocks payment.'**
  String get inspectionsHintFail;

  /// No description provided for @inspectionsHintPartial.
  ///
  /// In en, this message translates to:
  /// **'Some goods accepted — the match drops to partial and the accepted quantity is flagged.'**
  String get inspectionsHintPartial;

  /// No description provided for @inspectionsHintUnknown.
  ///
  /// In en, this message translates to:
  /// **'This outcome is outside the pass / fail / partial vocabulary, so its effect on the match cannot be stated.'**
  String get inspectionsHintUnknown;

  /// No description provided for @inspectionsRecorded.
  ///
  /// In en, this message translates to:
  /// **'Inspection {number} recorded'**
  String inspectionsRecorded(String number);

  /// No description provided for @inspectionsRecordFailed.
  ///
  /// In en, this message translates to:
  /// **'Could not record the inspection: {error}'**
  String inspectionsRecordFailed(String error);

  /// No description provided for @inspectionsReceiptsLoadFailed.
  ///
  /// In en, this message translates to:
  /// **'Could not load goods receipts: {error}'**
  String inspectionsReceiptsLoadFailed(String error);

  /// No description provided for @inspectionRecordTitle.
  ///
  /// In en, this message translates to:
  /// **'Record Quality Inspection'**
  String get inspectionRecordTitle;

  /// No description provided for @inspectionRecordClose.
  ///
  /// In en, this message translates to:
  /// **'Close the inspection form'**
  String get inspectionRecordClose;

  /// No description provided for @inspectionRecordReceipt.
  ///
  /// In en, this message translates to:
  /// **'Goods receipt'**
  String get inspectionRecordReceipt;

  /// No description provided for @inspectionRecordReceiptHint.
  ///
  /// In en, this message translates to:
  /// **'PO matching only reads an inspection through its goods receipt, so an inspection has to name the delivery it covers.'**
  String get inspectionRecordReceiptHint;

  /// No description provided for @inspectionRecordReceiptsBounded.
  ///
  /// In en, this message translates to:
  /// **'Showing the {shown} most recent of {total} receipts. Record from the web app if the delivery you need is not listed.'**
  String inspectionRecordReceiptsBounded(int shown, int total);

  /// No description provided for @inspectionRecordNoReceipts.
  ///
  /// In en, this message translates to:
  /// **'No goods receipts yet — an inspection covers a delivery, so there is nothing to record against.'**
  String get inspectionRecordNoReceipts;

  /// No description provided for @inspectionRecordNumber.
  ///
  /// In en, this message translates to:
  /// **'Inspection #'**
  String get inspectionRecordNumber;

  /// No description provided for @inspectionRecordNumberRequired.
  ///
  /// In en, this message translates to:
  /// **'Enter an inspection number'**
  String get inspectionRecordNumberRequired;

  /// No description provided for @inspectionRecordResult.
  ///
  /// In en, this message translates to:
  /// **'Result'**
  String get inspectionRecordResult;

  /// No description provided for @inspectionRecordAcceptedQuantity.
  ///
  /// In en, this message translates to:
  /// **'Accepted quantity'**
  String get inspectionRecordAcceptedQuantity;

  /// No description provided for @inspectionRecordRejectedQuantity.
  ///
  /// In en, this message translates to:
  /// **'Rejected quantity'**
  String get inspectionRecordRejectedQuantity;

  /// No description provided for @inspectionRecordAcceptedRequired.
  ///
  /// In en, this message translates to:
  /// **'Required for a partial acceptance'**
  String get inspectionRecordAcceptedRequired;

  /// No description provided for @inspectionRecordInvalidQuantity.
  ///
  /// In en, this message translates to:
  /// **'Use up to 8 digits and 4 decimals'**
  String get inspectionRecordInvalidQuantity;

  /// No description provided for @inspectionRecordInspectedDate.
  ///
  /// In en, this message translates to:
  /// **'Inspected date'**
  String get inspectionRecordInspectedDate;

  /// No description provided for @inspectionRecordDateNotSet.
  ///
  /// In en, this message translates to:
  /// **'Not set'**
  String get inspectionRecordDateNotSet;

  /// No description provided for @inspectionRecordClearDate.
  ///
  /// In en, this message translates to:
  /// **'Clear the inspected date'**
  String get inspectionRecordClearDate;

  /// No description provided for @inspectionRecordInspector.
  ///
  /// In en, this message translates to:
  /// **'Inspector'**
  String get inspectionRecordInspector;

  /// No description provided for @inspectionRecordNotes.
  ///
  /// In en, this message translates to:
  /// **'Deviation notes'**
  String get inspectionRecordNotes;

  /// No description provided for @inspectionRecordNotesHint.
  ///
  /// In en, this message translates to:
  /// **'Quoted into the invoice’s match issue on a failed inspection, so whoever works the quality hold reads them.'**
  String get inspectionRecordNotesHint;

  /// No description provided for @inspectionRecordSubmit.
  ///
  /// In en, this message translates to:
  /// **'Record inspection'**
  String get inspectionRecordSubmit;

  /// No description provided for @inspectionDetailTitle.
  ///
  /// In en, this message translates to:
  /// **'Inspection'**
  String get inspectionDetailTitle;

  /// No description provided for @inspectionDetailNotFound.
  ///
  /// In en, this message translates to:
  /// **'Inspection not found'**
  String get inspectionDetailNotFound;

  /// No description provided for @inspectionDetailErrorPrefix.
  ///
  /// In en, this message translates to:
  /// **'Could not load the inspection: {error}'**
  String inspectionDetailErrorPrefix(String error);

  /// No description provided for @inspectionDetailFieldReceipt.
  ///
  /// In en, this message translates to:
  /// **'Goods receipt'**
  String get inspectionDetailFieldReceipt;

  /// No description provided for @inspectionDetailFieldInspectedDate.
  ///
  /// In en, this message translates to:
  /// **'Inspected'**
  String get inspectionDetailFieldInspectedDate;

  /// No description provided for @inspectionDetailFieldInspector.
  ///
  /// In en, this message translates to:
  /// **'Inspector'**
  String get inspectionDetailFieldInspector;

  /// No description provided for @inspectionDetailFieldAccepted.
  ///
  /// In en, this message translates to:
  /// **'Accepted quantity'**
  String get inspectionDetailFieldAccepted;

  /// No description provided for @inspectionDetailFieldRejected.
  ///
  /// In en, this message translates to:
  /// **'Rejected quantity'**
  String get inspectionDetailFieldRejected;

  /// No description provided for @inspectionDetailFieldStatus.
  ///
  /// In en, this message translates to:
  /// **'Status'**
  String get inspectionDetailFieldStatus;

  /// No description provided for @inspectionDetailFieldCreated.
  ///
  /// In en, this message translates to:
  /// **'Created'**
  String get inspectionDetailFieldCreated;

  /// No description provided for @inspectionDetailSectionNotes.
  ///
  /// In en, this message translates to:
  /// **'Deviation notes'**
  String get inspectionDetailSectionNotes;

  /// No description provided for @adaptiveTitle.
  ///
  /// In en, this message translates to:
  /// **'Adaptive Workflows'**
  String get adaptiveTitle;

  /// No description provided for @adaptiveTabSuggestions.
  ///
  /// In en, this message translates to:
  /// **'Suggestions'**
  String get adaptiveTabSuggestions;

  /// No description provided for @adaptiveTabPatterns.
  ///
  /// In en, this message translates to:
  /// **'Approval patterns'**
  String get adaptiveTabPatterns;

  /// No description provided for @adaptiveTabAnomalies.
  ///
  /// In en, this message translates to:
  /// **'Anomalies'**
  String get adaptiveTabAnomalies;

  /// No description provided for @adaptiveAdvisoryNote.
  ///
  /// In en, this message translates to:
  /// **'Everything here is advisory. Nothing on this screen has changed a workflow — a recommendation only takes effect when someone with the right role applies it in the web app, through the same audited path a manual edit uses.'**
  String get adaptiveAdvisoryNote;

  /// No description provided for @adaptiveSuggestionsEmpty.
  ///
  /// In en, this message translates to:
  /// **'No suggestions — not enough consistent approval history yet.'**
  String get adaptiveSuggestionsEmpty;

  /// No description provided for @adaptiveSuggestionsError.
  ///
  /// In en, this message translates to:
  /// **'Could not load the suggestions.'**
  String get adaptiveSuggestionsError;

  /// No description provided for @adaptiveSuggestionsShowOpen.
  ///
  /// In en, this message translates to:
  /// **'Open'**
  String get adaptiveSuggestionsShowOpen;

  /// No description provided for @adaptiveSuggestionsShowAll.
  ///
  /// In en, this message translates to:
  /// **'All'**
  String get adaptiveSuggestionsShowAll;

  /// No description provided for @adaptiveSuggestionsConfidence.
  ///
  /// In en, this message translates to:
  /// **'Confidence {pct}%'**
  String adaptiveSuggestionsConfidence(String pct);

  /// No description provided for @adaptiveSuggestionsDismiss.
  ///
  /// In en, this message translates to:
  /// **'Dismiss'**
  String get adaptiveSuggestionsDismiss;

  /// No description provided for @adaptiveSuggestionsDismissTitle.
  ///
  /// In en, this message translates to:
  /// **'Dismiss this suggestion?'**
  String get adaptiveSuggestionsDismissTitle;

  /// No description provided for @adaptiveSuggestionsDismissBody.
  ///
  /// In en, this message translates to:
  /// **'It stays dismissed across recomputation, and no workflow changes either way.'**
  String get adaptiveSuggestionsDismissBody;

  /// No description provided for @adaptiveSuggestionsDismissed.
  ///
  /// In en, this message translates to:
  /// **'Suggestion dismissed.'**
  String get adaptiveSuggestionsDismissed;

  /// No description provided for @adaptiveSuggestionsDismissFailed.
  ///
  /// In en, this message translates to:
  /// **'Could not dismiss that suggestion: {error}'**
  String adaptiveSuggestionsDismissFailed(String error);

  /// No description provided for @adaptiveSuggestionStatusOpen.
  ///
  /// In en, this message translates to:
  /// **'Open'**
  String get adaptiveSuggestionStatusOpen;

  /// No description provided for @adaptiveSuggestionStatusDismissed.
  ///
  /// In en, this message translates to:
  /// **'Dismissed'**
  String get adaptiveSuggestionStatusDismissed;

  /// No description provided for @adaptiveSuggestionStatusApplied.
  ///
  /// In en, this message translates to:
  /// **'Applied'**
  String get adaptiveSuggestionStatusApplied;

  /// No description provided for @adaptiveSuggestionStatusStale.
  ///
  /// In en, this message translates to:
  /// **'Stale'**
  String get adaptiveSuggestionStatusStale;

  /// No description provided for @adaptiveSuggestionStatusUnknown.
  ///
  /// In en, this message translates to:
  /// **'Unknown status'**
  String get adaptiveSuggestionStatusUnknown;

  /// No description provided for @adaptiveSuggestionStatusAnnounce.
  ///
  /// In en, this message translates to:
  /// **'Status: {status}'**
  String adaptiveSuggestionStatusAnnounce(String status);

  /// No description provided for @adaptivePatternsError.
  ///
  /// In en, this message translates to:
  /// **'Could not load the approval patterns.'**
  String get adaptivePatternsError;

  /// No description provided for @adaptivePatternsEmptyApprovers.
  ///
  /// In en, this message translates to:
  /// **'No approval decisions in this window yet.'**
  String get adaptivePatternsEmptyApprovers;

  /// No description provided for @adaptivePatternsEmptyVendors.
  ///
  /// In en, this message translates to:
  /// **'No supplier approval history in this window yet.'**
  String get adaptivePatternsEmptyVendors;

  /// No description provided for @adaptivePatternsSectionApprovers.
  ///
  /// In en, this message translates to:
  /// **'By approver'**
  String get adaptivePatternsSectionApprovers;

  /// No description provided for @adaptivePatternsSectionVendors.
  ///
  /// In en, this message translates to:
  /// **'By vendor'**
  String get adaptivePatternsSectionVendors;

  /// No description provided for @adaptivePatternsLookback.
  ///
  /// In en, this message translates to:
  /// **'Deterministic statistics over the last {days} days of this workspace’s own approval history — no model, recomputed every time you look.'**
  String adaptivePatternsLookback(int days);

  /// No description provided for @adaptivePatternsCurrencyNote.
  ///
  /// In en, this message translates to:
  /// **'Amounts are in your organization’s reporting currency.'**
  String get adaptivePatternsCurrencyNote;

  /// No description provided for @adaptivePatternsUnknownApprover.
  ///
  /// In en, this message translates to:
  /// **'Unknown approver'**
  String get adaptivePatternsUnknownApprover;

  /// No description provided for @adaptivePatternsApproverSummary.
  ///
  /// In en, this message translates to:
  /// **'{approved} approved · {rejected} rejected'**
  String adaptivePatternsApproverSummary(int approved, int rejected);

  /// No description provided for @adaptivePatternsApproverTiming.
  ///
  /// In en, this message translates to:
  /// **'{rate}% approval rate · median {days} days'**
  String adaptivePatternsApproverTiming(String rate, String days);

  /// No description provided for @adaptivePatternsVendorConsistency.
  ///
  /// In en, this message translates to:
  /// **'{pct}% approved unedited'**
  String adaptivePatternsVendorConsistency(String pct);

  /// No description provided for @adaptivePatternsVendorMoney.
  ///
  /// In en, this message translates to:
  /// **'Median {median} · average {avg}'**
  String adaptivePatternsVendorMoney(String median, String avg);

  /// No description provided for @adaptivePatternsUnconverted.
  ///
  /// In en, this message translates to:
  /// **'{count, plural, one {{count} approval could not be expressed in the reporting currency and is excluded from the amounts above — the sample still counts it} other {{count} approvals could not be expressed in the reporting currency and are excluded from the amounts above — the sample still counts them}}'**
  String adaptivePatternsUnconverted(int count);

  /// No description provided for @adaptiveAnomaliesIntro.
  ///
  /// In en, this message translates to:
  /// **'Invoices in review that sit outside their own supplier’s established pattern — on amount, on approver, or on how long they have been waiting. Read-only: flagging here raises nothing and blocks nothing.'**
  String get adaptiveAnomaliesIntro;

  /// No description provided for @adaptiveAnomaliesEmpty.
  ///
  /// In en, this message translates to:
  /// **'Nothing in review is outside its supplier’s normal pattern.'**
  String get adaptiveAnomaliesEmpty;

  /// No description provided for @adaptiveAnomaliesError.
  ///
  /// In en, this message translates to:
  /// **'Could not load the anomaly scan.'**
  String get adaptiveAnomaliesError;

  /// No description provided for @adaptiveAnomaliesScanned.
  ///
  /// In en, this message translates to:
  /// **'{count, plural, one {{count} invoice in review scanned.} other {{count} invoices in review scanned.}}'**
  String adaptiveAnomaliesScanned(int count);

  /// No description provided for @adaptiveAnomaliesInsufficient.
  ///
  /// In en, this message translates to:
  /// **'Not enough history for this supplier yet.'**
  String get adaptiveAnomaliesInsufficient;

  /// No description provided for @invoiceWarningMissingVendorName.
  ///
  /// In en, this message translates to:
  /// **'Missing vendor name'**
  String get invoiceWarningMissingVendorName;

  /// No description provided for @invoiceWarningMissingInvoiceNumber.
  ///
  /// In en, this message translates to:
  /// **'Missing invoice number'**
  String get invoiceWarningMissingInvoiceNumber;

  /// No description provided for @invoiceWarningMissingAmount.
  ///
  /// In en, this message translates to:
  /// **'Missing or zero amount'**
  String get invoiceWarningMissingAmount;

  /// No description provided for @invoiceWarningDuplicateInvoiceNumber.
  ///
  /// In en, this message translates to:
  /// **'Duplicate invoice number for this vendor'**
  String get invoiceWarningDuplicateInvoiceNumber;

  /// No description provided for @invoiceWarningDuplicateDocument.
  ///
  /// In en, this message translates to:
  /// **'This file was already uploaded as bill {invoiceNumber}'**
  String invoiceWarningDuplicateDocument(String invoiceNumber);

  /// No description provided for @invoiceWarningDuplicateDocumentUnnumbered.
  ///
  /// In en, this message translates to:
  /// **'This file was already uploaded as another bill'**
  String get invoiceWarningDuplicateDocumentUnnumbered;

  /// No description provided for @invoiceWarningPossibleDuplicateInvoiceNumber.
  ///
  /// In en, this message translates to:
  /// **'Possible duplicate: another invoice from this vendor has a near-identical number'**
  String get invoiceWarningPossibleDuplicateInvoiceNumber;

  /// No description provided for @invoiceWarningPossibleDuplicateSameAmountAndDate.
  ///
  /// In en, this message translates to:
  /// **'Possible duplicate: another invoice from this vendor has the same amount and date'**
  String get invoiceWarningPossibleDuplicateSameAmountAndDate;

  /// No description provided for @invoiceWarningDuplicateSimilar.
  ///
  /// In en, this message translates to:
  /// **'Potential duplicate: {similarity} match to {invoiceNumber} from {vendorName}{crossEntityCount, plural, =0 {} one { (plus {crossEntityCount} near-identical invoice under another entity)} other { (plus {crossEntityCount} near-identical invoices under another entity)}}'**
  String invoiceWarningDuplicateSimilar(
    String similarity,
    String invoiceNumber,
    String vendorName,
    int crossEntityCount,
  );

  /// No description provided for @invoiceWarningDuplicateSimilarUnnamedVendor.
  ///
  /// In en, this message translates to:
  /// **'Potential duplicate: {similarity} match to {invoiceNumber}{crossEntityCount, plural, =0 {} one { (plus {crossEntityCount} near-identical invoice under another entity)} other { (plus {crossEntityCount} near-identical invoices under another entity)}}'**
  String invoiceWarningDuplicateSimilarUnnamedVendor(
    String similarity,
    String invoiceNumber,
    int crossEntityCount,
  );

  /// No description provided for @invoiceWarningDuplicateSimilarUnnumbered.
  ///
  /// In en, this message translates to:
  /// **'Potential duplicate: {similarity} match to another invoice from {vendorName}{crossEntityCount, plural, =0 {} one { (plus {crossEntityCount} near-identical invoice under another entity)} other { (plus {crossEntityCount} near-identical invoices under another entity)}}'**
  String invoiceWarningDuplicateSimilarUnnumbered(
    String similarity,
    String vendorName,
    int crossEntityCount,
  );

  /// No description provided for @invoiceWarningDuplicateSimilarUnnumberedUnnamedVendor.
  ///
  /// In en, this message translates to:
  /// **'Potential duplicate: {similarity} match to another invoice{crossEntityCount, plural, =0 {} one { (plus {crossEntityCount} near-identical invoice under another entity)} other { (plus {crossEntityCount} near-identical invoices under another entity)}}'**
  String invoiceWarningDuplicateSimilarUnnumberedUnnamedVendor(
    String similarity,
    int crossEntityCount,
  );

  /// No description provided for @invoiceWarningDuplicateSimilarCrossEntity.
  ///
  /// In en, this message translates to:
  /// **'Potential duplicate: {similarity} match to a near-identical invoice under another entity'**
  String invoiceWarningDuplicateSimilarCrossEntity(String similarity);

  /// No description provided for @invoiceWarningRoundAmount.
  ///
  /// In en, this message translates to:
  /// **'Round amount: {amount}'**
  String invoiceWarningRoundAmount(String amount);

  /// No description provided for @invoiceWarningFutureInvoiceDate.
  ///
  /// In en, this message translates to:
  /// **'Invoice date is in the future'**
  String get invoiceWarningFutureInvoiceDate;

  /// No description provided for @invoiceWarningRushPayment.
  ///
  /// In en, this message translates to:
  /// **'Rush payment: due within {days, plural, one {{days} day} other {{days} days}} of the invoice date'**
  String invoiceWarningRushPayment(int days);

  /// No description provided for @invoiceWarningPastDue.
  ///
  /// In en, this message translates to:
  /// **'Invoice is past due'**
  String get invoiceWarningPastDue;

  /// No description provided for @invoiceWarningAiAllowanceReached.
  ///
  /// In en, this message translates to:
  /// **'AI reading is paused: this month\'s {included, plural, one {{included} AI-read invoice is} other {{included} AI-read invoices are}} used. Enter the details manually, or upgrade your plan under Settings → Subscription.'**
  String invoiceWarningAiAllowanceReached(int included);

  /// No description provided for @invoiceWarningAiSpendCapReached.
  ///
  /// In en, this message translates to:
  /// **'AI reading is paused: this month\'s AI spending cap is reached. Enter the details manually, or raise the cap under Settings → Subscription.'**
  String get invoiceWarningAiSpendCapReached;

  /// No description provided for @invoiceWarningUnverifiedVendor.
  ///
  /// In en, this message translates to:
  /// **'Vendor is unverified'**
  String get invoiceWarningUnverifiedVendor;

  /// No description provided for @invoiceWarningPersonalEmailDomain.
  ///
  /// In en, this message translates to:
  /// **'Vendor email uses personal domain: {domain}'**
  String invoiceWarningPersonalEmailDomain(String domain);

  /// No description provided for @invoiceWarningNewVendorLargeAmount.
  ///
  /// In en, this message translates to:
  /// **'New vendor (created {days, plural, one {{days} day} other {{days} days}} ago) submitting large invoice {amount}'**
  String invoiceWarningNewVendorLargeAmount(int days, String amount);

  /// No description provided for @invoiceWarningRemitToChanged.
  ///
  /// In en, this message translates to:
  /// **'Remit-to address changed since the last approved invoice for this vendor'**
  String get invoiceWarningRemitToChanged;

  /// No description provided for @invoiceWarningAmountAboveVendorMean.
  ///
  /// In en, this message translates to:
  /// **'Amount {amount} is {sigma}σ above this vendor\'s historical mean ({mean})'**
  String invoiceWarningAmountAboveVendorMean(
    String amount,
    String sigma,
    String mean,
  );

  /// No description provided for @invoiceWarningAnomalyCheckUnfinished.
  ///
  /// In en, this message translates to:
  /// **'The automatic anomaly check could not be completed. Compare this invoice with the vendor\'s earlier ones'**
  String get invoiceWarningAnomalyCheckUnfinished;

  /// No description provided for @invoiceWarningLlmAnomaly.
  ///
  /// In en, this message translates to:
  /// **'AI-flagged anomaly: {reason}'**
  String invoiceWarningLlmAnomaly(String reason);

  /// No description provided for @invoiceWarningLineTotalMismatch.
  ///
  /// In en, this message translates to:
  /// **'Line items total {lineItemsTotal} but the invoice amount is {headerAmount}'**
  String invoiceWarningLineTotalMismatch(
    String lineItemsTotal,
    String headerAmount,
  );

  /// No description provided for @invoiceWarningPriceVarianceOver.
  ///
  /// In en, this message translates to:
  /// **'Unit price {deltaPct} over this vendor\'s baseline for {item} ({unitPrice} vs {baselineUnitPrice})'**
  String invoiceWarningPriceVarianceOver(
    String deltaPct,
    String item,
    String unitPrice,
    String baselineUnitPrice,
  );

  /// No description provided for @invoiceWarningPriceVarianceUnder.
  ///
  /// In en, this message translates to:
  /// **'Unit price {deltaPct} under this vendor\'s baseline for {item} ({unitPrice} vs {baselineUnitPrice})'**
  String invoiceWarningPriceVarianceUnder(
    String deltaPct,
    String item,
    String unitPrice,
    String baselineUnitPrice,
  );

  /// No description provided for @invoiceWarningNewChargeLine.
  ///
  /// In en, this message translates to:
  /// **'New charge from this vendor: {item} matches no line on its earlier approved invoices'**
  String invoiceWarningNewChargeLine(String item);

  /// No description provided for @invoiceWarningFeeIncrease.
  ///
  /// In en, this message translates to:
  /// **'Fee {item} rose {deltaPct} to {amount} from {previousAmount} on this vendor\'s previous approved invoice'**
  String invoiceWarningFeeIncrease(
    String item,
    String deltaPct,
    String amount,
    String previousAmount,
  );

  /// No description provided for @invoiceWarningPoNotFound.
  ///
  /// In en, this message translates to:
  /// **'PO {poNumber} not found'**
  String invoiceWarningPoNotFound(String poNumber);

  /// No description provided for @invoiceWarningPoAmountVariance.
  ///
  /// In en, this message translates to:
  /// **'Amount variance {variancePct} vs PO {poNumber} (invoice {invoiceAmount} vs PO {poTotal})'**
  String invoiceWarningPoAmountVariance(
    String variancePct,
    String poNumber,
    String invoiceAmount,
    String poTotal,
  );

  /// No description provided for @invoiceWarningPoBilledBeyondTotal.
  ///
  /// In en, this message translates to:
  /// **'Other invoices already bill {billedAmount} against PO {poNumber}, whose total is {poTotal} — this invoice takes it past that total'**
  String invoiceWarningPoBilledBeyondTotal(
    String billedAmount,
    String poNumber,
    String poTotal,
  );

  /// No description provided for @invoiceWarningPoBilledBeyondReceipt.
  ///
  /// In en, this message translates to:
  /// **'Invoices on PO {poNumber} bill {totalBilled}, this one included; goods worth {receivedValue} have been received'**
  String invoiceWarningPoBilledBeyondReceipt(
    String totalBilled,
    String poNumber,
    String receivedValue,
  );

  /// No description provided for @invoiceWarningPoAmountVariancePoCurrencyUnknown.
  ///
  /// In en, this message translates to:
  /// **'Amount variance {variancePct} vs PO {poNumber}, which records no currency (invoice {invoiceAmount} vs PO {poTotal})'**
  String invoiceWarningPoAmountVariancePoCurrencyUnknown(
    String variancePct,
    String poNumber,
    String invoiceAmount,
    String poTotal,
  );

  /// No description provided for @invoiceWarningPoCurrencyMismatch.
  ///
  /// In en, this message translates to:
  /// **'Invoice is in {invoiceCurrency} but PO {poNumber} is in {poCurrency} — the amounts were not compared'**
  String invoiceWarningPoCurrencyMismatch(
    String invoiceCurrency,
    String poNumber,
    String poCurrency,
  );

  /// No description provided for @invoiceWarningPoCurrencyMismatchInvoiceCurrencyUnknown.
  ///
  /// In en, this message translates to:
  /// **'The invoice records no valid currency and the POs behind {poNumber} are in different currencies ({poCurrencies}) — the amounts were not compared'**
  String invoiceWarningPoCurrencyMismatchInvoiceCurrencyUnknown(
    String poNumber,
    String poCurrencies,
  );

  /// No description provided for @invoiceWarningPoCancelled.
  ///
  /// In en, this message translates to:
  /// **'PO {poNumber} is cancelled — the invoice was not matched against it'**
  String invoiceWarningPoCancelled(String poNumber);

  /// No description provided for @invoiceWarningPoNotIssued.
  ///
  /// In en, this message translates to:
  /// **'PO {poNumber} is not approved in the accounting system yet — the invoice was not matched against it'**
  String invoiceWarningPoNotIssued(String poNumber);

  /// No description provided for @invoiceWarningPoTotalUnverifiable.
  ///
  /// In en, this message translates to:
  /// **'The total of PO {poNumber} could not be confirmed from the accounting system on its last sync — the amounts were not compared'**
  String invoiceWarningPoTotalUnverifiable(String poNumber);

  /// No description provided for @invoiceWarningPoPartialReceipt.
  ///
  /// In en, this message translates to:
  /// **'Partial 3-way match — {matchType} match against PO {poNumber}, but only part of the ordered quantity has been received'**
  String invoiceWarningPoPartialReceipt(String matchType, String poNumber);

  /// No description provided for @invoiceWarningPoOverReceipt.
  ///
  /// In en, this message translates to:
  /// **'Over-receipt: {receivedQuantity} received against {orderedQuantity} ordered (+{excessQuantity}) on PO {poNumber}'**
  String invoiceWarningPoOverReceipt(
    String receivedQuantity,
    String orderedQuantity,
    String excessQuantity,
    String poNumber,
  );

  /// No description provided for @invoiceWarningPoOverReceiptUnquantified.
  ///
  /// In en, this message translates to:
  /// **'More goods received than ordered on PO {poNumber}'**
  String invoiceWarningPoOverReceiptUnquantified(String poNumber);

  /// No description provided for @invoiceWarningQualityInspectionFailed.
  ///
  /// In en, this message translates to:
  /// **'Failed quality inspection for PO {poNumber}'**
  String invoiceWarningQualityInspectionFailed(String poNumber);

  /// No description provided for @invoiceWarningQualityInspectionFailedNotes.
  ///
  /// In en, this message translates to:
  /// **'Failed quality inspection for PO {poNumber}: {notes}'**
  String invoiceWarningQualityInspectionFailedNotes(
    String poNumber,
    String notes,
  );

  /// No description provided for @invoiceWarningQualityInspectionMissing.
  ///
  /// In en, this message translates to:
  /// **'Quality inspection required but missing for PO {poNumber}'**
  String invoiceWarningQualityInspectionMissing(String poNumber);

  /// No description provided for @invoiceWarningQualityPartialAcceptance.
  ///
  /// In en, this message translates to:
  /// **'Partial acceptance: {acceptedQuantity} of the ordered quantity accepted on PO {poNumber}'**
  String invoiceWarningQualityPartialAcceptance(
    String acceptedQuantity,
    String poNumber,
  );

  /// No description provided for @invoiceWarningQualityPartialAcceptanceUnquantified.
  ///
  /// In en, this message translates to:
  /// **'Partial quality acceptance on inspection for PO {poNumber}'**
  String invoiceWarningQualityPartialAcceptanceUnquantified(String poNumber);

  /// No description provided for @invoiceWarningRecurringVarianceOver.
  ///
  /// In en, this message translates to:
  /// **'Amount {amount} is {deltaPct} over the recurring template “{templateName}” expected amount {expectedAmount}'**
  String invoiceWarningRecurringVarianceOver(
    String amount,
    String deltaPct,
    String templateName,
    String expectedAmount,
  );

  /// No description provided for @invoiceWarningRecurringVarianceUnder.
  ///
  /// In en, this message translates to:
  /// **'Amount {amount} is {deltaPct} under the recurring template “{templateName}” expected amount {expectedAmount}'**
  String invoiceWarningRecurringVarianceUnder(
    String amount,
    String deltaPct,
    String templateName,
    String expectedAmount,
  );

  /// No description provided for @invoiceWarningContractExpired.
  ///
  /// In en, this message translates to:
  /// **'Invoice dated {invoiceDate} is after contract {contractNumber} expired ({endDate})'**
  String invoiceWarningContractExpired(
    String invoiceDate,
    String contractNumber,
    String endDate,
  );

  /// No description provided for @invoiceWarningContractNotStarted.
  ///
  /// In en, this message translates to:
  /// **'Invoice dated {invoiceDate} predates contract {contractNumber} start ({startDate})'**
  String invoiceWarningContractNotStarted(
    String invoiceDate,
    String contractNumber,
    String startDate,
  );

  /// No description provided for @invoiceWarningContractTerminated.
  ///
  /// In en, this message translates to:
  /// **'Spend recorded against terminated contract {contractNumber}'**
  String invoiceWarningContractTerminated(String contractNumber);

  /// No description provided for @invoiceWarningContractCancelled.
  ///
  /// In en, this message translates to:
  /// **'Spend recorded against cancelled contract {contractNumber}'**
  String invoiceWarningContractCancelled(String contractNumber);

  /// No description provided for @invoiceWarningContractVendorMismatch.
  ///
  /// In en, this message translates to:
  /// **'Invoice vendor does not match contract {contractNumber} vendor'**
  String invoiceWarningContractVendorMismatch(String contractNumber);

  /// No description provided for @invoiceWarningContractSpendLimitExceeded.
  ///
  /// In en, this message translates to:
  /// **'Cumulative spend {cumulativeSpend} exceeds contract {contractNumber} limit {spendLimit}'**
  String invoiceWarningContractSpendLimitExceeded(
    String cumulativeSpend,
    String contractNumber,
    String spendLimit,
  );

  /// No description provided for @invoiceWarningContractSpendLimitExceededNotToExceed.
  ///
  /// In en, this message translates to:
  /// **'Cumulative spend {cumulativeSpend} exceeds contract {contractNumber} limit {spendLimit} (not-to-exceed)'**
  String invoiceWarningContractSpendLimitExceededNotToExceed(
    String cumulativeSpend,
    String contractNumber,
    String spendLimit,
  );

  /// No description provided for @invoiceWarningContractCurrencyMismatch.
  ///
  /// In en, this message translates to:
  /// **'Invoice is in {invoiceCurrency} but contract {contractNumber} is in {contractCurrency} — its spend limit was not checked'**
  String invoiceWarningContractCurrencyMismatch(
    String invoiceCurrency,
    String contractNumber,
    String contractCurrency,
  );

  /// No description provided for @invoiceWarningContractCurrencyMismatchInvoiceCurrencyUnknown.
  ///
  /// In en, this message translates to:
  /// **'The invoice records no valid currency, so the spend limit in {contractCurrency} of contract {contractNumber} was not checked'**
  String invoiceWarningContractCurrencyMismatchInvoiceCurrencyUnknown(
    String contractNumber,
    String contractCurrency,
  );

  /// No description provided for @invoiceWarningContractGlNotAllowed.
  ///
  /// In en, this message translates to:
  /// **'GL account {glAccount} is outside contract {contractNumber} allowed accounts'**
  String invoiceWarningContractGlNotAllowed(
    String glAccount,
    String contractNumber,
  );

  /// No description provided for @invoiceWarningLateFeeOnTimePayment.
  ///
  /// In en, this message translates to:
  /// **'{item} ({amount}) looks like a late or finance charge, but this vendor\'s previous invoice {previousInvoiceNumber} was paid on {paidOn} (due {dueDate})'**
  String invoiceWarningLateFeeOnTimePayment(
    String item,
    String amount,
    String previousInvoiceNumber,
    String paidOn,
    String dueDate,
  );

  /// No description provided for @invoiceWarningChargeNotInContract.
  ///
  /// In en, this message translates to:
  /// **'{item} ({amount}) matches no line item or allowed charge in contract {contractNumber}'**
  String invoiceWarningChargeNotInContract(
    String item,
    String amount,
    String contractNumber,
  );

  /// No description provided for @invoiceWarningSelfCorrectionTotalReconciliation.
  ///
  /// In en, this message translates to:
  /// **'Amounts don\'t add up: subtotal ({subtotal}) + tax ({tax}) + shipping ({shipping}) − discount ({discount}) = {expected}, but total is {amount}.'**
  String invoiceWarningSelfCorrectionTotalReconciliation(
    String subtotal,
    String tax,
    String shipping,
    String discount,
    String expected,
    String amount,
  );

  /// No description provided for @invoiceWarningSelfCorrectionDateOrdering.
  ///
  /// In en, this message translates to:
  /// **'Due date ({dueDate}) is before invoice date ({invoiceDate}).'**
  String invoiceWarningSelfCorrectionDateOrdering(
    String dueDate,
    String invoiceDate,
  );

  /// No description provided for @invoiceWarningItemisedShippingDropped.
  ///
  /// In en, this message translates to:
  /// **'Shipping of {shipping} is already line {lineNumber} of this invoice, so it was not counted again as header shipping. Check the total against the document.'**
  String invoiceWarningItemisedShippingDropped(
    String shipping,
    String lineNumber,
  );

  /// No description provided for @invoiceWarningSelfCorrectionLineItemsSum.
  ///
  /// In en, this message translates to:
  /// **'Line items total ({lineItemsTotal}) doesn\'t match invoice amount ({amount}).'**
  String invoiceWarningSelfCorrectionLineItemsSum(
    String lineItemsTotal,
    String amount,
  );

  /// No description provided for @invoiceWarningSelfCorrectionCurrencyConflict.
  ///
  /// In en, this message translates to:
  /// **'Amounts are printed in {printedCurrency}, but the invoice currency reads {fieldCurrency}. The amounts were left blank — enter them from the document.'**
  String invoiceWarningSelfCorrectionCurrencyConflict(
    String printedCurrency,
    String fieldCurrency,
  );

  /// No description provided for @invoiceWarningSelfCorrectionCurrencyMixed.
  ///
  /// In en, this message translates to:
  /// **'Amounts are printed in more than one currency ({printedCurrencies}). The amounts were left blank — enter them from the document.'**
  String invoiceWarningSelfCorrectionCurrencyMixed(String printedCurrencies);

  /// No description provided for @invoiceWarningSelfCorrectionLineItemMath.
  ///
  /// In en, this message translates to:
  /// **'Line {lineNumber}: {quantity} × {unitPrice} = {expected}, but total is {total}.'**
  String invoiceWarningSelfCorrectionLineItemMath(
    String lineNumber,
    String quantity,
    String unitPrice,
    String expected,
    String total,
  );

  /// No description provided for @invoiceWarningGlCodesNotInChart.
  ///
  /// In en, this message translates to:
  /// **'GL code(s) not in the active chart of accounts, left uncoded: {codes}'**
  String invoiceWarningGlCodesNotInChart(String codes);

  /// No description provided for @invoiceWarningGlCodeStalePrior.
  ///
  /// In en, this message translates to:
  /// **'Cached vendor GL code “{code}” is no longer in the active chart of accounts.'**
  String invoiceWarningGlCodeStalePrior(String code);

  /// No description provided for @invoicePoMatchIssuePoNotFound.
  ///
  /// In en, this message translates to:
  /// **'PO {poNumber} not found'**
  String invoicePoMatchIssuePoNotFound(String poNumber);

  /// No description provided for @invoicePoMatchIssueCurrencyMismatch.
  ///
  /// In en, this message translates to:
  /// **'Currency mismatch: invoice in {invoiceCurrency}, PO in {poCurrency} — amounts not compared'**
  String invoicePoMatchIssueCurrencyMismatch(
    String invoiceCurrency,
    String poCurrency,
  );

  /// No description provided for @invoicePoMatchIssueCurrencyMismatchInvoiceCurrencyUnknown.
  ///
  /// In en, this message translates to:
  /// **'Currency mismatch: invoice records no valid currency, POs in {poCurrencies} — amounts not compared'**
  String invoicePoMatchIssueCurrencyMismatchInvoiceCurrencyUnknown(
    String poCurrencies,
  );

  /// No description provided for @invoicePoMatchIssuePoCancelled.
  ///
  /// In en, this message translates to:
  /// **'PO is cancelled — amounts not compared'**
  String get invoicePoMatchIssuePoCancelled;

  /// No description provided for @invoicePoMatchIssuePoNotIssued.
  ///
  /// In en, this message translates to:
  /// **'PO not approved in the accounting system yet — amounts not compared'**
  String get invoicePoMatchIssuePoNotIssued;

  /// No description provided for @invoicePoMatchIssuePoTotalUnverifiable.
  ///
  /// In en, this message translates to:
  /// **'PO total not confirmed by the accounting system on its last sync — amounts not compared'**
  String get invoicePoMatchIssuePoTotalUnverifiable;

  /// No description provided for @invoicePoMatchIssueAmountMismatch.
  ///
  /// In en, this message translates to:
  /// **'Amount mismatch: invoice {invoiceAmount} vs PO {poTotal} ({variancePct})'**
  String invoicePoMatchIssueAmountMismatch(
    String invoiceAmount,
    String poTotal,
    String variancePct,
  );

  /// No description provided for @invoicePoMatchIssueAmountMismatchPoCurrencyUnknown.
  ///
  /// In en, this message translates to:
  /// **'Amount mismatch: invoice {invoiceAmount} vs PO {poTotal} ({variancePct})'**
  String invoicePoMatchIssueAmountMismatchPoCurrencyUnknown(
    String invoiceAmount,
    String poTotal,
    String variancePct,
  );

  /// No description provided for @invoicePoMatchIssueAmountMismatchCurrencyUnknown.
  ///
  /// In en, this message translates to:
  /// **'Amount mismatch: invoice {invoiceAmount} vs PO {poTotal} ({variancePct})'**
  String invoicePoMatchIssueAmountMismatchCurrencyUnknown(
    String invoiceAmount,
    String poTotal,
    String variancePct,
  );

  /// No description provided for @invoicePoMatchIssuePartialReceipt.
  ///
  /// In en, this message translates to:
  /// **'Partial receipt: {receivedPct} of ordered quantity received'**
  String invoicePoMatchIssuePartialReceipt(String receivedPct);

  /// No description provided for @invoicePoMatchIssueOverReceipt.
  ///
  /// In en, this message translates to:
  /// **'Over-receipt: {receivedQuantity} received against {orderedQuantity} ordered (+{excessQuantity})'**
  String invoicePoMatchIssueOverReceipt(
    String receivedQuantity,
    String orderedQuantity,
    String excessQuantity,
  );

  /// No description provided for @invoicePoMatchIssueInspectionFailed.
  ///
  /// In en, this message translates to:
  /// **'Failed quality inspection'**
  String get invoicePoMatchIssueInspectionFailed;

  /// No description provided for @invoicePoMatchIssueInspectionFailedNotes.
  ///
  /// In en, this message translates to:
  /// **'Failed quality inspection: {notes}'**
  String invoicePoMatchIssueInspectionFailedNotes(String notes);

  /// No description provided for @invoicePoMatchIssuePartialAcceptance.
  ///
  /// In en, this message translates to:
  /// **'Partial acceptance: {acceptedQuantity} of ordered quantity accepted'**
  String invoicePoMatchIssuePartialAcceptance(String acceptedQuantity);

  /// No description provided for @invoicePoMatchIssuePartialAcceptanceUnquantified.
  ///
  /// In en, this message translates to:
  /// **'Partial acceptance: part of ordered quantity accepted'**
  String get invoicePoMatchIssuePartialAcceptanceUnquantified;

  /// No description provided for @invoicePoMatchIssueInspectionRequiredMissing.
  ///
  /// In en, this message translates to:
  /// **'Quality inspection required but missing'**
  String get invoicePoMatchIssueInspectionRequiredMissing;

  /// No description provided for @exceptionDescriptionMissingDataAfterExtraction.
  ///
  /// In en, this message translates to:
  /// **'Required fields missing after extraction'**
  String get exceptionDescriptionMissingDataAfterExtraction;

  /// No description provided for @exceptionDescriptionPriceVarianceFindings.
  ///
  /// In en, this message translates to:
  /// **'Line-item price variance vs vendor history on {count, plural, one {{count} line} other {{count} lines}}'**
  String exceptionDescriptionPriceVarianceFindings(int count);

  /// No description provided for @exceptionDescriptionContractNoncompliantFindings.
  ///
  /// In en, this message translates to:
  /// **'{count, plural, one {{count} contract-compliance finding} other {{count} contract-compliance findings}}'**
  String exceptionDescriptionContractNoncompliantFindings(int count);

  /// No description provided for @exceptionDescriptionBillingDriftFindings.
  ///
  /// In en, this message translates to:
  /// **'{count, plural, one {{count} billing-drift finding} other {{count} billing-drift findings}}'**
  String exceptionDescriptionBillingDriftFindings(int count);

  /// No description provided for @exceptionDescriptionErpPaidUnrecordedBlockingException.
  ///
  /// In en, this message translates to:
  /// **'{erp} reports this bill paid, but FeohLedger couldn\'t record that payment because another exception on this invoice is blocking payment. Clear that exception and FeohLedger records the payment automatically.'**
  String exceptionDescriptionErpPaidUnrecordedBlockingException(String erp);

  /// No description provided for @exceptionDescriptionErpPaidUnrecordedBlockingExceptionUnnamed.
  ///
  /// In en, this message translates to:
  /// **'Your accounting system reports this bill paid, but FeohLedger couldn\'t record that payment because another exception on this invoice is blocking payment. Clear that exception and FeohLedger records the payment automatically.'**
  String get exceptionDescriptionErpPaidUnrecordedBlockingExceptionUnnamed;

  /// No description provided for @exceptionDescriptionErpPaidUnrecordedInRun.
  ///
  /// In en, this message translates to:
  /// **'{erp} reports this bill paid, but FeohLedger couldn\'t record that payment because the invoice is also in a FeohLedger payment run, so the supplier could be paid twice. Take it out of the run or cancel the run, then record the accounting system\'s payment from this exception.'**
  String exceptionDescriptionErpPaidUnrecordedInRun(String erp);

  /// No description provided for @exceptionDescriptionErpPaidUnrecordedInRunUnnamed.
  ///
  /// In en, this message translates to:
  /// **'Your accounting system reports this bill paid, but FeohLedger couldn\'t record that payment because the invoice is also in a FeohLedger payment run, so the supplier could be paid twice. Take it out of the run or cancel the run, then record the accounting system\'s payment from this exception.'**
  String get exceptionDescriptionErpPaidUnrecordedInRunUnnamed;

  /// No description provided for @exceptionDescriptionErpPaidUnrecordedPaymentLive.
  ///
  /// In en, this message translates to:
  /// **'{erp} reports this bill paid, but FeohLedger couldn\'t record that payment because FeohLedger has its own payment in progress for this invoice, so the supplier could be paid twice. Void that payment if the accounting system\'s payment is the real one, then record the accounting system\'s payment from this exception.'**
  String exceptionDescriptionErpPaidUnrecordedPaymentLive(String erp);

  /// No description provided for @exceptionDescriptionErpPaidUnrecordedPaymentLiveUnnamed.
  ///
  /// In en, this message translates to:
  /// **'Your accounting system reports this bill paid, but FeohLedger couldn\'t record that payment because FeohLedger has its own payment in progress for this invoice, so the supplier could be paid twice. Void that payment if the accounting system\'s payment is the real one, then record the accounting system\'s payment from this exception.'**
  String get exceptionDescriptionErpPaidUnrecordedPaymentLiveUnnamed;

  /// No description provided for @exceptionDescriptionErpPaidUnrecordedCardLive.
  ///
  /// In en, this message translates to:
  /// **'{erp} reports this bill paid, but FeohLedger couldn\'t record that payment because a virtual card is still live for this invoice, so the supplier could be paid twice. Cancel the card, then record the accounting system\'s payment from this exception.'**
  String exceptionDescriptionErpPaidUnrecordedCardLive(String erp);

  /// No description provided for @exceptionDescriptionErpPaidUnrecordedCardLiveUnnamed.
  ///
  /// In en, this message translates to:
  /// **'Your accounting system reports this bill paid, but FeohLedger couldn\'t record that payment because a virtual card is still live for this invoice, so the supplier could be paid twice. Cancel the card, then record the accounting system\'s payment from this exception.'**
  String get exceptionDescriptionErpPaidUnrecordedCardLiveUnnamed;

  /// No description provided for @exceptionDescriptionErpPaidUnrecordedCreditConflict.
  ///
  /// In en, this message translates to:
  /// **'{erp} reports this bill paid, but FeohLedger couldn\'t record that payment because an applied credit memo no longer matches this invoice\'s supplier or currency, so the amount owed can\'t be stated. Correct the credit memo, then record the accounting system\'s payment from this exception.'**
  String exceptionDescriptionErpPaidUnrecordedCreditConflict(String erp);

  /// No description provided for @exceptionDescriptionErpPaidUnrecordedCreditConflictUnnamed.
  ///
  /// In en, this message translates to:
  /// **'Your accounting system reports this bill paid, but FeohLedger couldn\'t record that payment because an applied credit memo no longer matches this invoice\'s supplier or currency, so the amount owed can\'t be stated. Correct the credit memo, then record the accounting system\'s payment from this exception.'**
  String get exceptionDescriptionErpPaidUnrecordedCreditConflictUnnamed;

  /// No description provided for @exceptionDescriptionErpPaidUnrecordedNothingToPay.
  ///
  /// In en, this message translates to:
  /// **'{erp} reports this bill paid, but FeohLedger couldn\'t record that payment because credit memos already cover the whole invoice, so there is no payment to record. Check the bill in the accounting system, then resolve this exception.'**
  String exceptionDescriptionErpPaidUnrecordedNothingToPay(String erp);

  /// No description provided for @exceptionDescriptionErpPaidUnrecordedNothingToPayUnnamed.
  ///
  /// In en, this message translates to:
  /// **'Your accounting system reports this bill paid, but FeohLedger couldn\'t record that payment because credit memos already cover the whole invoice, so there is no payment to record. Check the bill in the accounting system, then resolve this exception.'**
  String get exceptionDescriptionErpPaidUnrecordedNothingToPayUnnamed;

  /// No description provided for @exceptionDescriptionErpPaidUnrecordedNotPayable.
  ///
  /// In en, this message translates to:
  /// **'{erp} reports this bill paid, but FeohLedger couldn\'t record that payment because the invoice is not at a status that can be marked paid. Check the invoice, then record the accounting system\'s payment from this exception or resolve it.'**
  String exceptionDescriptionErpPaidUnrecordedNotPayable(String erp);

  /// No description provided for @exceptionDescriptionErpPaidUnrecordedNotPayableUnnamed.
  ///
  /// In en, this message translates to:
  /// **'Your accounting system reports this bill paid, but FeohLedger couldn\'t record that payment because the invoice is not at a status that can be marked paid. Check the invoice, then record the accounting system\'s payment from this exception or resolve it.'**
  String get exceptionDescriptionErpPaidUnrecordedNotPayableUnnamed;

  /// No description provided for @exceptionDescriptionErpPaidUnrecordedAmountMismatch.
  ///
  /// In en, this message translates to:
  /// **'{erp} reports this bill paid, but FeohLedger couldn\'t record that payment because the amount it shows paid is not what this invoice owes in FeohLedger, after credit memos and any early-payment discount. Check the bill and the invoice, correct the one that is wrong, then record the accounting system\'s payment from this exception or resolve it.'**
  String exceptionDescriptionErpPaidUnrecordedAmountMismatch(String erp);

  /// No description provided for @exceptionDescriptionErpPaidUnrecordedAmountMismatchUnnamed.
  ///
  /// In en, this message translates to:
  /// **'Your accounting system reports this bill paid, but FeohLedger couldn\'t record that payment because the amount it shows paid is not what this invoice owes in FeohLedger, after credit memos and any early-payment discount. Check the bill and the invoice, correct the one that is wrong, then record the accounting system\'s payment from this exception or resolve it.'**
  String get exceptionDescriptionErpPaidUnrecordedAmountMismatchUnnamed;

  /// No description provided for @exceptionDescriptionErpPaidUnrecordedOther.
  ///
  /// In en, this message translates to:
  /// **'{erp} reports this bill paid, but FeohLedger couldn\'t record that payment because FeohLedger refused to record it. Check the invoice, then record the accounting system\'s payment from this exception or resolve it.'**
  String exceptionDescriptionErpPaidUnrecordedOther(String erp);

  /// No description provided for @exceptionDescriptionErpPaidUnrecordedOtherUnnamed.
  ///
  /// In en, this message translates to:
  /// **'Your accounting system reports this bill paid, but FeohLedger couldn\'t record that payment because FeohLedger refused to record it. Check the invoice, then record the accounting system\'s payment from this exception or resolve it.'**
  String get exceptionDescriptionErpPaidUnrecordedOtherUnnamed;

  /// No description provided for @exceptionDescriptionErpPaidWithdrawn.
  ///
  /// In en, this message translates to:
  /// **'{erp} reported this bill paid, but no longer shows it paid. FeohLedger did not record that payment. Check the bill in the accounting system: if it is still owed, resolve this exception and pay it as usual.'**
  String exceptionDescriptionErpPaidWithdrawn(String erp);

  /// No description provided for @exceptionDescriptionErpPaidWithdrawnUnnamed.
  ///
  /// In en, this message translates to:
  /// **'Your accounting system reported this bill paid, but no longer shows it paid. FeohLedger did not record that payment. Check the bill in the accounting system: if it is still owed, resolve this exception and pay it as usual.'**
  String get exceptionDescriptionErpPaidWithdrawnUnnamed;

  /// No description provided for @exceptionDescriptionErpPaidRetryFailed.
  ///
  /// In en, this message translates to:
  /// **'{erp} reports this bill paid, but FeohLedger couldn\'t record that payment automatically. Check the details, then record the accounting system\'s payment from this exception.'**
  String exceptionDescriptionErpPaidRetryFailed(String erp);

  /// No description provided for @exceptionDescriptionErpPaidRetryFailedUnnamed.
  ///
  /// In en, this message translates to:
  /// **'Your accounting system reports this bill paid, but FeohLedger couldn\'t record that payment automatically. Check the details, then record the accounting system\'s payment from this exception.'**
  String get exceptionDescriptionErpPaidRetryFailedUnnamed;

  /// No description provided for @exceptionDescriptionErpSettledShort.
  ///
  /// In en, this message translates to:
  /// **'{erp} reports this bill paid, but FeohLedger\'s own payment for it settled for less than AP authorized, so the invoice is held at Payment scheduled. Open the payment and either accept the settled amount or void the payment.'**
  String exceptionDescriptionErpSettledShort(String erp);

  /// No description provided for @exceptionDescriptionErpSettledShortUnnamed.
  ///
  /// In en, this message translates to:
  /// **'Your accounting system reports this bill paid, but FeohLedger\'s own payment for it settled for less than AP authorized, so the invoice is held at Payment scheduled. Open the payment and either accept the settled amount or void the payment.'**
  String get exceptionDescriptionErpSettledShortUnnamed;

  /// No description provided for @exceptionDescriptionErpVoidedAfterPost.
  ///
  /// In en, this message translates to:
  /// **'{erp} reports this bill voided or cancelled, but FeohLedger had already sent it on for payment, so it was not cancelled here. Check whether a payment is on its way to the supplier, and stop or recover it if the bill is really void.'**
  String exceptionDescriptionErpVoidedAfterPost(String erp);

  /// No description provided for @exceptionDescriptionErpVoidedAfterPostUnnamed.
  ///
  /// In en, this message translates to:
  /// **'Your accounting system reports this bill voided or cancelled, but FeohLedger had already sent it on for payment, so it was not cancelled here. Check whether a payment is on its way to the supplier, and stop or recover it if the bill is really void.'**
  String get exceptionDescriptionErpVoidedAfterPostUnnamed;

  /// No description provided for @exceptionDescriptionErpVoidOutcomeUnknown.
  ///
  /// In en, this message translates to:
  /// **'{erp} may have voided this bill: FeohLedger started a void there but does not know how it ended. Check the bill there before this invoice is paid. If it is void, void the bill again from this invoice to finish here; then resolve this exception.'**
  String exceptionDescriptionErpVoidOutcomeUnknown(String erp);

  /// No description provided for @exceptionDescriptionErpVoidOutcomeUnknownUnnamed.
  ///
  /// In en, this message translates to:
  /// **'Your accounting system may have voided this bill: FeohLedger started a void there but does not know how it ended. Check the bill there before this invoice is paid. If it is void, void the bill again from this invoice to finish here; then resolve this exception.'**
  String get exceptionDescriptionErpVoidOutcomeUnknownUnnamed;

  /// No description provided for @exceptionDescriptionErpVoidOrphanedOutcomeUnknown.
  ///
  /// In en, this message translates to:
  /// **'{erp} may have voided this bill: FeohLedger sent a void there but does not know how it ended, and this invoice moved on here before the void could be recorded. Check the bill there before this invoice is paid, then resolve this exception once you know whether the bill stands or is void.'**
  String exceptionDescriptionErpVoidOrphanedOutcomeUnknown(String erp);

  /// No description provided for @exceptionDescriptionErpVoidOrphanedOutcomeUnknownUnnamed.
  ///
  /// In en, this message translates to:
  /// **'Your accounting system may have voided this bill: FeohLedger sent a void there but does not know how it ended, and this invoice moved on here before the void could be recorded. Check the bill there before this invoice is paid, then resolve this exception once you know whether the bill stands or is void.'**
  String get exceptionDescriptionErpVoidOrphanedOutcomeUnknownUnnamed;

  /// No description provided for @exceptionDescriptionErpCreditSettlement.
  ///
  /// In en, this message translates to:
  /// **'The accounting system shows this bill settled, at least in part by a vendor credit applied there. FeohLedger will not pay it until someone confirms what is still owed.'**
  String get exceptionDescriptionErpCreditSettlement;

  /// No description provided for @exceptionDescriptionErpSettledNoPayment.
  ///
  /// In en, this message translates to:
  /// **'The accounting system shows nothing owing on this bill, but no payment against it: a credit was applied or the balance written off there. FeohLedger will not pay it until someone confirms what is still owed.'**
  String get exceptionDescriptionErpSettledNoPayment;

  /// No description provided for @exceptionDescriptionErpPaidWhileScheduled.
  ///
  /// In en, this message translates to:
  /// **'The accounting system shows this bill paid by a payment FeohLedger did not make, while a FeohLedger payment is scheduled for it. Stop or void one of them before both reach the supplier.'**
  String get exceptionDescriptionErpPaidWhileScheduled;

  /// No description provided for @exceptionDescriptionErpPaidWhilePaymentInFlight.
  ///
  /// In en, this message translates to:
  /// **'The accounting system shows this bill paid while FeohLedger\'s payment for it has not completed. Confirm whether that entry is FeohLedger\'s payment or a second one before voiding anything.'**
  String get exceptionDescriptionErpPaidWhilePaymentInFlight;

  /// No description provided for @exceptionDescriptionErpPaidTwice.
  ///
  /// In en, this message translates to:
  /// **'FeohLedger paid this invoice, and the accounting system shows the bill also paid by a payment FeohLedger did not make — the supplier may have been paid twice. Recover one of the payments.'**
  String get exceptionDescriptionErpPaidTwice;

  /// No description provided for @exceptionDescriptionErpPartlyPaidOutside.
  ///
  /// In en, this message translates to:
  /// **'The accounting system shows part of this bill paid or credited outside FeohLedger; a FeohLedger payment for the full amount would overpay it. Reconcile what is still owed before paying.'**
  String get exceptionDescriptionErpPartlyPaidOutside;

  /// No description provided for @exceptionDescriptionErpRecordedPaymentWithdrawn.
  ///
  /// In en, this message translates to:
  /// **'The accounting system reported this bill paid, and FeohLedger recorded that payment, but the accounting system no longer shows it paid (the payment was deleted or voided there). Confirm whether it is still owed.'**
  String get exceptionDescriptionErpRecordedPaymentWithdrawn;

  /// No description provided for @exceptionDescriptionErpBillDeletedBlocking.
  ///
  /// In en, this message translates to:
  /// **'The bill this invoice was posted as has been deleted or voided in the accounting system; FeohLedger will not pay it until someone confirms it is still owed.'**
  String get exceptionDescriptionErpBillDeletedBlocking;

  /// No description provided for @exceptionDescriptionErpBillDeleted.
  ///
  /// In en, this message translates to:
  /// **'The bill this invoice was posted as has been deleted or voided in the accounting system. Confirm the books still agree.'**
  String get exceptionDescriptionErpBillDeleted;

  /// No description provided for @exceptionDescriptionErpBillUnlinkedNoDocument.
  ///
  /// In en, this message translates to:
  /// **'FeohLedger cannot check this invoice\'s bill in the accounting system, because the accounting system did not say which bill it created when the invoice was posted, so it will not pay it. Confirm in the accounting system whether it is still owed, then record it as paid outside FeohLedger or re-post it.'**
  String get exceptionDescriptionErpBillUnlinkedNoDocument;

  /// No description provided for @exceptionDescriptionErpBillUnlinkedNoCompany.
  ///
  /// In en, this message translates to:
  /// **'FeohLedger cannot check this invoice\'s bill in the accounting system, because the posting did not record which accounting system company it went to, so it will not pay it. Confirm in the accounting system whether it is still owed, then record it as paid outside FeohLedger or re-post it.'**
  String get exceptionDescriptionErpBillUnlinkedNoCompany;

  /// No description provided for @exceptionDescriptionErpBillUnlinkedOtherCompany.
  ///
  /// In en, this message translates to:
  /// **'FeohLedger cannot check this invoice\'s bill in the accounting system, because it was posted to a different accounting system company than the one now connected, so it will not pay it. Confirm in the accounting system whether it is still owed, then record it as paid outside FeohLedger or re-post it.'**
  String get exceptionDescriptionErpBillUnlinkedOtherCompany;

  /// No description provided for @exceptionDescriptionErpBillRecordDeleted.
  ///
  /// In en, this message translates to:
  /// **'FeohLedger cannot check this invoice\'s bill, because the link to it was deleted with a disconnected accounting system company\'s data. Confirm in that company whether the bill was already paid, then resolve this to let FeohLedger pay it.'**
  String get exceptionDescriptionErpBillRecordDeleted;

  /// No description provided for @exceptionDescriptionErpDispatchStoppedPaid.
  ///
  /// In en, this message translates to:
  /// **'FeohLedger was about to pay this invoice, but the accounting system shows its bill already paid. It was stopped before any money moved. Confirm what is still owed before paying it; if a virtual card was already issued for this invoice, cancel it.'**
  String get exceptionDescriptionErpDispatchStoppedPaid;

  /// No description provided for @exceptionDescriptionErpDispatchStoppedPartiallyPaid.
  ///
  /// In en, this message translates to:
  /// **'FeohLedger was about to pay this invoice, but the accounting system shows its bill partly paid. It was stopped before any money moved. Confirm what is still owed before paying it; if a virtual card was already issued for this invoice, cancel it.'**
  String get exceptionDescriptionErpDispatchStoppedPartiallyPaid;

  /// No description provided for @exceptionDescriptionErpDispatchStoppedDeleted.
  ///
  /// In en, this message translates to:
  /// **'FeohLedger was about to pay this invoice, but the accounting system shows its bill deleted or voided. It was stopped before any money moved. Confirm what is still owed before paying it; if a virtual card was already issued for this invoice, cancel it.'**
  String get exceptionDescriptionErpDispatchStoppedDeleted;

  /// No description provided for @exceptionDescriptionErpDispatchStoppedUnconfirmed.
  ///
  /// In en, this message translates to:
  /// **'FeohLedger was about to pay this invoice, but the accounting system could not confirm its bill is still open and unpaid. It was stopped before any money moved. Confirm what is still owed before paying it; if a virtual card was already issued for this invoice, cancel it.'**
  String get exceptionDescriptionErpDispatchStoppedUnconfirmed;

  /// No description provided for @exceptionDescriptionErpReportedPaymentVoided.
  ///
  /// In en, this message translates to:
  /// **'A payment the accounting system reported was voided in FeohLedger, but the accounting system may still show the bill paid. FeohLedger will not pay it again until someone confirms the accounting system\'s payment is undone.'**
  String get exceptionDescriptionErpReportedPaymentVoided;

  /// No description provided for @exceptionDescriptionErpPaymentWritebackFailed.
  ///
  /// In en, this message translates to:
  /// **'{erp} did not record this invoice\'s payment, so the bill still shows as unpaid there although the money was paid. Resolve what stopped it, then use “Retry recording in accounting system” on the payment\'s run in Payments.'**
  String exceptionDescriptionErpPaymentWritebackFailed(String erp);

  /// No description provided for @exceptionDescriptionErpPaymentWritebackFailedUnnamed.
  ///
  /// In en, this message translates to:
  /// **'Your accounting system did not record this invoice\'s payment, so the bill still shows as unpaid there although the money was paid. Resolve what stopped it, then use “Retry recording in accounting system” on the payment\'s run in Payments.'**
  String get exceptionDescriptionErpPaymentWritebackFailedUnnamed;

  /// No description provided for @exceptionDescriptionErpPaymentWritebackUnconfirmed.
  ///
  /// In en, this message translates to:
  /// **'{erp} may already show this invoice\'s payment: FeohLedger sent it but could not confirm it was recorded. Check the bill for a payment referenced “{marker}” before recording one.'**
  String exceptionDescriptionErpPaymentWritebackUnconfirmed(
    String erp,
    String marker,
  );

  /// No description provided for @exceptionDescriptionErpPaymentWritebackUnconfirmedUnnamed.
  ///
  /// In en, this message translates to:
  /// **'Your accounting system may already show this invoice\'s payment: FeohLedger sent it but could not confirm it was recorded. Check the bill for a payment referenced “{marker}” before recording one.'**
  String exceptionDescriptionErpPaymentWritebackUnconfirmedUnnamed(
    String marker,
  );

  /// No description provided for @exceptionDescriptionErpPaymentWritebackBalanceOpen.
  ///
  /// In en, this message translates to:
  /// **'{erp} recorded this invoice\'s payment, but the bill still shows {amount} open there (a discount or credit taken in FeohLedger). Close the difference in the accounting system.'**
  String exceptionDescriptionErpPaymentWritebackBalanceOpen(
    String erp,
    String amount,
  );

  /// No description provided for @exceptionDescriptionErpPaymentWritebackBalanceOpenUnnamed.
  ///
  /// In en, this message translates to:
  /// **'Your accounting system recorded this invoice\'s payment, but the bill still shows {amount} open there (a discount or credit taken in FeohLedger). Close the difference in the accounting system.'**
  String exceptionDescriptionErpPaymentWritebackBalanceOpenUnnamed(
    String amount,
  );

  /// No description provided for @exceptionDescriptionErpDiscountCreditPending.
  ///
  /// In en, this message translates to:
  /// **'{erp} recorded this invoice\'s payment, but the bill still shows {amount} open there. FeohLedger booked credit {credit} for the early-payment discount and will apply it, so don\'t book another.'**
  String exceptionDescriptionErpDiscountCreditPending(
    String erp,
    String amount,
    String credit,
  );

  /// No description provided for @exceptionDescriptionErpDiscountCreditPendingUnnamed.
  ///
  /// In en, this message translates to:
  /// **'Your accounting system recorded this invoice\'s payment, but the bill still shows {amount} open there. FeohLedger booked credit {credit} for the early-payment discount and will apply it, so don\'t book another.'**
  String exceptionDescriptionErpDiscountCreditPendingUnnamed(
    String amount,
    String credit,
  );

  /// No description provided for @exceptionDescriptionErpDiscountCreditPendingUnidentified.
  ///
  /// In en, this message translates to:
  /// **'{erp} recorded this invoice\'s payment, but the bill still shows {amount} open there. FeohLedger may have booked a credit for this discount, so check for “{marker}” before booking one.'**
  String exceptionDescriptionErpDiscountCreditPendingUnidentified(
    String erp,
    String amount,
    String marker,
  );

  /// No description provided for @exceptionDescriptionErpDiscountCreditPendingUnidentifiedUnnamed.
  ///
  /// In en, this message translates to:
  /// **'Your accounting system recorded this invoice\'s payment, but the bill still shows {amount} open there. FeohLedger may have booked a credit for this discount, so check for “{marker}” before booking one.'**
  String exceptionDescriptionErpDiscountCreditPendingUnidentifiedUnnamed(
    String amount,
    String marker,
  );

  /// No description provided for @exceptionDescriptionErpPaymentWritebackDeferred.
  ///
  /// In en, this message translates to:
  /// **'{erp} has not been told about payments made here: its credentials are paused until confirmed on Suspended settings. Those bills stay open there, so do not pay them there; FeohLedger records the payments once the credentials are confirmed.'**
  String exceptionDescriptionErpPaymentWritebackDeferred(String erp);

  /// No description provided for @exceptionDescriptionErpPaymentWritebackDeferredUnnamed.
  ///
  /// In en, this message translates to:
  /// **'Your accounting system has not been told about payments made here: its credentials are paused until confirmed on Suspended settings. Those bills stay open there, so do not pay them there; FeohLedger records the payments once the credentials are confirmed.'**
  String get exceptionDescriptionErpPaymentWritebackDeferredUnnamed;

  /// No description provided for @exceptionDescriptionErpPaymentVoidWritebackFailed.
  ///
  /// In en, this message translates to:
  /// **'{erp} still shows this bill paid by a payment that was voided in FeohLedger, because voiding it in the accounting system failed. Void that payment in the accounting system so the books agree.'**
  String exceptionDescriptionErpPaymentVoidWritebackFailed(String erp);

  /// No description provided for @exceptionDescriptionErpPaymentVoidWritebackFailedUnnamed.
  ///
  /// In en, this message translates to:
  /// **'Your accounting system still shows this bill paid by a payment that was voided in FeohLedger, because voiding it in the accounting system failed. Void that payment in the accounting system so the books agree.'**
  String get exceptionDescriptionErpPaymentVoidWritebackFailedUnnamed;

  /// No description provided for @exceptionDescriptionErpDiscountCreditStalled.
  ///
  /// In en, this message translates to:
  /// **'{erp} may hold an early-payment discount credit FeohLedger created for this invoice\'s payment that it could not apply or reverse automatically. Find the credit marked “FeohLedger discount” with this payment\'s id there, and apply or delete it so the discount is counted once.'**
  String exceptionDescriptionErpDiscountCreditStalled(String erp);

  /// No description provided for @exceptionDescriptionErpDiscountCreditStalledUnnamed.
  ///
  /// In en, this message translates to:
  /// **'Your accounting system may hold an early-payment discount credit FeohLedger created for this invoice\'s payment that it could not apply or reverse automatically. Find the credit marked “FeohLedger discount” with this payment\'s id there, and apply or delete it so the discount is counted once.'**
  String get exceptionDescriptionErpDiscountCreditStalledUnnamed;

  /// No description provided for @exceptionDescriptionErpSyncBackFailed.
  ///
  /// In en, this message translates to:
  /// **'This invoice\'s payment settled, but FeohLedger could not finish recording it, so the invoice has not moved to Paid although the money has gone. Nothing retries this automatically: use “Retry recording in accounting system” on the payment\'s run in Payments.'**
  String get exceptionDescriptionErpSyncBackFailed;

  /// No description provided for @exceptionDescriptionExtractionFailed.
  ///
  /// In en, this message translates to:
  /// **'Extraction failed: {errorClass}'**
  String exceptionDescriptionExtractionFailed(String errorClass);

  /// No description provided for @exceptionDescriptionPositivePayAlteredAmount.
  ///
  /// In en, this message translates to:
  /// **'Positive Pay return: check {checkNumber} altered amount'**
  String exceptionDescriptionPositivePayAlteredAmount(String checkNumber);

  /// No description provided for @exceptionDescriptionPositivePayNotOnFile.
  ///
  /// In en, this message translates to:
  /// **'Positive Pay return: check {checkNumber} not on issued file'**
  String exceptionDescriptionPositivePayNotOnFile(String checkNumber);

  /// No description provided for @exceptionDescriptionVendorBankChanged.
  ///
  /// In en, this message translates to:
  /// **'Vendor bank details changed; verify before payment.'**
  String get exceptionDescriptionVendorBankChanged;

  /// No description provided for @exceptionDescriptionPayeeChangedSincePaid.
  ///
  /// In en, this message translates to:
  /// **'Payee changed since this invoice was last paid; verify before paying again.'**
  String get exceptionDescriptionPayeeChangedSincePaid;

  /// No description provided for @exceptionDescriptionPayeeUnrecordedAfterMerge.
  ///
  /// In en, this message translates to:
  /// **'Vendor merged since this invoice was last paid, and that payment recorded no payee; verify before paying again.'**
  String get exceptionDescriptionPayeeUnrecordedAfterMerge;

  /// No description provided for @exceptionDescriptionApprovalChainConflict.
  ///
  /// In en, this message translates to:
  /// **'Approval chain cannot clear at {levels}: at least one named approver there is involved in creating this invoice, so segregation of duties refuses their approval, too few approvers are left to sign, and no escalation can substitute them. Reject it and have it entered again by someone who is not an approver there, and change the level in the workflow definition for future invoices.'**
  String exceptionDescriptionApprovalChainConflict(String levels);

  /// No description provided for @exceptionDescriptionApprovalChainCfoShortfall.
  ///
  /// In en, this message translates to:
  /// **'Approval chain cannot clear at {levels}: this invoice needs a CFO\'s approval, and too few of the approvers left to sign there are CFOs or have a CFO as their out-of-office delegate. No escalation can bring in enough. An approver named there can make a CFO who is free to approve this invoice their out-of-office delegate. Otherwise reject it, name a CFO at that level in the workflow definition, and have it entered again.'**
  String exceptionDescriptionApprovalChainCfoShortfall(String levels);

  /// No description provided for @exceptionDescriptionApprovalChainOpenLevelNoCfo.
  ///
  /// In en, this message translates to:
  /// **'Approval chain cannot clear at {levels}: this invoice needs a CFO\'s approval, and nobody active in this workspace has the CFO role. Give someone the CFO role; they can then approve it and the invoice moves on.'**
  String exceptionDescriptionApprovalChainOpenLevelNoCfo(String levels);

  /// No description provided for @exceptionDescriptionApprovalChainOpenLevelTooFewCfos.
  ///
  /// In en, this message translates to:
  /// **'Approval chain cannot clear at {levels}: each approval this invoice needs there has to come from a different CFO, and too few people in this workspace have the CFO role. Give the CFO role to more people who were not involved in this invoice; once enough of them have approved, the invoice moves on.'**
  String exceptionDescriptionApprovalChainOpenLevelTooFewCfos(String levels);

  /// No description provided for @exceptionDescriptionApprovalChainOpenLevelCfosRefused.
  ///
  /// In en, this message translates to:
  /// **'Approval chain cannot clear at {levels}: this invoice needs a CFO\'s approval, and too few CFOs in this workspace can give it. A CFO involved in this invoice, or who signs another level of its chain, cannot sign there. Give the CFO role to someone else who can; they can then approve it and the invoice moves on.'**
  String exceptionDescriptionApprovalChainOpenLevelCfosRefused(String levels);

  /// No description provided for @exceptionDescriptionComplianceHoldFindings.
  ///
  /// In en, this message translates to:
  /// **'Payment held for compliance review ({count, plural, one {{count} reason} other {{count} reasons}})'**
  String exceptionDescriptionComplianceHoldFindings(int count);

  /// No description provided for @exceptionDescriptionComplianceNoScreenableVendor.
  ///
  /// In en, this message translates to:
  /// **'No screenable vendor on the invoice'**
  String get exceptionDescriptionComplianceNoScreenableVendor;

  /// No description provided for @exceptionDescriptionComplianceProviderUnavailable.
  ///
  /// In en, this message translates to:
  /// **'Sanctions screening could not run: no adapter for the configured provider “{provider}”'**
  String exceptionDescriptionComplianceProviderUnavailable(String provider);

  /// No description provided for @exceptionDescriptionComplianceReviewRequired.
  ///
  /// In en, this message translates to:
  /// **'Vendor screening via {provider} requires review ({matchedList})'**
  String exceptionDescriptionComplianceReviewRequired(
    String provider,
    String matchedList,
  );

  /// No description provided for @exceptionDescriptionComplianceReviewRequiredUnlisted.
  ///
  /// In en, this message translates to:
  /// **'Vendor screening via {provider} requires review (see the screening record)'**
  String exceptionDescriptionComplianceReviewRequiredUnlisted(String provider);

  /// No description provided for @exceptionDescriptionComplianceScreeningFailed.
  ///
  /// In en, this message translates to:
  /// **'Sanctions screening got no usable answer from {provider}'**
  String exceptionDescriptionComplianceScreeningFailed(String provider);

  /// No description provided for @exceptionDescriptionComplianceUnrecognisedResult.
  ///
  /// In en, this message translates to:
  /// **'Vendor screening via {provider} returned an unrecognised result “{result}”; treated as requiring review'**
  String exceptionDescriptionComplianceUnrecognisedResult(
    String provider,
    String result,
  );

  /// No description provided for @exceptionDescriptionComplianceAdverseMedia.
  ///
  /// In en, this message translates to:
  /// **'Vendor screening via {provider} found adverse media (negative news); AP review required'**
  String exceptionDescriptionComplianceAdverseMedia(String provider);

  /// No description provided for @exceptionDescriptionComplianceAdverseMediaUnnamedProvider.
  ///
  /// In en, this message translates to:
  /// **'Vendor screening found adverse media (negative news); AP review required'**
  String get exceptionDescriptionComplianceAdverseMediaUnnamedProvider;

  /// No description provided for @exceptionDescriptionComplianceAmlSpend.
  ///
  /// In en, this message translates to:
  /// **'Trailing 12-month spend with this vendor would reach {projected} (threshold {threshold}); AP review required'**
  String exceptionDescriptionComplianceAmlSpend(
    String projected,
    String threshold,
  );

  /// No description provided for @exceptionDescriptionComplianceAmlSpendPartial.
  ///
  /// In en, this message translates to:
  /// **'Trailing 12-month spend with this vendor would reach at least {projected} (threshold {threshold}); AP review required. {excluded, plural, one {{excluded} payment was} other {{excluded} payments were}} left out for having no figure in the home currency, so the real total is higher'**
  String exceptionDescriptionComplianceAmlSpendPartial(
    String projected,
    String threshold,
    int excluded,
  );

  /// No description provided for @exceptionDescriptionPaymentAgedOut.
  ///
  /// In en, this message translates to:
  /// **'Payment {paymentId} was still in flight after {hours}h and the reconciler marked it failed; the rail never confirmed, so the money may or may not have moved. The invoice is “{invoiceStatus}”. Confirm with the processor and void or re-pay — this invoice is blocked from a new payment run until this is resolved.'**
  String exceptionDescriptionPaymentAgedOut(
    String paymentId,
    String hours,
    String invoiceStatus,
  );

  /// No description provided for @exceptionDescriptionPaymentDispatchInDoubt.
  ///
  /// In en, this message translates to:
  /// **'Payment {paymentId} failed during dispatch ({failureCode}) after the processor may already have accepted it, so the money may or may not have moved. Confirm with the processor and void or re-pay — this invoice is blocked from a new payment run until this is resolved.'**
  String exceptionDescriptionPaymentDispatchInDoubt(
    String paymentId,
    String failureCode,
  );

  /// No description provided for @exceptionDescriptionPaymentDispatchInterruptedFailed.
  ///
  /// In en, this message translates to:
  /// **'Payment {paymentId} failed, but an earlier attempt to send it was interrupted after it may already have reached the processor, so the money may or may not have moved. Confirm with the processor and void or re-pay — this invoice is blocked from a new payment run until this is resolved.'**
  String exceptionDescriptionPaymentDispatchInterruptedFailed(String paymentId);

  /// No description provided for @exceptionDescriptionPaymentDispatchInterruptedCancelled.
  ///
  /// In en, this message translates to:
  /// **'Payment {paymentId} was cancelled, but an earlier attempt to send it was interrupted after it may already have reached the processor, so the money may or may not have moved. Confirm with the processor and void or re-pay — this invoice is blocked from a new payment run until this is resolved.'**
  String exceptionDescriptionPaymentDispatchInterruptedCancelled(
    String paymentId,
  );

  /// No description provided for @exceptionDescriptionPaymentVoidedInFlight.
  ///
  /// In en, this message translates to:
  /// **'Payment {paymentId} was voided while it was still in flight, and the payment processor did not confirm it was stopped, so the money may still move. Confirm with the processor that it will not settle before paying this invoice again — this invoice is blocked from a new payment run until this is resolved.'**
  String exceptionDescriptionPaymentVoidedInFlight(String paymentId);

  /// No description provided for @exceptionDescriptionPaymentVoidedAfterSettlement.
  ///
  /// In en, this message translates to:
  /// **'Payment {paymentId} was voided after it had settled, and nothing records the money coming back. Confirm with the processor or the vendor that it was returned or refunded before paying this invoice again — this invoice is blocked from a new payment run until this is resolved.'**
  String exceptionDescriptionPaymentVoidedAfterSettlement(String paymentId);

  /// No description provided for @exceptionDescriptionPaymentCompletedAfterVoid.
  ///
  /// In en, this message translates to:
  /// **'Payment {paymentId} settled at the payment processor after it was voided or cancelled here, so this invoice may have been paid twice. Check the settlement with the processor and the other payments on this invoice, and recover the duplicate — this invoice is blocked from a new payment run until this is resolved.'**
  String exceptionDescriptionPaymentCompletedAfterVoid(String paymentId);

  /// No description provided for @exceptionDescriptionPaymentCompletedAfterFailure.
  ///
  /// In en, this message translates to:
  /// **'Payment {paymentId} settled at the payment processor after it was recorded as failed here, so this invoice may have been paid twice. Check the settlement with the processor and the other payments on this invoice, and recover the duplicate — this invoice is blocked from a new payment run until this is resolved.'**
  String exceptionDescriptionPaymentCompletedAfterFailure(String paymentId);

  /// No description provided for @exceptionDescriptionCardSettledAfterCancel.
  ///
  /// In en, this message translates to:
  /// **'The card ending {lastFour} was charged after it was cancelled, so this invoice may have been paid twice. Check the charge with the card provider and the other payments on this invoice, and recover the duplicate — this invoice is blocked from a new payment run until this is resolved.'**
  String exceptionDescriptionCardSettledAfterCancel(String lastFour);

  /// No description provided for @exceptionDescriptionErpPostedAfterLostClaim.
  ///
  /// In en, this message translates to:
  /// **'The ERP holds bill {erpRef} for this invoice, posted by a push that no longer owned it, so a second bill may exist there. Check the ERP for a duplicate before paying or retrying — this invoice is blocked from a new payment run until this is resolved.'**
  String exceptionDescriptionErpPostedAfterLostClaim(String erpRef);

  /// No description provided for @exceptionDescriptionCardSettlementRefused.
  ///
  /// In en, this message translates to:
  /// **'A settlement on the card ending {lastFour} was refused because it stated no usable amount, so money may have moved on the card without being recorded. Check the charge with the card provider — the card cannot be cancelled and this invoice is blocked from a new payment run until this is resolved.'**
  String exceptionDescriptionCardSettlementRefused(String lastFour);

  /// No description provided for @exceptionDescriptionCardClearingRefused.
  ///
  /// In en, this message translates to:
  /// **'A further charge on the card ending {lastFour} was not recorded, so the amount paid on this invoice may be more than shown. Check the charge with the card provider and record any difference — this invoice is blocked from a new payment run until this is resolved.'**
  String exceptionDescriptionCardClearingRefused(String lastFour);

  /// No description provided for @exceptionDescriptionSettlementCurrencyMismatch.
  ///
  /// In en, this message translates to:
  /// **'Settlement currency mismatch: the processor reported {settledAmount} {settledCurrency} but this payment authorizes {authorizedAmount} {authorizedCurrency}. Money moved in a currency AP did not authorize — reconcile with the processor before releasing this invoice.'**
  String exceptionDescriptionSettlementCurrencyMismatch(
    String settledAmount,
    String settledCurrency,
    String authorizedAmount,
    String authorizedCurrency,
  );

  /// No description provided for @exceptionDescriptionSettlementAmountOver.
  ///
  /// In en, this message translates to:
  /// **'Settlement amount mismatch: the processor reported {settledAmount} {settledCurrency}, MORE than the authorized {authorizedAmount} {authorizedCurrency} (variance {variance}). Money moved at an amount AP did not authorize — reconcile with the processor before releasing this invoice.'**
  String exceptionDescriptionSettlementAmountOver(
    String settledAmount,
    String settledCurrency,
    String authorizedAmount,
    String authorizedCurrency,
    String variance,
  );

  /// No description provided for @exceptionDescriptionSettlementAmountUnder.
  ///
  /// In en, this message translates to:
  /// **'Settlement amount mismatch: the processor reported {settledAmount} {settledCurrency}, LESS than the authorized {authorizedAmount} {authorizedCurrency} (variance {variance}). Money moved at an amount AP did not authorize — reconcile with the processor before releasing this invoice.'**
  String exceptionDescriptionSettlementAmountUnder(
    String settledAmount,
    String settledCurrency,
    String authorizedAmount,
    String authorizedCurrency,
    String variance,
  );

  /// No description provided for @warningsPoMatchStatusMatched.
  ///
  /// In en, this message translates to:
  /// **'Matched'**
  String get warningsPoMatchStatusMatched;

  /// No description provided for @warningsPoMatchStatusMismatch.
  ///
  /// In en, this message translates to:
  /// **'Mismatch'**
  String get warningsPoMatchStatusMismatch;

  /// No description provided for @warningsPoMatchStatusPartial.
  ///
  /// In en, this message translates to:
  /// **'Partial'**
  String get warningsPoMatchStatusPartial;

  /// No description provided for @warningsPoMatchStatusNoPo.
  ///
  /// In en, this message translates to:
  /// **'No PO'**
  String get warningsPoMatchStatusNoPo;

  /// No description provided for @warningsPoMatchAnnouncement.
  ///
  /// In en, this message translates to:
  /// **'PO match: {summary}'**
  String warningsPoMatchAnnouncement(String summary);

  /// Coded refusal `invoice_not_in_review` (services/review.refuse_unless_in_review): the approve / reject verdict on an invoice not in ready_for_review, and a bulk approve / reject skip.
  ///
  /// In en, this message translates to:
  /// **'This invoice is not awaiting review, so it cannot be approved or rejected.'**
  String get codedRefusalInvoiceNotInReview;

  /// Coded refusal `invoice_bulk_not_found`: a bulk status skip for an id not found in the selected entity.
  ///
  /// In en, this message translates to:
  /// **'This invoice wasn\'t found in the selected entity.'**
  String get codedRefusalInvoiceBulkNotFound;

  /// Coded refusal `invoice_status_immutable`: a bulk status skip for an invoice in an immutable status.
  ///
  /// In en, this message translates to:
  /// **'This invoice is {status}, so it can no longer be changed.'**
  String codedRefusalInvoiceStatusImmutable(String status);

  /// Coded refusal invoice_still_extracting: the AI read of the document is still running, so an edit or a move to draft is refused.
  ///
  /// In en, this message translates to:
  /// **'This invoice is still being read. Wait for extraction to finish.'**
  String get codedRefusalInvoiceStillExtracting;

  /// Coded refusal `invoice_recall_one_at_a_time`: a bulk move to Ready for Review of an approved invoice, which only Recall approval may do. Names the invoiceDetailRecall button.
  ///
  /// In en, this message translates to:
  /// **'An approval is recalled one invoice at a time, with a reason: use Recall approval on the invoice.'**
  String get codedRefusalInvoiceRecallOneAtATime;

  /// Coded refusal `invoice_bulk_refused`: a bulk status skip for a row refused without a code of its own; status is the target status label.
  ///
  /// In en, this message translates to:
  /// **'This invoice could not be changed to {status}.'**
  String codedRefusalInvoiceBulkRefused(String status);

  /// Coded refusal `invoice_checks_unsettled`: an invoice not saved or moved because its checks got no answer that still fits it.
  ///
  /// In en, this message translates to:
  /// **'This invoice\'s checks could not be completed: the data they depend on kept changing, or an outside service took too long. No change to it was saved. Please try again.'**
  String get codedRefusalInvoiceChecksUnsettled;

  /// Coded refusal `invoice_required_fields_missing`: a bulk submit for review skipped for missing fields.
  ///
  /// In en, this message translates to:
  /// **'Required fields missing: {fields}'**
  String codedRefusalInvoiceRequiredFieldsMissing(String fields);

  /// Coded refusal `invoice_transition_invalid`: the state machine refused the edge (a bulk status skip).
  ///
  /// In en, this message translates to:
  /// **'This invoice can\'t move from {from} to {to}.'**
  String codedRefusalInvoiceTransitionInvalid(String from, String to);

  /// Coded refusal `invoice_transition_recall_only`: the edge exists only as a recall of the approval. Names the invoiceDetailRecall button.
  ///
  /// In en, this message translates to:
  /// **'This invoice can move from {from} to {to} only by recalling its approval, one invoice at a time: use Recall approval on the invoice.'**
  String codedRefusalInvoiceTransitionRecallOnly(String from, String to);

  /// Coded refusal `invoice_once_approved_not_reread`: a once-approved invoice can't be sent back to extraction (a bulk move to Pending).
  ///
  /// In en, this message translates to:
  /// **'This invoice has already been approved, so its document can\'t be read again. Recall its approval and correct it instead.'**
  String get codedRefusalInvoiceOnceApprovedNotReread;

  /// Shown under a skipped invoice in the bulk status result dialog when the server gave no reason.
  ///
  /// In en, this message translates to:
  /// **'No reason given'**
  String get invoicesBulkSkipNoReason;

  /// Names a skipped invoice that has no invoice number in the bulk status result dialog, instead of its internal id.
  ///
  /// In en, this message translates to:
  /// **'Invoice (no number)'**
  String get invoicesBulkSkipNoNumber;

  /// One line shown (and announced) when the server's verdict on which review actions the user may take could not be read — offline, a cached approvals queue, or a failed request. Approve / Reject stay unavailable until a pull-to-refresh reads it.
  ///
  /// In en, this message translates to:
  /// **'Couldn\'t check what you can do here — pull to retry'**
  String get reviewVerdictsUnavailable;

  /// Placeholder in the invoice detail action bar while the server's verdict on Approve / Reject is loading.
  ///
  /// In en, this message translates to:
  /// **'Checking what you can do here…'**
  String get reviewVerdictsChecking;

  /// Pay tab banner on a tenant whose payments FeohLedger records but never sends (GET /api/payments/execution-mode = record_only).
  ///
  /// In en, this message translates to:
  /// **'FeohLedger records payments but never sends them: pay from your bank or accounting system, then record each one here (a run\'s bank file is on the web app).'**
  String get payRecordOnlyBanner;

  /// Record-as-paid dialog note when the queue row's erp_reported_payment pre-filled the form.
  ///
  /// In en, this message translates to:
  /// **'Filled in from the payment {erp} reported. Check the details before you record it.'**
  String payRecordPrefilledFromErp(String erp);

  /// Label for the cash the accounting system states was paid, beside the amount owed.
  ///
  /// In en, this message translates to:
  /// **'Amount {erp} reports paid'**
  String payRecordErpAmount(String erp);

  /// Heading over the accounting system's rail-by-rail payment breakdown.
  ///
  /// In en, this message translates to:
  /// **'How {erp} says it was paid'**
  String payRecordSplitTitle(String erp);

  /// A breakdown part whose rail the accounting system did not state (or cannot be recorded outside FeohLedger).
  ///
  /// In en, this message translates to:
  /// **'Method not stated'**
  String get payRecordRailNotStated;

  /// Stands in for the method picker when the accounting system's split is the record (split_stands true).
  ///
  /// In en, this message translates to:
  /// **'Split across the methods above'**
  String get payRecordSplitMethod;

  /// Note under the split: the server judged it stands (decisions §413).
  ///
  /// In en, this message translates to:
  /// **'This payment was made with more than one method, so it is recorded with this split. One method cannot describe it.'**
  String get payRecordSplitStands;

  /// Note under the split: judged and does not add up.
  ///
  /// In en, this message translates to:
  /// **'These parts do not add up to the amount paid, so the split is not kept. The method you choose is recorded for the whole payment.'**
  String get payRecordSplitDropped;

  /// Note under the split: not judged.
  ///
  /// In en, this message translates to:
  /// **'Whether this split is kept is decided when the payment is recorded. If it is not kept, the method you choose is recorded for the whole payment.'**
  String get payRecordSplitUnjudged;

  /// Queue-row button: record this invoice as paid outside FeohLedger.
  ///
  /// In en, this message translates to:
  /// **'Record as paid'**
  String get payRecordAction;

  /// Screen-reader label of the queue-row Record as paid button.
  ///
  /// In en, this message translates to:
  /// **'Record as paid — invoice {invoice}'**
  String payRecordActionLabel(String invoice);

  /// No description provided for @payRecordTitle.
  ///
  /// In en, this message translates to:
  /// **'Record a payment made outside FeohLedger'**
  String get payRecordTitle;

  /// No description provided for @payRecordIntro.
  ///
  /// In en, this message translates to:
  /// **'Use this when you have already paid the supplier from your own bank or accounting system. FeohLedger records the payment and marks the invoice paid. It doesn\'t send any money.'**
  String get payRecordIntro;

  /// No description provided for @payRecordAmountOwed.
  ///
  /// In en, this message translates to:
  /// **'Amount owed'**
  String get payRecordAmountOwed;

  /// No description provided for @payRecordAmountHint.
  ///
  /// In en, this message translates to:
  /// **'The full amount owed is recorded, net of applied credit memos and any accepted early-payment discount still open on the paid-on date. Partial payments can\'t be recorded.'**
  String get payRecordAmountHint;

  /// No description provided for @payRecordMethod.
  ///
  /// In en, this message translates to:
  /// **'How you paid'**
  String get payRecordMethod;

  /// No description provided for @payRecordReference.
  ///
  /// In en, this message translates to:
  /// **'Reference'**
  String get payRecordReference;

  /// No description provided for @payRecordReferenceHint.
  ///
  /// In en, this message translates to:
  /// **'The cheque number or your bank\'s confirmation number. Bank reconciliation matches on it.'**
  String get payRecordReferenceHint;

  /// No description provided for @payRecordPaidOn.
  ///
  /// In en, this message translates to:
  /// **'Paid on'**
  String get payRecordPaidOn;

  /// No description provided for @payRecordSubmit.
  ///
  /// In en, this message translates to:
  /// **'Record as paid'**
  String get payRecordSubmit;

  /// No description provided for @payRecordSubmitting.
  ///
  /// In en, this message translates to:
  /// **'Recording…'**
  String get payRecordSubmitting;

  /// No description provided for @payRecordRecorded.
  ///
  /// In en, this message translates to:
  /// **'Invoice {invoice} recorded as paid'**
  String payRecordRecorded(String invoice);

  /// No description provided for @payRecordFailed.
  ///
  /// In en, this message translates to:
  /// **'Could not record the payment'**
  String get payRecordFailed;

  /// Fallback reason a queue row cannot be recorded as paid, when its refusal code is unknown to this build.
  ///
  /// In en, this message translates to:
  /// **'This invoice can\'t be recorded as paid yet.'**
  String get payRecordUnavailable;

  /// No description provided for @payMethodBacs.
  ///
  /// In en, this message translates to:
  /// **'BACS'**
  String get payMethodBacs;

  /// No description provided for @payMethodFasterPayments.
  ///
  /// In en, this message translates to:
  /// **'Faster Payments'**
  String get payMethodFasterPayments;

  /// No description provided for @payMethodChaps.
  ///
  /// In en, this message translates to:
  /// **'CHAPS'**
  String get payMethodChaps;

  /// A payment card used outside FeohLedger's own card programme.
  ///
  /// In en, this message translates to:
  /// **'Card (outside FeohLedger)'**
  String get payMethodCardOutside;

  /// Run menu item: record the whole run as paid outside FeohLedger.
  ///
  /// In en, this message translates to:
  /// **'Record run as paid…'**
  String get payRunActionRecord;

  /// No description provided for @payRunRecordTitle.
  ///
  /// In en, this message translates to:
  /// **'Record run as paid'**
  String get payRunRecordTitle;

  /// No description provided for @payRunRecordIntro.
  ///
  /// In en, this message translates to:
  /// **'Once your bank has taken the payments, record them here. Every payment in the run is marked completed and its invoice paid. Nothing is sent.'**
  String get payRunRecordIntro;

  /// No description provided for @payRunRecordReference.
  ///
  /// In en, this message translates to:
  /// **'Bank batch reference'**
  String get payRunRecordReference;

  /// No description provided for @payRunRecordReferenceHint.
  ///
  /// In en, this message translates to:
  /// **'The confirmation number your bank gave the batch. Bank reconciliation matches on it.'**
  String get payRunRecordReferenceHint;

  /// No description provided for @payRunRecordSubmit.
  ///
  /// In en, this message translates to:
  /// **'Record as paid · {amount}'**
  String payRunRecordSubmit(String amount);

  /// No description provided for @payRunRecordRecorded.
  ///
  /// In en, this message translates to:
  /// **'{count, plural, one {{count} payment recorded as paid} other {{count} payments recorded as paid}}'**
  String payRunRecordRecorded(int count);

  /// No description provided for @payRunRecordFailed.
  ///
  /// In en, this message translates to:
  /// **'Could not record the run'**
  String get payRunRecordFailed;

  /// No description provided for @payRunRecordLoadFailed.
  ///
  /// In en, this message translates to:
  /// **'Failed to load payment run'**
  String get payRunRecordLoadFailed;

  /// Payment-run status: its bank (NACHA) file was downloaded and it awaits recording.
  ///
  /// In en, this message translates to:
  /// **'Exported'**
  String get payRunStatusExported;

  /// No description provided for @codedRefusalPaymentsRecordOnly.
  ///
  /// In en, this message translates to:
  /// **'FeohLedger does not send payments for this organization. Pay the supplier from your bank or accounting system, then record the payment as paid outside FeohLedger.'**
  String get codedRefusalPaymentsRecordOnly;

  /// No description provided for @codedRefusalExternalPaymentForInvoice.
  ///
  /// In en, this message translates to:
  /// **'Invoice {invoice}: {reason}'**
  String codedRefusalExternalPaymentForInvoice(String invoice, String reason);

  /// No description provided for @codedRefusalExternalPaymentNotPayable.
  ///
  /// In en, this message translates to:
  /// **'Only an approved invoice that has not been paid can be recorded as paid (this one is {status}).'**
  String codedRefusalExternalPaymentNotPayable(String status);

  /// No description provided for @codedRefusalExternalPaymentSegregation.
  ///
  /// In en, this message translates to:
  /// **'Segregation of duties: you created or shaped this invoice, so a different user must record its payment.'**
  String get codedRefusalExternalPaymentSegregation;

  /// No description provided for @codedRefusalExternalPaymentCardLive.
  ///
  /// In en, this message translates to:
  /// **'A live virtual card is issued against this invoice. Cancel the card before recording a payment made another way.'**
  String get codedRefusalExternalPaymentCardLive;

  /// No description provided for @codedRefusalExternalPaymentCreditConflict.
  ///
  /// In en, this message translates to:
  /// **'An applied credit memo no longer matches this invoice\'s vendor or currency, so the amount owed can\'t be stated. Correct the invoice first.'**
  String get codedRefusalExternalPaymentCreditConflict;

  /// No description provided for @codedRefusalExternalPaymentNothingToPay.
  ///
  /// In en, this message translates to:
  /// **'This invoice is fully covered by applied credit memos, so there is nothing to record as paid.'**
  String get codedRefusalExternalPaymentNothingToPay;

  /// No description provided for @codedRefusalExternalPaymentPaymentLive.
  ///
  /// In en, this message translates to:
  /// **'A payment for this invoice is already in progress or settled ({status}). Void it before recording a payment made another way.'**
  String codedRefusalExternalPaymentPaymentLive(String status);

  /// No description provided for @codedRefusalExternalPaymentInRun.
  ///
  /// In en, this message translates to:
  /// **'This invoice is in payment run {run}. Record the whole run as paid outside FeohLedger, or cancel the run first.'**
  String codedRefusalExternalPaymentInRun(String run);

  /// No description provided for @codedRefusalExternalPaymentAmountMismatch.
  ///
  /// In en, this message translates to:
  /// **'The amount must equal what the invoice owes ({amount}), net of applied credit memos and any accepted early-payment discount. Partial payments can\'t be recorded.'**
  String codedRefusalExternalPaymentAmountMismatch(String amount);

  /// No description provided for @codedRefusalExternalPaymentAmountChanged.
  ///
  /// In en, this message translates to:
  /// **'What this invoice owes has changed since the run was staged ({staged} staged, {amount} owed now) because of a credit memo or an early-payment discount. Resolve the difference with the supplier, then record the invoice on its own.'**
  String codedRefusalExternalPaymentAmountChanged(String staged, String amount);

  /// No description provided for @codedRefusalExternalPaymentErpSplit.
  ///
  /// In en, this message translates to:
  /// **'The accounting system reports this invoice paid with more than one payment method. Record it from its exception, which keeps how the payment was split.'**
  String get codedRefusalExternalPaymentErpSplit;

  /// No description provided for @codedRefusalExternalPaymentErpSplitInRun.
  ///
  /// In en, this message translates to:
  /// **'This invoice is in payment run {run}, and the accounting system reports it paid with more than one payment method, which only its exception can record. Cancel the run first, then record the invoice from its exception.'**
  String codedRefusalExternalPaymentErpSplitInRun(String run);

  /// No description provided for @codedRefusalExternalPaymentPaidOnFuture.
  ///
  /// In en, this message translates to:
  /// **'The paid-on date can\'t be in the future.'**
  String get codedRefusalExternalPaymentPaidOnFuture;

  /// No description provided for @codedRefusalPaymentRunSegregation.
  ///
  /// In en, this message translates to:
  /// **'Segregation of duties: the user who created this payment run cannot also approve or execute it. A different user must.'**
  String get codedRefusalPaymentRunSegregation;

  /// No description provided for @codedRefusalPaymentRunSegregationRecord.
  ///
  /// In en, this message translates to:
  /// **'Segregation of duties: the user who created this payment run cannot also record it as paid. A different user must.'**
  String get codedRefusalPaymentRunSegregationRecord;

  /// No description provided for @codedRefusalPaymentRunSegregationExport.
  ///
  /// In en, this message translates to:
  /// **'Segregation of duties: the user who created this payment run cannot also export its bank file. A different user must.'**
  String get codedRefusalPaymentRunSegregationExport;

  /// No description provided for @codedRefusalPaymentRunAwaitingCfo.
  ///
  /// In en, this message translates to:
  /// **'This run exceeds the organization\'s CFO-approval threshold and is awaiting sign-off from a user with the CFO role.'**
  String get codedRefusalPaymentRunAwaitingCfo;

  /// No description provided for @codedRefusalMfaCodeInvalid.
  ///
  /// In en, this message translates to:
  /// **'That code is not valid. Check your authenticator app and try again.'**
  String get codedRefusalMfaCodeInvalid;

  /// No description provided for @codedRefusalMfaEmailCodeInvalid.
  ///
  /// In en, this message translates to:
  /// **'That code is not valid or has expired. Request a new code and try again.'**
  String get codedRefusalMfaEmailCodeInvalid;

  /// No description provided for @codedRefusalPaymentRunNotRecordable.
  ///
  /// In en, this message translates to:
  /// **'Only a draft run, or one whose bank file was exported, can be recorded as paid.'**
  String get codedRefusalPaymentRunNotRecordable;

  /// No description provided for @codedRefusalPaymentRunNothingToRecord.
  ///
  /// In en, this message translates to:
  /// **'This run has no payments left to record.'**
  String get codedRefusalPaymentRunNothingToRecord;

  /// The type is not named here: the queue row's blocked chip already names it.
  ///
  /// In en, this message translates to:
  /// **'This invoice has an unresolved payment-blocking exception. Resolve it before recording the invoice as paid.'**
  String get codedRefusalExternalPaymentBlockingException;

  /// Goods-receipt record form; mirrors web `goodsReceipts.record.title`.
  ///
  /// In en, this message translates to:
  /// **'Record goods receipt'**
  String get grRecordTitle;

  /// Goods-receipt record form; mirrors web `goodsReceipts.record.intro`.
  ///
  /// In en, this message translates to:
  /// **'Record what arrived against a purchase order. Invoices that quote the PO are matched again as soon as you save.'**
  String get grRecordIntro;

  /// Goods-receipt record form; mirrors web `goodsReceipts.record.searchPo`.
  ///
  /// In en, this message translates to:
  /// **'Find PO'**
  String get grRecordSearchPo;

  /// Goods-receipt record form; mirrors web `goodsReceipts.record.searchPlaceholder`.
  ///
  /// In en, this message translates to:
  /// **'PO number'**
  String get grRecordSearchPlaceholder;

  /// Goods-receipt record form; mirrors web `goodsReceipts.record.po`.
  ///
  /// In en, this message translates to:
  /// **'Purchase order'**
  String get grRecordPo;

  /// Goods-receipt record form; mirrors web `goodsReceipts.record.noPos`.
  ///
  /// In en, this message translates to:
  /// **'No matching purchase orders'**
  String get grRecordNoPos;

  /// Goods-receipt record form; mirrors web `goodsReceipts.record.loadPosFailed`.
  ///
  /// In en, this message translates to:
  /// **'Failed to load purchase orders'**
  String get grRecordLoadPosFailed;

  /// Goods-receipt record form; mirrors web `goodsReceipts.record.loadPoFailed`.
  ///
  /// In en, this message translates to:
  /// **'Failed to load the purchase order'**
  String get grRecordLoadPoFailed;

  /// Goods-receipt record form; mirrors web `goodsReceipts.record.poCancelled`.
  ///
  /// In en, this message translates to:
  /// **'Purchase order {number} is cancelled, so nothing can be received against it.'**
  String grRecordPoCancelled(String number);

  /// Goods-receipt record form; mirrors web `goodsReceipts.record.ordered`.
  ///
  /// In en, this message translates to:
  /// **'Ordered'**
  String get grRecordOrdered;

  /// Goods-receipt record form; mirrors web `goodsReceipts.record.alreadyReceived`.
  ///
  /// In en, this message translates to:
  /// **'Received so far'**
  String get grRecordAlreadyReceived;

  /// Goods-receipt record form; mirrors web `goodsReceipts.record.outstanding`.
  ///
  /// In en, this message translates to:
  /// **'Outstanding'**
  String get grRecordOutstanding;

  /// Goods-receipt record form; mirrors web `goodsReceipts.record.thisDelivery`.
  ///
  /// In en, this message translates to:
  /// **'This delivery'**
  String get grRecordThisDelivery;

  /// Goods-receipt record form; mirrors web `goodsReceipts.record.quantityFor`.
  ///
  /// In en, this message translates to:
  /// **'Quantity received for {line}'**
  String grRecordQuantityFor(String line);

  /// Goods-receipt record form; mirrors web `goodsReceipts.record.overReceipt`.
  ///
  /// In en, this message translates to:
  /// **'More than is outstanding. Matching will flag this as an over-receipt.'**
  String get grRecordOverReceipt;

  /// Goods-receipt record form; mirrors web `goodsReceipts.record.linesHint`.
  ///
  /// In en, this message translates to:
  /// **'Leave a line blank if it wasn\'t part of this delivery. Enter 0 to record that it was expected but didn\'t arrive.'**
  String get grRecordLinesHint;

  /// Goods-receipt record form; mirrors web `goodsReceipts.record.noPoLines`.
  ///
  /// In en, this message translates to:
  /// **'This purchase order has no lines, so describe what arrived.'**
  String get grRecordNoPoLines;

  /// Goods-receipt record form; mirrors web `goodsReceipts.record.addLine`.
  ///
  /// In en, this message translates to:
  /// **'Add line'**
  String get grRecordAddLine;

  /// Goods-receipt record form; mirrors web `goodsReceipts.record.removeLine`.
  ///
  /// In en, this message translates to:
  /// **'Remove line {n}'**
  String grRecordRemoveLine(int n);

  /// Goods-receipt record form; mirrors web `goodsReceipts.record.lineDescription`.
  ///
  /// In en, this message translates to:
  /// **'Description, line {n}'**
  String grRecordLineDescription(int n);

  /// Goods-receipt record form; mirrors web `goodsReceipts.record.lineQuantity`.
  ///
  /// In en, this message translates to:
  /// **'Quantity received, line {n}'**
  String grRecordLineQuantity(int n);

  /// Goods-receipt record form; mirrors web `goodsReceipts.record.receivedDate`.
  ///
  /// In en, this message translates to:
  /// **'Received on'**
  String get grRecordReceivedDate;

  /// Goods-receipt record form; mirrors web `goodsReceipts.record.number`.
  ///
  /// In en, this message translates to:
  /// **'Delivery note number'**
  String get grRecordNumber;

  /// Goods-receipt record form; mirrors web `goodsReceipts.record.numberHint`.
  ///
  /// In en, this message translates to:
  /// **'Optional. The supplier\'s packing slip or delivery note number.'**
  String get grRecordNumberHint;

  /// Goods-receipt record form; mirrors web `goodsReceipts.record.numberPlaceholder`.
  ///
  /// In en, this message translates to:
  /// **'Blank: GR-{po}-n'**
  String grRecordNumberPlaceholder(String po);

  /// Goods-receipt record form; mirrors web `goodsReceipts.record.saving`.
  ///
  /// In en, this message translates to:
  /// **'Recording…'**
  String get grRecordSaving;

  /// Goods-receipt record form; mirrors web `goodsReceipts.record.submit`.
  ///
  /// In en, this message translates to:
  /// **'Record receipt'**
  String get grRecordSubmit;

  /// Goods-receipt record form; mirrors web `goodsReceipts.toast.recorded`.
  ///
  /// In en, this message translates to:
  /// **'Recorded goods receipt {number}'**
  String grRecordRecorded(String number);

  /// Goods-receipt record form; mirrors web `goodsReceipts.toast.recordFailed`.
  ///
  /// In en, this message translates to:
  /// **'Failed to record the goods receipt'**
  String get grRecordFailed;

  /// Goods-receipt record form; mirrors web `refusal.goodsReceiptPoCancelled`.
  ///
  /// In en, this message translates to:
  /// **'Purchase order {poNumber} is cancelled; nothing can be received against it.'**
  String codedRefusalGoodsReceiptPoCancelled(String poNumber);

  /// Goods-receipt record form; mirrors web `refusal.goodsReceiptNumberTaken`.
  ///
  /// In en, this message translates to:
  /// **'A goods receipt numbered {grNumber} already exists.'**
  String codedRefusalGoodsReceiptNumberTaken(String grNumber);

  /// Goods-receipt record form; mirrors web `refusal.goodsReceiptLineNotOnPo`.
  ///
  /// In en, this message translates to:
  /// **'Every received line must be one of this purchase order\'s lines.'**
  String get codedRefusalGoodsReceiptLineNotOnPo;

  /// Goods-receipt record form; mirrors web `refusal.goodsReceiptLineDuplicated`.
  ///
  /// In en, this message translates to:
  /// **'A purchase-order line can appear only once on a receipt.'**
  String get codedRefusalGoodsReceiptLineDuplicated;

  /// Goods-receipt record form; mirrors web `refusal.goodsReceiptLineRequired`.
  ///
  /// In en, this message translates to:
  /// **'Describe what was received on each line.'**
  String get codedRefusalGoodsReceiptLineRequired;

  /// Goods-receipt record form; mirrors web `refusal.goodsReceiptNothingReceived`.
  ///
  /// In en, this message translates to:
  /// **'A receipt must record at least one unit received.'**
  String get codedRefusalGoodsReceiptNothingReceived;

  /// Goods-receipt record form; mirrors web `refusal.goodsReceiptIdempotencyReused`.
  ///
  /// In en, this message translates to:
  /// **'This request was already used for a different purchase order. Reopen the form and try again.'**
  String get codedRefusalGoodsReceiptIdempotencyReused;

  /// Note on the goods-receipt form: the receiver may not approve invoices on this PO (backend decisions §267, §389).
  ///
  /// In en, this message translates to:
  /// **'Segregation of duties: once you record this receipt, you can\'t approve an invoice billed against this purchase order, and a receipt you record after approving one doesn\'t release it.'**
  String get grRecordSegregationNote;

  /// Goods-receipt form: shown when submit is tried with no positive quantity on any line.
  ///
  /// In en, this message translates to:
  /// **'Enter a quantity on at least one line'**
  String get grRecordReceiveLines;

  /// No description provided for @listShowingSavedCopy.
  ///
  /// In en, this message translates to:
  /// **'Showing a saved copy — couldn\'t reach the server. Tap Retry to try again.'**
  String get listShowingSavedCopy;

  /// No description provided for @listRefreshFailed.
  ///
  /// In en, this message translates to:
  /// **'Couldn\'t refresh — showing the last list loaded. Tap Retry to try again.'**
  String get listRefreshFailed;

  /// Exceptions list first-load failure carrying the server's own reason (a 403 / 500 detail). A connection failure uses commonLoadErrorConnection instead.
  ///
  /// In en, this message translates to:
  /// **'Couldn\'t load exceptions: {error}'**
  String exceptionsLoadErrorPrefix(String error);

  /// Contracts list first-load failure carrying the server's own reason. A connection failure uses commonLoadErrorConnection instead.
  ///
  /// In en, this message translates to:
  /// **'Couldn\'t load contracts: {error}'**
  String contractsLoadErrorPrefix(String error);

  /// A store's error text when the request never reached the server (offline, DNS, timeout, TLS).
  ///
  /// In en, this message translates to:
  /// **'Couldn\'t reach the server. Check your connection and try again.'**
  String get errorNetworkUnreachable;

  /// A store's error text when the server refused without a sentence of its own.
  ///
  /// In en, this message translates to:
  /// **'The server couldn\'t complete the request (HTTP {status}).'**
  String errorRequestFailed(int status);

  /// A store's error text for a failure that is neither a server refusal nor a network fault (an unreadable reply).
  ///
  /// In en, this message translates to:
  /// **'Something went wrong. Please try again.'**
  String get errorUnexpected;

  /// Run-created toast. `cfo` is `required` when the run trips the CFO approval threshold, else `none`.
  ///
  /// In en, this message translates to:
  /// **'{cfo, select, required{{count, plural, one{Payment run created with {count} payment totalling {amount}. CFO approval is required before it can be executed.} other{Payment run created with {count} payments totalling {amount}. CFO approval is required before it can be executed.}}} other{{count, plural, one{Payment run created with {count} payment totalling {amount}.} other{Payment run created with {count} payments totalling {amount}.}}}}'**
  String payRunCreated(int count, String amount, String cfo);

  /// Run-created toast when the reply carries no count or total. `cfo` as in payRunCreated.
  ///
  /// In en, this message translates to:
  /// **'{cfo, select, required{Payment run created. CFO approval is required before it can be executed.} other{Payment run created.}}'**
  String payRunCreatedPlain(String cfo);

  /// No description provided for @payRunApproved.
  ///
  /// In en, this message translates to:
  /// **'Run approved by CFO'**
  String get payRunApproved;

  /// Run-executed toast. `provider` is the payment adapter's name, as the server reports it.
  ///
  /// In en, this message translates to:
  /// **'Payment run executed via {provider}: {completed, plural, one{{completed} completed} other{{completed} completed}}, {inFlight, plural, one{{inFlight} in flight} other{{inFlight} in flight}}, {failed, plural, one{{failed} failed} other{{failed} failed}}.'**
  String payRunExecuted(
    String provider,
    int completed,
    int inFlight,
    int failed,
  );

  /// No description provided for @payRunExecutedPlain.
  ///
  /// In en, this message translates to:
  /// **'Payment run executed.'**
  String get payRunExecutedPlain;

  /// No description provided for @payRunExecutedCards.
  ///
  /// In en, this message translates to:
  /// **'{count, plural, one {{count} virtual card issued.} other {{count} virtual cards issued.}}'**
  String payRunExecutedCards(int count);

  /// No description provided for @payRunCancelled.
  ///
  /// In en, this message translates to:
  /// **'{count, plural, one {Draft run cancelled; {count} invoice returned to the queue.} other {Draft run cancelled; {count} invoices returned to the queue.}}'**
  String payRunCancelled(int count);

  /// No description provided for @payRunCancelledPlain.
  ///
  /// In en, this message translates to:
  /// **'Payment run cancelled.'**
  String get payRunCancelledPlain;

  /// No description provided for @vendorSyncSummary.
  ///
  /// In en, this message translates to:
  /// **'Synced {created, plural, one{{created} new} other{{created} new}}, {updated, plural, one{{updated} updated} other{{updated} updated}}, {unchanged, plural, one{{unchanged} unchanged} other{{unchanged} unchanged}}.'**
  String vendorSyncSummary(int created, int updated, int unchanged);

  /// No description provided for @vendorSyncComplete.
  ///
  /// In en, this message translates to:
  /// **'ERP sync complete.'**
  String get vendorSyncComplete;

  /// No description provided for @vendorSyncNotLinked.
  ///
  /// In en, this message translates to:
  /// **'{count, plural, one{{count} not linked (the name matches more than one vendor).} other{{count} not linked (the name matches more than one vendor).}}'**
  String vendorSyncNotLinked(int count);

  /// No description provided for @vendorSyncUnlinked.
  ///
  /// In en, this message translates to:
  /// **'{count, plural, one{{count} unlinked (linked under another ERP company).} other{{count} unlinked (linked under another ERP company).}}'**
  String vendorSyncUnlinked(int count);

  /// No description provided for @vendorSyncRelinked.
  ///
  /// In en, this message translates to:
  /// **'{count, plural, one{{count} relinked (linked when this ERP company was connected before).} other{{count} relinked (linked when this ERP company was connected before).}}'**
  String vendorSyncRelinked(int count);

  /// No description provided for @vendorSyncEmailStaged.
  ///
  /// In en, this message translates to:
  /// **'{count, plural, one{{count} email change is waiting for a second approver.} other{{count} email changes are waiting for a second approver.}}'**
  String vendorSyncEmailStaged(int count);

  /// No description provided for @vendorSyncEmailHeld.
  ///
  /// In en, this message translates to:
  /// **'{count, plural, one{{count} email not changed (another change is already waiting, or the ERP value is not an email address).} other{{count} emails not changed (another change is already waiting, or the ERP value is not an email address).}}'**
  String vendorSyncEmailHeld(int count);

  /// No description provided for @authInvalidCredentials.
  ///
  /// In en, this message translates to:
  /// **'Invalid credentials'**
  String get authInvalidCredentials;

  /// No description provided for @authInvalidCode.
  ///
  /// In en, this message translates to:
  /// **'Invalid or expired code. Please try again.'**
  String get authInvalidCode;

  /// No description provided for @authVerifyCodeFailed.
  ///
  /// In en, this message translates to:
  /// **'Could not verify the code. Please try again.'**
  String get authVerifyCodeFailed;

  /// No description provided for @authEmailCodeFailed.
  ///
  /// In en, this message translates to:
  /// **'Could not send the email code. Please try again.'**
  String get authEmailCodeFailed;

  /// Exceptions list: the status chip filters every row out. `status` is the chip's API value.
  ///
  /// In en, this message translates to:
  /// **'{status, select, open{No open exceptions} escalated{No escalated exceptions} resolved{No resolved exceptions} dismissed{No dismissed exceptions} other{No matching exceptions}}'**
  String exceptionsFilteredEmpty(String status);

  /// Contracts list: the search query or status chip filters every row out.
  ///
  /// In en, this message translates to:
  /// **'No contracts match your search or filter.'**
  String get contractsFilteredEmpty;

  /// Vendors list: the search query or status chip filters every row out.
  ///
  /// In en, this message translates to:
  /// **'No vendors match your search or filter.'**
  String get vendorsFilteredEmpty;

  /// Action on a filtered-to-zero list that clears the filter / search.
  ///
  /// In en, this message translates to:
  /// **'Show all'**
  String get commonShowAll;

  /// Button under a paged list that reads its next page.
  ///
  /// In en, this message translates to:
  /// **'Load more'**
  String get listLoadMore;

  /// Footer of a paged list while more rows exist on the server: rows shown of the server's total. Announced as a live region.
  ///
  /// In en, this message translates to:
  /// **'Showing {shown} of {total}'**
  String listShowingCount(int shown, int total);

  /// Footer of a paged list once every row is loaded; count is the server's total.
  ///
  /// In en, this message translates to:
  /// **'{count, plural, one {Showing the only item} other {Showing all {count}}}'**
  String listShowingAll(int count);

  /// Footer of a paged list when reading the next page failed; the rows shown are still live and Load more retries.
  ///
  /// In en, this message translates to:
  /// **'Couldn\'t load more.'**
  String get listLoadMoreFailed;

  /// Invoices list first-load failure carrying the server's own reason. A connection failure uses commonLoadErrorConnection instead.
  ///
  /// In en, this message translates to:
  /// **'Couldn\'t load invoices: {error}'**
  String invoicesLoadErrorPrefix(String error);

  /// Approvals queue first-load failure carrying the server's own reason. A connection failure uses commonLoadErrorConnection instead.
  ///
  /// In en, this message translates to:
  /// **'Could not load pending approvals: {error}'**
  String approvalsLoadErrorPrefix(String error);

  /// Invoices list: a status chip, search or advanced filter leaves no rows.
  ///
  /// In en, this message translates to:
  /// **'No invoices match these filters'**
  String get invoicesFilteredEmpty;

  /// Screen-reader announcement for a status pill, e.g. 'Status: Approved'.
  ///
  /// In en, this message translates to:
  /// **'Status: {label}'**
  String statusPillAnnounce(String label);

  /// Vendor lifecycle status.
  ///
  /// In en, this message translates to:
  /// **'Active'**
  String get vendorStatusActive;

  /// No description provided for @vendorStatusUnverified.
  ///
  /// In en, this message translates to:
  /// **'Unverified'**
  String get vendorStatusUnverified;

  /// No description provided for @vendorStatusInactive.
  ///
  /// In en, this message translates to:
  /// **'Inactive'**
  String get vendorStatusInactive;

  /// No description provided for @vendorStatusRejected.
  ///
  /// In en, this message translates to:
  /// **'Rejected'**
  String get vendorStatusRejected;

  /// Contract lifecycle status.
  ///
  /// In en, this message translates to:
  /// **'Draft'**
  String get contractStatusDraft;

  /// No description provided for @contractStatusActive.
  ///
  /// In en, this message translates to:
  /// **'Active'**
  String get contractStatusActive;

  /// No description provided for @contractStatusExpired.
  ///
  /// In en, this message translates to:
  /// **'Expired'**
  String get contractStatusExpired;

  /// No description provided for @contractStatusTerminated.
  ///
  /// In en, this message translates to:
  /// **'Terminated'**
  String get contractStatusTerminated;

  /// No description provided for @contractStatusCancelled.
  ///
  /// In en, this message translates to:
  /// **'Cancelled'**
  String get contractStatusCancelled;

  /// Contract type.
  ///
  /// In en, this message translates to:
  /// **'Purchase'**
  String get contractTypePurchase;

  /// No description provided for @contractTypeService.
  ///
  /// In en, this message translates to:
  /// **'Service'**
  String get contractTypeService;

  /// No description provided for @contractTypeSubscription.
  ///
  /// In en, this message translates to:
  /// **'Subscription'**
  String get contractTypeSubscription;

  /// No description provided for @contractTypeLease.
  ///
  /// In en, this message translates to:
  /// **'Lease'**
  String get contractTypeLease;

  /// Service-level agreement; keep the acronym where the market uses it.
  ///
  /// In en, this message translates to:
  /// **'SLA'**
  String get contractTypeSla;

  /// Master services agreement.
  ///
  /// In en, this message translates to:
  /// **'MSA'**
  String get contractTypeMsa;

  /// Statement of work.
  ///
  /// In en, this message translates to:
  /// **'SOW'**
  String get contractTypeSow;

  /// No description provided for @contractTypeOther.
  ///
  /// In en, this message translates to:
  /// **'Other'**
  String get contractTypeOther;

  /// Exception-queue status.
  ///
  /// In en, this message translates to:
  /// **'Open'**
  String get exceptionStatusOpen;

  /// No description provided for @exceptionStatusEscalated.
  ///
  /// In en, this message translates to:
  /// **'Escalated'**
  String get exceptionStatusEscalated;

  /// No description provided for @exceptionStatusResolved.
  ///
  /// In en, this message translates to:
  /// **'Resolved'**
  String get exceptionStatusResolved;

  /// No description provided for @exceptionStatusDismissed.
  ///
  /// In en, this message translates to:
  /// **'Dismissed'**
  String get exceptionStatusDismissed;

  /// Exception severity.
  ///
  /// In en, this message translates to:
  /// **'Error'**
  String get exceptionSeverityError;

  /// No description provided for @exceptionSeverityWarning.
  ///
  /// In en, this message translates to:
  /// **'Warning'**
  String get exceptionSeverityWarning;

  /// No description provided for @exceptionSeverityInfo.
  ///
  /// In en, this message translates to:
  /// **'Info'**
  String get exceptionSeverityInfo;

  /// Where a vendor record came from: synced from the accounting system.
  ///
  /// In en, this message translates to:
  /// **'ERP'**
  String get vendorSourceErp;

  /// Vendor record created by AI extraction.
  ///
  /// In en, this message translates to:
  /// **'AI'**
  String get vendorSourceAi;

  /// Vendor record entered by hand.
  ///
  /// In en, this message translates to:
  /// **'Manual'**
  String get vendorSourceManual;

  /// Vendor source the app does not recognise.
  ///
  /// In en, this message translates to:
  /// **'Other source'**
  String get vendorSourceOther;

  /// Notification event type.
  ///
  /// In en, this message translates to:
  /// **'Invoice assigned'**
  String get notificationEventInvoiceAssigned;

  /// No description provided for @notificationEventInvoiceApproved.
  ///
  /// In en, this message translates to:
  /// **'Invoice approved'**
  String get notificationEventInvoiceApproved;

  /// No description provided for @notificationEventInvoiceRejected.
  ///
  /// In en, this message translates to:
  /// **'Invoice rejected'**
  String get notificationEventInvoiceRejected;

  /// No description provided for @notificationEventInvoicePaid.
  ///
  /// In en, this message translates to:
  /// **'Invoice paid'**
  String get notificationEventInvoicePaid;

  /// No description provided for @notificationEventContractRenewalDue.
  ///
  /// In en, this message translates to:
  /// **'Contract renewal due'**
  String get notificationEventContractRenewalDue;

  /// No description provided for @notificationEventChatMessage.
  ///
  /// In en, this message translates to:
  /// **'New message'**
  String get notificationEventChatMessage;

  /// A duplicate or fraud flag raised on an invoice whose bill is already in the accounting system (event erp_bill_flagged).
  ///
  /// In en, this message translates to:
  /// **'Flag on a bill already in the accounting system'**
  String get notificationEventErpBillFlagged;

  /// An event type this app version does not know.
  ///
  /// In en, this message translates to:
  /// **'Notification'**
  String get notificationEventOther;

  /// Announced first on an unread notification row.
  ///
  /// In en, this message translates to:
  /// **'Unread'**
  String get notificationUnread;

  /// Notification age under a minute.
  ///
  /// In en, this message translates to:
  /// **'just now'**
  String get relativeTimeJustNow;

  /// Notification age in minutes.
  ///
  /// In en, this message translates to:
  /// **'{count, plural, one {{count} minute ago} other {{count} minutes ago}}'**
  String relativeTimeMinutesAgo(int count);

  /// Notification age in hours.
  ///
  /// In en, this message translates to:
  /// **'{count, plural, one {{count} hour ago} other {{count} hours ago}}'**
  String relativeTimeHoursAgo(int count);

  /// Notification age in days (under a week).
  ///
  /// In en, this message translates to:
  /// **'{count, plural, one {{count} day ago} other {{count} days ago}}'**
  String relativeTimeDaysAgo(int count);

  /// Bell button announcement carrying the live unread count.
  ///
  /// In en, this message translates to:
  /// **'Notifications, {count} unread'**
  String notificationBellUnread(int count);

  /// App-bar action that opens the cash-flow forecast.
  ///
  /// In en, this message translates to:
  /// **'Cash flow forecast'**
  String get cashFlowButtonLabel;

  /// Row announcement prefix in multi-select mode.
  ///
  /// In en, this message translates to:
  /// **'Selected'**
  String get listRowSelected;

  /// No description provided for @listRowNotSelected.
  ///
  /// In en, this message translates to:
  /// **'Not selected'**
  String get listRowNotSelected;

  /// Row announcement fragment naming an invoice number.
  ///
  /// In en, this message translates to:
  /// **'invoice {number}'**
  String listRowInvoiceNumber(String number);

  /// Row announcement fragment: due date not yet passed.
  ///
  /// In en, this message translates to:
  /// **'due {date}'**
  String listRowDue(String date);

  /// Row announcement fragment: due date already passed.
  ///
  /// In en, this message translates to:
  /// **'past due {date}'**
  String listRowPastDue(String date);

  /// Exception row announcement fragment, e.g. 'Error severity'.
  ///
  /// In en, this message translates to:
  /// **'{severity} severity'**
  String listRowSeverity(String severity);

  /// Exception row flag: past its SLA.
  ///
  /// In en, this message translates to:
  /// **'Overdue'**
  String get listRowOverdue;

  /// Contract row announcement fragment.
  ///
  /// In en, this message translates to:
  /// **'contract {number}'**
  String listRowContractNumber(String number);

  /// Contract row announcement fragment: end date.
  ///
  /// In en, this message translates to:
  /// **'ends {date}'**
  String listRowEnds(String date);

  /// Vendor row announcement fragment.
  ///
  /// In en, this message translates to:
  /// **'code {code}'**
  String listRowVendorCode(String code);

  /// Vendor row announcement fragment: where the record came from.
  ///
  /// In en, this message translates to:
  /// **'source {source}'**
  String listRowVendorSource(String source);

  /// Vendor row announcement: how many invoices it has.
  ///
  /// In en, this message translates to:
  /// **'{count, plural, one {{count} invoice} other {{count} invoices}}'**
  String listRowInvoiceCount(int count);

  /// Compact invoice count shown on a vendor row.
  ///
  /// In en, this message translates to:
  /// **'{count, plural, one {{count} inv} other {{count} inv}}'**
  String listRowInvoiceCountShort(int count);

  /// No description provided for @legalAcceptTitle.
  ///
  /// In en, this message translates to:
  /// **'Terms and Privacy'**
  String get legalAcceptTitle;

  /// No description provided for @legalAcceptHeading.
  ///
  /// In en, this message translates to:
  /// **'Please review our updated terms'**
  String get legalAcceptHeading;

  /// No description provided for @legalAcceptIntro.
  ///
  /// In en, this message translates to:
  /// **'To keep using FeohLedger, accept the current Terms of Service and Privacy Policy. Each opens in your browser.'**
  String get legalAcceptIntro;

  /// No description provided for @legalTermsLink.
  ///
  /// In en, this message translates to:
  /// **'Terms of Service'**
  String get legalTermsLink;

  /// No description provided for @legalPrivacyLink.
  ///
  /// In en, this message translates to:
  /// **'Privacy Policy'**
  String get legalPrivacyLink;

  /// No description provided for @legalLinkHint.
  ///
  /// In en, this message translates to:
  /// **'opens in your browser'**
  String get legalLinkHint;

  /// No description provided for @legalLinkFailed.
  ///
  /// In en, this message translates to:
  /// **'Could not open the page. Visit it in a browser instead.'**
  String get legalLinkFailed;

  /// Accept screen (decisions §498): the required checkbox's label; also its accessible name.
  ///
  /// In en, this message translates to:
  /// **'I have read and accept the Terms of Service and the Privacy Policy.'**
  String get legalAcceptCheckbox;

  /// No description provided for @legalAcceptButton.
  ///
  /// In en, this message translates to:
  /// **'Accept'**
  String get legalAcceptButton;

  /// No description provided for @legalAcceptSignOut.
  ///
  /// In en, this message translates to:
  /// **'Sign out'**
  String get legalAcceptSignOut;

  /// No description provided for @legalAcceptTickRequired.
  ///
  /// In en, this message translates to:
  /// **'Tick the box to accept the Terms of Service and Privacy Policy.'**
  String get legalAcceptTickRequired;

  /// Accept screen: the server refused the versions this build carries (422 legal_acceptance_required), so the app is older than the Terms / Privacy in force.
  ///
  /// In en, this message translates to:
  /// **'This version of the app shows older Terms or an older Privacy Policy than the ones now in force, so it cannot record your acceptance. Update the app from your app store, or accept in the web app, then sign in again.'**
  String get legalAcceptAppOutdated;

  /// Invoice detail: note above Approve / Reject when the invoice is assigned to a colleague (decisions §564). Assignment is routing, not authority; also read as the buttons' semantics hint.
  ///
  /// In en, this message translates to:
  /// **'Assigned to {name} — you can still act as an approver.'**
  String invoiceDetailAssignedElsewhere(String name);

  /// Invoice detail: the same note when the assignee has no stored name.
  ///
  /// In en, this message translates to:
  /// **'Assigned to a colleague — you can still act as an approver.'**
  String get invoiceDetailAssignedElsewhereUnnamed;

  /// Payment queue row: the invoice's own due date when a payment schedule moved it; the row's date is the effective one (decisions §565).
  ///
  /// In en, this message translates to:
  /// **'rescheduled from {date}'**
  String payQueueRescheduledFrom(String date);

  /// Invoice detail: the button that voids the invoice's own bill in the accounting system (`POST /api/invoices/{id}/void-erp`, backend decisions §595).
  ///
  /// In en, this message translates to:
  /// **'Void Bill in the accounting system'**
  String get invoiceDetailVoidErp;

  /// Title of the reason dialog the Void Bill in the accounting system button opens.
  ///
  /// In en, this message translates to:
  /// **'Void this bill in the accounting system?'**
  String get invoiceDetailVoidErpTitle;

  /// Explanation above the reason field of the Void Bill in the accounting system dialog.
  ///
  /// In en, this message translates to:
  /// **'FeohLedger voids the bill in the accounting system and returns the invoice to Approved, so it can be recalled and corrected, sent again, or paid here. A bill the accounting system shows as paid or partly paid is not voided. The void is recorded in the audit trail.'**
  String get invoiceDetailVoidErpBody;

  /// Label of the required reason field of the Void Bill in the accounting system dialog; the reason lands on the audit row.
  ///
  /// In en, this message translates to:
  /// **'Why are you voiding it?'**
  String get invoiceDetailVoidErpReason;

  /// Confirm button of the Void Bill in the accounting system dialog.
  ///
  /// In en, this message translates to:
  /// **'Void Bill'**
  String get invoiceDetailVoidErpConfirm;

  /// Snackbar after the invoice's accounting system bill was voided.
  ///
  /// In en, this message translates to:
  /// **'Bill voided in the accounting system. The invoice is back to Approved.'**
  String get invoiceDetailErpBillVoided;

  /// Snackbar when the void failed with no coded refusal this build can state.
  ///
  /// In en, this message translates to:
  /// **'Could not void the bill in the accounting system — please try again'**
  String get invoiceDetailErpBillVoidFailed;

  /// Coded refusal `erp_void_no_bill`: the invoice holds no bill in the accounting system.
  ///
  /// In en, this message translates to:
  /// **'FeohLedger has no bill in the accounting system for this invoice to void.'**
  String get codedRefusalErpVoidNoBill;

  /// Coded refusal `erp_void_claimed`: a live payment or virtual card already pays the invoice.
  ///
  /// In en, this message translates to:
  /// **'FeohLedger is already paying this invoice. Void that payment or card first.'**
  String get codedRefusalErpVoidClaimed;

  /// Coded refusal `erp_void_bill_paid`: the accounting system reads the bill as paid or part-paid.
  ///
  /// In en, this message translates to:
  /// **'The accounting system shows this bill as paid or partly paid, so voiding it would not undo that. Reverse the payment in the accounting system first.'**
  String get codedRefusalErpVoidBillPaid;

  /// Coded refusal `erp_void_unsupported`: the connected accounting system's adapter cannot void a bill.
  ///
  /// In en, this message translates to:
  /// **'The connected accounting system can\'t void a bill from FeohLedger. Void it there.'**
  String get codedRefusalErpVoidUnsupported;

  /// Coded refusal `erp_void_rejected`: the accounting system refused the void.
  ///
  /// In en, this message translates to:
  /// **'The accounting system did not void the bill. Check it in the accounting system.'**
  String get codedRefusalErpVoidRejected;

  /// Coded refusal `erp_void_failed`: the accounting system was unreachable or gave no status.
  ///
  /// In en, this message translates to:
  /// **'The accounting system could not be reached, or did not say where the bill stands. Nothing was changed; try again.'**
  String get codedRefusalErpVoidFailed;

  /// Coded refusal `erp_void_unconfirmed`: the accounting system did not confirm the void.
  ///
  /// In en, this message translates to:
  /// **'The accounting system did not confirm the void. Check the bill in the accounting system before retrying.'**
  String get codedRefusalErpVoidUnconfirmed;

  /// Coded refusal `erp_void_bill_settled`: nothing owing in the accounting system but no payment either.
  ///
  /// In en, this message translates to:
  /// **'The accounting system shows nothing owing on this bill but no payment against it (a credit or a write-off). Check it in the accounting system.'**
  String get codedRefusalErpVoidBillSettled;

  /// Coded refusal `erp_void_draft_only`: this accounting system voids only draft / awaiting-approval bills.
  ///
  /// In en, this message translates to:
  /// **'The connected accounting system can void a bill from FeohLedger only while it is a draft or awaiting approval there. Reverse this one in the accounting system.'**
  String get codedRefusalErpVoidDraftOnly;

  /// Coded refusal `erp_void_bill_changed`: the invoice now holds a different bill than the one the reader saw.
  ///
  /// In en, this message translates to:
  /// **'This invoice\'s bill in the accounting system has changed since you opened it. Reopen the invoice and check its bill again.'**
  String get codedRefusalErpVoidBillChanged;

  /// Coded refusal `approval_segregation` carrying `params.chain_conflict` (backend decisions §606): the refused approver holds a seat on a chain level (`all` or `any` mode, §612) segregation leaves unable to clear, with no escalation able to fill it. The placeholder is the level's name.
  ///
  /// In en, this message translates to:
  /// **'Segregation of duties: you were involved in creating this invoice, and you hold a seat on the “{level}” approval level, so your approval there is refused and too few approvers are left to clear that level. Reject it and have it entered again by someone who is not an approver there, and change the level in the workflow definition for future invoices.'**
  String codedRefusalApprovalChainConflict(String level);

  /// Payment History status of a payment held for compliance review (`pending_compliance`): nothing was sent; a person releases or dismisses it on the web.
  ///
  /// In en, this message translates to:
  /// **'Compliance Hold'**
  String get paymentStatusPendingCompliance;

  /// Payment History: why a payment failed or is held, from its coded `failure_code` `voided` (backend services/payment_failure_codes.py). Never the free-text reason.
  ///
  /// In en, this message translates to:
  /// **'Voided'**
  String get paymentFailureVoided;

  /// Payment History: why a payment failed or is held, from its coded `failure_code` `compliance_dismissed` (backend services/payment_failure_codes.py). Never the free-text reason.
  ///
  /// In en, this message translates to:
  /// **'Compliance hold dismissed'**
  String get paymentFailureComplianceDismissed;

  /// Payment History: why a payment failed or is held, from its coded `failure_code` `compliance_hold` (backend services/payment_failure_codes.py). Never the free-text reason.
  ///
  /// In en, this message translates to:
  /// **'Held for compliance review'**
  String get paymentFailureComplianceHold;

  /// Payment History: why a payment failed or is held, from its coded `failure_code` `compliance_refusal` (backend services/payment_failure_codes.py). Never the free-text reason.
  ///
  /// In en, this message translates to:
  /// **'Refused by compliance screening'**
  String get paymentFailureComplianceRefusal;

  /// Payment History: why a payment failed or is held, from its coded `failure_code` `amount_changed` (backend services/payment_failure_codes.py). Never the free-text reason.
  ///
  /// In en, this message translates to:
  /// **'The amount owed changed before it was sent'**
  String get paymentFailureAmountChanged;

  /// Payment History: why a payment failed or is held, from its coded `failure_code` `invoice_changed` (backend services/payment_failure_codes.py). Never the free-text reason.
  ///
  /// In en, this message translates to:
  /// **'The invoice changed before it was sent'**
  String get paymentFailureInvoiceChanged;

  /// Payment History: why a payment failed or is held, from its coded `failure_code` `invoice_blocked` (backend services/payment_failure_codes.py). Never the free-text reason.
  ///
  /// In en, this message translates to:
  /// **'An open exception blocks this invoice'**
  String get paymentFailureInvoiceBlocked;

  /// Payment History: why a payment failed or is held, from its coded `failure_code` `vendor_not_active` (backend services/payment_failure_codes.py). Never the free-text reason.
  ///
  /// In en, this message translates to:
  /// **'The vendor is not active'**
  String get paymentFailureVendorNotActive;

  /// Payment History: why a payment failed or is held, from its coded `failure_code` `erp_bill` (backend services/payment_failure_codes.py). Never the free-text reason.
  ///
  /// In en, this message translates to:
  /// **'The bill in the accounting system is not open'**
  String get paymentFailureErpBill;

  /// Payment History: why a payment failed or is held, from its coded `failure_code` `pay_in_erp` (backend services/payment_failure_codes.py). Never the free-text reason.
  ///
  /// In en, this message translates to:
  /// **'This bill is paid in the accounting system, not from FeohLedger'**
  String get paymentFailurePayInErp;

  /// Payment History: why a payment failed or is held, from its coded `failure_code` `international` (backend services/payment_failure_codes.py). Never the free-text reason.
  ///
  /// In en, this message translates to:
  /// **'The international payment could not be prepared'**
  String get paymentFailureInternational;

  /// Payment History: why a payment failed or is held, from its coded `failure_code` `not_configured` (backend services/payment_failure_codes.py). Never the free-text reason.
  ///
  /// In en, this message translates to:
  /// **'The payment provider is not set up'**
  String get paymentFailureNotConfigured;

  /// Payment History: why a payment failed or is held, from its coded `failure_code` `payee_details_missing` (backend services/payment_failure_codes.py). Never the free-text reason.
  ///
  /// In en, this message translates to:
  /// **'The vendor’s payment details are missing for this method'**
  String get paymentFailurePayeeDetailsMissing;

  /// Payment History: why a payment failed or is held, from its coded `failure_code` `card` (backend services/payment_failure_codes.py). Never the free-text reason.
  ///
  /// In en, this message translates to:
  /// **'The virtual card could not be issued'**
  String get paymentFailureCard;

  /// Payment History: why a payment failed or is held, from its coded `failure_code` `duplicate_suppressed` (backend services/payment_failure_codes.py). Never the free-text reason.
  ///
  /// In en, this message translates to:
  /// **'Stopped as a possible duplicate'**
  String get paymentFailureDuplicateSuppressed;

  /// Payment History: why a payment failed or is held, from its coded `failure_code` `processor_no_answer` (backend services/payment_failure_codes.py). Never the free-text reason.
  ///
  /// In en, this message translates to:
  /// **'The processor never confirmed it'**
  String get paymentFailureProcessorNoAnswer;

  /// Payment History: why a payment failed or is held, from its coded `failure_code` `processor_error` (backend services/payment_failure_codes.py). Never the free-text reason.
  ///
  /// In en, this message translates to:
  /// **'The payment processor returned an error'**
  String get paymentFailureProcessorError;

  /// Payment History: why a payment failed or is held, from its coded `failure_code` `internal_error` (backend services/payment_failure_codes.py). Never the free-text reason.
  ///
  /// In en, this message translates to:
  /// **'An internal error stopped it'**
  String get paymentFailureInternalError;

  /// Payment History: why a payment failed or is held, from its coded `failure_code` `other` (backend services/payment_failure_codes.py). Never the free-text reason.
  ///
  /// In en, this message translates to:
  /// **'Failed (no further detail)'**
  String get paymentFailureOther;

  /// Pay screen, Runs tab: a submitted run whose only undecided payments are held for compliance review (nothing in flight).
  ///
  /// In en, this message translates to:
  /// **'Held for review'**
  String get payRunStatusHeld;

  /// Pay screen, Runs tab: appended to a run subtitle when payments in it are held for compliance review (nothing was sent for them).
  ///
  /// In en, this message translates to:
  /// **' • {count, plural, one {{count} held for compliance review} other {{count} held for compliance review}}'**
  String payRunHeldSuffix(int count);

  /// Notification event label: a payment run over the CFO threshold waits on a CFO sign-off.
  ///
  /// In en, this message translates to:
  /// **'Payment run waiting for CFO approval'**
  String get notificationEventPaymentRunAwaitingCfo;

  /// Notification event label: a CFO signed off the reader's payment run.
  ///
  /// In en, this message translates to:
  /// **'CFO approved your payment run'**
  String get notificationEventPaymentRunCfoApproved;

  /// Notification event label: the email telling a person that the time to answer their erasure request was extended bounced or was reported as spam, so an administrator must tell them.
  ///
  /// In en, this message translates to:
  /// **'An extension email did not reach a person'**
  String get notificationEventErasureExtensionUndelivered;

  /// Notification event label: the cash forecast projects a period closing below the organization's minimum balance.
  ///
  /// In en, this message translates to:
  /// **'Projected cash shortfall'**
  String get notificationEventCashShortfallProjected;

  /// Notification event label: the organization crossed a share of its monthly AI-read invoice allowance or its AI spending cap.
  ///
  /// In en, this message translates to:
  /// **'AI-read invoice usage'**
  String get notificationEventAiInvoiceUsage;

  /// Notification event label: the organization's accounting system (ERP) connection expires soon or already needs reconnecting.
  ///
  /// In en, this message translates to:
  /// **'Accounting system connection needs reconnecting'**
  String get notificationEventErpConnectionExpiring;

  /// Notification event label: the organization is near or past its share of the accounting system's (ERP's) API allowance.
  ///
  /// In en, this message translates to:
  /// **'Accounting system API allowance used'**
  String get notificationEventErpCallQuota;

  /// Notification event label: a partner linked this workspace as one of its client workspaces.
  ///
  /// In en, this message translates to:
  /// **'A partner now manages this workspace'**
  String get notificationEventPartnerLinked;

  /// Notification event label: a person's own erasure request is deferred by this workspace's open records.
  ///
  /// In en, this message translates to:
  /// **'A person\'s erasure is waiting on open records'**
  String get notificationEventErasureDeferred;

  /// Notification event label: a departing or erased member's place in active approval workflows was handed to the workspace owner.
  ///
  /// In en, this message translates to:
  /// **'Workflow approvals handed to the owner'**
  String get notificationEventApprovalsHandedOver;

  /// Create-user form and edit-roles sheet: shown under the role checkboxes while none is ticked (Create / Apply stays disabled), and the localized `user_roles_required` refusal (invite or role edit).
  ///
  /// In en, this message translates to:
  /// **'Choose at least one role.'**
  String get adminUsersRolesRequired;

  /// Title of the second-factor prompt a sensitive action (granting a role) asks for.
  ///
  /// In en, this message translates to:
  /// **'Confirm it’s you'**
  String get stepUpTitle;

  /// Second-factor prompt: the authenticator-code field.
  ///
  /// In en, this message translates to:
  /// **'Authenticator code'**
  String get stepUpCodeLabel;

  /// Second-factor prompt: the button that resends the action with the code.
  ///
  /// In en, this message translates to:
  /// **'Confirm'**
  String get stepUpConfirm;

  /// Shown when the reader cancels the second-factor prompt: the action was not saved.
  ///
  /// In en, this message translates to:
  /// **'Not saved: the second-factor confirmation was cancelled.'**
  String get stepUpCancelled;

  /// Second-factor prompt, under the title, when granting the admin / AP manager / CFO role. Mobile takes an authenticator code only (passkeys are web-only).
  ///
  /// In en, this message translates to:
  /// **'Granting the admin, AP manager or CFO role hands out authority. Enter a current code from your authenticator app. If your only second factor is a passkey, make this change in the web app.'**
  String get stepUpHintAdminRoleGrant;

  /// The coded `sensitive_step_up_required` refusal (backend api/auth.require_sensitive_step_up).
  ///
  /// In en, this message translates to:
  /// **'Confirm a current authenticator code or a registered passkey to continue.'**
  String get codedRefusalSensitiveStepUpRequired;

  /// The coded `sensitive_step_up_failed` refusal (backend api/auth.require_sensitive_step_up).
  ///
  /// In en, this message translates to:
  /// **'That authenticator code or passkey could not be verified. Confirm a current authenticator code or a registered passkey to continue.'**
  String get codedRefusalSensitiveStepUpFailed;

  /// The coded `sensitive_step_up_no_factor` refusal (backend api/auth.require_sensitive_step_up).
  ///
  /// In en, this message translates to:
  /// **'This action needs a second factor. Set up an authenticator app or a passkey on your profile first — a password alone cannot authorize it.'**
  String get codedRefusalSensitiveStepUpNoFactor;

  /// The coded `sensitive_step_up_unavailable` refusal (backend api/auth.require_sensitive_step_up).
  ///
  /// In en, this message translates to:
  /// **'This action needs two-factor authentication, which is not enabled on this deployment.'**
  String get codedRefusalSensitiveStepUpUnavailable;

  /// The coded `erasure_report_being_sent` refusal (backend api/privacy.py and api/account_privacy.py): an erasure met a scheduled report that lists the person and is being sent. Nothing was erased.
  ///
  /// In en, this message translates to:
  /// **'A scheduled report that goes to this person is being sent right now, so nothing was erased. Try again in a few minutes.'**
  String get codedRefusalErasureReportBeingSent;

  /// One part of codedRefusalErasureOpenRecords / codedRefusalUserDeleteOpenRecords: how many open records of the kind `open_invoices` (backend services/segregation_holds.KINDS) still name the person.
  ///
  /// In en, this message translates to:
  /// **'{count, plural, one {{count} unpaid invoice they entered, changed or approved} other {{count} unpaid invoices they entered, changed or approved}}'**
  String codedRefusalOpenRecordsInvoices(int count);

  /// One part of codedRefusalErasureOpenRecords / codedRefusalUserDeleteOpenRecords: how many open records of the kind `open_receiving` (backend services/segregation_holds.KINDS) still name the person.
  ///
  /// In en, this message translates to:
  /// **'{count, plural, one {{count} goods receipt they recorded, on an order still to be billed or paid} other {{count} goods receipts they recorded, on orders still to be billed or paid}}'**
  String codedRefusalOpenRecordsReceiving(int count);

  /// One part of codedRefusalErasureOpenRecords / codedRefusalUserDeleteOpenRecords: how many open records of the kind `open_quality_inspections` (backend services/segregation_holds.KINDS) still name the person.
  ///
  /// In en, this message translates to:
  /// **'{count, plural, one {{count} quality inspection they recorded, on goods still to be billed or paid} other {{count} quality inspections they recorded, on goods still to be billed or paid}}'**
  String codedRefusalOpenRecordsQualityInspections(int count);

  /// One part of codedRefusalErasureOpenRecords / codedRefusalUserDeleteOpenRecords: how many open records of the kind `open_exceptions` (backend services/segregation_holds.KINDS) still name the person.
  ///
  /// In en, this message translates to:
  /// **'{count, plural, one {{count} open payment hold their action raised} other {{count} open payment holds their actions raised}}'**
  String codedRefusalOpenRecordsExceptions(int count);

  /// One part of codedRefusalErasureOpenRecords / codedRefusalUserDeleteOpenRecords: how many open records of the kind `open_approvals` (backend services/segregation_holds.KINDS) still name the person.
  ///
  /// In en, this message translates to:
  /// **'{count, plural, one {{count} invoice waiting on them} other {{count} invoices waiting on them}}'**
  String codedRefusalOpenRecordsApprovals(int count);

  /// One part of codedRefusalErasureOpenRecords / codedRefusalUserDeleteOpenRecords: how many open records of the kind `open_approval_steps` (backend services/segregation_holds.KINDS) still name the person.
  ///
  /// In en, this message translates to:
  /// **'{count, plural, one {{count} invoice with an approval step of theirs} other {{count} invoices with an approval step of theirs}}'**
  String codedRefusalOpenRecordsApprovalSteps(int count);

  /// One part of codedRefusalErasureOpenRecords / codedRefusalUserDeleteOpenRecords: how many open records of the kind `workflow_approver` (backend services/segregation_holds.KINDS) still name the person.
  ///
  /// In en, this message translates to:
  /// **'{count, plural, one {{count} approval workflow that names them, itself or in an experiment} other {{count} approval workflows that name them, themselves or in an experiment}}'**
  String codedRefusalOpenRecordsWorkflowApprover(int count);

  /// One part of codedRefusalErasureOpenRecords / codedRefusalUserDeleteOpenRecords: how many open records of the kind `open_payment_runs` (backend services/segregation_holds.KINDS) still name the person.
  ///
  /// In en, this message translates to:
  /// **'{count, plural, one {{count} unfinished payment run they created} other {{count} unfinished payment runs they created}}'**
  String codedRefusalOpenRecordsPaymentRuns(int count);

  /// One part of codedRefusalErasureOpenRecords / codedRefusalUserDeleteOpenRecords: how many open records of the kind `open_expenses` (backend services/segregation_holds.KINDS) still name the person.
  ///
  /// In en, this message translates to:
  /// **'{count, plural, one {{count} expense report they own or keyed a line of, awaiting a decision} other {{count} expense reports they own or keyed a line of, awaiting a decision}}'**
  String codedRefusalOpenRecordsExpenses(int count);

  /// One part of codedRefusalErasureOpenRecords / codedRefusalUserDeleteOpenRecords: how many open records of the kind `open_expense_preapprovals` (backend services/segregation_holds.KINDS) still name the person.
  ///
  /// In en, this message translates to:
  /// **'{count, plural, one {{count} expense pre-approval request of theirs awaiting a decision} other {{count} expense pre-approval requests of theirs awaiting a decision}}'**
  String codedRefusalOpenRecordsExpensePreapprovals(int count);

  /// One part of codedRefusalErasureOpenRecords / codedRefusalUserDeleteOpenRecords: how many open records of the kind `open_requisitions` (backend services/segregation_holds.KINDS) still name the person.
  ///
  /// In en, this message translates to:
  /// **'{count, plural, one {{count} purchase requisition they requested or edited, not yet approved} other {{count} purchase requisitions they requested or edited, not yet approved}}'**
  String codedRefusalOpenRecordsRequisitions(int count);

  /// One part of codedRefusalErasureOpenRecords / codedRefusalUserDeleteOpenRecords: how many open records of the kind `open_vendor_changes` (backend services/segregation_holds.KINDS) still name the person.
  ///
  /// In en, this message translates to:
  /// **'{count, plural, one {{count} vendor bank or tax change they staged, waiting for a second person} other {{count} vendor bank or tax changes they staged, waiting for a second person}}'**
  String codedRefusalOpenRecordsVendorChanges(int count);

  /// One part of codedRefusalErasureOpenRecords / codedRefusalUserDeleteOpenRecords: how many open records of the kind `open_vendor_reviews` (backend services/segregation_holds.KINDS) still name the person.
  ///
  /// In en, this message translates to:
  /// **'{count, plural, one {{count} sanctions review waiting for a second person} other {{count} sanctions reviews waiting for a second person}}'**
  String codedRefusalOpenRecordsVendorReviews(int count);

  /// One part of codedRefusalErasureOpenRecords / codedRefusalUserDeleteOpenRecords: how many open records of the kind `open_portal_logins` (backend services/segregation_holds.KINDS) still name the person.
  ///
  /// In en, this message translates to:
  /// **'{count, plural, one {{count} working supplier-portal login they set up} other {{count} working supplier-portal logins they set up}}'**
  String codedRefusalOpenRecordsPortalLogins(int count);

  /// One part of codedRefusalErasureOpenRecords / codedRefusalUserDeleteOpenRecords: how many open records of the kind `recurring_templates` (backend services/segregation_holds.KINDS) still name the person.
  ///
  /// In en, this message translates to:
  /// **'{count, plural, one {{count} recurring invoice template they set up or edited that has not been ended} other {{count} recurring invoice templates they set up or edited that have not been ended}}'**
  String codedRefusalOpenRecordsRecurringTemplates(int count);

  /// One part of codedRefusalErasureOpenRecords / codedRefusalUserDeleteOpenRecords: how many open records of the kind `open_intake_requests` (backend services/segregation_holds.KINDS) still name the person.
  ///
  /// In en, this message translates to:
  /// **'{count, plural, one {{count} intake request they raised or edited that can still become a requisition} other {{count} intake requests they raised or edited that can still become a requisition}}'**
  String codedRefusalOpenRecordsIntakeRequests(int count);

  /// Coded refusal `erasure_open_records` (backend decisions §754). `parts` is the codedRefusalOpenRecords* counts, joined with semicolons.
  ///
  /// In en, this message translates to:
  /// **'This person can\'t be erased yet. Open records still name them: {parts}. Deactivate them now, which ends their access, and erase them once those records are settled.'**
  String codedRefusalErasureOpenRecords(String parts);

  /// As codedRefusalErasureOpenRecords, when the refusal counts no kind this build can name.
  ///
  /// In en, this message translates to:
  /// **'This person can\'t be erased yet: open records still name them. Deactivate them now, which ends their access, and erase them once those records are settled.'**
  String get codedRefusalErasureOpenRecordsNoList;

  /// Coded refusal `user_delete_open_records` (backend decisions §754). `parts` is the codedRefusalOpenRecords* counts, joined with semicolons.
  ///
  /// In en, this message translates to:
  /// **'This person can\'t be deleted yet. Open records still name them: {parts}. Deactivate them instead, which ends their access and keeps their history, and delete them once those records are settled.'**
  String codedRefusalUserDeleteOpenRecords(String parts);

  /// As codedRefusalUserDeleteOpenRecords, when the refusal counts no kind this build can name.
  ///
  /// In en, this message translates to:
  /// **'This person can\'t be deleted yet: open records still name them. Deactivate them instead, which ends their access and keeps their history, and delete them once those records are settled.'**
  String get codedRefusalUserDeleteOpenRecordsNoList;

  /// Coded refusal `membership_leave_open_records` (backend decisions §754, §864): the person cannot leave the workspace while open records name them.
  ///
  /// In en, this message translates to:
  /// **'You can\'t leave this workspace yet: open records here still name you (unpaid invoices, approvals, payment runs or reviews waiting for a second person), and you can\'t set aside a hold on your own records. Ask an admin: they can deactivate you now, which ends your access, or remove you from the workspace with a recorded reason. Otherwise leave once those records are settled.'**
  String get codedRefusalMembershipLeaveOpenRecords;

  /// Website (sideloaded APK) build only: heading of the non-blocking banner saying a newer app version is published (decisions §707).
  ///
  /// In en, this message translates to:
  /// **'A new version is available'**
  String get updateAvailableTitle;

  /// New-version banner body. {version} is the published version string, e.g. 1.0.1.
  ///
  /// In en, this message translates to:
  /// **'Version {version} of FeohLedger is ready to download.'**
  String updateAvailableMessage(String version);

  /// New-version banner: hides the banner for this version until the app is next launched.
  ///
  /// In en, this message translates to:
  /// **'Later'**
  String get updateAvailableLater;

  /// New-version banner: opens the website's download page in the browser.
  ///
  /// In en, this message translates to:
  /// **'Download'**
  String get updateAvailableDownload;

  /// Screen-reader label of the new-version banner's Download button. {version} is the published version string.
  ///
  /// In en, this message translates to:
  /// **'Download version {version}'**
  String updateAvailableDownloadLabel(String version);

  /// The Home tab's label in the bottom bar (the dashboard). Keep it short: five tabs share a 360dp-wide bar.
  ///
  /// In en, this message translates to:
  /// **'Home'**
  String get navHome;

  /// The More tab's label in the bottom bar: every surface that is not a tab. Keep it short.
  ///
  /// In en, this message translates to:
  /// **'More'**
  String get navMore;

  /// Approvals tab segment: the invoices awaiting the reader's decision. Half of a 360dp-wide control.
  ///
  /// In en, this message translates to:
  /// **'To approve'**
  String get approvalsSegmentToApprove;

  /// Approvals tab segment: the exception queue. Half of a 360dp-wide control.
  ///
  /// In en, this message translates to:
  /// **'Exceptions'**
  String get approvalsSegmentExceptions;

  /// Pay tab, third tab: the payment history list.
  ///
  /// In en, this message translates to:
  /// **'History'**
  String get payTabHistory;

  /// More tab section header over the reference lists (Vendors, Contracts).
  ///
  /// In en, this message translates to:
  /// **'Look up'**
  String get moreSectionLookUp;

  /// More tab section header over Inspections and Record a goods receipt.
  ///
  /// In en, this message translates to:
  /// **'Receiving'**
  String get moreSectionReceiving;

  /// More tab section header over the workspace configuration rows (Users, Workspace settings, workflows, adaptive rules).
  ///
  /// In en, this message translates to:
  /// **'Set up this workspace'**
  String get moreSectionSetUp;

  /// More tab section header over the reader's own rows (Settings, Help).
  ///
  /// In en, this message translates to:
  /// **'You'**
  String get moreSectionYou;

  /// More tab row: the quality inspections list.
  ///
  /// In en, this message translates to:
  /// **'Inspections'**
  String get moreInspections;

  /// More tab row: opens the form that records a delivery against a purchase order.
  ///
  /// In en, this message translates to:
  /// **'Record a goods receipt'**
  String get moreRecordGoodsReceipt;

  /// More tab row: the workspace's user management (admins only).
  ///
  /// In en, this message translates to:
  /// **'Users'**
  String get moreUsers;

  /// More tab row: the workspace's organization settings (admins only).
  ///
  /// In en, this message translates to:
  /// **'Workspace settings'**
  String get moreWorkspaceSettings;

  /// More tab row: the read-only approval workflow viewer (admins only).
  ///
  /// In en, this message translates to:
  /// **'Approval workflows'**
  String get moreApprovalWorkflows;

  /// More tab row: the adaptive workflow suggestions, patterns and anomalies.
  ///
  /// In en, this message translates to:
  /// **'Adaptive rules'**
  String get moreAdaptiveRules;

  /// Spoken / tooltip part of the Approvals tab badge and the To approve segment: how many invoices await the reader's decision.
  ///
  /// In en, this message translates to:
  /// **'{count, plural, =0{no invoices to approve} =1{1 invoice to approve} other{{count} invoices to approve}}'**
  String approvalsBadgeToApprove(int count);

  /// Spoken / tooltip part of the Approvals tab badge and the Exceptions segment: exceptions still open or escalated, i.e. not yet resolved.
  ///
  /// In en, this message translates to:
  /// **'{count, plural, =0{no open exceptions} =1{1 open exception} other{{count} open exceptions}}'**
  String approvalsBadgeExceptions(int count);

  /// Joins two spoken phrases: the badge's two parts, or a segment's name and its count. Translate the separator only.
  ///
  /// In en, this message translates to:
  /// **'{first}, {second}'**
  String approvalsBadgePair(String first, String second);

  /// Home tab section heading over the list of work waiting on the reader (approvals, exceptions, overdue invoices). Shown in capitals.
  ///
  /// In en, this message translates to:
  /// **'Needs you'**
  String get homeSectionNeedsYou;

  /// Home tab 'Needs you' row title: how many invoices are past their due date and still owed.
  ///
  /// In en, this message translates to:
  /// **'{count, plural, =1{1 invoice overdue} other{{count} invoices overdue}}'**
  String homeOverdueInvoices(int count);

  /// Second line of the Home 'invoices to approve' row.
  ///
  /// In en, this message translates to:
  /// **'Waiting for your decision'**
  String get homeToApproveDetail;

  /// Second line of the Home 'open exceptions' row: the exceptions are open or escalated.
  ///
  /// In en, this message translates to:
  /// **'Waiting to be resolved'**
  String get homeExceptionsDetail;

  /// Second line of the Home 'invoices overdue' row.
  ///
  /// In en, this message translates to:
  /// **'Past due and not yet paid'**
  String get homeOverdueDetail;

  /// Second line of the Home 'invoices to approve' row when the queue is in ONE currency: what those invoices are worth. {amount} is a formatted money figure such as $4,310.00.
  ///
  /// In en, this message translates to:
  /// **'{amount} in total'**
  String homeToApproveTotal(String amount);

  /// Second line of the Home 'invoices to approve' row when the queue is in TWO currencies: each currency's figure, never added together. {first} and {second} are formatted money figures.
  ///
  /// In en, this message translates to:
  /// **'{first} + {second} in total'**
  String homeToApproveTotalTwo(String first, String second);

  /// Second line of the Home 'invoices to approve' row when the queue is in three or more currencies: the first two figures, then how many other currencies are not listed. {first}/{second} are formatted money figures; {count} is the number of further currencies (at least 1).
  ///
  /// In en, this message translates to:
  /// **'{count, plural, =1{{first} + {second} + 1 more currency in total} other{{first} + {second} + {count} more currencies in total}}'**
  String homeToApproveTotalMore(int count, String first, String second);

  /// Second line of the Home 'open exceptions' row when EVERY open exception is stopping a payment from being made. {count} is the number of open exceptions (the row's title states it).
  ///
  /// In en, this message translates to:
  /// **'{count, plural, =1{It is holding a payment} other{Each one is holding a payment}}'**
  String homeExceptionsAllBlocking(int count);

  /// Second line of the Home 'open exceptions' row when SOME of the open exceptions are stopping a payment: how many of them. {count} is at least 1.
  ///
  /// In en, this message translates to:
  /// **'{count, plural, =1{1 is holding a payment} other{{count} are holding a payment}}'**
  String homeExceptionsSomeBlocking(int count);

  /// Second line of the Home 'invoices overdue' row when several invoices are overdue: how many days late the oldest one is. {days} is at least 1.
  ///
  /// In en, this message translates to:
  /// **'{days, plural, =1{The oldest is 1 day late} other{The oldest is {days} days late}}'**
  String homeOverdueOldestDays(int days);

  /// Second line of the Home 'invoices overdue' row when exactly ONE invoice is overdue: how many days late it is. {days} is at least 1.
  ///
  /// In en, this message translates to:
  /// **'{days, plural, =1{It is 1 day late} other{It is {days} days late}}'**
  String homeOverdueOnlyDays(int days);

  /// Home tab: shown instead of the 'Needs you' list when every count is known and zero.
  ///
  /// In en, this message translates to:
  /// **'Nothing needs you right now.'**
  String get homeNothingNeedsYou;

  /// Home tab: shown instead of the 'Needs you' list when nothing is listed but at least one count could not be read.
  ///
  /// In en, this message translates to:
  /// **'Some of your work couldn\'t be checked. Pull down to refresh.'**
  String get homeNeedsYouUnchecked;

  /// Home tab section heading over the due-soon and overdue totals. Shown in capitals.
  ///
  /// In en, this message translates to:
  /// **'Coming due'**
  String get homeSectionComingDue;

  /// Home tab total row: invoices due today through seven days from now.
  ///
  /// In en, this message translates to:
  /// **'Due in the next 7 days'**
  String get homeDueSoon;

  /// Home tab section heading over the bar of open amounts by days past due. Shown in capitals.
  ///
  /// In en, this message translates to:
  /// **'What you owe, by age'**
  String get homeSectionAging;

  /// Aging band: open invoices not yet past their due date.
  ///
  /// In en, this message translates to:
  /// **'Not yet due'**
  String get homeAgingNotDue;

  /// Aging band: 1 to 30 days past the due date.
  ///
  /// In en, this message translates to:
  /// **'1 to 30 days late'**
  String get homeAgingDays1to30;

  /// Aging band: 31 to 60 days past the due date.
  ///
  /// In en, this message translates to:
  /// **'31 to 60 days late'**
  String get homeAgingDays31to60;

  /// Aging band: 61 to 90 days past the due date.
  ///
  /// In en, this message translates to:
  /// **'61 to 90 days late'**
  String get homeAgingDays61to90;

  /// Aging band: more than 90 days past the due date.
  ///
  /// In en, this message translates to:
  /// **'Over 90 days late'**
  String get homeAgingOver90;

  /// Screen-reader label of the aging bar. {bands} is each band's name and amount, comma separated.
  ///
  /// In en, this message translates to:
  /// **'What you owe, by age: {bands}'**
  String homeAgingBarLabel(String bands);

  /// Home tab aging section when nothing is owed.
  ///
  /// In en, this message translates to:
  /// **'Nothing owed right now.'**
  String get homeAgingNothingOwed;

  /// Home tab total row: every invoice in the workspace.
  ///
  /// In en, this message translates to:
  /// **'All invoices'**
  String get homeAllInvoices;

  /// Home tab overview row label: the billed total (decisions §702), which leaves out rejected invoices, failed reads nobody approved and suspected duplicates. Not every invoice.
  ///
  /// In en, this message translates to:
  /// **'Total billed'**
  String get homeTotalBilled;

  /// Second line of the Home 'Total billed' row: which invoices the figure leaves out.
  ///
  /// In en, this message translates to:
  /// **'Leaves out rejected invoices, ones that couldn\'t be read and suspected duplicates'**
  String get homeTotalBilledDetail;

  /// Second line of the Home 'All invoices' count row: the count covers every status, unlike the billed total above it.
  ///
  /// In en, this message translates to:
  /// **'Every status, rejected included'**
  String get homeAllInvoicesDetail;

  /// Home tab 'Needs you' row title: invoices in review that the reader may not decide (entered by them, over their limit, or held by a named approver).
  ///
  /// In en, this message translates to:
  /// **'{count, plural, =1{1 invoice waiting for another approver} other{{count} invoices waiting for another approver}}'**
  String homeAwaitingOthers(int count);

  /// Second line of the Home 'waiting for another approver' row.
  ///
  /// In en, this message translates to:
  /// **'In review, but not yours to decide'**
  String get homeAwaitingOthersDetail;

  /// Home tab 'Needs you' row title: invoices ready for review, for a reader who cannot approve or whose own queue is not known.
  ///
  /// In en, this message translates to:
  /// **'{count, plural, =1{1 invoice waiting for review} other{{count} invoices waiting for review}}'**
  String homeAwaitingReview(int count);

  /// Second line of the Home 'waiting for review' row.
  ///
  /// In en, this message translates to:
  /// **'Ready for an approver'**
  String get homeAwaitingReviewDetail;

  /// Home tab 'Needs you' row title: invoices whose read or ERP send failed and need fixing.
  ///
  /// In en, this message translates to:
  /// **'{count, plural, =1{1 invoice needs fixing} other{{count} invoices need fixing}}'**
  String homeFailedInvoices(int count);

  /// Second line of the Home 'invoices need fixing' row.
  ///
  /// In en, this message translates to:
  /// **'Couldn\'t be read or sent'**
  String get homeFailedDetail;

  /// Screen-reader label of a Home row: its title, then its second line.
  ///
  /// In en, this message translates to:
  /// **'{title}, {detail}'**
  String actionRowLabel(String title, String detail);

  /// Screen-reader label of a Home total row: its label, the invoice count, then the amount.
  ///
  /// In en, this message translates to:
  /// **'{label}, {count}, {amount}'**
  String totalRowLabel(String label, String count, String amount);

  /// Screen-reader name of the workspace title when it opens the switcher.
  ///
  /// In en, this message translates to:
  /// **'{name}, switch workspace'**
  String workspaceSwitchLabel(String name);

  /// Heading of the workspace switcher sheet.
  ///
  /// In en, this message translates to:
  /// **'Your workspaces'**
  String get workspaceSheetTitle;

  /// Marks the workspace the session is signed in to, in the switcher.
  ///
  /// In en, this message translates to:
  /// **'Current workspace'**
  String get workspaceCurrentLabel;

  /// Badge on a workspace the account owns.
  ///
  /// In en, this message translates to:
  /// **'Owner'**
  String get workspaceOwnerBadge;

  /// Shown in the switcher when the list of workspaces could not be read.
  ///
  /// In en, this message translates to:
  /// **'Couldn’t load your workspaces.'**
  String get workspaceLoadFailed;

  /// Shown in the switcher when the server lists no workspace.
  ///
  /// In en, this message translates to:
  /// **'No workspaces to show.'**
  String get workspaceEmpty;

  /// Second line of a workspace that cannot be chosen in the switcher because it has no sign-in address.
  ///
  /// In en, this message translates to:
  /// **'Can’t be opened from here: this workspace has no sign-in address.'**
  String get workspaceNoSignIn;

  /// Screen-reader name of another workspace in the switcher; tapping starts the switch.
  ///
  /// In en, this message translates to:
  /// **'Switch to {name}'**
  String workspaceSwitchRowLabel(String name);

  /// Title of the dialog confirming a workspace switch.
  ///
  /// In en, this message translates to:
  /// **'Switch to {name}?'**
  String workspaceSwitchConfirmTitle(String name);

  /// Body of the switch confirmation. {current} is the workspace being left.
  ///
  /// In en, this message translates to:
  /// **'You’ll be signed out of {current} on this phone, then asked to sign in to the other workspace.'**
  String workspaceSwitchConfirmBody(String current);

  /// Confirm button of the workspace switch dialog.
  ///
  /// In en, this message translates to:
  /// **'Sign out and switch'**
  String get workspaceSwitchConfirmAction;

  /// Explains the "Email me my workspaces" link, in the switcher and on the sign-in screen.
  ///
  /// In en, this message translates to:
  /// **'Missing a workspace, or not sure of its name? We can send the full list to your email address.'**
  String get workspaceLookupNote;

  /// Link that opens the website page which emails a person the list of their workspaces.
  ///
  /// In en, this message translates to:
  /// **'Email me my workspaces'**
  String get workspaceLookupLink;

  /// Screen-reader suffix of the "Email me my workspaces" link.
  ///
  /// In en, this message translates to:
  /// **'opens the website'**
  String get workspaceLookupHint;

  /// Snackbar when the website could not be opened.
  ///
  /// In en, this message translates to:
  /// **'Couldn’t open the website.'**
  String get workspaceLookupFailed;

  /// Sign-in error when the account belongs to other workspaces than the one typed; a list of {count} workspaces follows.
  ///
  /// In en, this message translates to:
  /// **'{count, plural, =1{This sign-in belongs to this workspace:} other{This sign-in belongs to these workspaces:}}'**
  String loginWrongWorkspace(int count);

  /// Under the list of workspaces a refused sign-in belongs to, when they cannot be chosen by tapping.
  ///
  /// In en, this message translates to:
  /// **'Type the first part of its sign-in address in the Workspace field above, then sign in again.'**
  String get loginWrongWorkspaceHow;

  /// Screen-reader name of a workspace the sign-in screen offers after a refused sign-in; tapping fills the Workspace field.
  ///
  /// In en, this message translates to:
  /// **'Use {name}'**
  String loginUseWorkspace(String name);

  /// Error when the person was removed from the workspace while signed in.
  ///
  /// In en, this message translates to:
  /// **'You’re no longer a member of this workspace.'**
  String get sessionMembershipEnded;

  /// Error when an action needs a session signed in with the account password and this one came through single sign-on.
  ///
  /// In en, this message translates to:
  /// **'This needs a sign-in with your own password. A session from your company’s single sign-on can’t do it.'**
  String get sessionAccountProofRequired;

  /// Screen-reader announcement after choosing a workspace a refused sign-in offered: the Workspace field now holds {slug}.
  ///
  /// In en, this message translates to:
  /// **'Workspace set to {slug}'**
  String loginWorkspaceFilled(String slug);

  /// Payments history: filter chip that lists only the completed payments the US 1099 tax form leaves out because no US-dollar figure is recorded for them.
  ///
  /// In en, this message translates to:
  /// **'No USD figure'**
  String get paymentsFilterNeedsUsdFigure;

  /// Payments history: empty state while the paymentsFilterNeedsUsdFigure filter is on.
  ///
  /// In en, this message translates to:
  /// **'No payments need a US-dollar figure'**
  String get paymentsNeedsUsdFigureEmpty;

  /// Payments history row: button that opens the form to record the payment's US-dollar figure for the US 1099 tax form.
  ///
  /// In en, this message translates to:
  /// **'Record USD figure'**
  String get paymentsUsdFigureRecord;

  /// Payments history row: the same button when a figure is already recorded, so saving corrects it.
  ///
  /// In en, this message translates to:
  /// **'Correct USD figure'**
  String get paymentsUsdFigureCorrect;

  /// Payments history row: under a disabled paymentsUsdFigureCorrect button when the server's reason cannot be stated.
  ///
  /// In en, this message translates to:
  /// **'This figure can’t be changed right now.'**
  String get paymentsUsdFigureUnavailable;

  /// Title of the form that records a payment's US-dollar figure for the US 1099 tax form.
  ///
  /// In en, this message translates to:
  /// **'US-dollar figure for the 1099'**
  String get usdFigureTitle;

  /// Introduction of the US-dollar figure form. The app converts nothing: the person states the figure.
  ///
  /// In en, this message translates to:
  /// **'This payment was not made in US dollars. Enter what it came to in dollars and the rate you used. Nothing is converted for you.'**
  String get usdFigureIntro;

  /// US-dollar figure form: what the payment itself paid, already formatted in its own currency.
  ///
  /// In en, this message translates to:
  /// **'Paid: {amount}'**
  String usdFigurePaid(String amount);

  /// US-dollar figure form: label of the amount field.
  ///
  /// In en, this message translates to:
  /// **'Amount in US dollars'**
  String get usdFigureAmount;

  /// US-dollar figure form: label of the field naming where the exchange rate came from.
  ///
  /// In en, this message translates to:
  /// **'Rate source'**
  String get usdFigureSource;

  /// US-dollar figure form: helper text under usdFigureSource.
  ///
  /// In en, this message translates to:
  /// **'Where the rate came from, such as your bank or a published yearly average.'**
  String get usdFigureSourceHint;

  /// US-dollar figure form: label of the date the exchange rate is of.
  ///
  /// In en, this message translates to:
  /// **'Rate date'**
  String get usdFigureAsOf;

  /// US-dollar figure form: shown in the usdFigureAsOf field until a date is picked.
  ///
  /// In en, this message translates to:
  /// **'Choose a date'**
  String get usdFigureAsOfNotChosen;

  /// US-dollar figure form: error under the amount field.
  ///
  /// In en, this message translates to:
  /// **'Enter dollars and cents, more than zero.'**
  String get usdFigureAmountInvalid;

  /// US-dollar figure form: error under the rate source field.
  ///
  /// In en, this message translates to:
  /// **'Say where the rate came from.'**
  String get usdFigureSourceRequired;

  /// US-dollar figure form: error under the rate date field.
  ///
  /// In en, this message translates to:
  /// **'Enter the rate’s date, today or earlier.'**
  String get usdFigureDateInvalid;

  /// US-dollar figure form: the submit button when no figure is recorded yet.
  ///
  /// In en, this message translates to:
  /// **'Record figure'**
  String get usdFigureSubmit;

  /// US-dollar figure form: the submit button when a figure is already recorded.
  ///
  /// In en, this message translates to:
  /// **'Save correction'**
  String get usdFigureSaveCorrection;

  /// US-dollar figure form: the submit button after the server asked whether a figure far from the exchange rate is right. The amount arrives formatted in US dollars.
  ///
  /// In en, this message translates to:
  /// **'Save {amount} anyway'**
  String usdFigureConfirm(String amount);

  /// US-dollar figure form: generic failure when the server's reason cannot be stated.
  ///
  /// In en, this message translates to:
  /// **'Could not record the US-dollar figure'**
  String get usdFigureFailed;

  /// Toast after a payment's US-dollar figure was recorded.
  ///
  /// In en, this message translates to:
  /// **'US-dollar figure recorded'**
  String get usdFigureDone;

  /// Coded refusal `payment_usd_figure_not_completed`.
  ///
  /// In en, this message translates to:
  /// **'A US-dollar figure can be recorded only once the payment has completed.'**
  String get codedRefusalUsdFigureNotCompleted;

  /// Coded refusal `payment_usd_figure_established` with a basis this build does not know.
  ///
  /// In en, this message translates to:
  /// **'This payment already has a US-dollar figure. Nothing needs recording.'**
  String get codedRefusalUsdFigureEstablished;

  /// Coded refusal `payment_usd_figure_established`, basis `source_amount`.
  ///
  /// In en, this message translates to:
  /// **'This payment already has its US-dollar figure: the amount debited when it was sent. Nothing needs recording.'**
  String get codedRefusalUsdFigureEstablishedSourceAmount;

  /// Coded refusal `payment_usd_figure_established`, basis `invoice_currency`.
  ///
  /// In en, this message translates to:
  /// **'This payment was made in US dollars, so its own amount is the figure. Nothing needs recording.'**
  String get codedRefusalUsdFigureEstablishedInvoiceCurrency;

  /// Coded refusal `payment_usd_figure_as_of_future`.
  ///
  /// In en, this message translates to:
  /// **'The rate\'s date can\'t be in the future. Enter the date the rate is for.'**
  String get codedRefusalUsdFigureAsOfFuture;

  /// Coded refusal `payment_usd_figure_as_of_out_of_range`: both dates arrive already localized.
  ///
  /// In en, this message translates to:
  /// **'Enter a rate date from {earliest} to {latest} for this payment.'**
  String codedRefusalUsdFigureAsOfOutOfRange(String earliest, String latest);

  /// Coded refusal `payment_usd_figure_year_filed`: the tax year, such as 2026.
  ///
  /// In en, this message translates to:
  /// **'1099s for {year} have been filed, so this payment\'s US-dollar figure can no longer be changed. A correction now needs a corrected 1099, which can\'t be filed here.'**
  String codedRefusalUsdFigureYearFiled(String year);

  /// Coded refusal `payment_usd_figure_filing_in_progress`: the tax year, such as 2026.
  ///
  /// In en, this message translates to:
  /// **'1099s for {year} are being filed right now. Try again once the filing has finished.'**
  String codedRefusalUsdFigureFilingInProgress(String year);

  /// Coded refusal `payment_usd_figure_implausible` (backend decisions §908): a question, not a wall. The rate, the localized date and the expected figure formatted in US dollars.
  ///
  /// In en, this message translates to:
  /// **'At a rate of {rate} on {date}, this payment comes to about {expected}, which is far from the figure you entered. Check the amount, or save it anyway if it is right.'**
  String codedRefusalUsdFigureImplausible(
    String rate,
    String date,
    String expected,
  );

  /// The same question when the server's rate, date or expected figure cannot be stated.
  ///
  /// In en, this message translates to:
  /// **'This figure is far from what the exchange rate for that date gives. Check the amount, or save it anyway if it is right.'**
  String get codedRefusalUsdFigureImplausibleNoFigures;

  /// Settings → the account's address section (backend decisions §952, decisions §974): its heading.
  ///
  /// In en, this message translates to:
  /// **'Email address'**
  String get accountEmailHeading;

  /// No description provided for @accountEmailHint.
  ///
  /// In en, this message translates to:
  /// **'You sign in with this address in every workspace. To change it, confirm from the new address first.'**
  String get accountEmailHint;

  /// No description provided for @accountEmailChange.
  ///
  /// In en, this message translates to:
  /// **'Change address'**
  String get accountEmailChange;

  /// No description provided for @accountEmailAgain.
  ///
  /// In en, this message translates to:
  /// **'Use a different address'**
  String get accountEmailAgain;

  /// No description provided for @accountEmailCancel.
  ///
  /// In en, this message translates to:
  /// **'Cancel the change'**
  String get accountEmailCancel;

  /// No description provided for @accountEmailCancelled.
  ///
  /// In en, this message translates to:
  /// **'The change was cancelled'**
  String get accountEmailCancelled;

  /// No description provided for @accountEmailCancelFailed.
  ///
  /// In en, this message translates to:
  /// **'The change couldn’t be cancelled. Try again.'**
  String get accountEmailCancelFailed;

  /// The waiting address change: the address the link was mailed to and the localized date and time the link stops working.
  ///
  /// In en, this message translates to:
  /// **'We sent an email to {email}. Your address changes when you confirm from there, before {expires}.'**
  String accountEmailPending(String email, String expires);

  /// No description provided for @accountEmailLoadFailed.
  ///
  /// In en, this message translates to:
  /// **'Your address settings couldn’t be loaded.'**
  String get accountEmailLoadFailed;

  /// Why this session may not change the address: it was opened by a workspace's identity provider (`account_proof_required`).
  ///
  /// In en, this message translates to:
  /// **'To change your address, sign in with your own password, and your second factor if you have one.'**
  String get accountEmailNeedsProof;

  /// Why the address cannot be changed (`email_change_managed`). Names no workspace.
  ///
  /// In en, this message translates to:
  /// **'Your address can’t be changed here. A workspace you belong to, or belonged to, finds you by it through single sign-on or its directory. Ask its administrator.'**
  String get accountEmailManaged;

  /// Why the address cannot be changed (`email_change_ownership_open`).
  ///
  /// In en, this message translates to:
  /// **'Your address can’t be changed while an ownership claim, dispute or invitation that involves you is open.'**
  String get accountEmailOwnershipOpen;

  /// No description provided for @accountEmailDialogTitle.
  ///
  /// In en, this message translates to:
  /// **'Change your email address'**
  String get accountEmailDialogTitle;

  /// No description provided for @accountEmailDialogBody.
  ///
  /// In en, this message translates to:
  /// **'We’ll email a link to the new address and tell your present one. Nothing changes until you open the link and confirm.'**
  String get accountEmailDialogBody;

  /// No description provided for @accountEmailNewLabel.
  ///
  /// In en, this message translates to:
  /// **'New email address'**
  String get accountEmailNewLabel;

  /// No description provided for @accountEmailSend.
  ///
  /// In en, this message translates to:
  /// **'Send link'**
  String get accountEmailSend;

  /// No description provided for @accountEmailSending.
  ///
  /// In en, this message translates to:
  /// **'Sending…'**
  String get accountEmailSending;

  /// No description provided for @accountEmailAddressInvalid.
  ///
  /// In en, this message translates to:
  /// **'Enter a valid email address.'**
  String get accountEmailAddressInvalid;

  /// No description provided for @accountEmailSameAddress.
  ///
  /// In en, this message translates to:
  /// **'That is already your account’s address.'**
  String get accountEmailSameAddress;

  /// No description provided for @accountEmailUnavailable.
  ///
  /// In en, this message translates to:
  /// **'Your address couldn’t be changed just now, so nothing changed. Try again.'**
  String get accountEmailUnavailable;

  /// No description provided for @accountStepUpPassword.
  ///
  /// In en, this message translates to:
  /// **'To confirm it’s you, enter your password.'**
  String get accountStepUpPassword;

  /// The account step-up on the phone: password and authenticator code. Passkeys are web-only.
  ///
  /// In en, this message translates to:
  /// **'To confirm it’s you, enter your password and a current code from your authenticator app. If your only second factor is a passkey, do this in the web app.'**
  String get accountStepUpBoth;

  /// The account step-up on the phone for an account with no usable password: authenticator code only. Passkeys are web-only.
  ///
  /// In en, this message translates to:
  /// **'To confirm it’s you, enter a current code from your authenticator app. If your only second factor is a passkey, do this in the web app.'**
  String get accountStepUpCode;

  /// A wrong password or code at the account step-up (`step_up_failed`).
  ///
  /// In en, this message translates to:
  /// **'That password or code wasn’t accepted. Check it and try again.'**
  String get accountStepUpFailed;

  /// No description provided for @accountStepUpRateLimited.
  ///
  /// In en, this message translates to:
  /// **'Too many attempts. Wait a while and try again.'**
  String get accountStepUpRateLimited;

  /// The limiter's 429 (`rate_limited`), its wait rounded up to whole minutes.
  ///
  /// In en, this message translates to:
  /// **'Too many attempts. Wait {minutes, plural, one {{minutes} minute} other {{minutes} minutes}} and try again.'**
  String accountStepUpRateLimitedMinutes(int minutes);

  /// Line on a notification row whose page exists only in the web app; the row is not a button.
  ///
  /// In en, this message translates to:
  /// **'Open this in the web app'**
  String get notificationOnWeb;

  /// Line on a notification row whose screen the reader's role cannot open; the row is not a button.
  ///
  /// In en, this message translates to:
  /// **'Your role can’t open this'**
  String get notificationNoAccess;

  /// Tooltip of the button that marks one notification read, on a row that opens nothing.
  ///
  /// In en, this message translates to:
  /// **'Mark read'**
  String get notificationMarkRead;

  /// The same button as a screen reader hears it, naming the notification.
  ///
  /// In en, this message translates to:
  /// **'Mark read: {title}'**
  String notificationMarkReadNamed(String title);

  /// Snackbar: marking one notification read failed.
  ///
  /// In en, this message translates to:
  /// **'Could not mark as read'**
  String get notificationMarkReadFailed;

  /// Announced when one notification was marked read by its button.
  ///
  /// In en, this message translates to:
  /// **'Marked as read'**
  String get notificationMarkedRead;
}

class _AppLocalizationsDelegate
    extends LocalizationsDelegate<AppLocalizations> {
  const _AppLocalizationsDelegate();

  @override
  Future<AppLocalizations> load(Locale locale) {
    return SynchronousFuture<AppLocalizations>(lookupAppLocalizations(locale));
  }

  @override
  bool isSupported(Locale locale) => <String>[
    'de',
    'en',
    'es',
    'fr',
    'ja',
    'pt',
  ].contains(locale.languageCode);

  @override
  bool shouldReload(_AppLocalizationsDelegate old) => false;
}

AppLocalizations lookupAppLocalizations(Locale locale) {
  // Lookup logic when language+country codes are specified.
  switch (locale.languageCode) {
    case 'pt':
      {
        switch (locale.countryCode) {
          case 'BR':
            return AppLocalizationsPtBr();
        }
        break;
      }
  }

  // Lookup logic when only language code is specified.
  switch (locale.languageCode) {
    case 'de':
      return AppLocalizationsDe();
    case 'en':
      return AppLocalizationsEn();
    case 'es':
      return AppLocalizationsEs();
    case 'fr':
      return AppLocalizationsFr();
    case 'ja':
      return AppLocalizationsJa();
    case 'pt':
      return AppLocalizationsPt();
  }

  throw FlutterError(
    'AppLocalizations.delegate failed to load unsupported locale "$locale". This is likely '
    'an issue with the localizations generation tool. Please file an issue '
    'on GitHub with a reproducible sample app and the gen-l10n configuration '
    'that was used.',
  );
}
