"""Every pull-request check reaches `CI gate`, the required check that fans them in.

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

import json
import re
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
    # Advisory: it reports that ci.yml, and so the gate, never ran on a
    # conflicting PR. ci.yml cannot call it, because ci.yml is what is absent.
    "pr-mergeable.yml": "reports a missing ci.yml run",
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


# --- the e2e shard split and the nightly live contract check ---------------
#
# Two settings a reader cannot check by eye. Each e2e shard must take its
# spec files from the committed map for its own matrix shard, or a failed
# lookup runs the whole suite on every shard (decisions §781). The nightly
# workflow must pass `--require-real`, or a missing key resolves platform
# extraction to the `mock` adapter and the check passes on fabricated fields,
# the one outcome it exists to refuse (§776).


def _e2e_job(ci: dict) -> dict:
    return ci["jobs"]["e2e"]


def test_e2e_shards_run_from_the_committed_map():
    """Each e2e shard runs its spec files from tests-e2e/shards.json (decisions §781).

    The matrix, the script's SHARD_COUNT and the map must agree on the number of
    shards, the run step must take its file list from `e2e_shards.mjs args` for
    its own matrix shard and refuse an empty list, and the hand-fitted weights
    and `--shard=` split §781 replaced must not come back beside it.
    """
    job = _e2e_job(_load(WORKFLOWS / "ci.yml"))
    shards = job["strategy"]["matrix"]["shard"]
    run_step = next(s for s in job["steps"] if "e2e_shards.mjs args" in str(s.get("run", "")))
    assert run_step["env"]["SHARD"] == "${{ matrix.shard }}"
    assert 'e2e_shards.mjs args "$SHARD"' in run_step["run"]
    assert '[ -n "$specs" ]' in run_step["run"]
    for step in job["steps"]:
        assert "--shard=" not in str(step.get("run", "")), step.get("name")
        assert "PWTEST_SHARD_WEIGHTS" not in (step.get("env") or {}), step.get("name")

    script = (REPO_ROOT / "scripts" / "e2e_shards.mjs").read_text()
    match = re.search(r"export const SHARD_COUNT = (\d+);", script)
    assert match, "scripts/e2e_shards.mjs no longer exports SHARD_COUNT"
    assert int(match.group(1)) == len(shards), (match.group(1), len(shards))
    assert sorted(shards) == list(range(1, len(shards) + 1)), shards

    shard_map = json.loads((REPO_ROOT / "frontend" / "tests-e2e" / "shards.json").read_text())
    assert set(shard_map["shards"].values()) == set(range(1, len(shards) + 1))
    assert len(shard_map["predictedSeconds"]) == len(shards)


def test_live_contracts_requires_a_real_read_and_elevates_only_its_job():
    wf = _load(WORKFLOWS / "live-contracts.yml")
    assert set(_triggers(wf)) <= {"schedule", "workflow_dispatch"}, _triggers(wf)
    assert wf["permissions"] == {"contents": "read"}
    (job,) = wf["jobs"].values()
    assert job["permissions"]["issues"] == "write"
    assert "timeout-minutes" in job
    smoke = next(s for s in job["steps"] if s.get("id") == "smoke")
    assert "--require-real" in smoke["run"]
    # The key's VALUE reaches that one step and nothing else; the presence
    # step before it reads only a `!= ''` boolean.
    value = "${{ secrets.LIVE_CONTRACTS_ANTHROPIC_API_KEY }}"
    holders = [s for s in job["steps"] if value in (s.get("env") or {}).values()]
    assert holders == [smoke], [s.get("name") for s in holders]
