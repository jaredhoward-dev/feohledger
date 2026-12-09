#!/usr/bin/env bash
# Deploy / update the minimal single-VM stack (docs/minimal-deployment.md).
# Run ON the VM from anywhere: preflight → pull main (or check out a release's
# commit, --ref) → hand over to the deploy.sh just checked out → decrypt
# secrets → build the backend → run migrations BEFORE the new code serves
# traffic (control plane + every tenant DB — same ordering contract as the
# future ECS pipeline) → bring up the services beside the api and reload
# Caddy → roll the api with no downtime (the new container beside the old,
# its healthcheck, Caddy switched, the old one stopped gracefully; lib.sh
# feoh_roll_api, docs/decisions.md §710) → smoke-check the API through this
# VM's own Caddy → read a synthetic invoice through the live container's real
# AI extraction.
#
# The VM builds and serves no SPA (docs/decisions.md §364). The release
# workflow builds it in CI and publishes it to S3 + CloudFront after this
# script succeeds (.github/workflows/vm-deploy.yml, deploy/publish-frontend.sh).
#
# Usage: deploy.sh [--no-pull | --ref <sha>] [--backend-only] [--allow-secrets-rollback]
#                  [--skip-extraction-smoke]
#
# --ref <sha> deploys exactly that commit, which must be on origin/main — what a
# published release runs over SSM (.github/workflows/vm-deploy.yml,
# infra/deploy.tf). Without it, main's tip. --backend-only is what every deploy
# is now; it is still accepted, and handed on when the script re-runs itself,
# so a rollback to an older commit keeps the meaning it had there.
#
# Secrets come from S3 on every run (lib.sh feoh_fetch_secrets, docs/decisions.md
# §591): the ciphertext infra-secrets' CI uploaded is fetched under the deploy
# lock before it is decrypted. --allow-secrets-rollback accepts a file OLDER than
# the one last applied, which is otherwise refused as a possible replay.
#
# The last step reads a synthetic invoice through the live API container's real
# AI extraction (backend/scripts/smoke_extraction.py, docs/decisions.md §699).
# Its failure rolls nothing back: by then the release is migrated and serving.
# It exits EXIT_EXTRACTION_SMOKE (3) instead of 1, so the release workflow can
# tell "deployed, but extraction is broken" from "not deployed", publish the
# SPA, and still fail the run. --skip-extraction-smoke is for an emergency
# only (the provider is down and a fix must ship): it is said loudly in the log.
set -euo pipefail
cd "$(dirname "$0")"
REPO_ROOT=$(cd .. && pwd)

# shellcheck source=lib.sh
. ./lib.sh

die() {
	echo "deploy.sh: $*" >&2
	exit 1
}

USAGE="usage: deploy.sh [--no-pull | --ref <sha>] [--backend-only] [--allow-secrets-rollback] [--skip-extraction-smoke]"
DO_PULL=1 REF="" ALLOW_SECRETS_ROLLBACK=0 SKIP_EXTRACTION_SMOKE=0
# Read by .github/workflows/vm-deploy.yml together with the marker line below.
EXIT_EXTRACTION_SMOKE=3
EXTRACTION_SMOKE_MARKER="FEOH-EXTRACTION-SMOKE-FAILED"
SCOPE=() # the flags handed on unchanged when the script re-runs itself
while [ $# -gt 0 ]; do
	case "$1" in
	--no-pull) DO_PULL=0 ;;
	--ref)
		[ $# -ge 2 ] || die "$USAGE"
		REF=$2
		shift
		;;
	--ref=*) REF=${1#--ref=} ;;
	--backend-only) SCOPE+=("$1") ;;
	--allow-secrets-rollback)
		ALLOW_SECRETS_ROLLBACK=1
		SCOPE+=("$1")
		;;
	--skip-extraction-smoke)
		SKIP_EXTRACTION_SMOKE=1
		SCOPE+=("$1")
		;;
	--frontend-only)
		die "--frontend-only: the VM no longer builds or serves the SPA (docs/decisions.md §364). It ships to S3 + CloudFront from the release workflow; to publish one by hand, see deploy/README.md § The SPA on S3 + CloudFront."
		;;
	*) die "$USAGE" ;;
	esac
	shift
done
[ "$DO_PULL" = 1 ] || [ -z "$REF" ] ||
	die "--ref and --no-pull contradict each other: --ref checks a commit out. $USAGE"

# ── Preflight — fail with a clear message before doing any work ──────────────
for cmd in docker sops git flock curl python3 aws; do
	command -v "$cmd" >/dev/null || die "'$cmd' not installed — run deploy/bootstrap-vm.sh first."
done
docker compose version >/dev/null 2>&1 || die "docker compose plugin missing — run deploy/bootstrap-vm.sh first."
# CI renders compose.prod.yml with the compose bootstrap-vm.sh pins (#575), so
# any other version runs this deploy untested — #569 was a warning only the
# VM's compose printed. Said loudly, not refused: re-running bootstrap is the
# fix, and it should not have to wait for a deploy that is already underway.
COMPOSE_PIN=$(feoh_compose_pin bootstrap-vm.sh) || die "bootstrap-vm.sh has no usable COMPOSE_VERSION pin."
COMPOSE_RUNNING="v$(docker compose version --short 2>/dev/null | sed 's/^v//')"
[ "$COMPOSE_RUNNING" = "$COMPOSE_PIN" ] ||
	echo "WARN: docker compose here is ${COMPOSE_RUNNING}, but bootstrap-vm.sh pins ${COMPOSE_PIN} — the version CI checks deploy/ with. Re-run ./bootstrap-vm.sh to converge." >&2
docker info >/dev/null 2>&1 || die "cannot talk to the docker daemon — is it running, and are you in the docker group? (log out/in after bootstrap-vm.sh)"

# One deploy at a time on this VM: a release deploy over SSM and a manual run
# from a Session Manager shell would otherwise build and migrate over each
# other. The lock is held by the open descriptor, so it survives the re-exec
# below; the variable tells the re-run script it already holds it.
if [ -z "${FEOH_DEPLOY_LOCK_HELD:-}" ]; then
	exec 9>.deploy.lock
	flock -n 9 || die "another deploy is already running on this VM (deploy/.deploy.lock)."
	export FEOH_DEPLOY_LOCK_HELD=1
fi

if [ "$DO_PULL" = 1 ]; then
	feoh_sync_source "$REPO_ROOT" "$REF" || die "could not bring the checkout to the commit to deploy."
	# Bash is still running the deploy.sh that was on disk before the checkout.
	# Hand over to the one just checked out, so a release that changes the
	# deploy steps is deployed BY those steps rather than its predecessor's.
	exec ./deploy.sh --no-pull ${SCOPE[@]+"${SCOPE[@]}"}
fi

# Secrets: fetch the current ciphertext from S3 and STAGE it (lib.sh
# feoh_fetch_secrets — a failed or refused fetch stops here with the old file
# and .env untouched), decrypt the staged file to .env and check it before it
# replaces the current one (decrypt-env.sh — also runnable on its own, on
# prod.sops.yaml), and only then move it into place as prod.sops.yaml and raise
# the replay floor (feoh_commit_secrets). A staged file decrypt-env.sh refuses —
# a MAC that fails, a missing var — is deleted on exit, so the VM keeps the
# last file that worked. Everything this script writes from here on is
# owner-only.
umask 077
trap feoh_discard_staged_secrets EXIT
feoh_fetch_secrets "$ALLOW_SECRETS_ROLLBACK" || die "secrets fetch failed (above) — nothing was deployed."
./decrypt-env.sh "${FEOH_SECRETS_STAGED:-$FEOH_SECRETS_KEY}" ||
	die "decrypt-env.sh refused the secrets file (above) — prod.sops.yaml, .env and the replay floor are unchanged; nothing was deployed."
feoh_commit_secrets || die "could not move the accepted secrets file into place or record it in deploy/.secrets-applied."

# Local Postgres container or external database (RDS)? Decided once, from the
# .env just written (deploy/lib.sh) — it picks the compose profile below.
feoh_load_db_mode || die "could not determine the database mode from deploy/.env."
echo "==> database: ${DB_MODE}"

# Per-VM vanity host list for Caddy (gitignored) — seed from the example so
# the Caddyfile's `import tenants.caddy` always resolves. Then take out any
# platform host block an older add-tenant.sh wrote: CloudFront serves those
# names, and their `import spa` names a snippet the Caddyfile no longer has, so
# the Caddy the roll below recreates would refuse the whole config (lib.sh).
[ -f tenants.caddy ] || cp tenants.caddy.example tenants.caddy
# Caddy's api upstream (lib.sh feoh_roll_api): reset to the service name every
# deploy. Docker's DNS resolves it to whatever api container runs, so this is
# right whatever an interrupted roll left behind, and it exists before any
# `up` mounts it (a missing source would be created as a directory).
feoh_api_upstream "$FEOH_API_SERVICE_UPSTREAM" || die "could not write deploy/${FEOH_API_UPSTREAM_FILE}."
APP_DOMAIN=$(feoh_env APP_DOMAIN)
feoh_prune_platform_hosts "$APP_DOMAIN" || die "could not prune the platform hosts from deploy/tenants.caddy."

# ── Backend ──────────────────────────────────────────────────────────────────
echo "==> building backend image"
"${COMPOSE[@]}" build api
# Local mode starts the Postgres container here; with an external database
# there is none to start — the migration below is the first thing to reach it.
"${COMPOSE[@]}" up -d "${DB_SERVICES[@]}" redis
echo "==> running migrations (control plane + every tenant DB)"
# init_control_plane.py, then alembic upgrade head, then
# migrate_all_tenants.py — the sequence lives in that one file, which CI's
# day-one job also runs against an empty database (#575), so the rehearsal
# cannot drift from this step.
"${COMPOSE[@]}" run --rm api sh scripts/deploy_migrate.sh

# ── Roll + verify ────────────────────────────────────────────────────────────
# Everything but the api first: a no-op unless a service's own config changed
# (an image bump recreates that service). The api is never touched here.
echo "==> bringing up the services beside the api"
feoh_up_beside_api || die "the services beside the api did not come up (above); the api was not rolled."

# Pick up Caddyfile / tenants.caddy edits — a reload, or a recreate when the
# container's single-file mounts are stale (lib.sh). Before the api roll, which
# reloads Caddy through the (api) snippet's upstream file. A failure here is a
# real config error — do not suppress it.
feoh_caddy_reload || die "caddy did not take the new config — see the error above; the site may be serving the previous config."

# The api, side by side: the old container serves until the new one is healthy
# and Caddy sends it nothing more (lib.sh feoh_roll_api, docs/decisions.md §710).
# Migrations ran above while the OLD code served, so each must work with both
# releases' code (deploy/README.md § Migrations run under the old code).
echo "==> rolling the api (new container beside the old, no downtime)"
feoh_roll_api || die "the api roll failed (above, which says which container is serving)."

# Reclaim disk: every deploy leaves the previous api image dangling, and on
# a 30 GB volume months of deploys pile up until Postgres runs out of space.
# Dangling-only — tagged images and volumes are untouched. The BuildKit
# cache is capped rather than purged so rebuilds stay fast.
docker image prune -f >/dev/null ||
	echo "WARN: dangling-image prune failed (non-fatal — the deploy carries on)" >&2
docker builder prune -f --keep-storage 5g >/dev/null ||
	echo "WARN: builder-cache prune failed (non-fatal; check 'docker builder prune' flags)" >&2

# Switching a VM from the local container to RDS leaves the old container
# running: `up` never stops a service whose profile is no longer active. Say so
# rather than stop it — until the RDS cut-over is verified it is the fallback,
# and its volume is the data you migrated from.
if [ "$DB_MODE" = external ] &&
	[ -n "$(docker ps -q --filter label=com.docker.compose.project=feoh-prod --filter label=com.docker.compose.service=postgres)" ]; then
	echo "NOTE: the local postgres container is still running, but the API now uses the external database. Once the cut-over is verified: ./compose.sh --profile localdb stop postgres" >&2
fi

# What the VM served before §364, and nothing reads now. A rollback to an older
# commit builds and publishes its own release, so none of it is needed; it is
# left for the operator to delete rather than removed by a deploy.
if [ -e www ]; then
	echo "NOTE: deploy/www/ still holds SPA releases from before the VM stopped serving the SPA (docs/decisions.md §364). Once this deploy is verified: rm -rf $(pwd)/www" >&2
fi
if docker volume inspect feoh-prod_pnpm-store >/dev/null 2>&1; then
	echo "NOTE: the frontend build's pnpm cache volume is unused since the VM stopped building the SPA. Drop it once: docker volume rm feoh-prod_pnpm-store" >&2
fi

# Prove the stack actually serves, from outside the containers: the API's own
# healthcheck stays green through a Caddy that serves nothing (#579). smoke.sh
# checks api.<domain>/api/health, that /api/public-config matches deploy/.env
# (#575) and, when the VM serves one, a vanity host's TLS — the same script the
# ECS release workflow ends with. The SPA's own check runs after the publish,
# against CloudFront (deploy/smoke-frontend.sh).
./smoke.sh --vm ||
	die "post-deploy smoke check failed (above) — the stack is up but not serving as configured."

# Real AI extraction, from inside the container that is now serving, with its
# own env (the platform key never leaves it; the script prints no secret).
# Last, and checked only once the stack serves; a failure rolls nothing back
# (docs/decisions.md §699).
if [ "$SKIP_EXTRACTION_SMOKE" = 1 ]; then
	echo "WARN: extraction smoke SKIPPED (--skip-extraction-smoke): this release's real AI extraction is unverified. Run it by hand once the provider is back: deploy/compose.sh exec -T api python scripts/smoke_extraction.py" >&2
else
	echo "==> extraction smoke (a synthetic invoice through the live API's real AI extraction)"
	if ! "${COMPOSE[@]}" exec -T api python scripts/smoke_extraction.py; then
		echo "${EXTRACTION_SMOKE_MARKER}: deployed and serving, but real AI extraction failed (diagnosis above). Nothing was rolled back; deploy/README.md § Extraction smoke." >&2
		exit "$EXIT_EXTRACTION_SMOKE"
	fi
fi

echo "deploy complete — API healthcheck and smoke check passed."
