"""Every workflow job that runs steps sets `timeout-minutes`.

GitHub's default is 360 minutes. A hung step (an `apt-get update` against a
stalled mirror ate a whole Service e2e budget once, PR #316) then holds a
runner for six hours, and on the macOS jobs that is billed at ten times the
Linux rate. Each job's ceiling is roughly two to three times its typical run
(#800 C4). A job that calls a reusable workflow (`uses:`) cannot set one; the
called workflow's own jobs do.
"""

from pathlib import Path

import pytest
import yaml

WORKFLOWS = Path(__file__).resolve().parents[2] / ".github" / "workflows"


def _jobs():
    for path in sorted(WORKFLOWS.glob("*.yml")):
        for name, job in yaml.safe_load(path.read_text())["jobs"].items():
            yield path.name, name, job


@pytest.mark.parametrize(
    ("workflow", "name", "job"), list(_jobs()), ids=lambda v: v if isinstance(v, str) else ""
)
def test_job_sets_a_timeout(workflow, name, job):
    if "uses" in job:
        assert "timeout-minutes" not in job
        return
    timeout = job.get("timeout-minutes")
    assert isinstance(timeout, int) and 0 < timeout < 360, f"{workflow}:{name}"
