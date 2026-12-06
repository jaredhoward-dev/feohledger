"""Provider-neutral identity provisioning shared by every SSO protocol.

Both the OIDC callback (`api/auth_sso.py`) and the SAML ACS
(`api/auth_saml.py`) land here once they have a verified
`(provider, subject, email)` tuple from the IdP. Keeping JIT provisioning
and the email-domain allowlist in one place means the two protocols share
the exact same user-matching, role-defaulting, and SSO-linking semantics —
the protocol-specific code only differs in how it *verifies* the IdP
response, never in how it maps that response onto a `User`.
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Mapping
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.models.membership import Membership
from app.models.organization import Organization
from app.models.user import Role, User, UserRole
from app.services.memberships import (
    add_home_membership,
    assert_sole_membership,
    bind_membership,
)
from app.utils.emails import (
    email_matches,
    exact_email_first,
    is_header_safe,
    normalize_email,
)

logger = logging.getLogger(__name__)


class DeactivatedAccount(ValueError):
    """Raised when the IdP authenticated someone whose app account is disabled.

    Offboarding from a workspace is expressed as `memberships.is_active =
    false` (#614 Phase 2) — set by an admin (`PATCH /api/admin/users/{id}`) or
    by an IdP deprovision (SCIM `active: false`, `DELETE
    /scim/v2/Users/{id}`); an account switched off as a whole
    (`users.is_active = false`) is refused the same way. The IdP may still authenticate that
    person for a while (a stale session, a directory that hasn't converged, or
    an app-level deactivation the IdP never learns about), so the SSO callback
    is the place that has to say no.

    Without this, both SSO callbacks happily minted an access token for a
    deactivated account. The token was inert — `get_current_user` refuses an
    inactive user — but the caller was told the sign-in SUCCEEDED, the session
    was tracked, and an `auth.sso.login.success` / `auth.saml.login.success`
    row landed in the SOX trail for someone who no longer has access. The
    equivalent password-login branch has always refused; this closes the SSO
    side.

    Carries only the resolved user id — never the email — so the SAML caller
    can keep its PII-out-of-logs posture.
    """

    def __init__(self, user_id: uuid.UUID) -> None:
        self.user_id = user_id
        super().__init__("This account has been deactivated.")


class EmailInOtherWorkspace(ValueError):
    """Raised when the IdP asserted an address that already names an account in
    ANOTHER workspace.

    `users.email` is globally unique — one address is one account in one
    workspace (`models/user.py`) — so branch 3 of `jit_provision` cannot create
    a second account for it. Before this was detected, the insert tripped the
    UNIQUE constraint at flush and both SSO callbacks answered a bare 500 with
    no audit row, so neither the person signing in nor this workspace's admin
    could tell what had happened (`docs/decisions.md` §291).

    Carries nothing: not the other account's id, not its workspace. The caller
    audits into the workspace the IdP belongs to, whose admin must not learn
    more about another tenant's account than that the address is taken — which
    `POST /api/admin/users` already tells them.
    """

    def __init__(self) -> None:
        super().__init__("This email address already has an account in another workspace.")


async def email_holder_org_id(
    db: AsyncSession, email: str, *, exclude_user_id: uuid.UUID | None = None
) -> uuid.UUID | None:
    """The organization whose account holds ``email``, or ``None`` when free.

    Platform-wide and case-insensitive, matching what the global UNIQUE on
    `users.email` (plus `utils/emails` normalization) actually enforces. Every
    path that creates or renames an account asks this before writing, so a
    collision becomes a stated refusal rather than an IntegrityError at flush:
    SSO/SAML JIT (here), `POST`/`PATCH /api/admin/users`, and SCIM's
    `_email_taken`. The org id lets a caller tell "already in this workspace"
    from "belongs to another workspace" without ever naming the other one.

    A HOME read (#614 Phase 2): the address names one ACCOUNT platform-wide,
    and the account's home workspace is the one it was created in. While every
    account has exactly one membership (its home) that is also "the workspace
    it belongs to"; Phase 3, which lets an existing address join a second
    workspace, replaces the "already in this workspace" reading with a
    membership check.
    """
    stmt = select(User.organization_id).where(email_matches(User.email, email))
    if exclude_user_id is not None:
        stmt = stmt.where(User.id != exclude_user_id)
    return (await db.execute(stmt.limit(1))).scalar_one_or_none()


class UnsafeEmailAddress(ValueError):
    """Raised when an IdP-supplied email carries a character that can never
    reach a mail header — a CR/LF above all.

    The address becomes a login AND a notification destination, so a newline in
    it is the SMTP header-injection primitive (an attacker-chosen `Bcc:` on
    every mail that tenant's app sends the user). Refused rather than silently
    stripped: rewriting an identity the IdP asserted is worse than declining to
    provision it.

    Deliberately narrower than `utils/emails.looks_like_email` — see
    `is_header_safe` for why the full shape rule is not imposed here.
    """

    def __init__(self, email: str) -> None:
        self.email = email
        super().__init__("The identity provider supplied an unusable email address.")


class EmailDomainNotAllowed(ValueError):
    """Raised when a verified IdP email falls outside the tenant's allowlist.

    Carries the normalized email so the OIDC caller can preserve its existing
    audit detail; the SAML caller deliberately drops it (PII-out-of-logs).
    """

    def __init__(self, email: str) -> None:
        self.email = email
        super().__init__("Email domain is not allowed for this workspace.")


def extract_and_check_email(email_raw: str, allowed_email_domains: list[str]) -> str:
    """Normalize an IdP-supplied email and enforce the optional domain allowlist.

    Returns the lower-cased, stripped email. Raises `EmailDomainNotAllowed`
    (carrying the normalized email) when an allowlist is configured and the
    email's domain isn't on it. An empty allowlist means "any domain".

    Raises `UnsafeEmailAddress` when the value carries a control character. The
    strip() below removes a trailing newline, but an INTERIOR one survives it,
    and this address is stored as `User.email` — a login and the destination of
    every notification the app sends that user. A tenant's own IdP is trusted
    to assert identities, not to inject mail headers.
    """
    email = normalize_email(email_raw)
    if not is_header_safe(email):
        raise UnsafeEmailAddress(email)
    if allowed_email_domains:
        domain = email.rsplit("@", 1)[-1]
        if domain not in allowed_email_domains:
            raise EmailDomainNotAllowed(email)
    return email


def _claim_is_true(value: object) -> bool:
    """A boolean claim reads true only as JSON ``true`` or the string ``"true"``.

    Some IdPs serialize booleans as strings; anything else — absent, ``false``,
    ``"1"``, an object — reads false, so an unexpected shape fails closed.
    """
    if value is True:
        return True
    return isinstance(value, str) and value.strip().lower() == "true"


def oidc_verified_email(claims: Mapping[str, Any]) -> str | None:
    """The ID token's ``email`` claim, but only when the IdP vouches for it.

    The address is what links an SSO sign-in to an EXISTING account
    (`jit_provision` branch 2, which can be an admin's) and what the domain
    allowlist reads, so it has to be one the IdP has verified the person
    controls. An IdP that allows self-signup or lets a user edit their own
    profile email can otherwise assert anyone's address. Accepted as verified:

    - ``email_verified`` true — the OIDC Core standard claim (Okta, Google,
      Keycloak, Auth0, Authentik all emit it with the ``email`` scope);
    - ``xms_edov`` true — Microsoft Entra ID's optional "email domain owner
      verified" claim. Entra omits ``email_verified``; a tenant adds
      ``xms_edov`` to the app registration's optional ID-token claims.

    Absent counts as unverified. ``preferred_username`` and ``upn`` are never
    used as a fallback: neither carries any verification statement. Returns
    ``None`` when there is no verified address; the caller then matches by the
    IdP's stable subject only (`subject_bound_user`). Reasoning:
    `docs/decisions.md` §660.
    """
    email = claims.get("email")
    if not isinstance(email, str) or not email.strip():
        return None
    if _claim_is_true(claims.get("email_verified")) or _claim_is_true(claims.get("xms_edov")):
        return email
    return None


def _member_in(org: Organization):
    """``select(User, Membership)`` for accounts holding a membership in
    ``org`` — active or not, so a removed member is found and refused rather
    than mistaken for a stranger (#614 Phase 2). The IdP of ``org`` may only
    ever sign someone into ``org``: an account is matched through its
    membership there, never through its home workspace."""
    return (
        select(User, Membership)
        .join(
            Membership,
            (Membership.user_id == User.id) & (Membership.organization_id == org.id),
        )
        .options(selectinload(Membership.roles))
    )


def _bound(row) -> User | None:
    """The matched account, bound to its membership in the IdP's workspace."""
    if row is None:
        return None
    user, membership = row
    return bind_membership(user, membership)


def _refuse_if_inactive(user: User) -> None:
    """`DeactivatedAccount` when the workspace ended the membership or the
    account itself is switched off — the two ways a person loses access."""
    if not user.is_active or not user.membership.is_active:
        raise DeactivatedAccount(user.id)


async def subject_bound_user(
    db: AsyncSession, org: Organization, provider: str, sub: str
) -> User | None:
    """This workspace's member already bound to ``(provider, sub)``, active or
    not, bound to its membership here.

    The IdP's subject is stable and IdP-issued, so matching on it needs no
    verified email: it can only find an account an earlier sign-in (or an
    admin / SCIM) bound to this exact identity. `jit_provision` branch 1.
    """
    row = (
        await db.execute(
            _member_in(org).where(User.sso_provider == provider, User.sso_provider_id == sub)
        )
    ).one_or_none()
    return _bound(row)


async def _member_by_email(db: AsyncSession, org: Organization, email: str) -> User | None:
    """This workspace's member for ``email`` (case-insensitive), active or not,
    bound to its membership here."""
    row = (
        await db.execute(
            _member_in(org)
            .where(email_matches(User.email, email))
            .order_by(exact_email_first(User.email, email).desc())
            .limit(1)
        )
    ).first()
    return _bound(row)


async def _active_user_in_org_by_email(
    db: AsyncSession, org: Organization, email: str
) -> User | None:
    """This workspace's member for ``email`` (case-insensitive), refusing a
    removed or deactivated one with `DeactivatedAccount`."""
    user = await _member_by_email(db, org, email)
    if user is not None:
        _refuse_if_inactive(user)
    return user


async def jit_provision(
    db: AsyncSession,
    org: Organization,
    email: str,
    sub: str,
    provider: str,
    claims: dict,
) -> User:
    """Find or create the user, returned BOUND to its membership in ``org``
    (#614 Phase 2): the session the caller mints acts through that
    membership, and an IdP only ever signs someone into its own workspace.
    Matching order, each branch only among accounts holding a membership in
    ``org``:
    1. (sso_provider, sso_provider_id) — durable across email changes
    2. (membership in org, email) — links SSO to an existing password user
    3. New user with JIT-provisioned admin role if org has no users yet,
       otherwise ap_clerk (least-privilege default) — unless the address
       already names an account in ANOTHER workspace, which raises
       `EmailInOtherWorkspace` (branches 1 and 2 searched only this org).

    ``email`` must be one the IdP vouches for: branches 2 and 3 act on it.
    The OIDC caller passes only `oidc_verified_email` (or, with none, the
    address already stored on the subject-bound account — which then matches in
    branch 1); SAML passes the assertion's signed NameID / attribute
    (`docs/decisions.md` §660).

    A matched account whose membership here was ended, or whose account is
    switched off, raises `DeactivatedAccount` rather than
    being returned, so neither SSO callback can mint a session for someone who
    has been offboarded. Branch 3 always creates an active user, so only the two
    match branches can trip it. The raise happens BEFORE any SSO re-link write,
    so a disabled account can't have its `sso_provider_id` silently rebound by a
    login attempt either.

    Note on provider transitions: the durable key is (sso_provider,
    sso_provider_id), so a tenant that switches a user from OIDC
    (provider="okta"/"entra") to SAML (provider="saml", subject=NameID)
    won't match on step 1 the first time — it falls to the email-link
    branch (step 2), which rebinds sso_provider/sso_provider_id to the new
    protocol. Intentional and deterministic; documented in
    docs/authentication.md.
    """
    # 1. Durable match
    user = await subject_bound_user(db, org, provider, sub)
    if user is not None:
        _refuse_if_inactive(user)

    # 2. Link by email — first SSO login for an existing password user
    if user is None:
        # Case-insensitive: an admin-created `Jane@Acme.com` IS the
        # `jane@acme.com` the IdP asserts. An exact compare missed her and fell
        # through to branch 3, minting a second account as `ap_clerk`.
        user = await _member_by_email(db, org, email)
        if user is not None:
            _refuse_if_inactive(user)
            # The SSO link is on the ACCOUNT: once an account can hold a
            # second membership, this workspace's IdP rebinding it would be an
            # account-level write, so it is refused (409) until Phase 3
            # decides the flow (#614 Security item 1, decisions §693).
            if user.sso_provider_id != sub or user.sso_provider != provider:
                await assert_sole_membership(db, user.id)
            user.sso_provider = provider
            user.sso_provider_id = sub
            logger.info("Linked SSO (%s) to existing user %s", provider, email)

    # 3. Create new
    if user is None:
        # Branches 1 and 2 searched this org's members only, so any account holding the
        # address now belongs to another workspace. Refuse before the insert,
        # rather than let the global UNIQUE on `users.email` raise at flush.
        # Compared with `org.id` rather than "any holder", like the race path
        # below, so a future change to branch 2's matching cannot turn an
        # address in THIS workspace into an "other workspace" refusal.
        holder = await email_holder_org_id(db, email)
        if holder is not None and holder != org.id:
            raise EmailInOtherWorkspace()
        full_name = (
            claims.get("name")
            or f"{claims.get('given_name', '')} {claims.get('family_name', '')}".strip()
            or email.split("@", 1)[0]
        )

        user = User(
            id=uuid.uuid4(),
            email=email,
            full_name=full_name,
            sso_provider=provider,
            sso_provider_id=sub,
            hashed_password=None,  # SSO-only
            is_active=True,
            organization_id=org.id,
            must_change_password=False,
        )
        # A savepoint, so a concurrent writer that took the address between the
        # check above and this flush (another workspace's admin, SCIM, or a
        # parallel first sign-in) is still a stated refusal, not a 500 — and
        # leaves the caller's session usable for its audit row.
        try:
            async with db.begin_nested():
                db.add(user)
                await db.flush()
                # Its membership in the IdP's own workspace (#614, decisions
                # §682): the session acts through it, and its role is granted
                # on it below.
                membership = add_home_membership(db, user)
                await db.flush()
        except IntegrityError:
            holder = await email_holder_org_id(db, email)
            if holder is not None and holder != org.id:
                raise EmailInOtherWorkspace() from None
            # Taken in THIS workspace meanwhile — a parallel first sign-in of
            # the same person (two tabs). Their row is the one to use.
            raced = await _active_user_in_org_by_email(db, org, email)
            if raced is None:
                raise
            return raced

        # Assign least-privilege role by default. Admins can elevate via
        # the admin UI after first login. If this is the very first user
        # in the org (unlikely via SSO but possible via SCIM), grant admin.
        # "First" = no other membership in this workspace, active or not (the
        # old count of the org's accounts, read through the membership).
        first_user = (
            await db.execute(
                select(Membership.id)
                .where(Membership.organization_id == org.id, Membership.user_id != user.id)
                .limit(1)
            )
        ).scalar_one_or_none() is None

        role_name = "admin" if first_user else "ap_clerk"
        role = (await db.execute(select(Role).where(Role.name == role_name))).scalar_one_or_none()
        if role is not None:
            db.add(UserRole(membership_id=membership.id, role_id=role.id))
        await db.flush()
        # Load the grant just written, so the caller reads the new member's
        # roles without a lazy load.
        await db.refresh(membership, attribute_names=["roles"])

        logger.info("JIT-provisioned user %s in org %s as %s", email, org.slug, role_name)
        return bind_membership(user, membership)

    return user
