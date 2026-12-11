import 'package:material_ui/material_ui.dart';

import 'package:feohledger_mobile/l10n/gen/app_localizations.dart';

/// A full-width figure row: a label with a count line under it on the left,
/// the amount on the right. Not tappable — it states a total.
///
/// [amounts] holds one already-formatted figure per currency, each on its own
/// line: a total the server keeps per currency (the due-soon and overdue
/// rollups) is never summed across currencies here, and stacking the figures
/// keeps each one whole on a narrow phone.
///
/// One announcement per row ("Overdue, 4 invoices, $1,480.00"). The amount
/// column takes at most 60% of the width, so the label keeps room for its
/// words; past that a figure wraps rather than being cut.
class TotalRow extends StatelessWidget {
  final String label;
  final String detail;
  final List<String> amounts;

  const TotalRow({
    super.key,
    required this.label,
    required this.detail,
    required this.amounts,
  });

  @override
  Widget build(BuildContext context) {
    final l = AppLocalizations.of(context);
    final scheme = Theme.of(context).colorScheme;
    return Semantics(
      container: true,
      label: l.totalRowLabel(label, detail, amounts.join(', ')),
      excludeSemantics: true,
      child: ConstrainedBox(
        constraints: const BoxConstraints(minHeight: 56),
        child: Padding(
          padding: const EdgeInsets.symmetric(horizontal: 16, vertical: 10),
          child: LayoutBuilder(
            builder: (context, constraints) => Row(
              children: [
                Expanded(
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    mainAxisSize: MainAxisSize.min,
                    children: [
                      Text(
                        label,
                        style: TextStyle(fontSize: 15, color: scheme.onSurface),
                      ),
                      const SizedBox(height: 2),
                      Text(
                        detail,
                        style: TextStyle(
                          fontSize: 13,
                          color: scheme.onSurfaceVariant,
                        ),
                      ),
                    ],
                  ),
                ),
                if (amounts.isNotEmpty) ...[
                  const SizedBox(width: 12),
                  ConstrainedBox(
                    constraints: BoxConstraints(
                      maxWidth: constraints.maxWidth * 0.6,
                    ),
                    child: Column(
                      crossAxisAlignment: CrossAxisAlignment.end,
                      mainAxisSize: MainAxisSize.min,
                      children: [
                        for (final amount in amounts)
                          Text(
                            amount,
                            textAlign: TextAlign.end,
                            style: TextStyle(
                              fontSize: 17,
                              fontWeight: FontWeight.w700,
                              color: scheme.onSurface,
                            ),
                          ),
                      ],
                    ),
                  ),
                ],
              ],
            ),
          ),
        ),
      ),
    );
  }
}
