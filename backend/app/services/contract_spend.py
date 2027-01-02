"""Spend-to-contract rollup.

Aggregates the invoices linked to a contract (``Invoice.contract_id``) into a
spend summary: invoiced total, count, and how that sits against the contract's
``spend_limit``. Money stays exact — the sum runs in the DB over the
``Numeric`` ``amount`` column and stays ``Decimal`` all the way into
``ContractSpendSummary``, whose ``MoneyAmount`` fields do the float hop once, at
JSON-write time.

Rejected invoices are excluded — a rejected bill never became real spend. The
sum is also scoped to the contract's own ``currency`` — same as
``budget_service``'s rollups, the legs never convert, so mixing currencies
would add unlike face values and could misreport ``over_limit``.

One grouped query serves the list and the single contract alike, so the list's
Spend column and the contract's own page can't disagree (decisions §1015).
"""

import uuid
from collections.abc import Sequence
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.contract import Contract
from app.models.invoice import Invoice, InvoiceStatus
from app.schemas.contract import ContractSpendSummary


async def compute_spend_summaries(
    db: AsyncSession, contracts: Sequence[Contract]
) -> dict[uuid.UUID, ContractSpendSummary]:
    """The spend summary of every contract in ``contracts``, in one query."""
    if not contracts:
        return {}
    rows = await db.execute(
        select(
            Invoice.contract_id,
            func.coalesce(func.sum(Invoice.amount), 0),
            func.count(),
        )
        .join(Contract, Contract.id == Invoice.contract_id)
        .where(
            Invoice.contract_id.in_([c.id for c in contracts]),
            Invoice.status != InvoiceStatus.rejected,
            Invoice.currency == Contract.currency,
        )
        .group_by(Invoice.contract_id)
    )
    spent = {contract_id: (Decimal(total), int(count)) for contract_id, total, count in rows}

    summaries = {}
    for contract in contracts:
        invoiced, count = spent.get(contract.id, (Decimal(0), 0))
        limit = contract.spend_limit
        summaries[contract.id] = ContractSpendSummary(
            invoiced_total=invoiced,
            invoice_count=count,
            spend_limit=limit,
            remaining=(limit - invoiced) if limit is not None else None,
            over_limit=limit is not None and invoiced > limit,
        )
    return summaries


async def compute_spend_summary(db: AsyncSession, contract: Contract) -> ContractSpendSummary:
    return (await compute_spend_summaries(db, [contract]))[contract.id]
