"""What a workspace may be called (decisions §809): one line of visible text,
at most 80 characters, at every writer of ``organizations.name``."""

from __future__ import annotations

import inspect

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
