"""A one-statement stand-in for ``card_locks.lock_payments_then_invoices`` as
the exception agents' coordinator calls it, for tests that run
``coordinator.run_agent`` over a MOCKED session. Opt-in: a test asks for the
``one_statement_coordinator_lock`` fixture; a realdb test never does, so it
runs the real helper.

Those tests script ``db.execute`` results in order, with one ``invoice_lock``
entry for the invoice lock the coordinator takes before the exception row.
The coordinator now locks the invoice's live payments, then the invoice
(decisions §802), several statements a mock cannot serve meaningfully; the
stand-in keeps the one statement the script stands for, and checks the call:
the exception's one invoice, live payments only. The real order is pinned by
``tests/test_invoice_payment_lock_order.py``."""

from __future__ import annotations

import pytest


@pytest.fixture
def one_statement_coordinator_lock(monkeypatch):
    calls: list[list] = []

    async def one_statement_lock(db, invoice_query, invoice_ids, *, live_only):
        ids = list(invoice_ids)
        assert live_only is True
        assert len(ids) == 1, ids
        calls.append(ids)
        await db.execute(invoice_query)
        return []

    monkeypatch.setattr(
        "app.services.exception_agents.coordinator.lock_payments_then_invoices",
        one_statement_lock,
    )
    return calls
