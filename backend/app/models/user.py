import uuid
from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, Index, String, Text, UniqueConstraint, text
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, query_expression, relationship

from app.models.base import Base, TimestampMixin


class Role(Base, TimestampMixin):
    __tablename__ = "roles"

    # Role-name uniqueness, the invariant `provision_tenant` and the RBAC
    # checks rely on:
    #   * uq_roles_name_org  — plain UNIQUE(name, organization_id) from
    #     migration 0014. Keeps org-scoped custom roles unique within an org,
    #     but does NOT constrain system roles: Postgres treats two NULL
    #     organization_ids as distinct, so duplicate `admin` rows could slip in
    #     (and did — breaking provision_tenant's `scalar_one_or_none()` role
    #     lookup with MultipleResultsFound). Declared here too so create_all
    #     (CI / fresh control DBs) matches what migrations produce.
    #   * uq_roles_system_name — partial unique on `name` WHERE org_id IS NULL,
    #     which closes that gap. Added in migration 0028 for existing DBs.
    __table_args__ = (
        UniqueConstraint("name", "organization_id", name="uq_roles_name_org"),
        Index(
            "uq_roles_system_name",
            "name",
            unique=True,
            postgresql_where=text("organization_id IS NULL"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    name: Mapped[str] = mapped_column(String(50), nullable=False)
    description: Mapped[str | None] = mapped_column(String(255))
    # NULL = system role (admin / ap_manager / ap_clerk / cfo) — applies
    # across every tenant. Non-NULL = a custom role minted by an org admin
    # via /api/admin/roles. Uniqueness is on (name, organization_id), so
    # two orgs can both define their own "Approver" without collision.
    organization_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), index=True)

    # Granular permissions for a CUSTOM role (a list of dotted permission
    # strings from `app.api.permissions.ALL_PERMISSIONS`). NULL = a system
    # role, which resolves its permissions from the static
    # `ROLE_DEFAULT_PERMISSIONS` map instead — never from this column. A custom
    # role with an empty list grants nothing (the inert default, unchanged).
    # See migration 0062 + `app/api/permissions.py`.
    permissions: Mapped[list | None] = mapped_column(JSONB, nullable=True)

    memberships: Mapped[list["Membership"]] = relationship(  # noqa: F821
        secondary="user_roles", back_populates="roles"
    )


class UserRole(Base):
    """A role granted to one MEMBERSHIP (#614 Phase 2, ``docs/decisions.md`` §698).

    Keyed by the membership, not the account: a person who is admin in one
    workspace and a clerk in another holds two memberships, and each grant
    belongs to exactly one of them. There is no account-level role, so no code
    path can read the admin grant while acting in the clerk's workspace.
    Deleting a membership cascades its grants.
    """

    __tablename__ = "user_roles"

    membership_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("memberships.id", ondelete="CASCADE"), primary_key=True
    )
    role_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("roles.id"), primary_key=True
    )

    # Never read: it exists so the unit of work knows a grant depends on its
    # membership and inserts the membership first in a shared flush. Without a
    # relationship SQLAlchemy does not order two mappers' inserts by the
    # table's foreign key, and `add_home_membership` + `UserRole(...)` in one
    # flush failed the FK (seen in the e2e seed).
    membership: Mapped["Membership"] = relationship(  # noqa: F821
        overlaps="roles,memberships"
    )


class User(Base, TimestampMixin):
    __tablename__ = "users"

    # The SSO callback's identity lookup — `(sso_provider, sso_provider_id)` on
    # every OIDC/SAML sign-in. Partial, because a password account leaves both
    # NULL. Migration 0004's; declared here so `create_all` builds it too.
    __table_args__ = (
        Index(
            "ix_users_sso_lookup",
            "sso_provider",
            "sso_provider_id",
            postgresql_where=text("sso_provider IS NOT NULL"),
        ),
        # One account per address WITHOUT regard to case — the login identifier
        # (`utils/emails`). An expression index, not `unique=True` on the
        # column: `email_matches` compares `lower(email)`, which a plain btree
        # cannot serve, and a plain UNIQUE let `Jane@x` and `jane@x` coexist.
        # Migration 0138's; declared here so `create_all` builds it too.
        Index("uq_users_email_lower", text("lower(email)"), unique=True),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    # Unique via `uq_users_email_lower` above, never a plain UNIQUE (§475).
    email: Mapped[str] = mapped_column(String(320), nullable=False)
    full_name: Mapped[str] = mapped_column(String(255), nullable=False)
    sso_provider: Mapped[str | None] = mapped_column(String(50))
    sso_provider_id: Mapped[str | None] = mapped_column(String(255))
    hashed_password: Mapped[str | None] = mapped_column(String(255))
    is_active: Mapped[bool] = mapped_column(default=True)
    must_change_password: Mapped[bool] = mapped_column(default=False, nullable=False)
    #: When an erasure took this account (decisions §829): set by
    #: ``services/privacy_erasure.erase_user`` and by nothing else, and never
    #: cleared. The one mark every reader keys "erased" on
    #: (``services/member_names.not_erased`` / ``is_erased_member``): the
    #: tombstone address it also leaves is a shape any address could have.
    erased_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    #: When the person last changed their own address (decisions §952): an
    #: approval link mailed before then is in a mailbox that is no longer
    #: theirs to answer from, and is refused (``api/email_actions``).
    email_changed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    # MFA — TOTP shared secret + enrollment metadata. `mfa_secret` holds the
    # SEALED base32 TOTP seed; it's populated during enrollment and only
    # treated as "active" once `mfa_enabled` flips true (after the user
    # successfully verifies a code). The pending secret stays around so the
    # user can scan the QR again without restarting enrollment.
    # Sealed at rest: a `sealed_values` token bound to this row's id, written
    # and opened only by `mfa.seal_totp_seed` / `mfa.open_totp_seed` (migration
    # 0164, decisions §665). Truthiness still means "a seed is stored".
    mfa_secret: Mapped[str | None] = mapped_column(Text)
    mfa_enabled: Mapped[bool] = mapped_column(default=False, nullable=False)
    mfa_enrolled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    # LEGACY, read by nothing (#614 Phase 5, decisions §724..§727).
    # Out-of-office delegation, notification preferences and push device
    # registrations belong to a MEMBERSHIP since migration 0178
    # (`models/membership.py`); these four are the account-level columns they
    # were copied from. They stay in the table for one release because the
    # deploy migrates before it rolls the containers, and the previous
    # release selects them on every request (dropping them in 0178 would have
    # failed every signed-in call for the length of the roll, as 0170 did).
    # The attribute names carry `legacy_` so that code still reading
    # `user.notification_prefs` fails loudly instead of reading a stale copy;
    # `tests/test_membership_preferences.py` holds `app/` to the two places
    # that may name them (here, and erasure blanking the stale copy). A later
    # migration drops the columns.
    legacy_delegate_to_id: Mapped[uuid.UUID | None] = mapped_column(
        "delegate_to_id", UUID(as_uuid=True)
    )
    legacy_delegate_until: Mapped[datetime | None] = mapped_column(
        "delegate_until", DateTime(timezone=True)
    )
    legacy_notification_prefs: Mapped[dict] = mapped_column(
        "notification_prefs", JSONB, nullable=False, default=dict, server_default="{}"
    )
    legacy_device_tokens: Mapped[dict] = mapped_column(
        "device_tokens", JSONB, nullable=False, default=dict, server_default="{}"
    )

    # Account-level email language preference — "what language to email this
    # person in" (signup/welcome, invoice notifications, supplier chat). NULL =
    # English fallback. Deliberately NOT per membership (decisions §726):
    # it is the person's own reading language, and mail sent before any
    # workspace is chosen (reset, workspace lookup, invitations) needs it.
    # Validated against the supported set at the write path
    # (PATCH /api/auth/me); read ONLY by the email-rendering path
    # (services/email_adapters/email_catalogue.py), never to drive in-app UI —
    # that's the frontend's separate per-device locale. See docs/notifications.md.
    locale: Mapped[str | None] = mapped_column(String(16))

    organization_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("organizations.id"), nullable=False
    )

    organization: Mapped["Organization"] = relationship(back_populates="users")  # noqa: F821

    # Every workspace this account belongs to (#614). Listing only: who may
    # act where is decided by the ONE membership bound below, never by this.
    memberships: Mapped[list["Membership"]] = relationship(  # noqa: F821
        foreign_keys="Membership.user_id",
        viewonly=True,
    )

    # Transient: the membership this account is acting through on this
    # request (#614 Phase 2, ``docs/decisions.md`` §698). Bound by the auth
    # resolver (`deps.get_authenticated_user`) from the token's `mid` / `org`
    # claims, or by `services/memberships.bind_membership` wherever code
    # loads a person in a known workspace. NOT a column.
    membership = None  # Membership | None

    @property
    def workspace_id(self) -> uuid.UUID:
        """The workspace this account is acting in: its bound membership's.

        Fails closed: an account with no membership bound has no workspace,
        and a silent fallback to its home (`organization_id`) is exactly the
        cross-workspace bleed #614's Security section forbids.
        """
        if self.membership is None:
            raise RuntimeError("User.workspace_id read with no membership bound")
        return self.membership.organization_id

    @property
    def roles(self) -> list[Role]:
        """The roles IN FORCE on the bound membership: what this person may
        do in that workspace. There are no account-level roles.

        Money roles HELD until the client confirms the person
        (`memberships.roles_held_at`, decisions §703) are left out here, at
        the source, so every authority read (permissions, approval links,
        approver routing, delegation, notification routing) sees the hold
        whoever loaded the person. `granted_roles` is the raw grant."""
        if self.membership is None:
            raise RuntimeError("User.roles read with no membership bound")
        from app.models.membership import roles_in_force

        return roles_in_force(self.membership)

    @property
    def granted_roles(self) -> list[Role]:
        """Every role the bound membership was GRANTED, held or not: for the
        roster, the role editor's diff, access reviews, the audit trail and a
        data-subject export, never for deciding what the person may do."""
        if self.membership is None:
            raise RuntimeError("User.granted_roles read with no membership bound")
        return self.membership.roles

    # Transient (non-persisted) request-scoped cache of the user's effective
    # granular permissions — the union over `roles`, computed in
    # `get_current_user`. NOT a DB column; just a plain attribute the auth path
    # populates so `require_permission` / `/auth/me` read it without recomputing
    # or re-querying. Defaults to an empty frozenset on a freshly-built User.
    effective_permissions: frozenset[str] = frozenset()

    # How many of the legal documents in force (`legal_acceptance.
    # CURRENT_LEGAL_VERSIONS`) this user has accepted at their current version.
    # NOT a column: loaded only by the auth resolver, which folds the count into
    # the query that already reads the user (`with_expression`), so the Terms /
    # Privacy gate costs no extra round trip (decisions §505). `None` wherever
    # the user was loaded any other way; `legal_acceptance.requires_acceptance`
    # then counts with a query of its own.
    legal_current_acceptances: Mapped[int | None] = query_expression()
