"""Fail when a change breaks the published public API contract.

    python scripts/check_public_api_breaking.py --base origin/main     # what CI runs
    python scripts/check_public_api_breaking.py --dump out.json        # this tree's spec only

The contract is ``GET /api/v1/openapi.json``, built by
``app.api.v1_openapi.build_public_openapi`` from the live route table
(backend/docs/public-api.md). This builds it for the merge base with ``--base``
and for this tree, both WITHOUT a server (import the app, call the builder),
then runs ``oasdiff breaking --fail-on ERR``: a removed endpoint or response
field, a new required parameter or request field, a narrowed type or enum.
oasdiff's WARN level (deprecations, a new optional field) prints and passes.
A deliberate break already announced in ``app/api/v1_changelog.py`` is let
through by a line in ``public_api_breaking_ignore.txt``.

The base side is a detached ``git worktree`` of the merge base, imported in a
child process with ``--backend`` pointing at it; this tree's venv serves both
sides. Needs ``oasdiff`` on PATH (or ``--oasdiff``). Docs:
backend/docs/public-api.md § Breaking-change check.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import tempfile
from pathlib import Path

# Anchor THIS checkout's `backend/` on sys.path (the prologue from
# scripts/seed.py, which explains why). `dump` then puts the tree it is asked
# to describe at index 0, ahead of this, so the base worktree's `app` wins in
# its child process.
if str(Path(__file__).resolve().parent.parent) not in sys.path:
    sys.path.insert(1, str(Path(__file__).resolve().parent.parent))

BACKEND = Path(__file__).resolve().parent.parent
#: oasdiff's --err-ignore list: a deliberate, announced break (see its header).
ERR_IGNORE = BACKEND / "public_api_breaking_ignore.txt"


def dump(backend: Path, out: Path) -> None:
    """Write ``backend``'s public spec to ``out`` (run in a child process, so
    ``app`` resolves to that tree, not this one)."""
    sys.path.insert(0, str(backend))
    from app.api.v1_openapi import build_public_openapi
    from app.main import app

    spec = build_public_openapi(app)
    out.write_text(json.dumps(spec, indent=2, sort_keys=True) + "\n")


def _git(*args: str) -> str:
    return subprocess.run(
        ["git", *args], cwd=BACKEND, check=True, capture_output=True, text=True
    ).stdout.strip()


def _dump_in_child(backend: Path, out: Path) -> None:
    me = str(Path(__file__).resolve())
    result = subprocess.run(
        [sys.executable, me, "--dump", str(out), "--backend", str(backend)],
        cwd=backend,
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        sys.stderr.write(result.stderr[-8000:])
        raise SystemExit(f"could not build the public spec from {backend}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--base", help="git ref the change is measured against (origin/main)")
    parser.add_argument("--oasdiff", default="oasdiff", help="the oasdiff binary (default: PATH)")
    parser.add_argument("--dump", type=Path, help="only write this tree's spec to this file")
    parser.add_argument("--backend", type=Path, default=BACKEND, help=argparse.SUPPRESS)
    args = parser.parse_args(argv)

    if args.dump:
        dump(args.backend.resolve(), args.dump)
        return 0
    if not args.base:
        parser.error("--base or --dump is required")

    merge_base = _git("merge-base", args.base, "HEAD")
    root = Path(_git("rev-parse", "--show-toplevel"))
    with tempfile.TemporaryDirectory(prefix="public-api-") as tmp:
        tmp_path = Path(tmp)
        base_tree = tmp_path / "base"
        _git("worktree", "add", "--detach", str(base_tree), merge_base)
        try:
            base_spec, head_spec = tmp_path / "base.json", tmp_path / "head.json"
            _dump_in_child(base_tree / BACKEND.relative_to(root), base_spec)
            _dump_in_child(BACKEND, head_spec)
        finally:
            _git("worktree", "remove", "--force", str(base_tree))
        print(
            f"Public API: {merge_base[:12]} (merge base with {args.base}) -> this tree", flush=True
        )
        cmd = [args.oasdiff, "breaking", str(base_spec), str(head_spec), "--fail-on", "ERR"]
        cmd += ["--err-ignore", str(ERR_IGNORE)]
        return subprocess.run(cmd).returncode


if __name__ == "__main__":
    sys.exit(main())
