"""A release build of the phone app must talk to the deployed API, not localhost.

The sign-in screen has no server field: `mobile/lib/config.dart` takes the API
origin from `--dart-define=FEOH_API_URL` and otherwise falls back to the local
dev backend. A build for real users that forgot the define would install, open
and then fail every request, so both build steps in `mobile-release.yml` are
pinned to pass it from the same repository variable the web deploy uses.
"""

from pathlib import Path

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
WORKFLOW = REPO_ROOT / ".github" / "workflows" / "mobile-release.yml"
CONFIG = REPO_ROOT / "mobile" / "lib" / "config.dart"


def _build_steps():
    doc = yaml.safe_load(WORKFLOW.read_text())
    steps = []
    for job in doc["jobs"].values():
        for step in job.get("steps", []):
            if "flutter build" in str(step.get("run", "")):
                steps.append(step)
    return steps


def test_there_is_a_build_step_per_platform():
    runs = [s["run"] for s in _build_steps()]
    assert any("flutter build apk" in r for r in runs)
    assert any("flutter build ios" in r for r in runs)


@pytest.mark.parametrize("step", _build_steps(), ids=lambda s: s.get("name", "?"))
def test_each_build_passes_the_deployed_api_origin(step):
    env = step.get("env") or {}
    assert env.get("FEOH_API_URL") == "${{ vars.PUBLIC_API_URL }}"
    assert env.get("FEOH_PUBLIC_WEB_URL") == "${{ vars.APP_URL }}"
    run = step["run"]
    assert '--dart-define=FEOH_API_URL="$FEOH_API_URL"' in run
    # An unset variable fails the build instead of shipping a localhost app.
    assert '[ -z "$FEOH_API_URL" ]' in run


def test_the_app_reads_the_define_it_is_given():
    assert "String.fromEnvironment(\n    'FEOH_API_URL'" in CONFIG.read_text()


def test_the_android_build_pins_a_jdk_gradle_supports():
    # The runner's default JDK outran the project's Gradle once already
    # (Java 25 vs Gradle 8.14); the APK job must choose its own.
    doc = yaml.safe_load(WORKFLOW.read_text())
    android = next(
        job
        for job in doc["jobs"].values()
        if any("flutter build apk" in str(s.get("run", "")) for s in job.get("steps", []))
    )
    java = [s for s in android["steps"] if str(s.get("uses", "")).startswith("actions/setup-java@")]
    assert java and java[0]["with"]["java-version"] == "21"


def test_the_signed_release_build_passes_the_deployed_api_origin_too():
    # The signed website APK and Play bundle (decisions §707) are built by
    # mobile/scripts/build_android_release.sh, which forwards these two
    # defines when set; the step must set them and refuse to run without them.
    doc = yaml.safe_load(WORKFLOW.read_text())
    steps = [
        step
        for job in doc["jobs"].values()
        for step in job.get("steps", [])
        if "build_android_release.sh" in str(step.get("run", ""))
        and "aab play" in str(step.get("run", ""))
    ]
    assert steps, "the signed release job no longer builds through the shared script"
    for step in steps:
        env = step.get("env") or {}
        assert env.get("FEOH_API_URL") == "${{ vars.PUBLIC_API_URL }}"
        assert env.get("FEOH_PUBLIC_WEB_URL") == "${{ vars.APP_URL }}"
        assert '[ -z "$FEOH_API_URL" ]' in step["run"]
    script = (REPO_ROOT / "mobile" / "scripts" / "build_android_release.sh").read_text()
    assert "--dart-define=FEOH_API_URL=$FEOH_API_URL" in script
    assert "--dart-define=FEOH_PUBLIC_WEB_URL=$FEOH_PUBLIC_WEB_URL" in script


def test_the_apk_certificate_check_reads_any_apksigner_wording():
    # apksigner 37 prints "V2 Signer: certificate SHA-256 digest:", older ones
    # "Signer #1 certificate SHA-256 digest:". mobile-v1.0.0 failed because the
    # check matched only the old wording and read an empty certificate.
    doc = yaml.safe_load(WORKFLOW.read_text())
    runs = [
        str(step.get("run", ""))
        for job in doc["jobs"].values()
        for step in job.get("steps", [])
        if step.get("name") == "Both artifacts are signed with the app signing key"
    ]
    assert runs, "the certificate check step is missing"
    run = runs[0]
    assert "s/^.*certificate SHA-256 digest: //p" in run
    assert "s/^Signer #1" not in run
    # Exactly one distinct signer, and a missing apksigner fails loudly.
    assert "sort -u" in run and "no apksigner" in run
