// ignore_for_file: deprecated_member_use

// ignore: unused_import
import 'package:intl/intl.dart' as intl;

import 'app_localizations.dart';

// ignore_for_file: type=lint

/// The translations for Japanese (`ja`).
class AppLocalizationsJa extends AppLocalizations {
  AppLocalizationsJa([String locale = 'ja']) : super(locale);

  @override
  String get navInvoices => '請求書';

  @override
  String get navContracts => '契約';

  @override
  String get navApprovals => '承認';

  @override
  String get navVendors => '取引先';

  @override
  String get navPay => '支払';

  @override
  String get navSettings => '設定';

  @override
  String get shellAppName => 'FeohLedger';

  @override
  String get commonSave => '保存';

  @override
  String get commonSaving => '保存中…';

  @override
  String get commonCancel => 'キャンセル';

  @override
  String get commonLoading => '読み込み中…';

  @override
  String get commonRetry => '再試行';

  @override
  String get commonLoadErrorConnection =>
      'FeohLedger に接続できませんでした。接続を確認して再試行をタップしてください。';

  @override
  String get commonAll => 'すべて';

  @override
  String get commonSearch => '検索';

  @override
  String get commonClear => 'クリア';

  @override
  String get commonApply => '適用';

  @override
  String get commonClose => '閉じる';

  @override
  String get settingsTitle => '設定';

  @override
  String get settingsWorkspace => 'ワークスペース';

  @override
  String get settingsWorkspaceNotSet => '未設定';

  @override
  String get settingsApiServer => 'APIサーバー';

  @override
  String get settingsBiometricUnlock => '生体認証ロック解除';

  @override
  String get settingsBiometricHint => '指紋または顔でロックを解除します';

  @override
  String get settingsSignOut => 'サインアウト';

  @override
  String get settingsLanguage => '言語';

  @override
  String get settingsLanguageHint => 'アプリ全体で使用する言語を選択してください。選択内容はこの端末に保存されます。';

  @override
  String get settingsLanguageSystem => 'システムの既定値';

  @override
  String get dashboardUpcoming => '予定';

  @override
  String get dashboardOverdue => '期限超過';

  @override
  String get dashboardTopVendors => '上位の取引先';

  @override
  String get dashboardCachedBanner => 'キャッシュデータを表示中 — サーバーに接続できませんでした';

  @override
  String get dashboardLoadError => 'ダッシュボードを読み込めませんでした。接続を確認して再試行をタップしてください。';

  @override
  String get dashboardRefreshFailed =>
      '更新できませんでした。最後に読み込んだ数値を表示しています。「再試行」をタップしてください。';

  @override
  String get dashboardOverview => '概要';

  @override
  String get dashboardEmpty => '請求書はまだありません。取り込んだ請求書やアップロードした請求書がここに表示されます。';

  @override
  String get dashboardTopVendorsEmpty => '取引先別の支出はまだありません。';

  @override
  String dashboardInvoiceCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count件の請求書',
    );
    return '$_temp0';
  }

  @override
  String get partialConversionCurrencyFallback => '報告通貨';

  @override
  String dashboardKpiUnconverted(String label, int count, String currency) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count 件',
    );
    return '$label：一部未換算 — $currency への為替レートがない請求書 $_temp0 を額面のまま計上しているため、合計にはその分だけ通貨が混在しています。';
  }

  @override
  String dashboardAgingUnconverted(int count, String currency) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count 件',
    );
    return '一部未換算：$currency への為替レートがない請求書 $_temp0 を額面のまま計上しているため、下の各区分はその分だけ通貨が混在しています。';
  }

  @override
  String dashboardTopVendorsUnconverted(int count, String currency) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count 件',
    );
    return '一部未換算：$currency への為替レートがない請求書 $_temp0 を額面のまま計上しているため、これらの取引先は同一通貨で並べられていません。順位を判断する前に不足しているレートを登録してください。';
  }

  @override
  String dashboardVendorFaceValueCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'うち $count 件は額面のまま',
    );
    return '$_temp0';
  }

  @override
  String get invoicesSearchHint => '請求書を検索…';

  @override
  String get invoicesSearchAria => '請求書を検索';

  @override
  String get invoicesAdvancedSearch => '詳細検索';

  @override
  String get invoicesAdvancedSearchActive => '詳細検索、フィルター適用中';

  @override
  String get invoicesCaptureInvoice => '請求書を撮影';

  @override
  String get invoicesCaptureInvoiceLabel => '請求書を撮影';

  @override
  String get invoicesEmpty => '請求書が見つかりません';

  @override
  String get invoicesFilterAll => 'すべて';

  @override
  String get invoicesFilterNew => '新規';

  @override
  String get invoicesFilterPending => '保留中';

  @override
  String get invoicesFilterReview => '確認';

  @override
  String get invoicesFilterApproved => '承認済み';

  @override
  String get invoicesFilterRejected => '却下';

  @override
  String get invoicesFilterPaid => '支払済み';

  @override
  String get invoicesFilterOverdue => '期限超過';

  @override
  String get invoicesFilterFailed => '失敗';

  @override
  String get invoicesColInvoiceNumber => '請求書番号';

  @override
  String get invoicesColVendor => '取引先';

  @override
  String get invoicesColAmount => '金額';

  @override
  String get invoicesColDueDate => '支払期限';

  @override
  String get invoicesColStatus => 'ステータス';

  @override
  String get notificationsTitle => '通知';

  @override
  String get notificationsMarkAllRead => 'すべて既読にする';

  @override
  String get notificationsMarkAllReadLabel => 'すべての通知を既読にする';

  @override
  String get notificationsFilterUnread => '未読';

  @override
  String get notificationsAllMarkedRead => 'すべての通知を既読にしました';

  @override
  String get notificationsCouldNotMarkAll => 'すべてを既読にできませんでした';

  @override
  String get notificationsEmptyUnread => '未読の通知はありません';

  @override
  String get notificationsEmpty => '通知はありません';

  @override
  String get notificationsNothingYet => 'まだ何もありません';

  @override
  String notificationsLoadErrorPrefix(String error) {
    return '通知を読み込めませんでした: $error';
  }

  @override
  String get vendorsTitle => '取引先';

  @override
  String get vendorsSyncErp => 'ERPから同期';

  @override
  String get vendorsSyncErpLabel => 'ERPから取引先を同期';

  @override
  String get vendorsSearchHint => '取引先を検索…';

  @override
  String get vendorsFilterUnverified => '未確認';

  @override
  String get vendorsFilterActive => '有効';

  @override
  String get vendorsFilterInactive => '無効';

  @override
  String get vendorsFilterRejected => '却下';

  @override
  String get vendorsEmpty => '取引先が見つかりません';

  @override
  String vendorsLoadErrorPrefix(String error) {
    return '取引先を読み込めませんでした: $error';
  }

  @override
  String get vendorActionVerify => '確認';

  @override
  String get vendorActionReject => '却下';

  @override
  String get vendorUnverifiedLabel => '未確認の取引先';

  @override
  String get vendorVerifyHint => '支払い対象にする';

  @override
  String get vendorRejectHint => '無効／重複としてマーク';

  @override
  String get vendorVerified => '取引先を確認しました';

  @override
  String get vendorRejected => '取引先を却下しました';

  @override
  String vendorRejectConfirmTitle(String name) {
    return '$nameを却下しますか？';
  }

  @override
  String vendorRejectConfirmBody(String name) {
    return '$nameは却下済みとなります。この取引先に発行された有効なバーチャルカードはすべて取り消されます。';
  }

  @override
  String vendorCardsNotClosed(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count枚のバーチャルカードをカード発行会社で取り消せず、まだ有効です。Webアプリから再試行してください。',
    );
    return '$_temp0';
  }

  @override
  String vendorCardsRequireVoid(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count枚のバーチャルカードは予定済みの支払に紐づいており、まだ有効です。カードを取り消すにはその支払を無効にしてください。',
    );
    return '$_temp0';
  }

  @override
  String get vendorActionFailed => '操作に失敗しました';

  @override
  String vendorSyncFailed(String error) {
    return 'ERP同期に失敗しました: $error';
  }

  @override
  String get exceptionsFilterOpen => '未処理';

  @override
  String get exceptionsFilterEscalated => 'エスカレーション済み';

  @override
  String get exceptionsFilterResolved => '解決済み';

  @override
  String get exceptionsFilterDismissed => '却下済み';

  @override
  String get exceptionsEmpty => '例外はありません';

  @override
  String get exceptionsQueueClear => '例外キューは空です';

  @override
  String get exceptionActionResolve => '解決';

  @override
  String get exceptionActionEscalate => 'エスカレーション';

  @override
  String get exceptionActionDismiss => '却下';

  @override
  String get exceptionResolved => '例外を解決しました';

  @override
  String get exceptionEscalated => '例外をエスカレーションしました';

  @override
  String get exceptionDismissed => '例外を却下しました';

  @override
  String get exceptionActionFailed => '操作に失敗しました';

  @override
  String get paymentsEmpty => '支払いはありません';

  @override
  String paymentsLoadErrorPrefix(String error) {
    return '支払を読み込めませんでした: $error';
  }

  @override
  String paymentsUsdReported(String amount) {
    return '1099 用の米ドル額: $amount';
  }

  @override
  String paymentsUsdRateSource(String source) {
    return 'レートの出典: $source';
  }

  @override
  String paymentsUsdRateDate(String date) {
    return 'レートの日付: $date';
  }

  @override
  String get paymentStatusPending => '保留中';

  @override
  String get paymentStatusProcessing => '処理中';

  @override
  String get paymentStatusCompleted => '完了';

  @override
  String get paymentStatusFailed => '失敗';

  @override
  String get paymentStatusCancelled => 'キャンセル済み';

  @override
  String get paymentStatusSubmitted => '送信済み';

  @override
  String get paymentStatusVoided => '無効化済み';

  @override
  String get approvalsAllCaughtUp => 'すべて完了しました！';

  @override
  String get approvalsNoneWaiting => '承認待ちの請求書はありません';

  @override
  String approvalsPendingCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count件の請求書が承認待ち',
    );
    return '$_temp0';
  }

  @override
  String get approvalActionApprove => '承認';

  @override
  String get approvalActionReject => '却下';

  @override
  String get approvalApproved => '請求書を承認しました';

  @override
  String get captureTitle => '請求書を撮影';

  @override
  String get captureChange => '変更';

  @override
  String get captureUpload => 'アップロード';

  @override
  String get captureUploading => 'アップロード中…';

  @override
  String get captureEmptyPrompt => '写真を撮影、ギャラリーから選択、またはファイルを選択してください';

  @override
  String get captureCamera => 'カメラ';

  @override
  String get captureGallery => 'ギャラリー';

  @override
  String get captureChooseFile => 'ファイルを選択';

  @override
  String get captureSupportedFormats => 'PDF、PNG、JPG、TIFFに対応';

  @override
  String get captureUploadSuccess => '請求書を正常にアップロードしました';

  @override
  String captureUploadFailedStatus(int status, String message) {
    return 'アップロードに失敗しました（$status）: $message';
  }

  @override
  String captureUploadFailed(String error) {
    return 'アップロードに失敗しました: $error';
  }

  @override
  String captureSelectedDocument(String name) {
    return '選択した書類: $name';
  }

  @override
  String get capturePdfReady => 'PDF書類をアップロードする準備ができました';

  @override
  String get advSearchTitle => '詳細検索';

  @override
  String get advSearchClose => '詳細検索を閉じる';

  @override
  String get advSearchVendor => '取引先';

  @override
  String get advSearchPoNumber => '発注番号';

  @override
  String get advSearchMinAmount => '最小金額';

  @override
  String get advSearchMaxAmount => '最大金額';

  @override
  String get advSearchDueFrom => '期限開始';

  @override
  String get advSearchDueTo => '期限終了';

  @override
  String get advSearchAny => '指定なし';

  @override
  String get advSearchInvalidAmount => '有効な金額を入力してください（例: 1000）';

  @override
  String get advSearchCurrency => '通貨';

  @override
  String get advSearchInvalidCurrency => '3文字の通貨コードを入力してください（例: USD、KWD）';

  @override
  String get advSearchMinMaxError => '最小値は最大値を超えてはいけません';

  @override
  String advSearchClearField(String label) {
    return '$labelをクリア';
  }

  @override
  String advSearchDateFieldHint(String label, String value) {
    return '$label、現在 $value。ダブルタップで変更します。';
  }

  @override
  String get invoiceDetailTitle => '請求書の詳細';

  @override
  String get invoiceDetailEdit => '編集';

  @override
  String get invoiceDetailEditLabel => '請求書を編集';

  @override
  String get invoiceDetailRetry => '再試行';

  @override
  String invoiceDetailErrorPrefix(String error) {
    return 'エラー: $error';
  }

  @override
  String get invoiceDetailNoChanges => '保存する変更はありません';

  @override
  String get invoiceDetailUpdated => '請求書を更新しました';

  @override
  String invoiceDetailUpdateFailed(String error) {
    return '変更を保存できませんでした: $error';
  }

  @override
  String glChartRefusalForeign(int count, String codes) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '勘定科目',
    );
    return '$_temp0 $codes はこの請求書ではなく、別の事業体の勘定科目表に属しています。';
  }

  @override
  String glChartRefusalRetired(int count, String codes) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '勘定科目',
    );
    return '$_temp0 $codes はこの請求書の勘定科目表で廃止されています。';
  }

  @override
  String glChartRefusalUnknown(int count, String codes) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '勘定科目',
    );
    return '$_temp0 $codes はこの請求書の勘定科目表にありません。';
  }

  @override
  String get glChartRefusalPick =>
      '請求書自身の勘定科目表(共通の勘定科目と、その事業体独自の勘定科目)からコードを選択してください。';

  @override
  String get glChartRefusalPickActive =>
      '請求書自身の勘定科目表(共通の勘定科目と、その事業体独自の勘定科目)から有効なコードを選択してください。';

  @override
  String glChartRefusalOnLines(String reasons) {
    return '明細行: $reasons';
  }

  @override
  String get codedRefusalApprovalSegregation =>
      'あなたはこの請求書を作成または変更したため、別の人が承認する必要があります。';

  @override
  String get codedRefusalApprovalSoleUser =>
      'このワークスペースのユーザーはあなただけのため、まだ他の誰も承認できません。承認者として2人目を招待するか、承認ステップで職務分掌をオフにしてください（Web で設定）。';

  @override
  String codedRefusalApprovalNamedOthers(int n) {
    String _temp0 = intl.Intl.pluralLogic(
      n,
      locale: localeName,
      other: '指定された他の承認者$n人が承認できます。',
    );
    return '$_temp0';
  }

  @override
  String get codedRefusalApprovalNoNamedOthers =>
      '指定された他の承認者も承認できません。管理者に承認ステップの変更を依頼してください。';

  @override
  String get approvalRecordedPartial => '承認を記録しました。この請求書が承認済みになるには、さらに承認が必要です。';

  @override
  String get approvalSwipeConfirmTitle => 'この請求書を承認しますか？';

  @override
  String get approvalSwipeConfirmBody =>
      'スワイプは元に戻せません。後で承認を取り消すには、理由を添えて承認の取り消しを行う必要があります。';

  @override
  String get settingsPushNotifications => 'プッシュ通知';

  @override
  String get settingsPushNotLive =>
      'まだ利用できません：FeohLedger はまだプッシュ通知を送信しません。新しい承認やアラートはベルに表示され、メールでも届きます。';

  @override
  String get codedRefusalApprovalSegregationReceiver =>
      'あなたはこの請求書に対応する入荷を記録したため、別の人が承認する必要があります。';

  @override
  String get codedRefusalApprovalSegregationInspector =>
      'あなたはこの請求書に対応する商品の品質検査を記録したため、別の人が承認する必要があります。';

  @override
  String get codedRefusalInvoiceStaleApproval =>
      'この請求書は読み込み後に変更されています。再読み込みし、最新の内容を確認してから承認してください。';

  @override
  String get codedRefusalInvoiceCurrencyHasPayments =>
      'この請求書には支払いの記録があるため、通貨を変更できません。支払いは請求書の現在の通貨で支払われた金額を記録しています。';

  @override
  String get codedRefusalInvoiceAmountsHavePayments =>
      'この請求書には支払いの記録があるため、金額と明細行を変更できません。支払いはこの請求書に対して支払われた内容を記録しています。クレジットメモまたは新しい請求書で訂正してください。';

  @override
  String get codedRefusalInvoicePayeeHasPayments =>
      'この請求書には支払いの記録があるため、仕入先、送金先住所、支払方法を変更できません。支払いは誰に支払われたかを記録しています。別の支払先には新しい請求書が必要です。';

  @override
  String get codedRefusalApprovalLevelReuse =>
      'このチェーンのレベルをすでに承認しています。別の承認者が必要です。';

  @override
  String codedRefusalApprovalSeatNeededLater(String level) {
    return 'ここで承認すると、後のレベル「$level」の承認者が足りなくなります。このチェーンで1人が承認できるのは1つのレベルだけです。このレベルは別の人が承認する必要があります。ほかに承認できる人がいない場合は、請求書を却下し、ワークフロー定義のレベルを変更した後に再入力してもらってください。';
  }

  @override
  String codedRefusalApprovalWaitForEscalation(String level) {
    return '「$level」はまだ承認しないでください。このレベルの別の承認者の枠は、レベルがエスカレーションされるまで埋められず、エスカレーション後にあなたの承認が必要になります。1人が同じレベルを承認できるのは1回だけなので、今承認すると承認者が足りなくなります。レベルがエスカレーションされるまで待ってから承認してください。';
  }

  @override
  String codedRefusalWorkflowApprovalInvalid(int step, String field) {
    return 'ステップ $step: 「$field」の値が正しくありません。';
  }

  @override
  String codedRefusalWorkflowApprovalLevelInvalid(
    int step,
    int level,
    String field,
  ) {
    return 'ステップ $step、承認レベル $level: 「$field」の値が正しくありません。';
  }

  @override
  String codedRefusalWorkflowApprovalReplaceSteps(String problem) {
    return '$problemこの請求書は登録時のステップのまま処理されるため、ワークフローを修正しても変わりません。ワークフローを正しくしてから、管理者がウェブサイトでこの請求書を開き、「承認ステップを置き換える」を選択してください。';
  }

  @override
  String get codedRefusalApprovalMaxUnusable => '承認ステップの請求書上限額が使用できない値です。';

  @override
  String codedRefusalWorkflowApprovalEnterAgain(String problem) {
    return '$problemこの請求書は登録時のステップのまま処理されるため、ワークフローを修正しても変わりません。ワークフローを正しくしてから、請求書を削除して登録し直してください。';
  }

  @override
  String get codedRefusalApprovalNotNamedApprover => 'このステップの承認者として認められていません。';

  @override
  String codedRefusalApprovalMaxExceeded(String amount, String limit) {
    return '請求額 $amount が上限額 $limit を超えています。';
  }

  @override
  String get codedRefusalApprovalMaxMisconfigured =>
      'このワークフローの承認ステップの請求書上限額が使用できない値です。管理者がワークフロー定義を修正するまで承認はできません。';

  @override
  String codedRefusalApprovalCfoRequired(String amount, String limit) {
    return '請求額 $amount が $limit を超えています。CFO の承認が必要です。';
  }

  @override
  String codedRefusalApprovalCfoRequiredUnknownLimit(String amount) {
    return '請求額 $amount が設定された上限を超えています。CFO の承認が必要です。';
  }

  @override
  String codedRefusalApprovalCfoStructuringInexpressible(
    int days,
    String currency,
  ) {
    String _temp0 = intl.Intl.pluralLogic(
      days,
      locale: localeName,
      other: '過去 $days 日間',
    );
    return 'この仕入先の別の請求書（$_temp0）を上限の通貨である $currency で表せないため、この仕入先の合計支出を上限と照合できません。CFO の承認が必要です。';
  }

  @override
  String codedRefusalGateStructuring(
    String recent,
    int days,
    String aggregate,
  ) {
    String _temp0 = intl.Intl.pluralLogic(
      days,
      locale: localeName,
      other: '過去 $days 日間',
    );
    return 'この請求書単体ではしきい値未満ですが、この仕入先の最近の他の請求書（$_temp0）の $recent と合わせると $aggregate になります。';
  }

  @override
  String codedRefusalGateInexpressible(String currency) {
    return 'この請求書は上限の通貨である $currency で表せないため、上限と照合できません。';
  }

  @override
  String codedRefusalGateMeasured(String measured, String currency) {
    return '$measured として測定しました。上限は $currency で設定されています。';
  }

  @override
  String get codedRefusalExceptionSegregationRaiser =>
      '職務分掌：この例外を発生させた操作のユーザーは、解消することもできません。エスカレーションするか、別のユーザーに判断を依頼してください。';

  @override
  String get codedRefusalExceptionSegregationImplicated =>
      '職務分掌：この請求書の作成に関与したユーザーは、その支払いを止めている例外を解消できません。エスカレーションするか、別のユーザーに判断を依頼してください。';

  @override
  String get codedRefusalExceptionSegregationApprover =>
      '職務分掌：この請求書を承認したユーザーは、その入荷または検査による保留を解消することもできません。エスカレーションするか、別のユーザーに判断を依頼してください。';

  @override
  String get invoiceDetailApproved => '請求書を承認しました';

  @override
  String get invoiceDetailApproveFailed => '請求書を承認できませんでした。もう一度お試しください';

  @override
  String get invoiceDetailRejected => '請求書を却下しました';

  @override
  String get invoiceDetailRejectFailed => '請求書を却下できませんでした。もう一度お試しください';

  @override
  String get invoiceDetailRejectTitle => '請求書を却下';

  @override
  String get invoiceDetailRejectReason => '理由';

  @override
  String get invoiceDetailReject => '却下';

  @override
  String get invoiceDetailRecall => '承認を取り消す';

  @override
  String get invoiceDetailRecallTitle => 'この承認を取り消しますか？';

  @override
  String get invoiceDetailRecallBody =>
      '請求書はレビューに戻り、金額を修正できるようになった後、承認チェーン全体による新たな承認が必要になります。職務分掌上、あなたはアップロードした人と同様に、この請求書の関係者として扱われます。元の承認は監査証跡に残ります。';

  @override
  String get invoiceDetailRecallNeedsNewSteps =>
      'この請求書自身の承認ステップは読み取れません。取り消した後は、管理者がウェブサイトでこの請求書を開いて「承認ステップを置き換える」を選択するまで、誰も承認できません。';

  @override
  String get invoiceDetailRecallReason => '取り消す理由';

  @override
  String get invoiceDetailRecalled => '承認を取り消しました。請求書はレビューに戻りました。';

  @override
  String get invoiceDetailRecallFailed => '承認を取り消せませんでした。もう一度お試しください';

  @override
  String get codedRefusalInvoiceNotRecallable =>
      '承認を取り消せるのは、承認済みの請求書、または承認後に会計システムへの送信が失敗した請求書のみです。';

  @override
  String get codedRefusalInvoiceRecallInErp =>
      '会計システムにこの請求書の支払請求がすでに登録されている可能性があり、会計システム上で支払われる可能性があります。まず、この請求書からまたは会計システムで無効化してください。その後、承認を取り消せます。';

  @override
  String get codedRefusalPaymentBlocksRecall =>
      'FeohLedgerはすでにこの請求書を支払い中です（有効な支払いがあります）。承認を取り消す前に、支払いランを取り消すか、支払いを無効にしてください。';

  @override
  String get codedRefusalCardBlocksRecall =>
      'この請求書の支払いにバーチャルカードが発行されています。承認を取り消す前に、カードを取り消してください。';

  @override
  String get codedRefusalRecallPeppolTransmitted =>
      'この請求書はすでにPEPPOLで送信されており、受信者が承認済みの文書を保持しています。クレジットノートを発行し、訂正した請求書を送信してください。承認を取り消すことはできません。';

  @override
  String get codedRefusalRecallMirrorUnsigned =>
      'この請求書はグループ会社間で振り替えられており、相手先エンティティのミラー請求書が承認済みの金額を引き継いでいます。ミラー請求書（まだ承認されていません）を削除してからこの承認を取り消し、再承認後に請求書を再度振り替えてください。';

  @override
  String get codedRefusalRecallMirrorProgressed =>
      'この請求書はグループ会社間で振り替えられており、相手先エンティティのミラー請求書はすでに承認済みか支払い中です。双方でクレジットメモを発行して訂正してください。この承認を取り消すことはできません。';

  @override
  String get codedRefusalRecallIsMirror =>
      'この請求書はグループ会社間のミラー請求書です。金額は相手先エンティティの元の請求書からコピーされています。このミラー請求書を削除し、元の請求書を訂正してから再度振り替えてください。';

  @override
  String get codedRefusalRecallNoApproverRecaller =>
      'この請求書は、あなたの承認なしでは再び承認できません。承認を取り消した人は、その請求書を再び承認できません。請求書を承認できる別の人に取り消しを依頼してください。';

  @override
  String get codedRefusalRecallNoApproverDeparted =>
      'この請求書には、このワークスペースで承認できなくなった人の承認が必要なため、再び承認できる人がいません。そのうちの1人に承認権限を戻すか、請求書を削除して登録し直してください。';

  @override
  String get codedRefusalErpVoidInProgress =>
      'この請求書は現在会計システムで無効化処理中です。数分待ってから、もう一度確認してください。';

  @override
  String get codedRefusalPaymentLockContended =>
      '更新中にこの請求書の支払いが変更されました。何も保存されていません。もう一度お試しください。';

  @override
  String get codedRefusalPartnerCapabilityRequired =>
      'このワークスペースにはパートナーアクセスがありません。管理者がウェブ版の組織設定 → パートナーアクセスで有効にできます。';

  @override
  String get codedRefusalPartnerLinkingDisabled =>
      'このプラットフォームではパートナー連携がまだ有効になっていないため、リンクコードを生成できません。サポートにお問い合わせください。';

  @override
  String invoicesBulkRejectTitle(int count) {
    return '$count件の請求書を却下';
  }

  @override
  String get commonDelete => '削除';

  @override
  String bulkSelectedCount(int count) {
    return '$count件を選択中';
  }

  @override
  String get bulkCancelSelection => '選択を解除';

  @override
  String get bulkSelectAll => 'すべて選択';

  @override
  String get bulkActionExport => 'エクスポート';

  @override
  String get bulkActionStatus => 'ステータス';

  @override
  String bulkResultWithSkipped(String result, int skipped) {
    return '$result（$skipped件をスキップ）';
  }

  @override
  String get bulkUnknownError => '不明なエラー';

  @override
  String get invoicesSelectMultiple => '複数選択';

  @override
  String get invoicesBulkDeleteTitle => '請求書を削除しますか？';

  @override
  String invoicesBulkDeleteBody(int count) {
    return '選択した$count件の請求書を完全に削除しますか？支払済みまたは会計システムへ送信済みの請求書はスキップされます。';
  }

  @override
  String invoicesBulkDeleted(int count) {
    return '$count件の請求書を削除しました';
  }

  @override
  String invoicesBulkDeleteFailed(String error) {
    return '一括削除に失敗しました: $error';
  }

  @override
  String get invoicesBulkStatusSheetTitle => 'ステータスを変更…';

  @override
  String invoicesBulkMoved(int count, String status) {
    return '$count件の請求書を「$status」に変更しました';
  }

  @override
  String invoicesBulkStatusFailed(String error) {
    return '一括ステータス変更に失敗しました: $error';
  }

  @override
  String get invoicesBulkExportSheetTitle => 'エクスポート形式…';

  @override
  String get invoicesExportFormatCsv => 'CSV';

  @override
  String get invoicesExportFormatXml => 'XML';

  @override
  String invoicesBulkExportFailed(String error) {
    return 'エクスポートに失敗しました: $error';
  }

  @override
  String invoicesBulkShareFailed(String error) {
    return '共有シートを開けませんでした: $error';
  }

  @override
  String invoicesBulkExported(int count, String format) {
    return '$count件の請求書を$formatでエクスポートしました';
  }

  @override
  String get exceptionsSelectMultiple => '例外を選択';

  @override
  String exceptionsBulkResolved(int count) {
    return '$count件の例外を解決しました';
  }

  @override
  String exceptionsBulkDismissed(int count) {
    return '$count件の例外を却下しました';
  }

  @override
  String get invoiceStatusNew => '新規';

  @override
  String get invoiceStatusPending => '抽出中';

  @override
  String get invoiceStatusReadyForReview => 'レビュー待ち';

  @override
  String get invoiceStatusApproved => '承認済み';

  @override
  String get invoiceStatusRejected => '却下';

  @override
  String get invoiceStatusSendingToErp => '会計システムへ送信中';

  @override
  String get invoiceStatusSentToErp => '会計システムへ送信済み';

  @override
  String get invoiceStatusPostedInErp => '会計システムに計上済み';

  @override
  String get invoiceStatusPaymentScheduled => '支払予定';

  @override
  String get invoiceStatusPaid => '支払済み';

  @override
  String get invoiceStatusDone => '完了';

  @override
  String get invoiceStatusFailed => '失敗';

  @override
  String get invoiceDetailApprove => '承認';

  @override
  String get invoiceDetailUnknownVendor => '不明な取引先';

  @override
  String get invoiceDetailFieldInvoiceNumber => '請求書番号';

  @override
  String get invoiceDetailFieldPoNumber => '発注番号';

  @override
  String get invoiceDetailFieldCurrency => '通貨';

  @override
  String get invoiceDetailFieldInvoiceDate => '請求日';

  @override
  String get invoiceDetailFieldDueDate => '支払期日';

  @override
  String get invoiceDetailFieldDescription => '説明';

  @override
  String get invoiceDetailFieldGlAccount => '勘定科目';

  @override
  String get invoiceDetailFieldCreated => '作成日';

  @override
  String get invoiceDetailActivity => 'アクティビティ';

  @override
  String get invoiceDetailActivityError => 'アクティビティを読み込めませんでした';

  @override
  String get invoiceDetailFilePdfLabel => '請求書PDF。ダブルタップで全画面表示します。';

  @override
  String get invoiceDetailFileLabel => '請求書ファイル。ダブルタップで全画面表示します。';

  @override
  String get invoiceDetailTapToViewPdf => 'タップしてPDFを表示';

  @override
  String get invoiceDetailTapToViewFile => 'タップしてファイルを表示';

  @override
  String get invoiceEditTitle => '請求書を編集';

  @override
  String get invoiceEditClose => '編集フォームを閉じる';

  @override
  String get invoiceEditVendor => '取引先';

  @override
  String get invoiceEditInvoiceNumber => '請求書番号';

  @override
  String get invoiceEditAmount => '金額';

  @override
  String get invoiceEditPoNumber => '発注番号';

  @override
  String get invoiceEditGlAccount => '勘定科目';

  @override
  String get invoiceEditDescription => '説明';

  @override
  String get invoiceEditDueDate => '支払期日';

  @override
  String get invoiceEditNotSet => '未設定';

  @override
  String get invoiceEditInvalidAmount => '有効な金額を入力してください（例: 1234.56）';

  @override
  String get invoiceEditClearDueDate => '支払期日をクリア';

  @override
  String get invoiceEditLockedNotice => '承認済み — 支払先、金額、請求書番号、発注番号は固定されています。';

  @override
  String get invoiceEditLockedNoticeRecall =>
      '承認済み — 支払先、金額、請求書番号、発注番号は固定されています。変更するには承認を取り消し、請求書を修正してから、改めて承認を受けてください。';

  @override
  String get invoiceEditLockedHelper => '承認後は変更不可';

  @override
  String get invoiceEditPaidNotice =>
      'この請求書には支払いの記録があるため、仕入先と金額は変更できません。勘定科目と説明は引き続き変更できます。';

  @override
  String get invoiceEditPaidHelper => '変更不可：支払記録あり';

  @override
  String invoiceEditDueDateHint(String value) {
    return '支払期日、現在 $value。ダブルタップで変更します。';
  }

  @override
  String get warningsSectionTitle => '警告と不正フラグ';

  @override
  String get warningsPoMatchTitle => '発注照合';

  @override
  String get warningsSeverityError => 'エラー';

  @override
  String get warningsSeverityWarning => '警告';

  @override
  String get warningsSeverityInfo => '情報';

  @override
  String get warningsPoLabel => '発注';

  @override
  String warningsMatchLabel(String type) {
    return '$type照合';
  }

  @override
  String warningsVarianceLabel(String value) {
    return '$value% の差異';
  }

  @override
  String get erpStatusTitle => '会計システムステータス';

  @override
  String get erpStatusReference => '会計システム参照番号';

  @override
  String get erpStatusDocumentId => 'ドキュメントID';

  @override
  String get erpStatusError => 'エラー';

  @override
  String get erpStatusLastUpdate => '最終更新';

  @override
  String erpStatusActionBy(String action, String actor) {
    return '$action（$actor）';
  }

  @override
  String get erpStatusStatus => 'ステータス';

  @override
  String get erpStatusOpensInErp => '会計システムで請求書を開きます';

  @override
  String get externalLinkOpenFailed => 'リンクを開けませんでした';

  @override
  String get fileViewerPdfTitle => '請求書PDF';

  @override
  String get fileViewerImageTitle => '請求書画像';

  @override
  String get fileViewerPdfError => 'PDFを読み込めませんでした';

  @override
  String get fileViewerImageError => '画像を読み込めませんでした';

  @override
  String get fileViewerRetry => '再試行';

  @override
  String get timelineNoActivity => 'まだアクティビティはありません';

  @override
  String get payTitle => '支払';

  @override
  String get payTabQueue => 'キュー';

  @override
  String get payTabRuns => '実行';

  @override
  String get paySummaryTotalPaid => '支払合計';

  @override
  String get paySummaryPending => '保留中';

  @override
  String get paySummaryInQueue => '支払準備完了';

  @override
  String get paySummaryCardRebates => 'カードリベート';

  @override
  String paySummaryPaymentsSubtitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count件の支払',
    );
    return '$_temp0';
  }

  @override
  String get payQueueEmpty => '支払待ちの請求書はありません';

  @override
  String payQueueLoadErrorPrefix(String error) {
    return '支払キューを読み込めませんでした: $error';
  }

  @override
  String payRunsLoadErrorPrefix(String error) {
    return '支払実行を読み込めませんでした: $error';
  }

  @override
  String payQueueDue(String date) {
    return '期日 $date';
  }

  @override
  String get payQueueNoDueDate => '支払期日なし';

  @override
  String payQueueDiscount(String amount) {
    return '割引 $amount';
  }

  @override
  String get payQueueOverdue => '期限超過';

  @override
  String get payQueueSelected => '選択済み';

  @override
  String get payQueueBlockedDuplicate => '重複の可能性 — 未解決';

  @override
  String get payQueueBlockedFraudFlag => '不正フラグ — 未解決';

  @override
  String get payQueueBlockedLineTotalMismatch => '明細合計が一致しません — 未解決';

  @override
  String get payQueueBlockedPaymentReconciliation =>
      '過去の支払いが未照合 — 処理中の可能性があります';

  @override
  String get payQueueBlockedQualityHold => '品質保留 — 検収不合格または検査待ち';

  @override
  String get payQueueBlockedPoMismatch => '発注書と一致しません — 未解決';

  @override
  String get payQueueBlockedVendorNotActive =>
      '取引先が未確認または無効です — 先に取引先を確認してください';

  @override
  String get payQueueBlockedCurrencyUnknown =>
      'この請求書には通貨が記録されていません — 先に通貨を設定してください';

  @override
  String get payQueueBlockedAppliedCreditMismatch =>
      '適用済みのクレジットメモがこの請求書の仕入先または通貨と一致しなくなりました — 先に請求書を修正してください';

  @override
  String get payQueueBlockedFullyCredited => 'クレジットメモで全額相殺済み — 支払額はありません';

  @override
  String get payQueueBlockedLiveVirtualCard =>
      '有効なバーチャルカードがこの請求書を押さえています — カードで支払ってください';

  @override
  String get payQueueBlockedCardLeftByClosedPayment =>
      '以前の支払い（取り消し、失敗、またはキャンセル）のカードがこの請求書でまだ有効です — 先にウェブでカードを閉じてください（使用済みの場合は照合してください）';

  @override
  String get payQueueBlockedErpVoidInProgress =>
      '会計システムで請求書を無効化処理中です — 無効化が完了するまでお待ちください';

  @override
  String get payQueueBlockedGeneric => '未解決の例外が支払いをブロックしています';

  @override
  String payQueueBlockedAnnounce(String reason) {
    return '支払えません: $reason';
  }

  @override
  String payQueuePinnedMethod(String method) {
    return '$method で支払う';
  }

  @override
  String payMethodLabel(String invoiceNumber) {
    return '$invoiceNumber の支払方法';
  }

  @override
  String get payMethodAch => 'ACH';

  @override
  String get payMethodWire => '電信送金';

  @override
  String get payMethodCheck => '小切手';

  @override
  String get payMethodVirtualCard => 'バーチャルカード';

  @override
  String paySelectedCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count件の請求書を選択中',
    );
    return '$_temp0';
  }

  @override
  String get payClear => 'クリア';

  @override
  String get payCreateRun => '実行を作成';

  @override
  String payCreateRunFailed(String error) {
    return '実行の作成に失敗しました: $error';
  }

  @override
  String get payRunsEmpty => '支払実行はありません';

  @override
  String payRunSubtitle(int count, String date) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count件の支払',
    );
    return '$_temp0 • $date';
  }

  @override
  String get payRunCfoRequiredSuffix => ' • CFOの承認が必要';

  @override
  String payRunAnnounce(String amount, String status, String subtitle) {
    return '実行 $amount、$status、$subtitle';
  }

  @override
  String get payRunActions => '実行アクション';

  @override
  String get payRunActionExecute => '実行';

  @override
  String get payRunActionCancel => 'キャンセル';

  @override
  String get payRunActionApprove => 'CFOとして承認';

  @override
  String get payRunApproveTitle => '支払実行を承認しますか？';

  @override
  String payRunApproveBody(String date, int count, String amount) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count件の支払',
    );
    return '$date に作成された実行の承認 — $_temp0、合計 $amount。これは実行を承認するものであり、送金は行いません。';
  }

  @override
  String get payRunApproveConfirm => '承認';

  @override
  String payRunApproveFailed(String error) {
    return '承認に失敗しました: $error';
  }

  @override
  String get payRunCfoBlocked => 'この実行を行うにはCFOの承認が必要です。';

  @override
  String get payRunExecuteTitle => '支払実行を行いますか？';

  @override
  String payRunExecuteBody(String amount) {
    return '設定された決済プロセッサーを通じて $amount を送金します。';
  }

  @override
  String payRunExecuteFailed(String error) {
    return '実行に失敗しました: $error';
  }

  @override
  String payRunCancelFailed(String error) {
    return 'キャンセルに失敗しました: $error';
  }

  @override
  String get payRunStatusDraft => '下書き';

  @override
  String get payRunStatusCompleted => '完了';

  @override
  String get payRunStatusSubmitted => '送信済み';

  @override
  String get payRunStatusPartial => '一部';

  @override
  String get payRunStatusFailed => '失敗';

  @override
  String get payRunStatusCancelled => 'キャンセル済み';

  @override
  String get payConfirmCancel => 'キャンセル';

  @override
  String get payConfirmExecute => '実行';

  @override
  String get loginAppName => 'FeohLedger';

  @override
  String get loginTagline => '買掛金管理をシンプルに';

  @override
  String get loginWorkspace => 'ワークスペース';

  @override
  String get loginWorkspaceHint => 'yourcompany';

  @override
  String loginWorkspaceHelper(String address) {
    return 'ウェブアドレスの最初の部分です: $address';
  }

  @override
  String get loginWorkspaceHelperNoAddress => 'ワークスペースのウェブアドレスの最初の部分です';

  @override
  String get loginEmail => 'メールアドレス';

  @override
  String get loginPassword => 'パスワード';

  @override
  String get loginShowPassword => 'パスワードを表示';

  @override
  String get loginHidePassword => 'パスワードを非表示';

  @override
  String get loginRequired => '必須';

  @override
  String get loginSignIn => 'サインイン';

  @override
  String get mfaTitle => '二要素認証';

  @override
  String get mfaHeading => '本人確認';

  @override
  String get mfaPromptEmail => 'メールで送信した6桁のコードを入力してください。';

  @override
  String get mfaPromptTotp => '認証アプリの6桁のコードを入力してください。';

  @override
  String get mfaEnforcedNotice =>
      '所属するワークスペースのいずれかで二要素認証が必須となっています。今はメールコードで認証し、後でWebアプリで認証アプリの設定を完了してください。';

  @override
  String get mfaCode => 'コード';

  @override
  String get mfaCodeRequired => '必須';

  @override
  String get mfaCodeTooShort => '6桁以上入力してください';

  @override
  String get mfaVerify => '確認';

  @override
  String get mfaSending => '送信中…';

  @override
  String get mfaResendEmailCode => 'メールコードを再送信';

  @override
  String get mfaSendEmailCode => 'メールコードを送信';

  @override
  String get mfaUseEmailInstead => '代わりにメールコードを使用';

  @override
  String get mfaUseAuthenticatorInstead => '代わりに認証アプリを使用';

  @override
  String get mfaEmailedAnnounce => 'サインインコードをメールで送信しました。';

  @override
  String get adminUsersTitle => 'ユーザー管理';

  @override
  String get adminUsersSearchHint => '名前またはメールで検索';

  @override
  String get adminUsersEmpty => 'ユーザーが見つかりません';

  @override
  String get adminUsersLoadError => 'ユーザーを読み込めませんでした';

  @override
  String get adminUsersEditRoles => 'ロールを編集';

  @override
  String get adminUsersNoRoles => 'ロールなし';

  @override
  String get adminUsersDeactivate => 'ユーザーを無効化';

  @override
  String get adminUsersActivate => 'ユーザーを有効化';

  @override
  String get adminUsersCannotDeactivateSelf => '自分のアカウントは無効化できません';

  @override
  String get adminUsersDeactivateHint => 'サインアウトさせ、サインインをブロックします';

  @override
  String get adminUsersActivateHint => 'サインインアクセスを復元します';

  @override
  String get adminUsersRoleActive => '有効';

  @override
  String get adminUsersRoleInactive => '無効';

  @override
  String get adminUsersInactiveBadge => '無効';

  @override
  String adminUsersRolesUpdated(String name) {
    return '$name のロールを更新しました';
  }

  @override
  String adminUsersRolesUpdateFailed(String error) {
    return 'ロールの更新に失敗しました: $error';
  }

  @override
  String adminUsersActivated(String name) {
    return '$name を有効化しました';
  }

  @override
  String adminUsersDeactivated(String name) {
    return '$name を無効化しました';
  }

  @override
  String adminUsersUpdateFailed(String name, String error) {
    return '$name の更新に失敗しました: $error';
  }

  @override
  String get adminUsersCreateUser => 'ユーザーを作成';

  @override
  String get adminUsersCreateTitle => '新規ユーザー';

  @override
  String get adminUsersFieldFullName => '氏名';

  @override
  String get adminUsersFieldEmail => 'メールアドレス';

  @override
  String get adminUsersFieldRoles => 'ロール';

  @override
  String get adminUsersValidationNameRequired => '氏名は必須です';

  @override
  String get adminUsersValidationEmailRequired => 'メールアドレスは必須です';

  @override
  String get adminUsersValidationEmailInvalid => '有効なメールアドレスを入力してください';

  @override
  String get adminUsersCreateSubmit => '作成';

  @override
  String get adminUsersCreating => '作成中…';

  @override
  String adminUsersInvited(String name, String email) {
    return '$name を招待しました。$email にパスワード設定用のリンクを送信しました。';
  }

  @override
  String adminUsersCreateFailed(String error) {
    return 'ユーザーの作成に失敗しました: $error';
  }

  @override
  String get adminUsersDelete => 'ユーザーを削除';

  @override
  String get adminUsersDeleteHint => 'このアカウントを完全に削除します';

  @override
  String get adminUsersCannotDeleteSelf => '自分のアカウントは削除できません';

  @override
  String adminUsersDeleteConfirmTitle(String name) {
    return '$name を削除しますか？';
  }

  @override
  String adminUsersDeleteConfirmBody(String name, String email) {
    return '$name（$email）を完全に削除します。元に戻せません。';
  }

  @override
  String adminUsersDeleted(String name) {
    return '$name を削除しました';
  }

  @override
  String adminUsersDeleteFailed(String name, String error) {
    return '$name の削除に失敗しました: $error';
  }

  @override
  String get orgSettingsTitle => '組織設定';

  @override
  String get orgSettingsNoSettings => '設定がありません';

  @override
  String get orgSettingsLoadError => '設定を読み込めませんでした';

  @override
  String get orgSettingsSectionCompany => '会社';

  @override
  String get orgSettingsSectionInvoiceDefaults => '請求書のデフォルト';

  @override
  String get orgSettingsName => '組織名';

  @override
  String get orgSettingsAddress => '住所';

  @override
  String get orgSettingsPhone => '電話番号';

  @override
  String get orgSettingsWebsite => 'ウェブサイト';

  @override
  String get orgSettingsTaxId => '税務ID';

  @override
  String get orgSettingsCity => '市区町村';

  @override
  String get orgSettingsPostalCode => '郵便番号';

  @override
  String get orgSettingsCountryCode => '国コード';

  @override
  String get orgSettingsCountryCodeHelp =>
      '2文字（例: JP、US）。エクスポートする電子請求書に買い手として記載されます。';

  @override
  String get orgSettingsCountryCodeInvalid => '2文字の国コードを入力してください（例: JP、US）';

  @override
  String get orgSettingsContactEmail => '連絡先メール';

  @override
  String get orgSettingsEmailInvalid => '有効なメールアドレスを入力してください';

  @override
  String get orgSettingsCurrency => 'デフォルト通貨';

  @override
  String get orgSettingsPaymentTerms => '支払条件';

  @override
  String get orgSettingsNumberPrefix => '請求書番号のプレフィックス';

  @override
  String get orgSettingsGlAccount => 'デフォルトの総勘定元帳アカウント';

  @override
  String get orgSettingsCostCenter => 'デフォルトのコストセンター';

  @override
  String get orgSettingsSave => '変更を保存';

  @override
  String get orgSettingsSaving => '保存中…';

  @override
  String orgSettingsFieldRequired(String label) {
    return '$label は必須です';
  }

  @override
  String get orgSettingsSaved => '組織設定を保存しました';

  @override
  String orgSettingsSaveFailed(String error) {
    return '保存に失敗しました: $error';
  }

  @override
  String get workflowsTitle => 'ワークフロー';

  @override
  String get workflowsEmpty => 'ワークフローが見つかりません';

  @override
  String get workflowsLoadError => 'ワークフローを読み込めませんでした';

  @override
  String get workflowsStatusActive => '有効';

  @override
  String get workflowsStatusInactive => '無効';

  @override
  String get workflowsDefault => 'デフォルト';

  @override
  String workflowsStepCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$countステップ',
    );
    return '$_temp0';
  }

  @override
  String get workflowDetailFallbackTitle => 'ワークフロー';

  @override
  String workflowDetailErrorPrefix(String error) {
    return 'ワークフローを読み込めませんでした: $error';
  }

  @override
  String get workflowDetailNoSteps => 'このワークフローにはステップがありません。';

  @override
  String get workflowDetailDefaultWorkflow => 'デフォルトのワークフロー';

  @override
  String workflowDetailStepNumber(int number) {
    return 'ステップ $number';
  }

  @override
  String get workflowDetailStepEnabled => '有効';

  @override
  String get workflowDetailStepDisabled => '無効';

  @override
  String workflowDetailApproverCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '承認者$count人',
    );
    return '$_temp0';
  }

  @override
  String get workflowDetailStepNotRun => '請求書では実行されません';

  @override
  String get cashFlowTitle => 'キャッシュフロー予測';

  @override
  String cashFlowErrorPrefix(String error) {
    return 'エラー: $error';
  }

  @override
  String cashFlowHorizonDays(int days) {
    return '$days日間';
  }

  @override
  String get cashFlowLowBalanceAlert => '残高不足の警告';

  @override
  String cashFlowBreachSingle(
    String threshold,
    String period,
    String shortfall,
  ) {
    return '$periodに残高が$thresholdを下回る見込みです（不足額 $shortfall）。';
  }

  @override
  String cashFlowBreachMultiple(int count, String period, String shortfall) {
    return '$count期間で最低残高を下回る見込みです。最悪は$period、不足額 $shortfall。';
  }

  @override
  String get cashFlowMinimum => '最低';

  @override
  String get cashFlowOpeningBalance => '期首残高';

  @override
  String get cashFlowProjectedEnd => '予測期末残高';

  @override
  String cashFlowProjectedEndSubtitle(int days) {
    return '$days日後';
  }

  @override
  String get cashFlowCommittedOut => '確定支出';

  @override
  String get cashFlowCommittedSubtitle => '確定済みの支払い';

  @override
  String get cashFlowPendingOut => '保留中支出';

  @override
  String get cashFlowPendingSubtitle => '処理中のパイプライン';

  @override
  String get cashFlowOpeningSourceProvider => '銀行から同期';

  @override
  String get cashFlowOpeningSourceSettings => '保存済み残高';

  @override
  String get cashFlowOpeningSourceQuery => '手動';

  @override
  String get cashFlowOpeningSourceUnset => '残高を設定';

  @override
  String get cashFlowProjectedOutflows => '予測支出';

  @override
  String get cashFlowNoOutflows => 'この期間に予測される支出はありません。';

  @override
  String cashFlowInvoiceCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '請求書$count件',
    );
    return '$_temp0';
  }

  @override
  String cashFlowCommittedAmount(String amount) {
    return '確定 $amount';
  }

  @override
  String cashFlowPendingAmount(String amount) {
    return '保留中 $amount';
  }

  @override
  String cashFlowOverdueAmount(String amount) {
    return '期日超過 $amount';
  }

  @override
  String cashFlowOverdueSuffix(String amount) {
    return '、うち $amount は期日超過';
  }

  @override
  String cashFlowForecastOverdue(int count, String amount) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count 件',
    );
    return '請求書 $_temp0（合計 $amount）はすでに支払期日を過ぎています。現時点で支払義務があるため、最初の期間に計上しています。';
  }

  @override
  String get cashFlowPosition => '資金ポジション';

  @override
  String get cashFlowNoPosition => 'この期間の資金ポジション予測はありません。';

  @override
  String cashFlowOutAmount(String amount) {
    return '支出 $amount';
  }

  @override
  String cashFlowForecastRowLabel(
    String period,
    String scheduled,
    String committed,
    String pending,
    int count,
  ) {
    return '$period：予定 $scheduled、確定 $committed、保留中 $pending、請求書$count件';
  }

  @override
  String cashFlowPositionRowLabel(
    String period,
    String opening,
    String outflow,
    String closing,
  ) {
    return '$period：期首 $opening、支出 $outflow、期末 $closing';
  }

  @override
  String get cashFlowBelowThresholdSuffix => '、しきい値未満';

  @override
  String cashFlowLowBalanceAlertLabel(String message) {
    return '残高不足の警告。$message';
  }

  @override
  String cashFlowForecastUnconverted(int count, String currency) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count 件',
    );
    return '一部未換算：$currency への為替レートがない請求書 $_temp0 を額面のまま計上しているため、これらの支出と上の確定・保留中の合計には、その分だけ通貨が混在しています。';
  }

  @override
  String cashFlowPositionUnconverted(int count, String currency) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count 件',
    );
    return '未換算：$currency への為替レートがない請求書 $_temp0 を額面のまま集計しているため、下の残高推移と上の予測期末残高には複数通貨が混在しています。これらの数値をもとに判断する前に、不足しているレートを登録してください。';
  }

  @override
  String get contractsTitle => '契約';

  @override
  String get contractsSearchHint => '契約を検索...';

  @override
  String get contractsEmpty => '契約が見つかりません';

  @override
  String get contractsFilterDraft => '下書き';

  @override
  String get contractsFilterActive => '有効';

  @override
  String get contractsFilterExpired => '期限切れ';

  @override
  String get contractsFilterTerminated => '解約済み';

  @override
  String get contractsFilterCancelled => 'キャンセル済み';

  @override
  String get contractDetailTitle => '契約の詳細';

  @override
  String contractDetailErrorPrefix(String error) {
    return 'エラー: $error';
  }

  @override
  String get contractDetailUntitled => '無題の契約';

  @override
  String get contractDetailFieldContractNumber => '契約番号';

  @override
  String get contractDetailFieldVendor => 'ベンダー';

  @override
  String get contractDetailFieldType => '種類';

  @override
  String get contractDetailFieldCurrency => '通貨';

  @override
  String get contractDetailFieldSpendLimit => '支出上限';

  @override
  String get contractDetailNotToExceed => '（上限額）';

  @override
  String get contractDetailFieldStartDate => '開始日';

  @override
  String get contractDetailFieldEndDate => '終了日';

  @override
  String get contractDetailFieldSigned => '署名日';

  @override
  String get contractDetailFieldAutoRenew => '自動更新';

  @override
  String get contractDetailYes => 'はい';

  @override
  String get contractDetailNo => 'いいえ';

  @override
  String get contractDetailFieldRenewalTerm => '更新期間';

  @override
  String contractDetailRenewalTermMonths(int months) {
    return '$monthsか月';
  }

  @override
  String get contractDetailFieldRenewalNotice => '更新通知';

  @override
  String contractDetailRenewalNoticeDays(int days) {
    return '$days日';
  }

  @override
  String get contractDetailFieldPaymentTerms => '支払条件';

  @override
  String get contractDetailFieldDescription => '説明';

  @override
  String get contractDetailFieldCreated => '作成日';

  @override
  String get contractDetailSectionSpend => '支出';

  @override
  String get contractDetailSectionLineItems => '明細';

  @override
  String get contractDetailSpendInvoiced => '請求済み';

  @override
  String contractDetailSpendInvoiceCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '請求書$count件',
    );
    return '$_temp0';
  }

  @override
  String get contractDetailSpendOverLimit => '上限超過';

  @override
  String get contractDetailSpendRemaining => '残り';

  @override
  String contractDetailSpendOfLimit(String limit) {
    return '上限 $limit のうち';
  }

  @override
  String get contractDetailSpendNoLimit => '上限なし';

  @override
  String get contractDetailLineItemFallback => '明細項目';

  @override
  String contractDetailLineQty(String quantity) {
    return '数量 $quantity';
  }

  @override
  String contractDetailLineUnitPrice(String price) {
    return '@ $price';
  }

  @override
  String contractDetailLineGl(String account) {
    return '勘定科目 $account';
  }

  @override
  String get contractActivate => '有効化';

  @override
  String get contractActivated => '契約を有効化しました';

  @override
  String get contractActivateFailed => '契約を有効化できませんでした。もう一度お試しください';

  @override
  String get contractTerminate => '解約';

  @override
  String get contractTerminateTitle => '契約の解約';

  @override
  String get contractTerminateBody => '契約を早期に終了します。この操作は取り消せません。続行しますか？';

  @override
  String get contractTerminated => '契約を解約しました';

  @override
  String get contractTerminateFailed => '契約を解約できませんでした。もう一度お試しください';

  @override
  String get contractCancel => '契約を取消';

  @override
  String get contractCancelTitle => '契約の取消';

  @override
  String get contractCancelBody =>
      '契約を取り消します。以後この契約に請求書を照合できなくなります。この操作は取り消せません。続行しますか？';

  @override
  String get contractCancelled => '契約を取り消しました';

  @override
  String get contractCancelFailed => '契約を取り消せませんでした。もう一度お試しください';

  @override
  String get exceptionDetailTitle => '例外';

  @override
  String exceptionDetailErrorPrefix(String error) {
    return '例外を読み込めませんでした: $error';
  }

  @override
  String get exceptionDetailOverdue => '期限超過';

  @override
  String get exceptionDetailSectionDescription => '説明';

  @override
  String exceptionDetailPoRematch(String po, String erp, String date) {
    return '発注書 $po は $date に $erp で変更され、再照合で一致するようになりました。確認して保留を解除してください。';
  }

  @override
  String exceptionDetailPoRematchNoDate(String po, String erp) {
    return '発注書 $po は $erp で変更され、再照合で一致するようになりました。確認して保留を解除してください。';
  }

  @override
  String exceptionDetailPoRematchNoPo(String erp) {
    return '発注書が $erp で変更され、再照合で一致するようになりました。確認して保留を解除してください。';
  }

  @override
  String erpRefusalVendorNotLinked(String provider) {
    return 'この取引先はまだ $provider にありません。$provider から取引先を同期するか、そちらで取引先を登録してから再試行してください。';
  }

  @override
  String erpRefusalAccountNotLinked(String provider, String accounts) {
    return '$provider の勘定科目に紐付いていません: $accounts。$provider から勘定科目表を同期するか、紐付いている勘定科目で請求書を仕訳し直してから再試行してください。';
  }

  @override
  String erpRefusalAccountNotLinkedUncoded(String provider) {
    return '勘定科目のない明細があり、請求書にも代わりに使える勘定科目がありません。$provider に紐付いた勘定科目で仕訳してから再試行してください。';
  }

  @override
  String get erpRefusalNotConnected =>
      '会計システムが接続されていないか、接続の有効期限が切れています。管理者が「組織」で再接続してから再試行してください。';

  @override
  String get erpRefusalInvoiceDueBeforeDate =>
      'この請求書は請求日より前に支払期日が設定されているため、会計システムに拒否されます。日付を修正してから再試行してください。';

  @override
  String erpRefusalAmountMismatch(String provider) {
    return '明細の金額の合計が承認済み金額と一致しないため、請求書を $provider に送信しませんでした。明細または税額を修正してから再試行してください。';
  }

  @override
  String get erpRefusalLineAmountMissing =>
      '金額のない明細があります（合計も、金額を計算できる数量と単価もありません）。入力してから再試行してください。';

  @override
  String erpRefusalPostedTotalMismatch(String provider) {
    return '$provider が承認済み金額と異なる合計を計算したため（多くは既定の税コードが原因）、請求書を保持しませんでした。$provider で取引先と勘定科目の税設定を確認してから再試行してください。';
  }

  @override
  String erpRefusalPostedTotalUnconfirmed(String provider) {
    return '請求書は $provider に作成されましたが、$provider が合計額を返さなかったため確認できません。再試行する前に $provider で請求書を確認してください。';
  }

  @override
  String erpRefusalPreviousBillRemoved(String provider) {
    return 'この請求書について送信した請求はすべて $provider で削除または無効化されたため、自動では再送信しません。$provider を確認し、対応を管理者に相談してください。';
  }

  @override
  String erpRefusalTaxNotItemised(String provider) {
    return '$provider では明細ごとの税額が必要ですが、この請求書には合計の税額しかありません。明細ごとに税額を入力してから再試行してください。';
  }

  @override
  String erpRefusalTaxRateUnresolved(String provider) {
    return '$provider にこの請求書の税額に一致する税率がありません。$provider で税率を設定するか、税額を修正してから再試行してください。';
  }

  @override
  String erpRefusalMissingDates(String provider) {
    return '$provider には請求日と支払期日の両方が必要です。入力してから再試行してください。';
  }

  @override
  String erpRefusalBillRefused(String provider) {
    return '$provider はこの請求書を拒否し、作成しませんでした。請求書の仕入先、勘定科目、日付、金額を $provider で確認して修正してから、再試行してください。';
  }

  @override
  String erpRefusalDuplicateNumber(String provider) {
    return '$provider にはこの請求書番号の請求がすでにあります。再試行する前に $provider で重複を確認してください。';
  }

  @override
  String erpRefusalDocNumberTooLong(String provider) {
    return '請求書番号が $provider で使える長さを超えています。短くしてから再試行してください。';
  }

  @override
  String erpRefusalCurrencyUnknown(String provider) {
    return '$provider に基本通貨が設定されていないため、請求書の通貨を確認できません。$provider で基本通貨を設定してから再試行してください。';
  }

  @override
  String erpRefusalCurrencyNotEnabled(String provider) {
    return 'この請求書は $provider の基本通貨ではなく、複数通貨も無効になっています。$provider で複数通貨を有効にするか、通貨を修正してから再試行してください。';
  }

  @override
  String erpRefusalIdempotencyLookupIncomplete(String provider) {
    return 'この請求書が送信済みかどうかを $provider で確認できなかったため、再送信しませんでした。数分後に再試行してください。';
  }

  @override
  String erpRefusalPurchasesNotPermitted(String provider) {
    return '$provider はこの請求書の作成を許可しませんでした。Accounting Start プランでは仕入請求書を作成できないか、接続している Sage ユーザーに仕入のアクセス権がありません。プランを変更するか、$provider でそのユーザーに仕入のアクセス権を付与してから、再試行してください。';
  }

  @override
  String erpRefusalExistingInvoiceNotOpen(String provider) {
    return '$provider にはこの請求書がすでにあり、下書きではなくなっているため、ここからは変更できません。$provider で確認してください。';
  }

  @override
  String erpRefusalLineAmountPrecision(String provider) {
    return '明細の金額の小数桁数が、$provider でこの通貨に使える桁数を超えています。丸めてから再試行してください。';
  }

  @override
  String erpRefusalPayToVendorDiffers(String provider) {
    return '$provider でこの請求書の支払先仕入先が承認済みの仕入先と異なるため、この請求書として転記しませんでした。$provider で請求書と仕入先カードの支払先仕入先を確認してから再試行してください。';
  }

  @override
  String erpRefusalBillNotPosted(String provider) {
    return '$provider にこの請求書はありますが、まだ転記済みとして表示されていません。通常は承認待ちのためです。$provider で承認してから再試行してください。二重に作成されることはありません。';
  }

  @override
  String erpRefusalBillRejected(String provider) {
    return '$provider にこの請求書はありますが、却下または取り消されているため、転記されることはありません。再試行する前に $provider で削除するか入力し直してください。この請求書を完了にしないでください。誰も支払わなくなります。';
  }

  @override
  String erpRefusalCurrencyNotSetUp(String provider) {
    return '$provider には、この請求書の通貨コードに対応する有効な通貨がありません。$provider でその通貨を追加または再有効化するか（外貨の場合は複数通貨を有効にする必要があります）、請求書の通貨を修正してから再試行してください。';
  }

  @override
  String erpRefusalCurrencyNotSupported(String provider) {
    return '$provider は自社通貨の請求しか受け付けません。通貨を修正するか、$provider で直接請求を登録してください。';
  }

  @override
  String erpRefusalForeignCurrencySupplier(String provider) {
    return 'この仕入先は $provider で外貨の仕入先として設定されており、ここからは計上できません。$provider で直接請求を登録してください。';
  }

  @override
  String erpRefusalCorrelationTotalMismatch(String provider) {
    return '$provider には以前の試行で作成された、合計額の異なる請求がすでにあります。再試行する前に $provider でその請求を確認してください。';
  }

  @override
  String erpRefusalTaxTypeNotResolved(String provider) {
    return '$provider の勘定科目の税区分が固定税率ではないため、税額を分けられません。$provider で勘定科目に税区分を設定してから再試行してください。';
  }

  @override
  String erpRefusalTaxMismatch(String provider) {
    return '$provider で計上される税額が請求書の税額と一致しません。$provider で勘定科目の税区分を確認するか、税額を修正してから再試行してください。';
  }

  @override
  String erpRefusalTaxNotStated(String provider) {
    return '請求書に税額がありませんが、$provider では勘定科目が課税対象になっています。請求書の税額を入力してから再試行してください。';
  }

  @override
  String erpRefusalSubscriptionKeyMissing(String provider) {
    return '$provider のサブスクリプションキーがありません。管理者が「組織」で追加してから再試行してください。';
  }

  @override
  String erpRefusalApAccountNotConfigured(String provider) {
    return '$provider の買掛金勘定が設定されていません。管理者が「組織」で設定してから再試行してください。';
  }

  @override
  String erpRefusalCurrencyNotConfigured(String provider) {
    return '$provider の帳簿通貨が設定されていません。管理者が「組織」で設定してから再試行してください。';
  }

  @override
  String erpRefusalCurrencyMismatch(String provider) {
    return '請求書の通貨が $provider の帳簿通貨ではありません。通貨を修正してから再試行してください。';
  }

  @override
  String erpRefusalInvoiceDateMissing(String provider) {
    return '$provider には請求日が必要です。入力してから再試行してください。';
  }

  @override
  String erpRefusalDueDateMissing(String provider) {
    return '$provider には支払期日が必要です。入力してから再試行してください。';
  }

  @override
  String erpRefusalAmountNotPositive(String provider) {
    return '$provider は金額が 0 より大きい請求書のみ受け付けます。金額を修正するか、代わりにクレジットメモを登録してください。';
  }

  @override
  String erpRefusalJobUnconfirmed(String provider) {
    return '$provider は請求書を受け付けましたが、作成されたことをまだ確認できていません。再試行して確認してください（二重に送信されることはありません）。';
  }

  @override
  String erpRefusalJobFailed(String provider) {
    return '$provider は請求書を受け付けましたが、バックグラウンドジョブが失敗し、何も作成されませんでした。$provider で仕入先、勘定科目、取引コード、転記期間を確認してから再試行してください。';
  }

  @override
  String erpRefusalCallBudgetTenant(String provider) {
    return 'このワークスペースは本日の $provider API 呼び出しの割り当てを使い切ったため、FeohLedger は呼び出しを行いませんでした。割り当ては UTC の午前 0 時にリセットされます。その後に再試行してください。';
  }

  @override
  String erpRefusalCallBudgetQuota(String provider) {
    return '$provider は FeohLedger が使用するサブスクリプションの API 呼び出しを一時停止しました（1 日のクォータを使い切りました）。そのため FeohLedger は呼び出しを行いませんでした。UTC の午前 0 時にリセットされます。その後に再試行してください。';
  }

  @override
  String erpRefusalCallBudgetRateLimited(String provider) {
    return '$provider から呼び出しを減らすよう求められたため、呼び出しは行われませんでした。1 分後に再試行してください。';
  }

  @override
  String erpRefusalBillLeftUnposted(String provider) {
    return '$provider ではこの請求書が下書きまたは承認待ちで、計上されていないため、買掛金にはまだ何も記録されていません。$provider で計上または承認してから、再試行してください。';
  }

  @override
  String erpRefusalMergeSyncPending(String provider) {
    return '$provider は、結果が不明な以前の送信試行以降、まだ請求書を同期していないため、この請求書がすでに存在する可能性があります。何も送信していません。$provider の次回の請求書同期の後に再試行してください。その時点で請求書があれば、2 件目を作成せずにそれに紐付けます。';
  }

  @override
  String get erpRefusalCredentialsUnavailable =>
      '現在会計システムの認証情報を開けませんでした。数分後に再試行してください。失敗が続く場合は管理者に連絡してください。';

  @override
  String get erpRefusalCredentialSuspended =>
      '最後に設定した人が保証できなくなったため会計システムの認証情報は一時停止中で、何も送信されていません。オーナーまたは自身の管理者が「一時停止中の設定」で確認してから、再試行してください。';

  @override
  String erpRefusalPeriodClosed(String provider) {
    return '請求の日付が締め済みの期間（帳簿の締め）に含まれるため、$provider がこの請求を拒否しました。請求書の日付を変更するか、$provider で期間を再オープンしてから再試行してください。';
  }

  @override
  String erpRefusalVendorInactive(String provider) {
    return '仕入先が無効または削除済みのため、$provider がこの請求を拒否しました。$provider で仕入先を有効にしてから再試行してください。';
  }

  @override
  String erpRefusalAccountInactive(String provider, String accounts) {
    return '$accounts が無効または削除済みのため、$provider がこの請求を拒否しました。$provider で勘定科目を有効にするか、請求書を有効な勘定科目に付け替えてから再試行してください。';
  }

  @override
  String erpRefusalReferenceInvalid(String provider, String code) {
    return '受け付けられない仕入先または勘定科目を参照しているため、$provider がこの請求を拒否しました（Intuit エラー $code）。仕入先と請求のすべての勘定科目が $provider に存在し有効であることを確認し、再同期してから再試行してください。';
  }

  @override
  String erpRefusalCompanySubscriptionInactive(String provider) {
    return '会社のサブスクリプションが終了、解約、または支払いの問題があるため、$provider がこの請求を拒否しました。$provider で解決してから再試行してください。';
  }

  @override
  String erpRefusalIntuitFault(String provider, String code) {
    return '$provider がこの請求を拒否しました（Intuit エラー $code）。請求の内容を $provider と照らし合わせて修正してから再試行してください。失敗が続く場合は、管理者にエラーコードを伝えてください。';
  }

  @override
  String erpRefusalPaymentAccountNotMapped(String provider) {
    return 'この支払いは $provider に送られていません。記録元の勘定科目が設定されていないためです。組織 → 会計システム連携で請求書の支払い用勘定を選び、支払いの同期をやり直してください。';
  }

  @override
  String erpRefusalBillNotInErp(String provider) {
    return 'この支払いの対象だった請求書が $provider にもうありません (削除されています)。そのため支払いは記録されていません。$provider で請求書を確認してください。';
  }

  @override
  String erpRefusalPaymentExceedsBalance(String provider) {
    return '$provider 上の請求書の未払残高がこの支払いより少ないため、記録すると過払いになります。$provider で支払済みの額を確認してください。';
  }

  @override
  String erpRefusalBillPaymentVoided(String provider) {
    return 'この支払いは $provider に記録された後、そこで取り消されたため、再度記録はしません。請求書が支払済みかどうかは $provider で判断してください。';
  }

  @override
  String erpRefusalPaymentsScopeMissing(String provider) {
    return '$provider は FeohLedger が支払い記録の権限を求める前に接続されたため、この支払いはそこに記録されません。組織設定で $provider に再接続して権限を付与してから、$provider で支払いを記録するか、再試行してください。';
  }

  @override
  String erpRefusalBillKeyShared(String provider) {
    return '$provider には既にこの仕入先とこの請求書番号の請求書があり、FeohLedger の別の請求書にも同じ仕入先と番号があるため、その請求書をこの請求書に紐付けず、2 件目も作成しませんでした。$provider でその請求書がどの請求書のものか確認してください。この請求書の番号が誤っている場合は修正して再試行し、そうでない場合は管理者に対応方法を確認してください。';
  }

  @override
  String erpRefusalExceptionBlocksExport(String type) {
    return 'この請求書には未解決の例外（$type）があります。「例外」で解決または却下してから、会計システムに送信してください。';
  }

  @override
  String erpRefusalExceptionBlocksExportPossiblyPosted(String type) {
    return 'この請求書には未解決の例外（$type）があり、以前の送信で会計システムに請求書が既に作成されている可能性があります。支払われる前に会計システムを確認し、「例外」で例外を解決または却下してください。';
  }

  @override
  String get erpRefusalPaymentBlocksExport =>
      'FeohLedger はこの請求書を既に支払い中です（有効な支払いがあります）。会計システムに送信する前に、その支払いバッチを取り消すか支払いを無効にしてください。';

  @override
  String get erpRefusalPaymentBlocksExportPossiblyPosted =>
      'FeohLedger はこの請求書を既に支払い中で、以前の送信で会計システムに請求書が既に作成されている可能性があります。会計システムを確認し、そちらでも支払われないようにしてください。';

  @override
  String get erpRefusalVendorBlocked =>
      'この請求書の仕入先は支払いがブロックされています。会計システムに送信する前に、仕入先のブロックを解除してください。';

  @override
  String get erpRefusalVendorSanctionsMatch =>
      'この請求書の仕入先は制裁リストに該当しました。会計システムに送信する前に、仕入先のスクリーニングを確認してください。';

  @override
  String get erpRefusalVendorSanctionsReview =>
      'この請求書の仕入先は制裁スクリーニングの審査待ちです。審査が終わったら仕入先を再スクリーニングし、請求書を会計システムに送信してください。';

  @override
  String get erpRefusalVendorRejected =>
      'この請求書の仕入先は却下されています。会計システムに送信する前に、請求書を正しい仕入先に紐付けてください。';

  @override
  String get erpRefusalVendorStatusUnknown =>
      'この請求書の仕入先のステータスでは会計システムに送信できません。会計システムに送信する前に、仕入先を有効にしてください。';

  @override
  String get erpRefusalVendorHoldPossiblyPosted =>
      '以前の送信で会計システムに請求書が既に作成されている可能性があります。誰かが支払う前に会計システムを確認してください。';

  @override
  String get erpRefusalCurrencyBlocksExport =>
      'この請求書には有効な通貨がありません。会計システムに送信する前に通貨を設定してください。';

  @override
  String get erpRefusalRetriesExhausted =>
      'この送信には残りの試行回数がなかったため、今回は試行されませんでした。再試行すると、新しい試行回数で送信します。';

  @override
  String get erpRefusalPushInterrupted =>
      'この送信は中断され、完了しませんでした。確認なしで再送信するには古すぎます（または現在の会計システム接続より前のものです）。請求書が会計システムに既にないことを確認してから再試行してください。';

  @override
  String get erpRefusalCardBlocksExport =>
      'この請求書の支払いにバーチャルカードが発行されています。会計システムに送信する前に、カードを取り消してください。';

  @override
  String get erpRefusalCardBlocksExportPossiblyPosted =>
      'この請求書の支払いにバーチャルカードが発行されており、以前の送信で会計システムに請求書が既に作成されている可能性があります。会計システムを確認し、そちらでも支払われないようにしてください。';

  @override
  String get erpRefusalTypeDuplicate => '請求書の重複';

  @override
  String get erpRefusalTypeFraudFlag => '不正の疑い';

  @override
  String exceptionDetailErpPaymentTitle(String erp) {
    return '$erp が報告した支払い';
  }

  @override
  String exceptionDetailErpPaymentAmount(String erp) {
    return '$erp が報告した支払額';
  }

  @override
  String get exceptionDetailErpPaymentPaidOn => '支払日';

  @override
  String get exceptionDetailErpPaymentReference => '参照番号';

  @override
  String erpRefusalUnknown(String erp) {
    return '$erp で拒否されましたが、このバージョンのアプリでは理由を表示できません。アプリを更新するか、$erp で記録を確認してください。';
  }

  @override
  String get exceptionDetailErpPaymentNotStated => '記載なし';

  @override
  String get exceptionDetailErpPaymentRecordOnWeb =>
      'この支払いはウェブアプリの「例外」から記録してください。記録すると例外が解決され、請求書が支払済みになります。';

  @override
  String get exceptionDetailYourErp => 'お使いの会計システム';

  @override
  String get exceptionDetailSectionInvoice => '請求書';

  @override
  String get exceptionDetailNoLinkedInvoice => '関連する請求書はありません';

  @override
  String get exceptionDetailFieldNumber => '番号';

  @override
  String get exceptionDetailFieldVendor => 'ベンダー';

  @override
  String get exceptionDetailFieldAmount => '金額';

  @override
  String get exceptionDetailFieldSeverity => '深刻度';

  @override
  String get exceptionDetailSectionSla => 'SLA';

  @override
  String get exceptionDetailFieldCreated => '作成日';

  @override
  String get exceptionDetailFieldDue => '期限';

  @override
  String get exceptionDetailNoSla => 'SLAが設定されていません';

  @override
  String get exceptionDetailFieldStatus => 'ステータス';

  @override
  String get exceptionDetailOnTrack => '順調';

  @override
  String get exceptionDetailResolvedIn => '解決までの時間';

  @override
  String exceptionDetailResolvedInHours(String hours) {
    return '$hours 時間';
  }

  @override
  String get exceptionDetailSectionAssignee => '担当者';

  @override
  String get exceptionDetailUnassigned => '未割り当て';

  @override
  String get exceptionDetailAssign => '割り当て';

  @override
  String get exceptionDetailReassign => '再割り当て';

  @override
  String get exceptionDetailSectionResolution => '解決';

  @override
  String get exceptionDetailResolutionNote => 'メモ';

  @override
  String get exceptionDetailResolutionBy => '対応者';

  @override
  String get exceptionDetailResolutionAt => '対応日時';

  @override
  String get exceptionDetailActionResolved => '例外を解決しました';

  @override
  String get exceptionDetailActionEscalated => '例外をエスカレーションしました';

  @override
  String get exceptionDetailActionDismissed => '例外を却下しました';

  @override
  String get exceptionDetailActionResolveFailed => '例外を解決できませんでした';

  @override
  String get exceptionDetailActionEscalateFailed => '例外をエスカレーションできませんでした';

  @override
  String get exceptionDetailActionDismissFailed => '例外を却下できませんでした';

  @override
  String get exceptionDetailAssignTo => '割り当て先';

  @override
  String get exceptionDetailUnassign => '割り当て解除';

  @override
  String exceptionDetailLoadUsersFailed(String error) {
    return 'ユーザーを読み込めませんでした: $error';
  }

  @override
  String get exceptionDetailAssigneeUpdateFailed => '担当者を更新できませんでした';

  @override
  String get exceptionDetailUnassigned2 => '例外の割り当てを解除しました';

  @override
  String exceptionDetailAssignedTo(String name) {
    return '$nameに割り当てました';
  }

  @override
  String get settingsHelp => 'ヘルプ';

  @override
  String get settingsHelpHint => 'ワークスペースのガイドをブラウザで開きます';

  @override
  String get settingsHelpUnavailable =>
      'ヘルプセンターを開けませんでした。Web でワークスペースにサインインし、そこからヘルプを開いてください。';

  @override
  String get inspectionsTitle => '品質検査';

  @override
  String get inspectionsRecord => '検査を登録';

  @override
  String get inspectionsEmpty => '品質検査は登録されていません。';

  @override
  String get inspectionsEmptyFiltered => 'この結果の検査はありません。';

  @override
  String inspectionsLoadErrorPrefix(String error) {
    return '検査の読み込みに失敗しました: $error';
  }

  @override
  String get inspectionsResultPass => '合格';

  @override
  String get inspectionsResultFail => '不合格';

  @override
  String get inspectionsResultPartial => '一部受入';

  @override
  String get inspectionsResultUnknown => '不明な結果';

  @override
  String inspectionsResultAnnounce(String result) {
    return '結果: $result';
  }

  @override
  String get inspectionsNotLinked => '未リンク';

  @override
  String get inspectionsNotLinkedHint =>
      'この検査は入荷にも発注にも紐づいていないため、発注照合が参照することはありません。';

  @override
  String get inspectionsReceiptUnnamed => '入荷番号なし';

  @override
  String get inspectionsHintPass => '受入 — 照合結果は変わりません。';

  @override
  String get inspectionsHintFail => '不受入 — 請求書は不一致となり、品質保留が支払をブロックします。';

  @override
  String get inspectionsHintPartial => '一部受入 — 照合結果は「一部」となり、受入数量が記録されます。';

  @override
  String get inspectionsHintUnknown =>
      'この結果は合格 / 不合格 / 一部受入のいずれにも該当しないため、照合への影響は示せません。';

  @override
  String inspectionsRecorded(String number) {
    return '検査 $number を登録しました';
  }

  @override
  String inspectionsRecordFailed(String error) {
    return '検査を登録できませんでした: $error';
  }

  @override
  String inspectionsReceiptsLoadFailed(String error) {
    return '入荷を読み込めませんでした: $error';
  }

  @override
  String get inspectionRecordTitle => '品質検査の登録';

  @override
  String get inspectionRecordClose => '検査フォームを閉じる';

  @override
  String get inspectionRecordReceipt => '入荷';

  @override
  String get inspectionRecordReceiptHint =>
      '発注照合は入荷を通じてのみ検査を参照するため、検査には対象の入荷を指定する必要があります。';

  @override
  String inspectionRecordReceiptsBounded(int shown, int total) {
    return '$total 件のうち最新 $shown 件の入荷を表示しています。対象の入荷が見つからない場合は Web アプリから登録してください。';
  }

  @override
  String get inspectionRecordNoReceipts =>
      '入荷がまだありません。検査は入荷に対して行うため、登録する対象がありません。';

  @override
  String get inspectionRecordNumber => '検査番号';

  @override
  String get inspectionRecordNumberRequired => '検査番号を入力してください';

  @override
  String get inspectionRecordResult => '結果';

  @override
  String get inspectionRecordAcceptedQuantity => '受入数量';

  @override
  String get inspectionRecordRejectedQuantity => '不合格数量';

  @override
  String get inspectionRecordAcceptedRequired => '一部受入の場合は必須';

  @override
  String get inspectionRecordInvalidQuantity => '整数 8 桁・小数 4 桁までで入力してください';

  @override
  String get inspectionRecordInspectedDate => '検査日';

  @override
  String get inspectionRecordDateNotSet => '未設定';

  @override
  String get inspectionRecordClearDate => '検査日をクリア';

  @override
  String get inspectionRecordInspector => '検査者';

  @override
  String get inspectionRecordNotes => '逸脱メモ';

  @override
  String get inspectionRecordNotesHint =>
      '不合格の場合、請求書の照合メッセージにそのまま引用され、品質保留を処理する担当者が読みます。';

  @override
  String get inspectionRecordSubmit => '検査を登録';

  @override
  String get inspectionDetailTitle => '検査';

  @override
  String get inspectionDetailNotFound => '検査が見つかりません';

  @override
  String inspectionDetailErrorPrefix(String error) {
    return '検査を読み込めませんでした: $error';
  }

  @override
  String get inspectionDetailFieldReceipt => '入荷';

  @override
  String get inspectionDetailFieldInspectedDate => '検査日';

  @override
  String get inspectionDetailFieldInspector => '検査者';

  @override
  String get inspectionDetailFieldAccepted => '受入数量';

  @override
  String get inspectionDetailFieldRejected => '不合格数量';

  @override
  String get inspectionDetailFieldStatus => 'ステータス';

  @override
  String get inspectionDetailFieldCreated => '作成日時';

  @override
  String get inspectionDetailSectionNotes => '逸脱メモ';

  @override
  String get adaptiveTitle => '適応型ワークフロー';

  @override
  String get adaptiveTabSuggestions => '推奨';

  @override
  String get adaptiveTabPatterns => '承認パターン';

  @override
  String get adaptiveTabAnomalies => '異常検知';

  @override
  String get adaptiveAdvisoryNote =>
      'ここに表示される内容はすべて助言です。この画面でワークフローが変更されたことはありません。推奨は、適切なロールを持つ担当者が Web アプリで適用したときに初めて有効になり、その適用は手動編集と同じ監査対象の経路を通ります。';

  @override
  String get adaptiveSuggestionsEmpty => '推奨はありません。一貫した承認履歴がまだ十分ではありません。';

  @override
  String get adaptiveSuggestionsError => '推奨を読み込めませんでした。';

  @override
  String get adaptiveSuggestionsShowOpen => '未処理';

  @override
  String get adaptiveSuggestionsShowAll => 'すべて';

  @override
  String adaptiveSuggestionsConfidence(String pct) {
    return '信頼度 $pct%';
  }

  @override
  String get adaptiveSuggestionsDismiss => '却下';

  @override
  String get adaptiveSuggestionsDismissTitle => 'この推奨を却下しますか？';

  @override
  String get adaptiveSuggestionsDismissBody =>
      '再計算後も却下状態が維持されます。いずれの場合もワークフローは変更されません。';

  @override
  String get adaptiveSuggestionsDismissed => '推奨を却下しました。';

  @override
  String adaptiveSuggestionsDismissFailed(String error) {
    return 'その推奨を却下できませんでした: $error';
  }

  @override
  String get adaptiveSuggestionStatusOpen => '未処理';

  @override
  String get adaptiveSuggestionStatusDismissed => '却下済み';

  @override
  String get adaptiveSuggestionStatusApplied => '適用済み';

  @override
  String get adaptiveSuggestionStatusStale => '陳腐化';

  @override
  String get adaptiveSuggestionStatusUnknown => '不明なステータス';

  @override
  String adaptiveSuggestionStatusAnnounce(String status) {
    return 'ステータス: $status';
  }

  @override
  String get adaptivePatternsError => '承認パターンを読み込めませんでした。';

  @override
  String get adaptivePatternsEmptyApprovers => 'この期間の承認判断はまだありません。';

  @override
  String get adaptivePatternsEmptyVendors => 'この期間の取引先の承認履歴はまだありません。';

  @override
  String get adaptivePatternsSectionApprovers => '承認者別';

  @override
  String get adaptivePatternsSectionVendors => '取引先別';

  @override
  String adaptivePatternsLookback(int days) {
    return 'このワークスペース自身の直近 $days 日間の承認履歴に基づく決定論的な統計です。モデルは使わず、表示ごとに再計算されます。';
  }

  @override
  String get adaptivePatternsCurrencyNote => '金額は組織の報告通貨で表示されます。';

  @override
  String get adaptivePatternsUnknownApprover => '不明な承認者';

  @override
  String adaptivePatternsApproverSummary(int approved, int rejected) {
    return '承認 $approved 件 · 却下 $rejected 件';
  }

  @override
  String adaptivePatternsApproverTiming(String rate, String days) {
    return '承認率 $rate% · 中央値 $days 日';
  }

  @override
  String adaptivePatternsVendorConsistency(String pct) {
    return '無修正での承認 $pct%';
  }

  @override
  String adaptivePatternsVendorMoney(String median, String avg) {
    return '中央値 $median · 平均 $avg';
  }

  @override
  String adaptivePatternsUnconverted(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count 件の承認を報告通貨で表現できなかったため、上の金額からは除外されています（サンプル件数には含まれます）',
    );
    return '$_temp0';
  }

  @override
  String get adaptiveAnomaliesIntro =>
      'レビュー中の請求書のうち、金額・承認者・滞留時間の面で取引先の確立したパターンから外れているものです。読み取り専用で、ここでの表示が何かを発生させたり止めたりすることはありません。';

  @override
  String get adaptiveAnomaliesEmpty => 'レビュー中で取引先の通常パターンから外れているものはありません。';

  @override
  String get adaptiveAnomaliesError => '異常スキャンを読み込めませんでした。';

  @override
  String adaptiveAnomaliesScanned(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'レビュー中の請求書 $count 件をスキャンしました。',
    );
    return '$_temp0';
  }

  @override
  String get adaptiveAnomaliesInsufficient => 'この取引先の履歴はまだ十分ではありません。';

  @override
  String get invoiceWarningMissingVendorName => '仕入先名がありません';

  @override
  String get invoiceWarningMissingInvoiceNumber => '請求書番号がありません';

  @override
  String get invoiceWarningMissingAmount => '金額が未入力またはゼロです';

  @override
  String get invoiceWarningDuplicateInvoiceNumber => 'この仕入先で請求書番号が重複しています';

  @override
  String invoiceWarningDuplicateDocument(String invoiceNumber) {
    return 'このファイルは請求書 $invoiceNumber としてすでにアップロードされています';
  }

  @override
  String get invoiceWarningDuplicateDocumentUnnumbered =>
      'このファイルは別の請求書としてすでにアップロードされています';

  @override
  String get invoiceWarningPossibleDuplicateInvoiceNumber =>
      '重複の可能性: この仕入先の別の請求書の番号がほぼ同一です';

  @override
  String get invoiceWarningPossibleDuplicateSameAmountAndDate =>
      '重複の可能性: この仕入先の別の請求書の金額と日付が同じです';

  @override
  String invoiceWarningDuplicateSimilar(
    String similarity,
    String invoiceNumber,
    String vendorName,
    int crossEntityCount,
  ) {
    String _temp0 = intl.Intl.pluralLogic(
      crossEntityCount,
      locale: localeName,
      other: '（別エンティティにほぼ同一の請求書が$crossEntityCount件あります）',
      zero: '',
    );
    return '重複の可能性: $invoiceNumber（$vendorName）と$similarity一致$_temp0';
  }

  @override
  String invoiceWarningDuplicateSimilarUnnamedVendor(
    String similarity,
    String invoiceNumber,
    int crossEntityCount,
  ) {
    String _temp0 = intl.Intl.pluralLogic(
      crossEntityCount,
      locale: localeName,
      other: '（別エンティティにほぼ同一の請求書が$crossEntityCount件あります）',
      zero: '',
    );
    return '重複の可能性: $invoiceNumberと$similarity一致$_temp0';
  }

  @override
  String invoiceWarningDuplicateSimilarUnnumbered(
    String similarity,
    String vendorName,
    int crossEntityCount,
  ) {
    String _temp0 = intl.Intl.pluralLogic(
      crossEntityCount,
      locale: localeName,
      other: '（別エンティティにほぼ同一の請求書が$crossEntityCount件あります）',
      zero: '',
    );
    return '重複の可能性: $vendorNameの別の請求書と$similarity一致$_temp0';
  }

  @override
  String invoiceWarningDuplicateSimilarUnnumberedUnnamedVendor(
    String similarity,
    int crossEntityCount,
  ) {
    String _temp0 = intl.Intl.pluralLogic(
      crossEntityCount,
      locale: localeName,
      other: '（別エンティティにほぼ同一の請求書が$crossEntityCount件あります）',
      zero: '',
    );
    return '重複の可能性: 別の請求書と$similarity一致$_temp0';
  }

  @override
  String invoiceWarningDuplicateSimilarCrossEntity(String similarity) {
    return '重複の可能性: 別エンティティのほぼ同一の請求書と$similarity一致';
  }

  @override
  String invoiceWarningRoundAmount(String amount) {
    return '端数のない金額: $amount';
  }

  @override
  String get invoiceWarningFutureInvoiceDate => '請求日が未来の日付です';

  @override
  String invoiceWarningRushPayment(int days) {
    String _temp0 = intl.Intl.pluralLogic(
      days,
      locale: localeName,
      other: '$days日',
    );
    return '至急支払い: 請求日から$_temp0以内に支払期限が到来します';
  }

  @override
  String get invoiceWarningPastDue => '請求書が支払期限を過ぎています';

  @override
  String invoiceWarningAiAllowanceReached(int included) {
    String _temp0 = intl.Intl.pluralLogic(
      included,
      locale: localeName,
      other: '$included件',
    );
    return 'AI読み取りを一時停止しました: 今月のAI読み取り枠（$_temp0）を使い切りました。手動で入力するか、「設定」→「サブスクリプション」でプランをアップグレードしてください。';
  }

  @override
  String get invoiceWarningAiSpendCapReached =>
      'AI読み取りを一時停止しました: 今月のAI利用上限額に達しました。手動で入力するか、「設定」→「サブスクリプション」で上限額を引き上げてください。';

  @override
  String get invoiceWarningUnverifiedVendor => '仕入先が未検証です';

  @override
  String invoiceWarningPersonalEmailDomain(String domain) {
    return '仕入先のメールアドレスが個人向けドメインです: $domain';
  }

  @override
  String invoiceWarningNewVendorLargeAmount(int days, String amount) {
    String _temp0 = intl.Intl.pluralLogic(
      days,
      locale: localeName,
      other: '$days日',
    );
    return '新規仕入先（$_temp0前に登録）が高額請求 $amount を提出しています';
  }

  @override
  String get invoiceWarningRemitToChanged => 'この仕入先の前回承認済み請求書から送金先住所が変更されています';

  @override
  String invoiceWarningAmountAboveVendorMean(
    String amount,
    String sigma,
    String mean,
  ) {
    return '金額 $amount はこの仕入先の過去平均（$mean）を$sigmaσ上回っています';
  }

  @override
  String get invoiceWarningAnomalyCheckUnfinished =>
      '自動の異常チェックを完了できませんでした。この請求書を仕入先の過去の請求書と比較してください';

  @override
  String invoiceWarningLlmAnomaly(String reason) {
    return 'AI が検知した異常: $reason';
  }

  @override
  String invoiceWarningLineTotalMismatch(
    String lineItemsTotal,
    String headerAmount,
  ) {
    return '明細合計は $lineItemsTotal ですが、請求金額は $headerAmount です';
  }

  @override
  String invoiceWarningPriceVarianceOver(
    String deltaPct,
    String item,
    String unitPrice,
    String baselineUnitPrice,
  ) {
    return '単価が$itemにおけるこの仕入先の基準を$deltaPct上回っています（$unitPrice / 基準 $baselineUnitPrice）';
  }

  @override
  String invoiceWarningPriceVarianceUnder(
    String deltaPct,
    String item,
    String unitPrice,
    String baselineUnitPrice,
  ) {
    return '単価が$itemにおけるこの仕入先の基準を$deltaPct下回っています（$unitPrice / 基準 $baselineUnitPrice）';
  }

  @override
  String invoiceWarningNewChargeLine(String item) {
    return 'この仕入先の新しい請求項目：$item は過去の承認済み請求書のどの明細とも一致しません';
  }

  @override
  String invoiceWarningFeeIncrease(
    String item,
    String deltaPct,
    String amount,
    String previousAmount,
  ) {
    return '手数料 $item が$deltaPct増加し $amount になりました（この仕入先の前回の承認済み請求書では $previousAmount）';
  }

  @override
  String invoiceWarningPoNotFound(String poNumber) {
    return '発注 $poNumber が見つかりません';
  }

  @override
  String invoiceWarningPoAmountVariance(
    String variancePct,
    String poNumber,
    String invoiceAmount,
    String poTotal,
  ) {
    return '発注 $poNumber との金額差異 $variancePct（請求 $invoiceAmount / 発注 $poTotal）';
  }

  @override
  String invoiceWarningPoBilledBeyondTotal(
    String billedAmount,
    String poNumber,
    String poTotal,
  ) {
    return '他の請求書が発注 $poNumber（合計 $poTotal）に対してすでに $billedAmount を請求しています — この請求書でその合計を超えます';
  }

  @override
  String invoiceWarningPoBilledBeyondReceipt(
    String totalBilled,
    String poNumber,
    String receivedValue,
  ) {
    return '発注 $poNumber の請求書は、この請求書を含めて $totalBilled を請求しています。入荷済みの物品は $receivedValue 分です';
  }

  @override
  String invoiceWarningPoAmountVariancePoCurrencyUnknown(
    String variancePct,
    String poNumber,
    String invoiceAmount,
    String poTotal,
  ) {
    return '通貨が記録されていない発注 $poNumber との金額差異 $variancePct（請求 $invoiceAmount / 発注 $poTotal）';
  }

  @override
  String invoiceWarningPoCurrencyMismatch(
    String invoiceCurrency,
    String poNumber,
    String poCurrency,
  ) {
    return '請求書は $invoiceCurrency、発注 $poNumber は $poCurrency のため、金額を比較していません';
  }

  @override
  String invoiceWarningPoCurrencyMismatchInvoiceCurrencyUnknown(
    String poNumber,
    String poCurrencies,
  ) {
    return '請求書に有効な通貨が記録されておらず、$poNumber の発注は異なる通貨 ($poCurrencies) のため、金額を比較していません';
  }

  @override
  String invoiceWarningPoCancelled(String poNumber) {
    return '発注 $poNumber は取り消されています — 請求書はこの発注と照合されていません';
  }

  @override
  String invoiceWarningPoNotIssued(String poNumber) {
    return '発注 $poNumber は会計システムでまだ承認されていません — 請求書はこの発注と照合されていません';
  }

  @override
  String invoiceWarningPoTotalUnverifiable(String poNumber) {
    return '発注 $poNumber の合計は前回の同期で会計システムから確認できなかったため、金額を比較していません';
  }

  @override
  String invoiceWarningPoPartialReceipt(String matchType, String poNumber) {
    return '3 ウェイ照合が部分一致 — 発注 $poNumber に対する$matchType照合ですが、発注数量の一部のみ入荷しています';
  }

  @override
  String invoiceWarningPoOverReceipt(
    String receivedQuantity,
    String orderedQuantity,
    String excessQuantity,
    String poNumber,
  ) {
    return '過剰入荷: 発注 $poNumber で発注 $orderedQuantity に対し $receivedQuantity 入荷（+$excessQuantity）';
  }

  @override
  String invoiceWarningPoOverReceiptUnquantified(String poNumber) {
    return '発注 $poNumber の発注数量を超える入荷があります';
  }

  @override
  String invoiceWarningQualityInspectionFailed(String poNumber) {
    return '発注 $poNumber の品質検査が不合格です';
  }

  @override
  String invoiceWarningQualityInspectionFailedNotes(
    String poNumber,
    String notes,
  ) {
    return '発注 $poNumber の品質検査が不合格です: $notes';
  }

  @override
  String invoiceWarningQualityInspectionMissing(String poNumber) {
    return '発注 $poNumber に品質検査が必要ですが記録がありません';
  }

  @override
  String invoiceWarningQualityPartialAcceptance(
    String acceptedQuantity,
    String poNumber,
  ) {
    return '一部受入: 発注 $poNumber で発注数量のうち $acceptedQuantity を受入';
  }

  @override
  String invoiceWarningQualityPartialAcceptanceUnquantified(String poNumber) {
    return '発注 $poNumber の検査で品質を一部受入しました';
  }

  @override
  String invoiceWarningRecurringVarianceOver(
    String amount,
    String deltaPct,
    String templateName,
    String expectedAmount,
  ) {
    return '金額 $amount は定期テンプレート「$templateName」の予定金額 $expectedAmount を$deltaPct上回っています';
  }

  @override
  String invoiceWarningRecurringVarianceUnder(
    String amount,
    String deltaPct,
    String templateName,
    String expectedAmount,
  ) {
    return '金額 $amount は定期テンプレート「$templateName」の予定金額 $expectedAmount を$deltaPct下回っています';
  }

  @override
  String invoiceWarningContractExpired(
    String invoiceDate,
    String contractNumber,
    String endDate,
  ) {
    return '請求日 $invoiceDate は契約 $contractNumber の満了日（$endDate）より後です';
  }

  @override
  String invoiceWarningContractNotStarted(
    String invoiceDate,
    String contractNumber,
    String startDate,
  ) {
    return '請求日 $invoiceDate は契約 $contractNumber の開始日（$startDate）より前です';
  }

  @override
  String invoiceWarningContractTerminated(String contractNumber) {
    return '解約済み契約 $contractNumber に対する支出が記録されています';
  }

  @override
  String invoiceWarningContractCancelled(String contractNumber) {
    return 'キャンセル済み契約 $contractNumber に対する支出が記録されています';
  }

  @override
  String invoiceWarningContractVendorMismatch(String contractNumber) {
    return '請求書の仕入先が契約 $contractNumber の仕入先と一致しません';
  }

  @override
  String invoiceWarningContractSpendLimitExceeded(
    String cumulativeSpend,
    String contractNumber,
    String spendLimit,
  ) {
    return '累計支出 $cumulativeSpend が契約 $contractNumber の上限 $spendLimit を超えています';
  }

  @override
  String invoiceWarningContractSpendLimitExceededNotToExceed(
    String cumulativeSpend,
    String contractNumber,
    String spendLimit,
  ) {
    return '累計支出 $cumulativeSpend が契約 $contractNumber の上限 $spendLimit を超えています（超過不可）';
  }

  @override
  String invoiceWarningContractCurrencyMismatch(
    String invoiceCurrency,
    String contractNumber,
    String contractCurrency,
  ) {
    return '請求書は $invoiceCurrency、契約 $contractNumber は $contractCurrency のため、支出上限を確認していません';
  }

  @override
  String invoiceWarningContractCurrencyMismatchInvoiceCurrencyUnknown(
    String contractNumber,
    String contractCurrency,
  ) {
    return '請求書に有効な通貨が記録されていないため、契約 $contractNumber の $contractCurrency 建て支出上限を確認していません';
  }

  @override
  String invoiceWarningContractGlNotAllowed(
    String glAccount,
    String contractNumber,
  ) {
    return '勘定科目 $glAccount は契約 $contractNumber で許可された科目の範囲外です';
  }

  @override
  String invoiceWarningLateFeeOnTimePayment(
    String item,
    String amount,
    String previousInvoiceNumber,
    String paidOn,
    String dueDate,
  ) {
    return '$item（$amount）は延滞料または金融手数料のようですが、この仕入先の前回の請求書 $previousInvoiceNumber は $paidOn に支払われています（期日 $dueDate）';
  }

  @override
  String invoiceWarningChargeNotInContract(
    String item,
    String amount,
    String contractNumber,
  ) {
    return '$item（$amount）は契約 $contractNumber のどの明細にも許可された料金にも一致しません';
  }

  @override
  String invoiceWarningSelfCorrectionTotalReconciliation(
    String subtotal,
    String tax,
    String shipping,
    String discount,
    String expected,
    String amount,
  ) {
    return '金額が一致しません: 小計（$subtotal）+ 税（$tax）+ 送料（$shipping）− 割引（$discount）= $expected ですが、合計は $amount です。';
  }

  @override
  String invoiceWarningSelfCorrectionDateOrdering(
    String dueDate,
    String invoiceDate,
  ) {
    return '支払期限（$dueDate）が請求日（$invoiceDate）より前です。';
  }

  @override
  String invoiceWarningItemisedShippingDropped(
    String shipping,
    String lineNumber,
  ) {
    return '送料 $shipping はこの請求書の明細 $lineNumber にすでに含まれているため、ヘッダーの送料として二重に計上していません。合計を書類と照合してください。';
  }

  @override
  String invoiceWarningSelfCorrectionLineItemsSum(
    String lineItemsTotal,
    String amount,
  ) {
    return '明細合計（$lineItemsTotal）が請求金額（$amount）と一致しません。';
  }

  @override
  String invoiceWarningSelfCorrectionCurrencyConflict(
    String printedCurrency,
    String fieldCurrency,
  ) {
    return '金額は $printedCurrency で記載されていますが、請求書の通貨は $fieldCurrency です。金額は空欄のままです。書類から入力してください。';
  }

  @override
  String invoiceWarningSelfCorrectionCurrencyMixed(String printedCurrencies) {
    return '金額が複数の通貨（$printedCurrencies）で記載されています。金額は空欄のままです。書類から入力してください。';
  }

  @override
  String invoiceWarningSelfCorrectionLineItemMath(
    String lineNumber,
    String quantity,
    String unitPrice,
    String expected,
    String total,
  ) {
    return '明細 $lineNumber: $quantity × $unitPrice = $expected ですが、合計は $total です。';
  }

  @override
  String invoiceWarningGlCodesNotInChart(String codes) {
    return '有効な勘定科目表にない勘定科目のため未設定: $codes';
  }

  @override
  String invoiceWarningGlCodeStalePrior(String code) {
    return 'この仕入先のキャッシュされた勘定科目「$code」は有効な勘定科目表にありません。';
  }

  @override
  String invoicePoMatchIssuePoNotFound(String poNumber) {
    return '発注 $poNumber が見つかりません';
  }

  @override
  String invoicePoMatchIssueCurrencyMismatch(
    String invoiceCurrency,
    String poCurrency,
  ) {
    return '通貨の不一致: 請求は $invoiceCurrency、発注は $poCurrency — 金額は比較されていません';
  }

  @override
  String invoicePoMatchIssueCurrencyMismatchInvoiceCurrencyUnknown(
    String poCurrencies,
  ) {
    return '通貨の不一致: 請求に有効な通貨がなく、発注は $poCurrencies — 金額は比較されていません';
  }

  @override
  String get invoicePoMatchIssuePoCancelled => '発注は取り消されています — 金額は比較されていません';

  @override
  String get invoicePoMatchIssuePoNotIssued =>
      '発注は会計システムでまだ承認されていません — 金額は比較されていません';

  @override
  String get invoicePoMatchIssuePoTotalUnverifiable =>
      '発注の合計は前回の同期で会計システムにより確認されていません — 金額は比較されていません';

  @override
  String invoicePoMatchIssueAmountMismatch(
    String invoiceAmount,
    String poTotal,
    String variancePct,
  ) {
    return '金額の不一致: 請求 $invoiceAmount / 発注 $poTotal（$variancePct）';
  }

  @override
  String invoicePoMatchIssueAmountMismatchPoCurrencyUnknown(
    String invoiceAmount,
    String poTotal,
    String variancePct,
  ) {
    return '金額の不一致: 請求 $invoiceAmount / 発注 $poTotal（$variancePct）';
  }

  @override
  String invoicePoMatchIssueAmountMismatchCurrencyUnknown(
    String invoiceAmount,
    String poTotal,
    String variancePct,
  ) {
    return '金額の不一致: 請求 $invoiceAmount / 発注 $poTotal（$variancePct）';
  }

  @override
  String invoicePoMatchIssuePartialReceipt(String receivedPct) {
    return '一部入荷: 発注数量の $receivedPct を入荷';
  }

  @override
  String invoicePoMatchIssueOverReceipt(
    String receivedQuantity,
    String orderedQuantity,
    String excessQuantity,
  ) {
    return '過剰入荷: 発注 $orderedQuantity に対し $receivedQuantity 入荷（+$excessQuantity）';
  }

  @override
  String get invoicePoMatchIssueInspectionFailed => '品質検査不合格';

  @override
  String invoicePoMatchIssueInspectionFailedNotes(String notes) {
    return '品質検査不合格: $notes';
  }

  @override
  String invoicePoMatchIssuePartialAcceptance(String acceptedQuantity) {
    return '一部受入: 発注数量のうち $acceptedQuantity を受入';
  }

  @override
  String get invoicePoMatchIssuePartialAcceptanceUnquantified =>
      '一部受入: 発注数量の一部を受入';

  @override
  String get invoicePoMatchIssueInspectionRequiredMissing => '品質検査が必要ですが未実施です';

  @override
  String get exceptionDescriptionMissingDataAfterExtraction =>
      '抽出後も必須項目が不足しています';

  @override
  String exceptionDescriptionPriceVarianceFindings(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count件の明細',
    );
    return '$_temp0で仕入先履歴との単価差異';
  }

  @override
  String exceptionDescriptionContractNoncompliantFindings(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count件',
    );
    return '契約遵守に関する指摘 $_temp0';
  }

  @override
  String exceptionDescriptionBillingDriftFindings(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count件',
    );
    return '請求内容の変化に関する指摘 $_temp0';
  }

  @override
  String exceptionDescriptionErpPaidUnrecordedBlockingException(String erp) {
    return '$erp はこの請求書を支払済みと報告していますが、FeohLedger はその支払いを記録できませんでした。この請求書の別の例外が支払いをブロックしています。その例外を解決すると、FeohLedger が支払いを自動的に記録します。';
  }

  @override
  String get exceptionDescriptionErpPaidUnrecordedBlockingExceptionUnnamed =>
      'ご利用の会計システムはこの請求書を支払済みと報告していますが、FeohLedger はその支払いを記録できませんでした。この請求書の別の例外が支払いをブロックしています。その例外を解決すると、FeohLedger が支払いを自動的に記録します。';

  @override
  String exceptionDescriptionErpPaidUnrecordedInRun(String erp) {
    return '$erp はこの請求書を支払済みと報告していますが、FeohLedger はその支払いを記録できませんでした。この請求書は FeohLedger の支払ランにも含まれているため、仕入先に二重に支払われるおそれがあります。ランから外すかランをキャンセルしてから、この例外から会計システムの支払いを記録してください。';
  }

  @override
  String get exceptionDescriptionErpPaidUnrecordedInRunUnnamed =>
      'ご利用の会計システムはこの請求書を支払済みと報告していますが、FeohLedger はその支払いを記録できませんでした。この請求書は FeohLedger の支払ランにも含まれているため、仕入先に二重に支払われるおそれがあります。ランから外すかランをキャンセルしてから、この例外から会計システムの支払いを記録してください。';

  @override
  String exceptionDescriptionErpPaidUnrecordedPaymentLive(String erp) {
    return '$erp はこの請求書を支払済みと報告していますが、FeohLedger はその支払いを記録できませんでした。FeohLedger 自身の支払いがこの請求書に対して進行中のため、仕入先に二重に支払われるおそれがあります。会計システムの支払いが正しい場合はその支払いを無効にしてから、この例外から会計システムの支払いを記録してください。';
  }

  @override
  String get exceptionDescriptionErpPaidUnrecordedPaymentLiveUnnamed =>
      'ご利用の会計システムはこの請求書を支払済みと報告していますが、FeohLedger はその支払いを記録できませんでした。FeohLedger 自身の支払いがこの請求書に対して進行中のため、仕入先に二重に支払われるおそれがあります。会計システムの支払いが正しい場合はその支払いを無効にしてから、この例外から会計システムの支払いを記録してください。';

  @override
  String exceptionDescriptionErpPaidUnrecordedCardLive(String erp) {
    return '$erp はこの請求書を支払済みと報告していますが、FeohLedger はその支払いを記録できませんでした。この請求書のバーチャルカードがまだ有効なため、仕入先に二重に支払われるおそれがあります。カードをキャンセルしてから、この例外から会計システムの支払いを記録してください。';
  }

  @override
  String get exceptionDescriptionErpPaidUnrecordedCardLiveUnnamed =>
      'ご利用の会計システムはこの請求書を支払済みと報告していますが、FeohLedger はその支払いを記録できませんでした。この請求書のバーチャルカードがまだ有効なため、仕入先に二重に支払われるおそれがあります。カードをキャンセルしてから、この例外から会計システムの支払いを記録してください。';

  @override
  String exceptionDescriptionErpPaidUnrecordedCreditConflict(String erp) {
    return '$erp はこの請求書を支払済みと報告していますが、FeohLedger はその支払いを記録できませんでした。適用済みの貸方票がこの請求書の仕入先または通貨と一致しなくなったため、支払額を確定できません。貸方票を修正してから、この例外から会計システムの支払いを記録してください。';
  }

  @override
  String get exceptionDescriptionErpPaidUnrecordedCreditConflictUnnamed =>
      'ご利用の会計システムはこの請求書を支払済みと報告していますが、FeohLedger はその支払いを記録できませんでした。適用済みの貸方票がこの請求書の仕入先または通貨と一致しなくなったため、支払額を確定できません。貸方票を修正してから、この例外から会計システムの支払いを記録してください。';

  @override
  String exceptionDescriptionErpPaidUnrecordedNothingToPay(String erp) {
    return '$erp はこの請求書を支払済みと報告していますが、FeohLedger はその支払いを記録できませんでした。貸方票が請求書の全額にすでに充当されているため、記録する支払いはありません。会計システムで請求書を確認してから、この例外を解決してください。';
  }

  @override
  String get exceptionDescriptionErpPaidUnrecordedNothingToPayUnnamed =>
      'ご利用の会計システムはこの請求書を支払済みと報告していますが、FeohLedger はその支払いを記録できませんでした。貸方票が請求書の全額にすでに充当されているため、記録する支払いはありません。会計システムで請求書を確認してから、この例外を解決してください。';

  @override
  String exceptionDescriptionErpPaidUnrecordedNotPayable(String erp) {
    return '$erp はこの請求書を支払済みと報告していますが、FeohLedger はその支払いを記録できませんでした。この請求書は支払済みにできるステータスではありません。請求書を確認してから、この例外から会計システムの支払いを記録するか、例外を解決してください。';
  }

  @override
  String get exceptionDescriptionErpPaidUnrecordedNotPayableUnnamed =>
      'ご利用の会計システムはこの請求書を支払済みと報告していますが、FeohLedger はその支払いを記録できませんでした。この請求書は支払済みにできるステータスではありません。請求書を確認してから、この例外から会計システムの支払いを記録するか、例外を解決してください。';

  @override
  String exceptionDescriptionErpPaidUnrecordedAmountMismatch(String erp) {
    return '$erp はこの請求書を支払済みと報告していますが、FeohLedger はその支払いを記録できませんでした。支払済みとされた金額が、クレジットメモと早期支払割引を反映した後に FeohLedger でこの請求書が支払うべき金額と一致しません。会計システムと FeohLedger の請求書を確認して誤っている方を修正してから、この例外から会計システムの支払いを記録するか、例外を解決してください。';
  }

  @override
  String get exceptionDescriptionErpPaidUnrecordedAmountMismatchUnnamed =>
      'ご利用の会計システムはこの請求書を支払済みと報告していますが、FeohLedger はその支払いを記録できませんでした。支払済みとされた金額が、クレジットメモと早期支払割引を反映した後に FeohLedger でこの請求書が支払うべき金額と一致しません。会計システムと FeohLedger の請求書を確認して誤っている方を修正してから、この例外から会計システムの支払いを記録するか、例外を解決してください。';

  @override
  String exceptionDescriptionErpPaidUnrecordedOther(String erp) {
    return '$erp はこの請求書を支払済みと報告していますが、FeohLedger はその支払いを記録できませんでした。FeohLedger が記録を拒否しました。請求書を確認してから、この例外から会計システムの支払いを記録するか、例外を解決してください。';
  }

  @override
  String get exceptionDescriptionErpPaidUnrecordedOtherUnnamed =>
      'ご利用の会計システムはこの請求書を支払済みと報告していますが、FeohLedger はその支払いを記録できませんでした。FeohLedger が記録を拒否しました。請求書を確認してから、この例外から会計システムの支払いを記録するか、例外を解決してください。';

  @override
  String exceptionDescriptionErpPaidWithdrawn(String erp) {
    return '$erp はこの請求書を支払済みと報告しましたが、現在は支払済みと表示していません。FeohLedger はその支払いを記録していません。会計システムで請求書を確認し、まだ未払いであればこの例外を解決して通常どおり支払ってください。';
  }

  @override
  String get exceptionDescriptionErpPaidWithdrawnUnnamed =>
      'ご利用の会計システムはこの請求書を支払済みと報告しましたが、現在は支払済みと表示していません。FeohLedger はその支払いを記録していません。会計システムで請求書を確認し、まだ未払いであればこの例外を解決して通常どおり支払ってください。';

  @override
  String exceptionDescriptionErpPaidRetryFailed(String erp) {
    return '$erp はこの請求書を支払済みと報告していますが、FeohLedger はその支払いを自動的に記録できませんでした。内容を確認してから、この例外から会計システムの支払いを記録してください。';
  }

  @override
  String get exceptionDescriptionErpPaidRetryFailedUnnamed =>
      'ご利用の会計システムはこの請求書を支払済みと報告していますが、FeohLedger はその支払いを自動的に記録できませんでした。内容を確認してから、この例外から会計システムの支払いを記録してください。';

  @override
  String exceptionDescriptionErpSettledShort(String erp) {
    return '$erp はこの請求書を支払済みと報告していますが、FeohLedger 自身の支払いが買掛金担当の承認額より少なく決済されたため、請求書は「支払予定」で保留されています。支払いを開き、決済額を受け入れるか支払いを無効にしてください。';
  }

  @override
  String get exceptionDescriptionErpSettledShortUnnamed =>
      'ご利用の会計システムはこの請求書を支払済みと報告していますが、FeohLedger 自身の支払いが買掛金担当の承認額より少なく決済されたため、請求書は「支払予定」で保留されています。支払いを開き、決済額を受け入れるか支払いを無効にしてください。';

  @override
  String exceptionDescriptionErpVoidedAfterPost(String erp) {
    return '$erp はこの請求書を無効または取消と報告していますが、FeohLedger はすでに支払いへ回していたため、ここでは取り消していません。仕入先への支払いが進行中か確認し、請求書が本当に無効なら停止または回収してください。';
  }

  @override
  String get exceptionDescriptionErpVoidedAfterPostUnnamed =>
      'ご利用の会計システムはこの請求書を無効または取消と報告していますが、FeohLedger はすでに支払いへ回していたため、ここでは取り消していません。仕入先への支払いが進行中か確認し、請求書が本当に無効なら停止または回収してください。';

  @override
  String exceptionDescriptionErpVoidOutcomeUnknown(String erp) {
    return '$erp でこの請求書が無効化された可能性があります。FeohLedger は無効化を開始しましたが、その結果を確認できていません。この請求書が支払われる前に会計システム側で確認してください。無効になっている場合は、この請求書から再度無効化してここでの処理を完了し、その後この例外を解決してください。';
  }

  @override
  String get exceptionDescriptionErpVoidOutcomeUnknownUnnamed =>
      'ご利用の会計システムでこの請求書が無効化された可能性があります。FeohLedger は無効化を開始しましたが、その結果を確認できていません。この請求書が支払われる前に会計システム側で確認してください。無効になっている場合は、この請求書から再度無効化してここでの処理を完了し、その後この例外を解決してください。';

  @override
  String exceptionDescriptionErpVoidOrphanedOutcomeUnknown(String erp) {
    return '$erp でこの請求書が無効化された可能性があります。FeohLedger は無効化を送信しましたが、その結果を確認できておらず、無効化を記録する前にこの請求書の処理が先に進みました。この請求書が支払われる前に会計システム側で確認し、請求書が有効か無効かがわかったら、この例外を解決してください。';
  }

  @override
  String get exceptionDescriptionErpVoidOrphanedOutcomeUnknownUnnamed =>
      'ご利用の会計システムでこの請求書が無効化された可能性があります。FeohLedger は無効化を送信しましたが、その結果を確認できておらず、無効化を記録する前にこの請求書の処理が先に進みました。この請求書が支払われる前に会計システム側で確認し、請求書が有効か無効かがわかったら、この例外を解決してください。';

  @override
  String get exceptionDescriptionErpCreditSettlement =>
      '会計システムではこの請求書が、少なくとも一部は会計システム側で適用された仕入先の貸方票で消し込まれています。未払い額を誰かが確認するまで、FeohLedger はこれを支払いません。';

  @override
  String get exceptionDescriptionErpSettledNoPayment =>
      '会計システムではこの請求書に未払い残高はありませんが、支払いの記録もありません（会計システム側で貸方票が適用されたか、残高が償却されています）。未払い額を誰かが確認するまで、FeohLedger はこれを支払いません。';

  @override
  String get exceptionDescriptionErpPaidWhileScheduled =>
      '会計システムではこの請求書が FeohLedger 以外の支払いで支払済みになっていますが、FeohLedger でも支払いが予定されています。両方が仕入先に届く前に、どちらかを停止または無効にしてください。';

  @override
  String get exceptionDescriptionErpPaidWhilePaymentInFlight =>
      '会計システムではこの請求書が支払済みになっていますが、FeohLedger の支払いはまだ完了していません。何かを無効にする前に、その記録が FeohLedger の支払いなのか、2 件目の支払いなのかを確認してください。';

  @override
  String get exceptionDescriptionErpPaidTwice =>
      'FeohLedger がこの請求書を支払いましたが、会計システムでは FeohLedger 以外の支払いでも支払済みになっています。仕入先に二重に支払われた可能性があります。どちらかの支払いを回収してください。';

  @override
  String get exceptionDescriptionErpPartlyPaidOutside =>
      '会計システムではこの請求書の一部が FeohLedger の外で支払いまたは貸方処理されています。FeohLedger で全額を支払うと過払いになります。支払う前に未払い額を照合してください。';

  @override
  String get exceptionDescriptionErpRecordedPaymentWithdrawn =>
      '会計システムがこの請求書を支払済みと報告し、FeohLedger はその支払いを記録しましたが、会計システムでは支払済みと表示されなくなりました（支払いが会計システム側で削除または無効化されました）。まだ未払いかどうかを確認してください。';

  @override
  String get exceptionDescriptionErpBillDeletedBlocking =>
      'この請求書の転記先である会計システムの伝票が削除または無効化されました。まだ未払いであることを誰かが確認するまで、FeohLedger はこれを支払いません。';

  @override
  String get exceptionDescriptionErpBillDeleted =>
      'この請求書の転記先である会計システムの伝票が削除または無効化されました。帳簿が一致しているか確認してください。';

  @override
  String get exceptionDescriptionErpBillUnlinkedNoDocument =>
      'FeohLedger はこの請求書の会計システム伝票を確認できません。転記時に会計システムがどの伝票を作成したかを返さなかったためです。FeohLedger はこれを支払いません。会計システムでまだ未払いか確認し、FeohLedger 外で支払済みとして記録するか、再転記してください。';

  @override
  String get exceptionDescriptionErpBillUnlinkedNoCompany =>
      'FeohLedger はこの請求書の会計システム伝票を確認できません。転記時に送信先の会計システム会社が記録されなかったためです。FeohLedger はこれを支払いません。会計システムでまだ未払いか確認し、FeohLedger 外で支払済みとして記録するか、再転記してください。';

  @override
  String get exceptionDescriptionErpBillUnlinkedOtherCompany =>
      'FeohLedger はこの請求書の会計システム伝票を確認できません。現在接続している会社とは別の会計システム会社に転記されたためです。FeohLedger はこれを支払いません。会計システムでまだ未払いか確認し、FeohLedger 外で支払済みとして記録するか、再転記してください。';

  @override
  String get exceptionDescriptionErpBillRecordDeleted =>
      'FeohLedger はこの請求書の会計システム伝票を確認できません。接続を解除した会計システム会社のデータとともにリンクが削除されたためです。その会社で伝票が支払済みか確認してから、これを解決すると FeohLedger が支払えるようになります。';

  @override
  String get exceptionDescriptionErpDispatchStoppedPaid =>
      'FeohLedger はこの請求書を支払おうとしていましたが、会計システムではその伝票がすでに支払済みです。支払いは資金が動く前に停止されました。支払う前に未払い額を確認し、この請求書のバーチャルカードがすでに発行されている場合はキャンセルしてください。';

  @override
  String get exceptionDescriptionErpDispatchStoppedPartiallyPaid =>
      'FeohLedger はこの請求書を支払おうとしていましたが、会計システムではその伝票が一部支払済みです。支払いは資金が動く前に停止されました。支払う前に未払い額を確認し、この請求書のバーチャルカードがすでに発行されている場合はキャンセルしてください。';

  @override
  String get exceptionDescriptionErpDispatchStoppedDeleted =>
      'FeohLedger はこの請求書を支払おうとしていましたが、会計システムではその伝票が削除または無効化されています。支払いは資金が動く前に停止されました。支払う前に未払い額を確認し、この請求書のバーチャルカードがすでに発行されている場合はキャンセルしてください。';

  @override
  String get exceptionDescriptionErpDispatchStoppedUnconfirmed =>
      'FeohLedger はこの請求書を支払おうとしていましたが、会計システムはその伝票がまだ未払いのまま開いていることを確認できませんでした。支払いは資金が動く前に停止されました。支払う前に未払い額を確認し、この請求書のバーチャルカードがすでに発行されている場合はキャンセルしてください。';

  @override
  String get exceptionDescriptionErpReportedPaymentVoided =>
      '会計システムが報告した支払いが FeohLedger で無効化されましたが、会計システムではまだ請求書が支払済みと表示されている可能性があります。会計システムの支払いが取り消されたことを誰かが確認するまで、FeohLedger はこれを再び支払いません。';

  @override
  String exceptionDescriptionErpPaymentWritebackFailed(String erp) {
    return '$erp はこの請求書の支払いを記録しなかったため、資金は支払済みにもかかわらず、会計システムでは請求書が未払いのまま表示されています。原因を解消してから、「支払い」でこの支払いの支払実行にある「会計システムへの記録を再実行」を使用してください。';
  }

  @override
  String get exceptionDescriptionErpPaymentWritebackFailedUnnamed =>
      'ご利用の会計システムはこの請求書の支払いを記録しなかったため、資金は支払済みにもかかわらず、会計システムでは請求書が未払いのまま表示されています。原因を解消してから、「支払い」でこの支払いの支払実行にある「会計システムへの記録を再実行」を使用してください。';

  @override
  String exceptionDescriptionErpPaymentWritebackUnconfirmed(
    String erp,
    String marker,
  ) {
    return '$erp にはこの請求書の支払いがすでに表示されている可能性があります。FeohLedger は支払いを送信しましたが、記録されたことを確認できませんでした。支払いを記録する前に、請求書に参照「$marker」の支払いがないか確認してください。';
  }

  @override
  String exceptionDescriptionErpPaymentWritebackUnconfirmedUnnamed(
    String marker,
  ) {
    return 'ご利用の会計システムにはこの請求書の支払いがすでに表示されている可能性があります。FeohLedger は支払いを送信しましたが、記録されたことを確認できませんでした。支払いを記録する前に、請求書に参照「$marker」の支払いがないか確認してください。';
  }

  @override
  String exceptionDescriptionErpPaymentWritebackBalanceOpen(
    String erp,
    String amount,
  ) {
    return '$erp はこの請求書の支払いを記録しましたが、請求書にはまだ $amount の未決済残高が表示されています（FeohLedger で適用した割引またはクレジット）。会計システムで差額を解消してください。';
  }

  @override
  String exceptionDescriptionErpPaymentWritebackBalanceOpenUnnamed(
    String amount,
  ) {
    return 'ご利用の会計システムはこの請求書の支払いを記録しましたが、請求書にはまだ $amount の未決済残高が表示されています（FeohLedger で適用した割引またはクレジット）。会計システムで差額を解消してください。';
  }

  @override
  String exceptionDescriptionErpDiscountCreditPending(
    String erp,
    String amount,
    String credit,
  ) {
    return '$erp はこの請求書の支払いを記録しましたが、請求書にはまだ $amount の未決済残高が表示されています。FeohLedger は早期支払割引のクレジット $credit を計上済みで、これから適用します。別のクレジットは計上しないでください。';
  }

  @override
  String exceptionDescriptionErpDiscountCreditPendingUnnamed(
    String amount,
    String credit,
  ) {
    return 'ご利用の会計システムはこの請求書の支払いを記録しましたが、請求書にはまだ $amount の未決済残高が表示されています。FeohLedger は早期支払割引のクレジット $credit を計上済みで、これから適用します。別のクレジットは計上しないでください。';
  }

  @override
  String exceptionDescriptionErpDiscountCreditPendingUnidentified(
    String erp,
    String amount,
    String marker,
  ) {
    return '$erp はこの請求書の支払いを記録しましたが、請求書にはまだ $amount の未決済残高が表示されています。FeohLedger がこの割引のクレジットを計上している可能性があります。クレジットを計上する前に「$marker」を検索してください。';
  }

  @override
  String exceptionDescriptionErpDiscountCreditPendingUnidentifiedUnnamed(
    String amount,
    String marker,
  ) {
    return 'ご利用の会計システムはこの請求書の支払いを記録しましたが、請求書にはまだ $amount の未決済残高が表示されています。FeohLedger がこの割引のクレジットを計上している可能性があります。クレジットを計上する前に「$marker」を検索してください。';
  }

  @override
  String exceptionDescriptionErpPaymentWritebackDeferred(String erp) {
    return '$erp には、ここで行った支払いがまだ伝わっていません。認証情報が「停止中の設定」で確認されるまで一時停止されているためです。それまで請求書はそちらで未払いのままなので、そちらでは支払わないでください。認証情報が確認されると、FeohLedger が支払いを記録します。';
  }

  @override
  String get exceptionDescriptionErpPaymentWritebackDeferredUnnamed =>
      'ご利用の会計システムには、ここで行った支払いがまだ伝わっていません。認証情報が「停止中の設定」で確認されるまで一時停止されているためです。それまで請求書はそちらで未払いのままなので、そちらでは支払わないでください。認証情報が確認されると、FeohLedger が支払いを記録します。';

  @override
  String exceptionDescriptionErpPaymentVoidWritebackFailed(String erp) {
    return '$erp では、FeohLedger で無効化された支払いによってこの請求書がまだ支払済みと表示されています。会計システムでの無効化に失敗したためです。帳簿を一致させるため、会計システムでその支払いを無効化してください。';
  }

  @override
  String get exceptionDescriptionErpPaymentVoidWritebackFailedUnnamed =>
      'ご利用の会計システムでは、FeohLedger で無効化された支払いによってこの請求書がまだ支払済みと表示されています。会計システムでの無効化に失敗したためです。帳簿を一致させるため、会計システムでその支払いを無効化してください。';

  @override
  String exceptionDescriptionErpDiscountCreditStalled(String erp) {
    return '$erp に、FeohLedger がこの請求書の支払いのために作成したものの、自動で適用または取り消しできなかった早期支払割引のクレジットが残っている可能性があります。そこで「FeohLedger discount」とこの支払いの ID が記載されたクレジットを探し、割引が一度だけ計上されるよう適用または削除してください。';
  }

  @override
  String get exceptionDescriptionErpDiscountCreditStalledUnnamed =>
      'ご利用の会計システムに、FeohLedger がこの請求書の支払いのために作成したものの、自動で適用または取り消しできなかった早期支払割引のクレジットが残っている可能性があります。そこで「FeohLedger discount」とこの支払いの ID が記載されたクレジットを探し、割引が一度だけ計上されるよう適用または削除してください。';

  @override
  String get exceptionDescriptionErpSyncBackFailed =>
      'この請求書の支払いは決済されましたが、FeohLedger が記録を完了できなかったため、資金は出金済みにもかかわらず請求書は「支払済み」になっていません。自動では再試行されません。「支払い」でこの支払いの支払実行にある「会計システムへの記録を再実行」を使用してください。';

  @override
  String exceptionDescriptionExtractionFailed(String errorClass) {
    return '抽出に失敗しました: $errorClass';
  }

  @override
  String exceptionDescriptionPositivePayAlteredAmount(String checkNumber) {
    return 'Positive Pay の返却: 小切手 $checkNumber の金額が改ざんされています';
  }

  @override
  String exceptionDescriptionPositivePayNotOnFile(String checkNumber) {
    return 'Positive Pay の返却: 小切手 $checkNumber は発行ファイルにありません';
  }

  @override
  String get exceptionDescriptionVendorBankChanged =>
      '仕入先の銀行口座情報が変更されました。支払い前に確認してください。';

  @override
  String get exceptionDescriptionPayeeChangedSincePaid =>
      '前回の支払い以降、この請求書の支払先が変更されました。再度支払う前に確認してください。';

  @override
  String get exceptionDescriptionPayeeUnrecordedAfterMerge =>
      '前回の支払い以降に仕入先が統合されましたが、その支払いには支払先が記録されていません。再度支払う前に確認してください。';

  @override
  String exceptionDescriptionApprovalChainConflict(String levels) {
    return '$levels で承認チェーンを完了できません。そのレベルで指名された承認者の少なくとも1人がこの請求書の作成に関与しているため、職務分掌によりその承認は拒否され、署名できる承認者が足りず、エスカレーションでも代替できません。請求書を却下してそのレベルの承認者ではない人に再入力してもらい、今後の請求書のためにワークフロー定義のレベルを変更してください。';
  }

  @override
  String exceptionDescriptionApprovalChainCfoShortfall(String levels) {
    return '$levels で承認チェーンを完了できません。この請求書には CFO の承認が必要ですが、そのレベルで署名できる残りの承認者のうち、CFO である人、または CFO を不在時の代理人にしている人が足りません。エスカレーションでも必要な人数を加えられません。そのレベルで指名された承認者は、この請求書を承認できる CFO を不在時の代理人に設定できます。それ以外の場合は、請求書を却下し、ワークフロー定義のそのレベルに CFO を指名してから再入力してもらってください。';
  }

  @override
  String exceptionDescriptionApprovalChainOpenLevelNoCfo(String levels) {
    return '$levels で承認チェーンを完了できません。この請求書には CFO の承認が必要ですが、このワークスペースに CFO ロールを持つ有効なメンバーがいません。誰かに CFO ロールを付与すると、その人が承認でき、請求書が先へ進みます。';
  }

  @override
  String exceptionDescriptionApprovalChainOpenLevelTooFewCfos(String levels) {
    return '$levels で承認チェーンを完了できません。この請求書のこのレベルに必要な承認は、それぞれ別の CFO が行う必要がありますが、このワークスペースで CFO ロールを持つ人が足りません。この請求書に関与していない人に CFO ロールを追加で付与してください。必要な人数が承認すると、請求書が先へ進みます。';
  }

  @override
  String exceptionDescriptionApprovalChainOpenLevelCfosRefused(String levels) {
    return '$levels で承認チェーンを完了できません。この請求書には CFO の承認が必要ですが、承認できる CFO が足りません。この請求書に関与した CFO や、チェーンの別のレベルで署名する CFO は署名できません。承認できる別の人に CFO ロールを付与すると、請求書が先へ進みます。';
  }

  @override
  String exceptionDescriptionComplianceHoldFindings(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count件の理由',
    );
    return 'コンプライアンス審査のため支払いを保留中（$_temp0）';
  }

  @override
  String get exceptionDescriptionComplianceNoScreenableVendor =>
      '請求書に審査可能な仕入先がありません';

  @override
  String exceptionDescriptionComplianceProviderUnavailable(String provider) {
    return '制裁スクリーニングを実行できませんでした: 設定されたプロバイダー「$provider」のアダプターがありません';
  }

  @override
  String exceptionDescriptionComplianceReviewRequired(
    String provider,
    String matchedList,
  ) {
    return '$provider による仕入先スクリーニングで確認が必要です（$matchedList）';
  }

  @override
  String exceptionDescriptionComplianceReviewRequiredUnlisted(String provider) {
    return '$provider による仕入先スクリーニングで確認が必要です（スクリーニング記録を参照）';
  }

  @override
  String exceptionDescriptionComplianceScreeningFailed(String provider) {
    return '制裁スクリーニングで $provider から有効な回答を得られませんでした';
  }

  @override
  String exceptionDescriptionComplianceUnrecognisedResult(
    String provider,
    String result,
  ) {
    return '$provider による仕入先スクリーニングが不明な結果「$result」を返しました。確認が必要なものとして扱います';
  }

  @override
  String exceptionDescriptionComplianceAdverseMedia(String provider) {
    return '$provider による仕入先スクリーニングで否定的な報道が見つかりました。買掛金担当の確認が必要です';
  }

  @override
  String get exceptionDescriptionComplianceAdverseMediaUnnamedProvider =>
      '仕入先スクリーニングで否定的な報道が見つかりました。買掛金担当の確認が必要です';

  @override
  String exceptionDescriptionComplianceAmlSpend(
    String projected,
    String threshold,
  ) {
    return 'この仕入先への過去12か月の支出が $projected（しきい値 $threshold）に達します。買掛金担当の確認が必要です';
  }

  @override
  String exceptionDescriptionComplianceAmlSpendPartial(
    String projected,
    String threshold,
    int excluded,
  ) {
    String _temp0 = intl.Intl.pluralLogic(
      excluded,
      locale: localeName,
      other: '$excluded件の支払い',
    );
    return 'この仕入先への過去12か月の支出が少なくとも $projected（しきい値 $threshold）に達します。買掛金担当の確認が必要です。本拠通貨の金額がない$_temp0は除外されているため、実際の合計はこれより多くなります';
  }

  @override
  String exceptionDescriptionPaymentAgedOut(
    String paymentId,
    String hours,
    String invoiceStatus,
  ) {
    return '支払い $paymentId は $hours 時間後も処理中のままだったため、照合処理が失敗としてマークしました。決済網から確認がなく、資金が移動したかどうかは不明です。請求書のステータスは「$invoiceStatus」です。決済代行会社に確認し、取消または再支払いを行ってください。解決するまで、この請求書は新しい支払実行の対象外です。';
  }

  @override
  String exceptionDescriptionPaymentDispatchInDoubt(
    String paymentId,
    String failureCode,
  ) {
    return '支払い $paymentId は送信中に失敗しました（$failureCode）。決済代行会社がすでに受け付けていた可能性があり、資金が移動したかどうかは不明です。決済代行会社に確認し、取消または再支払いを行ってください。解決するまで、この請求書は新しい支払実行の対象外です。';
  }

  @override
  String exceptionDescriptionPaymentDispatchInterruptedFailed(
    String paymentId,
  ) {
    return '支払い $paymentId は失敗しましたが、以前の送信試行が決済代行会社に届いた可能性がある時点で中断されたため、資金が移動したかどうかは不明です。決済代行会社に確認し、取消または再支払いを行ってください。解決するまで、この請求書は新しい支払実行の対象外です。';
  }

  @override
  String exceptionDescriptionPaymentDispatchInterruptedCancelled(
    String paymentId,
  ) {
    return '支払い $paymentId はキャンセルされましたが、以前の送信試行が決済代行会社に届いた可能性がある時点で中断されたため、資金が移動したかどうかは不明です。決済代行会社に確認し、取消または再支払いを行ってください。解決するまで、この請求書は新しい支払実行の対象外です。';
  }

  @override
  String exceptionDescriptionPaymentVoidedInFlight(String paymentId) {
    return '支払い $paymentId は処理中に取り消されましたが、決済代行会社は停止を確認していないため、資金がまだ移動する可能性があります。この請求書を再度支払う前に、決済されないことを決済代行会社に確認してください。解決するまで、この請求書は新しい支払実行の対象外です。';
  }

  @override
  String exceptionDescriptionPaymentVoidedAfterSettlement(String paymentId) {
    return '支払い $paymentId は決済済みの後に取り消されましたが、資金が戻ったことを示す記録はありません。この請求書を再度支払う前に、返金または返還されたことを決済代行会社または仕入先に確認してください。解決するまで、この請求書は新しい支払実行の対象外です。';
  }

  @override
  String exceptionDescriptionPaymentCompletedAfterVoid(String paymentId) {
    return '支払い $paymentId は、ここで取り消しまたはキャンセルされた後に決済代行会社で決済されたため、この請求書は二重に支払われた可能性があります。決済代行会社でその決済を確認し、この請求書の他の支払いと照合して重複分を回収してください。解決するまで、この請求書は新しい支払実行の対象外です。';
  }

  @override
  String exceptionDescriptionPaymentCompletedAfterFailure(String paymentId) {
    return '支払い $paymentId は、ここで失敗として記録された後に決済代行会社で決済されたため、この請求書は二重に支払われた可能性があります。決済代行会社でその決済を確認し、この請求書の他の支払いと照合して重複分を回収してください。解決するまで、この請求書は新しい支払実行の対象外です。';
  }

  @override
  String exceptionDescriptionCardSettledAfterCancel(String lastFour) {
    return '末尾 $lastFour のカードが取消後に請求されたため、この請求書は二重に支払われた可能性があります。カード発行会社でその請求を確認し、この請求書の他の支払いと照合して重複分を回収してください。解決するまで、この請求書は新しい支払実行の対象外です。';
  }

  @override
  String exceptionDescriptionErpPostedAfterLostClaim(String erpRef) {
    return 'ERP にはこの請求書の伝票 $erpRef があり、すでに担当ではなくなった送信によって登録されたため、ERP に二重の伝票が存在する可能性があります。支払いや再試行の前に ERP で重複を確認してください。解決するまで、この請求書は新しい支払実行の対象になりません。';
  }

  @override
  String exceptionDescriptionCardSettlementRefused(String lastFour) {
    return '末尾 $lastFour のカードの決済は有効な金額がなかったため拒否されました。記録されないままカードで資金が動いた可能性があります。カード発行会社でその請求を確認してください。解決するまで、このカードは取消できず、この請求書は新しい支払実行の対象外です。';
  }

  @override
  String exceptionDescriptionCardClearingRefused(String lastFour) {
    return '末尾 $lastFour のカードへの追加請求が記録されていないため、この請求書への支払額は表示より多い可能性があります。カード発行会社でその請求を確認し、差額を記録してください。解決するまで、この請求書は新しい支払実行の対象外です。';
  }

  @override
  String exceptionDescriptionSettlementCurrencyMismatch(
    String settledAmount,
    String settledCurrency,
    String authorizedAmount,
    String authorizedCurrency,
  ) {
    return '決済通貨の不一致: 決済代行会社の報告は $settledAmount $settledCurrency ですが、この支払いの承認額は $authorizedAmount $authorizedCurrency です。承認されていない通貨で資金が移動しました。この請求書を解放する前に決済代行会社と照合してください。';
  }

  @override
  String exceptionDescriptionSettlementAmountOver(
    String settledAmount,
    String settledCurrency,
    String authorizedAmount,
    String authorizedCurrency,
    String variance,
  ) {
    return '決済金額の不一致: 決済代行会社の報告は $settledAmount $settledCurrency で、承認額 $authorizedAmount $authorizedCurrency を上回っています（差異 $variance）。承認されていない金額で資金が移動しました。この請求書を解放する前に決済代行会社と照合してください。';
  }

  @override
  String exceptionDescriptionSettlementAmountUnder(
    String settledAmount,
    String settledCurrency,
    String authorizedAmount,
    String authorizedCurrency,
    String variance,
  ) {
    return '決済金額の不一致: 決済代行会社の報告は $settledAmount $settledCurrency で、承認額 $authorizedAmount $authorizedCurrency を下回っています（差異 $variance）。承認されていない金額で資金が移動しました。この請求書を解放する前に決済代行会社と照合してください。';
  }

  @override
  String get warningsPoMatchStatusMatched => '一致';

  @override
  String get warningsPoMatchStatusMismatch => '不一致';

  @override
  String get warningsPoMatchStatusPartial => '一部';

  @override
  String get warningsPoMatchStatusNoPo => '発注なし';

  @override
  String warningsPoMatchAnnouncement(String summary) {
    return '発注照合: $summary';
  }

  @override
  String get codedRefusalInvoiceNotInReview =>
      'この請求書はレビュー待ちではないため、承認も却下もできません。';

  @override
  String get codedRefusalInvoiceBulkNotFound => '選択中のエンティティにこの請求書が見つかりません。';

  @override
  String codedRefusalInvoiceStatusImmutable(String status) {
    return 'この請求書のステータスは$statusのため、変更できません。';
  }

  @override
  String get codedRefusalInvoiceStillExtracting =>
      'この請求書はまだ読み取り中です。抽出が完了するまでお待ちください。';

  @override
  String get codedRefusalInvoiceRecallOneAtATime =>
      '承認の取り消しは理由を添えて1件ずつ行います。請求書の「承認を取り消す」を使用してください。';

  @override
  String codedRefusalInvoiceBulkRefused(String status) {
    return 'この請求書を$statusに変更できませんでした。';
  }

  @override
  String get codedRefusalInvoiceChecksUnsettled =>
      'この請求書のチェックを完了できませんでした。必要なデータが変わり続けたか、外部サービスの応答に時間がかかりすぎました。この請求書への変更は保存されていません。もう一度お試しください。';

  @override
  String codedRefusalInvoiceRequiredFieldsMissing(String fields) {
    return '必須項目が入力されていません：$fields';
  }

  @override
  String codedRefusalInvoiceTransitionInvalid(String from, String to) {
    return 'この請求書は$fromから$toに移行できません。';
  }

  @override
  String codedRefusalInvoiceTransitionRecallOnly(String from, String to) {
    return 'この請求書を$fromから$toに移行するには、請求書ごとに承認を取り消す必要があります。請求書の「承認を取り消す」を使用してください。';
  }

  @override
  String get codedRefusalInvoiceOnceApprovedNotReread =>
      'この請求書はすでに承認されているため、書類を再読み取りできません。代わりに承認を取り消して修正してください。';

  @override
  String get invoicesBulkSkipNoReason => '理由は示されていません';

  @override
  String get invoicesBulkSkipNoNumber => '請求書（番号なし）';

  @override
  String get reviewVerdictsUnavailable =>
      'ここで実行できる操作を確認できませんでした。下に引いて再試行してください';

  @override
  String get reviewVerdictsChecking => 'ここで実行できる操作を確認しています…';

  @override
  String get payRecordOnlyBanner =>
      'FeohLedger は支払いを記録するだけで送金は行わないため、銀行または会計システムから支払い、ここで各支払いを記録してください（バッチの銀行ファイルは Web アプリにあります）。';

  @override
  String payRecordPrefilledFromErp(String erp) {
    return '$erp が報告した支払いの内容を入力済みです。記録する前に内容を確認してください。';
  }

  @override
  String payRecordErpAmount(String erp) {
    return '$erp が報告した支払額';
  }

  @override
  String payRecordSplitTitle(String erp) {
    return '$erp による支払方法';
  }

  @override
  String get payRecordRailNotStated => '支払方法の記載なし';

  @override
  String get payRecordSplitMethod => '上記の支払方法に分割';

  @override
  String get payRecordSplitStands =>
      'この支払いは複数の支払方法で行われたため、この内訳のまま記録されます。1 つの支払方法では表せません。';

  @override
  String get payRecordSplitDropped =>
      'これらの内訳の合計が支払額と一致しないため、内訳は保持されません。選択した支払方法が支払い全体に記録されます。';

  @override
  String get payRecordSplitUnjudged =>
      'この内訳を保持するかどうかは、支払いを記録するときに判断されます。保持されない場合は、選択した支払方法が支払い全体に記録されます。';

  @override
  String get payRecordAction => '支払済みとして記録';

  @override
  String payRecordActionLabel(String invoice) {
    return '支払済みとして記録 — 請求書 $invoice';
  }

  @override
  String get payRecordTitle => 'FeohLedger 外で行った支払いを記録';

  @override
  String get payRecordIntro =>
      '自社の銀行または会計システムからすでに仕入先に支払った場合に使用します。FeohLedger は支払いを記録し、請求書を支払済みにします。送金は行いません。';

  @override
  String get payRecordAmountOwed => '支払額';

  @override
  String get payRecordAmountHint =>
      '適用済みクレジットメモと、支払日時点で有効な承諾済みの早期支払割引を差し引いた支払額の全額が記録されます。一部支払いは記録できません。';

  @override
  String get payRecordMethod => '支払方法';

  @override
  String get payRecordReference => '参照番号';

  @override
  String get payRecordReferenceHint => '小切手番号、または銀行の確認番号です。銀行照合はこの番号で突き合わせます。';

  @override
  String get payRecordPaidOn => '支払日';

  @override
  String get payRecordSubmit => '支払済みとして記録';

  @override
  String get payRecordSubmitting => '記録中…';

  @override
  String payRecordRecorded(String invoice) {
    return '請求書 $invoice を支払済みとして記録しました';
  }

  @override
  String get payRecordFailed => '支払いを記録できませんでした';

  @override
  String get payRecordUnavailable => 'この請求書はまだ支払済みとして記録できません。';

  @override
  String get payMethodBacs => 'BACS';

  @override
  String get payMethodFasterPayments => 'Faster Payments';

  @override
  String get payMethodChaps => 'CHAPS';

  @override
  String get payMethodCardOutside => 'カード (FeohLedger 外)';

  @override
  String get payRunActionRecord => 'バッチを支払済みとして記録…';

  @override
  String get payRunRecordTitle => 'バッチを支払済みとして記録';

  @override
  String get payRunRecordIntro =>
      '銀行が支払いを受け付けたら、ここで記録してください。バッチ内の各支払いは完了となり、請求書は支払済みになります。送金は行われません。';

  @override
  String get payRunRecordReference => '銀行バッチ参照番号';

  @override
  String get payRunRecordReferenceHint => '銀行がバッチに付けた確認番号です。銀行照合はこの番号で突き合わせます。';

  @override
  String payRunRecordSubmit(String amount) {
    return '支払済みとして記録 · $amount';
  }

  @override
  String payRunRecordRecorded(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count 件の支払いを支払済みとして記録しました',
    );
    return '$_temp0';
  }

  @override
  String get payRunRecordFailed => 'バッチを記録できませんでした';

  @override
  String get payRunRecordLoadFailed => '支払バッチの読み込みに失敗しました';

  @override
  String get payRunStatusExported => 'エクスポート済み';

  @override
  String get codedRefusalPaymentsRecordOnly =>
      'この組織では FeohLedger は支払いを送金しません。銀行または会計システムから仕入先に支払い、その後 FeohLedger 外で支払済みとして記録してください。';

  @override
  String codedRefusalExternalPaymentForInvoice(String invoice, String reason) {
    return '請求書 $invoice：$reason';
  }

  @override
  String codedRefusalExternalPaymentNotPayable(String status) {
    return '支払済みとして記録できるのは、承認済みで未払いの請求書だけです（この請求書のステータスは $status です）。';
  }

  @override
  String get codedRefusalExternalPaymentSegregation =>
      '職務分掌：あなたはこの請求書を作成または編集したため、支払いの記録は別のユーザーが行う必要があります。';

  @override
  String get codedRefusalExternalPaymentCardLive =>
      'この請求書には有効なバーチャルカードが発行されています。別の方法による支払いを記録する前に、カードをキャンセルしてください。';

  @override
  String get codedRefusalExternalPaymentCreditConflict =>
      '適用済みのクレジットメモがこの請求書の仕入先または通貨と一致しなくなったため、支払額を確定できません。先に請求書を修正してください。';

  @override
  String get codedRefusalExternalPaymentNothingToPay =>
      'この請求書は適用済みのクレジットメモで全額相殺されているため、支払済みとして記録するものはありません。';

  @override
  String codedRefusalExternalPaymentPaymentLive(String status) {
    return 'この請求書の支払いはすでに処理中または決済済みです（$status）。別の方法による支払いを記録する前に無効にしてください。';
  }

  @override
  String codedRefusalExternalPaymentInRun(String run) {
    return 'この請求書は支払バッチ $run に含まれています。バッチ全体を FeohLedger 外で支払済みとして記録するか、先にバッチをキャンセルしてください。';
  }

  @override
  String codedRefusalExternalPaymentAmountMismatch(String amount) {
    return '金額は、適用済みクレジットメモと承諾済みの早期支払割引を差し引いた請求書の支払額（$amount）と一致している必要があります。一部支払いは記録できません。';
  }

  @override
  String codedRefusalExternalPaymentAmountChanged(
    String staged,
    String amount,
  ) {
    return 'クレジットメモまたは早期支払割引により、バッチ作成後にこの請求書の支払額が変わりました（バッチ上 $staged、現在の支払額 $amount）。仕入先と差額を解消してから、請求書を個別に記録してください。';
  }

  @override
  String get codedRefusalExternalPaymentErpSplit =>
      '会計システムによると、この請求書は複数の支払方法で支払われています。支払いの内訳を保持する例外から記録してください。';

  @override
  String codedRefusalExternalPaymentErpSplitInRun(String run) {
    return 'この請求書は支払バッチ $run に含まれており、会計システムによると複数の支払方法で支払われています。これはその例外からしか記録できません。先にバッチをキャンセルしてから、例外から請求書を記録してください。';
  }

  @override
  String get codedRefusalExternalPaymentPaidOnFuture => '支払日に未来の日付は指定できません。';

  @override
  String get codedRefusalPaymentRunSegregation =>
      '職務分掌: この支払いランを作成したユーザーは、承認または実行することはできません。別のユーザーが行う必要があります。';

  @override
  String get codedRefusalPaymentRunSegregationRecord =>
      '職務分掌: この支払いランを作成したユーザーは、支払済みとして記録することはできません。別のユーザーが行う必要があります。';

  @override
  String get codedRefusalPaymentRunSegregationExport =>
      '職務分掌: この支払いランを作成したユーザーは、その銀行ファイルをエクスポートすることはできません。別のユーザーが行う必要があります。';

  @override
  String get codedRefusalPaymentRunAwaitingCfo =>
      'このランは組織のCFO承認しきい値を超えているため、CFOロールを持つユーザーの承認を待っています。';

  @override
  String get codedRefusalMfaCodeInvalid => 'このコードは無効です。認証アプリを確認して、もう一度お試しください。';

  @override
  String get codedRefusalMfaEmailCodeInvalid =>
      'このコードは無効か、有効期限が切れています。新しいコードをリクエストして、もう一度お試しください。';

  @override
  String get codedRefusalPaymentRunNotRecordable =>
      '支払済みとして記録できるのは、下書きのランか、銀行ファイルをエクスポートしたランだけです。';

  @override
  String get codedRefusalPaymentRunNothingToRecord => 'このランには記録する支払いが残っていません。';

  @override
  String get codedRefusalExternalPaymentBlockingException =>
      'この請求書には、支払いをブロックする未解決の例外があります。支払済みとして記録する前に解決してください。';

  @override
  String get grRecordTitle => '入荷を登録';

  @override
  String get grRecordIntro =>
      '発注書に対して届いたものを登録します。保存するとすぐに、この発注書を参照する請求書が再照合されます。';

  @override
  String get grRecordSearchPo => '発注書を検索';

  @override
  String get grRecordSearchPlaceholder => '発注書番号';

  @override
  String get grRecordPo => '発注書';

  @override
  String get grRecordNoPos => '該当する発注書がありません';

  @override
  String get grRecordLoadPosFailed => '発注書を読み込めませんでした';

  @override
  String get grRecordLoadPoFailed => '発注書を読み込めませんでした';

  @override
  String grRecordPoCancelled(String number) {
    return '発注書 $number は取り消されているため、入荷を登録できません。';
  }

  @override
  String get grRecordOrdered => '発注数';

  @override
  String get grRecordAlreadyReceived => '入荷済み';

  @override
  String get grRecordOutstanding => '未入荷';

  @override
  String get grRecordThisDelivery => '今回の入荷';

  @override
  String grRecordQuantityFor(String line) {
    return '$line の入荷数量';
  }

  @override
  String get grRecordOverReceipt => '未入荷数を超えています。照合で過剰入荷として示されます。';

  @override
  String get grRecordLinesHint =>
      '今回の入荷に含まれない明細は空欄のままにしてください。予定していたが届かなかった場合は 0 を入力します。';

  @override
  String get grRecordNoPoLines => 'この発注書には明細がないため、届いたものを記入してください。';

  @override
  String get grRecordAddLine => '明細を追加';

  @override
  String grRecordRemoveLine(int n) {
    return '明細 $n を削除';
  }

  @override
  String grRecordLineDescription(int n) {
    return '明細 $n の内容';
  }

  @override
  String grRecordLineQuantity(int n) {
    return '明細 $n の入荷数量';
  }

  @override
  String get grRecordReceivedDate => '入荷日';

  @override
  String get grRecordNumber => '納品書番号';

  @override
  String get grRecordNumberHint => '任意。仕入先の納品書または梱包明細の番号です。';

  @override
  String grRecordNumberPlaceholder(String po) {
    return '空欄の場合: GR-$po-n';
  }

  @override
  String get grRecordSaving => '登録中…';

  @override
  String get grRecordSubmit => '入荷を登録';

  @override
  String grRecordRecorded(String number) {
    return '入荷 $number を登録しました';
  }

  @override
  String get grRecordFailed => '入荷を登録できませんでした';

  @override
  String codedRefusalGoodsReceiptPoCancelled(String poNumber) {
    return '発注書 $poNumber は取り消されているため、入荷を登録できません。';
  }

  @override
  String codedRefusalGoodsReceiptNumberTaken(String grNumber) {
    return '番号 $grNumber の入荷はすでに存在します。';
  }

  @override
  String get codedRefusalGoodsReceiptLineNotOnPo =>
      '入荷の各明細は、この発注書の明細である必要があります。';

  @override
  String get codedRefusalGoodsReceiptLineDuplicated =>
      '1 つの発注明細は、1 件の入荷に 1 回しか含められません。';

  @override
  String get codedRefusalGoodsReceiptLineRequired => '各明細で何が届いたかを記入してください。';

  @override
  String get codedRefusalGoodsReceiptNothingReceived =>
      '入荷には少なくとも 1 単位の入荷数量が必要です。';

  @override
  String get codedRefusalGoodsReceiptIdempotencyReused =>
      'このリクエストはすでに別の発注書に使われています。フォームを開き直して、もう一度お試しください。';

  @override
  String get grRecordSegregationNote =>
      '職務分掌：この入荷を登録すると、この発注書に対する請求書を承認できなくなります。また、承認後に登録した入荷では、その請求書の保留は解除されません。';

  @override
  String get grRecordReceiveLines => '少なくとも 1 つの明細に数量を入力してください';

  @override
  String get listShowingSavedCopy =>
      '保存済みのコピーを表示中 — サーバーに接続できませんでした。「再試行」をタップしてください。';

  @override
  String get listRefreshFailed =>
      '更新できませんでした — 最後に読み込んだ一覧を表示しています。「再試行」をタップしてください。';

  @override
  String exceptionsLoadErrorPrefix(String error) {
    return '例外を読み込めませんでした: $error';
  }

  @override
  String contractsLoadErrorPrefix(String error) {
    return '契約を読み込めませんでした: $error';
  }

  @override
  String get errorNetworkUnreachable => 'サーバーに接続できませんでした。接続を確認して、もう一度お試しください。';

  @override
  String errorRequestFailed(int status) {
    return 'サーバーはリクエストを完了できませんでした (HTTP $status)。';
  }

  @override
  String get errorUnexpected => '問題が発生しました。もう一度お試しください。';

  @override
  String payRunCreated(int count, String amount, String cfo) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count 件の支払い（合計 $amount）で支払いランを作成しました。実行する前に CFO の承認が必要です。',
    );
    String _temp1 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count 件の支払い（合計 $amount）で支払いランを作成しました。',
    );
    String _temp2 = intl.Intl.selectLogic(cfo, {
      'required': '$_temp0',
      'other': '$_temp1',
    });
    return '$_temp2';
  }

  @override
  String payRunCreatedPlain(String cfo) {
    String _temp0 = intl.Intl.selectLogic(cfo, {
      'required': '支払いランを作成しました。実行する前に CFO の承認が必要です。',
      'other': '支払いランを作成しました。',
    });
    return '$_temp0';
  }

  @override
  String get payRunApproved => 'CFO がランを承認しました';

  @override
  String payRunExecuted(
    String provider,
    int completed,
    int inFlight,
    int failed,
  ) {
    String _temp0 = intl.Intl.pluralLogic(
      completed,
      locale: localeName,
      other: '$completed 件',
    );
    String _temp1 = intl.Intl.pluralLogic(
      inFlight,
      locale: localeName,
      other: '$inFlight 件',
    );
    String _temp2 = intl.Intl.pluralLogic(
      failed,
      locale: localeName,
      other: '$failed 件',
    );
    return '$provider で支払いランを実行しました: 完了 $_temp0、処理中 $_temp1、失敗 $_temp2。';
  }

  @override
  String get payRunExecutedPlain => '支払いランを実行しました。';

  @override
  String payRunExecutedCards(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'バーチャルカードを $count 枚発行しました。',
    );
    return '$_temp0';
  }

  @override
  String payRunCancelled(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '下書きランを取り消しました。$count 件の請求書がキューに戻りました。',
    );
    return '$_temp0';
  }

  @override
  String get payRunCancelledPlain => '支払いランを取り消しました。';

  @override
  String vendorSyncSummary(int created, int updated, int unchanged) {
    String _temp0 = intl.Intl.pluralLogic(
      created,
      locale: localeName,
      other: '$created 件',
    );
    String _temp1 = intl.Intl.pluralLogic(
      updated,
      locale: localeName,
      other: '$updated 件',
    );
    String _temp2 = intl.Intl.pluralLogic(
      unchanged,
      locale: localeName,
      other: '$unchanged 件',
    );
    return '同期しました: 新規 $_temp0、更新 $_temp1、変更なし $_temp2。';
  }

  @override
  String get vendorSyncComplete => 'ERP の同期が完了しました。';

  @override
  String vendorSyncNotLinked(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count 件は未リンク (名前が複数の取引先に一致)。',
    );
    return '$_temp0';
  }

  @override
  String vendorSyncUnlinked(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count 件のリンクを解除 (別の ERP 会社でリンク済み)。',
    );
    return '$_temp0';
  }

  @override
  String vendorSyncRelinked(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count 件を再リンク (この ERP 会社が以前接続されていたときのリンク)。',
    );
    return '$_temp0';
  }

  @override
  String vendorSyncEmailStaged(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count 件のメールアドレス変更が 2 人目の承認者を待っています。',
    );
    return '$_temp0';
  }

  @override
  String vendorSyncEmailHeld(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other:
          '$count 件のメールアドレスは変更されていません (別の変更がすでに承認待ちか、ERP の値がメールアドレスではありません)。',
    );
    return '$_temp0';
  }

  @override
  String get authInvalidCredentials => '認証情報が正しくありません';

  @override
  String get authInvalidCode => 'コードが無効か期限切れです。もう一度お試しください。';

  @override
  String get authVerifyCodeFailed => 'コードを確認できませんでした。もう一度お試しください。';

  @override
  String get authEmailCodeFailed => 'メールのコードを送信できませんでした。もう一度お試しください。';

  @override
  String exceptionsFilteredEmpty(String status) {
    String _temp0 = intl.Intl.selectLogic(status, {
      'open': '未処理の例外はありません',
      'escalated': 'エスカレーション済みの例外はありません',
      'resolved': '解決済みの例外はありません',
      'dismissed': '却下済みの例外はありません',
      'other': '該当する例外はありません',
    });
    return '$_temp0';
  }

  @override
  String get contractsFilteredEmpty => '検索またはフィルターに一致する契約はありません。';

  @override
  String get vendorsFilteredEmpty => '検索またはフィルターに一致する取引先はありません。';

  @override
  String get commonShowAll => 'すべて表示';

  @override
  String get listLoadMore => 'さらに読み込む';

  @override
  String listShowingCount(int shown, int total) {
    return '$total 件中 $shown 件を表示';
  }

  @override
  String listShowingAll(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '全 $count 件を表示',
    );
    return '$_temp0';
  }

  @override
  String get listLoadMoreFailed => '続きを読み込めませんでした。';

  @override
  String invoicesLoadErrorPrefix(String error) {
    return '請求書を読み込めませんでした: $error';
  }

  @override
  String approvalsLoadErrorPrefix(String error) {
    return '承認待ちの請求書を読み込めませんでした: $error';
  }

  @override
  String get invoicesFilteredEmpty => 'この条件に一致する請求書はありません';

  @override
  String statusPillAnnounce(String label) {
    return 'ステータス: $label';
  }

  @override
  String get vendorStatusActive => '有効';

  @override
  String get vendorStatusUnverified => '未確認';

  @override
  String get vendorStatusInactive => '無効';

  @override
  String get vendorStatusRejected => '却下';

  @override
  String get contractStatusDraft => '下書き';

  @override
  String get contractStatusActive => '有効';

  @override
  String get contractStatusExpired => '期限切れ';

  @override
  String get contractStatusTerminated => '解約済み';

  @override
  String get contractStatusCancelled => 'キャンセル済み';

  @override
  String get contractTypePurchase => '購買';

  @override
  String get contractTypeService => 'サービス';

  @override
  String get contractTypeSubscription => 'サブスクリプション';

  @override
  String get contractTypeLease => 'リース';

  @override
  String get contractTypeSla => 'SLA';

  @override
  String get contractTypeMsa => '基本契約';

  @override
  String get contractTypeSow => '作業範囲記述書';

  @override
  String get contractTypeOther => 'その他';

  @override
  String get exceptionStatusOpen => '未対応';

  @override
  String get exceptionStatusEscalated => 'エスカレーション済み';

  @override
  String get exceptionStatusResolved => '解決済み';

  @override
  String get exceptionStatusDismissed => '却下済み';

  @override
  String get exceptionSeverityError => 'エラー';

  @override
  String get exceptionSeverityWarning => '警告';

  @override
  String get exceptionSeverityInfo => '情報';

  @override
  String get vendorSourceErp => 'ERP';

  @override
  String get vendorSourceAi => 'AI';

  @override
  String get vendorSourceManual => '手動';

  @override
  String get vendorSourceOther => 'その他のソース';

  @override
  String get notificationEventInvoiceAssigned => '請求書が割り当てられました';

  @override
  String get notificationEventInvoiceApproved => '請求書が承認されました';

  @override
  String get notificationEventInvoiceRejected => '請求書が却下されました';

  @override
  String get notificationEventInvoicePaid => '請求書が支払われました';

  @override
  String get notificationEventContractRenewalDue => '契約更新期限';

  @override
  String get notificationEventChatMessage => '新しいメッセージ';

  @override
  String get notificationEventErpBillFlagged => '会計システム登録済みの請求書へのフラグ';

  @override
  String get notificationEventOther => '通知';

  @override
  String get notificationUnread => '未読';

  @override
  String get relativeTimeJustNow => 'たった今';

  @override
  String relativeTimeMinutesAgo(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count分前',
    );
    return '$_temp0';
  }

  @override
  String relativeTimeHoursAgo(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count時間前',
    );
    return '$_temp0';
  }

  @override
  String relativeTimeDaysAgo(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count日前',
    );
    return '$_temp0';
  }

  @override
  String notificationBellUnread(int count) {
    return '通知、未読 $count 件';
  }

  @override
  String get cashFlowButtonLabel => 'キャッシュフロー予測';

  @override
  String get listRowSelected => '選択済み';

  @override
  String get listRowNotSelected => '未選択';

  @override
  String listRowInvoiceNumber(String number) {
    return '請求書 $number';
  }

  @override
  String listRowDue(String date) {
    return '支払期日 $date';
  }

  @override
  String listRowPastDue(String date) {
    return '期日超過 $date';
  }

  @override
  String listRowSeverity(String severity) {
    return '重大度 $severity';
  }

  @override
  String get listRowOverdue => '期限超過';

  @override
  String listRowContractNumber(String number) {
    return '契約 $number';
  }

  @override
  String listRowEnds(String date) {
    return '終了日 $date';
  }

  @override
  String listRowVendorCode(String code) {
    return 'コード $code';
  }

  @override
  String listRowVendorSource(String source) {
    return 'ソース $source';
  }

  @override
  String listRowInvoiceCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '請求書 $count 件',
    );
    return '$_temp0';
  }

  @override
  String listRowInvoiceCountShort(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count 件',
    );
    return '$_temp0';
  }

  @override
  String get legalAcceptTitle => '利用規約とプライバシー';

  @override
  String get legalAcceptHeading => '更新された規約をご確認ください';

  @override
  String get legalAcceptIntro =>
      'FeohLedger を引き続きご利用いただくには、現行の利用規約とプライバシーポリシーに同意してください。各文書はブラウザで開きます。';

  @override
  String get legalTermsLink => '利用規約';

  @override
  String get legalPrivacyLink => 'プライバシーポリシー';

  @override
  String get legalLinkHint => 'ブラウザで開きます';

  @override
  String get legalLinkFailed => 'ページを開けませんでした。ブラウザで直接開いてください。';

  @override
  String get legalAcceptCheckbox => '利用規約とプライバシーポリシーを読み、同意します。';

  @override
  String get legalAcceptButton => '同意する';

  @override
  String get legalAcceptSignOut => 'サインアウト';

  @override
  String get legalAcceptTickRequired =>
      '利用規約とプライバシーポリシーに同意するには、チェックボックスをオンにしてください。';

  @override
  String get legalAcceptAppOutdated =>
      'このバージョンのアプリは現在有効なものより古い利用規約またはプライバシーポリシーを表示しているため、同意を記録できません。アプリストアからアプリを更新するか、Web アプリで同意してから、もう一度サインインしてください。';

  @override
  String invoiceDetailAssignedElsewhere(String name) {
    return '担当者: $name(承認者としてこのまま処理できます)';
  }

  @override
  String get invoiceDetailAssignedElsewhereUnnamed =>
      '別の担当者に割り当て済み(承認者としてこのまま処理できます)';

  @override
  String payQueueRescheduledFrom(String date) {
    return '$date から変更';
  }

  @override
  String get invoiceDetailVoidErp => '会計システムで請求書を無効化';

  @override
  String get invoiceDetailVoidErpTitle => '会計システムでこの請求書を無効化しますか？';

  @override
  String get invoiceDetailVoidErpBody =>
      'FeohLedgerは会計システムで請求書を無効化し、請求書を「承認済み」に戻します。これにより、承認を取り消して修正する、再送信する、またはここで支払うことができます。会計システムで支払済みまたは一部支払済みと表示される請求書は無効化されません。無効化は監査証跡に記録されます。';

  @override
  String get invoiceDetailVoidErpReason => '無効化する理由';

  @override
  String get invoiceDetailVoidErpConfirm => '請求書を無効化';

  @override
  String get invoiceDetailErpBillVoided =>
      '会計システムで請求書を無効化しました。請求書は「承認済み」に戻りました。';

  @override
  String get invoiceDetailErpBillVoidFailed =>
      '会計システムで請求書を無効化できませんでした。もう一度お試しください';

  @override
  String get codedRefusalErpVoidNoBill =>
      'FeohLedgerには、この請求書について無効化できる会計システムの請求書がありません。';

  @override
  String get codedRefusalErpVoidClaimed =>
      'FeohLedgerはすでにこの請求書を支払い中です。先にその支払いまたはカードを無効化してください。';

  @override
  String get codedRefusalErpVoidBillPaid =>
      '会計システムではこの請求書が支払済みまたは一部支払済みのため、無効化しても取り消せません。先に会計システムで支払いを取り消してください。';

  @override
  String get codedRefusalErpVoidUnsupported =>
      '接続中の会計システムはFeohLedgerから請求書を無効化できません。会計システムで無効化してください。';

  @override
  String get codedRefusalErpVoidRejected =>
      '会計システムは請求書を無効化しませんでした。会計システムで確認してください。';

  @override
  String get codedRefusalErpVoidFailed =>
      '会計システムに接続できないか、請求書の状態が返されませんでした。変更はありません。もう一度お試しください。';

  @override
  String get codedRefusalErpVoidUnconfirmed =>
      '会計システムから無効化の確認がありませんでした。再試行する前に会計システムで請求書を確認してください。';

  @override
  String get codedRefusalErpVoidBillSettled =>
      '会計システムではこの請求書の未払残高はありませんが、支払いの記録もありません（貸方票または償却）。会計システムで確認してください。';

  @override
  String get codedRefusalErpVoidDraftOnly =>
      '接続中の会計システムは、請求書が下書きまたは承認待ちの間のみFeohLedgerから無効化できます。この請求書は会計システムで取り消してください。';

  @override
  String get codedRefusalErpVoidBillChanged =>
      'この請求書を開いた後に、会計システムの請求書が変わりました。請求書を開き直して、会計システムの請求書をもう一度確認してください。';

  @override
  String codedRefusalApprovalChainConflict(String level) {
    return '職務分掌：あなたはこの請求書の作成に関与しており、承認レベル「$level」の承認者でもあるため、そのレベルでのあなたの承認は拒否され、そのレベルを完了するのに必要な承認者が足りません。請求書を却下してそのレベルの承認者ではない人に再入力してもらい、今後の請求書のためにワークフロー定義のレベルを変更してください。';
  }

  @override
  String get paymentStatusPendingCompliance => 'コンプライアンス保留';

  @override
  String get paymentFailureVoided => '無効化済み';

  @override
  String get paymentFailureComplianceDismissed => 'コンプライアンス保留を却下';

  @override
  String get paymentFailureComplianceHold => 'コンプライアンス審査のため保留中';

  @override
  String get paymentFailureComplianceRefusal => 'コンプライアンス審査で拒否';

  @override
  String get paymentFailureAmountChanged => '送金前に支払額が変わりました';

  @override
  String get paymentFailureInvoiceChanged => '送金前に請求書が変更されました';

  @override
  String get paymentFailureInvoiceBlocked => '未解決の例外がこの請求書をブロックしています';

  @override
  String get paymentFailureVendorNotActive => '仕入先が有効ではありません';

  @override
  String get paymentFailureErpBill => '会計システム上の請求書が未払い状態ではありません';

  @override
  String get paymentFailurePayInErp => 'この請求書は FeohLedger ではなく会計システムで支払います';

  @override
  String get paymentFailureInternational => '海外送金を準備できませんでした';

  @override
  String get paymentFailureNotConfigured => '決済プロバイダーが設定されていません';

  @override
  String get paymentFailurePayeeDetailsMissing => 'この支払方法に必要な仕入先の支払情報がありません';

  @override
  String get paymentFailureCard => 'バーチャルカードを発行できませんでした';

  @override
  String get paymentFailureDuplicateSuppressed => '重複の可能性があるため停止';

  @override
  String get paymentFailureProcessorNoAnswer => '決済代行会社から確認がありませんでした';

  @override
  String get paymentFailureProcessorError => '決済代行会社がエラーを返しました';

  @override
  String get paymentFailureInternalError => '内部エラーにより停止しました';

  @override
  String get paymentFailureOther => '失敗（詳細なし）';

  @override
  String get payRunStatusHeld => '審査のため保留中';

  @override
  String payRunHeldSuffix(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count 件がコンプライアンス審査のため保留中',
    );
    return ' • $_temp0';
  }

  @override
  String get notificationEventPaymentRunAwaitingCfo => 'CFO の承認待ちの支払いバッチ';

  @override
  String get notificationEventPaymentRunCfoApproved => 'CFO が支払いバッチを承認しました';

  @override
  String get notificationEventErasureExtensionUndelivered =>
      '期限延長のメールがご本人に届きませんでした';

  @override
  String get notificationEventCashShortfallProjected => '資金不足の予測';

  @override
  String get notificationEventAiInvoiceUsage => 'AI読み取り請求書の利用状況';

  @override
  String get notificationEventErpConnectionExpiring => '会計システムへの再接続が必要';

  @override
  String get notificationEventErpCallQuota => '会計システム API の利用枠を使い切りました';

  @override
  String get notificationEventPartnerLinked => 'パートナーがこのワークスペースを管理するようになりました';

  @override
  String get notificationEventErasureDeferred => 'ある人物の消去が未完了のレコードを待っています';

  @override
  String get notificationEventApprovalsHandedOver => 'ワークフローの承認がオーナーに引き継がれました';

  @override
  String get adminUsersRolesRequired => 'ロールを1つ以上選択してください。';

  @override
  String get stepUpTitle => '本人確認';

  @override
  String get stepUpCodeLabel => '認証コード';

  @override
  String get stepUpConfirm => '確認';

  @override
  String get stepUpCancelled => '保存されていません: 2 要素目の確認がキャンセルされました。';

  @override
  String get stepUpHintAdminRoleGrant =>
      '管理者、AP マネージャー、CFO のロールは権限を与えます。認証アプリの現在のコードを入力してください。第2要素がパスキーのみの場合は、Web アプリでこの変更を行ってください。';

  @override
  String get codedRefusalSensitiveStepUpRequired =>
      '続行するには、認証アプリの現在のコードまたは登録済みのパスキーで確認してください。';

  @override
  String get codedRefusalSensitiveStepUpFailed =>
      'そのコードまたはパスキーを確認できませんでした。続行するには、認証アプリの現在のコードまたは登録済みのパスキーで確認してください。';

  @override
  String get codedRefusalSensitiveStepUpNoFactor =>
      'この操作には第2要素が必要です。先にプロフィールで認証アプリまたはパスキーを設定してください。パスワードだけでは承認できません。';

  @override
  String get codedRefusalSensitiveStepUpUnavailable =>
      'この操作には二要素認証が必要ですが、この環境では有効になっていません。';

  @override
  String get codedRefusalErasureReportBeingSent =>
      'この方宛ての定期レポートを現在送信中のため、何も消去されていません。数分後にもう一度お試しください。';

  @override
  String codedRefusalOpenRecordsInvoices(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '本人が入力・変更・承認した未払いの請求書 $count 件',
    );
    return '$_temp0';
  }

  @override
  String codedRefusalOpenRecordsReceiving(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '本人が記録した、未請求または未払いの発注の入荷 $count 件',
    );
    return '$_temp0';
  }

  @override
  String codedRefusalOpenRecordsQualityInspections(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '本人が記録した、未請求または未払いの品物の品質検査 $count 件',
    );
    return '$_temp0';
  }

  @override
  String codedRefusalOpenRecordsExceptions(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '本人の操作で発生した未解決の支払保留 $count 件',
    );
    return '$_temp0';
  }

  @override
  String codedRefusalOpenRecordsApprovals(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '本人の対応を待っている請求書 $count 件',
    );
    return '$_temp0';
  }

  @override
  String codedRefusalOpenRecordsApprovalSteps(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '本人の承認ステップがある請求書 $count 件',
    );
    return '$_temp0';
  }

  @override
  String codedRefusalOpenRecordsWorkflowApprover(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '本人をステップまたは実験で指名している承認ワークフロー $count 件',
    );
    return '$_temp0';
  }

  @override
  String codedRefusalOpenRecordsPaymentRuns(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '本人が作成した未完了の支払バッチ $count 件',
    );
    return '$_temp0';
  }

  @override
  String codedRefusalOpenRecordsExpenses(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '本人の経費精算書、または本人が明細を入力した経費精算書のうち決定待ちのもの $count 件',
    );
    return '$_temp0';
  }

  @override
  String codedRefusalOpenRecordsExpensePreapprovals(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '本人の事前承認申請のうち決定待ちのもの $count 件',
    );
    return '$_temp0';
  }

  @override
  String codedRefusalOpenRecordsRequisitions(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '本人が申請または編集した未承認の購買依頼 $count 件',
    );
    return '$_temp0';
  }

  @override
  String codedRefusalOpenRecordsVendorChanges(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '本人が申請し、2 人目の確認を待っている仕入先の銀行・税務情報の変更 $count 件',
    );
    return '$_temp0';
  }

  @override
  String codedRefusalOpenRecordsVendorReviews(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '2 人目の確認を待っている制裁審査 $count 件',
    );
    return '$_temp0';
  }

  @override
  String codedRefusalOpenRecordsPortalLogins(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '本人が設定した有効な仕入先ポータルのログイン $count 件',
    );
    return '$_temp0';
  }

  @override
  String codedRefusalOpenRecordsRecurringTemplates(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '本人が作成または編集した、終了していない定期請求書テンプレート $count 件',
    );
    return '$_temp0';
  }

  @override
  String codedRefusalOpenRecordsIntakeRequests(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '本人が申請または編集した、まだ購買依頼に変換できる受付リクエスト $count 件',
    );
    return '$_temp0';
  }

  @override
  String codedRefusalErasureOpenRecords(String parts) {
    return 'この方はまだ消去できません。未完了の記録に名前が残っています：$parts。今すぐ無効化するとアクセスは止まります。記録が完了してから消去してください。';
  }

  @override
  String get codedRefusalErasureOpenRecordsNoList =>
      'この方はまだ消去できません。未完了の記録に名前が残っています。今すぐ無効化するとアクセスは止まります。記録が完了してから消去してください。';

  @override
  String codedRefusalUserDeleteOpenRecords(String parts) {
    return 'この方はまだ削除できません。未完了の記録に名前が残っています：$parts。代わりに無効化してください。アクセスは止まり、履歴は残ります。記録が完了してから削除してください。';
  }

  @override
  String get codedRefusalUserDeleteOpenRecordsNoList =>
      'この方はまだ削除できません。未完了の記録に名前が残っています。代わりに無効化してください。アクセスは止まり、履歴は残ります。記録が完了してから削除してください。';

  @override
  String get codedRefusalMembershipLeaveOpenRecords =>
      'まだこのワークスペースを退出できません。未完了の記録（未払いの請求書、承認、支払バッチ、2 人目の確認待ちの審査）にあなたの名前が残っており、ご自身の記録の保留をご自身で解除することはできません。管理者に依頼してください。管理者は今すぐあなたを無効化してアクセスを止めるか、記録される理由を添えてワークスペースから削除できます。そうでなければ、記録が完了してから退出してください。';

  @override
  String get updateAvailableTitle => '新しいバージョンがあります';

  @override
  String updateAvailableMessage(String version) {
    return 'FeohLedger のバージョン $version をダウンロードできます。';
  }

  @override
  String get updateAvailableLater => '後で';

  @override
  String get updateAvailableDownload => 'ダウンロード';

  @override
  String updateAvailableDownloadLabel(String version) {
    return 'バージョン $version をダウンロード';
  }

  @override
  String get navHome => 'ホーム';

  @override
  String get navMore => 'その他';

  @override
  String get approvalsSegmentToApprove => '承認待ち';

  @override
  String get approvalsSegmentExceptions => '例外';

  @override
  String get payTabHistory => '履歴';

  @override
  String get moreSectionLookUp => '参照';

  @override
  String get moreSectionReceiving => '入荷';

  @override
  String get moreSectionSetUp => 'このワークスペースの設定';

  @override
  String get moreSectionYou => '個人';

  @override
  String get moreInspections => '品質検査';

  @override
  String get moreRecordGoodsReceipt => '入荷を登録';

  @override
  String get moreUsers => 'ユーザー';

  @override
  String get moreWorkspaceSettings => 'ワークスペース設定';

  @override
  String get moreApprovalWorkflows => '承認ワークフロー';

  @override
  String get moreAdaptiveRules => '適応ルール';

  @override
  String approvalsBadgeToApprove(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '承認待ちの請求書 $count 件',
      zero: '承認待ちの請求書はありません',
    );
    return '$_temp0';
  }

  @override
  String approvalsBadgeExceptions(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '未解決の例外 $count 件',
      zero: '未解決の例外はありません',
    );
    return '$_temp0';
  }

  @override
  String approvalsBadgePair(String first, String second) {
    return '$first、$second';
  }

  @override
  String get homeSectionNeedsYou => '対応が必要';

  @override
  String homeOverdueInvoices(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '期限超過の請求書 $count 件',
    );
    return '$_temp0';
  }

  @override
  String get homeToApproveDetail => 'あなたの判断を待っています';

  @override
  String get homeExceptionsDetail => '解決を待っています';

  @override
  String get homeOverdueDetail => '支払期日を過ぎ、未払いです';

  @override
  String homeToApproveTotal(String amount) {
    return '合計 $amount';
  }

  @override
  String homeToApproveTotalTwo(String first, String second) {
    return '合計 $first + $second';
  }

  @override
  String homeToApproveTotalMore(int count, String first, String second) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '合計 $first + $second + 他 $count 通貨',
    );
    return '$_temp0';
  }

  @override
  String homeExceptionsAllBlocking(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'いずれも支払いを止めています',
      one: '支払いを止めています',
    );
    return '$_temp0';
  }

  @override
  String homeExceptionsSomeBlocking(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'うち $count 件が支払いを止めています',
    );
    return '$_temp0';
  }

  @override
  String homeOverdueOldestDays(int days) {
    String _temp0 = intl.Intl.pluralLogic(
      days,
      locale: localeName,
      other: '最も古いもので $days 日の遅れ',
    );
    return '$_temp0';
  }

  @override
  String homeOverdueOnlyDays(int days) {
    String _temp0 = intl.Intl.pluralLogic(
      days,
      locale: localeName,
      other: '$days 日の遅れ',
    );
    return '$_temp0';
  }

  @override
  String get homeNothingNeedsYou => '今、対応が必要なものはありません。';

  @override
  String get homeNeedsYouUnchecked => '一部を確認できませんでした。下に引いて更新してください。';

  @override
  String get homeSectionComingDue => 'まもなく期日';

  @override
  String get homeDueSoon => '7日以内に期日';

  @override
  String get homeSectionAging => '未払い額（経過日数別）';

  @override
  String get homeAgingNotDue => '期日前';

  @override
  String get homeAgingDays1to30 => '1～30日超過';

  @override
  String get homeAgingDays31to60 => '31～60日超過';

  @override
  String get homeAgingDays61to90 => '61～90日超過';

  @override
  String get homeAgingOver90 => '90日超過';

  @override
  String homeAgingBarLabel(String bands) {
    return '未払い額（経過日数別）: $bands';
  }

  @override
  String get homeAgingNothingOwed => '現在、未払いはありません。';

  @override
  String get homeAllInvoices => 'すべての請求書';

  @override
  String get homeTotalBilled => '請求額合計';

  @override
  String get homeTotalBilledDetail => '却下された請求書、読み取れなかった請求書、重複の疑いがある請求書を除く';

  @override
  String get homeAllInvoicesDetail => 'すべてのステータス(却下を含む)';

  @override
  String homeAwaitingOthers(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '別の承認者を待っている請求書 $count 件',
    );
    return '$_temp0';
  }

  @override
  String get homeAwaitingOthersDetail => 'レビュー中ですが、あなたの判断対象ではありません';

  @override
  String homeAwaitingReview(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'レビュー待ちの請求書 $count 件',
    );
    return '$_temp0';
  }

  @override
  String get homeAwaitingReviewDetail => '承認者の対応待ち';

  @override
  String homeFailedInvoices(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '修正が必要な請求書 $count 件',
    );
    return '$_temp0';
  }

  @override
  String get homeFailedDetail => '読み取りまたは送信に失敗しました';

  @override
  String actionRowLabel(String title, String detail) {
    return '$title、$detail';
  }

  @override
  String totalRowLabel(String label, String count, String amount) {
    return '$label、$count、$amount';
  }

  @override
  String workspaceSwitchLabel(String name) {
    return '$name、ワークスペースを切り替え';
  }

  @override
  String get workspaceSheetTitle => 'ワークスペース';

  @override
  String get workspaceCurrentLabel => '現在のワークスペース';

  @override
  String get workspaceOwnerBadge => 'オーナー';

  @override
  String get workspaceLoadFailed => 'ワークスペースを読み込めませんでした。';

  @override
  String get workspaceEmpty => '表示できるワークスペースはありません。';

  @override
  String get workspaceNoSignIn => 'ここからは開けません。このワークスペースにはサインイン用のアドレスがありません。';

  @override
  String workspaceSwitchRowLabel(String name) {
    return '$name に切り替え';
  }

  @override
  String workspaceSwitchConfirmTitle(String name) {
    return '$name に切り替えますか？';
  }

  @override
  String workspaceSwitchConfirmBody(String current) {
    return 'この端末で $current からサインアウトし、もう一方のワークスペースにサインインします。';
  }

  @override
  String get workspaceSwitchConfirmAction => 'サインアウトして切り替え';

  @override
  String get workspaceLookupNote =>
      'ワークスペースが見つからない、または名前がわからない場合は、すべての一覧をメールでお送りします。';

  @override
  String get workspaceLookupLink => 'ワークスペースの一覧をメールで受け取る';

  @override
  String get workspaceLookupHint => 'ウェブサイトが開きます';

  @override
  String get workspaceLookupFailed => 'ウェブサイトを開けませんでした。';

  @override
  String loginWrongWorkspace(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'このサインインは次のワークスペースのものです：',
    );
    return '$_temp0';
  }

  @override
  String get loginWrongWorkspaceHow =>
      'サインイン用アドレスの最初の部分を上の「ワークスペース」欄に入力して、もう一度サインインしてください。';

  @override
  String loginUseWorkspace(String name) {
    return '$name を使う';
  }

  @override
  String get sessionMembershipEnded => 'このワークスペースのメンバーではなくなりました。';

  @override
  String get sessionAccountProofRequired =>
      'この操作には、ご自身のパスワードでのサインインが必要です。会社のシングルサインオンによるセッションでは行えません。';

  @override
  String loginWorkspaceFilled(String slug) {
    return 'ワークスペースを $slug に設定しました';
  }

  @override
  String get paymentsFilterNeedsUsdFigure => '米ドル額なし';

  @override
  String get paymentsNeedsUsdFigureEmpty => '米ドル金額が必要な支払いはありません';

  @override
  String get paymentsUsdFigureRecord => '米ドル金額を記録';

  @override
  String get paymentsUsdFigureCorrect => '米ドル額を訂正';

  @override
  String get paymentsUsdFigureUnavailable => 'この金額は現在変更できません。';

  @override
  String get usdFigureTitle => '1099 用の米ドル額';

  @override
  String get usdFigureIntro =>
      'この支払いは米ドル建てではありません。米ドルでの金額と使用したレートを入力してください。自動では換算されません。';

  @override
  String usdFigurePaid(String amount) {
    return '支払額: $amount';
  }

  @override
  String get usdFigureAmount => '米ドルでの金額';

  @override
  String get usdFigureSource => 'レートの出典';

  @override
  String get usdFigureSourceHint => 'レートの出所(取引銀行、公表された年間平均など)。';

  @override
  String get usdFigureAsOf => 'レートの日付';

  @override
  String get usdFigureAsOfNotChosen => '日付を選択';

  @override
  String get usdFigureAmountInvalid => '0 より大きい金額をドルとセントで入力してください。';

  @override
  String get usdFigureSourceRequired => 'レートの出所を入力してください。';

  @override
  String get usdFigureDateInvalid => 'レートの日付を入力してください(今日以前)。';

  @override
  String get usdFigureSubmit => '金額を記録';

  @override
  String get usdFigureSaveCorrection => '訂正を保存';

  @override
  String usdFigureConfirm(String amount) {
    return 'それでも $amount を保存';
  }

  @override
  String get usdFigureFailed => '米ドル額を記録できませんでした';

  @override
  String get usdFigureDone => '米ドル額を記録しました';

  @override
  String get codedRefusalUsdFigureNotCompleted => '米ドル額を記録できるのは、支払いが完了してからです。';

  @override
  String get codedRefusalUsdFigureEstablished => 'この支払いには既に米ドル額があります。記録は不要です。';

  @override
  String get codedRefusalUsdFigureEstablishedSourceAmount =>
      'この支払いには既に米ドル額があります(送金時に引き落とされた金額)。記録は不要です。';

  @override
  String get codedRefusalUsdFigureEstablishedInvoiceCurrency =>
      'この支払いは米ドルで行われたため、その金額がそのまま米ドル額です。記録は不要です。';

  @override
  String get codedRefusalUsdFigureAsOfFuture =>
      'レートの日付に未来の日付は指定できません。レートの基準日を入力してください。';

  @override
  String codedRefusalUsdFigureAsOfOutOfRange(String earliest, String latest) {
    return 'この支払いのレートの日付は $earliest から $latest の間で入力してください。';
  }

  @override
  String codedRefusalUsdFigureYearFiled(String year) {
    return '$year 年の 1099 は申告済みのため、この支払いの米ドル額は変更できません。訂正には訂正版 1099 が必要ですが、ここでは申告できません。';
  }

  @override
  String codedRefusalUsdFigureFilingInProgress(String year) {
    return '$year 年の 1099 を現在申告中です。申告が完了してからもう一度お試しください。';
  }

  @override
  String codedRefusalUsdFigureImplausible(
    String rate,
    String date,
    String expected,
  ) {
    return '$date のレート $rate では、この支払いは約 $expected となり、入力した金額と大きく異なります。金額を確認するか、正しければそのまま保存してください。';
  }

  @override
  String get codedRefusalUsdFigureImplausibleNoFigures =>
      'この金額は、その日の為替レートによる金額と大きく異なります。金額を確認するか、正しい場合はそのまま保存してください。';

  @override
  String get accountEmailHeading => 'メールアドレス';

  @override
  String get accountEmailHint =>
      'すべてのワークスペースでこのアドレスを使ってサインインします。変更するには、先に新しいアドレスで確認してください。';

  @override
  String get accountEmailChange => 'アドレスを変更';

  @override
  String get accountEmailAgain => '別のアドレスを使う';

  @override
  String get accountEmailCancel => '変更を取り消す';

  @override
  String get accountEmailCancelled => '変更を取り消しました';

  @override
  String get accountEmailCancelFailed => '変更を取り消せませんでした。もう一度お試しください。';

  @override
  String accountEmailPending(String email, String expires) {
    return '$email にメールを送信しました。$expires までにそのメールから確認すると、アドレスが変更されます。';
  }

  @override
  String get accountEmailLoadFailed => 'アドレスの設定を読み込めませんでした。';

  @override
  String get accountEmailNeedsProof =>
      'アドレスを変更するには、ご自身のパスワード（第 2 要素がある場合はそれも）でサインインしてください。';

  @override
  String get accountEmailManaged =>
      'ここではアドレスを変更できません。所属している、または所属していたワークスペースが、シングルサインオンまたはディレクトリでこのアドレスを使ってあなたを識別しています。そのワークスペースの管理者にお問い合わせください。';

  @override
  String get accountEmailOwnershipOpen =>
      'あなたに関係する所有権の申し立て、紛争、または招待が未解決の間は、アドレスを変更できません。';

  @override
  String get accountEmailDialogTitle => 'メールアドレスを変更';

  @override
  String get accountEmailDialogBody =>
      '新しいアドレスにリンクを送信し、現在のアドレスにもお知らせします。リンクを開いて確認するまで、何も変わりません。';

  @override
  String get accountEmailNewLabel => '新しいメールアドレス';

  @override
  String get accountEmailSend => 'リンクを送信';

  @override
  String get accountEmailSending => '送信中…';

  @override
  String get accountEmailAddressInvalid => '有効なメールアドレスを入力してください。';

  @override
  String get accountEmailSameAddress => 'すでにこのアカウントのアドレスです。';

  @override
  String get accountEmailUnavailable => '現在アドレスを変更できず、何も変更されていません。もう一度お試しください。';

  @override
  String get accountStepUpPassword => '本人確認のため、パスワードを入力してください。';

  @override
  String get accountStepUpBoth =>
      '本人確認のため、パスワードと認証アプリの現在のコードを入力してください。第2要素がパスキーのみの場合は、Web アプリで行ってください。';

  @override
  String get accountStepUpCode =>
      '本人確認のため、認証アプリの現在のコードを入力してください。第2要素がパスキーのみの場合は、Web アプリで行ってください。';

  @override
  String get accountStepUpFailed =>
      'そのパスワードまたはコードは受け付けられませんでした。確認してもう一度お試しください。';

  @override
  String get accountStepUpRateLimited => '試行回数が多すぎます。しばらく待ってから、もう一度お試しください。';

  @override
  String accountStepUpRateLimitedMinutes(int minutes) {
    String _temp0 = intl.Intl.pluralLogic(
      minutes,
      locale: localeName,
      other: '$minutes分',
    );
    return '試行回数が多すぎます。$_temp0待ってから、もう一度お試しください。';
  }

  @override
  String get notificationOnWeb => 'ウェブアプリで開いてください';

  @override
  String get notificationNoAccess => 'あなたのロールでは開けません';

  @override
  String get notificationMarkRead => '既読にする';

  @override
  String notificationMarkReadNamed(String title) {
    return '既読にする: $title';
  }

  @override
  String get notificationMarkReadFailed => '既読にできませんでした';

  @override
  String get notificationMarkedRead => '既読にしました';
}
