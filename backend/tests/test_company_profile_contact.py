"""The company profile's structured address and contact email (decisions §817).

`CompanyProfile` validates `city`, `postal_code`, `country_code` (ISO 3166-1
alpha-2, uppercased) and `email`; `PATCH /api/organization` stores them through
that rule and audits the change by key name; and the e-invoice buyer party,
staff export and supplier portal alike, reads them only through
`company_contact_fields`, so a value stored before the rule never reaches a
document.
"""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from app.schemas.organization import CompanyProfile, company_contact_fields
from app.services.e_invoice import buyer_identity_from_company
from app.services.e_invoice.generate import generate_ubl
from app.services.e_invoice.generate_cii import generate_cii
from app.services.e_invoice.mapper import invoice_to_einvoice_document
from tests.test_e_invoice_mapper import _invoice, _line


def test_the_structured_fields_are_trimmed_and_the_country_uppercased():
    p = CompanyProfile.model_validate(
        {
            "city": " Leeds ",
            "postal_code": " LS1 4AP ",
            "country_code": " gb",
            "email": " ap@acme.co.uk ",
        }
    )
    assert (p.city, p.postal_code, p.country_code, p.email) == (
        "Leeds",
        "LS1 4AP",
        "GB",
        "ap@acme.co.uk",
    )


def test_blank_and_missing_mean_not_set():
    p = CompanyProfile.model_validate({"city": "", "country_code": None})
    assert (p.city, p.postal_code, p.country_code, p.email) == ("", "", "", "")


@pytest.mark.parametrize(
    "field,value",
    [
        ("country_code", "UK"),  # not ISO: the UK is GB
            ("country_code", "EL"),  # a VAT prefix, not a country (Greece is GR)
        ("country_code", "USA"),
        ("country_code", "ZZ"),
        ("country_code", 44),
        ("email", "not-an-email"),
        ("email", "ap@acme"),
        ("email", "ap@acme.com\nBcc: x@y.z"),
        ("city", "Leeds\nBradford"),
        ("city", "x" * 121),
        ("postal_code", "1" * 21),
        ("postal_code", ["LS1"]),
    ],
)
def test_a_value_that_fails_its_rule_is_refused(field, value):
    with pytest.raises(ValidationError) as exc:
        CompanyProfile.model_validate({field: value})
    assert exc.value.errors()[0]["loc"] == (field,)


def test_the_reader_drops_a_stored_value_that_fails_the_rule():
    """A raw PATCH stored these unchecked before the rule: none reaches a document."""
    stored = {"city": "Leeds\nX", "postal_code": 12345, "country_code": "uk", "email": "nope"}
    assert company_contact_fields(stored) == {
        "city": None,
        "postal_code": None,
        "country_code": None,
        "email": None,
    }
    assert company_contact_fields(None) == dict.fromkeys(
        ("city", "postal_code", "country_code", "email")
    )
    assert company_contact_fields({"country_code": "de"})["country_code"] == "DE"


_SETTINGS = {
    "company": {
        "address": "1 Main St\nSuite 4",
        "city": "Leeds",
        "postal_code": "LS1 4AP",
        "country_code": "GB",
        "email": "ap@acme.co.uk",
        "tax_id": "GB123456789",
    }
}


def test_the_buyer_party_carries_the_structured_address_and_country():
    buyer = buyer_identity_from_company("Acme Ltd", _SETTINGS)
    assert buyer.name == "Acme Ltd"
    assert buyer.address_lines == ["1 Main St", "Suite 4"]
    assert (buyer.city, buyer.postal_code, buyer.country_code, buyer.email) == (
        "Leeds",
        "LS1 4AP",
        "GB",
        "ap@acme.co.uk",
    )
    assert buyer.tax_id == "GB123456789"


def test_ubl_and_cii_write_the_buyer_address_and_country():
    buyer = buyer_identity_from_company("Acme Ltd", _SETTINGS)
    doc = invoice_to_einvoice_document(_invoice(), [_line()], buyer)
    ubl = generate_ubl(doc).decode()
    customer = ubl.split("AccountingCustomerParty")[1]
    for fragment in ("Leeds", "LS1 4AP", ">GB<", "ap@acme.co.uk"):
        assert fragment in customer, fragment
    cii = generate_cii(doc).decode()
    buyer_xml = cii.split("BuyerTradeParty")[1]
    for fragment in ("Leeds", "LS1 4AP", ">GB<", "ap@acme.co.uk"):
        assert fragment in buyer_xml, fragment


def test_a_stored_unchecked_value_never_reaches_the_buyer_party():
    buyer = buyer_identity_from_company(
        "Acme", {"company": {"country_code": "England", "email": "x", "city": "  "}}
    )
    assert (buyer.city, buyer.postal_code, buyer.country_code, buyer.email) == (
        None,
        None,
        None,
        None,
    )
    # A non-object `company` (a raw PATCH could store one) reads as empty.
    assert buyer_identity_from_company("Acme", {"company": "1 Main St"}).address_lines == []


def test_both_exports_build_the_buyer_from_the_one_helper():
    """The staff export and the portal's twin both call the shared builder, and
    neither reads a structured key out of the company profile itself."""
    import inspect

    from app.api import invoices, portal

    staff = inspect.getsource(invoices._buyer_identity_from_org)
    assert "buyer_identity_from_company(" in staff
    portal_src = inspect.getsource(portal)
    assert "buyer_identity_from_company(" in portal_src
    for src in (staff, portal_src):
        for key in ("city", "postal_code", "country_code"):
            assert f'company.get("{key}")' not in src


# ---------------------------------------------------------------------------
# PATCH /api/organization: validated, round-tripped, audited
# ---------------------------------------------------------------------------


async def _stored(realdb) -> dict:
    from sqlalchemy import select

    from app.models.organization import Organization

    async with realdb.control_sessionmaker()() as s:
        org = (
            await s.execute(select(Organization).where(Organization.id == realdb.info("a").org_id))
        ).scalar_one()
        return dict(org.settings or {})


async def _restore(realdb, settings_before: dict) -> None:
    from sqlalchemy import select

    from app.models.organization import Organization

    async with realdb.control_sessionmaker()() as s:
        org = (
            await s.execute(select(Organization).where(Organization.id == realdb.info("a").org_id))
        ).scalar_one()
        org.settings = settings_before
        await s.commit()


async def _audits(realdb) -> list:
    from sqlalchemy import select

    from app.models.workflow import AuditLog

    async with realdb.sessionmaker("a")() as s:
        return list(
            (
                await s.execute(
                    select(AuditLog).where(
                        AuditLog.action == "organization.company_profile_updated"
                    )
                )
            )
            .scalars()
            .all()
        )


@pytest.mark.asyncio
async def test_the_patch_stores_the_structured_fields_normalized_and_audits_by_key(realdb):
    before = await _stored(realdb)
    audits_before = len(await _audits(realdb))
    try:
        async with realdb.client(key="a", role="admin") as c:
            resp = await c.patch(
                "/api/organization",
                json={
                    "settings": {
                        "company": {
                            "address": "1 Main St",
                            "city": " Leeds ",
                            "postal_code": "LS1 4AP",
                            "country_code": "gb",
                            "email": "ap@acme.co.uk",
                        }
                    }
                },
            )
            assert resp.status_code == 200, resp.text
            company = resp.json()["settings"]["company"]
            assert company["city"] == "Leeds"
            assert company["country_code"] == "GB"
            got = await c.get("/api/organization")
            assert got.json()["settings"]["company"]["postal_code"] == "LS1 4AP"
        stored = (await _stored(realdb))["company"]
        assert stored["country_code"] == "GB" and stored["email"] == "ap@acme.co.uk"
        audits = await _audits(realdb)
        assert len(audits) == audits_before + 1
        changed = audits[-1].details["changed"]
        assert {"city", "postal_code", "country_code", "email"} <= set(changed)
        # Key names only: no value of the profile enters the audit row.
        assert "Leeds" not in str(audits[-1].details)
        assert "ap@acme.co.uk" not in str(audits[-1].details)

        # A re-save that changes nothing writes no audit row.
        async with realdb.client(key="a", role="admin") as c:
            again = await c.patch("/api/organization", json={"settings": {"company": stored}})
            assert again.status_code == 200, again.text
        assert len(await _audits(realdb)) == audits_before + 1
    finally:
        await _restore(realdb, before)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "field,value",
    [("country_code", "UK"), ("email", "nope"), ("city", "a\nb"), ("postal_code", "9" * 30)],
)
async def test_the_patch_refuses_a_bad_structured_field_and_saves_nothing(realdb, field, value):
    before = await _stored(realdb)
    audits_before = len(await _audits(realdb))
    try:
        async with realdb.client(key="a", role="admin") as c:
            resp = await c.patch(
                "/api/organization",
                json={"settings": {"company": {"address": "9 New Rd", field: value}}},
            )
        assert resp.status_code == 422, resp.text
        detail = resp.json()["detail"]
        assert detail["code"] == "organization_company_field_invalid"
        assert detail["params"]["field"] == field
        # Never echoes the value (an address is PII).
        assert str(value) not in detail["message"]
        assert (await _stored(realdb)).get("company") == before.get("company")
        assert len(await _audits(realdb)) == audits_before
    finally:
        await _restore(realdb, before)


@pytest.mark.asyncio
async def test_the_patch_refuses_a_company_that_is_not_an_object(realdb):
    before = await _stored(realdb)
    try:
        async with realdb.client(key="a", role="admin") as c:
            resp = await c.patch("/api/organization", json={"settings": {"company": "1 Main"}})
        assert resp.status_code == 422, resp.text
        assert (await _stored(realdb)).get("company") == before.get("company")
    finally:
        await _restore(realdb, before)
