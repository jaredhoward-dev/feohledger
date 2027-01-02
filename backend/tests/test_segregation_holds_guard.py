"""Drift guards for ``services/segregation_holds`` (``docs/decisions.md`` §754).
No database.

A delete or an erasure is refused while an open record rests on the person's
account id. That only holds if the module knows about EVERY set a
segregation-of-duties rule compares an id against. Three inverted pins, each
derived from the running code so that an addition fails here until someone
decides what it means for the hold:

* every person-naming column of a tenant table is classified: read by the
  hold, or not part of any such rule. A reference that stands on a live row
  and is stamped onto what the row produces next (a recurring template, an
  intake request) is read by the hold for as long as the row is live
  (``docs/decisions.md`` §767);
* every segregation refusal code under ``app/`` is mapped to the kind of hold
  that covers the set behind it;
* every owner function the module says it consults exists and is called.

Plus the definition of an open invoice, pinned against the state machine.
"""

from __future__ import annotations

import importlib
import re
from pathlib import Path

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

from app.models.invoice_status import SETTLED_STATUSES, InvoiceStatus
from app.services import segregation_holds as holds
from app.services.workflow_engine import VALID_TRANSITIONS

APP = Path(__file__).resolve().parent.parent / "app"

#: Read by the hold, through the owner named in ``segregation_holds.CONSULTED``.
HELD = "held"
#: Names a person (or is not a person at all) and no rule compares it with an
#: actor to refuse or withhold anything.
NOT_A_SET = "not_a_set"

CLASSIFIED: dict[tuple[str, str], tuple[str, str]] = {
    # --- invoices and what is billed against them
    ("invoices", "uploaded_by_id"): (HELD, holds.KIND_OPEN_INVOICES),
    ("invoices", "segregation_actor_ids"): (HELD, holds.KIND_OPEN_INVOICES),
    ("invoices", "approved_by_user_id"): (HELD, holds.KIND_OPEN_INVOICES),
    ("invoices", "assigned_to_id"): (HELD, holds.KIND_OPEN_APPROVALS),
    ("invoices", "split_po_ids"): (NOT_A_SET, "purchase orders, not people"),
    ("goods_receipts", "recorded_by_user_id"): (HELD, holds.KIND_OPEN_RECEIVING),
    ("quality_inspections", "recorded_by_user_id"): (HELD, holds.KIND_OPEN_QUALITY_INSPECTIONS),
    ("workflow_steps", "assigned_to"): (HELD, holds.KIND_OPEN_APPROVAL_STEPS),
    ("workflow_steps", "original_assigned_to"): (
        HELD,
        holds.KIND_OPEN_APPROVAL_STEPS,
    ),
    # --- the exception queue
    ("exceptions", "raised_by_user_id"): (HELD, holds.KIND_OPEN_EXCEPTIONS),
    ("exceptions", "decided_by_user_id"): (HELD, holds.KIND_OPEN_INVOICES),
    ("exceptions", "assigned_to_user_id"): (NOT_A_SET, "routing; anyone else may decide the row"),
    # --- payment runs
    ("payment_runs", "initiated_by"): (HELD, holds.KIND_OPEN_PAYMENT_RUNS),
    ("payment_runs", "cfo_approved_by"): (NOT_A_SET, "recorded, never compared"),
    ("payments", "payee_vendor_id"): (NOT_A_SET, "a vendor"),
    ("payments", "usd_reported_by_user_id"): (NOT_A_SET, "recorded, never compared"),
    # --- expenses
    ("expense_reports", "employee_user_id"): (HELD, holds.KIND_OPEN_EXPENSES),
    ("expense_reports", "approved_by"): (NOT_A_SET, "recorded, never compared"),
    ("expenses", "created_by_user_id"): (HELD, holds.KIND_OPEN_EXPENSES),
    ("expense_preapprovals", "requester_user_id"): (
        HELD,
        holds.KIND_OPEN_EXPENSE_PREAPPROVALS,
    ),
    ("expense_preapprovals", "decided_by"): (NOT_A_SET, "recorded, never compared"),
    # --- procurement
    ("purchase_requisitions", "requester_user_id"): (HELD, holds.KIND_OPEN_REQUISITIONS),
    ("purchase_requisitions", "material_editor_ids"): (HELD, holds.KIND_OPEN_REQUISITIONS),
    ("purchase_requisitions", "approved_by"): (NOT_A_SET, "recorded, never compared"),
    # Carried onto the requisition an intake is converted to: held while the
    # intake can still be converted.
    ("intake_requests", "requester_user_id"): (HELD, holds.KIND_OPEN_INTAKE_REQUESTS),
    ("intake_requests", "material_editor_ids"): (HELD, holds.KIND_OPEN_INTAKE_REQUESTS),
    ("punchout_sessions", "requested_by_user_id"): (NOT_A_SET, "recorded, never compared"),
    # --- vendors
    ("vendor_change_requests", "requested_by_user_id"): (HELD, holds.KIND_OPEN_VENDOR_CHANGES),
    ("vendor_change_requests", "requester_provisioned_by_user_id"): (
        HELD,
        holds.KIND_OPEN_VENDOR_CHANGES,
    ),
    ("vendor_change_requests", "reviewed_by_user_id"): (HELD, holds.KIND_OPEN_VENDOR_CHANGES),
    ("vendor_change_requests", "requested_by_vendor_user_id"): (
        NOT_A_SET,
        "a supplier-portal login, not an employee account",
    ),
    ("sanctions_checks", "screened_vendor_id"): (NOT_A_SET, "a vendor"),
    ("vendor_change_requests", "applied_to_vendor_id"): (NOT_A_SET, "a vendor"),
    ("vendor_change_requests", "raised_for_vendor_id"): (NOT_A_SET, "a vendor"),
    ("vendor_users", "provisioned_by_user_id"): (HELD, holds.KIND_OPEN_PORTAL_LOGINS),
    ("vendors", "onboarded_by_user_id"): (HELD, holds.KIND_OPEN_VENDOR_REVIEWS),
    ("vendors", "merged_by_user_id"): (NOT_A_SET, "recorded, never compared"),
    ("vendors", "kyc_verified_by"): (NOT_A_SET, "recorded, never compared"),
    ("vendors", "merged_into_vendor_id"): (NOT_A_SET, "a vendor"),
    ("vendors", "screening_adjudication_id"): (NOT_A_SET, "an adjudication row"),
    ("sanctions_adjudications", "adjudicated_by_user_id"): (HELD, holds.KIND_OPEN_VENDOR_REVIEWS),
    ("sanctions_adjudications", "revoked_by_user_id"): (NOT_A_SET, "revoking only tightens"),
    # --- recurring invoices
    # Stamped onto each invoice the template generates: held while the
    # template can still generate.
    ("recurring_invoice_templates", "created_by_user_id"): (HELD, holds.KIND_RECURRING_TEMPLATES),
    ("recurring_invoice_templates", "material_editor_ids"): (
        HELD,
        holds.KIND_RECURRING_TEMPLATES,
    ),
    # --- records and history: nobody is refused against these
    ("audit_log", "actor_id"): (NOT_A_SET, "history"),
    ("audit_log", "entity_id"): (NOT_A_SET, "history"),
    ("data_subject_requests", "subject_id"): (NOT_A_SET, "the privacy request history"),
    ("data_subject_requests", "requested_by"): (NOT_A_SET, "the privacy request history"),
    ("data_subject_requests", "extended_by"): (NOT_A_SET, "the privacy request history"),
    ("notifications", "recipient_user_id"): (NOT_A_SET, "deleted by the erasure"),
    ("notifications", "entity_id"): (NOT_A_SET, "the record a notification is about"),
    ("assistant_conversations", "user_id"): (NOT_A_SET, "whose conversation it is"),
    ("supplier_chat_messages", "author_user_id"): (NOT_A_SET, "authorship"),
    ("supplier_chat_threads", "resolved_by"): (NOT_A_SET, "recorded, never compared"),
    ("bank_statements", "imported_by"): (NOT_A_SET, "recorded, never compared"),
    ("commerce_sku_mappings", "created_by_user_id"): (NOT_A_SET, "recorded, never compared"),
    ("scheduled_reports", "created_by"): (NOT_A_SET, "recorded, never compared"),
    ("report_definitions", "created_by_user_id"): (NOT_A_SET, "ownership of a saved report"),
    ("tax_1099_filings", "submitted_by"): (NOT_A_SET, "recorded, never compared"),
    ("tax_1099_filed_forms", "vendor_id"): (NOT_A_SET, "the vendor a 1099 was sent for"),
    ("cash_plans", "created_by_user_id"): (NOT_A_SET, "recorded, never compared"),
    ("cash_plans", "selected_offer_ids"): (NOT_A_SET, "discount offers"),
    ("cash_plans", "unretimed_offer_ids"): (NOT_A_SET, "discount offers"),
    ("gl_accounts", "erp_link_confirmed_by"): (NOT_A_SET, "recorded, never compared"),
    ("gl_account_erp_links", "erp_link_confirmed_by"): (NOT_A_SET, "recorded, never compared"),
    ("workflow_suggestions", "dismissed_by"): (NOT_A_SET, "recorded, never compared"),
    ("workflow_suggestions", "vendor_id"): (NOT_A_SET, "a vendor"),
    ("workflow_versions", "created_by"): (NOT_A_SET, "recorded, never compared"),
    ("contracts", "owner_user_id"): (NOT_A_SET, "who looks after a contract"),
    ("positive_pay_files", "generated_by"): (NOT_A_SET, "recorded, never compared"),
    ("vendor_statement_reconciliations", "created_by"): (NOT_A_SET, "recorded, never compared"),
    ("vendor_statement_recon_lines", "resolved_by"): (NOT_A_SET, "recorded, never compared"),
    ("discount_offers", "accepted_by"): (NOT_A_SET, "recorded, never compared"),
    ("peppol_transmissions", "invoice_deleted_by_id"): (NOT_A_SET, "recorded, never compared"),
    ("peppol_transmissions", "deleted_invoice_id"): (NOT_A_SET, "an invoice"),
    ("virtual_cards", "invoice_deleted_by_id"): (NOT_A_SET, "recorded, never compared"),
    ("virtual_cards", "deleted_invoice_id"): (NOT_A_SET, "an invoice"),
    ("vendor_user_legal_acceptances", "vendor_user_id"): (NOT_A_SET, "a supplier-portal login"),
    ("extraction_usage", "invoice_id"): (NOT_A_SET, "an invoice"),
    ("extraction_jobs", "actor_id"): (
        NOT_A_SET,
        "who asked for a read not finished yet; the rules read the invoice's own columns",
    ),
    ("extraction_jobs", "lease_token"): (NOT_A_SET, "a worker's claim"),
    ("intl_tax_records", "invoice_id"): (NOT_A_SET, "an invoice"),
    ("processed_webhook_events", "invoice_id"): (NOT_A_SET, "an invoice"),
    ("pending_object_deletions", "owner_id"): (NOT_A_SET, "the record a stored object belonged to"),
}


def _person_naming_columns() -> set[tuple[str, str]]:
    """Every column of a tenant table that can hold an account id without a
    foreign key saying what it points at: a bare UUID, or a JSON list named
    ``*_ids``. (Control-plane ids are never foreign keys in a tenant
    database.)"""
    import app.main  # noqa: F401 - wires every model into Base.metadata
    from app.models import Base
    from app.services.tenant_provisioning import CONTROL_TABLES

    found: set[tuple[str, str]] = set()
    for table in Base.metadata.sorted_tables:
        if table.name in CONTROL_TABLES:
            continue
        for column in table.columns:
            if column.primary_key or column.foreign_keys:
                continue
            if column.name in ("organization_id", "correlation_id"):
                continue
            if isinstance(column.type, sa.UUID) or (
                isinstance(column.type, JSONB) and column.name.endswith("_ids")
            ):
                found.add((table.name, column.name))
    return found


def test_every_person_naming_tenant_column_is_classified():
    found = _person_naming_columns()
    unclassified = sorted(found - set(CLASSIFIED))
    assert not unclassified, (
        "New column(s) that can name a person. If a rule compares it with an actor to "
        "refuse or withhold something, services/segregation_holds must read it through "
        f"that rule's own function; then classify it here: {unclassified}"
    )
    gone = sorted(set(CLASSIFIED) - found)
    assert not gone, f"Classified but no longer a column: {gone}"
    for (table, column), (category, note) in CLASSIFIED.items():
        assert category in (HELD, NOT_A_SET), (table, column)
        assert note, (table, column)
        if category == HELD:
            assert note in holds.KINDS, (table, column, note)


#: Refusal code -> the kind of hold covering the set that refusal compares, or
#: why none is needed.
REFUSAL_CODES: dict[str, str] = {
    "approval_segregation": holds.KIND_OPEN_INVOICES,
    "approval_segregation_receiver": holds.KIND_OPEN_RECEIVING,
    "approval_segregation_inspector": holds.KIND_OPEN_QUALITY_INSPECTIONS,
    "approval_chain_segregation_conflict": holds.KIND_OPEN_INVOICES,
    "segregation_raiser": holds.KIND_OPEN_EXCEPTIONS,
    "segregation_implicated": holds.KIND_OPEN_INVOICES,
    "segregation_approver": holds.KIND_OPEN_INVOICES,
    "payment_run_segregation": holds.KIND_OPEN_PAYMENT_RUNS,
    # Recording an invoice as paid outside the system reads the invoice's own
    # implicated set.
    "external_payment_segregation": holds.KIND_OPEN_INVOICES,
    # Not a refusal: why extraction did not auto-approve (the same set again).
    "segregation_actors": holds.KIND_OPEN_INVOICES,
    # Not a refusal either: the key the exception queue's opt-out is reviewed
    # under (`services/control_review`, decisions §948).
    "exception_segregation": holds.KIND_OPEN_EXCEPTIONS,
    "run_segregation": holds.KIND_OPEN_PAYMENT_RUNS,
    "requisition_approval_segregation": holds.KIND_OPEN_REQUISITIONS,
    "expense_report_approval_segregation": holds.KIND_OPEN_EXPENSES,
    "expense_preapproval_segregation": holds.KIND_OPEN_EXPENSE_PREAPPROVALS,
    "sanctions_adjudication_segregation": holds.KIND_OPEN_VENDOR_REVIEWS,
    "vendor_unblock_adjudicator": holds.KIND_OPEN_VENDOR_REVIEWS,
    "vendor_change_self_requested": holds.KIND_OPEN_VENDOR_CHANGES,
    "vendor_change_self_provisioned": holds.KIND_OPEN_VENDOR_CHANGES,
}

_CODE = re.compile(
    r'^\s*[A-Z][A-Z0-9_]* = "([a-z0-9_]*(?:segregation|adjudicator)[a-z0-9_]*)"', re.M
)


def test_every_segregation_refusal_code_is_covered_by_a_hold():
    found: set[str] = set()
    for path in APP.rglob("*.py"):
        found |= set(_CODE.findall(path.read_text()))
    assert found, "the scan found no segregation refusal code at all"
    unmapped = sorted(found - set(REFUSAL_CODES))
    assert not unmapped, (
        "New segregation refusal code(s). The set each compares must be read by "
        f"services/segregation_holds, then mapped here: {unmapped}"
    )
    for code, kind in REFUSAL_CODES.items():
        assert kind in holds.KINDS, code


def test_every_owner_the_module_names_exists_and_is_called():
    source = Path(holds.__file__).read_text()
    for entry in holds.CONSULTED:
        module_name, attribute = entry.split(":")
        module = importlib.import_module(f"app.{module_name}")
        assert callable(getattr(module, attribute)), entry
        assert re.search(rf"\b{attribute}\(", source), f"{entry} is listed but never called"


def test_an_open_invoice_is_every_status_that_is_not_settled():
    live = holds.LIVE_INVOICE_STATUSES
    assert live == frozenset(InvoiceStatus) - frozenset(SETTLED_STATUSES)

    def reaches_paid(start: InvoiceStatus) -> bool:
        seen, todo = set(), [start]
        while todo:
            state = todo.pop()
            if state in seen:
                continue
            seen.add(state)
            todo.extend(VALID_TRANSITIONS.get(state, ()))
        return InvoiceStatus.paid in seen - {start} or start == InvoiceStatus.paid

    # A payment is still reachable from every open status, so each must hold.
    assert all(reaches_paid(status) for status in live)
    # The one way a settled invoice becomes open again is the void of a paid
    # one (`paid -> approved`). It is the corner docs/known-issues.md records;
    # a second edge out of a settled status must be looked at before it lands.
    back_in = {
        (settled, target)
        for settled in SETTLED_STATUSES
        for target in VALID_TRANSITIONS.get(settled, ())
        if target in live
    }
    assert back_in == {(InvoiceStatus.paid, InvoiceStatus.approved)}
    # A seat can strand an invoice only before an approval has stuck.
    assert holds.AWAITING_APPROVAL_STATUSES == {
        InvoiceStatus.new,
        InvoiceStatus.pending,
        InvoiceStatus.ready_for_review,
        InvoiceStatus.rejected,
        InvoiceStatus.failed,
    }
