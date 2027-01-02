import 'package:material_ui/material_ui.dart';
import 'package:flutter/services.dart';

import 'package:feohledger_mobile/l10n/email_change_messages.dart';
import 'package:feohledger_mobile/l10n/gen/app_localizations.dart';
import 'package:feohledger_mobile/models/account_step_up.dart';
import 'package:feohledger_mobile/stores/account_email_store.dart';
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

/// The ask: the new address, above the account step-up
/// ([StepUpDialog.account], which owns the proofs and every refusal but one
/// of the typed address).
class _ChangeAddressDialog extends StatefulWidget {
  const _ChangeAddressDialog();

  @override
  State<_ChangeAddressDialog> createState() => _ChangeAddressDialogState();
}

class _ChangeAddressDialogState extends State<_ChangeAddressDialog> {
  final _address = TextEditingController();
  final _addressFocus = FocusNode();
  String? _addressError;

  @override
  void dispose() {
    _address.dispose();
    _addressFocus.dispose();
    super.dispose();
  }

  Future<StepUpRefusal?> _send(StepUpProof proof) async {
    setState(() => _addressError = null);
    final refusal = await AccountEmailStore.instance.ask(
      _address.text.trim(),
      password: proof.password,
      code: proof.code,
    );
    if (refusal == null || !mounted) return null;
    final message =
        emailChangeRefusalMessage(
          AppLocalizations.of(context),
          refusal.detail,
        ) ??
        refusal.message;
    if (isAddressRefusal(refusal.detail)) {
      setState(() => _addressError = message);
      return StepUpRefusal.onField(_addressFocus);
    }
    return StepUpRefusal(detail: refusal.detail, message: message);
  }

  @override
  Widget build(BuildContext context) {
    final l = AppLocalizations.of(context);
    return StepUpDialog.account(
      title: l.accountEmailDialogTitle,
      confirmLabel: l.accountEmailSend,
      busyLabel: l.accountEmailSending,
      actionReady: _address.text.trim().isNotEmpty,
      autofocusProof: false,
      submit: _send,
      action: (context, working) => Column(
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
            enabled: !working,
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
        ],
      ),
    );
  }
}
