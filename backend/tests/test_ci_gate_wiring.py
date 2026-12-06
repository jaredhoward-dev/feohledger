"""Every pull-request check reaches `CI gate`, the one required check on `main`.

Branch protection on `main` requires two contexts: `CI gate` (ci.yml's
`ci-gate` job) and `lint title` (pr-title-lint.yml). A check in any other
workflow file is invisible to the gate, so its red result cannot stop a merge:
web-bundle-budget (PR #611) and then env-isolation, terraform,
compliance-drift and secret-scan (#800 C1) all ran that way. The fix each time
was to make the workflow reusable (`workflow_call`) and call it from ci.yml,
where `ci-gate` needs the calling job.

This pins the shape so the next standalone check fails here instead of
merging red:

- every ci.yml job is in `ci-gate`'s `needs`;
- the gate runs `if: always()`, so a failed upstream job still reports;
- a workflow triggered by a pull request is ci.yml or one of
  ``PR_WORKFLOWS_OUTSIDE_THE_GATE``, each with its reason;
- each reusable check is called from ci.yml.
"""

from pathlib import Path

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
WORKFLOWS = REPO_ROOT / ".github" / "workflows"

PR_EVENTS = {"pull_request", "pull_request_target"}

# Workflows a pull request triggers that are deliberately not called by ci.yml.
PR_WORKFLOWS_OUTSIDE_THE_GATE = {
    # Its job context `lint title` is itself a required check on `main`. It runs
    # on pull_request_target (to read an edited title), which ci.yml cannot.
    "pr-title-lint.yml": "required check of its own",
    # Automation, not checks: they label, regenerate a lockfile, or enable
    # auto-merge, and none of them judges the change.
    "labeler.yml": "automation",
    "dependabot-lockfile.yml": "automation",
    "dependabot-auto-merge.yml": "automation",
    # zizmor's findings are enforced by the "Code scanning gate" ruleset
    # (tool: zizmor), not by this job's exit code.
    "supply-chain-scan.yml": "enforced by the code-scanning ruleset",
}

# Reusable workflows ci.yml must call, so the gate sees their result.
GATED_REUSABLE_WORKFLOWS = {
    "web-bundle-budget.yml",
    "security.yml",
    "env-isolation.yml",
    "secret-scan.yml",
    "terraform.yml",
    "compliance-drift.yml",
}

LOCAL_WORKFLOW_PREFIXES = ("$/.github/workflows/", "./.github/workflows/")


def _load(path: Path) -> dict:
    return yaml.safe_load(path.read_text())


def _triggers(doc: dict) -> set[str]:
    # PyYAML reads the bare key `on` as the boolean True.
    on = doc.get("on", doc.get(True))
    if isinstance(on, str):
        return {on}
    if isinstance(on, list):
        return set(on)
    return set(on or {})


def _ci() -> dict:
    return _load(WORKFLOWS / "ci.yml")


def test_ci_gate_needs_every_other_ci_job():
    jobs = _ci()["jobs"]
    needs = set(jobs["ci-gate"]["needs"])
    assert needs == set(jobs) - {"ci-gate"}


def test_ci_gate_always_reports():
    assert _ci()["jobs"]["ci-gate"]["if"] == "always()"


def test_ci_calls_every_gated_reusable_workflow():
    called = set()
    for job in _ci()["jobs"].values():
        uses = job.get("uses", "")
        prefix = next((p for p in LOCAL_WORKFLOW_PREFIXES if uses.startswith(p)), None)
        if prefix is not None:
            called.add(uses.removeprefix(prefix))
    assert GATED_REUSABLE_WORKFLOWS <= called, GATED_REUSABLE_WORKFLOWS - called


@pytest.mark.parametrize("name", sorted(GATED_REUSABLE_WORKFLOWS))
def test_gated_reusable_workflow_has_no_pr_trigger_of_its_own(name):
    triggers = _triggers(_load(WORKFLOWS / name))
    assert "workflow_call" in triggers
    # A PR trigger here would run the check a second time, outside the gate.
    assert not triggers & PR_EVENTS, triggers


def test_no_other_workflow_runs_on_pull_requests():
    outside = {
        path.name
        for path in WORKFLOWS.glob("*.yml")
        if path.name != "ci.yml" and _triggers(_load(path)) & PR_EVENTS
    }
    assert outside == set(PR_WORKFLOWS_OUTSIDE_THE_GATE), outside ^ set(
        PR_WORKFLOWS_OUTSIDE_THE_GATE
    )
