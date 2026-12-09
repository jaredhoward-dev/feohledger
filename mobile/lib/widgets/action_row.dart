import 'package:material_ui/material_ui.dart';

import 'package:feohledger_mobile/l10n/gen/app_localizations.dart';

/// A full-width row that takes the reader somewhere: a tinted icon square, a
/// title with an optional second line, and a chevron. The Home tab's "Needs
/// you" list and its cash-flow link are built from it.
///
/// The whole row is the touch target (at least [minHeight], never under
/// 48dp), and it is ONE semantics node: a button whose label is the title and
/// the second line together ("3 invoices to approve, Waiting for your
/// decision"), so a screen reader does not read the icon, the two lines and
/// the chevron as four stops. Without [onTap] it is a plain row, not a
/// button, and draws no chevron.
///
/// Content sets the height: the text wraps at a large text size instead of
/// being cut, and the row grows with it.
class ActionRow extends StatelessWidget {
  final IconData icon;

  /// The glyph's colour. Pair it with a dark shade (`.shade800`) of the hue
  /// [tint] is the pale shade of, so the icon stays visible on its square.
  final Color iconColor;

  /// The square behind the icon.
  final Color tint;
  final String title;
  final String? subtitle;
  final VoidCallback? onTap;

  /// The least height of the row. 64dp for a two-line row.
  final double minHeight;

  const ActionRow({
    super.key,
    required this.icon,
    required this.iconColor,
    required this.tint,
    required this.title,
    this.subtitle,
    this.onTap,
    this.minHeight = 64,
  }) : assert(minHeight >= 48);

  @override
  Widget build(BuildContext context) {
    final l = AppLocalizations.of(context);
    final scheme = Theme.of(context).colorScheme;
    final detail = subtitle;
    return Semantics(
      container: true,
      button: onTap != null,
      onTap: onTap,
      label: detail == null ? title : l.actionRowLabel(title, detail),
      excludeSemantics: true,
      child: InkWell(
        onTap: onTap,
        child: ConstrainedBox(
          constraints: BoxConstraints(minHeight: minHeight),
          child: Padding(
            padding: const EdgeInsets.symmetric(horizontal: 16, vertical: 10),
            child: Row(
              children: [
                Container(
                  width: 40,
                  height: 40,
                  decoration: BoxDecoration(
                    color: tint,
                    borderRadius: BorderRadius.circular(12),
                  ),
                  child: Icon(icon, size: 22, color: iconColor),
                ),
                const SizedBox(width: 16),
                Expanded(
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    mainAxisSize: MainAxisSize.min,
                    children: [
                      Text(
                        title,
                        style: TextStyle(
                          fontSize: 16,
                          fontWeight: FontWeight.w500,
                          color: scheme.onSurface,
                        ),
                      ),
                      if (detail != null) ...[
                        const SizedBox(height: 2),
                        Text(
                          detail,
                          style: TextStyle(
                            fontSize: 13,
                            color: scheme.onSurfaceVariant,
                          ),
                        ),
                      ],
                    ],
                  ),
                ),
                if (onTap != null) ...[
                  const SizedBox(width: 8),
                  Icon(Icons.chevron_right, color: scheme.onSurfaceVariant),
                ],
              ],
            ),
          ),
        ),
      ),
    );
  }
}
