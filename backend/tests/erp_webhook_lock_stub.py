"""A one-statement stand-in for ``card_locks.lock_payments_then_invoices`` in
the ERP webhook's mocked-session tests.

Those tests drive ``api/erp_webhook.erp_webhook`` against an ``AsyncMock``
session whose ``execute`` returns an exact, ordered list of results, written
when the handler fetched its invoice with one locked statement
(``get_invoice_for_update``). The handler now locks the invoice's live payments
first (decisions §802), which is several statements a mock cannot serve
meaningfully. The stand-in keeps the one-statement contract those sequences
encode: one ``execute`` of the invoice query, its row or nothing. The lock
order itself is pinned against a real database by
``tests/test_invoice_payment_lock_order.py`` (its static guard names
``erp_webhook``)."""

from __future__ import annotations

import pytest


async def one_statement_lock(db, invoice_query, _invoice_ids, *, live_only):
    assert live_only is True
    row = (await db.execute(invoice_query)).scalar_one_or_none()
    return [] if row is None else [row]


@pytest.fixture(autouse=True)
def _one_statement_invoice_lock(monkeypatch):
    monkeypatch.setattr("app.api.erp_webhook.lock_payments_then_invoices", one_statement_lock)
