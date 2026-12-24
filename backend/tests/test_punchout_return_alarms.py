"""Every reason a punch-out return is dropped for has a CloudWatch metric
(docs/decisions.md §935, infra/punchout_returns.tf).

The route logs ``punchout_return_dropped reason=<code>`` and Terraform counts
that line, one metric filter per code. A code added on one side only, or a
reworded line, would leave the drop uncounted with every other check green.
No database: this reads the code's own set and the Terraform source. The
filters, thresholds and alarm wiring are pinned by
infra/tests/guardrails.tftest.hcl.
"""

from __future__ import annotations

import re
from pathlib import Path

from app.api.catalogs import RETURN_DROP_REASONS, RETURN_DROPPED_LOG

PUNCHOUT_TF = Path(__file__).resolve().parents[2] / "infra" / "punchout_returns.tf"


def _terraform_reasons() -> list[str]:
    block = re.search(
        r"^  punchout_drop_reasons = \{\n(.*?)^  \}\n", PUNCHOUT_TF.read_text(), re.S | re.M
    )
    assert block, "infra/punchout_returns.tf has no punchout_drop_reasons map"
    return re.findall(r"^    (\w+) = \{$", block.group(1), re.M)


def test_every_drop_reason_has_a_metric_and_no_metric_is_stale() -> None:
    assert sorted(_terraform_reasons()) == sorted(RETURN_DROP_REASONS), (
        "RETURN_DROP_REASONS (app/api/catalogs.py) and punchout_drop_reasons "
        "(infra/punchout_returns.tf) must list the same codes. For a new code, decide "
        "there whether it alarms: can someone without the signing secret cause it?"
    )


def test_the_filters_match_the_line_the_route_writes() -> None:
    [pattern] = re.findall(r'^  pattern\s*=\s*"\\"(.+)\\""$', PUNCHOUT_TF.read_text(), re.M)
    assert pattern.replace("${each.key}", "%s") == RETURN_DROPPED_LOG


def test_no_reason_is_counted_as_another() -> None:
    """A quoted filter term matches a substring, so a code that starts with
    another would add to both metrics."""
    overlaps = [
        (a, b) for a in RETURN_DROP_REASONS for b in RETURN_DROP_REASONS if a != b and b in a
    ]
    assert overlaps == []
