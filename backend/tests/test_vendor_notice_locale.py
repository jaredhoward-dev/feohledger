"""`services/vendor_notifications.vendor_notice_locale`: the language a change
notice to a vendor's current address goes out in.

DB-backed (`realdb`): the lookup is a query over `vendor_users`, and the
case-insensitive match is the `lower(email)` predicate `email_matches` builds.
"""

from __future__ import annotations

import uuid

from app.models.vendor import Vendor
from app.models.vendor_user import VendorUser
from app.services.vendor_notifications import vendor_notice_locale

TENANT = "a"


async def _vendor_with_user(mk, org_id, *, email: str, locale: str | None):
    vendor_id, vu_id = uuid.uuid4(), uuid.uuid4()
    async with mk() as s:
        s.add(
            Vendor(
                id=vendor_id,
                name=f"Locale Co {vendor_id.hex[:6]}",
                organization_id=org_id,
                status="active",
                source="manual",
            )
        )
        s.add(
            VendorUser(
                id=vu_id,
                vendor_id=vendor_id,
                email=email,
                full_name="Portal User",
                hashed_password="x",
                is_active=True,
                locale=locale,
            )
        )
        await s.commit()
    return vendor_id, vu_id


async def test_the_portal_user_at_the_address_gives_the_locale(realdb):
    mk = realdb.sessionmaker(TENANT)
    address = f"owner-{uuid.uuid4().hex[:8]}@locale.test"
    vendor_id, _ = await _vendor_with_user(
        mk, realdb.info(TENANT).org_id, email=address, locale="fr"
    )
    async with mk() as s:
        assert await vendor_notice_locale(s, vendor_id, address) == "fr"


async def test_the_address_matches_ignoring_case_and_padding(realdb):
    mk = realdb.sessionmaker(TENANT)
    address = f"owner-{uuid.uuid4().hex[:8]}@locale.test"
    vendor_id, _ = await _vendor_with_user(
        mk, realdb.info(TENANT).org_id, email=address, locale="de"
    )
    async with mk() as s:
        assert await vendor_notice_locale(s, vendor_id, f"  {address.upper()} ") == "de"


async def test_no_portal_user_at_the_address_is_none(realdb):
    mk = realdb.sessionmaker(TENANT)
    vendor_id, _ = await _vendor_with_user(
        mk,
        realdb.info(TENANT).org_id,
        email=f"someone-{uuid.uuid4().hex[:8]}@locale.test",
        locale="fr",
    )
    async with mk() as s:
        assert await vendor_notice_locale(s, vendor_id, "nobody@locale.test") is None
        assert await vendor_notice_locale(s, vendor_id, None) is None
        assert await vendor_notice_locale(s, vendor_id, "") is None


async def test_another_vendors_user_at_the_address_is_not_used(realdb):
    mk = realdb.sessionmaker(TENANT)
    org_id = realdb.info(TENANT).org_id
    address = f"owner-{uuid.uuid4().hex[:8]}@locale.test"
    await _vendor_with_user(mk, org_id, email=address, locale="fr")
    other_vendor, _ = await _vendor_with_user(
        mk, org_id, email=f"x-{uuid.uuid4().hex[:8]}@locale.test", locale="es"
    )
    async with mk() as s:
        assert await vendor_notice_locale(s, other_vendor, address) is None


async def test_the_requesting_portal_user_is_excluded(realdb):
    """The requesting login may be the compromised one, and its locale is its
    own to set (`PATCH /portal/me`): taken, it would let an attacker send the
    real owner a notice in a language they cannot read. Excluded, the notice
    falls back to English (None)."""
    mk = realdb.sessionmaker(TENANT)
    address = f"owner-{uuid.uuid4().hex[:8]}@locale.test"
    vendor_id, requester = await _vendor_with_user(
        mk, realdb.info(TENANT).org_id, email=address, locale="ja"
    )
    async with mk() as s:
        assert await vendor_notice_locale(s, vendor_id, address) == "ja"
        assert (
            await vendor_notice_locale(s, vendor_id, address, exclude_vendor_user_id=requester)
            is None
        )
