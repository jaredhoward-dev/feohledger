#!/usr/bin/env bash
# The ECS release's extraction smoke (docs/decisions.md §699, §958): a
# synthetic invoice through real AI extraction, in BOTH places a deployed read
# can run, so a release whose real extraction is broken fails the day it ships.
# Run by .github/workflows/aws-deploy.yml at the end of its `lambdas` job, after
# the service rolled and the workers moved to the new image. Not run on the VM:
# there deploy/deploy.sh runs the same script in the live API container.
#
#   1. The API's environment: backend/scripts/smoke_extraction.py as a one-off
#      Fargate task on the task definition this release registered (same image,
#      env and secrets as the service), as the migration step runs
#      scripts/deploy_migrate.sh. Its exit code decides; its output is in the
#      task's CloudWatch log stream, printed here when the deploy role can read it.
#   2. The extraction Lambda's environment: with FEOH_EXTRACTION_MODE=lambda an
#      upload is read there, under that function's own env and image, which
#      step 1 does not prove. Invoked directly with the smoke payload
#      (app.services.extraction_lambda.SMOKE_EVENT): the same script, the same
#      two fixtures, no tenant touched, nothing written. `passed` decides.
#
# Both always run, and each failure is reported, then the script exits 1.
# A failure rolls nothing back: the release is deployed and serving.
#
#   CLUSTER=<ecs cluster> TASK_DEF_ARN=<arn> CONTAINER=<app container> \
#   SUBNETS=<a,b> SECURITY_GROUPS=<sg> EXTRACTION_FUNCTION=<lambda name> \
#     deploy/aws-extraction-smoke.sh
#
# Every value is a name or an id, none secret. The output is a public run log:
# the smoke script scrubs its own lines (no key, UUIDs masked; the inputs are
# synthetic), and nothing here prints a task or function environment.
set -euo pipefail

die() {
	echo "::error::aws-extraction-smoke: $*" >&2
	exit 1
}

for name in CLUSTER TASK_DEF_ARN CONTAINER SUBNETS SECURITY_GROUPS EXTRACTION_FUNCTION; do
	[ -n "${!name:-}" ] || die "${name} is not set (docs/production-deployment.md § CI/CD: gated AWS deploy)"
done

# The payload the extraction Lambda answers with the smoke instead of an SQS
# batch. Pinned beside SMOKE_EVENT by backend/tests/test_aws_extraction_smoke.py.
SMOKE_PAYLOAD='{"feohledger_smoke":"extraction"}'

failures=()

# ── 1. The API's task definition, as a one-off Fargate task ─────────────────
echo "==> extraction smoke in a one-off Fargate task on ${TASK_DEF_ARN##*/}"
overrides=$(jq -cn --arg name "$CONTAINER" \
	'{containerOverrides: [{name: $name, command: ["python", "scripts/smoke_extraction.py"]}]}')
task_arn=$(aws ecs run-task \
	--cluster "$CLUSTER" \
	--task-definition "$TASK_DEF_ARN" \
	--launch-type FARGATE \
	--network-configuration "awsvpcConfiguration={subnets=[${SUBNETS}],securityGroups=[${SECURITY_GROUPS}],assignPublicIp=DISABLED}" \
	--overrides "$overrides" \
	--query 'tasks[0].taskArn' --output text) || task_arn=""
if [ -z "$task_arn" ] || [ "$task_arn" = "None" ]; then
	failures+=("the Fargate task did not start (aws ecs run-task failed or returned no task)")
else
	echo "Smoke task: ${task_arn##*/}"
	# A waiter timeout is not a pass: the exit code below reads None.
	aws ecs wait tasks-stopped --cluster "$CLUSTER" --tasks "$task_arn" ||
		echo "aws ecs wait tasks-stopped gave up on the smoke task" >&2
	exit_code=$(aws ecs describe-tasks --cluster "$CLUSTER" --tasks "$task_arn" \
		--query "tasks[0].containers[?name=='${CONTAINER}'].exitCode | [0]" --output text || echo unknown)
	# The task's own output, from the awslogs stream the task definition names.
	# Best effort: a deploy role without logs:GetLogEvents still gets the verdict.
	log_opts=$(aws ecs describe-task-definition --task-definition "$TASK_DEF_ARN" \
		--query "taskDefinition.containerDefinitions[?name=='${CONTAINER}'].logConfiguration.options | [0]" \
		--output json 2>/dev/null || echo null)
	group=$(jq -r '.["awslogs-group"] // empty' <<<"$log_opts" 2>/dev/null || true)
	prefix=$(jq -r '.["awslogs-stream-prefix"] // empty' <<<"$log_opts" 2>/dev/null || true)
	if [ -n "$group" ] && [ -n "$prefix" ]; then
		stream="${prefix}/${CONTAINER}/${task_arn##*/}"
		if ! aws logs get-log-events --log-group-name "$group" --log-stream-name "$stream" \
			--start-from-head --query 'events[].message' --output text 2>/dev/null | tr '\t' '\n'; then
			echo "(the task's output is in CloudWatch: log group ${group}, stream ${stream})"
		fi
	fi
	echo "Smoke task container exit code: ${exit_code}"
	if [ "$exit_code" != "0" ]; then
		failures+=("the API task definition's real AI extraction failed (container exit ${exit_code})")
	fi
fi

# ── 2. The extraction Lambda, in its own environment ────────────────────────
echo "==> extraction smoke in the extraction Lambda (${EXTRACTION_FUNCTION})"
response=$(mktemp)
trap 'rm -f "$response"' EXIT
# Two real reads can outlast the CLI's 60 s default read timeout.
if ! function_error=$(aws lambda invoke \
	--function-name "$EXTRACTION_FUNCTION" \
	--cli-binary-format raw-in-base64-out \
	--cli-read-timeout 900 \
	--payload "$SMOKE_PAYLOAD" \
	--query 'FunctionError' --output text \
	"$response"); then
	failures+=("the extraction Lambda could not be invoked (aws lambda invoke failed, above)")
elif [ -n "$function_error" ] && [ "$function_error" != "None" ]; then
	# An unhandled error in the smoke path: its type and message only, no trace.
	jq -r '"  \(.errorType // "error"): \(.errorMessage // "" | tostring | .[0:500])"' "$response" 2>/dev/null || true
	failures+=("the extraction Lambda raised (${function_error}) instead of running the smoke")
else
	jq -r '.log[]? // empty' "$response" 2>/dev/null || true
	passed=$(jq -r '.passed // false' "$response" 2>/dev/null || echo false)
	if [ "$passed" != "true" ]; then
		failures+=("the extraction Lambda's real AI extraction failed (diagnosis above)")
	fi
fi

if [ "${#failures[@]}" -gt 0 ]; then
	for failure in "${failures[@]}"; do
		echo "::error::Extraction smoke: ${failure}. Nothing was rolled back; deploy/README.md § Extraction smoke." >&2
	done
	exit 1
fi
echo "extraction smoke passed in the API task definition and the extraction Lambda."
