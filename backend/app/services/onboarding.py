"""First-run setup progress for an organization, derived on read.

The dashboard's setup checklist and the `/organization` "Getting started"
panel tick a step only when the app already holds a fact that says it was
done. There is no tracking table and no "mark as done" write: every flag
below is recomputed from data some other feature owns, so a step cannot be
ticked by visiting a page and cannot drift from the setting it describes
(`docs/decisions.md` §315).

Each flag is deliberately narrow, and named for the fact it reads rather than
for an intention nobody recorded:

- ``company`` — the Company Profile carries an address, phone, website or a
  tax / registration number. The organization's NAME does not count: signup
  sets it, so it says nothing about whether anyone filled the profile in.
- ``users`` — the organization has more than one active user. Signup creates
  exactly one (the admin), so a second one is someone being invited.
- ``security`` — the organization requires a second factor at sign-in, or has
  single sign-on switched on (where the identity provider owns MFA). Whether
  an admin merely LOOKED at the panel is not knowable, so it is not claimed.
- ``erp`` — a real ERP is selected (anything but the local ``mock`` adapter,
  the predicate the ERP plan gate keys on) AND it is known to work. For an
  OAuth ERP (QuickBooks, Xero, …) that is its consent completed and still
  holding: an abandoned or lapsed OAuth flow leaves the type selected with
  nothing connected, and the step stays open (decisions §672). The rule is
  the status sync's (``erp_status_sync.oauth_connection_refusal``), so the
  checklist and the sweep agree on "connected". For one reached through
  Merge.dev or with stored credentials it is a passed connection test of the
  configuration as saved (``erp_connection_check``), or a completed status
  sync pass against the configured company — both stored, so the dashboard
  never calls the ERP (decisions §677).
- ``vendors`` — at least one vendor exists.
- ``workflow`` — the approval workflow has been changed since it was created:
  a saved version, an edited definition, or a second definition. Every tenant
  is provisioned with a default workflow, so "one exists" would always be
  true; "someone saved it" is the honest reading of "reviewed".
- ``email_intake`` — an intake address is live (a token is minted and the
  deployment has an intake domain).

The dashboard's setup card shows only some of these
(:data:`DASHBOARD_SETUP_STEPS`, mirrored by the web's
``DASHBOARD_SETUP_STEPS`` in ``frontend/src/lib/utils/onboarding.ts`` and
pinned equal by ``tests/test_dashboard_onboarding.py``), and retires when
every one of THOSE is done (:func:`setup_card_open`): a step the card never
lists, such as ``email_intake``, cannot keep it on screen. An admin may also
hide it for the workspace (``settings.setup_guide.hidden``,
:func:`setup_guide_hidden`), and show it again from the settings page's
Getting started panel (decisions §672).

Organization-wide on purpose: setup is a property of the tenant, not of the
entity currently selected in the switcher, so nothing here reads
``X-Entity-ID``.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass

from sqlalchemy import exists, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.membership import Membership
from app.models.organization import Organization
from app.models.user import User
from app.models.vendor import Vendor
from app.models.workflow import WorkflowDefinition, WorkflowVersion
from app.services.email_intake import intake_address_for
from app.services.erp_adapters.dispatcher import erp_config_is_live, resolve_adapter_key

# Company Profile fields that only a person can have filled in. `logo_url`
# belongs to Branding; `name` comes from signup.
_COMPANY_PROFILE_FIELDS = (
    "address",
    "phone",
    "website",
    "tax_id",
    "vat_registration_number",
    "companies_house_number",
)


@dataclass(frozen=True)
class OnboardingProgress:
    company: bool
    users: bool
    security: bool
    erp: bool
    vendors: bool
    workflow: bool
    email_intake: bool

    def as_dict(self) -> dict[str, bool]:
        return asdict(self)


#: The dashboard setup card's steps, in the order the ``start-admin`` guide
#: recommends. ``first_invoice`` is the workspace holding an invoice; every
#: other id is an :class:`OnboardingProgress` flag.
DASHBOARD_SETUP_STEPS: tuple[str, ...] = (
    "company",
    "users",
    "security",
    "erp",
    "vendors",
    "workflow",
    "first_invoice",
)

#: ``settings.setup_guide`` — the dashboard card's per-workspace visibility.
SETUP_GUIDE_KEY = "setup_guide"


def setup_card_open(progress: OnboardingProgress, *, has_invoices: bool) -> bool:
    """Whether any step the dashboard card lists is still open."""
    flags = progress.as_dict()
    return not all(
        has_invoices if step == "first_invoice" else flags[step] for step in DASHBOARD_SETUP_STEPS
    )


def setup_guide_hidden(settings: object) -> bool:
    """An admin hid the dashboard's setup card for this workspace."""
    return _block(settings, SETUP_GUIDE_KEY).get("hidden") is True


def _block(settings: object, key: str) -> dict:
    if not isinstance(settings, dict):
        return {}
    value = settings.get(key)
    return value if isinstance(value, dict) else {}


def company_profile_filled(settings: object) -> bool:
    company = _block(settings, "company")
    return any(
        isinstance(company.get(f), str) and company[f].strip() for f in _COMPANY_PROFILE_FIELDS
    )


def sign_in_secured(settings: object) -> bool:
    return (
        _block(settings, "mfa").get("required") is True
        or _block(settings, "sso").get("enabled") is True
    )


async def erp_connected(control_db: AsyncSession, org: Organization) -> bool:
    """A real ERP is selected and known to work: an OAuth provider's consent
    holds, or any other's saved configuration passed a connection test (or a
    status sync pass) since it last changed. Reads stored state only."""
    from app.services.erp_connection_check import (
        check_holds,
        config_digest,
        credentials_written_at,
    )
    from app.services.erp_link_realm import connection_realm
    from app.services.erp_oauth import load_providers
    from app.services.erp_status_sync import direct_mark, oauth_connection_refusal

    settings = org.settings or {}
    erp_config = _block(settings, "erp")
    if not erp_config_is_live(erp_config):
        return False
    key = resolve_adapter_key(erp_config)
    if key in load_providers():
        return oauth_connection_refusal(key, erp_config) is None
    if direct_mark(org, connection_realm(erp_config)) is not None:
        return True
    stamp = await credentials_written_at(control_db, org.id)
    return check_holds(settings, config_digest(erp_config, stamp))


async def compute_onboarding(
    *, db: AsyncSession, control_db: AsyncSession, org: Organization
) -> OnboardingProgress:
    """Read every flag for ``org``. A handful of small queries, no writes."""
    settings = org.settings or {}

    # Active MEMBERS of the workspace (#614 Phase 2): an active membership here
    # on an account that is not switched off.
    active_users = (
        await control_db.execute(
            select(func.count(Membership.id))
            .join(User, User.id == Membership.user_id)
            .where(
                Membership.organization_id == org.id,
                Membership.is_active.is_(True),
                User.is_active.is_(True),
            )
        )
    ).scalar_one()

    has_vendor = (await db.execute(select(Vendor.id).limit(1))).first() is not None

    definitions = (await db.execute(select(func.count(WorkflowDefinition.id)))).scalar_one()
    workflow_changed = (
        definitions > 1
        or (
            await db.execute(
                select(
                    or_(
                        exists(select(WorkflowVersion.id)),
                        exists(
                            select(WorkflowDefinition.id).where(
                                WorkflowDefinition.updated_at > WorkflowDefinition.created_at
                            )
                        ),
                    )
                )
            )
        ).scalar_one()
    )

    return OnboardingProgress(
        company=company_profile_filled(settings),
        users=active_users > 1,
        security=sign_in_secured(settings),
        erp=await erp_connected(control_db, org),
        vendors=has_vendor,
        workflow=bool(workflow_changed),
        email_intake=intake_address_for(org) is not None,
    )
