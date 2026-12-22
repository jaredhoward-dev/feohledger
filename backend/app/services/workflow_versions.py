"""Keeping a workflow's steps as they were before something overwrites them:
the edit and restore routes, the adaptive threshold and an approval handover
(``services/approval_handover``) all save a version first."""

from __future__ import annotations

import uuid

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.workflow import WorkflowDefinition, WorkflowVersion


async def _next_version_number(db: AsyncSession, definition_id: uuid.UUID) -> int:
    current = (
        await db.execute(
            select(func.max(WorkflowVersion.version_number)).where(
                WorkflowVersion.definition_id == definition_id
            )
        )
    ).scalar()
    return int(current or 0) + 1


async def snapshot_version(
    db: AsyncSession,
    *,
    defn: WorkflowDefinition,
    org_id: uuid.UUID,
    actor_id: uuid.UUID | None,
    note: str | None,
) -> WorkflowVersion:
    """Persist the definition's CURRENT steps_config as a new version row."""
    version = WorkflowVersion(
        organization_id=org_id,
        definition_id=defn.id,
        version_number=await _next_version_number(db, defn.id),
        note=note,
        steps_config=defn.steps_config,
        created_by=actor_id,
    )
    db.add(version)
    await db.flush()
    await db.refresh(version)
    return version
