"""`services/gl_chart.resolve_gl_account_id`: an optional ``gl_account_id``
foreign key is held to the storing row's chart, shared ∪ that row's entity.

Real-Postgres harness (``realdb``), tenant ``a``.
"""

from __future__ import annotations

import uuid

import pytest
import pytest_asyncio
from fastapi import HTTPException
from sqlalchemy import select

from app.models.entity import Entity
from app.models.gl_account import GLAccount
from app.services.gl_chart import resolve_gl_account_id

TENANT = "a"


@pytest_asyncio.fixture
async def chart(realdb):
    """Ids of a shared account, one owned by the default entity and one owned
    by a sibling entity, plus both entity ids."""
    org_id = realdb.info(TENANT).org_id
    async with realdb.sessionmaker(TENANT)() as s:
        default_id = (
            await s.execute(select(Entity.id).where(Entity.is_default.is_(True)))
        ).scalar_one()
        sibling = Entity(
            name=f"Sibling {uuid.uuid4().hex[:4]}",
            slug=f"sib-{uuid.uuid4().hex[:6]}",
            organization_id=org_id,
        )
        s.add(sibling)
        await s.flush()
        shared = GLAccount(organization_id=org_id, code="1000", name="Cash", entity_id=None)
        own = GLAccount(organization_id=org_id, code="6100", name="Travel", entity_id=default_id)
        other = GLAccount(organization_id=org_id, code="6200", name="Office", entity_id=sibling.id)
        s.add_all([shared, own, other])
        await s.commit()
        return {
            "org": org_id,
            "default": default_id,
            "sibling": sibling.id,
            "shared": shared.id,
            "own": own.id,
            "other": other.id,
        }


async def _resolve(realdb, raw, entity_id, org_id):
    async with realdb.sessionmaker(TENANT)() as s:
        return await resolve_gl_account_id(s, raw, org_id, entity_id)


async def _refused(realdb, raw, entity_id, org_id) -> int:
    with pytest.raises(HTTPException) as exc:
        await _resolve(realdb, raw, entity_id, org_id)
    return exc.value.status_code


async def test_shared_and_own_accounts_resolve_for_the_entity(realdb, chart):
    for key in ("shared", "own"):
        got = await _resolve(realdb, str(chart[key]), chart["default"], chart["org"])
        assert got == chart[key]


async def test_another_entitys_account_is_the_opaque_404(realdb, chart):
    assert await _refused(realdb, str(chart["other"]), chart["default"], chart["org"]) == 404
    # The sibling sees its own account and the shared one, never the default's.
    sibling = chart["sibling"]
    assert await _resolve(realdb, str(chart["other"]), sibling, chart["org"]) == chart["other"]
    assert await _resolve(realdb, str(chart["shared"]), sibling, chart["org"]) == chart["shared"]
    assert await _refused(realdb, str(chart["own"]), sibling, chart["org"]) == 404


async def test_an_unknown_id_is_the_same_404(realdb, chart):
    assert await _refused(realdb, str(uuid.uuid4()), chart["default"], chart["org"]) == 404


async def test_another_organisations_id_is_the_same_404(realdb, chart):
    assert await _refused(realdb, str(chart["shared"]), chart["default"], uuid.uuid4()) == 404


async def test_a_malformed_id_is_400_and_blank_clears(realdb, chart):
    assert await _refused(realdb, "not-a-uuid", chart["default"], chart["org"]) == 400
    assert await _resolve(realdb, None, chart["default"], chart["org"]) is None
    assert await _resolve(realdb, "", chart["default"], chart["org"]) is None


async def test_the_id_compares_as_a_uuid_not_as_text(realdb, chart):
    """A UUID object, an upper-case string and a hyphenless string all name the
    same row, and the result is always a ``uuid.UUID``."""
    want = chart["own"]
    for raw in (want, str(want).upper(), want.hex):
        got = await _resolve(realdb, raw, chart["default"], chart["org"])
        assert got == want and isinstance(got, uuid.UUID)


async def test_no_entity_sees_the_shared_chart_only(realdb, chart):
    assert await _resolve(realdb, str(chart["shared"]), None, chart["org"]) == chart["shared"]
    for key in ("own", "other"):
        assert await _refused(realdb, str(chart[key]), None, chart["org"]) == 404
