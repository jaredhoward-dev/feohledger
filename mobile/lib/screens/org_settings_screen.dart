import 'package:material_ui/material_ui.dart';
import 'package:flutter/scheduler.dart';

import 'package:feohledger_mobile/l10n/gen/app_localizations.dart';
import 'package:feohledger_mobile/models/organization.dart';
import 'package:feohledger_mobile/stores/org_settings_store.dart';
import 'package:feohledger_mobile/utils/a11y.dart';
import 'package:feohledger_mobile/widgets/load_error_state.dart';

/// Admin — organization settings. Reads + edits the safe subset of org settings
/// the web app exposes: the company profile (address, city, postal code,
/// country, contact email / phone / website / tax id)
/// and invoice defaults (currency / payment terms / number prefix / default GL /
/// cost center). ERP credentials, payment/webhook secrets, extraction keys and
/// SSO are deliberately NOT surfaced here. Admin-only (the backend PATCH is
/// `require_roles(ROLE_ADMIN)`); the Settings entry point is admin-gated.
class OrgSettingsScreen extends StatefulWidget {
  const OrgSettingsScreen({super.key});

  @override
  State<OrgSettingsScreen> createState() => _OrgSettingsScreenState();
}

class _OrgSettingsScreenState extends State<OrgSettingsScreen> {
  final _formKey = GlobalKey<FormState>();

  final _name = TextEditingController();
  final _address = TextEditingController();
  final _phone = TextEditingController();
  final _website = TextEditingController();
  final _taxId = TextEditingController();
  final _city = TextEditingController();
  final _postalCode = TextEditingController();
  final _countryCode = TextEditingController();
  final _email = TextEditingController();
  final _currency = TextEditingController();
  final _paymentTerms = TextEditingController();
  final _numberPrefix = TextEditingController();
  final _glAccount = TextEditingController();
  final _costCenter = TextEditingController();

  // The loaded settings carry fields we don't edit (logo_url) but must preserve
  // on save, so we keep the last-loaded object around.
  OrgSettings? _loaded;
  bool _seeded = false;

  @override
  void initState() {
    super.initState();
    SchedulerBinding.instance.addPostFrameCallback((_) {
      OrgSettingsStore.instance.fetch();
    });
  }

  @override
  void dispose() {
    for (final c in [
      _name,
      _address,
      _phone,
      _website,
      _taxId,
      _city,
      _postalCode,
      _countryCode,
      _email,
      _currency,
      _paymentTerms,
      _numberPrefix,
      _glAccount,
      _costCenter,
    ]) {
      c.dispose();
    }
    super.dispose();
  }

  void _seed(OrgSettings s) {
    _loaded = s;
    _name.text = s.name;
    _address.text = s.companyAddress;
    _phone.text = s.companyPhone;
    _website.text = s.companyWebsite;
    _taxId.text = s.companyTaxId;
    _city.text = s.companyCity;
    _postalCode.text = s.companyPostalCode;
    _countryCode.text = s.companyCountryCode;
    _email.text = s.companyEmail;
    _currency.text = s.defaultCurrency;
    _paymentTerms.text = s.defaultPaymentTerms;
    _numberPrefix.text = s.invoiceNumberPrefix;
    _glAccount.text = s.defaultGlAccount;
    _costCenter.text = s.defaultCostCenter;
    _seeded = true;
  }

  @override
  Widget build(BuildContext context) {
    final l = AppLocalizations.of(context);
    return Scaffold(
      appBar: AppBar(title: Text(l.orgSettingsTitle)),
      body: ListenableBuilder(
        listenable: OrgSettingsStore.instance,
        builder: (context, _) {
          final store = OrgSettingsStore.instance;

          if (store.loading && store.settings == null) {
            return const Center(child: CircularProgressIndicator());
          }
          if (store.error != null && store.settings == null) {
            return LoadErrorState(
              message: AppLocalizations.of(context).orgSettingsLoadError,
              onRetry: store.fetch,
            );
          }
          final settings = store.settings;
          if (settings == null) {
            return Center(child: Text(l.orgSettingsNoSettings));
          }

          // Seed the form once from the first load (and re-seed if the slug
          // changes, e.g. after a re-login to a different tenant).
          if (!_seeded || _loaded?.id != settings.id) {
            _seed(settings);
          }

          return Form(
            key: _formKey,
            child: ListView(
              padding: const EdgeInsets.all(16),
              children: [
                _sectionHeader(l.orgSettingsSectionCompany),
                _field(_name, l.orgSettingsName, requiredField: true),
                _field(_address, l.orgSettingsAddress),
                _field(_city, l.orgSettingsCity, maxLength: 120),
                _field(_postalCode, l.orgSettingsPostalCode, maxLength: 20),
                _field(
                  _countryCode,
                  l.orgSettingsCountryCode,
                  helper: l.orgSettingsCountryCodeHelp,
                  capitalization: TextCapitalization.characters,
                  maxLength: 2,
                  validator: (v) => isCountryCodeShape(v)
                      ? null
                      : l.orgSettingsCountryCodeInvalid,
                ),
                _field(
                  _email,
                  l.orgSettingsContactEmail,
                  keyboard: TextInputType.emailAddress,
                  validator: (v) =>
                      isContactEmailShape(v) ? null : l.orgSettingsEmailInvalid,
                ),
                _field(
                  _phone,
                  l.orgSettingsPhone,
                  keyboard: TextInputType.phone,
                ),
                _field(
                  _website,
                  l.orgSettingsWebsite,
                  keyboard: TextInputType.url,
                ),
                _field(_taxId, l.orgSettingsTaxId),
                const SizedBox(height: 16),
                _sectionHeader(l.orgSettingsSectionInvoiceDefaults),
                _field(_currency, l.orgSettingsCurrency),
                _field(_paymentTerms, l.orgSettingsPaymentTerms),
                _field(_numberPrefix, l.orgSettingsNumberPrefix),
                _field(_glAccount, l.orgSettingsGlAccount),
                _field(_costCenter, l.orgSettingsCostCenter),
                const SizedBox(height: 24),
                FilledButton.icon(
                  onPressed: store.saving ? null : _save,
                  icon: store.saving
                      ? const SizedBox(
                          width: 18,
                          height: 18,
                          child: CircularProgressIndicator(strokeWidth: 2),
                        )
                      : const Icon(Icons.save),
                  label: Text(
                    store.saving ? l.orgSettingsSaving : l.orgSettingsSave,
                  ),
                ),
              ],
            ),
          );
        },
      ),
    );
  }

  Widget _sectionHeader(String title) => Padding(
    padding: const EdgeInsets.only(bottom: 8),
    child: Text(
      title,
      style: const TextStyle(fontWeight: FontWeight.w600, fontSize: 15),
    ),
  );

  Widget _field(
    TextEditingController controller,
    String label, {
    bool requiredField = false,
    TextInputType? keyboard,
    String? helper,
    TextCapitalization capitalization = TextCapitalization.none,
    int? maxLength,
    String? Function(String?)? validator,
  }) {
    return Padding(
      padding: const EdgeInsets.only(bottom: 12),
      child: TextFormField(
        controller: controller,
        keyboardType: keyboard,
        textCapitalization: capitalization,
        maxLength: maxLength,
        decoration: InputDecoration(
          labelText: requiredField ? '$label *' : label,
          helperText: helper,
          // The length cap is a guard, not news: no "0/120" under the field.
          counterText: '',
          border: const OutlineInputBorder(),
        ),
        validator: requiredField
            ? (v) => (v == null || v.trim().isEmpty)
                  ? AppLocalizations.of(context).orgSettingsFieldRequired(label)
                  : null
            : validator,
      ),
    );
  }

  Future<void> _save() async {
    if (!(_formKey.currentState?.validate() ?? false)) return;

    final l = AppLocalizations.of(context);
    final update = OrgSettingsUpdate(
      name: _name.text.trim(),
      companyAddress: _address.text.trim(),
      companyPhone: _phone.text.trim(),
      companyWebsite: _website.text.trim(),
      companyTaxId: _taxId.text.trim(),
      // Preserve the web-set logo we don't edit on mobile.
      companyLogoUrl: _loaded?.companyLogoUrl ?? '',
      companyCity: _city.text.trim(),
      companyPostalCode: _postalCode.text.trim(),
      companyCountryCode: _countryCode.text.trim().toUpperCase(),
      companyEmail: _email.text.trim(),
      // Web-set fields mobile does not edit, carried so the save keeps them.
      companyVatRegistrationNumber: _loaded?.companyVatRegistrationNumber ?? '',
      companyCompaniesHouseNumber: _loaded?.companyCompaniesHouseNumber ?? '',
      defaultCurrency: _currency.text.trim(),
      defaultPaymentTerms: _paymentTerms.text.trim(),
      invoiceNumberPrefix: _numberPrefix.text.trim(),
      defaultGlAccount: _glAccount.text.trim(),
      defaultCostCenter: _costCenter.text.trim(),
    );

    final ok = await OrgSettingsStore.instance.save(update);
    if (!mounted) return;
    // The session ended while the save was in flight: no result to report.
    if (!ok && OrgSettingsStore.instance.error == null) return;
    final message = ok
        ? l.orgSettingsSaved
        : l.orgSettingsSaveFailed(OrgSettingsStore.instance.error ?? '');
    ScaffoldMessenger.of(context)
        .showSnackBar(SnackBar(content: Text(message)));
    A11y.announce(context, message);
  }
}
