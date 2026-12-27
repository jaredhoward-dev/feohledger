"""Schemas for user management endpoints."""

from datetime import datetime

from pydantic import BaseModel, Field, StrictBool, field_validator
from pydantic.json_schema import SkipJsonSchema

from app.api.pagination import PageMeta
from app.schemas.auth import MFAStepUpRequest
from app.utils.emails import is_reserved_erasure_address

#: The 422 an admin gets for an address on the erasure's reserved domain.
RESERVED_ADDRESS_MESSAGE = "This address is reserved and cannot be given to an account."


def _refuse_reserved_address(value: str | None) -> str | None:
    """Only an erasure writes an address on ``redacted.invalid`` (decisions
    §829): an admin can neither add nor rename an account onto one."""
    if is_reserved_erasure_address(value):
        raise ValueError(RESERVED_ADDRESS_MESSAGE)
    return value


class RoleResponse(BaseModel):
    id: str
    name: str
    description: str | None = None
    # `is_system=True` for the four built-in roles (admin, ap_manager,
    # ap_clerk, cfo) — those gate hardcoded routes and can't be edited
    # or deleted. False for org-minted custom roles.
    is_system: bool = False
    # True for a system role only an admin may grant, or change on an account
    # that holds it (`permissions.ADMIN_ONLY_SYSTEM_ROLES`). The user picker
    # reads it so a non-admin user-manager is not offered a grant the server
    # refuses.
    admin_only: bool = False
    # The role's effective granular permissions (a list of catalog strings).
    # For a system role this is its static default set; for a custom role it's
    # the stored list. Drives the /admin/roles permission checkboxes + makes a
    # custom role's grants visible.
    permissions: list[str] = []

    model_config = {"from_attributes": True}


class CreateRoleRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=50)
    description: str | None = Field(default=None, max_length=255)
    # Granular permissions to grant this custom role. Sanitized to the known
    # catalog server-side; an unknown / empty value grants nothing.
    permissions: list[str] = []
    #: A second-factor proof (`code` or `assertion`), required only when
    #: `permissions` carries a catalog permission (decisions §678).
    step_up: MFAStepUpRequest | None = None


class UpdateRoleRequest(BaseModel):
    description: str | None = Field(default=None, max_length=255)
    # Omitted (None) → leave permissions untouched. A provided list (even empty)
    # replaces the role's permissions. Sanitized to the catalog server-side.
    permissions: list[str] | None = Field(default=None)
    #: A second-factor proof, required only when `permissions` ADDS a catalog
    #: permission the role does not already hold (decisions §678).
    step_up: MFAStepUpRequest | None = None


class PermissionCatalogEntry(BaseModel):
    """One row of the granular-permission catalog the role editor renders."""

    key: str
    label: str


class AdminUserResponse(BaseModel):
    id: str
    email: str
    full_name: str
    is_active: bool
    roles: list[RoleResponse]
    created_at: str
    #: Added but not yet joined: an account that has never signed in, or an
    #: invitation not yet accepted. The same for both (decisions §703).
    pending: bool = False
    #: While pending: when the last link sent stops working (ISO 8601).
    invite_expires_at: str | None = None
    #: The partner whose invitation brought this person in, when one did.
    via_partner: str | None = None
    #: This member owns the workspace (decisions §703, Owner model).
    is_owner: bool = False
    #: On the owner's row only: the partner that named them owner, until they
    #: confirm the workspace is theirs (the roster's "Owner named by").
    owner_named_by: str | None = None
    #: An active admin who counts as the workspace's own: its owner, confirmed
    #: as the client's own, or not granted by a partner's staff (decisions
    #: §703, admin independence). False for everyone else.
    independent: bool = False
    #: An active admin who is not independent only because nothing records
    #: who made them admin (a grant from before that was recorded): the
    #: roster says "not yet confirmed", never "added by a partner".
    independence_unrecorded: bool = False
    #: Money roles held until the owner or an independent admin confirms this
    #: person: a partner's leaver added them (decisions §703). Empty when none.
    held_roles: list[str] = []
    #: The caller owns the workspace and may make this person its own
    #: (``POST /api/organization/owner/rehome``, decisions §949): a partner
    #: brought them in, and they no longer work for it.
    can_rehome: bool = False
    #: The invitation of the owner a partner named, while the workspace waits
    #: for them, and the caller may only re-send it: withdrawing, deactivating,
    #: re-addressing it or changing its roles is ``409
    #: workspace_owner_invitation_protected`` (decisions §1003).
    owner_invitation_held: bool = False

    model_config = {"from_attributes": True}


class AdminUserListResponse(PageMeta):
    items: list[AdminUserResponse]
    total: int


class CreateUserRequest(BaseModel):
    email: str = Field(..., max_length=320)
    full_name: str = Field(..., max_length=255)
    role_names: list[str] = []
    #: A second-factor proof (`code` or `assertion`; a password is ignored),
    #: required only when `role_names` grants a name-gated system role
    #: (`permissions.ADMIN_ONLY_SYSTEM_ROLES`) or a custom role holding a
    #: catalog permission (decisions §678).
    step_up: MFAStepUpRequest | None = None

    _email_not_reserved = field_validator("email")(_refuse_reserved_address)


class CreateUserResponse(AdminUserResponse):
    """Returned on user creation. Carries NO credential: the new user was
    emailed a single-use set-password link (`docs/decisions.md` §283), and only
    when it stops working is shown here, so the admin can say so."""

    set_password_link_expires_at: datetime


class ResetUserPasswordResponse(AdminUserResponse):
    """Returned by an admin password reset. Same shape as `CreateUserResponse`
    on purpose: the password is cleared and a set-password link mailed to the
    user's own address; no credential is ever in the response."""

    set_password_link_expires_at: datetime
    # False when the forced logout failed (Redis unreachable) after the reset
    # committed — the user's existing sessions may still be live, and the admin
    # should run the standalone force-logout.
    sessions_revoked: bool | None = True
    # Whether this request mailed anything. False: a client owner's invitation
    # went within the last hour and is left to be used; the expiry above is
    # that link's (decisions §986).
    sent: bool = True


class UpdateUserRequest(BaseModel):
    full_name: str | None = Field(default=None, max_length=255)
    email: str | None = Field(default=None, max_length=320)
    is_active: StrictBool | None = None
    role_names: list[str] | None = None
    #: A second-factor proof, required only when `role_names` ADDS a
    #: name-gated system role, or a custom role holding a catalog permission,
    #: that the account does not already hold (decisions §678).
    step_up: MFAStepUpRequest | None = None
    # REMOVED as a writable field (#566). Kept only so a request that still
    # sends it is refused with a coded 422 by the handler instead of having the
    # key silently dropped — an old client must learn the reset did not happen.
    # Hidden from the schema; any type is accepted so the refusal, not a type
    # error, is what the caller sees.
    password: SkipJsonSchema[object | None] = None

    _email_not_reserved = field_validator("email")(_refuse_reserved_address)


class ConfirmIndependentRequest(BaseModel):
    """``POST /api/admin/users/{id}/confirm-independent`` (decisions §703):
    the sensitive step-up (``admin_independence_confirm``)."""

    step_up: MFAStepUpRequest | None = None


class UserDeleteOverrideRequest(BaseModel):
    """An admin's delete of a member past the open records that refuse a plain
    delete (``POST /api/admin/users/{user_id}/delete-override``, decisions
    §864), under the same rule as the erasure override (§859). ``reason`` is
    why the workspace proceeds while records are still open; it is kept on
    the ``user.delete_override`` audit row, so it names no one."""

    reason: str = Field(..., min_length=10, max_length=500)
    step_up: MFAStepUpRequest | None = Field(
        default=None,
        description=(
            "A current authenticator `code`, or a passkey `assertion` minted by "
            "/api/auth/mfa/step-up/passkey for operation `user_delete_override`."
        ),
    )

    @field_validator("reason")
    @classmethod
    def _reason_says_something(cls, value: str) -> str:
        # Judged trimmed and kept trimmed, as the erasure override's reason is.
        trimmed = value.strip()
        if len(trimmed) < 10:
            raise ValueError("reason must be at least 10 characters, not counting spaces")
        return trimmed
