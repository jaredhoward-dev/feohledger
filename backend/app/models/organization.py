import uuid
from datetime import datetime

from sqlalchemy import Boolean, DateTime, ForeignKey, Index, Integer, String, text
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base, TimestampMixin


class Organization(Base, TimestampMixin):
    __tablename__ = "organizations"

    # The SCIM auth path resolves a tenant from the bearer digest on every
    # provisioning call. UNIQUE — two orgs sharing a digest would make that
    # lookup ambiguous — and partial, because the overwhelming majority of orgs
    # have SCIM off (NULL) and NULLs must not collide. Migration 0021 created
    # it; declared here so `create_all` builds it too.
    __table_args__ = (
        Index(
            "ix_organizations_scim_bearer_hash",
            "scim_bearer_hash",
            unique=True,
            postgresql_where=text("scim_bearer_hash IS NOT NULL"),
        ),
        # The realm index (migration 0117, decisions §295): one tenant per
        # OAuth ERP company. QuickBooks' webhooks name the company alone, and
        # this is how they find the tenant; two tenants on one company would
        # post into each other's books, so the database refuses the second.
        Index(
            "uq_organizations_erp_oauth_company",
            text("((settings -> 'erp' -> 'oauth') ->> 'provider')"),
            text("((settings -> 'erp' -> 'oauth') ->> 'external_tenant_id')"),
            unique=True,
            postgresql_where=text(
                "(((settings -> 'erp' -> 'oauth') ->> 'external_tenant_id') IS NOT NULL)"
            ),
        ),
        # The store index (migration 0154, decisions §613): one tenant per
        # OAuth commerce store. The consent's Redis claim and row-lock check
        # refuse a second tenant (§605); this catches the race they miss —
        # two tenants on one store would each push receipts into its stock.
        Index(
            "uq_organizations_commerce_oauth_store",
            text("((settings -> 'commerce' -> 'oauth') ->> 'provider')"),
            text("((settings -> 'commerce' -> 'oauth') ->> 'external_tenant_id')"),
            unique=True,
            postgresql_where=text(
                "(((settings -> 'commerce' -> 'oauth') ->> 'external_tenant_id') IS NOT NULL)"
            ),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    slug: Mapped[str] = mapped_column(String(100), unique=True, nullable=False)
    settings: Mapped[dict | None] = mapped_column(JSONB, default=dict)
    # LEGACY free-text label set at provisioning and never by a plan change —
    # not what the org is on. Every surface that names an org's plan reads its
    # live `Subscription` (`services/billing/entitlements.live_plan_codes`,
    # decisions §482); nothing displays this column any more.
    plan: Mapped[str] = mapped_column(String(50), default="free")
    db_name: Mapped[str] = mapped_column(String(100), unique=True, nullable=False)
    # sha256(hex) digest of the per-tenant SCIM bearer token. The plaintext
    # is shown to the admin exactly once at mint time and never persisted
    # again. Indexed (unique, partial) so the SCIM auth path can resolve
    # the tenant in O(log n) instead of scanning every org.
    scim_bearer_hash: Mapped[str | None] = mapped_column(String(64), nullable=True, default=None)
    # Who minted the live SCIM token (#614 Phase 3): it is revoked when that
    # person's partner access here ends (§703). Not a foreign key.
    scim_token_minted_by_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    # Whether that person was independent when they minted it (§703): an
    # `admin` the IdP grants through the token is independent only if so.
    scim_token_minter_independent: Mapped[bool | None] = mapped_column(Boolean)

    # Reseller / partner hierarchy (white-label). A nullable self-FK: when set,
    # THIS org is a branded CHILD tenant administered by the parent (partner /
    # reseller) org. NULL = a standalone tenant with no parent. Which orgs may
    # ACT as a partner is `is_partner` below (§574, §679); the
    # children an org actually administers are the rows pointing here. The
    # `/api/partner` surface scopes every child query to
    # `parent_org_id == <caller's org id>`, so the partner only ever sees /
    # affects its own children (the JWT org-claim cross-check in
    # `app.tenant.get_tenant` gates which org the caller resolves to first).
    # Control-plane only (orgs live in the control plane) — migration 0065.
    # See `docs/white-label.md` § Partner / reseller admin.
    parent_org_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("organizations.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
        default=None,
    )

    # The partner (reseller) capability — decisions §574, migration 0151;
    # self-service since §679. True lets this org's admins use `/api/partner`
    # (provision, attach, brand and detach child tenants) and shows the Partner
    # Admin row. Its one writer is `services/partner_capability`: a workspace
    # admin GRANTS it (signup's "I manage the books for other businesses", or
    # `POST /api/organization/partner-access`); only the operator REVOKES it
    # (`scripts/set_partner_capability.py`). Being ADOPTED needs no capability:
    # any admin may mint the consent link code
    # (`POST /api/organization/partner-link-code`). The migration backfilled
    # true for every org that already parented a child.
    is_partner: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=text("false"), nullable=False
    )

    # How many child workspaces this partner may create (`POST
    # /api/partner/children/provision`), set only by the operator
    # (`scripts/set_partner_capability.py --child-limit`). NULL = the
    # platform default, `FEOH_PARTNER_CHILD_LIMIT_DEFAULT` (decisions §679,
    # migration 0168).
    partner_child_limit: Mapped[int | None] = mapped_column(Integer, nullable=True, default=None)
    # How many child workspaces this partner HAS created, ever: incremented in
    # the provision transaction, under the partner's row lock, and never
    # decremented — a detached child is still a workspace (its own database)
    # this partner minted, so detaching does not hand the slot back. Adopting
    # an existing workspace does not count. Starts at 0 at migration 0168.
    partner_children_provisioned: Mapped[int] = mapped_column(
        Integer, default=0, server_default=text("0"), nullable=False
    )
    # The partner that CREATED this workspace (`POST /api/partner/children/
    # provision`), kept after a detach. Not a foreign key, so it outlives the
    # partner's deletion too: a workspace another partner created never grants
    # itself partner access (decisions §679), or the per-partner cap would bound
    # one org and not the tree. NULL for a workspace created any other way.
    # How the CURRENT parent link was made: "provision" (the partner created
    # this workspace) or "attach" (it adopted it by the workspace's own link
    # code); NULL while unparented. Only a provisioned link lets the partner
    # give its staff money-moving roles here (#614 Phase 3, decisions §703):
    # a link code consents to being managed, not to that, and a re-attach by
    # code after a detach must not bring the power back.
    partner_link_via: Mapped[str | None] = mapped_column(String(20))
    provisioned_by_org_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), nullable=True, default=None
    )

    # The workspace's OWNER: one membership, and nothing but the owner's own
    # act (a transfer), the operator's script or a partner handover changes
    # it (decisions §703, Owner model). Every read and write goes through
    # `services/workspace_owner`. Not a foreign key: the guards there keep the
    # membership from being removed while it owns the workspace. NULL for a
    # workspace with no owner (none had an active admin at migration 0171, or
    # a partner's interim owner left before the named owner joined).
    owner_membership_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), nullable=True, default=None
    )
    # A partner-created workspace whose named owner already had an account and
    # has not accepted their invitation yet: that address becomes the owner
    # when it does (`membership_invitations.makes_owner`). NULL otherwise.
    owner_handover_email: Mapped[str | None] = mapped_column(
        String(320), nullable=True, default=None
    )
    # When that handover was named or last re-sent (§703, migration 0176):
    # with the newest owner invitation's expiry, what dates a handover as
    # stale (`services/owner_claims.handover_stale`). Set and cleared only
    # with the handover, so revoking or erasing an invitation cannot reset it.
    owner_handover_sent_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True, default=None
    )
    # When the owner was confirmed as the client's own person (§703, migration
    # 0175). Only a confirmed owner who is not partner-held counts as an
    # INDEPENDENT root (`services/admin_independence`). Set with ownership
    # where its source is the client (signup, the CLI, a transfer by a
    # confirmed owner, a claim, the operator); NULL where a partner named the
    # owner, until that owner confirms (`POST /api/organization/owner/confirm`).
    owner_confirmed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True, default=None
    )

    # Relationships (only users live in control-plane DB alongside orgs)
    users: Mapped[list["User"]] = relationship(back_populates="organization")  # noqa: F821
    children: Mapped[list["Organization"]] = relationship(
        back_populates="parent",
        foreign_keys=[parent_org_id],
    )
    parent: Mapped["Organization | None"] = relationship(
        back_populates="children",
        remote_side=[id],
        foreign_keys=[parent_org_id],
    )
