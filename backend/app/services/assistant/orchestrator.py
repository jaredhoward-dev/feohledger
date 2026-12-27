"""Assistant orchestrator — the single entry point for a chat turn.

``run_turn`` owns the budget gate, conversation load/create, the tenant-bound +
audited ``run_tool`` closure, adapter dispatch, token accounting, and
persistence. Tenant isolation and audit logging live HERE (not in the adapters),
so a leaked/spoofed header can't widen access and every tool call is logged.
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator

from sqlalchemy import case, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.models.assistant import Conversation, ConversationMessage
from app.models.organization import Organization
from app.models.user import User
from app.services.assistant import usage
from app.services.assistant.base import (
    AssistantReply,
    RunTool,
    StreamDone,
    TextDelta,
    ToolDelta,
    ToolInvocation,
)
from app.services.assistant.dispatcher import get_assistant_adapter
from app.services.assistant.sse import (
    sse_done,
    sse_error,
    sse_text_delta,
    sse_tool_event,
)
from app.services.assistant.tools import TOOL_SPECS, TOOLS
from app.services.audit_dispatch import dispatch_audit
from app.services.inference_geo import inference_geo_for
from app.services.memberships import hold_member

# Cap how much prior context we replay to the adapter.
_HISTORY_TURNS = 20

# The finance-leader-only cash-flow copilot tools. Gated per-call in run_tool by
# both the caller's roles (spec.allowed_roles) and the copilot master switch
# (settings.cashflow_copilot_enabled) — a clerk or a disabled deployment gets a
# clean refusal tool result, never data and never a 500.
_COPILOT_TOOLS = frozenset(
    {
        "get_cashflow_forecast",
        "get_cash_position",
        "run_payment_whatif",
        "optimize_discount_capture",
        "propose_payment_plan",
    }
)


# What a stored turn shows a caller whose CURRENT roles can no longer call one
# of the tools it used (decided per read, not frozen at write time).
WITHHELD_RESULT_ERROR = "Hidden: your current role does not permit this tool."
WITHHELD_ANSWER = "This answer drew on data your current role does not permit, so it is hidden."


# A turn's user and assistant messages are flushed in one transaction, so they
# share `created_at` (the server's `now()` is the transaction's start). Ordering
# on the timestamp alone left the pair in arbitrary order — the replayed history
# could hand the model an assistant answer BEFORE the question it answered. The
# role breaks the tie: within a turn the user's message comes first.
_USER_FIRST = case((ConversationMessage.role == "user", 0), else_=1)
MESSAGE_ORDER = (ConversationMessage.created_at.asc(), _USER_FIRST.asc())
_MESSAGE_ORDER_DESC = (ConversationMessage.created_at.desc(), _USER_FIRST.desc())


def tool_permitted(tool_name: str, held_roles: set[str]) -> bool:
    """The per-tool role gate ``run_tool`` applies, as a predicate on stored
    calls. An unknown tool (renamed / removed since) has no data to protect
    beyond what its stored result holds, so it is withheld too."""
    spec = TOOLS.get(tool_name)
    if spec is None:
        return False
    return spec.allowed_roles is None or not held_roles.isdisjoint(spec.allowed_roles)


def redact_stored_turn(
    content: str, tool_calls: dict | None, held_roles: set[str]
) -> tuple[str, list[dict]]:
    """A stored message as the caller's current roles may see it.

    A conversation keeps each tool's full result, and its prose answer quotes
    from it. Both were written under the roles the caller held THEN; a user
    since demoted (a cfo who is now an ap_clerk) must not re-read a cash
    forecast through their own history that the live tool would now refuse
    them. So for each invocation of a tool the caller can no longer call, the
    call's existence and name stay but its args go, whatever became of the
    call: the args describe the query (a horizon, a filter shape) even when the
    tool failed and stored no result. A call that did store a result loses it
    too, its error becomes the fixed "hidden" sentence, and the answer text that
    cited it is withheld; a failed call's own error is kept (it carries no
    data) and its answer, which drew on nothing from it, stays. Shared by
    ``GET /conversations/{id}`` and the history replayed to the model, so
    neither re-surfaces the figures."""
    invocations = list((tool_calls or {}).get("invocations", []) or [])
    out: list[dict] = []
    withheld = False
    for inv in invocations:
        name = inv.get("tool", "")
        if tool_permitted(name, held_roles):
            out.append(inv)
            continue
        had_result = inv.get("result") is not None
        withheld = withheld or had_result
        out.append(
            {
                "tool": name,
                "args": {},
                "result": None,
                "error": WITHHELD_RESULT_ERROR if had_result else inv.get("error"),
            }
        )
    return (WITHHELD_ANSWER if withheld else content), out


def _assistant_config(org: Organization) -> dict:
    return {
        "provider": settings.assistant_provider,
        "model": settings.assistant_model or settings.extraction_model,
        # Where Claude may run this tenant's turns (decisions §1011).
        "inference_geo": inference_geo_for(org.settings),
        # Ollama adapter knobs — a dedicated tool-capable local text model and
        # base URL, kept separate from the claude-flavoured `model` above.
        "ollama_model": settings.assistant_ollama_model,
        "ollama_base_url": settings.ollama_base_url,
    }


def _safe_args_summary(tool_name: str, params) -> dict:
    """PII-safe arg SHAPE — filter shape, never values. No query text, no
    amounts, no bank/tax fields ever enter the audit row."""
    if tool_name == "list_invoices":
        return {
            "status": [s.value if hasattr(s, "value") else s for s in (params.status or [])],
            "has_vendor_filter": params.vendor_name is not None,
            "has_amount_filter": params.amount_min is not None or params.amount_max is not None,
            "has_date_filter": params.date_from is not None or params.date_to is not None,
            "limit": params.limit,
            "offset": params.offset,
        }
    if tool_name == "get_vendor_spend":
        return {"period": params.period, "top_n": params.top_n}
    if tool_name == "list_pending_approvals":
        return {"assignee": params.assignee, "limit": params.limit}
    if tool_name == "get_payment_forecast":
        return {"horizon": params.horizon, "granularity": params.granularity}
    if tool_name == "find_invoices_by_text":
        return {"query_len": len(params.query), "k": params.k}
    if tool_name == "propose_payment_plan":
        return {
            "granularity": params.granularity,
            "has_horizon_override": params.horizon_days is not None,
            "has_opening_balance_override": params.opening_balance is not None,
            "has_cash_budget": params.cash_budget is not None,
            "has_cost_of_capital_override": params.cost_of_capital_pct is not None,
        }
    return {}


async def _get_or_create_conversation(
    tenant_db: AsyncSession,
    org_id: uuid.UUID,
    user_id: uuid.UUID,
    conversation_id: uuid.UUID | None,
) -> Conversation:
    if conversation_id is not None:
        conv = (
            await tenant_db.execute(
                select(Conversation).where(
                    Conversation.id == conversation_id,
                    Conversation.organization_id == org_id,
                    Conversation.user_id == user_id,
                )
            )
        ).scalar_one_or_none()
        if conv is not None:
            return conv
        # Unknown / not-yours id → start a fresh conversation rather than leak
        # whether the id exists.
    conv = Conversation(
        id=uuid.uuid4(),
        organization_id=org_id,
        user_id=user_id,
        title=None,
    )
    tenant_db.add(conv)
    await tenant_db.flush()
    return conv


async def _load_history(
    tenant_db: AsyncSession, conversation_id: uuid.UUID, held_roles: set[str]
) -> list[dict]:
    rows = (
        (
            await tenant_db.execute(
                select(ConversationMessage)
                .where(ConversationMessage.conversation_id == conversation_id)
                .order_by(*_MESSAGE_ORDER_DESC)
                .limit(_HISTORY_TURNS)
            )
        )
        .scalars()
        .all()
    )
    rows = list(reversed(rows))
    # Replay what the caller may see NOW: an answer built on a tool their
    # current roles refuse is withheld, or the model would repeat its figures.
    return [
        {"role": m.role, "content": redact_stored_turn(m.content, m.tool_calls, held_roles)[0]}
        for m in rows
    ]


class AssistantMemberGone(Exception):
    """The person was erased, or their membership ended, while the turn ran.
    Nothing of it is kept."""


async def _persist_turn(
    control_db: AsyncSession,
    tenant_db: AsyncSession,
    conv: Conversation,
    user_id: uuid.UUID,
    message: str,
    reply: AssistantReply,
) -> None:
    """Write the turn's two messages and commit the tenant session.

    An erasure that ran during the turn could not see this conversation, which
    is uncommitted until here, so it would survive the erasure. The account is
    held first (``hold_member``, until ``control_db`` ends), before anything is
    flushed: an erasure deletes from the tenant while it holds that row, so
    asking for it after taking a tenant lock could leave each waiting for the
    other in two databases. The tenant commit is here, not left to the request's
    teardown, so it always lands while the account is still held (decisions
    §888)."""
    if not await hold_member(control_db, user_id, conv.organization_id):
        raise AssistantMemberGone
    tenant_db.add(
        ConversationMessage(
            id=uuid.uuid4(),
            conversation_id=conv.id,
            role="user",
            content=message,
            tool_calls={},
        )
    )
    tenant_db.add(
        ConversationMessage(
            id=uuid.uuid4(),
            conversation_id=conv.id,
            role="assistant",
            content=reply.answer,
            tool_calls={
                "invocations": [
                    {
                        "tool": inv.tool,
                        "args": inv.args,
                        "result": inv.result,
                        "error": inv.error,
                    }
                    for inv in reply.tool_invocations
                ]
            },
            input_tokens=reply.input_tokens,
            output_tokens=reply.output_tokens,
        )
    )
    if conv.title is None:
        conv.title = (message[:60] + "…") if len(message) > 60 else message
    await tenant_db.commit()


def _build_run_tool(
    *,
    control_db: AsyncSession,
    tenant_db: AsyncSession,
    org: Organization,
    user: User,
    entity_id: uuid.UUID | None,
    conv: Conversation,
) -> RunTool:
    """Construct the tenant-bound, audited tool executor for one turn.

    Tenant isolation + audit logging live HERE (not in the adapters): every
    tool call writes a PII-safe ``assistant.tool_invoked`` audit row BEFORE
    returning data, and the tool's read runs inside a SAVEPOINT so a failing
    query rolls back just the tool, not the whole turn. Shared by both
    ``run_turn`` (non-streaming) and ``run_turn_streaming`` (SSE) so the two
    paths can never diverge on the security-critical bits.
    """

    async def run_tool(tool_name: str, raw_args: dict) -> ToolInvocation:
        spec = TOOLS.get(tool_name)
        if spec is None:
            await dispatch_audit(
                tenant_db,
                correlation_id=uuid.uuid4(),
                organization_id=org.id,
                actor_id=user.id,
                action="assistant.tool_invoked",
                entity_type="assistant_conversation",
                entity_id=conv.id,
                details={"tool": tool_name, "args": {}, "error": "unknown_tool"},
            )
            return ToolInvocation(
                tool=tool_name, args={}, result=None, error=f"Unknown tool: {tool_name}"
            )

        # Per-tool role gate + copilot kill-switch, BEFORE param validation or any
        # data read. A missing role or a disabled copilot yields a clean refusal
        # tool result (never a 500, never leaking data), with a PII-safe audit row.
        held_roles = {r.name for r in user.roles}
        copilot_disabled = tool_name in _COPILOT_TOOLS and not settings.cashflow_copilot_enabled
        role_denied = spec.allowed_roles is not None and held_roles.isdisjoint(spec.allowed_roles)
        if role_denied or copilot_disabled:
            error_code = "copilot_disabled" if copilot_disabled else "role_not_permitted"
            await dispatch_audit(
                tenant_db,
                correlation_id=uuid.uuid4(),
                organization_id=org.id,
                actor_id=user.id,
                action="assistant.tool_invoked",
                entity_type="assistant_conversation",
                entity_id=conv.id,
                details={"tool": tool_name, "args": {}, "error": error_code},
            )
            message = (
                "This tool is not available."
                if copilot_disabled
                else "You do not have permission to use this tool."
            )
            return ToolInvocation(tool=tool_name, args={}, result=None, error=message)

        try:
            params = spec.param_model.model_validate(raw_args)
        except Exception as exc:  # noqa: BLE001
            await dispatch_audit(
                tenant_db,
                correlation_id=uuid.uuid4(),
                organization_id=org.id,
                actor_id=user.id,
                action="assistant.tool_invoked",
                entity_type="assistant_conversation",
                entity_id=conv.id,
                details={"tool": tool_name, "args": {}, "error": "invalid_args"},
            )
            return ToolInvocation(
                tool=tool_name,
                args={},
                result=None,
                error=f"Invalid arguments: {exc.__class__.__name__}",
            )

        args_summary = _safe_args_summary(tool_name, params)
        # Audit EVERY tool call (PII-safe shape) BEFORE returning data.
        await dispatch_audit(
            tenant_db,
            correlation_id=uuid.uuid4(),
            organization_id=org.id,
            actor_id=user.id,
            action="assistant.tool_invoked",
            entity_type="assistant_conversation",
            entity_id=conv.id,
            details={"tool": tool_name, "args": args_summary},
        )

        # Run the tool's read inside a SAVEPOINT so a failing query (e.g. a
        # schema-drifted tenant) rolls back just the tool, not the whole turn —
        # the audit row written above and the message persistence below survive.
        try:
            async with tenant_db.begin_nested():
                result = await spec.fn(
                    tenant_db,
                    org_id=org.id,
                    entity_id=entity_id,
                    current_user_id=user.id,
                    control_db=control_db,
                    params=params,
                )
        except Exception as exc:  # noqa: BLE001
            return ToolInvocation(
                tool=tool_name,
                args=args_summary,
                result=None,
                error=f"Tool failed: {exc.__class__.__name__}",
            )
        return ToolInvocation(
            tool=tool_name,
            args=args_summary,
            result=result.model_dump(mode="json"),
            error=None,
        )

    return run_tool


def _consumed(adapter, reply: AssistantReply | None) -> tuple[int, int]:
    """Tokens this turn consumed: the larger of the adapter's running meter
    (updated per provider response) and the finished reply's figures.

    The meter leads when the turn never finished (no reply) or when a hop
    failed after streaming (the reply counts only completed hops); the reply
    leads for the local adapters, which report usage only at the end."""
    meter = getattr(adapter, "meter", None)
    m_in = meter.input_tokens if meter is not None else 0
    m_out = meter.output_tokens if meter is not None else 0
    r_in = reply.input_tokens if reply is not None else 0
    r_out = reply.output_tokens if reply is not None else 0
    return max(m_in, r_in), max(m_out, r_out)


async def _prepare_turn(
    *,
    control_db: AsyncSession,
    tenant_db: AsyncSession,
    org: Organization,
    user: User,
    entity_id: uuid.UUID | None,
    conversation_id: uuid.UUID | None,
) -> tuple[Conversation, list[dict], RunTool, object]:
    """Shared turn setup: budget gate → conversation load/create → history →
    adapter → audited ``run_tool`` closure. Used by both the streaming and
    non-streaming paths so they share one budget/isolation/audit story.

    Raises ``AssistantBudgetExceeded`` (→ 429) when the org is over budget, or
    its ``AssistantUserBudgetExceeded`` subclass when this user has spent their
    share. The per-user turn RATE is the routes' to check, once per request
    (``usage.check_user_turn_rate``): this runs twice on a streamed turn.
    """
    # 1. Budget gates — before any adapter/model/tool work: the org's monthly
    # budget, then this user's share of it.
    await usage.assert_within_budget(control_db, org)
    await usage.assert_user_within_share(control_db, org, user.id)

    # 2. Load / create the conversation (scoped to org + user); load history.
    conv = await _get_or_create_conversation(tenant_db, org.id, user.id, conversation_id)
    history = await _load_history(tenant_db, conv.id, {r.name for r in user.roles})

    # 3. Build the adapter (mock by default; claude only when platform Claude is configured).
    adapter = get_assistant_adapter(_assistant_config(org))

    # 4. Tenant-bound, audited tool executor.
    run_tool = _build_run_tool(
        control_db=control_db,
        tenant_db=tenant_db,
        org=org,
        user=user,
        entity_id=entity_id,
        conv=conv,
    )
    return conv, history, run_tool, adapter


async def run_turn(
    *,
    control_db: AsyncSession,
    tenant_db: AsyncSession,
    org: Organization,
    user: User,
    entity_id: uuid.UUID | None,
    conversation_id: uuid.UUID | None,
    message: str,
) -> tuple[AssistantReply, uuid.UUID]:
    """Execute one chat turn. Raises ``AssistantBudgetExceeded`` (→ 429) when the
    org is over its monthly token budget, and ``AssistantMemberGone`` when the
    person was erased or removed while it ran.

    The turn's tokens are debited in the ``finally``, however it ends, through
    ``usage.record_detached``: its own control-plane transaction, committed
    before this returns. So the debit neither depends on the request's exit
    commit (a failure there used to roll an in-band debit back) nor is skipped
    when the adapter raises or the request is cancelled part-way through its
    hops: the provider billed what the adapter's meter saw either way."""
    conv, history, run_tool, adapter = await _prepare_turn(
        control_db=control_db,
        tenant_db=tenant_db,
        org=org,
        user=user,
        entity_id=entity_id,
        conversation_id=conversation_id,
    )
    org_id, user_id = org.id, user.id
    reply: AssistantReply | None = None
    try:
        # Run the adapter (0..N tool calls via run_tool).
        reply = await adapter.respond(
            message=message,
            history=history,
            tool_specs=TOOL_SPECS,
            run_tool=run_tool,
        )

        # Persist and commit the user + assistant messages with the audit rows
        # (tenant DB).
        conversation_id = conv.id
        await _persist_turn(control_db, tenant_db, conv, user_id, message, reply)
    finally:
        in_tok, out_tok = _consumed(adapter, reply)
        await usage.record_detached(org_id, user_id, in_tok, out_tok)

    return reply, conversation_id


async def run_turn_streaming(
    *,
    control_db: AsyncSession,
    tenant_db: AsyncSession,
    org: Organization,
    user: User,
    entity_id: uuid.UUID | None,
    conversation_id: uuid.UUID | None,
    message: str,
) -> AsyncIterator[str]:
    """Execute one chat turn, yielding SSE frames as the answer is produced.

    Iterates the adapter's ``respond_streaming`` generator and forwards its
    events onto the wire: a ``ToolDelta`` becomes a ``tool`` frame (emitted as
    the tool completes, before the prose that cites it), a ``TextDelta`` becomes
    a ``delta`` frame, and the terminal ``StreamDone`` carries the assembled
    reply used for persistence + the final ``done`` frame.

    On the ``claude`` adapter the ``TextDelta``s are **real Anthropic per-token
    ``text_delta``s forwarded as they arrive** — true token-by-token passthrough
    — while the audited ``run_tool`` still fires for every tool-use block. On
    ``mock`` / ``ollama`` the deltas are coarse post-hoc chunks of the assembled
    answer (the default ``respond_streaming``), so local-first + tests stay
    deterministic and network-free. Either path's concatenated ``delta`` text
    reconstructs ``done.answer`` exactly.

    **Transactional invariant.** Under ``StreamingResponse`` the request-scoped
    session teardown fires only after the body is fully drained, so we commit
    explicitly INSIDE the generator instead of relying on it: the conversation +
    audit rows (tenant) are committed before the ``done`` frame. Any failure
    rolls both sessions back and emits an ``error`` event. The dependency
    teardown's later ``commit()`` is then a no-op on the already-committed
    (or already-rolled-back) sessions.

    **Consumed tokens are debited however the turn ends**, to the org and to
    the user, by the ``finally`` (``usage.record_detached``: its own
    control-plane transaction, shielded from cancellation). The provider bills
    every hop it answered, so a finished turn, one whose client disconnected
    and was cancelled mid-hop (``CancelledError`` / ``GeneratorExit``, neither
    an ``Exception``), and one rolled back by a failure all owe what the
    adapter's per-response meter saw. Without it, dropping the connection
    before the last frame let a caller spend up to
    ``FEOH_ASSISTANT_MAX_TOOL_HOPS`` hops a turn without touching the budget,
    or (when only the org was debited) without touching their own share.

    The budget gate must be applied by the CALLER (the endpoint) before this
    generator is iterated, so an over-budget org gets a real HTTP 429 rather
    than an in-stream error.
    """
    org_id, user_id = org.id, user.id
    adapter = None
    reply: AssistantReply | None = None
    try:
        conv, history, run_tool, adapter = await _prepare_turn(
            control_db=control_db,
            tenant_db=tenant_db,
            org=org,
            user=user,
            entity_id=entity_id,
            conversation_id=conversation_id,
        )

        # Iterate the adapter's streaming generator, forwarding each event onto
        # the SSE wire as it arrives. The adapter runs the full tool-use loop
        # (audited via run_tool); `tool` frames are emitted as tools complete
        # and `delta` frames as text is produced (real per-token on claude). The
        # terminal StreamDone carries the assembled reply for persistence.
        async for ev in adapter.respond_streaming(
            message=message,
            history=history,
            tool_specs=TOOL_SPECS,
            run_tool=run_tool,
        ):
            if isinstance(ev, ToolDelta):
                yield sse_tool_event(ev.invocation)
            elif isinstance(ev, TextDelta):
                # An empty span produces no frame (keeps the stream tidy).
                if ev.text:
                    yield sse_text_delta(ev.text)
            elif isinstance(ev, StreamDone):
                reply = ev.reply
        if reply is None:  # defensive — a well-behaved adapter always ends with StreamDone
            reply = AssistantReply(
                answer="I wasn't able to produce an answer for that.",
                provider="",
            )

        # Persist, then commit (tenant first). This is the single point where
        # the turn's rows become durable; the debit is the `finally`'s.
        await _persist_turn(control_db, tenant_db, conv, user_id, message, reply)
        await control_db.commit()
    except Exception as exc:  # noqa: BLE001
        # Roll BOTH back so the dependency teardown can't re-commit a half
        # turn; the tokens already consumed are still debited by the `finally`.
        await tenant_db.rollback()
        await control_db.rollback()
        yield sse_error(code="stream_failed", detail=f"{exc.__class__.__name__}")
        return
    finally:
        if adapter is not None:
            in_tok, out_tok = _consumed(adapter, reply)
            await usage.record_detached(org_id, user_id, in_tok, out_tok)

    yield sse_done(
        conversation_id=conv.id,
        answer=reply.answer,
        tool_invocations=reply.tool_invocations,
        usage_in=reply.input_tokens,
        usage_out=reply.output_tokens,
    )
