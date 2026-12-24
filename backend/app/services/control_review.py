"""Settings that weaken a payment control, listed for review when their writer
leaves (``docs/decisions.md`` §948).

``services/config_suspension`` switches an access-bearing setting off when the
dependent person who wrote it leaves. A CONTROL (who must approve, how a
payment is sent, what a changed bank account is checked against) cannot be
switched off that way: there is no safe value to put in its place, and turning
a rail off stops payments. So a control keeps its value. Its writer is recorded
in the same table (``workspace_config_writes``, kind ``control``), and when a
dependent writer's membership ends the row is FLAGGED: listed in the trail and
on the Suspended settings page until the workspace's owner or an independent
admin confirms it there.

Flagged is ``suspended_by_event`` set with ``suspended_at`` NULL, so no reader
of a suspension ever sees a control. As with a suspension, no save lifts it.

**The exceptions** are the two segregation opt-outs, the exception queue's
(``settings.exceptions.require_segregation: false``) and the payment runs'
(``settings.payments.require_run_segregation: false``), which do have a safe
value, on. While one is flagged every reader takes it as on. They are
synchronous reads of ``Organization.settings`` on the money path, so the flag
travels in the settings themselves: :data:`MARKER_KEY` is written by the
transaction that flags the row, and removed by the one that confirms it, both
under the organisation's row lock. A reader therefore sees the opt-out and its
flag in one row version, or neither, with no query of its own. The marker is a
top-level key, so nothing that rewrites the opt-out's own block can drop it,
and ``PATCH /api/organization`` refuses to change it.

What is recorded, by ``item_key``:

* ``cfo_approval_above``: ``payments.cfo_approval_above``;
* ``workflow:<id>`` / ``experiment:<id>``: what decides who approves, and
  whether anyone does, in a workflow's steps or an experiment's two arms;
* ``exception_segregation`` / ``run_segregation``: the opt-outs above;
* ``payment_rail``: the processors and the card issuer, their environment,
  whose credentials issue the cards, and whether payments are only recorded;
* ``originating_account``: the accounts money is sent from (none of them a
  credential);
* ``bank_change_check``: ``fraud_rules.bank_change_enabled``;
* ``bank_change_role:<id>``: a custom role that may approve a vendor's bank
  change.
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Iterable, Mapping
from datetime import UTC, datetime, timedelta
from decimal import Decimal, InvalidOperation

from sqlalchemy import delete, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm.attributes import flag_modified

from app.models.organization import Organization
from app.models.workspace_config_write import WorkspaceConfigWrite
from app.services import config_suspension
from app.services.config_suspension import KIND_CONTROL
from app.utils.bank_masking import mask_secret

logger = logging.getLogger(__name__)

CFO_APPROVAL = "cfo_approval_above"
EXCEPTION_SEGREGATION = "exception_segregation"
RUN_SEGREGATION = "run_segregation"
PAYMENT_RAIL = "payment_rail"
ORIGINATING_ACCOUNT = "originating_account"
BANK_CHANGE_CHECK = "bank_change_check"
WORKFLOW_PREFIX = "workflow:"
EXPERIMENT_PREFIX = "experiment:"
BANK_CHANGE_ROLE_PREFIX = "bank_change_role:"

#: Controls held by one value: a save that changes it replaces all of it.
_SINGLE_VALUED = frozenset(
    {CFO_APPROVAL, EXCEPTION_SEGREGATION, RUN_SEGREGATION, BANK_CHANGE_CHECK}
)
#: The opt-outs that read as on while they are flagged.
HELD_ON = frozenset({EXCEPTION_SEGREGATION, RUN_SEGREGATION})

#: ``Organization.settings`` key: ``{"exception_segregation": true}`` while that
#: opt-out is flagged, and likewise for the other. Written here only.
MARKER_KEY = "control_review"

#: How old a record is before its missing workflow is taken as deleted rather
#: than still being saved.
GONE_AFTER = timedelta(hours=1)

#: What an on/off control's target reads; the page translates them.
ON, OFF = "on", "off"

_RAIL_KEYS = frozenset({"mode", "program_type", "provider", "region", "sandbox"})
_ACCOUNT_KEYS = frozenset(
    {
        "account_id",
        "account_number",
        "bank_account_id",
        "check_account_number",
        "client_id",
        "customer_hash_id",
        "financial_account_id",
        "nacha",
        "org_id",
        "originating_account_id",
        "source_funding_source",
        "wallet_hash_id",
    }
)
#: The originating values that name nobody's account, shown as they are.
_ACCOUNT_NAMES = frozenset({"bank_name", "company_name", "offset_account_type"})


# ---------------------------------------------------------------------------
# The marker
# ---------------------------------------------------------------------------


def segregation_flagged(org_settings: dict | None, control: str = EXCEPTION_SEGREGATION) -> bool:
    """Whether this opt-out (:data:`HELD_ON`) is flagged for review, and so
    reads as on. Pure; the settings are the caller's own."""
    marker = (org_settings or {}).get(MARKER_KEY)
    return isinstance(marker, Mapping) and bool(marker.get(control))


def refuse_marker_change(incoming: dict, stored: dict | None) -> None:
    """Keep ``PATCH /api/organization`` from writing the marker: the stored
    value sent back is dropped from the save, any other is a 422. Mutates
    ``incoming``."""
    from fastapi import HTTPException

    if MARKER_KEY not in incoming:
        return
    if incoming[MARKER_KEY] != (stored or {}).get(MARKER_KEY):
        raise HTTPException(
            status_code=422,
            detail=(
                f"{MARKER_KEY} is set by the platform. A flagged control is confirmed "
                "through /api/organization/suspended-config."
            ),
        )
    del incoming[MARKER_KEY]


def set_segregation_marker(org: Organization, control: str, flagged: bool) -> None:
    """Write or remove one opt-out's marker. The caller holds ``org``'s row lock."""
    if segregation_flagged(org.settings, control) == flagged:
        return
    settings_ = dict(org.settings or {})
    marker = dict(settings_.get(MARKER_KEY) or {})
    if flagged:
        marker[control] = True
    else:
        marker.pop(control, None)
    if marker:
        settings_[MARKER_KEY] = marker
    else:
        settings_.pop(MARKER_KEY, None)
    org.settings = settings_
    flag_modified(org, "settings")


# ---------------------------------------------------------------------------
# What each control holds
# ---------------------------------------------------------------------------


def _blank(value: object) -> bool:
    return value is None or value == "" or value == {} or value == []


def _leaves(node: object, keys: frozenset[str], path: str = "") -> dict[str, object]:
    """The non-blank values under ``keys`` anywhere in a rail block, by path. A
    multi-route entry is keyed by its provider, so moving one is no change of
    what it holds."""
    if not isinstance(node, Mapping):
        return {}
    out: dict[str, object] = {}
    for key, value in node.items():
        if key in keys:
            if not _blank(value):
                out[f"{path}{key}"] = value
        elif isinstance(value, Mapping):
            out |= _leaves(value, keys, f"{path}{key}.")
        elif isinstance(value, list):
            for i, entry in enumerate(value):
                if isinstance(entry, Mapping):
                    out |= _leaves(entry, keys, f"{path}{key}.{entry.get('provider') or i}.")
    return out


def _rail_values(rails: Mapping) -> dict[str, object]:
    """The rail selection, without what an unset key already means: the
    settings page sends every field of the block, so its first save of another
    field would otherwise read as choosing a rail."""
    from app.services.provider_credentials import _RAIL_SANDBOX_DEFAULT

    unset = {
        "provider": "mock",
        "mode": "processor",
        "region": "US",
        "program_type": "platform",
    }
    out = {}
    for path, value in _leaves(rails, _RAIL_KEYS).items():
        block, name = path.split(".", 1)[0], path.rsplit(".", 1)[-1]
        if name == "sandbox":
            if bool(value) == _RAIL_SANDBOX_DEFAULT[block]:
                continue
        elif value == unset[name]:
            continue
        out[path] = value
    return out


def _amount(value: object) -> object:
    """A stored amount compared as a number: ``10000`` and ``10000.0`` agree."""
    try:
        return Decimal(str(value))
    except InvalidOperation:
        return str(value)


def control_values(org_settings: dict | None) -> dict[str, dict[str, object]]:
    """What each control in ``Organization.settings`` holds, by ``item_key``.
    An empty dict is its unset or default state. The off switches are read as
    their enforcing code reads them."""
    from app.services.invoice_warnings import DEFAULT_FRAUD_RULES

    s = org_settings or {}

    def block(name: str) -> Mapping:
        value = s.get(name)
        return value if isinstance(value, Mapping) else {}

    threshold = block("payments").get("cfo_approval_above")
    check = block("fraud_rules").get(
        "bank_change_enabled", DEFAULT_FRAUD_RULES["bank_change_enabled"]
    )
    rails = {"payments": s.get("payments"), "cards": s.get("cards")}
    return {
        CFO_APPROVAL: {} if _blank(threshold) else {"above": _amount(threshold)},
        EXCEPTION_SEGREGATION: (
            {"off": True} if block("exceptions").get("require_segregation", True) is False else {}
        ),
        RUN_SEGREGATION: (
            {"off": True} if block("payments").get("require_run_segregation", True) is False else {}
        ),
        PAYMENT_RAIL: _rail_values(rails),
        ORIGINATING_ACCOUNT: _leaves(rails, _ACCOUNT_KEYS),
        BANK_CHANGE_CHECK: {} if check else {"off": True},
    }


def approval_controls(steps_config: object) -> list:
    """What in ``steps_config`` decides who approves an invoice, and whether
    anyone does: its approval, extraction (auto-approval) and condition steps.
    An approval step is read through its schema, so filling in a default or
    writing an amount another way is not a change."""
    from pydantic import ValidationError

    from app.schemas.workflow import ApprovalStepConfig, ExtractionStepConfig
    from app.services.workflow_step_types import resolve_step_type

    models = {"approval": ApprovalStepConfig, "extraction": ExtractionStepConfig}
    steps = steps_config.get("steps") if isinstance(steps_config, Mapping) else None
    out = []
    for step in steps if isinstance(steps, list) else []:
        if not isinstance(step, Mapping):
            continue
        kind = resolve_step_type(step.get("type"))
        if kind not in {"approval", "extraction", "condition"}:
            continue
        config = step.get("config")
        if kind in models:
            try:
                config = models[kind].model_validate(config or {}).model_dump()
            except ValidationError:
                pass
        out.append((kind, step.get("enabled", True), config))
    return out


# ---------------------------------------------------------------------------
# Recording the writer
# ---------------------------------------------------------------------------


async def record_settings_changes(
    db: AsyncSession, *, org_id: uuid.UUID, before: dict | None, after: dict | None, writer
) -> None:
    """``writer`` saved ``Organization.settings``: record them as the writer of
    each control whose value the save changed. In the caller's transaction."""
    old, new = control_values(before), control_values(after)
    for key, value in new.items():
        if value == old[key]:
            continue
        await config_suspension.record_write(
            db,
            org_id=org_id,
            kind=KIND_CONTROL,
            item_key=key,
            writer=writer,
            # Nothing was set before: every value it holds now is this save's.
            replaces_all=key in _SINGLE_VALUED or not old[key],
        )


async def record_bank_change_role(
    db: AsyncSession, *, role, before: Iterable[str] | None, writer
) -> None:
    """``writer`` saved a custom role: recorded when that gave it, or took from
    it, the approval of a vendor's bank change. In the caller's transaction."""
    from app.api.permissions import PERM_VENDOR_BANK_CHANGE_APPROVE

    had = PERM_VENDOR_BANK_CHANGE_APPROVE in (before or ())
    if had == (PERM_VENDOR_BANK_CHANGE_APPROVE in (role.permissions or ())):
        return
    await config_suspension.record_write(
        db,
        org_id=role.organization_id,
        kind=KIND_CONTROL,
        item_key=f"{BANK_CHANGE_ROLE_PREFIX}{role.id}",
        writer=writer,
        label=role.name,
        replaces_all=True,
    )


async def record_approval_steps(
    *,
    org_id: uuid.UUID,
    item_key: str,
    label: str,
    writer,
    before: Iterable[object] = (),
    after: Iterable[object],
    in_force: bool = False,
    created: bool = False,
) -> None:
    """``writer`` is saving a workflow's or an experiment's steps: record them
    when what decides an approval changes, or when these steps start to govern
    invoices (``in_force``).

    The steps are in the tenant's database and the record is not, so call this
    BEFORE committing them: it commits on its own session, and a failure
    refuses the save. The other way round a control could change with nobody
    named for it."""
    from app.database import control_session_factory

    controls = [approval_controls(c) for c in after]
    if created:
        changed = any(controls)
    else:
        changed = in_force or controls != [approval_controls(c) for c in before]
    if not changed:
        return
    async with control_session_factory() as control:
        await config_suspension.record_write(
            control,
            org_id=org_id,
            kind=KIND_CONTROL,
            item_key=item_key,
            writer=writer,
            label=label,
            replaces_all=created,
        )
        await control.commit()


async def forget(org_id: uuid.UUID, *item_keys: str) -> None:
    """These workflows or experiments are gone (their deletion committed).
    Best effort: the deletion has landed whatever happens here, and
    :func:`drop_gone` clears a record this leaves behind."""
    from app.database import control_session_factory

    if not item_keys:
        return
    try:
        async with control_session_factory() as control:
            for key in item_keys:
                await config_suspension.record_removed(
                    control, org_id=org_id, kind=KIND_CONTROL, item_key=key
                )
            await control.commit()
    except Exception as exc:  # noqa: BLE001 — never fails a deletion that landed
        logger.error(
            "Control records of deleted items not removed (org=%s, items=%d): %s",
            org_id,
            len(item_keys),
            type(exc).__name__,
        )


async def _governing(org: Organization, keys: Iterable[str]) -> set[str] | None:
    """Which of these ``workflow:`` / ``experiment:`` keys name something that
    still exists (an experiment: and is not concluded). None when the tenant's
    database cannot be read."""
    from sqlalchemy.ext.asyncio import async_sessionmaker

    from app.database import get_tenant_engine
    from app.models.workflow import WorkflowDefinition
    from app.models.workflow_experiment import WorkflowExperiment

    def ids(prefix: str) -> list[uuid.UUID]:
        return [uuid.UUID(k.removeprefix(prefix)) for k in keys if k.startswith(prefix)]

    try:
        async with async_sessionmaker(get_tenant_engine(org.db_name))() as db:
            workflows = await db.execute(
                select(WorkflowDefinition.id).where(
                    WorkflowDefinition.organization_id == org.id,
                    WorkflowDefinition.id.in_(ids(WORKFLOW_PREFIX)),
                )
            )
            experiments = await db.execute(
                select(WorkflowExperiment.id).where(
                    WorkflowExperiment.organization_id == org.id,
                    WorkflowExperiment.id.in_(ids(EXPERIMENT_PREFIX)),
                    WorkflowExperiment.status != "concluded",
                )
            )
            return {f"{WORKFLOW_PREFIX}{i}" for i in workflows.scalars()} | {
                f"{EXPERIMENT_PREFIX}{i}" for i in experiments.scalars()
            }
    except Exception as exc:  # noqa: BLE001 — then every record is shown
        logger.warning("Control records not checked (org=%s): %s", org.id, type(exc).__name__)
        return None


async def drop_gone(
    db: AsyncSession, org: Organization, rows: list[WorkspaceConfigWrite]
) -> list[WorkspaceConfigWrite]:
    """``rows`` without the workflows and experiments that no longer exist.
    Their records are deleted too, so the count in the notice follows; one
    written within :data:`GONE_AFTER` is only left out, because a record is
    committed before the workflow it is for. Commits what it deletes."""
    keys = {
        r.item_key
        for r in rows
        if r.kind == KIND_CONTROL and r.item_key.startswith((WORKFLOW_PREFIX, EXPERIMENT_PREFIX))
    }
    if not keys:
        return rows
    there = await _governing(org, keys)
    if there is None:
        return rows
    gone = keys - there
    if not gone:
        return rows
    await db.execute(
        delete(WorkspaceConfigWrite).where(
            WorkspaceConfigWrite.organization_id == org.id,
            WorkspaceConfigWrite.kind == KIND_CONTROL,
            WorkspaceConfigWrite.item_key.in_(gone),
            WorkspaceConfigWrite.written_at < datetime.now(UTC) - GONE_AFTER,
        )
    )
    await db.commit()
    return [r for r in rows if r.kind != KIND_CONTROL or r.item_key not in gone]


# ---------------------------------------------------------------------------
# Flagging and confirming
# ---------------------------------------------------------------------------


async def flag_for_review(
    db: AsyncSession,
    *,
    org_id: uuid.UUID,
    leaver_ids: Iterable[uuid.UUID],
    dependents_too: bool,
    reason: str,
    event: str,
) -> list[dict]:
    """These people's memberships ended: flag the controls they wrote, and
    describe them for the trail. In the caller's transaction.

    ``dependents_too`` is the partner path (``suspend_dependent_writes``'s
    rule): everything the leavers wrote, and what any dependent person wrote.
    Without it, only what the leavers wrote while dependent
    (``suspend_writes_of``'s). A segregation opt-out that is not in use
    weakens nothing and is left alone."""
    dependent = WorkspaceConfigWrite.written_by_independent.is_not(True)
    wrote = WorkspaceConfigWrite.written_by_id.in_(list(leaver_ids))
    known = WorkspaceConfigWrite.written_by_id.is_not(None)
    query = (
        select(WorkspaceConfigWrite)
        .where(
            WorkspaceConfigWrite.organization_id == org_id,
            WorkspaceConfigWrite.kind == KIND_CONTROL,
            WorkspaceConfigWrite.suspended_by_event.is_(None),
            or_(wrote, known & dependent) if dependents_too else wrote & dependent,
        )
        .order_by(WorkspaceConfigWrite.item_key)
    )
    await db.flush()
    if (await db.execute(query.limit(1))).first() is None:
        return []
    # The organisation before its rows, as a settings save takes them. NO KEY
    # UPDATE: every settings writer waits for it, and it is never stronger
    # than the lock a removal already holds (`services/workspace_locks`).
    org = (
        await db.execute(
            select(Organization)
            .where(Organization.id == org_id)
            .with_for_update(key_share=True)
            .execution_options(populate_existing=True)
        )
    ).scalar_one()
    rows = (
        (await db.execute(query.with_for_update().execution_options(populate_existing=True)))
        .scalars()
        .all()
    )
    flagged = []
    for row in rows:
        if row.item_key in HELD_ON:
            if not control_values(org.settings)[row.item_key]:
                continue
            set_segregation_marker(org, row.item_key, True)
        row.suspended_reason = reason[:50]
        row.suspended_by_event = event[:100]
        flagged.append(config_suspension.describe(row, for_audit=True))
    await db.flush()
    return flagged


async def target_of(db: AsyncSession, org: Organization, row: WorkspaceConfigWrite) -> str | None:
    """The control's present value, for the person confirming it: ``on`` /
    ``off`` or the masked accounts. None for the threshold and the rails, which
    :func:`detail_of` gives in parts to label and format, and for a workflow or
    an experiment, which the page links to instead."""
    key = row.item_key
    if key.startswith(BANK_CHANGE_ROLE_PREFIX):
        from app.api.permissions import PERM_VENDOR_BANK_CHANGE_APPROVE
        from app.models.user import Role

        permissions = (
            await db.execute(
                select(Role.permissions).where(
                    Role.id == uuid.UUID(key.removeprefix(BANK_CHANGE_ROLE_PREFIX)),
                    Role.organization_id == org.id,
                )
            )
        ).scalar_one_or_none()
        return ON if PERM_VENDOR_BANK_CHANGE_APPROVE in (permissions or ()) else OFF
    values = control_values(org.settings).get(key)
    if values is None:
        return None
    if key in HELD_ON or key == BANK_CHANGE_CHECK:
        return OFF if values else ON
    if key != ORIGINATING_ACCOUNT:
        return None
    return " · ".join(_account_lines(values)) or None


def detail_of(org: Organization, row: WorkspaceConfigWrite) -> dict:
    """The threshold with its currency, or each rail in parts: what
    :func:`target_of` cannot say in one untranslated string. Empty for every
    other item."""
    if row.kind != KIND_CONTROL:
        return {}
    if row.item_key == CFO_APPROVAL:
        from app.services.currency_conversion import resolve_reporting_currency
        from app.utils.currency_code import iso_currency_or_none

        above = control_values(org.settings)[CFO_APPROVAL].get("above")
        return {
            "amount": None if above is None else str(above),
            "currency": iso_currency_or_none(resolve_reporting_currency(org.settings)),
        }
    if row.item_key == PAYMENT_RAIL:
        return {"rails": _rails(org.settings or {})}
    return {}


def _rails(org_settings: Mapping) -> list[dict]:
    """Where payments and cards go now, defaults included: a switch back to
    one is as much to review as a switch away from it."""
    from app.services.card_adapters.dispatcher import get_default_provider
    from app.services.provider_credentials import _RAIL_SANDBOX_DEFAULT

    def block(name: str) -> Mapping:
        value = org_settings.get(name)
        return value if isinstance(value, Mapping) else {}

    def text(value: object) -> str | None:
        return (value.strip() or None) if isinstance(value, str) else None

    def rail(name: str, cfg: Mapping, **parts) -> dict:
        sandbox = bool(cfg.get("sandbox", _RAIL_SANDBOX_DEFAULT[name]))
        return {
            "rail": name,
            "provider": text(cfg.get("provider")),
            "environment": "sandbox" if sandbox else "live",
            **parts,
        }

    payments, cards = block("payments"), block("cards")
    record_only = payments.get("mode") == "record_only"
    out = [rail("payments", payments, mode="record_only" if record_only else "processor")]
    routes = payments.get("providers")
    for route in routes if isinstance(routes, list) else []:
        if isinstance(route, Mapping):
            out.append(rail("payments", route))
    if cards:
        region = text(cards.get("region")) or "US"
        byok = cards.get("program_type") == "byok"
        entry = rail("cards", cards, region=region, program="byok" if byok else "platform")
        if entry["provider"] is None:
            entry |= {"provider": get_default_provider(region), "provider_auto": True}
        out.append(entry)
    return out


def _account_lines(values: Mapping) -> list[str]:
    lines: list[str] = []
    for path, value in values.items():
        name = path.rsplit(".", 1)[-1]
        if isinstance(value, Mapping):
            lines += _account_lines({k: v for k, v in value.items() if not _blank(v)})
        elif name in _ACCOUNT_NAMES:
            lines.append(str(value))
        elif masked := mask_secret(value):
            lines.append(masked)
    return list(dict.fromkeys(lines))
