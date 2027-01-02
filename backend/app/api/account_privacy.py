"""The person's own privacy requests (`/api/auth/account`): download what the
platform holds about their account, and delete the account — #614 Phase 5,
``docs/decisions.md`` §731, §733.

`/api/privacy` is a WORKSPACE's surface: its admin exports and erases that
workspace's records of a person, and nothing of any other workspace. These two
routes are the other half: the account is the person's, across every
workspace they belong to, so what the platform holds about it is theirs to
download and theirs alone to delete (#614 hard design rule 5).

- ``POST /api/auth/account/export`` — the account-level facts, as a JSON file:
  profile and language, how the account signs in (never the secrets),
  accepted Terms / Privacy versions, live sessions, every workspace with the
  roles and settings held there, invitations waiting. Control plane only: no
  workspace's business records, which each workspace's administrator exports
  for it as controller, and the file says so.
- ``POST /api/auth/account/erasure`` — delete the account. Refused (coded 409
  listing what blocks) while the person is still an active member of another
  workspace, owns the workspace they are signed in to, or is its last admin;
  once nothing blocks, the account is erased by the same rules a workspace's
  erasure of a sole member applies.

**Who may call them.** Only a session the ACCOUNT itself established (its
password, and its second factor where one is due:
``api/auth.session_is_own_proof``), and then only with the account's step-up
(``api/auth.require_account_step_up``). A session a workspace's identity
provider established is refused 403 ``account_proof_required`` whatever the
account is: that workspace's admin controls the IdP and can have it assert any
address, so such a session speaks for one membership and never for the account
(#614 Security items 1 and 4). The refusal depends only on how the session
signed in, never on what other workspaces exist.

**What the workspace's trail records.** That the person downloaded their
account export, or that their account was erased at their own request, and
which proofs authorized it. Never a count or a name of another workspace.
"""

from __future__ import annotations

import logging
import uuid
from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Header, HTTPException, status
from fastapi.responses import StreamingResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.auth import (
    ACCOUNT_PROOF_REQUIRED,
    require_account_step_up,
    session_is_own_proof,
    workspace_sign_in_url,
)
from app.api.deps import get_current_user
from app.api.openapi_refusals import refusal_responses
from app.api.refusals import (
    ERASURE_REPORT_BEING_SENT,
    ERASURE_REPORT_BEING_SENT_MESSAGE,
    coded_refusal,
)
from app.database import get_control_db
from app.models.data_subject_request import (
    REQUEST_ERASURE,
    STATUS_COMPLETED,
    SUBJECT_USER,
    DataSubjectRequest,
)
from app.models.membership import Membership
from app.models.organization import Organization
from app.models.user import User
from app.schemas.auth import (
    STEP_UP_OPERATION_ACCOUNT_ERASURE,
    STEP_UP_OPERATION_ACCOUNT_EXPORT,
)
from app.schemas.privacy import (
    AccountErasureRequest,
    AccountErasureResponse,
    AccountExportRequest,
)
from app.services import audit_outbox
from app.services.admin_lockout import (
    LastAdminLockout,
    org_has_active_admin_outside,
    removes_active_admin,
)
from app.services.approval_handover import could_hand_over
from app.services.audit_dispatch import dispatch_audit, record_auth_audit_or_raise
from app.services.erasure_deferral_notices import (
    answer_term,
    notify_erasure_deferred,
    standing_own_deferral_in,
)
from app.services.member_names import ACCOUNT_ERASED_ACTION
from app.services.memberships import active_memberships
from app.services.privacy_erasure import (
    AccountStillInWorkspaces,
    erase_user,
    open_records_holding,
    open_records_holding_elsewhere,
    record_deferred_erasure,
    record_deferred_erasure_in,
    settle_deferred_erasures,
    settle_deferred_erasures_in,
)
from app.services.privacy_export import build_account_export, stream_account_export
from app.services.rate_limit import check_rate_limit
from app.services.scheduled_reports import ReportBeingSent
from app.services.segregation_holds import KINDS as OPEN_RECORD_KINDS
from app.services.segregation_holds import HeldByOpenRecords
from app.services.session_management import list_sessions
from app.services.workspace_owner import WorkspaceOwnerProtected
from app.tenant import get_tenant, get_tenant_db
from app.utils.spooled_export import drain_spool, spool_body

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/auth/account", tags=["auth"])

#: Account exports per account per hour. A person downloads one now and then;
#: this stops a loop holding a stolen session from polling the account.
ACCOUNT_EXPORT_RATE_LIMIT_PER_HOUR = 5
#: Account erasure requests per account per hour (refused ones included).
ACCOUNT_ERASURE_RATE_LIMIT_PER_HOUR = 10

#: The account cannot be erased yet; `params.blockers` lists what holds it.
ACCOUNT_ERASURE_BLOCKED = "account_erasure_blocked"
#: The audit row could not be written, so nothing was sent.
ACCOUNT_EXPORT_UNRECORDED = "account_export_unrecorded"

#: `params.blockers[].kind`.
BLOCKER_WORKSPACE_MEMBER = "workspace_member"
BLOCKER_WORKSPACE_OWNER = "workspace_owner"
BLOCKER_LAST_ADMIN = "last_admin"
#: Open records of the workspace this session is in that still rest on the
#: account id (decisions §754): one blocker per kind, its ``kind`` one of
#: ``segregation_holds.KINDS`` (``open_invoices``, ``open_approvals`` ...),
#: with a ``count`` and that workspace's ``name`` / ``slug``.
BLOCKER_OPEN_RECORD_KINDS = OPEN_RECORD_KINDS


def _open_record_blockers(holds: dict[str, int], *, name: str, slug: str) -> list[dict]:
    """Plain values, not the ``Organization`` row: one caller builds these
    after a rollback has expired it."""
    return [
        {"kind": kind, "count": count, "name": name, "slug": slug} for kind, count in holds.items()
    ]


async def _require_own_proof(db: AsyncSession, user: User, sentence: str) -> None:
    """Refuse a session the account's own password did not establish."""
    if not await session_is_own_proof(db, user):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=coded_refusal(ACCOUNT_PROOF_REQUIRED, sentence),
        )


@router.post(
    "/export", responses=refusal_responses({400: "The password or second factor did not verify."})
)
async def export_my_account(
    body: AccountExportRequest | None = None,
    user: User = Depends(get_current_user),
    org: Organization = Depends(get_tenant),
    db: AsyncSession = Depends(get_control_db),
    host: Annotated[str | None, Header()] = None,
) -> StreamingResponse:
    """Download what the platform holds about the signed-in ACCOUNT.

    Own-proof session, then the account's step-up, then the read; refusals in
    that order, so a session that may not ask is never prompted for a
    password. Rendered into an anonymous spool file
    (``utils/spooled_export``, as the complete DSAR bundle is), the audit row
    written, then the bytes: nothing leaves without its row, and a row that
    cannot be written is a 503 with nothing sent. Never stored.
    """
    # Own-proof first, so a session an identity provider minted for this
    # address is refused without spending the person's own hourly budget.
    await _require_own_proof(
        db, user, "Sign in with your own password to download your account data."
    )
    await check_rate_limit(
        "account_export",
        limit=ACCOUNT_EXPORT_RATE_LIMIT_PER_HOUR,
        window_seconds=3600,
        subject=str(user.id),
    )
    proofs = await require_account_step_up(
        user,
        body.step_up if body else None,
        db=db,
        operation=STEP_UP_OPERATION_ACCOUNT_EXPORT,
        host=host,
    )

    now = datetime.now(UTC)
    current_jti = getattr(user, "session_jti", None)
    # Account-wide: every workspace's sessions. The session handle itself is
    # left out; the list on the profile page is where one is ended.
    sessions = [
        {
            "signed_in_at": s.created_at.isoformat(),
            "expires_at": s.expires_at.isoformat(),
            "ip": s.ip,
            "device": s.device,
            "method": s.method,
            "last_renewed_at": s.last_renewed_at.isoformat() if s.last_renewed_at else None,
            "last_ip": s.last_ip,
            "last_device": s.last_device,
            "current": current_jti is not None and s.jti == current_jti,
        }
        for s in await list_sessions(user.id)
    ]
    data = await build_account_export(user=user, control_db=db, sessions=sessions, now=now)
    user_id, org_id = user.id, org.id
    spool = await spool_body(
        stream_account_export(
            envelope={
                "export": "account",
                "account_id": str(user_id),
                "generated_at": now.isoformat(),
            },
            data=data,
        )
    )
    try:
        # Only that it happened and what authorized it. No section counts:
        # how many workspaces or sessions the account has is not this
        # workspace's to know.
        await record_auth_audit_or_raise(
            organization_id=org_id,
            actor_id=user_id,
            action="auth.account.exported",
            entity_id=user_id,
            details={"step_up": proofs},
        )
        await db.close()
    except Exception:
        spool.close()
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=coded_refusal(
                ACCOUNT_EXPORT_UNRECORDED,
                "The download could not be recorded in the audit trail, so nothing was "
                "sent. Try again.",
            ),
        ) from None
    except BaseException:
        spool.close()
        raise

    return StreamingResponse(
        drain_spool(spool),
        media_type="application/json",
        headers={
            "Content-Disposition": f'attachment; filename="account-{user_id}.json"',
            # The person's own data: no shared or browser cache keeps it.
            "Cache-Control": "no-store",
        },
    )


async def _erasure_blockers(db: AsyncSession, user: User, org: Organization) -> list[dict]:
    """What still holds the account, for the person themselves.

    * every OTHER workspace they are an active member of (they leave each
      with ``POST /api/auth/memberships/leave``, signed in there; an owner
      transfers ownership or closes the workspace first);
    * owning the workspace this session is in (transfer or close it);
    * being its last active admin (make someone else an admin, or close it).

    * open records in this workspace that still rest on their account id:
      unpaid invoices they entered or approved, approvals waiting on them, a
      payment run they created (``services/segregation_holds``, decisions
      §754). Counts per kind, never which records or who else is on them.
      The way out is the workspace's: an admin deactivates them now, and the
      account can be deleted once those records are settled. Approvals someone
      else put on them are handed to the workspace's owner instead of holding
      them, when they are all that does (``services/approval_handover``).

    A membership another workspace has already ENDED does not block by
    itself: the person cannot leave it, and that workspace's records of them
    are its own to erase. Its open records that rest on the account id do
    (the last bullet, for every workspace with a membership row).
    """
    blockers: list[dict] = []
    current = user.membership
    if org.owner_membership_id == current.id:
        blockers.append({"kind": BLOCKER_WORKSPACE_OWNER, "name": org.name, "slug": org.slug})
    elif removes_active_admin(
        was_active=True,
        previous_role_names=[r.name for r in current.roles],
        new_is_active=False,
        new_role_names=[],
    ) and not await org_has_active_admin_outside(db, org.id, excluded_user_ids=[user.id]):
        blockers.append({"kind": BLOCKER_LAST_ADMIN, "name": org.name, "slug": org.slug})

    others = [m for m in await active_memberships(db, user.id) if m.id != current.id]
    if others:
        orgs = {
            o.id: o
            for o in (
                await db.execute(
                    select(Organization).where(
                        Organization.id.in_([m.organization_id for m in others])
                    )
                )
            ).scalars()
        }
        for membership in others:
            other = orgs.get(membership.organization_id)
            if other is None:
                continue
            blockers.append(
                {
                    "kind": BLOCKER_WORKSPACE_MEMBER,
                    "name": other.name,
                    "slug": other.slug,
                    "is_owner": other.owner_membership_id == membership.id,
                    "sign_in_url": workspace_sign_in_url(other, email=user.email),
                }
            )
    here = await open_records_holding(db, org.id, user.id)
    # The same in any other workspace the account has a membership row in,
    # ended or switched off included: the id is the account's, and that
    # workspace may be waiting on it. Told to the person only.
    elsewhere = await open_records_holding_elsewhere(db, org.id, user.id)
    # Work someone else put on them goes to each workspace's owner when the
    # account does (decisions §868), so it holds nothing: but only if every
    # workspace can hand over all of it. Otherwise nothing moves anywhere and
    # each is stated.
    held = [(org.id, org.name, org.slug, org.db_name, here)] if here else []
    held.extend(elsewhere)
    for org_id, _name, _slug, db_name, holds in held:
        if not await could_hand_over(
            db_name, organization_id=org_id, person_id=user.id, holds=holds
        ):
            break
    else:
        return blockers
    for _org_id, name, slug, _db_name, holds in held:
        blockers.extend(_open_record_blockers(holds, name=name, slug=slug))
    return blockers


async def _record_deferrals(
    tenant_db: AsyncSession,
    control_db: AsyncSession,
    *,
    here: tuple[uuid.UUID, str],
    user_id: uuid.UUID,
    blockers: list[dict],
) -> list[dict]:
    """The person asked for their account to be erased and open records are
    all that holds it. Each workspace whose records hold it gets the request
    in its own history and trail (``privacy_erasure.record_deferred_erasure``),
    as it does when its own admin asks: this one (``here``, its id and slug)
    on the request's tenant session, any other on a session of its own.

    Returns what the person is told of each (decisions §867), read back from
    the request that stands there once it has committed: ``answer_due`` (from
    the first receipt, or the workspace's extension) and
    ``extension_reason``. A workspace where recording failed says
    ``recorded: false`` and no date, and does not keep the others from being
    asked; one whose request stands but could not be read back has no date."""
    here_id, _here_slug = here
    by_slug: dict[str, dict[str, int]] = {}
    for blocker in blockers:
        by_slug.setdefault(blocker["slug"], {})[blocker["kind"]] = blocker["count"]
    record = {
        "subject_id": user_id,
        "requested_by": user_id,
        "note": "Requested by the person themselves; waiting on open records.",
        "requested_by_subject": True,
    }
    if not by_slug:
        return []
    workspaces = (
        await control_db.execute(
            select(Organization.id, Organization.slug, Organization.name, Organization.db_name)
            .where(Organization.slug.in_(list(by_slug)))
            .order_by(Organization.name, Organization.slug)
        )
    ).all()
    # Each workspace's admins are told once the deferral has committed there
    # (decisions §866); a repeat that writes nothing tells nobody again.
    recorded: list[tuple[uuid.UUID, str, uuid.UUID, dict[str, int]]] = []
    told: list[dict] = []
    for org_id, slug, name, db_name in workspaces:
        holds = by_slug[slug]
        answer = {
            "name": name,
            "slug": slug,
            "recorded": False,
            "answer_due": None,
            "extended": False,
            "extension_reason": None,
        }
        told.append(answer)
        try:
            if org_id == here_id:
                request_id = await record_deferred_erasure(
                    tenant_db, organization_id=here_id, holds=holds, **record
                )
                await tenant_db.commit()
            else:
                request_id = await record_deferred_erasure_in(
                    db_name, organization_id=org_id, holds=holds, **record
                )
        except Exception as exc:  # noqa: BLE001 — told to the person as not recorded
            logger.error("Erasure deferral not recorded (org=%s): %s", org_id, type(exc).__name__)
            if org_id == here_id:
                await tenant_db.rollback()
            continue
        answer["recorded"] = True
        if request_id is not None:
            recorded.append((org_id, db_name, request_id, holds))
        try:
            standing = await standing_own_deferral_in(
                db_name, organization_id=org_id, user_id=user_id
            )
        except Exception as exc:  # noqa: BLE001 — recorded; only its date is unknown
            logger.error("Erasure deferral not read back (org=%s): %s", org_id, type(exc).__name__)
            continue
        term = answer_term(standing) if standing is not None else None
        if term is not None:
            answer["answer_due"] = term.due.isoformat()
            answer["extended"] = standing.extended_due is not None
            answer["extension_reason"] = standing.extension_reason
    for org_id, db_name, request_id, holds in recorded:
        await notify_erasure_deferred(
            organization_id=org_id, db_name=db_name, request_id=request_id, holds=holds
        )
    return told


def _blocked(blockers: list[dict], deferrals: list[dict] | None = None) -> HTTPException:
    """The 409, with what holds the account and, when the request was recorded
    with the workspaces whose open records hold it, what each owes the person
    (``params.deferrals``, :func:`_record_deferrals`)."""
    return HTTPException(
        status_code=status.HTTP_409_CONFLICT,
        detail=coded_refusal(
            ACCOUNT_ERASURE_BLOCKED,
            "Your account can't be deleted yet. Leave every other workspace you belong "
            "to first; a workspace you own has to be transferred or closed, a "
            "workspace needs another admin before its last one can go, and open "
            "records that name you (unpaid invoices, approvals, payment runs) have to "
            "be settled: until then an admin can deactivate you, which ends your access.",
            blockers=blockers,
            deferrals=deferrals or [],
        ),
    )


@router.post(
    "/erasure",
    response_model=AccountErasureResponse,
    responses=refusal_responses(
        {
            400: "The password or second factor did not verify.",
            409: "Open records or a report being sent hold the erasure.",
        }
    ),
)
async def erase_my_account(
    body: AccountErasureRequest,
    user: User = Depends(get_current_user),
    org: Organization = Depends(get_tenant),
    db: AsyncSession = Depends(get_tenant_db),
    control_db: AsyncSession = Depends(get_control_db),
    host: Annotated[str | None, Header()] = None,
):
    """Delete the signed-in ACCOUNT, at the person's own request.

    No workspace admin and no identity provider reaches this: the session
    must be the account's own (403 ``account_proof_required`` otherwise) and
    the account's step-up is asked for after the blockers are stated, so
    nobody types a password to be told they must leave a workspace first.

    Each workspace is the controller of its own records of the person, so
    the account is erased only once they are an active member of no other
    workspace: 409 ``account_erasure_blocked`` lists what holds it
    (``params.blockers``), to the person only. Open records of this
    workspace that still rest on the account id hold it too (one blocker per
    kind with a ``count``, decisions §754); that deferral is recorded in the
    workspace's request history and trail, and ``params.deferrals`` says for
    each such workspace whether it was and when its answer is due (§867).
    Once nothing does, the erasure is the one a workspace's erasure of a sole
    member runs (``privacy_erasure.erase_user``), in the workspace this
    session is in:
    identity tombstoned, password, second factor and passkeys gone, every
    session in every workspace ended, this workspace's records of the person
    redacted and its money trail and audit trail kept, by the rules in
    ``backend/docs/privacy.md``. The Terms / Privacy acceptance rows are kept
    as that page says (decisions §495). Single use by construction: the
    account and the session that asked are gone when it returns.

    Recorded in this workspace's trail and request history like any erasure
    (``privacy.erasure``), marked as the person's own request. Tenant commit
    first, then the control plane, as on ``POST /api/privacy/erasure``.
    """
    if not body.confirm:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="confirm must be true to delete your account",
        )
    # Own-proof before the limiter, as on the export.
    await _require_own_proof(
        control_db, user, "Sign in with your own password to delete your account."
    )
    await check_rate_limit(
        "account_erasure",
        limit=ACCOUNT_ERASURE_RATE_LIMIT_PER_HOUR,
        window_seconds=3600,
        subject=str(user.id),
    )
    blockers = await _erasure_blockers(control_db, user, org)
    if blockers:
        deferrals: list[dict] = []
        if all(b["kind"] in BLOCKER_OPEN_RECORD_KINDS for b in blockers):
            # Open records are ALL that holds the account, so this is a
            # request each workspace holding them has to answer: recorded for
            # its admins. (While something else blocks, such as another
            # workspace still joined, the request could not run anyway and no
            # workspace is told anything.) Recorded before the step-up: the
            # session is already the account's own, the person is told to
            # wait before any password is asked for, a repeat with nothing
            # changed writes nothing more, and the route is rate-limited.
            deferrals = await _record_deferrals(
                db, control_db, here=(org.id, org.slug), user_id=user.id, blockers=blockers
            )
        raise _blocked(blockers, deferrals)
    # Before any lock: a passkey proof commits this session (its counter).
    proofs = await require_account_step_up(
        user,
        body.step_up,
        db=control_db,
        operation=STEP_UP_OPERATION_ACCOUNT_ERASURE,
        host=host,
    )

    now = datetime.now(UTC)
    # Read now: a refusal below rolls the control session back, which expires
    # these rows.
    user_id, org_id, org_name, org_slug = user.id, org.id, org.name, org.slug
    try:
        result = await erase_user(
            subject_id=user_id,
            organization_id=org_id,
            control_db=control_db,
            tenant_db=db,
            now=now,
            actor_id=user_id,
            account_request=True,
        )
    except HeldByOpenRecords as exc:
        # A record naming the person was opened between the check above and
        # the account lock. Nothing was erased.
        await control_db.rollback()
        await db.rollback()
        blockers = _open_record_blockers(exc.holds, name=org_name, slug=org_slug)
        for _org_id, name, slug, _db_name, holds in exc.elsewhere:
            blockers.extend(_open_record_blockers(holds, name=name, slug=slug))
        deferrals = await _record_deferrals(
            db, control_db, here=(org_id, org_slug), user_id=user_id, blockers=blockers
        )
        raise _blocked(blockers, deferrals) from None
    except ReportBeingSent:
        # Nothing was erased; the person asks again (decisions §888).
        await control_db.rollback()
        await db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=coded_refusal(ERASURE_REPORT_BEING_SENT, ERASURE_REPORT_BEING_SENT_MESSAGE),
        ) from None
    except (AccountStillInWorkspaces, WorkspaceOwnerProtected, LastAdminLockout):
        # Something changed between the check above and the account lock (an
        # invitation accepted, ownership handed over, the other admin gone).
        # Nothing was erased; asking again states what now holds the account.
        await control_db.rollback()
        await db.rollback()
        raise _blocked([]) from None

    # The workspaces that had already ended this person's membership keep the
    # row, whose identity fields are now tombstoned with the account. Read
    # before the commit, told after it.
    ended_elsewhere = list(
        (
            await control_db.execute(
                select(Membership.organization_id).where(
                    Membership.user_id == user_id, Membership.organization_id != org_id
                )
            )
        )
        .scalars()
        .all()
    )

    # Each such workspace is owed one row in its own trail, saying only that
    # the account behind its former member was erased at their request: ids
    # and that flag, nothing the erasure removed. Queued in the erasure's own
    # control-plane transaction and written after it commits, so it survives
    # a crash in between and never announces an erasure that rolled back
    # (decisions §875).
    owed_rows = [
        await audit_outbox.enqueue(
            control_db,
            row_id=audit_outbox.row_id_for(ACCOUNT_ERASED_ACTION, other_org_id, user_id),
            organization_id=other_org_id,
            actor_id=user_id,
            action=ACCOUNT_ERASED_ACTION,
            entity_type="auth",
            entity_id=user_id,
            details={"requested_by_subject": True},
        )
        for other_org_id in ended_elsewhere
    ]

    request_row = DataSubjectRequest(
        id=uuid.uuid4(),
        organization_id=org_id,
        request_type=REQUEST_ERASURE,
        subject_type=SUBJECT_USER,
        subject_id=user_id,
        status=STATUS_COMPLETED,
        requested_by=user_id,
        completed_at=now,
        record_counts=result.record_counts,
        fields_redacted=result.fields_redacted,
        note="Requested by the person themselves (account deleted).",
    )
    db.add(request_row)
    # A request of theirs that was waiting on this workspace's open records
    # is answered by this one (decisions §765).
    deferred_closed = await settle_deferred_erasures(
        db, organization_id=org_id, subject_id=user_id, now=now
    )
    # The same in each workspace that ended them and kept the row: read
    # before the commit, closed after it.
    ended_databases = (
        (
            await control_db.execute(
                select(Organization.id, Organization.db_name).where(
                    Organization.id.in_(ended_elsewhere)
                )
            )
        ).all()
        if ended_elsewhere
        else []
    )
    await dispatch_audit(
        db,
        correlation_id=uuid.uuid4(),
        organization_id=org_id,
        actor_id=user_id,
        action="privacy.erasure",
        entity_type="data_subject_request",
        entity_id=request_row.id,
        details={
            "subject_type": SUBJECT_USER,
            "subject_id": str(user_id),
            "status": STATUS_COMPLETED,
            "fields_redacted": result.fields_redacted,
            "documents_deleted": result.documents_deleted,
            "documents_retained": result.documents_retained,
            "documents_failed": result.documents_failed,
            "orphaned_objects_failed": result.orphaned_objects_failed,
            "sessions_revoked": result.sessions_revoked,
            # The person's own request for their account, not this
            # workspace's request about a member.
            "requested_by_subject": True,
            "step_up": proofs,
            **({"deferred_requests_closed": deferred_closed} if deferred_closed else {}),
        },
    )
    # Tenant first, then the control plane (`api/privacy.erasure` says why).
    await db.commit()
    await control_db.commit()

    for other_org_id, other_db_name in ended_databases:
        # A deferral recorded there for this request is answered too. Best
        # effort: the account is already erased, and a history row left
        # reading "waiting" must not fail the response that says so. One that
        # fails is closed by `services/erasure_deferral_sweep` (decisions §869).
        try:
            await settle_deferred_erasures_in(
                other_db_name, organization_id=other_org_id, subject_id=user_id, now=now
            )
        except Exception as exc:  # noqa: BLE001
            logger.warning(
                "Deferred erasure not closed (org=%s): %s", other_org_id, type(exc).__name__
            )
    # Written into each trail now; one that cannot be reached is owed the row
    # and the `audit-outbox` sweep delivers it.
    await audit_outbox.deliver_now(owed_rows)

    return AccountErasureResponse(
        status=STATUS_COMPLETED,
        completed_at=now.isoformat(),
        passkeys_deleted=result.passkeys_deleted,
        sessions_revoked=result.sessions_revoked,
        documents_failed=result.documents_failed,
        orphaned_objects_failed=result.orphaned_objects_failed,
    )
