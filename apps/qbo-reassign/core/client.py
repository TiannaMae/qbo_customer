"""Thin QBO REST wrapper. No token fetching — receives (token, base_url, realm_id)."""

import time
from urllib.parse import quote

import httpx

MINOR_VERSION = "70"
BATCH_SIZE = 30
MAX_RETRIES_429 = 3


def _headers(token: str) -> dict:
    return {
        "Authorization": f"Bearer {token}",
        "Accept": "application/json",
        "Content-Type": "application/json",
    }


def _url(base_url: str, realm_id: str, path: str) -> str:
    return f"{base_url}/v3/company/{realm_id}{path}"


def query(token: str, base_url: str, realm_id: str, sql: str) -> list[dict]:
    """Paginated QBO query. Returns all matching entities."""
    results = []
    offset = 1
    page_size = 1000
    with httpx.Client(timeout=60.0) as client:
        while True:
            paged_sql = f"{sql} STARTPOSITION {offset} MAXRESULTS {page_size}"
            url = _url(base_url, realm_id, "/query")
            resp = _request_with_retry(
                client, "GET", url,
                headers=_headers(token),
                params={"query": paged_sql, "minorversion": MINOR_VERSION},
            )
            resp.raise_for_status()
            qr = resp.json().get("QueryResponse", {})
            # QBO returns entities under their type key (e.g. "Account", "Bill")
            entities = []
            for key, val in qr.items():
                if isinstance(val, list):
                    entities = val
                    break
            results.extend(entities)
            if len(entities) < page_size:
                break
            offset += page_size
    return results


def read(token: str, base_url: str, realm_id: str, entity: str, entity_id: str) -> dict:
    """Read a single entity by ID."""
    url = _url(base_url, realm_id, f"/{entity}/{entity_id}")
    with httpx.Client(timeout=30.0) as client:
        resp = _request_with_retry(
            client, "GET", url,
            headers=_headers(token),
            params={"minorversion": MINOR_VERSION},
        )
        resp.raise_for_status()
        data = resp.json()
        # Response is wrapped in the entity type key (e.g. {"Bill": {...}})
        for key, val in data.items():
            if isinstance(val, dict) and "Id" in val:
                return val
        return data


def batch_update(
    token: str, base_url: str, realm_id: str,
    items: list[dict],
) -> list[dict]:
    """Batch update entities in chunks of 30.

    Each item in `items` should be:
      {"entity": "bill", "body": {full entity with Id + SyncToken}}

    Returns a list of per-item results:
      [{"bId": str, "ok": bool, "entity": str, "id": str, "error": str|None}]
    """
    all_results = []
    for chunk_start in range(0, len(items), BATCH_SIZE):
        chunk = items[chunk_start:chunk_start + BATCH_SIZE]
        batch_items = []
        for i, item in enumerate(chunk):
            bid = str(chunk_start + i)
            entity_name = _batch_entity_name(item["entity"])
            batch_items.append({
                "bId": bid,
                "operation": "update",
                entity_name: item["body"],
            })

        url = _url(base_url, realm_id, "/batch")
        with httpx.Client(timeout=90.0) as client:
            resp = _request_with_retry(
                client, "POST", url,
                headers=_headers(token),
                params={"minorversion": MINOR_VERSION},
                json={"BatchItemRequest": batch_items},
            )
            if resp.status_code >= 400:
                print(f"  Batch error {resp.status_code}: {resp.text[:500]}", flush=True)
            resp.raise_for_status()

        batch_resp = resp.json().get("BatchItemResponse", [])
        for br in batch_resp:
            bid = br.get("bId", "")
            fault = br.get("Fault")
            if fault:
                errors = fault.get("Error", [{}])
                msg = errors[0].get("Message", "Unknown error") if errors else "Unknown error"
                detail = errors[0].get("Detail", "") if errors else ""
                all_results.append({
                    "bId": bid, "ok": False,
                    "error": f"{msg}: {detail}".strip(": "),
                })
            else:
                # Find the entity in the response
                entity_id = ""
                for key, val in br.items():
                    if isinstance(val, dict) and "Id" in val:
                        entity_id = val["Id"]
                        break
                all_results.append({
                    "bId": bid, "ok": True, "id": entity_id, "error": None,
                })

    return all_results


def _batch_entity_name(entity: str) -> str:
    """Map API entity names to the key QBO batch expects."""
    return {
        "bill": "Bill",
        "purchase": "Purchase",
        "journalentry": "JournalEntry",
        "invoice": "Invoice",
        "salesreceipt": "SalesReceipt",
        "creditmemo": "CreditMemo",
    }.get(entity, entity.capitalize())


def _request_with_retry(client: httpx.Client, method: str, url: str, **kwargs) -> httpx.Response:
    """Execute request with exponential backoff on 429."""
    for attempt in range(MAX_RETRIES_429 + 1):
        resp = client.request(method, url, **kwargs)
        if resp.status_code != 429 or attempt == MAX_RETRIES_429:
            return resp
        wait = 2 ** attempt
        print(f"  [429 throttled — waiting {wait}s before retry]")
        time.sleep(wait)
    return resp
