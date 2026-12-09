# shellcheck shell=bash
# The variables this file sets are its outputs, read by the sourcing script.
# shellcheck disable=SC2034
# Shared by every deploy script (sourced, never run): the ONE place the
# database mode is decided, and the compose invocation that follows from it —
# plus feoh_sync_source, deploy.sh's choice of which commit to build, and
# feoh_smoke_check, which smoke.sh runs after every deploy, and
# feoh_fetch_secrets, which brings the secrets ciphertext down from S3 (bottom).
#
#   external — the sops env sets FEOH_DATABASE_URL (the documented path:
#              Amazon RDS). The `postgres` service never starts; pg client
#              tools run in the one-shot `pgtools` service against the URL's
#              host. PGSSLMODE comes from the sops env (decrypt-env.sh refuses
#              anything weaker than `require`, and anything but `verify-full`
#              with IAM auth). Two ways to sign in (docs/decisions.md §310):
#                IAM  — FEOH_DATABASE_IAM_AUTH true and a URL with NO password
#                       (the app role, `feoh_app`). Each pg tool run gets a
#                       fresh 15-minute RDS auth token, minted here on the VM
#                       with the instance profile and passed as PGPASSWORD
#                       through the environment.
#                password — the URL carries one (the RDS master: the state
#                       before db-role-cutover.sh, and the break-glass path).
#   local    — FEOH_DATABASE_URL unset: the Postgres container under the
#              `localdb` profile, reached with `exec` exactly as before.
#
# Callers `cd` into deploy/ first, then `. ./lib.sh` and call
# `feoh_load_db_mode` once deploy/.env exists (deploy.sh: after decrypt-env.sh).
# It sets:
#   DB_MODE      external | local
#   COMPOSE      the compose command array, with `--profile localdb` in local mode
#   DB_SERVICES  the services that must be up for the API to reach its database
#                (`postgres` in local mode, nothing in external mode)
# and, in external mode, the libpq connection variables for `pgtools`
# (feoh_pg_run), plus
#   FEOH_DB_IAM    1 when the tools sign in with an IAM token, else 0
#   FEOH_PGREGION  the region the token is signed for (IAM mode only)
# decrypt-env.sh sources this file too, to validate the URL with the same
# parser the scripts use.

# The value of KEY in deploy/.env (last one wins, as for compose), or empty.
feoh_env() {
	grep -E "^$1=" .env 2>/dev/null | tail -1 | cut -d= -f2- || true
}

# The external-database URL contract, as one ERE: an asyncpg URL with a user,
# an optional password (absent exactly when FEOH_DATABASE_IAM_AUTH is on — the
# callers check which), a host name (use the RDS endpoint: verify-full checks
# the certificate against it, and an IAM token is signed for that exact name,
# so an IP or a CNAME of your own fails; IPv6 literals are not accepted at all),
# an optional port, a database, and NO query string. TLS is set by PGSSLMODE
# alone, which asyncpg (the app) and libpq (pg_dump & co.) both read; a `?ssl=`
# on the URL would reach the app but not libpq, so the two halves would
# disagree about it. User and password are URL-unreserved characters or %XX
# escapes — anything else percent-encoded (`openssl rand -hex 24` needs none).
# Groups: 1 user, 4 password (empty when absent), 6 host, 8 port, 9 database.
FEOH_EXTERNAL_DB_URL_RE='^postgresql\+asyncpg://(([A-Za-z0-9._~-]|%[0-9A-Fa-f]{2})+)(:(([A-Za-z0-9._~-]|%[0-9A-Fa-f]{2})+))?@([A-Za-z0-9.-]+)(:([0-9]+))?/([A-Za-z0-9_-]+)$'

# feoh_is_true <value> succeeds when the app would read <value> as boolean
# true (pydantic's spellings, any case). With feoh_is_false below, a value that
# is neither is an error to its caller; an unset FEOH_DATABASE_IAM_AUTH is off,
# which the callers check for themselves, since feoh_is_false refuses empty.
feoh_is_true() {
	case "$(printf '%s' "$1" | tr '[:upper:]' '[:lower:]')" in
	1 | true | t | yes | y | on) return 0 ;;
	*) return 1 ;;
	esac
}
# feoh_is_false <value> succeeds when the app would read <value> as boolean
# false: every spelling pydantic accepts, in any case. Anything else, empty
# included, is not false.
feoh_is_false() {
	[[ "$1" =~ ^([Ff][Aa][Ll][Ss][Ee]|0|[Nn][Oo]|[Oo][Ff][Ff]|[Ff]|[Nn])$ ]]
}

# feoh_signup_enabled [<dotenv>] prints `true` or `false`: whether the API
# configured by that file (default deploy/.env) serves self-service signup.
# FEOH_SIGNUP_ENABLED defaults to true (config.py), so only a false spelling
# closes it; the last line wins, as for compose. smoke.sh asks here for what
# public-config must report. (The captcha keys no longer follow it: the
# workspace lookup needs them on every deployment, docs/decisions.md §553.)
feoh_signup_enabled() {
	local value
	value=$(grep -E '^FEOH_SIGNUP_ENABLED=' "${1:-.env}" 2>/dev/null | tail -1 | cut -d= -f2- || true)
	if feoh_is_false "$value"; then echo false; else echo true; fi
}

# The first host in deploy/tenants.caddy (a `<host> {` line), or empty when the
# VM serves no vanity host. Since docs/decisions.md §364 that file lists only
# customer vanity hosts, the one kind of page this VM still issues a
# certificate for; smoke.sh checks the first one.
feoh_first_vanity_host() {
	{ sed -nE 's/^([A-Za-z0-9][A-Za-z0-9.-]*)[[:space:]]*\{[[:space:]]*$/\1/p' tenants.caddy 2>/dev/null || true; } | head -1
}

# feoh_drop_host_blocks <file> <host-ere> rewrites <file> without every site
# block whose host matches <host-ere> (anchored by the caller), from its
# `<host> {` line to the `}` that closes it, and prints each host it dropped.
# It tracks the brace rather than assuming a line count, so a hand-edited block
# with extra directives goes whole instead of leaving an orphan `}` that breaks
# the config. The file is rewritten IN PLACE, never renamed over: Caddy mounts
# it as a single file, and a bind mount keeps the inode it started with, so
# after a rename the running container would still read the old list (#579).
feoh_drop_host_blocks() {
	local file=$1 re=$2 tmp
	[ -f "$file" ] || return 0
	tmp="${file}.tmp"
	rm -f "${tmp}.dropped"
	# Through ENVIRON, not `awk -v`: -v expands backslash escapes, which would
	# turn the caller's `\.` into a bare `.` that matches any character.
	FEOH_HOST_RE="$re" FEOH_DROPPED="${tmp}.dropped" awk '
		!skipping && $0 ~ /^[^[:space:]{]+[[:space:]]*\{[[:space:]]*$/ {
			host = $0
			sub(/[[:space:]]*\{[[:space:]]*$/, "", host)
			if (host ~ ENVIRON["FEOH_HOST_RE"]) {
				skipping = 1
				print host > ENVIRON["FEOH_DROPPED"]
				next
			}
		}
		skipping && $0 ~ /^\}[[:space:]]*$/ { skipping = 0; next }
		skipping { next }
		{ print }
	' "$file" >"$tmp" || return 1
	cat "$tmp" >"$file" || return 1
	rm -f "$tmp"
	if [ -s "${tmp}.dropped" ]; then
		cat "${tmp}.dropped"
		rm -f "${tmp}.dropped"
	fi
}

# feoh_prune_platform_hosts <app-domain> takes the platform's own hosts out of
# deploy/tenants.caddy: the apex and every `<label>.<app-domain>`. Before
# docs/decisions.md §364 add-tenant.sh appended one `{ import spa }` block per
# tenant, and the Caddyfile no longer defines `spa`, so a VM's first deploy of
# this layout would otherwise hand Caddy a config it refuses. Those names now
# resolve to CloudFront, so the blocks served nothing anyway. A block left that
# still says `import spa` is a vanity host written from the old runbook, and is
# moved to `import vanity`, which serves the same page from CloudFront. Prints
# what it changed; idempotent.
feoh_prune_platform_hosts() {
	local domain=$1 escaped dropped
	[ -n "$domain" ] || {
		echo "feoh_prune_platform_hosts: no app domain given." >&2
		return 1
	}
	[ -f tenants.caddy ] || return 0
	escaped=$(printf '%s' "$domain" | sed 's/[.]/\\./g')
	dropped=$(feoh_drop_host_blocks tenants.caddy "^([A-Za-z0-9-]+\\.)*${escaped}\$") || return 1
	if [ -n "$dropped" ]; then
		echo "==> caddy: dropped platform host block(s) from tenants.caddy (CloudFront serves them, docs/decisions.md §364):"
		printf '%s\n' "$dropped" | sed 's/^/    /'
	fi
	if grep -Eq '^[[:space:]]*import[[:space:]]+spa[[:space:]]*$' tenants.caddy; then
		sed -E 's/^([[:space:]]*)import[[:space:]]+spa[[:space:]]*$/\1import vanity/' tenants.caddy >tenants.caddy.tmp || return 1
		cat tenants.caddy.tmp >tenants.caddy || return 1
		rm -f tenants.caddy.tmp
		echo "==> caddy: moved the vanity host block(s) in tenants.caddy from \`import spa\` to \`import vanity\` (the SPA is proxied from CloudFront now)."
	fi
}

# feoh_compose_pin <bootstrap-vm.sh> prints the Docker Compose release tag
# (vX.Y.Z) the VM is bootstrapped with: that file's one COMPOSE_VERSION= line.
# The one parser of the pin: deploy.sh compares the running compose with it,
# and CI installs it (scripts/install_vm_compose.sh), so CI checks deploy/ with
# the compose the VM runs (#575). Fails on no line, several, or a non-tag.
feoh_compose_pin() {
	local count pin
	count=$(grep -cE '^COMPOSE_VERSION=' "$1" 2>/dev/null || true)
	if [ "${count:-0}" != 1 ]; then
		echo "expected exactly one COMPOSE_VERSION= line in $1, found ${count:-0}." >&2
		return 1
	fi
	pin=$(sed -nE 's/^COMPOSE_VERSION=(.*)$/\1/p' "$1")
	if ! [[ "$pin" =~ ^v[0-9]+\.[0-9]+\.[0-9]+$ ]]; then
		echo "COMPOSE_VERSION in $1 is '${pin}', not a vX.Y.Z release tag." >&2
		return 1
	fi
	printf '%s\n' "$pin"
}

# An RDS IAM auth token for <host> <port> <user>, on stdout. Signed locally by
# the AWS CLI with the instance profile (bootstrap-vm.sh installs it); the VM
# role holds rds-db:connect on exactly the app role (infra/compute.tf). Valid
# for 15 minutes for NEW connections, so callers mint one per tool run. Nothing
# secret is on its argv; the token itself is the output.
feoh_iam_token() {
	aws rds generate-db-auth-token --hostname "$1" --port "$2" --username "$3" \
		--region "$FEOH_PGREGION" --output text
}

# Percent-decode (a URL-encoded password: `p%40ss` -> `p@ss`).
feoh_urldecode() {
	printf '%b' "${1//%/\\x}"
}

feoh_load_db_mode() {
	COMPOSE=(docker compose -f compose.prod.yml)
	FEOH_DB_IAM=0
	# Compose gives the shell environment precedence over .env when it
	# interpolates, so mirror that here or the scripts and compose could
	# disagree about which database the stack is on.
	local url="${FEOH_DATABASE_URL:-$(feoh_env FEOH_DATABASE_URL)}"
	if [ -z "$url" ]; then
		DB_MODE=local
		COMPOSE+=(--profile localdb)
		DB_SERVICES=(postgres)
		return 0
	fi
	DB_MODE=external
	DB_SERVICES=()
	if ! [[ "$url" =~ $FEOH_EXTERNAL_DB_URL_RE ]]; then
		echo "FEOH_DATABASE_URL does not match the external-database contract (see deploy/prod.sops.yaml.example) — run ./decrypt-env.sh for the details." >&2
		return 1
	fi
	FEOH_PGUSER=$(feoh_urldecode "${BASH_REMATCH[1]}")
	FEOH_PGHOST="${BASH_REMATCH[6]}"
	FEOH_PGPORT="${BASH_REMATCH[8]:-5432}"
	FEOH_PGDATABASE="${BASH_REMATCH[9]}"
	local password="${BASH_REMATCH[4]}"
	# Same precedence as the url above, and as compose.prod.yml passes it to the api.
	local iam="${FEOH_DATABASE_IAM_AUTH:-$(feoh_env FEOH_DATABASE_IAM_AUTH)}"
	if feoh_is_true "$iam"; then
		# Fail closed, as the app does: a password left beside IAM auth is the
		# long-lived credential the switch exists to retire.
		if [ -n "$password" ]; then
			echo "FEOH_DATABASE_IAM_AUTH is on but FEOH_DATABASE_URL carries a password — remove it (run ./decrypt-env.sh for the details)." >&2
			return 1
		fi
		FEOH_PGREGION="${AWS_REGION:-${AWS_DEFAULT_REGION:-$(feoh_env AWS_REGION)}}"
		if [ -z "$FEOH_PGREGION" ]; then
			echo "FEOH_DATABASE_IAM_AUTH is on but no AWS_REGION is set; the auth token is signed per region." >&2
			return 1
		fi
		# Checked here, not only by decrypt-env.sh at deploy time: a shell override
		# or an edited .env would otherwise send the bearer token under `prefer`.
		local sslmode="${PGSSLMODE:-$(feoh_env PGSSLMODE)}"
		if [ "$sslmode" != verify-full ]; then
			echo "FEOH_DATABASE_IAM_AUTH is on but PGSSLMODE is not verify-full — an IAM token is only ever sent to a verified server." >&2
			return 1
		fi
		FEOH_DB_IAM=1
		# Minted per tool run by feoh_pg_run, never held here.
		unset PGPASSWORD
		return 0
	fi
	if [ -z "$password" ]; then
		echo "FEOH_DATABASE_URL has no password and FEOH_DATABASE_IAM_AUTH is not on — nothing would sign the connection in (run ./decrypt-env.sh for the details)." >&2
		return 1
	fi
	FEOH_DB_IAM=0
	# Exported so `docker compose run -e PGPASSWORD` (no `=value`) hands it to
	# the container from this process's environment — never from an argv that
	# `ps` would show.
	PGPASSWORD=$(feoh_urldecode "$password")
	export PGPASSWORD
}

# Run a Postgres client tool against this VM's database, whichever mode it is
# in: `feoh_pg pg_dump -Fc -d mydb`. stdin/stdout pass through (no TTY), so it
# pipes. Local mode `exec`s into the running container as the `postgres`
# superuser over its socket (what backup.sh/restore.sh always did); external
# mode runs the one-shot `pgtools` container as the URL's user — after the
# cutover `feoh_app`, which acts as `feoh_owner` (owner of every app database,
# CREATEDB, not a superuser, not in rds_superuser); before it, or on the
# break-glass path, the RDS master (a member of rds_superuser — NOT a superuser).
feoh_pg() {
	if [ "$DB_MODE" = external ]; then
		feoh_pg_run "$@"
	else
		"${COMPOSE[@]}" exec -T postgres "$1" -U postgres "${@:2}"
	fi
}

# The external half of feoh_pg: the one-shot `pgtools` container, libpq
# connection variables from the URL (feoh_load_db_mode).
feoh_pg_run() {
	if [ "${FEOH_DB_IAM:-0}" = 1 ]; then
		# A fresh token for this run: it outlives no connection it opens, and a
		# nightly backup's many runs each get their own.
		PGPASSWORD=$(feoh_iam_token "$FEOH_PGHOST" "$FEOH_PGPORT" "$FEOH_PGUSER") || {
			echo "could not mint an RDS IAM auth token for ${FEOH_PGUSER} (aws rds generate-db-auth-token failed — instance profile, region, or the rds-db:connect grant)." >&2
			return 1
		}
		export PGPASSWORD
	fi
	"${COMPOSE[@]}" run --rm -T --no-deps \
		-e PGHOST="$FEOH_PGHOST" \
		-e PGPORT="$FEOH_PGPORT" \
		-e PGUSER="$FEOH_PGUSER" \
		-e PGPASSWORD \
		-e PGOPTIONS \
		pgtools "$@"
}

# ── Provisioning a tenant ────────────────────────────────────────────────────
#
# feoh_tenant_argv <slug> <name> <admin-email> builds the command
# that provisions a tenant inside the api container, without running it.
# add-tenant.sh execs it into the running api; CI's day-one job
# (scripts/day-one/stack.sh) execs the same array into its api container, so
# the rehearsal provisions exactly as production does (#575). It sets:
#
#   FEOH_TENANT_ARGV      the scripts/create_tenant.py command line
#
# The admin is created with NO password and emailed a single-use set-password
# link, the one "Invite User" sends (docs/decisions.md §283): the operator never
# holds the customer's credential. There is no way to print the link instead:
# this runs on the VM, often through SSM, whose output is retained.
#
# --skip-existing makes add-tenant.sh re-runnable: a second run for a tenant
# that already exists skips provisioning cleanly instead of tripping the
# deliberate duplicate-slug error.
feoh_tenant_argv() {
	local slug=$1 name=$2 email=$3
	FEOH_TENANT_ARGV=(python scripts/create_tenant.py
		--name "$name" --slug "$slug"
		--admin-email "$email"
		--skip-existing)
}

# feoh_tenant_resend_argv <slug> <admin-email> builds the command that emails
# an existing tenant's admin a fresh set-password link (add-tenant.sh
# --resend-link), for an admin whose first link never arrived. It supersedes
# every earlier link, prints only a masked address, and is refused for an admin
# who already has a password (docs/decisions.md §452 and its follow-up). Sets
# FEOH_TENANT_ARGV, like feoh_tenant_argv.
feoh_tenant_resend_argv() {
	local slug=$1 email=$2
	FEOH_TENANT_ARGV=(python scripts/create_tenant.py
		--slug "$slug" --admin-email "$email"
		--resend-link)
}

# ── Source: which commit the deploy builds ───────────────────────────────────
#
# feoh_sync_source <repo-root> [<sha>] brings the checkout to the commit to
# deploy, and always leaves it on the `main` branch:
#
#   no sha — fast-forward main to origin/main (a manual `./deploy.sh`).
#   sha    — exactly that commit (a release: .github/workflows/vm-deploy.yml
#            passes the commit the release tag points at, through deploy.sh
#            --ref). It must be a full sha and on origin/main — a release tag
#            on a branch is refused, not deployed. `main` is moved to it, so an
#            older sha is a rollback, and because that commit is an ancestor of
#            origin/main the next plain pull still fast-forwards. A modified
#            tracked file is refused: the deploy would no longer be the commit
#            it names.
#
# A sha whose compose.prod.yml bind-mounts frontend/build is refused too
# (FEOH_BUILD_MOUNT_RE, below).
FEOH_BUILD_MOUNT_RE='^[[:space:]]*-[[:space:]]*\.\./frontend/build:'

feoh_sync_source() {
	local root=$1 ref=${2:-}
	if [ -z "$ref" ]; then
		git -C "$root" pull --ff-only
		return
	fi
	if ! [[ "$ref" =~ ^[0-9a-f]{40}$ ]]; then
		echo "--ref takes a full 40-character commit sha, got '${ref}'." >&2
		return 1
	fi
	if ! git -C "$root" diff --quiet HEAD --; then
		echo "the checkout has modified tracked files; a --ref deploy would not be the commit it names. Commit or discard them first (git -C ${root} status)." >&2
		return 1
	fi
	git -C "$root" fetch --quiet origin main || return 1
	if ! git -C "$root" cat-file -e "${ref}^{commit}" 2>/dev/null; then
		echo "commit ${ref} is not in origin — was the release made from another repository?" >&2
		return 1
	fi
	if ! git -C "$root" merge-base --is-ancestor "$ref" origin/main; then
		echo "commit ${ref} is not on origin/main; only commits on main are deployed. Tag a commit on main and publish the release again." >&2
		return 1
	fi
	# A commit from before the www/ layout (docs/decisions.md §277) would be
	# deployed by its own deploy.sh and compose.prod.yml, which mount
	# ../frontend/build into Caddy — the full-site 404 outage of #579 the moment
	# its build runs. Refused before the checkout moves. Commits between §277
	# and §364 still deploy: they build the SPA on the VM again and serve it
	# beside CloudFront, which is what "roll back past §364" means.
	# Read whole, then matched: `git show | grep -q` would let grep's early exit
	# SIGPIPE git, and under pipefail that reads as "no match" — deploying the
	# very commit this exists to refuse.
	local compose
	if ! compose=$(git -C "$root" show "${ref}:deploy/compose.prod.yml" 2>/dev/null); then
		echo "commit ${ref} has no deploy/compose.prod.yml to deploy." >&2
		return 1
	fi
	if grep -Eq "$FEOH_BUILD_MOUNT_RE" <<<"$compose"; then
		echo "commit ${ref} predates the deploy/www/ SPA layout (docs/decisions.md §277): its compose file mounts frontend/build into Caddy, which serves every page as an empty 404 after a rebuild (#579). The SPA is on S3 + CloudFront now: roll it back there (deploy/README.md § The SPA on S3 + CloudFront); rolling the stack back to a pre-layout commit is not supported." >&2
		return 1
	fi
	# Explicit returns throughout: callers run this as `feoh_sync_source … || die`,
	# where errexit does not apply inside the function.
	git -C "$root" checkout --quiet -B main "$ref" || return 1
	echo "==> source: main at ${ref}"
}

# feoh_caddy_reload makes the running Caddy serve the config on disk. Caddy
# mounts Caddyfile and tenants.caddy as single files, and a single-file bind
# mount pins the inode in the same way: a file replaced by rename — every git
# checkout that changes the Caddyfile, an editor that saves by rename — leaves
# the container reading the old one, and `caddy reload` then reloads the OLD
# config and reports success. So compare what the container sees with the host
# files first: identical → a zero-downtime reload; different (or unreadable) →
# recreate the container, which re-resolves every mount. Writers still rewrite
# these files in place (feoh_drop_host_blocks and feoh_api_upstream do) so the
# reload is the usual path.
# Needs COMPOSE (feoh_load_db_mode); run from deploy/.
feoh_caddy_reload() {
	local f stale=""
	for f in Caddyfile tenants.caddy api-upstream.caddy; do
		if ! "${COMPOSE[@]}" exec -T caddy cat "/etc/caddy/$f" 2>/dev/null | cmp -s - "$f"; then
			stale=$f
			break
		fi
	done
	if [ -n "$stale" ]; then
		echo "==> caddy: the running container does not see the current ${stale} (a file replaced on the host keeps its old inode in a bind mount) — recreating caddy"
		"${COMPOSE[@]}" up -d --no-deps --force-recreate --wait caddy || return 1
	else
		"${COMPOSE[@]}" exec -T caddy caddy reload --config /etc/caddy/Caddyfile || return 1
	fi
}

# ── The api roll, without downtime (issue #855, docs/decisions.md §710) ──────
#
# `up -d` recreates a service by stopping the old container before it starts
# the new one, so every deploy used to take the API offline for the new
# container's boot (tens of seconds). feoh_roll_api starts the new container
# BESIDE the old one, waits for its own healthcheck, points Caddy at it by
# container name with a graceful reload, then stops the old one (SIGTERM, and
# compose.prod.yml's stop_grace_period for its in-flight requests and
# in-process jobs to finish), and finally points Caddy back at the service name,
# which by then resolves to the new container alone.
#
# Why name the container rather than leave Caddy on `api:8000` throughout:
# Docker's DNS answers `api` with every container of the service, so while two
# run, Caddy spreads requests over both, and the old one's listener would close
# under requests the kernel had already accepted for it. Switching by name first
# means no new request reaches the old container before it is told to stop.

# The file Caddy's (api) snippet imports inside its reverse_proxy block: one
# `to <upstream>` line. Gitignored per-VM state, mounted like tenants.caddy.
FEOH_API_UPSTREAM_FILE=api-upstream.caddy
# The steady state: the service name, which Docker's DNS resolves to whichever
# api container runs, so no container name outlives a deploy.
FEOH_API_SERVICE_UPSTREAM=api:8000

# feoh_api_upstream <host:port> writes that file. In place (`>` truncates the
# same inode), never by rename: a single-file bind mount pins the inode
# (feoh_caddy_reload above).
feoh_api_upstream() {
	printf '# Written by deploy.sh (deploy/lib.sh feoh_roll_api). Do not edit.\nto %s\n' "$1" >"$FEOH_API_UPSTREAM_FILE"
}

# feoh_up_beside_api brings up every service of the stack except the api,
# recreating one only when its own config changed (an image bump), and never
# touching the api (`--no-deps`: caddy depends on it). Needs COMPOSE.
feoh_up_beside_api() {
	local services=() others=() s out
	out=$("${COMPOSE[@]}" config --services) || return 1
	_feoh_lines "$out"
	services=(${FEOH_LINES[@]+"${FEOH_LINES[@]}"})
	for s in "${services[@]}"; do
		[ "$s" = api ] || others+=("$s")
	done
	# An empty list would make `up` mean "every service", the api included.
	if [ "${#others[@]}" -eq 0 ]; then
		echo "feoh_up_beside_api: compose lists no service besides the api (${services[*]:-none})" >&2
		return 1
	fi
	"${COMPOSE[@]}" up -d --no-deps --wait --wait-timeout "${FEOH_API_ROLL_TIMEOUT:-300}" "${others[@]}"
}

# _feoh_lines <text> sets FEOH_LINES to the non-empty lines of <text> (bash 3.2,
# which the deploy tests also run under on macOS, has neither mapfile nor namerefs).
_feoh_lines() {
	FEOH_LINES=()
	local line
	while IFS= read -r line; do
		if [ -n "$line" ]; then FEOH_LINES+=("$line"); fi
	done <<<"$1"
}

# _feoh_without <id…> -- <id…> prints each id after `--` that is not before it.
_feoh_without() {
	local skip=() id s found
	while [ $# -gt 0 ] && [ "$1" != -- ]; do
		skip+=("$1")
		shift
	done
	shift || true
	for id in "$@"; do
		found=0
		for s in ${skip[@]+"${skip[@]}"}; do
			[ "$s" = "$id" ] && found=1
		done
		[ "$found" = 1 ] || printf '%s\n' "$id"
	done
}

# feoh_roll_api replaces the running api container(s) with one built from the
# current image, with no moment where Caddy has nothing to send a request to.
# On a new container that never comes healthy (FEOH_API_ROLL_TIMEOUT seconds,
# default 300), that container is removed and the old one keeps serving.
# Needs COMPOSE and a running caddy; run from deploy/.
feoh_roll_api() {
	local timeout=${FEOH_API_ROLL_TIMEOUT:-300}
	local all=() prev=() now=() fresh=() stopped=() name out
	out=$("${COMPOSE[@]}" ps -a -q api) || return 1
	_feoh_lines "$out"
	all=(${FEOH_LINES[@]+"${FEOH_LINES[@]}"})
	out=$("${COMPOSE[@]}" ps -q api) || return 1
	_feoh_lines "$out"
	prev=(${FEOH_LINES[@]+"${FEOH_LINES[@]}"})
	# A stopped api container serves nothing. Left in place, the scale-up below
	# would count it and start IT again rather than create a container from the
	# new image.
	out=$(_feoh_without ${prev[@]+"${prev[@]}"} -- ${all[@]+"${all[@]}"})
	_feoh_lines "$out"
	stopped=(${FEOH_LINES[@]+"${FEOH_LINES[@]}"})
	if [ "${#stopped[@]}" -gt 0 ]; then
		docker rm -f "${stopped[@]}" >/dev/null || return 1
	fi

	# While the new container boots, Docker's DNS answers `api` with it too.
	# Pin Caddy to the one running container first, so no request is sent to
	# a container that has not passed its healthcheck (with several running,
	# a leftover of an interrupted roll, the service name stays).
	if [ "${#prev[@]}" -eq 1 ]; then
		name=$(docker inspect -f '{{.Name}}' "${prev[0]}") || return 1
		feoh_api_upstream "${name#/}:8000" || return 1
		feoh_caddy_reload || return 1
	fi

	echo "==> api: starting the new container beside ${#prev[@]} running one(s); waiting for its healthcheck"
	if ! "${COMPOSE[@]}" up -d --no-deps --no-recreate --scale "api=$((${#prev[@]} + 1))" \
		--wait --wait-timeout "$timeout" api; then
		out=$("${COMPOSE[@]}" ps -a -q api) || out=""
		_feoh_lines "$out"
		now=(${FEOH_LINES[@]+"${FEOH_LINES[@]}"})
		out=$(_feoh_without ${prev[@]+"${prev[@]}"} -- ${now[@]+"${now[@]}"})
		_feoh_lines "$out"
		fresh=(${FEOH_LINES[@]+"${FEOH_LINES[@]}"})
		if [ "${#fresh[@]}" -gt 0 ]; then
			echo "api: the new container did not come healthy; its last log lines:" >&2
			docker logs --tail 40 "${fresh[0]}" >&2 2>&1 || true
			docker rm -f "${fresh[@]}" >/dev/null || true
			echo "api: removed the new container." >&2
		else
			echo "api: the new container was not created (above)." >&2
		fi
		# Only the previous container is left, so the service name is it.
		feoh_api_upstream "$FEOH_API_SERVICE_UPSTREAM" && feoh_caddy_reload >/dev/null ||
			echo "api: caddy could not be pointed back at the service name; it still names the previous container, which is serving." >&2
		echo "api: the previous container is still serving." >&2
		return 1
	fi
	out=$("${COMPOSE[@]}" ps -q api) || return 1
	_feoh_lines "$out"
	now=(${FEOH_LINES[@]+"${FEOH_LINES[@]}"})
	out=$(_feoh_without ${prev[@]+"${prev[@]}"} -- ${now[@]+"${now[@]}"})
	_feoh_lines "$out"
	fresh=(${FEOH_LINES[@]+"${FEOH_LINES[@]}"})
	if [ "${#fresh[@]}" -ne 1 ]; then
		echo "api: expected exactly one new container after the scale-up, found ${#fresh[@]}: ${fresh[*]:-none}" >&2
		return 1
	fi
	name=$(docker inspect -f '{{.Name}}' "${fresh[0]}") || return 1
	name=${name#/}

	echo "==> api: switching caddy to ${name}"
	if ! feoh_api_upstream "${name}:8000" || ! feoh_caddy_reload; then
		echo "api: caddy did not switch to ${name}; both api containers are running and the previous one is still serving." >&2
		return 1
	fi

	if [ "${#prev[@]}" -gt 0 ]; then
		echo "==> api: stopping the previous container(s) gracefully: ${prev[*]}"
		# No -t: each container's own StopTimeout, compose.prod.yml's stop_grace_period.
		if ! docker stop "${prev[@]}" >/dev/null || ! docker rm "${prev[@]}" >/dev/null; then
			echo "api: ${name} is serving, but the previous container(s) could not be stopped and removed: ${prev[*]}" >&2
			return 1
		fi
	fi

	# Back to the service name, which now resolves to the new container alone.
	if ! feoh_api_upstream "$FEOH_API_SERVICE_UPSTREAM" || ! feoh_caddy_reload; then
		echo "api: ${name} is serving, but caddy still names it rather than the service; the next deploy resets it." >&2
		return 1
	fi
	echo "==> api: ${name} is serving"
}

# feoh_smoke_check <host> <path> [<body-file>] fetches https://<host><path>
# through THIS VM's Caddy — `--resolve <host>:443:127.0.0.1`, so it depends on
# neither public DNS nor the network hairpinning back to the VM's own public IP
# — under the real hostname, so SNI, the certificate and the site block are the
# ones users hit. FEOH_SMOKE_RESOLVE names that address; set it EMPTY to go
# through public DNS instead (smoke.sh does, run from outside the VM). curl
# verifies the certificate either way, so a host without a valid one fails.
# It passes on HTTP 200 with a non-empty body: the v0.1.0 outage answered 404
# with an empty one while the API healthcheck stayed green. Given a
# <body-file>, the passing body is copied there for the caller to inspect. It
# retries for a while (FEOH_SMOKE_ATTEMPTS × FEOH_SMOKE_INTERVAL seconds,
# default 20 × 3): a just-recreated Caddy may still be loading its
# certificates, and on a first deploy issuing them.
feoh_smoke_check() {
	local host=$1 path=$2 keep=${3:-} attempts=${FEOH_SMOKE_ATTEMPTS:-20} interval=${FEOH_SMOKE_INTERVAL:-3}
	local resolve=${FEOH_SMOKE_RESOLVE-127.0.0.1}
	local url="https://${host}${path}" body err code="000" i
	local via=()
	[ -z "$resolve" ] || via=(--resolve "${host}:443:${resolve}")
	body=$(mktemp) || return 1
	err=$(mktemp) || return 1
	for ((i = 1; i <= attempts; i++)); do
		# curl creates its -o file on the first byte, so an empty answer would
		# otherwise leave the previous attempt's body in place to be counted.
		: >"$body"
		code=$(curl -sS -o "$body" -w '%{http_code}' --max-time 10 \
			${via[@]+"${via[@]}"} "$url" 2>"$err") || true
		[ -n "$code" ] || code="000"
		if [ "$code" = 200 ] && [ -s "$body" ]; then
			if [ -n "$keep" ]; then cp "$body" "$keep" || return 1; fi
			rm -f "$body" "$err"
			echo "==> smoke: ${url} → 200"
			return 0
		fi
		if [ "$i" -lt "$attempts" ]; then
			sleep "$interval"
		fi
	done
	echo "smoke check failed: ${url} answered HTTP ${code} with $(wc -c <"$body" | tr -d ' ') byte(s) after ${attempts} attempt(s). $(head -c 300 "$err")" >&2
	rm -f "$body" "$err"
	return 1
}

# ── Secrets delivery (issue #735, docs/decisions.md §591) ───────────────────
#
# infra-secrets' CI uploads the sops CIPHERTEXT of feohledger/prod.sops.yaml to
# a dedicated bucket (infra/secrets_delivery.tf) on every merge to its main.
# deploy.sh fetches the current version here, under its deploy lock and before
# decrypt-env.sh, so a release (or the gated vm-deploy dispatch) always runs on
# the secrets infra-secrets' main holds — no hand-copy.
#
# The bucket name is not in this public repo: it is one line in the gitignored
# deploy/secrets-bucket (terraform output secrets_bucket), written once per VM.

FEOH_SECRETS_KEY=prod.sops.yaml
FEOH_SECRETS_BUCKET_FILE=secrets-bucket
# The sops `lastmodified` of the last file decrypt-env.sh accepted.
FEOH_SECRETS_APPLIED_FILE=.secrets-applied
# Set by feoh_fetch_secrets: the fetched file, staged beside prod.sops.yaml
# until decrypt-env.sh accepts it (feoh_commit_secrets) or the deploy stops
# (feoh_discard_staged_secrets).
FEOH_SECRETS_STAGED=""

# feoh_sops_lastmodified <file> prints the `lastmodified` of the file's
# top-level `sops:` block, or nothing when that cannot be read unambiguously.
# Metadata only: no key, no value.
#
# Why the replay guard may trust this field (docs/decisions.md §591): sops
# encrypts the file's MAC with AES-GCM using `lastmodified` — re-formatted as
# RFC 3339 — as the additional authenticated data, and `sops -d` refuses the
# file when that MAC does not decrypt ("Cannot decrypt MAC", exit
# MacMismatch). getsops/sops@5032a7184f1a, cmd/sops/common/common.go
# EncryptTree / DecryptTree; stores/stores.go parses it with time.RFC3339. So a
# file whose lastmodified was edited fails decrypt-env.sh, and the staged file
# is discarded. Two gaps that re-formatting leaves are closed here, because
# what the AAD covers is the PARSED time, not these bytes: the value must be
# exactly YYYY-MM-DDTHH:MM:SSZ (what sops writes: time.Now().UTC()), so no
# fraction or offset can change the string without changing the time; and it
# must be the one `lastmodified` in the file, a direct child of the one `sops:`
# block, in a single YAML document, so this awk and sops' YAML parser read the
# same line.
feoh_sops_lastmodified() {
	awk '
		/^(---|\.\.\.)([[:space:]]|$)/ { bad = 1 }
		/^sops:[[:space:]]*$/ { blocks++; in_sops = 1; ind = -1; next }
		in_sops && /^[^[:space:]#]/ { in_sops = 0 }
		$1 == "lastmodified:" { count++ }
		in_sops && /^[[:space:]]+[^[:space:]#]/ {
			match($0, /^[[:space:]]+/)
			if (ind < 0) ind = RLENGTH
			if (RLENGTH == ind && $1 == "lastmodified:") { v = $2; n = NF }
		}
		END {
			if (bad || blocks != 1 || count != 1 || n != 2) exit
			if (v ~ /^"[^"\047]*"$/ || v ~ /^\047[^"\047]*\047$/) v = substr(v, 2, length(v) - 2)
			if (v !~ /^[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]T[0-9][0-9]:[0-9][0-9]:[0-9][0-9]Z$/) exit
			print v
		}
	' "$1" 2>/dev/null || true
}

# feoh_aws_error_class <stderr-file> prints a coarse, fixed class for an aws CLI
# failure — the S3 error code when it is one of a known few, else a fixed word.
# Never the CLI's own text: it can carry the bucket's URL, and the deploy log is
# public (vm-deploy.yml prints its tail).
feoh_aws_error_class() {
	local code
	code=$(sed -n 's/.*An error occurred (\([A-Za-z]*\)).*/\1/p' "$1" 2>/dev/null | head -n 1)
	case "$code" in
	AccessDenied | NoSuchKey | NoSuchBucket | ExpiredToken | InvalidToken | \
		InvalidAccessKeyId | SignatureDoesNotMatch | SlowDown | InternalError | \
		ServiceUnavailable | RequestTimeout | 403 | 404)
		echo "$code"
		return 0
		;;
	esac
	if grep -q 'Unable to locate credentials' "$1" 2>/dev/null; then
		echo "no credentials"
	elif grep -qE 'Could not connect|Connect timeout|Read timeout' "$1" 2>/dev/null; then
		echo "network"
	else
		echo "unclassified"
	fi
}

# feoh_fetch_secrets [allow-rollback] fetches the bucket's current version and
# STAGES it beside deploy/prod.sops.yaml (FEOH_SECRETS_STAGED), setting
# FEOH_SECRETS_LASTMODIFIED for feoh_commit_secrets. Nothing replaces
# prod.sops.yaml here: deploy.sh hands the staged file to decrypt-env.sh, and
# only once that accepts it does feoh_commit_secrets move it into place. Any
# failure returns non-zero with the staged file removed, so the old file,
# deploy/.env and the replay floor stay as they were.
#
# It logs the S3 version id and the sops lastmodified only — the deploy log is
# public (vm-deploy.yml prints its tail), so never a key name, and never the aws
# CLI's own error text, which can carry the bucket's URL: that goes to an
# owner-only temp file, reduced to a fixed class (feoh_aws_error_class), and
# deleted.
#
# The replay guard: infra-secrets' CI holds no KMS, so it cannot forge a file
# sops accepts, but it could re-upload an older, genuine one (a revoked key
# brought back). A file whose lastmodified is older than the last one applied is
# refused unless allow-rollback is 1 (deploy.sh --allow-secrets-rollback). The
# field is authenticated by the sops MAC (feoh_sops_lastmodified above).
feoh_fetch_secrets() {
	local allow_rollback=${1:-0} bucket tmp err version new old="" rc=0 class
	FEOH_SECRETS_STAGED=""
	# A VM where delivery is not set up yet (no bucket file at all — the owner
	# steps in deploy/README.md § Secrets delivery are not done) keeps the copy
	# it already has, said plainly in the log, so merging this never stops a
	# release on infrastructure nobody has applied. Once the file exists the
	# fetch is mandatory: an empty file, a bad name or a failed fetch aborts.
	# (docs/followups.md: drop this fallback once every VM fetches.)
	if [ ! -e "$FEOH_SECRETS_BUCKET_FILE" ]; then
		echo "==> secrets: delivery is not set up on this VM (no deploy/${FEOH_SECRETS_BUCKET_FILE}); using the ${FEOH_SECRETS_KEY} already here (deploy/README.md § Secrets delivery)."
		return 0
	fi
	bucket=$(head -n 1 "$FEOH_SECRETS_BUCKET_FILE" 2>/dev/null | tr -d '[:space:]' || true)
	if [ -z "$bucket" ]; then
		echo "secrets: deploy/${FEOH_SECRETS_BUCKET_FILE} is empty — write the secrets bucket's name into it (terraform output -raw secrets_bucket; deploy/README.md § Secrets delivery)." >&2
		return 1
	fi
	[[ "$bucket" =~ ^[a-z0-9][a-z0-9.-]{1,61}[a-z0-9]$ ]] || {
		echo "secrets: deploy/${FEOH_SECRETS_BUCKET_FILE} does not hold an S3 bucket name." >&2
		return 1
	}
	tmp=$(umask 077 && mktemp "${FEOH_SECRETS_KEY}.fetch.XXXXXX") || {
		echo "secrets: could not create a temp file in deploy/." >&2
		return 1
	}
	err=$(umask 077 && mktemp "${FEOH_SECRETS_KEY}.fetch.err.XXXXXX") || {
		rm -f "$tmp"
		echo "secrets: could not create a temp file in deploy/." >&2
		return 1
	}
	version=$(aws s3api get-object --bucket "$bucket" --key "$FEOH_SECRETS_KEY" \
		--query VersionId --output text "$tmp" 2>"$err") || rc=$?
	if [ "$rc" != 0 ]; then
		class=$(feoh_aws_error_class "$err")
		rm -f "$tmp" "$err"
		echo "secrets: could not fetch the secrets ciphertext from S3 (aws exited ${rc}: ${class}) — the deploy stops here; prod.sops.yaml and .env are unchanged." >&2
		return 1
	fi
	rm -f "$err"
	if ! [[ "$version" =~ ^[A-Za-z0-9._-]+$ ]] || [ "$version" = None ] || [ "$version" = null ]; then
		rm -f "$tmp"
		echo "secrets: S3 returned no version id — is versioning on for the secrets bucket? Nothing was changed." >&2
		return 1
	fi
	if ! grep -q '^sops:' "$tmp"; then
		rm -f "$tmp"
		echo "secrets: S3 version ${version} is not sops ciphertext (no sops: block) — refused; nothing was changed." >&2
		return 1
	fi
	new=$(feoh_sops_lastmodified "$tmp")
	if [ -z "$new" ]; then
		rm -f "$tmp"
		echo "secrets: S3 version ${version} has no single readable sops lastmodified (YYYY-MM-DDTHH:MM:SSZ) — refused; nothing was changed." >&2
		return 1
	fi
	[ -f "$FEOH_SECRETS_APPLIED_FILE" ] && old=$(head -n 1 "$FEOH_SECRETS_APPLIED_FILE" | tr -d '[:space:]')
	# RFC 3339 UTC timestamps of one shape order as strings.
	if [ -n "$old" ] && [[ "$new" < "$old" ]]; then
		if [ "$allow_rollback" != 1 ]; then
			rm -f "$tmp"
			echo "secrets: S3 version ${version} was last modified ${new}, OLDER than the ${old} already applied — refused as a possible replay. If this rollback is deliberate, re-run deploy.sh --no-pull --allow-secrets-rollback from a Session Manager shell. Nothing was changed." >&2
			return 1
		fi
		echo "WARN: secrets rollback allowed: applying ${new}, older than ${old}." >&2
	fi
	echo "==> secrets: S3 version ${version}, sops lastmodified ${new} (staged; applied once decrypt-env.sh accepts it)"
	FEOH_SECRETS_STAGED=$tmp
	FEOH_SECRETS_LASTMODIFIED=$new
}

# feoh_discard_staged_secrets removes a staged file decrypt-env.sh did not
# accept (deploy.sh's EXIT trap), so the old prod.sops.yaml stays in place.
feoh_discard_staged_secrets() {
	if [ -n "${FEOH_SECRETS_STAGED:-}" ]; then
		rm -f "$FEOH_SECRETS_STAGED"
	fi
	FEOH_SECRETS_STAGED=""
}

# feoh_commit_secrets, once decrypt-env.sh has accepted the staged file, moves
# it into place as deploy/prod.sops.yaml and records its lastmodified — the
# replay guard's floor. With nothing staged (delivery not set up) it is a no-op.
feoh_commit_secrets() {
	if [ -n "${FEOH_SECRETS_STAGED:-}" ]; then
		mv -f "$FEOH_SECRETS_STAGED" "$FEOH_SECRETS_KEY" || return 1
		FEOH_SECRETS_STAGED=""
	fi
	[ -n "${FEOH_SECRETS_LASTMODIFIED:-}" ] || return 0
	printf '%s\n' "$FEOH_SECRETS_LASTMODIFIED" >"${FEOH_SECRETS_APPLIED_FILE}.tmp" &&
		mv -f "${FEOH_SECRETS_APPLIED_FILE}.tmp" "$FEOH_SECRETS_APPLIED_FILE"
}
