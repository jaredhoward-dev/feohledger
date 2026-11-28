"""The api container's log reaches CloudWatch, where the sweep alert lines alarm
(docs/decisions.md §604, infra/api_logs.tf).

Three files have to agree, and nothing but this test reads them together:

- deploy/compose.prod.yml ships the api service's log with Docker's awslogs
  driver into a group named by ``API_LOG_GROUP`` (default ``/feohledger/prod/api``);
- infra/api_logs.tf creates that group as ``/${var.project}/${var.environment}/api``
  and puts a metric filter on each alert phrase;
- backend/app/services/sweep_health.py writes those phrases.

A renamed group, a reworded log line or a driver change would each leave the
alarms quiet with every other check green. The Terraform side (filters, alarms,
grants) is pinned by infra/tests/guardrails.tftest.hcl.
"""

from __future__ import annotations

import re
from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
COMPOSE = REPO_ROOT / "deploy" / "compose.prod.yml"
API_LOGS_TF = REPO_ROOT / "infra" / "api_logs.tf"
VARIABLES_TF = REPO_ROOT / "infra" / "variables.tf"
SWEEP_HEALTH = REPO_ROOT / "backend" / "app" / "services" / "sweep_health.py"


def _services() -> dict:
    return yaml.safe_load(COMPOSE.read_text())["services"]


def _variable_default(name: str) -> str:
    block = re.search(rf'variable "{name}" \{{(.*?)\n\}}', VARIABLES_TF.read_text(), re.S)
    assert block, f"infra/variables.tf has no variable {name!r}"
    [default] = re.findall(r'^\s*default\s*=\s*"([^"]*)"', block.group(1), re.M)
    return default


def test_the_api_logs_through_awslogs_without_blocking() -> None:
    logging = _services()["api"]["logging"]
    assert logging["driver"] == "awslogs"
    options = logging["options"]
    # A slow CloudWatch must never stall the API's stdout, and with it the loop.
    assert options["mode"] == "non-blocking"
    # The local copy (`docker compose logs api`) stays capped like the others.
    assert options["cache-max-size"] == "10m"
    assert str(options["cache-max-file"]) == "5"
    # Terraform owns the group; the VM role is not allowed to create one.
    assert str(options.get("awslogs-create-group", "false")).lower() == "false"
    # dockerd signs with the instance role: no credential is configured here.
    assert not any("credential" in key for key in options)


def test_the_default_group_is_the_one_infra_creates() -> None:
    group = _services()["api"]["logging"]["options"]["awslogs-group"]
    match = re.fullmatch(r"\$\{API_LOG_GROUP:-(/[^}]+)\}", group)
    assert match, f"awslogs-group must be ${{API_LOG_GROUP:-<default>}}, got {group!r}"

    [template] = re.findall(r'api_log_group_name\s*=\s*"([^"]+)"', API_LOGS_TF.read_text())
    expected = template.replace("${var.project}", _variable_default("project")).replace(
        "${var.environment}", _variable_default("environment")
    )
    assert match.group(1) == expected


def test_the_other_services_keep_the_capped_json_file_log() -> None:
    for name, service in _services().items():
        if name == "api":
            continue
        assert service["logging"]["driver"] == "json-file", name


def test_every_filtered_phrase_is_a_line_the_sweeps_write() -> None:
    phrases = re.findall(r'phrase\s*=\s*"([^"]+)"', API_LOGS_TF.read_text())
    assert sorted(phrases) == ["NEEDS ATTENTION", "NOT MAKING PROGRESS"]
    source = SWEEP_HEALTH.read_text()
    for phrase in phrases:
        # Inside the format string of a log.error call, not just a docstring.
        assert re.search(rf'log\.error\(\s*"[^"]*{phrase}', source), phrase
