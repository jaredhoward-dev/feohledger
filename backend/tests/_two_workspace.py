"""The fixture at the centre of #614's test plan, with data to tell apart.

ONE account holding memberships in two workspaces — an ``admin`` in the
harness's ``a`` and an ``ap_clerk`` in ``b`` — and each workspace seeded with
rows whose every free-text field carries that workspace's own MARKER, so a
test can read any rendered output (a response body, an e-mail, an export, the
context handed to a model) and say which workspace each piece came from.

Three things live here, shared by the membership isolation tests:

* :func:`two_workspace_account` — the account and its two membership tokens.
* :func:`seed_marked_tenant` — one row in EVERY tenant table, derived from
  ``Base.metadata`` so a table added tomorrow is seeded the day it is added.
* :func:`seed_marked_control` — the control-plane rows scoped to a workspace
  (a member only that workspace has, a custom role, an API key, a webhook
  subscription, a pending invitation, branding), which share ONE database
  across every workspace and so are where a missing ``organization_id``
  predicate would actually show.

The markers are chosen to occur nowhere by accident: no hex digit run, no
English word, and the same letters in neither.
"""

from __future__ import annotations

import contextlib
import hashlib
import io
import uuid
import zipfile
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

import sqlalchemy as sa
from sqlalchemy import delete, select, update
from sqlalchemy.dialects.postgresql import JSONB

MARKER_A = "QXA614"
MARKER_B = "ZKB614"

#: Values for the columns a database CHECK (or a parser on the read path)
#: holds to a closed set, where the marker cannot go. Everything else is
#: derived from the column's type.
COLUMN_OVERRIDES: dict[tuple[str, str], object] = {
    # The issuer both workspaces are on: a card is revealed only by the one that
    # made it (decisions §1019).
    ("virtual_cards", "card_provider"): "mock",
    ("peppol_transmissions", "status"): "sent",
    ("peppol_transmissions", "direction"): "outbound",
    ("gl_account_erp_links", "erp_link_confirmed_by"): None,
    ("gl_account_erp_links", "erp_link_confirmed_at"): None,
    ("gl_account_erp_links", "erp_link_candidates"): None,
    # A recorded US-dollar figure is whole or absent
    # (`ck_payments_usd_reported_complete`): the rate source carries the
    # marker, so the other three are set with it.
    ("payments", "usd_reported_amount"): Decimal("1.00"),
    ("payments", "usd_reported_as_of"): date(2026, 1, 1),
    ("payments", "usd_reported_at"): datetime(2026, 1, 1, tzinfo=UTC),
    # So is an ERP write-back outcome (`ck_payments_erp_writeback_complete`):
    # the code carries the marker, and only two outcomes have one.
    ("payments", "erp_writeback_outcome"): "failed",
    ("payments", "erp_writeback_at"): datetime(2026, 1, 1, tzinfo=UTC),
}

#: Short string columns the marker does not fit in, by column name.
_SHORT_STRINGS = {
    "currency": "USD",
    "country_code": "US",
    "period": "2026-12",
    "direction": "debit",
    "granularity": "week",
}


@dataclass
class Seeded:
    """What :func:`seed_marked_tenant` wrote."""

    marker: str
    #: table name -> the primary key of the one row seeded there.
    ids: dict[str, object] = field(default_factory=dict)
    #: table name -> the columns that carry the marker.
    marked: dict[str, list[str]] = field(default_factory=dict)
    #: table name -> why no row could be written.
    unseeded: dict[str, str] = field(default_factory=dict)


def marker_value(marker: str, table: str, column: str, length: int | None) -> str:
    """The marker, then where it was seeded (so a leak names its source)."""
    value = f"{marker}-{table}.{column}"
    return value if length is None else value[:length]


def _tenant_tables() -> list[sa.Table]:
    import app.main  # noqa: F401 - wires every model into Base.metadata
    from app.models import Base
    from app.services.tenant_provisioning import CONTROL_TABLES

    return [t for t in Base.metadata.sorted_tables if t.name not in CONTROL_TABLES]


def _has_default(column: sa.Column) -> bool:
    return column.default is not None or column.server_default is not None


def _row_for(
    table: sa.Table,
    *,
    marker: str,
    org_id: uuid.UUID,
    user_id: uuid.UUID,
    ids: dict[str, object],
) -> tuple[dict, list[str]] | str:
    """The values for one row of `table`, or the reason none can be built."""
    values: dict = {}
    marked: list[str] = []
    for column in table.columns:
        key = (table.name, column.name)
        if key in COLUMN_OVERRIDES:
            values[column.name] = COLUMN_OVERRIDES[key]
            continue
        ctype = column.type
        if (
            column.primary_key
            and len(table.primary_key.columns) == 1
            and not column.foreign_keys  # a key borrowed from its parent row
        ):
            continue  # the caller's (a UUID) or the sequence's (an integer)
        if column.foreign_keys:
            target = next(iter(column.foreign_keys)).column
            if target.table.name == table.name:
                continue  # a self-reference stays NULL
            if target.table.name in ids and target.name == "id":
                values[column.name] = ids[target.table.name]
            elif not column.nullable:
                return f"{column.name} needs a {target.table.name} row that was not seeded"
            continue
        if isinstance(ctype, sa.UUID):
            if column.name == "organization_id":
                values[column.name] = org_id
            elif column.name.endswith("_id") and _plural(column.name[:-3]) in ids:
                values[column.name] = ids[_plural(column.name[:-3])]
            else:
                # Every other id names a person (uploaded_by_id, user_id,
                # recipient_user_id, ...): the shared account, which is the
                # adversarial case — the SAME user id on rows in both
                # workspaces' databases.
                values[column.name] = user_id
            continue
        if isinstance(ctype, sa.Enum):
            if not column.nullable and not _has_default(column):
                values[column.name] = ctype.enums[0]
            continue
        if isinstance(ctype, (sa.String, sa.Text)):
            if _has_default(column):
                continue  # a status column keeps its own legal default
            length = getattr(ctype, "length", None)
            if length is not None and length < 12 and column.name in _SHORT_STRINGS:
                # A code, not free text: a legal one, nullable or not.
                values[column.name] = _SHORT_STRINGS[column.name][:length]
                continue
            if length is not None and length < len(marker):
                if not column.nullable:
                    values[column.name] = "x"[:length]
                continue
            values[column.name] = marker_value(marker, table.name, column.name, length)
            marked.append(column.name)
            continue
        if column.nullable or _has_default(column):
            continue
        if isinstance(ctype, (sa.Numeric, sa.Integer)):
            values[column.name] = 1
        elif isinstance(ctype, sa.Boolean):
            values[column.name] = False
        elif isinstance(ctype, sa.DateTime):
            values[column.name] = datetime.now(UTC)
        elif isinstance(ctype, sa.Date):
            values[column.name] = date.today()
        elif isinstance(ctype, (JSONB, sa.JSON)):
            values[column.name] = {}
        elif type(ctype).__name__ == "VECTOR":
            values[column.name] = [0.0] * ctype.dim
        else:
            return f"{column.name}: no value for a {type(ctype).__name__}"
    return values, marked


def _plural(stem: str) -> str:
    return stem[:-1] + "ies" if stem.endswith("y") else stem + "s"


async def seed_marked_tenant(realdb, key: str, marker: str, *, user_id: uuid.UUID) -> Seeded:
    """One row in every tenant table of workspace `key`, every free-text
    column carrying `marker`.

    Derived from the metadata, in foreign-key order, each table in its own
    savepoint: a table whose row the database refuses is recorded in
    ``Seeded.unseeded`` with the refusal, and the caller decides whether that
    is acceptable (the matrix requires it to be empty).
    """
    info = realdb.info(key)
    tables = _tenant_tables()
    seeded = Seeded(marker=marker)
    for table in tables:
        seeded.ids[table.name] = uuid.uuid4()
    written: dict[str, object] = {}
    async with realdb.sessionmaker(key)() as s:
        for table in tables:
            built = _row_for(
                table,
                marker=marker,
                org_id=info.org_id,
                user_id=user_id,
                ids=written,
            )
            if isinstance(built, str):
                seeded.unseeded[table.name] = built
                continue
            values, marked = built
            pk = list(table.primary_key.columns)
            if len(pk) == 1 and isinstance(pk[0].type, sa.UUID):
                values.setdefault(pk[0].name, seeded.ids[table.name])
            try:
                async with s.begin_nested():
                    await s.execute(table.insert().values(**values))
            except sa.exc.DBAPIError as exc:
                seeded.unseeded[table.name] = str(exc.orig).splitlines()[0][:200]
                continue
            # A key that is also a foreign key was filled from its parent, so the
            # id to store is the row's own and not the one drawn above.
            written[table.name] = (
                values.get(pk[0].name, seeded.ids[table.name])
                if len(pk) == 1
                else seeded.ids[table.name]
            )
            seeded.marked[table.name] = marked
        await s.commit()
    seeded.ids = written
    return seeded


# ---------------------------------------------------------------------------
# Control plane
# ---------------------------------------------------------------------------


@dataclass
class ControlSeed:
    marker: str
    org_id: uuid.UUID
    member_id: uuid.UUID
    member_email: str
    role_id: uuid.UUID
    api_key_id: uuid.UUID
    webhook_id: uuid.UUID
    invitation_id: uuid.UUID


async def seed_marked_control(
    realdb, key: str, marker: str, *, invited_by: uuid.UUID
) -> ControlSeed:
    """The control-plane rows scoped to workspace `key`, each marked: a member
    only this workspace has, a custom role, an API key, a webhook
    subscription, a pending invitation, and the workspace's branding."""
    from app.models.api_key import ApiKey
    from app.models.membership import Membership
    from app.models.membership_invitation import INVITATION_VIA_ADMIN, MembershipInvitation
    from app.models.organization import Organization
    from app.models.user import Role, User, UserRole
    from app.models.webhook import WebhookSubscription

    info = realdb.info(key)
    low = marker.lower()
    seed = ControlSeed(
        marker=marker,
        org_id=info.org_id,
        member_id=uuid.uuid4(),
        member_email=f"{low}-only-member@{info.slug}.test",
        role_id=uuid.uuid4(),
        api_key_id=uuid.uuid4(),
        webhook_id=uuid.uuid4(),
        invitation_id=uuid.uuid4(),
    )
    async with realdb.control_sessionmaker()() as s:
        clerk = (
            await s.execute(
                select(Role).where(Role.name == "ap_clerk", Role.organization_id.is_(None))
            )
        ).scalar_one()
        s.add(
            User(
                id=seed.member_id,
                email=seed.member_email,
                full_name=f"{marker} Only Member",
                organization_id=info.org_id,
            )
        )
        s.add(
            Role(
                id=seed.role_id,
                name=f"{marker}-custom-role",
                description=f"{marker} role description",
                organization_id=info.org_id,
                permissions=[],
            )
        )
        await s.flush()
        membership = Membership(user_id=seed.member_id, organization_id=info.org_id)
        s.add(membership)
        await s.flush()
        s.add(UserRole(membership_id=membership.id, role_id=clerk.id))
        s.add(UserRole(membership_id=membership.id, role_id=seed.role_id))
        s.add(
            ApiKey(
                id=seed.api_key_id,
                organization_id=info.org_id,
                name=f"{marker} api key",
                key_prefix=f"feoh_test_{low}",
                key_hash=hashlib.sha256(uuid.uuid4().bytes).hexdigest(),
                scopes=["read"],
                created_by_id=invited_by,
            )
        )
        s.add(
            WebhookSubscription(
                id=seed.webhook_id,
                organization_id=info.org_id,
                name=f"{marker} webhook",
                target_url=f"https://{low}.example.test/hook",
                event_types=["invoice.approved"],
                signing_secret="not-a-secret-test-fixture",
                secret_prefix="whsec_test",
            )
        )
        s.add(
            MembershipInvitation(
                id=seed.invitation_id,
                organization_id=info.org_id,
                email=f"{low}-invited@{info.slug}.test",
                full_name=f"{marker} Invited Person",
                role_ids=[str(clerk.id)],
                token_hash=hashlib.sha256(uuid.uuid4().bytes).hexdigest(),
                via=INVITATION_VIA_ADMIN,
                invited_by_id=invited_by,
                expires_at=datetime.now(UTC) + timedelta(days=3),
            )
        )
        await s.execute(
            update(Organization)
            .where(Organization.id == info.org_id)
            .values(settings={"branding": {"product_name": f"{marker} Ledger"}})
        )
        await s.commit()
    return seed


async def unseed_marked_control(realdb, seed: ControlSeed) -> None:
    """Remove what :func:`seed_marked_control` wrote. The control plane
    outlives the test (only tenant tables are reset), so this is not optional.
    The branding is the harness's own per-test reset."""
    from app.models.api_key import ApiKey, ApiKeyUsage
    from app.models.legal_acceptance import LegalAcceptance
    from app.models.membership import Membership
    from app.models.membership_invitation import MembershipInvitation
    from app.models.user import Role, User, UserRole
    from app.models.webhook import WebhookSubscription

    async with realdb.control_sessionmaker()() as s:
        memberships = select(Membership.id).where(Membership.user_id == seed.member_id)
        await s.execute(delete(UserRole).where(UserRole.membership_id.in_(memberships)))
        await s.execute(delete(UserRole).where(UserRole.role_id == seed.role_id))
        await s.execute(delete(Membership).where(Membership.user_id == seed.member_id))
        await s.execute(
            delete(MembershipInvitation).where(MembershipInvitation.id == seed.invitation_id)
        )
        await s.execute(
            delete(WebhookSubscription).where(WebhookSubscription.id == seed.webhook_id)
        )
        await s.execute(delete(ApiKeyUsage).where(ApiKeyUsage.api_key_id == seed.api_key_id))
        await s.execute(delete(ApiKey).where(ApiKey.id == seed.api_key_id))
        await s.execute(delete(Role).where(Role.id == seed.role_id))
        await s.execute(delete(LegalAcceptance).where(LegalAcceptance.user_id == seed.member_id))
        await s.execute(delete(User).where(User.id == seed.member_id))
        await s.commit()


async def clear_assistant_usage(realdb) -> None:
    """The assistant's meters are control-plane rows the per-test reset does
    not reach; a test that takes a turn clears both harness workspaces'."""
    from app.models.assistant import AssistantUsage, AssistantUserUsage

    org_ids = [realdb.info(key).org_id for key in ("a", "b")]
    async with realdb.control_sessionmaker()() as s:
        await s.execute(
            delete(AssistantUserUsage).where(AssistantUserUsage.organization_id.in_(org_ids))
        )
        await s.execute(delete(AssistantUsage).where(AssistantUsage.organization_id.in_(org_ids)))
        await s.commit()


# ---------------------------------------------------------------------------
# The account
# ---------------------------------------------------------------------------


@dataclass
class TwoWorkspaceAccount:
    user_id: uuid.UUID
    email: str
    a: object
    b: object
    membership_a: uuid.UUID
    membership_b: uuid.UUID
    #: The shared account's session in `a`, where it is an admin.
    token_a: str
    #: The shared account's session in `b`, where it is an ap_clerk.
    token_b: str
    #: `b`'s OWN admin (a different person, in `b` only): the control reader.
    token_b_admin: str


@contextlib.asynccontextmanager
async def two_workspace_account(realdb):
    """The harness's `a` admin, given an ``ap_clerk`` membership in `b` as
    well: #614's "acme admin, globex ap_clerk". Inserted directly, as
    `test_membership_sessions` does, so the tests here do not depend on the
    invitation flow they are not about."""
    from app.api.deps import create_access_token
    from app.models.membership import Membership
    from app.models.user import Role, UserRole

    a, b = realdb.info("a"), realdb.info("b")
    user_id = a.users["admin"]
    membership_b = uuid.uuid4()
    async with realdb.control_sessionmaker()() as s:
        clerk = (
            await s.execute(
                select(Role).where(Role.name == "ap_clerk", Role.organization_id.is_(None))
            )
        ).scalar_one()
        s.add(Membership(id=membership_b, user_id=user_id, organization_id=b.org_id))
        await s.flush()
        s.add(UserRole(membership_id=membership_b, role_id=clerk.id))
        membership_a = (
            await s.execute(
                select(Membership.id).where(
                    Membership.user_id == user_id, Membership.organization_id == a.org_id
                )
            )
        ).scalar_one()
        await s.commit()
    try:
        yield TwoWorkspaceAccount(
            user_id=user_id,
            email=realdb.email("a", "admin"),
            a=a,
            b=b,
            membership_a=membership_a,
            membership_b=membership_b,
            token_a=create_access_token(user_id, a.org_id, membership_a),
            token_b=create_access_token(user_id, b.org_id, membership_b),
            token_b_admin=realdb.token("b", "admin"),
        )
    finally:
        async with realdb.control_sessionmaker()() as s:
            await s.execute(delete(UserRole).where(UserRole.membership_id == membership_b))
            await s.execute(delete(Membership).where(Membership.id == membership_b))
            await s.commit()


@contextlib.asynccontextmanager
async def marked_workspaces(realdb):
    """The two-workspace account with BOTH workspaces seeded and marked:
    ``(account, {"a": Seeded, "b": Seeded}, {"a": ControlSeed, "b": ControlSeed})``."""
    async with two_workspace_account(realdb) as account:
        seeds = {
            "a": await seed_marked_tenant(realdb, "a", MARKER_A, user_id=account.user_id),
            "b": await seed_marked_tenant(realdb, "b", MARKER_B, user_id=account.user_id),
        }
        controls: dict[str, ControlSeed] = {}
        try:
            for key, marker in (("a", MARKER_A), ("b", MARKER_B)):
                controls[key] = await seed_marked_control(
                    realdb, key, marker, invited_by=account.user_id
                )
            yield account, seeds, controls
        finally:
            for control in controls.values():
                await unseed_marked_control(realdb, control)
            await clear_assistant_usage(realdb)


# ---------------------------------------------------------------------------
# Reading rendered output
# ---------------------------------------------------------------------------


def searchable_text(body: bytes, content_type: str = "") -> str:
    """Everything in `body` a reader could see, lower-cased, for a marker
    search.

    * Text of any kind (JSON, CSV, NDJSON, XML, HTML, an SSE stream): the raw
      bytes, decoded leniently. JSON string escapes cannot hide a marker (it
      is plain ASCII).
    * PDF: the raw bytes AND the extracted text layer — a PDF's content
      streams are deflated, so the raw bytes alone would hide every word. A
      PDF with no readable layer fails the caller rather than pass unread.
    * A zip container (xlsx, a bundle): the raw bytes AND every member
      inflated, recursively.
    * Anything else binary (an image): the raw bytes only. A marker drawn as
      pixels would not be found; no route here renders tenant text to an
      image.
    """
    parts = [body.decode("utf-8", errors="ignore")]
    if body[:5] == b"%PDF-" or "pdf" in content_type:
        from app.services.pdf_reader import text_layer_sync

        layer = text_layer_sync(body, min_chars=0)
        # A PDF whose words cannot be read has not been checked at all.
        assert layer, "a PDF with no readable text layer: its content cannot be searched"
        parts.append(layer)
    if body[:4] == b"PK\x03\x04":
        with contextlib.suppress(zipfile.BadZipFile), zipfile.ZipFile(io.BytesIO(body)) as z:
            for name in z.namelist():
                parts.append(name)
                parts.append(searchable_text(z.read(name)))
    return "\n".join(parts).lower()


def markers_in(text: str, marker: str) -> list[str]:
    """Each distinct marked value in `text` (already lower-cased), with the
    ``table.column`` it was seeded in where the value carried one."""
    import re

    return sorted(set(re.findall(re.escape(marker.lower()) + r"[-\w.@ ]{0,60}", text)))
