"""A loop that sends one audit row at a time has to say why (decisions §1009).

With ``FEOH_AUDIT_MODE=lambda`` every ``dispatch_audit`` is a lookup of the
workspace's database on the control plane and a queue round trip, made inside
the caller's transaction. Many rows of one workspace in one transaction go
through ``dispatch_audit_batch`` (decisions §966). A loop that keeps the single
send is declared below, under the reason it does.

The scan reads the source: a single send inside a ``for`` / ``while`` /
comprehension, and a call there of a function of the SAME module that makes a
single send itself. A helper in another module, or one two calls away, is not
seen. A loop is named by its file, the function it is in, and what it calls.
"""

from __future__ import annotations

import ast
import functools
from pathlib import Path

APP = Path(__file__).resolve().parents[1] / "app"

SINGLE_SENDS = {"dispatch_audit", "dispatch_auth_audit", "queue_auth_audit"}

_LOOPS = (
    ast.For,
    ast.AsyncFor,
    ast.While,
    ast.ListComp,
    ast.SetComp,
    ast.DictComp,
    ast.GeneratorExp,
)
_FUNCTIONS = (ast.FunctionDef, ast.AsyncFunctionDef)

#: Each turn of the loop commits its own row's change, so its audit row has to
#: go in that turn: held back for a batch, it would leave the transaction it
#: belongs to.
OWN_TRANSACTION = {
    "api/cards.py::generate_cards::_mint_one_locked",
    "api/contracts.py::bulk_contract_status::_transition",
    "api/payments.py::_dispatch_run_payments::dispatch_audit",
    "services/approval_escalation.py::_escalate_tenant::dispatch_audit",
    "services/contract_renewal.py::_sweep_tenant::dispatch_audit",
    "services/discount_auto_trigger.py::_sweep_tenant::dispatch_audit",
    "services/erp_payment_writeback.py::resume_pending_voids::void_written_payment",
    "services/payment_reconciler.py::_reconcile_tenant::_audit_reconcile_transition",
    "services/recurring_invoices.py::_sweep_tenant::_handle_non_generatable",
    "services/recurring_invoices.py::_sweep_tenant::generate_one",
}

#: The loop closes cards at the card provider, which no rollback undoes. Its
#: rows are sent as it goes, so a failure on a later turn cannot keep back the
#: rows of the cards already closed.
OUTSIDE_CALL_PER_ROW = {
    "api/vendors.py::bulk_vendor_status::dispatch_audit",
    "services/merged_vendor_screen.py::hold_canonical::dispatch_audit",
    "services/vendor_card_revocation.py::revoke_vendor_cards::dispatch_audit",
}

#: The loop goes over workspaces; a batch is one workspace's.
ONE_WORKSPACE_PER_TURN = {
    "api/auth.py::_revoke_other_account_sessions::dispatch_auth_audit",
    "api/partner.py::resend_child_owner_invitation::dispatch_auth_audit",
    "api/partner.py::resend_partner_invitation::dispatch_auth_audit",
    "api/workspace_lookup.py::_email_workspace_address::dispatch_auth_audit",
    "services/approval_escalation.py::escalate_once::_escalate_tenant",
    "services/contract_renewal.py::notify_renewals_once::_sweep_tenant",
    "services/discount_auto_trigger.py::run_auto_trigger_once::_sweep_tenant",
    "services/erasure_deferral_sweep.py::close_answered_deferrals_once::close_in_tenant",
    "services/retention_sweep.py::run_retention_once::sweep_tenant",
}

#: Not a loop over rows: it tries again, or looks for the one that applies, and
#: sends at most one row before it returns.
SENDS_ONE_ROW = {
    "api/admin.py::_add_reserved::_create_new_account",
    "api/admin.py::_add_reserved::_invite_existing_account",
    "api/auth_saml.py::saml_acs::_refuse",
    "api/bank_reconciliation.py::upload_statement::dispatch_audit",
    "api/cards.py::card_webhook::_apply_card_delivery",
    "services/erp.py::send_to_erp_internal::_record_post_after_lost_claim",
    "services/extraction.py::run_extraction::_leave_paid_invoice_unread",
}

#: A handful of rows at most: one invoice's captured discounts, one vendor's
#: active clearances, one person's roles or pending requests, one workspace's
#: subscriptions the provider knows and we do not.
FEW_ROWS = {
    "api/payments.py::void_payment::dispatch_audit",
    "api/privacy.py::_erase_and_record::dispatch_audit",
    "services/billing/unrecorded_subscriptions.py::_sync_record::_audit",
    "services/erasure_deferral_sweep.py::close_in_tenant::dispatch_audit",
    "services/discount_opportunities.py::_capture_discount_offers_in_savepoint::dispatch_audit",
    "services/sanctions_adjudication.py::revoke::dispatch_audit",
    "services/scim_groups.py::reconcile_user_roles::dispatch_auth_audit",
}

#: Can be long, in one workspace and one transaction: these belong on
#: ``dispatch_audit_batch`` and are not there yet (``docs/followups.md``).
#: Take a line out when its loop moves; do not add one.
NOT_MOVED_YET = {
    "api/cash_flow.py::capture_discounts_from_plan::dispatch_audit",
    "api/expenses.py::bulk_gl_code::dispatch_audit",
    "api/invoices.py::bulk_delete::_audit_invoice_deleted",
    "api/payments.py::retry_failed_payments::dispatch_audit",
    "api/payments.py::verify_run_nacha::dispatch_audit",
    "api/workflow_definitions.py::bulk_delete_workflows::_audit_workflow_deleted",
    "services/commerce_sync.py::plan_receipt::_audit",
    "services/gl_recode.py::bulk_recode_gl::dispatch_audit",
    "services/payment_runs.py::create_payment_run_for_invoices::audit_applied_discount",
    # `dispatch_auth_audit` has no batch form, and swallows a failed write.
    "services/scim_groups.py::reconcile_members::reconcile_user_roles",
    "services/vendor_sync.py::_apply_linked_page::_audit_synced",
    "services/vendor_sync.py::sync_vendors_from_erp::_audit_synced",
}

_GROUPS = (
    OWN_TRANSACTION,
    OUTSIDE_CALL_PER_ROW,
    ONE_WORKSPACE_PER_TURN,
    SENDS_ONE_ROW,
    FEW_ROWS,
    NOT_MOVED_YET,
)


def _called(call: ast.Call) -> str:
    func = call.func
    return func.id if isinstance(func, ast.Name) else getattr(func, "attr", "")


def _calls(tree: ast.AST) -> list[tuple[str | None, str, bool]]:
    """``(function it is in, what it calls, whether in a loop there)``."""
    found: list[tuple[str | None, str, bool]] = []

    def walk(node: ast.AST, function: str | None, looped: bool) -> None:
        for child in ast.iter_child_nodes(node):
            inside, in_loop = function, looped
            if isinstance(child, _FUNCTIONS):
                inside, in_loop = child.name, False
            elif isinstance(child, _LOOPS):
                in_loop = True
            if isinstance(child, ast.Call):
                found.append((inside, _called(child), in_loop))
            walk(child, inside, in_loop)

    walk(tree, None, False)
    return found


def _looped_sends(source: str) -> set[str]:
    calls = _calls(ast.parse(source))
    helpers = {function for function, called, _ in calls if called in SINGLE_SENDS and function}
    return {
        f"{function}::{called}"
        for function, called, looped in calls
        if looped and (called in SINGLE_SENDS or called in helpers)
    }


@functools.cache
def _scan() -> frozenset[str]:
    return frozenset(
        f"{module.relative_to(APP).as_posix()}::{found}"
        for module in APP.rglob("*.py")
        for found in _looped_sends(module.read_text(encoding="utf-8"))
    )


def test_every_loop_that_sends_audit_rows_singly_is_declared():
    undeclared = _scan() - set().union(*_GROUPS)
    assert not undeclared, (
        "These loops send one audit row per turn. Collect AuditEvents and send them with "
        "dispatch_audit_batch, or declare the loop here under the reason it cannot:\n"
        + "\n".join(sorted(undeclared))
    )


def test_no_declaration_outlives_its_loop():
    stale = set().union(*_GROUPS) - _scan()
    assert not stale, "No such loop any more; take the line out:\n" + "\n".join(sorted(stale))


def test_a_loop_is_declared_under_one_reason():
    assert sum(len(group) for group in _GROUPS) == len(set().union(*_GROUPS))


def test_the_scan_sees_a_direct_send_and_a_helper_and_not_a_batch():
    source = """
async def _audit(row):
    await dispatch_audit(row)

async def direct(rows):
    for row in rows:
        if row:
            await audit_dispatch.dispatch_audit(row)

async def drains(rows):
    while rows:
        await _audit(rows.pop())

async def batched(rows):
    while True:
        events = [AuditEvent(row) for row in rows]
        await dispatch_audit_batch(events)

async def once(rows):
    for row in rows:
        row.done = True
    await dispatch_audit(rows)
"""
    assert _looped_sends(source) == {"direct::dispatch_audit", "drains::_audit"}
