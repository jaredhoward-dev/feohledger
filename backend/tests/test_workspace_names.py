"""What a workspace may be called (decisions §809): one line of visible text,
at most 80 characters, at every writer of ``organizations.name``; and that is
the workspace's only name (decisions §811)."""

from __future__ import annotations

import ast
import inspect
from pathlib import Path

import pytest
from fastapi import HTTPException

from app.services.workspace_names import (
    WORKSPACE_NAME_INVALID,
    WORKSPACE_NAME_MAX_LENGTH,
    WorkspaceNameError,
    clean_workspace_name,
    require_workspace_name,
)


@pytest.mark.parametrize(
    "name",
    ["Acme Ltd", "  Acme Ltd  ", "Smith & Co. (EU)", "Bücher GmbH", "株式会社例", "x" * 80],
)
def test_a_one_line_visible_name_is_kept_trimmed(name):
    assert clean_workspace_name(name) == name.strip()


@pytest.mark.parametrize(
    "name",
    [
        "",
        "   ",
        "x" * 81,
        "Acme\nPay now at evil.test",
        "Acme\r\nBcc: x@evil.test",
        "Acme\tLtd",
        "Acme‮Ltd",  # right-to-left override
        "Acme​Ltd",  # zero-width space
        "Acme Ltd",  # line separator
        "Acme Ltd",  # paragraph separator
        "Acme\x00Ltd",
    ],
)
def test_a_name_with_a_hidden_or_line_breaking_character_or_too_long_is_refused(name):
    with pytest.raises(WorkspaceNameError):
        clean_workspace_name(name)


def test_the_http_refusal_is_coded_so_the_web_states_it_in_the_readers_language():
    with pytest.raises(HTTPException) as caught:
        require_workspace_name("Acme‮", field="company_name")
    assert caught.value.status_code == 422
    detail = caught.value.detail
    assert detail["code"] == WORKSPACE_NAME_INVALID
    assert detail["params"] == {
        "field": "company_name",
        "max_length": WORKSPACE_NAME_MAX_LENGTH,
    }


async def test_provisioning_refuses_a_bad_name_before_any_database_work(monkeypatch):
    from app.services import tenant_provisioning

    async def _no_db(*_a, **_k):  # pragma: no cover - must not be reached
        raise AssertionError("database work began")

    monkeypatch.setattr(tenant_provisioning, "_create_postgres_database", _no_db)
    with pytest.raises(WorkspaceNameError):
        await tenant_provisioning.provision_tenant(
            company_name="Acme\r\nBcc: x",
            slug="acme-name-check",
            admin_email="a@example.test",
            admin_name="A",
            admin_password=None,
        )


@pytest.mark.parametrize(
    ("module", "function"),
    [
        ("app.api.signup", "signup_start"),
        ("app.api.organization", "update_organization"),
        ("app.api.partner", "provision_child"),
    ],
)
def test_every_http_writer_of_a_workspace_name_checks_it(module, function):
    """Source pin: each door that sets ``organizations.name`` runs the rule
    before it stores anything (the provisioning primitive also checks, for the
    script)."""
    import importlib

    source = inspect.getsource(getattr(importlib.import_module(module), function))
    assert "require_workspace_name(" in source


# --------------------------------------------------------------------------- #
# One workspace name (decisions §811): `settings.company.name` is neither read
# nor written. Every reader names the workspace by `organizations.name`, the
# name the rule above bounds; the settings PATCH refuses a second one.
# --------------------------------------------------------------------------- #

APP_ROOT = Path(__file__).resolve().parent.parent / "app"


def _is_key(node: ast.AST, key: str) -> bool:
    return isinstance(node, ast.Constant) and node.value == key


def _mentions_company(node: ast.AST, company_vars: set[str]) -> bool:
    """Whether ``node`` is (or contains) the company profile: a
    ``.get("company")`` / ``["company"]`` lookup, or a variable bound from one
    or named for it."""
    for sub in ast.walk(node):
        if isinstance(sub, ast.Call) and isinstance(sub.func, ast.Attribute):
            if sub.func.attr == "get" and sub.args and _is_key(sub.args[0], "company"):
                return True
        if isinstance(sub, ast.Subscript) and _is_key(sub.slice, "company"):
            return True
        if isinstance(sub, ast.Name) and (sub.id in company_vars or "company" in sub.id):
            return True
    return False


def company_name_reads(source: str) -> list[int]:
    """Lines that read a ``name`` out of the company profile."""
    tree = ast.parse(source)
    funcs = (ast.FunctionDef, ast.AsyncFunctionDef)
    scopes = [tree, *(n for n in ast.walk(tree) if isinstance(n, funcs))]
    hits: set[int] = set()
    for scope in scopes:
        company_vars: set[str] = set()
        for node in ast.walk(scope):
            if isinstance(node, ast.Assign) and _mentions_company(node.value, set()):
                company_vars.update(t.id for t in node.targets if isinstance(t, ast.Name))
        for node in ast.walk(scope):
            receiver = None
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr == "get"
                and node.args
                and _is_key(node.args[0], "name")
            ):
                receiver = node.func.value
            elif isinstance(node, ast.Subscript) and _is_key(node.slice, "name"):
                receiver = node.value
            if receiver is not None and _mentions_company(receiver, company_vars):
                hits.add(node.lineno)
    return sorted(hits)


_OLD_READERS = """
def org_name_for_email(org, *, fallback="your customer"):
    settings = getattr(org, "settings", None) or {}
    company = settings.get("company") if isinstance(settings, dict) else None
    raw = (company or {}).get("name") if isinstance(company, dict) else None
    return name_for_email(raw or getattr(org, "name", ""), fallback=fallback)

def payer(org):
    company = _profile(org)
    return company.get("name") or org.name

def positive_pay(org):
    return ((org.settings or {}).get("company") or {}).get("name") or ""
"""


def test_the_company_name_guard_flags_the_readers_it_replaced():
    """Shown the three shapes the old readers had (the mail reader, the 1099
    payer through a helper, the positive-pay one-liner), it flags each."""
    assert len(company_name_reads(_OLD_READERS)) == 3


def test_nothing_under_app_reads_a_company_name_from_settings():
    """No mail builder, document or file names the workspace from
    ``settings.company.name``: one stored before §811 would be a second name,
    never checked by the rule above, that differs from every other surface."""
    offenders = []
    for py_file in sorted(APP_ROOT.rglob("*.py")):
        for line in company_name_reads(py_file.read_text()):
            offenders.append(f"{py_file.relative_to(APP_ROOT.parent)}:{line}")
    assert offenders == [], offenders


def test_the_mail_reader_names_the_workspace_by_its_one_name():
    from types import SimpleNamespace

    from app.services.email_text import org_name_for_email

    org = SimpleNamespace(name="Acme Ltd", settings={"company": {"name": "Other Co"}})
    assert org_name_for_email(org) == "Acme Ltd"


@pytest.mark.asyncio
async def test_the_settings_patch_refuses_a_name_in_the_company_profile(realdb):
    """A raw PATCH used to store ``settings.company.name`` unchecked; it is
    refused and nothing is saved, and a profile save without it still works."""
    from sqlalchemy import select

    from app.models.organization import Organization

    org_id = realdb.info("a").org_id

    async def _stored() -> tuple[str, dict]:
        async with realdb.control_sessionmaker()() as s:
            org = (
                await s.execute(select(Organization).where(Organization.id == org_id))
            ).scalar_one()
            return org.name, dict(org.settings or {})

    name_before, settings_before = await _stored()
    try:
        async with realdb.client(key="a") as c:
            refused = await c.patch(
                "/api/organization",
                json={"settings": {"company": {"name": "Other Co", "address": "2 Side St"}}},
            )
            assert refused.status_code == 422, refused.text
            assert "company.name" in refused.text
            name_after, settings_after = await _stored()
            assert name_after == name_before
            assert settings_after.get("company") == settings_before.get("company")

            saved = await c.patch(
                "/api/organization", json={"settings": {"company": {"address": "2 Side St"}}}
            )
            assert saved.status_code == 200, saved.text
            assert "name" not in saved.json()["settings"]["company"]
    finally:
        async with realdb.control_sessionmaker()() as s:
            org = (
                await s.execute(select(Organization).where(Organization.id == org_id))
            ).scalar_one()
            org.settings = settings_before
            await s.commit()
