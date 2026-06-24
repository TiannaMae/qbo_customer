"""QuickBooks Online — API primitives.

Token acquisition is delegated to the QBO Authorization Hub.
This module never holds client secrets or refresh tokens.

Pattern notes (domain-knowledge, not copied from anywhere):
  - QBO returns a SyncToken with every Account; you must echo back the LATEST
    one on each sparse update or QBO returns 400 with a "stale object" error.
  - The default Account query caps at 1000 rows. We paginate via STARTPOSITION.
  - The Trial Balance endpoint returns a nested Rows tree we have to flatten.
  - Bank-typed accounts are tied to bank feeds; structural changes there
    (parent re-assignment, type change) can break those feeds. Callers that
    do bulk structural work should respect this.
"""
from typing import Any

import httpx

from .config import get_settings


QBO_MINOR_VERSION = "75"


# --- Token from hub -------------------------------------------------------

async def get_valid_access_token(realm_id: str) -> str:
    """Get a valid access token from the QBO Authorization Hub."""
    s = get_settings()
    async with httpx.AsyncClient(timeout=30.0) as client:
        resp = await client.get(
            f"{s.hub_url}/token/{realm_id}",
            headers={"X-Api-Key": s.hub_api_key},
        )
    resp.raise_for_status()
    return resp.json()["access_token"]


async def list_hub_realms() -> list[dict]:
    """Fetch connected realms from the hub."""
    s = get_settings()
    async with httpx.AsyncClient(timeout=10.0) as client:
        resp = await client.get(
            f"{s.hub_url}/realms",
            headers={"X-Api-Key": s.hub_api_key},
        )
    resp.raise_for_status()
    return resp.json()


# --- Request helper --------------------------------------------------------

async def _request(realm_id: str, method: str, path: str, *, client: httpx.AsyncClient | None = None, **kwargs) -> Any:
    s = get_settings()
    token = await get_valid_access_token(realm_id)
    url = f"{s.qbo_api_base}/company/{realm_id}{path}"
    headers = kwargs.pop("headers", {})
    headers.update({
        "Authorization": f"Bearer {token}",
        "Accept": "application/json",
    })

    async def _do(c):
        resp = await c.request(method, url, headers=headers, **kwargs)
        if resp.status_code >= 400:
            raise httpx.HTTPStatusError(
                f"QBO {resp.status_code} on {method} {path}: {resp.text[:300]}",
                request=resp.request, response=resp,
            )
        return resp.json()

    if client is not None:
        return await _do(client)
    async with httpx.AsyncClient(timeout=60.0) as c:
        return await _do(c)


# --- Public API ------------------------------------------------------------

def normalize_account(a: dict) -> dict:
    """Shape a raw QBO Account into our internal representation."""
    return {
        "Id": a.get("Id"),
        "SyncToken": a.get("SyncToken", "0"),
        "Name": a.get("Name", ""),
        "FullyQualifiedName": a.get("FullyQualifiedName", a.get("Name", "")),
        "AcctNum": a.get("AcctNum", "") or "",
        "AccountType": a.get("AccountType", "") or "",
        "AccountSubType": a.get("AccountSubType", "") or "",
        "Active": a.get("Active", True),
        "SubAccount": a.get("SubAccount", False),
        "ParentRef": a.get("ParentRef") or None,
        "Classification": a.get("Classification", "") or "",
        "CurrentBalance": float(a.get("CurrentBalance") or 0),
        "CurrentBalanceWithSubAccounts": float(a.get("CurrentBalanceWithSubAccounts") or 0),
    }


async def fetch_company_info(realm_id: str) -> dict:
    data = await _request(realm_id, "GET", f"/companyinfo/{realm_id}")
    return data.get("CompanyInfo", {})


async def fetch_chart_of_accounts(realm_id: str, *, active_only: bool = True, client: httpx.AsyncClient | None = None) -> list[dict]:
    """Fetch all accounts via paginated query."""
    accounts: list[dict] = []
    offset = 1
    page_size = 500
    where = " WHERE Active = true" if active_only else ""
    while True:
        query = f"SELECT * FROM Account{where} STARTPOSITION {offset} MAXRESULTS {page_size}"
        data = await _request(
            realm_id, "GET", "/query",
            client=client,
            params={"query": query, "minorversion": QBO_MINOR_VERSION},
        )
        batch = data.get("QueryResponse", {}).get("Account", [])
        accounts.extend(batch)
        if len(batch) < page_size:
            break
        offset += page_size
    return [normalize_account(a) for a in accounts]


async def update_account(realm_id: str, payload: dict, *, client: httpx.AsyncClient | None = None) -> dict:
    """Sparse update an existing account. Payload must include Id + SyncToken."""
    body = {**payload, "sparse": True}
    data = await _request(
        realm_id, "POST", "/account",
        client=client,
        params={"operation": "update", "minorversion": QBO_MINOR_VERSION},
        json=body,
        headers={"Content-Type": "application/json"},
    )
    return data.get("Account", {})


async def create_account(realm_id: str, payload: dict, *, client: httpx.AsyncClient | None = None) -> dict:
    data = await _request(
        realm_id, "POST", "/account",
        client=client,
        params={"minorversion": QBO_MINOR_VERSION},
        json=payload,
        headers={"Content-Type": "application/json"},
    )
    return data.get("Account", {})


# --- Trial Balance ---------------------------------------------------------

def _flatten_tb_rows(rows: list, section: str = "") -> list[dict]:
    """Walk QBO's nested Rows tree and yield flat account-balance rows."""
    out: list[dict] = []

    def safe_float(v):
        try:
            return float(str(v or "0").replace(",", "").strip())
        except (ValueError, TypeError):
            return 0.0

    for row in rows or []:
        row_type = row.get("type") or row.get("Type") or ""
        col_data = row.get("ColData") or row.get("colData") or []
        nested = (row.get("Rows") or row.get("rows") or {}).get("Row") or []

        if row_type.lower() == "section":
            header = row.get("Header") or row.get("header") or {}
            hdr_cols = header.get("ColData") or header.get("colData") or []
            new_section = (hdr_cols[0].get("value") if hdr_cols else "") or section
            out.extend(_flatten_tb_rows(nested, new_section))
            continue

        if not col_data:
            out.extend(_flatten_tb_rows(nested, section))
            continue

        first = col_data[0]
        name = (first.get("value") or "").strip()
        acct_id = first.get("id") or ""

        skip_labels = {"", "total", "total income", "total expenses",
                       "total cost of goods sold", "net income", "net loss",
                       "gross profit"}
        if name.lower() in skip_labels:
            out.extend(_flatten_tb_rows(nested, section))
            continue

        if len(col_data) >= 3:
            debit = safe_float(col_data[1].get("value"))
            credit = safe_float(col_data[2].get("value"))
            balance = debit - credit
        elif len(col_data) == 2:
            balance = safe_float(col_data[1].get("value"))
            debit = balance if balance >= 0 else 0.0
            credit = abs(balance) if balance < 0 else 0.0
        else:
            debit = credit = balance = 0.0

        out.append({
            "account_id": acct_id,
            "name": name,
            "section": section,
            "debit": round(debit, 2),
            "credit": round(credit, 2),
            "balance": round(balance, 2),
        })
        out.extend(_flatten_tb_rows(nested, section))

    return out


async def fetch_trial_balance(realm_id: str, as_of: str | None = None, *, client: httpx.AsyncClient | None = None) -> dict:
    """Fetch a Trial Balance report and return flat per-account rows.

    Returns:
      {
        "as_of": "YYYY-MM-DD",
        "rows": [{ account_id, name, section, debit, credit, balance }],
        "totals": { "total_debit": X, "total_credit": Y },
        "by_id": { account_id: balance }
      }
    """
    from datetime import date
    as_of = as_of or date.today().isoformat()
    data = await _request(
        realm_id, "GET", "/reports/TrialBalance",
        client=client,
        params={"date": as_of, "minorversion": QBO_MINOR_VERSION},
    )
    rows = _flatten_tb_rows((data.get("Rows") or {}).get("Row") or [])
    by_id = {r["account_id"]: r["balance"] for r in rows if r["account_id"]}
    return {
        "as_of": as_of,
        "rows": rows,
        "totals": {
            "total_debit": round(sum(r["debit"] for r in rows), 2),
            "total_credit": round(sum(r["credit"] for r in rows), 2),
        },
        "by_id": by_id,
    }
