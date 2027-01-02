import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from starlette.middleware.base import BaseHTTPMiddleware

from app.api import (
    access_reviews,
    account_email,
    account_privacy,
    adaptive_workflows,
    admin,
    analytics,
    api_keys,
    approval_steps,
    assistant,
    audit,
    auth,
    auth_saml,
    auth_sso,
    bank_reconciliation,
    billing,
    billing_webhook,
    budgets,
    cards,
    cash_flow,
    catalogs,
    chat_notifications,
    commerce,
    contracts,
    credit_memos,
    dashboard,
    delegation,
    discounts,
    email_actions,
    email_events,
    email_intake,
    enrichment,
    entities,
    erp_data_deletion,
    erp_oauth,
    erp_webhook,
    exception_agents,
    exceptions,
    expense_cards,
    expense_policies,
    expense_preapprovals,
    expenses,
    gl_accounts,
    goods_receipts,
    health,
    inspections,
    intake,
    invitations,
    invoices,
    memberships,
    notifications,
    organization,
    organization_adapter_providers,
    organization_billing_drift,
    organization_close,
    organization_close_materiality,
    organization_controls,
    organization_credentials,
    organization_match_rules,
    organization_partner_link,
    organization_privacy_contact,
    organization_sso,
    organization_suspended_config,
    partner,
    payments,
    peppol_inbound,
    platform_support,
    portal,
    portal_auth,
    positive_pay,
    privacy,
    public_mobile,
    purchase_orders,
    recurring,
    reports,
    requisitions,
    retention,
    scheduled_reports,
    scim,
    signup,
    slack_approvals,
    tax,
    tax_intl,
    teams_approvals,
    vendor_risk,
    vendor_statement_recon,
    vendors,
    webhooks,
    workflow,
    workflow_definitions,
    workflow_experiments,
    workspace_lookup,
    workspace_owner,
    workspace_rehome,
)
from app.api.openapi_refusals import install_refusal_responses
from app.api.openapi_security import install_security_schemes
from app.api.v1 import router as public_v1_router
from app.api.v1_openapi import router as public_v1_openapi_router
from app.config import settings
from app.services.card_locks import PAYMENT_LOCK_CONTENDED, PaymentLockIdsMoved
from app.services.erp_adapters import log_redaction as erp_log_redaction
from app.services.memberships import SHARED_ACCOUNT, SharedAccountError
from app.services.workspace_owner import WorkspaceOwnerProtected
from app.utils import access_log

# The stdlib root logger has no handler until something configures one —
# uvicorn's default log config only wires up its OWN "uvicorn"/"uvicorn.access"
# loggers, never root. Without this, every `logging.getLogger(__name__).info(...)`
# call anywhere under `app/` (the console email adapter's "email sent" dump,
# every background sweep's progress line, etc.) is silently dropped: INFO is
# below the root logger's default WARNING level, so it never reaches even
# Python's `logging.lastResort` fallback handler. This runs once per process
# (each uvicorn worker / reload subprocess re-imports this module fresh) and
# is a no-op for Lambda entry points, which never import `app.main`.
logging.basicConfig(
    level=logging.DEBUG if settings.debug else logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)
# Credentials that travel in a query string never reach a log line: the access
# log's ERP OAuth callback (?code=&state=&realmId=), and the ERP URLs httpx /
# httpcore log. uvicorn has configured its loggers before importing this
# module, so the filters attached here hold in dev and production alike.
access_log.install()
erp_log_redaction.install()


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Fail fast if the deploy left security-critical config at its insecure
    # defaults. Local dev sets `FEOH_DEBUG=true` to keep these guards as
    # warnings rather than crashes; every other environment must override.
    if not settings.debug:
        if settings.secret_key in ("", "change-me-in-production"):
            raise RuntimeError(
                "FEOH_SECRET_KEY must be set to a non-default value when FEOH_DEBUG=false"
            )
        if settings.email_intake_domain and not settings.email_intake_signing_secret:
            raise RuntimeError(
                "FEOH_EMAIL_INTAKE_SIGNING_SECRET must be set when "
                "FEOH_EMAIL_INTAKE_DOMAIN is configured"
            )
        if settings.peppol_inbound_enabled and not settings.peppol_inbound_signing_secret:
            raise RuntimeError(
                "FEOH_PEPPOL_INBOUND_SIGNING_SECRET must be set when "
                "FEOH_PEPPOL_INBOUND_ENABLED is true"
            )
        if settings.punchout_provider != "mock" and not settings.punchout_return_signing_secret:
            raise RuntimeError(
                "FEOH_PUNCHOUT_RETURN_SIGNING_SECRET must be set when "
                "FEOH_PUNCHOUT_PROVIDER is not 'mock'"
            )
        if settings.billing_webhook_enabled:
            from app.services.billing_adapters import list_available_providers as _billing_providers

            # Two ways to end up serving the fixture adapter on a PUBLIC route,
            # and the equality check only ever caught the first.
            #
            # `MockBillingAdapter.parse_webhook` verifies no signature — it just
            # json.loads the body — so whichever way it is reached,
            # `POST /api/billing/webhook/{provider}` becomes an unauthenticated
            # subscription-lifecycle mutator.
            #
            # 1. The name is literally "mock".
            # 2. The name is a TYPO. `get_billing_adapter` falls back to `mock`
            #    for any unregistered name, and the route's own
            #    `provider != settings.billing_provider` guard compares the URL
            #    segment to the setting, not to the registry — so
            #    FEOH_BILLING_PROVIDER=stripe (the registered name is
            #    `stripe_billing`) satisfied every check and served the mock.
            #
            # This is §26's boot-time allowlist and the audit-shipping guard
            # below, applied to the one other env-sourced provider name whose
            # fallback reaches a public route. See `docs/decisions.md` §29.
            if settings.billing_provider == "mock":
                raise RuntimeError(
                    "FEOH_BILLING_PROVIDER must not be 'mock' when FEOH_BILLING_WEBHOOK_ENABLED "
                    "is true — the mock adapter's parse_webhook performs no signature "
                    "verification, so serving it publicly would accept unauthenticated events"
                )
            if settings.billing_provider not in _billing_providers():
                raise RuntimeError(
                    f"FEOH_BILLING_PROVIDER names no registered adapter "
                    f"({settings.billing_provider!r}) while FEOH_BILLING_WEBHOOK_ENABLED is "
                    f"true — registered providers: {_billing_providers()}. An unregistered "
                    "name silently resolves to the mock adapter, whose parse_webhook performs "
                    "no signature verification, so the public webhook route would accept "
                    "unauthenticated subscription events"
                )
        if settings.webhooks_allow_private_targets:
            raise RuntimeError(
                "FEOH_WEBHOOKS_ALLOW_PRIVATE_TARGETS must not be true when FEOH_DEBUG=false — "
                "it disables the outbound-webhook SSRF guard, letting a tenant admin point "
                "signed webhook deliveries at loopback/private/metadata addresses"
            )
        if settings.audit_shipping_enabled:
            from app.services.audit_log_shipper import _build_adapters, _parse_providers
            from app.services.audit_shipping.dispatcher import list_available_providers

            configured = _parse_providers(settings.audit_shipping_providers)
            unknown = sorted(set(configured) - set(list_available_providers()))
            if unknown:
                raise RuntimeError(
                    f"FEOH_AUDIT_SHIPPING_PROVIDERS names unregistered adapter(s) {unknown} — "
                    f"registered providers: {list_available_providers()}. A typo'd name "
                    "would otherwise silently fall back to the no-op mock adapter and mark "
                    "rows shipped while nothing reaches the real sink."
                )
            # Probe every configured sink before serving. `test_connection()` is
            # where the real WORM checks live — `s3_objectlock` verifies the
            # bucket actually HAS Object Lock enabled (it can only be turned on
            # at bucket-creation time, so a missing config is unfixable at
            # runtime). Nothing called it, so a bucket without Object Lock
            # accepted every `put_object`, the shipper stamped `shipped_at`, and
            # `retention_sweep` then reported `audit_rows_overdue_unshipped: 0`
            # — SOC 2 evidence reading green with no WORM guarantee behind it.
            # Refusing to boot mirrors the unknown-provider guard above: a sink
            # that cannot hold the evidence is a deploy error, not a warning.
            for adapter in _build_adapters():
                if not await adapter.test_connection():
                    raise RuntimeError(
                        f"Audit-shipping sink '{adapter.provider_name}' failed its startup "
                        "test_connection() — refusing to start. Shipping to an unverified "
                        "sink marks audit rows shipped while the WORM/tamper-evidence "
                        "guarantee they are shipped FOR does not exist. Check "
                        "FEOH_AUDIT_SHIPPING_* config (for s3_objectlock: the bucket must "
                        "exist and have Object Lock enabled — it cannot be enabled after "
                        "bucket creation)."
                    )

    # Background reaper for invoices stuck in `pending` extraction. Started
    # on app boot, cancelled cleanly on shutdown. Toggleable via
    # FEOH_EXTRACTION_REAPER_ENABLED so tests / one-shot CLI runs can disable it.
    import asyncio

    from app.services.approval_escalation import run_escalation_loop
    from app.services.audit_log_shipper import run_shipper_loop
    from app.services.audit_outbox import run_drain_loop as run_audit_outbox_loop
    from app.services.billing.ai_overage import run_ai_overage_reconcile_loop
    from app.services.billing.dunning_sweep import run_dunning_loop
    from app.services.billing.unrecorded_subscriptions import run_subscription_reconcile_loop
    from app.services.cash_flow_alerts import run_shortfall_alerts_loop
    from app.services.commerce_sync import run_commerce_sync_loop
    from app.services.contract_renewal import run_renewal_loop
    from app.services.discount_auto_trigger import run_discount_optimization_loop
    from app.services.erasure_deferral_sweep import run_erasure_deferral_loop
    from app.services.erp_auto_send_sweep import run_auto_send_sweep_loop
    from app.services.erp_budget_retry_sweep import run_budget_retry_sweep_loop
    from app.services.erp_connection_health import run_connection_health_loop
    from app.services.erp_data_deletion import run_data_deletion_loop
    from app.services.erp_status_poll_sweep import run_status_poll_sweep_loop
    from app.services.erp_status_sync import run_status_sync_loop
    from app.services.extraction_dispatch import resume_local_jobs
    from app.services.extraction_queue_sweep import run_extraction_queue_loop
    from app.services.extraction_reaper import run_reaper_loop
    from app.services.merge_readback_sweep import run_merge_readback_loop
    from app.services.owner_claims import run_claim_loop as run_owner_claims_loop
    from app.services.payment_reconciler import run_reconciler_loop
    from app.services.punchout_session_expiry import run_punchout_session_expiry_loop
    from app.services.qms_sync import run_qms_sync_loop
    from app.services.recurring_invoices import run_recurring_invoices_loop
    from app.services.retention_sweep import run_retention_loop
    from app.services.scheduled_reports import run_scheduled_reports_loop
    from app.services.signup_verifications import run_signup_verification_purge_loop
    from app.services.subprocessor_notices import run_subprocessor_notices_loop
    from app.services.sweep_health import supervise_task
    from app.services.vendor_rescreen import run_vendor_rescreen_loop
    from app.services.webhooks.delivery import run_webhook_delivery_loop

    def start_sweep(coro, name: str) -> asyncio.Task:
        """Start a supervised sweep task.

        `supervise_task` attaches the done-callback that records a sweep ending
        — cleanly cancelled at shutdown, or *died*, which is a real defect: a
        loop that ends on its own is gone for the lifetime of the process and
        nothing else would say so. The task's own `name` is the key
        `services/sweep_health` files it under, and the same string is what
        `GET /api/health/sweeps` reports, so the two can't drift
        (`tests/test_sweep_health.py` AST-scans this file to pin it).
        """
        return supervise_task(asyncio.create_task(coro, name=name))

    reaper_task: asyncio.Task | None = None
    extraction_queue_task: asyncio.Task | None = None
    shipper_task: asyncio.Task | None = None
    escalation_task: asyncio.Task | None = None
    reconciler_task: asyncio.Task | None = None
    renewal_task: asyncio.Task | None = None
    rescreen_task: asyncio.Task | None = None
    discount_task: asyncio.Task | None = None
    qms_task: asyncio.Task | None = None
    retention_task: asyncio.Task | None = None
    recurring_task: asyncio.Task | None = None
    webhooks_task: asyncio.Task | None = None
    dunning_task: asyncio.Task | None = None
    subscription_reconcile_task: asyncio.Task | None = None
    scheduled_reports_task: asyncio.Task | None = None
    shortfall_alerts_task: asyncio.Task | None = None
    ai_overage_task: asyncio.Task | None = None
    if settings.extraction_reaper_enabled:
        reaper_task = start_sweep(run_reaper_loop(), name="extraction-reaper")
    # Reads a stopped or dead container left behind (decisions §953).
    resume_local_jobs()
    if settings.extraction_queue_enabled:
        extraction_queue_task = start_sweep(run_extraction_queue_loop(), name="extraction-queue")
    # Centralized audit-log shipper (SOC 2). Disabled by default so local
    # dev doesn't spin up AWS clients; flip FEOH_AUDIT_SHIPPING_ENABLED on in
    # deployed envs.
    if settings.audit_shipping_enabled:
        shipper_task = start_sweep(run_shipper_loop(), name="audit-log-shipper")
    if settings.approval_escalation_enabled:
        escalation_task = start_sweep(run_escalation_loop(), name="approval-escalation")
    if settings.payment_reconcile_enabled:
        reconciler_task = start_sweep(run_reconciler_loop(), name="payment-reconciler")
    # Contract renewal-alert sweep. Disabled by default; flip
    # FEOH_CONTRACT_RENEWAL_ENABLED on in deployed envs.
    if settings.contract_renewal_enabled:
        renewal_task = start_sweep(run_renewal_loop(), name="contract-renewal")
    # Periodic vendor sanctions re-screening sweep. Disabled by default;
    # flip FEOH_VENDOR_RESCREEN_ENABLED on in deployed envs.
    if settings.vendor_rescreen_enabled:
        rescreen_task = start_sweep(run_vendor_rescreen_loop(), name="vendor-rescreen")
    # Dynamic-discounting auto-capture sweep. Disabled by default; flip
    # FEOH_DISCOUNT_OPTIMIZATION_ENABLED on in deployed envs. Only accepts
    # high-ROI offers — never moves money (see discount_auto_trigger).
    if settings.discount_optimization_enabled:
        discount_task = start_sweep(run_discount_optimization_loop(), name="discount-auto-trigger")
    # QMS inspection sync. Disabled by default; flip FEOH_QMS_SYNC_ENABLED on in
    # deployed envs once a real QMS is configured per-org. Pulls inspection
    # records into the quality_inspections table (4-way-match leg).
    if settings.qms_sync_enabled:
        qms_task = start_sweep(run_qms_sync_loop(), name="qms-sync")
    # Retention-policy enforcement sweep (SOX records management). Disabled by
    # default; flip FEOH_RETENTION_ENABLED on in deployed envs. Soft-archives
    # overdue terminal invoices + verifies audit-log WORM shipment; NEVER
    # deletes audit_log rows (composes with the immutability trigger).
    if settings.retention_enabled:
        retention_task = start_sweep(run_retention_loop(), name="retention-sweep")
    # Recurring / subscription invoice generation sweep. Disabled by default;
    # flip FEOH_RECURRING_INVOICES_ENABLED on in deployed envs. Only creates
    # pre-coded invoices in the approval queue — never moves money (see
    # recurring_invoices).
    if settings.recurring_invoices_enabled:
        recurring_task = start_sweep(run_recurring_invoices_loop(), name="recurring-invoices")
    # Outbound-webhook retry/delivery sweep. Disabled by default; flip
    # FEOH_WEBHOOKS_ENABLED on in deployed envs. The emit path delivers inline on
    # the running loop; this sweep is the durable retry backstop.
    if settings.webhooks_enabled:
        webhooks_task = start_sweep(run_webhook_delivery_loop(), name="webhook-delivery")
    # Billing dunning / past-due automation sweep. Disabled by default; flip
    # FEOH_BILLING_DUNNING_ENABLED on in deployed envs. Cancels subscriptions
    # overdue past the grace window and applies (or drops) a move to Free whose
    # end-of-period webhook was lost — never moves money (see dunning_sweep).
    if settings.billing_dunning_enabled:
        dunning_task = start_sweep(run_dunning_loop(), name="billing-dunning")
    # Unrecorded provider subscription reconciler (decisions §608). Disabled by
    # default; reads the provider and alerts (`/api/health/sweeps` degraded) on
    # a live subscription no row names. Never cancels, refunds or adopts.
    if settings.billing_subscription_reconcile_enabled:
        subscription_reconcile_task = start_sweep(
            run_subscription_reconcile_loop(), name="billing-subscription-reconcile"
        )
    elif settings.billing_provider != "mock":
        # Without it a lost `customer.subscription.deleted` leaves an org on its
        # paid plan, entitled, after Stripe has stopped billing (decisions §483).
        logging.getLogger(__name__).warning(
            "FEOH_BILLING_DUNNING_ENABLED is off with a live billing provider: a lost "
            "end-of-period webhook will not be backstopped"
        )
    # Scheduled-report runner. Disabled by default so local dev / tests never
    # email reports; flip FEOH_SCHEDULED_REPORTS_ENABLED on in deployed envs.
    if settings.scheduled_reports_enabled:
        scheduled_reports_task = start_sweep(run_scheduled_reports_loop(), name="scheduled-reports")
    # Projected cash-shortfall alerts. Disabled by default so local dev / tests
    # never email a CFO; flip FEOH_CASHFLOW_SHORTFALL_ALERTS_ENABLED on in
    # deployed envs. Only reads the cash forecast and notifies — never moves
    # money (see cash_flow_alerts).
    if settings.cashflow_shortfall_alerts_enabled:
        shortfall_alerts_task = start_sweep(
            run_shortfall_alerts_loop(), name="cashflow-shortfall-alerts"
        )
    # AI-read-invoice overage reconciliation (decisions §253). Disabled by
    # default; flip FEOH_BILLING_AI_OVERAGE_SWEEP_ENABLED on in deployed envs
    # with a live billing provider. Reports missed overage usage + re-checks the
    # usage notices — never charges anything itself (see billing/ai_overage).
    if settings.billing_ai_overage_sweep_enabled:
        ai_overage_task = start_sweep(run_ai_overage_reconcile_loop(), name="billing-ai-overage")
    # Commerce inventory push retries (decisions §273). Disabled by default; a
    # receipt's own push runs post-commit, this is its backstop. Adjusts shelf
    # stock on the business's commerce platform — never moves money.
    commerce_task: asyncio.Task | None = None
    if settings.commerce_sync_enabled:
        commerce_task = start_sweep(run_commerce_sync_loop(), name="commerce-sync")
    # QuickBooks status sync-back (decisions §295). Disabled by default; the
    # same flag makes a QuickBooks push leave the invoice payable at
    # `posted_in_erp`, so the change-data-capture backstop runs whenever that
    # can happen. Records what the ERP did — never moves money.
    status_sync_task: asyncio.Task | None = None
    if settings.erp_status_sync_enabled:
        status_sync_task = start_sweep(run_status_sync_loop(), name="erp-status-sync")
    # OAuth ERP connection health (decisions §295): keeps a quiet connection's
    # refresh token alive and tells admins before it expires. Disabled by default.
    connection_health_task: asyncio.Task | None = None
    if settings.erp_connection_health_enabled:
        connection_health_task = start_sweep(
            run_connection_health_loop(), name="erp-connection-health"
        )

    # Deletes a disconnected QuickBooks company's data once its clock runs out
    # (decisions §1040). Disabled by default; MUST be on where QuickBooks is
    # offered, since Intuit's terms give 30 days.
    data_deletion_task: asyncio.Task | None = None
    if settings.erp_data_deletion_enabled:
        data_deletion_task = start_sweep(run_data_deletion_loop(), name="erp-data-deletion")

    # Sub-processor change notices (issue #427, decisions §321). Disabled by
    # default; MUST be on in a deployment with customers — the published DPA
    # says each notice is emailed. Sends email only, never moves money.
    subprocessor_notices_task: asyncio.Task | None = None
    if settings.subprocessor_notices_enabled:
        subprocessor_notices_task = start_sweep(
            run_subprocessor_notices_loop(), name="subprocessor-notices"
        )

    # Auto-send recovery (decisions §411): an approval whose "send to the ERP on
    # approval" job never ran (a deploy or crash between the approval's commit
    # and the post-commit push) is pushed through the approval's own path.
    # Disabled by default. Books a bill in the ERP — never moves money.
    auto_send_task: asyncio.Task | None = None
    if settings.erp_auto_send_sweep_enabled:
        auto_send_task = start_sweep(run_auto_send_sweep_loop(), name="erp-auto-send")

    # Call-budget re-send (decisions §521): a push refused before any call
    # because the org's share of a shared ERP quota was used is re-sent once
    # the allowance has reset. Disabled by default. Books a bill in the ERP.
    budget_retry_task: asyncio.Task | None = None
    if settings.erp_budget_retry_sweep_enabled:
        budget_retry_task = start_sweep(run_budget_retry_sweep_loop(), name="erp-budget-retry")

    # ERP status polling (decisions §528): the backstop for the generic ERP
    # webhook, which drops a delivery it cannot verify. Reads each sent bill's
    # status and applies a change through the webhook's own transition.
    status_poll_task: asyncio.Task | None = None
    if settings.erp_status_poll_sweep_enabled:
        status_poll_task = start_sweep(run_status_poll_sweep_loop(), name="erp-status-poll")

    # Merge.dev bill read-back (decisions §540): the backstop for the Merge
    # webhook, which drops a delivery it cannot verify. Reads back the pushed
    # bills Merge's change feed lists and applies them with the webhook's own
    # reconciler.
    merge_readback_task: asyncio.Task | None = None
    if settings.merge_readback_sweep_enabled:
        merge_readback_task = start_sweep(run_merge_readback_loop(), name="merge-readback")

    # Audit outbox drain (decisions §703): writes the audit rows a committed
    # change still owes a workspace's trail (a partner offboarding whose
    # client's tenant DB was down). ON by default: it writes only our own
    # databases, and off, an owed row would never be written.
    audit_outbox_task: asyncio.Task | None = None
    if settings.audit_outbox_drain_enabled:
        audit_outbox_task = start_sweep(run_audit_outbox_loop(), name="audit-outbox")

    # Ownership claims (decisions §703): the owner's daily reminder, and the
    # move to the claimant once the wait is over. ON by default: it emails
    # only our own users, and off, a claim would never complete.
    owner_claims_task: asyncio.Task | None = None
    if settings.owner_claim_sweep_enabled:
        owner_claims_task = start_sweep(run_owner_claims_loop(), name="owner-claims")

    # Answered erasure deferrals (decisions §869): closes, in a workspace whose
    # database was down when a person's account deletion went through, the
    # request that deletion answered. ON by default: our own databases only.
    erasure_deferral_task: asyncio.Task | None = None
    if settings.erasure_deferral_sweep_enabled:
        erasure_deferral_task = start_sweep(
            run_erasure_deferral_loop(), name="erasure-deferral-close"
        )

    # Expired signup verifications (decisions §888): a row nothing can redeem
    # any more still holds the visitor's address, name and IP. ON by default:
    # our own control plane only.
    signup_verification_task: asyncio.Task | None = None
    if settings.signup_verification_purge_enabled:
        signup_verification_task = start_sweep(
            run_signup_verification_purge_loop(), name="signup-verification-purge"
        )

    # Abandoned punch-out sessions (decisions §970): a `pending` session nobody
    # sent a cart back for becomes `expired` after a day, so it leaves the
    # buyer's list and the return route stops accepting a cart under its
    # BuyerCookie. ON by default: our own databases only.
    punchout_session_expiry_task: asyncio.Task | None = None
    if settings.punchout_session_expiry_enabled:
        punchout_session_expiry_task = start_sweep(
            run_punchout_session_expiry_loop(), name="punchout-session-expiry"
        )

    try:
        yield
    finally:
        for task in (
            reaper_task,
            extraction_queue_task,
            shipper_task,
            escalation_task,
            reconciler_task,
            renewal_task,
            rescreen_task,
            discount_task,
            qms_task,
            retention_task,
            recurring_task,
            webhooks_task,
            dunning_task,
            subscription_reconcile_task,
            scheduled_reports_task,
            shortfall_alerts_task,
            ai_overage_task,
            commerce_task,
            status_sync_task,
            connection_health_task,
            data_deletion_task,
            subprocessor_notices_task,
            auto_send_task,
            budget_retry_task,
            status_poll_task,
            merge_readback_task,
            audit_outbox_task,
            owner_claims_task,
            erasure_deferral_task,
            signup_verification_task,
            punchout_session_expiry_task,
        ):
            if task is not None:
                task.cancel()
                try:
                    await task
                except (asyncio.CancelledError, Exception):
                    pass

        # In-process jobs this process holds (extraction queue, ERP pushes,
        # payment sync-backs): with the sweeps stopped nothing starts new ones,
        # and a deploy has already moved traffic to the next container
        # (deploy/lib.sh feoh_roll_api), so let them finish, bounded
        # (services/background_drain, docs/decisions.md §710). Before the
        # flushes below and the engine disposal: the ERP tasks commit through
        # those engines.
        from app.services.background_drain import drain_background_work

        await drain_background_work()

        # Flush queued auth audit rows before the engines go away.
        # `queue_auth_audit` deliberately does NOT await its write — that is
        # what stops `/api/auth/login` leaking account existence through a
        # tenant-DB round trip only a known address pays for (see
        # `docs/authentication.md` § The failure row is written off the response
        # path). The cost of not waiting is a window in which a stopping process
        # could drop the row, and this is the rung that closes it for a CLEAN
        # shutdown. Bounded — a hung write costs the shutdown a known five
        # seconds and is then abandoned loudly, rather than blocking it until an
        # orchestrator SIGKILLs us and every remaining row is lost, not just the
        # stuck one. Must run BEFORE `dispose_all_engines`: the write needs the
        # tenant engine it is about to commit through.
        from app.services.audit_dispatch import (
            AUTH_AUDIT_DRAIN_TIMEOUT_SECONDS,
            drain_auth_audits,
        )
        from app.utils.detached_tasks import DETACHED_DRAIN_TIMEOUT_SECONDS, drain_detached

        # The forgot-password routes' detached mint / send / audit first: they
        # can still queue work that needs the engines below.
        await drain_detached(timeout=DETACHED_DRAIN_TIMEOUT_SECONDS)
        await drain_auth_audits(timeout=AUTH_AUDIT_DRAIN_TIMEOUT_SECONDS)

        from app.database import dispose_all_engines

        await dispose_all_engines()


def _internal_docs_kwargs(serve: bool | None = None) -> dict[str, str | None]:
    """FastAPI's schema and reference-page URLs, or None for each when hidden.

    A deployed environment does not publish the internal route map
    (`settings.serve_internal_openapi`, FEOH_INTERNAL_OPENAPI_ENABLED). The
    schema is still generated in-process (`app.openapi()`), which the test
    suite and the public `/api/v1/openapi.json` builder rely on; only the
    routes that serve it are left unmounted.
    """
    if serve is None:
        serve = settings.serve_internal_openapi
    if serve:
        return {"openapi_url": "/openapi.json", "docs_url": "/docs", "redoc_url": "/redoc"}
    return {"openapi_url": None, "docs_url": None, "redoc_url": None}


app = FastAPI(
    title="FeohLedger API",
    version="0.1.0",
    lifespan=lifespan,
    **_internal_docs_kwargs(),
    # Every request body is capped before it is buffered (docs/decisions.md §658).
    max_body_size=settings.max_request_body_bytes,
)
# Declare the Bearer + X-API-Key schemes and stamp `security` on every
# operation of the internal schema (`[]` on the public ones; decisions §664).
install_security_schemes(app)
# Document a handler's own 422 refusal (`{"detail": text | coded refusal}`)
# beside FastAPI's validation body (decisions §676).
install_refusal_responses(app)


@app.exception_handler(SharedAccountError)
async def _shared_account_refusal(_request: Request, _exc: SharedAccountError):
    """A workspace tried an account-level change on an account other workspaces
    share (#614 Phase 2, decisions §698). PII-free: the account id stays out of
    the body."""
    from fastapi.responses import JSONResponse

    from app.api.refusals import coded_refusal

    return JSONResponse(
        status_code=409,
        content={
            "detail": coded_refusal(
                SHARED_ACCOUNT,
                "This person's sign-in is shared with another workspace, so only they "
                "can change it.",
            )
        },
    )


@app.exception_handler(PaymentLockIdsMoved)
async def _payment_lock_contended(_request: Request, _exc: PaymentLockIdsMoved):
    """Payments kept being booked on the invoices while a route took its locks
    payment-first (`card_locks.lock_payments_then_invoices`, decisions §803).
    Nothing was written; the request can simply be sent again."""
    from fastapi.responses import JSONResponse

    from app.api.refusals import coded_refusal

    return JSONResponse(
        status_code=409,
        content={
            "detail": coded_refusal(
                PAYMENT_LOCK_CONTENDED,
                "Payments on this invoice changed while it was being updated. Nothing "
                "was saved; try again.",
            )
        },
    )


@app.exception_handler(WorkspaceOwnerProtected)
async def _workspace_owner_refusal(_request: Request, exc: WorkspaceOwnerProtected):
    """A removal reached the account that owns a workspace from a path with no
    refusal of its own (an erasure): refused the same way as everywhere else,
    coded ``409 workspace_owner_protected`` (decisions §703, Owner model)."""
    from fastapi.responses import JSONResponse

    return JSONResponse(
        status_code=409,
        content={"detail": exc.detail()},
    )


# The API's default Content-Security-Policy. `default-src 'none'` covers every
# fetch directive; `frame-ancestors`, `base-uri` and `form-action` do NOT fall
# back to default-src, so each is stated. `form-action 'self'` (not 'none')
# because the email-approval confirm page posts its form back to this origin
# (`api/email_actions.py`). A route serving HTML may set its own, stricter or
# wider, policy; the middleware only fills the header in when it is absent.
API_CSP = "default-src 'none'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'"

# Browser features an API response never needs, each denied to every origin.
PERMISSIONS_POLICY = ", ".join(
    f"{feature}=()"
    for feature in (
        "accelerometer",
        "autoplay",
        "camera",
        "display-capture",
        "encrypted-media",
        "fullscreen",
        "geolocation",
        "gyroscope",
        "magnetometer",
        "microphone",
        "midi",
        "payment",
        "picture-in-picture",
        "publickey-credentials-get",
        "screen-wake-lock",
        "usb",
        "xr-spatial-tracking",
    )
)


class SecurityHeadersMiddleware(BaseHTTPMiddleware):
    """Attach SOC 2 tablestakes security headers to every response.

    - `Strict-Transport-Security` (HSTS) is gated on `FEOH_HSTS_ENABLED` so the
      local HTTP dev server doesn't accidentally pin `localhost` to HTTPS in
      developer browsers. Flip the flag on in deployed envs.
    - The rest (`X-Content-Type-Options`, `X-Frame-Options`, `Referrer-Policy`,
      `Content-Security-Policy`, `Permissions-Policy`,
      `Cross-Origin-Resource-Policy`, a default `Cache-Control: no-store,
      no-cache`) have no HTTP/HTTPS dependency and are always set — auditors
      look for them alongside HSTS and they cost nothing.
    """

    async def dispatch(self, request: Request, call_next):
        response = await call_next(request)

        if settings.hsts_enabled:
            parts = [f"max-age={settings.hsts_max_age}"]
            if settings.hsts_include_subdomains:
                parts.append("includeSubDomains")
            if settings.hsts_preload:
                parts.append("preload")
            response.headers["Strict-Transport-Security"] = "; ".join(parts)

        # Always-on tablestakes headers.
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        # CSP locks every API response to its own origin. The SPA frontend is
        # a separate static origin so it doesn't read these headers — but a
        # successful XSS that opened the API origin in an iframe or via a
        # popup would still be defanged because the API origin can't load
        # third-party script. Tune in deployed envs if the API needs to
        # serve any non-JSON content.
        response.headers.setdefault("Content-Security-Policy", API_CSP)
        response.headers.setdefault("Permissions-Policy", PERMISSIONS_POLICY)
        # Only this origin may embed an API response as a no-cors subresource
        # (<img>, <script>, <iframe>...). The SPA reads the API with CORS
        # fetches, which this header does not govern, and shows stored files
        # through blob: URLs it builds from those fetches, so `same-origin`
        # costs it nothing (decisions §664).
        response.headers.setdefault("Cross-Origin-Resource-Policy", "same-origin")
        # Nothing the API answers is for a cache: every body is a tenant's
        # data, a token or a decision made for this caller. Intuit's security
        # review asks for `no-cache` and `no-store` (not `private`) on every
        # page carrying sensitive data (decisions §692). A route that states
        # its own policy keeps it — the SSE streams send `no-cache`.
        response.headers.setdefault("Cache-Control", "no-store, no-cache")
        return response


app.add_middleware(SecurityHeadersMiddleware)


def _is_loopback_origin(origin: str) -> bool:
    """``http(s)://localhost``, ``*.localhost`` or a loopback IP literal, any port."""
    from urllib.parse import urlparse

    from app.services.erp_oauth import is_loopback_host

    try:
        return is_loopback_host(urlparse(origin).hostname)
    except ValueError:
        return False


def _build_cors_origin_regex(*, deployed: bool | None = None) -> str | None:
    """Compose the allow_origin_regex from settings.

    Outside a deployed environment ``localhost`` (any subdomain + port) is
    admitted: the dev frontend, every worktree's ``E2E_WEB_ORIGIN`` port and the
    tenant subdomains under them. A deployed ``FEOH_ENVIRONMENT`` admits no
    loopback origin by pattern: the middleware sends ``Allow-Credentials`` and
    the ERP ``/authorize`` call is a credentialed fetch (decisions §336), so a
    page served from a visitor's own machine must not be a trusted origin there.
    Production domains come from ``FEOH_CORS_PRODUCTION_DOMAIN``
    (comma-separated for multi-domain deploys). ``None`` when nothing is
    admitted by pattern (a deployed environment with no domain configured).
    """
    import re as _re

    if deployed is None:
        deployed = settings.is_deployed
    parts = [] if deployed else [r"localhost(:\d+)?"]
    raw = (settings.cors_production_domain or "").strip()
    for domain in (d.strip() for d in raw.split(",") if d.strip()):
        parts.append(_re.escape(domain))
    if not parts:
        return None
    return r"https?://([\w-]+\.)?(" + "|".join(parts) + ")"


def _cors_allow_origins(
    *,
    deployed: bool | None = None,
    origins: list[str] | None = None,
    explicit: bool | None = None,
) -> list[str]:
    """The exact-match origin allowlist.

    ``FEOH_CORS_ORIGINS``' shipped default is the loopback dev frontend, a
    convenience for local boot. A deployed environment drops loopback entries
    from that DEFAULT, for the reason ``_build_cors_origin_regex`` gives. A list
    the operator set explicitly is used as written, loopback included: operator
    configuration is trusted, as it is for the SSRF overrides (decisions §334).
    That is how the day-one rehearsal (``scripts/day-one/stack.sh``) runs a
    production-shaped API behind a ``*.localhost`` browser. It logs a warning at
    boot, since a real deployment never wants it.
    """
    if deployed is None:
        deployed = settings.is_deployed
    if origins is None:
        origins = list(settings.cors_origins)
    if explicit is None:
        explicit = "cors_origins" in settings.model_fields_set
    if not deployed:
        return list(origins)
    if explicit:
        if any(_is_loopback_origin(o) for o in origins):
            logging.getLogger(__name__).warning(
                "FEOH_CORS_ORIGINS names a loopback origin in a deployed environment; "
                "admitting it because it was set explicitly"
            )
        return list(origins)
    return [o for o in origins if not _is_loopback_origin(o)]


# CORS — `_cors_allow_origins()` is the exact-match allowlist (the dev frontend,
# outside a deployed environment); the regex covers tenant subdomains under
# localhost (outside a deployed environment) + any configured production domain.
app.add_middleware(
    CORSMiddleware,
    allow_origins=_cors_allow_origins(),
    allow_origin_regex=_build_cors_origin_regex(),
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Routers
app.include_router(access_reviews.router, prefix="/api")
app.include_router(adaptive_workflows.router, prefix="/api")
app.include_router(admin.router, prefix="/api")
app.include_router(api_keys.router, prefix="/api")
# Public versioned programmatic surface (X-API-Key auth) — becomes /api/v1/...
app.include_router(public_v1_router, prefix="/api")
# Published OpenAPI spec + Swagger UI for the public /api/v1 surface only
# (GET /api/v1/openapi.json, GET /api/v1/docs). Both respect FEOH_PUBLIC_API_ENABLED.
app.include_router(public_v1_openapi_router, prefix="/api")
app.include_router(audit.router, prefix="/api")
app.include_router(auth.router, prefix="/api")
app.include_router(delegation.router, prefix="/api")
# Accepting an invitation to another workspace (#614 Phase 3, decisions §703).
app.include_router(invitations.router, prefix="/api")
# A person leaving one of their workspaces (#614 Phase 3, decisions §703).
app.include_router(memberships.router, prefix="/api")
# The person's own account export and account deletion (decisions §731, §733).
app.include_router(account_privacy.router, prefix="/api")
app.include_router(account_email.router, prefix="/api")
# The workspace owner's transfer and admin recovery (decisions §703, Owner model).
app.include_router(workspace_owner.router, prefix="/api")
# The owner making a partner's former staffer the workspace's own (decisions §949).
app.include_router(workspace_rehome.router, prefix="/api")
# Platform support's ownership-dispute screen (decisions §709).
app.include_router(platform_support.router, prefix="/api")
app.include_router(cards.router, prefix="/api")
app.include_router(cash_flow.router, prefix="/api")
app.include_router(contracts.router, prefix="/api")
app.include_router(credit_memos.router, prefix="/api")
app.include_router(discounts.router, prefix="/api")
app.include_router(recurring.router, prefix="/api")
app.include_router(reports.router, prefix="/api")
# Mounted at /api/analytics/scheduled-reports. Registered separately from
# analytics.router (which has no top-level path-param route, so there is no
# shadowing) to keep the CRUD surface out of that 1700-line module.
app.include_router(scheduled_reports.router, prefix="/api")
app.include_router(enrichment.router, prefix="/api")
app.include_router(entities.router, prefix="/api")
app.include_router(erp_webhook.router, prefix="/api")
app.include_router(erp_oauth.router, prefix="/api")
app.include_router(erp_data_deletion.router, prefix="/api")
app.include_router(erp_oauth.public_router, prefix="/api")
# Registered BEFORE exceptions.router so the literal /exceptions/agent-* collection
# routes win over exceptions.py's parameterised /{exception_id}/... matcher.
app.include_router(exception_agents.router, prefix="/api")
app.include_router(exceptions.router, prefix="/api")
app.include_router(expenses.router, prefix="/api")
app.include_router(expenses.reports_router, prefix="/api")
app.include_router(expense_cards.router, prefix="/api")
app.include_router(expense_policies.router, prefix="/api")
app.include_router(expense_preapprovals.router, prefix="/api")
app.include_router(gl_accounts.router, prefix="/api")
app.include_router(goods_receipts.router, prefix="/api")
app.include_router(commerce.router, prefix="/api")
app.include_router(inspections.router, prefix="/api")
app.include_router(invoices.router, prefix="/api")
app.include_router(approval_steps.router, prefix="/api")
app.include_router(email_actions.public_router, prefix="/api")
app.include_router(notifications.router, prefix="/api")
app.include_router(purchase_orders.router, prefix="/api")
app.include_router(requisitions.router, prefix="/api")
app.include_router(retention.router, prefix="/api")
app.include_router(catalogs.router, prefix="/api")
app.include_router(budgets.router, prefix="/api")
app.include_router(intake.router, prefix="/api")
app.include_router(vendors.router, prefix="/api")
app.include_router(vendor_risk.router, prefix="/api")
app.include_router(vendor_statement_recon.router, prefix="/api")
app.include_router(bank_reconciliation.router, prefix="/api")
app.include_router(positive_pay.router, prefix="/api")
app.include_router(privacy.router, prefix="/api")
app.include_router(dashboard.router, prefix="/api")
app.include_router(analytics.router, prefix="/api")
app.include_router(assistant.router, prefix="/api")
app.include_router(organization.router, prefix="/api")
# Hangs off /api/organization/chat-notifications (its own module — see
# api/chat_notifications.py; same shape as email_intake.admin_router).
app.include_router(chat_notifications.router, prefix="/api")
# Hangs off /api/organization/sso — the one audited writer of settings.sso.
app.include_router(organization_sso.router, prefix="/api")
# Hangs off /api/organization/credentials — the one audited writer of the sealed
# ERP / payment / card secrets (services/provider_credentials).
app.include_router(organization_credentials.router, prefix="/api")
# Hangs off /api/organization/adapter-providers — the audited writer of which
# provider (and host) an enrichment / FX / PEPPOL / punch-out block uses
# (decisions §936).
app.include_router(organization_adapter_providers.router, prefix="/api")
# Hangs off /api/organization/line-total-check and /exception-agents/autonomy —
# the audited writers of those two single keys (decisions §502).
app.include_router(organization_controls.router, prefix="/api")
# Hangs off /api/organization/match-rules — the audited writer of
# settings.matching, PO-match tolerance per vendor / commodity (decisions §512).
app.include_router(organization_match_rules.router, prefix="/api")
# Hangs off /api/organization/billing-drift-thresholds — the audited writer of
# the three billing-drift thresholds in settings.enrichment (decisions §804).
app.include_router(organization_billing_drift.router, prefix="/api")
# Hangs off /api/organization/close-materiality — the audited writer of the
# vendor close-readiness threshold, settings.close_readiness (decisions §919).
app.include_router(organization_close_materiality.router, prefix="/api")
# Hangs off /api/organization/privacy-contact — the audited writer of the
# address told of sub-processor changes beside the admins (decisions §950).
app.include_router(organization_privacy_contact.router, prefix="/api")
# Hangs off /api/organization/close — an administrator closing an unused
# workspace (services/workspace_closure, decisions §306).
app.include_router(organization_close.router, prefix="/api")
app.include_router(organization_suspended_config.router, prefix="/api")
app.include_router(organization_suspended_config.host_router, prefix="/api")
# Hangs off /api/organization/partner-link-code — any admin consenting to be
# adopted by a partner; no partner capability needed (decisions §574).
app.include_router(organization_partner_link.router, prefix="/api")
# Every route requires the partner capability (§574, self-service since §679).
app.include_router(partner.router, prefix="/api")
app.include_router(payments.router, prefix="/api")
app.include_router(signup.router, prefix="/api")
# Public "email me my workspace address" (decisions §518).
app.include_router(workspace_lookup.router, prefix="/api")
# Public: the website APK's current release, read from GitHub by the server
# so no visitor's device contacts GitHub (decisions §708).
app.include_router(public_mobile.router, prefix="/api")
app.include_router(auth_sso.router, prefix="/api")
app.include_router(auth_saml.router, prefix="/api")
app.include_router(billing.router, prefix="/api")
app.include_router(billing_webhook.public_router, prefix="/api")
app.include_router(webhooks.router, prefix="/api")
app.include_router(scim.router, prefix="/api")
app.include_router(workflow.router, prefix="/api")
app.include_router(workflow_definitions.router, prefix="/api")
app.include_router(workflow_experiments.router, prefix="/api")
app.include_router(portal_auth.router, prefix="/api")
app.include_router(portal.router, prefix="/api")
app.include_router(email_events.public_router, prefix="/api")
app.include_router(email_intake.public_router, prefix="/api")
app.include_router(email_intake.admin_router, prefix="/api")
app.include_router(peppol_inbound.public_router, prefix="/api")
app.include_router(slack_approvals.public_router, prefix="/api")
app.include_router(teams_approvals.public_router, prefix="/api")
app.include_router(catalogs.public_router, prefix="/api")
app.include_router(tax.router, prefix="/api")
app.include_router(tax_intl.router, prefix="/api")
# GET /api/health (public liveness probe, unchanged) + GET /api/health/sweeps
# (admin-gated background-sweep report). See app/api/health.py.
app.include_router(health.router, prefix="/api")


@app.get("/api/public-config")
async def public_config():
    """Non-secret config exposed to the frontend (e.g., captcha sitekey,
    tenant URL shape used by the signup form and other non-tenant pages).

    ``signup_enabled`` lets `/signup` render "signup is closed" rather than a
    form every submit of which would 404 (`FEOH_SIGNUP_ENABLED`). Publishing it
    leaks nothing: a closed deployment's signup routes already answer 404."""
    return {
        "hcaptcha_sitekey": settings.hcaptcha_sitekey,
        "tenant_url_template": settings.tenant_url_template,
        "signup_enabled": settings.signup_enabled,
    }
