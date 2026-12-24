"""Whether a vendor merge may have moved a row onto the vendor it is on.

A merge rewrites ``vendor_id`` on every child row of a duplicate and leaves
nothing on the row to say so. For a row older than the column that records its
origin, the only honest question is whether a merge into its vendor has happened
since the row was written.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import ColumnElement, and_, or_, select

from app.models.vendor import Vendor
from app.models.workflow import AuditLog


def no_merge_into_since(model: Any, since: Any) -> ColumnElement[bool]:
    """SQL for "no merge into this row's ``vendor_id`` since ``since``", for a
    query over ``model``: by the retired vendors' own records, and by the audit
    row, which is all a merge older than migration 0128 left."""
    merged_in_since = (
        select(Vendor.id)
        .where(
            Vendor.merged_into_vendor_id == model.vendor_id,
            or_(Vendor.merged_at.is_(None), Vendor.merged_at >= since),
        )
        .correlate(model)
        .exists()
    )
    merge_audited_since = (
        select(AuditLog.id)
        .where(
            AuditLog.action == "vendor.merged",
            AuditLog.entity_type == "vendor",
            AuditLog.entity_id == model.vendor_id,
            AuditLog.created_at >= since,
        )
        .correlate(model)
        .exists()
    )
    return and_(~merged_in_since, ~merge_audited_since)
