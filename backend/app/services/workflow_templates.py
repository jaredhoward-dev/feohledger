"""Pre-built workflow templates for the no-code builder.

Static, in-code (local-first — no DB, no network). Each template is a plain
dict matching the ``WorkflowTemplate`` schema shape:
``{key, name, description, category, steps_config}`` where ``steps_config`` is
the canonical ``{"steps": [ <step>, ... ]}`` envelope.

``POST /api/workflows/from-template`` clones a template's ``steps_config`` into
a fresh, inactive ``WorkflowDefinition``.
"""

from __future__ import annotations

# NOTE: keep step `number`s 1-based and contiguous within each template. An
# invoice follows ONE approval step, so several approvals are levels of its chain
# or its CFO amount, never a second step (decisions §944). Only steps the engine
# runs: no condition, webhook, email or delay (§990).

_TEMPLATES: list[dict] = [
    {
        "key": "simple_approval",
        "name": "Simple approval",
        "description": (
            "Extract the invoice, route it to a single manager approval, then "
            "export to the ERP. The starting point for most teams."
        ),
        "category": "standard",
        "steps_config": {
            "steps": [
                {
                    "number": 1,
                    "type": "extraction",
                    "name": "Data extraction",
                    "enabled": True,
                    "config": {
                        "auto_approve_enabled": False,
                        "auto_approve_threshold": 0.95,
                    },
                },
                {
                    "number": 2,
                    "type": "approval",
                    "name": "Manager approval",
                    "enabled": True,
                    "config": {"required": True, "approver_strategy": "manual"},
                },
                {
                    "number": 3,
                    "type": "erp_export",
                    "name": "Send to accounting system",
                    "enabled": True,
                    "config": {"export_format": "json", "auto_send_on_approval": True},
                },
            ]
        },
    },
    {
        "key": "high_value_cfo_routing",
        "name": "High-value CFO routing",
        "description": (
            "Every invoice needs one approval, and one above 10,000 in your "
            "reporting currency needs it from someone with the CFO role."
        ),
        "category": "routing",
        "steps_config": {
            "steps": [
                {
                    "number": 1,
                    "type": "extraction",
                    "name": "Data extraction",
                    "enabled": True,
                    "config": {
                        "auto_approve_enabled": False,
                        "auto_approve_threshold": 0.95,
                    },
                },
                {
                    "number": 2,
                    "type": "approval",
                    "name": "Manager or CFO approval",
                    "enabled": True,
                    # The amount the approval itself enforces, not a second
                    # step behind a condition: only one step is read.
                    "config": {
                        "required": True,
                        "approver_strategy": "manual",
                        "require_cfo_above": "10000",
                    },
                },
                {
                    "number": 3,
                    "type": "erp_export",
                    "name": "Send to accounting system",
                    "enabled": True,
                    "config": {"export_format": "json", "auto_send_on_approval": True},
                },
            ]
        },
    },
    {
        "key": "parallel_approvers",
        "name": "Two approvers",
        "description": (
            "Two different people sign off every invoice, finance first and then "
            "the department head. Name who may sign each level before you switch "
            "it on: until then anyone who can approve invoices may."
        ),
        "category": "approval",
        "steps_config": {
            "steps": [
                {
                    "number": 1,
                    "type": "extraction",
                    "name": "Data extraction",
                    "enabled": True,
                    "config": {
                        "auto_approve_enabled": False,
                        "auto_approve_threshold": 0.95,
                    },
                },
                {
                    "number": 2,
                    "type": "approval",
                    "name": "Dual approval",
                    "enabled": True,
                    "config": {
                        "required": True,
                        "approver_strategy": "chain",
                        "approval_chain": [
                            {"name": "Finance", "approver_ids": []},
                            {"name": "Department head", "approver_ids": []},
                        ],
                    },
                },
                {
                    "number": 3,
                    "type": "erp_export",
                    "name": "Send to accounting system",
                    "enabled": True,
                    "config": {"export_format": "json", "auto_send_on_approval": True},
                },
            ]
        },
    },
    {
        "key": "auto_approve_small",
        "name": "Auto-approve small invoices",
        "description": (
            "An invoice under 500 in your reporting currency is approved without a "
            "person, unless a check holds it. A larger one needs a manager's approval."
        ),
        "category": "automation",
        "steps_config": {
            "steps": [
                {
                    "number": 1,
                    "type": "extraction",
                    "name": "Data extraction",
                    "enabled": True,
                    "config": {
                        "auto_approve_enabled": False,
                        "auto_approve_threshold": 0.95,
                    },
                },
                {
                    "number": 2,
                    "type": "approval",
                    "name": "Manager approval",
                    "enabled": True,
                    # The approval step's own limit. A condition in front of it
                    # is read by nothing (decisions §990).
                    "config": {
                        "required": True,
                        "approver_strategy": "manual",
                        "auto_approve_below": "500",
                    },
                },
                {
                    "number": 3,
                    "type": "erp_export",
                    "name": "Send to accounting system",
                    "enabled": True,
                    "config": {"export_format": "json", "auto_send_on_approval": True},
                },
            ]
        },
    },
]

_BY_KEY: dict[str, dict] = {t["key"]: t for t in _TEMPLATES}


def list_templates() -> list[dict]:
    """Return all pre-built templates (defensive deep-ish copy of the list)."""
    return [dict(t) for t in _TEMPLATES]


def get_template(key: str) -> dict | None:
    """Return one template by key, or ``None`` if unknown."""
    return _BY_KEY.get(key)
