"""The DB-free parts of ``scripts/check_public_api_breaking.py`` (CI's public
API breaking-change job, backend/docs/public-api.md § Breaking-change check).
The oasdiff comparison itself is CI's step; pinned here is that the spec it
compares is the published one, built without a server, and that the ignore
list stays in the shape oasdiff matches."""

from __future__ import annotations

import json
import re

from app.api.v1_openapi import build_public_openapi
from app.main import app
from scripts import check_public_api_breaking as cpb


def test_the_dump_is_the_published_spec(tmp_path):
    out = tmp_path / "spec.json"
    cpb.dump(cpb.BACKEND, out)
    assert json.loads(out.read_text()) == json.loads(json.dumps(build_public_openapi(app)))


def test_every_ignore_line_names_a_public_operation():
    """oasdiff matches an --err-ignore line by its method + path and then its
    description; a line in any other shape silently matches nothing."""
    method_path = re.compile(r"^(GET|POST|PUT|PATCH|DELETE) /api/v1/\S* \S")
    for line in cpb.ERR_IGNORE.read_text().splitlines():
        if line.strip() and not line.lstrip().startswith("#"):
            assert method_path.match(line), line
