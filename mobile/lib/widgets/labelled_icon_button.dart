import 'package:material_ui/material_ui.dart';

/// An icon-only button that a screen reader meets as ONE node carrying its
/// name, its tap action, the button role and its enabled / selected state.
///
/// Use it for every icon-only control instead of an [IconButton]:
///
/// - The name ([label]) rides on the icon, inside the button, so it merges
///   into the button's own semantics node. A `Semantics(label:)` WRAPPED
///   around an [IconButton] labels a separate node instead: a "button" that
///   does nothing, beside the real button named only by its tooltip, which
///   Android 9+ hands to TalkBack as tooltip text rather than as its name.
/// - The sighted tooltip ([tooltip], defaulting to [label]) still shows on
///   long-press and hover, but is kept out of the semantics tree: iOS reads a
///   node's label and tooltip together ("label\ntooltip"), so carrying both
///   would make VoiceOver say the name twice.
/// - Anything announced by the icon itself (a [Badge] count, an
///   [Icon.semanticLabel], a progress spinner) is excluded, so [label] is the
///   whole announcement. Put a live count or a toggled state into [label]
///   ("Notifications, 3 unread", "Hide password").
/// - The 48dp tap target is [IconButton]'s own; nothing here shrinks it.
///
/// [onPressed] `null` renders it disabled (announced as dimmed / disabled).
/// [isSelected] makes it a toggle that announces its selected state.
///
/// Guarded by `test/support/named_tap_targets.dart` (every a11y screen) and
/// `test/a11y/icon_button_source_test.dart` (no bare `IconButton(` elsewhere).
class LabelledIconButton extends StatelessWidget {
  /// What a screen reader announces. Required and never empty.
  final String label;

  /// The glyph. Its own semantics are excluded in favour of [label].
  final Widget icon;

  /// Shown instead of [icon] while [isSelected] is true.
  final Widget? selectedIcon;

  /// `null` disables the button.
  final VoidCallback? onPressed;

  /// The sighted long-press / hover text; defaults to [label]. Use a shorter
  /// word here when [label] says more ("Close" beside "Close edit form").
  final String? tooltip;

  /// Non-null makes the button a toggle with a selected state.
  final bool? isSelected;

  /// The icon colour, as [IconButton.color].
  final Color? color;

  const LabelledIconButton({
    super.key,
    required this.label,
    required this.icon,
    required this.onPressed,
    this.tooltip,
    this.selectedIcon,
    this.isSelected,
    this.color,
  });

  /// [icon] with [label] as its only semantics, for an icon slot of a
  /// Material button that builds its own [IconButton] (a [PopupMenuButton]):
  /// the label merges into that button's node the same way.
  static Widget labelledGlyph(String label, Widget icon) => Semantics(
    label: label,
    child: ExcludeSemantics(child: icon),
  );

  @override
  Widget build(BuildContext context) {
    final selected = selectedIcon;
    return Tooltip(
      message: tooltip ?? label,
      excludeFromSemantics: true,
      child: IconButton(
        onPressed: onPressed,
        isSelected: isSelected,
        color: color,
        icon: labelledGlyph(label, icon),
        selectedIcon: selected == null ? null : labelledGlyph(label, selected),
      ),
    );
  }
}
