"""THE critical test: concurrent /token requests must refresh exactly once.

Setup:
  - A token row with an EXPIRED access token.
  - The Intuit refresh endpoint is mocked (with a delay to widen the race window).
  - N concurrent HTTP requests hit GET /token/test_realm.

Assertions:
  - The Intuit refresh endpoint was called EXACTLY ONCE.
  - All N requests received the same valid access token.

This proves the SELECT ... FOR UPDATE row lock serialises concurrent refreshes
and prevents the double-refresh that would silently break a QBO connection.
"""

import asyncio

import httpx
import pytest
from httpx import ASGITransport

from hub.config import settings

CONCURRENT_REQUESTS = 10


@pytest.fixture
def mock_intuit_refresh(monkeypatch):
    """Mock hub.oauth.refresh_tokens to simulate Intuit's token endpoint."""
    call_count = 0

    async def fake_refresh(refresh_token: str):
        nonlocal call_count
        call_count += 1
        # Small delay to widen the race window — without the row lock,
        # multiple callers would all enter this function concurrently.
        await asyncio.sleep(0.1)
        from datetime import datetime, timedelta, timezone

        from hub.oauth import TokenData

        now = datetime.now(timezone.utc)
        return TokenData(
            access_token="new_access_token",
            refresh_token="new_refresh_token",
            access_token_exp=now + timedelta(hours=1),
            refresh_token_exp=now + timedelta(days=90),
        )

    monkeypatch.setattr("hub.token_service.refresh_tokens", fake_refresh)

    class Counter:
        @property
        def count(self):
            return call_count

    return Counter()


@pytest.mark.asyncio
async def test_concurrent_refresh_calls_intuit_exactly_once(
    session_factory, seed_expired_token, mock_intuit_refresh, monkeypatch
):
    monkeypatch.setattr("hub.db.async_session", session_factory)

    from hub.main import app

    transport = ASGITransport(app=app)

    async def make_request(client: httpx.AsyncClient) -> httpx.Response:
        return await client.get(
            "/token/test_realm",
            headers={"X-Api-Key": settings.hub_api_key},
        )

    async with httpx.AsyncClient(
        transport=transport, base_url="http://test"
    ) as client:
        responses = await asyncio.gather(
            *[make_request(client) for _ in range(CONCURRENT_REQUESTS)]
        )

    # All requests should succeed.
    for resp in responses:
        assert resp.status_code == 200, resp.text

    # All should have gotten the same access token.
    tokens = [r.json()["access_token"] for r in responses]
    assert len(set(tokens)) == 1, f"Got multiple distinct tokens: {set(tokens)}"
    assert tokens[0] == "new_access_token"

    # The critical assertion: refresh was called EXACTLY ONCE.
    assert mock_intuit_refresh.count == 1, (
        f"Expected exactly 1 refresh call, got {mock_intuit_refresh.count}. "
        "The row lock is not working correctly."
    )
