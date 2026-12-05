"""Set a realdb tenant's partner capability (decisions §574, §679).

The realdb control-plane rows persist across the session, so a test that makes
an org a partner resets it afterwards (`granted_partner` below) — the flag, and
the child-workspace cap's limit and counter, so one module's provisions never
spend another's slots.
"""

from __future__ import annotations

from contextlib import asynccontextmanager

from sqlalchemy import update

from app.models.organization import Organization


async def set_is_partner(realdb, key: str, value: bool) -> None:
    async with realdb.control_sessionmaker()() as s:
        await s.execute(
            update(Organization)
            .where(Organization.id == realdb.info(key).org_id)
            .values(is_partner=value)
        )
        await s.commit()


async def set_child_cap(
    realdb, key: str, *, limit: int | None = None, provisioned: int = 0
) -> None:
    """Set tenant ``key``'s child-workspace limit (None = platform default) and
    how many it has created (decisions §679)."""
    async with realdb.control_sessionmaker()() as s:
        await s.execute(
            update(Organization)
            .where(Organization.id == realdb.info(key).org_id)
            .values(partner_child_limit=limit, partner_children_provisioned=provisioned)
        )
        await s.commit()


@asynccontextmanager
async def granted_partner(realdb, key: str = "a"):
    """Tenant ``key`` holds the partner capability for the block's duration."""
    await set_is_partner(realdb, key, True)
    await set_child_cap(realdb, key)
    try:
        yield
    finally:
        await set_is_partner(realdb, key, False)
        await set_child_cap(realdb, key)
