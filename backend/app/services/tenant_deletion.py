"""Tenant deletion — the inverse of ``tenant_provisioning``.

Shared by ``scripts/delete_tenant.py`` (which ``deploy/remove-tenant.sh``
drives). This is the code behind a published promise: ``/legal/dpa`` § 13 says
deletion destroys the tenant database, the control-plane organisation and user
records, and the object-storage key prefix holding uploaded documents, within
60 days. Clause 10 of the Terms says the same to the customer signing it.

**The order is load-bearing, and it is not the obvious one.** The database
first, then object storage, then the control-plane rows:

    feoh_<slug>  →  documents  →  organizations / users / …

The instinct is to remove the control-plane row first, because that is what
makes a tenant reachable. Doing so is unrecoverable. Every object key is
``{org_id}/…`` and the organisation row is the only thing that knows that id —
delete it and then fail on the sweep, and there is no longer any way to find
the documents that were supposed to go (decisions §179).

The database goes before the documents (decisions §306, which reversed the
original documents-first order). Both steps are irreversible, but only one
order leaves a coherent state when the other fails: a database that would not
drop after its documents were swept was a LIVE workspace whose invoices pointed
at files that no longer existed, while documents that would not sweep after the
drop belong to a workspace that is already unusable, under a prefix the org row
still names, and a re-run removes them. Dropping first also means no upload can
commit while the sweep runs, and the sweep makes a second pass for an object an
in-flight request PUT after the first listing. Every step is idempotent and a
partial failure is simply re-run: ``DROP DATABASE IF EXISTS`` is a no-op, the
prefix sweep finds nothing, and the control-plane transaction finishes the job.

The transient this trades for is real and accepted: between the database drop
and the control-plane delete, the organisation row points at a database that is
gone, so an API request for that tenant errors. Since docs/decisions.md §364
the tenant's host is CloudFront's wildcard and keeps serving the static SPA,
so nothing in front of the API stops serving it first; the window is the few
seconds between the two steps, on a tenant whose termination is already
under way, and ends with the API answering the slug as an unknown tenant.

**An operator's removal decides under locks, then destroys** (decisions §923).
Just before the drop it takes the accounts and the workspace
(``workspace_locks.hold_for_deletion``), asks again whether another workspace
uses an account or a client is linked to it as its partner, and drops the
database while it holds them. In the same transaction it ends the workspace's
partner access, so no client can be attached or created under it while the
documents are swept with no lock held: both paths read ``is_partner`` again
under the partner's row lock, and turning it back on needs an audit row in the
database that has just gone. A drop that fails rolls that back too. Every lock
wait, here and in the last step, is bounded by :data:`LOCK_TIMEOUT` and ends in
a :class:`TenantDeletionError` that says what is gone and what is left.

**An account another workspace uses is never deleted** (decisions §877). A
workspace that has one when the database is about to go is refused, so the
operator decides first. Someone can still join another workspace while the
documents are swept, which can take minutes, and refusing then would leave a
workspace nobody can use or remove. So the control-plane step locks the
accounts, moves those out the way leaving does, and deletes the rest in the
same transaction. The locks are not held through the sweep: that would keep a
former member from signing in where they work now for as long as the sweep
runs. A re-run whose database is already gone does the same instead of
refusing.

**An ERP OAuth grant is revoked on the way out** (decisions §371). Its tokens
are sealed in ``provider_credentials``, which the control-plane step deletes, so
just before that step they are read once and the provider is asked to revoke
the refresh token. Otherwise it stays valid at Intuit / Xero / Sage until it
expires, up to five years for QuickBooks. It comes after the database drop and
the document sweep, so a workspace whose drop failed is never left live with
its ERP cut off. A self-service closure holds row locks on its control-plane
transaction, so there the tokens are read inside it and the provider is called
only once it has committed (``post_commit``): no provider's latency is charged
to a transaction holding locks. Best-effort: a refusal, an outage, a provider
with no revocation endpoint (Blackbaud) or a store that cannot be opened never
stops the deletion. The outcome goes into the written confirmation (the
operator's CLI) or the deletion log (a closure), so the operator can tell the
customer what to remove on the provider's side. A consent parked for
the company picker (decisions §355) is not revoked, for §337's reason, and
lapses with its Redis TTL.

**An ERP reached with stored credentials is handled the same way** (decisions
§400) when its adapter states a ``provider_side_disconnect``: Sage Intacct's
tokens, Merge.dev's linked account (§405) and a NetSuite TBA token (§406) are
ended at the provider (``revoke_stored_access``, deferred past a closure's
commit like an OAuth revoke), and Sage Accounting (ZA), Business Central,
SYSPRO and a NetSuite OAuth 2.0 connection, which have nothing to call, read
``unsupported`` (§407). Either way the confirmation names the step the
customer takes at the provider, because deleting our copy of a credential does
not end the access it was given.

**What this does not reach** is disclosed rather than quietly omitted, because
the DPA discloses it too: backup objects (the approval-gated `backup-erasure`
workflow removes the per-tenant dumps, off the VM, decisions §490; the shared
control-plane dump is not selectively editable and ages out on the 90-day
retention cycle), and any audit event already shipped to
a write-once archive, which cannot be deleted before its retention expires.
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager, contextmanager
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import exists, select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import control_session_factory
from app.services import storage
from app.services.credential_crypto import CredentialCryptoError
from app.services.memberships import SharedAccountError
from app.services.post_commit import enqueue_post_commit
from app.services.tenant_provisioning import (
    CONTROL_TABLES,
    _assert_safe_db_name,
    _drop_postgres_database,
)
from app.services.workspace_locks import AccountsChanged, hold_for_deletion
from app.utils.db_locks import is_lock_not_available

logger = logging.getLogger(__name__)

#: How long an operator's removal waits for any one control-plane lock before it
#: stops and says where it stands (decisions §923). ``SET LOCAL``, so it ends
#: with the transaction. A closure sets its own (`services/workspace_closure`).
LOCK_TIMEOUT = "30s"


class TenantDeletionError(RuntimeError):
    """A deletion that did not run to its end: refused, or stopped part-way.
    The message says which, and what is already gone."""


class SharedAccountsHomedHere(TenantDeletionError, SharedAccountError):
    """Accounts homed in the workspace belong to other workspaces too."""


class TenantNotFound(TenantDeletionError):
    """No organisation has the slug: already deleted, or never existed.

    Its own type because it is the one refusal a caller may treat as "nothing
    left to do here" — ``scripts/delete_tenant.py`` reports the removal on
    record for it, and ``deploy/remove-tenant.sh`` stops cleanly — where every
    other refusal must stop the run.
    """


# ---------------------------------------------------------------------------
# What a deletion sweeps out of the control plane.
#
# Ordered: a row referencing another must go first, because the FKs between
# these tables are plain references with no ON DELETE CASCADE. Postgres would
# otherwise refuse the organisations delete at the end, which is the behaviour
# we want (a silent cascade would let a forgotten table slip out of this list
# unnoticed) — so the order is the check.
#
# `tests/test_tenant_deletion.py` holds this against `CONTROL_TABLES`: every
# control-plane table is either swept here or named in CONTROL_TABLES_EXEMPT
# with a reason, so a NEW control-plane table cannot be added without someone
# deciding which it is. That is the same drift a register or a docstring has,
# and the same answer.
# ---------------------------------------------------------------------------

CONTROL_DELETIONS: tuple[tuple[str, str], ...] = (
    ("webhook_deliveries", "DELETE FROM webhook_deliveries WHERE organization_id = :org"),
    ("webhook_subscriptions", "DELETE FROM webhook_subscriptions WHERE organization_id = :org"),
    ("api_key_usage", "DELETE FROM api_key_usage WHERE organization_id = :org"),
    ("api_keys", "DELETE FROM api_keys WHERE organization_id = :org"),
    # No FK at all on this one (a plain indexed UUID column), so nothing would
    # have complained had it been forgotten — it would just have kept a
    # deleted org's token meter forever.
    ("assistant_usage", "DELETE FROM assistant_usage WHERE organization_id = :org"),
    ("assistant_user_usage", "DELETE FROM assistant_user_usage WHERE organization_id = :org"),
    # The dunning sweep's audit ledger. No FK; the tenant trail its pending
    # rows would be written into is dropped with the tenant database.
    ("subscription_audits", "DELETE FROM subscription_audits WHERE organization_id = :org"),
    ("subscriptions", "DELETE FROM subscriptions WHERE organization_id = :org"),
    # Audit rows still owed to this workspace's trail (#614 Phase 3). No FK;
    # the trail they would be written into is dropped with the tenant database.
    ("audit_outbox", "DELETE FROM audit_outbox WHERE organization_id = :org"),
    # Who last wrote this workspace's access-bearing settings (#614 Phase 3).
    # No FK; meaningless once the workspace is gone.
    (
        "workspace_config_writes",
        "DELETE FROM workspace_config_writes WHERE organization_id = :org",
    ),
    # Ownership claims on this workspace (#614 Phase 3). No FK.
    ("owner_claims", "DELETE FROM owner_claims WHERE organization_id = :org"),
    # Their co-signatures, and the workspace's ownership disputes (§709). No
    # FK; a dispute's documents are under the org's storage prefix.
    (
        "owner_claim_cosignatures",
        "DELETE FROM owner_claim_cosignatures WHERE organization_id = :org",
    ),
    (
        "ownership_dispute_documents",
        "DELETE FROM ownership_dispute_documents WHERE organization_id = :org",
    ),
    ("ownership_disputes", "DELETE FROM ownership_disputes WHERE organization_id = :org"),
    # The org's sealed provider credentials. Deleting the row is enough: the
    # ciphertext is useless without its wrapped data key, which goes with it.
    ("provider_credentials", "DELETE FROM provider_credentials WHERE organization_id = :org"),
    # Deletions owed after an ERP disconnect (§1040). No FK; the data they
    # would delete goes with the tenant database.
    ("erp_data_deletions", "DELETE FROM erp_data_deletions WHERE organization_id = :org"),
    # This workspace's record of its members' passkeys (decisions §951). Keyed
    # by its memberships, like their grants: a member homed elsewhere keeps
    # the passkey and loses only this workspace's row.
    (
        "webauthn_credential_workspaces",
        "DELETE FROM webauthn_credential_workspaces WHERE membership_id IN "
        "(SELECT id FROM memberships WHERE organization_id = :org)",
    ),
    (
        "webauthn_credentials",
        "DELETE FROM webauthn_credentials WHERE user_id IN "
        "(SELECT id FROM users WHERE organization_id = :org)",
    ),
    # A waiting change of address holds two addresses of the person's (§952).
    (
        "email_change_requests",
        "DELETE FROM email_change_requests WHERE user_id IN "
        "(SELECT id FROM users WHERE organization_id = :org)",
    ),
    # The grants of every membership IN this workspace (#614 Phase 2: roles
    # are keyed by membership). Explicit, before the memberships, rather than
    # left to `user_roles.membership_id ON DELETE CASCADE`: the order is the
    # check here, and a grant of one of this org's custom roles must be gone
    # before the `roles` delete below. Keyed by the workspace's memberships,
    # so another workspace's grants to the same person are never touched.
    (
        "user_roles",
        "DELETE FROM user_roles WHERE membership_id IN "
        "(SELECT id FROM memberships WHERE organization_id = :org)",
    ),
    # Every membership IN this workspace (#614). Keyed by the workspace, not
    # by its users: once an account can belong to several workspaces, this
    # one's memberships include accounts homed elsewhere. While every account
    # has one membership they are exactly this org's users' (memberships.user_id
    # would cascade them), but the org FK is a plain reference, so a membership
    # left behind here would refuse the organisations delete at the end.
    ("memberships", "DELETE FROM memberships WHERE organization_id = :org"),
    # Invitations into this workspace, pending or settled (#614 Phase 3). They
    # hold the invited address and the name the inviter typed: this customer's
    # data. `organization_id` cascades too; explicit for the same reason as
    # the memberships above.
    (
        "membership_invitations",
        "DELETE FROM membership_invitations WHERE organization_id = :org",
    ),
    # Accounts HOMED here (`users.organization_id`, the FK that would refuse
    # the organisations delete). An account homed here that still belongs to
    # another workspace refuses the whole deletion before anything is touched
    # (the shared-account check in `delete_tenant`), since this delete would cascade its
    # other memberships away; removing that person from this workspace first
    # re-homes the account (`memberships.remove_membership`, #614 Phase 3,
    # decisions §703), after which the deletion proceeds.
    ("users", "DELETE FROM users WHERE organization_id = :org"),
    # Custom roles only. A system role (admin / ap_manager / ap_clerk / cfo)
    # carries organization_id IS NULL and is shared by every tenant on the
    # platform; `= :org` never matches NULL, so this cannot reach one. That is
    # the whole safety argument, and it is why this is not `IS NOT DISTINCT
    # FROM` or a Python-side filter.
    ("roles", "DELETE FROM roles WHERE organization_id = :org"),
    # Keyed by slug, not by org: a pending signup for this slug was never
    # provisioned, so it has no organisation — but it holds the email and name
    # of the person who started it, which is this customer's personal data.
    ("email_verifications", "DELETE FROM email_verifications WHERE slug = :slug"),
    ("organizations", "DELETE FROM organizations WHERE id = :org"),
)

#: Control-plane tables a tenant deletion deliberately does not touch.
CONTROL_TABLES_EXEMPT: dict[str, str] = {
    "plans": (
        "Sellable billing tiers, not tenant data — one catalogue shared by every "
        "organisation on the platform. Deleting a tenant's plan would delete it "
        "for everyone. The tenant's link to a plan is its `subscriptions` row, "
        "which IS swept."
    ),
    "workspace_closures": (
        "The record that a tenant was closed by its own administrator "
        "(services/workspace_closure.py, decisions §306). It exists to outlive "
        "the deletion it describes: the tenant's own audit log goes with its "
        "database, so this row is the evidence that the closure was asked for, "
        "by whom and with which proof, and the operator's queue for the backup "
        "leg the API cannot reach. It holds ids and the slug, no personal data."
    ),
    "subprocessor_notices": (
        "The record that this organisation was given the sub-processor change "
        "notice the DPA promises (services/subprocessor_notices.py, decisions "
        "§321). It is evidence of a contractual notice having been given, so it "
        "outlives the customer it was given to. Ids, dates and counts only — no "
        "address or name."
    ),
    "legal_acceptances": (
        "The record that this organisation's users accepted our Terms of Service "
        "and Privacy Policy, which version and when (services/legal_acceptance.py, "
        "decisions §495). It is the evidence a contract was formed, kept for "
        "legal claims about it after the customer has gone. User and "
        "organisation ids, document, version and time only — no address, name, "
        "IP or user agent."
    ),
}


@dataclass
class TenantDeletionPlan:
    """What a deletion would remove. Produced before anything is destroyed."""

    organization_id: uuid.UUID
    slug: str
    name: str
    db_name: str
    database_exists: bool
    #: Rows per control-plane table, counted before the delete.
    control_rows: dict[str, int] = field(default_factory=dict)

    @property
    def total_control_rows(self) -> int:
        return sum(self.control_rows.values())


@dataclass
class TenantDeletionResult:
    """What a deletion actually removed — the basis of the written confirmation
    ``/legal/dpa`` § 13 promises the customer."""

    plan: TenantDeletionPlan
    objects_deleted: int
    database_dropped: bool
    control_rows_deleted: dict[str, int] = field(default_factory=dict)
    dry_run: bool = False
    #: Accounts homed here that joined another workspace while this one was
    #: being deleted, so were moved there and kept (decisions §877). Always 0
    #: on a closure, which moves them out before it calls.
    accounts_kept: int = 0
    #: The tenant's ERP OAuth grant, read before its sealed tokens went with
    #: the control plane and revoked best-effort (decisions §371): the
    #: provider key and one of ``erp_oauth.REVOKED`` / ``REVOKE_FAILED`` /
    #: ``REVOKE_UNSUPPORTED``, or :data:`GRANT_UNREADABLE`. On a closure's
    #: session it reads :data:`GRANT_REVOKE_AFTER_COMMIT` until that session
    #: commits and the provider has answered, then the outcome. Both None when
    #: the tenant held no grant.
    erp_grant_provider: str | None = None
    erp_grant_revocation: str | None = None
    #: For an ERP reached with stored credentials rather than an OAuth consent
    #: (decisions §400): the adapter's ``provider_side_disconnect``, the step
    #: the confirmation tells the customer to take. None for an OAuth grant.
    erp_grant_provider_step: str | None = None


#: The sealed store could not be opened, so the tokens could not be read to
#: revoke them. The deletion still proceeds; the confirmation says so.
GRANT_UNREADABLE = "unreadable"

#: The tokens were read on a closure's transaction, and the provider is told
#: once that transaction commits (its locks released), never while it holds
#: them. The result is updated with the outcome when the provider answers, and
#: the outcome is logged either way. A rolled-back closure revokes nothing: its
#: sealed row survives, and the resumed closure reads it again.
GRANT_REVOKE_AFTER_COMMIT = "after_commit"

_REMOVE_AT_PROVIDER = "remove FeohLedger from the provider's connected apps"

#: How the written confirmation states each revocation outcome; ``{step}`` is
#: what the customer does at the provider. Anything short of "revoked" says
#: what is still live, because the customer's books stay reachable through the
#: grant until the provider is told or it expires.
_CUSTOMER_STEP = "the customer should {step}"
_GRANT_OUTCOME_TEXT = {
    "revoked": "revoked at the provider",
    "failed": "NOT revoked (the provider refused or could not be reached); " + _CUSTOMER_STEP,
    "unsupported": "NOT revoked: the provider has no revocation endpoint; " + _CUSTOMER_STEP,
    GRANT_UNREADABLE: "NOT revoked: the sealed credentials could not be opened; " + _CUSTOMER_STEP,
    GRANT_REVOKE_AFTER_COMMIT: (
        "revocation requested once the closure commits; NOT yet confirmed, the outcome "
        "is in the deletion log; unless it says revoked, " + _CUSTOMER_STEP
    ),
}


def _grant_outcome_text(outcome: str | None, provider_step: str | None) -> str:
    """One outcome, as the confirmation states it. An unknown outcome reads as
    ``failed``. For stored credentials (``provider_step`` set) even a revoke
    leaves the authorization at the provider, so ``revoked`` names the step too."""
    template = _GRANT_OUTCOME_TEXT.get(outcome or "", _GRANT_OUTCOME_TEXT["failed"])
    line = template.format(step=provider_step or _REMOVE_AT_PROVIDER)
    if outcome == "revoked" and provider_step:
        line += "; the customer should also " + provider_step
    return line


@dataclass
class _ErpGrant:
    """What the deletion read about the tenant's ERP OAuth grant.

    ``outcome`` is set when the read already decided it (unreadable, failed to
    read); otherwise ``spec`` / ``erp_settings`` / ``oauth`` are what
    ``erp_oauth.revoke_grant`` needs, and none of it needs a database."""

    provider: str
    outcome: str | None = None
    spec: Any = None
    erp_settings: dict = field(default_factory=dict)
    oauth: dict = field(default_factory=dict)
    #: Stored credentials, not an OAuth consent (decisions §400): the adapter
    #: whose ``revoke_stored_access`` ends them, and its provider-side step.
    adapter: Any = None
    provider_step: str | None = None

    @property
    def label(self) -> str:
        return "ERP credentials" if self.adapter is not None else "ERP OAuth grant"

    async def revoke(self) -> str:
        from app.services import erp_oauth

        if self.outcome is not None:
            return self.outcome
        if self.adapter is not None:
            try:
                return await self.adapter.revoke_stored_access() or erp_oauth.REVOKE_FAILED
            except Exception as exc:  # noqa: BLE001 — best-effort, like revoke_grant
                logger.warning(
                    "[tenant-deletion] %s revocation raised %s",
                    self.provider,
                    exc.__class__.__name__,
                )
                return erp_oauth.REVOKE_FAILED
        return await erp_oauth.revoke_grant(self.spec, self.erp_settings, self.oauth)


def _log_grant_outcome(slug: str, grant: _ErpGrant, outcome: str) -> None:
    """Provider and outcome only: never a token or a credential."""
    log = logger.info if outcome == "revoked" else logger.warning
    log("[tenant-deletion] %s: %s (%s) %s", slug, grant.label, grant.provider, outcome)


async def _load_plan(session, slug: str) -> TenantDeletionPlan:
    row = (
        await session.execute(
            text("SELECT id, name, db_name FROM organizations WHERE slug = :slug"),
            {"slug": slug},
        )
    ).first()
    if row is None:
        raise TenantNotFound(
            f"no organisation with slug {slug!r} — nothing to delete. "
            "(A tenant already deleted leaves no row; this is also what a typo looks like.)"
        )
    org_id, name, db_name = row

    await _refuse_clients(session, org_id, slug)

    # Accounts homed here that other workspaces still use would be deleted with
    # it (`DELETE FROM users WHERE organization_id = :org`), taking their other
    # memberships and the ids those workspaces' audit and SoD records key on.
    # Refused before anything irreversible (#614, decisions §698); once the
    # database is gone, by an earlier run, they are moved out instead
    # (`rehome_shared_accounts`, §877). Removing
    # such a person from this workspace first re-homes their account to one
    # they still belong to (`memberships.remove_membership`, §703); deleting
    # the workspace does not do it silently, so the operator is told first.
    database_exists = bool(
        (
            await session.execute(
                text("SELECT 1 FROM pg_database WHERE datname = :db"), {"db": db_name}
            )
        ).scalar()
    )
    if database_exists:
        await _refuse_shared_accounts(session, org_id, slug)

    plan = TenantDeletionPlan(
        organization_id=org_id,
        slug=slug,
        name=name,
        db_name=db_name,
        database_exists=database_exists,
    )
    for table, _sql in CONTROL_DELETIONS:
        count_sql = _count_sql_for(table)
        plan.control_rows[table] = (
            await session.execute(count_sql, {"org": org_id, "slug": slug})
        ).scalar_one()
    return plan


async def _refuse_clients(session, org_id: uuid.UUID, slug: str, *, state: str = "") -> None:
    """Raise when other workspaces have this one as their partner.

    ``organizations.parent_org_id`` is ON DELETE SET NULL, so Postgres would
    accept the delete and silently promote every child to a standalone tenant:
    a reseller's customers, detached from the partner that administers them,
    with nothing saying it happened. Refusing makes the operator decide what
    becomes of them first. A count, not their names. ``state`` says what an
    earlier step has already removed, if anything."""
    clients = (
        await session.execute(
            text("SELECT count(*) FROM organizations WHERE parent_org_id = :org"), {"org": org_id}
        )
    ).scalar_one()
    if clients:
        raise TenantDeletionError(
            f"{slug!r} is a partner organisation with {clients} client workspace(s) linked to "
            "it. Deleting it would silently orphan them (parent_org_id is ON DELETE SET NULL). "
            f"Detach, re-parent or delete them first. {state}".rstrip()
        )


async def _refuse_shared_accounts(session, org_id: uuid.UUID, slug: str) -> None:
    """Raise :class:`SharedAccountsHomedHere` when an account homed in the workspace
    also belongs to another one."""
    shared = (
        await session.execute(
            text(
                "SELECT count(DISTINCT u.id) FROM users u "
                "JOIN memberships m ON m.user_id = u.id "
                "WHERE u.organization_id = :org AND m.organization_id <> :org"
            ),
            {"org": org_id},
        )
    ).scalar_one()
    if shared:
        raise SharedAccountsHomedHere(
            f"{shared} account(s) homed in {slug} belong to other workspaces. "
            "Remove those people from it first; their accounts move to where they still belong."
        )


def _count_sql_for(table: str):
    """The SELECT COUNT matching a table's DELETE, derived from it.

    Derived rather than written twice: a count whose WHERE clause drifted from
    the delete's would report a number the deletion does not act on, which is
    worse than no report at all — the operator's written confirmation to the
    customer is built from it.
    """
    for name, sql in CONTROL_DELETIONS:
        if name == table:
            return text(sql.replace("DELETE FROM", "SELECT COUNT(*) FROM", 1))
    raise KeyError(table)


async def plan_tenant_deletion(slug: str) -> TenantDeletionPlan:
    """Survey what deleting ``slug`` would remove. Destroys nothing."""
    async with control_session_factory() as session:
        return await _load_plan(session, slug)


@asynccontextmanager
async def _locking_transaction(slug: str, state: str) -> AsyncIterator[AsyncSession]:
    """One control-plane transaction of an operator's removal, no lock wait in
    it longer than :data:`LOCK_TIMEOUT`. What it could not lock ends in a
    :class:`TenantDeletionError` that adds ``state``: what is gone, what is
    left. The bound is ``SET LOCAL``: the pooled connection goes back without
    it."""
    try:
        async with control_session_factory() as session:
            async with session.begin():
                await session.execute(text(f"SET LOCAL lock_timeout = '{LOCK_TIMEOUT}'"))
                yield session
    except AccountsChanged:
        raise TenantDeletionError(
            f"people kept joining {slug!r} while its accounts were being locked. {state}"
        ) from None
    except DBAPIError as exc:
        if not is_lock_not_available(exc):
            raise
        raise TenantDeletionError(
            f"something else held {slug!r}, or an account in it, for longer than "
            f"{LOCK_TIMEOUT}. {state}"
        ) from None


async def _drop_database_under_locks(plan: TenantDeletionPlan) -> bool:
    """Step 1 of an operator's removal: decide, under the locks, that it may go
    ahead, then drop the database before letting them go. True if it dropped.

    The plan was read with nothing locked, so a client may have been linked or
    an account may have joined another workspace since. The drop takes seconds
    and waits for none of these locks (a closure holds the same ones across
    it). ``is_partner`` goes in the same transaction, so a failed drop leaves it
    as it was, and once this commits no client can be linked (module
    docstring). It is cleared on a re-run too: a run that died between the drop
    and its commit left it on."""
    if plan.database_exists:
        state = "Nothing was removed. Run the deletion again."
    else:
        state = (
            "This run removed nothing; the tenant database was already gone. "
            "Run the deletion again to finish."
        )
    dropped = False
    try:
        async with _locking_transaction(plan.slug, state) as session:
            await hold_for_deletion(session, plan.organization_id)
            await _refuse_clients(session, plan.organization_id, plan.slug, state=state)
            if plan.database_exists:
                await _refuse_shared_accounts(session, plan.organization_id, plan.slug)
            await session.execute(
                text("UPDATE organizations SET is_partner = false WHERE id = :org AND is_partner"),
                {"org": plan.organization_id},
            )
            if plan.database_exists:
                await _drop_postgres_database(plan.db_name)
                dropped = True
    except Exception as exc:
        if not dropped:
            raise
        # The commit after the drop failed: the database is gone all the same.
        gone = _what_is_left(database_dropped=True, objects_deleted=None)
        raise TenantDeletionError(f"the removal stopped on {type(exc).__name__}. {gone}") from exc
    return plan.database_exists


def _what_is_left(
    *,
    database_dropped: bool,
    objects_deleted: int | None,
    grant: _ErpGrant | None = None,
    outcome: str | None = None,
) -> str:
    """Where a removal stands when a step after the drop could not run.
    ``objects_deleted`` is ``None`` while the documents are not all removed."""
    gone = "The tenant database is gone" + ("" if database_dropped else " (an earlier run)")
    if objects_deleted is None:
        gone += "; some or all of its documents may still be there."
    else:
        gone += f" and so are its documents ({objects_deleted} object(s) in this run)."
    if grant is not None:
        gone += (
            f" {grant.label} ({grant.provider}): "
            f"{_grant_outcome_text(outcome, grant.provider_step)}."
        )
    return (
        gone + " The organisation, its accounts and its other control-plane records are "
        "still there. Run the deletion again to finish."
    )


@contextmanager
def _saying_what_is_left(state: str | None) -> Iterator[None]:
    """A step of an operator's removal after the drop: whatever stops it ends in
    a :class:`TenantDeletionError` that adds ``state``. The cause is named by its
    type only (a driver's text can quote a row) and kept as ``__cause__``.
    ``None``, a closure's run, changes nothing: its caller handles its errors."""
    try:
        yield
    except TenantDeletionError:
        raise
    except Exception as exc:
        if state is None:
            raise
        raise TenantDeletionError(f"the removal stopped on {type(exc).__name__}. {state}") from exc


async def delete_tenant(
    slug: str,
    *,
    dry_run: bool = False,
    control_session: AsyncSession | None = None,
) -> TenantDeletionResult:
    """Delete a tenant completely. See the module docstring for the ordering.

    Idempotent: re-running after a partial failure finishes the job rather than
    erroring, which is why the irreversible steps come before the row that
    identifies them.

    ``control_session``: run step 3 on the caller's open transaction instead of
    a fresh one, and leave the commit to the caller. A self-service closure
    (`services/workspace_closure`) holds ``FOR UPDATE`` on the organisation row
    for its whole run, so that no user, subscription or setting can be added
    between its checks and the delete; deleting that row from any OTHER session
    would wait on its own lock. The ERP grant's provider call is then queued
    for after that commit (``post_commit``), so the returned result reads
    :data:`GRANT_REVOKE_AFTER_COMMIT` until the provider answers. The plan,
    with its refusals, is read on that transaction too: it must judge the rows
    the caller locked and may already have changed (a closure re-homes the
    accounts other workspaces still use before it gets here, decisions §713),
    not the last committed state.
    """
    if control_session is not None:
        plan = await _load_plan(control_session, slug)
    else:
        async with control_session_factory() as session:
            plan = await _load_plan(session, slug)

    if dry_run:
        return TenantDeletionResult(
            plan=plan, objects_deleted=0, database_dropped=False, dry_run=True
        )

    _assert_safe_db_name(plan.db_name)

    # 1. The tenant database, with every invoice, vendor, payment and audit row
    #    in it. WITH (FORCE) terminates live connections — a session still open
    #    on a tenant being deleted must not be able to veto the deletion. First,
    #    so a drop that fails leaves the workspace whole (see the docstring).
    #    An operator's removal asks its refusals again and drops under the
    #    accounts' and the workspace's locks; a closure's caller holds them.
    if control_session is None:
        database_dropped = await _drop_database_under_locks(plan)
    else:
        database_dropped = plan.database_exists
        if database_dropped:
            await _drop_postgres_database(plan.db_name)
    if database_dropped:
        logger.info("[tenant-deletion] %s: dropped database %s", slug, plan.db_name)

    # 2. Documents. Must precede the control-plane delete: the org id is the
    #    prefix, and the org row is the only place it is written down. Two
    #    passes: a request that was mid-upload when the database went may have
    #    PUT its object after the first listing; nothing can commit a new one
    #    now that the database is gone, so the second pass is the last word.
    prefix = f"{plan.organization_id}/"
    operator = control_session is None
    swept = _what_is_left(database_dropped=database_dropped, objects_deleted=None)
    with _saying_what_is_left(swept if operator else None):
        objects_deleted = await storage.delete_prefix(prefix)
        objects_deleted += await storage.delete_prefix(prefix)
    logger.info(
        "[tenant-deletion] %s: removed %d object(s) under %s", slug, objects_deleted, prefix
    )

    # 2b. The ERP OAuth grant. Its tokens are sealed in `provider_credentials`,
    #     which step 3 deletes: the last moment they can be read to tell the
    #     provider. After steps 1 and 2, so a drop that failed leaves the
    #     workspace whole AND connected. Best-effort: a provider that refuses or
    #     is unreachable must not keep a tenant alive, so the outcome is
    #     reported, never raised. Provider and outcome only in the log.
    #     On a closure's session the provider is called after its commit (see
    #     below), never while the closure holds its row locks.
    read = _what_is_left(database_dropped=database_dropped, objects_deleted=objects_deleted)
    with _saying_what_is_left(read if operator else None):
        grant = await _read_erp_grant(plan, control_session)
    grant_revocation: str | None = None
    if grant is not None:
        if control_session is None:
            grant_revocation = await grant.revoke()
            _log_grant_outcome(slug, grant, grant_revocation)
        else:
            grant_revocation = grant.outcome or GRANT_REVOKE_AFTER_COMMIT
            if grant.outcome is not None:
                _log_grant_outcome(slug, grant, grant.outcome)

    # 3. The control plane, in one transaction: either the tenant is gone from
    #    it or nothing changed, never a half-deleted org.
    accounts_kept = 0
    if control_session is not None:
        deleted = await _delete_control_rows(control_session, plan)
    else:
        state = _what_is_left(
            database_dropped=database_dropped,
            objects_deleted=objects_deleted,
            grant=grant,
            outcome=grant_revocation,
        )
        with _saying_what_is_left(state):
            async with _locking_transaction(slug, state) as session:
                homes = await hold_for_deletion(session, plan.organization_id)
                # Step 1 closed every way to link one; ON DELETE SET NULL would say
                # nothing if that ever stopped being true.
                await _refuse_clients(session, plan.organization_id, slug, state=state)
                # Whoever joined another workspace since step 1 keeps their
                # account (decisions §877).
                await rehome_shared_accounts(session, plan.organization_id, homes)
                accounts_kept = len(homes)
                deleted = await _delete_control_rows(session, plan)

    logger.info(
        "[tenant-deletion] %s: removed %d control-plane row(s) across %d table(s)",
        slug,
        sum(deleted.values()),
        len(deleted),
    )
    result = TenantDeletionResult(
        plan=plan,
        objects_deleted=objects_deleted,
        database_dropped=database_dropped,
        control_rows_deleted=deleted,
        accounts_kept=accounts_kept,
        erp_grant_provider=grant.provider if grant is not None else None,
        erp_grant_revocation=grant_revocation,
        erp_grant_provider_step=grant.provider_step if grant is not None else None,
    )
    if grant is not None and grant_revocation == GRANT_REVOKE_AFTER_COMMIT:
        _revoke_after_commit(control_session, slug, grant, result)
    return result


async def rehome_shared_accounts(
    session: AsyncSession, org_id: uuid.UUID, homes: dict[uuid.UUID, uuid.UUID]
) -> int:
    """End, the way leaving does, the membership here of every account that
    also belongs to another workspace, and return how many there were.

    The deletion removes the accounts homed in the workspace, so one another
    workspace still uses has to move first: the closer's own account, or
    someone who joined or created another workspace with the same address
    (#614 Phase 3, §703, §713). `memberships.remove_membership` ends each one's
    place here; when this was the account's home it re-homes the account (and
    clears an account-level delegation), so the workspace goes with the
    membership and not the account.

    Selected by membership, not by the account's home column (#614: new code
    reads the membership, `tests/test_user_organization_id_readers.py`): the
    accounts with a membership here and another elsewhere. One homed elsewhere
    loses only the membership the deletion removes anyway. The rows are already
    locked (`workspace_locks.hold_for_deletion`), those of the new homes
    (``homes``) included: chosen again here, one could be another workspace,
    locked late.
    """
    from sqlalchemy.orm import aliased

    from app.models.membership import Membership
    from app.models.user import User
    from app.services.memberships import remove_membership

    elsewhere = aliased(Membership)
    rows = (
        await session.execute(
            select(User, Membership)
            .join(Membership, Membership.user_id == User.id)
            .where(
                Membership.organization_id == org_id,
                exists().where(elsewhere.user_id == User.id, elsewhere.organization_id != org_id),
            )
        )
    ).all()
    for user, here in rows:
        await remove_membership(session, user, here, new_home=homes.get(user.id))
    return len(rows)


def _revoke_after_commit(
    session: AsyncSession, slug: str, grant: _ErpGrant, result: TenantDeletionResult
) -> None:
    """Queue the provider call for after ``session`` commits.

    ``post_commit`` runs it once the closure's transaction has committed, so
    every row lock it held is released first (root ``CLAUDE.md``: no third
    party's latency is charged to a transaction holding locks). A rollback
    drops it: the organisation and its sealed row are still there, and the
    resumed closure reads and revokes again. Best-effort like the rest of the
    step: ``revoke_grant`` never raises, and the outcome lands on ``result``
    and in the log.
    """

    async def _job() -> None:
        outcome = await grant.revoke()
        result.erp_grant_revocation = outcome
        _log_grant_outcome(slug, grant, outcome)

    logger.info(
        "[tenant-deletion] %s: %s (%s) to be revoked once the closure commits",
        slug,
        grant.label,
        grant.provider,
    )
    enqueue_post_commit(session, _job, name="tenant-deletion-erp-revoke")


async def _read_erp_grant(
    plan: TenantDeletionPlan, control_session: AsyncSession | None
) -> _ErpGrant | None:
    """Read the tenant's ERP OAuth grant for revocation, or None with no grant.

    A tenant holds at most one: ``settings.erp.oauth`` is a single block and
    its tokens two fixed sealed paths. Calls no provider.

    Reads on ``control_session`` when given (a closure holding the org row),
    inside a SAVEPOINT, so a failed read (a lock timeout, say) rolls back to it
    and leaves the closure's transaction usable for the control-plane delete.
    Without a ``control_session`` it reads on a short session of its own,
    CLOSED before the caller calls the provider. Never raises: a store that
    cannot be opened is :data:`GRANT_UNREADABLE`, anything else unexpected
    ``failed``, each only when the metadata says a grant existed.
    """
    from app.services import erp_oauth

    named: str | None = None  # the provider the consent metadata names, if any
    public_erp: dict = {}  # settings.erp without secrets, for a stored-credential ERP

    async def _read(session: AsyncSession) -> tuple[dict, dict]:
        nonlocal named, public_erp
        org_settings = (
            await session.execute(
                text("SELECT settings FROM organizations WHERE id = :org"),
                {"org": plan.organization_id},
            )
        ).scalar_one_or_none()
        erp = (org_settings or {}).get("erp") if isinstance(org_settings, dict) else None
        if isinstance(erp, dict):
            public_erp = erp
        meta = erp.get("oauth") if isinstance(erp, dict) else None
        if isinstance(meta, dict):
            named = str(meta.get("provider") or "") or None
        return await erp_oauth.resolved_erp(plan.organization_id, org_settings, session)

    try:
        if control_session is not None:
            async with control_session.begin_nested():
                resolved, oauth = await _read(control_session)
        else:
            async with control_session_factory() as session:
                resolved, oauth = await _read(session)
    except CredentialCryptoError:
        # The tokens cannot be read, so they cannot be revoked. Reported when
        # the metadata says a grant existed; the store is about to go anyway.
        if named:
            return _ErpGrant(named, outcome=GRANT_UNREADABLE)
        return await _stored_access_grant(plan.slug, public_erp, outcome=GRANT_UNREADABLE)
    except Exception as exc:  # noqa: BLE001 — a deletion is never stopped by its courtesy call
        logger.warning(
            "[tenant-deletion] %s: ERP grant could not be read (%s)",
            plan.slug,
            exc.__class__.__name__,
        )
        if named:
            return _ErpGrant(named, outcome=erp_oauth.REVOKE_FAILED)
        return await _stored_access_grant(plan.slug, public_erp, outcome=erp_oauth.REVOKE_FAILED)

    if not any(oauth.get(path.split(".", 1)[1]) for path in erp_oauth.TOKEN_PATHS):
        return await _stored_access_grant(plan.slug, resolved)
    provider = str(oauth.get("provider") or "") or "unknown"
    spec = erp_oauth.load_providers().get(provider)
    grant = _ErpGrant(provider, spec=spec, erp_settings=resolved, oauth=oauth)
    if spec is None or not erp_oauth.revoke_endpoint(spec):
        # Nothing to call (an unknown provider, or Blackbaud's missing
        # endpoint): decided now, so nothing waits for a commit.
        grant.outcome = await erp_oauth.revoke_grant(spec, resolved, oauth)
    return grant


async def _stored_access_grant(
    slug: str, erp_config: dict, *, outcome: str | None = None
) -> _ErpGrant | None:
    """The ERP access a tenant holds through stored credentials, when its
    adapter states what the customer must end at the provider (decisions §400).

    None with no live ERP config or an adapter with nothing to say. ``outcome``
    is the read's own verdict when the sealed store could not be read (the
    config then carries no secrets, and no call is made). Otherwise an adapter
    that calls no provider (Sage Accounting ZA, Business Central, SYSPRO) is
    decided here, so nothing waits for a closure's commit; one that does (Sage
    Intacct, Merge.dev, NetSuite TBA) is revoked by the caller, after the
    commit on a closure's session. Calls no provider and
    never raises: the deletion is never stopped by its courtesy call.
    """
    from app.services import erp_oauth
    from app.services.erp_adapters import dispatcher

    try:
        if not dispatcher.erp_config_is_live(erp_config):
            return None
        adapter = dispatcher.get_erp_adapter(erp_config)
        step = adapter.provider_side_disconnect
        if not step:
            return None
        grant = _ErpGrant(
            dispatcher.resolve_adapter_key(erp_config), adapter=adapter, provider_step=step
        )
    except Exception as exc:  # noqa: BLE001 — an unknown adapter, or a broken config
        logger.warning(
            "[tenant-deletion] %s: ERP credentials could not be assessed (%s)",
            slug,
            exc.__class__.__name__,
        )
        return None
    if outcome is not None:
        grant.outcome = outcome
    elif not adapter.revokes_stored_access:
        # The step is known, so a broken assessment still names it: `failed`,
        # never a silent confirmation about access that may be live.
        try:
            grant.outcome = await adapter.revoke_stored_access() or erp_oauth.REVOKE_FAILED
        except Exception as exc:  # noqa: BLE001 — best-effort by contract
            logger.warning(
                "[tenant-deletion] %s: %s revocation raised %s",
                slug,
                grant.provider,
                exc.__class__.__name__,
            )
            grant.outcome = erp_oauth.REVOKE_FAILED
    return grant


async def _delete_control_rows(session: AsyncSession, plan: TenantDeletionPlan) -> dict[str, int]:
    """Step 3's statements, on ``session``; the caller owns the transaction,
    and holds the accounts, so what this last check finds stays true."""
    await _refuse_shared_accounts(session, plan.organization_id, plan.slug)
    deleted: dict[str, int] = {}
    for table, sql in CONTROL_DELETIONS:
        result = await session.execute(text(sql), {"org": plan.organization_id, "slug": plan.slug})
        deleted[table] = result.rowcount or 0
    return deleted


def format_confirmation(result: TenantDeletionResult) -> str:
    """The written record of what was destroyed.

    ``/legal/dpa`` § 13 commits to confirming deletion in writing. This is the
    text to send: specific about what went, and specific about the two residues
    that outlive it, because a confirmation that overstates is worse than none.
    """
    plan = result.plan
    lines = [
        f"Tenant deletion — {plan.name} ({plan.slug})",
        f"  organisation id:      {plan.organization_id}",
        f"  documents removed:    {result.objects_deleted} object(s) under {plan.organization_id}/",
        f"  tenant database:      {plan.db_name} "
        + ("dropped" if result.database_dropped else "was already absent"),
        f"  control-plane rows:   {sum(result.control_rows_deleted.values())} across "
        f"{len(result.control_rows_deleted)} table(s)",
    ]
    for table, count in result.control_rows_deleted.items():
        if count:
            lines.append(f"      {table}: {count}")
    if result.accounts_kept:
        lines.append(
            f"  user accounts kept:   {result.accounts_kept}, which belong to another workspace"
        )
    if result.erp_grant_provider is not None:
        label = "ERP credentials:" if result.erp_grant_provider_step else "ERP OAuth grant:"
        lines.append(
            f"  {label:<22}{result.erp_grant_provider} — "
            + _grant_outcome_text(result.erp_grant_revocation, result.erp_grant_provider_step)
        )
    lines += [
        "",
        "  Not reached by this step, as disclosed in /legal/dpa § 13:",
        "    - per-tenant backup dumps, erased within the same 60 days by a separate,",
        "      approval-gated step (docs/decisions.md §490), confirmed when it runs;",
        "    - the shared control-plane dump, which is not selectively editable",
        "      and ages out on the ordinary backup retention cycle;",
        "    - audit events already shipped to write-once archival, which cannot",
        "      be deleted before their retention period expires.",
    ]
    return "\n".join(lines)


# Deliberately evaluated at import: a mismatch between the sweep and the
# control-plane table set is a completeness bug in a deletion, and the earliest
# honest place to find it is before anything runs. The test of the same name
# carries the explanation.
_swept = {table for table, _sql in CONTROL_DELETIONS}
_unaccounted = CONTROL_TABLES - _swept - set(CONTROL_TABLES_EXEMPT)
if _unaccounted:  # pragma: no cover - guarded by tests/test_tenant_deletion.py
    raise RuntimeError(
        "control-plane table(s) neither swept by a tenant deletion nor exempted: "
        + ", ".join(sorted(_unaccounted))
        + " — add a DELETE to CONTROL_DELETIONS or an entry to CONTROL_TABLES_EXEMPT."
    )
