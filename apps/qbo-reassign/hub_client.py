"""Get tokens and realm list from the QBO Authorization Hub."""

import httpx


def get_token(hub_url: str, api_key: str, realm_id: str) -> str:
    resp = httpx.get(
        f"{hub_url}/token/{realm_id}",
        headers={"X-Api-Key": api_key},
    )
    resp.raise_for_status()
    return resp.json()["access_token"]


def list_realms(hub_url: str, api_key: str) -> list[dict]:
    resp = httpx.get(
        f"{hub_url}/realms",
        headers={"X-Api-Key": api_key},
    )
    resp.raise_for_status()
    return resp.json()
