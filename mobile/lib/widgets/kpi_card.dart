import 'package:material_ui/material_ui.dart';

class KpiCard extends StatelessWidget {
  final String title;
  final String value;
  final String? subtitle;
  final IconData icon;
  final Color color;

  /// Makes the card a button that opens the list behind the figure; with it,
  /// [semanticHint] says where it goes ("Show overdue invoices").
  final VoidCallback? onTap;
  final String? semanticHint;

  const KpiCard({
    super.key,
    required this.title,
    required this.value,
    this.subtitle,
    required this.icon,
    this.color = Colors.blue,
    this.onTap,
    this.semanticHint,
  });

  /// The figure's style. Shared with [minContentWidth] so the measurement is
  /// of the text the card actually draws.
  static const TextStyle valueStyle = TextStyle(
    fontSize: 24,
    fontWeight: FontWeight.bold,
  );
  static const TextStyle _titleStyle = TextStyle(fontSize: 13);
  static const TextStyle _subtitleStyle = TextStyle(fontSize: 12);
  static const double _padding = 16;
  // The accent icon and the gap after it, beside the title.
  static const double _iconLead = 20 + 8;

  /// The narrowest this card can be without breaking a word or the figure
  /// across lines, at the current text scale: the widest of the value, the
  /// title's longest word (after the icon) and the subtitle's longest word,
  /// plus the card's padding and margin. [KpiGrid] reads it to decide whether
  /// two cards fit side by side; it never shrinks text to make them.
  double minContentWidth(BuildContext context) {
    final scaler = MediaQuery.textScalerOf(context);
    final direction = Directionality.of(context);
    final base = DefaultTextStyle.of(context).style;
    double measure(String text, TextStyle style) {
      if (text.isEmpty) return 0;
      final painter = TextPainter(
        text: TextSpan(text: text, style: base.merge(style)),
        textDirection: direction,
        textScaler: scaler,
        maxLines: 1,
      )..layout();
      final width = painter.width;
      painter.dispose();
      return width;
    }

    double longestWord(String text, TextStyle style) {
      var widest = 0.0;
      for (final word in text.split(RegExp(r'\s+'))) {
        final width = measure(word, style);
        if (width > widest) widest = width;
      }
      return widest;
    }

    final margin =
        Theme.of(context).cardTheme.margin?.horizontal ?? 8; // Card's 4 + 4
    final content = [
      measure(value, valueStyle),
      _iconLead + longestWord(title, _titleStyle),
      if (subtitle != null) longestWord(subtitle!, _subtitleStyle),
    ].reduce((a, b) => a > b ? a : b);
    return content + 2 * _padding + margin;
  }

  @override
  Widget build(BuildContext context) {
    // One merged announcement ("title: value, subtitle") so the metric reads as
    // a single labelled value, not three disjoint fragments (WCAG 1.3.1). The
    // accent icon is decorative and excluded.
    //
    // `container: true` makes the card its own semantics node. A label-only
    // `Semantics` is not a boundary, so two cards side by side in a Row (the
    // dashboard's layout) merged into their list item's node, and a screen
    // reader read both as one item: "For Review: 3 / Upcoming: 2, $2K".
    //
    // A tappable card announces itself as a button and carries the tap as its
    // semantic action: `excludeSemantics` hides the InkWell's own.
    return Semantics(
      container: true,
      button: onTap != null,
      onTap: onTap,
      hint: onTap != null ? semanticHint : null,
      label: subtitle != null ? '$title: $value, $subtitle' : '$title: $value',
      excludeSemantics: true,
      child: Card(
        clipBehavior: Clip.antiAlias,
        elevation: 0,
        shape: RoundedRectangleBorder(
          borderRadius: BorderRadius.circular(12),
          side: BorderSide(color: Colors.grey.shade200),
        ),
        child: InkWell(
          onTap: onTap,
          child: Padding(
            padding: const EdgeInsets.all(_padding),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Row(
                  children: [
                    Icon(icon, color: color, size: 20),
                    const SizedBox(width: 8),
                    Expanded(
                      child: Text(
                        title,
                        // shade700 clears AA contrast at 13px; shade600 is
                        // borderline and the label must stay legible at scale.
                        style: _titleStyle.copyWith(
                          color: Colors.grey.shade700,
                        ),
                      ),
                    ),
                  ],
                ),
                const SizedBox(height: 8),
                Text(value, style: valueStyle),
                if (subtitle != null) ...[
                  const SizedBox(height: 4),
                  Text(
                    subtitle!,
                    // grey.shade500 fails AA (~2.85:1) — darken to shade700.
                    style: _subtitleStyle.copyWith(color: Colors.grey.shade700),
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
