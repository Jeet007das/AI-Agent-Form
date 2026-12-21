"""Host API against the host_demo_test database: lookups, cascades, failures, validation, Decimal totals."""

from __future__ import annotations

import os
from collections.abc import AsyncIterator
from datetime import date, timedelta

import httpx
import pytest

from app.main import Settings, create_app

BASE = Settings().host_database_url.rsplit("/", 1)[0]
TEST_DSN = os.environ.get("HOST_TEST_DATABASE_URL", f"{BASE}/host_demo_test")


@pytest.fixture(scope="session")
async def client() -> AsyncIterator[httpx.AsyncClient]:
    app = create_app(Settings(host_database_url=TEST_DSN, host_latency_ms=0))
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
            yield c


async def items(client: httpx.AsyncClient, kind: str, **params: str) -> list[dict]:
    response = await client.get(f"/host-api/v1/lookup/{kind}", params=params)
    assert response.status_code == 200, response.text
    return response.json()["items"]


async def test_search_needs_two_characters_and_returns_duplicates(client: httpx.AsyncClient) -> None:
    assert await items(client, "organizations", q="o") == []
    orion = await items(client, "organizations", q="orion")
    assert [o["id"] for o in orion] == ["ORG-101", "ORG-102"]
    assert all(o["detail"] for o in orion), "duplicates carry a discriminator"


async def test_cascade_and_archived_items(client: httpx.AsyncClient) -> None:
    districts = await items(client, "districts", parent="WB")
    assert "N24P" in [d["id"] for d in districts] and "PUN" not in [d["id"] for d in districts]
    assert [o["id"] for o in await items(client, "offices", parent="N24P")] == ["OFF-BRS", "OFF-BKP"]
    tenders = await items(client, "tenders", q="water pump")
    assert [t["id"] for t in tenders] == ["TND-2027-014"], "archived tender is hidden"


async def test_lookup_failure_and_unknown_kind(client: httpx.AsyncClient) -> None:
    assert (await client.get("/host-api/v1/lookup/organizations", params={"q": "fail"})).status_code == 503
    assert (await client.get("/host-api/v1/lookup/passwords")).status_code == 404


def overview(**overrides: object) -> dict:
    payload = {
        "tender_reference": "TND-2027-014",
        "project_title": "River Pump Upgrade",
        "bidder_organization": "ORG-101",
        "procurement_mode": "open",
        "work_category": "civil",
        "state": "WB",
        "district": "N24P",
        "office": "OFF-BRS",
        "deadline": (date.today() + timedelta(days=30)).isoformat(),
        "delivery_days": "30",
        "estimated_budget": "1250000.00",
        "joint_venture": "no",
        "notes": "",
    }
    payload.update(overrides)
    return payload


async def test_tender_overview_validation_and_submission(client: httpx.AsyncClient) -> None:
    bad = overview(district="PUN", deadline="2020-01-01", delivery_days="0")
    response = await client.post("/host-api/v1/forms/tender-overview/submit", json={"payload": bad})
    fields = response.json()["error"]["details"]["fields"]
    assert response.status_code == 422 and set(fields) == {"district", "office", "deadline", "delivery_days"}

    ok = await client.post("/host-api/v1/forms/tender-overview/submit", json={"payload": overview()})
    assert ok.status_code == 201, ok.text
    stored = (await client.get("/host-api/v1/submissions", params={"form": "tender-overview"})).json()
    assert stored[0]["reference"] == ok.json()["reference"] and stored[0]["payload"]["district"] == "N24P"


async def test_release_b_rules(client: httpx.AsyncClient) -> None:
    payload = overview()
    payload.pop("project_title")
    payload.pop("notes")
    response = await client.post("/host-api/v1/forms/tender-overview/submit", json={"release": "B", "payload": payload})
    assert set(response.json()["error"]["details"]["fields"]) == {"project_description", "funding_source"}
    payload |= {"project_description": "River Pump Upgrade", "funding_source": "state_budget"}
    response = await client.post("/host-api/v1/forms/tender-overview/submit", json={"release": "B", "payload": payload})
    assert response.status_code == 201


async def test_commercial_totals_are_recomputed_with_decimal(client: httpx.AsyncClient) -> None:
    payload = {
        "tender": "TND-2027-014",
        "supplier": "SUP-301",
        "currency": "INR",
        "payment_terms": "30",
        "tax_region": "TR-WB",
        "discount_type": "none",
        "shipping_mode": "road",
        "delivery_location": "ADR-1",
        "lines": [
            {
                "row_key": "L1",
                "item": "SKU-P200",
                "quantity": "12",
                "uom": "NOS",
                "rate": "45000.00",
                "tax_code": "GST18",
            }
        ],
        "totals": {"taxable": "540000.00", "discount": "0.00", "tax": "97200.00", "grand_total": "637200.00"},
    }
    ok = await client.post("/host-api/v1/forms/commercial-bid/submit", json={"payload": payload})
    assert ok.status_code == 201, ok.text
    tampered = payload | {"totals": {**payload["totals"], "grand_total": "1.00"}}
    response = await client.post("/host-api/v1/forms/commercial-bid/submit", json={"payload": tampered})
    assert response.json()["error"]["details"]["fields"] == {
        "totals": "Totals do not match the server's calculation. Reload and try again."
    }
    release_b = await client.post(
        "/host-api/v1/forms/commercial-bid/submit", json={"release": "B", "payload": payload | {"payment_terms": "45"}}
    )
    assert "payment_terms" in release_b.json()["error"]["details"]["fields"]
