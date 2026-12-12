"""A one-statement stand-in for ``card_locks.lock_payments_then_invoices`` in
the ERP webhook's MOCKED-session tests. Opt-in: a test (or module) asks for the
``one_statement_invoice_lock`` fixture; the realdb tests never do, so they run
the real helper.

The mocked tests drive ``api/erp_webhook.erp_webhook`` against an
``AsyncMock`` session whose ``execute`` returns an exact, ordered list of
results, written when the handler fetched its invoice with one locked
statement. The handler now locks the invoice's live payments first (decisions
§803), several statements a mock cannot serve meaningfully. The stand-in keeps
the one-statement contract those sequences encode and checks what the handler
asked for: exactly one invoice id, live payments only. The lock order itself is
pinned against a real database by ``tests/test_invoice_payment_lock_order.py``
and by this module's realdb tests."""

from __future__ import annotations

import pytest


@pytest.fixture
def one_statement_invoice_lock(monkeypatch):
    calls: list[list] = []

    async def one_statement_lock(db, invoice_query, invoice_ids, *, live_only):
        ids = list(invoice_ids)
        assert live_only is True
        assert len(ids) == 1, ids
        calls.append(ids)
        row = (await db.execute(invoice_query)).scalar_one_or_none()
        return [] if row is None else [row]

    monkeypatch.setattr("app.api.erp_webhook.lock_payments_then_invoices", one_statement_lock)
    return calls
