"""Hand the approvals waiting on a person who is going to the workspace's owner
(``docs/decisions.md`` §868).

Some of what holds a leave or an erasure (``services/segregation_holds``) was
put on the person by someone else: an invoice assigned to them, a named
approver seat, an active workflow that names them. They cannot clear it. When
that is ALL that holds them, the leave or the erasure moves it to the owner.

**All or nothing, per workspace.** :func:`prepare` locks the records, asks
whether the owner can take every one, moves them, and then asks
``segregation_holds`` again on the same transaction: unless nothing at all
rests on the person any more, it undoes its own writes and raises
:class:`CannotHandOver`, and the caller refuses exactly as it would have. The
second question is what makes a race safe: an approval the person gave while
the locks were awaited has made them an approver, which is not handed over.

**Never fewer people.** One id is replaced by another, seat for seat; no
seat, level or required count is dropped. The owner is refused a record when
they could not sign it (``review.segregated_from_approving``, the rule every
assigning door reads, and the CFO and maximum-amount gates for a seat) or
when it already names them, or they already signed it: two seats of one
approval would then belong to one person.

**The frozen snapshot.** ``WorkflowInstance.steps_config_snapshot`` is frozen
so that editing a workflow never changes the rules of an invoice in flight.
Naming the owner where the person was named changes no rule (amounts, levels,
counts and segregation stand), and nothing else could redirect the seat: a
delegation needs the membership that is ending, and every reader of the seat
(the approve door, the queue, the escalation sweep, a re-routed chain) reads
the id there. Only the id is replaced, and the audit row names both.

**Nobody hands a seat to themselves.** When the owner is who asked for the
erasure (``requested_by``), a seat or a workflow is refused: it would be a way
to approve what no other door lets them. An assignment restricts nobody and
still moves.

**The owner stays the owner.** Who that is, is read once, so the caller holds
each workspace's row (``workspace_locks.hold_workspaces``, all of them at once
by id, decisions §872) in its control-plane transaction
from BEFORE :func:`prepare` until after the tenant commit. Before, because the
records are locked in another database, where a wait the other way round would
be a deadlock neither server can see.

The caller owns the commit, so the handover lands with what it is part of.
"""

from __future__ import annotations

import copy
import logging
import uuid
from collections.abc import Collection, Mapping
from dataclasses import dataclass, field

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.services import segregation_holds as holds_

logger = logging.getLogger(__name__)

INVOICE_HANDED_OVER_ACTION = "invoice.approval_handed_over"
WORKFLOW_HANDED_OVER_ACTION = "workflow.approver_handed_over"
EXPERIMENT_HANDED_OVER_ACTION = "workflow_experiment.approver_handed_over"

#: What a chain's state records of the past: never rewritten.
_CHAIN_HISTORY = ("approvals", "escalations")


class CannotHandOver(Exception):
    """Something the person holds cannot go to the owner. Nothing was moved."""


@dataclass(frozen=True)
class _Owner:
    id: uuid.UUID
    full_name: str
    role_names: frozenset[str]


@dataclass
class _Moved:
    """What moved on one invoice."""

    assignment: bool = False
    seat: bool = False


@dataclass
class Handover:
    """A handover applied to ``session`` and not yet committed."""

    session: AsyncSession
    organization_id: uuid.UUID
    person_id: uuid.UUID
    owner_id: uuid.UUID
    org_settings: dict
    invoices: dict[uuid.UUID, _Moved] = field(default_factory=dict)
    workflows: list[uuid.UUID] = field(default_factory=list)
    experiments: list[uuid.UUID] = field(default_factory=list)
    #: ``(workflow name, is an experiment, levels the owner alone now names)``
    #: per workflow or experiment moved, for the admins' notice (§957).
    workflow_notes: list[tuple[str, bool, tuple[int | None, ...]]] = field(default_factory=list)
    #: The admins' notice's outbound legs (email, push), queued on ``session``
    #: by :meth:`_tell_admins`; :meth:`send_admin_notice_with` moves them.
    admin_notice_jobs: list = field(default_factory=list)

    def send_admin_notice_with(self, other: AsyncSession) -> None:
        """Send the admins' email and push when ``other`` commits, not when
        ``session`` does, and never if ``other`` rolls back. For a caller
        whose own change lands in ``other`` after this session commits: a
        leave and an erasure commit the workspace first and the control plane
        last, and the email says the member left or was erased (decisions
        §962, §992). The in-app rows stay in ``session``, with the move they
        describe."""
        from app.services.post_commit import move_post_commit_jobs

        move_post_commit_jobs(self.session, other, self.admin_notice_jobs)
        self.admin_notice_jobs = []

    async def record(self, *, actor_id: uuid.UUID | None, reason: str) -> None:
        """One audit row per record handed over, sent together (decisions
        §1009), then the owner's notifications.
        Apart from :func:`prepare` because an audit row can leave for a queue
        when it is written: with several workspaces, none is written until
        every one of them can hand over."""
        from app.models.invoice import Invoice
        from app.services.audit_dispatch import AuditEvent, dispatch_audit_batch

        who = {
            "from_user_id": str(self.person_id),
            "to_user_id": str(self.owner_id),
            "reason": reason,
        }
        events = [
            AuditEvent(
                correlation_id=uuid.uuid4(),
                actor_id=actor_id,
                action=action,
                entity_type=entity_type,
                entity_id=entity_id,
                details=who,
            )
            for action, entity_type, ids in (
                (WORKFLOW_HANDED_OVER_ACTION, "workflow_definition", self.workflows),
                (EXPERIMENT_HANDED_OVER_ACTION, "workflow_experiment", self.experiments),
            )
            for entity_id in ids
        ]
        rows = (
            (await self.session.execute(select(Invoice).where(Invoice.id.in_(self.invoices))))
            .scalars()
            .all()
        )
        invoices = [
            (invoice, self.invoices[invoice.id])
            for invoice in sorted(rows, key=lambda row: str(row.id))
        ]
        events += [
            AuditEvent(
                correlation_id=invoice.correlation_id,
                actor_id=actor_id,
                action=INVOICE_HANDED_OVER_ACTION,
                entity_type="invoice",
                entity_id=invoice.id,
                details={**who, "assignment": moved.assignment, "approver_seat": moved.seat},
            )
            for invoice, moved in invoices
        ]
        await dispatch_audit_batch(
            self.session, organization_id=self.organization_id, events=events
        )
        for invoice, moved in invoices:
            await self._tell_owner(invoice, moved, actor_id)
        await self._tell_admins(actor_id)

    async def _tell_admins(self, actor_id: uuid.UUID | None) -> None:
        """Tell the workspace's admins which workflows now name the owner, and
        each level that names the owner alone (decisions §957): an invoice the
        owner enters there is refused to its one approver by segregation of
        duties and waits until an admin adds another. In the caller's
        transaction, in a savepoint; the in-app rows land with its commit and
        the emails and pushes go out after it (``notify_event``), or after
        another session's commit (:meth:`send_admin_notice_with`). Never
        raises: a notification does not undo a leave."""
        from app.api.deps import ROLE_ADMIN
        from app.models.notification import EVENT_APPROVALS_HANDED_OVER
        from app.services.notification_dispatch import notify_event, resolve_role_user_ids
        from app.services.notification_templates import render_approvals_handed_over
        from app.services.post_commit import queued_post_commit_factories

        if not self.workflow_notes:
            return
        notes = list(self.workflow_notes)

        def _render(locale: str | None = None):
            return render_approvals_handed_over(workflows=notes, locale=locale)

        try:
            async with self.session.begin_nested():
                recipients = [
                    uid
                    for uid in await resolve_role_user_ids(self.organization_id, ROLE_ADMIN)
                    if uid != self.person_id
                ]
                before = queued_post_commit_factories(self.session)
                await notify_event(
                    self.session,
                    correlation_id=uuid.uuid4(),
                    organization_id=self.organization_id,
                    event_type=EVENT_APPROVALS_HANDED_OVER,
                    entity_id=(self.workflows or [None])[0],
                    entity_type="workflow_definition",
                    recipient_user_ids=recipients,
                    rendered=_render(),
                    localized=_render,
                    actor_id=actor_id,
                )
                self.admin_notice_jobs = [
                    job
                    for job in queued_post_commit_factories(self.session)
                    if not any(job is old for old in before)
                ]
        except Exception as exc:  # noqa: BLE001
            logger.warning(
                "handover notice to admins failed for org=%s (%s)",
                self.organization_id,
                type(exc).__name__,
            )

    async def _tell_owner(self, invoice, moved: _Moved, actor_id: uuid.UUID | None) -> None:
        """The assignment notification, when the invoice awaits the owner now.
        A seat on a later level is announced when its turn comes, as any is.
        Never raises: a notification does not undo a leave."""
        from app.models.notification import EVENT_INVOICE_ASSIGNED
        from app.services.notification_dispatch import notify_event
        from app.services.notification_templates import InvoiceContext
        from app.services.payment_runs import payable_currency_code
        from app.services.review import (
            approval_message_facts,
            awaiting_review,
            resolve_approval_config,
        )
        from app.services.review_notifications import awaiting_seats
        from app.services.workflow_engine import get_workflow_instance

        if not awaiting_review(invoice):
            return
        try:
            async with self.session.begin_nested():
                if not moved.assignment:
                    instance = await get_workflow_instance(self.session, invoice.id)
                    config = await resolve_approval_config(self.session, invoice, instance)
                    seats = awaiting_seats(instance, invoice, config, self.org_settings) or ()
                    if str(self.owner_id) not in {str(seat) for seat in seats}:
                        return
                await notify_event(
                    self.session,
                    correlation_id=invoice.correlation_id,
                    organization_id=self.organization_id,
                    event_type=EVENT_INVOICE_ASSIGNED,
                    entity_id=invoice.id,
                    recipient_user_ids=[self.owner_id],
                    invoice_ctx=InvoiceContext(
                        invoice_number=invoice.invoice_number,
                        vendor_name=invoice.vendor_name,
                        amount=invoice.amount,
                        currency=payable_currency_code(invoice.currency),
                    ),
                    action_facts=await approval_message_facts(self.session, invoice),
                    actor_id=actor_id,
                )
        except Exception as exc:  # noqa: BLE001
            logger.warning(
                "handover notification failed for invoice=%s (%s)", invoice.id, type(exc).__name__
            )


def owner_alone_levels(steps_config: object, owner_id: uuid.UUID) -> tuple[int | None, ...]:
    """Where ``steps_config``'s approval step names ``owner_id`` and nobody
    else: each chain level by its number from 1, ``None`` for a ``specific``
    step. A level that names nobody is open to anyone who may approve, so it
    is not one of them (decisions §957)."""
    from app.services.approval_chain import UnreadableApprovalStep, specific_approver_ids
    from app.services.workflow_step_types import step_config

    config = step_config(steps_config, "approval")
    owner = {str(owner_id)}
    if config.get("approver_strategy") == "chain":
        levels = config.get("approval_chain")
        return tuple(
            number
            for number, level in enumerate(levels if isinstance(levels, list) else [], 1)
            if isinstance(level, Mapping)
            and isinstance(level.get("approver_ids"), list)
            and {str(x) for x in level["approver_ids"]} == owner
        )
    if config.get("approver_strategy") == "specific":
        try:
            return (None,) if set(specific_approver_ids(config)) == owner else ()
        except UnreadableApprovalStep:
            return ()
    return ()


def _replaced(node: object, old: str, new: str, *, skip: Collection[str] = ()) -> object:
    """``node`` with every string equal to ``old`` replaced, the keys in
    ``skip`` left as they are: the writing half of
    ``segregation_holds._mentions``."""
    if isinstance(node, str):
        return new if node == old else node
    if isinstance(node, Mapping):
        return {
            key: value if key in skip else _replaced(value, old, new, skip=skip)
            for key, value in node.items()
        }
    if isinstance(node, (list, tuple)):
        return [_replaced(value, old, new, skip=skip) for value in node]
    return node


async def _owner_and_settings(
    organization_id: uuid.UUID, person_id: uuid.UUID
) -> tuple[_Owner, dict, bool]:
    """The workspace's owner if they can take approvals at all, its settings,
    and whether the person is a CFO there. On a session of its own: loading a
    member binds the account to that workspace's membership, which must not
    happen to an account the caller holds."""
    from app.database import control_session_factory
    from app.models.membership import Membership
    from app.models.organization import Organization
    from app.services.admin_lockout import role_names_for
    from app.services.delegation import can_approve
    from app.services.memberships import bound_members, members_query

    async with control_session_factory() as control:
        org = await control.get(Organization, organization_id)
        if org is None or org.owner_membership_id is None:
            raise CannotHandOver("the workspace has no owner")
        found = await bound_members(
            control,
            members_query(organization_id).where(Membership.id == org.owner_membership_id),
        )
        if not found or found[0].id == person_id or not can_approve(found[0]):
            raise CannotHandOver("the owner cannot take approvals")
        owner = _Owner(
            found[0].id, found[0].full_name, frozenset(role.name for role in found[0].roles)
        )
        person_is_cfo = "cfo" in await role_names_for(control, person_id, organization_id)
        return owner, dict(org.settings or {}), person_is_cfo


def _refuse_cfo_seat(config: Mapping, owner: _Owner, *, person_is_cfo: bool) -> None:
    """A CFO's seat on an approval with a CFO limit stays with a CFO, whatever
    the amount is now: an invoice's is 0 until it is read."""
    if (
        config.get("require_cfo_above") is not None
        and person_is_cfo
        and "cfo" not in owner.role_names
    ):
        raise CannotHandOver("this approval may need the person's CFO signature")


async def prepare(
    session: AsyncSession,
    *,
    organization_id: uuid.UUID,
    person_id: uuid.UUID,
    requested_by: uuid.UUID | None,
) -> Handover:
    """Move everything waiting on ``person_id`` in this workspace to its owner,
    in ``session``'s open transaction, uncommitted. Raises
    :class:`CannotHandOver`, having changed nothing, unless the person is then
    held by nothing at all."""
    owner, org_settings, person_is_cfo = await _owner_and_settings(organization_id, person_id)
    handover = Handover(session, organization_id, person_id, owner.id, org_settings)
    # A session of its own on the caller's connection, inside a SAVEPOINT: a
    # refusal leaves the caller's transaction as it was, and the holds scan,
    # which expunges what it reads, never touches the caller's rows.
    async with AsyncSession(
        bind=await session.connection(),
        expire_on_commit=False,
        join_transaction_mode="create_savepoint",
    ) as work:
        held, records = await holds_.open_records_seen_by(work, person_id)
        if not holds_.may_be_handed_over(held):
            raise CannotHandOver("something else holds the person")
        await _move_invoices(
            work,
            handover,
            owner,
            records.get(holds_.KIND_OPEN_APPROVALS, set()),
            person_is_cfo=person_is_cfo,
        )
        await _move_workflows(
            work,
            handover,
            owner,
            records.get(holds_.KIND_WORKFLOW_APPROVER, set()),
            person_is_cfo=person_is_cfo,
        )
        if requested_by == owner.id and (
            handover.workflows
            or handover.experiments
            or any(moved.seat for moved in handover.invoices.values())
        ):
            raise CannotHandOver("the owner may not hand a seat to themselves")
        await work.flush()
        left, _ = await holds_.open_records_seen_by(work, person_id)
        if left:
            raise CannotHandOver("something still rests on the person")
        await work.commit()
    return handover


async def _move_invoices(
    work: AsyncSession,
    handover: Handover,
    owner: _Owner,
    invoice_ids: Collection[uuid.UUID],
    *,
    person_is_cfo: bool,
) -> None:
    from app.models.invoice import Invoice
    from app.models.workflow import WorkflowInstance, WorkflowStep
    from app.services.approval_chain import CHAIN_STATE_KEY, approver_ids, chain_state_of
    from app.services.review import (
        _enforce_approval_thresholds,
        resolve_approval_config,
        segregated_from_approving,
    )

    old, new = str(handover.person_id), str(owner.id)
    # The invoice first, then its instance: the order every approval door
    # takes them in. By id, so two handovers cannot wait on each other.
    invoices = (
        (
            await work.execute(
                select(Invoice)
                .where(Invoice.id.in_(invoice_ids))
                .order_by(Invoice.id)
                .with_for_update()
                .execution_options(populate_existing=True)
            )
        )
        .scalars()
        .all()
    )
    for invoice in invoices:
        if invoice.status not in holds_.LIVE_INVOICE_STATUSES:
            continue  # settled while the lock was awaited
        instance = (
            await work.execute(
                select(WorkflowInstance)
                .where(WorkflowInstance.invoice_id == invoice.id)
                .with_for_update()
                .execution_options(populate_existing=True)
            )
        ).scalar_one_or_none()
        if new in await segregated_from_approving(work, invoice):
            raise CannotHandOver("segregation of duties refuses the owner")
        moved = _Moved()

        if invoice.assigned_to_id == handover.person_id:
            moved.assignment = True
            invoice.assigned_to_id = owner.id
            invoice.assigned_to = owner.full_name
            if instance is not None:
                # `review.assign_reviewer` writes one assignment twice, here
                # and on the open step, so the step goes with it.
                for step in (
                    await work.execute(
                        select(WorkflowStep).where(
                            WorkflowStep.instance_id == instance.id,
                            WorkflowStep.assigned_to == handover.person_id,
                            WorkflowStep.completed_at.is_(None),
                        )
                    )
                ).scalars():
                    step.assigned_to = owner.id

        if instance is not None and invoice.status in holds_.AWAITING_APPROVAL_STATUSES:
            snapshot = instance.steps_config_snapshot
            chain = chain_state_of(instance.state_data)
            named = holds_._mentions(snapshot, {old, new}) | holds_._mentions(
                chain, {old, new}, skip=_CHAIN_HISTORY
            )
            if old in named:
                if new in named or new in approver_ids(invoice, instance):
                    raise CannotHandOver("the owner is already on this approval")
                config = await resolve_approval_config(work, invoice, instance)
                _refuse_cfo_seat(config, owner, person_is_cfo=person_is_cfo)
                try:
                    await _enforce_approval_thresholds(
                        work,
                        invoice,
                        set(owner.role_names),
                        org_settings=handover.org_settings,
                        approval_config=config,
                    )
                except HTTPException:
                    raise CannotHandOver("the owner may not approve this amount") from None
                moved.seat = True
                instance.steps_config_snapshot = _replaced(snapshot, old, new)
                if chain:
                    state = copy.deepcopy(instance.state_data)
                    state[CHAIN_STATE_KEY] = _replaced(chain, old, new, skip=_CHAIN_HISTORY)
                    instance.state_data = state

        if moved.assignment or moved.seat:
            handover.invoices[invoice.id] = moved


async def _move_workflows(
    work: AsyncSession,
    handover: Handover,
    owner: _Owner,
    workflow_ids: Collection[uuid.UUID],
    *,
    person_is_cfo: bool,
) -> None:
    from app.models.workflow import WorkflowDefinition
    from app.models.workflow_experiment import WorkflowExperiment
    from app.services.workflow_engine import get_step_config
    from app.services.workflow_versions import snapshot_version

    old, new = str(handover.person_id), str(owner.id)

    def moved(steps_config: dict) -> dict | None:
        """``steps_config`` naming the owner, or None if it names nobody going."""
        named = holds_._mentions(steps_config, {old, new})
        if old not in named:
            return None
        if new in named:
            raise CannotHandOver("the owner is already on this workflow")
        _refuse_cfo_seat(
            get_step_config(steps_config, "approval") or {}, owner, person_is_cfo=person_is_cfo
        )
        return _replaced(steps_config, old, new)

    # The definition, then the experiments on it: the order a new invoice
    # takes them in (`workflow_engine.create_workflow_instance`).
    definitions = (
        (
            await work.execute(
                select(WorkflowDefinition)
                .where(WorkflowDefinition.id.in_(workflow_ids))
                .order_by(WorkflowDefinition.id)
                .with_for_update()
                .execution_options(populate_existing=True)
            )
        )
        .scalars()
        .all()
    )
    for definition in definitions:
        # Counted for an experiment on it, or changed while its lock was awaited.
        steps_config = moved(definition.steps_config) if definition.is_active else None
        if steps_config is None:
            continue
        # The steps as they were, as every edit of a workflow keeps them.
        await snapshot_version(
            work,
            defn=definition,
            org_id=handover.organization_id,
            actor_id=None,
            note="Auto-saved before an approver was handed over",
        )
        definition.steps_config = steps_config
        handover.workflows.append(definition.id)
        handover.workflow_notes.append(
            (definition.name, False, owner_alone_levels(steps_config, owner.id))
        )

    names = {definition.id: definition.name for definition in definitions}
    experiments = (
        (
            await work.execute(
                select(WorkflowExperiment)
                .where(
                    WorkflowExperiment.workflow_definition_id.in_(workflow_ids),
                    WorkflowExperiment.status.in_(("draft", "running")),
                )
                .order_by(WorkflowExperiment.id)
                .with_for_update()
                .execution_options(populate_existing=True)
            )
        )
        .scalars()
        .all()
    )
    for experiment in experiments:
        arms = moved(experiment.config_a), moved(experiment.config_b)
        if arms == (None, None):
            continue
        experiment.config_a = arms[0] or experiment.config_a
        experiment.config_b = arms[1] or experiment.config_b
        handover.experiments.append(experiment.id)
        alone = owner_alone_levels(experiment.config_a, owner.id) + owner_alone_levels(
            experiment.config_b, owner.id
        )
        handover.workflow_notes.append(
            (
                names.get(experiment.workflow_definition_id, ""),
                True,
                tuple(dict.fromkeys(alone)),
            )
        )


async def could_hand_over(
    db_name: str,
    *,
    organization_id: uuid.UUID,
    person_id: uuid.UUID,
    holds: Mapping[str, int],
) -> bool:
    """Whether :func:`prepare` would succeed now for the person asking about
    themselves, found by trying it on a session that is then rolled back. For
    a route that says what holds them before it asks them for a password."""
    if not holds_.may_be_handed_over(holds):
        return False
    async with _session(db_name) as session:
        try:
            await prepare(
                session,
                organization_id=organization_id,
                person_id=person_id,
                requested_by=person_id,
            )
        except CannotHandOver:
            return False
        finally:
            await session.rollback()
    return True


def _session(db_name: str) -> AsyncSession:
    from app.database import get_tenant_engine

    return async_sessionmaker(get_tenant_engine(db_name), expire_on_commit=False)()


async def prepare_in(
    db_name: str,
    *,
    organization_id: uuid.UUID,
    person_id: uuid.UUID,
    requested_by: uuid.UUID | None,
) -> Handover:
    """:func:`prepare` on a session of its own, which the caller commits and
    closes (``handover.session``)."""
    session = _session(db_name)
    try:
        return await prepare(
            session,
            organization_id=organization_id,
            person_id=person_id,
            requested_by=requested_by,
        )
    except BaseException:
        await session.close()
        raise
