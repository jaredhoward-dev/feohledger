import 'dart:async';
import 'dart:ui' as ui;

import 'package:flutter/rendering.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:material_ui/material_ui.dart';

/// Every control a screen reader can land on is ONE node that both names
/// itself and does what it says (#846).
///
/// Flutter's own [labeledTapTargetGuideline] passes a tappable node named only
/// by its tooltip, and passes the old `Semantics(label:, button: true, child:
/// IconButton(tooltip:))` wrapper, which produced two nodes: a labelled
/// "button" with no tap action, then the real button named only by its
/// tooltip. Android 9+ hands a tooltip to TalkBack as `tooltipText`, not as
/// the node's name, so neither of those reads as a working, named button.
///
/// Fails on, per platform-visible node (merged descendants skipped, hidden,
/// invisible and text-field nodes skipped as Flutter's guideline does):
/// - a node with a tap or long-press action and no semantic `label`;
/// - a node flagged `button` with a label that is not disabled and carries no
///   tap action (a label that does nothing);
/// - a node whose `label` and `tooltip` are the same words: iOS builds the
///   VoiceOver label as "label\ntooltip", so VoiceOver would say it twice.
///
/// The fix for any of them is `LabelledIconButton`
/// (`lib/widgets/labelled_icon_button.dart`), or the same single-node shape.
///
/// And, from the widget tree, on a [Checkbox], [Switch] or [Radio] (the ones
/// inside a `CheckboxListTile` / `SwitchListTile` included) whose semantics an
/// ancestor drops (`Semantics(excludeSemantics: true)` or [ExcludeSemantics]),
/// when the node a screen reader lands on in its place does not stand in for
/// it: that node must expose the control's `checked` / `toggled` state and,
/// while the control is enabled, its tap. Otherwise the row reads as text and
/// the control is unreachable: the payment queue's rows hid their selection
/// checkbox this way, and none of the checks above saw it, because a row
/// that is not marked a button with no tap action breaks none of them. The
/// fix is the invoice tile's shape: the row's own `Semantics` carries
/// `checked:` and `onTap:`. Controls in an offstage subtree (a hidden tab)
/// are not checked; nothing reaches them. A [DropdownButton] under such an
/// ancestor always fails: a row cannot carry a choice of several values (the
/// payment queue's rail picker sat in the same merged row).
class NamedTapTargetGuideline extends AccessibilityGuideline {
  const NamedTapTargetGuideline();

  @override
  String get description =>
      'Every tappable node carries its own label, and every labelled button '
      'node carries its own tap action';

  @override
  FutureOr<Evaluation> evaluate(WidgetTester tester) {
    var result = const Evaluation.pass();
    for (final view in tester.binding.renderViews) {
      result += _traverse(view.owner!.semanticsOwner!.rootSemanticsNode!);
    }
    return result + _excludedToggles();
  }

  /// The toggle check described on the class.
  Evaluation _excludedToggles() {
    var result = const Evaluation.pass();
    final toggles = find.byWidgetPredicate(
      (w) => w is Checkbox || w is Switch || w is Radio || w is DropdownButton,
    );
    for (final element in toggles.evaluate()) {
      final control = element.widget;
      Element? excluder;
      element.visitAncestorElements((ancestor) {
        final w = ancestor.widget;
        if ((w is Semantics && w.excludeSemantics) ||
            (w is ExcludeSemantics && w.excluding)) {
          excluder = ancestor;
          return false;
        }
        return true;
      });
      final dropping = excluder;
      // Not dropped: the control is its own node, and the checks above see
      // it like any other.
      if (dropping == null) continue;

      final name = control.runtimeType;
      // A choice of several values has no state a row could carry for it.
      if (control is DropdownButton) {
        result += Evaluation.fail(
          '$name is hidden from screen readers by an ancestor '
          '${dropping.widget.runtimeType} that drops its semantics; no row '
          'can stand in for a picker. Move it outside the merged node.',
        );
        continue;
      }
      final node = _landingNode(dropping.renderObject);
      if (node == null) {
        result += Evaluation.fail(
          '$name under ${dropping.widget.runtimeType}: its semantics are '
          'dropped and no node stands in for it.',
        );
        continue;
      }
      final data = node.getSemanticsData();
      final flags = data.flagsCollection;
      final statesIt =
          flags.isChecked != ui.CheckedState.none ||
          flags.isToggled != ui.Tristate.none;
      final enabled = switch (control) {
        Checkbox(:final onChanged) => onChanged != null,
        Switch(:final onChanged) => onChanged != null,
        Radio(:final enabled) => enabled ?? true,
        _ => true,
      };
      final tappable = data.hasAction(ui.SemanticsAction.tap);
      if (!statesIt || (enabled && !tappable)) {
        result += Evaluation.fail(
          '$name is hidden from screen readers by an ancestor that drops its '
          'semantics, and the node read in its place ("${data.label}") '
          '${statesIt ? '' : 'exposes no checked / toggled state'}'
          '${!statesIt && enabled && !tappable ? ' and ' : ''}'
          '${enabled && !tappable ? 'carries no tap action' : ''}. '
          'Give that Semantics `checked:` (or `toggled:`) and `onTap:`, as '
          'InvoiceListTile does.',
        );
      }
    }
    return result;
  }

  /// The node a screen reader lands on for [render]'s subtree: the nearest
  /// render object at or above it that owns a semantics node, lifted past
  /// nodes merged into their parent. `null` with semantics off.
  static SemanticsNode? _landingNode(RenderObject? render) {
    RenderObject? current = render;
    while (current != null && current.debugSemantics == null) {
      current = current.parent;
    }
    var node = current?.debugSemantics;
    while (node != null && node.isMergedIntoParent) {
      node = node.parent;
    }
    return node;
  }

  Evaluation _traverse(SemanticsNode node) {
    var result = const Evaluation.pass();
    node.visitChildren((child) {
      result += _traverse(child);
      return true;
    });
    if (node.isMergedIntoParent ||
        node.isInvisible ||
        node.flagsCollection.isHidden ||
        node.flagsCollection.isTextField) {
      return result;
    }
    final data = node.getSemanticsData();
    final label = data.label.trim();
    final tappable =
        data.hasAction(ui.SemanticsAction.tap) ||
        data.hasAction(ui.SemanticsAction.longPress);
    if (tappable && label.isEmpty) {
      result += Evaluation.fail(
        '$node: tappable node has no semantic label'
        '${data.tooltip.isEmpty ? '' : ' (only the tooltip "${data.tooltip}")'}'
        '. Use LabelledIconButton.',
      );
    }
    final disabled = data.flagsCollection.isEnabled == ui.Tristate.isFalse;
    if (data.flagsCollection.isButton &&
        label.isNotEmpty &&
        !disabled &&
        !data.hasAction(ui.SemanticsAction.tap)) {
      result += Evaluation.fail(
        '$node: button "$label" has no tap action, so the label sits on a '
        'node that does nothing (a Semantics wrapper around the real '
        'button). Use LabelledIconButton.',
      );
    }
    if (label.isNotEmpty && label == data.tooltip.trim()) {
      result += Evaluation.fail(
        '$node: label and tooltip are both "$label"; VoiceOver reads '
        'label + tooltip, so it is announced twice. Use LabelledIconButton.',
      );
    }
    return result;
  }
}

/// The instance the a11y suite checks with `meetsGuideline`.
const AccessibilityGuideline namedTapTargetGuideline =
    NamedTapTargetGuideline();
