import ipaddress
import os
import re
from decimal import Decimal

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings

# Environment names that are NOT a deployed/production environment. In these,
# safety guards (e.g. the captcha requirement) are relaxed for local dev + CI.
_NON_DEPLOYED_ENVS = frozenset({"development", "dev", "local", "test", "ci"})

#: FEOH_TRUSTED_PROXY_CIDRS' explicit "no proxy in front of the API" value —
#: trust no X-Forwarded-For and key on the socket peer. Distinct from empty,
#: which a deployed environment refuses (decisions §553).
TRUSTED_PROXY_NONE = "none"

#: The website APK's release manifest (decisions §707), which the API reads on
#: the visitor's behalf (§708). The pattern is the only shape
#: FEOH_ANDROID_RELEASE_MANIFEST_URL may take: an https JSON file on GitHub's
#: raw host under this repo, so the server-side fetch cannot be aimed elsewhere.
ANDROID_RELEASE_MANIFEST_URL = "https://raw.githubusercontent.com/jaredhoward-dev/feohledger/mobile-releases/android/latest.json"
ANDROID_RELEASE_MANIFEST_URL_PATTERN = re.compile(
    r"https://raw\.githubusercontent\.com/jaredhoward-dev/feohledger/"
    r"(?:[A-Za-z0-9_-][A-Za-z0-9._-]*/)+[A-Za-z0-9_-][A-Za-z0-9._-]*\.json"
)

# Every provider `app/services/extraction_adapters/` registers. Held as a
# literal because config.py must not import the service layer (that would make
# every adapter module load at settings construction); the registry is the
# source of truth and `tests/test_extraction_provider_resolution.py` cross-checks
# the two so a new adapter can't drift out of this set.
#
# It exists to validate `FEOH_EXTRACTION_PROVIDER` at BOOT: an unrecognised name
# falls back to `mock` inside `get_extraction_adapter`, and `mock`'s `extract`
# returns a fabricated invoice — so a typo'd override would quietly turn a
# deployed extraction pipeline into a fixture generator. Refusing at boot is the
# only place that miss is loud.
_EXTRACTION_PROVIDERS = frozenset(
    {"claude_vision", "openai_vision", "aws_textract", "ollama", "einvoice", "mock"}
)


# The non-secret payee-fingerprint key committed in backend/.env.development. A
# deployed environment refuses it (`_require_payee_fingerprint_key_in_deployed_envs`).
_DEV_PAYEE_FINGERPRINT_KEY = "dev-payee-fingerprint-key-not-a-secret"


#: Environment variables the Anthropic SDK consults on its own (credentials,
#: profiles, base URLs, extra headers). Refused in a deployed environment by
#: `Settings._refuse_sdk_ambient_env_in_deployed_envs` (decisions §638).
_SDK_AMBIENT_ENV = (
    "ANTHROPIC_API_KEY",
    "ANTHROPIC_AUTH_TOKEN",
    "ANTHROPIC_PROFILE",
    "ANTHROPIC_BASE_URL",
    "ANTHROPIC_CUSTOM_HEADERS",
    # `debug` makes the SDK log every request body, prompts and documents included.
    "ANTHROPIC_LOG",
)


class Settings(BaseSettings):
    model_config = {"env_prefix": "FEOH_"}

    # Deployment environment discriminator (FEOH_ENVIRONMENT). Defaults to
    # "development" so local dev + CI are unaffected; deployed envs set it to
    # "production"/"staging" to opt into the production safety guards below.
    environment: str = "development"

    # Database
    database_url: str = "postgresql+asyncpg://postgres:postgres@localhost:5432/feohledger"
    tenant_db_prefix: str = "feoh_"
    # FEOH_DATABASE_IAM_AUTH: sign in to the database with an RDS IAM auth token
    # minted per connection instead of a password in the URL (`app/db_engine.py`,
    # docs/decisions.md §310). Off by default, so a laptop and CI keep password
    # auth against the local container (guard rail 7). On, `database_url` must
    # carry NO password and TLS must be verify-full — checked at boot below, and
    # again by the engine factory itself on paths that never load settings
    # (the Lambda handlers). The factory reads the same variable from the
    # environment; Settings has no env_file, so the two cannot disagree.
    database_iam_auth: bool = False
    # The timeouts every Alembic migration session runs under, control plane
    # and tenant (`app/migration_timeouts.py`, docs/decisions.md §795). A
    # Postgres duration: a whole number with an optional unit (us, ms, s, min,
    # h, d); a bare number is milliseconds and `0` means no limit. The lock wait
    # is short because a deploy migrates while the previous release serves: a
    # DDL statement queued behind one long transaction queues every later query
    # on its table behind it, and a failed run rolls back whole, so a re-run is
    # the recovery. The statement limit is long enough for the plain
    # `CREATE INDEX` builds and backfills the revisions run (0092, 0101, 0137)
    # at any tenant size we serve; it stops only a runaway. A revision that
    # needs longer says so itself (`override_session_timeouts`). Validated by the
    # migration run only (`migration_timeouts.configured_timeouts`, called first
    # in `alembic/env.py`), never here: a typo must stop a migration before its
    # first statement, not the boot of every API and Lambda process that never
    # reads these.
    migration_lock_timeout: str = "10s"
    migration_statement_timeout: str = "30min"

    # Auth / JWT
    secret_key: str = "change-me-in-production"
    # The IDLE timeout: the lifetime of each employee access token. An active
    # session renews its token (`POST /api/auth/session/renew`), and each
    # renewal starts this window again, so a session ends this long after its
    # holder's last renewal — never mid-task while they are working
    # (`docs/decisions.md` §681). The supplier portal's tokens use it too, and
    # are not renewed. Thirty minutes is the inactivity lock SOC 2 auditors
    # expect of a financial application.
    access_token_expire_minutes: int = Field(default=30, ge=1)
    # The ABSOLUTE limit on one sign-in (employee, or supplier portal since
    # §780), however active: renewal never carries a session past sign-in +
    # this, so a stolen token can be kept
    # alive for at most this long and every account re-authenticates at least
    # once a working day. Twelve hours covers a long day at the desk. The
    # deadline rides in the token (`sxp`); lowering this shortens every live
    # session at its next renewal, raising it moves none (§681).
    session_absolute_max_minutes: int = Field(default=720, ge=1)
    # The absolute limit on an SSO sign-in (OIDC or SAML), capped at the one
    # above. Shorter because the IdP is where such an account is disabled, and
    # unless the IdP also deprovisions through SCIM (which revokes sessions at
    # once) nothing here hears about it: an SSO session comes back to the IdP
    # at least this often. Renewal also stops the moment the org's SSO config
    # is switched off or no longer resolves (`docs/decisions.md` §681).
    sso_session_absolute_max_minutes: int = Field(default=480, ge=1)
    # The phone app's device session (`docs/decisions.md` §796): a password
    # sign-in from the app that asks for one keeps a device credential in the
    # phone's secure storage, and trades it for a fresh access token after the
    # idle window has passed. It ends after this many days without use...
    device_session_idle_days: int = Field(default=30, ge=1)
    # ...and this many days after sign-in however often it is used, when the
    # phone asks for the password again. Access tokens stay one idle window
    # long; only the device credential lives this long, and every revocation
    # (sign-out, a password change, an admin, SCIM, erasure) ends it at once.
    device_session_absolute_days: int = Field(default=90, ge=1)

    # Provider-credential envelope encryption (`services/credential_crypto`).
    # The ERP / payment-rail / card-issuer secrets an admin enters are sealed
    # under a per-value data key that this KMS key wraps — set it to the app key
    # (`terraform output app_kms_key_alias`, e.g. `alias/feohledger-app-prod`).
    # Empty selects the LOCAL key provider (a key derived from FEOH_SECRET_KEY),
    # which is what makes a dev laptop work with no AWS account; a deployed
    # environment refuses to boot with it empty (see the validator below). Not a
    # secret — a key id names a key, it does not grant use of it.
    credential_kms_key_id: str = ""
    # Maximum concurrent sessions per user. When a user logs in and already
    # has this many active sessions, the oldest JTI is evicted onto the Redis
    # blocklist. Set to 0 to disable the cap. Default 5 — a reasonable mix of
    # desktop + mobile + tablet without encouraging shared credentials.
    max_concurrent_sessions: int = 5
    # Self-service "forgot password" reset-link lifetime. The token lives in
    # Redis only (see `services/password_reset.py`), never a DB row — a stray
    # un-redeemed link just expires. Thirty minutes is enough to find the
    # email and click through, short enough that a lingering inbox message
    # months later is inert.
    password_reset_ttl_minutes: int = 30
    # Lifetime of the set-password link a self-service signup admin is sent
    # instead of a temporary password (`api/signup.py`, `docs/decisions.md`
    # §283). Same token as the reset link above, longer life: the reset link is
    # minted for someone at the keyboard who asked for it, while this one is
    # minted the moment a workspace exists and must survive a closed tab and a
    # weekend. Seventy-two hours covers Friday evening to Monday morning, is
    # three times the verification link that precedes it, and is still a
    # single-use link that dies on first use — where the temporary password it
    # replaces stayed valid in the inbox until someone signed in.
    signup_set_password_ttl_hours: int = Field(default=72, ge=1)
    # Lifetime of the set-password link every OTHER account-creating or
    # admin-reset flow sends instead of a temporary password: admin "Invite
    # User" and "Reset password", the supplier-portal invite and reset, and
    # partner child provisioning. Same reasoning as the signup link above —
    # nobody asked for it a minute ago — and kept separate from it so an
    # operator can shorten one without the other.
    set_password_link_ttl_hours: int = Field(default=72, ge=1)

    # S3 / MinIO
    s3_endpoint_url: str = "http://localhost:9000"
    s3_access_key: str = "minioadmin"
    s3_secret_key: str = "minioadmin"
    s3_bucket: str = "invoices"

    # AWS service emulator (LocalStack). Empty = talk to real AWS (prod default).
    # When set (e.g. http://localhost:4566), the non-S3-storage AWS clients —
    # SQS dispatch (lambda mode), SES email, CloudWatch Logs + S3 Object Lock
    # audit shipping, Textract — target it instead. See docs/local-aws-localstack.md.
    aws_endpoint_url: str = ""

    # Extraction
    extraction_mode: str = "local"  # "local" = in-process, "lambda" = dispatch to SQS
    sqs_extraction_queue_url: str = ""  # required when extraction_mode = "lambda"
    # Background reaper that transitions invoices stuck in `pending` (extraction
    # timed out, worker crashed, Ollama hung, etc.) to `failed` so the reviewer
    # can retry. Threshold = how long an invoice may sit in `pending` before
    # being declared dead. Interval = how often the reaper sweeps.
    extraction_timeout_seconds: int = 600
    extraction_reaper_interval_seconds: int = 60
    extraction_reaper_enabled: bool = True
    # Local mode's queue sweep (`services/extraction_queue_sweep`, decisions
    # §953): hands jobs nobody holds (their container stopped or died) to this
    # process's workers. ON by default: our own databases only, and off, such a
    # read waits for the reaper to fail it. A tick does nothing in lambda mode.
    extraction_queue_enabled: bool = True
    extraction_queue_interval_seconds: int = 30
    # Audit outbox drain (`services/audit_outbox`, decisions §703): delivers the
    # audit rows a change committed while a workspace's trail could not be
    # written (a partner offboarding whose client's tenant DB was down). ON by
    # default, like the reaper: it only writes our own databases and calls
    # nothing outside, and off, an owed audit row would never be written. A
    # failed delivery backs off per row (`backoff_seconds`), up to an hour.
    audit_outbox_drain_enabled: bool = True
    audit_outbox_drain_interval_seconds: int = Field(default=60, ge=10)
    audit_outbox_drain_batch_size: int = Field(default=100, ge=1)
    # Ownership claims (`services/owner_claims`, decisions §703): reminds a
    # workspace's owner daily of an open claim and moves ownership to the
    # claimant once the wait is over. ON by default, like the outbox drain: it
    # emails only our own users and calls nothing outside, and off, a claim
    # would never complete, leaving a workspace whose owner left needing support.
    owner_claim_sweep_enabled: bool = True
    owner_claim_sweep_interval_seconds: int = Field(default=900, ge=60)
    # Answered erasure deferrals (`services/erasure_deferral_sweep`, decisions
    # §869): closes the deferred request a person's own account deletion left
    # in another workspace whose database could not be written then. ON by
    # default, like the outbox drain: it touches only our own databases, and
    # off, that workspace shows a request due that was already carried out.
    erasure_deferral_sweep_enabled: bool = True
    erasure_deferral_sweep_interval_seconds: int = Field(default=3600, ge=60)
    # Expired signup verifications (`services/signup_verifications`, decisions
    # §888): deletes a row a day after its link stopped working, with the
    # address, name and IP it holds. ON by default: it touches only our own
    # control plane, and off, those rows are kept for ever.
    signup_verification_purge_enabled: bool = True
    signup_verification_purge_interval_seconds: int = Field(default=3600, ge=60)
    # The DNS TXT lookup behind a domain-backed ownership claim (decisions
    # §709, `services/dns_resolver_adapters`): "mock" (default — no network,
    # answers from FEOH_DNS_MOCK_RECORDS_FILE, local-first) | "dnspython"
    # (the deployed setting). An unregistered name fails closed.
    dns_resolver_provider: str = "mock"
    dns_resolver_timeout_seconds: float = Field(default=5.0, gt=0, le=30)
    dns_mock_records_file: str = ""
    # Platform support (decisions §709): the admins in force of the workspace
    # with this slug decide ownership disputes on the in-app support screen
    # (`/admin/ownership-disputes`). Empty: nobody can, and the dispute
    # request is not offered (fail closed). The operator's own workspace in
    # production; `.env.development` names a seeded one.
    platform_support_org_slug: str = ""
    # Approval escalation sweeper: scans every tenant's active workflow
    # instances and appends `escalation_to_user_ids` onto any chain level
    # that has been waiting longer than its `escalation_hours`. Disabled
    # by default in local dev (no clock to escalate against in a one-shot
    # demo); flip on in deployed envs.
    approval_escalation_enabled: bool = False

    # Contract renewal-alert sweep. A long-lived loop that finds contracts
    # nearing their end_date and notifies the owner + AP managers once
    # (deduped via Contract.renewal_alert_sent_at). Disabled by default so
    # local dev / tests don't run a background sweep; flip on in deployed
    # envs. The per-contract `renewal_notice_days` overrides the default
    # lead window below.
    contract_renewal_enabled: bool = False
    contract_renewal_interval_seconds: int = 3600
    contract_renewal_default_notice_days: int = 30
    # How many candidate contracts each of the sweep's two passes (renewal
    # alert, end-of-term expiry) pages through at a time, per tenant. It is a
    # PAGE size, not a per-tick cap: both passes keyset-paginate by id until the
    # tenant is exhausted, so nothing starves. Capping is not available to this
    # sweep -- a contract outside its own lead window stays un-alerted, so it
    # never leaves the candidate set and a LIMIT would re-serve the same
    # lowest-id rows every tick forever. The alert pass used to pre-filter on
    # `end_date <= today + 3650 days` (effectively every active contract with an
    # end date) and load the lot in one unbounded SELECT.
    contract_renewal_batch_size: int = 200

    # QMS (Quality Management System) inspection sync. A background loop that
    # pulls quality-inspection records from an external QMS / LIMS into the
    # local `quality_inspections` table (the 4-way-match leg). Disabled by
    # default so local dev / tests don't run a background sweep; flip on in
    # deployed envs once a real QMS is configured per-org in
    # `Organization.settings.qms`. `qms_provider` is the platform-default
    # adapter (`mock` = deterministic, no network/credential — the local-first
    # default); a per-org `settings.qms.provider` overrides it. No secret here:
    # the `generic` adapter reads its base_url + api_key from per-org settings,
    # never from env.
    qms_sync_enabled: bool = False
    qms_sync_interval_seconds: int = 3600
    qms_provider: str = "mock"

    # External vendor enrichment (firmographics from D&B / Clearbit / ...).
    # Platform-default adapter for the on-demand "enrich this vendor from an
    # external source" endpoint. `mock` (deterministic, no network/credential —
    # the local-first default) lets `pnpm dev` + tests run with no cloud account.
    # A per-org `settings.enrichment.provider` overrides it; the real providers
    # (`dun_bradstreet`, `clearbit`) FAIL CLOSED without a per-org `api_key` (no
    # hardcoded fallback secret). Advisory only — enrichment never writes back
    # onto the Vendor row. See `docs/data-enrichment.md` § External enrichment.
    vendor_enrichment_provider: str = "mock"  # "mock" | "dun_bradstreet" | "clearbit"

    # Sanctions & vendor-risk screening. `vendor_screening_enabled` is the
    # master switch for synchronous screening on vendor create / update
    # (default on — the `mock` adapter is safe and local-first, returning
    # `clear` for everything that isn't an obvious fixture). The re-screen
    # sweep is a background loop (like contract renewal) and is OFF by
    # default so local dev / tests don't run it; deployed envs flip it on.
    # `vendor_rescreen_after_days` is the staleness window — a vendor whose
    # last screen is older than this (or never screened) is re-screened on
    # the next sweep. See `docs/vendor-risk-screening.md`.
    vendor_screening_enabled: bool = True
    vendor_rescreen_enabled: bool = False
    vendor_rescreen_interval_seconds: int = 86400
    vendor_rescreen_after_days: int = 7

    # Dynamic discounting & early-payment optimization (see
    # backend/docs/dynamic-discounting.md). The ROI calculator, the
    # accept/decline offer surface, the optimizer, the dashboard AND offer
    # *expiry* all run unconditionally; only the *auto-capture decision* is
    # gated. Expiry used to ride this switch too — it is written down by the
    # same sweep — so with the switch off (the default) a lapsed offer stayed
    # `offered` forever and `capture_rate_pct` read 100.00 on one capture out of
    # ten. It no longer depends on the sweep: every read surface derives it
    # (`services/discount_offers.effective_status`) and the sweep's write is a
    # materialization. `discount_optimization_enabled` is the master switch for
    # that background loop — OFF by default so local dev / tests don't
    # auto-pay. `discount_auto_capture_roi_threshold` is the annualized return
    # (APR %) an offer must clear for the sweep to capture it automatically;
    # `discount_cost_of_capital_pct` is the platform-default annual cost of
    # capital the ROI calculator compares against (per-org override:
    # `Organization.settings.discounting.cost_of_capital_pct`). Percentages,
    # not currency, so float is fine.
    discount_optimization_enabled: bool = False
    discount_optimization_interval_seconds: int = 3600
    # How many candidate `offered` offers the auto-capture sweep pages through
    # at a time, per tenant. It is a PAGE size, not a per-tick cap: the sweep
    # keyset-paginates by id until the tenant is exhausted, so nothing starves.
    # Capping is not available here -- an offer skipped for a below-threshold
    # ROI stays `offered`, so it never leaves the candidate set and a LIMIT
    # would re-serve the same lowest-id rows every tick forever. The sweep used
    # to select every `offered` offer id in one unbounded SELECT.
    discount_optimization_batch_size: int = 200
    discount_auto_capture_roi_threshold: float = 12.0
    discount_cost_of_capital_pct: float = 8.0
    approval_escalation_interval_seconds: int = 600
    # How many candidate workflow instances the escalation sweep pages through
    # at a time, per tenant. It is a PAGE size, not a per-tick cap: the sweep
    # keyset-paginates by id until the tenant is exhausted, so nothing starves.
    # The sweep used to `SELECT ... WHERE state='active' FOR UPDATE` with no
    # LIMIT, locking every active instance in the tenant at once — which blocks
    # `review.approve_invoice` (it takes the same row lock) for the whole tick,
    # and deadlocks against a second replica sweeping in a different order. Now
    # each row is locked individually, in id order, and released on commit.
    approval_escalation_batch_size: int = 200
    # Background-sweep health (see backend/app/services/sweep_health.py). Every
    # long-lived sweep reports each tick's outcome into an in-process registry
    # served by GET /api/health/sweeps. This is how many CONSECUTIVE failed runs
    # (a tick that raised, or one that completed reporting `failures > 0`) a
    # sweep may accumulate before it is called degraded: the aggregate verdict
    # flips, and the loop emits the alertable PII-free "NOT MAKING PROGRESS"
    # ERROR log on each streak multiple. At least 1: a 0 would silence that
    # line, and the CloudWatch alarm on it (decisions §604) could then never
    # fire, so it is refused at load rather than read as "off" (decisions
    # §617). Not a secret; a count, not a currency, so a plain int.
    sweep_failure_alert_streak: int = Field(default=3, ge=1)
    # Recurring / subscription invoice generation sweep. `recurring_invoices_enabled`
    # is the master switch for the background loop — OFF by default so local dev /
    # tests don't auto-create invoices. The sweep finds `active` templates whose
    # `next_run_on` has arrived, generates the next Invoice (pre-coded, status
    # `pending`), advances `next_run_on`, and is idempotent on the
    # (template, period_key) DB unique index. `recurring_invoices_max_per_sweep`
    # caps generations per tick so a backlog (or a misconfigured template) can't
    # firehose the queue. See backend/docs/recurring-invoices.md.
    recurring_invoices_enabled: bool = False
    recurring_invoices_interval_seconds: int = 3600
    recurring_invoices_max_per_sweep: int = 200
    # How long a template's generation may keep FAILING (raising, e.g. a check in
    # `refresh_warnings`) before the sweep pauses it, measured from the streak's
    # first failure. Elapsed time, not a run count: a failure does not advance the
    # cursor and the sweep retries every tick, so a count would pause a monthly
    # template after a few hours of a transient outage. Data skips (missing
    # amount / vendor) stay on the per-period `MAX_CONSECUTIVE_SKIPS`.
    # Capped at 31 days: an unbounded value overflows `timedelta` inside the
    # failure recorder, which would swallow it and never write the marker.
    recurring_invoices_failure_pause_hours: int = Field(default=24, ge=1, le=744)
    # Scheduled-report runner. `scheduled_reports_enabled` is the master switch
    # for the background loop — OFF by default so a local dev box / tests never
    # email reports. The sweep finds `enabled` schedules whose `next_run_at` has
    # arrived, generates the CSV, emails the recipients, and bumps `next_run_at`
    # by the cadence. See backend/docs/analytics.md § Scheduled reports.
    scheduled_reports_enabled: bool = False
    scheduled_reports_tick_seconds: int = 3600
    # Vendor statement reconciliation: the platform-default materiality
    # threshold, an amount of the ORGANISATION'S REPORTING CURRENCY (converted
    # into each run's own currency at the current rate; a run with no rate is
    # not judged and blocks, decisions §899), above which a vendor's leftover
    # unreconciled balance (missing-on-our-side + amount-mismatch, unresolved)
    # flags the vendor as not-close-ready on GET /api/vendor-statements/
    # close-readiness. A workspace's own figure (settings.close_readiness, PUT
    # /api/organization/close-materiality) replaces it and a per-call
    # `?materiality=` query param overrides both (decisions §919).
    # No background sweep — reconciliation is user-triggered. A currency amount,
    # so Decimal (never float) per the money-is-exact invariant. See
    # backend/docs/vendor-statement-reconciliation.md.
    statement_recon_materiality_default: Decimal = Decimal("1000.00")
    # Payment-status reconciler: backstop polling for processors whose
    # webhooks have gone missing. Disabled by default in local dev (the
    # mock adapter settles synchronously, so there's nothing to
    # reconcile); flip on in deployed envs alongside Modern Treasury.
    payment_reconcile_enabled: bool = False
    payment_reconcile_interval_seconds: int = 300
    payment_reconcile_after_minutes: int = 10
    payment_reconcile_max_age_hours: int = 72
    # How long a payment dispatch, void or settlement acceptance waits for the
    # INVOICE row lock before refusing as `invoice_locked` (retry-safe — taken
    # before any processor call). Every other invoice writer holds that lock for
    # milliseconds; a longer wait means another money path holds it across a
    # processor call, and queueing behind it is the unbounded stall this caps.
    # `0` = wait indefinitely (Postgres's own meaning). See
    # backend/docs/payments.md § Bounded wait for the invoice lock.
    payment_invoice_lock_timeout_ms: int = 5000
    # Run Tesseract OSD on rendered PDF pages before sending to vision adapters,
    # rotating 90/180/270-off-upright scans back to upright. Safe to leave on —
    # a missing ``pytesseract`` / ``tesseract`` binary degrades to a silent no-op.
    extraction_auto_rotate: bool = True

    # Email-to-invoice intake (see backend/docs/email-intake.md).
    # ``email_intake_domain`` is the hostname used in the recipient address
    # (``invoices+<token>@<domain>``). Leave empty to disable intake.
    email_intake_domain: str = ""
    # HMAC-SHA256 signing secret for the webhook body. When empty, signature
    # verification is skipped (dev only — set this in every deployed env).
    email_intake_signing_secret: str = ""
    # The relay signs `t=<unix>,v2=<hex>` over `"<t>." + body` (decisions §832).
    # A `t` further than this from now, either way, is refused: the replay
    # window, and the clock skew a relay may have. Five minutes, as Lithic /
    # Standard Webhooks use.
    email_intake_signature_tolerance_seconds: int = 300
    # Migration window for a relay deployed before v2: while true, a bare
    # body-only hex digest (v1, no timestamp) is still accepted. Off by
    # default (fail closed): v1 has no replay window, so only a deployment
    # that still runs such a relay turns it on, and turns it off again once
    # the relay signs v2.
    email_intake_accept_v1_signature: bool = False

    # ERP
    erp_mode: str = "local"  # "local" = in-process, "lambda" = dispatch to SQS
    sqs_erp_queue_url: str = ""  # required when erp_mode = "lambda"
    # ERP adapter base-URL overrides. These are OPERATOR-controlled (env /
    # process level), not tenant-admin-supplied config, so they are trusted and
    # bypass the SSRF guard that protects admin-supplied base URLs. They exist
    # so local dev + e2e can point the real adapters at the fake ERP container
    # (see backend/docker-compose.yml `fake-erp` service, host port 12112).
    # Deployed envs leave them unset / default.
    # Merge.dev API base URL. Default = live Merge.dev.
    erp_merge_api_base: str = "https://api.merge.dev/api/accounting/v1"
    # NetSuite REST base URL. Empty = derive the per-account URL from the
    # config's account_id as usual (https://<account>.suitetalk.api.netsuite.com).
    erp_netsuite_api_base: str = ""
    # Dynamics 365 BC API base URL. Empty = use the admin-supplied config
    # base_url (with the SSRF guard applied).
    erp_d365_api_base: str = ""
    # Dynamics 365 BC OAuth2 token URL. Empty = the real
    # login.microsoftonline.com URL built from the config's tenant_id.
    erp_d365_token_url: str = ""
    # Sage Intacct REST base URL. Empty = the real https://api.intacct.com/ia/api/v1
    # (token exchange at <base>/oauth2/token).
    erp_intacct_api_base: str = ""
    # SYSPRO e.net REST base URL. Empty = the admin-supplied config base_url,
    # https-only and behind the SSRF guard (SYSPRO is customer-hosted).
    erp_syspro_api_base: str = ""
    # Xero + Sage Business Cloud Accounting (OAuth 2.0 authorization-code
    # adapters, `erp_adapters/xero.py` / `sage_accounting.py`). The API bases
    # follow the overrides above: empty = the live provider API; set = used
    # verbatim (fake-erp in local dev). The client id/secret pairs are the
    # PLATFORM app registered once with each provider and serving every
    # tenant; empty = the provider is unavailable and fails closed (no
    # fallback). A tenant may bring its own app instead: `settings.erp.client_id`
    # plus a `client_secret` sealed in `provider_credentials` (see
    # `erp_adapters/oauth_base.py`).
    erp_xero_api_base: str = ""
    erp_xero_client_id: str = ""
    erp_xero_client_secret: str = ""
    # Xero OAuth endpoint overrides (operator-trusted, non-secret), read on
    # every call. Empty → Xero's real identity endpoints. Dev points them at
    # fake-erp so the connect flow runs with no Xero account (guard rail 7).
    erp_xero_authorize_url: str = ""
    erp_xero_token_url: str = ""
    erp_xero_revoke_url: str = ""
    # Xero webhooks (`POST /api/erp/webhook/xero`, decisions §392). The
    # platform app's ONE webhook key, which signs every delivery
    # (`x-xero-signature`, base64 HMAC-SHA256 over the raw body). A secret:
    # sops in infra-secrets. Empty (the default) = webhooks are off and every
    # delivery is refused, never verified against a fallback.
    # backend/.env.development sets a dev value for fake-erp's deliveries.
    erp_xero_webhook_key: str = ""
    erp_sage_accounting_api_base: str = ""
    erp_sage_accounting_client_id: str = ""
    erp_sage_accounting_client_secret: str = ""
    # Sage OAuth endpoint overrides (operator-trusted, non-secret), read on
    # every call. Empty → Sage's real endpoints. Dev points them at fake-erp.
    erp_sage_accounting_authorize_url: str = ""
    erp_sage_accounting_token_url: str = ""
    erp_sage_accounting_revoke_url: str = ""
    # Sage Business Cloud Accounting (South Africa) API base. Empty = the
    # admin-config base_url (https-only, SSRF guard) or, absent that, the real
    # https://accounting.sageone.co.za/api/2.0.0.
    erp_sage_za_api_base: str = ""
    # Blackbaud Financial Edge NXT (SKY API). The platform's registered SKY
    # application (one app serves every tenant; a tenant may bring its own:
    # settings.erp.client_id + a sealed client_secret) and the developer
    # subscription key sent as `Bb-Api-Subscription-Key` on every call (a tenant
    # may override it with its own, sealed `subscription_key`). All three are secrets with no
    # fallback: empty in both places = the provider is unavailable and fails
    # closed.
    erp_blackbaud_client_id: str = ""
    erp_blackbaud_client_secret: str = ""
    erp_blackbaud_subscription_key: str = ""
    # Operator overrides for fake-erp. Empty = the real
    # https://api.sky.blackbaud.com and https://oauth2.sky.blackbaud.com/token.
    erp_blackbaud_api_base: str = ""
    erp_blackbaud_token_url: str = ""
    # Authorize-endpoint override (operator-trusted, non-secret). Empty →
    # Blackbaud's real one. Dev points it at fake-erp so the connect runs locally.
    erp_blackbaud_authorize_url: str = ""
    # SKY call budget (services/erp_call_budget, decisions §322). SKY meters
    # calls per subscription key and resets its daily quota at 00:00 UTC. The
    # quota is the key's tier as Blackbaud states it (25,000 on "Standard
    # APIs"); no call is made past it. The tenant budget is what ONE tenant on
    # the shared platform key may spend a day (0 = no per-tenant share); a
    # tenant with its own subscription_key has its key's whole quota.
    erp_blackbaud_daily_call_quota: int = 25_000
    erp_blackbaud_tenant_daily_call_budget: int = 2_500
    # ERP OAuth authorization-code connections (QuickBooks Online, Xero, Sage
    # Accounting — services/erp_oauth.py). Lifetime of the signed, single-use
    # `state` carried across the provider's consent redirect.
    erp_oauth_state_ttl_seconds: int = 600
    # QuickBooks Online platform app (one Intuit app serves every tenant; a
    # tenant may bring its own: settings.erp.client_id + the sealed client_secret).
    # Secrets: sops in infra-secrets. Empty (the default) = no platform app —
    # QuickBooks is available only to a tenant that brings its own (fail closed).
    erp_qbo_client_id: str = ""
    erp_qbo_client_secret: str = ""
    # OPERATOR-controlled QuickBooks overrides, same shape as erp_d365_*: empty
    # = the real Intuit endpoints (API base chosen by settings.erp.environment).
    # Set to fake-erp in backend/.env.development for local dev + e2e.
    erp_qbo_api_base: str = ""
    erp_qbo_authorize_url: str = ""
    erp_qbo_token_url: str = ""
    erp_qbo_revoke_url: str = ""
    # QuickBooks webhooks (`POST /api/erp/webhook/quickbooks`, decisions §295).
    # The Intuit app's ONE verifier token, which signs every CloudEvents
    # delivery (`intuit-signature`, base64 HMAC-SHA256 over the raw body).
    # A secret: sops in infra-secrets. Empty (the default) = webhooks are off
    # and every delivery is refused (silent 204), never verified against a
    # fallback. backend/.env.development sets a dev value for fake-erp.
    erp_qbo_webhook_verifier_token: str = ""
    # QuickBooks status sync-back (decisions §295, `services/erp_status_sync`).
    # ON: a confirmed QuickBooks push leaves the invoice PAYABLE at
    # `posted_in_erp` (not `done`), and the change-data-capture sweep below
    # reconciles every connected company's bills and bill payments, so a bill
    # paid or deleted in QuickBooks reaches FeohLedger even when a webhook was
    # lost. OFF (the default, like every outbound sweep): a QuickBooks push
    # closes the invoice at `done` as before, because nothing guarantees a
    # bill paid in QuickBooks would ever leave our payment queue.
    erp_status_sync_enabled: bool = False
    erp_status_sync_interval_seconds: int = 21600
    # How far back each sweep asks QuickBooks' CDC for changes. Stateless and
    # overlapping on purpose (applying a report twice is a no-op); Intuit's CDC
    # answers at most 30 days.
    erp_status_sync_lookback_hours: int = 72
    # The live read of a QuickBooks bill immediately before one of our payments
    # for it is handed to a rail (decisions §296). Bounded, because the invoice
    # row lock is held across it; past the bound the item is HELD, never paid
    # blind (`erp_bill_unverified`, retry-safe).
    erp_dispatch_check_timeout_seconds: float = 10.0
    # How many of those reads one request makes at once when it checks many
    # bills under its locks — the NACHA export and its verify step (decisions
    # §362). Each `bill_report` is two QuickBooks calls (the bill, then its
    # payments), so 4 keeps one file at 8 requests in flight, under Intuit's
    # per-company concurrency throttle.
    erp_dispatch_check_concurrency: int = 4
    # OAuth connection health (Phase 5, decisions §295,
    # `services/erp_connection_health`): keeps a quiet connection's refresh
    # token alive, and tells admins (in-app + email) before it expires or as
    # soon as it has. Off by default like every outbound sweep.
    erp_connection_health_enabled: bool = False
    erp_connection_health_interval_seconds: int = 86400
    # A refresh token with fewer days than this left is refreshed by the sweep
    # (Intuit's lifetime rolls forward on a refresh, up to its hard cap).
    erp_connection_keepalive_days: int = 45
    # Lead times, in days, for the "reconnect soon" notice. Each is sent once
    # per expiry date Intuit reports.
    erp_connection_expiry_notice_days: list[int] = [30, 7, 1]
    # Deletes a disconnected QuickBooks company's data 25 days after the
    # disconnect (decisions §1040, `services/erp_data_deletion`). Off by
    # default like every sweep, and while it is off no screen names a date;
    # the clock still runs and an administrator can delete at any time.
    erp_data_deletion_enabled: bool = False
    erp_data_deletion_interval_seconds: int = 86400
    # Auto-send recovery (decisions §411, `services/erp_auto_send_sweep`): an
    # approval whose "send to the ERP on approval" job never ran (the process
    # died between the approval's commit and the post-commit push) is found and
    # pushed through `erp_send.send_after_approval`, the approval's own path.
    # Off by default like every sweep that calls out. Only approvals older than
    # the delay (so the approval's own job has had its chance) and younger than
    # the lookback (so turning it on never pushes old approvals nobody expected
    # to move) are taken, oldest first, at most `batch_size` per tenant a tick.
    erp_auto_send_sweep_enabled: bool = False
    erp_auto_send_sweep_interval_seconds: int = 300
    # The floor keeps the sweep from racing an approval whose own job is still
    # running. Neither the push nor a refusal can double (both are decided
    # under the invoice row lock), so it is about not doing redundant work, and
    # about lambda audit mode, where a refusal row lands late.
    erp_auto_send_sweep_delay_seconds: int = Field(default=300, ge=60)
    erp_auto_send_sweep_lookback_hours: int = Field(default=24, ge=1)
    erp_auto_send_sweep_batch_size: int = Field(default=100, ge=1)
    # Call-budget re-send (decisions §521, `services/erp_budget_retry_sweep`): a
    # push refused before any call because the org's share of a shared ERP
    # quota was used (`erp_call_budget_exhausted`, §322) is re-sent once its
    # `retry_after` has passed, through `erp_send.start_erp_send` (plan and
    # export gates), earliest `retry_after` first, stopping for the tenant as
    # soon as its share is used again. Only an invoice still `failed` with that
    # refusal as the last row on its trail, refused within the lookback and
    # after the ERP went live. Off by default like every sweep that calls out.
    erp_budget_retry_sweep_enabled: bool = False
    erp_budget_retry_sweep_interval_seconds: int = Field(default=900, ge=60)
    erp_budget_retry_sweep_lookback_hours: int = Field(default=48, ge=1)
    erp_budget_retry_sweep_batch_size: int = Field(default=50, ge=1)
    # Status polling (decisions §528, `services/erp_status_poll_sweep`): the
    # backstop for the generic per-tenant ERP webhook, which drops a delivery
    # it cannot verify (credentials unopenable, unseal budget spent, §408 /
    # §525). Asks the adapter `get_invoice_status` for each bill still at
    # `sent_to_erp` / `posted_in_erp` / `payment_scheduled`, least recently
    # polled first, at most `batch_size` per tenant a tick, and applies a
    # changed status through the webhook's own transition. Not for Merge.dev,
    # QuickBooks or Xero (their own paths). Stops a tenant's pass at the ERP
    # call budget. Off by default like every sweep that calls out.
    erp_status_poll_sweep_enabled: bool = False
    erp_status_poll_sweep_interval_seconds: int = Field(default=900, ge=60)
    erp_status_poll_sweep_batch_size: int = Field(default=50, ge=1)
    # Merge.dev bill read-back (decisions §540, `services/merge_readback_sweep`):
    # the backstop for the Merge webhook, which drops a delivery it cannot
    # verify (credentials unopenable, unseal budget spent for a cold tenant,
    # §408 / §525 / §527). Lists each Merge tenant's bills changed since its
    # cursor (`settings.erp_merge_readback`; the first pass looks back
    # `lookback_hours`), keeps those we pushed, reads at most `batch_size` back
    # a tick and applies each with the webhook's own reconciler. Stops a
    # tenant's pass at the ERP call budget. Off by default like every sweep
    # that calls out. Each listing asks from `through − overlap_minutes`, not
    # `through` itself: `through` is our own clock at the last listing's start,
    # and a bill Merge stamps a little earlier (clock skew, or Merge's own lag
    # syncing the ERP) would otherwise fall between two listings for good.
    # Re-reading a bill in the overlap is harmless: the reconciler is
    # idempotent (decisions §543).
    merge_readback_sweep_enabled: bool = False
    merge_readback_sweep_interval_seconds: int = Field(default=900, ge=60)
    merge_readback_sweep_lookback_hours: int = Field(default=48, ge=1)
    merge_readback_sweep_batch_size: int = Field(default=50, ge=1)
    merge_readback_sweep_overlap_minutes: int = Field(default=10, ge=0)

    # Commerce / inventory sync (decisions §273, `services/commerce_sync.py`).
    # OPERATOR-only override that points EVERY commerce adapter at one fake
    # (tools/fake-commerce, host port 12113), each provider under its own key:
    # `<override>/<provider key>`. Trusted, so it skips the SSRF guard that
    # protects tenant-supplied shop / store URLs — which is why a deployed
    # environment refuses to boot with it set. Empty = each provider's real API.
    commerce_api_base_override: str = ""
    # The retry sweep for receipt-line pushes that failed retryably or never
    # ran (a process that died between commit and push). Off by default: a
    # receipt's push runs post-commit on its own, and the manual retry endpoint
    # covers the rest locally. Never moves money.
    commerce_sync_enabled: bool = False
    commerce_sync_interval_seconds: int = 300
    # Attempts before a retryable failure stops being retried by the sweep (an
    # admin can still retry it by hand).
    commerce_sync_max_attempts: int = 8

    # Audit
    audit_mode: str = "local"  # "local" = in-process, "lambda" = dispatch to SQS
    sqs_audit_queue_url: str = ""  # required when audit_mode = "lambda"

    # Centralized audit-log shipping (SOC 2). A background task sweeps every
    # tenant DB, pulls unshipped `audit_log` rows in batches, and ships them
    # to the configured WORM-compliant sinks (CloudWatch Logs, S3 with Object
    # Lock). Default disabled — local dev doesn't need it and we don't want
    # to fire AWS calls from a developer laptop. Flip on in deployed envs.
    audit_shipping_enabled: bool = False
    audit_shipping_interval_seconds: int = 60
    audit_shipping_batch_size: int = 500
    # Comma-separated list of adapter names to fan out to. Every adapter in
    # the list must ACK before the rows get marked shipped — if any one
    # fails, none are marked shipped and the next tick retries.
    audit_shipping_providers: str = "mock"
    # CloudWatch Logs group name. Tenant log streams are created under this
    # group as `<tenant_db>/<YYYY-MM-DD>`.
    audit_shipping_cloudwatch_group: str = "/ap/audit"
    # S3 bucket must have Object Lock enabled in COMPLIANCE mode with a
    # default retention rule on the bucket. The shipper verifies all three at
    # startup and refuses to boot otherwise, but does not configure Object
    # Lock itself — that's a bucket-provisioning concern (Terraform). Mode is
    # not configurable: `/legal/dpa` Annex II publishes compliance mode, and
    # GOVERNANCE lets a principal with s3:BypassGovernanceRetention delete
    # audit evidence.
    audit_shipping_s3_bucket: str | None = None
    # The floor the bucket's default retention must meet. 2555 days ≈ seven
    # years, matching `infra/variables.tf` `audit_retention_days` and the
    # figure the DPA names. Lowering it is a deployment's call, but it makes
    # that published figure wrong for that deployment.
    audit_shipping_s3_min_retention_days: int = 2555

    # Periodic access reviews (SOX). The dormancy window for the elevated-access
    # review: a user holding an elevated role (admin / ap_manager / cfo) whose
    # last *mutating* audit action is older than this many days — or who has
    # never acted — is flagged DORMANT in `GET /api/access-reviews`. Compute-on-
    # read (no column, no migration); see backend/docs/access-reviews.md.
    access_review_dormant_days: int = 90

    # Platform Claude (every platform-mode Claude call: extraction, the assistant
    # and copilot, the audit summary, the LLM fraud check, exception rationales).
    # Built in ONE place, `services/claude_client.open_claude_client`, through
    # the official Anthropic SDK against the Anthropic API (issue #787,
    # decisions §638). This project's own key, in its own workspace with a
    # monthly spend limit, delivered from the secret store at run time (sops →
    # the VM's env file); never committed, never sent to the browser. Empty =
    # no platform Claude: `resolve_platform_provider` falls back to `mock`
    # locally and fails loudly when deployed, and no call is ever made without
    # a key. A BYOK org's own key is passed per call, never this one.
    anthropic_api_key: str = ""
    # Sonnet, not Opus, by the operator's explicit choice on cost grounds: the
    # metered unit is an AI-read invoice (docs/decisions.md §253) and model calls
    # are nearly its whole marginal cost. Sonnet 5.5 is $2 / $10 per MTok against
    # Opus 5.5's $4 / $20. The previous default, `claude-sonnet-4-20250514`, is
    # deprecated by Anthropic. This is also the fallback model for the assistant,
    # the audit summary and the exception-agent rationale (each has its own
    # override). See backend/docs/ai-extraction.md § Model choice.
    extraction_model: str = "claude-sonnet-5-5"
    # `output_config.effort` sent with PLATFORM-mode Claude extraction. `low` is
    # Anthropic's recommended starting point for extraction on Sonnet 5.5: it
    # keeps adaptive thinking short, and thinking tokens bill as output. Empty →
    # the field is omitted and the model's own default (`high`) applies. Only
    # ever sent when set, because older models (Haiku 4.5, Sonnet 4.5) reject
    # the field; a BYOK org sets its own via `settings.extraction.effort`.
    extraction_effort: str = "low"
    # Operator override for the adapter PLATFORM-mode extraction runs on. Empty
    # (the code default) means "derive": a configured platform key
    # (`claude_client.platform_claude_configured`) selects `claude_vision`, and
    # a keyless NON-deployed environment falls back to the offline `mock`
    # reader so `pnpm dev` never calls out with no key. A keyless DEPLOYED
    # environment deliberately does NOT fall back — `mock`'s
    # `extract` returns a fixture, and fabricating invoice fields on a real
    # tenant's document is worse than the loud provider error. Set explicitly
    # (e.g. `mock`, `ollama`) to pin the provider regardless of the key; a BYOK
    # org's own `settings.extraction` is unaffected either way. See
    # `app/services/extraction.py::resolve_platform_provider` and
    # `backend/docs/ai-extraction.md` § Platform provider precedence.
    extraction_provider: str = ""
    # Claude extraction retries a transient failure (429, 529, another 5xx, a
    # timeout or a dropped connection) up to this many times, with backoff, and
    # every attempt and wait shares ONE budget: a read never takes longer than
    # `extraction_claude_budget_seconds` in all, retried or not (decisions §638,
    # amended). 0 restores the single attempt. A thinking-on model reading a
    # multi-page document needs minutes, so the budget is 300 s, not 60.
    extraction_claude_max_retries: int = 2
    extraction_claude_budget_seconds: float = 300.0

    # Audit-log summarization (invoice detail modal). Reuses the extraction
    # API key + model, so no new secret. Master switch — when False the
    # `/api/invoices/{id}/summary` endpoint returns the deterministic template
    # summary without any LLM call. `audit_summary_model` defaults to the
    # extraction model when empty.
    #
    # Defaults OFF, and the "no new secret" convenience is exactly why it has
    # to. Sharing the extraction key means this feature has no credential of
    # its own to gate it: defaulted True, an operator who configured Anthropic
    # for invoice EXTRACTION silently also began sending invoice numbers,
    # vendor names, amounts and audit timelines to Anthropic for a second,
    # unrelated purpose — a sub-processor engagement the customer never chose
    # and no setting disclosed. Local dev never noticed because an empty key
    # short-circuits either way, so the usual local-first check could not see
    # it. Every integration defaults to its safe local value (root CLAUDE.md,
    # `## Key environment variables`); the template summary is that value here,
    # and it is a genuine feature, not a degraded one.
    audit_summary_enabled: bool = False
    audit_summary_model: str = ""  # falls back to extraction_model when empty

    # Exception-agent rationale polish (services/exception_agents/llm_rationale).
    # Same shape and the same reason as `audit_summary_enabled` above: it reuses
    # the extraction Anthropic key, so it has no credential of its own to act as
    # its gate, and without this flag an extraction key silently enrolled the
    # deployment in a second purpose — a resolver's deterministic rationale,
    # which carries the PO number and invoice amount in prose, POSTed to
    # Anthropic to be reworded. Off by default; the deterministic template is
    # the off-state and the agent's DECISION never depended on the LLM either
    # way. See docs/decisions.md §176.
    exception_agent_rationale_enabled: bool = False

    # Conversational AP Assistant (see backend/docs/conversational-assistant.md).
    # Local-first: the default `mock` adapter routes a natural-language query to
    # one of the five fixed tools via deterministic keyword/intent heuristics —
    # no network, no key. The `claude` adapter (Anthropic Messages API tool-use)
    # is selected only when platform Claude is configured; the dispatcher
    # auto-downgrades `claude` → `mock` when `FEOH_ANTHROPIC_API_KEY` is empty,
    # so `pnpm dev` never requires a real credential. Reuses the extraction
    # key — no new secret.
    assistant_provider: str = "mock"  # "mock" (local-first default) | "claude"
    # Empty → falls back to `extraction_model` (claude-sonnet-5-5) at
    # request time; never hardcoded in the adapter.
    assistant_model: str = ""
    # Per-org / per-month token budget. 0 disables the cap (matching the
    # FEOH_MAX_CONCURRENT_SESSIONS=0 convention). Per-org override lives in
    # Organization.settings.assistant.monthly_token_budget.
    assistant_monthly_token_budget: int = 200_000
    # Per-USER share of that org budget, in percent: one user may spend at most
    # this much of the org's monthly tokens, so a single seat can't exhaust the
    # assistant for everyone. 100 (or a budget of 0) disables the share. Per-org
    # override: Organization.settings.assistant.user_budget_share_pct.
    assistant_user_budget_share_pct: int = 50
    # Per-user turn rate (assistant + copilot chat, streaming or not), one-hour
    # sliding window on the shared Redis limiter. Bounds how fast one user can
    # spend, including turns a client disconnects from. 0 disables. Composes
    # with `rate_limit_enabled` (off in .env.development); fails open on a Redis
    # outage, like the public-API limiter — the token budgets still apply.
    assistant_user_turns_per_hour: int = 60
    # Caps the claude/ollama adapter's tool-use loop so a single turn can't run
    # away on cost. Each hop is one API round-trip.
    assistant_max_tool_hops: int = 4
    # The `claude` adapter retries a transient failure of one hop (429, 529,
    # another 5xx, a timeout or a dropped connection) up to this many times,
    # only while nothing of that hop has reached the user. The budget cuts a
    # streamed attempt from its request until the stream's first event; once
    # live, only the per-read timeout applies (long thinking is never cut), and
    # the budget decides whether a retry still fits. Non-streaming: each whole
    # hop (decisions §638, amended). 0 restores the single attempt.
    assistant_claude_max_retries: int = 2
    assistant_claude_hop_budget_seconds: float = 60.0
    # Ollama assistant adapter: a local, tool-capable TEXT model (NOT the vision
    # model used for extraction — that can't do function-calling). Must support
    # Ollama tool-use. Base URL reuses `ollama_base_url`. When `ollama` is the
    # selected provider but Ollama is unreachable or the model isn't pulled, the
    # adapter fails soft to `mock`, so a fresh clone still runs (local-first).
    assistant_ollama_model: str = "qwen2.5:7b"

    # AI Cash-Flow Copilot (see docs/cash-flow-copilot.md). Master switch for the
    # finance-leader copilot tools (forecast / cash position / payment what-if /
    # discount optimizer) + their façade routes. When False the tools return a
    # clean "not available" refusal (never a 500) and the routes 404.
    cashflow_copilot_enabled: bool = True
    # Default forecast horizon (days) when the user doesn't specify one.
    cashflow_copilot_default_horizon_days: int = 90

    # Projected cash-shortfall alert sweep (services/cash_flow_alerts.py).
    # `cashflow_shortfall_alerts_enabled` is the master switch: OFF by default so
    # local dev / tests never email a CFO. The sweep only READS the cash forecast
    # and sends a notification — it never creates a Payment/PaymentRun, accepts a
    # discount, or touches an invoice. A per-org
    # `settings.cashflow.min_balance_threshold` is the opt-in; an org without one
    # is skipped entirely.
    cashflow_shortfall_alerts_enabled: bool = False
    # Daily by default — a cash forecast doesn't move hour to hour, and a
    # standing shortfall is announced once per projected period regardless.
    cashflow_shortfall_alerts_interval_seconds: int = 86400
    # How far ahead the alerting forecast looks. Independent of the copilot's
    # own default horizon so an operator can alert on a shorter, more actionable
    # window than the one an interactive question defaults to.
    cashflow_shortfall_alerts_horizon_days: int = 90

    # Virtual Cards (platform-level keys — used when customers choose "Platform" card program)
    lithic_api_key: str = ""  # your Lithic API key
    lithic_sandbox: bool = True
    nium_client_id: str = ""  # your Nium client ID
    nium_client_secret: str = ""
    nium_customer_hash_id: str = ""
    nium_wallet_hash_id: str = ""
    nium_sandbox: bool = True

    # Redis
    redis_url: str = "redis://localhost:6379"

    # CORS
    # `cors_origins` is a list of exact origins (used for the static-frontend
    # dev server). `cors_production_domain` is a single registrable-domain
    # suffix that — when set — adds `https://*.<domain>` to the allowlist
    # via the subdomain regex. Empty in local dev so we never silently
    # match a third-party host; deploys must set it to the real domain
    # (e.g. ``app.example.com``). Comma-separated list of multiple domains
    # is supported. A deployed environment admits no loopback origin unless
    # `cors_origins` is set explicitly (`app/main.py::_cors_allow_origins`).
    cors_origins: list[str] = ["http://localhost:7777", "http://localhost:5173"]
    cors_production_domain: str = ""

    # `X-Forwarded-For` is only honoured when the request's connecting IP
    # belongs to one of these CIDRs (the ALB / CloudFront edges in deployed
    # envs). Anything outside the allowlist is treated as a direct client
    # and uses ``request.client.host`` for rate-limit / audit purposes, so
    # a hostile direct caller can't rotate IPs by spoofing the header.
    # Default empty → never trust XFF (matches local-dev with no proxy).
    # Comma-separated list of CIDRs, or `none` (explicit: no proxy, key on the
    # socket peer). A deployed env refuses to boot with it empty — behind a
    # proxy that would make every per-IP limit global (decisions §553).
    trusted_proxy_cidrs: str = ""

    # Self-service signup
    email_provider: str = "console"  # "console" (dev default) | "ses" | "smtp"
    email_from: str = "no-reply@localhost"
    aws_ses_region: str = "us-east-1"
    # What became of an email (decisions §880). The configuration set publishes
    # bounce and complaint events to EventBridge; an EventBridge API destination
    # posts them to /api/email-events/ses with the secret in the
    # `X-Feoh-Email-Events-Key` header. Each empty = off: no message names a
    # configuration set, and the webhook refuses every delivery.
    ses_configuration_set: str = ""
    ses_events_secret: str = ""  # secret, set via sops in deployed envs

    # SMTP email (used when email_provider="smtp"). Defaults target a local
    # Mailpit sink (`pnpm mail:up`) — no auth, no TLS — so outbound mail lands in
    # a web inbox at http://localhost:8025. See docs/local-email-mailpit.md.
    smtp_host: str = "localhost"
    smtp_port: int = 1025
    smtp_username: str = ""
    smtp_password: str = ""  # secret — empty for Mailpit; set via sops in deployed envs
    smtp_use_tls: bool = False
    public_url: str = "http://localhost:7777"  # where the frontend is served
    # Externally-reachable base URL of THIS backend. Unlike OIDC (front-channel
    # code flow that redirects to the SPA), SAML POST-binding makes the IdP post
    # the assertion straight to the backend ACS, so the SP entityID + ACS URL we
    # register with each IdP are built off this. Dev: the backend dev server.
    api_public_url: str = "http://localhost:8000"
    tenant_url_template: str = "http://{slug}.localhost:7777"
    # The platform's support contact, named in every refusal and email that
    # tells someone to contact support. Not a secret. The web app's copy is
    # `CONTACT.support` in `frontend/src/lib/legal/operator.ts`; keep them equal.
    support_email: str = "support@feohledger.com"

    # Master switch for the email + in-app notification system. When false,
    # the `transition_invoice` hook and `assign_reviewer` skip notification
    # dispatch entirely — no in-app rows, no emails. Defaults on; flip off to
    # silence notifications without a code change. Notification *send* is always
    # best-effort regardless of this flag (failures never break a transition).
    notifications_enabled: bool = True

    # Outbound chat-notification adapter (Slack / Teams incoming-webhook posts
    # of approval-lifecycle events). Platform default `mock` — local-first, no
    # network, no Slack/Teams credential, so `pnpm dev` runs unchanged. Per-org
    # override on `Organization.settings.chat_notifications.provider` (with the
    # webhook URL + per-event toggles alongside it). `slack` / `teams` fail
    # closed (no-op + PII-free warning) when no webhook URL is configured.
    # See backend/docs/notifications.md § Chat notifications (Slack/Teams).
    chat_notification_provider: str = "mock"  # "mock" (default) | "slack" | "teams"

    # Mobile push (FCM) for the notifications a user receives in-app. Platform
    # default `mock` — no network, no credential, so `pnpm dev` runs unchanged.
    # `fcm` sends through Firebase Cloud Messaging's HTTP v1 API and fails closed
    # (sends nothing) until both a project id (or the credentials file's own
    # `project_id`) and the service-account JSON file are present. The file is
    # a secret: the deploy writes it from the private secrets repo and this
    # setting holds only its PATH. See backend/docs/notifications.md § Mobile push.
    push_provider: str = "mock"  # "mock" (default) | "fcm"
    push_fcm_project_id: str = ""
    push_fcm_credentials_file: str = ""

    # Master switch for self-service tenant signup (`/api/signup/*`). On by
    # default — today's behaviour, and the one `pnpm dev` and the signup e2e
    # exercise. Off, all three signup routes answer a bare 404 (the surface is
    # simply gone, like the cash-flow copilot's and the public API's kill
    # switches), `/api/public-config` reports `signup_enabled: false` so the SPA
    # renders "signup is closed" instead of a form that can only be refused, and
    # the deployed-env captcha boot check below stops applying, because there is
    # no public tenant-creating endpoint left for it to protect. Set it false on
    # an invite-only deployment whose tenants are provisioned by
    # `deploy/add-tenant.sh` / `scripts/create_tenant.py`.
    signup_enabled: bool = True
    hcaptcha_secret: str = ""  # empty = skip captcha verification
    hcaptcha_sitekey: str = ""  # exposed to frontend via a public endpoint
    signup_rate_limit_per_hour: int = 5
    # Per-email cap on verification-email sends, so an attacker rotating IPs
    # can't email-bomb one victim address (the per-IP limit can't catch that).
    signup_email_rate_limit_per_hour: int = 3
    # Inline slug-availability check fires on (debounced) keystrokes, so it
    # needs a generous per-IP cap — high enough for real typing, low enough to
    # stop wire-speed namespace enumeration / DB amplification.
    slug_check_rate_limit_per_hour: int = 120
    # Self-service "email me my workspace address" (`api/workspace_lookup.py`,
    # decisions §518): the same per-IP and per-address shape as signup's
    # verification email, on budgets of its own so neither flow spends the
    # other's. The per-address cap is what stops an attacker rotating IPs from
    # filling one person's inbox.
    workspace_lookup_rate_limit_per_hour: int = Field(default=5, ge=1)
    workspace_lookup_email_rate_limit_per_hour: int = Field(default=3, ge=1)

    # The website APK's release manifest, read by the API for
    # `GET /api/public/mobile/android-latest` so no visitor's browser or phone
    # ever contacts GitHub (`services/android_release.py`, decisions §708).
    # Unset: the real manifest on a deployed environment, off (answered as
    # "nothing published yet") in local dev, CI and tests (guard rail 7). An
    # explicit empty value turns it off anywhere. Anything else must be an
    # https file on raw.githubusercontent.com under this repo, refused at boot
    # otherwise, so the fetch can never be pointed at another host (SSRF).
    android_release_manifest_url: str | None = None
    # Per-IP budget on that public route. A page load or an update check is
    # one request; the app checks at most every six hours.
    android_release_rate_limit_per_minute: int = Field(default=30, ge=1)

    # Master switch for the Redis-backed rate limiter at
    # ``app/services/rate_limit.py``. Defaults to True so deployed envs
    # are protected; CI's e2e suite flips this off because all of its shards
    # × 4 workers hit `/api/auth/login` from the same loopback IP and
    # would otherwise saturate the 10/min cap during the
    # signInAndWait calls in opt-out specs.
    rate_limit_enabled: bool = True

    # RAG / embeddings
    rag_enabled: bool = True
    rag_top_k: int = 3
    embedding_provider: str = "mock"  # "mock" (dev default) | "openai"
    embedding_api_key: str = ""
    embedding_model: str = "text-embedding-3-small"
    embedding_dimensions: int = 1536

    # Local AI (Ollama). Fallback base URL for the `ollama` extraction adapter
    # when an org's extraction config doesn't set its own `base_url`. Defaults to
    # a native Ollama on 11434; point at 11435 to use the Compose container
    # (`pnpm ollama:up`). See backend/docs/local-ai-testing.md.
    ollama_base_url: str = "http://localhost:11434"

    # Stripe API base for the stripe_treasury payment adapter. Empty = live Stripe
    # (api.stripe.com). Set to the local stripe-mock container
    # (http://localhost:12111/v1) for offline payment testing (`pnpm stripe:up`).
    stripe_api_base: str = ""
    # Cosine similarity above which a new invoice is flagged as a likely
    # duplicate of an already-stored one. Tighter than rag_top_k retrieval:
    # RAG wants semantically related invoices; dup detection wants near-
    # identical ones.
    duplicate_similarity_threshold: float = 0.95

    # International tax (VAT / GST / withholding) — see docs/international-tax.md.
    # The consumption-tax *rate* is resolved by a pluggable adapter. Default
    # `mock` reads deterministic rates from the country-rules engine, so a
    # fresh clone needs no cloud account (local-first). Cloud providers
    # (`avalara`, `taxjar`) are skeletons until a real key is wired up. A
    # tenant can override per-org via `Organization.settings.tax.rate_provider`;
    # this is the platform-wide fallback.
    tax_rate_provider: str = "mock"  # "mock" (dev default) | "avalara" | "taxjar"
    tax_rate_api_key: str = ""  # secret — empty for mock; set via sops for cloud providers

    # MFA (TOTP + email backup)
    # Master switch — when false, all MFA enrollment, challenge, and enforcement
    # is bypassed. Default is `false` so local dev "just works" without TOTP
    # apps; flip to `true` in deployed environments.
    mfa_enabled: bool = False
    # Issuer label baked into TOTP provisioning URIs (what the user sees in
    # Google Authenticator / 1Password). Customer name keeps it brand-aligned.
    mfa_issuer: str = "FeohLedger"
    # Email-OTP code lifetime. Six minutes balances "user has time to switch
    # from inbox back to the form" with "stolen email is short-lived."
    mfa_email_otp_ttl_seconds: int = 360
    # Short-lived JWT minted when password+email check out but MFA is still
    # required. The user trades it for a real access token by completing the
    # TOTP / email challenge. Five minutes is enough to find your phone.
    mfa_challenge_ttl_seconds: int = 300
    # Lifetime of a *pending* (not-yet-verified) TOTP enrollment secret. The
    # candidate secret lives in Redis — never on the account row — so starting
    # an enrollment can't disturb the second factor already in force. Fifteen
    # minutes covers "install an authenticator app, scan, type the code";
    # past it the user simply restarts enrollment.
    mfa_enroll_pending_ttl_seconds: int = 900

    # WebAuthn / passkeys (an ADDITIONAL MFA factor — separate code path from
    # TOTP, gated by the same `mfa_enabled` master switch above).
    #
    # The Relying Party ID is the registrable domain the passkey is bound to.
    # WebAuthn requires it be the page's effective domain or a registrable
    # parent of it — and (critically) it must be a bare host, never a scheme or
    # port. For local dev the SPA runs on subdomains of `localhost`
    # (`acme.localhost:7777`), so `localhost` is the correct RP ID: passkeys
    # registered under it work across every tenant subdomain. In deployed envs
    # set this to your apex (e.g. `app.example.com`).
    webauthn_rp_id: str = "localhost"
    # Human-readable Relying Party name shown by the authenticator UI.
    webauthn_rp_name: str = "FeohLedger"
    # Comma-separated list of allowed origins the browser ceremony may come
    # from — verified against `response.origin` on both register + authenticate.
    # Multiple because each tenant is its own subdomain origin in dev. A value
    # must include scheme + host (+ port). Empty falls back to the dev origins.
    webauthn_origins: str = "http://localhost:7777"
    # Challenge lifetime (seconds). The register/authenticate options carry a
    # server-minted random challenge stashed in Redis; the browser must complete
    # the ceremony before it expires. 5 minutes matches the MFA challenge TTL.
    webauthn_challenge_ttl_seconds: int = 300

    # SSO / SCIM
    # Base URL the OIDC provider redirects back to. Must exactly match what's
    # registered with Okta / Entra. {base} is substituted from FEOH_PUBLIC_URL.
    sso_redirect_path: str = "/login/sso-callback"
    # Called after successful SSO to hand the browser our own JWT in a short-
    # lived URL fragment; the frontend reads and stores it. Keep the path
    # static so IdP configs don't need per-tenant changes.
    sso_state_ttl_seconds: int = 600  # OIDC state / nonce expiry
    # Hash (not reversible) of the per-tenant SCIM bearer token is what gets
    # stored. The plaintext token is shown to the admin ONCE on generation.
    scim_url_path: str = "/api/scim/v2"

    # Public programmatic API (/api/v1, X-API-Key auth). On by default — the
    # surface is auth-gated regardless; this is an org-platform kill switch.
    # No secret here: API keys are minted per-org and stored hashed (see
    # app/models/api_key.py). See backend/docs/public-api.md.
    public_api_enabled: bool = True

    # Per-API-key request cap on the /api/v1 surface, enforced by the Redis
    # sliding-window limiter (services/rate_limit.py) keyed on the API key id —
    # NOT per-IP, NOT per-org. A key over its limit gets a 429 (Retry-After);
    # an unauthenticated/garbage key still gets the opaque 401 (the limit is
    # checked AFTER the key authenticates, so it never confirms a key exists).
    # The window is one minute. Composes with the master `rate_limit_enabled`
    # switch (CI flips that off). See backend/docs/public-api.md § Rate limiting.
    public_api_rate_limit_per_minute: int = 120

    # ---- Outbound webhooks (push counterpart of /api/v1) -----------------
    # Master switch for outbound webhooks: subscription emit + the background
    # retry/delivery sweep. OFF by default so a fresh clone / pnpm dev never
    # makes outbound HTTP calls and no background task spins up. Flip
    # FEOH_WEBHOOKS_ENABLED on in deployed envs. No secret here — each
    # subscription's signing secret is generated at create time and stored on
    # the row (it's a symmetric HMAC verification key; see app/models/webhook.py).
    # See backend/docs/public-api.md § Outbound webhooks.
    webhooks_enabled: bool = False
    webhooks_delivery_interval_seconds: int = 60
    # SSRF-guard escape hatch for outbound-webhook target URLs. Default false
    # (SAFE): a target host may not resolve to a loopback / RFC1918 private /
    # link-local (incl. the 169.254.169.254 metadata endpoint) / unique-local /
    # multicast / reserved address — enforced at subscription create/update AND
    # re-checked immediately before every dispatch (DNS-rebinding TOCTOU).
    # `true` skips only the address checks so local-first dev can point a
    # webhook at 127.0.0.1 (e.g. a local sink); never enable in a deployed env —
    # main.lifespan refuses to boot with this on when FEOH_DEBUG=false.
    # See backend/docs/public-api.md § Outbound webhooks (target-URL SSRF guard).
    webhooks_allow_private_targets: bool = False

    # ---- Platform billing & metering -------------------------------------
    # Billing provider adapter. `mock` (in-process, deterministic, no network /
    # credential) is the local-first DEFAULT; `stripe_billing` is a fail-closed
    # skeleton that needs a real key. Per-org override on
    # `Organization.settings.billing.provider`. See backend/docs/billing.md.
    billing_provider: str = "mock"  # "mock" (dev default) | "stripe_billing"
    # Live Stripe Billing credentials — NO hardcoded fallback. Empty by default;
    # the stripe_billing adapter fails closed without them. Real values arrive
    # via sops (the private infra-secrets repo) in deployed envs, never committed.
    billing_stripe_api_key: str = ""
    billing_stripe_webhook_secret: str = ""
    # Reject a Stripe billing webhook whose `Stripe-Signature` `t=` is more than
    # this many seconds from now (replay-window guard; Stripe's own default
    # tolerance is 5 minutes, and the same ±5-min window the Slack / Teams
    # interactivity routes enforce). The Redis dedupe covers a REDELIVERY of the
    # same event within its TTL; this covers an OLD, correctly-signed event
    # being replayed at all. `<= 0` disables the age check — for an operator
    # deliberately replaying an archived event during an incident.
    billing_stripe_webhook_max_age_seconds: int = 300
    # Live Stripe Billing API base URL — overridable so tests / a sandbox can
    # point the adapter at a mock server. The adapter still fails closed without
    # an API key regardless of this value.
    billing_stripe_api_base: str = "https://api.stripe.com"
    # The Stripe API version every billing request pins (`Stripe-Version`), so
    # the response shapes the adapter parses (a subscription's billing window
    # per ITEM, an invoice's subscription under `parent`) cannot change when the
    # account's default version moves. Bump it deliberately, with the adapter
    # tests, never implicitly. Empty = the account default (not recommended).
    billing_stripe_api_version: str = "2026-11-18.endive"
    # Master switch for the INBOUND billing webhook route
    # (`POST /api/billing/webhook/{provider}`). OFF in local dev (no outbound
    # billing integration), flipped ON in deployed envs alongside the live
    # provider. The route is HMAC-gated regardless; when off it 204s silently.
    billing_webhook_enabled: bool = False
    # Master switch for the dunning / past-due automation sweep. OFF by default
    # (mirrors the other background sweeps); flip on in deployed envs. The sweep
    # only flags subscriptions overdue past the grace window as `canceled` and
    # writes an audit row — it NEVER moves money.
    billing_dunning_enabled: bool = False
    billing_dunning_interval_seconds: int = 3600
    # Grace window (days) a subscription may sit `past_due` before the dunning
    # sweep cancels it. Stripe's own retry schedule normally drives the status
    # via webhooks; this is the backstop when a provider webhook never arrives.
    billing_dunning_grace_days: int = 14
    # Master switch for the unrecorded-provider-subscription reconciler
    # (`services/billing/unrecorded_subscriptions.py`, decisions §608). OFF by
    # default like every sweep; flip on in deployed envs alongside a live
    # billing provider. It only READS the provider and records/alerts on a live
    # subscription no row names — it never cancels, refunds or adopts.
    billing_subscription_reconcile_enabled: bool = False
    billing_subscription_reconcile_interval_seconds: int = 3600
    # Orgs one reconcile tick reads from the provider (decisions §617): the
    # least recently reconciled first, so every org is reached within
    # ceil(orgs / batch) ticks and one tick's provider calls stay bounded.
    billing_subscription_reconcile_batch_size: int = Field(default=100, ge=1)
    # Master switch for the AI-read-invoice OVERAGE reconciliation sweep
    # (`services/billing/ai_overage.py`, decisions §253). OFF by default like
    # every sweep; flip on in deployed envs alongside a live billing provider.
    # The primary report runs right after each billable extraction commits —
    # this is the backstop for what that best-effort leg missed (a provider
    # outage, a killed process, lambda extraction mode), and it re-checks the
    # 80% / 100% / spending-cap notices. Reports usage only; never charges.
    billing_ai_overage_sweep_enabled: bool = False
    # Hourly by default: well inside the provider's 24 h idempotency window, so
    # an event re-sent after a lost marker write replays as the original.
    billing_ai_overage_sweep_interval_seconds: int = 3600

    # Sub-processor change notices (`services/subprocessor_notices.py`, issue
    # #427, decisions §321). The sweep emails every organisation's active
    # administrators about each change-log entry that needs the DPA's 30-day
    # notice, once per organisation, and records when. OFF by default like
    # every sweep that emails, so local dev / tests never send one; it MUST be
    # on in every deployment — the published DPA says the notice is emailed,
    # so a deployed environment refuses to boot with it off
    # (`_require_subprocessor_notices_in_deployed_envs`).
    subprocessor_notices_enabled: bool = False
    subprocessor_notices_interval_seconds: int = 3600

    # SAML 2.0 SSO (Service-Provider side). Additive, separate code path from
    # OIDC; like OIDC it is gated PER-TENANT via Organization.settings.sso
    # (protocol="saml") — there is no global on/off, so a fresh clone + pnpm dev
    # simply has no SAML tenant configured and the routes 400/404.
    # Frontend bridge route the SAML ACS 303-redirects to after minting a
    # one-time handoff code. The bridge POSTs the code to /api/auth/saml/exchange
    # and receives the JWT in the response body — the JWT never transits a URL.
    saml_acs_path: str = "/login/saml-callback"
    # TTL for the one-time post-ACS handoff code (Redis). Short — it's consumed
    # by the bridge page within a single redirect hop.
    saml_handoff_ttl_seconds: int = 120
    # Optional SP signing keypair, used ONLY when a tenant requires SP-signed
    # AuthnRequests. Real secret -> sops (KMS, private infra-secrets) in deployed envs;
    # empty by default (local Keycloak runs with client-signature off, so no SP
    # key is needed to run locally). NEVER given a hardcoded non-empty fallback.
    saml_sp_private_key: str = ""
    saml_sp_cert: str = ""

    # Security headers (SOC 2 — TLS + tablestakes hardening)
    # HSTS is gated off by default so local HTTP dev isn't broken. Deployed
    # environments should set FEOH_HSTS_ENABLED=true.
    hsts_enabled: bool = False
    # Two years is the value required by browsers that consider preload
    # submissions (hstspreload.org). Keep it as a setting so ops can dial it
    # down during a cert migration without a code push.
    hsts_max_age: int = 63072000
    hsts_include_subdomains: bool = True
    hsts_preload: bool = True

    # FastAPI's own schema + reference pages (`/openapi.json`, `/docs`,
    # `/redoc`) describe every internal route the SPA calls. Unset (the
    # default) serves them outside a deployed environment — local dev, CI and
    # the test suite read them — and turns them off in a deployed one. Set
    # true to serve them anyway (a scanner pointed at a production-shaped
    # stack), false to hide them locally. The curated public contract at
    # `/api/v1/openapi.json` is independent of this (FEOH_PUBLIC_API_ENABLED).
    internal_openapi_enabled: bool | None = None

    # Multi-currency reporting. The reporting (base) currency an org rolls
    # multi-currency invoices/payments up into for analytics + dashboards. A
    # per-org override lives on `Organization.settings.reporting_currency` (and
    # falls back to the legacy `payments.home_currency`, then
    # `invoice_defaults.currency`); this is the platform-wide last-resort default
    # when none of those are set. ISO 4217. See backend/docs/multi-currency.md.
    reporting_currency_default: str = "USD"

    # FX rates behind figures that are only SHOWN (the CFO dashboard's
    # unrealized gain/loss, close readiness); a rate that is locked, stored or
    # acted on always asks the provider (services/fx_adapters/display_cache.py,
    # decisions §920). Per process. The TTL is how long a fetched rate is
    # reused; 0 turns the cache off. The max-stale window is counted from the
    # same fetch and applies only while the provider is unreachable: past it
    # the read has no rate. At or below the TTL, no stale rate is ever served.
    fx_display_cache_ttl_seconds: int = Field(default=300, ge=0)
    fx_display_cache_max_stale_seconds: int = Field(default=3600, ge=0)

    # US 1099 tax compliance (TIN validation + e-filing). Both default to the
    # offline `mock` adapter so a fresh clone runs with no cloud account
    # (local-first). Per-org overrides live on
    # ``Organization.settings.tax.{tin_validation,filing}`` and win over these
    # process-level defaults; deployed envs that validate/file for real set the
    # provider to `tax1099` there (with the live key in the encrypted settings).
    tin_validation_provider: str = "mock"  # "mock" (offline) | "tax1099"
    tax_filing_provider: str = "mock"  # "mock" (offline) | "tax1099"

    # PEPPOL AS4 outbound (e-invoice transmission via a hosted Access Point).
    # Local-first: the in-process `mock` adapter is the default so `pnpm dev`
    # never needs a real PEPPOL credential. Per-org overrides live on
    # ``Organization.settings.peppol.{provider,gateway_url,api_key,...}`` and
    # win over these process-level defaults; deployed envs that transmit for
    # real set the provider to `as4_gateway` there with the live gateway URL +
    # key in the encrypted settings (sops). The gateway API key has NO
    # hardcoded fallback — empty here, real value via sops in deployed.
    peppol_provider: str = "mock"  # "mock" (in-process default) | "as4_gateway"
    peppol_gateway_url: str = ""  # hosted Access Point base URL (deployed only)
    peppol_gateway_api_key: str = ""  # secret — empty for mock; sops in deployed

    # Ceiling on EVERY request body, applied by FastAPI's own body-limit
    # middleware (`FastAPI(max_body_size=...)` in app/main.py): a declared
    # Content-Length over it is refused with 413 and a chunked body is counted
    # as it arrives, so nothing larger is buffered, spooled to disk or parsed.
    # Sized just above the largest legitimate request, one document upload at
    # `storage.MAX_FILE_SIZE` (25 MB) plus multipart framing; per-route caps
    # (the webhook `*_max_bytes` below, the CSV import cap) sit under it.
    # deploy/Caddyfile holds the same ceiling at the edge; keep them equal.
    # Read once when the app is built. docs/decisions.md §658.
    max_request_body_bytes: int = 26 * 1024 * 1024

    # PEPPOL AS4 INBOUND receive (the receiver-corner C4 webhook the Access
    # Point posts inbound documents to). Master switch — mirrors
    # ``email_intake_domain`` / ``audit_shipping_enabled`` gating: the public
    # ``POST /api/peppol/inbound/{organization_id}`` route is a no-op 204 until this
    # is on, so the surface is closed by default. The signing secret is the
    # HMAC-SHA256 key the Access Point signs the inbound POST body with; it has
    # NO hardcoded secret fallback (the boot guard refuses to start a deployed
    # env that enables inbound without it). The committed .env.development sets a
    # NON-secret dev value so the webhook is locally testable under `pnpm dev`.
    peppol_inbound_enabled: bool = False
    peppol_inbound_signing_secret: str = ""
    # Hard cap on the inbound webhook body the route will buffer before parsing.
    # A signed-but-oversized POST is fully read into memory then handed to lxml;
    # PEPPOL UBL documents are tens of KB, so a few-MB ceiling rejects a
    # memory-exhaustion attempt (204, no parse) without truncating real invoices.
    peppol_inbound_max_bytes: int = 4 * 1024 * 1024

    # ERP status-callback webhook (`POST /api/erp/webhook/{erp_type}`, public,
    # HMAC-gated). Hard cap on the body the route buffers before JSON-parsing —
    # a signed-but-oversized POST would otherwise be read fully into memory
    # before the signature check ever runs (memory-exhaustion DoS on a public
    # route). ERP status payloads are small JSON; a few-MB ceiling never
    # truncates a real one.
    erp_webhook_max_bytes: int = 4 * 1024 * 1024

    # Unseal budget on the two per-tenant ERP webhooks (`/api/erp/webhook/
    # {erp_type}` and `/webhook/merge_dev/{slug}`, decisions §525). Each of
    # them opens a tenant's sealed key BEFORE the signature can be checked;
    # repeat openings of one tenant hit the DEK cache, so only a caller cycling
    # well-formed signatures across tenants forces a KMS Decrypt per request.
    # The budget is DISTINCT tenants a source address has failed against in
    # the window; only deliveries that fail to verify after an unseal count (a
    # genuine sender never does, and a provider's shared IPs serving one
    # misconfigured tenant never trip it). No per-tenant budget: it would let
    # anyone who knows a slug drop that tenant's genuine deliveries. A spent
    # budget skips the unseal and is the same silent 204 as every other
    # rejection, logged. Composes with `rate_limit_enabled`; fails open when
    # Redis is unreachable. No secret.
    erp_webhook_unverified_window_seconds: int = 600
    erp_webhook_unverified_tenants_per_source_limit: int = 10

    # The same unseal budget on the per-tenant payment webhook
    # (`/api/payments/webhook/{slug}/{provider}`, decisions §662), its own
    # count so a source failing against one route does not close the other.
    payment_webhook_unverified_window_seconds: int = 600
    payment_webhook_unverified_tenants_per_source_limit: int = 10

    # Email-intake inbound webhook (`POST /api/email-intake/inbound/{provider}`,
    # public, HMAC-gated). Same memory-exhaustion guard as the ERP webhook above
    # — email provider payloads (incl. base64 attachments) can legitimately run
    # larger, but a few-MB ceiling still rejects an unbounded POST before it's
    # buffered / parsed.
    email_intake_max_bytes: int = 4 * 1024 * 1024

    # Card-provider webhook (`POST /api/cards/webhook/{provider}`, public — HMAC
    # is verified only after the owning tenant is identified from the body).
    # Same memory-exhaustion guard as the ERP webhook above: bound the body
    # before it's buffered at all. Lithic/Nium settlement payloads are a few
    # KB; a few-MB ceiling never truncates a real one.
    card_webhook_max_bytes: int = 4 * 1024 * 1024

    # Payment-processor webhook (`POST /api/payments/webhook/{tenant_slug}/
    # {provider}`, public, HMAC verified inside the adapter's `parse_webhook`).
    # Same memory-exhaustion guard — bound the body before it's buffered, ahead
    # of the mock-provider check and tenant/HMAC resolution. Processor status
    # payloads are small JSON; a few-MB ceiling never truncates a real one.
    payment_webhook_max_bytes: int = 4 * 1024 * 1024

    # Punch-out catalogs (live cXML/OCI round-trips). Local-first: the in-process
    # `mock` adapter is the default so `pnpm dev` runs the whole punch-out flow
    # (setup → start URL → returned cart → convert-to-requisition) without an
    # external supplier or credential. Per-org overrides live on
    # ``Organization.settings.punchout.{provider,shared_secret,buyer_identity,...}``
    # and win over these process-level defaults. The cXML supplier shared secret
    # has NO hardcoded fallback — empty here, real value via sops in deployed.
    punchout_provider: str = "mock"  # "mock" (in-process default) | "cxml"
    punchout_shared_secret: str = ""  # cXML supplier credential — sops in deployed
    # The supplier host that process-level secret may be sent to (decisions §895):
    # a punch-out session whose catalog URL is on any other host is refused, and
    # with this empty the process-level secret is never sent at all.
    punchout_shared_secret_host: str = ""
    # HMAC-SHA256 key the supplier signs the PunchOutOrderMessage cart-return POST
    # with. The public return endpoint verifies it (the cart return is
    # public-by-design — no JWT). NO hardcoded secret fallback; the committed
    # .env.development sets a NON-secret dev value so the return is locally
    # testable. In local debug with an empty secret the BuyerCookie match is the
    # sole gate (mirrors peppol_inbound's debug carve-out).
    punchout_return_signing_secret: str = ""
    # Hard cap on the cart-return webhook body the route buffers before parsing
    # (memory-exhaustion guard on the public route; cXML carts are tens of KB).
    punchout_return_max_bytes: int = 4 * 1024 * 1024
    # Abandoned punch-out sessions (`services/punchout_session_expiry`, decisions
    # §970): a `pending` session started more than this many hours ago becomes
    # `expired`, so it leaves the buyer's list and its BuyerCookie stops being a
    # key the public return route accepts a cart under. ON by default, like the
    # outbox drain: it touches only our own databases, and off, every abandoned
    # Start stays `pending` for good. A day is past any supplier's own session
    # timeout and long enough for a buyer who shops in the morning and checks
    # out in the afternoon. A `returned` cart is never expired.
    punchout_session_expiry_enabled: bool = True
    punchout_session_expiry_interval_seconds: int = Field(default=3600, ge=60)
    punchout_session_expiry_hours: int = Field(default=24, ge=1)

    # Digital signatures on approvals (SOX non-repudiation). The HMAC-SHA256
    # signing key over the canonical approval payload (invoice id + exact amount
    # + actor + decision + timestamp), persisted on the approval audit row's
    # `details.signature` block and re-verifiable via
    # GET /api/audit/invoice/{id}/verify-signatures. Empty by default → signing
    # is skipped (no hardcoded production fallback, mirroring the other HMAC
    # secrets); the committed .env.development sets a NON-secret dev value so the
    # feature is exercisable under `pnpm dev`; deployed envs set the real key via
    # sops. See backend/docs/approval-signatures.md.
    approval_signing_key: str = ""

    # Email approval — approve/reject an assigned invoice straight from the
    # review-assignment email, with no login. The link carries a signed,
    # expiring, single-action token (HMAC-SHA256 over tenant + invoice + actor +
    # action + expiry) that IS the credential; the action endpoint re-runs the
    # normal review approve/reject path as that reviewer (segregation, CFO gate,
    # thresholds, audit row, approval signature all still apply). Empty by
    # default → the feature is OFF: no links are added to emails and every token
    # is rejected (fail-closed, no hardcoded fallback, mirroring the other HMAC
    # secrets). The committed .env.development sets a NON-secret dev value so the
    # flow is exercisable under `pnpm dev` (console / Mailpit email); deployed
    # envs set the real key via sops. See backend/docs/email-approval.md.
    email_action_signing_key: str = ""
    # Validity window of an email-approval link, in hours (default 7 days). A
    # reviewer who acts after this re-authenticates in the app instead. The
    # Slack / Teams action tokens on messages posted before chat went read-only
    # (decisions §668) were minted with the same TTL, so they lapse with it.
    email_action_ttl_hours: int = 168

    # Slack interactivity — the signing secret Slack signs every interactivity
    # POST with (`X-Slack-Signature` = v0=HMAC-SHA256 over
    # `v0:{X-Slack-Request-Timestamp}:{raw_body}`). Slack messages are read-only
    # alerts now: no click approves or rejects (decisions §668). The endpoint
    # `/api/approvals/slack/interactivity` only answers the buttons on messages
    # posted before that, telling the clicker nothing was recorded and to open
    # the invoice in the app. Empty default → it acks every request opaquely
    # (fail-closed, no hardcoded fallback, mirroring the other webhook HMAC
    # secrets). The committed .env.development sets a NON-secret dev value so
    # that path is exercisable in tests; deployed envs set the real Slack app
    # signing secret via sops. The action token in an old button reuses
    # `email_action_signing_key` (the `slack`-channel binding keeps it distinct
    # from the email link). See backend/docs/slack-approval.md.
    slack_signing_secret: str = ""
    # Reject a Slack interactivity POST whose `X-Slack-Request-Timestamp` is more
    # than this many seconds from now (replay-window guard; Slack's own
    # recommendation is 5 minutes).
    slack_request_max_age_seconds: int = 300

    # Microsoft Teams interactivity — the **security token** Teams signs every
    # Outgoing-Webhook POST with. Teams computes
    # `HMAC-SHA256(base64-decode(security_token), raw_body)` and sends it
    # base64-encoded as `Authorization: HMAC <base64-digest>`. We rebuild that and
    # compare constant-time. Teams cards are read-only alerts now: no click
    # approves or rejects, and new cards carry no signed action (decisions §668).
    # `/api/approvals/teams/interactivity` only answers the actions on cards
    # posted before that, telling the clicker nothing was recorded. Empty default
    # → it acks every request opaquely (fail-closed, no hardcoded fallback,
    # mirroring the Slack secret). The committed .env.development sets a
    # NON-secret base64 dev value so that path is exercisable in tests; deployed
    # envs set the real Teams Outgoing-Webhook security token via sops. The action
    # token in an old card reuses `email_action_signing_key` (the `teams`-channel
    # binding keeps it distinct from the email link and the Slack button). See
    # backend/docs/teams-approval.md.
    teams_security_token: str = ""
    # Reject a Teams interactivity POST whose `X-Teams-Request-Timestamp` is more
    # than this many seconds from now (replay-window guard). Teams does not always
    # send a timestamp header; when absent we fall back to the single-use action
    # token jti + the workflow state machine for replay protection.
    teams_request_max_age_seconds: int = 300

    # Partner / reseller link codes (white-label two-sided-consent attach). The
    # HMAC-SHA256 key the platform signs a partner *link code* with: the
    # prospective CHILD tenant's admin mints a short-lived code (proof of
    # consent), and the PARTNER's admin redeems it to attach the child
    # (`POST /api/partner/children`). The signature is what makes attach safe —
    # a partner can't forge a code or point it at an org that didn't consent.
    # Empty default → the feature is OFF: no link code can be minted and every
    # redeem is rejected (fail-closed, no hardcoded fallback, mirroring the
    # other HMAC secrets). The key's PRESENCE is the single on/off knob. The
    # committed .env.development sets a NON-secret dev value so the flow is
    # exercisable under `pnpm dev` / tests; deployed envs set the real key via
    # sops. See docs/white-label.md § Partner / reseller admin.
    partner_link_signing_key: str = ""
    # Validity window of a partner link code, in minutes (default 30). Short by
    # design: a link code is a one-shot, immediately-redeemed handshake between
    # the child's admin and the partner's admin, not a long-lived invite.
    partner_link_ttl_minutes: int = 30
    # How many child workspaces a partner may CREATE (`POST
    # /api/partner/children/provision`) when the operator has set no per-org
    # limit (`organizations.partner_child_limit`, NULL = this). Partner access
    # is self-service and child workspaces are not billed to the partner yet,
    # so this bounds the free workspaces (each its own database) one partner
    # can mint (decisions §679). Deliberately small: the operator raises a
    # firm's limit (`scripts/set_partner_capability.py --child-limit N`) after
    # talking to it, until firm billing exists. Adopting an existing workspace
    # (link code) is not counted: it creates nothing.
    partner_child_limit_default: int = 5

    # Payee bank fingerprint (decisions §383). The HMAC-SHA256 key over a
    # vendor's whole `bank_details` that every payment records as the payee it
    # paid (`services/payee_stamp.py`), compared when the payment is voided.
    # Its own secret, not a derivation of `secret_key`: the JWT key rotates
    # every 90 days, and each rotation turned every older void into a false
    # `payee_changed_since_paid` fraud flag. Empty by default (no hardcoded
    # fallback): a payment then records no fingerprint and its void flags, and a
    # deployed environment refuses to boot (validator below). The committed
    # .env.development sets a NON-secret dev value. Rotate ONLY through the
    # keyring below, never by replacing the value alone
    # (docs/secrets-rotation.md § FEOH_PAYEE_FINGERPRINT_KEY).
    payee_fingerprint_key: str = ""
    # Retired fingerprint keys, comma-separated. A stamp names the id of the
    # key that made it (`v2:<kid>:<hmac>`, the id derived from the key), and a
    # void recomputes it under that key, so a retired key stays here for as
    # long as any payment it stamped may still be voided. A stamp whose key is
    # in neither setting is compared as changed, which flags.
    payee_fingerprint_previous_keys: str = ""

    # Retention policies (SOX records management). The enforcement sweep is a
    # long-lived loop (like contract renewal / qms sync) that finds records past
    # their configured retention window and archives them via a privileged,
    # audited path. Per-record-class retention periods live on
    # `Organization.settings.retention` (configurable, not hardcoded), read +
    # updated via GET/PUT /api/retention-policy. Disabled by default so local
    # dev / tests don't run a background sweep; flip FEOH_RETENTION_ENABLED on in
    # deployed envs. CRITICAL: the sweep composes with the audit-immutability
    # trigger — `audit_log` rows are NEVER deleted; "retention" for the audit
    # class means verifying WORM-shipment and recording a manifest. See
    # backend/docs/retention.md.
    retention_enabled: bool = False
    retention_interval_seconds: int = 86400
    # Per-tenant, per-tick cap on invoices soft-archived by the retention sweep.
    # The candidate query excludes already-archived rows in SQL and orders
    # oldest-first, so a capped tick makes strict forward progress and the next
    # tick resumes where it stopped. Without the cap the sweep loaded EVERY
    # terminal invoice past the window on every tick — a set that only grows —
    # and packed each id into one audit row; at a few million rows that is an
    # OOM-scale tick plus a JSONB manifest large enough to head-of-line the
    # audit shipper's 500-row batch (CloudWatch PutLogEvents caps at 1 MB).
    # Same purpose + shape as `recurring_invoices_max_per_sweep`.
    retention_batch_size: int = 500
    # Platform-default retention windows (months) when an org sets no per-class
    # override in `Organization.settings.retention`. 84 months = 7 years, the
    # common SOX / IRS records-retention baseline.
    retention_default_months: int = 84

    # Data residency (GDPR/CCPA) — the region THIS stack is deployed in, as
    # declared by the operator. A fact about the deployment, not about any
    # tenant (a tenant's *configured* region lives on
    # `Organization.settings.residency.region`), which is why it is env rather
    # than settings-JSON. One of `SUPPORTED_REGIONS` in
    # `services/data_residency.py` (`us`/`eu`/`uk`/`ca`/`au`).
    #
    # Empty is the honest default and means "unknown / cannot attest": the
    # alignment surfaced on GET /api/organization/data-residency reports
    # `status: "unknown"` with `aligned: null`, never a reassuring `true`
    # nobody verified. It is deliberately NOT validated at boot — the value is
    # advisory (nothing routes or blocks on it), and refusing to start over an
    # advisory field would trade a wrong answer for an outage; an unrecognised
    # value reports `unknown` with a reason instead. See docs/data-residency.md.
    deployed_region: str = ""

    # App
    # Default is `False` so a deploy that forgets to set `FEOH_DEBUG` does not
    # ship FastAPI tracebacks (internal paths, env names) to clients. Local
    # dev sets `FEOH_DEBUG=true` in `.env`.
    debug: bool = False

    @property
    def is_deployed(self) -> bool:
        """True for any deployed (non local-dev / non-CI) environment."""
        return self.environment.strip().lower() not in _NON_DEPLOYED_ENVS

    @property
    def android_release_manifest_source(self) -> str:
        """The manifest URL the API reads, or ``""`` when the route is off."""
        if self.android_release_manifest_url is None:
            return ANDROID_RELEASE_MANIFEST_URL if self.is_deployed else ""
        return self.android_release_manifest_url.strip()

    @property
    def serve_internal_openapi(self) -> bool:
        """Whether `/openapi.json`, `/docs` and `/redoc` are mounted."""
        if self.internal_openapi_enabled is not None:
            return self.internal_openapi_enabled
        return not self.is_deployed

    @model_validator(mode="after")
    def _validate_database_iam_auth(self) -> "Settings":
        # Fail closed at boot: with IAM auth on, a password still in the URL is a
        # second, long-lived way in, and anything short of verify-full would send
        # the bearer token to an unverified server. The message never echoes the
        # URL. Imported here, not at module top, to keep config's import graph
        # free of SQLAlchemy for the modules that only want settings.
        if self.database_iam_auth:
            from app.db_engine import validate_iam_database_url

            validate_iam_database_url(self.database_url)
        return self

    @model_validator(mode="after")
    def _validate_extraction_provider(self) -> "Settings":
        # Empty is the documented "derive from the key" default; anything else
        # must name a registered adapter. See `_EXTRACTION_PROVIDERS`.
        name = self.extraction_provider.strip()
        if name and name not in _EXTRACTION_PROVIDERS:
            raise ValueError(
                f"FEOH_EXTRACTION_PROVIDER={name!r} is not a registered extraction "
                f"adapter (one of: {', '.join(sorted(_EXTRACTION_PROVIDERS))}); leave it "
                "empty to derive the provider from FEOH_ANTHROPIC_API_KEY."
            )
        return self

    @model_validator(mode="after")
    def _refuse_commerce_override_in_deployed_envs(self) -> "Settings":
        # The override sends every tenant's commerce credentials to one host,
        # unchecked by the SSRF guard. It exists for fake-commerce on a laptop
        # and in CI; a deployed env carrying it (a copied .env.development) would
        # ship real Shopify / Square tokens to whatever it names.
        if self.is_deployed and self.commerce_api_base_override.strip():
            raise ValueError(
                "FEOH_COMMERCE_API_BASE_OVERRIDE is a local-dev / CI setting and must be "
                f"empty when FEOH_ENVIRONMENT is deployed ({self.environment!r})."
            )
        return self

    @model_validator(mode="after")
    def _android_release_manifest_is_this_repo(self) -> "Settings":
        # The route fetches this URL server-side, so it must never be able to
        # name another host (decisions §708).
        url = self.android_release_manifest_source
        if url and not ANDROID_RELEASE_MANIFEST_URL_PATTERN.fullmatch(url):
            raise ValueError(
                "FEOH_ANDROID_RELEASE_MANIFEST_URL must be an https .json file on "
                "raw.githubusercontent.com under jaredhoward-dev/feohledger, or empty."
            )
        return self

    @model_validator(mode="after")
    def _support_email_is_one_address(self) -> "Settings":
        # Every refusal and email that says "contact support" prints this
        # value, so a typo or a stray "Name <address>" would send people
        # nowhere. Fail at boot instead (decisions §703).
        # Imported here to keep config's import graph small; the one email
        # shape rule (`app.utils.emails`), plus no display-name or list marks.
        from app.utils.emails import looks_like_email

        value = self.support_email
        if not looks_like_email(value) or any(mark in value for mark in "<>,;:\"'"):
            raise ValueError(
                "FEOH_SUPPORT_EMAIL must be one plain email address, like support@example.com."
            )
        return self

    @model_validator(mode="after")
    def _require_captcha_in_deployed_envs(self) -> "Settings":
        # Fail fast at boot rather than silently shipping a public endpoint
        # with captcha disabled — a 'fail open' captcha is an abuse hole. Two
        # public endpoints verify it: `/signup/start` (tenant-creating, behind
        # `signup_enabled`) and `/workspace-lookup` (§518), which is served on
        # every deployment because closing signup does not stop existing users
        # forgetting their workspace. So the pair is required whenever the
        # environment is deployed, signup open or closed (decisions §553).
        if self.is_deployed and not self.hcaptcha_secret.strip():
            raise ValueError(
                "FEOH_HCAPTCHA_SECRET must be set when FEOH_ENVIRONMENT is a deployed "
                f"environment ({self.environment!r}); refusing to boot with captcha "
                "verification disabled on the public workspace-lookup (and, while "
                "FEOH_SIGNUP_ENABLED is on, signup) endpoints."
            )
        # The other half of the pair. With the secret set the server verifies
        # every request, but the browser only renders the widget when
        # /api/public-config hands it a site key — so a missing key is a
        # lookup (and signup) form whose every submit fails the captcha (#575:
        # the post-deploy smoke check asserts the same thing from outside).
        if self.is_deployed and not self.hcaptcha_sitekey.strip():
            raise ValueError(
                "FEOH_HCAPTCHA_SITEKEY must be set when FEOH_ENVIRONMENT is a deployed "
                f"environment ({self.environment!r}); without it /find-workspace (and "
                "/signup) render no captcha and every request is refused."
            )
        return self

    @model_validator(mode="after")
    def _refuse_sdk_ambient_env_in_deployed_envs(self) -> "Settings":
        """The Anthropic SDK reads its own environment; a server sets none of it.

        A stray `ANTHROPIC_BASE_URL` would post a BYOK org's key to another host,
        `ANTHROPIC_CUSTOM_HEADERS` adds headers to every request, `ANTHROPIC_LOG`
        logs every request body, and an ambient key would be a second, unscoped
        credential beside `FEOH_ANTHROPIC_API_KEY`. Every Claude setting here is
        a `FEOH_` one, read only by `services/claude_client.py` (decisions §638).
        """
        if not self.is_deployed:
            return self
        stray = sorted(name for name in _SDK_AMBIENT_ENV if os.environ.get(name, "").strip())
        if stray:
            raise ValueError(
                f"{', '.join(stray)} must not be set in a deployed environment: the "
                "Anthropic SDK reads them directly and they would bypass "
                "services/claude_client.py (decisions §638). Use FEOH_ANTHROPIC_API_KEY."
            )
        return self

    @model_validator(mode="after")
    def _refuse_console_email_in_deployed_envs(self) -> "Settings":
        # The console adapter writes each email's full text to the log, which is
        # what makes it useful on a laptop: the welcome email's temporary
        # password, a reset link, a sign-in code are all read from there. In a
        # deployed env the same log line hands every one of those to anyone who
        # can read the logs, and the email never reaches its recipient. SES in
        # its sandbox still delivers to verified addresses, so no deployed stage
        # needs `console`.
        if self.is_deployed and self.email_provider.strip().lower() == "console":
            raise ValueError(
                "FEOH_EMAIL_PROVIDER is 'console' (the default) in a deployed environment "
                f"({self.environment!r}); it would log every temporary password, reset "
                "link and sign-in code instead of sending them. Set FEOH_EMAIL_PROVIDER=ses "
                "(or smtp)."
            )
        return self

    @model_validator(mode="after")
    def _require_real_secret_key_in_deployed_envs(self) -> "Settings":
        # The JWT signing key is the root of the whole auth system. The default
        # `change-me-in-production` is in the public repo, so a deployed instance
        # that never set FEOH_SECRET_KEY would let anyone forge a token for any
        # user/org with HS256 + the known string. Refuse to boot rather than ship
        # that silently (mirrors the captcha guard above). A too-short key is
        # likewise rejected — HS256 wants at least 256 bits of entropy.
        if self.is_deployed and (
            self.secret_key == "change-me-in-production" or len(self.secret_key) < 32
        ):
            raise ValueError(
                "FEOH_SECRET_KEY must be set to a cryptographically random value of "
                f"at least 32 chars when FEOH_ENVIRONMENT is deployed ({self.environment!r}); "
                "refusing to boot with the default / weak JWT signing key."
            )
        return self

    @model_validator(mode="after")
    def _require_payee_fingerprint_key_in_deployed_envs(self) -> "Settings":
        # Without the key every payment records no bank fingerprint and every
        # void of one raises a payee-change fraud flag a person must clear, so
        # a deploy that forgot it would bury real flags in false ones. Refuse to
        # boot instead. The committed dev value and the JWT key are refused too:
        # the first is public, and the second rotates every 90 days, which is
        # exactly what this key exists to be independent of.
        if not self.is_deployed:
            return self
        key = self.payee_fingerprint_key.strip()
        if len(key) < 32 or key == _DEV_PAYEE_FINGERPRINT_KEY or key == self.secret_key.strip():
            raise ValueError(
                "FEOH_PAYEE_FINGERPRINT_KEY must be set to its own cryptographically random "
                "value of at least 32 chars (not FEOH_SECRET_KEY, not the committed dev value) "
                f"when FEOH_ENVIRONMENT is deployed ({self.environment!r}); refusing to boot "
                "with payee bank fingerprints off."
            )
        return self

    @model_validator(mode="after")
    def _require_credential_kms_key_in_deployed_envs(self) -> "Settings":
        # Without a KMS key id, tenant provider credentials would be sealed under
        # a key derived from FEOH_SECRET_KEY — a dev convenience, not a control,
        # and one that would tie every stored ERP / payment / card secret to the
        # JWT key's rotation. Refuse to boot rather than fall back to it.
        if self.is_deployed and not self.credential_kms_key_id.strip():
            raise ValueError(
                "FEOH_CREDENTIAL_KMS_KEY_ID must be set when FEOH_ENVIRONMENT is deployed "
                f"({self.environment!r}); refusing to boot with tenant provider credentials "
                "sealed under the local development key."
            )
        return self

    @model_validator(mode="after")
    def _refuse_weak_ses_events_secret_in_deployed_envs(self) -> "Settings":
        # The header value is all that authenticates a delivery (there is no
        # body signature), on a public route. Empty is off, not weak.
        if self.is_deployed and self.ses_events_secret and len(self.ses_events_secret) < 32:
            raise ValueError(
                "FEOH_SES_EVENTS_SECRET must be a cryptographically random value of at least "
                "32 characters, or empty to leave SES bounce and complaint events off."
            )
        return self

    @model_validator(mode="after")
    def _require_live_card_rails_in_deployed_envs(self) -> "Settings":
        # A deployed env that ships real platform card credentials but leaves the
        # sandbox flag True routes every live call to the provider's sandbox host:
        # cards "issue" fine but vendors can't charge them — revenue lost silently
        # with no error. `*_sandbox` defaults to True, so this is the easy miss.
        # Refuse to boot rather than ship a card program pointed at the void.
        if not self.is_deployed:
            return self
        if self.lithic_api_key and self.lithic_sandbox:
            raise ValueError(
                "FEOH_LITHIC_SANDBOX must be false when FEOH_LITHIC_API_KEY is set in a "
                f"deployed environment ({self.environment!r}); refusing to boot a live "
                "card program pointed at the Lithic sandbox host."
            )
        if (self.nium_client_id or self.nium_client_secret) and self.nium_sandbox:
            raise ValueError(
                "FEOH_NIUM_SANDBOX must be false when Nium credentials are set in a "
                f"deployed environment ({self.environment!r}); refusing to boot a live "
                "card program pointed at the Nium sandbox host."
            )
        return self

    @model_validator(mode="after")
    def _require_subprocessor_notices_in_deployed_envs(self) -> "Settings":
        # The published DPA (§ 8) and /legal/sub-processors say every change-log
        # entry that needs the 30-day notice is EMAILED to each customer's
        # administrators; this sweep is the only thing that sends it. Off in a
        # deployment, the contract describes a mechanism that is not running and
        # nothing anywhere says so. Off by default so local dev / tests / CI never
        # send one (decisions §321).
        if self.is_deployed and not self.subprocessor_notices_enabled:
            raise ValueError(
                "FEOH_SUBPROCESSOR_NOTICES_ENABLED must be true when FEOH_ENVIRONMENT is "
                f"deployed ({self.environment!r}); the published DPA says sub-processor "
                "change notices are emailed to every customer's administrators, and this "
                "sweep is what sends them."
            )
        return self

    @model_validator(mode="after")
    def _require_trusted_proxy_decision_in_deployed_envs(self) -> "Settings":
        # Empty FEOH_TRUSTED_PROXY_CIDRS behind a proxy collapses every caller
        # into the proxy's address, so every per-IP limit (login, signup,
        # workspace lookup, the ERP webhook unseal budget) becomes one global
        # bucket. A deployed env must therefore name its proxy's network, or
        # say explicitly that it has none (`none`: no proxy, key on the socket
        # peer). Empty is never read as either (decisions §553).
        if not self.is_deployed:
            return self
        raw = self.trusted_proxy_cidrs.strip()
        if not raw:
            raise ValueError(
                "FEOH_TRUSTED_PROXY_CIDRS must be set when FEOH_ENVIRONMENT is a deployed "
                f"environment ({self.environment!r}): name the reverse proxy / load "
                "balancer network whose X-Forwarded-For is trusted (e.g. the compose "
                "subnet 172.28.0.0/16), or set it to 'none' if clients connect to the "
                "API directly. Empty would collapse every client behind a proxy into one "
                "rate-limit bucket."
            )
        return self

    @model_validator(mode="after")
    def _validate_trusted_proxy_cidrs(self) -> "Settings":
        # Every environment: a typo'd CIDR is never intended, and silently
        # skipping it (as the resolver once did) leaves the deployment trusting
        # less than its operator believes — the same global-bucket failure as
        # empty. `none` is the explicit "no proxy" value and stands alone.
        raw = self.trusted_proxy_cidrs.strip()
        if not raw:
            return self
        if raw.lower() == TRUSTED_PROXY_NONE:
            return self
        entries = [e.strip() for e in raw.split(",") if e.strip()]
        if not entries:
            # "," alone would trust nothing, exactly as empty does — refused
            # rather than read as a decision.
            raise ValueError(
                "FEOH_TRUSTED_PROXY_CIDRS names no CIDR; set the proxy network(s) or 'none'."
            )
        for entry in entries:
            if entry.lower() == TRUSTED_PROXY_NONE:
                raise ValueError(
                    "FEOH_TRUSTED_PROXY_CIDRS: 'none' means no proxy and cannot be "
                    "combined with CIDRs."
                )
            try:
                ipaddress.ip_network(entry, strict=False)
            except ValueError:
                raise ValueError(
                    f"FEOH_TRUSTED_PROXY_CIDRS entry {entry!r} is not a CIDR or address "
                    "(comma-separated, e.g. '172.28.0.0/16,10.0.0.0/8', or 'none')."
                ) from None
        return self


settings = Settings()
