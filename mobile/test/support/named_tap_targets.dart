import 'dart:async';
import 'dart:ui' as ui;

import 'package:flutter/rendering.dart';
import 'package:flutter_test/flutter_test.dart';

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
    return result;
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
