"""The operator-only `restricted` block in audit details (#614 Phase 3,
decisions §703): no workspace reader returns it, and no writer can store user
input under its key. DB-free."""

from __future__ import annotations

import inspect
import re
from pathlib import Path
from types import SimpleNamespace

from app.models.workflow import AuditLog
from app.schemas.audit import AuditExportEntry, tenant_visible_details
from app.schemas.workflow import AuditLogEntryResponse
from app.services.user_audit import restricted

APP = Path(__file__).resolve().parent.parent / "app"

#: Where an audit row's raw `details` may be passed on: the operator's WORM
#: shipping, the signature check (reads, returns nothing of it), the summary
#: prompt, which is built from already-sanitised export entries, and the batch
#: writer, whose `event` is an `AuditEvent` on its way INTO the table or the
#: queue, never an `AuditLog` row read back.
RAW_DETAILS_ALLOWED = {
    "api/audit.py",  # check_approval_row(details=row.details): a check, not a response
    "services/audit_dispatch.py",  # dispatch_audit_batch(details=event.details): a write
    "services/audit_log_shipper.py",
    "services/audit_shipping/base.py",
    "services/audit_summary.py",  # `e` is an AuditExportEntry (sanitised)
}

_RAW = re.compile(
    r"""(details\s*=\s*[a-z_]+\.details\b|["']details["']\s*:\s*[a-z_]+\.details\b)"""
)


def test_no_response_returns_raw_audit_details():
    """A new reader that hands `AuditLog.details` to a response without
    `tenant_visible_details` fails here."""
    offenders = []
    for src in APP.rglob("*.py"):
        rel = str(src.relative_to(APP))
        if rel in RAW_DETAILS_ALLOWED:
            continue
        for n, line in enumerate(src.read_text().splitlines(), 1):
            if _RAW.search(line) and "tenant_visible_details" not in line:
                offenders.append(f"{rel}:{n}")
    assert offenders == [], offenders
    for model in (AuditExportEntry, AuditLogEntryResponse):
        assert "tenant_visible_details(" in inspect.getsource(model.from_db)


def test_the_readers_drop_the_restricted_block():
    row = SimpleNamespace(
        id="1",
        correlation_id=None,
        actor_id=None,
        action="user.invited",
        entity_type="auth",
        entity_id=None,
        details={"email": "x@example.test", **restricted(account="existing")},
        created_at=None,
    )
    for model in (AuditExportEntry, AuditLogEntryResponse):
        assert model.from_db(row).details == {"email": "x@example.test"}
    assert tenant_visible_details(None) is None


def test_no_writer_can_store_user_input_under_the_restricted_key():
    ok = AuditLog(action="user.invited", details={**restricted(account="new")})
    assert ok.details == {"restricted": {"account": "new"}}
    # Set in either order, the guard sees both.
    ok2 = AuditLog(details={**restricted(account="existing")}, action="user.deleted")
    assert ok2.details["restricted"] == {"account": "existing"}
    for action, details in (
        ("vendor.updated", {"restricted": {"account": "new"}}),  # not an action that writes it
        ("user.invited", {"restricted": {"account": "x", "note": "<b>"}}),  # not its shape
        ("user.invited", {"restricted": "free text"}),
        ("user.updated", {"restricted": {"account": "new", "evil": True}}),
    ):
        row = AuditLog(action=action, details={"kept": 1, **details})
        assert row.details == {"kept": 1}, (action, details)
