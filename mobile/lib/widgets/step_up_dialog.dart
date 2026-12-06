import 'package:material_ui/material_ui.dart';
import 'package:flutter/services.dart';

import 'package:feohledger_mobile/l10n/gen/app_localizations.dart';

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
/// `lib/utils/sensitive_step_up.dart`. Mobile takes a code only — passkeys are
/// web-only — and never a password, which the gate does not accept.
Future<String?> showStepUpCodeDialog(
  BuildContext context, {
  required String hint,
  String? error,
}) {
  return showDialog<String>(
    context: context,
    builder: (_) => _StepUpCodeDialog(hint: hint, error: error),
  );
}

class _StepUpCodeDialog extends StatefulWidget {
  final String hint;
  final String? error;

  const _StepUpCodeDialog({required this.hint, this.error});

  @override
  State<_StepUpCodeDialog> createState() => _StepUpCodeDialogState();
}

class _StepUpCodeDialogState extends State<_StepUpCodeDialog> {
  // A fresh dialog per ask: a code typed for an earlier attempt is spent.
  final _controller = TextEditingController();

  @override
  void dispose() {
    _controller.dispose();
    super.dispose();
  }

  void _submit() {
    final code = _controller.text.trim();
    if (!isCompleteStepUpCode(code)) return;
    Navigator.pop(context, code);
  }

  @override
  Widget build(BuildContext context) {
    final l = AppLocalizations.of(context);
    final complete = isCompleteStepUpCode(_controller.text.trim());
    return AlertDialog(
      // The hint plus the keyboard can outgrow a small screen.
      scrollable: true,
      title: Text(l.stepUpTitle),
      content: Column(
        mainAxisSize: MainAxisSize.min,
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Text(widget.hint),
          const SizedBox(height: 16),
          TextField(
            key: const ValueKey('step-up-code'),
            controller: _controller,
            autofocus: true,
            keyboardType: TextInputType.number,
            autocorrect: false,
            autofillHints: const [AutofillHints.oneTimeCode],
            maxLength: 8,
            inputFormatters: [FilteringTextInputFormatter.digitsOnly],
            decoration: InputDecoration(
              labelText: l.stepUpCodeLabel,
              border: const OutlineInputBorder(),
              // The server's refusal of the last code. `errorMaxLines` so a
              // translated sentence is not cut to one line.
              errorText: widget.error,
              errorMaxLines: 4,
            ),
            onChanged: (_) => setState(() {}),
            onSubmitted: (_) => _submit(),
          ),
        ],
      ),
      actions: [
        TextButton(
          onPressed: () => Navigator.pop(context),
          child: Text(l.commonCancel),
        ),
        FilledButton(
          onPressed: complete ? _submit : null,
          child: Text(l.stepUpConfirm),
        ),
      ],
    );
  }
}
