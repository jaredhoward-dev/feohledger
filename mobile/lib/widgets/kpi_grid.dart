import 'package:material_ui/material_ui.dart';

import 'package:feohledger_mobile/widgets/kpi_card.dart';

/// [KpiCard]s two to a row when they fit, one to a row when they don't.
///
/// The height of every card comes from its content: each row is as tall as
/// its tallest card and both cards in it stretch to match, so a row never
/// clips a figure and never shows two cards of different heights. That is
/// why this is not a `GridView`: a grid's `childAspectRatio` fixes a tile's
/// height from its width, and the Pay tab's 2.4 ratio cut its figures in half
/// on a 360dp phone at the default text size.
///
/// "Fit" is measured, not guessed: two columns only when every card's
/// [KpiCard.minContentWidth] (the figure on one line, no title word broken, at
/// the current text scale) fits half the width. Otherwise each card gets the
/// full width, so a large text size reflows the grid instead of breaking
/// "$2,020.86" across lines or shrinking it.
class KpiGrid extends StatelessWidget {
  final List<KpiCard> cards;

  /// The gap between cards, both across and down.
  final double spacing;

  const KpiGrid({super.key, required this.cards, this.spacing = 12});

  @override
  Widget build(BuildContext context) {
    return LayoutBuilder(
      builder: (context, constraints) {
        final half = (constraints.maxWidth - spacing) / 2;
        final columns =
            cards.length > 1 &&
                cards.every((card) => card.minContentWidth(context) <= half)
            ? 2
            : 1;
        final rows = <Widget>[];
        for (var i = 0; i < cards.length; i += columns) {
          if (rows.isNotEmpty) rows.add(SizedBox(height: spacing));
          if (columns == 1) {
            rows.add(cards[i]);
            continue;
          }
          rows.add(
            IntrinsicHeight(
              child: Row(
                crossAxisAlignment: CrossAxisAlignment.stretch,
                children: [
                  Expanded(child: cards[i]),
                  SizedBox(width: spacing),
                  // A lone last card keeps its column's width, not the row's.
                  Expanded(
                    child: i + 1 < cards.length
                        ? cards[i + 1]
                        : const SizedBox.shrink(),
                  ),
                ],
              ),
            ),
          );
        }
        return Column(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: rows,
        );
      },
    );
  }
}
