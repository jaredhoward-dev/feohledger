import 'package:material_ui/material_ui.dart';

/// A list screen's row of filter chips, scrolling sideways when they don't
/// all fit.
///
/// As tall as its chips. The six list screens each held theirs in a
/// `SizedBox(height: 48)` around a horizontal `ListView`, which forces every
/// chip into 48dp whatever the text size: from about 130% the chip grows
/// past it and the bottom of its label is cut off. A `ListView` needs that
/// fixed height (it sizes its cross axis from its parent); a
/// `SingleChildScrollView` around a `Row` takes its height from the chips,
/// so the bar grows with the text and the list below gives up the space.
/// A handful of chips is built eagerly, which costs nothing.
class FilterChipBar extends StatelessWidget {
  /// The chips, each carrying its own spacing (the screens wrap theirs in a
  /// 4dp horizontal `Padding`).
  final List<Widget> children;

  const FilterChipBar({super.key, required this.children});

  @override
  Widget build(BuildContext context) {
    return SingleChildScrollView(
      scrollDirection: Axis.horizontal,
      padding: const EdgeInsets.symmetric(horizontal: 12),
      child: Row(children: children),
    );
  }
}
