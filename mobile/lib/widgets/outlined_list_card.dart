import 'package:material_ui/material_ui.dart';

/// A flat, outlined card holding full-width rows with a divider between each
/// (`ActionRow`, `TotalRow`, or any row). The Home tab groups each of its
/// sections in one.
///
/// Clips its children to its rounded corners, so a row's ink splash stays
/// inside the card. The rows set the height.
class OutlinedListCard extends StatelessWidget {
  final List<Widget> children;

  const OutlinedListCard({super.key, required this.children});

  @override
  Widget build(BuildContext context) {
    final scheme = Theme.of(context).colorScheme;
    return Card(
      margin: EdgeInsets.zero,
      elevation: 0,
      color: scheme.surfaceContainerLowest,
      clipBehavior: Clip.antiAlias,
      shape: RoundedRectangleBorder(
        borderRadius: BorderRadius.circular(16),
        side: BorderSide(color: scheme.outlineVariant),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          for (var i = 0; i < children.length; i++) ...[
            if (i > 0)
              Divider(height: 1, thickness: 1, color: scheme.outlineVariant),
            children[i],
          ],
        ],
      ),
    );
  }
}
