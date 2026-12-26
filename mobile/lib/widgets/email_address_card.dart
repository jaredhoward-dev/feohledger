import 'package:material_ui/material_ui.dart';
import 'package:flutter/services.dart';

import 'package:feohledger_mobile/l10n/email_change_messages.dart';
import 'package:feohledger_mobile/l10n/gen/app_localizations.dart';
import 'package:feohledger_mobile/models/email_change.dart';
import 'package:feohledger_mobile/stores/account_email_store.dart';
import 'package:feohledger_mobile/stores/auth_store.dart';
import 'package:feohledger_mobile/utils/dates.dart';
import 'package:feohledger_mobile/widgets/step_up_dialog.dart';

/// Settings → Email address: the person changing their own account's address
/// (`/api/auth/account/email`, backend decisions §952; decisions §974).
///
/// Asking changes nothing. The new address is mailed a link, and the change
/// happens when it is confirmed from there, signed in as this account. The
/// section shows the request that is waiting and lets the person cancel it.
///
/// `GET` answers whether this session may ask and why not, so nobody types
/// an address to be refused. The answer to asking never says whether the new
/// address already has an account, and neither may this section.
class EmailAddressCard extends StatefulWidget {
  const EmailAddressCard({super.key});

  @override
  State<EmailAddressCard> createState() => _EmailAddressCardState();
}

class _EmailAddressCardState extends State<EmailAddressCard> {
  final _store = AccountEmailStore.instance;

  @override
  void initState() {
    super.initState();
    // After the first frame: the store notifies as the read starts.
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (mounted) _store.fetch();
    });
  }

  Future<void> _open() => showDialog<void>(
    context: context,
    builder: (_) => const _ChangeAddressDialog(),
  );

  Future<void> _cancel() async {
    final refusal = await _store.cancel();
    if (!mounted) return;
    final l = AppLocalizations.of(context);
    ScaffoldMessenger.of(context).showSnackBar(
      SnackBar(
        content: Text(
          refusal == null
              ? l.accountEmailCancelled
              : emailChangeRefusalMessage(l, refusal.detail) ??
                    l.accountEmailCancelFailed,
        ),
      ),
    );
  }

  @override
  Widget build(BuildContext context) {
    final l = AppLocalizations.of(context);
    return ListenableBuilder(
      listenable: _store,
      builder: (context, _) {
        final status = _store.status;
        final pending = status?.pending;
        final String? sentence;
        if (status == null) {
          sentence = _store.loadError == null ? null : l.accountEmailLoadFailed;
        } else if (pending != null) {
          sentence = l.accountEmailPending(
            pending.newEmail,
            formatDateTime(pending.expiresAt.toLocal()),
          );
        } else if (status.canChange) {
          sentence = l.accountEmailHint;
        } else {
          sentence = lockedAddressMessage(l, status.reason);
        }
        return Column(
          key: const Key('email-address-card'),
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            ListTile(
              leading: const Icon(Icons.alternate_email),
              title: Text(l.accountEmailHeading),
              // A live region: the outcome of asking or cancelling is read
              // out, since the button that had focus may be gone.
              subtitle: sentence == null
                  ? null
                  : Semantics(
                      liveRegion: true,
                      child: Text(
                        sentence,
                        key: const Key('email-address-status'),
                      ),
                    ),
              trailing: status == null && _store.loading
                  ? SizedBox(
                      width: 20,
                      height: 20,
                      child: CircularProgressIndicator(
                        strokeWidth: 2,
                        semanticsLabel: l.commonLoading,
                      ),
                    )
                  : null,
            ),
            Padding(
              // In line with the tile's text, past its leading icon.
              padding: const EdgeInsetsDirectional.only(start: 56, end: 16),
              child: Wrap(
                spacing: 8,
                children: [
                  if (status == null && _store.loadError != null)
                    OutlinedButton(
                      key: const Key('email-address-retry'),
                      onPressed: _store.loading ? null : _store.fetch,
                      child: Text(l.commonRetry),
                    ),
                  if (status != null && status.canChange)
                    OutlinedButton(
                      key: const Key('email-address-open'),
                      onPressed: _open,
                      child: Text(
                        pending != null
                            ? l.accountEmailAgain
                            : l.accountEmailChange,
                      ),
                    ),
                  if (pending != null)
                    OutlinedButton(
                      key: const Key('email-address-cancel'),
                      onPressed: _store.cancelling ? null : _cancel,
                      child: Text(l.accountEmailCancel),
                    ),
                ],
              ),
            ),
          ],
        );
      },
    );
  }
}

/// The ask: the new address and the account step-up (the password, plus an
/// authenticator code when the account has a second factor). Which proof
/// fields show is read off the account first and then off the server, whose
/// `403 account_step_up_required` names exactly the ones it wants. Stays open
/// on every refusal so it can be corrected; closes once the link is sent.
class _ChangeAddressDialog extends StatefulWidget {
  const _ChangeAddressDialog();

  @override
  State<_ChangeAddressDialog> createState() => _ChangeAddressDialogState();
}

class _ChangeAddressDialogState extends State<_ChangeAddressDialog> {
  final _address = TextEditingController();
  final _password = TextEditingController();
  final _code = TextEditingController();
  final _addressFocus = FocusNode();

  late List<AccountProof> _needs;
  String? _addressError;
  String? _error;
  bool _working = false;

  @override
  void initState() {
    super.initState();
    final user = AuthStore.instance.user;
    _needs = initialAccountProofs(
      passwordUsable: user?.passwordUsable ?? true,
      mfaEnabled: user?.mfaEnabled ?? false,
    );
  }

  @override
  void dispose() {
    _address.dispose();
    _password.dispose();
    _code.dispose();
    _addressFocus.dispose();
    super.dispose();
  }

  bool get _wantsPassword => _needs.contains(AccountProof.password);
  bool get _wantsCode => _needs.contains(AccountProof.secondFactor);

  bool get _ready =>
      _address.text.trim().isNotEmpty &&
      (!_wantsPassword || _password.text.isNotEmpty) &&
      (!_wantsCode || isCompleteStepUpCode(_code.text.trim()));

  Future<void> _send() async {
    if (_working || !_ready) return;
    setState(() {
      _working = true;
      _error = null;
      _addressError = null;
    });
    final refusal = await AccountEmailStore.instance.ask(
      _address.text.trim(),
      password: _wantsPassword ? _password.text : null,
      code: _wantsCode ? _code.text.trim() : null,
    );
    if (!mounted) return;
    if (refusal == null) {
      Navigator.pop(context);
      return;
    }
    final l = AppLocalizations.of(context);
    final message =
        emailChangeRefusalMessage(l, refusal.detail) ?? refusal.message;
    final onAddress = isAddressRefusal(refusal.detail);
    final asked = accountProofsFromRefusal(refusal.detail);
    setState(() {
      _working = false;
      _needs = asked ?? _needs;
      // A code is single-use on the server: a refused one is stale.
      _code.clear();
      if (onAddress) {
        _addressError = message;
      } else if (asked == null) {
        _error = message;
      }
      // Otherwise the server named the proofs it wants: the fields and the
      // hint above them now say so, and repeating it as an error adds nothing.
    });
    // Refused before the proof is read, so what was typed there stands.
    if (onAddress) _addressFocus.requestFocus();
  }

  @override
  Widget build(BuildContext context) {
    final l = AppLocalizations.of(context);
    final error = _error;
    return AlertDialog(
      // The fields plus the keyboard can outgrow a small screen.
      scrollable: true,
      title: Text(l.accountEmailDialogTitle),
      content: Column(
        mainAxisSize: MainAxisSize.min,
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Text(l.accountEmailDialogBody),
          const SizedBox(height: 16),
          TextField(
            key: const Key('email-address-new'),
            controller: _address,
            focusNode: _addressFocus,
            autofocus: true,
            enabled: !_working,
            keyboardType: TextInputType.emailAddress,
            autocorrect: false,
            autofillHints: const [AutofillHints.email],
            // The server's own bound (`EmailChangeRequestBody.new_email`).
            inputFormatters: [LengthLimitingTextInputFormatter(320)],
            decoration: InputDecoration(
              labelText: l.accountEmailNewLabel,
              border: const OutlineInputBorder(),
              errorText: _addressError,
              errorMaxLines: 4,
            ),
            onChanged: (_) => setState(() => _addressError = null),
          ),
          const SizedBox(height: 16),
          Text(accountStepUpHint(l, _needs)),
          if (_wantsPassword) ...[
            const SizedBox(height: 16),
            TextField(
              key: const Key('email-address-password'),
              controller: _password,
              enabled: !_working,
              obscureText: true,
              autocorrect: false,
              enableSuggestions: false,
              autofillHints: const [AutofillHints.password],
              decoration: InputDecoration(
                labelText: l.loginPassword,
                border: const OutlineInputBorder(),
              ),
              onChanged: (_) => setState(() {}),
            ),
          ],
          if (_wantsCode) ...[
            const SizedBox(height: 16),
            TextField(
              key: const Key('email-address-code'),
              controller: _code,
              enabled: !_working,
              keyboardType: TextInputType.number,
              autocorrect: false,
              autofillHints: const [AutofillHints.oneTimeCode],
              maxLength: 8,
              inputFormatters: [FilteringTextInputFormatter.digitsOnly],
              decoration: InputDecoration(
                labelText: l.stepUpCodeLabel,
                border: const OutlineInputBorder(),
              ),
              onChanged: (_) => setState(() {}),
              onSubmitted: (_) => _send(),
            ),
          ],
          if (error != null) ...[
            const SizedBox(height: 12),
            Semantics(
              liveRegion: true,
              child: Text(
                error,
                key: const Key('email-address-error'),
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
          key: const Key('email-address-send'),
          onPressed: _working || !_ready ? null : _send,
          child: Text(_working ? l.accountEmailSending : l.accountEmailSend),
        ),
      ],
    );
  }
}
