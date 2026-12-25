"""`deploy/aws-extraction-smoke.sh` — the ECS release's extraction smoke (§958).

`aws-deploy.yml` (disarmed) ends its `lambdas` job with it: the post-deploy
extraction smoke `deploy.sh` runs on the VM (§699), here as a one-off Fargate
task on the release's task definition AND in the extraction Lambda, whose own
env and image the API's smoke would not prove under `lambda` extraction mode.

The real script runs against an `aws` stub first on PATH that records each call
and answers the few whose output the script reads. No network, no AWS account.
The workflow half reads `aws-deploy.yml` itself, so the step cannot be dropped,
moved before the workers roll, or handed its values as `${{ }}` in `run:`.
"""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

import pytest
import yaml

from app.services import extraction_lambda

REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPT = REPO_ROOT / "deploy" / "aws-extraction-smoke.sh"
AWS_DEPLOY = REPO_ROOT / ".github" / "workflows" / "aws-deploy.yml"

TASK_ARN = "arn:aws:ecs:us-east-1:000000000000:task/prod/0123abcd"

AWS_STUB = r"""#!/usr/bin/env bash
printf '%s\x1f' "$@" >> "$STUB_DIR/aws_calls"
printf '\n' >> "$STUB_DIR/aws_calls"
case "$1 $2" in
"ecs run-task")
	[ "${RUN_TASK_EXIT:-0}" = 0 ] || exit "$RUN_TASK_EXIT"
	echo "${RUN_TASK_ARN}"
	;;
"ecs wait") exit "${WAIT_EXIT:-0}" ;;
"ecs describe-tasks") echo "${TASK_EXIT:-0}" ;;
"ecs describe-task-definition") echo '{"awslogs-group":"/ecs/api","awslogs-stream-prefix":"ecs"}' ;;
"logs get-log-events") printf 'extraction smoke: task output\tsecond line\n' ;;
"lambda invoke")
	[ "${INVOKE_EXIT:-0}" = 0 ] || exit "$INVOKE_EXIT"
	for out; do :; done
	cat "$STUB_DIR/lambda_response" > "$out"
	echo "${FUNCTION_ERROR:-None}"
	;;
esac
exit 0
"""

PASSED = {"smoke": "extraction", "passed": True, "log": ["extraction smoke passed."]}


class Smoke:
    def __init__(self, tmp_path: Path) -> None:
        self.stub_dir = tmp_path / "stub"
        self.stub_dir.mkdir()
        bin_dir = tmp_path / "bin"
        bin_dir.mkdir()
        aws = bin_dir / "aws"
        aws.write_text(AWS_STUB)
        aws.chmod(0o755)
        self.bin = bin_dir
        self.respond(PASSED)

    def respond(self, body: dict) -> None:
        (self.stub_dir / "lambda_response").write_text(json.dumps(body))

    def run(self, **env: str) -> subprocess.CompletedProcess[str]:
        base = {
            "PATH": f"{self.bin}:{os.environ.get('PATH', '/usr/bin:/bin')}",
            "STUB_DIR": str(self.stub_dir),
            "RUN_TASK_ARN": TASK_ARN,
            "CLUSTER": "prod",
            "TASK_DEF_ARN": "arn:aws:ecs:us-east-1:000000000000:task-definition/api:42",
            "CONTAINER": "api",
            "SUBNETS": "subnet-a,subnet-b",
            "SECURITY_GROUPS": "sg-a",
            "EXTRACTION_FUNCTION": "feoh-extraction",
        }
        base.update(env)
        return subprocess.run(["bash", str(SCRIPT)], capture_output=True, text=True, env=base)

    def calls(self) -> list[list[str]]:
        path = self.stub_dir / "aws_calls"
        if not path.exists():
            return []
        return [line.split("\x1f")[:-1] for line in path.read_text().splitlines() if line]

    def call(self, service: str, command: str) -> list[str]:
        (found,) = [c for c in self.calls() if c[:2] == [service, command]]
        return found


@pytest.fixture
def smoke(tmp_path: Path) -> Smoke:
    return Smoke(tmp_path)


# ── The script ───────────────────────────────────────────────────────────────


def test_passes_when_both_reads_pass(smoke: Smoke) -> None:
    result = smoke.run()
    assert result.returncode == 0, result.stdout + result.stderr
    assert "extraction smoke passed in the API task definition and the extraction Lambda" in (
        result.stdout
    )
    # The task's own output and the Lambda's log both reach the run log.
    assert "extraction smoke: task output\nsecond line" in result.stdout
    assert "extraction smoke passed." in result.stdout


def test_the_task_runs_the_smoke_script_on_the_release_task_definition(smoke: Smoke) -> None:
    smoke.run()
    run_task = smoke.call("ecs", "run-task")
    args = dict(zip(run_task[2::2], run_task[3::2], strict=False))
    assert args["--task-definition"].endswith("task-definition/api:42")
    assert args["--launch-type"] == "FARGATE"
    assert "subnets=[subnet-a,subnet-b]" in args["--network-configuration"]
    assert "assignPublicIp=DISABLED" in args["--network-configuration"]
    assert json.loads(args["--overrides"]) == {
        "containerOverrides": [
            {"name": "api", "command": ["python", "scripts/smoke_extraction.py"]}
        ]
    }
    stream = smoke.call("logs", "get-log-events")
    assert "ecs/api/0123abcd" in stream, "the awslogs stream is <prefix>/<container>/<task id>"


def test_the_lambda_gets_exactly_the_handlers_smoke_payload(smoke: Smoke) -> None:
    """The payload the script sends and the one the handler answers are the
    same object, so neither can be renamed alone."""
    smoke.run()
    invoke = smoke.call("lambda", "invoke")
    payload = invoke[invoke.index("--payload") + 1]
    assert json.loads(payload) == extraction_lambda.SMOKE_EVENT
    assert invoke[invoke.index("--function-name") + 1] == "feoh-extraction"
    assert invoke[invoke.index("--cli-binary-format") + 1] == "raw-in-base64-out"


def test_a_failed_task_fails_and_the_lambda_still_runs(smoke: Smoke) -> None:
    result = smoke.run(TASK_EXIT="1")
    assert result.returncode == 1
    assert "API task definition's real AI extraction failed (container exit 1)" in result.stderr
    assert smoke.call("lambda", "invoke"), "every failure is reported, not just the first"


def test_a_task_that_never_stops_is_not_a_pass(smoke: Smoke) -> None:
    result = smoke.run(WAIT_EXIT="255", TASK_EXIT="None")
    assert result.returncode == 1
    assert "container exit None" in result.stderr


def test_a_task_that_does_not_start_fails(smoke: Smoke) -> None:
    result = smoke.run(RUN_TASK_ARN="None")
    assert result.returncode == 1
    assert "the Fargate task did not start" in result.stderr
    assert not [c for c in smoke.calls() if c[:2] == ["ecs", "wait"]]


def test_a_run_task_that_errors_still_runs_the_lambda_smoke(smoke: Smoke) -> None:
    """`aws ecs run-task` failing outright (a missing PassRole, a bad subnet)
    is reported like a task that never started, and the Lambda is still asked:
    under `set -e` the assignment would otherwise end the script there."""
    result = smoke.run(RUN_TASK_EXIT="254")
    assert result.returncode == 1
    assert "the Fargate task did not start" in result.stderr
    assert [c for c in smoke.calls() if c[:2] == ["lambda", "invoke"]]


def test_a_failed_lambda_read_fails_with_its_diagnosis(smoke: Smoke) -> None:
    smoke.respond(
        {
            "smoke": "extraction",
            "passed": False,
            "log": ["extraction smoke FAILED: smoke_invoice.pdf", "  HTTP status: 401"],
        }
    )
    result = smoke.run()
    assert result.returncode == 1
    assert "  HTTP status: 401" in result.stdout
    assert "extraction Lambda's real AI extraction failed" in result.stderr


def test_a_lambda_that_raises_fails_with_its_error_and_no_trace(smoke: Smoke) -> None:
    smoke.respond(
        {
            "errorType": "ImportError",
            "errorMessage": "no module named x",
            "stackTrace": ["  File secret-path"],
        }
    )
    result = smoke.run(FUNCTION_ERROR="Unhandled")
    assert result.returncode == 1
    assert "ImportError: no module named x" in result.stdout
    assert "secret-path" not in result.stdout + result.stderr
    assert "extraction Lambda raised (Unhandled)" in result.stderr


def test_an_answer_without_a_verdict_is_a_failure(smoke: Smoke) -> None:
    """An old image's handler reads the payload as an SQS batch and answers
    `batchItemFailures`: that is not a pass."""
    smoke.respond({"batchItemFailures": []})
    result = smoke.run()
    assert result.returncode == 1


def test_a_lambda_that_cannot_be_invoked_fails(smoke: Smoke) -> None:
    result = smoke.run(INVOKE_EXIT="255")
    assert result.returncode == 1
    assert "could not be invoked" in result.stderr


@pytest.mark.parametrize(
    "name",
    ["CLUSTER", "TASK_DEF_ARN", "CONTAINER", "SUBNETS", "SECURITY_GROUPS", "EXTRACTION_FUNCTION"],
)
def test_an_unset_value_fails_before_any_aws_call(smoke: Smoke, name: str) -> None:
    result = smoke.run(**{name: ""})
    assert result.returncode == 1
    assert f"{name} is not set" in result.stderr
    assert smoke.calls() == []


def test_the_script_is_strict_and_executable() -> None:
    lines = [ln for ln in SCRIPT.read_text().splitlines() if ln and not ln.startswith("#")]
    assert lines[0] == "set -euo pipefail"
    assert os.access(SCRIPT, os.X_OK)


# ── Who runs it ──────────────────────────────────────────────────────────────


def _jobs() -> dict:
    return yaml.safe_load(AWS_DEPLOY.read_text())["jobs"]


def test_the_lambdas_job_ends_with_the_extraction_smoke() -> None:
    jobs = _jobs()
    lambdas = jobs["lambdas"]
    assert lambdas["needs"] == "backend"
    # Still disarmed exactly as before: the kill switch sits on `backend`, and
    # `lambdas` skips with it rather than carrying its own `if`.
    assert jobs["backend"]["if"] == "vars.AWS_DEPLOY_ENABLED == 'true'"
    assert "if" not in lambdas
    names = [s.get("name") for s in lambdas["steps"]]
    assert names.index("Update Lambda workers to the new image") < len(names) - 1
    step = lambdas["steps"][-1]
    assert step["name"] == "Extraction smoke (deploy/aws-extraction-smoke.sh)"
    assert step["run"].strip() == "deploy/aws-extraction-smoke.sh"
    assert step["env"] == {
        "CLUSTER": "${{ vars.ECS_CLUSTER }}",
        "TASK_DEF_ARN": "${{ needs.backend.outputs.taskdef }}",
        "CONTAINER": "${{ vars.ECS_CONTAINER_NAME }}",
        "SUBNETS": "${{ vars.ECS_SUBNETS }}",
        "SECURITY_GROUPS": "${{ vars.ECS_SECURITY_GROUPS }}",
        "EXTRACTION_FUNCTION": "${{ vars.EXTRACTION_LAMBDA_FUNCTION }}",
    }
    # The script is checked out before it runs, without a persisted token.
    (checkout,) = [s for s in lambdas["steps"] if str(s.get("uses", "")).startswith("actions/")]
    assert checkout["with"]["persist-credentials"] is False
    assert lambdas["steps"].index(checkout) < len(lambdas["steps"]) - 1


def test_the_smoke_task_runs_on_the_task_definition_this_release_registered() -> None:
    backend = _jobs()["backend"]
    assert backend["outputs"]["taskdef"] == "${{ steps.taskdef.outputs.arn }}"
    assert any(s.get("id") == "taskdef" for s in backend["steps"])


def test_the_smoke_adds_no_second_approval() -> None:
    """It needs the deploy role, so it lives in an existing `production` job:
    a new job with the environment would pause for a second approval."""
    jobs = _jobs()
    assert sum(1 for job in jobs.values() if "environment" in job) == 2
    assert not any(
        "aws-extraction-smoke" in json.dumps(job) for name, job in jobs.items() if name != "lambdas"
    )
