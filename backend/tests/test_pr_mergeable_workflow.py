"""pr-mergeable.yml says when ci.yml never ran on a PR, and never guesses.

A PR that conflicts with `main` has no merge ref, so ci.yml is not even queued
on it while the `pull_request_target` checks go green. The workflow's two inline
scripts report that (#800 C8). They cannot live in a file, because the workflow
checks nothing out, so each test runs the `run:` text straight from the YAML,
under the shell GitHub uses, with a fake `gh` and a no-op `sleep` first on PATH.
Nothing reaches the network.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

WORKFLOW = Path(__file__).resolve().parents[2] / ".github" / "workflows" / "pr-mergeable.yml"
DOC = yaml.safe_load(WORKFLOW.read_text())
CHECK_NAME = "CI ran on this PR"

# Answers from state.json. A PR's `states` are consumed one per `pr view`, the
# last one repeating; the state "ERROR" makes that call fail. Honours --limit
# (default 30, as gh does) and --base, so dropping either flag fails a test.
FAKE_GH = """#!{python}
import json, os, sys, urllib.parse
root = os.environ["FAKE_DIR"]
path = os.path.join(root, "state.json")
world = json.load(open(path))
args = sys.argv[1:]
with open(os.path.join(root, "calls"), "a") as f:
    f.write(json.dumps(args) + "\\n")

def opt(name, default=None):
    return args[args.index(name) + 1] if name in args else default

def die():
    sys.stderr.write("HTTP 502: Bad Gateway\\n")
    sys.exit(1)

if args[:1] == ["pr"] and opt("--repo") != "acme/app":
    sys.stderr.write("fatal: not a git repository\\n")
    sys.exit(1)
if args[:2] == ["pr", "list"]:
    if world.get("list_fails"):
        die()
    prs = [p for p in world["prs"] if p.get("base", "main") == opt("--base", p.get("base", "main"))]
    for pr in prs[: int(opt("--limit", "30"))]:
        print(pr["number"])
elif args[:2] == ["pr", "view"]:
    pr = next(p for p in world["prs"] if str(p["number"]) == args[2])
    state = pr["states"][0]
    if len(pr["states"]) > 1:
        pr["states"].pop(0)
        json.dump(world, open(path, "w"))
    if state == "ERROR":
        die()
    print(state + " " + pr["sha"] if "headRefOid" in opt("--json") else state)
elif args[0] == "api" and "/actions/workflows/ci.yml/runs?" in args[1]:
    if world.get("runs_fail"):
        die()
    query = urllib.parse.parse_qs(args[1].split("?", 1)[1])
    assert query["event"] == ["pull_request"]
    print(next(p.get("runs", 1) for p in world["prs"] if [p["sha"]] == query["head_sha"]))
elif args[0] == "api" and args[1] == "repos/acme/app/check-runs":
    fields = dict(a.split("=", 1) for i, a in enumerate(args) if args[i - 1] == "-f")
    if world.get("posts_fail") or fields["head_sha"] in world.get("post_fails_for", []):
        die()
    with open(os.path.join(root, "posts"), "a") as f:
        f.write(json.dumps(fields) + "\\n")
else:
    sys.exit("unexpected gh call: " + repr(args))
"""


def _pr(number: int, *states: str, **extra) -> dict:
    return {"number": number, "sha": f"{number:040x}", "states": list(states), **extra}


def _script(job: str) -> str:
    (step,) = DOC["jobs"][job]["steps"]
    return step["run"]


class Result:
    def __init__(self, proc: subprocess.CompletedProcess[str], root: Path) -> None:
        self.code = proc.returncode
        self.out = proc.stdout
        self.err = proc.stderr
        posts = root / "posts"
        self.posts = (
            [json.loads(line) for line in posts.read_text().splitlines()] if posts.exists() else []
        )
        sleeps = root / "sleeps"
        self.sleeps = len(sleeps.read_text().splitlines()) if sleeps.exists() else 0

    @property
    def conclusions(self) -> dict[int, str]:
        return {int(p["head_sha"], 16): p["conclusion"] for p in self.posts}


@pytest.fixture
def run(tmp_path):
    def _run(job: str, prs: list[dict], env: dict[str, str] | None = None, **world) -> Result:
        (tmp_path / "state.json").write_text(json.dumps({"prs": prs, **world}))
        bin_dir = tmp_path / "bin"
        bin_dir.mkdir()
        (bin_dir / "gh").write_text(FAKE_GH.replace("{python}", sys.executable, 1))
        (bin_dir / "sleep").write_text('#!/bin/sh\necho "$1" >> "$FAKE_DIR/sleeps"\n')
        for tool in bin_dir.iterdir():
            tool.chmod(0o755)
        script = tmp_path / "step.sh"
        script.write_text(_script(job))
        proc = subprocess.run(
            ["bash", "-e", str(script)],  # GitHub's default for a `run:` with no `shell:`
            env={
                "PATH": f"{bin_dir}:{os.environ.get('PATH', '/usr/bin:/bin')}",
                "FAKE_DIR": str(tmp_path),
                "GITHUB_REPOSITORY": "acme/app",
                "WAIT_BUDGET_SECONDS": "420",
                **(env or {}),
            },
            capture_output=True,
            text=True,
            stdin=subprocess.DEVNULL,
            timeout=60,
        )
        return Result(proc, tmp_path)

    return _run


def _pr_env(pr: dict, into_main: str = "true") -> dict[str, str]:
    return {"PR": str(pr["number"]), "HEAD_SHA": pr["sha"], "INTO_MAIN": into_main}


# --- the PR's own check ------------------------------------------------------


@pytest.mark.parametrize(
    ("pr", "code", "says"),
    [
        (_pr(7, "MERGEABLE"), 0, "has a run for this commit"),
        (_pr(7, "UNKNOWN", "UNKNOWN", "MERGEABLE"), 0, "has a run for this commit"),
        (_pr(7, "CONFLICTING"), 1, "conflicts with main"),
        (_pr(7, "UNKNOWN", "CONFLICTING"), 1, "conflicts with main"),
        (_pr(7, "UNKNOWN"), 1, "is unknown"),
        (_pr(7, "MERGEABLE", runs=0), 1, "no run for its head commit"),
        (_pr(7, "ERROR"), 1, "This is not a conflict"),
        # Anything GitHub has not documented is unknown, never a pass.
        (_pr(7, "SOMETHING_NEW"), 1, "is unknown"),
        (_pr(7, ""), 1, "is unknown"),
    ],
)
def test_pr_check_passes_only_when_ci_has_a_run(run, pr, code, says):
    result = run("pr", [pr], _pr_env(pr))
    assert result.code == code, result.out + result.err
    assert says in result.out
    assert ("::error::" in result.out) == (code != 0)
    assert result.sleeps <= 10


def test_pr_check_reports_an_unreadable_run_list_as_unknown(run):
    pr = _pr(7, "MERGEABLE")
    result = run("pr", [pr], _pr_env(pr), runs_fail=True)
    assert result.code == 1
    assert "Could not list ci.yml's runs" in result.out


def test_pr_into_another_branch_is_told_ci_does_not_run_there(run):
    pr = _pr(7, "MERGEABLE")
    result = run("pr", [pr], _pr_env(pr, into_main="false"))
    assert result.code == 1
    assert "does not target main" in result.out


def test_ci_yml_still_runs_only_on_prs_into_main():
    # The message above states this as a fact.
    ci = yaml.safe_load(WORKFLOW.with_name("ci.yml").read_text())
    assert ci[True]["pull_request"] == {"branches": ["main"]}


# --- the sweep after a push to main ------------------------------------------


def test_sweep_posts_each_prs_own_answer(run):
    prs = [
        _pr(1, "UNKNOWN", "MERGEABLE"),
        _pr(2, "CONFLICTING"),
        _pr(3, "UNKNOWN"),
        _pr(4, "MERGEABLE", runs=0),
        _pr(5, "MERGEABLE", base="feature"),
    ]
    result = run("base-moved", prs)
    assert result.code == 0, result.out + result.err
    assert result.conclusions == {1: "success", 2: "failure", 3: "neutral", 4: "failure"}
    assert {p["name"] for p in result.posts} == {CHECK_NAME}
    assert {p["status"] for p in result.posts} == {"completed"}


def test_sweep_reaches_past_the_default_page_of_thirty(run):
    result = run("base-moved", [_pr(n, "CONFLICTING") for n in range(1, 46)])
    assert result.code == 0, result.out + result.err
    assert len(result.posts) == 45


def test_one_unreadable_pr_does_not_hide_the_rest(run):
    result = run("base-moved", [_pr(1, "ERROR"), _pr(2, "CONFLICTING"), _pr(3, "MERGEABLE")])
    assert result.code == 0, result.out + result.err
    assert "::warning::PR #1: could not read the PR" in result.out
    assert result.conclusions == {2: "failure", 3: "success"}


def test_one_refused_post_does_not_hide_the_rest(run):
    first = _pr(1, "CONFLICTING")
    result = run("base-moved", [first, _pr(2, "CONFLICTING")], post_fails_for=[first["sha"]])
    assert result.code == 0, result.out + result.err
    assert "::warning::PR #1: could not post" in result.out
    assert result.conclusions == {2: "failure"}


@pytest.mark.parametrize("broken", ["list_fails", "posts_fail", "runs_fail"])
def test_a_sweep_that_posts_nothing_fails(run, broken):
    result = run("base-moved", [_pr(1, "MERGEABLE"), _pr(2, "MERGEABLE")], **{broken: True})
    assert result.code == 1
    assert "::error::" in result.out
    assert result.posts == []


def test_sweep_with_no_open_prs_passes(run):
    result = run("base-moved", [])
    assert result.code == 0
    assert "No open PRs" in result.out


def test_sweep_stops_waiting_once_its_budget_is_spent(run):
    prs = [_pr(1, "UNKNOWN"), _pr(2, "CONFLICTING")]
    result = run("base-moved", prs, {"WAIT_BUDGET_SECONDS": "0"})
    assert result.code == 0, result.out + result.err
    assert result.sleeps == 0
    assert result.conclusions == {1: "neutral", 2: "failure"}


# --- the shape that makes pull_request_target safe ---------------------------


def test_no_checkout_and_no_expression_in_a_script():
    for job in DOC["jobs"].values():
        for step in job["steps"]:
            assert "uses" not in step
            assert "${{" not in step["run"]


def test_pr_job_sees_only_a_number_a_sha_and_a_boolean():
    assert DOC["jobs"]["pr"]["env"] == {
        "GH_TOKEN": "${{ secrets.GITHUB_TOKEN }}",
        "PR": "${{ github.event.pull_request.number }}",
        "HEAD_SHA": "${{ github.event.pull_request.head.sha }}",
        "INTO_MAIN": "${{ github.event.pull_request.base.ref == 'main' }}",
    }


def test_only_the_push_job_can_write():
    assert DOC["permissions"] == {}
    pr, sweep = DOC["jobs"]["pr"], DOC["jobs"]["base-moved"]
    assert set(pr["permissions"].values()) == {"read"}
    assert pr["if"] == "github.event_name == 'pull_request_target'"
    assert {k for k, v in sweep["permissions"].items() if v == "write"} == {"checks"}
    assert sweep["if"] == "github.event_name == 'push'"
    assert pr["name"] == CHECK_NAME


def test_a_newer_sweep_replaces_an_older_one():
    assert DOC["concurrency"] == {
        "group": "pr-mergeable-${{ github.event.pull_request.number || 'main' }}",
        "cancel-in-progress": True,
    }
