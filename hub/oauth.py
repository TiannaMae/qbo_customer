import base64
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from urllib.parse import urlencode

import httpx

from hub.config import settings

SCOPE = "com.intuit.quickbooks.accounting"


@dataclass
class TokenData:
    access_token: str
    refresh_token: str
    access_token_exp: datetime
    refresh_token_exp: datetime


def _basic_auth_header() -> str:
    pair = f"{settings.intuit_client_id}:{settings.intuit_client_secret}"
    return "Basic " + base64.b64encode(pair.encode()).decode()


def build_auth_url(state: str) -> str:
    params = {
        "client_id": settings.intuit_client_id,
        "response_type": "code",
        "scope": SCOPE,
        "redirect_uri": settings.intuit_redirect_uri,
        "state": state,
    }
    return f"{settings.intuit_auth_base}?{urlencode(params)}"


def _parse_token_response(data: dict) -> TokenData:
    now = datetime.now(timezone.utc)
    return TokenData(
        access_token=data["access_token"],
        refresh_token=data["refresh_token"],
        access_token_exp=now + timedelta(seconds=data["expires_in"]),
        refresh_token_exp=now + timedelta(seconds=data["x_refresh_token_expires_in"]),
    )


async def exchange_code(code: str) -> TokenData:
    async with httpx.AsyncClient() as client:
        resp = await client.post(
            settings.intuit_token_url,
            headers={
                "Authorization": _basic_auth_header(),
                "Accept": "application/json",
                "Content-Type": "application/x-www-form-urlencoded",
            },
            data={
                "grant_type": "authorization_code",
                "code": code,
                "redirect_uri": settings.intuit_redirect_uri,
            },
        )
        resp.raise_for_status()
        return _parse_token_response(resp.json())


async def refresh_tokens(refresh_token: str) -> TokenData:
    async with httpx.AsyncClient() as client:
        resp = await client.post(
            settings.intuit_token_url,
            headers={
                "Authorization": _basic_auth_header(),
                "Accept": "application/json",
                "Content-Type": "application/x-www-form-urlencoded",
            },
            data={
                "grant_type": "refresh_token",
                "refresh_token": refresh_token,
            },
        )
        resp.raise_for_status()
        return _parse_token_response(resp.json())


async def revoke_token(refresh_token: str) -> None:
    async with httpx.AsyncClient() as client:
        resp = await client.post(
            settings.intuit_revoke_url,
            headers={
                "Authorization": _basic_auth_header(),
                "Accept": "application/json",
                "Content-Type": "application/json",
            },
            json={"token": refresh_token},
        )
        resp.raise_for_status()
