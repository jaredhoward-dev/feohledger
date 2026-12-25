# ruff: noqa: F811 -- shared fixtures imported from test_privacy_two_workspaces
"""The workspace's privacy contact, `settings.privacy_contact` (decisions §950).

Its audited writer (`api/organization_privacy_contact`): admin only, validated,
set / replace / clear with an audit row naming domains and never the address, a
no-op writing none, an unwritable audit row saving nothing, and the generic
PATCH refusing to be a second writer. And what an erasure and an export of the
person whose address it is do with it. Who the notice goes to is
`tests/test_subprocessor_notices.py`.
"""

from __future__ import annotations

import pytest
from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm.attributes import flag_modified

from app.api.organization_privacy_contact import PRIVACY_CONTACT_PATH, guard_privacy_contact
from app.models.organization import Organization
from app.services.org_settings_view import settings_for_response
from app.services.privacy_contact import AUDIT_ACTION, stored_contact, valid_address
from tests.test_membership_sessions import (  # noqa: F401
    PASSWORD,
    _client_with,
    _sign_in,
    session_redis,
)
from tests.test_privacy_remaining_data import _invite
from tests.test_privacy_two_workspaces import (  # noqa: F401
    _audit_rows,
    _erase_in,
    _workspace_export,
    bookkeeper,
)

URL = PRIVACY_CONTACT_PATH
ADDRESS = "dpo@customer.example"
STORED = {"email": ADDRESS}


# ---------- no database --------------------------------------------------------


@pytest.mark.parametrize(
    "value",
    [
        "",
        "  ",
        "dpo",
        "dpo@customer",
        "dpo@customer.example, other@customer.example",
        "dpo@customer.example\nBcc: other@customer.example",
        f"{'a' * 250}@customer.example",
        "erased+1@redacted.invalid",
    ],
)
def test_what_is_not_one_address_is_refused(value):
    assert valid_address(value) is None


@pytest.mark.parametrize("block", [None, "dpo@customer.example", {}, {"email": 1}, {"email": "x"}])
def test_a_malformed_stored_block_reads_as_no_contact(block):
    assert stored_contact({"privacy_contact": block}) is None


def test_only_an_admin_reads_it_from_the_organization_response():
    stored = {"privacy_contact": STORED}
    assert settings_for_response(stored, is_admin=True) == stored
    assert settings_for_response(stored, is_admin=False) == {}


def test_guard_drops_an_echoed_block_and_refuses_a_different_one():
    incoming = {"privacy_contact": dict(STORED), "company": {}}
    guard_privacy_contact(incoming, {"privacy_contact": STORED})
    assert incoming == {"company": {}}
    guard_privacy_contact(incoming, None)
    for value in (None, {}, {"email": "other@customer.example"}):
        with pytest.raises(HTTPException) as exc:
            guard_privacy_contact({"privacy_contact": value}, {"privacy_contact": STORED})
        assert exc.value.status_code == 422
        assert exc.value.detail["code"] == "privacy_contact_owned"


# ---------- endpoints (real database) ------------------------------------------


async def _settings(realdb, key: str = "a") -> dict:
    async with realdb.control_sessionmaker()() as s:
        return dict(
            await s.scalar(
                select(Organization.settings).where(Organization.id == realdb.info(key).org_id)
            )
            or {}
        )


async def _record(realdb, key: str, address: str) -> None:
    async with realdb.control_sessionmaker()() as s:
        org = await s.get(Organization, realdb.info(key).org_id)
        org.settings = {**(org.settings or {}), "privacy_contact": {"email": address}}
        flag_modified(org, "settings")
        await s.commit()


@pytest.mark.asyncio
@pytest.mark.parametrize("role", ["ap_manager", "ap_clerk", "cfo"])
async def test_admin_only(realdb, role):
    async with realdb.client(key="a", role=role) as c:
        assert (await c.get(URL)).status_code == 403
        assert (await c.put(URL, json=STORED)).status_code == 403
    assert "privacy_contact" not in await _settings(realdb)


@pytest.mark.asyncio
async def test_set_replace_and_clear_with_an_audit_row_each_naming_no_address(realdb):
    async with realdb.client(key="a", role="admin") as c:
        assert (await c.get(URL)).json() == {"email": None}

        resp = await c.put(URL, json={"email": "  DPO@Customer.example "})
        assert (resp.status_code, resp.json()) == (200, STORED)
        assert (await c.get(URL)).json() == STORED
        assert (await _settings(realdb))["privacy_contact"] == STORED
        # The same address in another spelling changes and records nothing.
        assert (await c.put(URL, json={"email": ADDRESS.upper()})).status_code == 200

        other = {"email": "privacy@counsel.example"}
        assert (await c.put(URL, json=other)).json() == other
        assert (await c.put(URL, json={"email": None})).json() == {"email": None}
        assert "privacy_contact" not in await _settings(realdb)
        assert (await c.put(URL, json={"email": None})).status_code == 200

    rows = sorted(await _audit_rows(realdb, "a", AUDIT_ACTION), key=lambda r: r.created_at)
    assert [(r.details["old_domain"], r.details["new_domain"]) for r in rows] == [
        (None, "customer.example"),
        ("customer.example", "counsel.example"),
        ("counsel.example", None),
    ]
    assert {r.actor_id for r in rows} == {realdb.info("a").users["admin"]}
    assert "@" not in str([r.details for r in rows])


@pytest.mark.asyncio
async def test_an_invalid_address_is_a_coded_refusal_that_does_not_echo_it(realdb):
    await _record(realdb, "a", ADDRESS)
    async with realdb.client(key="a", role="admin") as c:
        resp = await c.put(URL, json={"email": "jane.doe@nowhere"})
        assert resp.status_code == 422
        assert resp.json()["detail"]["code"] == "privacy_contact_invalid"
        assert "jane.doe" not in resp.text
        # Clearing is said, never implied.
        assert (await c.put(URL, json={})).status_code == 422
    assert (await _settings(realdb))["privacy_contact"] == STORED
    assert await _audit_rows(realdb, "a", AUDIT_ACTION) == []


@pytest.mark.asyncio
async def test_no_audit_row_means_no_save(realdb, monkeypatch):
    async def boom(**_kwargs):
        raise RuntimeError("audit store down")

    monkeypatch.setattr("app.api.organization_privacy_contact.record_auth_audit_or_raise", boom)
    async with realdb.client(key="a", role="admin") as c:
        assert (await c.put(URL, json=STORED)).status_code == 503
    assert "privacy_contact" not in await _settings(realdb)


@pytest.mark.asyncio
async def test_the_generic_patch_neither_changes_nor_drops_it(realdb):
    await _record(realdb, "a", ADDRESS)
    async with realdb.client(key="a", role="admin") as c:
        resp = await c.patch(
            "/api/organization",
            json={"settings": {"privacy_contact": {"email": "other@customer.example"}}},
        )
        assert resp.status_code == 422
        assert resp.json()["detail"]["code"] == "privacy_contact_owned"
        resp = await c.patch(
            "/api/organization",
            json={"settings": {"privacy_contact": STORED, "reporting_currency": "EUR"}},
        )
        assert resp.status_code == 200, resp.text
    stored = await _settings(realdb)
    assert (stored["privacy_contact"], stored["reporting_currency"]) == (STORED, "EUR")


# ---------- the person whose address it is -------------------------------------


@pytest.mark.asyncio
async def test_an_erasure_takes_the_persons_address_off_this_workspace_only(
    realdb, bookkeeper, session_redis
):
    email = bookkeeper["email"].lower()
    await _record(realdb, "a", email)
    await _record(realdb, "b", email)
    body, _text = await _workspace_export(realdb, "a", email)
    assert body["data"]["is_privacy_contact"] is True

    resp = await _erase_in(realdb, "a", email)
    assert resp.status_code == 200, resp.text
    assert resp.json()["record_counts"]["privacy_contact_removed"] == 1
    assert "privacy_contact" not in await _settings(realdb, "a")
    # Another workspace's own setting is that workspace's.
    assert (await _settings(realdb, "b"))["privacy_contact"] == {"email": email}

    [row] = await _audit_rows(realdb, "a", AUDIT_ACTION)
    assert row.details["reason"] == "privacy_erasure"
    assert (row.details["old_domain"], row.details["new_domain"]) == (email.split("@")[1], None)
    assert email not in str(row.details)


@pytest.mark.asyncio
async def test_an_erasure_leaves_somebody_elses_address(realdb, bookkeeper, session_redis):
    await _record(realdb, "a", ADDRESS)
    body, _text = await _workspace_export(realdb, "a", bookkeeper["email"])
    assert body["data"]["is_privacy_contact"] is False
    resp = await _erase_in(realdb, "a", bookkeeper["email"])
    assert resp.status_code == 200, resp.text
    assert "privacy_contact_removed" not in resp.json()["record_counts"]
    assert (await _settings(realdb))["privacy_contact"] == STORED
    assert await _audit_rows(realdb, "a", AUDIT_ACTION) == []


@pytest.mark.asyncio
async def test_someone_who_left_is_cleared_by_the_address_they_were_invited_at(
    realdb, bookkeeper, session_redis
):
    """No membership any more, so no workspace row is held yet when it runs."""
    await _record(realdb, "a", bookkeeper["email"])
    await _invite(realdb, "a", bookkeeper, accepted=True)
    token = await _sign_in(realdb, "a", bookkeeper)
    async with _client_with(realdb, "a", token) as c:
        left = await c.post("/api/auth/memberships/leave", json={"step_up": {"password": PASSWORD}})
    assert left.status_code == 204, left.text

    resp = await _erase_in(realdb, "a", str(bookkeeper["user_id"]))
    assert resp.status_code == 200, resp.text
    assert resp.json()["record_counts"]["privacy_contact_removed"] == 1
    assert "privacy_contact" not in await _settings(realdb)
