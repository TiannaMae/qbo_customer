"""Basic route tests for the hub."""

import pytest
import httpx
from httpx import ASGITransport

from hub.config import settings


@pytest.fixture
def patch_db(session_factory, monkeypatch):
    monkeypatch.setattr("hub.db.async_session", session_factory)


@pytest.fixture
async def client(patch_db):
    from hub.main import app

    transport = ASGITransport(app=app)
    async with httpx.AsyncClient(
        transport=transport, base_url="http://test"
    ) as c:
        yield c


@pytest.mark.asyncio
async def test_index_returns_html(client):
    resp = await client.get("/")
    assert resp.status_code == 200
    assert "Connect QuickBooks" in resp.text


@pytest.mark.asyncio
async def test_token_requires_api_key(client):
    resp = await client.get("/token/some_realm")
    assert resp.status_code == 422  # missing header


@pytest.mark.asyncio
async def test_token_rejects_bad_api_key(client):
    resp = await client.get(
        "/token/some_realm", headers={"X-Api-Key": "wrong"}
    )
    assert resp.status_code == 401


@pytest.mark.asyncio
async def test_token_returns_404_for_unknown_realm(client):
    resp = await client.get(
        "/token/nonexistent", headers={"X-Api-Key": settings.hub_api_key}
    )
    assert resp.status_code == 404


@pytest.mark.asyncio
async def test_disconnect_requires_api_key(client):
    resp = await client.post("/disconnect/some_realm")
    assert resp.status_code == 422


@pytest.mark.asyncio
async def test_disconnect_returns_404_for_unknown_realm(client):
    resp = await client.post(
        "/disconnect/nonexistent",
        headers={"X-Api-Key": settings.hub_api_key},
    )
    assert resp.status_code == 404
