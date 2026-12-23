"""An ignored vulnerability stays reviewed, and stays unreachable (decisions §900).

``osv-scanner.toml`` silences a finding that has no fixed release. Two things
make that safe: the entry expires, and the reason it gives stays true. The
one entry today rests on nothing here running Pillow's ``ImageMath``.
"""

import datetime
import re
import tomllib
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
CONFIG = REPO_ROOT / "osv-scanner.toml"
APP = REPO_ROOT / "backend" / "app"
PILLOW_IMAGEMATH = "GHSA-rr9w-vmjp-9cg9"


def _ignores() -> list[dict]:
    if not CONFIG.exists():
        return []
    return tomllib.loads(CONFIG.read_text()).get("IgnoredVulns", [])


def test_every_ignore_has_a_reason_and_an_expiry():
    for entry in _ignores():
        assert entry.get("reason", "").strip(), entry["id"]
        assert isinstance(entry.get("ignoreUntil"), datetime.date), entry["id"]


def test_nothing_runs_imagemath_while_its_overflow_is_ignored():
    if PILLOW_IMAGEMATH not in {entry["id"] for entry in _ignores()}:
        return
    users = [
        str(source.relative_to(REPO_ROOT))
        for source in sorted(APP.rglob("*.py"))
        if re.search(r"\bImageMath\b", source.read_text())
    ]
    assert users == [], "uses PIL.ImageMath, which osv-scanner.toml says nothing here does"
