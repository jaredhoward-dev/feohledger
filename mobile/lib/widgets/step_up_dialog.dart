import 'package:material_ui/material_ui.dart';
import 'package:flutter/services.dart';

import 'package:feohledger_mobile/api/api_client.dart';
import 'package:feohledger_mobile/l10n/account_step_up_messages.dart';
import 'package:feohledger_mobile/l10n/gen/app_localizations.dart';
import 'package:feohledger_mobile/models/account_step_up.dart';
import 'package:feohledger_mobile/stores/auth_store.dart';

/// The server's own shape for an authenticator code (`MFAStepUpRequest.code`:
/// 6-8 digits) — a shorter entry is a 422, so a half-typed code is never
/// offered. Mirrors the web `isCompleteStepUpCode`.
final _completeCode = RegExp(r'^[0-9]{6,8}$');

bool isCompleteStepUpCode(String value) => _completeCode.hasMatch(value);

/// Collect a current authenticator code for a sensitive action the server
/// gates on a second factor (`require_sensitive_step_up`, decisions §678).
///
/// [hint] says why this action asks; [error] is the server's refusal of the
/// last code, already localized, shown on the field. Resolves to the code, or
/// `null` when the reader cancels. The retry loop around it is
/// `lib/utils/sensitive_step_up.dart`; it opens a fresh dialog per ask,
/// because a code typed for an earlier attempt is spent. Never asks for a
/// password, which that gate does not accept.
Future<String?> showStepUpCodeDialog(
  BuildContext context, {
  required String hint,
  String? error,
}) async {
  final proof = await showDialog<StepUpProof>(
    context: context,
    builder: (context) {
      final l = AppLocalizations.of(context);
      return StepUpDialog._collect(
        title: l.stepUpTitle,
        confirmLabel: l.stepUpConfirm,
        hint: hint,
        proofError: error,
      );
    },
  );
  return proof?.code;
}

/// Why an action asked for through [StepUpDialog.account] did not happen.
class StepUpRefusal {
  /// The server's decoded `detail`, if it sent one. The dialog reads the
  /// step-up's own refusals from it.
  final Object? detail;

  /// The action's own sentence, for a refusal that is not the step-up's.
  final String message;

  /// The action's own field the refusal belongs to. The caller shows the
  /// sentence there; the dialog only moves focus to it.
  final FocusNode? field;

  const StepUpRefusal({required this.detail, required this.message})
    : field = null;

  const StepUpRefusal.onField(FocusNode this.field)
    : detail = null,
      message = '';
}

/// Perform the action with [proof]: null when it is done, else the refusal.
typedef StepUpSubmit = Future<StepUpRefusal?> Function(StepUpProof proof);

/// The one place the signed-in phone asks for the account's password or an
/// authenticator code (decisions §1013). Passkeys are web-only. The typed
/// values live in this dialog's fields and nowhere else: a code is dropped
/// after every attempt, a password once it is no longer asked for, and both
/// when the dialog closes.
///
/// [StepUpDialog.account] is the confirmation of an action behind
/// `require_account_step_up`, the phone's `AccountStepUpDialog`: the action's
/// own words and fields first, the proofs under them, and one button that
/// does it. [showStepUpCodeDialog] is the code-only prompt.
class StepUpDialog extends StatefulWidget {
  final String title;
  final String confirmLabel;

  /// The button's label while the action runs.
  final String? busyLabel;

  /// Why a code is asked for; null reads it off the proofs being asked for.
  final String? hint;

  /// A refusal of the last proof, stated on its field.
  final String? proofError;

  /// The action's own words and fields, told when the action is running.
  final Widget Function(BuildContext context, bool working)? action;

  /// Whether the action's own fields are complete.
  final bool actionReady;

  /// Whether the first proof field takes focus on opening. False when
  /// [action] has a field that does.
  final bool autofocusProof;

  /// Null only collects: the dialog closes with the [StepUpProof].
  final StepUpSubmit? submit;

  /// Confirm an account-level action. Which proofs show is read off the
  /// account first and then off the server, whose `account_step_up_required`
  /// names exactly the ones it wants. Stays open on every refusal so it can
  /// be corrected, and closes once [submit] has done the action.
  const StepUpDialog.account({
    super.key,
    required this.title,
    required this.confirmLabel,
    required String this.busyLabel,
    required StepUpSubmit this.submit,
    this.action,
    this.actionReady = true,
    this.autofocusProof = true,
  }) : hint = null,
       proofError = null;

  const StepUpDialog._collect({
    required this.title,
    required this.confirmLabel,
    required String this.hint,
    this.proofError,
  }) : busyLabel = null,
       action = null,
       actionReady = true,
       autofocusProof = true,
       submit = null;

  @override
  State<StepUpDialog> createState() => _StepUpDialogState();
}

class _StepUpDialogState extends State<StepUpDialog> {
  final _password = TextEditingController();
  final _code = TextEditingController();
  final _passwordFocus = FocusNode();
  final _codeFocus = FocusNode();

  late List<AccountProof> _needs;

  /// A wrong proof when only one was asked for, so it is that field's.
  String? _proofError;

  /// Any other refusal.
  String? _error;
  bool _working = false;

  /// The server changed what is asked for, so the hint is news.
  bool _needsChanged = false;

  @override
  void initState() {
    super.initState();
    _proofError = widget.proofError;
    if (widget.submit == null) {
      _needs = const [AccountProof.secondFactor];
    } else {
      final user = AuthStore.instance.user;
      _needs = initialAccountProofs(
        passwordUsable: user?.passwordUsable ?? true,
        mfaEnabled: user?.mfaEnabled ?? false,
      );
    }
  }

  @override
  void dispose() {
    _password.dispose();
    _code.dispose();
    _passwordFocus.dispose();
    _codeFocus.dispose();
    super.dispose();
  }

  bool get _wantsPassword => _needs.contains(AccountProof.password);
  bool get _wantsCode => _needs.contains(AccountProof.secondFactor);

  bool get _ready =>
      widget.actionReady &&
      (!_wantsPassword || _password.text.isNotEmpty) &&
      (!_wantsCode || isCompleteStepUpCode(_code.text.trim()));

  Future<void> _confirm() async {
    if (_working || !_ready) return;
    final proof = StepUpProof(
      password: _wantsPassword ? _password.text : null,
      code: _wantsCode ? _code.text.trim() : null,
    );
    final submit = widget.submit;
    if (submit == null) {
      Navigator.pop(context, proof);
      return;
    }
    setState(() {
      _working = true;
      _error = null;
      _proofError = null;
    });
    StepUpRefusal? refusal;
    try {
      refusal = await submit(proof);
    } catch (e) {
      refusal = StepUpRefusal(
        detail: e is ApiException ? e.detail : null,
        message: describeApiError(e),
      );
    }
    if (!mounted) return;
    if (refusal == null) {
      Navigator.pop(context);
      return;
    }
    _show(refusal);
  }

  void _show(StepUpRefusal refusal) {
    final detail = refusal.detail;
    final asked = accountProofsFromRefusal(detail);
    final changed =
        asked != null &&
        (asked.length != _needs.length || !asked.every(_needs.contains));
    FocusNode? focus = refusal.field;
    setState(() {
      _working = false;
      // A code is single-use on the server: a refused one is stale.
      _code.clear();
      if (focus != null) return;
      if (changed) {
        // The fields and the hint above them now say what is wanted, so
        // repeating it as an error adds nothing.
        final had = _needs;
        _needs = asked;
        _needsChanged = true;
        if (!_wantsPassword) _password.clear();
        focus = _wantsPassword && !had.contains(AccountProof.password)
            ? _passwordFocus
            : (_wantsCode ? _codeFocus : _passwordFocus);
        return;
      }
      final message =
          accountStepUpRefusalMessage(AppLocalizations.of(context), detail) ??
          refusal.message;
      if (isWrongAccountProof(detail) && _needs.length == 1) {
        _proofError = message;
        focus = _wantsPassword ? _passwordFocus : _codeFocus;
      } else {
        _error = message;
      }
    });
    final target = focus;
    if (target == null) return;
    // After the frame that enables the field again: a disabled one refuses
    // focus.
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (mounted) target.requestFocus();
    });
  }

  @override
  Widget build(BuildContext context) {
    final l = AppLocalizations.of(context);
    final action = widget.action;
    final error = _error;
    return PopScope(
      // Closing while the action runs would hide whether it happened.
      canPop: !_working,
      child: AlertDialog(
        // The fields plus the keyboard can outgrow a small screen.
        scrollable: true,
        title: Text(widget.title),
        content: Column(
          mainAxisSize: MainAxisSize.min,
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            if (action != null) ...[
              action(context, _working),
              const SizedBox(height: 16),
            ],
            Semantics(
              liveRegion: _needsChanged,
              child: Text(widget.hint ?? accountStepUpHint(l, _needs)),
            ),
            // No AutofillGroup: grouped with a field of the action's, the
            // password could be saved as that field's sign-in.
            if (_wantsPassword) ...[
              const SizedBox(height: 16),
              TextField(
                key: const Key('step-up-password'),
                controller: _password,
                focusNode: _passwordFocus,
                autofocus: widget.autofocusProof,
                enabled: !_working,
                obscureText: true,
                autocorrect: false,
                enableSuggestions: false,
                autofillHints: const [AutofillHints.password],
                decoration: InputDecoration(
                  labelText: l.loginPassword,
                  border: const OutlineInputBorder(),
                  errorText: _proofError,
                  errorMaxLines: 4,
                ),
                onChanged: (_) => setState(() {}),
              ),
            ],
            if (_wantsCode) ...[
              const SizedBox(height: 16),
              TextField(
                key: const Key('step-up-code'),
                controller: _code,
                focusNode: _codeFocus,
                autofocus: widget.autofocusProof && !_wantsPassword,
                enabled: !_working,
                keyboardType: TextInputType.number,
                autocorrect: false,
                enableSuggestions: false,
                autofillHints: const [AutofillHints.oneTimeCode],
                maxLength: 8,
                inputFormatters: [FilteringTextInputFormatter.digitsOnly],
                decoration: InputDecoration(
                  labelText: l.stepUpCodeLabel,
                  border: const OutlineInputBorder(),
                  // `errorMaxLines` so a translated sentence is not cut to
                  // one line.
                  errorText: _proofError,
                  errorMaxLines: 4,
                ),
                onChanged: (_) => setState(() {}),
                onSubmitted: (_) => _confirm(),
              ),
            ],
            if (error != null) ...[
              const SizedBox(height: 12),
              Semantics(
                liveRegion: true,
                child: Text(
                  error,
                  key: const Key('step-up-error'),
                  style: TextStyle(color: Theme.of(context).colorScheme.error),
                ),
              ),
            ],
          ],
        ),
        actions: [
          TextButton(
            onPressed: _working ? null : () => Navigator.pop(context),
            child: Text(l.commonCancel),
          ),
          FilledButton(
            key: const Key('step-up-confirm'),
            onPressed: _working || !_ready ? null : _confirm,
            child: Text(
              _working
                  ? widget.busyLabel ?? widget.confirmLabel
                  : widget.confirmLabel,
            ),
          ),
        ],
      ),
    );
  }
}
