"""AWS Lambda handler for invoice extraction.

Triggered by SQS messages when extraction_mode = "lambda".
Each message contains { invoice_id, org_id, actor_id }.

Deploy this module as the Lambda handler: app.services.extraction_lambda.handler

A direct invocation whose payload is exactly ``SMOKE_EVENT`` (no ``Records``,
so no SQS trigger can send it) runs the post-deploy extraction smoke instead,
``scripts/smoke_extraction.py``, in this function's own environment and image:
the same two synthetic fixtures, read through the platform extraction path, no
tenant touched, nothing written. ``aws-deploy.yml`` invokes it after the
workers move to the new image (``deploy/aws-extraction-smoke.sh``,
docs/decisions.md §958).
"""

import contextlib
import importlib.util
import io
import sys
import uuid
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker

from app.db_engine import create_async_engine
from app.services.lambda_runtime import run_sqs_batch, worker_event_loop

# `app.tenant_url` imports nothing (bar `os`), so it is safe on this
# dotenv-free path where `app.database` — which reaches `app.config` — is not.
from app.tenant_url import control_url_from_env, make_tenant_url

#: The one payload that selects the smoke. Exact match: anything else,
#: including an event carrying this key beside others, is an SQS batch.
SMOKE_EVENT = {"feohledger_smoke": "extraction"}

_SMOKE_SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "smoke_extraction.py"


def handler(event, context):
    """AWS Lambda entry point — processes an SQS batch (``lambda_runtime``)."""
    if event == SMOKE_EVENT:
        return run_extraction_smoke()
    return run_sqs_batch(event, _process_message)


def _load_smoke_script():
    # `scripts/` is not a package; load the file the image ships beside `app/`.
    # Imported here, not at module load: the script reaches `app.config`.
    name = "feohledger_smoke_extraction"
    module = sys.modules.get(name)
    if module is None:
        spec = importlib.util.spec_from_file_location(name, _SMOKE_SCRIPT)
        module = importlib.util.module_from_spec(spec)
        sys.modules[name] = module
        spec.loader.exec_module(module)
    return module


def run_extraction_smoke() -> dict:
    """Run ``smoke_extraction.run`` on the worker loop and return its verdict.

    ``passed`` is the script's own exit code read as a boolean; ``log`` is its
    printed lines, already scrubbed by the script for a public deploy log (no
    key, no UUID; the inputs are synthetic). The deploy step fails on
    ``passed`` being anything but ``true``, as deploy.sh fails on the exit code.
    """
    smoke = _load_smoke_script()
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        code = worker_event_loop().run_until_complete(smoke.run())
    return {
        "smoke": "extraction",
        "passed": code == smoke.EXIT_OK,
        "log": out.getvalue().splitlines(),
    }


async def _process_message(body: dict) -> None:
    invoice_id = uuid.UUID(body["invoice_id"])
    org_id = uuid.UUID(body["org_id"])
    actor_id = uuid.UUID(body["actor_id"])

    # Build DB connections from environment (Lambda uses env vars, not app.config)
    db_url = control_url_from_env()

    # Look up the org to find the tenant DB name
    control_engine = create_async_engine(db_url)
    control_factory = async_sessionmaker(control_engine, expire_on_commit=False)

    async with control_factory() as ctrl_db:
        from app.models.organization import Organization

        result = await ctrl_db.execute(select(Organization).where(Organization.id == org_id))
        org = result.scalar_one_or_none()
        if not org:
            await control_engine.dispose()
            return

    # Connect to the tenant DB. `org.db_name` comes off the resolved Organization
    # row above — never off the SQS body.
    tenant_url = make_tenant_url(db_url, org.db_name)
    tenant_engine = create_async_engine(tenant_url)
    tenant_factory = async_sessionmaker(tenant_engine, expire_on_commit=False)

    # Imported here, like `run_extraction` below: `app.database` reaches
    # `app.config`, which this module must not load at import time.
    from app.database import dispatch_engine_scope

    try:
        # The whole message runs under a dispatcher scope, as `local` mode's
        # worker does (`extraction_dispatch._run_local`): every
        # `control_session_factory()` / `get_tenant_engine()` underneath
        # resolves to these engines, on this loop, instead of the app-loop
        # globals; and work a commit hands to the scope's exit (the held ERP
        # figure read, decisions §816, §822) runs before this coroutine
        # returns, so before the invocation ends rather than as a task the
        # end of the invocation can freeze or drop. `tenant_factory() as db`
        # closes first, so that work gets the connection back.
        async with (
            dispatch_engine_scope(
                control_sessionmaker=control_factory,
                tenant_engines={org.db_name: tenant_engine},
            ),
            tenant_factory() as db,
        ):
            try:
                from app.models.invoice import Invoice
                from app.services.extraction import run_extraction
                from app.services.extraction_dispatch import ExtractionOptions

                result = await db.execute(select(Invoice).where(Invoice.id == invoice_id))
                invoice = result.scalar_one_or_none()
                if not invoice:
                    return

                # The dispatcher puts the re-extraction guards on the SQS body;
                # ignoring them here would make `lambda` mode re-link the vendor
                # and re-enter auto-approve on a supplier resubmission, which is
                # exactly what the flags exist to prevent. Absent keys decode to
                # False.
                options = ExtractionOptions.from_payload(body)
                await run_extraction(
                    db,
                    invoice,
                    actor_id=actor_id,
                    # The org's settings decide BYOK vs platform (and so whether
                    # this read is billable — decisions §253), the GL chart
                    # hints and the auto-approve config. Omitted, every
                    # lambda-mode extraction ran as `platform` on our key, a
                    # BYOK org included.
                    org_settings=org.settings,
                    skip_vendor_match=options.skip_vendor_match,
                    suppress_auto_approve=options.suppress_auto_approve,
                    land_in_draft=options.land_in_draft,
                )
            except Exception:
                await db.rollback()
                raise
    finally:
        await tenant_engine.dispose()
        await control_engine.dispose()
