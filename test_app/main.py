"""Standalone test app that proves a task app can use QBO through the hub.

Usage:
    python test_app/main.py <realm_id>

Env vars (or .env):
    HUB_URL      – hub base URL (default http://localhost:8000)
    HUB_API_KEY  – the shared API key
"""

import json
import os
import sys

import httpx
from dotenv import load_dotenv

load_dotenv()

HUB_URL = os.environ.get("HUB_URL", "http://localhost:8000")
HUB_API_KEY = os.environ["HUB_API_KEY"]
QBO_BASE_URL = os.environ.get(
    "QBO_BASE_URL", "https://sandbox-quickbooks.api.intuit.com"
)


def main() -> None:
    if len(sys.argv) < 2:
        print("Usage: python test_app/main.py <realm_id>")
        sys.exit(1)

    realm_id = sys.argv[1]

    # Step 1: Get a valid access token from the hub
    print(f"Requesting token for realm {realm_id} from hub...")
    resp = httpx.get(
        f"{HUB_URL}/token/{realm_id}",
        headers={"X-Api-Key": HUB_API_KEY},
    )
    resp.raise_for_status()
    access_token = resp.json()["access_token"]
    print("Got access token from hub.")

    # Step 2: Call QBO sandbox API directly with that token
    print(f"Fetching CompanyInfo from QBO sandbox...")
    qbo_resp = httpx.get(
        f"{QBO_BASE_URL}/v3/company/{realm_id}/companyinfo/{realm_id}",
        headers={
            "Authorization": f"Bearer {access_token}",
            "Accept": "application/json",
        },
    )
    qbo_resp.raise_for_status()
    print(json.dumps(qbo_resp.json(), indent=2))


if __name__ == "__main__":
    main()
