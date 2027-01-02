"""Notification center + per-user preference endpoints.

In-app notifications live in the tenant DB (`get_tenant_db`), always scoped to
`recipient_user_id == current_user.id` so one user can never read another's.
Preferences and push device registrations belong to the caller's MEMBERSHIP
in the workspace this session is signed in to (control plane,
`memberships.notification_prefs` / `device_tokens`; #614 Phase 5, decisions
§724, §725): every read and write here goes through the session's
membership, so what a person sets in one workspace never changes another.

Every endpoint is behind an auth dependency. Notifications are per-user, not
role-gated, so the gate accepts ALL roles via `require_roles(*ALL_ROLES)` —
which still satisfies the "no endpoint without an auth dependency" coverage gate
in `tests/test_rbac.py`.
"""

import uuid
from datetime import UTC, datetime

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from sqlalchemy import Text, cast, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import ALL_ROLES, require_roles
from app.api.openapi_refusals import refusal_responses
from app.api.pagination import PaginationParams, pagination_params
from app.api.refusals import coded_refusal
from app.database import get_control_db
from app.models.membership import Membership
from app.models.notification import Notification
from app.models.user import User
from app.schemas.notification import (
    DevicePlatform,
    DeviceTokenRegister,
    DeviceTokenResponse,
    MarkReadResponse,
    NotificationListResponse,
    NotificationPrefs,
    NotificationPrefsUpdate,
    NotificationResponse,
    ReadAllResponse,
    UnreadCountResponse,
)
from app.services.memberships import MEMBERSHIP_ENDED, lock_own_membership
from app.tenant import get_tenant_db

router = APIRouter(prefix="/notifications", tags=["notifications"])


def _to_response(n: Notification) -> NotificationResponse:
    return NotificationResponse(
        id=n.id,
        event_type=n.event_type,
        entity_type=n.entity_type,
        entity_id=n.entity_id,
        title=n.title,
        body=n.body,
        read_at=n.read_at,
        created_at=n.created_at,
    )


async def _unread_count(db: AsyncSession, user_id: uuid.UUID) -> int:
    result = await db.execute(
        select(func.count())
        .select_from(Notification)
        .where(
            Notification.recipient_user_id == user_id,
            Notification.read_at.is_(None),
        )
    )
    return int(result.scalar() or 0)


@router.get("", response_model=NotificationListResponse)
async def list_notifications(
    unread_only: bool = Query(False),
    pagination: PaginationParams = Depends(pagination_params),
    db: AsyncSession = Depends(get_tenant_db),
    user: User = Depends(require_roles(*ALL_ROLES)),
):
    """List the current user's notifications, newest first.

    `unread_only=true` filters to unread. `unread` in the envelope is the
    user's *total* unread count regardless of the filter / page window.
    """
    base = select(Notification).where(Notification.recipient_user_id == user.id)
    if unread_only:
        base = base.where(Notification.read_at.is_(None))

    total = (await db.execute(select(func.count()).select_from(base.subquery()))).scalar() or 0

    rows = (
        (
            await db.execute(
                base.order_by(Notification.created_at.desc(), Notification.id.desc())
                .offset(pagination.offset)
                .limit(pagination.limit)
            )
        )
        .scalars()
        .all()
    )

    return NotificationListResponse(
        items=[_to_response(n) for n in rows],
        total=int(total),
        unread=await _unread_count(db, user.id),
        page=pagination.page,
        page_size=pagination.page_size,
    )


@router.get("/unread-count", response_model=UnreadCountResponse)
async def unread_count(
    db: AsyncSession = Depends(get_tenant_db),
    user: User = Depends(require_roles(*ALL_ROLES)),
):
    """Cheap unread count for the sidebar badge."""
    return UnreadCountResponse(unread=await _unread_count(db, user.id))


# ---------- Preferences (control plane) -----------------------------------
# Registered BEFORE the parameterised `/{notification_id}/read` so the literal
# `/preferences` path isn't matched as notification_id="preferences".


async def _own_membership_for_write(ctrl_db: AsyncSession, user: User):
    """The session's membership, locked and re-read; 409 if the workspace
    ended it since this request was authenticated."""
    membership = await lock_own_membership(ctrl_db, user)
    if membership is None:
        raise HTTPException(
            status_code=409,
            detail=coded_refusal(MEMBERSHIP_ENDED, "You are no longer a member of this workspace."),
        )
    return membership


@router.get("/preferences", response_model=NotificationPrefs)
async def get_preferences(
    user: User = Depends(require_roles(*ALL_ROLES)),
):
    """Return the caller's notification preferences IN THIS WORKSPACE
    (defaults if unset)."""
    return NotificationPrefs(**(user.membership.notification_prefs or {}))


@router.patch(
    "/preferences",
    response_model=NotificationPrefs,
    responses=refusal_responses({409: "The caller is no longer a member of the workspace."}),
)
async def update_preferences(
    body: NotificationPrefsUpdate,
    ctrl_db: AsyncSession = Depends(get_control_db),
    user: User = Depends(require_roles(*ALL_ROLES)),
):
    """Partially update the caller's notification preferences in this
    workspace. Only supplied event types are changed; unspecified ones keep
    their current value (or default). The person's other workspaces keep
    their own."""
    # Read under the row lock, so two concurrent partial updates merge
    # instead of the later one writing back the earlier one's stale map.
    target = await _own_membership_for_write(ctrl_db, user)
    current = NotificationPrefs(**(target.notification_prefs or {}))
    merged = current.model_dump()
    for event_type, channels in body.model_dump(exclude_none=True).items():
        merged[event_type] = channels

    target.notification_prefs = merged
    await ctrl_db.commit()

    return NotificationPrefs(**merged)


async def _lock_device(ctrl_db: AsyncSession, platform: str, token: str) -> None:
    """Serialise every registration of ONE device until this transaction ends.

    Two registrations of the same device racing in two workspaces would
    otherwise each find the other's row still empty and both keep the device.
    With the lock the second waits for the first to commit, then finds its
    entry and removes it. Taken BEFORE any membership row is locked, so a
    request never waits for this lock while holding a row.
    """
    key = f"push-device:{platform}:{token}"
    await ctrl_db.execute(select(func.pg_advisory_xact_lock(func.hashtextextended(key, 0))))


def _holds_device(platform: str, token: str):
    """SQL predicate: this membership's entry for ``platform`` is ``token``."""
    return Membership.device_tokens[platform]["token"].astext == token


async def _lock_other_holders(
    ctrl_db: AsyncSession, *, platform: str, token: str, own_membership_id: uuid.UUID
) -> list[uuid.UUID]:
    """Row-lock the caller's membership and every membership holding
    ``(platform, token)``, on any account; return the ids of the others.

    Lock order: all of them together, by id, in one statement, so two phones
    trading places between two workspaces lock the same rows the same way
    round instead of each holding its own row and waiting for the other's.

    The rows are found by the stored value, with no index. ``memberships``
    holds one row per person per workspace and grows with people, not with
    activity, and a phone makes this call when it signs in or its id
    rotates. One sequential pass measured about 20 ms at 100,000 rows, a
    third of them holding a device. An expression index on the two platform
    keys is the next step if the table outgrows that.
    """
    locked = (
        (
            await ctrl_db.execute(
                select(Membership.id)
                .where((Membership.id == own_membership_id) | _holds_device(platform, token))
                .order_by(Membership.id)
                .with_for_update()
            )
        )
        .scalars()
        .all()
    )
    return [mid for mid in locked if mid != own_membership_id]


async def _release_device(
    ctrl_db: AsyncSession, *, platform: str, token: str, membership_ids: list[uuid.UUID]
) -> None:
    """Remove ``(platform, token)`` from ``membership_ids``, in the caller's
    transaction.

    A device is registered to one membership at a time (decisions
    §755): the phone is in one person's hand and signed in to one
    workspace, so the registration it makes now ends any it left behind.
    Nothing is returned, logged or audited about the rows touched: which
    other workspace or account held the device is not the caller's to learn,
    and a registration elsewhere is not that workspace's to be told.
    """
    if not membership_ids:
        return
    # The value is tested again: a row waited for may have been given another
    # device in the meantime, and that one stays.
    await ctrl_db.execute(
        update(Membership)
        .where(Membership.id.in_(membership_ids), _holds_device(platform, token))
        .values(device_tokens=Membership.device_tokens.op("-")(cast(platform, Text)))
        .execution_options(synchronize_session=False)
    )


@router.post(
    "/device-token",
    response_model=DeviceTokenResponse,
    responses=refusal_responses({409: "The caller is no longer a member of the workspace."}),
)
async def register_device_token(
    body: DeviceTokenRegister,
    ctrl_db: AsyncSession = Depends(get_control_db),
    user: User = Depends(require_roles(*ALL_ROLES)),
):
    """Register (or re-register) this device's push token for the membership
    the caller is signed in to, and for no other.

    The notification dispatcher's push leg sends a workspace's notices only
    to the devices registered for the recipient's membership in THAT
    workspace (``services/push_adapters``; docs/notifications.md § Mobile
    push). A phone signed in to workspace A therefore gets A's pushes and
    not B's; the app unregisters (``DELETE``) on sign-out and on leaving for
    another workspace, and registers again where it signs in.

    A device is registered to one membership at a time (decisions
    §755):
    the same ``(platform, token)`` is removed from every OTHER membership,
    on any account, in this same transaction. A phone that changed workspace
    or changed hands without a clean sign-out stops receiving the previous
    workspace's notices the moment it registers anywhere.

    The entry records the registering session's JTI (decisions §807); the
    dispatcher pushes to it only while that session is live.

    Upsert semantics: a membership has at most one stored token per platform.
    FCM tokens rotate (app reinstall, OS-level refresh), so a fresh
    registration REPLACES whatever was stored for that platform rather than
    accumulating — an old, unregistered token would otherwise sit there as a
    dead target forever.
    """
    now = datetime.now(UTC)
    await _lock_device(ctrl_db, body.platform, body.token)
    elsewhere = await _lock_other_holders(
        ctrl_db, platform=body.platform, token=body.token, own_membership_id=user.membership.id
    )
    # Before anything is removed: an ended membership registers nothing, so
    # it must not take the device away from where it is registered either.
    target = await _own_membership_for_write(ctrl_db, user)
    await _release_device(
        ctrl_db, platform=body.platform, token=body.token, membership_ids=elsewhere
    )
    tokens = dict(target.device_tokens or {})
    # The registering session rides on the entry (decisions §807): the
    # dispatcher sends to it only while that session is live, and drops it
    # once the session has ended however it ended, so a phone whose session
    # expired or was revoked elsewhere stops receiving this workspace's
    # notices even if it never makes another request.
    tokens[body.platform] = {
        "token": body.token,
        "updated_at": now.isoformat(),
        "jti": getattr(user, "session_jti", None),
    }
    target.device_tokens = tokens
    await ctrl_db.commit()

    return DeviceTokenResponse(platform=body.platform, updated_at=now)


@router.delete("/device-token", status_code=204)
async def unregister_device_token(
    platform: DevicePlatform = Query(...),
    ctrl_db: AsyncSession = Depends(get_control_db),
    user: User = Depends(require_roles(*ALL_ROLES)),
):
    """Unregister the caller's push device for ``platform`` in the membership
    this session is signed in to: that workspace stops pushing to the phone.

    The app calls it before signing out and before switching workspace. Only
    the caller's own registration in the current membership can be named
    (the platform is the whole key; there is no token or id to guess), and
    removing one that is not there is a 204 too, so a retry is harmless.
    The platform travels in the query string and the token never does: a
    device token must not reach an access log.
    """
    # An ended membership holds no registration: nothing to remove.
    target = await lock_own_membership(ctrl_db, user)
    if target is not None and platform in (target.device_tokens or {}):
        tokens = dict(target.device_tokens)
        tokens.pop(platform)
        target.device_tokens = tokens
        await ctrl_db.commit()
    return Response(status_code=204)


@router.post("/read-all", response_model=ReadAllResponse)
async def mark_all_read(
    db: AsyncSession = Depends(get_tenant_db),
    user: User = Depends(require_roles(*ALL_ROLES)),
):
    """Mark every unread notification for the current user as read."""
    now = datetime.now(UTC)
    result = await db.execute(
        update(Notification)
        .where(
            Notification.recipient_user_id == user.id,
            Notification.read_at.is_(None),
        )
        .values(read_at=now)
    )
    await db.commit()
    return ReadAllResponse(updated=int(result.rowcount or 0))


@router.post(
    "/{notification_id}/read",
    response_model=MarkReadResponse,
    responses=refusal_responses({404: "No such notification."}),
)
async def mark_read(
    notification_id: uuid.UUID,
    db: AsyncSession = Depends(get_tenant_db),
    user: User = Depends(require_roles(*ALL_ROLES)),
):
    """Mark one notification read. 404 for missing OR another user's row —
    same response either way so it can't enumerate other users' ids."""
    result = await db.execute(
        select(Notification).where(
            Notification.id == notification_id,
            Notification.recipient_user_id == user.id,
        )
    )
    n = result.scalar_one_or_none()
    if n is None:
        raise HTTPException(status_code=404, detail="Notification not found")

    # Naturally idempotent — re-marking a read row is a no-op.
    if n.read_at is None:
        n.read_at = datetime.now(UTC)
        await db.commit()

    return MarkReadResponse(id=n.id, read_at=n.read_at)
