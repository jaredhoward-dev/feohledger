"""AWS Lambda handler for ERP integration.

Triggered by SQS messages when erp_mode = "lambda".
Each message contains { invoice_id, org_id, actor_id }.

Deploy this module as the Lambda handler: app.services.erp_lambda.handler
"""

import json
import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker

from app.db_engine import create_async_engine
from app.services.lambda_runtime import run_sqs_batch

# `app.tenant_url` imports nothing (bar `os`), so it is safe on this
# dotenv-free path where `app.database` — which reaches `app.config` — is not.
from app.tenant_url import control_url_from_env, make_tenant_url


def handler(event, context):
    """AWS Lambda entry point — processes an SQS batch (``lambda_runtime``)."""
    return run_sqs_batch(_with_push_tokens(event), _process_message)


def _with_push_tokens(event: dict) -> dict:
    """Give every record a push owner token (`erp.PUSH_OWNER_KEY`, decisions
    §812): the one ``erp_dispatch`` put in the body, or, for a message queued
    before the token existed, one derived from the record's SQS ``messageId``,
    which every redelivery of that message carries unchanged. Without it each
    delivery of such a message got a fresh owner and a redelivery found its
    own earlier claim foreign. A body that does not parse is left as it is for
    ``run_sqs_batch`` to report."""
    records = []
    for record in (event or {}).get("Records") or []:
        try:
            body = json.loads(record["body"])
        except (KeyError, TypeError, ValueError):
            records.append(record)
            continue
        message_id = record.get("messageId")
        if isinstance(body, dict) and not body.get("push_token") and message_id:
            body = {**body, "push_token": f"sqs:{message_id}"}
            record = {**record, "body": json.dumps(body)}
        records.append(record)
    return {**(event or {}), "Records": records}


async def _process_message(body: dict) -> None:
    invoice_id = uuid.UUID(body["invoice_id"])
    org_id = uuid.UUID(body["org_id"])
    # Null when no person started the push (an auto-send after a system
    # auto-approval, decisions §304).
    actor_id = uuid.UUID(body["actor_id"]) if body.get("actor_id") else None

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

        # The org's configured ERP adapter, credentials unsealed through the one
        # accessor; None falls back to mock in _call_erp.
        from app.services.credential_crypto import CredentialCryptoError
        from app.services.provider_credentials import provider_config

        credentials_ok = True
        try:
            erp_config = await provider_config(org, "erp", db=ctrl_db)
        except CredentialCryptoError:
            erp_config, credentials_ok = None, False

    # Connect to the tenant DB. `org.db_name` comes off the resolved Organization
    # row above — never off the SQS body.
    tenant_url = make_tenant_url(db_url, org.db_name)
    tenant_engine = create_async_engine(tenant_url)
    tenant_factory = async_sessionmaker(tenant_engine, expire_on_commit=False)

    async with tenant_factory() as db:
        try:
            from app.models.invoice import Invoice
            from app.services.erp import send_to_erp_internal

            result = await db.execute(select(Invoice).where(Invoice.id == invoice_id))
            invoice = result.scalar_one_or_none()
            if not invoice:
                return
            if not credentials_ok:
                from app.services.erp import fail_erp_send_without_credentials

                await fail_erp_send_without_credentials(
                    db, invoice, actor_id=actor_id, owner=body.get("push_token")
                )
                return

            # Invoice is already in sending_to_erp state — run the ERP call
            # The message's token owns the push, so a redelivery of this
            # message resumes it; a message from before the token existed
            # carries one derived from its SQS messageId (`handler`, §812).
            await send_to_erp_internal(
                db,
                invoice,
                actor_id=actor_id,
                erp_config=erp_config,
                owner=body.get("push_token"),
            )
        except Exception:
            await db.rollback()
            raise
        finally:
            await tenant_engine.dispose()
            await control_engine.dispose()
