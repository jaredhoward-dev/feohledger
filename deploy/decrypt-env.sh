#!/usr/bin/env bash
# Decrypt the VM's secrets file into deploy/.env, and check it before it
# replaces the one already there. deploy.sh runs this on every deploy; run it
# on its own to re-check the file the last deploy fetched.
#
# deploy/prod.sops.yaml is the copy of infra-secrets/feohledger/prod.sops.yaml
# that deploy.sh last fetched from S3 (lib.sh feoh_fetch_secrets) —
# flat YAML whose keys are the env var names (template:
# deploy/prod.sops.yaml.example). sops converts it to the dotenv that compose's
# env_file and the other deploy scripts read (docs/decisions.md §171).
#
# Usage: decrypt-env.sh [<file>]
#
# <file> defaults to prod.sops.yaml. deploy.sh passes the file it just fetched
# and staged beside it (lib.sh feoh_fetch_secrets), and moves that into place as
# prod.sops.yaml only once this script has accepted it — so a fetched file
# that fails here never replaces the one that worked. It must be a file name in
# deploy/, not a path.
set -euo pipefail
cd "$(dirname "$0")"

die() {
	echo "decrypt-env.sh: $*" >&2
	exit 1
}

[ $# -le 1 ] || die "usage: decrypt-env.sh [<file in deploy/>]"
SRC=${1-prod.sops.yaml}
case "$SRC" in
"" | */* | -*) die "usage: decrypt-env.sh [<file in deploy/>] — a file name in deploy/, not a path." ;;
esac

command -v sops >/dev/null || die "'sops' not installed — run deploy/bootstrap-vm.sh first."
[ -f "$SRC" ] || die "${SRC} missing — deploy.sh fetches prod.sops.yaml from the secrets bucket (deploy/README.md § Secrets; template: deploy/prod.sops.yaml.example)."

# Decrypt fresh on every run (KMS access via the instance profile) into a temp
# file, check that, and only then move it into place. `sops -d >.env` would
# truncate .env before decrypting, and moving before checking would let a bad
# edit replace a working file — either way the nightly backup.sh and
# add-tenant.sh, which read .env between deploys, would break until the next
# good run.
umask 077
trap 'rm -f .env.tmp' EXIT
sops -d --input-type yaml --output-type dotenv "$SRC" >.env.tmp

# sops emits every value unquoted, and compose's env_file parser then rewrites
# some without a word: an unquoted ` #` starts a comment (the rest of the value
# is dropped) and `$` interpolates (`x$yz` becomes `x`). A multi-line YAML value
# arrives flattened to a literal `\n`. Refuse all three, naming the key and never
# the value — this output lands in a terminal and a log.
MANGLED=$(grep -E '^[A-Za-z_][A-Za-z0-9_]*=.*([[:space:]]#|\$|\\n)' .env.tmp | cut -d= -f1 | tr '\n' ' ' || true)
[ -z "$MANGLED" ] ||
	die "compose would silently change the value of: ${MANGLED}(a ' #', a '\$' or a line break) — fix them in prod.sops.yaml."

env_value() {
	grep -E "^$1=" .env.tmp | tail -1 | cut -d= -f2- || true
}

# Everything compose interpolation / the app cannot default sensibly, plus
# the vars the app hard-refuses to boot without in a deployed env
# (FEOH_ENVIRONMENT=production arms those boot checks) and the two S3 buckets
# uploads/backups silently need.
REQUIRED_VARS=(APP_DOMAIN API_DOMAIN ACME_EMAIL AWS_REGION
	FEOH_SECRET_KEY FEOH_ENVIRONMENT FEOH_S3_BUCKET BACKUP_S3_BUCKET
	FEOH_CREDENTIAL_KMS_KEY_ID FEOH_EMAIL_PROVIDER FEOH_PAYEE_FINGERPRINT_KEY)

# ── Database mode: the same decision deploy/lib.sh makes for every script ────
# FEOH_DATABASE_URL set → an external database (RDS): it must parse under the
# contract lib.sh's pg tools rely on, and TLS must be on and verified.
# Unset → the local Postgres container, whose password compose derives the
# app's URL from — compose no longer refuses it empty itself (it interpolates
# the profiled-out service too, so `:?` would break RDS mode), so this is the
# check.
# shellcheck source=lib.sh
. ./lib.sh
DB_URL=$(env_value FEOH_DATABASE_URL)
SSLMODE=$(env_value PGSSLMODE)
# FEOH_DATABASE_IAM_AUTH (docs/decisions.md §310): spelled the way pydantic
# reads a bool, or the app refuses to boot on it.
IAM_AUTH=$(env_value FEOH_DATABASE_IAM_AUTH)
if feoh_is_true "$IAM_AUTH"; then
	IAM=1
elif [ -z "$IAM_AUTH" ] || feoh_is_false "$IAM_AUTH"; then
	IAM=0
else
	die "FEOH_DATABASE_IAM_AUTH='${IAM_AUTH}' is not a boolean the app reads — use \"true\" or \"false\"."
fi
if [ -z "$DB_URL" ]; then
	[ "$IAM" = 0 ] ||
		die "FEOH_DATABASE_IAM_AUTH is on with no FEOH_DATABASE_URL — IAM auth is for RDS; the local container signs in with POSTGRES_PASSWORD."
	REQUIRED_VARS+=(POSTGRES_PASSWORD)
	case "$SSLMODE" in
	"" | disable | allow | prefer) ;;
	*) die "PGSSLMODE='${SSLMODE}' with the local Postgres container, which serves no TLS — every connection would fail. Remove PGSSLMODE (or set FEOH_DATABASE_URL for an external database)." ;;
	esac
else
	case "$DB_URL" in
	postgresql+asyncpg://*) ;;
	*) die "FEOH_DATABASE_URL must start with postgresql+asyncpg:// (the app's driver)." ;;
	esac
	case "$DB_URL" in
	*\?*) die "FEOH_DATABASE_URL carries a query string — set TLS with PGSSLMODE instead, which the app (asyncpg) and the backup tools (libpq) both read; a URL option reaches only the app." ;;
	esac
	[[ "$DB_URL" =~ $FEOH_EXTERNAL_DB_URL_RE ]] ||
		die "FEOH_DATABASE_URL is not postgresql+asyncpg://USER[:PASSWORD]@HOST[:PORT]/DATABASE with the RDS endpoint host name (verify-full checks the certificate against it) and user/password in URL-unreserved characters or %XX escapes (openssl rand -hex 24 needs none). Its value is not printed."
	# Group 4 is the password (lib.sh). IAM auth and a password are exclusive:
	# the app refuses a password beside IAM auth at boot, and with neither
	# nothing would sign the connection in.
	if [ "$IAM" = 1 ]; then
		[ -z "${BASH_REMATCH[4]}" ] ||
			die "FEOH_DATABASE_IAM_AUTH is on but FEOH_DATABASE_URL carries a password — the IAM form is postgresql+asyncpg://feoh_app@HOST:5432/feohledger. Its value is not printed."
		[ "$SSLMODE" = verify-full ] ||
			die "PGSSLMODE must be verify-full with FEOH_DATABASE_IAM_AUTH on (got '${SSLMODE}') — the auth token is a bearer credential, sent only to a verified server; the app refuses anything else at boot."
	else
		[ -n "${BASH_REMATCH[4]}" ] ||
			die "FEOH_DATABASE_URL has no password and FEOH_DATABASE_IAM_AUTH is not \"true\" — set FEOH_DATABASE_IAM_AUTH: \"true\" for the IAM-authenticated app role, or put the (break-glass) master password back."
	fi
	case "$SSLMODE" in
	verify-full) ;;
	verify-ca | require)
		echo "WARN: PGSSLMODE=${SSLMODE} encrypts and checks the CA chain but not the hostname; verify-full is the documented setting for RDS." >&2 ;;
	"") die "PGSSLMODE is required with an external database (FEOH_DATABASE_URL set) — use verify-full (RDS enforces TLS with rds.force_ssl=1; anything weaker than require is refused here)." ;;
	*) die "PGSSLMODE='${SSLMODE}' would allow an unencrypted or unverified connection to the external database — use verify-full." ;;
	esac
fi
# The hCaptcha pair is one of those boot checks on every deployment (config.py
# _require_captcha_in_deployed_envs, docs/decisions.md §553): the public
# /api/workspace-lookup verifies it whether self-service signup is open or not,
# and the site key is what renders the widget — without it every lookup (and
# signup) fails the captcha. smoke.sh asks public-config for the key after the
# deploy.
REQUIRED_VARS+=(FEOH_HCAPTCHA_SECRET FEOH_HCAPTCHA_SITEKEY)
MISSING=""
for var in "${REQUIRED_VARS[@]}"; do
	grep -Eq "^${var}=.+" .env.tmp || MISSING="$MISSING $var"
done
[ -z "$MISSING" ] || die "required var(s) missing/empty in prod.sops.yaml:$MISSING (contract: deploy/prod.sops.yaml.example)"

# The app refuses to boot on a weak JWT key (config.py
# _require_real_secret_key_in_deployed_envs: not the default, >= 32 chars).
# The presence loop above passes any non-empty value, so a short key would
# survive and only surface ~5 minutes into a deploy as an `up -d --wait`
# healthcheck timeout, after the frontend build, image build, and migrations
# have all run. Mirror the boot rule here so it fails in the first second.
SECRET_KEY_VALUE=$(grep -E '^FEOH_SECRET_KEY=' .env.tmp | tail -1 | cut -d= -f2- || true)
case "$SECRET_KEY_VALUE" in
change-me-in-production)
	die "FEOH_SECRET_KEY is still the public default — generate one with 'openssl rand -hex 32'." ;;
esac
[ "${#SECRET_KEY_VALUE}" -ge 32 ] ||
	die "FEOH_SECRET_KEY is ${#SECRET_KEY_VALUE} chars; the app refuses to boot below 32 (openssl rand -hex 32)."

# The payee bank-fingerprint key (config.py
# _require_payee_fingerprint_key_in_deployed_envs, decisions §383): the app
# refuses to boot below 32 chars, on the committed dev value, or on the JWT
# key's own value, which rotates every 90 days and is what this key exists to be
# independent of. Mirrored here so the deploy stops in its first second.
FINGERPRINT_KEY_VALUE=$(env_value FEOH_PAYEE_FINGERPRINT_KEY)
[ "${#FINGERPRINT_KEY_VALUE}" -ge 32 ] ||
	die "FEOH_PAYEE_FINGERPRINT_KEY is ${#FINGERPRINT_KEY_VALUE} chars; the app refuses to boot below 32 (openssl rand -hex 32)."
[ "$FINGERPRINT_KEY_VALUE" != dev-payee-fingerprint-key-not-a-secret ] ||
	die "FEOH_PAYEE_FINGERPRINT_KEY is the committed development value — generate one with 'openssl rand -hex 32'."
[ "$FINGERPRINT_KEY_VALUE" != "$SECRET_KEY_VALUE" ] ||
	die "FEOH_PAYEE_FINGERPRINT_KEY equals FEOH_SECRET_KEY — it must be its own key, or every JWT rotation flags old voids (docs/secrets-rotation.md)."

# The app refuses to boot with the console email adapter in a deployed env
# (config.py _refuse_console_email_in_deployed_envs): it logs every
# set-password link, reset link and sign-in code instead of sending them. The presence
# loop above already refuses the var unset (the app's default is console).
EMAIL_PROVIDER_VALUE=$(grep -E '^FEOH_EMAIL_PROVIDER=' .env.tmp | tail -1 | cut -d= -f2- | tr '[:upper:]' '[:lower:]' | tr -d '[:space:]' || true)
[ "$EMAIL_PROVIDER_VALUE" != console ] ||
	die "FEOH_EMAIL_PROVIDER=console would log every set-password link, reset link and sign-in code instead of sending them — set it to ses."

# Invoice extraction is the one adapter with no mock fallback in a deployed env
# (services/extraction.py resolve_platform_provider): with neither var set,
# every upload's extraction fails. Keying invoices in by hand is a legitimate
# choice, so this warns rather than refuses — deploy/prod.sops.yaml.example
# § Invoice extraction.
# Claude Platform on AWS (FEOH_ANTHROPIC_AWS_WORKSPACE_ID, decisions §638) is
# the platform credential once the workspace exists; the stored key is the
# pre-switch path, and config.py refuses the two together.
if ! grep -Eq '^(FEOH_ANTHROPIC_AWS_WORKSPACE_ID|FEOH_ANTHROPIC_API_KEY|FEOH_EXTRACTION_PROVIDER)=.+' .env.tmp; then
	echo "WARN: none of FEOH_ANTHROPIC_AWS_WORKSPACE_ID, FEOH_ANTHROPIC_API_KEY or FEOH_EXTRACTION_PROVIDER is set — every invoice upload's extraction will fail (manual entry only). See deploy/prod.sops.yaml.example § Invoice extraction." >&2
fi

# The published DPA (§ 8) says sub-processor change notices are emailed to
# every customer's administrators; FEOH_SUBPROCESSOR_NOTICES_ENABLED runs the
# sweep that sends them (docs/decisions.md §321). It is off by default for
# local dev, and the app refuses to boot a deployed env with it off
# (config.py _require_subprocessor_notices_in_deployed_envs) — refused here
# too, so the deploy stops before compose restarts the API into a boot loop.
feoh_is_true "$(env_value FEOH_SUBPROCESSOR_NOTICES_ENABLED)" ||
	die "FEOH_SUBPROCESSOR_NOTICES_ENABLED must be true — the published DPA says sub-processor change notices are emailed to customers, and the app refuses to boot a deployed env without the sweep that sends them. See deploy/prod.sops.yaml.example § Sub-processor change notices."

mv .env.tmp .env
echo "decrypt-env.sh: deploy/.env written and checked."
