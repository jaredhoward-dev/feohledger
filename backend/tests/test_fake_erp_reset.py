"""fake-erp's ``POST /__reset`` is scoped to the caller's QuickBooks realm.

An erp/ spec resets the fake while another run (the customer journey) may be
connected to it under a realm of its own. The reset must start the spec's
realm and every other provider over, and leave the other realm's grant and the
bills posted under it exactly as they were (decisions §798). In-process, over
``httpx.ASGITransport``: no container.
"""

from __future__ import annotations

import base64

import httpx
import pytest

from tests.fake_erp_module import load_fake_erp

fake = load_fake_erp()

SHARED = fake.QBO_REALM
OWN = "fake-realm-journey-test"
BASIC = "Basic " + base64.b64encode(
    f"{fake.QBO_CLIENT_ID}:{fake.QBO_CLIENT_SECRET}".encode()
).decode()
BILL = {
    "VendorRef": {"value": "56"},
    "DocNumber": "RESET-1",
    "Line": [
        {
            "Amount": 10,
            "DetailType": "AccountBasedExpenseLineDetail",
            "AccountBasedExpenseLineDetail": {"AccountRef": {"value": "7"}},
        }
    ],
}


@pytest.fixture
async def client():
    transport = httpx.ASGITransport(app=fake.app)
    async with httpx.AsyncClient(transport=transport, base_url="http://fake-erp") as c:
        # Start from nothing for both realms this module uses.
        await c.post("/__reset", params={"realm": OWN})
        await c.post("/__reset")
        yield c


async def _grant(client: httpx.AsyncClient, realm: str | None = None) -> dict:
    cookies = {fake.QBO_REALM_COOKIE: realm} if realm else None
    client.cookies.clear()
    authorize = await client.get(
        "/qbo/oauth2/authorize",
        params={
            "redirect_uri": fake.OAUTH_REDIRECT_URIS[0],
            "state": "s",
            "client_id": fake.QBO_CLIENT_ID,
        },
        cookies=cookies,
    )
    client.cookies.clear()
    assert authorize.status_code == 302
    code = httpx.URL(authorize.headers["location"]).params["code"]
    issued = await _token(client, f"grant_type=authorization_code&code={code}")
    assert issued.status_code == 200
    return issued.json()


async def _token(client: httpx.AsyncClient, form: str) -> httpx.Response:
    return await client.post(
        "/qbo/oauth2/token",
        content=form,
        headers={"Authorization": BASIC, "Content-Type": "application/x-www-form-urlencoded"},
    )


def _bearer(tokens: dict) -> dict:
    return {"Authorization": f"Bearer {tokens['access_token']}"}


async def _company(client: httpx.AsyncClient, realm: str, tokens: dict) -> int:
    resp = await client.get(f"/qbo/v3/company/{realm}/companyinfo/{realm}", headers=_bearer(tokens))
    return resp.status_code


async def _post_bill(client, realm: str, tokens: dict, request_id: str) -> dict:
    resp = await client.post(
        f"/qbo/v3/company/{realm}/bill",
        params={"requestid": request_id},
        json=BILL,
        headers=_bearer(tokens),
    )
    assert resp.status_code == 200, resp.text
    return resp.json()["Bill"]


async def test_a_reset_leaves_another_realms_grant_and_bills_intact(client):
    own = await _grant(client, OWN)
    shared = await _grant(client)
    own_bill = await _post_bill(client, OWN, own, "req-own")
    shared_bill = await _post_bill(client, SHARED, shared, "req-shared")
    paid = await client.post("/__qbo/pay-bill", json={"id": own_bill["Id"]})
    assert paid.status_code == 200

    # What every erp/ spec does: a reset of the shared realm.
    reset = await client.post("/__reset", params={"realm": SHARED})
    assert reset.json() == {"status": "reset", "realm": SHARED}

    # The other run's connection still works, and still refreshes.
    assert await _company(client, OWN, own) == 200
    rotated = await _token(client, f"grant_type=refresh_token&refresh_token={own['refresh_token']}")
    assert rotated.status_code == 200
    own = rotated.json()
    # Its bill, its payment and its idempotent replay are all still there.
    got = await client.get(f"/qbo/v3/company/{OWN}/bill/{own_bill['Id']}", headers=_bearer(own))
    assert got.status_code == 200
    assert got.json()["Bill"]["Balance"] == 0
    payment_id = got.json()["Bill"]["LinkedTxn"][0]["TxnId"]
    payment = await client.get(
        f"/qbo/v3/company/{OWN}/billpayment/{payment_id}", headers=_bearer(own)
    )
    assert payment.status_code == 200
    assert (await _post_bill(client, OWN, own, "req-own"))["Id"] == own_bill["Id"]

    # The reset realm's grant and bill are gone.
    assert await _company(client, SHARED, shared) == 401
    refused = await _token(
        client, f"grant_type=refresh_token&refresh_token={shared['refresh_token']}"
    )
    assert refused.status_code == 400
    gone = await client.get(f"/qbo/v3/company/{OWN}/bill/{shared_bill['Id']}", headers=_bearer(own))
    assert gone.status_code == 400

    # A token issued after the reset never repeats one the kept realm holds.
    again = await _grant(client)
    assert again["access_token"] != own["access_token"]
    assert again["refresh_token"] != own["refresh_token"]
    assert await _company(client, SHARED, again) == 200
    assert await _company(client, SHARED, own) == 403


async def test_an_unscoped_reset_is_the_shared_realms(client):
    own = await _grant(client, OWN)
    shared = await _grant(client)
    reset = await client.post("/__reset")
    assert reset.json() == {"status": "reset", "realm": SHARED}
    assert await _company(client, OWN, own) == 200
    assert await _company(client, SHARED, shared) == 401


async def test_a_run_resets_its_own_realm_only(client):
    own = await _grant(client, OWN)
    shared = await _grant(client)
    shared_bill = await _post_bill(client, SHARED, shared, "req-shared-2")
    await client.post("/__reset", params={"realm": OWN})
    assert await _company(client, OWN, own) == 401
    assert await _company(client, SHARED, shared) == 200
    got = await client.get(
        f"/qbo/v3/company/{SHARED}/bill/{shared_bill['Id']}", headers=_bearer(shared)
    )
    assert got.status_code == 200


async def test_other_providers_still_start_over(client):
    fake.STATE["merge_invoices"]["x"] = {"id": "x"}
    await client.post("/__reset", params={"realm": OWN})
    assert fake.STATE["merge_invoices"] == {}


async def test_a_realm_outside_the_fakes_names_is_refused(client):
    resp = await client.post("/__reset", params={"realm": "someone-elses-realm"})
    assert resp.status_code == 400
