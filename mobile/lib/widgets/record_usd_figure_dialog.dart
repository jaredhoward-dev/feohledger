import 'package:material_ui/material_ui.dart';

import 'package:feohledger_mobile/l10n/coded_refusal_messages.dart';
import 'package:feohledger_mobile/l10n/gen/app_localizations.dart';
import 'package:feohledger_mobile/models/payment.dart';
import 'package:feohledger_mobile/stores/payment_store.dart';
import 'package:feohledger_mobile/utils/a11y.dart';
import 'package:feohledger_mobile/utils/dates.dart';
import 'package:feohledger_mobile/utils/money.dart';
import 'package:feohledger_mobile/utils/money_input.dart';
import 'package:feohledger_mobile/utils/numbers.dart';
import 'package:feohledger_mobile/utils/usd_figure_input.dart';

// "Record USD figure" on a payment-history row: record, or correct, the
// US-dollar figure of a completed payment made in another currency, so the
// 1099 counts it (`PUT /api/payments/{id}/usd-reported-amount`,
// `payment.record_external`; backend decisions §901, the phone's form §942).
// The mobile half of the web's `UsdFigureModal`.
//
// Moves no money and converts nothing. The person states the figure, where
// its rate came from and the rate's date. The payment's own amount is shown
// for reference and never compared with the figure: the device does no
// arithmetic on money, and the amount is sent as the text typed.
//
// The row opens this only on an allowing server verdict. A refusal that
// still comes back is stated beside the form in the reader's language
// (`localizeCodedRefusal`, else this form's own failure sentence; never the
// server's English) and spoken once through `A11y.announce`.
//
// `payment_usd_figure_implausible` (backend decisions §908) is a question,
// not a wall: the sentence is shown and the button becomes "Save $X anyway",
// which re-sends the refused figure acknowledged. The question stands only
// while the fields still state the figure the server judged; the fields are
// locked while a call runs, so no figure is ever acknowledged unseen.

const _implausible = 'payment_usd_figure_implausible';

/// Opens the form for [payment]. Resolves `true` when the figure was
/// recorded (the store has already re-read the list).
Future<bool?> showRecordUsdFigureDialog(
  BuildContext context,
  Payment payment,
) =>
    showDialog<bool>(
      context: context,
      builder: (_) => _RecordUsdFigureDialog(payment: payment),
    );

/// Today on the reader's own calendar: the latest rate date offered.
DateTime _localToday() {
  final now = DateTime.now();
  return DateTime(now.year, now.month, now.day);
}

class _RecordUsdFigureDialog extends StatefulWidget {
  final Payment payment;
  const _RecordUsdFigureDialog({required this.payment});

  @override
  State<_RecordUsdFigureDialog> createState() => _RecordUsdFigureDialogState();
}

class _RecordUsdFigureDialogState extends State<_RecordUsdFigureDialog> {
  late final TextEditingController _amount;
  late final TextEditingController _source;

  /// `YYYY-MM-DD`, or `''` until a date is chosen: a calendar day with no
  /// time, kept as the text the server takes.
  late String _asOf;
  Set<UsdFigureField> _errors = const {};
  bool _submitting = false;
  String? _error;

  /// The figure the server asked about, exactly as sent.
  UsdFigureBody? _refused;

  bool get _correcting => widget.payment.hasUsdFigure;

  @override
  void initState() {
    super.initState();
    final p = widget.payment;
    // A correction opens on what is recorded.
    _amount = TextEditingController(text: p.usdReportedAmountDisplay ?? '');
    _source = TextEditingController(text: p.usdReportedRateSource ?? '');
    _asOf = p.usdReportedAsOf ?? '';
    _amount.addListener(_edited);
    _source.addListener(_edited);
  }

  @override
  void dispose() {
    _amount.dispose();
    _source.dispose();
    super.dispose();
  }

  /// Any edit re-reads the confirmation (it may no longer stand).
  void _edited() => setState(() {});

  UsdFigureResult _read() => usdFigureBody(
        amount: _amount.text,
        source: _source.text,
        asOf: _asOf,
        today: formatIsoDate(_localToday()),
      );

  Future<void> _pickDate() async {
    final today = _localToday();
    final current = DateTime.tryParse(_asOf);
    final picked = await showDatePicker(
      context: context,
      initialDate: current == null || current.isAfter(today) ? today : current,
      firstDate: DateTime(2000),
      lastDate: today,
    );
    if (picked == null || !mounted) return;
    setState(() {
      _asOf = formatIsoDate(picked);
      _errors = {..._errors}..remove(UsdFigureField.asOf);
    });
  }

  Future<void> _submit() async {
    final l = AppLocalizations.of(context);
    final result = _read();
    final body = result.body;
    if (body == null) {
      setState(() => _errors = result.errors);
      A11y.announce(context, _fieldErrors(l, result.errors).join(' '));
      return;
    }
    final sending = usdFigureConfirmBody(result, _refused) ?? body;
    setState(() {
      _errors = const {};
      _error = null;
      _refused = null;
      _submitting = true;
    });
    final outcome = await PaymentStore.instance.recordUsdFigure(
      widget.payment.id,
      sending,
    );
    if (!mounted) return;
    if (outcome.ok) {
      Navigator.of(context).pop(true);
      return;
    }
    final detail = outcome.detail;
    final asked = detail is Map && detail['code'] == _implausible;
    final text = localizeCodedRefusal(l, detail) ?? l.usdFigureFailed;
    setState(() {
      _submitting = false;
      _error = text;
      _refused = asked ? body : null;
    });
    A11y.announce(context, text);
  }

  List<String> _fieldErrors(AppLocalizations l, Set<UsdFigureField> errors) => [
        if (errors.contains(UsdFigureField.amount)) l.usdFigureAmountInvalid,
        if (errors.contains(UsdFigureField.source)) l.usdFigureSourceRequired,
        if (errors.contains(UsdFigureField.asOf)) l.usdFigureDateInvalid,
      ];

  @override
  Widget build(BuildContext context) {
    final l = AppLocalizations.of(context);
    final p = widget.payment;
    final scheme = Theme.of(context).colorScheme;
    final confirm = usdFigureConfirmBody(_read(), _refused);
    final day = DateTime.tryParse(_asOf);
    final shownDay = day == null ? l.usdFigureAsOfNotChosen : formatDate(day);
    final dateError =
        _errors.contains(UsdFigureField.asOf) ? l.usdFigureDateInvalid : null;
    final submitLabel = _submitting
        ? l.payRecordSubmitting
        : confirm != null
            ? l.usdFigureConfirm(
                formatMoneyString(confirm.usdAmount, currency: 'USD'),
              )
            : _correcting
                ? l.usdFigureSaveCorrection
                : l.usdFigureSubmit;
    return AlertDialog(
      title: Text(l.usdFigureTitle),
      content: SingleChildScrollView(
        child: Column(
          mainAxisSize: MainAxisSize.min,
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Text(l.usdFigureIntro),
            const SizedBox(height: 12),
            // What was paid, in the payment's own currency: for reference.
            Text(
              l.usdFigurePaid(
                formatMoneyString(p.amountDisplay, currency: p.currency),
              ),
              style: const TextStyle(fontWeight: FontWeight.w600),
            ),
            const SizedBox(height: 12),
            TextField(
              key: const ValueKey('usd-figure-amount'),
              controller: _amount,
              enabled: !_submitting,
              keyboardType:
                  const TextInputType.numberWithOptions(decimal: true),
              inputFormatters: [
                MoneyInputFormatter(
                  currency: 'USD',
                  decimalComma: localeWritesDecimalComma(),
                ),
              ],
              decoration: InputDecoration(
                labelText: l.usdFigureAmount,
                errorText: _errors.contains(UsdFigureField.amount)
                    ? l.usdFigureAmountInvalid
                    : null,
                errorMaxLines: 3,
              ),
            ),
            const SizedBox(height: 12),
            TextField(
              key: const ValueKey('usd-figure-source'),
              controller: _source,
              enabled: !_submitting,
              maxLength: usdFigureSourceMax,
              decoration: InputDecoration(
                labelText: l.usdFigureSource,
                helperText: l.usdFigureSourceHint,
                helperMaxLines: 3,
                errorText: _errors.contains(UsdFigureField.source)
                    ? l.usdFigureSourceRequired
                    : null,
                errorMaxLines: 3,
              ),
            ),
            const SizedBox(height: 12),
            // One node: the field's name, its value, and its error if any.
            Semantics(
              button: true,
              label: [
                l.usdFigureAsOf,
                shownDay,
                ?dateError,
              ].join(', '),
              excludeSemantics: true,
              onTap: _submitting ? null : _pickDate,
              child: InkWell(
                key: const ValueKey('usd-figure-as-of'),
                onTap: _submitting ? null : _pickDate,
                child: InputDecorator(
                  decoration: InputDecoration(
                    labelText: l.usdFigureAsOf,
                    suffixIcon: const Icon(Icons.calendar_today),
                    errorText: dateError,
                    errorMaxLines: 3,
                  ),
                  child: Text(shownDay),
                ),
              ),
            ),
            // Not a live region: whoever sets the text announces it once.
            if (_error != null)
              Padding(
                key: const ValueKey('usd-figure-error'),
                padding: const EdgeInsets.only(top: 12),
                child: Text(
                  _error!,
                  style: TextStyle(
                    // The question is the reader's to answer, not a failure.
                    color: confirm != null ? scheme.onSurface : scheme.error,
                    fontSize: 13,
                  ),
                ),
              ),
          ],
        ),
      ),
      actions: [
        TextButton(
          onPressed: _submitting ? null : () => Navigator.of(context).pop(),
          child: Text(l.payConfirmCancel),
        ),
        FilledButton(
          key: const ValueKey('usd-figure-submit'),
          onPressed: _submitting ? null : _submit,
          child: Text(submitLabel),
        ),
      ],
    );
  }
}
