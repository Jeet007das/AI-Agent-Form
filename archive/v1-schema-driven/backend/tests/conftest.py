"""Test setup: the mock LLM and a fresh `<db>_test` database, migrated once per run."""

from __future__ import annotations

import os

os.environ["APP_ENV"] = "test"
os.environ["LLM_PROVIDER"] = "mock"
os.environ["LLM_MODEL"] = "mock"
os.environ["AUTH_MODE"] = "development"
os.environ["LLM_MAX_RETRIES"] = "1"
os.environ["RATE_LIMIT_TURNS_PER_MINUTE"] = "1000"
os.environ["RATE_LIMIT_SESSIONS_PER_MINUTE"] = "1000"
os.environ["LOG_LEVEL"] = "WARNING"

from app.core.config import Settings, get_settings

_base = Settings()
if "TEST_DATABASE_URL" in os.environ:
    os.environ["DATABASE_URL"] = os.environ["TEST_DATABASE_URL"]
else:
    prefix, _, dbname = _base.database_url.rpartition("/")
    os.environ["DATABASE_URL"] = f"{prefix}/{dbname.split('?')[0].removesuffix('_test')}_test"
get_settings.cache_clear()

from collections.abc import AsyncIterator  # noqa: E402
from typing import Any  # noqa: E402

import httpx  # noqa: E402
import psycopg  # noqa: E402
import pytest  # noqa: E402
from fastapi import FastAPI  # noqa: E402

from app.cli import migrate  # noqa: E402
from app.main import create_app  # noqa: E402

ALICE = {"X-Dev-User": "alice", "X-Dev-Tenant": "acme"}
BOB = {"X-Dev-User": "bob", "X-Dev-Tenant": "acme"}


def pytest_sessionstart(session: pytest.Session) -> None:
    settings = get_settings()
    assert settings.database_url.split("?")[0].endswith("_test"), "tests must never run against a real database"
    with psycopg.connect(settings.psycopg_dsn, autocommit=True) as conn:
        conn.execute("DROP SCHEMA public CASCADE")
        conn.execute("CREATE SCHEMA public")
    migrate(settings)


@pytest.fixture(scope="session")
def settings() -> Settings:
    return get_settings()


@pytest.fixture(scope="session")
async def app(settings: Settings) -> AsyncIterator[FastAPI]:
    application = create_app(settings)
    async with application.router.lifespan_context(application):
        yield application


@pytest.fixture(scope="session")
async def client(app: FastAPI) -> AsyncIterator[httpx.AsyncClient]:
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test", headers=ALICE) as c:
        yield c


class Harness:
    """Drives one session through the API and reads its events in poll mode."""

    def __init__(self, app: FastAPI, client: httpx.AsyncClient, session_id: str) -> None:
        self.app = app
        self.client = client
        self.sid = session_id
        self.last_event = 0

    @property
    def runner(self) -> Any:
        return self.app.state.services.runner

    async def events(self) -> list[dict[str, Any]]:
        response = await self.client.get(
            f"/api/v1/sessions/{self.sid}/events", params={"after": self.last_event, "mode": "poll"}
        )
        assert response.status_code == 200, response.text
        events = response.json()
        if events:
            self.last_event = events[-1]["id"]
        return events

    async def say(self, message: str, **extra: Any) -> list[dict[str, Any]]:
        response = await self.client.post(f"/api/v1/sessions/{self.sid}/turns", json={"message": message, **extra})
        assert response.status_code == 202, response.text
        await self.runner.wait_idle(self.sid)
        return await self.events()

    async def ack(self, patch: dict[str, Any], applied: bool = True, reason: str | None = None) -> httpx.Response:
        body = {
            "patch_id": patch["patch_id"],
            "applied": applied,
            "new_revision": patch["base_revision"] + 1 if applied else None,
            "reason": reason or ("applied" if applied else "rejected"),
        }
        return await self.client.post(f"/api/v1/sessions/{self.sid}/patch-ack", json=body)

    async def view(self) -> dict[str, Any]:
        response = await self.client.get(f"/api/v1/sessions/{self.sid}")
        assert response.status_code == 200, response.text
        return response.json()


def of_type(events: list[dict[str, Any]], kind: str) -> list[dict[str, Any]]:
    return [e["data"] for e in events if e["type"] == kind]


@pytest.fixture
async def harness(app: FastAPI, client: httpx.AsyncClient) -> Harness:
    response = await client.post("/api/v1/sessions", json={"form_id": "project_setup"})
    assert response.status_code == 201, response.text
    return Harness(app, client, response.json()["session_id"])
