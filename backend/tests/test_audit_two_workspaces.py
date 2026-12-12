# ruff: noqa: F811 -- shared fixtures imported from the two-workspace privacy tests
"""Every audit row stays in the workspace it happened in (#614 Phase 5,
``docs/decisions.md`` §735).

One account, ``admin`` in ``a`` and ``ap_clerk`` in ``b``. Each workspace has
its own database and so its own ``audit_log``; what is pinned here is what
goes INTO each and what each one's readers hand out:

* something done in ``b`` writes to ``b``'s trail and nothing to ``a``'s;
  ``a``'s auditor export (JSON, CSV, PDF), its per-invoice trail and the
  payload its trail is shipped as carry nothing of ``b``;
* an account-level event (a password change) is recorded where the person
  did it, and reaches another workspace only as that workspace's own row
  about its own sessions, with nothing of the first in it;
* a workspace removing a person its trail shares with another workspace
  records it exactly as it records removing anyone, as its own readers see it.

Assertions read row contents, never counts alone.
"""

from __future__ import annotations

import json
import uuid

import pytest
from sqlalchemy import select

from app.models.organization import Organization
from app.models.workflow import AuditLog
from app.services import audit_log_shipper
from app.services.audit_shipping.base import AuditLogRow, AuditShippingAdapter
from tests._two_workspace import searchable_text
from tests.test_membership_sessions import (  # noqa: F401
    PASSWORD,
    _client_with,
    _sign_in,
    session_redis,
)
from tests.test_privacy_two_workspaces import bookkeeper, sole_twin  # noqa: F401

pytestmark = pytest.mark.asyncio

B_MARKERS = ("globex", "GLOBEX")


@pytest.fixture
async def facts(realdb):
    """What would name each workspace: its slug, id, name and database."""
    out = {}
    async with realdb.control_sessionmaker()() as s:
        for key in ("a", "b"):
            info = realdb.info(key)
            name = (await s.get(Organization, info.org_id)).name
            out[key] = (info.slug, str(info.org_id), name, info.db_name)
    return out


async def _rows(realdb, key: str, **where) -> list[AuditLog]:
    async with realdb.sessionmaker(key)() as s:
        stmt = select(AuditLog).order_by(AuditLog.created_at)
        for column, value in where.items():
            stmt = stmt.where(getattr(AuditLog, column) == value)
        return list((await s.execute(stmt)).scalars().all())


def _rendered(rows: list[AuditLog]) -> str:
    return json.dumps(
        [
            {
                "action": r.action,
                "entity_type": r.entity_type,
                "entity_id": str(r.entity_id),
                "organization_id": str(r.organization_id),
                "details": r.details,
            }
            for r in rows
        ],
        default=str,
    )


class _Capture(AuditShippingAdapter):
    provider = "capture"

    def __init__(self) -> None:
        self.rows: list[AuditLogRow] = []

    async def ship(self, rows) -> None:
        self.rows.extend(rows)


async def _ship_everything(db_name: str) -> list[AuditLogRow]:
    capture = _Capture()
    while await audit_log_shipper._ship_tenant(db_name, [capture]):
        pass
    return capture.rows


async def test_what_happens_in_one_workspace_is_in_no_reader_of_the_other(
    realdb, bookkeeper, facts, session_redis
):
    f = bookkeeper
    a, b = realdb.info("a"), realdb.info("b")
    before_a = {r.id for r in await _rows(realdb, "a")}

    # Things happen in b: its admin reads an invoice's trail (an access row)
    # and removes the shared person (a row naming them).
    async with realdb.client(key="b", role="admin") as c:
        viewed = await c.get(f"/api/audit/invoice/{f['rows_b']['invoice']}")
        assert viewed.status_code == 200, viewed.text
        removed = await c.delete(f"/api/admin/users/{f['user_id']}")
        assert removed.status_code in (200, 204), removed.text
    in_b = await _rows(realdb, "b")
    assert {"audit.viewed", "user.deleted"} <= {r.action for r in in_b}
    assert {r.organization_id for r in in_b} == {b.org_id}

    # a's trail did not move, and every row in it is a's own.
    after_a = await _rows(realdb, "a")
    assert {r.id for r in after_a} == before_a
    assert {r.organization_id for r in after_a} == {a.org_id}

    # a's readers. (Reading them writes a's own access rows, which is fine.)
    invoice_a = f["rows_a"]["invoice"]
    documents: dict[str, str] = {}
    async with realdb.client(key="a", role="admin") as c:
        for label, url in (
            ("range json", "/api/audit/export?start=2000-01-01&end=2100-01-01&format=json"),
            ("range csv", "/api/audit/export?start=2000-01-01&end=2100-01-01&format=csv"),
            ("range pdf", "/api/audit/export?start=2000-01-01&end=2100-01-01&format=pdf"),
            ("invoice trail", f"/api/audit/invoice/{invoice_a}"),
            ("audit log", f"/api/invoices/{invoice_a}/audit-log"),
            ("signatures", "/api/audit/verify-signatures?start=2000-01-01&end=2100-01-01"),
        ):
            resp = await c.get(url)
            assert resp.status_code == 200, (label, resp.text[:200])
            documents[label] = searchable_text(resp.content, resp.headers.get("content-type", ""))
    assert "acme.marker.action" in documents["range json"]
    assert "acme.marker.action" in documents["range csv"]
    for label, text in documents.items():
        for marker in B_MARKERS + facts["b"]:
            assert marker.lower() not in text, (label, marker)

    # What a's trail is shipped as: a's rows, stamped a's, nothing of b.
    shipped = await _ship_everything(a.db_name)
    assert shipped, "a's trail was shipped"
    assert {r.organization_id for r in shipped} == {a.org_id}
    assert {r.tenant_db for r in shipped} == {a.db_name}
    payload = json.dumps([r.to_json() for r in shipped], default=str)
    assert "acme.marker.action" in payload
    for marker in B_MARKERS + facts["b"]:
        assert marker not in payload, marker
    # And b's is b's.
    shipped_b = await _ship_everything(b.db_name)
    assert {r.organization_id for r in shipped_b} == {b.org_id}
    assert "acme" not in json.dumps([r.to_json() for r in shipped_b], default=str).lower()


async def test_a_password_change_is_recorded_where_it_was_made(
    realdb, bookkeeper, facts, session_redis
):
    f = bookkeeper
    uid = f["user_id"]
    token_a = await _sign_in(realdb, "a", f)
    token_b = await _sign_in(realdb, "b", f)
    seen_a = {r.id for r in await _rows(realdb, "a", actor_id=uid)}
    seen_b = {r.id for r in await _rows(realdb, "b", actor_id=uid)}

    async with _client_with(realdb, "a", token_a) as c:
        resp = await c.post(
            "/api/auth/change-password",
            json={"current_password": PASSWORD, "new_password": "A-new-Passphrase-614!"},
        )
        assert resp.status_code == 200, resp.text
    # The credential is the account's: b's session ended with it.
    async with _client_with(realdb, "b", token_b) as c:
        assert (await c.get("/api/auth/me")).status_code == 401

    new_a = [r for r in await _rows(realdb, "a", actor_id=uid) if r.id not in seen_a]
    new_b = [r for r in await _rows(realdb, "b", actor_id=uid) if r.id not in seen_b]

    # a, where it was done: the event itself, and a's own sessions.
    by_action_a = {r.action: r.details for r in new_a}
    assert by_action_a["auth.password.changed"] == {"via": "change_password", "forced": False}
    assert by_action_a["auth.session.revoked"] == {
        "scope": "others",
        "revoked": 0,
        "reason": "password_changed",
    }
    # b: its own row, about its own one session, and not the event's row.
    assert [(r.action, r.details) for r in new_b] == [
        (
            "auth.session.revoked",
            {"scope": "others", "revoked": 1, "reason": "password_changed"},
        )
    ]
    assert {r.organization_id for r in new_b} == {realdb.info("b").org_id}
    for marker in facts["a"]:
        assert marker not in _rendered(new_b), marker
    for marker in facts["b"]:
        assert marker not in json.dumps([r.details for r in new_a], default=str), marker


async def test_signing_out_is_recorded_in_the_sessions_own_workspace(
    realdb, bookkeeper, session_redis
):
    f = bookkeeper
    uid = f["user_id"]
    token_b = await _sign_in(realdb, "b", f)
    seen_a = {r.id for r in await _rows(realdb, "a", actor_id=uid)}
    async with _client_with(realdb, "b", token_b) as c:
        assert (await c.post("/api/auth/logout")).status_code in (200, 204)
    assert "auth.logout" in {r.action for r in await _rows(realdb, "b", actor_id=uid)}
    assert {r.id for r in await _rows(realdb, "a", actor_id=uid)} == seen_a


async def _sign_outs(realdb, key: str, uid) -> list[AuditLog]:
    return await _rows(realdb, key, actor_id=uid, action="auth.logout")


async def test_signing_out_twice_records_one_sign_out(realdb, bookkeeper, session_redis):
    """The second call with the same token ends nothing; it is answered like
    the first and leaves the trail as the first left it (decisions §786)."""
    uid = bookkeeper["user_id"]
    token_b = await _sign_in(realdb, "b", bookkeeper)
    before = {r.id for r in await _sign_outs(realdb, "b", uid)}
    async with _client_with(realdb, "b", token_b) as c:
        assert (await c.post("/api/auth/logout")).status_code == 204
        first = [r for r in await _sign_outs(realdb, "b", uid) if r.id not in before]
        assert (await c.post("/api/auth/logout")).status_code == 204
    after = [r for r in await _sign_outs(realdb, "b", uid) if r.id not in before]
    assert len(first) == 1
    assert [r.id for r in after] == [first[0].id]


async def test_two_sign_outs_racing_on_one_token_record_one(realdb, bookkeeper, session_redis):
    """Both pass the same blocklist state; the atomic claim lets one only."""
    import asyncio

    uid = bookkeeper["user_id"]
    token_b = await _sign_in(realdb, "b", bookkeeper)
    before = {r.id for r in await _sign_outs(realdb, "b", uid)}
    async with _client_with(realdb, "b", token_b) as c1, _client_with(realdb, "b", token_b) as c2:
        r1, r2 = await asyncio.gather(c1.post("/api/auth/logout"), c2.post("/api/auth/logout"))
    assert (r1.status_code, r2.status_code) == (204, 204)
    assert len([r for r in await _sign_outs(realdb, "b", uid) if r.id not in before]) == 1


async def test_a_sign_out_replayed_after_a_revocation_records_nothing(
    realdb, bookkeeper, session_redis
):
    """The phone sends its refused token to logout after a 401, to take its
    push device with it (decisions §752). The session had already been ended
    by the revocation, so the replay is not a sign-out: 204, the token stays
    refused, and no `auth.logout` row in either workspace (decisions §786)."""
    from app.api.deps import decode_token
    from app.redis import is_token_blocked
    from app.services.session_management import revoke_membership_sessions

    uid = bookkeeper["user_id"]
    token_b = await _sign_in(realdb, "b", bookkeeper)
    jti = decode_token(token_b)["jti"]
    before = {key: {r.id for r in await _sign_outs(realdb, key, uid)} for key in ("a", "b")}

    assert jti in await revoke_membership_sessions(uid, realdb.info("b").org_id)
    async with _client_with(realdb, "b", token_b) as c:
        assert (await c.get("/api/auth/me")).status_code == 401
        assert (await c.post("/api/auth/logout")).status_code == 204

    assert await is_token_blocked(jti)
    for key in ("a", "b"):
        assert {r.id for r in await _sign_outs(realdb, key, uid)} == before[key], key


async def test_removing_a_shared_person_reads_like_removing_anyone(
    realdb, bookkeeper, sole_twin, session_redis
):
    """The removal's own row: a's readers see the same keys for a person
    other workspaces share as for one only a has. Which it was is kept in the
    operator-only block of the stored row."""
    async with realdb.client(key="a", role="admin") as c:
        for f in (bookkeeper, sole_twin):
            resp = await c.delete(f"/api/admin/users/{f['user_id']}")
            assert resp.status_code in (200, 204), resp.text
        export = await c.get("/api/audit/export?start=2000-01-01&end=2100-01-01&format=json")
    shown = {
        uuid.UUID(e["entity_id"]): e["details"]
        for e in export.json()
        if e["action"] == "user.deleted"
    }
    shared, sole = shown[bookkeeper["user_id"]], shown[sole_twin["user_id"]]
    assert set(shared) == set(sole) == {"email", "role_names", "was_active"}
    assert {k: v for k, v in shared.items() if k != "email"} == {
        k: v for k, v in sole.items() if k != "email"
    }
    stored = {
        r.entity_id: r.details
        for r in await _rows(realdb, "a", action="user.deleted")
        if r.entity_id in shown
    }
    assert stored[bookkeeper["user_id"]]["restricted"] == {"account": "existing"}
    assert "restricted" not in stored[sole_twin["user_id"]]
    assert "scope" not in stored[bookkeeper["user_id"]]
